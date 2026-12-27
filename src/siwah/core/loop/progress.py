"""Progress, exploration, evidence, and spending guards for the agent loop."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import deque
from collections.abc import Callable
from typing import Any

from ...config import ConfigError
from ...tools.base import ToolRegistry, ToolResult
from ..context import is_stub
from ..storage import Store
from ..task_budget import TaskBudget
from ..types import ToolCall, Usage

FILE_CHANGE_TOOLS = {"edit_file", "edit_notebook", "write_file"}
FINISHED_TODO_STATUSES = {"done", "blocked"}
_PATH_IN_CODE = re.compile(r"""(?:open|Path)\(\s*['"]([^'"]+)['"]""")
_PATH_IN_SHELL = re.compile(
    r"""[\w./\\-]+\.(?:php|html?|css|js|tsx?|sql|md|json|py|csv|txt|ya?ml|htaccess)\b"""
)
_READ_LINE = re.compile(r"^\s*(\d+)\s{2}(.*)$")
_VOLATILE_NUMBER = re.compile(r"\d+")
_INSPECTION_TOOLS = frozenset(
    {
        "read_file",
        "read_notebook",
        "glob",
        "grep",
        "repo_map",
        "symbols",
        "refs",
        "list_dir",
        "tool_output",
    }
)
_NO_MATCH_RESULTS = frozenset(
    {
        "(no matches)",
        "(no matching symbols)",
        "(no references)",
        "(empty or offset beyond end of file)",
    }
)


def _output_digest(value: object) -> bytes:
    """Hash tool output with volatile numbers masked to catch timing jitter."""
    normalized = _VOLATILE_NUMBER.sub("#", str(value))
    return hashlib.sha256(normalized.encode()).digest()


class RepeatedCallTracker:
    """Detect repeated tool calls that return equivalent results.

    Shell commands and other opaque tools count as progress on their own, so
    an agent that repeats one call with the same output, ignoring volatile
    numbers such as timing values, must still be treated as stalled instead of
    extending the run forever.
    """

    def __init__(self) -> None:
        self._recent: deque[tuple[str, tuple[bytes, ...]]] = deque(maxlen=8)
        self._current: dict[str, tuple[bytes, ...]] = {}

    def reset(self) -> None:
        self._recent.clear()
        self._current.clear()

    def signature(
        self,
        calls: list[ToolCall],
        step_signature: str,
        results: list[ToolResult],
        *,
        extend_budget: bool,
        tools: ToolRegistry,
    ) -> tuple[str, tuple[bytes, ...]] | None:
        if not extend_budget or not all(
            result.ok and tools.get(call.name) is not None
            for call, result in zip(calls, results, strict=True)
        ):
            return None
        return (
            step_signature,
            tuple(
                _output_digest((result.data or {}).get("full_output", result.output))
                for result in results
            ),
        )

    def repeated(
        self,
        signature: tuple[str, tuple[bytes, ...]] | None,
        *,
        step_succeeded: bool,
    ) -> bool:
        if signature is None:
            if step_succeeded:
                self.reset()
            return False
        request, outputs = signature
        previous = self._current.get(request)
        if previous is not None and previous != outputs:
            self.reset()
        repeated = signature in self._recent
        self._recent.append(signature)
        self._current = dict(self._recent)
        return repeated


def parsed_read_lines(output: str) -> list[tuple[int, str]]:
    return [
        (int(match.group(1)), match.group(2))
        for match in (_READ_LINE.match(line) for line in output.splitlines())
        if match is not None
    ]


class EvidenceTracker:
    """Track inspection evidence, sources, and redundant duplicate results."""

    def __init__(self) -> None:
        self._seen: dict[tuple[object, ...], str] = {}
        self._lines: dict[str, dict[int, str]] = {}
        self._line_sources: dict[str, dict[int, str]] = {}
        self._live_ids: set[str] = set()
        self._evidence = False

    @property
    def has_evidence(self) -> bool:
        return self._evidence

    def set_live_tool_ids(self, messages: list[Any]) -> None:
        self._live_ids = {
            message.tool_call_id
            for message in messages
            if message.role == "tool" and message.tool_call_id and not is_stub(message.content)
        }

    def reset(self) -> None:
        self._seen.clear()
        self._lines.clear()
        self._line_sources.clear()

    def _remember(self, signature: tuple[object, ...], source_id: str) -> bool:
        existing = self._seen.get(signature)
        if existing is not None and existing in self._live_ids:
            return False
        self._seen[signature] = source_id
        self._evidence = True
        return True

    def _read_evidence(self, call: ToolCall, result: ToolResult) -> bool:
        arguments = call.arguments if isinstance(call.arguments, dict) else {}
        data = result.data if isinstance(result.data, dict) else {}
        output = result.output or ""
        if data.get("duplicate") is True:
            return False
        # A visible unchanged-read stub is progress on first sight; exact repeats
        # are handled by the repeated-call guard.
        if data.get("unchanged") is True:
            self._evidence = True
            return True
        path = str(arguments.get("path", ""))
        parsed = parsed_read_lines(output)
        if parsed:
            covered = self._lines.setdefault(path, {})
            sources = self._line_sources.setdefault(path, {})
            fresh = [
                number
                for number, text in parsed
                if covered.get(number) != text or sources.get(number) not in self._live_ids
            ]
            if not fresh:
                return False
            for number, text in parsed:
                covered[number] = text
                sources[number] = call.id
            self._evidence = True
            return True
        return self._remember(
            ("read_file", path, hashlib.sha256(output.encode()).hexdigest()), call.id
        )

    def _inspection_signature(
        self, call: ToolCall, result: ToolResult
    ) -> tuple[object, ...] | None:
        arguments = call.arguments if isinstance(call.arguments, dict) else {}
        data = result.data if isinstance(result.data, dict) else {}
        output = result.output or ""
        if data.get("count") == 0 or output.strip() in _NO_MATCH_RESULTS:
            return None
        name = call.name
        if name in {"grep", "refs"}:
            core: tuple[object, ...] = (
                name,
                str(arguments.get("pattern") or arguments.get("query") or ""),
                str(arguments.get("path", ".")),
                bool(arguments.get("case_sensitive", True)),
            )
        elif name == "glob":
            core = (name, str(arguments.get("pattern", "")), str(arguments.get("path", ".")))
        elif name in {"symbols", "repo_map"}:
            core = (name, str(arguments.get("query", "")))
        elif name in {"list_dir", "read_notebook"}:
            core = (name, json.dumps(arguments, sort_keys=True, default=str))
        elif name == "tool_output":
            core = (name, str(arguments.get("handle", "")))
        else:
            core = (name, json.dumps(arguments, sort_keys=True, default=str))
        return (core, hashlib.sha256(output.encode()).hexdigest())

    def _inspection_evidence(self, call: ToolCall, result: ToolResult) -> bool:
        data = result.data if isinstance(result.data, dict) else {}
        if data.get("duplicate") is True:
            return False
        signature = self._inspection_signature(call, result)
        if signature is None:
            return False
        return self._remember(signature, call.id)

    def _tool_evidence(self, call: ToolCall, result: ToolResult) -> bool:
        arguments = call.arguments if isinstance(call.arguments, dict) else {}
        data = result.data if isinstance(result.data, dict) else {}
        output = str(data.get("full_output", result.output or ""))
        signature = (
            "tool",
            call.name,
            json.dumps(arguments, sort_keys=True, default=str),
            _output_digest(output),
        )
        return self._remember(signature, call.id)

    def deduplicate(self, call: ToolCall, result: ToolResult) -> ToolResult:
        if not result.ok:
            return result
        data = result.data if isinstance(result.data, dict) else {}
        if data.get("duplicate") is True or data.get("unchanged") is True:
            return result
        arguments = call.arguments if isinstance(call.arguments, dict) else {}
        if call.name == "read_file":
            parsed = parsed_read_lines(result.output or "")
            if not parsed:
                return result
            path = str(arguments.get("path", ""))
            covered = self._lines.get(path)
            source_map = self._line_sources.get(path, {})
            if not covered or any(
                covered.get(number) != text or source_map.get(number) not in self._live_ids
                for number, text in parsed
            ):
                return result
            sources: list[str] = []
            for number, _text in parsed:
                source = source_map.get(number)
                if source and source not in sources:
                    sources.append(source)
            if not sources:
                return result
            first, last = parsed[0][0], parsed[-1][0]
            source_list = ", ".join(sources[:3])
            return ToolResult.success(
                f"[duplicate read omitted: lines {first}-{last} of {path} were already "
                f"inspected in {source_list}. Use that earlier result; if it was pruned, "
                f'call tool_output(handle="{sources[0]}", offset=0, max_chars=20000).]',
                data={"duplicate": True, "duplicate_of": sources[0], "path": path},
            )
        if call.name in _INSPECTION_TOOLS:
            signature = self._inspection_signature(call, result)
            if signature is None:
                return result
            source = self._seen.get(signature)
            if not source or source not in self._live_ids:
                return result
            return ToolResult.success(
                f"[duplicate {call.name} omitted: the same result was already returned by "
                f"{source}. Use that earlier result; if it was pruned, call "
                f'tool_output(handle="{source}", offset=0, max_chars=20000).]',
                data={"duplicate": True, "duplicate_of": source},
            )
        return result

    def new_evidence(self, calls: list[ToolCall], results: list[ToolResult]) -> bool:
        progress = False
        for call, result in zip(calls, results, strict=True):
            if not result.ok:
                continue
            if call.name not in _INSPECTION_TOOLS:
                progress = self._tool_evidence(call, result) or progress
            elif call.name == "read_file":
                progress = self._read_evidence(call, result) or progress
            else:
                progress = self._inspection_evidence(call, result) or progress
        return progress

    def step_progress(
        self,
        calls: list[ToolCall],
        results: list[ToolResult],
        *,
        step_succeeded: bool,
        step_changed_files: bool,
    ) -> bool:
        if step_changed_files:
            self.reset()
            self._evidence = True
            return True
        if not step_succeeded:
            return False
        return self.new_evidence(calls, results)


def inspection_paths(call: ToolCall) -> list[str]:
    """Best-effort file references for repeated-inspection detection."""

    arguments = call.arguments if isinstance(call.arguments, dict) else {}
    if call.name in {"read_file", "read_notebook"}:
        path = arguments.get("path")
        return [str(path)] if isinstance(path, str) and path else []
    if call.name == "execute_code":
        code = arguments.get("code")
        return _PATH_IN_CODE.findall(str(code)) if isinstance(code, str) else []
    if call.name == "bash":
        command = arguments.get("command")
        return _PATH_IN_SHELL.findall(str(command)) if isinstance(command, str) else []
    return []


def advance_exploration(
    *,
    changed: bool,
    calls: list[ToolCall],
    steps: int,
    stage: int,
    repeats: int,
    seen: set[str],
) -> tuple[int, int, int]:
    if changed:
        seen.clear()
        return 0, 0, 0
    steps += 1
    for call in calls:
        for path in inspection_paths(call):
            normalized = path.replace("\\", "/")
            if normalized in seen:
                repeats += 1
            else:
                seen.add(normalized)
    return steps, stage, repeats


def exploration_nudge(
    *, steps: int, stage: int, repeats: int, first: int, second: int
) -> tuple[str | None, int]:
    if stage == 0 and steps >= first:
        return (
            f"You have completed {steps} steps without creating or editing any file. "
            "If this is a build or refactor task, stop researching now: update the "
            "existing todo list (preserving unfinished items) or record a concrete "
            "plan with the todo tool, then start writing or editing files with the "
            "evidence you already have. Do not re-read unchanged files; use "
            "tool_output(handle=...) for pruned results. If this is a read-only "
            "analysis, finish and report your findings now.",
            1,
        )
    if stage == 1 and steps >= second:
        return (
            f"Still no file changes after {steps} steps and {repeats} repeat file "
            "references. The next actions must create the deliverable or return the "
            "final analysis; do not inspect the same files again. Use "
            "tool_output(handle=...) for a pruned result, or stop if the task is "
            "complete.",
            2,
        )
    return None, stage


def has_compaction_usage(usage: Usage) -> bool:
    return bool(
        usage.input_tokens
        or usage.output_tokens
        or usage.allowance
        or usage.allowance_reported
        or usage.cost_reported
    )


def spending_limit(
    store: Store, session_id: str, max_allowance: float | None, task_budget: TaskBudget | None
) -> Callable[[], bool]:
    if max_allowance is not None and (not math.isfinite(max_allowance) or max_allowance < 0):
        raise ConfigError("max_allowance must be finite and non-negative")
    starting_allowance = (
        store.usage_totals(session_id).allowance if max_allowance is not None else 0.0
    )

    def exhausted() -> bool:
        if task_budget is not None and task_budget.exhausted:
            return True
        return max_allowance is not None and (
            store.usage_totals(session_id).allowance - starting_allowance >= max_allowance
        )

    return exhausted

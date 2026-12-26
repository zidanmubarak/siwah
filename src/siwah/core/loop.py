"""The agent loop: provider streaming, tools, permissions, persistence."""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
import re
import time
import uuid
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import partial
from itertools import groupby
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ..auth import AuthError
from ..config import Config, ConfigError
from ..core.checkpoints import CheckpointManager
from ..core.compaction import FastCompactor, compact_messages, is_context_length_error
from ..core.context import (
    ContextManager,
    ContextState,
    effective_context_window,
    estimate_tokens,
    is_stub,
    write_tool_output,
)
from ..core.questions import AskUser
from ..core.storage import Session, Store, UsageTotals
from ..core.subagents import SubagentManager
from ..core.task_budget import TaskBudget, TaskBudgetExceeded, budgeted_stream
from ..core.timing import timed
from ..core.types import (
    SUPERSEDED_TOOL_MESSAGE,
    Message,
    MessageAttachment,
    ProviderEvent,
    StreamOutcome,
    ToolCall,
    ToolSpec,
    Usage,
)
from ..core.verify import Verifier, VerifyReport, evaluate_verification
from ..harness.memory import redact_secrets
from ..harness.prompt import build_prompt_bundle
from ..harness.sections import PromptBundle
from ..hooks import HookManager
from ..jobs import Job, JobManager
from ..mcp.client import McpManager
from ..permissions.policy import (
    Approval,
    PermissionPolicy,
    PermissionRequest,
    is_risky_command,
)
from ..providers.base import ProviderError
from ..providers.profiles import load_profile
from ..providers.registry import ProviderRegistry, RoleRouter
from ..redaction import register_config_secrets
from ..sandbox import Sandbox
from ..tools.base import (
    MAX_INLINE_TOOL_OUTPUT_CHARS,
    TodoItem,
    ToolContext,
    ToolRegistry,
    ToolResult,
    bound_offloaded_preview,
)
from ..tools.filestate import FileStateCache, sync_file_read_visibility
from .background import BackgroundResult, BackgroundSink
from .working_memory import derive_working_memory, render_working_memory

EventSink = Callable[[str, dict[str, Any]], Awaitable[None]]
PermissionResolver = Callable[[PermissionRequest, str], Awaitable[Approval]]
SteeringInbox = Callable[[], list[tuple[str, str]]]

_MAX_PARALLEL_READS = 4
_MAX_AUTO_COMPACTIONS = 12
_MAX_COMPACTION_NO_PROGRESS = 2
_MAX_COMPACTION_FAILURES = 2
FILE_CHANGE_TOOLS = {"edit_file", "edit_notebook", "write_file"}
FINISHED_TODO_STATUSES = {"done", "blocked"}
_MEMORY_CUE = re.compile(
    r"(?:\b(?:ingat|inget|remember|prefer|lebih suka|kebiasaan|convention)\b|"
    r"\b(?:always|selalu)\s+(?:use|pakai|gunakan|do|lakukan|ikuti|run|jalankan|commit|write|tulis)\b|"
    r"\bnever\s+(?:use|pakai|gunakan|do|lakukan|commit|write|tulis)\b|"
    r"\bjangan pernah\b)",
    re.IGNORECASE,
)
CANCELLED_TOOL_MESSAGE = (
    "Run cancelled before this tool result was recorded. The workspace may already "
    "contain a change; re-check it before retrying."
)
_PATH_IN_CODE = re.compile(r"""(?:open|Path)\(\s*['"]([^'"]+)['"]""")
_PATH_IN_SHELL = re.compile(
    r"""[\w./\\-]+\.(?:php|html?|css|js|tsx?|sql|md|json|py|csv|txt|ya?ml|htaccess)\b"""
)
_READ_LINE = re.compile(r"^\s*(\d+)\s{2}(.*)$")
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


class _ReadSignatureTracker:
    """Detect repeated concurrency-safe tool calls that return the same result."""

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
            result.ok
            and (tool := tools.get(call.name)) is not None
            and tool.is_concurrency_safe(call.arguments)
            for call, result in zip(calls, results, strict=True)
        ):
            return None
        return (
            step_signature,
            tuple(
                hashlib.sha256(
                    str((result.data or {}).get("full_output", result.output)).encode()
                ).digest()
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


def _parsed_read_lines(output: str) -> list[tuple[int, str]]:
    return [
        (int(match.group(1)), match.group(2))
        for match in (_READ_LINE.match(line) for line in output.splitlines())
        if match is not None
    ]


class _EvidenceTracker:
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

    def set_live_tool_ids(self, messages: list[Message]) -> None:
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
        # are handled by the existing read-signature guard.
        if data.get("unchanged") is True:
            self._evidence = True
            return True
        path = str(arguments.get("path", ""))
        parsed = _parsed_read_lines(output)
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

    def deduplicate(self, call: ToolCall, result: ToolResult) -> ToolResult:
        if not result.ok:
            return result
        data = result.data if isinstance(result.data, dict) else {}
        if data.get("duplicate") is True or data.get("unchanged") is True:
            return result
        arguments = call.arguments if isinstance(call.arguments, dict) else {}
        if call.name == "read_file":
            parsed = _parsed_read_lines(result.output or "")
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
                progress = True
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


def _inspection_paths(call: ToolCall) -> list[str]:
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


def _advance_exploration(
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
        for path in _inspection_paths(call):
            normalized = path.replace("\\", "/")
            if normalized in seen:
                repeats += 1
            else:
                seen.add(normalized)
    return steps, stage, repeats


def _exploration_nudge(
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


def _trust_project_prompt() -> bool:
    return os.environ.get("SIWAH_TRUST_PROJECT_PROMPT", "").strip().lower() in {
        "1",
        "true",
        "yes",
    }


class RunResult(BaseModel):
    model_config = ConfigDict(extra="ignore")

    session_id: str
    text: str = ""
    steps: int = 0
    usage: UsageTotals = Field(default_factory=UsageTotals)
    aborted: bool = False
    error: str | None = None


async def _post_edit_diagnostics(context: ToolContext, call: ToolCall, result: ToolResult) -> str:
    if call.name not in {"edit_file", "write_file"} or not result.ok:
        return ""
    raw = call.arguments.get("path")
    if not isinstance(raw, str) or not raw:
        return ""
    try:
        path = context.policy.resolve(raw, write=False)
    except Exception:
        return ""
    if not path.is_file():
        return ""
    try:
        from ..repo.lsp import auto_diagnostics, format_diagnostics

        values = await auto_diagnostics(path, context.workspace, timeout=3.0)
    except Exception:
        return ""
    if not values:
        return ""
    formatted = format_diagnostics(context.workspace, path, values)
    return f"[LSP diagnostics for {path.name}]\n{formatted}" if formatted else ""


def _has_compaction_usage(usage: Usage) -> bool:
    return bool(
        usage.input_tokens
        or usage.output_tokens
        or usage.allowance
        or usage.allowance_reported
        or usage.cost_reported
    )


def _spending_limit(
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


def edit_diff(path: str, old: str, new: str) -> str:
    """Build a display-only unified diff with counts that match the hunk."""

    def prefixed(value: str, sign: str) -> str:
        lines = value.splitlines() or [""]
        return "\n".join(f"{sign}{line}" for line in lines)

    old_count = max(1, len(old.splitlines()))
    new_count = max(1, len(new.splitlines()))
    return (
        f"--- a/{path}\n+++ b/{path}\n"
        f"@@ -1,{old_count} +1,{new_count} @@\n"
        f"{prefixed(old, '-')}\n{prefixed(new, '+')}\n"
    )


_ARGUMENT_SUMMARY_LIMIT = 500
_PATH_SUMMARY_TOOLS = frozenset(
    {
        "read_file",
        "write_file",
        "edit_file",
        "read_notebook",
        "edit_notebook",
        "list_dir",
        "view_image",
        "read_pdf",
        "lsp_diagnostics",
        "lsp_definition",
        "lsp_hover",
        "lsp_rename",
    }
)
_PRIMARY_SUMMARY_FIELDS = (
    "description",
    "title",
    "name",
    "query",
    "pattern",
    "path",
    "url",
    "id",
    "command",
)
_EXTRA_SUMMARY_FIELDS = ("handle", "file_path", "uri", "ref", "selector", "server", "tool")
_PRIMARY_SUMMARY_TOOLS = frozenset(
    {
        "memory_write",
        "profile_write",
        "profile_read",
        "memory_review",
        "skill_list",
        "skill_manage",
        "skill_view",
        "recall",
        "lesson_write",
        "lesson_search",
        "mcp",
        "mcp_resources",
        "mcp_prompts",
        "symbols",
        "refs",
        "repo_map",
        "glob",
        "grep",
        "web_search",
        "web_fetch",
        "browser",
        "tool_output",
    }
)


def _summary_text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _summary_scalar(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            return ""
        return str(int(value)) if value.is_integer() else str(value)
    if isinstance(value, str):
        return " ".join(value.split())
    return ""


def _first_summary_field(arguments: dict[str, Any], fields: tuple[str, ...]) -> str:
    for field in fields:
        value = _summary_text(arguments.get(field))
        if value:
            return value
    return ""


def _compact_arguments_summary(arguments: dict[str, Any]) -> str:
    entries: list[str] = []
    for key, value in arguments.items():
        scalar = _summary_scalar(value)
        if not scalar:
            continue
        entries.append(f"{key}={scalar}")
        if len(entries) == 3:
            break
    return " · ".join(entries)


def _finish_arguments_summary(value: str) -> str:
    value = value.strip()
    if len(value) <= _ARGUMENT_SUMMARY_LIMIT:
        return value
    return value[: _ARGUMENT_SUMMARY_LIMIT - 1] + "…"


def _first_summary_line(value: Any) -> str:
    text = _summary_text(value)
    if not text:
        return ""
    return text.splitlines()[0].strip()


def _task_arguments_summary(arguments: dict[str, Any]) -> str:
    tasks = arguments.get("tasks")
    if isinstance(tasks, list) and tasks:
        roles: list[str] = []
        for item in tasks:
            if isinstance(item, dict):
                role = _summary_text(item.get("subagent_type"))
                if role:
                    roles.append(role)
        label = f"{len(tasks)} {'task' if len(tasks) == 1 else 'tasks'}"
        if roles:
            return f"{label} · {', '.join(roles)}"
        return label
    parts = [
        part
        for part in (
            _summary_text(arguments.get("subagent_type")),
            _summary_text(arguments.get("description")),
        )
        if part
    ]
    return " · ".join(parts)


def _todo_arguments_summary(arguments: dict[str, Any]) -> str:
    parts: list[str] = []
    action = _summary_text(arguments.get("action"))
    if action:
        parts.append(action)
    items = arguments.get("items")
    if isinstance(items, list) and items:
        count = len(items)
        parts.append(f"{count} {'item' if count == 1 else 'items'}")
    else:
        item_id = _summary_text(arguments.get("id"))
        if item_id:
            parts.append(item_id)
    return " · ".join(parts)


def _ask_user_arguments_summary(arguments: dict[str, Any]) -> str:
    header = _summary_text(arguments.get("header"))
    if header:
        return header
    question = _first_summary_line(arguments.get("question"))
    if question:
        return question
    questions = arguments.get("questions")
    if isinstance(questions, list) and questions and isinstance(questions[0], dict):
        first = questions[0]
        header = _summary_text(first.get("header"))
        if header:
            return header
        return _first_summary_line(first.get("question"))
    return ""


def _primary_arguments_summary(arguments: dict[str, Any]) -> str:
    target = _first_summary_field(arguments, _PRIMARY_SUMMARY_FIELDS + _EXTRA_SUMMARY_FIELDS)
    action = _summary_text(arguments.get("action"))
    if action and target and action != target:
        return f"{action} · {target}"
    return target or action


def _arguments_summary(name: str, arguments: dict[str, Any]) -> str:
    if not isinstance(arguments, dict):
        arguments = {}
    if name in _PATH_SUMMARY_TOOLS:
        path = _summary_text(arguments.get("path"))
        if path:
            return _finish_arguments_summary(path)
    if name == "bash":
        command = arguments.get("command")
        if isinstance(command, str) and command:
            workdir = _summary_text(arguments.get("workdir"))
            if workdir:
                return _finish_arguments_summary(f"$ cd {workdir} && {command}")
            return _finish_arguments_summary(f"$ {command}")
    if name == "execute_code":
        code = arguments.get("code")
        if isinstance(code, str) and code:
            lines = code.splitlines()
            first_line = lines[0] if lines else ""
            return _finish_arguments_summary(first_line[:80])
    if name == "task":
        return _finish_arguments_summary(_task_arguments_summary(arguments))
    if name == "todo":
        return _finish_arguments_summary(_todo_arguments_summary(arguments))
    if name == "team":
        for field in ("title", "name", "action"):
            value = _summary_text(arguments.get(field))
            if value:
                return _finish_arguments_summary(value)
        return ""
    if name == "jobs":
        action = _summary_text(arguments.get("action"))
        job_id = _summary_text(arguments.get("job_id")) or _summary_text(arguments.get("id"))
        return _finish_arguments_summary(" · ".join(part for part in (action, job_id) if part))
    if name == "self_status":
        return ""
    if name == "verify":
        return "run checks" if arguments else ""
    if name == "ask_user":
        return _finish_arguments_summary(_ask_user_arguments_summary(arguments))
    if name in _PRIMARY_SUMMARY_TOOLS:
        summary = _primary_arguments_summary(arguments)
        if summary:
            return _finish_arguments_summary(summary)
        return _finish_arguments_summary(_compact_arguments_summary(arguments))
    if not arguments:
        return ""
    target = _first_summary_field(arguments, _PRIMARY_SUMMARY_FIELDS)
    action = _summary_text(arguments.get("action"))
    if action and target and action != target:
        return _finish_arguments_summary(f"{action} · {target}")
    if target:
        return _finish_arguments_summary(target)
    return _finish_arguments_summary(_compact_arguments_summary(arguments))


def _todos_text(todos: list[Any]) -> str:
    return "\n".join(f"[{item.status}] {item.id}: {item.content}" for item in todos)


def _restored_todos_text(todos: list[TodoItem]) -> str:
    counts: dict[str, int] = {}
    for item in todos:
        counts[item.status] = counts.get(item.status, 0) + 1
    summary = ", ".join(f"{count} {status}" for status, count in sorted(counts.items()))
    listing = "\n".join(f"- [{item.status}] {item.id}: {item.content}" for item in todos)
    return (
        "## Restored todo list\n\n"
        f"The session has {len(todos)} todo items ({summary}):\n{listing}\n\n"
        "Preserve these ids and unfinished items. Update them by id with the todo tool; "
        "do not replace the list with a new plan. If an item is no longer relevant, mark "
        "it blocked and state why instead of deleting it."
    )


async def _budget_emit(task_budget: TaskBudget | None, event: ProviderEvent) -> None:
    if task_budget is not None and event.type == "usage" and event.usage is not None:
        task_budget.observe_usage(event.usage)


def _mentions_verification_failure(text: str) -> bool:
    """Return True when the answer names the pre-existing verification failure."""
    lowered = text.casefold()
    if any(
        marker in lowered
        for marker in (
            "unverified",
            "not verified",
            "could not run",
            "couldn't run",
            "checks failed",
            "tests failed",
        )
    ):
        return True
    if "fail" not in lowered and "broken" not in lowered:
        return False
    return any(
        marker in lowered
        for marker in (
            "pre-existing",
            "preexisting",
            "pre existing",
            "existing",
            "baseline",
            "before",
            "already",
            "unrelated",
            "unchanged",
        )
    )


@dataclass
class _LoopToolContext(ToolContext):
    """Observe the real tool authorization without duplicating its request."""

    before_mutation: Callable[[PermissionRequest], Awaitable[None]] | None = None
    verify_pre_existing: bool = False
    verify_pre_existing_nudged: bool = False

    async def authorize(self, request: PermissionRequest) -> tuple[bool, str | None]:
        allowed, reason = await super().authorize(request)
        if allowed and self.before_mutation is not None:
            await self.before_mutation(request)
        return allowed, reason


class AgentLoop:
    def __init__(
        self,
        *,
        config: Config,
        store: Store,
        router: RoleRouter,
        tools: ToolRegistry,
        backend: Any = None,
    ) -> None:
        self.config = config
        register_config_secrets(config)
        self.store = store
        self.router = router
        self.tools = tools
        self.backend = backend
        self._job_managers: dict[str, JobManager] = {}
        self._mcp_manager = McpManager.load()
        self._policies: dict[str, PermissionPolicy] = {}
        self._loaded_extensions: set[str] = set()

    async def _load_extension_tools(self, emit: EventSink) -> None:
        from ..extensions import ExtensionError, list_extension_tools, list_extensions
        from ..redaction import redact_secrets
        from ..tools.extension import ExtensionTool, extension_tool_name

        for info in list_extensions():
            if info.error or not info.enabled or info.manifest is None:
                continue
            if info.name in self._loaded_extensions:
                continue
            manifest = info.manifest
            if (
                "tools.list" not in manifest.capabilities
                or "tools.call" not in manifest.capabilities
            ):
                self._loaded_extensions.add(info.name)
                continue
            try:
                specs = await list_extension_tools(info.name)
            except ExtensionError as exc:
                self._loaded_extensions.add(info.name)
                await emit(
                    "extension.error",
                    {"name": info.name, "error": redact_secrets(str(exc))},
                )
                continue
            self._loaded_extensions.add(info.name)
            for spec in specs:
                name = extension_tool_name(info.name, str(spec["name"]))
                self.tools.register(
                    ExtensionTool(
                        name,
                        info.name,
                        str(spec["name"]),
                        spec,
                        timeout_s=manifest.timeout_s,
                    )
                )

    async def close_jobs(self) -> None:
        for manager in self._job_managers.values():
            await manager.close()
        self._job_managers.clear()
        await self._mcp_manager.close()

    async def mcp_status(self, *, refresh: bool = True) -> list[dict[str, Any]]:
        return await self._mcp_manager.status(refresh=refresh)

    async def restart_mcp(self, name: str) -> dict[str, Any]:
        return await self._mcp_manager.restart(name)

    def _profile(self, model_ref: str | None):
        if not model_ref or "/" not in model_ref:
            return None
        provider, _, model = model_ref.partition("/")
        try:
            return load_profile(provider, model)
        except (OSError, ValueError):
            return None

    def _needs_verifier(self) -> bool:
        return self.config.verify.auto or self.tools.get("verify") is not None

    def _should_handle_verify_failure(self, context: _LoopToolContext) -> bool:
        return self.config.verify.auto and context.verify_failed

    def _should_handle_pre_existing(self, context: _LoopToolContext, final_text: str) -> bool:
        return (
            self.config.verify.auto
            and context.verify_pre_existing
            and not context.verify_pre_existing_nudged
            and not _mentions_verification_failure(final_text)
        )

    def _context_window(self, model_ref: str | None) -> int | None:
        if not model_ref:
            return None
        provider, _, model = model_ref.partition("/")
        if isinstance(self.router.registry, ProviderRegistry):
            catalog_model = self.router.registry.cached_model(provider, model)
            if catalog_model and catalog_model.context_window:
                return catalog_model.context_window
        profile = self._profile(model_ref)
        return profile.context_window if profile else None

    def _context_limit(self, model_ref: str | None, override: str | None) -> int | None:
        window = self._context_window(override or model_ref)
        return effective_context_window(window, self.config.context.max_context_tokens)

    def _replays_reasoning(self, model_ref: str | None, override: str | None = None) -> bool:
        ref = override or model_ref
        if not ref or "/" not in ref:
            return False
        provider, _, _ = ref.partition("/")
        preset = self.config.providers.get(provider)
        return bool(preset and preset.api == "openai_chat" and preset.replay_reasoning)

    async def _warm_catalog(self, model_ref: str | None) -> None:
        """Best-effort catalog load so context limits work in non-interactive runs."""
        if not model_ref:
            return
        provider, _, model = model_ref.partition("/")
        if not provider or not model:
            return
        registry = self.router.registry
        if not isinstance(registry, ProviderRegistry):
            return
        if registry.cached_model(provider, model) is not None:
            return
        preset = self.config.providers.get(provider)
        if preset is None or not preset.models_url:
            return
        try:
            await registry.list_models(provider)
        except (AuthError, ConfigError, ProviderError, NotImplementedError, OSError, ValueError):
            return

    async def _emit_context(
        self,
        emit: EventSink,
        model_ref: str | None,
        tokens: int,
        *,
        estimated: bool,
        pruned: int = 0,
        compacted: bool = False,
        override: str | None = None,
    ) -> None:
        if not tokens:
            return
        window = self._context_limit(model_ref, override)
        await emit(
            "context",
            {
                "tokens": tokens,
                "percent": round(min(100.0, tokens / window * 100), 2) if window else None,
                "context_window": window,
                "estimated": estimated,
                "pruned": pruned,
                "compacted": compacted,
            },
        )

    def _tool_specs(self, mode: str, ask_user: AskUser | None):
        specs = self.tools.specs()
        if ask_user is None:
            specs = [spec for spec in specs if spec.name != "ask_user"]
        if mode == "plan":
            return [
                spec
                for spec in specs
                if (tool := self.tools.get(spec.name)) is not None and tool.plan_mode
            ]
        return specs

    async def run(
        self,
        session: Session,
        prompt: str,
        *,
        emit: EventSink,
        permission_resolver: PermissionResolver | None = None,
        ask_user: AskUser | None = None,
        background_sink: BackgroundSink | None = None,
        track_background: Callable[[asyncio.Task[Any]], None] | None = None,
        model_override: str | None = None,
        role: str = "main",
        max_steps: int | None = None,
        effort: str | None = None,
        extend_budget: bool = False,
        attachments: list[MessageAttachment] | None = None,
        max_allowance: float | None = None,
        task_budget: TaskBudget | None = None,
        take_steering: SteeringInbox | None = None,
        steering_waiting: Callable[[], bool] | None = None,
        continuation: bool = False,
    ) -> RunResult:
        allowance_exhausted = _spending_limit(self.store, session.id, max_allowance, task_budget)

        workspace = Path(session.cwd).resolve()
        policy = self._policies.get(session.id)
        if (
            policy is None
            or policy.workspace != workspace
            or policy.config != self.config.permissions
        ):
            policy = PermissionPolicy(workspace, self.config.permissions)
            self._policies[session.id] = policy
        if policy.is_secret(workspace):
            message = (
                "Choose a workspace outside Siwah's private runtime and credential directories."
            )
            self.store.update_session(session.id, status="idle")
            await emit(
                "error", {"code": "private_workspace", "message": message, "retryable": False}
            )
            await emit("run.end", {"reason": "error", "error": message})
            return RunResult(session_id=session.id, error=message)
        memory_cue = bool(_MEMORY_CUE.search(prompt))
        model_ref = model_override or session.model or self.config.roles.main
        session_effort = session.metadata.get("effort") if session.metadata else None
        effort = (
            effort
            or (session_effort if isinstance(session_effort, str) else None)
            or (self.config.agent.effort)
        )
        profile = self._profile(model_ref)
        await self._warm_catalog(model_ref)
        await self._load_extension_tools(emit)
        context = _LoopToolContext(
            workspace=workspace,
            policy=policy,
            session_id=session.id,
            agent_config=self.config.agent,
            ask_user=ask_user,
            store=self.store,
            edit_format=profile.edit_format if profile else "search_replace",
            emit=emit,
            permission_resolver=permission_resolver,
            web_config=self.config.web,
            backend=self.backend,
            tool_registry=self.tools,
        )
        restored_todos = self._load_todos(session)
        context.todos = restored_todos
        if self.config.subagents.enabled:
            context.subagent_manager = SubagentManager(
                config=self.config,
                store=self.store,
                router=self.router,
                tools=self.tools.tools(),
                parent_session=session,
                emit=emit,
                permission_resolver=permission_resolver,
                ask_user=ask_user,
                background_sink=background_sink,
                track_background=track_background,
                task_budget=task_budget,
            )
        job_manager = self._job_managers.get(session.id)
        if job_manager is None:
            job_manager = JobManager(self.config.jobs, cwd=workspace, emit=emit)
            self._job_managers[session.id] = job_manager

        async def on_job_complete(job: Job) -> None:
            if background_sink is None:
                return
            text = "".join(job.output)[-4_000:]
            await background_sink(
                BackgroundResult(
                    kind="job",
                    session_id=session.id,
                    actor_id=job.id,
                    title=job.command,
                    status=job.status,
                    text=text,
                    error=(
                        f"Command exited with status {job.returncode}"
                        if job.status == "failed"
                        else None
                    ),
                    tool_call_id=job.tool_call_id,
                    returncode=job.returncode,
                )
            )

        job_manager.on_complete = on_job_complete
        context.jobs = job_manager
        context.hooks = HookManager.load()
        context.mcp = self._mcp_manager
        context.router = self.router
        if self.config.sandbox.enabled:
            context.sandbox = Sandbox(self.config.sandbox, cwd=workspace)

        checkpointer: CheckpointManager | None = None
        if self.config.checkpoints.enabled:
            candidate = CheckpointManager(workspace, session.id, store=self.store)
            if await asyncio.to_thread(candidate.ensure):
                checkpointer = candidate
                context.checkpointer = candidate
        verifier: Verifier | None = None
        if self._needs_verifier():
            verifier = Verifier(
                workspace,
                self.config.verify,
                authorize=context.authorize,
                sandbox=context.sandbox,
            )
            context.verifier = verifier
        context_manager = ContextManager(self.config.context)
        current = self.store.get_session(session.id)
        metadata = dict(current.metadata) if current else {}
        metadata.pop("last_run_error", None)
        context.file_states = FileStateCache.load(metadata.get("file_states"))
        self.store.update_session(session.id, status="running", metadata=metadata)
        await emit("status", {"state": "running"})
        if restored_todos:
            await emit("todo.update", {"items": self._todos_payload(restored_todos)})

        user_message_id = None
        if not continuation:
            user_message_id = f"msg_{uuid.uuid4().hex}"
            user_message = Message(role="user", content=prompt, attachments=attachments or [])
            self.store.append_message(session.id, user_message, message_id=user_message_id)
            self.store.append_trajectory(
                session.id,
                {
                    "type": "user",
                    "message_id": user_message_id,
                    "content": prompt,
                    "attachments": [item.mime for item in (attachments or [])],
                },
            )
            await emit(
                "message.start",
                {"message_id": user_message_id, "role": "user"},
            )
            await emit(
                "message.end",
                {"message_id": user_message_id, "finish_reason": "user"},
            )

        if checkpointer is not None:
            initial = await timed(
                "checkpoint", asyncio.to_thread(checkpointer.initial, user_message_id)
            )
            if initial:
                await self._emit_checkpoint(initial, emit)

        messages = [
            Message(
                role="system",
                content=self._pinned_system_prompt(
                    session,
                    workspace,
                    model_ref,
                    profile.edit_format if profile else None,
                    trust_project_prompt=_trust_project_prompt(),
                ),
            )
        ]
        messages.extend(self.store.get_context_messages(session.id))
        if context.hooks is not None:
            session_hook = await timed(
                "hook",
                context.hooks.run(
                    "SessionStart",
                    {"session_id": session.id, "cwd": str(workspace), "model": model_ref},
                ),
            )
            if session_hook.context:
                messages.append(Message(role="system", content=session_hook.context))
        stored_memory = metadata.get("working_memory")
        if isinstance(stored_memory, dict):
            rendered_memory = render_working_memory(stored_memory)
            if rendered_memory:
                await self._runtime_notice(
                    session,
                    messages,
                    emit,
                    kind="working_memory",
                    content=rendered_memory,
                )
        if restored_todos:
            await self._runtime_notice(
                session,
                messages,
                emit,
                kind="restored_todos",
                content=_restored_todos_text(restored_todos),
            )
        sync_file_read_visibility(messages, context.file_states)

        async def apply_steering(notes: list[tuple[str, str]]) -> None:
            nonlocal memory_cue
            for message_id, content in notes:
                safe_content = redact_secrets(content)
                message = Message(role="user", content=content)
                self.store.append_message(session.id, message, message_id=message_id)
                self.store.append_trajectory(
                    session.id,
                    {
                        "type": "user",
                        "message_id": message_id,
                        "content": safe_content,
                        "delivery": "steering",
                    },
                )
                messages.append(message)
                memory_cue = memory_cue or bool(_MEMORY_CUE.search(content))
                await emit("steering.applied", {"message_id": message_id, "content": safe_content})

        tools = self._tool_specs(session.mode, ask_user)
        context.tool_names = [spec.name for spec in tools]
        self._record_prompt_tools(session, tools)
        steps = 0
        final_text = ""
        pending_calls: list[ToolCall] = []
        pending_assistant_id: str | None = None
        limit = (
            max_steps
            if max_steps is not None
            # getattr keeps an older daemon/config snapshot compatible with
            # this loop module during a partial preview upgrade.
            else (
                int(getattr(self.config.agent, "interactive_max_steps", 0) or 0)
                if extend_budget
                else self.config.agent.max_steps
            )
        )
        limit = limit if limit > 0 else None
        extension = max(1, self.config.agent.step_extension)
        ceiling = max(limit or 0, self.config.agent.max_steps_ceiling)
        successful_steps: deque[bool] = deque(maxlen=extension)
        signature_window: deque[str] = deque(maxlen=extension)
        window_has_file_change = False
        unproductive_steps = 0
        read_repeat = _ReadSignatureTracker()
        completion_nudges = 0
        stall_nudges = 0
        stall_limit = max(1, self.config.agent.stall_limit)
        stall_nudge_at = max(2, stall_limit // 2)
        exploration_nudge_first = max(10, stall_limit + 2)
        exploration_nudge_second = max(exploration_nudge_first + 10, stall_limit * 2 + 4)
        exploration_steps = 0
        exploration_nudge_stage = 0
        repeated_inspections = 0
        seen_inspection_paths: set[str] = set()
        evidence_tracker = _EvidenceTracker()
        compactions = 0
        compaction_no_progress = 0
        compaction_failures = 0
        reactive_compaction_attempted = False
        consecutive_provider_failures = 0
        escalated = False
        context_notices: set[int] = set()
        include_reasoning = self._replays_reasoning(model_ref, model_override)

        async def run_compaction(
            *, before_tokens: int, context_window: int | None, pruned: int
        ) -> tuple[list[Message], ContextState] | None:
            nonlocal compactions, compaction_no_progress, compaction_failures
            try:
                compacted_messages = await self._compact(
                    session,
                    messages,
                    context,
                    context_manager,
                    emit,
                    model_ref=model_ref,
                    task_budget=task_budget,
                )
            except TaskBudgetExceeded:
                raise
            except Exception:
                compaction_failures += 1
                return None
            compactions += 1
            sync_file_read_visibility(compacted_messages, context.file_states)
            new_state = context_manager.state(
                compacted_messages,
                system_prompt=compacted_messages[0].content or "",
                tools=tools,
                context_window=context_window,
                pruned=pruned,
                compacted=True,
                include_reasoning=include_reasoning,
            )
            if new_state.tokens < before_tokens:
                compaction_no_progress = 0
                compaction_failures = 0
            else:
                compaction_no_progress += 1
            return compacted_messages, new_state

        try:
            while True:
                if allowance_exhausted():
                    return await self._allowance_stop(
                        session, context, steps, emit, task_budget=task_budget
                    )
                if limit is not None and steps >= limit:
                    min_unique = max(1, min(extension, 50) // 5)
                    productive_window = window_has_file_change or (
                        len(set(signature_window)) >= min_unique
                    )
                    if (
                        extend_budget
                        and limit < ceiling
                        and any(successful_steps)
                        and productive_window
                    ):
                        previous_limit = limit
                        limit = min(ceiling, limit + extension)
                        successful_steps.clear()
                        signature_window.clear()
                        window_has_file_change = False
                        await emit(
                            "budget.extended",
                            {
                                "previous_limit": previous_limit,
                                "new_limit": limit,
                                "ceiling": ceiling,
                                "steps": steps,
                            },
                        )
                        continue
                    break
                notes = take_steering() if take_steering else []
                if notes:
                    await apply_steering(notes)
                    unproductive_steps = 0
                    read_repeat.reset()
                    evidence_tracker.reset()
                steps += 1
                step_id = f"step_{steps}"
                context_window = self._context_limit(model_ref, model_override)
                pruned = context_manager.prune(messages, context_window=context_window)
                sync_file_read_visibility(messages, context.file_states)
                state = context_manager.state(
                    messages,
                    system_prompt=messages[0].content or "",
                    tools=tools,
                    context_window=context_window,
                    pruned=pruned,
                    include_reasoning=include_reasoning,
                )
                if (
                    compactions < _MAX_AUTO_COMPACTIONS
                    and compaction_no_progress < _MAX_COMPACTION_NO_PROGRESS
                    and compaction_failures < _MAX_COMPACTION_FAILURES
                    and context_manager.should_compact(state.tokens, context_window)
                ):
                    compacted = await run_compaction(
                        before_tokens=state.tokens,
                        context_window=context_window,
                        pruned=pruned,
                    )
                    if compacted is not None:
                        messages, state = compacted
                evidence_tracker.set_live_tool_ids(messages)
                if allowance_exhausted():
                    return await self._allowance_stop(
                        session, context, steps, emit, task_budget=task_budget
                    )
                context_notice = self._context_notice_content(state.percent, context_notices)
                if context_notice is not None:
                    await self._runtime_notice(
                        session,
                        messages,
                        emit,
                        kind="context_threshold",
                        content=context_notice,
                    )

                assistant_id = f"msg_{uuid.uuid4().hex}"
                await emit(
                    "message.start",
                    {"message_id": assistant_id, "role": "assistant", "step_id": step_id},
                )

                async def provider_emit(
                    event: ProviderEvent,
                    _assistant_id: str = assistant_id,
                    _step_id: str = step_id,
                ) -> None:
                    if event.type == "text.delta" and event.text:
                        await emit(
                            "message.delta",
                            {
                                "message_id": _assistant_id,
                                "step_id": _step_id,
                                "text": event.text,
                            },
                        )
                    elif event.type == "reasoning.delta" and event.text:
                        await emit(
                            "reasoning.delta",
                            {
                                "message_id": _assistant_id,
                                "step_id": _step_id,
                                "text": event.text,
                            },
                        )
                    elif (
                        event.type == "usage"
                        and event.usage is not None
                        and task_budget is not None
                    ):
                        task_budget.observe_usage(event.usage)
                    elif event.type == "retry" and event.retry is not None:
                        await emit("provider.retry", event.retry.model_dump(mode="json"))
                    elif event.type == "reset":
                        await emit("message.reset", {"message_id": _assistant_id})

                outcome: StreamOutcome | None = None
                latency_ms = 0.0
                while outcome is None:
                    try:
                        provider_started = time.perf_counter()
                        outcome = await timed(
                            "model",
                            budgeted_stream(
                                task_budget,
                                partial(
                                    self.router.stream,
                                    role,
                                    messages=messages,
                                    tools=tools,
                                    session_id=session.id,
                                    emit=provider_emit,
                                    model_override=model_override,
                                    temperature=0.0,
                                    effort=effort,
                                ),
                            ),
                        )
                        latency_ms = (time.perf_counter() - provider_started) * 1000.0
                    except ProviderError as exc:
                        if (
                            not reactive_compaction_attempted
                            and compactions < _MAX_AUTO_COMPACTIONS
                            and is_context_length_error(exc)
                        ):
                            reactive_compaction_attempted = True
                            compacted = await run_compaction(
                                before_tokens=state.tokens,
                                context_window=context_window,
                                pruned=pruned,
                            )
                            if compacted is not None:
                                messages, state = compacted
                                await self._runtime_notice(
                                    session,
                                    messages,
                                    emit,
                                    kind="reactive_compaction",
                                    content=(
                                        "[runtime notice] The provider rejected the request "
                                        "because the context was too long. The transcript was "
                                        "compacted; retrying the request once."
                                    ),
                                )
                                continue
                        consecutive_provider_failures += 1
                        escalation = self.config.escalation
                        current_model = model_override or session.model or self.config.roles.main
                        if (
                            escalation.enabled
                            and not escalated
                            and escalation.model
                            and escalation.model != current_model
                            and consecutive_provider_failures >= escalation.after_failures
                        ):
                            escalated = True
                            consecutive_provider_failures = 0
                            model_override = escalation.model
                            await emit(
                                "escalation",
                                {
                                    "from": current_model,
                                    "to": escalation.model,
                                    "reason": exc.code,
                                    "failures": escalation.after_failures,
                                },
                            )
                            break
                        await emit(
                            "error",
                            {
                                "code": exc.code,
                                "message": str(exc),
                                "retryable": exc.retryable,
                                "details": {"status": exc.status},
                            },
                        )
                        await self._session_hooks(context, "SessionEnd", "error")
                        await self._session_hooks(context, "Stop", "error")
                        self._remember_error(
                            session.id,
                            exc.code or "provider_error",
                            str(exc),
                            retryable=exc.retryable,
                            steps=steps,
                        )
                        self.store.update_session(session.id, status="error")
                        await self._sync_todos(session, context, emit)
                        await self._persist_file_states(session, context)
                        await emit("run.end", {"reason": "error", "error": str(exc)})
                        return RunResult(
                            session_id=session.id,
                            text=final_text,
                            steps=steps,
                            usage=self.store.usage_totals(session.id),
                            error=str(exc),
                        )
                if outcome is None:
                    continue

                consecutive_provider_failures = 0
                # Provider call ids are untrusted and only provider-local.
                # Allocate durable, filesystem-safe identities before any event,
                # persistence, tool execution, or output offload uses them.
                outcome = outcome.model_copy(
                    update={
                        "tool_calls": [
                            call.model_copy(update={"id": f"call_{uuid.uuid4().hex}"})
                            for call in outcome.tool_calls
                        ]
                    }
                )
                self.store.update_session(session.id, model=f"{outcome.provider}/{outcome.model}")
                assistant_message = Message(
                    role="assistant",
                    content=outcome.text or None,
                    reasoning=outcome.reasoning or None,
                    tool_calls=outcome.tool_calls,
                    provider_items=outcome.provider_items,
                )
                self.store.append_message(session.id, assistant_message, message_id=assistant_id)
                # A cancellation between this append and the tool result append
                # would leave a dangling tool_calls message that every
                # OpenAI-compatible provider rejects on the next turn.
                pending_calls = list(outcome.tool_calls)
                pending_assistant_id = assistant_id
                self.store.record_usage(
                    session_id=session.id,
                    step_id=step_id,
                    provider=outcome.provider,
                    model=outcome.model,
                    usage=outcome.usage,
                )
                resolved_model = f"{outcome.provider}/{outcome.model}"
                context_window_now = self._context_limit(resolved_model, model_override)
                if outcome.usage.input_tokens > 0:
                    context_tokens = outcome.usage.input_tokens
                    context_estimated = False
                else:
                    context_tokens = state.tokens
                    context_estimated = True
                await self._emit_context(
                    emit,
                    resolved_model,
                    context_tokens,
                    estimated=context_estimated,
                    pruned=state.pruned,
                    compacted=state.compacted,
                    override=model_override,
                )
                context.context_tokens = context_tokens
                context.context_percent = (
                    round(min(100.0, context_tokens / context_window_now * 100.0), 2)
                    if context_window_now
                    else None
                )
                context.context_window = context_window_now
                context.allowance = self.store.usage_totals(session.id).allowance
                context.step = steps
                if self.config.trace.enabled:
                    self.store.record_trace(
                        session_id=session.id,
                        step_id=step_id,
                        provider=outcome.provider,
                        model=outcome.model,
                        latency_ms=latency_ms,
                        usage=outcome.usage,
                        tool_names=[call.name for call in outcome.tool_calls],
                        max_events=self.config.trace.max_events,
                    )
                self.store.append_trajectory(
                    session.id,
                    {
                        "type": "assistant",
                        "message_id": assistant_id,
                        "step_id": step_id,
                        "text": outcome.text,
                        "tool_calls": [call.model_dump() for call in outcome.tool_calls],
                        "usage": outcome.usage.model_dump(mode="json"),
                        "finish_reason": outcome.finish_reason,
                    },
                )
                await emit(
                    "message.end",
                    {
                        "message_id": assistant_id,
                        "step_id": step_id,
                        "finish_reason": outcome.finish_reason,
                    },
                )
                await emit(
                    "usage",
                    {
                        "step_id": step_id,
                        "model": f"{outcome.provider}/{outcome.model}",
                        **outcome.usage.model_dump(mode="json", exclude={"raw"}),
                        "session_allowance": self.store.usage_totals(session.id).allowance,
                    },
                )
                messages.append(assistant_message)
                final_text = outcome.text or final_text
                if allowance_exhausted():
                    return await self._allowance_stop(
                        session,
                        context,
                        steps,
                        emit,
                        pending_calls=outcome.tool_calls,
                        assistant_message_id=assistant_id,
                        task_budget=task_budget,
                    )

                waiting = steering_waiting() if steering_waiting is not None else False
                notes = take_steering() if steering_waiting is None and take_steering else []
                if waiting or notes:
                    # Complete the provider's tool-call protocol without dispatching
                    # calls proposed before the correction arrived.
                    for call in outcome.tool_calls:
                        await self._record_tool_call(
                            session,
                            call,
                            ToolResult.failure(SUPERSEDED_TOOL_MESSAGE),
                            0.0,
                            messages,
                            emit,
                            assistant_id,
                            context,
                            skipped=True,
                        )
                    pending_calls = []
                    pending_assistant_id = None
                    if notes:
                        await apply_steering(notes)
                    unproductive_steps = 0
                    read_repeat.reset()
                    evidence_tracker.reset()
                    continue

                if not outcome.tool_calls:
                    if session.mode == "plan":
                        plan_path = self._write_plan(workspace, final_text)
                        current = self.store.get_session(session.id)
                        metadata = dict(current.metadata) if current else {}
                        metadata["plan_path"] = str(plan_path)
                        metadata["plan_updated_at"] = datetime.now(UTC).isoformat()
                        self.store.update_session(session.id, metadata=metadata)
                        await emit(
                            "plan",
                            {
                                "path": str(plan_path),
                                "content": final_text[:8000],
                            },
                        )
                        return await self._complete(
                            session,
                            context,
                            final_text,
                            steps,
                            emit,
                            prompt=prompt,
                            messages=messages,
                        )

                    if self._should_handle_verify_failure(context):
                        if context.verify_repair_attempts < self.config.verify.max_repair_steps:
                            context.verify_repair_attempts += 1
                            await self._runtime_notice(
                                session,
                                messages,
                                emit,
                                kind="verifier_repair",
                                content=(
                                    "The verifier found a regression or could not finish a check. "
                                    "Fix regressions and rerun the affected verification. "
                                    "Report checks that could not run as unverified. "
                                    "Do not claim that verification passed.\n\n"
                                    + (
                                        context.verify_report.summary
                                        if context.verify_report
                                        else ""
                                    )
                                ),
                                event_type="verifier",
                                event_data={
                                    "status": "retry",
                                    "attempt": context.verify_repair_attempts,
                                    "summary": (
                                        context.verify_report.summary
                                        if context.verify_report
                                        else ""
                                    ),
                                },
                            )
                            continue
                        else:
                            summary = context.verify_report.summary if context.verify_report else ""
                            self._remember_error(
                                session.id,
                                "verification_failed",
                                summary
                                or "The verifier is still failing; the run did not claim success",
                                steps=steps,
                            )
                            await self._persist_file_states(session, context)
                            self.store.update_session(session.id, status="error")
                            await emit(
                                "error",
                                {
                                    "code": "verification_failed",
                                    "message": (
                                        "The verifier is still failing; the run did not claim "
                                        "success"
                                    ),
                                    "retryable": False,
                                    "details": {"summary": summary[:4000]},
                                },
                            )
                            await emit(
                                "run.end",
                                {
                                    "reason": "verification_failed",
                                    "error": "verification_failed",
                                },
                            )
                            return RunResult(
                                session_id=session.id,
                                text=final_text,
                                steps=steps,
                                usage=self.store.usage_totals(session.id),
                                error="verification_failed",
                            )

                    if self._should_handle_pre_existing(context, final_text):
                        context.verify_pre_existing_nudged = True
                        summary = context.verify_report.summary if context.verify_report else ""
                        await self._runtime_notice(
                            session,
                            messages,
                            emit,
                            kind="verifier_pre_existing",
                            content=(
                                "The verifier still reports checks that failed before "
                                "your edits. Do not claim that verification passed. Name "
                                "the failing checks and state that they are pre-existing "
                                "or unverified, then finish.\n\n" + summary
                            ),
                            event_type="verifier",
                            event_data={
                                "status": "retry",
                                "attempt": 1,
                                "summary": summary,
                            },
                        )
                        continue

                    nudge = self._completion_nudge(
                        context=context,
                        current_text=outcome.text or "",
                        memory_cue=memory_cue,
                    )
                    min_unique = max(1, min(extension, 50) // 5)
                    can_extend = (
                        limit is not None
                        and extend_budget
                        and limit < ceiling
                        and any(successful_steps)
                        and (window_has_file_change or len(set(signature_window)) >= min_unique)
                    )
                    can_continue = limit is None or steps < limit or can_extend
                    if (
                        nudge is not None
                        and can_continue
                        and completion_nudges < max(0, self.config.agent.max_completion_nudges)
                    ):
                        message, reason = nudge
                        completion_nudges += 1
                        unfinished = [
                            item.id
                            for item in context.todos
                            if item.status not in FINISHED_TODO_STATUSES
                        ]
                        await self._runtime_notice(
                            session,
                            messages,
                            emit,
                            kind="completion",
                            content=message,
                            event_type="completion.check",
                            event_data={
                                "status": "retry",
                                "reason": reason,
                                "attempt": completion_nudges,
                                "unfinished": unfinished,
                                "steps": steps,
                            },
                        )
                        continue

                    unfinished = [
                        item.id
                        for item in context.todos
                        if item.status not in FINISHED_TODO_STATUSES
                    ]
                    if unfinished:
                        await emit(
                            "completion.check",
                            {"status": "unfinished", "unfinished": unfinished},
                        )
                    return await self._complete(
                        session,
                        context,
                        final_text,
                        steps,
                        emit,
                        prompt=prompt,
                        messages=messages,
                    )

                step_signature = "|".join(
                    f"{call.name}:{json.dumps(call.arguments, sort_keys=True, default=str)}"
                    for call in outcome.tool_calls
                )
                results = await self._run_tool_batch(
                    session,
                    context,
                    outcome.tool_calls,
                    messages,
                    emit,
                    permission_resolver,
                    assistant_id,
                    steering_waiting,
                    task_budget=task_budget,
                    transform_result=evidence_tracker.deduplicate,
                )
                pending_calls = []
                pending_assistant_id = None
                step_succeeded = any(result.ok for result in results)
                step_changed_files = any(
                    (result.ok and call.name in FILE_CHANGE_TOOLS)
                    or (call.name == "task" and (result.data or {}).get("writable"))
                    for call, result in zip(outcome.tool_calls, results, strict=True)
                )
                read_signature = read_repeat.signature(
                    outcome.tool_calls,
                    step_signature,
                    results,
                    extend_budget=extend_budget,
                    tools=self.tools,
                )
                repeated_reads = read_repeat.repeated(read_signature, step_succeeded=step_succeeded)
                new_evidence = evidence_tracker.step_progress(
                    outcome.tool_calls,
                    results,
                    step_succeeded=step_succeeded,
                    step_changed_files=step_changed_files,
                )
                made_progress = step_succeeded and not repeated_reads and new_evidence
                successful_steps.append(made_progress)
                signature_window.append(step_signature)
                window_has_file_change = window_has_file_change or step_changed_files
                unproductive_steps = 0 if made_progress else unproductive_steps + 1
                exploration_steps, exploration_nudge_stage, repeated_inspections = (
                    _advance_exploration(
                        changed=step_changed_files,
                        calls=outcome.tool_calls,
                        steps=exploration_steps,
                        stage=exploration_nudge_stage,
                        repeats=repeated_inspections,
                        seen=seen_inspection_paths,
                    )
                )
                await self._persist_todos(session, context)
                await self._persist_file_states(session, context)
                await self._persist_working_memory(
                    session, context, prompt=prompt, messages=messages
                )

                if steering_waiting is not None and steering_waiting():
                    unproductive_steps = 0
                    exploration_steps = 0
                    exploration_nudge_stage = 0
                    repeated_inspections = 0
                    seen_inspection_paths.clear()
                    read_repeat.reset()
                    evidence_tracker.reset()

                stall_result = await self._handle_stall(
                    session,
                    context,
                    emit,
                    messages=messages,
                    enabled=extend_budget,
                    steps=steps,
                    unproductive_steps=unproductive_steps,
                    stall_limit=stall_limit,
                    final_text=final_text,
                    role=role,
                    model_override=model_override,
                    effort=effort,
                    prompt=prompt,
                    task_budget=task_budget,
                    can_finalize=evidence_tracker.has_evidence,
                )
                if stall_result is not None:
                    return stall_result

                exploration_nudge_stage = await self._exploration_after_step(
                    session,
                    messages,
                    emit,
                    enabled=extend_budget,
                    changed=step_changed_files,
                    steps=steps,
                    exploration_steps=exploration_steps,
                    repeated_inspections=repeated_inspections,
                    stage=exploration_nudge_stage,
                    first=exploration_nudge_first,
                    second=exploration_nudge_second,
                )

                stall_nudges = await self._maybe_stall_nudge(
                    session,
                    messages,
                    emit,
                    enabled=extend_budget,
                    unproductive_steps=unproductive_steps,
                    stall_nudge_at=stall_nudge_at,
                    stall_nudges=stall_nudges,
                    steps=steps,
                )

            await self._sync_todos(session, context, emit)
            await self._persist_file_states(session, context)
            await self._session_hooks(context, "SessionEnd", "max_steps")
            await self._session_hooks(context, "Stop", "max_steps")
            self.store.update_session(session.id, status="idle")
            await emit(
                "error",
                {
                    "code": "max_steps",
                    "message": (
                        f"Step limit reached ({steps} steps). The run did not finish; "
                        "continue with another message or raise the applicable budget "
                        "(agent.max_steps, agent.interactive_max_steps, or --max-steps)."
                    ),
                    "retryable": False,
                    "details": {"steps": steps, "limit": limit},
                },
            )
            await emit("run.end", {"reason": "max_steps"})
            return RunResult(
                session_id=session.id,
                text=final_text,
                steps=steps,
                usage=self.store.usage_totals(session.id),
                error="max_steps",
            )
        except asyncio.CancelledError:
            await self._settle_cancelled_calls(
                session, context, messages, emit, pending_assistant_id, pending_calls
            )
            self.store.update_session(session.id, status="idle")
            await self._sync_todos(session, context, emit)
            await self._persist_file_states(session, context)
            self.store.append_trajectory(session.id, {"type": "cancelled"})
            await emit("run.end", {"reason": "aborted"})
            await self._session_hooks(context, "SessionEnd", "aborted")
            await self._session_hooks(context, "Stop", "aborted")
            raise
        except Exception as exc:  # keep the session consistent on unexpected errors
            return await self._finish_run_error(
                session, context, steps, emit, exc, final_text, task_budget
            )

    async def _settle_cancelled_calls(
        self,
        session: Session,
        context: ToolContext,
        messages: list[Message],
        emit: EventSink,
        assistant_message_id: str | None,
        calls: list[ToolCall],
    ) -> None:
        """Close the tool-call protocol for calls interrupted by cancellation.

        Providers reject an assistant message whose tool calls have no matching
        tool result. Persist a cancellation result for every call that did not
        reach ``_record_tool_call`` so the session can be resumed safely.
        """

        if not calls:
            return
        recorded = {
            message.tool_call_id
            for message in messages
            if message.role == "tool" and message.tool_call_id
        }
        for call in calls:
            if call.id in recorded:
                continue
            await self._record_tool_call(
                session,
                call,
                ToolResult.failure(CANCELLED_TOOL_MESSAGE),
                0.0,
                messages,
                emit,
                assistant_message_id or "",
                context,
                cancelled=True,
            )

    async def _finish_run_error(
        self,
        session: Session,
        context: ToolContext,
        steps: int,
        emit: EventSink,
        error: Exception,
        text: str,
        task_budget: TaskBudget | None,
    ) -> RunResult:
        if isinstance(error, TaskBudgetExceeded):
            return await self._allowance_stop(
                session, context, steps, emit, task_budget=task_budget
            )
        await self._session_hooks(context, "SessionEnd", "error")
        await self._session_hooks(context, "Stop", "error")
        self._remember_error(session.id, "internal_error", str(error), steps=steps)
        self.store.update_session(session.id, status="error")
        await self._sync_todos(session, context, emit)
        await self._persist_file_states(session, context)
        await emit("error", {"code": "internal_error", "message": str(error), "retryable": False})
        await emit("run.end", {"reason": "error", "error": str(error)})
        return RunResult(
            session_id=session.id,
            text=text,
            steps=steps,
            usage=self.store.usage_totals(session.id),
            error=str(error),
        )

    @staticmethod
    def _prompt_observability_metadata(key: str, mode: str, bundle: PromptBundle) -> dict[str, Any]:
        return {
            "prompt_key": key,
            "prompt_hash": bundle.hash,
            "mode": mode,
            "sections": [
                {
                    "name": section.name,
                    "source": section.source,
                    "chars": len(section.content),
                    "tokens": estimate_tokens(section.content),
                }
                for section in bundle.sections
            ],
        }

    def _record_prompt_tools(self, session: Session, specs: list[ToolSpec]) -> None:
        current = self.store.get_session(session.id)
        if current is None:
            return
        metadata = dict(current.metadata)
        observability = metadata.get("prompt_observability")
        if not isinstance(observability, dict):
            return
        entries = [
            {
                "name": spec.name,
                "tokens": estimate_tokens(
                    json.dumps(
                        spec.model_dump(mode="json"),
                        ensure_ascii=False,
                        separators=(",", ":"),
                    )
                ),
            }
            for spec in specs
        ]
        updated = dict(observability)
        updated["tools"] = entries
        updated["tool_names"] = [entry["name"] for entry in entries]
        updated["tool_tokens"] = sum(int(entry["tokens"]) for entry in entries)
        updated["tool_count"] = len(entries)
        metadata["prompt_observability"] = updated
        self.store.update_session(session.id, metadata=metadata)

    def _pinned_system_prompt(
        self,
        session: Session,
        workspace: Path,
        model_ref: str | None,
        edit_format: str | None,
        *,
        trust_project_prompt: bool = False,
    ) -> str:
        current = self.store.get_session(session.id)
        metadata = dict(current.metadata) if current else {}
        omit_project_instructions = bool(metadata.get("omit_project_instructions", False))
        saved = metadata.get("pinned_system_prompts")
        prompts = dict(saved) if isinstance(saved, dict) else {}
        key = json.dumps(
            [
                model_ref,
                session.mode,
                edit_format,
                trust_project_prompt,
                omit_project_instructions,
            ]
        )
        migrated_legacy_keys = False
        if not omit_project_instructions:
            legacy_modes = ["build", "plan"]
            if session.mode not in legacy_modes:
                legacy_modes.append(session.mode)
            for mode in legacy_modes:
                legacy_mode_key = json.dumps([model_ref, mode, edit_format, trust_project_prompt])
                mode_key = json.dumps([model_ref, mode, edit_format, trust_project_prompt, False])
                if mode_key not in prompts and isinstance(prompts.get(legacy_mode_key), str):
                    prompts[mode_key] = prompts[legacy_mode_key]
                    prompts.pop(legacy_mode_key, None)
                    migrated_legacy_keys = True
            if migrated_legacy_keys:
                metadata["pinned_system_prompts"] = prompts
        existing_observability = metadata.get("prompt_observability")
        has_current_observability = (
            isinstance(existing_observability, dict)
            and existing_observability.get("prompt_key") == key
            and isinstance(existing_observability.get("sections"), list)
        )

        def build(mode: str) -> PromptBundle:
            return build_prompt_bundle(
                workspace,
                model_ref,
                mode=mode,
                edit_format=edit_format,
                trust_project_prompt=trust_project_prompt,
                omit_project_instructions=omit_project_instructions,
            )

        if isinstance(prompts.get(key), str):
            if not has_current_observability:
                mode = session.mode or "build"
                metadata["prompt_observability"] = self._prompt_observability_metadata(
                    key, mode, build(mode)
                )
                self.store.update_session(session.id, metadata=metadata)
            elif migrated_legacy_keys:
                self.store.update_session(session.id, metadata=metadata)
            return prompts[key]
        # Render both modes together so a later plan/build switch does not
        # accidentally activate a promoted prompt in an existing session.
        selected: PromptBundle | None = None
        for mode in ("build", "plan"):
            mode_key = json.dumps(
                [
                    model_ref,
                    mode,
                    edit_format,
                    trust_project_prompt,
                    omit_project_instructions,
                ]
            )
            if mode_key not in prompts:
                bundle = build(mode)
                prompts[mode_key] = redact_secrets(bundle.text)
                if mode_key == key:
                    selected = bundle
        if selected is None:
            mode = session.mode or "build"
            selected = build(mode)
            prompts[key] = redact_secrets(selected.text)
        metadata["pinned_system_prompts"] = prompts
        metadata["prompt_observability"] = self._prompt_observability_metadata(
            key, session.mode or "build", selected
        )
        self.store.update_session(session.id, metadata=metadata)
        return prompts[key]

    async def _allowance_stop(
        self,
        session: Session,
        context: ToolContext,
        steps: int,
        emit: EventSink,
        *,
        pending_calls: list[ToolCall] | None = None,
        assistant_message_id: str | None = None,
        task_budget: TaskBudget | None = None,
    ) -> RunResult:
        # Complete the tool-call protocol even though no tool may execute after
        # the charged response reaches the cap. This also permits safe resume.
        task_cap_reached = task_budget is not None and task_budget.exhausted
        reason = (
            task_budget.stop_message
            if task_budget is not None and task_cap_reached
            else "Allowance limit reached; remaining tool calls were not executed."
        )
        code = "task_budget_exceeded" if task_cap_reached else "allowance_exceeded"
        for call in pending_calls or []:
            result = ToolResult.failure(reason)
            self.store.record_tool_call(
                session_id=session.id,
                tool_call_id=call.id,
                message_id=assistant_message_id,
                name=call.name,
                arguments=call.arguments,
                result=result.model_dump(mode="json", exclude={"attachments"}),
                status="skipped",
            )
            self.store.append_message(
                session.id, Message(role="tool", content=reason, tool_call_id=call.id)
            )
            self.store.append_trajectory(
                session.id,
                {
                    "type": "tool",
                    "tool_call_id": call.id,
                    "name": call.name,
                    "result": result.model_dump(mode="json", exclude={"attachments"}),
                },
            )
            await emit(
                "tool.end",
                {
                    "message_id": assistant_message_id,
                    "tool_call_id": call.id,
                    "name": call.name,
                    "status": "skipped",
                    "error": reason,
                    "output": reason,
                },
            )
        await self._sync_todos(session, context, emit)
        await self._persist_file_states(session, context)
        await self._session_hooks(context, "SessionEnd", code)
        await self._session_hooks(context, "Stop", code)
        self._remember_error(session.id, code, reason, steps=steps)
        self.store.update_session(session.id, status="error")
        await emit("error", {"code": code, "message": reason, "retryable": False})
        await emit("run.end", {"reason": code, "error": code})
        return RunResult(
            session_id=session.id,
            steps=steps,
            usage=self.store.usage_totals(session.id),
            error=code,
        )

    def _remember_error(
        self,
        session_id: str,
        code: str,
        message: str,
        *,
        retryable: bool = False,
        steps: int = 0,
    ) -> None:
        current = self.store.get_session(session_id)
        metadata = dict(current.metadata) if current else {}
        metadata["last_run_error"] = {
            "code": code,
            "message": str(message)[:2000],
            "retryable": bool(retryable),
            "steps": steps,
            "at": datetime.now(UTC).isoformat(),
        }
        self.store.update_session(session_id, metadata=metadata)
        self.store.append_trajectory(
            session_id,
            {
                "type": "error",
                "code": code,
                "message": str(message)[:2000],
                "retryable": bool(retryable),
                "steps": steps,
            },
        )

    async def _session_hooks(self, context: ToolContext, event: str, reason: str) -> None:
        if context.hooks is None:
            return
        await timed(
            "hook",
            context.hooks.run(
                event,
                {"session_id": context.session_id, "cwd": str(context.workspace), "reason": reason},
            ),
        )

    async def _complete(
        self,
        session: Session,
        context: ToolContext,
        final_text: str,
        steps: int,
        emit: EventSink,
        *,
        prompt: str | None = None,
        messages: list[Message] | None = None,
    ) -> RunResult:
        if isinstance(context.hooks, HookManager) and any(
            hook.event in {"SessionEnd", "Stop"} for hook in context.hooks.hooks
        ):
            await emit("status", {"state": "running", "phase": "finishing_hooks"})
        await self._session_hooks(context, "SessionEnd", "completed")
        await self._session_hooks(context, "Stop", "completed")
        self.store.update_session(session.id, status="idle")
        # Do not silently promote an item still marked in_progress. Unfinished
        # work must remain visible in the todo list for the next turn.
        await self._sync_todos(session, context, emit)
        await self._persist_file_states(session, context)
        await self._persist_working_memory(session, context, prompt=prompt, messages=messages)
        await emit("status", {"state": "idle"})
        await emit("run.end", {"reason": "completed"})
        return RunResult(
            session_id=session.id,
            text=final_text,
            steps=steps,
            usage=self.store.usage_totals(session.id),
        )

    async def _compact(
        self,
        session: Session,
        messages: list[Message],
        context: ToolContext,
        context_manager: ContextManager,
        emit: EventSink,
        *,
        model_ref: str | None,
        task_budget: TaskBudget | None = None,
    ) -> list[Message]:
        current = self.store.get_session(session.id)
        previous = ""
        if current is not None:
            previous = str((current.metadata or {}).get("context_summary") or "").strip()
        todo_text = _todos_text(context.todos)
        working_memory_data = await self._persist_working_memory(
            session, context, messages=messages
        )
        working_memory = render_working_memory(working_memory_data)
        verification_text = context.verify_report.summary if context.verify_report else ""
        fast_stream: FastCompactor | None = None
        if self.config.roles.fast:

            async def _fast_stream(prompt_messages: list[Message]) -> StreamOutcome:
                return await timed(
                    "model",
                    budgeted_stream(
                        task_budget,
                        lambda: self.router.stream(
                            "fast",
                            messages=prompt_messages,
                            tools=[],
                            session_id=session.id,
                            emit=partial(_budget_emit, task_budget),
                            temperature=0.0,
                            max_tokens=1200,
                        ),
                    ),
                )

            fast_stream = _fast_stream
        result = await compact_messages(
            messages=messages[1:],
            todo_text=todo_text,
            previous_summary=previous,
            working_memory=working_memory,
            max_chars=self.config.context.summary_max_chars,
            working_memory_data=working_memory_data,
            verification_text=verification_text,
            fast_stream=fast_stream,
        )
        summary = result.summary
        through = self.store.max_message_seq(session.id)
        self.store.set_context_summary(session.id, summary, through)
        system_message = messages[0]
        compacted = context_manager.apply_summary(messages[1:], summary)
        merged = [system_message, *compacted]
        await emit(
            "context.compact",
            {
                "through_seq": through,
                "summary": summary[:4000],
                "source": result.source,
                "missing_sections": result.missing_sections,
                "tokens": context_manager.state(
                    merged,
                    system_prompt=system_message.content or "",
                    tools=[],
                    context_window=None,
                ).tokens,
            },
        )
        usage = result.usage
        if _has_compaction_usage(usage):
            self.store.record_usage(
                session_id=session.id,
                step_id="compact",
                provider=None,
                model=model_ref,
                usage=usage,
            )
            await emit(
                "usage",
                {
                    "step_id": "compact",
                    "model": model_ref,
                    **usage.model_dump(mode="json", exclude={"raw"}),
                    "session_allowance": self.store.usage_totals(session.id).allowance,
                },
            )
        return merged

    def _write_plan(self, workspace: Path, text: str) -> Path:
        path = workspace / ".siwah" / "plan.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        body = (
            "# Plan\n\n"
            "<!-- Generated by siwah. Edit this file, then switch to build mode and "
            "run /execute-plan. -->\n\n"
            f"{text.strip()}\n"
        )
        temporary = path.with_suffix(".tmp")
        temporary.write_text(body, encoding="utf-8")
        temporary.replace(path)
        return path

    async def _emit_checkpoint(self, checkpoint_id: str, emit: EventSink) -> None:
        record = self.store.get_checkpoint(checkpoint_id)
        if record:
            await emit(
                "checkpoint",
                {
                    "id": record["id"],
                    "label": record.get("label"),
                    "commit": record.get("commit_hash"),
                    "created_at": record.get("created_at"),
                },
            )

    async def _run_tool_batch(
        self,
        session: Session,
        context: _LoopToolContext,
        calls: list[ToolCall],
        messages: list[Message],
        emit: EventSink,
        permission_resolver: PermissionResolver | None,
        assistant_message_id: str,
        steering_waiting: Callable[[], bool] | None,
        *,
        task_budget: TaskBudget | None = None,
        transform_result: Callable[[ToolCall, ToolResult], ToolResult] | None = None,
    ) -> list[ToolResult]:
        hooks = context.hooks
        can_parallelize = hooks is None or (
            isinstance(hooks, HookManager)
            and not any(hook.event in {"PreToolUse", "PostToolUse"} for hook in hooks.hooks)
        )

        def parallel_read(call: ToolCall) -> bool:
            if not can_parallelize:
                return False
            tool = self.tools.get(call.name)
            return tool is not None and tool.is_concurrency_safe(call.arguments)

        # The CLI and TUI present one permission dialog at a time.
        approval_lock = asyncio.Lock()

        results: list[ToolResult] = []

        def stop_reason() -> str | None:
            if task_budget is not None and task_budget.exhausted:
                return task_budget.stop_message
            if steering_waiting is not None and steering_waiting():
                return SUPERSEDED_TOOL_MESSAGE
            return None

        async def skip_remaining(reason: str, *, verify_pending: bool = False) -> list[ToolResult]:
            detail = reason
            if verify_pending and self.config.verify.auto and context.verifier is not None:
                detail += "\n\n" + await self._verify_tool_changes(context, emit)
            for call in calls[len(results) :]:
                result = ToolResult.failure(detail)
                detail = reason
                await self._record_tool_call(
                    session,
                    call,
                    result,
                    0.0,
                    messages,
                    emit,
                    assistant_message_id,
                    context,
                    skipped=True,
                )
                results.append(result)
            return results

        for is_read, group in groupby(calls, key=parallel_read):
            batch = list(group)
            if is_read and len(batch) > 1:
                for offset in range(0, len(batch), _MAX_PARALLEL_READS):
                    if detail := stop_reason():
                        return await skip_remaining(detail)
                    chunk = batch[offset : offset + _MAX_PARALLEL_READS]
                    read_contexts = [
                        replace(
                            context,
                            read_hashes={},
                            file_states=FileStateCache.load(context.file_states),
                        )
                        for _ in chunk
                    ]
                    async with asyncio.TaskGroup() as workers:
                        tasks = [
                            workers.create_task(
                                self._execute_tool_call(
                                    session=session,
                                    context=read_context,
                                    call=call,
                                    emit=emit,
                                    permission_resolver=permission_resolver,
                                    assistant_message_id=assistant_message_id,
                                    approval_lock=approval_lock,
                                )
                            )
                            for call, read_context in zip(chunk, read_contexts, strict=True)
                        ]
                    for call, task, read_context in zip(chunk, tasks, read_contexts, strict=True):
                        result, ms = task.result()
                        if transform_result is not None:
                            result = transform_result(call, result)
                        context.read_hashes.update(read_context.read_hashes)
                        context.file_states.merge(read_context.file_states)
                        await self._record_tool_call(
                            session, call, result, ms, messages, emit, assistant_message_id, context
                        )
                        results.append(result)
                continue
            pending = False
            for index, call in enumerate(batch):
                if detail := stop_reason():
                    return await skip_remaining(detail, verify_pending=pending)
                defer = (
                    call.name in FILE_CHANGE_TOOLS
                    and index + 1 < len(batch)
                    and batch[index + 1].name in FILE_CHANGE_TOOLS
                )
                result, ms = await self._execute_tool_call(
                    session=session,
                    context=context,
                    call=call,
                    emit=emit,
                    permission_resolver=permission_resolver,
                    assistant_message_id=assistant_message_id,
                    defer_verification=defer,
                    pending_file_verification=pending,
                )
                if transform_result is not None:
                    result = transform_result(call, result)
                pending = defer and (pending or result.ok)
                await self._record_tool_call(
                    session, call, result, ms, messages, emit, assistant_message_id, context
                )
                results.append(result)
        return results

    async def _execute_tool_call(
        self,
        *,
        session: Session,
        context: _LoopToolContext,
        call: ToolCall,
        emit: EventSink,
        permission_resolver: PermissionResolver | None,
        assistant_message_id: str,
        defer_verification: bool = False,
        pending_file_verification: bool = False,
        approval_lock: asyncio.Lock | None = None,
    ) -> tuple[ToolResult, float]:
        started = time.perf_counter()
        await emit(
            "tool.start",
            {
                "message_id": assistant_message_id,
                "tool_call_id": call.id,
                "name": call.name,
                "arguments_summary": _arguments_summary(call.name, call.arguments),
            },
        )
        if session.mode == "plan" and (
            (tool := self.tools.get(call.name)) is None or not tool.plan_mode
        ):
            result = ToolResult.failure(
                f"Tool {call.name} is unavailable in plan mode; switch to build mode first."
            )
        elif not call.arguments_valid:
            result = ToolResult.failure(
                "Invalid tool-call JSON arguments. Re-emit the tool call with valid JSON."
            )
        else:

            async def prompt_approval(request: PermissionRequest) -> Approval:
                request_id = f"perm_{uuid.uuid4().hex}"
                await emit(
                    "permission.request",
                    {
                        "request_id": request_id,
                        "tool_call_id": call.id,
                        "tool": request.tool,
                        "kind": request.kind,
                        "preview": request.preview,
                        "patterns": request.patterns,
                        "choices": ["once", "session", "always", "deny"],
                    },
                )
                if permission_resolver is None:
                    approval = Approval(decision="deny", reason="No approver available")
                else:
                    try:
                        approval = await timed(
                            "permission", permission_resolver(request, request_id)
                        )
                    except asyncio.CancelledError:
                        # Close the prompt in the public stream before the loop
                        # publishes run.end. The approval future is gone.
                        await emit(
                            "permission.resolved",
                            {
                                "request_id": request_id,
                                "decision": "deny",
                                "reason": "Run cancelled",
                            },
                        )
                        raise
                await emit(
                    "permission.resolved",
                    {
                        "request_id": request_id,
                        "decision": approval.decision,
                        "reason": approval.reason,
                    },
                )
                return approval

            async def approver(request: PermissionRequest) -> Approval:
                if approval_lock is None:
                    return await prompt_approval(request)
                async with approval_lock:
                    decision = context.policy.check(request)
                    if decision == "allow":
                        return Approval(decision="once")
                    if decision == "deny":
                        return Approval(decision="deny", reason="Permission denied by policy")
                    return await prompt_approval(request)

            context.approver = approver
            context.tool_call_id = call.id

            async def before_mutation(request: PermissionRequest) -> None:
                if request.tool != call.name:
                    return
                if (
                    request.kind == "bash"
                    and call.name == "bash"
                    and context.checkpointer is not None
                    and is_risky_command(request.command or "")
                ):
                    checkpoint_id = await timed(
                        "checkpoint",
                        asyncio.to_thread(
                            context.checkpointer.snapshot, "before risky bash", allow_empty=True
                        ),
                    )
                    if checkpoint_id:
                        await self._emit_checkpoint(checkpoint_id, emit)
                if (
                    self.config.verify.auto
                    and request.kind == "write"
                    and call.name in FILE_CHANGE_TOOLS | {"task"}
                    and context.verifier is not None
                    and context.verify_baseline is None
                ):
                    await emit("verifier", {"status": "baseline"})
                    context.verify_baseline = await timed("verifier", context.verifier.run())

            pre_hook = None
            if context.hooks is not None:
                pre_hook = await timed(
                    "hook",
                    context.hooks.run(
                        "PreToolUse",
                        {
                            "session_id": session.id,
                            "tool": call.name,
                            "arguments": call.arguments,
                            "cwd": str(context.workspace),
                        },
                    ),
                )
            if pre_hook is not None and pre_hook.allow is False:
                result = ToolResult.failure(pre_hook.reason or "Denied by PreToolUse hook")
            else:
                context.before_mutation = before_mutation
                try:
                    result = await timed(
                        "tool", self.tools.execute(call.name, context, call.arguments)
                    )
                finally:
                    context.before_mutation = None
            if context.hooks is not None:
                hook_result = await timed(
                    "hook",
                    context.hooks.run(
                        "PostToolUse",
                        {
                            "session_id": session.id,
                            "tool": call.name,
                            "arguments": call.arguments,
                            "ok": result.ok,
                            "output": result.output[:4_000],
                        },
                    ),
                )
                if hook_result.context:
                    result = result.model_copy(
                        update={"output": result.output + "\n\n" + hook_result.context}
                    )
        if (
            self.config.verify.auto
            and context.verifier is not None
            and not defer_verification
            and (
                pending_file_verification
                or (call.name in FILE_CHANGE_TOOLS and result.ok)
                or (call.name == "task" and (result.data or {}).get("writable"))
            )
        ):
            summary = await self._verify_tool_changes(context, emit)
            result = result.model_copy(update={"output": result.output + "\n\n" + summary})
        if (
            call.arguments_valid
            and session.mode != "plan"
            and context.checkpointer is not None
            and call.name in FILE_CHANGE_TOOLS | {"bash", "task"}
        ):
            checkpoint_id = await timed(
                "checkpoint",
                asyncio.to_thread(context.checkpointer.snapshot, f"{call.name}:{call.id}"),
            )
            if checkpoint_id:
                await self._emit_checkpoint(checkpoint_id, emit)

        if call.name == "memory_write" and result.ok:
            context.memory_writes += 1
        return result, round((time.perf_counter() - started) * 1000, 2)

    async def _verify_tool_changes(self, context: _LoopToolContext, emit: EventSink) -> str:
        assert context.verifier is not None
        await emit("verifier", {"status": "running"})
        report: VerifyReport = await timed("verifier", context.verifier.run())
        failures = report.new_failures(context.verify_baseline)
        outcome = evaluate_verification(report, context.verify_baseline)
        summary = outcome.summary
        context.verify_report = report.model_copy(update={"summary": summary})
        context.verify_failed = outcome.failed
        context.verify_pre_existing = outcome.pre_existing
        self.store.append_trajectory(
            context.session_id,
            {"type": "verification", "verdict": outcome.verdict, "summary": summary[:2000]},
        )
        await emit(
            "verifier",
            {
                "status": report.status,
                "verdict": outcome.verdict,
                "summary": summary[:6000],
                "new_failures": [item.name for item in failures],
            },
        )
        return summary

    async def _record_tool_call(
        self,
        session: Session,
        call: ToolCall,
        result: ToolResult,
        duration_ms: float,
        messages: list[Message],
        emit: EventSink,
        assistant_message_id: str,
        context: ToolContext,
        *,
        skipped: bool = False,
        cancelled: bool = False,
    ) -> None:
        status = (
            "cancelled" if cancelled else "skipped" if skipped else "ok" if result.ok else "error"
        )
        self.store.record_tool_call(
            session_id=session.id,
            tool_call_id=call.id,
            message_id=assistant_message_id,
            name=call.name,
            arguments=call.arguments,
            result=result.model_dump(mode="json", exclude={"attachments"}),
            status=status,
            duration_ms=duration_ms,
        )
        self.store.append_trajectory(
            session.id,
            {
                "type": "tool",
                "tool_call_id": call.id,
                "name": call.name,
                "arguments": call.arguments,
                "result": result.model_dump(mode="json", exclude={"attachments"}),
                "duration_ms": duration_ms,
            },
        )
        content = result.output
        if not result.ok and result.error and result.error not in content:
            content = f"{content}\n\n[error] {result.error}".strip()
        diagnostics = await _post_edit_diagnostics(context, call, result)
        if diagnostics:
            content = f"{content}\n\n{diagnostics}".strip()
        data = result.data if isinstance(result.data, dict) else {}
        limit = min(context.agent_config.tool_output_limit, MAX_INLINE_TOOL_OUTPUT_CHARS)
        if len(content) > limit:
            if call.name == "tool_output":
                content = content[:limit]
            else:
                handle = str(data.get("handle") or call.id)
                if not data.get("handle") and context.session_id:
                    write_tool_output(context.session_id, handle, content)
                    data = {**data, "handle": handle}
                content = bound_offloaded_preview(content, limit, handle)
        tool_message = Message(role="tool", content=redact_secrets(content), tool_call_id=call.id)
        self.store.append_message(session.id, tool_message)
        messages.append(tool_message)
        if result.attachments:
            attachment_message = Message(
                role="user",
                content=f"[{call.name}] attached media for {call.id}",
                attachments=result.attachments,
            )
            self.store.append_message(session.id, attachment_message)
            messages.append(attachment_message)
        full_output = data.get("full_output") if isinstance(data, dict) else None
        output_for_client = full_output if isinstance(full_output, str) else result.output
        await emit(
            "tool.end",
            {
                "message_id": assistant_message_id,
                "tool_call_id": call.id,
                "name": call.name,
                "status": status,
                **(
                    {"arguments_summary": _arguments_summary(call.name, call.arguments)}
                    if skipped or cancelled
                    else {}
                ),
                "duration_ms": duration_ms,
                "output": output_for_client,
                "output_summary": result.output[:2000],
                "output_handle": data.get("handle") if isinstance(data, dict) else None,
                "edited": bool(data.get("edited")) if isinstance(data, dict) else False,
                "error": result.error,
                "error_kind": result.error_kind,
            },
        )
        if call.name == "todo":
            await emit(
                "todo.update",
                {"items": [item.model_dump(mode="json") for item in context.todos]},
            )
        if call.name in FILE_CHANGE_TOOLS and result.ok:
            patch = data.get("diff") if isinstance(data, dict) else None
            if (not isinstance(patch, str) or not patch) and call.name == "edit_file":
                old = str(call.arguments.get("old_string", ""))
                new = str(call.arguments.get("new_string", ""))
                path = str(call.arguments.get("path", ""))
                patch = edit_diff(path, old, new)
            # write_file of a new (or unchanged) file has no patch. Synthesizing
            # one from empty old/new strings produced a bogus empty +/- card.
            if isinstance(patch, str) and patch:
                await emit(
                    "diff",
                    {
                        "path": str(call.arguments.get("path", "")),
                        "patch": patch,
                        "view_hint": "auto",
                    },
                )

    def _load_todos(self, session: Session) -> list[TodoItem]:
        current = self.store.get_session(session.id)
        raw = (current.metadata or {}).get("todos") if current else None
        if not isinstance(raw, list):
            return []
        todos: list[TodoItem] = []
        for index, item in enumerate(raw):
            if not isinstance(item, dict):
                continue
            content = str(item.get("content") or "").strip()
            if not content:
                continue
            status = str(item.get("status") or "pending")
            if status not in {"pending", "in_progress", "done", "blocked"}:
                status = "pending"
            todos.append(
                TodoItem(
                    id=str(item.get("id") or index + 1),
                    content=content,
                    status=status,
                )
            )
        return todos

    @staticmethod
    def _todos_payload(todos: list[TodoItem]) -> list[dict[str, Any]]:
        return [item.model_dump(mode="json") for item in todos]

    async def _sync_todos(self, session: Session, context: ToolContext, emit: EventSink) -> None:
        current = self.store.get_session(session.id)
        metadata = dict(current.metadata) if current else {}
        metadata["todos"] = self._todos_payload(context.todos)
        self.store.update_session(session.id, metadata=metadata)
        await emit("todo.update", {"items": metadata["todos"]})

    async def _persist_todos(self, session: Session, context: ToolContext) -> None:
        current = self.store.get_session(session.id)
        metadata = dict(current.metadata) if current else {}
        metadata["todos"] = self._todos_payload(context.todos)
        self.store.update_session(session.id, metadata=metadata)

    async def _persist_file_states(self, session: Session, context: ToolContext) -> None:
        current = self.store.get_session(session.id)
        metadata = dict(current.metadata) if current else {}
        metadata["file_states"] = context.file_states.to_metadata()
        self.store.update_session(session.id, metadata=metadata)

    async def _persist_working_memory(
        self,
        session: Session,
        context: ToolContext,
        *,
        prompt: str | None = None,
        messages: list[Message] | None = None,
    ) -> dict[str, Any]:
        current = self.store.get_session(session.id)
        metadata = dict(current.metadata) if current else {}
        previous = metadata.get("working_memory")
        source_messages = messages if messages is not None else self.store.get_messages(session.id)
        data = derive_working_memory(
            previous=previous if isinstance(previous, dict) else None,
            prompt=prompt,
            messages=source_messages,
            todos=context.todos,
            verify_report=context.verify_report,
        )
        metadata["working_memory"] = data
        self.store.update_session(session.id, metadata=metadata)
        return data

    async def _handle_stall(
        self,
        session: Session,
        context: ToolContext,
        emit: EventSink,
        *,
        messages: list[Message],
        enabled: bool,
        steps: int,
        unproductive_steps: int,
        stall_limit: int,
        final_text: str,
        role: str,
        model_override: str | None,
        effort: str | None,
        prompt: str | None,
        task_budget: TaskBudget | None,
        can_finalize: bool,
    ) -> RunResult | None:
        if not enabled or unproductive_steps < stall_limit:
            return None
        if can_finalize:
            finalized = await self._finalize_stalled_run(
                session,
                context,
                messages,
                emit,
                role=role,
                model_override=model_override,
                effort=effort,
                prompt=prompt,
                task_budget=task_budget,
                steps=steps,
                unproductive_steps=unproductive_steps,
            )
            if finalized is not None:
                return finalized
        await self._sync_todos(session, context, emit)
        await self._persist_file_states(session, context)
        await self._session_hooks(context, "SessionEnd", "stalled")
        await self._session_hooks(context, "Stop", "stalled")
        self.store.update_session(session.id, status="idle")
        await emit(
            "error",
            {
                "code": "stalled",
                "message": (
                    f"No new tool results for {unproductive_steps} consecutive "
                    "steps; stopping to avoid wasting the budget. Change the "
                    "approach or raise agent.stall_limit."
                ),
                "retryable": False,
            },
        )
        await emit("run.end", {"reason": "stalled"})
        return RunResult(
            session_id=session.id,
            text=final_text,
            steps=steps,
            usage=self.store.usage_totals(session.id),
            error="stalled",
        )

    async def _finalize_stalled_run(
        self,
        session: Session,
        context: ToolContext,
        messages: list[Message],
        emit: EventSink,
        *,
        role: str,
        model_override: str | None,
        effort: str | None,
        prompt: str | None,
        task_budget: TaskBudget | None,
        steps: int,
        unproductive_steps: int,
    ) -> RunResult | None:
        final_steps = steps + 1
        step_id = f"step_{final_steps}"
        await self._runtime_notice(
            session,
            messages,
            emit,
            kind="stall_finalize",
            content=(
                f"No new evidence was added for {unproductive_steps} consecutive steps. "
                "Tools are disabled for this final response. Do not request tools; return "
                "your final answer or report now using the evidence already gathered, and "
                "state any gaps or unverified items plainly."
            ),
            event_type="completion.check",
            event_data={
                "status": "stall_finalize",
                "steps": steps,
                "unproductive_steps": unproductive_steps,
            },
        )
        assistant_id = f"msg_{uuid.uuid4().hex}"
        await emit(
            "message.start",
            {"message_id": assistant_id, "role": "assistant", "step_id": step_id},
        )

        async def provider_emit(event: ProviderEvent) -> None:
            if event.type == "text.delta" and event.text:
                await emit(
                    "message.delta",
                    {"message_id": assistant_id, "step_id": step_id, "text": event.text},
                )
            elif event.type == "reasoning.delta" and event.text:
                await emit(
                    "reasoning.delta",
                    {"message_id": assistant_id, "step_id": step_id, "text": event.text},
                )
            elif event.type == "usage" and event.usage is not None and task_budget is not None:
                task_budget.observe_usage(event.usage)
            elif event.type == "retry" and event.retry is not None:
                await emit("provider.retry", event.retry.model_dump(mode="json"))
            elif event.type == "reset":
                await emit("message.reset", {"message_id": assistant_id})

        try:
            outcome = await budgeted_stream(
                task_budget,
                partial(
                    self.router.stream,
                    role,
                    messages=messages,
                    tools=[],
                    session_id=session.id,
                    emit=provider_emit,
                    model_override=model_override,
                    temperature=0.0,
                    effort=effort,
                ),
            )
        except (ProviderError, TaskBudgetExceeded):
            await emit(
                "message.end",
                {"message_id": assistant_id, "step_id": step_id, "finish_reason": "error"},
            )
            return None
        text = (outcome.text or "").strip()
        await emit(
            "message.end",
            {
                "message_id": assistant_id,
                "step_id": step_id,
                "finish_reason": outcome.finish_reason,
            },
        )
        await emit(
            "usage",
            {
                "step_id": step_id,
                "model": f"{outcome.provider}/{outcome.model}",
                **outcome.usage.model_dump(mode="json", exclude={"raw"}),
                "session_allowance": self.store.usage_totals(session.id).allowance,
            },
        )
        self.store.record_usage(
            session_id=session.id,
            step_id=step_id,
            provider=outcome.provider,
            model=outcome.model,
            usage=outcome.usage,
        )
        if not text:
            return None
        assistant_message = Message(
            role="assistant",
            content=text,
            reasoning=outcome.reasoning or None,
        )
        self.store.update_session(session.id, model=f"{outcome.provider}/{outcome.model}")
        self.store.append_message(session.id, assistant_message, message_id=assistant_id)
        self.store.append_trajectory(
            session.id,
            {
                "type": "assistant",
                "message_id": assistant_id,
                "step_id": step_id,
                "text": text,
                "tool_calls": [],
                "usage": outcome.usage.model_dump(mode="json"),
                "finish_reason": outcome.finish_reason,
            },
        )
        messages.append(assistant_message)
        return await self._complete(
            session,
            context,
            text,
            final_steps,
            emit,
            prompt=prompt,
            messages=messages,
        )

    async def _maybe_stall_nudge(
        self,
        session: Session,
        messages: list[Message],
        emit: EventSink,
        *,
        enabled: bool,
        unproductive_steps: int,
        stall_nudge_at: int,
        stall_nudges: int,
        steps: int,
    ) -> int:
        if not enabled or unproductive_steps != stall_nudge_at or stall_nudges >= 2:
            return stall_nudges
        stall_nudges += 1
        await self._runtime_notice(
            session,
            messages,
            emit,
            kind="stall",
            content=(
                "Several recent tool calls failed or added no new evidence: searches "
                "returned no matches, results repeated, or reads covered lines already "
                "inspected. Use the evidence already gathered, change your approach, or "
                "finish your analysis/report now."
            ),
            event_type="completion.check",
            event_data={"status": "stall", "attempt": stall_nudges, "steps": steps},
        )
        return stall_nudges

    async def _exploration_after_step(
        self,
        session: Session,
        messages: list[Message],
        emit: EventSink,
        *,
        enabled: bool,
        changed: bool,
        steps: int,
        exploration_steps: int,
        repeated_inspections: int,
        stage: int,
        first: int,
        second: int,
    ) -> int:
        if not enabled or changed:
            return stage
        nudge, stage = _exploration_nudge(
            steps=exploration_steps,
            stage=stage,
            repeats=repeated_inspections,
            first=first,
            second=second,
        )
        if nudge is None:
            return stage
        await self._runtime_notice(
            session,
            messages,
            emit,
            kind="exploration",
            content=nudge,
            event_type="completion.check",
            event_data={
                "status": "exploration",
                "attempt": stage,
                "steps": steps,
                "repeated_references": repeated_inspections,
            },
        )
        return stage

    async def _runtime_notice(
        self,
        session: Session,
        messages: list[Message],
        emit: EventSink,
        *,
        kind: str,
        content: str,
        event_type: str | None = None,
        event_data: dict[str, Any] | None = None,
    ) -> Message:
        message = Message(role="system", content=content)
        messages.append(message)
        self.store.append_trajectory(
            session.id,
            {
                "type": "runtime_notice",
                "kind": kind,
                "content": redact_secrets(content)[:2000],
            },
        )
        if event_type is not None:
            await emit(event_type, event_data or {})
        return message

    def _context_notice_content(self, percent: float | None, seen: set[int]) -> str | None:
        if percent is None:
            return None
        for threshold in (70, 85):
            if percent < threshold or threshold in seen:
                continue
            seen.add(threshold)
            return (
                "[runtime notice] Estimated context use is "
                f"{percent:.0f}% of the model window. Prefer concise updates, avoid "
                "re-reading large files, and finish or compact soon. Use self_status "
                "if you need the current limits."
            )
        return None

    def _append_context_notice(
        self, messages: list[Message], percent: float | None, seen: set[int]
    ) -> None:
        """Append one cache-safe runtime notice when context crosses a threshold."""

        content = self._context_notice_content(percent, seen)
        if content is not None:
            messages.append(Message(role="system", content=content))

    def _completion_nudge(
        self,
        *,
        context: ToolContext,
        current_text: str,
        memory_cue: bool,
    ) -> tuple[str, str] | None:
        unfinished = [item for item in context.todos if item.status not in FINISHED_TODO_STATUSES]
        if unfinished:
            listing = ", ".join(
                f"{item.id} ({item.status}: {item.content[:80]})" for item in unfinished
            )
            return (
                "Completion check: the todo list still has unfinished items: "
                f"{listing}.\n\n"
                "Call the todo tool to read their details. Continue working on them now, "
                "and mark every finished item done. If an item cannot be finished, mark it "
                "blocked and explain why in the final answer. Preserve existing ids and "
                "unfinished items; do not replace the list with a new plan. Do not give "
                "the final answer while an item is pending or in_progress.",
                "todos",
            )
        if not current_text.strip():
            return (
                "Your last turn produced no answer and no tool calls. Continue the task, or "
                "give the final answer if the work is actually complete.",
                "empty",
            )
        if memory_cue and context.memory_writes == 0 and self.tools.get("memory_write") is not None:
            return (
                "The user expressed a durable preference or asked you to remember something. "
                "Before finishing, call memory_write with target 'user' (or 'project' for "
                "repository facts). If it is not durable, explain why.",
                "memory",
            )
        return None

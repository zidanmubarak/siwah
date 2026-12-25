"""Deterministic, redacted working memory derived from session history."""

from __future__ import annotations

import json
from typing import Any

from ..harness.memory import redact_secrets
from ..tools.base import TodoItem
from .context import is_stub
from .types import Message
from .verify import VerifyReport, evaluate_verification

WORKING_MEMORY_MAX_CHARS = 12_000
FILE_CHANGE_TOOLS = {"edit_file", "edit_notebook", "write_file"}

_MAX_GOAL_CHARS = 500
_MAX_CONSTRAINT_CHARS = 500
_MAX_CONSTRAINTS = 6
_MAX_FILES = 80
_MAX_FILE_PATH_CHARS = 500
_MAX_OPERATION_CHARS = 80
_MAX_TODO_ID_CHARS = 200
_MAX_TODO_CONTENT_CHARS = 500
_MAX_TODO_STATUS_CHARS = 40
_MAX_CURRENT_STATE_CHARS = 600
_MAX_NEXT_STEP_CHARS = 500
_MAX_FAILING_COMMANDS = 20
_MAX_COMMAND_NAME_CHARS = 200

_OPEN_TODO_STATUSES = {"pending", "in_progress"}
_FAILED_TOOL_PREFIXES = (
    "file not found:",
    "refusing ",
    "read the file before overwriting",
    "read the file before editing",
    "read the full file first",
    "read the notebook before",
    "cannot edit notebook",
    "cannot read notebook",
    "notebook ",
    "edit denied",
    "write denied",
    "acp write failed:",
    "old_string ",
    "fuzzy old_string",
    "new_string ",
    "patch is required",
    "content is required",
    "unknown edit format",
    "invalid ",
    "no unified diff",
    "unified diff ",
    "source must be a string",
    "clear_outputs must be a boolean",
    "permission denied",
    "path ",
    "tool call superseded",
    "run cancelled",
    "error:",
)


def _excerpt(value: object, limit: int, *, collapse_ws: bool = True) -> str:
    if value is None or limit <= 0:
        return ""
    text = redact_secrets(str(value))
    text = " ".join(text.split()) if collapse_ws else text.strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def _todo_field(item: object, name: str, default: object = "") -> object:
    if isinstance(item, dict):
        return item.get(name, default)
    return getattr(item, name, default)


def _sanitize_todos(raw: object) -> list[dict[str, str]]:
    if not isinstance(raw, (list, tuple)):
        return []
    todos: list[dict[str, str]] = []
    for item in raw:
        todos.append(
            {
                "id": _excerpt(_todo_field(item, "id"), _MAX_TODO_ID_CHARS),
                "content": _excerpt(_todo_field(item, "content"), _MAX_TODO_CONTENT_CHARS),
                "status": _excerpt(_todo_field(item, "status", "pending"), _MAX_TODO_STATUS_CHARS)
                or "pending",
            }
        )
    return todos


def _previous_constraints(raw: object) -> list[str]:
    if not isinstance(raw, list):
        return []
    constraints: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            continue
        text = _excerpt(item, _MAX_CONSTRAINT_CHARS)
        if text:
            constraints.append(text)
    return constraints[-_MAX_CONSTRAINTS:]


def _previous_files(raw: object) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    files: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        raw_path = item.get("path")
        if not isinstance(raw_path, str) or not raw_path.strip():
            continue
        path = _excerpt(raw_path, _MAX_FILE_PATH_CHARS, collapse_ws=False)
        if not path:
            continue
        operation = _excerpt(item.get("operation"), _MAX_OPERATION_CHARS, collapse_ws=False)
        raw_step = item.get("step")
        if isinstance(raw_step, bool) or not isinstance(raw_step, (int, float)):
            step = 0
        else:
            step = max(0, int(raw_step))
        files.append({"path": path, "operation": operation, "step": step})
    return files


def _sanitize_verification(raw: object) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {"status": "unavailable", "verdict": "unavailable", "failing_commands": []}
    status = _excerpt(raw.get("status") or "unavailable", 80) or "unavailable"
    verdict = _excerpt(raw.get("verdict") or status, 80) or status
    commands: list[str] = []
    raw_commands = raw.get("failing_commands")
    if isinstance(raw_commands, list):
        for item in raw_commands:
            if not isinstance(item, str):
                continue
            name = _excerpt(item, _MAX_COMMAND_NAME_CHARS)
            if name and name not in commands:
                commands.append(name)
            if len(commands) >= _MAX_FAILING_COMMANDS:
                break
    return {"status": status, "verdict": verdict, "failing_commands": commands}


def _verification(report: VerifyReport | None, previous: object) -> dict[str, Any]:
    if report is None:
        return _sanitize_verification(previous)
    status = _excerpt(report.status, 80) or "unavailable"
    try:
        verdict = evaluate_verification(report, None).verdict
    except Exception:
        verdict = status
    failing: list[str] = []
    for command in report.commands:
        if command.ok or command.flaky:
            continue
        name = _excerpt(command.name or command.command, _MAX_COMMAND_NAME_CHARS)
        if name and name not in failing:
            failing.append(name)
        if len(failing) >= _MAX_FAILING_COMMANDS:
            break
    return {
        "status": status,
        "verdict": _excerpt(verdict, 80) or status,
        "failing_commands": failing,
    }


def _tool_results(messages: list[Message]) -> dict[str, str]:
    results: dict[str, str] = {}
    for message in messages:
        if message.role != "tool" or not message.tool_call_id:
            continue
        results[message.tool_call_id] = message.content if isinstance(message.content, str) else ""
    return results


def _call_succeeded(call_id: str, results: dict[str, str]) -> bool:
    if call_id not in results:
        return True
    content = results[call_id].strip()
    if not content:
        return True
    if is_stub(content):
        # Pruned results no longer carry success or error evidence.
        return False
    lowered = content.lower()
    if lowered.startswith(_FAILED_TOOL_PREFIXES):
        return False
    return "\n[error] " not in lowered


def _serialized_size(data: dict[str, Any]) -> int:
    return len(json.dumps(data))


def _string_slots(data: dict[str, Any]) -> list[tuple[Any, Any, str]]:
    slots: list[tuple[Any, Any]] = [
        (data, "goal"),
        (data, "current_state"),
        (data, "next_step"),
    ]
    constraints = data["constraints"]
    for index in range(len(constraints)):
        slots.append((constraints, index))
    for entry in data["files"]:
        slots.append((entry, "path"))
        slots.append((entry, "operation"))
    for entry in data["todos"]:
        slots.append((entry, "id"))
        slots.append((entry, "content"))
        slots.append((entry, "status"))
    verification = data["verification"]
    slots.append((verification, "status"))
    slots.append((verification, "verdict"))
    for index in range(len(verification["failing_commands"])):
        slots.append((verification["failing_commands"], index))
    resolved: list[tuple[Any, Any, str]] = []
    for container, key in slots:
        value = container[key]
        if isinstance(value, str):
            resolved.append((container, key, value))
    return resolved


def _fit_budget(data: dict[str, Any]) -> dict[str, Any]:
    limit = WORKING_MEMORY_MAX_CHARS
    while _serialized_size(data) > limit and data["files"]:
        data["files"].pop(0)
    while _serialized_size(data) > limit and data["constraints"]:
        data["constraints"].pop(0)
    while _serialized_size(data) > limit and len(data["todos"]) > 1:
        data["todos"].pop()
    while _serialized_size(data) > limit and data["verification"]["failing_commands"]:
        data["verification"]["failing_commands"].pop()
    while _serialized_size(data) > limit:
        nonempty = [slot for slot in _string_slots(data) if slot[2]]
        if not nonempty:
            break
        container, key, value = max(nonempty, key=lambda slot: len(slot[2]))
        cut = max(1, len(value) // 2)
        container[key] = value[: max(0, len(value) - cut)]
    return data


def derive_working_memory(
    *,
    previous: dict[str, Any] | None,
    prompt: str | None,
    messages: list[Message],
    todos: list[TodoItem],
    verify_report: VerifyReport | None,
) -> dict[str, Any]:
    """Derive bounded, redacted working memory from deterministic session state."""

    prev = previous if isinstance(previous, dict) else {}
    results = _tool_results(messages)
    files_map: dict[str, dict[str, Any]] = {}
    for entry in _previous_files(prev.get("files")):
        files_map.pop(entry["path"], None)
        files_map[entry["path"]] = entry

    user_messages: list[str] = []
    last_assistant = ""
    assistant_step = 0
    for message in messages:
        if message.role == "user":
            if isinstance(message.content, str) and message.content.strip():
                user_messages.append(message.content)
            continue
        if message.role != "assistant":
            continue
        assistant_step += 1
        if isinstance(message.content, str) and message.content.strip():
            last_assistant = message.content
        for call in message.tool_calls:
            if call.name not in FILE_CHANGE_TOOLS:
                continue
            arguments = call.arguments if isinstance(call.arguments, dict) else {}
            raw_path = arguments.get("path")
            if not isinstance(raw_path, str) or not raw_path.strip():
                continue
            if not _call_succeeded(call.id, results):
                continue
            path = _excerpt(raw_path, _MAX_FILE_PATH_CHARS, collapse_ws=False)
            if not path:
                continue
            files_map.pop(path, None)
            files_map[path] = {
                "path": path,
                "operation": call.name,
                "step": assistant_step,
            }

    goal = _excerpt(prev.get("goal"), _MAX_GOAL_CHARS)
    if not goal:
        first_user = user_messages[0] if user_messages else ""
        goal = _excerpt(first_user or prompt, _MAX_GOAL_CHARS)

    candidates = _previous_constraints(prev.get("constraints"))
    for text in user_messages:
        excerpt = _excerpt(text, _MAX_CONSTRAINT_CHARS)
        if excerpt:
            candidates.append(excerpt)
    constraints: list[str] = []
    for text in candidates:
        if text in constraints:
            constraints.remove(text)
        constraints.append(text)
    constraints = constraints[-_MAX_CONSTRAINTS:]

    todo_items = _sanitize_todos(todos)
    next_step = ""
    for item in todo_items:
        if item["status"] in _OPEN_TODO_STATUSES:
            next_step = _excerpt(item["content"], _MAX_NEXT_STEP_CHARS)
            break

    current_state = (
        _excerpt(last_assistant, _MAX_CURRENT_STATE_CHARS)
        if last_assistant
        else _excerpt(prev.get("current_state"), _MAX_CURRENT_STATE_CHARS)
    )

    data: dict[str, Any] = {
        "goal": goal,
        "constraints": constraints,
        "files": list(files_map.values())[-_MAX_FILES:],
        "todos": todo_items,
        "verification": _verification(verify_report, prev.get("verification")),
        "current_state": current_state,
        "next_step": next_step,
    }
    return _fit_budget(data)


def render_working_memory(data: dict[str, Any]) -> str:
    """Render working memory as stable Markdown for notices and compaction."""

    if not isinstance(data, dict):
        return ""
    goal = _excerpt(data.get("goal"), _MAX_GOAL_CHARS)
    constraints = _previous_constraints(data.get("constraints"))
    files = _previous_files(data.get("files"))[-_MAX_FILES:]
    todos = _sanitize_todos(data.get("todos"))
    verification = _sanitize_verification(data.get("verification"))
    current_state = _excerpt(data.get("current_state"), _MAX_CURRENT_STATE_CHARS)
    next_step = _excerpt(data.get("next_step"), _MAX_NEXT_STEP_CHARS)
    meaningful = bool(
        goal
        or constraints
        or files
        or todos
        or current_state
        or next_step
        or verification["failing_commands"]
        or verification["status"] not in {"", "unavailable"}
        or verification["verdict"] not in {"", "unavailable"}
    )
    if not meaningful:
        return ""

    constraint_lines = [f"- {item}" for item in constraints] or ["- (none)"]
    file_lines = [
        f"- {entry['path']} ({entry['operation'] or 'change'}, step {entry['step']})"
        for entry in files
    ] or ["- (none)"]
    todo_lines = [f"- [{item['status']}] {item['id']}: {item['content']}" for item in todos] or [
        "- (none)"
    ]
    failing_commands = ", ".join(verification["failing_commands"]) or "(none)"
    sections = [
        "## Working memory",
        f"### Goal\n{goal or '(none)'}",
        "### Constraints\n" + "\n".join(constraint_lines),
        "### Files touched\n" + "\n".join(file_lines),
        "### Todos\n" + "\n".join(todo_lines),
        "### Verification\n"
        f"status: {verification['status']}; verdict: {verification['verdict']}; "
        f"failing commands: {failing_commands}",
        f"### Current state\n{current_state or '(none)'}",
        f"### Next step\n{next_step or '(none)'}",
    ]
    rendered = "\n\n".join(sections)
    if len(rendered) > WORKING_MEMORY_MAX_CHARS:
        rendered = rendered[: WORKING_MEMORY_MAX_CHARS - 1].rstrip() + "…"
    return rendered


__all__ = ["WORKING_MEMORY_MAX_CHARS", "derive_working_memory", "render_working_memory"]

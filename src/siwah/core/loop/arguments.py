"""Tool-call display formatting: unified diffs and compact argument summaries."""

from __future__ import annotations

import math
from typing import Any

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
    plan = arguments.get("plan")
    if isinstance(plan, dict):
        planned = plan.get("tasks")
        if not isinstance(planned, list) or not planned:
            return "plan"
        roles = [
            role
            for item in planned
            if isinstance(item, dict)
            if (role := _summary_text(item.get("agent_type")))
        ]
        label = f"plan · {len(planned)} {'task' if len(planned) == 1 else 'tasks'}"
        return f"{label} · {', '.join(roles)}" if roles else label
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

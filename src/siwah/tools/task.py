"""The `task` tool: launch an isolated subagent."""

from __future__ import annotations

from typing import Any, Literal

from ..permissions.policy import PermissionRequest
from .base import (
    Tool,
    ToolContext,
    ToolResult,
    boolean_property,
    object_schema,
    string_property,
)


class TaskTool(Tool):
    name = "task"
    description = (
        "Launch isolated subagents. Use explore for read-only investigation, plan for "
        "read-only architecture planning, review for read-only review, verification for "
        "independent checks and an evidence-backed verdict, or general for implementation. "
        "Custom names are loaded from global and project .siwah/subagents; a file created "
        "in this run is usable immediately. Read-only tasks can be batched with `tasks` "
        "and run in parallel. Set background=true for one task to return immediately; its "
        "result is delivered as a background message. Give each subagent a self-contained "
        "prompt with scope, context, and expected evidence; do not duplicate delegated "
        "work or fabricate results. The parent owns final verification and checks the "
        "returned evidence before claiming completion. Subagents cannot launch further "
        "subagents. The user config controls the step budget; do not pass max_steps. "
        "Delegate a complete task and let it finish."
    )
    kind = "read"
    parameters = object_schema(
        {
            "subagent_type": string_property(
                "explore, plan, review, verification, general, or a custom name."
            ),
            "prompt": string_property("Task instructions for the subagent."),
            "description": string_property("Short label shown in the UI."),
            "background": boolean_property(
                "Run one subagent in the background and deliver its result later.", False
            ),
            "max_steps": {
                "type": "integer",
                "minimum": 0,
                "description": "Deprecated compatibility field; ignored in favor of subagents.max_steps.",
            },
            "tasks": {
                "type": "array",
                "description": "Parallel read-only tasks; do not combine with prompt.",
                "items": {
                    "type": "object",
                    "properties": {
                        "subagent_type": {"type": "string"},
                        "prompt": {"type": "string"},
                        "description": {"type": "string"},
                        "max_steps": {
                            "type": "integer",
                            "minimum": 0,
                            "description": "Deprecated; the user configuration controls the budget.",
                        },
                    },
                    "required": ["subagent_type", "prompt"],
                },
            },
        }
    )

    async def run(self, context: ToolContext, **arguments: Any) -> ToolResult:
        manager = context.subagent_manager
        if manager is None:
            return ToolResult.failure("Subagents are disabled for this session")
        linkage = {"task_call_id": context.tool_call_id} if context.tool_call_id else {}
        background = bool(arguments.get("background"))
        tasks = arguments.get("tasks")
        if tasks is not None:
            if background:
                return ToolResult.failure("background is only supported for a single task")
            if not isinstance(tasks, list) or not tasks:
                return ToolResult.failure("tasks must be a non-empty array")
            if any(
                not isinstance(item, dict) or "subagent_type" not in item or "prompt" not in item
                for item in tasks
            ):
                return ToolResult.failure("Each task requires subagent_type and prompt")
            allowed, reason = await context.authorize(
                PermissionRequest(
                    tool=self.name,
                    kind="read",
                    preview=f"Launch {len(tasks)} read-only subagents",
                )
            )
            if not allowed:
                return ToolResult.failure(reason or "Task denied")
            try:
                batch = [
                    (
                        str(item["subagent_type"]),
                        str(item["prompt"]),
                        str(item.get("description", "")),
                        _task_max_steps(item.get("max_steps")),
                    )
                    for item in tasks
                    if isinstance(item, dict)
                ]
                results = await manager.run_many(batch, **linkage)
            except (KeyError, ValueError) as exc:
                return ToolResult.failure(f"Invalid task batch: {exc}")
            output = "\n\n".join(f"[{result.name}] {result.text}" for result in results)
            errors = [result.error for result in results if result.error]
            return ToolResult(
                ok=not errors,
                output=output,
                error="; ".join(errors) if errors else None,
                data={
                    "subagents": [result.name for result in results],
                    "sessions": [result.session_id for result in results],
                    "allowance": sum(
                        result.usage.allowance if result.usage else 0.0 for result in results
                    ),
                },
            )
        if "subagent_type" not in arguments or "prompt" not in arguments:
            return ToolResult.failure("subagent_type and prompt are required")
        name = str(arguments["subagent_type"])
        prompt = str(arguments["prompt"])
        description = str(arguments.get("description", ""))
        try:
            max_steps = _task_max_steps(arguments.get("max_steps"))
        except ValueError as exc:
            return ToolResult.failure(str(exc))
        reload_specs = getattr(manager, "reload_specs", None)
        if callable(reload_specs):
            reload_specs()
        specs = getattr(manager, "specs", None)
        spec = specs.get(name) if isinstance(specs, dict) else None
        if isinstance(specs, dict) and spec is None:
            return ToolResult.failure(f"Unknown subagent: {name}")
        read_only = spec.read_only if spec is not None else name in {"explore", "plan", "review"}
        permission_kind = _launch_permission_kind(manager, spec)
        allowed, reason = await context.authorize(
            PermissionRequest(
                tool=self.name,
                kind=permission_kind,
                preview=f"Launch {permission_kind} subagent {name}: "
                + (description or prompt)[:500],
            )
        )
        if not allowed:
            return ToolResult.failure(reason or "Task denied")
        try:
            options = {"_spec": spec} if spec is not None else {}
            result = await manager.run(
                name,
                prompt,
                description=description,
                background=background,
                max_steps=max_steps,
                **options,
                **linkage,
            )
        except ValueError as exc:
            return ToolResult.failure(str(exc))
        output = result.text
        if result.error:
            output = f"{output}\n\n[subagent warning] {result.error}"
        return ToolResult(
            ok=not result.error,
            output=output,
            error=result.error,
            data={
                "subagent": result.name,
                "session_id": result.session_id,
                "allowance": result.usage.allowance if result.usage else 0.0,
                "error": result.error,
                "background": result.background,
                # Conservative mutation signal, including partial/error runs.
                # The parent owns verification and its rewind checkpoint.
                "writable": not read_only,
            },
        )


def _launch_permission_kind(manager: Any, spec: Any) -> Literal["read", "write", "bash"]:
    permission_kind = getattr(spec, "permission_kind", None)
    if not callable(permission_kind):
        return "read"
    tools = getattr(manager, "tools", None)
    available = (
        {tool.name for tool in tools if isinstance(getattr(tool, "name", None), str)}
        if isinstance(tools, (list, tuple, set, frozenset))
        else set()
    )
    kind = permission_kind(available)
    if kind == "write":
        return "write"
    if kind == "bash":
        return "bash"
    return "read"


def _task_max_steps(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("max_steps must be a non-negative integer")
    return value


__all__ = ["TaskTool"]

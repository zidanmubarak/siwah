"""The `task` tool: launch an isolated subagent."""

from __future__ import annotations

from typing import Any, Literal

from ..core.orchestration import (
    CONTEXT_MODES,
    MAX_PLAN_TASKS,
    PERMISSION_MODES,
    TASK_REQUIRED_FIELDS,
    TaskCoordinator,
    TaskPlan,
    load_orchestration_settings,
    parse_task_plan,
)
from ..permissions.policy import PermissionRequest
from .base import (
    Tool,
    ToolContext,
    ToolResult,
    boolean_property,
    object_schema,
    string_property,
)


def _string_list(description: str) -> dict[str, Any]:
    return {"type": "array", "items": {"type": "string"}, "description": description}


def _task_item_schema() -> dict[str, Any]:
    return object_schema(
        {
            "id": string_property("Stable unique task id (letters, digits, '.', '_', '-')."),
            "title": string_property("Short user-readable title."),
            "description": string_property("User-readable description of the assignment."),
            "objective": string_property("Objective the worker must accomplish."),
            "prompt": string_property("Self-contained instructions for the worker."),
            "completion_criteria": _string_list("Measurable criteria that prove completion."),
            "in_scope": _string_list("Explicit workspace-relative paths this task owns."),
            "out_of_scope": _string_list(
                "Explicit workspace-relative paths this task must not touch."
            ),
            "context": string_property("Relevant context and findings already gathered."),
            "agent_type": string_property("Subagent name (for example explore, plan, review)."),
            "dependencies": _string_list("Task ids that must complete before this task."),
            "report_format": string_property("Expected structure of the worker's report."),
            "isolation": {
                "type": "string",
                "enum": ["shared", "worktree"],
                "default": "shared",
                "description": "Use worktree isolation for independently mergeable writes.",
            },
            "permission_mode": {
                "type": "string",
                "enum": ["read", "write", "bash"],
                "description": "Optional cap on the task's permission mode; cannot widen it.",
            },
            "allowed_tools": _string_list(
                "Optional subset of the agent's allowed tools; cannot widen access."
            ),
            "context_mode": {
                "type": "string",
                "enum": sorted(CONTEXT_MODES),
                "default": "fresh",
                "description": "fresh starts without parent history; fork seeds filtered "
                "parent context.",
            },
        },
        list(TASK_REQUIRED_FIELDS),
    )


def _task_plan_schema() -> dict[str, Any]:
    return object_schema(
        {
            "tasks": {
                "type": "array",
                "minItems": 1,
                "maxItems": MAX_PLAN_TASKS,
                "description": "Bound self-contained tasks with dependencies and scopes.",
                "items": _task_item_schema(),
            }
        },
        ["tasks"],
    )


class TaskTool(Tool):
    name = "task"
    description = (
        "Launch isolated subagents. Use explore for non-mutating investigation, plan for "
        "non-mutating architecture planning, review for non-mutating review, verification "
        "for independent checks and an evidence-backed verdict, or general for "
        "implementation. The non-mutating specialists can use read-only shell inspection "
        "such as git status/diff/log through the normal permission checks; they must not "
        "modify project files or repository state. Custom names are loaded from global "
        "and project .siwah/subagents; a file created in this run is usable immediately. "
        "Non-mutating tasks can be batched with `tasks` and run in parallel. For "
        "multi-part delegation, pass a structured `plan` whose tasks declare a stable id, "
        "title, description, objective, self-contained prompt, measurable completion "
        "criteria, explicit in-scope and out-of-scope paths, context, agent type, "
        "dependencies, and expected report format, plus optional isolation, context_mode "
        "(fresh or fork), permission_mode, or a narrower allowed_tools subset. Plan "
        "tasks respect dependency order, configured concurrency, and non-overlapping "
        "writable scopes; conflicting writes are serialized. Set background=true for one "
        "task to return immediately; its result is delivered as a background message. "
        "Give each subagent a self-contained prompt with scope, context, and expected "
        "evidence; do not duplicate delegated work or fabricate results. The parent owns "
        "final verification and checks the returned evidence before claiming completion; "
        "never claim a task result before it completes. Subagents cannot launch further "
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
            "context_mode": {
                "type": "string",
                "enum": sorted(CONTEXT_MODES),
                "description": "fresh (default) starts clean; fork seeds filtered parent history.",
            },
            "permission_mode": {
                "type": "string",
                "enum": sorted(PERMISSION_MODES),
                "description": "Optional cap on the subagent's permission mode; cannot widen it.",
            },
            "max_steps": {
                "type": "integer",
                "minimum": 0,
                "description": "Deprecated compatibility field; ignored in favor of subagents.max_steps.",
            },
            "tasks": {
                "type": "array",
                "description": "Parallel non-mutating tasks; do not combine with prompt.",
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
            "plan": {
                **_task_plan_schema(),
                "description": "Structured multi-task plan with dependencies and write scopes; "
                "do not combine with single or batch task fields.",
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
        if arguments.get("plan") is not None:
            return await _run_plan(context, manager, arguments)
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
            reload_specs = getattr(manager, "reload_specs", None)
            if callable(reload_specs):
                reload_specs()
            specs = getattr(manager, "specs", None)
            batch_names = [
                str(item["subagent_type"])
                for item in tasks
                if isinstance(item, dict) and "subagent_type" in item
            ]
            batch_kind: Literal["read", "bash"] = "read"
            if isinstance(specs, dict):
                missing = next((name for name in batch_names if name not in specs), None)
                if missing is not None:
                    return ToolResult.failure(f"Unknown subagent: {missing}")
                kinds = [
                    _launch_permission_kind(manager, specs[name], None) for name in batch_names
                ]
                if "write" in kinds:
                    return ToolResult.failure(
                        "parallel task batches are limited to non-mutating subagents"
                    )
                if "bash" in kinds:
                    batch_kind = "bash"
            preview_label = "read-only" if batch_kind == "read" else batch_kind
            allowed, reason = await context.authorize(
                PermissionRequest(
                    tool=self.name,
                    kind=batch_kind,
                    preview=f"Launch {len(tasks)} {preview_label} subagents",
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
            requested_context = _task_context_mode(arguments.get("context_mode"))
            requested_permission = _task_permission_mode(arguments.get("permission_mode"))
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
        if read_only and requested_permission not in (None, "read"):
            return ToolResult.failure("read-only subagent requires permission_mode 'read'")
        if requested_permission == "read":
            read_only = True
        permission_kind = _launch_permission_kind(manager, spec, requested_permission)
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
            options: dict[str, Any] = {"_spec": spec} if spec is not None else {}
            if requested_context is not None:
                options["context_mode"] = requested_context
            if requested_permission is not None:
                options["permission_mode"] = requested_permission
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


async def _run_plan(context: ToolContext, manager: Any, arguments: dict[str, Any]) -> ToolResult:
    conflicts = [
        field
        for field in (
            "subagent_type",
            "prompt",
            "tasks",
            "description",
            "max_steps",
            "context_mode",
            "permission_mode",
        )
        if arguments.get(field) not in (None, "")
    ]
    if arguments.get("background"):
        conflicts.append("background")
    if conflicts:
        return ToolResult.failure("plan cannot be combined with " + ", ".join(conflicts))
    reload_specs = getattr(manager, "reload_specs", None)
    if callable(reload_specs):
        reload_specs()
    specs = getattr(manager, "specs", None)
    if not isinstance(specs, dict):
        specs = {}
    manager_tools = getattr(manager, "tools", None)
    available = (
        {tool.name for tool in manager_tools if isinstance(getattr(tool, "name", None), str)}
        if isinstance(manager_tools, (list, tuple, set, frozenset))
        else None
    )
    try:
        plan = parse_task_plan(arguments.get("plan"), specs=specs, available_tools=available)
    except ValueError as exc:
        return ToolResult.failure(f"Invalid task plan: {exc}")
    try:
        settings = load_orchestration_settings()
    except ValueError as exc:
        return ToolResult.failure(f"Invalid orchestration configuration: {exc}")
    preview = ", ".join(
        f"{task.id}:{task.agent_type}({task.permission_kind})" for task in plan.tasks[:8]
    )
    if len(plan.tasks) > 8:
        preview += f", +{len(plan.tasks) - 8} more"
    allowed, reason = await context.authorize(
        PermissionRequest(
            tool="task",
            kind=_plan_permission_kind(plan),
            preview=(
                f"Run task plan ({len(plan.tasks)} "
                f"{'task' if len(plan.tasks) == 1 else 'tasks'}): {preview}"
            )[:500],
        )
    )
    if not allowed:
        return ToolResult.failure(reason or "Task denied")
    batch = await TaskCoordinator(
        manager=manager,
        plan=plan,
        settings=settings,
        task_call_id=context.tool_call_id,
        workspace=context.workspace,
    ).run()
    blocks: list[str] = []
    errors: list[str] = []
    for task in batch.tasks:
        lines = [f"[{task.task_id} · {task.agent_type}] {task.title} — {task.status}"]
        if task.text.strip():
            lines.append(task.text.strip())
        if task.error:
            lines.append(f"[task error] {task.error}")
            errors.append(f"{task.task_id}: {task.error}")
        if task.worktree_path:
            lines.append(
                f"[worktree] {task.worktree_branch or 'unknown branch'} at {task.worktree_path}"
            )
        blocks.append("\n".join(lines))
    output = "\n\n".join(blocks) or "No task results."
    error = "; ".join(errors)
    if not error and batch.status != "completed":
        error = f"task plan {batch.status}"
    return ToolResult(
        ok=batch.status == "completed" and not errors,
        output=output,
        error=error or None,
        data=batch.to_data(),
    )


def _plan_permission_kind(plan: TaskPlan) -> Literal["read", "write", "bash"]:
    kinds = {task.permission_kind for task in plan.tasks}
    if "write" in kinds:
        return "write"
    if "bash" in kinds:
        return "bash"
    return "read"


def _launch_permission_kind(
    manager: Any, spec: Any, permission_mode: str | None = None
) -> Literal["read", "write", "bash"]:
    if permission_mode == "read" or bool(getattr(spec, "read_only", False)):
        return "read"
    permission_kind = getattr(spec, "permission_kind", None)
    if not callable(permission_kind):
        return "read"
    tools = getattr(manager, "tools", None)
    available = (
        {tool.name for tool in tools if isinstance(getattr(tool, "name", None), str)}
        if isinstance(tools, (list, tuple, set, frozenset))
        else set()
    )
    try:
        kind = permission_kind(available, permission_mode=permission_mode)
    except TypeError:
        kind = permission_kind(available)
    if kind == "write":
        return "write"
    if kind == "bash":
        return "bash"
    return "read"


def _task_context_mode(value: Any) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str) or value.strip() not in CONTEXT_MODES:
        raise ValueError(f"context_mode must be one of: {', '.join(sorted(CONTEXT_MODES))}")
    return value.strip()


def _task_permission_mode(value: Any) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str) or value.strip() not in PERMISSION_MODES:
        raise ValueError(f"permission_mode must be one of: {', '.join(sorted(PERMISSION_MODES))}")
    return value.strip()


def _task_max_steps(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("max_steps must be a non-negative integer")
    return value


__all__ = ["TaskTool"]

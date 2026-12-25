"""Team task board and inter-agent messaging tool."""

from __future__ import annotations

from typing import Any, Literal

from ..core import team as team_store
from ..permissions.policy import PermissionRequest
from .base import Tool, ToolContext, ToolResult, boolean_property, object_schema, string_property

_WRITE_ACTIONS = frozenset({"create_task", "update_task", "message", "spawn"})


class TeamTool(Tool):
    name = "team"
    description = (
        "Coordinate a multi-agent team. Actions: status, create_task, list_tasks, update_task, "
        "spawn, message, inbox. Teammates are background subagents that can update the shared "
        "task board and message the lead. Use spawn only from the lead session."
    )
    kind = "read"
    parameters = object_schema(
        {
            "action": string_property(
                "status | create_task | list_tasks | update_task | spawn | message | inbox"
            ),
            "title": string_property("Task title for create_task."),
            "description": string_property("Task description for create_task."),
            "owner": string_property("Owner name for create_task/update_task."),
            "task_id": string_property("Task id for update_task/spawn."),
            "status": string_property("todo | in_progress | done | blocked."),
            "result": string_property("Result text for update_task."),
            "name": string_property("Teammate name for spawn."),
            "prompt": string_property("Task instructions for spawn."),
            "role": string_property("Subagent role for spawn: general, explore, or review."),
            "to": string_property("Recipient name, session id, lead, or all."),
            "text": string_property("Message text."),
            "include_read": boolean_property("Include already-read messages in inbox.", False),
        },
        ["action"],
    )

    async def run(self, context: ToolContext, **arguments: Any) -> ToolResult:
        action = str(arguments.get("action") or "").strip().lower()
        kind: Literal["read", "write"] = "write" if action in _WRITE_ACTIONS else "read"
        allowed, reason = await context.authorize(
            PermissionRequest(tool=self.name, kind=kind, preview=f"Team {action}")
        )
        if not allowed:
            return ToolResult.failure(reason or "Team tool denied")
        store = context.store
        if store is None:
            return ToolResult.failure("Team tool requires a session store")
        team_id = team_store.team_id_for(store, context.session_id)
        board = team_store.load_board(team_id)
        member_name = team_store.member_name_for(board, context.session_id)
        if member_name is None:
            member_name = f"agent-{context.session_id[-6:]}"
        try:
            if action == "status":
                return ToolResult.success(
                    team_store.format_board(board, session_store=store),
                    data={"team_id": team_id},
                )
            if action == "create_task":
                task = team_store.create_task(
                    team_id,
                    title=str(arguments.get("title") or ""),
                    description=str(arguments.get("description") or ""),
                    owner=arguments.get("owner"),
                )
                return ToolResult.success(
                    f"Created task {task.id}: {task.title}",
                    data={"task_id": task.id, "team_id": team_id},
                )
            if action == "list_tasks":
                return ToolResult.success(
                    team_store.format_board(team_store.load_board(team_id), session_store=store),
                    data={"team_id": team_id},
                )
            if action == "update_task":
                task = team_store.update_task(
                    team_id,
                    str(arguments.get("task_id") or ""),
                    status=arguments.get("status"),
                    result=arguments.get("result"),
                    owner=arguments.get("owner"),
                )
                return ToolResult.success(
                    f"Updated {task.id}: {task.status}",
                    data={"task_id": task.id, "status": task.status},
                )
            if action == "spawn":
                return await self._spawn(context, team_id, member_name, arguments)
            if action == "message":
                message = team_store.send_message(
                    team_id,
                    sender_id=context.session_id,
                    sender_name=member_name,
                    recipient=str(arguments.get("to") or ""),
                    text=str(arguments.get("text") or ""),
                )
                return ToolResult.success(
                    f"Sent message to {message.recipient}",
                    data={"message_id": message.id, "team_id": team_id},
                )
            if action == "inbox":
                messages = team_store.inbox(
                    team_id,
                    session_id=context.session_id,
                    member_name=member_name,
                    include_read=bool(arguments.get("include_read", False)),
                )
                if not messages:
                    return ToolResult.success("No unread team messages.")
                lines = [
                    f"[{message.created_at}] {message.sender_name}: {message.text}"
                    for message in messages
                ]
                return ToolResult.success(
                    "\n".join(lines),
                    data={"messages": [message.model_dump(mode="json") for message in messages]},
                )
        except team_store.TeamError as exc:
            return ToolResult.failure(str(exc))
        return ToolResult.failure(
            "Unknown team action. Use status, create_task, list_tasks, update_task, "
            "spawn, message, or inbox."
        )

    async def _spawn(
        self,
        context: ToolContext,
        team_id: str,
        member_name: str,
        arguments: dict[str, Any],
    ) -> ToolResult:
        manager = context.subagent_manager
        if manager is None:
            return ToolResult.failure(
                "Teammates cannot spawn more teammates from this session; ask the lead."
            )
        name = str(arguments.get("name") or "").strip()
        prompt = str(arguments.get("prompt") or "").strip()
        if not name or any(char.isspace() for char in name):
            return ToolResult.failure("Teammate name must be a non-empty token without spaces")
        if not prompt:
            return ToolResult.failure("Teammate prompt must not be empty")
        role = str(arguments.get("role") or "general").strip().lower()
        if role not in {"general", "explore", "review"}:
            return ToolResult.failure("role must be general, explore, or review")
        board = team_store.load_board(team_id)
        if any(member.name == name for member in board.members):
            return ToolResult.failure(f"Teammate name already exists: {name}")
        task_id = arguments.get("task_id")
        if (
            isinstance(task_id, str)
            and task_id
            and not any(task.id == task_id for task in board.tasks)
        ):
            return ToolResult.failure(f"Unknown task: {task_id}")
        augmented = (
            f"{prompt}\n\n"
            f"You are teammate {name!r} on team {team_id}. "
            "Use the `team` tool to check status, read your inbox, update your task "
            f"(task_id={task_id or 'none'}), and message the lead. "
            "Report concrete results and verification."
        )
        try:
            result = await manager.run(
                role,
                augmented,
                description=name,
                background=True,
                task_call_id=context.tool_call_id,
            )
        except Exception as exc:
            return ToolResult.failure(f"Cannot spawn teammate: {exc}")
        if result.session_id is None:
            return ToolResult.failure("Subagent did not return a session id")
        member = team_store.register_member(
            team_id,
            name=name,
            session_id=result.session_id,
            role=role,
            task_id=task_id if isinstance(task_id, str) and task_id else None,
        )
        if isinstance(task_id, str) and task_id:
            team_store.update_task(team_id, task_id, status="in_progress", owner=name)
        return ToolResult.success(
            f"Spawned teammate {member.name} (session {member.session_id}).",
            data={
                "team_id": team_id,
                "name": member.name,
                "session_id": member.session_id,
                "role": member.role,
            },
        )


__all__ = ["TeamTool"]

"""Session state persistence and runtime notices for the agent loop."""

from __future__ import annotations

from typing import Any

from ...harness.memory import redact_secrets
from ...tools.base import TodoItem, ToolContext
from ..storage import Session, Store
from ..timing import timed
from ..types import Message
from ..working_memory import derive_working_memory
from .models import EventSink


def load_todos(store: Store, session: Session) -> list[TodoItem]:
    current = store.get_session(session.id)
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


def todos_payload(todos: list[TodoItem]) -> list[dict[str, Any]]:
    return [item.model_dump(mode="json") for item in todos]


async def sync_todos(store: Store, session: Session, context: ToolContext, emit: EventSink) -> None:
    current = store.get_session(session.id)
    metadata = dict(current.metadata) if current else {}
    metadata["todos"] = todos_payload(context.todos)
    store.update_session(session.id, metadata=metadata)
    await emit("todo.update", {"items": metadata["todos"]})


async def persist_todos(store: Store, session: Session, context: ToolContext) -> None:
    current = store.get_session(session.id)
    metadata = dict(current.metadata) if current else {}
    metadata["todos"] = todos_payload(context.todos)
    store.update_session(session.id, metadata=metadata)


async def persist_file_states(store: Store, session: Session, context: ToolContext) -> None:
    current = store.get_session(session.id)
    metadata = dict(current.metadata) if current else {}
    metadata["file_states"] = context.file_states.to_metadata()
    store.update_session(session.id, metadata=metadata)


async def persist_working_memory(
    store: Store,
    session: Session,
    context: ToolContext,
    *,
    prompt: str | None = None,
    messages: list[Message] | None = None,
) -> dict[str, Any]:
    current = store.get_session(session.id)
    metadata = dict(current.metadata) if current else {}
    previous = metadata.get("working_memory")
    source_messages = messages if messages is not None else store.get_messages(session.id)
    data = derive_working_memory(
        previous=previous if isinstance(previous, dict) else None,
        prompt=prompt,
        messages=source_messages,
        todos=context.todos,
        verify_report=context.verify_report,
    )
    metadata["working_memory"] = data
    store.update_session(session.id, metadata=metadata)
    return data


async def emit_checkpoint(store: Store, checkpoint_id: str, emit: EventSink) -> None:
    record = store.get_checkpoint(checkpoint_id)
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


async def session_hooks(context: ToolContext, event: str, reason: str) -> None:
    if context.hooks is None:
        return
    await timed(
        "hook",
        context.hooks.run(
            event,
            {"session_id": context.session_id, "cwd": str(context.workspace), "reason": reason},
        ),
    )


async def runtime_notice(
    store: Store,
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
    store.append_trajectory(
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

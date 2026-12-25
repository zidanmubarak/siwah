"""Shared team task board and inter-agent messages for multi-agent runs."""

from __future__ import annotations

import contextlib
import json
import os
import re
import threading
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from filelock import FileLock
from pydantic import BaseModel, ConfigDict, Field

from ..paths import harness_dir

_LOCK = threading.RLock()
TASK_STATUSES = ("todo", "in_progress", "done", "blocked")


class TeamError(RuntimeError):
    """Invalid team board operation."""


class TeamTask(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    title: str
    description: str = ""
    status: str = "todo"
    owner: str | None = None
    result: str = ""
    created_at: str = ""
    updated_at: str = ""


class TeamMember(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str
    session_id: str
    role: str = "general"
    task_id: str | None = None
    status: str = "running"
    created_at: str = ""


class TeamMessage(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    sender_id: str
    sender_name: str
    recipient: str
    text: str
    created_at: str = ""
    read: bool = False


class TeamBoard(BaseModel):
    model_config = ConfigDict(extra="ignore")

    team_id: str
    tasks: list[TeamTask] = Field(default_factory=list)
    members: list[TeamMember] = Field(default_factory=list)
    messages: list[TeamMessage] = Field(default_factory=list)


def team_id_for(store: Any, session_id: str) -> str:
    current = session_id
    seen: set[str] = set()
    for _ in range(12):
        if current in seen:
            break
        seen.add(current)
        session = store.get_session(current)
        if session is None:
            return current
        metadata = session.metadata or {}
        parent = metadata.get("parent_session_id")
        if not isinstance(parent, str) or not parent:
            return current
        current = parent
    return current


def board_path(team_id: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", team_id)[:120] or "team"
    return harness_dir() / "teams" / f"{safe}.json"


@contextlib.contextmanager
def board_lock(team_id: str) -> Iterator[None]:
    path = board_path(team_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = FileLock(str(path) + ".lock", timeout=10)
    with _LOCK, lock:
        yield


def load_board(team_id: str) -> TeamBoard:
    path = board_path(team_id)
    with _LOCK:
        if not path.is_file():
            return TeamBoard(team_id=team_id)
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return TeamBoard(team_id=team_id)
        if not isinstance(payload, dict):
            return TeamBoard(team_id=team_id)
        payload.setdefault("team_id", team_id)
        try:
            return TeamBoard.model_validate(payload)
        except Exception:
            return TeamBoard(team_id=team_id)


def save_board(board: TeamBoard) -> None:
    path = board_path(board.team_id)
    with _LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(f".{uuid.uuid4().hex[:8]}.tmp")
        temporary.write_text(board.model_dump_json(indent=2), encoding="utf-8")
        with contextlib.suppress(OSError):
            os.chmod(temporary, 0o600)
        os.replace(temporary, path)


def create_task(
    team_id: str,
    *,
    title: str,
    description: str = "",
    owner: str | None = None,
) -> TeamTask:
    title = title.strip()
    if not title:
        raise TeamError("Task title must not be empty")
    with board_lock(team_id):
        board = load_board(team_id)
        next_number = len(board.tasks) + 1
        existing = {task.id for task in board.tasks}
        while f"t{next_number}" in existing:
            next_number += 1
        now = _now()
        task = TeamTask(
            id=f"t{next_number}",
            title=title,
            description=description.strip(),
            owner=owner.strip() if isinstance(owner, str) and owner.strip() else None,
            created_at=now,
            updated_at=now,
        )
        board.tasks.append(task)
        save_board(board)
    return task


def update_task(
    team_id: str,
    task_id: str,
    *,
    status: str | None = None,
    result: str | None = None,
    owner: str | None = None,
) -> TeamTask:
    if status is not None and status not in TASK_STATUSES:
        raise TeamError(f"status must be one of {', '.join(TASK_STATUSES)}")
    with board_lock(team_id):
        board = load_board(team_id)
        task = next((item for item in board.tasks if item.id == task_id), None)
        if task is None:
            raise TeamError(f"Unknown task: {task_id}")
        if status is not None:
            task.status = status
        if result is not None:
            task.result = result.strip()
        if owner is not None:
            task.owner = owner.strip() or None
        task.updated_at = _now()
        save_board(board)
    return task


def register_member(
    team_id: str,
    *,
    name: str,
    session_id: str,
    role: str = "general",
    task_id: str | None = None,
) -> TeamMember:
    with board_lock(team_id):
        board = load_board(team_id)
        existing = next(
            (item for item in board.members if item.name == name or item.session_id == session_id),
            None,
        )
        if existing is not None:
            existing.session_id = session_id
            existing.role = role
            existing.task_id = task_id or existing.task_id
            existing.status = "running"
            save_board(board)
            return existing
        member = TeamMember(
            name=name,
            session_id=session_id,
            role=role,
            task_id=task_id,
            created_at=_now(),
        )
        board.members.append(member)
        save_board(board)
        return member


def send_message(
    team_id: str,
    *,
    sender_id: str,
    sender_name: str,
    recipient: str,
    text: str,
) -> TeamMessage:
    recipient = recipient.strip()
    text = text.strip()
    if not recipient:
        raise TeamError("Message recipient must not be empty")
    if not text:
        raise TeamError("Message text must not be empty")
    with board_lock(team_id):
        board = load_board(team_id)
        message = TeamMessage(
            id=f"m{uuid.uuid4().hex[:8]}",
            sender_id=sender_id,
            sender_name=sender_name,
            recipient=recipient,
            text=text,
            created_at=_now(),
        )
        board.messages.append(message)
        if len(board.messages) > 500:
            board.messages = board.messages[-500:]
        save_board(board)
    return message


def inbox(
    team_id: str,
    *,
    session_id: str,
    member_name: str | None = None,
    include_read: bool = False,
    mark_read: bool = True,
) -> list[TeamMessage]:
    lock = board_lock(team_id) if mark_read else contextlib.nullcontext()
    with lock:
        board = load_board(team_id)
        aliases = {session_id, "all", "everyone"}
        if member_name:
            aliases.add(member_name)
        if session_id == team_id:
            aliases.add("lead")
        selected: list[TeamMessage] = []
        changed = False
        for message in board.messages:
            if message.recipient not in aliases:
                continue
            if message.read and not include_read:
                continue
            selected.append(message)
            if mark_read and not message.read:
                message.read = True
                changed = True
        if changed:
            save_board(board)
        return selected


def member_name_for(board: TeamBoard, session_id: str) -> str | None:
    member = next((item for item in board.members if item.session_id == session_id), None)
    if member is not None:
        return member.name
    return "lead" if session_id == board.team_id else None


def format_board(board: TeamBoard, *, session_store: Any | None = None) -> str:
    lines: list[str] = [f"Team {board.team_id}"]
    lines.append("Tasks:")
    if not board.tasks:
        lines.append("  (none)")
    for task in board.tasks:
        owner = f" owner={task.owner}" if task.owner else ""
        lines.append(f"  [{task.id}] {task.status}{owner}: {task.title}")
        if task.description:
            lines.append(f"      {task.description}")
        if task.result:
            lines.append(f"      result: {task.result[:500]}")
    lines.append("Members:")
    if not board.members:
        lines.append("  (none)")
    for member in board.members:
        status = member.status
        if session_store is not None:
            child = session_store.get_session(member.session_id)
            if child is not None:
                status = child.status
        task = f" task={member.task_id}" if member.task_id else ""
        lines.append(f"  {member.name} ({member.role}) {status}{task} session={member.session_id}")
    unread = sum(1 for message in board.messages if not message.read)
    lines.append(f"Messages: {len(board.messages)} total, {unread} unread")
    return "\n".join(lines)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


__all__ = [
    "TASK_STATUSES",
    "TeamBoard",
    "TeamError",
    "TeamMember",
    "TeamMessage",
    "TeamTask",
    "board_lock",
    "board_path",
    "create_task",
    "format_board",
    "inbox",
    "load_board",
    "member_name_for",
    "register_member",
    "save_board",
    "send_message",
    "team_id_for",
    "update_task",
]

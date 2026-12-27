"""Persisted task records, lifecycle transitions, and bounded output storage."""

from __future__ import annotations

import contextlib
import json
import math
import re
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from ..redaction import redact_data, redact_secrets
from .storage import Store

TaskStatus = Literal["pending", "running", "completed", "failed", "cancelled"]
TERMINAL_STATUSES: frozenset[str] = frozenset({"completed", "failed", "cancelled"})
TASK_STATUSES = ("pending", "running", "completed", "failed", "cancelled")
TASK_TYPES = ("agent", "shell", "workflow")
LEGACY_TASK_STATUSES = {
    "queued": "pending",
    "in_progress": "running",
    "ok": "completed",
    "done": "completed",
    "finished": "completed",
    "error": "failed",
    "killed": "cancelled",
    "aborted": "cancelled",
    "canceled": "cancelled",
}

MAX_TASK_TITLE = 200
MAX_TASK_DESCRIPTION = 4_000
MAX_TASK_PROGRESS = 500
MAX_TASK_ERROR = 1_000
MAX_TASK_METADATA_JSON = 2_000
MAX_OUTPUT_PREVIEW = 4_000
MAX_OUTPUT_BYTES = 2_000_000
MAX_OUTPUT_READ = 1_000_000
MAX_TASKS_PER_SESSION = 200
MIN_OUTPUT_EVENT_INTERVAL_S = 0.25

_TASK_ID = re.compile(r"^task_[a-z0-9][a-z0-9_]{0,80}$")
_TASK_TYPE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
_IDENTIFIER = re.compile(r"^[A-Za-z0-9_.:@-]{1,128}$")
_SENSITIVE_KEY = re.compile(
    r"(secret|token|password|passwd|api[_-]?key|auth|credential|private[_-]?key|environment|env$)",
    re.IGNORECASE,
)
_TERMINAL_ESCAPES = re.compile(
    r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-?]*[ -/]*[@-~]|[\x00-\x08\x0b-\x1f\x7f]"
)

TaskPublisher = Callable[[str, str, dict[str, Any]], Awaitable[None]]


class TaskError(ValueError):
    """Base error for invalid task operations."""


class TaskNotFound(TaskError):
    pass


class TaskStateError(TaskError):
    pass


class TaskNotCancellableError(TaskError):
    pass


class TaskCancelUnconfirmedError(TaskError):
    pass


class TaskRecord(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    type: str
    parent_session_id: str
    child_session_id: str | None = None
    originating_tool_call_id: str | None = None
    title: str = ""
    description: str = ""
    status: TaskStatus = "pending"
    progress_message: str | None = None
    created_at: str
    started_at: str | None = None
    updated_at: str
    completed_at: str | None = None
    output_reference: dict[str, Any] = Field(default_factory=dict)
    output_preview: str | None = None
    error: str | None = None
    cancel_supported: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)


def _now() -> str:
    return datetime.now(UTC).isoformat()


def normalize_task_status(value: Any, *, strict: bool = False) -> TaskStatus:
    if isinstance(value, str):
        key = value.strip().lower()
        if key in TASK_STATUSES:
            return key  # type: ignore[return-value]
        if key in LEGACY_TASK_STATUSES:
            return LEGACY_TASK_STATUSES[key]  # type: ignore[return-value]
    if strict:
        raise TaskStateError(f"Unknown task status: {value!r}")
    return "failed"


def _validate_identifier(value: Any, label: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not _IDENTIFIER.fullmatch(value):
        raise TaskError(f"Invalid {label}")
    return value


def _single_line(value: Any, limit: int) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        value = str(value)
    return " ".join(redact_secrets(value).split())[:limit]


def _clean_text(value: Any, limit: int) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        value = str(value)
    return redact_secrets(value.replace("\x00", "")).strip()[:limit]


def _sanitize_value(value: Any, depth: int = 0) -> Any:
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value if abs(value) <= 10**15 else None
    if isinstance(value, float):
        return value if math.isfinite(value) and abs(value) <= 1e15 else None
    if isinstance(value, str):
        return redact_secrets(value.replace("\x00", ""))[:200]
    if isinstance(value, (list, tuple)) and depth < 2:
        return [_sanitize_value(item, depth + 1) for item in value[:4]]
    if isinstance(value, dict) and depth < 2:
        cleaned: dict[str, Any] = {}
        for key, item in list(value.items())[:8]:
            if not isinstance(key, str) or len(key) > 64 or _SENSITIVE_KEY.search(key):
                continue
            cleaned[key] = _sanitize_value(item, depth + 1)
        return cleaned
    return None


def sanitize_task_metadata(metadata: Any) -> dict[str, Any]:
    if not isinstance(metadata, dict):
        return {}
    cleaned = _sanitize_value(metadata, 0)
    if not isinstance(cleaned, dict) or not cleaned:
        return {}
    encoded = json.dumps(cleaned, ensure_ascii=False, separators=(",", ":"))
    if len(encoded) > MAX_TASK_METADATA_JSON:
        return {}
    return cleaned


def _sanitize_reference(reference: Any) -> dict[str, Any]:
    if not isinstance(reference, dict) or not reference:
        return {}
    cleaned = _sanitize_value(reference, 0)
    if not isinstance(cleaned, dict):
        return {}
    encoded = json.dumps(cleaned, ensure_ascii=False, separators=(",", ":"))
    if len(encoded) > 1_000:
        return {}
    return cleaned


def _strip_terminal(value: str) -> str:
    return _TERMINAL_ESCAPES.sub("", value)


def agent_task_id(child_session_id: str) -> str:
    raw = child_session_id[4:] if child_session_id.startswith("ses_") else child_session_id
    suffix = re.sub(r"[^a-z0-9]", "", raw.lower())[-24:] or "unknown"
    return f"task_agent_{suffix}"


def shell_task_id(job_id: str) -> str:
    raw = job_id[4:] if job_id.startswith("job_") else job_id
    suffix = re.sub(r"[^a-z0-9]", "", raw.lower())[-24:] or "unknown"
    return f"task_shell_{suffix}"


class TaskService:
    def __init__(
        self,
        store: Store,
        *,
        publish: TaskPublisher | None = None,
        output_dir: Path | str | None = None,
        max_output_bytes: int = MAX_OUTPUT_BYTES,
        max_tasks_per_session: int = MAX_TASKS_PER_SESSION,
    ) -> None:
        self.store = store
        self.publish = publish
        self.output_dir = (
            Path(output_dir) if output_dir is not None else Path(store.path).parent / "task-outputs"
        )
        self.max_output_bytes = max(1_024, int(max_output_bytes))
        self.max_tasks_per_session = max(1, int(max_tasks_per_session))
        self._last_output_event: dict[str, float] = {}

    # ------------------------------------------------------------------
    # Reads
    # ------------------------------------------------------------------
    def get(self, task_id: str) -> TaskRecord | None:
        if not isinstance(task_id, str) or not _TASK_ID.fullmatch(task_id):
            return None
        raw = self.store.get_task(task_id)
        return self._record(raw) if raw is not None else None

    def require(self, task_id: str) -> TaskRecord:
        task = self.get(task_id)
        if task is None:
            raise TaskNotFound(f"Unknown task: {task_id}")
        return task

    def get_for_session(self, parent_session_id: str, task_id: str) -> TaskRecord | None:
        task = self.get(task_id)
        if task is None or task.parent_session_id != parent_session_id:
            return None
        return task

    def list(
        self,
        parent_session_id: str,
        *,
        include_terminal: bool = True,
        limit: int = 100,
    ) -> list[TaskRecord]:
        capped = max(1, min(int(limit), self.max_tasks_per_session * 2))
        records = [self._record(item) for item in self.store.list_tasks(parent_session_id, capped)]
        if not include_terminal:
            records = [record for record in records if record.status not in TERMINAL_STATUSES]
        return records

    def read_output(
        self, task: TaskRecord, *, offset: int = 0, limit: int = 200_000
    ) -> dict[str, Any]:
        offset = max(0, int(offset)) if isinstance(offset, int) else 0
        limit = min(max(1, int(limit)), MAX_OUTPUT_READ) if isinstance(limit, int) else 200_000
        reference = task.output_reference if isinstance(task.output_reference, dict) else {}
        kind = str(reference.get("kind") or "")
        if kind == "session" and task.child_session_id:
            messages = self.store.get_messages(task.child_session_id)
            text = next(
                (
                    message.content or ""
                    for message in reversed(messages)
                    if message.role == "assistant" and (message.content or "").strip()
                ),
                "",
            )
            chunk = text[offset : offset + limit]
            return {
                "task_id": task.id,
                "kind": "session",
                "available": bool(text),
                "text": chunk,
                "offset": offset,
                "bytes": len(text.encode("utf-8")),
                "truncated": False,
                "complete": offset + len(chunk) >= len(text),
                "preview": task.output_preview,
                "child_session_id": task.child_session_id,
                "output_reference": reference,
            }
        path = self.output_path(task.id) if kind == "file" else None
        if path is not None:
            try:
                raw = path.read_bytes()
            except OSError:
                raw = None
            if raw is not None:
                text = raw.decode("utf-8", errors="replace")
                chunk = text[offset : offset + limit]
                return {
                    "task_id": task.id,
                    "kind": "file",
                    "available": True,
                    "text": chunk,
                    "offset": offset,
                    "bytes": len(raw),
                    "truncated": bool(reference.get("truncated")),
                    "complete": offset + len(chunk) >= len(text),
                    "preview": task.output_preview,
                    "child_session_id": task.child_session_id,
                    "output_reference": reference,
                }
        return {
            "task_id": task.id,
            "kind": kind or "none",
            "available": False,
            "text": "",
            "offset": offset,
            "bytes": 0,
            "truncated": False,
            "complete": True,
            "preview": task.output_preview,
            "child_session_id": task.child_session_id,
            "output_reference": reference,
        }

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    async def create(
        self,
        *,
        parent_session_id: str,
        type: str = "agent",
        title: str = "",
        description: str = "",
        child_session_id: str | None = None,
        originating_tool_call_id: str | None = None,
        cancel_supported: bool = False,
        metadata: dict[str, Any] | None = None,
        output_reference: dict[str, Any] | None = None,
        task_id: str | None = None,
    ) -> TaskRecord:
        parent = _validate_identifier(parent_session_id, "parent_session_id")
        if parent is None:
            raise TaskError("parent_session_id is required")
        if not isinstance(type, str) or not _TASK_TYPE.fullmatch(type):
            raise TaskError(f"Invalid task type: {type!r}")
        child = _validate_identifier(child_session_id, "child_session_id")
        tool_call = _validate_identifier(originating_tool_call_id, "originating_tool_call_id")
        if task_id is None:
            task_id = f"task_{type}_{uuid.uuid4().hex[:16]}"
        if not isinstance(task_id, str) or not _TASK_ID.fullmatch(task_id):
            raise TaskError(f"Invalid task id: {task_id!r}")
        if self.store.get_task(task_id) is not None:
            raise TaskStateError(f"Task already exists: {task_id}")
        now = _now()
        record = TaskRecord(
            id=task_id,
            type=type,
            parent_session_id=parent,
            child_session_id=child,
            originating_tool_call_id=tool_call,
            title=_single_line(title, MAX_TASK_TITLE) or f"{type} task",
            description=_clean_text(description, MAX_TASK_DESCRIPTION),
            status="pending",
            created_at=now,
            updated_at=now,
            output_reference=_sanitize_reference(output_reference),
            cancel_supported=bool(cancel_supported),
            metadata=sanitize_task_metadata(metadata),
        )
        self.store.create_task(record.model_dump(mode="json"))
        await self._emit(record.parent_session_id, "task.created", self._event_data(record))
        return record

    async def start(
        self,
        task_id: str,
        *,
        progress_message: str | None = None,
        started_at: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> TaskRecord:
        task = self.require(task_id)
        if task.status == "running":
            return task
        if task.status in TERMINAL_STATUSES:
            raise TaskStateError(f"Cannot start terminal task {task_id} ({task.status})")
        now = _now()
        updates: dict[str, Any] = {
            "status": "running",
            "started_at": started_at if isinstance(started_at, str) and started_at else now,
            "updated_at": now,
            "progress_message": _single_line(progress_message, MAX_TASK_PROGRESS) or None,
        }
        if metadata is not None:
            updates["metadata"] = sanitize_task_metadata({**task.metadata, **metadata})
        record = task.model_copy(update=updates)
        self.store.save_task(record.model_dump(mode="json"))
        await self._emit(
            record.parent_session_id,
            "task.started",
            self._event_data(record),
        )
        return record

    async def progress(
        self,
        task_id: str,
        message: str | None,
        *,
        metadata: dict[str, Any] | None = None,
    ) -> TaskRecord:
        task = self.require(task_id)
        if task.status != "running":
            return task
        clean = _single_line(message, MAX_TASK_PROGRESS) or None
        cleaned_metadata = (
            sanitize_task_metadata({**task.metadata, **metadata}) if metadata is not None else None
        )
        if clean == task.progress_message and (
            cleaned_metadata is None or cleaned_metadata == task.metadata
        ):
            return task
        now = _now()
        updates: dict[str, Any] = {
            "progress_message": clean,
            "updated_at": now,
        }
        if cleaned_metadata is not None:
            updates["metadata"] = cleaned_metadata
        record = task.model_copy(update=updates)
        self.store.save_task(record.model_dump(mode="json"))
        await self._emit(
            record.parent_session_id,
            "task.progress",
            self._event_data(record, extra={"message": clean}),
        )
        return record

    async def permission_required(
        self,
        task_id: str,
        *,
        tool: str,
        preview: Any = None,
        request_id: str | None = None,
        kind: str | None = None,
    ) -> TaskRecord:
        task = self.require(task_id)
        if task.status != "running":
            return task
        clean_tool = _single_line(tool, 80) or "tool"
        if isinstance(preview, dict):
            preview_text = json.dumps(preview, ensure_ascii=False)
            clean_preview = _clean_text(preview_text, MAX_TASK_PROGRESS)
        else:
            clean_preview = _clean_text(preview, MAX_TASK_PROGRESS)
        clean_request = _validate_identifier(request_id, "request_id") if request_id else None
        clean_kind = _single_line(kind, 32) or None
        now = _now()
        record = task.model_copy(
            update={
                "progress_message": f"Waiting for permission: {clean_tool}",
                "updated_at": now,
            }
        )
        self.store.save_task(record.model_dump(mode="json"))
        await self._emit(
            record.parent_session_id,
            "task.permission_required",
            self._event_data(
                record,
                extra={
                    "tool": clean_tool,
                    "preview": clean_preview,
                    "request_id": clean_request,
                    "kind": clean_kind,
                },
            ),
        )
        return record

    async def record_output(
        self,
        task_id: str,
        text: str,
        *,
        force: bool = False,
        publish: bool = True,
    ) -> TaskRecord:
        task = self.require(task_id)
        if task.status in TERMINAL_STATUSES or not isinstance(text, str) or not text:
            return task
        clean = _strip_terminal(redact_secrets(text.replace("\x00", "")))
        if not clean:
            return task
        path = self.output_path(task_id)
        data = clean.encode("utf-8")
        reference = dict(task.output_reference) if isinstance(task.output_reference, dict) else {}
        truncated = bool(reference.get("truncated"))
        written: int | None = None
        try:
            existing = path.stat().st_size if path.exists() else 0
            remaining = self.max_output_bytes - existing
            if remaining > 0:
                path.parent.mkdir(parents=True, exist_ok=True)
                chunk = data[:remaining]
                with path.open("ab") as handle:
                    handle.write(chunk)
                written = existing + len(chunk)
                if len(data) > len(chunk):
                    truncated = True
            else:
                written = existing
                truncated = True
        except OSError:
            written = None
        if written is not None:
            reference.update(
                {"kind": "file", "id": task_id, "bytes": written, "truncated": truncated}
            )
        preview = ((task.output_preview or "") + clean)[-MAX_OUTPUT_PREVIEW:]
        now = _now()
        update: dict[str, Any] = {"output_preview": preview, "updated_at": now}
        if written is not None:
            update["output_reference"] = reference
        record = task.model_copy(update=update)
        self.store.save_task(record.model_dump(mode="json"))
        if publish:
            last = self._last_output_event.get(task_id, 0.0)
            current = time.monotonic()
            if force or last == 0.0 or current - last >= MIN_OUTPUT_EVENT_INTERVAL_S:
                self._last_output_event[task_id] = current
                pending = reference.get("bytes")
                reported = (
                    written
                    if written is not None
                    else int(pending if isinstance(pending, int) else 0)
                )
                await self._emit(
                    record.parent_session_id,
                    "task.output",
                    self._event_data(
                        record,
                        extra={
                            "chunk": clean[-MAX_OUTPUT_PREVIEW:],
                            "bytes": reported,
                            "truncated": truncated,
                        },
                    ),
                )
        return record

    async def complete(
        self,
        task_id: str,
        *,
        text: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> TaskRecord:
        task = self.require(task_id)
        if task.status == "completed":
            return task
        if task.status in TERMINAL_STATUSES:
            return task
        if task.status != "running":
            raise TaskStateError(f"Cannot complete task in status {task.status}")
        now = _now()
        updates: dict[str, Any] = {
            "status": "completed",
            "completed_at": now,
            "updated_at": now,
            "error": None,
        }
        if text is not None:
            clean_text = _clean_text(text, MAX_OUTPUT_PREVIEW)
            if clean_text:
                updates["output_preview"] = clean_text
        if metadata is not None:
            updates["metadata"] = sanitize_task_metadata({**task.metadata, **metadata})
        record = task.model_copy(update=updates)
        self.store.save_task(record.model_dump(mode="json"))
        self._prune(record.parent_session_id, protect=record.id)
        self._last_output_event.pop(record.id, None)
        await self._emit(
            record.parent_session_id,
            "task.completed",
            self._event_data(
                record,
                extra={
                    "output_preview": record.output_preview,
                    "output_reference": record.output_reference,
                },
            ),
        )
        return record

    async def fail(
        self,
        task_id: str,
        error: str | None,
        *,
        metadata: dict[str, Any] | None = None,
    ) -> TaskRecord:
        task = self.require(task_id)
        if task.status == "failed":
            return task
        if task.status in TERMINAL_STATUSES:
            return task
        if task.status not in {"pending", "running"}:
            raise TaskStateError(f"Cannot fail task in status {task.status}")
        now = _now()
        updates: dict[str, Any] = {
            "status": "failed",
            "completed_at": now,
            "updated_at": now,
            "error": _clean_text(error, MAX_TASK_ERROR) or "Task failed",
        }
        if metadata is not None:
            updates["metadata"] = sanitize_task_metadata({**task.metadata, **metadata})
        record = task.model_copy(update=updates)
        self.store.save_task(record.model_dump(mode="json"))
        self._prune(record.parent_session_id, protect=record.id)
        self._last_output_event.pop(record.id, None)
        await self._emit(
            record.parent_session_id,
            "task.failed",
            self._event_data(record, extra={"output_reference": record.output_reference}),
        )
        return record

    async def cancel(self, task_id: str, *, reason: str | None = None) -> TaskRecord:
        task = self.require(task_id)
        if task.status == "cancelled":
            return task
        if task.status in TERMINAL_STATUSES:
            return task
        if task.status not in {"pending", "running"}:
            raise TaskStateError(f"Cannot cancel task in status {task.status}")
        now = _now()
        clean_reason = _clean_text(reason, MAX_TASK_ERROR) or None
        record = task.model_copy(
            update={
                "status": "cancelled",
                "completed_at": now,
                "updated_at": now,
                "error": clean_reason,
            }
        )
        self.store.save_task(record.model_dump(mode="json"))
        self._prune(record.parent_session_id, protect=record.id)
        self._last_output_event.pop(record.id, None)
        await self._emit(
            record.parent_session_id,
            "task.cancelled",
            self._event_data(record, extra={"output_reference": record.output_reference}),
        )
        return record

    def reconcile_interrupted(self) -> list[TaskRecord]:
        recovered: list[TaskRecord] = []
        now = _now()
        for raw in self.store.open_tasks():
            task = self._record(raw)
            if task.status not in {"pending", "running"}:
                if str(raw.get("status")) != task.status:
                    self.store.save_task(task.model_dump(mode="json"))
                continue
            metadata = sanitize_task_metadata(
                {
                    **task.metadata,
                    "recovery": {
                        "action": "interrupted",
                        "from_status": task.status,
                        "at": now,
                    },
                }
            )
            record = task.model_copy(
                update={
                    "status": "failed",
                    "completed_at": now,
                    "updated_at": now,
                    "error": "Interrupted by daemon restart before this task finished.",
                    "metadata": metadata,
                }
            )
            self.store.save_task(record.model_dump(mode="json"))
            recovered.append(record)
        return recovered

    # ------------------------------------------------------------------
    # Output storage
    # ------------------------------------------------------------------
    def output_path(self, task_id: str) -> Path:
        if not isinstance(task_id, str) or not _TASK_ID.fullmatch(task_id):
            raise TaskError("Invalid task id for output storage")
        root = self.output_dir.resolve()
        path = (root / f"{task_id}.log").resolve()
        if path.parent != root:
            raise TaskError("Invalid task output path")
        return path

    def _prune(self, parent_session_id: str, *, protect: str | None = None) -> None:
        terminal = [
            task_id
            for task_id in self.store.terminal_task_ids(parent_session_id)
            if task_id != protect
        ]
        keep = max(0, self.max_tasks_per_session - (1 if protect else 0))
        for task_id in terminal[: max(0, len(terminal) - keep)]:
            self.store.delete_task(task_id)
            self._remove_output(task_id)

    def _remove_output(self, task_id: str) -> None:
        try:
            path = self.output_path(task_id)
        except TaskError:
            return
        with contextlib.suppress(OSError):
            path.unlink(missing_ok=True)

    def _record(self, raw: dict[str, Any]) -> TaskRecord:
        data = raw if isinstance(raw, dict) else {}
        now = _now()
        identifier = data.get("id")
        task_type = data.get("type")
        if not isinstance(task_type, str) or not _TASK_TYPE.fullmatch(task_type):
            task_type = "agent"
        parent = data.get("parent_session_id")
        if not isinstance(parent, str):
            parent = ""
        created = data.get("created_at")
        updated = data.get("updated_at")
        started = data.get("started_at")
        completed = data.get("completed_at")
        preview_raw = data.get("output_preview")
        error_raw = data.get("error")
        title = _single_line(data.get("title"), MAX_TASK_TITLE) or f"{task_type} task"
        description = _clean_text(data.get("description"), MAX_TASK_DESCRIPTION)
        progress = _single_line(data.get("progress_message"), MAX_TASK_PROGRESS) or None
        error = _clean_text(error_raw, MAX_TASK_ERROR) or None if error_raw is not None else None
        preview = (
            _strip_terminal(redact_secrets(preview_raw.replace("\x00", "")))[-MAX_OUTPUT_PREVIEW:]
            if isinstance(preview_raw, str) and preview_raw
            else None
        )
        return TaskRecord(
            id=identifier if isinstance(identifier, str) else "",
            type=task_type,
            parent_session_id=parent,
            child_session_id=(
                data.get("child_session_id")
                if isinstance(data.get("child_session_id"), str)
                and _IDENTIFIER.fullmatch(data["child_session_id"])
                else None
            ),
            originating_tool_call_id=(
                data.get("originating_tool_call_id")
                if isinstance(data.get("originating_tool_call_id"), str)
                and _IDENTIFIER.fullmatch(data["originating_tool_call_id"])
                else None
            ),
            title=title,
            description=description,
            status=normalize_task_status(data.get("status")),
            progress_message=progress,
            created_at=created if isinstance(created, str) and created else now,
            started_at=started if isinstance(started, str) and started else None,
            updated_at=updated if isinstance(updated, str) and updated else now,
            completed_at=completed if isinstance(completed, str) and completed else None,
            output_reference=_sanitize_reference(data.get("output_reference")),
            output_preview=preview or None,
            error=error,
            cancel_supported=bool(data.get("cancel_supported")),
            metadata=sanitize_task_metadata(data.get("metadata")),
        )

    def _event_data(
        self, task: TaskRecord, *, extra: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": task.id,
            "type": task.type,
            "parent_session_id": task.parent_session_id,
            "child_session_id": task.child_session_id,
            "originating_tool_call_id": task.originating_tool_call_id,
            "title": task.title,
            "status": task.status,
            "progress_message": task.progress_message,
            "created_at": task.created_at,
            "started_at": task.started_at,
            "updated_at": task.updated_at,
            "completed_at": task.completed_at,
            "output_reference": task.output_reference,
            "output_preview": task.output_preview,
            "error": task.error,
            "cancel_supported": task.cancel_supported,
        }
        if extra:
            data.update(extra)
        return data

    async def _emit(self, session_id: str, event_type: str, data: dict[str, Any]) -> None:
        if self.publish is None:
            return
        await self.publish(session_id, event_type, redact_data(data))


__all__ = [
    "LEGACY_TASK_STATUSES",
    "MAX_TASKS_PER_SESSION",
    "MAX_OUTPUT_BYTES",
    "TASK_STATUSES",
    "TASK_TYPES",
    "TERMINAL_STATUSES",
    "TaskCancelUnconfirmedError",
    "TaskError",
    "TaskNotCancellableError",
    "TaskNotFound",
    "TaskRecord",
    "TaskService",
    "TaskStateError",
    "TaskStatus",
    "agent_task_id",
    "normalize_task_status",
    "sanitize_task_metadata",
    "shell_task_id",
]

"""In-memory event bus with replay for SSE clients."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections import deque
from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from typing import Any

from ..core.subagents import REPORT_TEXT_LIMIT
from ..redaction import redact_data
from .schema import EventEnvelope

_TOOL_ACTIVITY_HISTORY = 128
_TOOL_ACTIVITY_TRACE_LIMIT = 8_000
_TOOL_ACTIVITY_DESCRIPTION_LIMIT = 200
_ACTOR_EVENT_LIMIT = 80
_ACTOR_MESSAGE_LIMIT = 12_000
_ACTOR_TOOL_OUTPUT_LIMIT = 4_000
_ACTOR_JOB_TAIL_LIMIT = 4_000
_ACTOR_DIFF_LIMIT = 12_000
_ACTOR_NOTICE_LIMIT = 2_000
_ACTOR_SUMMARY_LIMIT = 500
_ACTOR_COALESCED_KINDS = frozenset({"message", "tool", "job"})
_ACTOR_ACTIVE_STATUSES = frozenset({"running", "pending"})


def _is_terminal_activity(entry: dict[str, Any]) -> bool:
    data = entry.get("data")
    if not isinstance(data, dict):
        return False
    status = data.get("status")
    return status in {"completed", "failed", "killed", "error", "cancelled"}


def _int_value(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _bounded_trace(value: str) -> str:
    if len(value) <= _TOOL_ACTIVITY_TRACE_LIMIT:
        return value
    prefix = "[earlier activity omitted]\n"
    return prefix + value[-(_TOOL_ACTIVITY_TRACE_LIMIT - len(prefix)) :]


def _append_trace(trace: str, entry: str) -> str:
    if not entry:
        return trace
    separator = "\n" if trace and not trace.endswith("\n") else ""
    return _bounded_trace(f"{trace}{separator}{entry}\n")


def _append_trace_chunk(trace: str, chunk: str) -> str:
    return _bounded_trace(trace + chunk) if chunk else trace


def _bounded_actor_text(value: Any, limit: int, *, tail: bool = False) -> str:
    text = str(value or "")
    if len(text) <= limit:
        return text
    return text[-limit:] if tail else text[:limit]


def _actor_events(prev_data: dict[str, Any]) -> list[dict[str, Any]]:
    raw = prev_data.get("events")
    if not isinstance(raw, list):
        return []
    return [dict(event) for event in raw if isinstance(event, dict)]


def _prune_actor_events(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if len(events) <= _ACTOR_EVENT_LIMIT:
        return events
    last_message = max(
        (index for index, event in enumerate(events) if event.get("kind") == "message"),
        default=-1,
    )
    active = {
        index
        for index, event in enumerate(events)
        if event.get("kind") in {"tool", "job"} and event.get("status") in _ACTOR_ACTIVE_STATUSES
    }
    excess = len(events) - _ACTOR_EVENT_LIMIT
    dropped: set[int] = set()

    def drop_oldest(predicate: Any) -> None:
        for index, event in enumerate(events):
            if len(dropped) >= excess:
                return
            if index not in dropped and predicate(index, event):
                dropped.add(index)

    # Drop old tool/job/diff/notice rows before losing Markdown messages.
    drop_oldest(lambda index, event: index not in active and event.get("kind") != "message")
    # If messages alone exceed the cap, retain the newest ones and the last message.
    drop_oldest(lambda index, event: event.get("kind") == "message" and index != last_message)
    drop_oldest(lambda _index, _event: True)
    return [event for index, event in enumerate(events) if index not in dropped]


def _settle_actor_events(events: list[dict[str, Any]], status: str) -> list[dict[str, Any]]:
    if status in {"cancelled", "canceled", "killed"}:
        tool_status, job_status = "cancelled", "cancelled"
    elif status in {"error", "failed"}:
        tool_status, job_status = "error", "failed"
    elif status in {"completed", "ok", "done", "finished"}:
        tool_status, job_status = "ok", "completed"
    else:
        return events
    settled: list[dict[str, Any]] = []
    for event in events:
        item = dict(event)
        kind = item.get("kind")
        if kind == "message":
            item["done"] = True
        elif kind == "tool" and item.get("status") in _ACTOR_ACTIVE_STATUSES:
            item["status"] = tool_status
        elif kind == "job" and item.get("status") in _ACTOR_ACTIVE_STATUSES:
            item["status"] = job_status
        settled.append(item)
    return settled


def _find_actor_event(events: list[dict[str, Any]], kind: str, event_id: str) -> int:
    for index, event in enumerate(events):
        if event.get("kind") == kind and event.get("id") == event_id:
            return index
    return -1


def _upsert_actor_event(
    events: list[dict[str, Any]], event: dict[str, Any]
) -> list[dict[str, Any]]:
    kind, event_id = event.get("kind"), event.get("id")
    updated = [dict(item) for item in events]
    index = -1
    if kind in _ACTOR_COALESCED_KINDS and isinstance(event_id, str) and event_id:
        index = _find_actor_event(updated, kind, event_id)
    if index >= 0:
        updated[index].update(event)
    else:
        updated.append(event)
    return _prune_actor_events(updated)


def _apply_message_event(
    events: list[dict[str, Any]], nested_type: str, nested: dict[str, Any]
) -> list[dict[str, Any]]:
    message_id = nested.get("message_id")
    if not isinstance(message_id, str) or not message_id:
        return events
    index = _find_actor_event(events, "message", message_id)
    if nested_type == "message.start":
        if nested.get("role") != "assistant":
            return events
        if index < 0:
            return _upsert_actor_event(
                events, {"kind": "message", "id": message_id, "text": "", "done": False}
            )
        updated = [dict(item) for item in events]
        updated[index]["done"] = False
        return updated
    if nested_type == "message.delta":
        chunk = str(nested.get("text") or "")
        if index < 0:
            return _upsert_actor_event(
                events,
                {
                    "kind": "message",
                    "id": message_id,
                    "text": _bounded_actor_text(chunk, _ACTOR_MESSAGE_LIMIT),
                    "done": False,
                },
            )
        updated = [dict(item) for item in events]
        previous = updated[index].get("text")
        updated[index]["text"] = _bounded_actor_text(
            (previous if isinstance(previous, str) else "") + chunk, _ACTOR_MESSAGE_LIMIT
        )
        return updated
    if index < 0:
        return events
    updated = [dict(item) for item in events]
    if nested_type == "message.end":
        updated[index]["done"] = True
    elif nested_type == "message.reset":
        updated[index]["text"] = ""
        updated[index]["done"] = False
    else:
        return events
    return updated


def _tool_name(nested: dict[str, Any], existing: dict[str, Any]) -> str:
    raw = nested.get("name")
    if isinstance(raw, str) and raw:
        return raw[:80]
    if isinstance(existing.get("name"), str):
        return existing["name"]
    return "Tool"


def _tool_summary(nested: dict[str, Any], existing: dict[str, Any]) -> str:
    if "arguments_summary" in nested:
        raw = nested.get("arguments_summary")
        if raw is not None:
            return _bounded_actor_text(raw, _ACTOR_SUMMARY_LIMIT)
    previous = existing.get("summary")
    return previous if isinstance(previous, str) else ""


def _apply_tool_event(
    events: list[dict[str, Any]], nested_type: str, nested: dict[str, Any]
) -> list[dict[str, Any]]:
    tool_id = nested.get("tool_call_id")
    if not isinstance(tool_id, str) or not tool_id:
        return events
    index = _find_actor_event(events, "tool", tool_id)
    existing = events[index] if index >= 0 else {}
    if nested_type == "tool.start":
        return _upsert_actor_event(
            events,
            {
                "kind": "tool",
                "id": tool_id,
                "name": _tool_name(nested, existing),
                "summary": _tool_summary(nested, existing),
                "status": "running",
            },
        )
    if nested_type == "tool.progress":
        chunk = nested.get("chunk")
        if not isinstance(chunk, str) or not chunk:
            return events
        if index < 0:
            return _upsert_actor_event(
                events,
                {
                    "kind": "tool",
                    "id": tool_id,
                    "name": _tool_name(nested, existing),
                    "summary": "",
                    "status": "running",
                    "output": _bounded_actor_text(chunk, _ACTOR_TOOL_OUTPUT_LIMIT),
                },
            )
        updated = [dict(item) for item in events]
        previous = updated[index].get("output")
        updated[index]["output"] = _bounded_actor_text(
            (previous if isinstance(previous, str) else "") + chunk,
            _ACTOR_TOOL_OUTPUT_LIMIT,
        )
        return updated
    if nested_type == "tool.end":
        event: dict[str, Any] = {
            "kind": "tool",
            "id": tool_id,
            "name": _tool_name(nested, existing),
            "summary": _tool_summary(nested, existing),
            "status": str(nested.get("status") or "finished"),
        }
        output = nested.get("output")
        if isinstance(output, str):
            event["output"] = _bounded_actor_text(output, _ACTOR_TOOL_OUTPUT_LIMIT)
        error = nested.get("error")
        if isinstance(error, str) and error:
            event["error"] = _bounded_actor_text(error, _ACTOR_TOOL_OUTPUT_LIMIT)
        duration = nested.get("duration_ms")
        if isinstance(duration, (int, float)) and not isinstance(duration, bool):
            event["duration_ms"] = float(duration)
        edited = nested.get("edited")
        if isinstance(edited, bool):
            event["edited"] = edited
        return _upsert_actor_event(events, event)
    return events


def _apply_job_event(
    events: list[dict[str, Any]], nested_type: str, payload: dict[str, Any]
) -> list[dict[str, Any]]:
    raw_id = payload.get("id")
    if not isinstance(raw_id, str) or not raw_id:
        raw_id = payload.get("tool_call_id")
    if not isinstance(raw_id, str) or not raw_id:
        return events
    index = _find_actor_event(events, "job", raw_id)
    existing = events[index] if index >= 0 else {}
    default_status = "completed" if nested_type == "job.completed" else "running"
    raw_status = payload.get("status")
    status = (
        raw_status
        if isinstance(raw_status, str) and raw_status
        else str(existing.get("status") or default_status)
    )
    if "lines_read" in payload:
        lines = _int_value(payload.get("lines_read"))
    else:
        lines = _int_value(existing.get("lines"))
    event: dict[str, Any] = {
        "kind": "job",
        "id": raw_id,
        "status": status,
        "lines": lines,
    }
    command = payload.get("command")
    if isinstance(command, str) and command:
        event["command"] = _bounded_actor_text(command, _ACTOR_SUMMARY_LIMIT)
    returncode = payload.get("returncode")
    if isinstance(returncode, int) and not isinstance(returncode, bool):
        event["returncode"] = returncode
    output_tail = payload.get("output_tail")
    if isinstance(output_tail, str):
        event["output_tail"] = _bounded_actor_text(output_tail, _ACTOR_JOB_TAIL_LIMIT, tail=True)
    return _upsert_actor_event(events, event)


def _append_actor_notice(
    events: list[dict[str, Any]], tone: str, text: str
) -> list[dict[str, Any]]:
    return _upsert_actor_event(
        events,
        {
            "kind": "notice",
            "tone": tone,
            "text": _bounded_actor_text(text, _ACTOR_NOTICE_LIMIT),
        },
    )


def _apply_nested_actor_event(
    events: list[dict[str, Any]], nested_type: str, nested: dict[str, Any]
) -> list[dict[str, Any]]:
    if nested_type in {"message.start", "message.delta", "message.end", "message.reset"}:
        return _apply_message_event(events, nested_type, nested)
    if nested_type in {"tool.start", "tool.progress", "tool.end"}:
        return _apply_tool_event(events, nested_type, nested)
    if nested_type in {"job.started", "job.progress", "job.completed"}:
        return _apply_job_event(events, nested_type, nested)
    if nested_type == "diff":
        return _upsert_actor_event(
            events,
            {
                "kind": "diff",
                "path": _bounded_actor_text(nested.get("path"), _ACTOR_SUMMARY_LIMIT),
                "patch": _bounded_actor_text(nested.get("patch"), _ACTOR_DIFF_LIMIT),
            },
        )
    if nested_type == "error":
        message = nested.get("message") or nested.get("code") or "Error"
        return _append_actor_notice(events, "error", str(message))
    if nested_type == "budget.extended":
        text = f"Budget extended to {_int_value(nested.get('new_limit'))} steps"
        return _append_actor_notice(events, "warning", text)
    return events


def _attribution_notice(event_type: str, data: dict[str, Any]) -> dict[str, Any] | None:
    if event_type == "permission.request":
        tool = str(data.get("tool") or "tool")[:80]
        preview = _single_line(data.get("preview"), 200)
        text = f"Permission requested: {tool}" + (f" · {preview}" if preview else "")
        tone = "warning"
    elif event_type == "permission.resolved":
        decision = _single_line(data.get("decision"), 80)
        reason = _single_line(data.get("reason"), 200)
        detail = " · ".join(part for part in (decision, reason) if part)
        text = "Permission resolved" + (f" · {detail}" if detail else "")
        tone = "info"
    elif event_type == "question.request":
        header = _single_line(data.get("header"), 400)
        question = _single_line(data.get("question"), 400)
        label = " · ".join(part for part in (header, question) if part)[:400]
        text = f"Question requested: {label}".rstrip()
        tone = "warning"
    elif event_type == "question.resolved":
        reason = _single_line(data.get("reason"), 200)
        text = "Question resolved" + (f" · {reason}" if reason else "")
        tone = "info"
    else:
        return None
    return {
        "kind": "notice",
        "tone": tone,
        "text": _bounded_actor_text(text, _ACTOR_NOTICE_LIMIT),
    }


def _records_subagent_event(nested_type: str, nested: dict[str, Any]) -> bool:
    if nested_type in {
        "message.delta",
        "message.end",
        "message.reset",
        "tool.progress",
        "tool.end",
        "error",
        "budget.extended",
        "tool.start",
        "diff",
    }:
        return True
    if nested_type == "message.start":
        return nested.get("role") == "assistant"
    return nested_type in {"job.started", "job.progress", "job.completed"}


def _nested_trace(trace: str, nested_type: str, nested: dict[str, Any]) -> str:
    if nested_type == "message.start":
        return _append_trace(trace, "[working]")
    if nested_type == "message.delta":
        return _append_trace_chunk(trace, str(nested.get("text") or ""))
    if nested_type == "tool.start":
        name = str(nested.get("name") or "tool")
        summary = str(nested.get("arguments_summary") or "").strip()
        return _append_trace(trace, f"[tool] {name} {summary}".rstrip())
    if nested_type == "tool.progress":
        return _append_trace_chunk(trace, str(nested.get("chunk") or ""))
    if nested_type == "tool.end":
        status = str(nested.get("status") or "finished")
        name = str(nested.get("name") or "tool")
        entry = f"[{status}] {name}"
        detail = nested.get("error") or nested.get("output_summary")
        if detail:
            entry += f"\n{str(detail)[:1_200]}"
        return _append_trace(trace, entry)
    if nested_type in {"job.started", "job.progress", "job.completed"}:
        status = str(nested.get("status") or "")
        entry = f"[job] {status} · {_int_value(nested.get('lines_read'))} lines"
        if nested_type == "job.completed" and nested.get("output_tail"):
            entry += f"\n{str(nested.get('output_tail'))[-1_200:]}"
        return _append_trace(trace, entry)
    if nested_type == "error":
        message = nested.get("message") or nested.get("code") or ""
        return _append_trace(trace, f"[error] {message}".rstrip())
    if nested_type == "budget.extended":
        return _append_trace(trace, f"[budget] {_int_value(nested.get('new_limit'))} steps")
    return trace


def _single_line(value: Any, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def _attribution_trace(event_type: str, data: dict[str, Any]) -> tuple[str, str] | None:
    if event_type == "permission.request":
        tool = str(data.get("tool") or "tool")[:80]
        preview = _single_line(data.get("preview"), 200)
        entry = f"[waiting] permission: {tool}" + (f" · {preview}" if preview else "")
        return entry, "Waiting for permission"
    if event_type == "permission.resolved":
        decision = _single_line(data.get("decision"), 80)
        reason = _single_line(data.get("reason"), 200)
        detail = " · ".join(part for part in (decision, reason) if part)
        entry = "[resolved] permission" + (f" · {detail}" if detail else "")
        return entry, "Working"
    if event_type == "question.request":
        header = _single_line(data.get("header"), 400)
        question = _single_line(data.get("question"), 400)
        label = " · ".join(part for part in (header, question) if part)[:400]
        entry = f"[waiting] question: {label}".rstrip()
        return entry, "Waiting for answer"
    if event_type == "question.resolved":
        reason = _single_line(data.get("reason"), 200)
        entry = "[resolved] question" + (f" · {reason}" if reason else "")
        return entry, "Working"
    return None


def _subagent_trace(event_type: str, data: dict[str, Any], trace: str) -> str:
    if event_type == "subagent.queued":
        description = str(data.get("description") or "")[:_TOOL_ACTIVITY_DESCRIPTION_LIMIT]
        return _append_trace(trace, f"[queued] {description or 'Queued'}")
    if event_type == "subagent.start":
        description = str(data.get("description") or "")[:_TOOL_ACTIVITY_DESCRIPTION_LIMIT]
        return _append_trace(trace, f"[start] {description or 'Subagent started'}")
    if event_type == "subagent.end":
        status = str(data.get("status") or ("error" if data.get("error") else "completed"))
        entry = f"[{status}] {str(data.get('error') or '')}".rstrip()
        summary = data.get("text")
        if isinstance(summary, str) and summary.strip():
            entry += f"\n{summary.strip()}"
        return _append_trace(trace, entry)
    nested_type, nested = data.get("event"), data.get("data")
    if isinstance(nested_type, str) and isinstance(nested, dict):
        return _nested_trace(trace, nested_type, nested)
    return trace


class EventBus:
    def __init__(self, session_id: str, retention: int = 2000) -> None:
        self.session_id = session_id
        self._events: deque[EventEnvelope] = deque(maxlen=retention)
        self._tool_activity: dict[tuple[str, str] | str, dict[str, Any]] = {}
        self._subscribers: set[asyncio.Queue[EventEnvelope]] = set()
        self._sequence = 0
        self._lock = asyncio.Lock()

    async def publish(
        self, event_type: str, data: dict[str, Any], *, turn_id: str | None = None
    ) -> EventEnvelope:
        if (
            event_type == "diff"
            or event_type in {"error", "run.end", "verifier"}
            or (
                event_type.startswith(
                    ("tool.", "job.", "permission.", "question.", "subagent.", "task.")
                )
            )
        ):
            data = redact_data(data)
        async with self._lock:
            self._sequence += 1
            envelope = EventEnvelope(
                id=f"evt_{uuid.uuid4().hex}",
                seq=self._sequence,
                type=event_type,
                session_id=self.session_id,
                turn_id=turn_id,
                ts=datetime.now(UTC).isoformat(),
                data=data,
            )
            self._events.append(envelope)
            self._remember_tool_activity(envelope)
            for queue in tuple(self._subscribers):
                if not queue.full():
                    queue.put_nowait(envelope)
        return envelope

    def _remember_tool_activity(self, envelope: EventEnvelope) -> None:
        event_type = envelope.type
        data = envelope.data
        if event_type in {"job.started", "job.progress", "job.completed"}:
            call_id, actor_id = data.get("tool_call_id"), data.get("id")
            if (
                not isinstance(call_id, str)
                or not call_id
                or not isinstance(actor_id, str)
                or not actor_id
            ):
                return
            key: tuple[str, str] | str = (call_id, actor_id)
            previous = self._tool_activity.get(key)
            prev_snapshot = previous.get("data") if isinstance(previous, dict) else None
            prev_data = prev_snapshot if isinstance(prev_snapshot, dict) else {}
            fields = ("tool_call_id", "id", "status", "lines_read", "returncode")
            # The latest bounded output snapshot is enough to restore a job inspector.
            snapshot: dict[str, Any] = {field: data[field] for field in fields if field in data}
            if isinstance(data.get("output_tail"), str):
                snapshot["output_tail"] = data["output_tail"][-8_000:]
            command = data.get("command")
            if not isinstance(command, str) or not command:
                command = prev_data.get("command")
            if isinstance(command, str) and command:
                snapshot["command"] = _bounded_actor_text(command, _ACTOR_SUMMARY_LIMIT)
            snapshot["events"] = _apply_job_event(_actor_events(prev_data), event_type, data)
        elif event_type in {"subagent.queued", "subagent.start", "subagent.event", "subagent.end"}:
            call_id, actor_id = data.get("task_call_id"), data.get("session_id")
            if not isinstance(actor_id, str) or not actor_id:
                return
            # Linked children are keyed by their tool call; unlinked actors (for
            # example background review) fall back to an actor-only key.
            key = (call_id, actor_id) if isinstance(call_id, str) and call_id else actor_id
            previous = self._tool_activity.get(key)
            prev_snapshot = previous.get("data") if isinstance(previous, dict) else None
            prev_data = prev_snapshot if isinstance(prev_snapshot, dict) else {}
            raw_description = data.get("description") or prev_data.get("description") or ""
            description = str(raw_description)[:_TOOL_ACTIVITY_DESCRIPTION_LIMIT]
            raw_start = prev_data.get("start_seq")
            start_seq = raw_start if isinstance(raw_start, int) else envelope.seq
            previous_trace = prev_data.get("trace")
            trace = previous_trace if isinstance(previous_trace, str) else ""
            events = _actor_events(prev_data)
            snapshot = {
                "task_call_id": call_id if isinstance(call_id, str) and call_id else None,
                "session_id": actor_id,
                "subagent": str(data.get("subagent") or prev_data.get("subagent") or "Subagent")[
                    :80
                ],
                "description": description,
                "start_seq": start_seq,
                "trace": trace,
                "events": events,
            }
            for preserved in ("event", "data"):
                if preserved in prev_data:
                    snapshot[preserved] = prev_data[preserved]
            if event_type == "subagent.event":
                nested_type, nested = data.get("event"), data.get("data")
                if not isinstance(nested_type, str) or not isinstance(nested, dict):
                    return
                if not _records_subagent_event(nested_type, nested):
                    return
                snapshot["trace"] = _nested_trace(trace, nested_type, nested)
                snapshot["events"] = _apply_nested_actor_event(events, nested_type, nested)
                if nested_type == "tool.start":
                    snapshot["event"] = nested_type
                    snapshot["data"] = {"name": str(nested.get("name") or "Tool")[:80]}
                elif nested_type == "message.start" and nested.get("role") == "assistant":
                    snapshot["event"] = nested_type
                    snapshot["data"] = {"role": "assistant"}
                elif nested_type in {"job.started", "job.progress", "job.completed"}:
                    snapshot["event"] = nested_type
                    snapshot["data"] = {
                        "status": nested.get("status"),
                        "lines_read": nested.get("lines_read"),
                        "returncode": nested.get("returncode"),
                    }
            elif event_type in {"subagent.queued", "subagent.start"}:
                snapshot["trace"] = _subagent_trace(event_type, data, trace)
            else:
                status = str(data.get("status") or ("error" if data.get("error") else "completed"))
                snapshot["status"] = status
                snapshot["events"] = _settle_actor_events(events, status)
                if isinstance(data.get("error"), str):
                    snapshot["error"] = data["error"][:1_000]
                if isinstance(data.get("text"), str):
                    raw_text = data["text"]
                    snapshot["text"] = _bounded_actor_text(raw_text, REPORT_TEXT_LIMIT)
                    snapshot["text_truncated"] = bool(data.get("text_truncated")) or (
                        len(raw_text) > REPORT_TEXT_LIMIT
                    )
                snapshot["trace"] = _subagent_trace(event_type, data, trace)
        elif event_type in {
            "permission.request",
            "permission.resolved",
            "question.request",
            "question.resolved",
        }:
            actor_id = data.get("session_id")
            # Only child-attributed events belong in a subagent's tool card trace.
            if not isinstance(actor_id, str) or not actor_id or actor_id == self.session_id:
                return
            traced = _attribution_trace(event_type, data)
            if traced is None:
                return
            entry, activity = traced
            call_id = data.get("task_call_id")
            key = (call_id, actor_id) if isinstance(call_id, str) and call_id else actor_id
            previous = self._tool_activity.get(key)
            prev_snapshot = previous.get("data") if isinstance(previous, dict) else None
            prev_data = prev_snapshot if isinstance(prev_snapshot, dict) else {}
            raw_start = prev_data.get("start_seq")
            start_seq = raw_start if isinstance(raw_start, int) else envelope.seq
            previous_trace = prev_data.get("trace")
            trace = previous_trace if isinstance(previous_trace, str) else ""
            events = _actor_events(prev_data)
            notice = _attribution_notice(event_type, data)
            if notice is not None:
                events = _upsert_actor_event(events, notice)
            snapshot = dict(prev_data)
            snapshot.update(
                {
                    "task_call_id": call_id if isinstance(call_id, str) and call_id else None,
                    "session_id": actor_id,
                    "subagent": str(
                        data.get("subagent") or prev_data.get("subagent") or "Subagent"
                    )[:80],
                    "description": str(prev_data.get("description") or "")[
                        :_TOOL_ACTIVITY_DESCRIPTION_LIMIT
                    ],
                    "start_seq": start_seq,
                    "trace": _append_trace(trace, entry),
                    "events": events,
                    "activity": activity,
                }
            )
        else:
            return
        # Updating an existing key keeps its original first-seen position.
        self._tool_activity[key] = {"seq": envelope.seq, "type": event_type, "data": snapshot}
        if len(self._tool_activity) > _TOOL_ACTIVITY_HISTORY:
            self._evict_tool_activity()

    def _evict_tool_activity(self) -> None:
        terminal = (
            key for key, entry in self._tool_activity.items() if _is_terminal_activity(entry)
        )
        victim = next(terminal, None)
        if victim is None:
            victim = next(iter(self._tool_activity))
        self._tool_activity.pop(victim, None)

    def tool_activity(self) -> list[dict[str, Any]]:
        """Return compact transient progress, independent of SSE replay retention."""
        return list(self._tool_activity.values())

    def history(self, after: int = 0) -> list[EventEnvelope]:
        return [event for event in self._events if event.seq > after]

    def run_phase(self) -> dict[str, str] | None:
        for event in reversed(self._events):
            if event.type == "verifier":
                phase = {
                    "baseline": "checking baseline",
                    "running": "running checks",
                    "retry": "repairing failed checks",
                }.get(str(event.data.get("status")))
                return {"label": phase, "since": event.ts} if phase else None
            if event.type == "status":
                if event.data.get("phase") == "finishing_hooks":
                    return {"label": "finishing hooks", "since": event.ts}
                return None
            if event.type == "run.end":
                return None
        return None

    def last_seq(self) -> int:
        return self._sequence

    def replay_gap(self, after: int) -> bool:
        """True when a client cursor cannot be served without losing events.

        A cursor past the current sequence (for example after a daemon restart)
        or before the retained window must trigger client rehydration instead
        of silently withholding the next run.end event.
        """

        if after < 0 or after > self._sequence:
            return True
        if after == 0 or not self._events:
            return False
        return after < self._events[0].seq - 1

    async def subscribe(self, after: int = 0) -> AsyncGenerator[EventEnvelope, None]:
        # Unbounded on purpose: dropping events from a live subscriber silently
        # breaks the append-only stream contract. The generator is cancelled on
        # disconnect, so the queue lifetime is tied to the connection.
        queue: asyncio.Queue[EventEnvelope] = asyncio.Queue()
        # Register before replaying so an event published during replay cannot be lost.
        async with self._lock:
            self._subscribers.add(queue)
            for event in self.history(after):
                if not queue.full():
                    queue.put_nowait(event)
        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15.0)
                except TimeoutError:
                    yield _heartbeat(self.session_id, self._sequence)
                    continue
                yield event
        finally:
            self._subscribers.discard(queue)


def _heartbeat(session_id: str, seq: int) -> EventEnvelope:
    return EventEnvelope(
        id=f"evt_heartbeat_{seq}",
        seq=seq,
        type="heartbeat",
        session_id=session_id,
        ts=datetime.now(UTC).isoformat(),
        data={"state": "heartbeat"},
    )


def sse_frame(event: EventEnvelope) -> str:
    payload = json.dumps(event.model_dump(mode="json"), ensure_ascii=False, separators=(",", ":"))
    return f"id: {event.seq}\nevent: {event.type}\ndata: {payload}\n\n"

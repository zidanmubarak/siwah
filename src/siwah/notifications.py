"""Durable local notifications for evolution lifecycle events."""

from __future__ import annotations

import contextlib
import json
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .paths import siwah_home
from .redaction import redact_data, redact_secrets

MAX_NOTIFICATIONS = 500
_LOCK = threading.RLock()

EVOLUTION_EVENTS = {
    "evolve.promoted",
    "evolve.level2.promoted",
    "evolve.rejected",
    "evolve.level2.rejected",
    "evolve.canary",
    "evolve.canary_surface",
    "evolve.level2.rollback",
    "evolve.rollback_manual",
    "evolve.budget_blocked",
    "rollback.auto",
}


def notifications_path() -> Path:
    return siwah_home() / "notifications.jsonl"


def _format_event(event: str, data: dict[str, Any]) -> tuple[str, str, str] | None:
    tag = str(data.get("tag") or "")
    candidate = str(data.get("candidate") or "")
    reasons = data.get("reasons")
    if isinstance(reasons, list):
        detail = "; ".join(str(item) for item in reasons)
    else:
        detail = str(data.get("reason") or reasons or "")
    ok = data.get("ok")
    if event in {"evolve.promoted", "evolve.level2.promoted"}:
        return "success", "Evolution promoted", f"{tag or candidate or 'candidate'} promoted"
    if event in {"evolve.rejected", "evolve.level2.rejected"}:
        stage = str(data.get("stage") or "gate")
        return (
            "warning",
            "Evolution candidate rejected",
            f"{candidate or 'candidate'} rejected at {stage}: {detail or 'gate failed'}",
        )
    if event == "evolve.canary":
        if ok is False:
            return ("warning", "Canary threshold exceeded", f"{tag or 'canary'}: {detail}")
        sessions = data.get("sessions")
        return (
            "info",
            "Canary sample recorded",
            f"{tag or 'canary'} ({sessions if sessions is not None else '?'} sessions)",
        )
    if event == "evolve.canary_surface":
        surface = str(data.get("surface") or "run")
        return ("info", f"Canary sample · {surface}", f"{tag or 'canary'}: {detail or 'ok'}")
    if event == "evolve.level2.rollback":
        return ("warning", "Level 2 rollback", f"{tag or candidate or 'candidate'}: {detail}")
    if event == "evolve.rollback_manual":
        if ok is False:
            return ("warning", "Manual rollback failed", f"{tag or 'previous revision'}: {detail}")
        return ("info", "Manual rollback complete", f"restored {tag or 'previous revision'}")
    if event == "evolve.budget_blocked":
        return ("warning", "Evolution budget blocked", detail or "budget limit reached")
    if event == "rollback.auto":
        if ok is False:
            return (
                "warning",
                "Automatic rollback failed",
                f"{detail or 'rollback did not finish'}",
            )
        return ("warning", "Automatic rollback", f"restored {tag or 'healthy snapshot'}: {detail}")
    return None


def record_notification(
    event: str,
    data: dict[str, Any] | None = None,
    *,
    path: Path | None = None,
) -> dict[str, Any] | None:
    if event not in EVOLUTION_EVENTS:
        return None
    formatted = _format_event(event, data or {})
    if formatted is None:
        return None
    kind, title, body = formatted
    title = redact_secrets(title)
    body = redact_secrets(body)
    safe = redact_data(data or {})
    record = {
        "id": f"ntf_{uuid.uuid4().hex[:12]}",
        "ts": datetime.now(UTC).isoformat(timespec="seconds"),
        "kind": kind,
        "title": title,
        "body": body,
        "event": event,
        "read": False,
        "data": {
            key: safe.get(key)
            for key in ("candidate", "tag", "stage", "reasons", "sessions", "ok", "surface")
            if key in safe
        },
    }
    target = path or notifications_path()
    with _LOCK, contextlib.suppress(OSError):
        target.parent.mkdir(parents=True, exist_ok=True)
        existing = _read_records(target)
        existing.append(record)
        if len(existing) > MAX_NOTIFICATIONS:
            existing = existing[-MAX_NOTIFICATIONS:]
        target.write_text(
            "".join(
                json.dumps(item, sort_keys=True, ensure_ascii=False) + "\n" for item in existing
            ),
            encoding="utf-8",
        )
        with contextlib.suppress(OSError):
            target.chmod(0o600)
    return record


def _read_records(path: Path) -> list[dict[str, Any]]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    records: list[dict[str, Any]] = []
    for line in lines:
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(record, dict) and record.get("id"):
            records.append(record)
    return records


def list_notifications(
    *,
    limit: int = 20,
    unread_only: bool = False,
    path: Path | None = None,
) -> list[dict[str, Any]]:
    target = path or notifications_path()
    with _LOCK:
        records = _read_records(target)
    if unread_only:
        records = [item for item in records if not item.get("read")]
    return records[-max(1, limit) :]


def mark_read(ids: list[str] | None = None, *, path: Path | None = None) -> int:
    target = path or notifications_path()
    wanted = set(ids or [])
    with _LOCK:
        records = _read_records(target)
        changed = 0
        for record in records:
            if record.get("read"):
                continue
            if ids is None or record.get("id") in wanted:
                record["read"] = True
                changed += 1
        if changed:
            with contextlib.suppress(OSError):
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(
                    "".join(
                        json.dumps(item, sort_keys=True, ensure_ascii=False) + "\n"
                        for item in records
                    ),
                    encoding="utf-8",
                )
    return changed


def clear_notifications(*, path: Path | None = None) -> int:
    target = path or notifications_path()
    with _LOCK:
        count = len(_read_records(target))
        with contextlib.suppress(OSError):
            target.unlink(missing_ok=True)
    return count


__all__ = [
    "EVOLUTION_EVENTS",
    "MAX_NOTIFICATIONS",
    "clear_notifications",
    "list_notifications",
    "mark_read",
    "notifications_path",
    "record_notification",
]

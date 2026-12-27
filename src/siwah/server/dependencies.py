"""Typed per-application dependencies shared by server route modules."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from fastapi import HTTPException

from ..config import Config
from ..core.storage import Session
from ..providers.openrouter_auth import OpenRouterLogin
from .runtime import DaemonRuntime
from .schema import CheckpointSummary, SessionResponse

PROTOCOL_VERSION = "0.1"


def error_payload(code: str, message: str, *, retryable: bool = False) -> dict[str, Any]:
    return {"error": {"code": code, "message": message, "retryable": retryable}}


@dataclass
class RouteDeps:
    config: Config
    runtime: DaemonRuntime | None
    nonce: str
    auth: Any
    check_for_update: Callable[..., Any]
    apply_update: Callable[[], Any]
    browser_logins: dict[str, tuple[str, OpenRouterLogin]] = field(default_factory=dict)

    def require_runtime(self) -> DaemonRuntime:
        if self.runtime is None:
            raise HTTPException(
                status_code=503,
                detail={"code": "runtime_unavailable", "message": "Daemon runtime is not ready"},
            )
        return self.runtime

    def session_response(self, session: Session, *, include_queue: bool = False) -> SessionResponse:
        data = session.model_dump()
        if self.runtime is not None:
            running = self.runtime.is_running(session.id) or self.runtime.is_child_running(
                session.id
            )
            # A daemon restart loses in-memory tasks but persisted session rows
            # may still say "running". Never let that stale status block the UI.
            if data.get("status") == "running" and not running:
                data["status"] = "idle"
            elif running:
                data["status"] = "running"
            data["last_event_seq"] = self.runtime.last_event_seq(session.id)
            if include_queue:
                data["prompt_queue"] = self.runtime.queue_snapshot(session.id)
                tool_activity = self.runtime.bus(session.id).tool_activity()
                if tool_activity:
                    data["metadata"] = {
                        **(data.get("metadata") or {}),
                        "tool_activity": tool_activity,
                    }
            if running:
                if self.runtime.is_waiting_permission(session.id):
                    data["metadata"] = {
                        **(data.get("metadata") or {}),
                        "waiting_permission": True,
                    }
                active_run_id = self.runtime.active_run_id(session.id)
                if active_run_id:
                    data["metadata"] = {
                        **(data.get("metadata") or {}),
                        "active_run_id": active_run_id,
                    }
                phase = self.runtime.bus(session.id).run_phase()
                if phase:
                    data["metadata"] = {**(data.get("metadata") or {}), "run_phase": phase}
        else:
            data["last_event_seq"] = 0
        return SessionResponse.model_validate(data)

    def checkpoint_summary(self, record: dict[str, Any]) -> CheckpointSummary:
        return CheckpointSummary(
            id=str(record["id"]),
            label=record.get("label"),
            commit=record.get("commit_hash"),
            created_at=str(record["created_at"]),
        )

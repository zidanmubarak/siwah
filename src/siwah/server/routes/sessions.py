"""Session lifecycle, history, and summary endpoints."""

from __future__ import annotations

import asyncio
import subprocess

from fastapi import APIRouter, HTTPException

from ...core.session_export import ExportFormat, render_session_export
from ..dependencies import RouteDeps
from ..schema import (
    BranchSummaryResponse,
    ContextBreakdownResponse,
    CreateSessionRequest,
    ForkSessionRequest,
    ForkSessionResponse,
    MessageListResponse,
    MessageView,
    SessionExportResponse,
    SessionListResponse,
    SessionResponse,
    TeamBoardResponse,
    UpdateSessionRequest,
    UsageResponse,
)


def build_router(deps: RouteDeps) -> APIRouter:
    router = APIRouter()

    @router.get(
        "/v1/sessions",
        response_model=SessionListResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def list_sessions() -> SessionListResponse:
        daemon = deps.require_runtime()
        return SessionListResponse(
            sessions=[deps.session_response(session) for session in daemon.list_sessions()]
        )

    @router.get(
        "/v1/sessions/{session_id}/team",
        response_model=TeamBoardResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def session_team(session_id: str) -> TeamBoardResponse:
        daemon = deps.require_runtime()
        if daemon.store.get_session(session_id) is None:
            raise HTTPException(404, detail={"code": "session_not_found", "message": session_id})
        return TeamBoardResponse.model_validate(daemon.team_board(session_id))

    @router.post(
        "/v1/sessions",
        response_model=SessionResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def create_session(body: CreateSessionRequest) -> SessionResponse:
        daemon = deps.require_runtime()
        session = daemon.create_session(
            cwd=body.cwd,
            model=body.model,
            mode=body.mode,
            title=body.title,
        )
        return deps.session_response(session, include_queue=True)

    @router.get(
        "/v1/sessions/{session_id}",
        response_model=SessionResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def get_session(session_id: str) -> SessionResponse:
        daemon = deps.require_runtime()
        session = daemon.get_session(session_id)
        if session is None:
            raise HTTPException(404, detail={"code": "session_not_found", "message": session_id})
        return deps.session_response(session, include_queue=True)

    @router.get(
        "/v1/sessions/{session_id}/export",
        response_model=SessionExportResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def export_session(
        session_id: str, format: ExportFormat = "markdown"
    ) -> SessionExportResponse:
        daemon = deps.require_runtime()
        session = daemon.get_session(session_id)
        if session is None:
            raise HTTPException(404, detail={"code": "session_not_found", "message": session_id})
        try:
            exported = await asyncio.to_thread(
                render_session_export, daemon.store, session, format, daemon.changes
            )
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            raise HTTPException(
                400, detail={"code": "export_unavailable", "message": str(exc)}
            ) from exc
        return SessionExportResponse.model_validate(exported, from_attributes=True)

    @router.get(
        "/v1/sessions/{session_id}/messages",
        response_model=MessageListResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def messages(session_id: str) -> MessageListResponse:
        daemon = deps.require_runtime()
        if daemon.get_session(session_id) is None:
            raise HTTPException(404, detail={"code": "session_not_found", "message": session_id})
        return MessageListResponse(
            messages=[MessageView.model_validate(item) for item in daemon.messages(session_id)]
        )

    @router.get(
        "/v1/sessions/{session_id}/summary",
        response_model=BranchSummaryResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def branch_summary(session_id: str) -> BranchSummaryResponse:
        daemon = deps.require_runtime()
        session = daemon.get_session(session_id)
        if session is None:
            raise HTTPException(404, detail={"code": "session_not_found", "message": session_id})
        return BranchSummaryResponse.model_validate(daemon.branch_summary(session))

    @router.get(
        "/v1/sessions/{session_id}/context",
        response_model=ContextBreakdownResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def context_breakdown(session_id: str) -> ContextBreakdownResponse:
        daemon = deps.require_runtime()
        session = daemon.get_session(session_id)
        if session is None:
            raise HTTPException(404, detail={"code": "session_not_found", "message": session_id})
        return ContextBreakdownResponse.model_validate(daemon.context_breakdown(session))

    @router.get(
        "/v1/sessions/{session_id}/usage",
        response_model=UsageResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def usage(session_id: str) -> UsageResponse:
        daemon = deps.require_runtime()
        session = daemon.get_session(session_id)
        if session is None:
            raise HTTPException(404, detail={"code": "session_not_found", "message": session_id})
        return UsageResponse.model_validate(daemon.usage(session))

    @router.patch(
        "/v1/sessions/{session_id}",
        response_model=SessionResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def update_session(session_id: str, body: UpdateSessionRequest) -> SessionResponse:
        daemon = deps.require_runtime()
        if daemon.get_session(session_id) is None:
            raise HTTPException(404, detail={"code": "session_not_found", "message": session_id})
        updated = daemon.update_session(
            session_id,
            model=body.model,
            mode=body.mode,
            title=body.title,
            effort=body.effort,
        )
        if updated is None:
            raise HTTPException(404, detail={"code": "session_not_found", "message": session_id})
        return deps.session_response(updated)

    @router.post(
        "/v1/sessions/{session_id}/fork",
        response_model=ForkSessionResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def fork_session(session_id: str, body: ForkSessionRequest) -> ForkSessionResponse:
        daemon = deps.require_runtime()
        if daemon.get_session(session_id) is None:
            raise HTTPException(404, detail={"code": "session_not_found", "message": session_id})
        try:
            forked = await asyncio.to_thread(
                daemon.fork_session, session_id, body.title, body.checkpoint_id
            )
        except ValueError as exc:
            raise HTTPException(
                400, detail={"code": "checkpoint_invalid", "message": str(exc)}
            ) from exc
        return ForkSessionResponse(session=deps.session_response(forked))

    return router

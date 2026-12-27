"""Permission mode, decisions, and interactive question endpoints."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from ..dependencies import RouteDeps
from ..schema import (
    OkResponse,
    PermissionDecisionRequest,
    PermissionDecisionResponse,
    PermissionModeRequest,
    PermissionModeResponse,
    QuestionReply,
    QuestionRequest,
)


def build_router(deps: RouteDeps) -> APIRouter:
    router = APIRouter()

    @router.get(
        "/v1/permissions/mode",
        response_model=PermissionModeResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def get_permission_mode() -> PermissionModeResponse:
        return PermissionModeResponse(mode=deps.require_runtime().permission_mode())

    @router.post(
        "/v1/permissions/mode",
        response_model=PermissionModeResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def set_permission_mode(body: PermissionModeRequest) -> PermissionModeResponse:
        return PermissionModeResponse(mode=deps.require_runtime().set_permission_mode(body.mode))

    @router.post(
        "/v1/sessions/{session_id}/permissions/{request_id}",
        response_model=PermissionDecisionResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def permission_decision(
        session_id: str, request_id: str, body: PermissionDecisionRequest
    ) -> PermissionDecisionResponse:
        daemon = deps.require_runtime()
        if daemon.get_session(session_id) is None:
            raise HTTPException(404, detail={"code": "session_not_found", "message": session_id})
        accepted = daemon.resolve_permission(
            request_id, body.decision, body.reason, session_id=session_id
        )
        if not accepted:
            raise HTTPException(404, detail={"code": "permission_not_found", "message": request_id})
        return PermissionDecisionResponse(
            request_id=request_id, decision=body.decision, accepted=True
        )

    @router.get(
        "/v1/sessions/{session_id}/question",
        response_model=QuestionRequest | None,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def pending_question(session_id: str) -> QuestionRequest | None:
        daemon = deps.require_runtime()
        if daemon.get_session(session_id) is None:
            raise HTTPException(404, detail={"code": "session_not_found", "message": session_id})
        return daemon.pending_question(session_id)

    @router.post(
        "/v1/sessions/{session_id}/questions/{request_id}",
        response_model=OkResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def reply_question(session_id: str, request_id: str, body: QuestionReply) -> OkResponse:
        daemon = deps.require_runtime()
        try:
            accepted = daemon.answer_question(session_id, request_id, body.answer)
        except ValueError as exc:
            raise HTTPException(
                400, detail={"code": "invalid_answer", "message": str(exc)}
            ) from exc
        if not accepted:
            raise HTTPException(404, detail={"code": "question_not_found", "message": request_id})
        return OkResponse()

    return router

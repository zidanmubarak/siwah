"""Read-only Buddy companion endpoint."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from ...core.buddy import BuddyDisabled, BuddyProviderError, BuddyUnavailable
from ..dependencies import RouteDeps
from ..schema import BuddyChatRequest, BuddyChatResponse


def build_router(deps: RouteDeps) -> APIRouter:
    router = APIRouter()

    @router.post(
        "/v1/sessions/{session_id}/buddy",
        response_model=BuddyChatResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def buddy_chat(session_id: str, body: BuddyChatRequest) -> BuddyChatResponse:
        daemon = deps.require_runtime()
        if daemon.get_session(session_id) is None:
            raise HTTPException(404, detail={"code": "session_not_found", "message": session_id})
        try:
            result = await daemon.buddy_chat(
                session_id,
                question=body.message,
                selected_context=body.selected_context,
                history=[(item.role, item.content) for item in body.history],
            )
        except BuddyDisabled as exc:
            raise HTTPException(
                409, detail={"code": "buddy_disabled", "message": str(exc)}
            ) from exc
        except BuddyProviderError as exc:
            raise HTTPException(
                502,
                detail={
                    "code": "buddy_provider_error",
                    "message": str(exc),
                    "retryable": exc.retryable,
                },
            ) from exc
        except BuddyUnavailable as exc:
            raise HTTPException(
                409, detail={"code": "buddy_unavailable", "message": str(exc)}
            ) from exc
        return BuddyChatResponse(
            reply=result.reply,
            provider=result.provider,
            model=result.model,
        )

    return router

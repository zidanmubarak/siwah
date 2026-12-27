"""Run submission, streaming, queue, and control endpoints."""

from __future__ import annotations

import contextlib

from fastapi import APIRouter, Header, HTTPException, Query
from fastapi.responses import StreamingResponse

from ...core.types import MessageAttachment as CoreMessageAttachment
from ..dependencies import RouteDeps
from ..events import sse_frame
from ..runtime import ShellDenied, ShellPermissionRequired
from ..schema import (
    CompactResponse,
    OkResponse,
    PlanResponse,
    QueuedPromptResponse,
    RunTimingResponse,
    SendMessageRequest,
    SendMessageResponse,
    ShellRequest,
    ShellResponse,
    ToolOutputResponse,
)


def build_router(deps: RouteDeps) -> APIRouter:
    router = APIRouter()

    @router.post(
        "/v1/sessions/{session_id}/shell",
        response_model=ShellResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def shell(session_id: str, body: ShellRequest) -> ShellResponse:
        daemon = deps.require_runtime()
        if daemon.get_session(session_id) is None:
            raise HTTPException(404, detail={"code": "session_not_found", "message": session_id})
        try:
            result = await daemon.run_shell(
                session_id,
                body.command,
                approved=body.approved,
                timeout_s=body.timeout_s,
            )
        except ShellPermissionRequired as exc:
            raise HTTPException(
                409,
                detail={
                    "code": "permission_required",
                    "message": "Shell command needs approval",
                    "preview": exc.preview,
                },
            ) from exc
        except ShellDenied as exc:
            raise HTTPException(
                403, detail={"code": "permission_denied", "message": str(exc)}
            ) from exc
        return ShellResponse.model_validate(result)

    @router.get(
        "/v1/sessions/{session_id}/timing",
        response_model=RunTimingResponse | None,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def run_timing(session_id: str) -> RunTimingResponse | None:
        daemon = deps.require_runtime()
        if daemon.get_session(session_id) is None:
            raise HTTPException(404, detail="Session not found")
        data = daemon.store.latest_run_timing(session_id)
        return RunTimingResponse.model_validate(data) if data else None

    @router.post(
        "/v1/sessions/{session_id}/messages",
        response_model=SendMessageResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def send_message(session_id: str, body: SendMessageRequest) -> SendMessageResponse:
        daemon = deps.require_runtime()
        session = daemon.get_session(session_id)
        if session is None:
            raise HTTPException(404, detail={"code": "session_not_found", "message": session_id})
        if session.model is None and daemon.config.roles.main is None:
            raise HTTPException(
                400,
                detail={
                    "code": "model_not_configured",
                    "message": "Set [roles].main or pass a model when creating the session",
                },
            )
        try:
            # Both explicit steering and ordinary text sent during a run use the
            # same run-scoped inbox. Never silently enqueue a follow-up run.
            active_run_id = body.steer_run_id or daemon.active_run_id(session_id)
            if active_run_id is not None:
                if body.attachments:
                    raise RuntimeError("Attachments require an idle session.")
                if not body.content.strip():
                    raise RuntimeError("A correction must contain text.")
                message_id, event_id = daemon.steer(session_id, body.content, active_run_id)
                return SendMessageResponse(
                    session_id=session_id,
                    run_id=active_run_id,
                    event_id=event_id,
                    status="steering",
                    message_id=message_id,
                )
            run_id, event_id, status = daemon.submit_run(
                session,
                body.content,
                [
                    CoreMessageAttachment(mime=item.mime, data=item.data, name=item.name)
                    for item in body.attachments
                ],
            )
        except RuntimeError as exc:
            raise HTTPException(409, detail={"code": "run_conflict", "message": str(exc)}) from exc
        return SendMessageResponse(
            session_id=session_id, run_id=run_id, event_id=event_id, status=status
        )

    @router.delete(
        "/v1/sessions/{session_id}/queue/{prompt_id}",
        response_model=QueuedPromptResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def remove_queued_prompt(session_id: str, prompt_id: str) -> QueuedPromptResponse:
        item = await deps.require_runtime().remove_queued_prompt(session_id, prompt_id)
        if item is None:
            raise HTTPException(
                404,
                detail={
                    "code": "queued_prompt_not_found",
                    "message": "This prompt is no longer queued",
                },
            )
        return QueuedPromptResponse.model_validate(item, from_attributes=True)

    @router.delete(
        "/v1/sessions/{session_id}/corrections/{message_id}",
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def resolve_correction(session_id: str, message_id: str) -> dict[str, bool]:
        daemon = deps.require_runtime()
        if daemon.get_session(session_id) is None:
            raise HTTPException(404, detail={"code": "session_not_found", "message": session_id})
        if not daemon.resolve_correction(session_id, message_id):
            raise HTTPException(
                404,
                detail={
                    "code": "correction_not_found",
                    "message": "This correction is no longer pending",
                },
            )
        return {"resolved": True}

    @router.get(
        "/v1/sessions/{session_id}/events",
        dependencies=[deps.auth],
        tags=["siwah"],
        responses={200: {"content": {"text/event-stream": {}}}},
    )
    async def events(
        session_id: str,
        after: int = Query(default=0, ge=0),
        last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    ) -> StreamingResponse:
        daemon = deps.require_runtime()
        if daemon.get_session(session_id) is None:
            raise HTTPException(404, detail={"code": "session_not_found", "message": session_id})
        if last_event_id:
            with contextlib.suppress(ValueError):
                after = max(after, int(last_event_id))
        bus = daemon.bus(session_id)
        if bus.replay_gap(after):
            raise HTTPException(
                409,
                detail={
                    "code": "replay_unavailable",
                    "message": (
                        "Requested event cursor is outside the retained replay window; "
                        "reload the session."
                    ),
                    "last_seq": bus.last_seq(),
                },
            )

        async def stream():
            try:
                async for event in bus.subscribe(after):
                    yield sse_frame(event)
            except Exception:
                return

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @router.post(
        "/v1/sessions/{session_id}/abort",
        response_model=OkResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def abort(session_id: str) -> OkResponse:
        daemon = deps.require_runtime()
        if daemon.get_session(session_id) is None:
            raise HTTPException(404, detail={"code": "session_not_found", "message": session_id})
        aborted = await daemon.abort(session_id)
        return OkResponse(ok=aborted)

    @router.post(
        "/v1/sessions/{session_id}/compact",
        response_model=CompactResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def compact(session_id: str) -> CompactResponse:
        daemon = deps.require_runtime()
        if daemon.get_session(session_id) is None:
            raise HTTPException(404, detail={"code": "session_not_found", "message": session_id})
        try:
            result = await daemon.compact_session(session_id)
        except ValueError as exc:
            raise HTTPException(
                400, detail={"code": "compact_failed", "message": str(exc)}
            ) from exc
        return CompactResponse.model_validate(result)

    @router.get(
        "/v1/sessions/{session_id}/plan",
        response_model=PlanResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def plan(session_id: str) -> PlanResponse:
        daemon = deps.require_runtime()
        if daemon.get_session(session_id) is None:
            raise HTTPException(404, detail={"code": "session_not_found", "message": session_id})
        try:
            result = daemon.plan(session_id)
        except ValueError as exc:
            raise HTTPException(400, detail={"code": "plan_failed", "message": str(exc)}) from exc
        return PlanResponse.model_validate(result)

    @router.get(
        "/v1/sessions/{session_id}/tool_calls/{tool_call_id}",
        response_model=ToolOutputResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def tool_output(session_id: str, tool_call_id: str) -> ToolOutputResponse:
        daemon = deps.require_runtime()
        if daemon.get_session(session_id) is None:
            raise HTTPException(404, detail={"code": "session_not_found", "message": session_id})
        try:
            result = daemon.tool_output(session_id, tool_call_id)
        except ValueError as exc:
            raise HTTPException(
                404, detail={"code": "tool_call_not_found", "message": str(exc)}
            ) from exc
        return ToolOutputResponse.model_validate(result)

    return router

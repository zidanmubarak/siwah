"""Checkpoint, changes, undo, and rewind endpoints."""

from __future__ import annotations

import asyncio
import subprocess

from fastapi import APIRouter, HTTPException

from ...core.selected_undo import UndoConflict, UndoUnavailable
from ..dependencies import RouteDeps
from ..runtime import ConfirmationRequired
from ..schema import (
    ChangesResponse,
    CheckpointCreateRequest,
    CheckpointListResponse,
    CheckpointSummary,
    RewindRequest,
    RewindResponse,
    SelectedUndoRequest,
    SelectedUndoResponse,
)


def build_router(deps: RouteDeps) -> APIRouter:
    router = APIRouter()

    @router.get(
        "/v1/sessions/{session_id}/checkpoints",
        response_model=CheckpointListResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def checkpoints(session_id: str) -> CheckpointListResponse:
        daemon = deps.require_runtime()
        if daemon.get_session(session_id) is None:
            raise HTTPException(404, detail={"code": "session_not_found", "message": session_id})
        return CheckpointListResponse(
            checkpoints=[
                deps.checkpoint_summary(record) for record in daemon.checkpoints(session_id)
            ]
        )

    @router.get(
        "/v1/sessions/{session_id}/changes",
        response_model=ChangesResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def changes(
        session_id: str,
        scope: str = "turn",
        checkpoint_id: str | None = None,
        end_checkpoint_id: str | None = None,
        file_path: str | None = None,
    ) -> ChangesResponse:
        if scope not in {"turn", "workspace", "restore"}:
            raise HTTPException(status_code=400, detail="Unknown changes scope")
        daemon = deps.require_runtime()
        if daemon.store.get_session(session_id) is None:
            raise HTTPException(status_code=404, detail="Session not found")
        try:
            data = await asyncio.to_thread(
                daemon.changes,
                session_id,
                scope=scope,
                checkpoint_id=checkpoint_id,
                end_checkpoint_id=end_checkpoint_id,
                file_path=file_path,
            )
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            raise HTTPException(status_code=400, detail="Changes are unavailable.") from exc
        return ChangesResponse.model_validate(data)

    @router.post(
        "/v1/sessions/{session_id}/changes/undo",
        response_model=SelectedUndoResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def selected_undo(session_id: str, body: SelectedUndoRequest) -> SelectedUndoResponse:
        daemon = deps.require_runtime()
        if daemon.get_session(session_id) is None:
            raise HTTPException(404, detail={"code": "session_not_found", "message": session_id})
        try:
            result = await asyncio.to_thread(daemon.selected_undo, session_id, body)
        except UndoConflict as exc:
            raise HTTPException(409, detail={"code": "undo_conflict", "message": str(exc)}) from exc
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            message = (
                str(exc) if isinstance(exc, UndoUnavailable) else "Selected undo is unavailable."
            )
            raise HTTPException(
                400, detail={"code": "undo_unavailable", "message": message}
            ) from exc
        return SelectedUndoResponse.model_validate(result)

    @router.post(
        "/v1/sessions/{session_id}/checkpoints",
        response_model=CheckpointSummary,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def create_checkpoint(
        session_id: str, body: CheckpointCreateRequest
    ) -> CheckpointSummary:
        daemon = deps.require_runtime()
        if daemon.get_session(session_id) is None:
            raise HTTPException(404, detail={"code": "session_not_found", "message": session_id})
        try:
            record = await asyncio.to_thread(daemon.create_checkpoint, session_id, body.label)
        except ValueError as exc:
            raise HTTPException(
                400, detail={"code": "checkpoint_failed", "message": str(exc)}
            ) from exc
        return deps.checkpoint_summary(record)

    @router.post(
        "/v1/sessions/{session_id}/rewind",
        response_model=RewindResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def rewind(session_id: str, body: RewindRequest) -> RewindResponse:
        daemon = deps.require_runtime()
        if daemon.get_session(session_id) is None:
            raise HTTPException(404, detail={"code": "session_not_found", "message": session_id})
        try:
            record = await asyncio.to_thread(
                daemon.rewind,
                session_id,
                checkpoint_id=body.checkpoint_id,
                steps=body.steps,
                confirm=body.confirm,
            )
        except ConfirmationRequired as exc:
            raise HTTPException(
                409,
                detail={
                    "code": "confirmation_required",
                    "message": str(exc),
                    "checkpoint": deps.checkpoint_summary(exc.checkpoint).model_dump(mode="json"),
                },
            ) from exc
        except ValueError as exc:
            raise HTTPException(400, detail={"code": "rewind_failed", "message": str(exc)}) from exc
        return RewindResponse(checkpoint=deps.checkpoint_summary(record))

    return router

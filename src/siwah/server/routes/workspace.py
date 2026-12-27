"""Workspace file listing and slash-command endpoints."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Query

from ...commands import list_commands_for
from ..dependencies import RouteDeps
from ..schema import CommandInfo, CommandListResponse, FileListResponse


def build_router(deps: RouteDeps) -> APIRouter:
    router = APIRouter()

    @router.get(
        "/v1/files",
        response_model=FileListResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def files(
        session_id: str | None = Query(default=None),
        cwd: str | None = Query(default=None),
        limit: int = Query(default=500, ge=1, le=5000),
    ) -> FileListResponse:
        daemon = deps.require_runtime()
        if session_id:
            if daemon.get_session(session_id) is None:
                raise HTTPException(
                    404, detail={"code": "session_not_found", "message": session_id}
                )
            return FileListResponse(files=await daemon.files(session_id, limit=limit))
        if not cwd:
            raise HTTPException(
                400,
                detail={
                    "code": "missing_workspace",
                    "message": "Pass session_id or cwd",
                },
            )
        root = Path(cwd).expanduser()
        if not root.is_dir():
            raise HTTPException(400, detail={"code": "cwd_not_found", "message": str(root)})
        return FileListResponse(files=await daemon.files_for_cwd(str(root), limit=limit))

    @router.get(
        "/v1/commands",
        response_model=CommandListResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def commands(cwd: str | None = Query(default=None)) -> CommandListResponse:
        workspace = Path(cwd).expanduser() if cwd else None
        return CommandListResponse(
            commands=[
                CommandInfo(name=command.name, description=command.description, body=command.body)
                for command in list_commands_for(workspace)
            ]
        )

    return router

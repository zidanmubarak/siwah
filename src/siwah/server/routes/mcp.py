"""MCP status and restart endpoints."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from ..dependencies import RouteDeps
from ..schema import McpServerStatus, McpStatusResponse


def build_router(deps: RouteDeps) -> APIRouter:
    router = APIRouter()

    @router.get(
        "/v1/mcp",
        response_model=McpStatusResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def mcp_status(refresh: bool = Query(default=True)) -> McpStatusResponse:
        daemon = deps.require_runtime()
        return McpStatusResponse(
            servers=[
                McpServerStatus.model_validate(item)
                for item in await daemon.mcp_status(refresh=refresh)
            ]
        )

    @router.post(
        "/v1/mcp/{name}/restart",
        response_model=McpServerStatus,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def restart_mcp(name: str) -> McpServerStatus:
        daemon = deps.require_runtime()
        try:
            return McpServerStatus.model_validate(await daemon.restart_mcp(name))
        except ValueError as exc:
            raise HTTPException(404, detail={"code": "mcp_not_found", "message": str(exc)}) from exc

    return router

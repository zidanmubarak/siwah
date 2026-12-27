"""System, update, and protocol metadata endpoints."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
from dataclasses import asdict

from fastapi import APIRouter, HTTPException, Query, Request, Response

from ...config_audit import config_warnings
from ...version import __version__
from ..dependencies import PROTOCOL_VERSION, RouteDeps
from ..event_schema import event_examples
from ..schema import (
    BuddyStatus,
    Capabilities,
    EffortRequest,
    EffortResponse,
    EventSchemaResponse,
    MetaResponse,
    OkResponse,
    UpdateApplyResponse,
    UpdateStatusResponse,
)


def build_router(deps: RouteDeps) -> APIRouter:
    router = APIRouter()

    @router.get("/v1/meta", response_model=MetaResponse, dependencies=[deps.auth], tags=["siwah"])
    async def meta() -> MetaResponse:
        buddy = (
            BuddyStatus.model_validate(deps.runtime.buddy_status())
            if deps.runtime is not None
            else BuddyStatus()
        )
        return MetaResponse(
            version=__version__,
            protocol=PROTOCOL_VERSION,
            daemon_started_at=deps.runtime.started_at if deps.runtime else "1970-01-01T00:00:00Z",
            default_effort=deps.runtime.config.agent.effort if deps.runtime else None,
            config_warnings=[warning.message for warning in config_warnings(deps.config)],
            capabilities=Capabilities(
                sse_resume=True,
                permission_modes=["ask", "auto-edit", "yolo"],
                permission_profile=deps.config.permissions.profile,
                features=[
                    "sessions",
                    "permissions",
                    "interactive_questions",
                    "openapi",
                    "files",
                    "fork",
                    "shell",
                    "auth",
                    "providers",
                    "skills",
                    "memory",
                    "checkpoints",
                    "rewind",
                    "compact",
                    "plan",
                    "verify",
                    "repomap",
                    "tasks",
                    "buddy",
                    "update",
                ],
            ),
            buddy=buddy,
        )

    @router.post(
        "/v1/agent/effort", response_model=EffortResponse, dependencies=[deps.auth], tags=["siwah"]
    )
    async def set_agent_effort(body: EffortRequest) -> EffortResponse:
        daemon = deps.require_runtime()
        try:
            value = daemon.set_default_effort(body.effort)
        except ValueError as exc:
            raise HTTPException(400, detail={"code": "effort_error", "message": str(exc)}) from exc
        return EffortResponse(effort=value)

    @router.get("/v1/health", response_model=OkResponse, dependencies=[deps.auth], tags=["siwah"])
    async def health(request: Request, response: Response) -> OkResponse:
        if deps.nonce:
            challenge = request.headers.get("x-siwah-challenge", "")
            if challenge:
                response.headers["X-Siwah-Proof"] = hmac.new(
                    deps.nonce.encode(), challenge.encode(), hashlib.sha256
                ).hexdigest()
        return OkResponse()

    @router.get(
        "/v1/update", response_model=UpdateStatusResponse, dependencies=[deps.auth], tags=["siwah"]
    )
    async def update_status(refresh: bool = Query(False)) -> UpdateStatusResponse:
        status = await asyncio.to_thread(deps.check_for_update, refresh=refresh)
        return UpdateStatusResponse(**asdict(status))

    @router.post(
        "/v1/update", response_model=UpdateApplyResponse, dependencies=[deps.auth], tags=["siwah"]
    )
    async def update_apply() -> UpdateApplyResponse:
        result = await asyncio.to_thread(deps.apply_update)
        if not result.ok:
            raise HTTPException(
                status_code=409,
                detail={"code": "update_failed", "message": result.detail},
            )
        return UpdateApplyResponse(**asdict(result))

    @router.get(
        "/v1/events/schema",
        response_model=EventSchemaResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def event_schema() -> EventSchemaResponse:
        return EventSchemaResponse(events=event_examples())

    return router

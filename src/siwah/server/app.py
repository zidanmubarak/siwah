"""FastAPI application: HTTP + SSE protocol for local clients."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from ..config import Config, load_config
from ..update import apply_update, check_for_update
from ..version import __version__
from .auth import require_token
from .dependencies import PROTOCOL_VERSION, RouteDeps, error_payload
from .routes import (
    auth as auth_routes,
)
from .routes import (
    buddy as buddy_routes,
)
from .routes import (
    checkpoints as checkpoint_routes,
)
from .routes import (
    harness as harness_routes,
)
from .routes import (
    mcp as mcp_routes,
)
from .routes import (
    models as models_routes,
)
from .routes import (
    permissions as permission_routes,
)
from .routes import (
    runs as run_routes,
)
from .routes import (
    sessions as session_routes,
)
from .routes import (
    system as system_routes,
)
from .routes import (
    tasks as task_routes,
)
from .routes import (
    workspace as workspace_routes,
)
from .runtime import DaemonRuntime, SessionBusy

webbrowser = auth_routes.webbrowser


def create_app(
    config: Config | None = None,
    *,
    runtime: DaemonRuntime | None = None,
    token: str | None = None,
    nonce: str = "",
) -> FastAPI:
    config = config or (runtime.config if runtime else load_config())

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if runtime is not None:
            await runtime.recover_interrupted_runs()
            await runtime.start_cron()
        yield
        if runtime is not None:
            runtime.registry.chatgpt_auth.close()
            await runtime.close()

    app = FastAPI(
        title="siwah",
        version=__version__,
        description="Local HTTP + SSE protocol for siwah clients.",
        openapi_url="/v1/openapi.json",
        docs_url=None,
        redoc_url=None,
        openapi_tags=[{"name": "siwah", "description": "Local protocol"}],
        lifespan=lifespan,
    )
    dependency = Depends(require_token(token))
    app.state.runtime = runtime
    deps = RouteDeps(
        config=config,
        runtime=runtime,
        nonce=nonce,
        auth=dependency,
        check_for_update=check_for_update,
        apply_update=apply_update,
    )

    @app.middleware("http")
    async def validate_protocol(request: Request, call_next):
        supplied = request.headers.get("x-siwah-protocol")
        if supplied is not None and supplied != PROTOCOL_VERSION:
            return JSONResponse(
                status_code=409,
                content=error_payload(
                    "protocol_mismatch",
                    f"Unsupported protocol {supplied!r}; this daemon requires {PROTOCOL_VERSION}",
                ),
            )
        return await call_next(request)

    @app.exception_handler(SessionBusy)
    async def session_busy_handler(_request, exc: SessionBusy):
        return JSONResponse(
            status_code=409, content=error_payload("session_busy", str(exc), retryable=True)
        )

    @app.exception_handler(HTTPException)
    async def http_exception_handler(_request, exc: HTTPException):
        detail = exc.detail
        if isinstance(detail, dict):
            body = {"error": detail}
        else:
            body = {"error": {"code": "http_error", "message": str(detail)}}
        return JSONResponse(status_code=exc.status_code, content=body)

    @app.exception_handler(ValueError)
    async def value_error_handler(_request, exc: ValueError):
        return JSONResponse(
            status_code=400,
            content={"error": {"code": "bad_request", "message": str(exc)}},
        )

    for router in (
        system_routes.build_router(deps),
        session_routes.build_router(deps),
        mcp_routes.build_router(deps),
        workspace_routes.build_router(deps),
        harness_routes.build_router(deps),
        auth_routes.build_router(deps),
        run_routes.build_router(deps),
        permission_routes.build_router(deps),
        checkpoint_routes.build_router(deps),
        models_routes.build_router(deps),
        buddy_routes.build_router(deps),
        task_routes.build_router(deps),
    ):
        app.include_router(router)

    return app


__all__ = ["create_app", "error_payload"]

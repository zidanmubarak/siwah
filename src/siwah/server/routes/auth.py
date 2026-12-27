"""Provider authentication and account endpoints."""

from __future__ import annotations

import asyncio
import contextlib
import secrets
import time
import webbrowser

from fastapi import APIRouter, HTTPException

from ...auth import AuthError
from ...config import ConfigError, add_default_providers
from ...providers.chatgpt_auth import ChatGPTSignInPending
from ...providers.openai_responses import supports_chatgpt_login
from ...providers.openrouter_auth import OpenRouterLogin, supports_browser_login
from ..dependencies import RouteDeps
from ..schema import (
    AuthBrowserFinishRequest,
    AuthBrowserStartRequest,
    AuthBrowserStartResponse,
    AuthLoginRequest,
    AuthProviderStatus,
    AuthStatusResponse,
    ChatGPTAccount,
    ChatGPTAccountsResponse,
    ChatGPTSignOutResponse,
    OkResponse,
)


def build_router(deps: RouteDeps) -> APIRouter:
    router = APIRouter()

    @router.get(
        "/v1/auth/status",
        response_model=AuthStatusResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def auth_status() -> AuthStatusResponse:
        daemon = deps.require_runtime()
        return AuthStatusResponse(
            providers=[AuthProviderStatus.model_validate(item) for item in daemon.auth_status()]
        )

    @router.post(
        "/v1/providers/defaults",
        response_model=AuthStatusResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def provider_defaults() -> AuthStatusResponse:
        daemon = deps.require_runtime()
        try:
            new_config = add_default_providers()
        except (OSError, ConfigError) as exc:
            raise HTTPException(
                500,
                detail={"code": "config_write_failed", "message": str(exc)},
            ) from exc
        providers = {**new_config.providers, **daemon.config.providers}
        if providers != daemon.config.providers:
            await daemon.reload_config(daemon.config.model_copy(update={"providers": providers}))
        return AuthStatusResponse(
            providers=[AuthProviderStatus.model_validate(item) for item in daemon.auth_status()]
        )

    @router.post(
        "/v1/auth/login",
        response_model=OkResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def auth_login(body: AuthLoginRequest) -> OkResponse:
        daemon = deps.require_runtime()
        try:
            daemon.auth_login(body.provider, body.api_key)
        except ValueError as exc:
            raise HTTPException(400, detail={"code": "auth_error", "message": str(exc)}) from exc
        return OkResponse()

    @router.post(
        "/v1/auth/browser/{provider}",
        response_model=AuthBrowserStartResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def start_browser_login(
        provider: str, body: AuthBrowserStartRequest | None = None
    ) -> AuthBrowserStartResponse:
        daemon = deps.require_runtime()
        preset = daemon.config.providers.get(provider)
        if preset is not None and supports_chatgpt_login(preset):
            try:
                flow = await daemon.registry.chatgpt_auth.begin(body.client_id if body else None)
            except AuthError as exc:
                raise HTTPException(
                    400, detail={"code": "auth_error", "message": str(exc)}
                ) from exc
            with contextlib.suppress(OSError, webbrowser.Error):
                await asyncio.to_thread(webbrowser.open, flow.url)
            return AuthBrowserStartResponse(flow_id=flow.id, url=flow.url)
        if preset is None or not supports_browser_login(preset):
            raise HTTPException(
                400, detail={"code": "auth_error", "message": "Browser sign-in unavailable."}
            )
        for flow_id, (_, pending) in list(deps.browser_logins.items()):
            if pending.expires_at <= time.monotonic():
                deps.browser_logins.pop(flow_id)
        if len(deps.browser_logins) >= 10:
            raise HTTPException(
                429, detail={"code": "auth_error", "message": "Too many pending sign-ins."}
            )
        login = OpenRouterLogin()
        flow_id = secrets.token_urlsafe(24)
        deps.browser_logins[flow_id] = (provider, login)
        url = login.authorization_url()
        with contextlib.suppress(OSError, webbrowser.Error):
            await asyncio.to_thread(webbrowser.open, url)
        return AuthBrowserStartResponse(flow_id=flow_id, url=url)

    @router.post(
        "/v1/auth/browser/{provider}/complete",
        response_model=OkResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def finish_browser_login(provider: str, body: AuthBrowserFinishRequest) -> OkResponse:
        daemon = deps.require_runtime()
        preset = daemon.config.providers.get(provider)
        if preset is not None and supports_chatgpt_login(preset):
            try:
                await daemon.registry.chatgpt_auth.finish(body.flow_id)
            except ChatGPTSignInPending as exc:
                raise HTTPException(
                    409, detail={"code": "auth_pending", "message": str(exc)}
                ) from exc
            except AuthError as exc:
                raise HTTPException(
                    400, detail={"code": "auth_error", "message": str(exc)}
                ) from exc
            daemon.registry.invalidate_chatgpt_catalog(provider)
            return OkResponse()
        pending = deps.browser_logins.get(body.flow_id)
        if (
            preset is None
            or not supports_browser_login(preset)
            or pending is None
            or pending[0] != provider
            or not body.code
        ):
            raise HTTPException(
                400, detail={"code": "auth_error", "message": "Start a new browser sign-in."}
            )
        deps.browser_logins.pop(body.flow_id)
        try:
            key = await pending[1].exchange(body.code)
            daemon.auth_login(provider, key)
        except (AuthError, ValueError) as exc:
            raise HTTPException(400, detail={"code": "auth_error", "message": str(exc)}) from exc
        return OkResponse()

    @router.get(
        "/v1/auth/chatgpt/accounts",
        response_model=ChatGPTAccountsResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def chatgpt_accounts() -> ChatGPTAccountsResponse:
        try:
            accounts = deps.require_runtime().registry.chatgpt_auth.accounts()
        except AuthError as exc:
            raise HTTPException(
                400, detail={"code": "auth_store_error", "message": str(exc)}
            ) from exc
        return ChatGPTAccountsResponse(
            accounts=[
                ChatGPTAccount.model_validate(account, from_attributes=True) for account in accounts
            ]
        )

    @router.post(
        "/v1/auth/chatgpt/sign-out",
        response_model=ChatGPTSignOutResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def chatgpt_sign_out(body: AuthBrowserStartRequest) -> ChatGPTSignOutResponse:
        daemon = deps.require_runtime()
        try:
            revoked = await daemon.registry.chatgpt_auth.sign_out(body.client_id)
        except AuthError as exc:
            raise HTTPException(400, detail={"code": "auth_error", "message": str(exc)}) from exc
        for name in daemon.config.providers:
            daemon.registry.invalidate_chatgpt_catalog(name)
        return ChatGPTSignOutResponse(revoked=revoked)

    return router

"""Provider model catalog endpoint."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Query

from ...config import ConfigError
from ...core.types import ModelInfo
from ...providers.base import ProviderError
from ..dependencies import RouteDeps
from ..schema import ModelCatalogResponse, ModelSummary, ProviderModels


def build_router(deps: RouteDeps) -> APIRouter:
    router = APIRouter()

    @router.get(
        "/v1/models",
        response_model=ModelCatalogResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def models(provider: str | None = Query(default=None)) -> ModelCatalogResponse:
        daemon = deps.require_runtime()
        roles = daemon.config.roles.model_dump(exclude_none=True)
        roles.pop("fallback", None)

        def summaries(models: list[ModelInfo]) -> list[ModelSummary]:
            return [
                ModelSummary(
                    id=model.id,
                    name=model.name,
                    context_window=model.context_window,
                    max_output=model.max_output,
                    supports_tools=model.supports_tools,
                    supports_reasoning=model.supports_reasoning,
                    efforts=model.efforts,
                    native_api=model.native_api,
                    privacy=model.privacy,
                    pricing=model.pricing,
                )
                for model in models
            ]

        if provider:
            if not daemon.has_credential(provider):
                return ModelCatalogResponse(
                    providers=[
                        ProviderModels(provider=provider, error="credential missing; run /connect")
                    ],
                    roles=roles,
                )
            try:
                return ModelCatalogResponse(
                    providers=[
                        ProviderModels(
                            provider=provider, models=summaries(await daemon.list_models(provider))
                        )
                    ],
                    roles=roles,
                )
            except (ConfigError, ProviderError) as exc:
                return ModelCatalogResponse(
                    providers=[ProviderModels(provider=provider, error=str(exc))],
                    roles=roles,
                )

        async def load(name: str) -> ProviderModels:
            if not daemon.has_credential(name):
                return ProviderModels(provider=name, error="credential missing; run /connect")
            try:
                return ProviderModels(
                    provider=name, models=summaries(await daemon.list_models(name))
                )
            except (ConfigError, ProviderError) as exc:
                return ProviderModels(provider=name, error=str(exc))

        providers = await asyncio.gather(*(load(name) for name in daemon.config.providers))
        return ModelCatalogResponse(providers=list(providers), roles=roles)

    return router

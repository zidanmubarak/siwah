"""Provider registry and role fallback routing."""

from __future__ import annotations

import asyncio
import random
import time
from pathlib import Path

import httpx

from ..auth import AuthStore
from ..config import Config, ConfigError, ModelRef
from ..core.types import (
    ChatRequest,
    Message,
    ModelInfo,
    ProviderEvent,
    RetryNotice,
    StreamOutcome,
    ToolSpec,
)
from .anthropic import AnthropicAdapter
from .base import EventSink, ProviderAdapter, ProviderError, bounded_retry_delay
from .chatgpt_auth import ChatGPTAuth
from .gemini import GeminiAdapter, VertexGeminiAdapter
from .openai_chat import OpenAIChatAdapter
from .openai_responses import OpenAIResponsesAdapter, supports_chatgpt_login
from .profiles import load_profile

MAX_TIMEOUT_ATTEMPTS = 5
MODEL_CATALOG_TTL_S = 30


class ProviderRegistry:
    def __init__(
        self,
        config: Config,
        auth: AuthStore,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        record_dir: Path | None = None,
        chatgpt_auth: ChatGPTAuth | None = None,
    ) -> None:
        self.config = config
        self.auth = auth
        self.transport = transport
        self.record_dir = record_dir
        self.chatgpt_auth = chatgpt_auth or ChatGPTAuth(auth.path.parent / "chatgpt" / "auth.json")
        self._adapters: dict[str, ProviderAdapter] = {}
        self._catalog: dict[str, tuple[float, list[ModelInfo]]] = {}
        self._catalog_locks: dict[str, asyncio.Lock] = {}
        self._catalog_versions: dict[str, int] = {}

    def adapter(self, provider: str) -> ProviderAdapter:
        if provider in self._adapters:
            return self._adapters[provider]
        provider_config = self.config.providers.get(provider)
        if provider_config is None:
            raise ConfigError(f"Unknown provider '{provider}'")
        if supports_chatgpt_login(provider_config):
            adapter = OpenAIResponsesAdapter(
                provider, provider_config, self.chatgpt_auth.access_token, transport=self.transport
            )
            self._adapters[provider] = adapter
            return adapter
        record_path = None
        if self.record_dir is not None:
            record_path = self.record_dir / f"{provider}__{len(self._adapters)}.json"
        api = provider_config.api
        if api == "anthropic_messages":
            adapter = AnthropicAdapter(
                provider,
                provider_config,
                self.auth,
                transport=self.transport,
                record_path=record_path,
            )
        elif api == "gemini":
            adapter = GeminiAdapter(
                provider,
                provider_config,
                self.auth,
                transport=self.transport,
                record_path=record_path,
            )
        elif api == "vertex_gemini":
            adapter = VertexGeminiAdapter(
                provider,
                provider_config,
                self.auth,
                transport=self.transport,
                record_path=record_path,
            )
        elif api == "openai_responses":
            adapter = OpenAIResponsesAdapter(
                provider,
                provider_config,
                auth=self.auth,
                chatgpt=False,
                transport=self.transport,
            )
        elif api == "openai_chat":
            adapter = OpenAIChatAdapter(
                provider,
                provider_config,
                self.auth,
                transport=self.transport,
                record_path=record_path,
            )
        else:
            raise ConfigError(
                f"Provider '{provider}' uses '{api}', which is not implemented. "
                "Use openai_chat, openai_responses, anthropic_messages, gemini, or vertex_gemini."
            )
        self._adapters[provider] = adapter
        return adapter

    async def list_models(self, provider: str) -> list[ModelInfo]:
        adapter = self.adapter(provider)
        lock = self._catalog_locks.setdefault(provider, asyncio.Lock())
        async with lock:
            cached = self._catalog.get(provider)
            if cached and time.monotonic() < cached[0]:
                return cached[1]
            version = self._catalog_versions.get(provider, 0)
            models = await adapter.list_models()
            if version == self._catalog_versions.get(provider, 0):
                self._catalog[provider] = (time.monotonic() + MODEL_CATALOG_TTL_S, models)
            else:
                adapter.clear_catalog()
            return models

    def invalidate_catalog(self, provider: str) -> None:
        self._catalog.pop(provider, None)
        self._catalog_versions[provider] = self._catalog_versions.get(provider, 0) + 1
        adapter = self._adapters.get(provider)
        if adapter is not None:
            adapter.clear_catalog()

    def cached_model(self, provider: str, model: str) -> ModelInfo | None:
        adapter = self._adapters.get(provider)
        if adapter is not None:
            return adapter.cached_model(model)
        return None

    def invalidate_chatgpt_catalog(self, provider: str) -> None:
        adapter = self._adapters.get(provider)
        if isinstance(adapter, OpenAIResponsesAdapter):
            self.invalidate_catalog(provider)

    async def aclose(self) -> None:
        for adapter in self._adapters.values():
            await adapter.aclose()
        self._adapters.clear()
        self._catalog.clear()


class RoleRouter:
    def __init__(self, config: Config, registry: ProviderRegistry) -> None:
        self.config = config
        self.registry = registry

    def model_refs(self, role: str, override: str | None = None) -> list[ModelRef]:
        primary = self.config.model_for_role(role, override)
        refs = [primary]
        for ref in self.config.fallback_refs():
            if ref not in refs:
                refs.append(ref)
        return refs

    async def stream(
        self,
        role: str,
        *,
        messages: list[Message],
        tools: list[ToolSpec],
        session_id: str,
        emit: EventSink,
        model_override: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        effort: str | None = None,
        require_private: bool = False,
    ) -> StreamOutcome:
        refs = self.model_refs(role, model_override)
        last_error: ProviderError | None = None
        started = False
        for ref in refs:
            # Reject unknown/public models before constructing an adapter or
            # resolving credentials. A later private fallback can still serve.
            if require_private and not _is_private(ref):
                continue
            adapter = self.registry.adapter(ref.provider)
            adapter_config = getattr(adapter, "config", None)
            max_attempts = max(1, int(getattr(adapter_config, "max_retries", 2)) + 1)
            reconnect = bool(getattr(adapter_config, "reconnect", True))
            reconnect_limit = int(getattr(adapter_config, "reconnect_max_attempts", 0) or 0)
            reconnect_delay_cap = float(
                getattr(adapter_config, "reconnect_max_delay_s", 30.0) or 30.0
            )
            timeout_attempts = 0
            attempt = 0
            privacy_blocked = False
            while True:
                # Profiles can change while a retry sleeps; recheck every
                # physical attempt, not only the requested logical model.
                if require_private and not _is_private(ref):
                    privacy_blocked = True
                    break
                text_started = False

                async def wrapped(event) -> None:
                    nonlocal started, text_started
                    started = True
                    if event.type == "text.delta" and event.text:
                        text_started = True
                    await emit(event)

                request = ChatRequest(
                    model=ref.model,
                    messages=messages,
                    tools=tools,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    effort=effort,
                )
                try:
                    return await adapter.stream_chat(request, session_id=session_id, emit=wrapped)
                except ProviderError as exc:
                    last_error = exc
                    if not exc.retryable:
                        break
                    # A dropped transport is different from a bad response: the
                    # request is stateless until a tool call executes, so the
                    # same logical request can be replayed. Reset any partial
                    # preview first and keep waiting for the provider to return.
                    reconnectable = (
                        exc.code in {"provider_transport", "provider_timeout"} and reconnect
                    )
                    if reconnectable:
                        if reconnect_limit > 0 and attempt >= reconnect_limit - 1:
                            break
                    else:
                        # Retryable in-band stream failures (overload, rate
                        # limit, truncated stream) are safe to replay after a
                        # reset when no tool call has executed: partial text is
                        # only a preview and is cleared before the next attempt.
                        # A truncated stream that emitted only reasoning did not
                        # surface an answer, so replay it as well; visible text
                        # remains protected from replay to avoid duplicates.
                        resettable_stream = exc.code in {
                            "provider_stream_error",
                            "provider_rate_limited",
                            "provider_unavailable",
                        } or (exc.code == "provider_bad_stream" and not text_started)
                        if started and exc.code != "provider_timeout" and not resettable_stream:
                            break
                        if exc.code == "provider_timeout":
                            timeout_attempts += 1
                            if timeout_attempts >= MAX_TIMEOUT_ATTEMPTS:
                                break
                        elif attempt >= max_attempts - 1:
                            break
                    if reconnectable:
                        delay = min(
                            reconnect_delay_cap,
                            (1.0 * (2 ** min(attempt, 5))) + random.uniform(0.0, 0.25),
                        )
                    else:
                        delay = bounded_retry_delay(exc.retry_after_s)
                        if delay is None:
                            delay = min(
                                8.0,
                                (0.4 * (2 ** min(attempt, 5))) + random.uniform(0.0, 0.25),
                            )
                    if started:
                        # Partial text/reasoning is not persisted yet. Clear the
                        # streamed preview before retrying so output is not duplicated.
                        await emit(ProviderEvent(type="reset"))
                        started = False
                        text_started = False
                    # Tell the client before sleeping so a slow provider does not
                    # look like a frozen run. Emit directly (not through
                    # ``wrapped``) so a retry notice never marks partial output
                    # as already delivered.
                    if reconnectable:
                        notice_max = reconnect_limit
                    elif exc.code == "provider_timeout":
                        notice_max = max(max_attempts, MAX_TIMEOUT_ATTEMPTS)
                    else:
                        notice_max = max_attempts
                    await emit(
                        ProviderEvent(
                            type="retry",
                            text=str(exc),
                            retry=RetryNotice(
                                provider=ref.provider,
                                model=ref.model,
                                attempt=attempt + 1,
                                max_attempts=notice_max,
                                delay_s=delay,
                                code=exc.code or "provider_error",
                                message=str(exc),
                            ),
                        )
                    )
                    await asyncio.sleep(delay)
                    attempt += 1
            if privacy_blocked:
                continue
            if last_error is not None and not last_error.retryable:
                break
            resettable_codes = {
                "provider_timeout",
                "provider_stream_error",
                "provider_rate_limited",
                "provider_unavailable",
            }
            if (
                started
                and last_error is not None
                and last_error.code not in resettable_codes
                and not (last_error.code == "provider_bad_stream" and not text_started)
            ):
                break
            if started:
                # Switching providers after a timeout would duplicate the
                # preview; reset it before trying the next fallback.
                await emit(ProviderEvent(type="reset"))
                started = False
        if last_error is not None:
            raise last_error
        if require_private:
            raise ProviderError(
                "No model with explicitly disabled training could serve the request",
                code="provider_privacy",
            )
        raise ProviderError("No provider could serve the request", code="no_provider")


def _is_private(ref: ModelRef) -> bool:
    try:
        profile = load_profile(ref.provider, ref.model)
    except (OSError, ValueError):
        return False
    return (
        profile.provider == ref.provider
        and profile.model == ref.model
        and profile.privacy.training is False
    )


__all__ = ["ProviderRegistry", "RoleRouter"]

from __future__ import annotations

import pytest

from siwah.auth import AuthStore
from siwah.config import Config, ProviderConfig, RolesConfig
from siwah.core.types import ProviderEvent, StreamOutcome
from siwah.providers.base import ProviderError
from siwah.providers.openai_chat import _stream_error
from siwah.providers.registry import ProviderRegistry, RoleRouter


def test_in_band_stream_errors_classify_retryable_overload_and_rate_limits():
    overloaded = _stream_error({"type": "overloaded_error", "message": "busy"})
    assert overloaded.code == "provider_unavailable"
    assert overloaded.retryable is True

    limited = _stream_error({"error": {"code": "rate_limit_exceeded", "message": "slow down"}})
    assert limited.code == "provider_rate_limited"
    assert limited.retryable is True

    bad = _stream_error({"type": "invalid_request_error", "message": "bad input"})
    assert bad.code == "provider_stream_error"
    assert bad.retryable is False


@pytest.mark.asyncio
async def test_router_retries_overloaded_stream_after_partial_reasoning(
    tmp_path, monkeypatch
) -> None:
    config = Config(
        providers={
            "mock": ProviderConfig(
                api="openai_chat",
                base_url="https://mock.invalid/v1",
                max_retries=1,
            )
        },
        roles=RolesConfig(main="mock/model-a"),
    )
    registry = ProviderRegistry(config, AuthStore(tmp_path / "auth.json"))
    events: list[ProviderEvent] = []

    class OverloadedAdapter:
        api = "openai_chat"
        provider_name = "mock"

        def __init__(self) -> None:
            self.config = config.providers["mock"]
            self.calls = 0

        async def stream_chat(self, request, *, session_id, emit):
            self.calls += 1
            await emit(ProviderEvent(type="reasoning.delta", text="partial "))
            if self.calls == 1:
                raise ProviderError("overloaded", code="provider_unavailable", retryable=True)
            await emit(ProviderEvent(type="text.delta", text="done"))
            return StreamOutcome(
                provider="mock", model="model-a", text="done", finish_reason="stop"
            )

        async def aclose(self):
            return None

    adapter = OverloadedAdapter()
    registry._adapters["mock"] = adapter  # type: ignore[assignment]

    async def emit(event: ProviderEvent) -> None:
        events.append(event)

    async def sleep(_delay: float) -> None:
        return None

    monkeypatch.setattr("siwah.providers.registry.asyncio.sleep", sleep)
    try:
        result = await RoleRouter(config, registry).stream(
            "main", messages=[], tools=[], session_id="ses", emit=emit
        )
    finally:
        await registry.aclose()
    assert result.text == "done"
    assert adapter.calls == 2
    types = [event.type for event in events]
    assert "reset" in types and "retry" in types
    assert types.index("reset") < types.index("retry")


@pytest.mark.asyncio
async def test_router_retries_truncated_stream_after_partial_reasoning(
    tmp_path, monkeypatch
) -> None:
    config = Config(
        providers={
            "mock": ProviderConfig(
                api="openai_chat",
                base_url="https://mock.invalid/v1",
                max_retries=1,
            )
        },
        roles=RolesConfig(main="mock/model-a"),
    )
    registry = ProviderRegistry(config, AuthStore(tmp_path / "auth.json"))
    events: list[ProviderEvent] = []

    class TruncatedAdapter:
        api = "openai_chat"
        provider_name = "mock"

        def __init__(self) -> None:
            self.config = config.providers["mock"]
            self.calls = 0

        async def stream_chat(self, request, *, session_id, emit):
            self.calls += 1
            await emit(ProviderEvent(type="reasoning.delta", text="partial reasoning"))
            if self.calls == 1:
                raise ProviderError(
                    "Provider stream ended without finish_reason or [DONE]",
                    code="provider_bad_stream",
                    retryable=True,
                )
            await emit(ProviderEvent(type="text.delta", text="done"))
            return StreamOutcome(
                provider="mock", model="model-a", text="done", finish_reason="stop"
            )

        async def aclose(self):
            return None

    adapter = TruncatedAdapter()
    registry._adapters["mock"] = adapter  # type: ignore[assignment]

    async def emit(event: ProviderEvent) -> None:
        events.append(event)

    async def sleep(_delay: float) -> None:
        return None

    monkeypatch.setattr("siwah.providers.registry.asyncio.sleep", sleep)
    try:
        result = await RoleRouter(config, registry).stream(
            "main", messages=[], tools=[], session_id="ses", emit=emit
        )
    finally:
        await registry.aclose()
    assert result.text == "done"
    assert adapter.calls == 2
    types = [event.type for event in events]
    assert "reset" in types and "retry" in types
    assert types.index("reset") < types.index("retry")

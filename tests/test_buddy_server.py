from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest

from siwah.auth import AuthStore
from siwah.config import (
    AuthConfig,
    CheckpointConfig,
    Config,
    PermissionsConfig,
    ProviderConfig,
    RolesConfig,
    VerifyConfig,
)
from siwah.core.buddy import BuddySettings
from siwah.core.storage import Store
from siwah.core.types import Message
from siwah.providers.base import ProviderError
from siwah.providers.registry import ProviderRegistry, RoleRouter
from siwah.redaction import clear_registered_secrets, register_secret
from siwah.server.app import create_app
from siwah.server.runtime import DaemonRuntime

from .conftest import ScriptedAdapter, outcome, tool_call


def buddy_config() -> Config:
    return Config(
        providers={
            "mock": ProviderConfig(
                api="openai_chat",
                base_url="https://mock.invalid/v1",
                models_url="https://mock.invalid/v1/models",
                auth=AuthConfig(scheme="none"),
                max_retries=0,
            )
        },
        roles=RolesConfig(main="mock/main-model"),
        permissions=PermissionsConfig(mode="ask"),
        verify=VerifyConfig(auto=False),
        checkpoints=CheckpointConfig(enabled=False),
    )


def make_runtime(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    settings: BuddySettings | None = None,
    buddy_config_path: Path | None = None,
    outcomes: list[Any] | None = None,
) -> tuple[DaemonRuntime, ScriptedAdapter]:
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path / "home"))
    config = buddy_config()
    auth = AuthStore(tmp_path / "auth.json")
    adapter = ScriptedAdapter(list(outcomes or []), config.providers["mock"])
    registry = ProviderRegistry(config, auth)
    registry._adapters["mock"] = adapter  # type: ignore[assignment]
    router = RoleRouter(config, registry)
    runtime = DaemonRuntime(
        config,
        auth=auth,
        store=Store(tmp_path / "state.db"),
        registry=registry,
        router=router,
        buddy=settings,
        buddy_config_path=buddy_config_path,
    )
    return runtime, adapter


def headers() -> dict[str, str]:
    return {"Authorization": "Bearer test-token"}


@pytest.mark.asyncio
async def test_buddy_meta_and_disabled_chat_contract(tmp_path, monkeypatch):
    runtime, adapter = make_runtime(tmp_path, monkeypatch)
    try:
        session = runtime.store.create_session(
            cwd=str(tmp_path), model="mock/session-model", title="Main"
        )
        runtime.store.append_message(session.id, Message(role="user", content="Earlier question"))
        before_views = runtime.store.get_message_views(session.id)
        app = create_app(runtime.config, runtime=runtime, token="test-token")
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            unauthorized = await client.post(
                f"/v1/sessions/{session.id}/buddy", json={"message": "hello"}
            )
            meta = await client.get("/v1/meta", headers=headers())
            missing = await client.post(
                "/v1/sessions/missing/buddy", json={"message": "hello"}, headers=headers()
            )
            disabled = await client.post(
                f"/v1/sessions/{session.id}/buddy",
                json={"message": "hello"},
                headers=headers(),
            )
            empty = await client.post(
                f"/v1/sessions/{session.id}/buddy",
                json={"message": ""},
                headers=headers(),
            )
            extra = await client.post(
                f"/v1/sessions/{session.id}/buddy",
                json={"message": "hello", "unexpected": True},
                headers=headers(),
            )
            too_many_history = await client.post(
                f"/v1/sessions/{session.id}/buddy",
                json={
                    "message": "hello",
                    "history": [{"role": "user", "content": "x"}] * 13,
                },
                headers=headers(),
            )
            bad_history_role = await client.post(
                f"/v1/sessions/{session.id}/buddy",
                json={
                    "message": "hello",
                    "history": [{"role": "tool", "content": "x"}],
                },
                headers=headers(),
            )
            long_context = await client.post(
                f"/v1/sessions/{session.id}/buddy",
                json={"message": "hello", "selected_context": "x" * 8_001},
                headers=headers(),
            )

        assert unauthorized.status_code == 401
        assert meta.status_code == 200
        body = meta.json()
        assert body["buddy"] == {
            "enabled": False,
            "visible": True,
            "notifications": False,
            "muted": False,
            "notification_frequency": "normal",
            "style": "minimal",
            "read_only": True,
        }
        assert "buddy" in body["capabilities"]["features"]
        assert missing.status_code == 404
        assert missing.json()["error"]["code"] == "session_not_found"
        assert disabled.status_code == 409
        assert disabled.json()["error"]["code"] == "buddy_disabled"
        assert "[buddy] enabled = true" in disabled.json()["error"]["message"]
        assert empty.status_code == 422
        assert extra.status_code == 422
        assert too_many_history.status_code == 422
        assert bad_history_role.status_code == 422
        assert long_context.status_code == 422
        assert adapter.requests == []
        assert runtime.store.get_message_views(session.id) == before_views
        assert runtime.tasks.list(session.id) == []

        unavailable_app = create_app(Config(), runtime=None, token="test-token")
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=unavailable_app), base_url="http://test"
        ) as client:
            unavailable_meta = await client.get("/v1/meta", headers=headers())
            unavailable_chat = await client.post(
                f"/v1/sessions/{session.id}/buddy",
                json={"message": "hello"},
                headers=headers(),
            )
        assert unavailable_meta.status_code == 200
        assert unavailable_meta.json()["buddy"]["enabled"] is False
        assert unavailable_chat.status_code == 503
        assert unavailable_chat.json()["error"]["code"] == "runtime_unavailable"
    finally:
        await runtime.close()


@pytest.mark.asyncio
async def test_buddy_chat_route_is_read_only_bounded_and_redacted(tmp_path, monkeypatch):
    secret = "synthetic-buddy-route-secret-12345"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    runtime, adapter = make_runtime(
        tmp_path,
        monkeypatch,
        settings=BuddySettings(
            enabled=True,
            notifications=True,
            style="sprite",
            notification_frequency="high",
        ),
        outcomes=[
            outcome(
                text=f"Consider smaller steps with {secret}",
                tool_calls=[
                    tool_call(
                        "write_file",
                        {"path": str(workspace / "should_not_exist.txt"), "content": "mutated"},
                    )
                ],
            )
        ],
    )
    try:
        session = runtime.store.create_session(
            cwd=str(workspace), model="mock/session-model", title="Main", mode="plan"
        )
        runtime.store.append_message(session.id, Message(role="user", content=f"remember {secret}"))
        runtime.store.append_message(
            session.id,
            Message(role="tool", content="TOOL_OUTPUT_MUST_NOT_APPEAR", tool_call_id="call_1"),
        )
        register_secret("buddy-route-test", secret)
        before_views = runtime.store.get_message_views(session.id)
        before_session = runtime.store.get_session(session.id)
        app = create_app(runtime.config, runtime=runtime, token="test-token")
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            meta = await client.get("/v1/meta", headers=headers())
            response = await client.post(
                f"/v1/sessions/{session.id}/buddy",
                headers=headers(),
                json={
                    "message": "How should I refactor?",
                    "selected_context": f"selected {secret}",
                    "history": [
                        {"role": "user", "content": "buddy question"},
                        {"role": "assistant", "content": "buddy answer"},
                    ],
                },
            )

        assert meta.status_code == 200
        assert meta.json()["buddy"]["enabled"] is True
        assert meta.json()["buddy"]["notifications"] is True
        assert meta.json()["buddy"]["notification_frequency"] == "high"
        assert meta.json()["buddy"]["style"] == "sprite"
        assert response.status_code == 200
        payload = response.json()
        assert payload == {
            "reply": "Consider smaller steps with [REDACTED:buddy-route-test]",
            "provider": "mock",
            "model": "model-a",
            "read_only": True,
            "handoff_available": True,
        }
        assert secret not in response.text
        assert len(adapter.requests) == 1
        request = adapter.requests[0]
        assert request.model == "session-model"
        assert request.tools == []
        assert [message.role for message in request.messages] == [
            "system",
            "user",
            "assistant",
            "user",
        ]
        assert request.messages[1].content == "buddy question"
        assert request.messages[2].content == "buddy answer"
        assert request.messages[3].content == "How should I refactor?"
        system = request.messages[0].content or ""
        assert str(workspace) in system
        assert "Main" in system
        assert "plan" in system
        assert "session-model" in system
        assert "read-only" in system.lower()
        assert "selected [REDACTED:buddy-route-test]" in system
        assert "remember [REDACTED:buddy-route-test]" in system
        assert secret not in system
        assert "TOOL_OUTPUT_MUST_NOT_APPEAR" not in system
        assert all(message.tool_calls == [] for message in request.messages)
        assert not (workspace / "should_not_exist.txt").exists()
        assert runtime.store.get_message_views(session.id) == before_views
        after_session = runtime.store.get_session(session.id)
        assert before_session is not None
        assert after_session is not None
        assert after_session.model_dump() == before_session.model_dump()
        assert runtime.tasks.list(session.id) == []
    finally:
        clear_registered_secrets("buddy-route-test")
        await runtime.close()


@pytest.mark.asyncio
async def test_buddy_chat_route_maps_provider_and_unavailable_errors(tmp_path, monkeypatch):
    secret = "synthetic-buddy-route-error-secret-12345"
    runtime, _adapter = make_runtime(tmp_path, monkeypatch, settings=BuddySettings(enabled=True))
    try:
        session = runtime.store.create_session(
            cwd=str(tmp_path), model="mock/session-model", title="Main"
        )
        register_secret("buddy-route-error-test", secret)
        app = create_app(runtime.config, runtime=runtime, token="test-token")

        async def failing_stream(*_args: Any, **_kwargs: Any):
            raise ProviderError(f"provider rejected {secret}", retryable=True)

        monkeypatch.setattr(runtime.router, "stream", failing_stream)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            failed = await client.post(
                f"/v1/sessions/{session.id}/buddy",
                json={"message": "hello"},
                headers=headers(),
            )

        assert failed.status_code == 502
        error = failed.json()["error"]
        assert error["code"] == "buddy_provider_error"
        assert error["retryable"] is True
        assert "provider rejected" in error["message"]
        assert secret not in failed.text

        async def empty_stream(*_args: Any, **_kwargs: Any):
            return outcome(text="   ")

        monkeypatch.setattr(runtime.router, "stream", empty_stream)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            empty = await client.post(
                f"/v1/sessions/{session.id}/buddy",
                json={"message": "hello"},
                headers=headers(),
            )
        assert empty.status_code == 409
        assert empty.json()["error"]["code"] == "buddy_unavailable"
        assert "did not return a text reply" in empty.json()["error"]["message"]
    finally:
        clear_registered_secrets("buddy-route-error-test")
        await runtime.close()


@pytest.mark.asyncio
async def test_buddy_config_file_enables_meta_and_dedicated_role(tmp_path, monkeypatch):
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        """[buddy]
enabled = true
notifications = true
notification_frequency = "low"
style = "sprite"

[roles]
main = "mock/main-model"
buddy = "mock/buddy-model"
""",
        encoding="utf-8",
    )
    runtime, adapter = make_runtime(
        tmp_path,
        monkeypatch,
        buddy_config_path=config_path,
        outcomes=[outcome(text="Buddy reply")],
    )
    try:
        session = runtime.store.create_session(
            cwd=str(tmp_path), model="mock/session-model", title="Main"
        )
        app = create_app(runtime.config, runtime=runtime, token="test-token")
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            meta = await client.get("/v1/meta", headers=headers())
            response = await client.post(
                f"/v1/sessions/{session.id}/buddy",
                json={"message": "hello"},
                headers=headers(),
            )

        assert meta.status_code == 200
        assert meta.json()["buddy"] == {
            "enabled": True,
            "visible": True,
            "notifications": True,
            "muted": False,
            "notification_frequency": "low",
            "style": "sprite",
            "read_only": True,
        }
        assert response.status_code == 200
        assert response.json()["reply"] == "Buddy reply"
        assert len(adapter.requests) == 1
        assert adapter.requests[0].model == "buddy-model"
        assert adapter.requests[0].tools == []
    finally:
        await runtime.close()

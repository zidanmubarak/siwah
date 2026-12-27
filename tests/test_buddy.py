from __future__ import annotations

from pathlib import Path
from typing import Any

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
from siwah.core.buddy import (
    BuddyDisabled,
    BuddyProviderError,
    BuddySettings,
    BuddyUnavailable,
    build_buddy_messages,
    clip_text,
    load_buddy_settings,
    parse_buddy_settings,
    recent_buddy_context,
)
from siwah.core.storage import Session, Store
from siwah.core.types import Message
from siwah.providers.base import ProviderError
from siwah.providers.registry import ProviderRegistry, RoleRouter
from siwah.redaction import clear_registered_secrets, register_secret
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


def test_buddy_settings_load_lenient_toml_without_rewriting(tmp_path: Path):
    path = tmp_path / "config.toml"
    content = """[buddy]
enabled = true
visible = false
notifications = true
muted = true
notification_frequency = "high"
style = "sprite"
future_option = "kept"

[roles]
main = "mock/model-a"
buddy = "mock/model-b"
"""
    path.write_text(content, encoding="utf-8")

    settings = load_buddy_settings(path)
    assert settings == BuddySettings(
        enabled=True,
        visible=False,
        notifications=True,
        muted=True,
        notification_frequency="high",
        style="sprite",
        role="mock/model-b",
    )
    assert path.read_text(encoding="utf-8") == content
    assert load_buddy_settings(None) == BuddySettings()
    assert load_buddy_settings(tmp_path / "missing.toml") == BuddySettings()


def test_buddy_settings_fall_back_on_malformed_or_invalid_values(tmp_path: Path):
    broken = tmp_path / "broken.toml"
    broken.write_text("[buddy\n", encoding="utf-8")
    assert load_buddy_settings(broken) == BuddySettings()

    invalid = tmp_path / "invalid.toml"
    invalid.write_text(
        """[buddy]
enabled = "yes"
visible = 0
notifications = 1
muted = true
notification_frequency = "extreme"
style = "fancy"

[roles]
buddy = "not-a-model"
""",
        encoding="utf-8",
    )
    settings = load_buddy_settings(invalid)
    assert settings.enabled is False
    assert settings.visible is True
    assert settings.notifications is False
    assert settings.muted is True
    assert settings.notification_frequency == "normal"
    assert settings.style == "minimal"
    assert settings.role is None

    parsed = parse_buddy_settings(
        {"enabled": True, "notification_frequency": " LOW ", "style": "Sprite"},
        role="mock/model-b",
    )
    assert parsed.enabled is True
    assert parsed.notification_frequency == "low"
    assert parsed.style == "sprite"
    assert parsed.role == "mock/model-b"
    assert parse_buddy_settings(None, role="bad").role is None


def test_clip_text_strips_controls_and_respects_limits():
    assert clip_text(" \x1b[31mred\x1b[0m\x00 ", 20) == "red"
    assert clip_text("abcdefghij", 5) == "abcde"
    assert clip_text("abcdefghij", 25) == "abcdefghij"
    assert clip_text("  spaced  ", 20) == "spaced"
    long = clip_text("x" * 100, 30)
    assert len(long) <= 30
    assert long.endswith("...[truncated]")
    assert clip_text("hidden", 0) == ""


def test_recent_context_filters_roles_redacts_and_is_bounded():
    secret = "synthetic-buddy-secret-12345"
    register_secret("buddy-context-test", secret)
    try:
        views = [
            {"role": "system", "content": "SYSTEM_PROMPT_MUST_NOT_APPEAR"},
            {"role": "user", "content": "FIRST_USER_MESSAGE"},
            {"role": "assistant", "content": "SECOND_ASSISTANT_MESSAGE"},
            {"role": "tool", "content": "TOOL_OUTPUT_MUST_NOT_APPEAR"},
            {"role": "user", "content": f"LATEST {secret}"},
            {"role": "assistant", "content": "   "},
        ]
        pairs = recent_buddy_context(views, limit=2, max_chars=200)
        assert pairs == [
            ("assistant", "SECOND_ASSISTANT_MESSAGE"),
            ("user", "LATEST [REDACTED:buddy-context-test]"),
        ]
        joined = " ".join(content for _, content in pairs)
        assert "SYSTEM_PROMPT_MUST_NOT_APPEAR" not in joined
        assert "TOOL_OUTPUT_MUST_NOT_APPEAR" not in joined
        assert secret not in joined

        bounded = recent_buddy_context(
            [
                {"role": "user", "content": "OLDER_USER"},
                {"role": "assistant", "content": "B" * 5_000},
            ],
            limit=6,
            max_chars=100,
        )
        assert len(bounded) == 1
        assert bounded[0][0] == "assistant"
        assert len(bounded[0][1]) <= 100
        assert bounded[0][1].endswith("...[truncated]")
    finally:
        clear_registered_secrets("buddy-context-test")


def test_buddy_messages_are_bounded_and_do_not_leak_tools_or_secrets():
    secret = "synthetic-buddy-secret-67890"
    register_secret("buddy-message-test", secret)
    try:
        session = Session(
            id="ses_demo",
            title="Refactor auth",
            cwd="/work/project",
            model="mock/main",
            mode="plan",
            created_at="2026-01-01T00:00:00Z",
            updated_at="2026-01-01T00:00:00Z",
        )
        messages = build_buddy_messages(
            session,
            question=f"  explain {secret}  ",
            recent=[
                ("tool", "TOOL_OUTPUT_MUST_NOT_APPEAR"),
                ("user", f"remember {secret} " + "U" * 3_000),
                ("assistant", "recent assistant answer"),
            ],
            selected_context=f"selected {secret} " + "S" * 5_000,
            history=[
                ("user", "buddy question"),
                ("assistant", "buddy answer"),
                ("system", "SYSTEM_HISTORY_MUST_NOT_APPEAR"),
            ],
        )
        assert [message.role for message in messages] == [
            "system",
            "user",
            "assistant",
            "user",
        ]
        system = messages[0].content or ""
        assert "read-only" in system.lower()
        assert "cannot inspect files" in system
        assert "/work/project" in system
        assert "Refactor auth" in system
        assert "plan" in system
        assert "mock/main" in system
        assert "recent assistant answer" in system
        assert "selected [REDACTED:buddy-message-test]" in system
        assert secret not in system
        assert "TOOL_OUTPUT_MUST_NOT_APPEAR" not in system
        assert "SYSTEM_HISTORY_MUST_NOT_APPEAR" not in " ".join(
            message.content or "" for message in messages
        )
        assert "U" * 2_100 not in system
        assert "S" * 4_100 not in system
        assert messages[1].content == "buddy question"
        assert messages[2].content == "buddy answer"
        assert messages[3].content == "explain [REDACTED:buddy-message-test]"
        assert all(message.tool_calls == [] for message in messages)

        huge_history = build_buddy_messages(
            session,
            question="follow up",
            history=[("assistant", "H" * 10_000)],
        )
        assert huge_history[1].role == "assistant"
        assert len(huge_history[1].content or "") <= 4_000
        assert (huge_history[1].content or "").endswith("...[truncated]")

        with pytest.raises(BuddyUnavailable):
            build_buddy_messages(session, question=" \x00 ")
    finally:
        clear_registered_secrets("buddy-message-test")


@pytest.mark.asyncio
async def test_disabled_buddy_never_calls_router(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    runtime, adapter = make_runtime(tmp_path, monkeypatch)
    session = runtime.store.create_session(
        cwd=str(tmp_path), model="mock/session-model", title="Main"
    )
    try:
        assert runtime.buddy_status() == {
            "enabled": False,
            "visible": True,
            "notifications": False,
            "muted": False,
            "notification_frequency": "normal",
            "style": "minimal",
            "read_only": True,
        }
        with pytest.raises(BuddyDisabled):
            await runtime.buddy_chat(session.id, question="Should I refactor?")
        assert adapter.requests == []
        with pytest.raises(BuddyDisabled):
            await runtime.buddy_chat(session.id, question="\x00")
        assert adapter.requests == []
    finally:
        await runtime.close()


@pytest.mark.asyncio
async def test_buddy_chat_is_read_only_bounded_and_stateless(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    secret = "synthetic-buddy-chat-secret-12345"
    cwd = tmp_path / "repo"
    cwd.mkdir()
    runtime, adapter = make_runtime(
        tmp_path,
        monkeypatch,
        settings=BuddySettings(enabled=True),
        outcomes=[
            outcome(
                text=f"Try a smaller refactor using {secret}",
                tool_calls=[
                    tool_call(
                        "write_file",
                        {"path": str(cwd / "should_not_exist.txt"), "content": "mutated"},
                    )
                ],
            )
        ],
    )
    try:
        session = runtime.store.create_session(
            cwd=str(cwd), model="mock/session-model", title="Main", mode="plan"
        )
        runtime.store.append_message(session.id, Message(role="user", content=f"remember {secret}"))
        runtime.store.append_message(
            session.id,
            Message(role="tool", content="TOOL_OUTPUT_MUST_NOT_APPEAR", tool_call_id="call_1"),
        )
        runtime.store.append_message(
            session.id, Message(role="assistant", content="recent assistant answer")
        )
        register_secret("buddy-chat-test", secret)
        before_session = runtime.store.get_session(session.id)
        before_views = runtime.store.get_message_views(session.id)

        reply = await runtime.buddy_chat(
            session.id,
            question="Should I refactor?",
            selected_context=f"selected {secret}",
            history=[("user", "buddy question"), ("assistant", "buddy answer")],
        )

        assert reply.reply == "Try a smaller refactor using [REDACTED:buddy-chat-test]"
        assert reply.provider == "mock"
        assert reply.model == "model-a"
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
        assert request.messages[-1].content == "Should I refactor?"
        system = request.messages[0].content or ""
        assert str(cwd) in system
        assert "Main" in system
        assert "plan" in system
        assert "session-model" in system
        assert "read-only" in system.lower()
        assert "selected [REDACTED:buddy-chat-test]" in system
        assert "remember [REDACTED:buddy-chat-test]" in system
        assert secret not in system
        assert "TOOL_OUTPUT_MUST_NOT_APPEAR" not in system
        assert all(message.tool_calls == [] for message in request.messages)

        assert not (cwd / "should_not_exist.txt").exists()
        assert runtime.store.get_message_views(session.id) == before_views
        after_session = runtime.store.get_session(session.id)
        assert after_session is not None
        assert after_session.model_dump() == before_session.model_dump()  # type: ignore[union-attr]
        assert runtime.tasks.list(session.id) == []
    finally:
        clear_registered_secrets("buddy-chat-test")
        await runtime.close()


@pytest.mark.asyncio
async def test_buddy_role_override_and_blank_question(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    runtime, adapter = make_runtime(
        tmp_path,
        monkeypatch,
        settings=BuddySettings(enabled=True, role="mock/buddy-model"),
        outcomes=[outcome(text="Buddy answer")],
    )
    try:
        session = runtime.store.create_session(
            cwd=str(tmp_path), model="mock/session-model", title="Main"
        )
        reply = await runtime.buddy_chat(session.id, question="  How would you test this?  ")
        assert reply.reply == "Buddy answer"
        assert adapter.requests[0].model == "buddy-model"
        assert adapter.requests[0].messages[-1].content == "How would you test this?"

        with pytest.raises(BuddyUnavailable):
            await runtime.buddy_chat(session.id, question=" \x00 ")
        assert len(adapter.requests) == 1
    finally:
        await runtime.close()


@pytest.mark.asyncio
async def test_buddy_provider_errors_are_redacted_and_retryable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    secret = "synthetic-buddy-error-secret-12345"
    runtime, _adapter = make_runtime(tmp_path, monkeypatch, settings=BuddySettings(enabled=True))
    session = runtime.store.create_session(
        cwd=str(tmp_path), model="mock/session-model", title="Main"
    )
    register_secret("buddy-error-test", secret)

    async def failing_stream(*_args: Any, **_kwargs: Any):
        raise ProviderError(f"upstream rejected {secret}", retryable=True)

    monkeypatch.setattr(runtime.router, "stream", failing_stream)
    try:
        with pytest.raises(BuddyProviderError) as caught:
            await runtime.buddy_chat(session.id, question="hello")
        assert caught.value.retryable is True
        assert secret not in str(caught.value)

        async def empty_stream(*_args: Any, **_kwargs: Any):
            return outcome(text="   ")

        monkeypatch.setattr(runtime.router, "stream", empty_stream)
        with pytest.raises(BuddyUnavailable, match="did not return a text reply"):
            await runtime.buddy_chat(session.id, question="hello")
    finally:
        clear_registered_secrets("buddy-error-test")
        await runtime.close()


@pytest.mark.asyncio
async def test_buddy_config_path_loads_and_reloads_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        """[buddy]
enabled = true
notifications = true
notification_frequency = "high"
style = "sprite"

[roles]
buddy = "mock/buddy-model"
""",
        encoding="utf-8",
    )
    runtime, adapter = make_runtime(
        tmp_path, monkeypatch, buddy_config_path=config_path, outcomes=[outcome(text="ok")]
    )
    try:
        assert runtime.buddy_status() == {
            "enabled": True,
            "visible": True,
            "notifications": True,
            "muted": False,
            "notification_frequency": "high",
            "style": "sprite",
            "read_only": True,
        }
        session = runtime.store.create_session(
            cwd=str(tmp_path), model="mock/session-model", title="Main"
        )
        await runtime.buddy_chat(session.id, question="hello")
        assert adapter.requests[0].model == "buddy-model"

        config_path.write_text("[buddy]\nenabled = false\n", encoding="utf-8")
        await runtime.reload_config(runtime.config)
        assert runtime.buddy.enabled is False
        assert runtime.buddy.role is None
    finally:
        await runtime.close()

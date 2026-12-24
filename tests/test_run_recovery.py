from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from siwah.auth import AuthStore
from siwah.core.loop import AgentLoop
from siwah.core.storage import Store
from siwah.core.types import Message, ToolCall
from siwah.providers.registry import ProviderRegistry, RoleRouter
from siwah.server.runtime import DaemonRuntime
from siwah.tools.base import ToolRegistry
from siwah.tools.runtime import default_tools

from .conftest import ScriptedAdapter, outcome


def _runtime(config, store: Store, outcomes) -> tuple[DaemonRuntime, ScriptedAdapter]:
    adapter = ScriptedAdapter(outcomes, config.providers["mock"])
    registry = ProviderRegistry(config, AuthStore())
    registry._adapters["mock"] = adapter  # type: ignore[assignment]
    router = RoleRouter(config, registry)
    loop = AgentLoop(
        config=config,
        store=store,
        router=router,
        tools=ToolRegistry(default_tools()),
    )
    runtime = DaemonRuntime(
        config,
        store=store,
        registry=registry,
        router=router,
        loop=loop,
    )
    return runtime, adapter


async def _wait_idle(runtime: DaemonRuntime, session_id: str) -> None:
    for _ in range(200):
        if not runtime.is_running(session_id):
            return
        await asyncio.sleep(0.01)
    raise AssertionError("run did not finish")


@pytest.mark.asyncio
async def test_recovery_resumes_interrupted_run_once_and_settles_dangling_tool(
    config, store: Store, sample_repo: Path
):
    runtime, adapter = _runtime(config, store, [outcome(text="Recovered and finished.")])
    try:
        session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
        store.append_message(session.id, Message(role="user", content="Do the work"))
        store.append_message(
            session.id,
            Message(
                role="assistant",
                tool_calls=[ToolCall(id="call_lost", name="bash", arguments={"command": "true"})],
            ),
        )
        store.update_session(
            session.id,
            status="running",
            metadata={
                "active_run": {
                    "run_id": "run_lost",
                    "started_at": "2026-01-01T00:00:00+00:00",
                    "continuation": False,
                }
            },
        )

        assert await runtime.recover_interrupted_runs() == [session.id]
        await _wait_idle(runtime, session.id)

        current = store.get_session(session.id)
        assert current is not None
        assert current.status == "idle"
        assert "last_run_error" not in current.metadata
        assert "active_run" not in current.metadata
        assert "auto_resume_attempts" not in current.metadata
        views = store.get_message_views(session.id)
        tool_rows = [view for view in views if view.get("role") == "tool"]
        assert len(tool_rows) == 1
        assert "interrupted" in (tool_rows[0].get("content") or "")
        assert adapter.requests, "auto-resume should call the provider"
        assert "Recovered and finished." in (
            next(
                (
                    view.get("content") or ""
                    for view in reversed(views)
                    if view.get("role") == "assistant"
                ),
                "",
            )
        )
    finally:
        await runtime.close()


@pytest.mark.asyncio
async def test_recovery_does_not_loop_after_one_resume_attempt(
    config, store: Store, sample_repo: Path
):
    runtime, adapter = _runtime(config, store, [outcome(text="should not run")])
    try:
        session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
        store.append_message(session.id, Message(role="user", content="Do the work"))
        store.update_session(
            session.id,
            status="running",
            metadata={
                "auto_resume_attempts": 1,
                "active_run": {
                    "run_id": "run_lost",
                    "started_at": "2026-01-01T00:00:00+00:00",
                    "continuation": True,
                },
            },
        )
        assert await runtime.recover_interrupted_runs() == []
        current = store.get_session(session.id)
        assert current is not None
        assert current.status == "error"
        assert current.metadata["last_run_error"]["code"] == "run_interrupted"
        assert "already attempted" in current.metadata["last_run_error"]["message"]
        assert adapter.requests == []
    finally:
        await runtime.close()


@pytest.mark.asyncio
async def test_legacy_stale_running_session_gets_interrupted_notice_without_resume(
    config, store: Store, sample_repo: Path
):
    runtime, adapter = _runtime(config, store, [outcome(text="should not run")])
    try:
        session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
        store.update_session(session.id, status="running")
        assert await runtime.recover_interrupted_runs() == []
        current = store.get_session(session.id)
        assert current is not None
        assert current.status == "error"
        assert current.metadata["last_run_error"]["code"] == "run_interrupted"
        assert adapter.requests == []
    finally:
        await runtime.close()


@pytest.mark.asyncio
async def test_normal_run_clears_active_run_marker(config, store: Store, sample_repo: Path):
    runtime, adapter = _runtime(config, store, [outcome(text="Done.")])
    try:
        session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
        runtime.start_run(session, "Finish this")
        await _wait_idle(runtime, session.id)
        current = store.get_session(session.id)
        assert current is not None
        assert current.status == "idle"
        assert "active_run" not in current.metadata
        assert adapter.requests
    finally:
        await runtime.close()

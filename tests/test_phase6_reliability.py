"""Phase 6 reliability, security, and performance regression tests (mocked providers)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from siwah.auth import AuthStore
from siwah.config import (
    AgentConfig,
    Config,
    PermissionRule,
    PermissionsConfig,
    ProviderConfig,
)
from siwah.core.best_of_n import BestOfN
from siwah.core.loop import AgentLoop
from siwah.core.orchestration import TaskCoordinator, TaskPlan, TaskSpec
from siwah.core.storage import Store
from siwah.core.subagents import SubagentManager
from siwah.core.tasks import TaskService, agent_task_id
from siwah.core.types import ChatRequest, ProviderEvent, StreamOutcome
from siwah.core.worktree import Worktree
from siwah.core.worktrees import SessionWorktreeError
from siwah.paths import trajectories_dir
from siwah.permissions.policy import PermissionPolicy, PermissionRequest
from siwah.providers.base import ProviderError
from siwah.providers.registry import ProviderRegistry
from siwah.redaction import clear_registered_secrets, register_secret
from siwah.server.events import EventBus
from siwah.server.runtime import DaemonRuntime
from siwah.tools.base import ToolContext
from siwah.tools.task import TaskTool

from .conftest import ScriptedAdapter, make_loop, outcome, tool_call


class _FailingAdapter(ScriptedAdapter):
    def __init__(
        self, error: Exception, provider_config: ProviderConfig, *, partial: bool = False
    ) -> None:
        super().__init__([], provider_config)
        self.error = error
        self.partial = partial

    async def stream_chat(
        self, request: ChatRequest, *, session_id: str, emit: Any
    ) -> StreamOutcome:
        if self.partial:
            await emit(ProviderEvent(type="text.delta", text="partial "))
        raise self.error


def _git_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "file.txt").write_text("base\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.invalid"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "initial"], cwd=repo, check=True)
    return repo


async def _wait_event(runtime: DaemonRuntime, session_id: str, name: str) -> Any:
    async with asyncio.timeout(5):
        stream = runtime.bus(session_id).subscribe()
        try:
            async for event in stream:
                if event.type == name:
                    return event
        finally:
            await stream.aclose()
    raise AssertionError(f"Missing {name}")


@pytest.mark.asyncio
async def test_provider_failure_redacts_registered_secret_at_source(
    tmp_path: Path, config: Config, store: Store
):
    secret = "phase6-provider-value-9f4a7c1b"
    assert register_secret("phase6-provider", secret)
    try:
        adapter = _FailingAdapter(
            ProviderError(f"upstream echoed {secret}", code="provider_http_error", status=502),
            config.providers["mock"],
        )
        loop = make_loop(config, store, adapter)
        session = store.create_session(cwd=str(tmp_path), model="mock/model-a")
        events: list[tuple[str, dict[str, Any]]] = []

        async def emit(event_type: str, data: dict[str, Any]) -> None:
            events.append((event_type, data))

        result = await loop.run(session, "hello", emit=emit)
        token = "[REDACTED:phase6-provider]"
        assert result.error is not None
        assert token in result.error and secret not in result.error
        errors = [data for event_type, data in events if event_type == "error"]
        assert errors
        error_data = errors[-1]
        assert error_data["code"] == "provider_http_error"
        assert error_data["retryable"] is False
        assert error_data["details"] == {"status": 502}
        assert token in error_data["message"] and secret not in error_data["message"]
        ends = [data for event_type, data in events if event_type == "run.end"]
        assert ends and ends[-1] == {"reason": "error", "error": error_data["message"]}
        current = store.get_session(session.id)
        assert current is not None
        assert current.status == "error"
        remembered = current.metadata["last_run_error"]
        assert remembered["code"] == "provider_http_error"
        assert token in remembered["message"] and secret not in remembered["message"]
        trajectory = (trajectories_dir() / f"{session.id}.jsonl").read_text(encoding="utf-8")
        assert token in trajectory and secret not in trajectory
        assert secret not in json.dumps(events)
    finally:
        clear_registered_secrets("phase6-provider")


@pytest.mark.asyncio
async def test_internal_loop_error_redacts_registered_secret(
    tmp_path: Path, config: Config, store: Store
):
    secret = "phase6-internal-value-5c2d8e6f"
    assert register_secret("phase6-internal", secret)
    try:
        adapter = _FailingAdapter(
            RuntimeError(f"unexpected crash with {secret}"), config.providers["mock"]
        )
        loop = make_loop(config, store, adapter)
        session = store.create_session(cwd=str(tmp_path), model="mock/model-a")
        events: list[tuple[str, dict[str, Any]]] = []

        async def emit(event_type: str, data: dict[str, Any]) -> None:
            events.append((event_type, data))

        result = await loop.run(session, "hello", emit=emit)
        token = "[REDACTED:phase6-internal]"
        assert result.error is not None
        assert token in result.error and secret not in result.error
        errors = [data for event_type, data in events if event_type == "error"]
        assert errors
        error_data = errors[-1]
        assert error_data["code"] == "internal_error"
        assert error_data["retryable"] is False
        assert token in error_data["message"] and secret not in error_data["message"]
        ends = [data for event_type, data in events if event_type == "run.end"]
        assert ends and ends[-1] == {"reason": "error", "error": error_data["message"]}
        current = store.get_session(session.id)
        assert current is not None
        assert current.status == "error"
        remembered = current.metadata["last_run_error"]
        assert remembered["code"] == "internal_error"
        assert token in remembered["message"] and secret not in remembered["message"]
        trajectory = (trajectories_dir() / f"{session.id}.jsonl").read_text(encoding="utf-8")
        assert token in trajectory and secret not in trajectory
        assert secret not in json.dumps(events)
    finally:
        clear_registered_secrets("phase6-internal")


@pytest.mark.asyncio
async def test_runtime_outer_run_failure_redacts_and_reports(
    tmp_path: Path, store: Store, monkeypatch: pytest.MonkeyPatch
):
    secret = "phase6-runtime-value-7a1b3c5d"
    assert register_secret("phase6-runtime", secret)
    runtime = DaemonRuntime(Config(), store=store)
    try:
        session = runtime.store.create_session(cwd=str(tmp_path), model="mock/model-a")

        async def explode(*args: Any, **kwargs: Any) -> Any:
            raise RuntimeError(f"runtime loop exploded with {secret}")

        monkeypatch.setattr(runtime.loop, "run", explode)
        events: list[tuple[str, dict[str, Any]]] = []

        async def emit(event_type: str, data: dict[str, Any]) -> None:
            events.append((event_type, data))

        await runtime._run(session, "hello", [], emit, "run_phase6")
        token = "[REDACTED:phase6-runtime]"
        errors = [data for event_type, data in events if event_type == "error"]
        assert errors
        error_data = errors[-1]
        assert error_data["code"] == "internal_error"
        assert error_data["retryable"] is False
        assert token in error_data["message"] and secret not in error_data["message"]
        ends = [data for event_type, data in events if event_type == "run.end"]
        assert ends and ends[-1] == {"reason": "error", "error": error_data["message"]}
        current = store.get_session(session.id)
        assert current is not None
        assert current.status == "error"
        remembered = current.metadata["last_run_error"]
        assert remembered["code"] == "internal_error"
        assert token in remembered["message"]
        assert secret not in json.dumps(events)
        assert secret not in json.dumps(current.metadata)
    finally:
        clear_registered_secrets("phase6-runtime")
        await runtime.close()


@pytest.mark.asyncio
async def test_task_output_file_failures_degrade_without_crashing(tmp_path: Path, store: Store):
    events: list[tuple[str, str, dict[str, Any]]] = []

    async def publish(session_id: str, event_type: str, data: dict[str, Any]) -> None:
        events.append((session_id, event_type, data))

    service = TaskService(store, publish=publish, output_dir=tmp_path / "outputs")
    await service.create(
        parent_session_id="ses_parent",
        type="shell",
        title="build",
        task_id="task_phase6_file",
    )
    await service.start("task_phase6_file")
    await service.record_output("task_phase6_file", "first chunk\n", force=True)
    path = service.output_path("task_phase6_file")
    assert path.is_file()
    path.unlink()
    degraded = service.read_output(service.require("task_phase6_file"))
    assert degraded["kind"] == "file"
    assert degraded["available"] is False
    assert degraded["text"] == ""
    assert degraded["bytes"] == 0
    assert degraded["complete"] is True
    assert degraded["preview"] == "first chunk\n"
    assert degraded["output_reference"]["kind"] == "file"
    path.mkdir()
    try:
        unreadable = service.read_output(service.require("task_phase6_file"))
    finally:
        path.rmdir()
    assert unreadable["available"] is False
    assert unreadable["text"] == ""

    blocked = tmp_path / "blocked-output"
    blocked.write_text("not a directory", encoding="utf-8")
    blocked_events: list[tuple[str, str, dict[str, Any]]] = []

    async def blocked_publish(session_id: str, event_type: str, data: dict[str, Any]) -> None:
        blocked_events.append((session_id, event_type, data))

    blocked_service = TaskService(store, publish=blocked_publish, output_dir=blocked)
    await blocked_service.create(
        parent_session_id="ses_parent",
        type="shell",
        title="blocked",
        task_id="task_phase6_blocked",
    )
    await blocked_service.start("task_phase6_blocked")
    record = await blocked_service.record_output(
        "task_phase6_blocked", "kept preview\n", force=True
    )
    assert record.output_preview is not None
    assert record.output_preview.endswith("kept preview\n")
    assert record.output_reference == {}
    stored = blocked_service.require("task_phase6_blocked")
    assert stored.output_preview is not None
    assert stored.output_preview.endswith("kept preview\n")
    outputs = [data for _, event_type, data in blocked_events if event_type == "task.output"]
    assert len(outputs) == 1
    assert outputs[0]["bytes"] == 0
    assert outputs[0]["chunk"].endswith("kept preview\n")


@pytest.mark.asyncio
async def test_corrupted_task_rows_are_tolerated_and_sanitized(
    store: Store, monkeypatch: pytest.MonkeyPatch
):
    secret = "phase6-row-value-3e7f9a2b"
    token = "[REDACTED:phase6-task]"
    assert register_secret("phase6-task", secret)
    try:
        store.create_task(
            {
                "id": "task_corrupt_row",
                "type": "bad type!",
                "parent_session_id": "ses_parent",
                "child_session_id": "../escape",
                "originating_tool_call_id": "bad call!",
                "title": f"line one\nline two {secret}",
                "description": "\x00" + "d" * 10_000,
                "status": "mystery",
                "progress_message": f"working {secret}\nnow",
                "output_reference": {
                    "kind": "file",
                    "id": "task_other",
                    **{f"k{i}": "v" * 200 for i in range(8)},
                },
                "output_preview": "\x1b[31m" + "p" * 6_000 + secret,
                "error": "e" * 5_000,
                "cancel_supported": "yes",
                "metadata": {
                    "api_key": "hidden",
                    "note": secret,
                    "nested": {"token": "hidden2", "ok": 1},
                    "oversized": "m" * 2_500,
                },
            }
        )
        service = TaskService(store)
        task = service.require("task_corrupt_row")
        assert task.type == "agent"
        assert task.parent_session_id == "ses_parent"
        assert task.child_session_id is None
        assert task.originating_tool_call_id is None
        assert task.title == f"line one line two {token}"
        assert task.description == "d" * 4_000
        assert task.status == "failed"
        assert task.progress_message == f"working {token} now"
        assert task.output_reference == {}
        preview = task.output_preview
        assert preview is not None
        assert len(preview) == 4_000
        assert preview.endswith(token)
        assert "\x1b" not in preview
        assert task.error == "e" * 1_000
        assert task.cancel_supported is True
        assert task.metadata == {
            "note": token,
            "nested": {"ok": 1},
            "oversized": "m" * 200,
        }
        assert task.created_at and task.updated_at
        assert "task_corrupt_row" in [record.id for record in service.list("ses_parent")]

        original_get_task = store.get_task

        def partial_get_task(task_id: str) -> Any:
            if task_id == "task_partial_row":
                return {"id": "task_partial_row", "status": "running"}
            if task_id == "task_garbage_row":
                return ["not", "a", "row"]
            return original_get_task(task_id)

        monkeypatch.setattr(store, "get_task", partial_get_task)
        partial = service.require("task_partial_row")
        assert partial.type == "agent"
        assert partial.parent_session_id == ""
        assert partial.title == "agent task"
        assert partial.status == "running"
        assert partial.metadata == {}
        assert partial.output_reference == {}
        assert partial.created_at and partial.updated_at
        garbage = service.get("task_garbage_row")
        assert garbage is not None
        assert garbage.type == "agent"
        assert garbage.status == "failed"

        original_list_tasks = store.list_tasks

        def partial_list_tasks(parent_session_id: str, limit: int = 100) -> list[Any]:
            if parent_session_id == "ses_partial_parent":
                return [{"id": "task_partial_row", "status": "queued"}, "garbage"]
            return original_list_tasks(parent_session_id, limit)

        monkeypatch.setattr(store, "list_tasks", partial_list_tasks)
        listed = service.list("ses_partial_parent")
        assert [record.id for record in listed] == ["task_partial_row", ""]
        assert listed[0].status == "pending"
        assert listed[1].type == "agent"
    finally:
        clear_registered_secrets("phase6-task")


@pytest.mark.asyncio
async def test_runtime_task_observation_ignores_malformed_payloads(tmp_path: Path, store: Store):
    runtime = DaemonRuntime(Config(), store=store)
    try:
        session = runtime.create_session(cwd=str(tmp_path), model="mock/model-a")
        malformed: list[Any] = [None, "text", 7, ["x"], {"session_id": ["bad"]}]
        event_types = [
            "subagent.start",
            "subagent.end",
            "subagent.event",
            "permission.request",
            "permission.resolved",
            "question.request",
            "question.resolved",
            "job.started",
            "job.completed",
        ]
        for event_type in event_types:
            for payload in malformed:
                await runtime._observe_task_event(session.id, event_type, payload)
        assert runtime.tasks.list(session.id) == []
        await runtime._observe_task_event(
            session.id,
            "subagent.start",
            {
                "session_id": "ses_weird_child",
                "subagent": {"unexpected": True},
                "description": "",
                "task_id": ["bad"],
                "task_call_id": 12345,
                "background": "yes",
            },
        )
        task_id = agent_task_id("ses_weird_child")
        task = runtime.tasks.require(task_id)
        assert task.type == "agent"
        assert task.title == "agent task"
        assert task.metadata == {"subagent": "subagent", "background": True}
        assert task.originating_tool_call_id is None
        assert task.child_session_id == "ses_weird_child"
        assert task.status == "running"
        assert task.cancel_supported is True
        await runtime._observe_task_event(
            session.id,
            "subagent.event",
            {"session_id": "ses_weird_child", "event": "tool.start", "data": "bad"},
        )
        assert runtime.tasks.require(task_id).progress_message is None
        await runtime._observe_task_event(
            session.id,
            "permission.request",
            {
                "session_id": "ses_weird_child",
                "tool": ["bad"],
                "preview": {"x": 1},
                "request_id": {"bad": 1},
                "kind": 4,
            },
        )
        assert runtime.tasks.require(task_id).progress_message == "Waiting for permission: tool"
        await runtime._observe_task_event(
            session.id,
            "subagent.end",
            {"session_id": "ses_weird_child", "status": "cancelled"},
        )
        assert runtime.tasks.require(task_id).status == "cancelled"
        assert len(runtime.tasks.list(session.id)) == 1
    finally:
        await runtime.close()


@pytest.mark.asyncio
async def test_subagent_child_provider_failure_is_contained_and_redacted(
    tmp_path: Path, config: Config, store: Store, sample_repo: Path
):
    secret = "phase6-child-value-8b4c6d2e"
    assert register_secret("phase6-child-provider", secret)
    adapter = _FailingAdapter(
        ProviderError(f"child stream timed out with {secret}", code="provider_stream_error"),
        config.providers["mock"],
        partial=True,
    )
    loop = make_loop(config, store, adapter)
    parent = store.create_session(cwd=str(sample_repo), model="mock/model-a", title="parent")
    events: list[tuple[str, dict[str, Any]]] = []

    async def emit(event_type: str, data: dict[str, Any]) -> None:
        events.append((event_type, data))

    try:
        manager = SubagentManager(
            config=config,
            store=store,
            router=loop.router,
            tools=loop.tools.tools(),
            parent_session=parent,
            emit=emit,
            root=tmp_path / "empty-root",
        )
        result = await manager.run(
            "explore",
            "inspect",
            description="inspect",
            task_call_id="call_phase6",
            task_id="plan-1",
        )
        token = "[REDACTED:phase6-child-provider]"
        error = result.error
        assert error is not None
        assert token in error and secret not in error
        ends = [data for event_type, data in events if event_type == "subagent.end"]
        assert len(ends) == 1
        assert ends[0]["status"] == "error"
        assert token in ends[0]["error"] and secret not in ends[0]["error"]
        assert ends[0]["task_call_id"] == "call_phase6"
        assert ends[0]["task_id"] == "plan-1"
        assert secret not in json.dumps(events)
        child = store.get_session(result.session_id)
        assert child is not None and child.status == "error"
        refreshed = store.get_session(parent.id)
        assert refreshed is not None and refreshed.status != "error"
    finally:
        clear_registered_secrets("phase6-child-provider")
        await loop.close_jobs()


@pytest.mark.asyncio
async def test_subagent_child_unexpected_exception_is_redacted(
    tmp_path: Path,
    config: Config,
    store: Store,
    monkeypatch: pytest.MonkeyPatch,
):
    secret = "phase6-crash-value-2f6a8c4e"
    assert register_secret("phase6-child-crash", secret)
    loop = make_loop(config, store, ScriptedAdapter([], config.providers["mock"]))
    parent = store.create_session(cwd=str(tmp_path), model="mock/model-a", title="parent")
    events: list[tuple[str, dict[str, Any]]] = []

    async def emit(event_type: str, data: dict[str, Any]) -> None:
        events.append((event_type, data))

    async def explode(self: Any, *args: Any, **kwargs: Any) -> Any:
        raise RuntimeError(f"unexpected child crash {secret}")

    try:
        manager = SubagentManager(
            config=config,
            store=store,
            router=loop.router,
            tools=loop.tools.tools(),
            parent_session=parent,
            emit=emit,
            root=tmp_path / "empty-root",
        )
        monkeypatch.setattr(AgentLoop, "run", explode)
        result = await manager.run("explore", "inspect")
        token = "[REDACTED:phase6-child-crash]"
        error = result.error
        assert error is not None
        assert token in error and secret not in error
        ends = [data for event_type, data in events if event_type == "subagent.end"]
        assert len(ends) == 1
        assert ends[0]["status"] == "error"
        assert token in ends[0]["error"] and secret not in ends[0]["error"]
        assert secret not in json.dumps(events)
        child = store.get_session(result.session_id)
        assert child is not None and child.status == "error"
    finally:
        clear_registered_secrets("phase6-child-crash")


@pytest.mark.asyncio
async def test_coordinator_redacts_child_and_worktree_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    secret = "phase6-plan-value-4d8e2f6a"
    token = "[REDACTED:phase6-plan]"
    assert register_secret("phase6-plan", secret)

    class ExplodingManager:
        async def run(self, name: str, prompt: str, **kwargs: Any) -> Any:
            if kwargs.get("task_id") == "a":
                raise RuntimeError(f"manager crashed {secret}")
            return SimpleNamespace(
                text="",
                session_id="ses-b",
                usage=None,
                error=f"child failed {secret}",
            )

    def spec(task_id: str, *, isolation: str = "shared") -> TaskSpec:
        return TaskSpec(
            id=task_id,
            title=f"Task {task_id}",
            description="desc",
            objective="objective",
            prompt=f"do work for {task_id}",
            completion_criteria=("Done",),
            in_scope=(f"src/{task_id}.py",),
            out_of_scope=(),
            context="ctx",
            agent_type="explore",
            dependencies=(),
            report_format="text",
            isolation=isolation,
        )

    try:
        coordinator = TaskCoordinator(
            manager=ExplodingManager(),
            plan=TaskPlan(tasks=(spec("a"), spec("b"))),
            task_call_id="call_plan",
            workspace=tmp_path,
        )
        batch = await coordinator.run()
        assert batch.status == "failed"
        by_id = {task.task_id: task for task in batch.tasks}
        assert by_id["a"].status == "failed"
        assert by_id["a"].error is not None and token in by_id["a"].error
        assert by_id["b"].status == "failed"
        assert by_id["b"].error is not None and token in by_id["b"].error
        assert secret not in json.dumps(batch.to_data())

        class FailingWorktree:
            branch = "siwah/fail"

            @classmethod
            def create(cls, *args: Any, **kwargs: Any) -> Any:
                raise SessionWorktreeError(f"cannot create {secret}")

        called: list[str] = []

        class RecordingManager:
            async def run(self, name: str, prompt: str, **kwargs: Any) -> Any:
                called.append(name)
                return SimpleNamespace(text="ok", session_id="ses-x", usage=None, error=None)

        monkeypatch.setattr("siwah.core.orchestration.coordinator.SessionWorktree", FailingWorktree)
        worktree_batch = await TaskCoordinator(
            manager=RecordingManager(),
            plan=TaskPlan(tasks=(spec("w", isolation="worktree"),)),
            workspace=tmp_path,
        ).run()
        assert worktree_batch.status == "failed"
        assert called == []
        error = worktree_batch.tasks[0].error
        assert error is not None
        assert error.startswith("worktree failed:")
        assert token in error and secret not in error
        assert secret not in json.dumps(worktree_batch.to_data())
    finally:
        clear_registered_secrets("phase6-plan")


@pytest.mark.asyncio
async def test_event_bus_redacts_sensitive_event_payloads():
    secret = "phase6-event-value-6a2c4e8f"
    token = "[REDACTED:phase6-event]"
    assert register_secret("phase6-event", secret)
    bus = EventBus("ses_phase6")
    try:
        payloads = [
            ("error", {"message": secret, "details": {"body": secret}}),
            ("run.end", {"reason": "error", "error": secret}),
            ("verifier", {"status": "failed", "checks": [{"summary": secret}]}),
            ("subagent.end", {"status": "error", "error": secret}),
            ("task.failed", {"error": secret}),
            ("tool.end", {"output": {"nested": [secret]}}),
        ]
        for event_type, data in payloads:
            envelope = await bus.publish(event_type, data)
            encoded = json.dumps(envelope.data)
            assert token in encoded and secret not in encoded
        history = json.dumps([envelope.data for envelope in bus.history()])
        assert token in history and secret not in history
    finally:
        clear_registered_secrets("phase6-event")


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
@pytest.mark.asyncio
async def test_best_of_n_cleanup_failure_does_not_mask_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    repo = _git_repo(tmp_path)
    calls: list[Worktree] = []
    original_remove = Worktree.remove

    def flaky_remove(self: Worktree) -> None:
        calls.append(self)
        if len(calls) == 1:
            raise RuntimeError("cleanup failed once")
        original_remove(self)

    monkeypatch.setattr(Worktree, "remove", flaky_remove)

    async def runner(path: Path, index: int) -> bool:
        (path / "file.txt").write_text(f"attempt {index}\n", encoding="utf-8")
        return index == 1

    try:
        result = await BestOfN(repo, runner=runner, attempts=3).run()
        assert result.status == "promoted"
        assert result.winner == 1
        assert len(calls) == 3
        assert (repo / "file.txt").read_text(encoding="utf-8") == "attempt 1\n"
        assert all(not attempt.path.exists() for attempt in calls[1:])
        worktrees = subprocess.run(
            ["git", "worktree", "list", "--porcelain"],
            cwd=repo,
            capture_output=True,
            text=True,
        ).stdout
        assert worktrees.count("worktree ") == 2
    finally:
        if calls:
            with contextlib.suppress(Exception):
                original_remove(calls[0])


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
@pytest.mark.asyncio
async def test_best_of_n_runner_exception_redacted(tmp_path: Path):
    secret = "phase6-bestofn-value-1b3d5f7a"
    token = "[REDACTED:phase6-bestofn]"
    assert register_secret("phase6-bestofn", secret)
    repo = _git_repo(tmp_path)

    async def runner(path: Path, index: int) -> bool:
        if index == 0:
            raise RuntimeError(f"runner exploded {secret}")
        (path / "file.txt").write_text(f"attempt {index}\n", encoding="utf-8")
        return index == 1

    try:
        result = await BestOfN(repo, runner=runner, attempts=3).run()
        assert result.status == "promoted"
        assert result.winner == 1
        failed = result.attempts[0]
        assert failed.passed is False
        assert failed.error is not None and token in failed.error
        assert secret not in result.model_dump_json()
        assert (repo / "file.txt").read_text(encoding="utf-8") == "attempt 1\n"
    finally:
        clear_registered_secrets("phase6-bestofn")


@pytest.mark.asyncio
async def test_permission_timeout_denies_and_cleans_up_waiter(
    store: Store, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr("siwah.server.runtime.PERMISSION_TIMEOUT_S", 0.01)
    runtime = DaemonRuntime(Config(), store=store)
    try:
        request = PermissionRequest(tool="bash", kind="bash", preview="$ test")
        approval = await runtime._resolve_permission(
            request, "perm_phase6_timeout", session_id="ses_parent"
        )
        assert approval.decision == "deny"
        assert approval.reason == "permission request timed out"
        assert "perm_phase6_timeout" not in runtime._waiters
        assert "perm_phase6_timeout" not in runtime._waiter_sessions
        assert (
            runtime.resolve_permission("perm_phase6_timeout", "once", session_id="ses_parent")
            is False
        )
    finally:
        await runtime.close()


@pytest.mark.asyncio
async def test_runtime_child_permission_requires_explicit_approval(
    config: Config, store: Store, sample_repo: Path
):
    permissions = PermissionsConfig(
        mode="ask", rules=[PermissionRule(tool="task", decision="allow")]
    )
    config = config.model_copy(update={"permissions": permissions})
    adapter = ScriptedAdapter(
        [
            outcome(
                tool_calls=[
                    tool_call(
                        "task",
                        {
                            "subagent_type": "general",
                            "prompt": "Edit README.md to say updated.",
                            "description": "Edit README",
                        },
                        call_id="call_task",
                    )
                ]
            ),
            outcome(
                tool_calls=[
                    tool_call("read_file", {"path": "README.md"}, call_id="call_child_read")
                ]
            ),
            outcome(
                tool_calls=[
                    tool_call(
                        "edit_file",
                        {
                            "path": "README.md",
                            "old_string": "# sample",
                            "new_string": "# updated",
                        },
                        call_id="call_child_edit",
                    )
                ]
            ),
            outcome(text="child edited"),
            outcome(text="parent done"),
        ],
        config.providers["mock"],
    )
    auth = AuthStore()
    registry = ProviderRegistry(config, auth)
    registry._adapters["mock"] = adapter
    runtime = DaemonRuntime(config, store=store, auth=auth, registry=registry)
    try:
        session = runtime.create_session(cwd=str(sample_repo), model="mock/model-a")
        runtime.start_run(session, "Delegate an edit to a worker.")
        asked = await _wait_event(runtime, session.id, "permission.request")
        assert asked.data["tool"] == "edit_file"
        child_id = asked.data["session_id"]
        assert isinstance(child_id, str) and child_id != session.id
        assert asked.data["subagent"] == "general"
        assert isinstance(asked.data["task_call_id"], str) and asked.data["task_call_id"]
        assert (sample_repo / "README.md").read_text(encoding="utf-8") == "# sample\n"
        required = await _wait_event(runtime, session.id, "task.permission_required")
        assert required.data["tool"] == "edit_file"
        task_id = agent_task_id(child_id)
        task = runtime.tasks.require(task_id)
        assert task.progress_message == "Waiting for permission: edit_file"
        assert task.originating_tool_call_id == asked.data["task_call_id"]
        request_id = asked.data["request_id"]
        assert isinstance(request_id, str)
        async with asyncio.timeout(5):
            while request_id not in runtime._waiters:
                await asyncio.sleep(0.005)
        assert runtime.resolve_permission(request_id, "once", session_id="ses_wrong") is False
        assert runtime.resolve_permission(request_id, "once", session_id=session.id) is True
        resolved = await _wait_event(runtime, session.id, "permission.resolved")
        assert resolved.data["decision"] == "once"
        assert resolved.data["subagent"] == "general"
        assert resolved.data["session_id"] == child_id
        assert resolved.data["task_call_id"] == asked.data["task_call_id"]
        await _wait_event(runtime, session.id, "run.end")
        assert (sample_repo / "README.md").read_text(encoding="utf-8") == "# updated\n"
        completed = runtime.tasks.require(task_id)
        assert completed.status == "completed"
        assert completed.output_preview == "child edited"
    finally:
        await runtime.close()


@pytest.mark.asyncio
async def test_task_tool_rejects_unknown_subagent_type(tmp_path: Path):
    class EmptyManager:
        specs: dict[str, Any] = {}
        tools: list[Any] = []

        async def run(self, name: str, prompt: str, **kwargs: Any) -> Any:
            raise AssertionError("unknown subagent must not launch")

    context = ToolContext(
        workspace=tmp_path,
        policy=PermissionPolicy(tmp_path, PermissionsConfig()),
        session_id="ses_parent",
        agent_config=AgentConfig(),
        subagent_manager=EmptyManager(),
    )
    result = await TaskTool().run(context, subagent_type="ghost", prompt="x")
    assert not result.ok
    assert result.error is not None and "Unknown subagent: ghost" in result.error

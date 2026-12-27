from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx
import pytest

from siwah.config import Config
from siwah.core.storage import Store
from siwah.core.tasks import (
    TaskCancelUnconfirmedError,
    TaskNotCancellableError,
    TaskNotFound,
    agent_task_id,
    shell_task_id,
)
from siwah.core.types import Message
from siwah.server.app import create_app
from siwah.server.runtime import DaemonRuntime


@pytest.mark.asyncio
async def test_task_routes_inspect_output_and_errors(tmp_path, monkeypatch):
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path / "home"))
    runtime = DaemonRuntime(Config(), store=Store(tmp_path / "state.db"))
    session = runtime.store.create_session(cwd=str(tmp_path), model="mock/model", title="main")
    other = runtime.store.create_session(cwd=str(tmp_path), model="mock/model", title="other")
    child = runtime.store.create_session(cwd=str(tmp_path), model="mock/model", title="child")
    runtime.store.append_message(child.id, Message(role="assistant", content="child report"))

    agent = await runtime.tasks.create(
        parent_session_id=session.id,
        type="agent",
        title="Scan repo",
        description="Look for issues",
        child_session_id=child.id,
        originating_tool_call_id="call_1",
        cancel_supported=True,
        output_reference={"kind": "session", "id": child.id},
        task_id="task_agent_scan",
    )
    await runtime.tasks.start(agent.id, progress_message="Reading files")
    shell = await runtime.tasks.create(
        parent_session_id=session.id,
        type="shell",
        title="pytest -q",
        description="pytest -q",
        cancel_supported=False,
        task_id="task_shell_job1",
    )
    await runtime.tasks.start(shell.id)
    await runtime.tasks.record_output(shell.id, "line one\nline two\n", force=True)
    done = await runtime.tasks.create(
        parent_session_id=session.id,
        type="agent",
        title="Finished",
        task_id="task_agent_done",
    )
    await runtime.tasks.start(done.id)
    await runtime.tasks.complete(done.id, text="finished work")

    app = create_app(runtime.config, runtime=runtime, token="test-token")
    transport = httpx.ASGITransport(app=app)
    headers = {"Authorization": "Bearer test-token"}
    base = f"/v1/sessions/{session.id}/tasks"
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        listed = await client.get(base, headers=headers)
        active = await client.get(base, params={"include_terminal": "false"}, headers=headers)
        limited = await client.get(base, params={"limit": 1}, headers=headers)
        invalid_limit = await client.get(base, params={"limit": 0}, headers=headers)
        missing_session = await client.get("/v1/sessions/missing/tasks", headers=headers)
        detail = await client.get(f"{base}/{agent.id}", headers=headers)
        other_session = await client.get(
            f"/v1/sessions/{other.id}/tasks/{agent.id}", headers=headers
        )
        missing_task = await client.get(f"{base}/task_missing", headers=headers)
        shell_output = await client.get(f"{base}/{shell.id}/output", headers=headers)
        paged_output = await client.get(
            f"{base}/{shell.id}/output", params={"offset": 5, "limit": 3}, headers=headers
        )
        bad_offset = await client.get(
            f"{base}/{shell.id}/output", params={"offset": -1}, headers=headers
        )
        session_output = await client.get(f"{base}/{agent.id}/output", headers=headers)
        empty_output = await client.get(f"{base}/{done.id}/output", headers=headers)
        missing_output = await client.get(f"{base}/task_missing/output", headers=headers)
        missing_output_session = await client.get(
            "/v1/sessions/missing/tasks/task_x/output", headers=headers
        )
        cancel_missing_session = await client.post(
            "/v1/sessions/missing/tasks/task_x/cancel", headers=headers
        )
        cancel_missing = await client.post(f"{base}/task_missing/cancel", headers=headers)
        cancel_uncancellable = await client.post(f"{base}/{shell.id}/cancel", headers=headers)
        cancel_unconfirmed = await client.post(f"{base}/{agent.id}/cancel", headers=headers)
        after_unconfirmed = await client.get(f"{base}/{agent.id}", headers=headers)
        cancel_terminal = await client.post(f"{base}/{done.id}/cancel", headers=headers)

    assert listed.status_code == 200
    tasks = listed.json()["tasks"]
    assert [task["id"] for task in tasks] == [done.id, shell.id, agent.id]
    assert tasks[2]["description"] == "Look for issues"
    assert tasks[2]["progress_message"] == "Reading files"
    assert tasks[0]["output_preview"] == "finished work"
    assert active.status_code == 200
    assert [task["id"] for task in active.json()["tasks"]] == [shell.id, agent.id]
    assert [task["id"] for task in limited.json()["tasks"]] == [done.id]
    assert invalid_limit.status_code == 422
    assert missing_session.status_code == 404
    assert missing_session.json()["error"]["code"] == "session_not_found"
    assert detail.status_code == 200
    assert detail.json()["title"] == "Scan repo"
    assert detail.json()["child_session_id"] == child.id
    assert detail.json()["originating_tool_call_id"] == "call_1"
    assert other_session.status_code == 404
    assert other_session.json()["error"]["code"] == "task_not_found"
    assert missing_task.status_code == 404
    assert missing_task.json()["error"]["code"] == "task_not_found"

    assert shell_output.status_code == 200
    output = shell_output.json()
    assert output["kind"] == "file"
    assert output["available"] is True
    assert output["text"] == "line one\nline two\n"
    assert output["bytes"] == 18
    assert output["complete"] is True
    assert output["truncated"] is False
    assert paged_output.json()["text"] == "one"
    assert paged_output.json()["complete"] is False
    assert bad_offset.status_code == 422
    assert session_output.json()["kind"] == "session"
    assert session_output.json()["text"] == "child report"
    assert session_output.json()["child_session_id"] == child.id
    assert empty_output.json()["available"] is False
    assert empty_output.json()["preview"] == "finished work"
    assert missing_output.status_code == 404
    assert missing_output.json()["error"]["code"] == "task_not_found"
    assert missing_output_session.status_code == 404
    assert missing_output_session.json()["error"]["code"] == "session_not_found"

    assert cancel_missing_session.status_code == 404
    assert cancel_missing_session.json()["error"]["code"] == "session_not_found"
    assert cancel_missing.status_code == 404
    assert cancel_missing.json()["error"]["code"] == "task_not_found"
    assert cancel_uncancellable.status_code == 409
    assert cancel_uncancellable.json()["error"]["code"] == "task_not_cancellable"
    assert cancel_unconfirmed.status_code == 409
    assert cancel_unconfirmed.json()["error"]["code"] == "task_cancel_unconfirmed"
    assert cancel_unconfirmed.json()["error"]["retryable"] is True
    assert after_unconfirmed.json()["status"] == "running"
    assert cancel_terminal.status_code == 200
    assert cancel_terminal.json()["status"] == "completed"


@pytest.mark.asyncio
async def test_runtime_observes_subagent_lifecycle_events(tmp_path, monkeypatch):
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path / "home"))
    runtime = DaemonRuntime(Config(), store=Store(tmp_path / "state.db"))
    session = runtime.store.create_session(cwd=str(tmp_path), model="mock/model", title="main")
    child = runtime.store.create_session(cwd=str(tmp_path), model="mock/model", title="child")
    task_id = agent_task_id(child.id)

    await runtime._observe_task_event(
        session.id,
        "subagent.start",
        {
            "session_id": child.id,
            "subagent": "explore",
            "description": "Map the repo",
            "background": True,
            "task_call_id": "call_sub_1",
            "task_id": "plan-1",
        },
    )
    task = runtime.tasks.require(task_id)
    assert task.type == "agent"
    assert task.parent_session_id == session.id
    assert task.child_session_id == child.id
    assert task.status == "running"
    assert task.title == "Map the repo"
    assert task.description == "Map the repo"
    assert task.originating_tool_call_id == "call_sub_1"
    assert task.cancel_supported is True
    assert task.metadata == {
        "subagent": "explore",
        "background": True,
        "plan_task_id": "plan-1",
    }
    assert task.output_reference == {"kind": "session", "id": child.id}

    await runtime._observe_task_event(
        session.id,
        "subagent.event",
        {"session_id": child.id, "event": "tool.start", "data": {"name": "read_file"}},
    )
    assert runtime.tasks.require(task_id).progress_message == "Running read_file"
    await runtime._observe_task_event(
        session.id,
        "subagent.event",
        {"session_id": child.id, "event": "job.started", "data": {"id": "job_inner"}},
    )
    assert runtime.tasks.require(task_id).progress_message == "Running shell command"
    await runtime._observe_task_event(
        session.id,
        "permission.request",
        {
            "session_id": child.id,
            "tool": "bash",
            "preview": "rm -rf /tmp/x",
            "request_id": "perm_9",
            "kind": "bash",
        },
    )
    assert runtime.tasks.require(task_id).progress_message == "Waiting for permission: bash"
    await runtime._observe_task_event(
        session.id, "permission.resolved", {"session_id": child.id, "decision": "deny"}
    )
    assert runtime.tasks.require(task_id).progress_message == "Permission denied"
    await runtime._observe_task_event(
        session.id, "question.request", {"session_id": child.id, "header": "Pick a branch"}
    )
    assert runtime.tasks.require(task_id).progress_message == "Waiting for input: Pick a branch"
    await runtime._observe_task_event(
        session.id, "question.resolved", {"session_id": child.id, "reason": "answered"}
    )
    assert runtime.tasks.require(task_id).progress_message == "Input answered"
    await runtime._observe_task_event(
        session.id,
        "subagent.end",
        {"session_id": child.id, "status": "completed", "text": "Report ready"},
    )
    done = runtime.tasks.require(task_id)
    assert done.status == "completed"
    assert done.output_preview == "Report ready"

    await runtime._observe_task_event(
        session.id,
        "subagent.start",
        {"session_id": child.id, "subagent": "explore", "background": True},
    )
    await runtime._observe_task_event(
        session.id,
        "subagent.event",
        {"session_id": child.id, "event": "tool.start", "data": {"name": "late"}},
    )
    await runtime._observe_task_event(
        session.id, "permission.request", {"session_id": child.id, "tool": "bash"}
    )
    await runtime._observe_task_event(
        session.id, "subagent.end", {"session_id": child.id, "status": "error", "error": "late"}
    )
    await runtime._observe_task_event(
        session.id, "subagent.end", {"session_id": "ses_unknown", "status": "error", "error": "x"}
    )
    duplicate = runtime.tasks.require(task_id)
    assert duplicate.status == "completed"
    assert duplicate.progress_message == "Input answered"

    names = [event.type for event in runtime.bus(session.id).history()]
    assert names.count("task.created") == 1
    assert names.count("task.started") == 1
    assert names.count("task.completed") == 1
    assert "task.progress" in names
    assert "task.permission_required" in names


@pytest.mark.asyncio
async def test_runtime_marks_queued_subagent_pending_until_start(tmp_path, monkeypatch):
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path / "home"))
    runtime = DaemonRuntime(Config(), store=Store(tmp_path / "state.db"))
    session = runtime.store.create_session(cwd=str(tmp_path), model="mock/model", title="main")
    child = runtime.store.create_session(cwd=str(tmp_path), model="mock/model", title="child")
    task_id = agent_task_id(child.id)
    queued = {
        "session_id": child.id,
        "subagent": "review",
        "description": "Audit core",
        "background": False,
        "task_call_id": "call_batch",
    }

    await runtime._observe_task_event(session.id, "subagent.queued", queued)
    pending = runtime.tasks.require(task_id)
    assert pending.type == "agent"
    assert pending.status == "pending"
    assert pending.started_at is None
    assert pending.title == "Audit core"
    assert pending.description == "Audit core"
    assert pending.parent_session_id == session.id
    assert pending.child_session_id == child.id
    assert pending.originating_tool_call_id == "call_batch"
    assert pending.cancel_supported is False
    assert pending.metadata == {"subagent": "review", "background": False}
    assert pending.output_reference == {"kind": "session", "id": child.id}

    await runtime._observe_task_event(session.id, "subagent.queued", queued)
    await runtime._observe_task_event(session.id, "subagent.start", queued)
    running = runtime.tasks.require(task_id)
    assert running.id == pending.id
    assert running.status == "running"
    assert running.started_at is not None
    names = [event.type for event in runtime.bus(session.id).history()]
    assert names.count("task.created") == 1
    assert names.count("task.started") == 1

    other = runtime.store.create_session(cwd=str(tmp_path), model="mock/model", title="queued")
    other_id = agent_task_id(other.id)
    await runtime._observe_task_event(
        session.id,
        "subagent.queued",
        {
            "session_id": other.id,
            "subagent": "review",
            "description": "Late",
            "background": False,
        },
    )
    assert runtime.tasks.require(other_id).status == "pending"
    await runtime._observe_task_event(
        session.id, "subagent.end", {"session_id": other.id, "status": "cancelled"}
    )
    cancelled = runtime.tasks.require(other_id)
    assert cancelled.status == "cancelled"
    assert cancelled.error == "Subagent cancelled"

    await runtime._observe_task_event(
        session.id,
        "subagent.queued",
        {
            "session_id": "ses_cancelled_before_observe",
            "subagent": "review",
            "description": "Never started",
            "background": False,
        },
    )
    await runtime._observe_task_event(
        session.id,
        "subagent.end",
        {"session_id": "ses_cancelled_before_observe", "status": "cancelled"},
    )
    assert (
        runtime.tasks.require(agent_task_id("ses_cancelled_before_observe")).status == "cancelled"
    )


@pytest.mark.asyncio
async def test_runtime_observes_shell_jobs_and_terminal_children(tmp_path, monkeypatch):
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path / "home"))
    runtime = DaemonRuntime(Config(), store=Store(tmp_path / "state.db"))
    session = runtime.store.create_session(cwd=str(tmp_path), model="mock/model", title="main")
    emit = runtime._observe_task_event

    await emit(
        session.id,
        "subagent.start",
        {"session_id": "ses_child_fail", "subagent": "worker"},
    )
    fail_id = agent_task_id("ses_child_fail")
    assert runtime.tasks.require(fail_id).cancel_supported is False
    await emit(
        session.id,
        "subagent.end",
        {"session_id": "ses_child_fail", "status": "error", "error": "tool crashed"},
    )
    failed = runtime.tasks.require(fail_id)
    assert failed.status == "failed"
    assert failed.error == "tool crashed"

    await emit(
        session.id,
        "subagent.start",
        {"session_id": "ses_child_cancel", "subagent": "worker", "background": True},
    )
    await emit(
        session.id, "subagent.end", {"session_id": "ses_child_cancel", "status": "cancelled"}
    )
    assert runtime.tasks.require(agent_task_id("ses_child_cancel")).status == "cancelled"

    await emit(
        session.id,
        "job.started",
        {"id": "job_1", "command": "python -V", "tool_call_id": "call_shell_1"},
    )
    shell_id = shell_task_id("job_1")
    shell = runtime.tasks.require(shell_id)
    assert shell.type == "shell"
    assert shell.status == "running"
    assert shell.title == "python -V"
    assert shell.description == "python -V"
    assert shell.originating_tool_call_id == "call_shell_1"
    assert shell.cancel_supported is True
    assert shell.metadata == {"job_id": "job_1"}
    assert shell.output_reference == {"kind": "file", "id": shell_id}

    await runtime._record_job_output(session.id, SimpleNamespace(id="job_1"), "hello\nworld\n")
    with_output = runtime.tasks.require(shell_id)
    assert with_output.output_reference["kind"] == "file"
    assert with_output.output_reference["bytes"] == 12
    assert with_output.output_preview == "hello\nworld\n"
    assert runtime.tasks.read_output(with_output)["text"] == "hello\nworld\n"
    await runtime._record_job_output(
        session.id,
        SimpleNamespace(id="job_1"),
        "password=synthetic-password-12345\n",
    )
    recorded = runtime.tasks.read_output(runtime.tasks.require(shell_id))["text"]
    assert "synthetic-password-12345" not in recorded
    assert recorded.startswith("hello\nworld\n")
    bus_dump = " ".join(str(event.data) for event in runtime.bus(session.id).history())
    assert "synthetic-password-12345" not in bus_dump

    await emit(
        session.id,
        "job.completed",
        {"id": "job_1", "status": "completed", "output_tail": "hello\nworld\n", "returncode": 0},
    )
    shell_done = runtime.tasks.require(shell_id)
    assert shell_done.status == "completed"
    await emit(session.id, "job.started", {"id": "job_1", "command": "python -V"})
    await emit(session.id, "job.completed", {"id": "job_1", "status": "completed"})
    await runtime._record_job_output(session.id, SimpleNamespace(id="job_1"), "late output\n")
    assert runtime.tasks.require(shell_id).status == "completed"
    assert "late output" not in runtime.tasks.read_output(shell_done)["text"]
    assert "synthetic-password-12345" not in runtime.tasks.read_output(shell_done)["text"]

    await emit(session.id, "job.started", {"id": "job_2", "command": "false"})
    await emit(session.id, "job.completed", {"id": "job_2", "status": "failed", "returncode": 1})
    shell_failed = runtime.tasks.require(shell_task_id("job_2"))
    assert shell_failed.status == "failed"
    assert "exit code 1" in (shell_failed.error or "")

    await emit(session.id, "job.started", {"id": "job_3", "command": "sleep 10"})
    await emit(session.id, "job.completed", {"id": "job_3", "status": "killed"})
    assert runtime.tasks.require(shell_task_id("job_3")).status == "cancelled"


@pytest.mark.asyncio
async def test_runtime_cancel_shell_task_waits_for_confirmed_state(tmp_path, monkeypatch):
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path / "home"))
    runtime = DaemonRuntime(Config(), store=Store(tmp_path / "state.db"))
    session = runtime.store.create_session(cwd=str(tmp_path), model="mock/model", title="main")
    await runtime._observe_task_event(
        session.id, "job.started", {"id": "job_live", "command": "sleep 30"}
    )
    task_id = shell_task_id("job_live")

    class FakeManager:
        def __init__(self, confirm: bool) -> None:
            self.confirm = confirm
            self.killed: list[str] = []

        async def kill(self, job_id: str) -> bool:
            self.killed.append(job_id)
            if self.confirm:
                await runtime._observe_task_event(
                    session.id, "job.completed", {"id": job_id, "status": "killed"}
                )
            return True

    confirmed = FakeManager(True)
    monkeypatch.setattr(runtime.loop, "job_manager", lambda _session_id: confirmed)
    cancelled = await runtime.cancel_task(session.id, task_id)
    assert confirmed.killed == ["job_live"]
    assert cancelled.status == "cancelled"
    assert runtime.tasks.require(task_id).status == "cancelled"
    assert await runtime.cancel_task(session.id, task_id) == cancelled

    await runtime._observe_task_event(
        session.id, "job.started", {"id": "job_stuck", "command": "sleep 60"}
    )
    stuck_id = shell_task_id("job_stuck")
    unconfirmed = FakeManager(False)
    monkeypatch.setattr(runtime.loop, "job_manager", lambda _session_id: unconfirmed)

    async def no_terminal(_task_id: str, timeout_s: float = 0.0):
        return None

    monkeypatch.setattr(runtime, "_wait_terminal_task", no_terminal)
    with pytest.raises(TaskCancelUnconfirmedError):
        await runtime.cancel_task(session.id, stuck_id)
    assert runtime.tasks.require(stuck_id).status == "running"
    assert unconfirmed.killed == ["job_stuck"]

    monkeypatch.setattr(runtime.loop, "job_manager", lambda _session_id: None)
    with pytest.raises(TaskCancelUnconfirmedError):
        await runtime.cancel_task(session.id, stuck_id)

    with pytest.raises(TaskNotFound):
        await runtime.cancel_task(session.id, "task_missing")
    other = await runtime.tasks.create(parent_session_id=session.id, title="Agent")
    with pytest.raises(TaskNotCancellableError):
        await runtime.cancel_task(session.id, other.id)


@pytest.mark.asyncio
async def test_runtime_cancel_agent_task_and_abort_propagates_children(tmp_path, monkeypatch):
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path / "home"))
    runtime = DaemonRuntime(Config(), store=Store(tmp_path / "state.db"))
    session = runtime.store.create_session(cwd=str(tmp_path), model="mock/model", title="main")

    async def spawn_child(child_id: str) -> asyncio.Task[None]:
        async def runner() -> None:
            await runtime._observe_task_event(
                session.id,
                "subagent.start",
                {
                    "session_id": child_id,
                    "subagent": "worker",
                    "description": f"work {child_id}",
                    "background": True,
                },
            )
            try:
                await asyncio.sleep(30)
            except asyncio.CancelledError:
                await runtime._observe_task_event(
                    session.id,
                    "subagent.end",
                    {"session_id": child_id, "status": "cancelled"},
                )
                raise

        child_task = asyncio.create_task(runner())
        runtime._track_child_task(session.id, child_id, child_task)
        for _ in range(100):
            if runtime.tasks.get(agent_task_id(child_id)) is not None:
                break
            await asyncio.sleep(0.01)
        assert runtime.tasks.get(agent_task_id(child_id)) is not None
        return child_task

    child_a = await spawn_child("ses_child_a")
    child_b = await spawn_child("ses_child_b")
    task_a_id = agent_task_id("ses_child_a")
    task_b_id = agent_task_id("ses_child_b")
    cancelled = await runtime.cancel_task(session.id, task_a_id)
    assert cancelled.status == "cancelled"
    assert child_a.done()
    assert not child_b.done()
    assert runtime.tasks.require(task_b_id).status == "running"

    killed: list[str] = []

    class FakeManager:
        def __init__(self) -> None:
            self.running = {"job_abort"}

        def list(self):
            return [SimpleNamespace(id=job_id, status="running") for job_id in sorted(self.running)]

        async def kill(self, job_id: str) -> bool:
            killed.append(job_id)
            self.running.discard(job_id)
            return True

    manager = FakeManager()
    monkeypatch.setattr(runtime.loop, "job_manager", lambda _session_id: manager)
    await runtime._observe_task_event(
        session.id, "job.started", {"id": "job_abort", "command": "sleep 60"}
    )
    assert await runtime.abort(session.id) is True
    for _ in range(100):
        if child_b.done() and "job_abort" in killed:
            break
        await asyncio.sleep(0.01)
    assert child_b.done()
    assert runtime.tasks.require(task_b_id).status == "cancelled"
    assert killed == ["job_abort"]
    assert await runtime.abort(session.id) is False


@pytest.mark.asyncio
async def test_recover_interrupted_runs_marks_active_tasks_failed(tmp_path, monkeypatch):
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path / "home"))
    runtime = DaemonRuntime(Config(), store=Store(tmp_path / "state.db"))
    session = runtime.store.create_session(cwd=str(tmp_path), model="mock/model", title="main")
    await runtime._observe_task_event(
        session.id, "job.started", {"id": "job_running", "command": "sleep 5"}
    )
    running_id = shell_task_id("job_running")
    await runtime.tasks.record_output(running_id, "partial output\n", force=True)
    pending = await runtime.tasks.create(
        parent_session_id=session.id, type="workflow", title="pending"
    )
    done = await runtime.tasks.create(
        parent_session_id=session.id, title="done", task_id="task_done"
    )
    await runtime.tasks.start(done.id)
    await runtime.tasks.complete(done.id)

    await runtime.recover_interrupted_runs()

    running = runtime.tasks.require(running_id)
    assert running.status == "failed"
    assert "Interrupted" in (running.error or "")
    assert running.metadata["recovery"]["from_status"] == "running"
    recovered_pending = runtime.tasks.require(pending.id)
    assert recovered_pending.status == "failed"
    assert recovered_pending.metadata["recovery"]["from_status"] == "pending"
    assert runtime.tasks.require(done.id).status == "completed"
    assert runtime.store.open_tasks() == []
    assert runtime.task_output(session.id, running_id)["text"] == "partial output\n"

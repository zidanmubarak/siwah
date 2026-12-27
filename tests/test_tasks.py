from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from siwah.core.storage import Store
from siwah.core.tasks import (
    LEGACY_TASK_STATUSES,
    TaskError,
    TaskNotFound,
    TaskService,
    TaskStateError,
    agent_task_id,
    normalize_task_status,
    shell_task_id,
)
from siwah.core.types import Message


@pytest.mark.asyncio
async def test_task_lifecycle_emits_events_and_persists(tmp_path: Path):
    store = Store(tmp_path / "state.db")
    events: list[tuple[str, str, dict[str, Any]]] = []

    async def publish(session_id: str, event_type: str, data: dict[str, Any]) -> None:
        events.append((session_id, event_type, data))

    service = TaskService(store, publish=publish, output_dir=tmp_path / "task-outputs")
    try:
        created = await service.create(
            parent_session_id="ses_parent",
            type="agent",
            title="  Audit   repo  ",
            description="Find bugs\x00 and summarize",
            child_session_id="ses_child",
            originating_tool_call_id="call_1",
            cancel_supported=True,
            metadata={
                "api_key": "synthetic-password-12345",
                "nested": {"token": "synthetic-password-12345", "ok": 1},
                "plan_task_id": "t1",
                "environment": "synthetic-password-12345",
            },
        )
        assert created.status == "pending"
        assert created.title == "Audit repo"
        assert created.description == "Find bugs and summarize"
        assert created.metadata == {"nested": {"ok": 1}, "plan_task_id": "t1"}
        assert "synthetic-password-12345" not in created.model_dump_json()

        running = await service.start(created.id, progress_message="Planning")
        assert running.status == "running"
        assert running.started_at is not None
        duplicate_start = await service.start(created.id, progress_message="Ignored")
        assert duplicate_start.progress_message == "Planning"
        assert duplicate_start.updated_at == running.updated_at

        progressed = await service.progress(created.id, "Reading src/app.py")
        assert progressed.progress_message == "Reading src/app.py"
        duplicate_progress = await service.progress(created.id, "Reading src/app.py")
        assert duplicate_progress.updated_at == progressed.updated_at

        permission = await service.permission_required(
            created.id,
            tool="bash",
            preview="run password=synthetic-password-12345",
            request_id="perm_1",
            kind="bash",
        )
        assert permission.progress_message == "Waiting for permission: bash"

        await service.record_output(created.id, "first line\n", force=True)
        await service.record_output(created.id, "second line\n")
        throttled = [e for e in events if e[1] == "task.output"]
        assert len(throttled) == 1
        await service.record_output(created.id, "third line\n", force=True)
        assert len([e for e in events if e[1] == "task.output"]) == 2

        completed = await service.complete(created.id, text="All done")
        assert completed.status == "completed"
        assert completed.completed_at is not None
        assert completed.output_preview == "All done"
        assert completed.error is None

        assert await service.complete(created.id, text="Again") == completed
        assert await service.fail(created.id, "late failure") == completed
        assert await service.cancel(created.id, reason="late cancel") == completed
        assert await service.progress(created.id, "late progress") == completed
        with pytest.raises(TaskStateError):
            await service.start(created.id)
        with pytest.raises(TaskStateError):
            await service.create(
                parent_session_id="ses_parent",
                task_id=created.id,
                title="duplicate",
            )

        assert [event[1] for event in events] == [
            "task.created",
            "task.started",
            "task.progress",
            "task.permission_required",
            "task.output",
            "task.output",
            "task.completed",
        ]
        assert all(event[0] == "ses_parent" for event in events)
        dumped = " ".join(str(event[2]) for event in events)
        assert "synthetic-password-12345" not in dumped
        assert events[0][2]["id"] == created.id
        assert events[0][2]["cancel_supported"] is True
        assert events[-1][2]["status"] == "completed"
        assert events[0][2]["created_at"]
        assert events[-1][2]["completed_at"]
    finally:
        store.close()


@pytest.mark.asyncio
async def test_task_failure_cancellation_and_missing_records(tmp_path: Path):
    store = Store(tmp_path / "state.db")
    service = TaskService(store)
    try:
        with pytest.raises(TaskError):
            await service.create(parent_session_id="ses_parent", type="bad type")
        with pytest.raises(TaskError):
            await service.create(parent_session_id="bad id!", type="agent")
        with pytest.raises(TaskNotFound):
            await service.start("task_missing")
        assert service.get("../escape") is None
        assert service.get("task_missing") is None

        pending = await service.create(parent_session_id="ses_parent", title="Pending")
        with pytest.raises(TaskStateError):
            await service.complete(pending.id)
        failed = await service.fail(pending.id, "boom")
        assert failed.status == "failed"
        assert failed.error == "boom"
        assert failed.completed_at is not None
        assert await service.fail(pending.id, "again") == failed
        assert await service.cancel(pending.id) == failed

        running = await service.create(parent_session_id="ses_parent", title="Running")
        await service.start(running.id)
        cancelled = await service.cancel(running.id, reason="user stopped")
        assert cancelled.status == "cancelled"
        assert cancelled.error == "user stopped"
        assert cancelled.completed_at is not None
        assert await service.cancel(running.id) == cancelled
        assert await service.complete(running.id, text="late") == cancelled
        assert await service.fail(running.id, "late") == cancelled

        isolated = await service.create(parent_session_id="ses_other", title="Other")
        assert service.get_for_session("ses_parent", isolated.id) is None
        assert service.get_for_session("ses_other", isolated.id) is not None
        with pytest.raises(TaskNotFound):
            service.require("task_missing")
    finally:
        store.close()


@pytest.mark.asyncio
async def test_task_reconcile_marks_interrupted_and_normalizes_legacy_status(tmp_path: Path):
    store = Store(tmp_path / "state.db")
    events: list[tuple[str, str, dict[str, Any]]] = []

    async def publish(session_id: str, event_type: str, data: dict[str, Any]) -> None:
        events.append((session_id, event_type, data))

    service = TaskService(store, publish=publish, output_dir=tmp_path / "task-outputs")
    try:
        running = await service.create(parent_session_id="ses_parent", title="Running")
        await service.start(running.id)
        await service.record_output(running.id, "kept output\n", force=True)
        pending = await service.create(parent_session_id="ses_parent", title="Pending")
        completed = await service.create(parent_session_id="ses_parent", title="Done")
        await service.start(completed.id)
        completed = await service.complete(completed.id, text="finished")

        raw_terminal = "2026-01-01T00:00:00+00:00"
        store.create_task(
            {
                "id": "task_legacy_running",
                "parent_session_id": "ses_parent",
                "status": "in_progress",
                "created_at": raw_terminal,
                "updated_at": raw_terminal,
            }
        )
        store.create_task(
            {
                "id": "task_legacy_unknown",
                "parent_session_id": "ses_parent",
                "status": "mystery",
                "created_at": raw_terminal,
                "updated_at": raw_terminal,
            }
        )

        recovered = service.reconcile_interrupted()
        recovered_ids = {task.id for task in recovered}
        assert recovered_ids == {running.id, pending.id, "task_legacy_running"}

        for task_id in (running.id, pending.id, "task_legacy_running"):
            record = service.require(task_id)
            assert record.status == "failed"
            assert record.completed_at is not None
            assert "Interrupted" in (record.error or "")
            assert record.metadata["recovery"]["action"] == "interrupted"
        assert service.require(pending.id).metadata["recovery"]["from_status"] == "pending"
        assert service.require(running.id).metadata["recovery"]["from_status"] == "running"
        assert service.require(completed.id).status == "completed"
        assert service.require("task_legacy_unknown").status == "failed"
        assert service.output_path(running.id).exists()
        assert service.read_output(service.require(running.id))["text"] == "kept output\n"
        assert store.open_tasks() == []
        assert service.reconcile_interrupted() == []
    finally:
        store.close()


def test_legacy_status_mapping_and_deterministic_ids():
    assert normalize_task_status("queued") == "pending"
    assert normalize_task_status("in_progress") == "running"
    for legacy in ("ok", "done", "finished"):
        assert normalize_task_status(legacy) == "completed"
    assert normalize_task_status("error") == "failed"
    for legacy in ("killed", "aborted", "canceled"):
        assert normalize_task_status(legacy) == "cancelled"
    assert normalize_task_status("unknown") == "failed"
    with pytest.raises(TaskStateError):
        normalize_task_status("unknown", strict=True)
    assert set(LEGACY_TASK_STATUSES) == {
        "queued",
        "in_progress",
        "ok",
        "done",
        "finished",
        "error",
        "killed",
        "aborted",
        "canceled",
    }
    assert agent_task_id("ses_Child-01") == "task_agent_child01"
    assert shell_task_id("job_abc123") == "task_shell_abc123"
    assert agent_task_id("!!!") == "task_agent_unknown"


@pytest.mark.asyncio
async def test_task_output_is_bounded_sanitized_and_pageable(tmp_path: Path):
    store = Store(tmp_path / "state.db")
    events: list[tuple[str, str, dict[str, Any]]] = []

    async def publish(session_id: str, event_type: str, data: dict[str, Any]) -> None:
        events.append((session_id, event_type, data))

    service = TaskService(
        store,
        publish=publish,
        output_dir=tmp_path / "task-outputs",
        max_output_bytes=1_024,
    )
    try:
        task = await service.create(parent_session_id="ses_parent", type="shell", title="Run")
        await service.start(task.id)
        payload = "\x1b[31m" + ("x" * 1_500) + "\x00"
        recorded = await service.record_output(task.id, payload, force=True)
        path = service.output_path(task.id)
        assert path.stat().st_size == 1_024
        assert recorded.output_reference == {
            "kind": "file",
            "id": task.id,
            "bytes": 1_024,
            "truncated": True,
        }
        assert recorded.output_preview is not None
        assert recorded.output_preview.endswith("x" * 20)
        assert "\x1b" not in path.read_text(encoding="utf-8")

        result = service.read_output(recorded)
        assert result["kind"] == "file"
        assert result["available"] is True
        assert result["text"] == "x" * 1_024
        assert result["offset"] == 0
        assert result["bytes"] == 1_024
        assert result["truncated"] is True
        assert result["complete"] is True

        partial = service.read_output(recorded, offset=1_000, limit=100)
        assert partial["text"] == "x" * 24
        assert partial["offset"] == 1_000
        assert partial["complete"] is True
        first = service.read_output(recorded, offset=0, limit=10)
        assert first["text"] == "x" * 10
        assert first["complete"] is False
        clamped = service.read_output(recorded, offset=0, limit=5_000_000)
        assert clamped["text"] == "x" * 1_024

        beyond = await service.record_output(task.id, "y" * 50, force=True)
        assert path.stat().st_size == 1_024
        assert beyond.output_reference["truncated"] is True
        completed = await service.complete(task.id)
        after_terminal = await service.record_output(task.id, "z" * 50, force=True)
        assert after_terminal.status == "completed"
        assert path.stat().st_size == 1_024

        empty = await service.create(parent_session_id="ses_parent", title="No output")
        nothing = service.read_output(empty)
        assert nothing["available"] is False
        assert nothing["text"] == ""
        assert nothing["complete"] is True
        assert service.read_output(completed)["preview"] == completed.output_preview

        with pytest.raises(TaskError):
            service.output_path("task_bad/../../escape")
        assert any(event[1] == "task.completed" for event in events)
    finally:
        store.close()


@pytest.mark.asyncio
async def test_task_session_output_reads_latest_child_message(tmp_path: Path):
    store = Store(tmp_path / "state.db")
    service = TaskService(store)
    try:
        parent = store.create_session(cwd=str(tmp_path), model="mock/model", title="parent")
        child = store.create_session(cwd=str(tmp_path), model="mock/model", title="child")
        store.append_message(child.id, Message(role="assistant", content="first answer"))
        store.append_message(child.id, Message(role="assistant", content="latest answer"))
        store.append_message(child.id, Message(role="assistant", content="   "))
        task = await service.create(
            parent_session_id=parent.id,
            type="agent",
            child_session_id=child.id,
            output_reference={"kind": "session", "id": child.id},
        )
        result = service.read_output(task)
        assert result["kind"] == "session"
        assert result["available"] is True
        assert result["text"] == "latest answer"
        assert result["complete"] is True
        page = service.read_output(task, offset=7, limit=6)
        assert page["text"] == "answer"
        assert page["complete"] is True
        early = service.read_output(task, offset=0, limit=5)
        assert early["text"] == "lates"
        assert early["complete"] is False
    finally:
        store.close()


@pytest.mark.asyncio
async def test_task_history_and_output_pruned_bounded(tmp_path: Path):
    store = Store(tmp_path / "state.db")
    service = TaskService(store, max_tasks_per_session=3, max_output_bytes=1_024)
    try:
        finished = []
        for index in range(4):
            task = await service.create(parent_session_id="ses_parent", title=f"Task {index}")
            await service.start(task.id)
            await service.record_output(task.id, f"output {index}\n", force=True)
            finished.append(await service.complete(task.id))
        remaining = {task.id for task in service.list("ses_parent")}
        assert len(remaining) == 3
        assert finished[0].id not in remaining
        assert not service.output_path(finished[0].id).exists()
        assert service.output_path(finished[3].id).exists()
        assert service.list("ses_parent", include_terminal=False) == []

        active = await service.create(parent_session_id="ses_parent", title="Active")
        await service.start(active.id)
        active_only = service.list("ses_parent", include_terminal=False)
        assert [task.id for task in active_only] == [active.id]
        assert len(service.list("ses_parent", limit=1)) == 1

        parent = store.create_session(cwd=str(tmp_path), model="mock/model", title="parent")
        owned = await service.create(parent_session_id=parent.id, title="Owned")
        await service.start(owned.id)
        await service.record_output(owned.id, "owned output\n", force=True)
        assert service.output_path(owned.id).exists()
        assert store.delete_session(parent.id) is True
        assert store.get_task(owned.id) is None
        assert not service.output_path(owned.id).exists()
    finally:
        store.close()

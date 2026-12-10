from __future__ import annotations

import asyncio
import os
import shutil
from collections import deque
from pathlib import Path
from typing import Any

import pytest

from siwah.config import JobsConfig
from siwah.jobs import Job, JobManager


@pytest.mark.asyncio
async def test_background_job_list_tail_and_kill(tmp_path: Path):
    events: list[tuple[str, dict[str, Any]]] = []
    progress = asyncio.Event()

    async def emit(event: str, data: dict[str, Any]) -> None:
        events.append((event, data))
        if event == "job.progress":
            progress.set()

    manager = JobManager(JobsConfig(max_jobs=2, tail_lines=20), cwd=tmp_path)
    try:
        job = await manager.start(
            "python -u -c \"print('hello'); import time; time.sleep(5)\"",
            tool_call_id="shell-call",
            emit=emit,
        )
        await asyncio.wait_for(progress.wait(), timeout=3)
        for _ in range(30):
            if "hello" in manager.tail(job.id):
                break
            await asyncio.sleep(0.1)
        assert job.id in [item.id for item in manager.list()]
        assert "hello" in manager.tail(job.id)
        assert await manager.kill(job.id) is True
        assert job.status == "killed"
    finally:
        await manager.close()
    assert [name for name, _ in events] == ["job.started", "job.progress", "job.completed"]
    assert all(data["tool_call_id"] == "shell-call" for _, data in events)
    assert events[1][1]["lines_read"] == 1
    assert "hello" in events[1][1]["output_tail"]
    assert "hello" in events[-1][1]["output_tail"]
    assert events[-1][1]["status"] == "killed"


async def test_job_event_redacts_formatted_output_before_capping_tail():
    events = []

    async def emit(_event: str, data: dict[str, Any]) -> None:
        events.append(data)

    sample = "a" * 30
    job = Job(
        id="fixture",
        command="fixture",
        process=type("FinishedProcess", (), {"returncode": 0})(),  # type: ignore[arg-type]
        started_at="now",
        output=deque(["x" * 9_000, f"\nBearer \x1b[31m{sample}\x1b[0m\nrecent output"]),
    )
    await JobManager._publish(emit, "job.completed", job)
    tail = events[0]["output_tail"]
    assert len(tail) == 8_000
    assert tail.endswith("[REDACTED]\nrecent output")
    assert sample not in tail


@pytest.mark.asyncio
async def test_kill_does_not_override_a_successful_exit(tmp_path: Path):
    manager = JobManager(JobsConfig(max_jobs=1), cwd=tmp_path)
    job = Job(
        id="finished",
        command="true",
        process=type("FinishedProcess", (), {"returncode": 0})(),  # type: ignore[arg-type]
        started_at="now",
    )
    manager.jobs[job.id] = job
    assert await manager.kill(job.id) is False
    assert job.status == "running"


@pytest.mark.asyncio
async def test_job_limit_is_enforced(tmp_path: Path):
    manager = JobManager(JobsConfig(max_jobs=1), cwd=tmp_path)
    try:
        await manager.start('python -c "import time; time.sleep(5)"')
        with pytest.raises(RuntimeError, match="maximum background jobs"):
            await manager.start('python -c "import time; time.sleep(5)"')
    finally:
        await manager.close()


@pytest.mark.skipif(os.name != "nt", reason="Windows PowerShell background capture")
async def test_background_powershell_captures_delayed_output(tmp_path: Path):
    if shutil.which("powershell.exe") is None:
        pytest.skip("Windows PowerShell is unavailable")
    progressed = asyncio.Event()
    finished = asyncio.Event()

    async def emit(event: str, _data: dict[str, Any]) -> None:
        if event == "job.progress":
            progressed.set()
        if event == "job.completed":
            finished.set()

    manager = JobManager(JobsConfig(max_jobs=1), cwd=tmp_path, emit=emit)
    script = (
        "[Console]::WriteLine('first'); Read-Host 'controlled-prompt'; "
        "Start-Sleep -Milliseconds 350; [Console]::WriteLine('last')"
    )
    command = f'powershell.exe -NoLogo -NoProfile -Command "{script}"'
    try:
        job = await manager.start(command)
        await asyncio.wait_for(progressed.wait(), timeout=8)
        assert manager.tail(job.id).splitlines()[0] == "first"
        await asyncio.wait_for(finished.wait(), timeout=8)
        assert job.status == "completed"
        assert manager.tail(job.id).splitlines() == ["first", "last"]
    finally:
        await manager.close()

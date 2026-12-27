"""Background shell jobs with bounded output and lifecycle controls."""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import signal
import time
import uuid
from collections import deque
from collections.abc import Awaitable, Callable, Collection
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .config import JobsConfig
from .kernel.secrets import redact_secrets, secret_marker
from .shell import captured_argv, captured_spawn_options, shell_argv, terminate_captured_tree

JobEmitter = Callable[[str, dict[str, Any]], Awaitable[None]]
JobSink = Callable[["Job"], Awaitable[None]]
JobOutput = Callable[["Job", str], Awaitable[None]]

_OUTPUT_TAIL_LIMIT = 8_000
_TERMINAL_ESCAPES = re.compile(
    r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-?]*[ -/]*[@-~]|[\x00-\x08\x0b-\x1f\x7f]"
)


@dataclass
class Job:
    id: str
    command: str
    process: asyncio.subprocess.Process
    started_at: str
    status: str = "running"
    output: deque[str] = field(default_factory=deque)
    returncode: int | None = None
    tool_call_id: str | None = None
    lines_read: int = 0
    kill_requested: bool = False

    def summary(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "command": self.command,
            "status": self.status,
            "returncode": self.returncode,
            "started_at": self.started_at,
            "tool_call_id": self.tool_call_id,
            "lines_read": self.lines_read,
        }


class JobManager:
    def __init__(
        self,
        config: JobsConfig,
        *,
        cwd: Path | str,
        emit: JobEmitter | None = None,
        environment: dict[str, str] | None = None,
        on_complete: JobSink | None = None,
        on_output: JobOutput | None = None,
    ) -> None:
        self.config = config
        self.cwd = Path(cwd)
        self.emit = emit
        self.environment = environment
        self.on_complete = on_complete
        self.on_output = on_output
        self.jobs: dict[str, Job] = {}
        self._tasks: set[asyncio.Task[Any]] = set()

    async def start(
        self,
        command: str,
        *,
        tool_call_id: str | None = None,
        emit: JobEmitter | None = None,
        excluded_env: Collection[str] = (),
        cwd: Path | str | None = None,
    ) -> Job:
        if (
            len([job for job in self.jobs.values() if job.status == "running"])
            >= self.config.max_jobs
        ):
            raise RuntimeError(f"maximum background jobs ({self.config.max_jobs}) reached")
        process = await asyncio.create_subprocess_exec(
            *captured_argv(shell_argv(command)),
            cwd=str(Path(cwd) if cwd is not None else self.cwd),
            env=self.environment
            if self.environment is not None
            else safe_environment(excluded_env),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            **captured_spawn_options(),
        )
        job = Job(
            id=f"job_{uuid.uuid4().hex[:12]}",
            command=command,
            process=process,
            started_at=datetime.now(UTC).isoformat(),
            tool_call_id=tool_call_id,
            output=deque(maxlen=max(20, self.config.tail_lines)),
        )
        self.jobs[job.id] = job
        sink = emit or self.emit
        task = asyncio.create_task(self._reader(job, sink))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return job

    @staticmethod
    async def _publish(sink: JobEmitter | None, event: str, job: Job) -> None:
        if sink is not None:
            with contextlib.suppress(Exception):
                # Normalize display escapes and redact before truncating the snapshot.
                output = _TERMINAL_ESCAPES.sub("", "".join(job.output))
                tail = redact_secrets(output)[-_OUTPUT_TAIL_LIMIT:]
                await sink(
                    event,
                    {**job.summary(), "command": redact_secrets(job.command), "output_tail": tail},
                )

    async def _reader(self, job: Job, sink: JobEmitter | None) -> None:
        assert job.process.stdout is not None
        stream = job.process.stdout
        buffer = b""
        last_progress = 0.0
        try:
            await self._publish(sink, "job.started", job)
            while True:
                # read() has no line-length limit; readline() raises on a single
                # line larger than 64 KiB and would leave the job "running".
                chunk = await stream.read(65536)
                if not chunk:
                    break
                lines = (buffer + chunk).split(b"\n")
                buffer = lines.pop()
                decoded_lines = [line.decode("utf-8", errors="replace") for line in lines]
                for line in decoded_lines:
                    job.output.append(line + "\n")
                job.lines_read += len(lines)
                if decoded_lines and self.on_output is not None:
                    text = "".join(line + "\n" for line in decoded_lines)
                    with contextlib.suppress(Exception):
                        await self.on_output(job, text)
                if lines and time.monotonic() - last_progress >= 0.25:
                    last_progress = time.monotonic()
                    await self._publish(sink, "job.progress", job)
            if buffer:
                text = buffer.decode("utf-8", errors="replace")
                job.output.append(text)
                job.lines_read += 1
                if self.on_output is not None:
                    with contextlib.suppress(Exception):
                        await self.on_output(job, text)
            job.returncode = await job.process.wait()
            if job.status == "running":
                job.status = (
                    "completed"
                    if job.returncode == 0
                    else "killed"
                    if job.kill_requested
                    else "failed"
                )
        finally:
            if job.status == "running":
                job.status = "failed"
            await self._publish(sink, "job.completed", job)
            if self.on_complete is not None:
                with contextlib.suppress(Exception):
                    await self.on_complete(job)

    def list(self) -> list[Job]:
        return list(self.jobs.values())

    def tail(self, job_id: str, lines: int | None = None) -> str:
        job = self.jobs.get(job_id)
        if job is None:
            raise KeyError(job_id)
        limit = min(max(lines or self.config.tail_lines, 1), self.config.output_limit)
        return "".join(list(job.output)[-limit:])

    async def kill(self, job_id: str) -> bool:
        job = self.jobs.get(job_id)
        if job is None:
            raise KeyError(job_id)
        if job.status != "running":
            return False
        # The process may have exited successfully while its reader is still
        # draining the final bytes. Do not turn that race into a false "killed".
        if job.process.returncode == 0:
            return False
        job.kill_requested = True
        try:
            await terminate_captured_tree(job.process)
        except (OSError, asyncio.CancelledError):
            job.kill_requested = False
            raise
        job.returncode = job.process.returncode
        job.status = "completed" if job.returncode == 0 else "killed"
        return job.status == "killed"

    async def close(self) -> None:
        for job in list(self.jobs.values()):
            if job.status == "running":
                with contextlib.suppress(ProcessLookupError, OSError):
                    await self.kill(job.id)
        # Let readers consume EOF and reap their subprocesses before cancelling
        # a stuck stream/emitter. Cancelling immediately can leak pipe transports.
        tasks = list(self._tasks)
        if tasks:
            _, pending = await asyncio.wait(tasks, timeout=2.0)
            for task in pending:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)


def safe_environment(excluded: Collection[str] = ()) -> dict[str, str]:
    aliases = {name.upper() for name in excluded}
    markers = (
        "API_KEY",
        "APIKEY",
        "ACCESS_KEY",
        "SECRET",
        "TOKEN",
        "PASSWORD",
        "PASSWD",
        "PRIVATE_KEY",
        "CREDENTIAL",
        "AUTHORIZATION",
        "CONNECTION_STRING",
    )
    env: dict[str, str] = {}
    for key, value in os.environ.items():
        upper = key.upper()
        if upper in aliases or any(marker in upper for marker in markers) or secret_marker(value):
            continue
        env[key] = value
    return env


async def stop_and_drain(
    process: asyncio.subprocess.Process,
    reader: asyncio.Task[tuple[bytes, bytes | None]],
    *,
    terminate: Callable[[asyncio.subprocess.Process], Awaitable[None]],
    cleanup: Callable[[], Awaitable[None]] | None = None,
) -> bytes:
    """Finish termination and join the output reader even on repeated cancellation."""

    async def finish() -> bytes:
        stdout = b""
        try:
            await terminate(process)
        finally:
            if os.name != "nt":
                # The group can outlive a shell that exited on SIGTERM while
                # one of its children ignored it.
                with contextlib.suppress(OSError):
                    os.killpg(process.pid, signal.SIGKILL)
            try:
                if cleanup is not None:
                    await cleanup()
            finally:
                try:
                    stdout, _ = await asyncio.wait_for(asyncio.shield(reader), timeout=2.0)
                except TimeoutError:
                    # An ignoring descendant can retain the pipe after its
                    # parent exits. All callers start a new process session.
                    if os.name != "nt":
                        with contextlib.suppress(OSError):
                            os.killpg(process.pid, signal.SIGKILL)
                    elif process.returncode is None:
                        with contextlib.suppress(ProcessLookupError):
                            process.kill()
                finally:
                    if not reader.done():
                        reader.cancel()
                    await asyncio.gather(reader, return_exceptions=True)
        return stdout

    task = asyncio.create_task(finish())
    interrupted = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            interrupted = True
    if interrupted:
        # Retrieve cleanup errors, but cancellation remains the caller's result.
        task.exception()
        raise asyncio.CancelledError
    return task.result()


__all__ = ["Job", "JobManager", "safe_environment", "stop_and_drain"]

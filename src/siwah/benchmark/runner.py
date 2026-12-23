"""Benchmark runner built on the normal Siwah agent loop."""

from __future__ import annotations

import asyncio
import shutil
import tempfile
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..auth import AuthStore
from ..config import Config, SandboxConfig
from ..core.loop import AgentLoop
from ..core.storage import Store, UsageTotals
from ..providers.registry import ProviderRegistry, RoleRouter
from ..sandbox import Sandbox
from ..tools.base import ToolRegistry
from ..tools.runtime import default_tools
from .models import (
    BenchmarkReport,
    BenchmarkTask,
    BenchmarkTaskResult,
    TaskExecution,
    aggregate_metrics,
)

Executor = Callable[[BenchmarkTask, Path], Awaitable[TaskExecution]]


class BenchmarkRunner:
    def __init__(
        self,
        config: Config,
        *,
        suite: str = "custom",
        model: str | None = None,
        permission_mode: str = "yolo",
        max_steps: int = 20,
        max_allowance: float | None = None,
        workdir: Path | str | None = None,
        in_place: bool = False,
        keep_workspaces: bool = False,
        executor: Executor | None = None,
    ) -> None:
        if permission_mode not in {"ask", "auto-edit", "yolo"}:
            raise ValueError("permission_mode must be ask, auto-edit, or yolo")
        if max_steps <= 0:
            raise ValueError("max_steps must be positive")
        if max_allowance is not None and max_allowance <= 0:
            raise ValueError("max_allowance must be positive")
        self.config = config.model_copy(
            update={"permissions": config.permissions.model_copy(update={"mode": permission_mode})}
        )
        self.suite = suite
        self.model = model or self.config.roles.main
        self.permission_mode = permission_mode
        self.max_steps = max_steps
        self.max_allowance = max_allowance
        self.in_place = in_place
        self.keep_workspaces = keep_workspaces
        self.executor = executor
        self.workdir = Path(workdir).expanduser().resolve() if workdir else None
        self._state_dir: Path | None = None
        self._store: Store | None = None
        self._loop: AgentLoop | None = None

    async def run(self, tasks: list[BenchmarkTask], *, dataset: str = "") -> BenchmarkReport:
        started = datetime.now(UTC)
        clock = time.perf_counter()
        if self.workdir is not None:
            self.workdir.mkdir(parents=True, exist_ok=True)
        results: list[BenchmarkTaskResult] = []
        try:
            for task in tasks:
                results.append(await self._run_task(task))
        finally:
            await self.aclose()
        duration_s = round(time.perf_counter() - clock, 3)
        return BenchmarkReport(
            suite=self.suite,
            dataset=dataset,
            model=self.model,
            permission=self.permission_mode,
            started_at=started.isoformat(timespec="seconds"),
            duration_s=duration_s,
            tasks=results,
            metrics=aggregate_metrics(results),
        )

    async def aclose(self) -> None:
        if self._store is not None:
            self._store.close()
            self._store = None
        self._loop = None
        if self._state_dir is not None:
            shutil.rmtree(self._state_dir, ignore_errors=True)
            self._state_dir = None

    async def _run_task(self, task: BenchmarkTask) -> BenchmarkTaskResult:
        started = time.perf_counter()
        workspace = self._prepare_workspace(task)
        try:
            if task.setup_cmd:
                setup = await self._run_shell(
                    task.setup_cmd, workspace, timeout_s=min(task.timeout_s, 300.0)
                )
                if not setup.ok:
                    return self._result(
                        task,
                        "setup_failed",
                        started,
                        verify_exit_code=setup.returncode,
                        verify_output_excerpt=_excerpt(setup.output),
                        error="setup command failed",
                    )
            try:
                execution = await asyncio.wait_for(
                    self._execute(task, workspace), timeout=task.timeout_s
                )
            except TimeoutError:
                return self._result(
                    task,
                    "timeout",
                    started,
                    error=f"task timed out after {task.timeout_s:g}s",
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                return self._result(task, "error", started, error=str(exc))
            if execution.error:
                return self._result(
                    task,
                    "error",
                    started,
                    execution=execution,
                    error=execution.error,
                )
            verify = await self._run_shell(
                task.test_cmd, workspace, timeout_s=min(max(task.timeout_s, 30.0), 600.0)
            )
            status = "passed" if verify.ok else "failed"
            return self._result(
                task,
                status,
                started,
                execution=execution,
                verify_exit_code=verify.returncode,
                verify_output_excerpt=_excerpt(verify.output),
                error=None if verify.ok else "verification command failed",
            )
        finally:
            if not self.in_place and not self.keep_workspaces:
                shutil.rmtree(workspace.parent, ignore_errors=True)

    def _prepare_workspace(self, task: BenchmarkTask) -> Path:
        source = Path(task.repo).resolve()
        if self.in_place:
            return source
        parent = Path(
            tempfile.mkdtemp(
                prefix=f"siwah-bench-{_safe_name(task.id)}-",
                dir=str(self.workdir) if self.workdir is not None else None,
            )
        )
        workspace = parent / source.name
        try:
            shutil.copytree(
                source,
                workspace,
                symlinks=True,
                ignore=shutil.ignore_patterns(
                    "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"
                ),
            )
        except Exception:
            shutil.rmtree(parent, ignore_errors=True)
            raise
        return workspace

    async def _run_shell(self, command: str, workspace: Path, *, timeout_s: float):
        config = (
            self.config.sandbox if self.config.sandbox.enabled else SandboxConfig(backend="local")
        )
        sandbox = Sandbox(config, cwd=workspace)
        return await sandbox.shell(command, timeout_s=timeout_s)

    async def _execute(self, task: BenchmarkTask, workspace: Path) -> TaskExecution:
        if self.executor is not None:
            return await self.executor(task, workspace)
        await self._ensure_loop()
        assert self._loop is not None and self._store is not None
        session = self._store.create_session(
            cwd=str(workspace),
            model=self.model,
            title=f"benchmark {task.id}",
        )
        tool_errors = 0

        async def emit(event: str, data: dict[str, Any]) -> None:
            nonlocal tool_errors
            if event == "tool.end":
                status = data.get("status")
                if status not in {"ok", "skipped"} or data.get("error"):
                    tool_errors += 1

        result = await self._loop.run(
            session,
            task.prompt,
            emit=emit,
            max_steps=task.max_steps or self.max_steps,
            max_allowance=self.max_allowance,
        )
        usage = result.usage if isinstance(result.usage, UsageTotals) else UsageTotals()
        return TaskExecution(
            text=result.text,
            steps=result.steps,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            reasoning_tokens=usage.reasoning_tokens,
            cache_read_tokens=usage.cache_read_tokens,
            cache_write_tokens=usage.cache_write_tokens,
            allowance=usage.allowance,
            cost=usage.cost,
            error=result.error,
            aborted=result.aborted,
            tool_errors=tool_errors,
        )

    async def _ensure_loop(self) -> None:
        if self._loop is not None:
            return
        self._state_dir = Path(tempfile.mkdtemp(prefix="siwah-benchmark-state-"))
        self._store = Store(self._state_dir / "benchmark.db")
        registry = ProviderRegistry(self.config, AuthStore())
        router = RoleRouter(self.config, registry)
        self._loop = AgentLoop(
            config=self.config,
            store=self._store,
            router=router,
            tools=ToolRegistry(default_tools()),
        )

    def _result(
        self,
        task: BenchmarkTask,
        status: str,
        started: float,
        *,
        execution: TaskExecution | None = None,
        verify_exit_code: int | None = None,
        verify_output_excerpt: str = "",
        error: str | None = None,
    ) -> BenchmarkTaskResult:
        execution = execution or TaskExecution()
        return BenchmarkTaskResult(
            id=task.id,
            status=status,  # type: ignore[arg-type]
            passed=status == "passed",
            duration_ms=round((time.perf_counter() - started) * 1000, 1),
            steps=execution.steps,
            input_tokens=execution.input_tokens,
            output_tokens=execution.output_tokens,
            reasoning_tokens=execution.reasoning_tokens,
            cache_read_tokens=execution.cache_read_tokens,
            cache_write_tokens=execution.cache_write_tokens,
            allowance=execution.allowance,
            cost=execution.cost,
            tool_errors=execution.tool_errors,
            error=error,
            verify_exit_code=verify_exit_code,
            output_excerpt=_excerpt(execution.text),
            verify_output_excerpt=verify_output_excerpt,
        )


def _excerpt(value: str, limit: int = 4000) -> str:
    text = value.strip()
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n... truncated {len(text) - limit} characters"


def _safe_name(value: str) -> str:
    cleaned = "".join(char if char.isalnum() or char in "._-" else "_" for char in value)
    return cleaned[:48] or uuid.uuid4().hex[:8]


__all__ = ["BenchmarkRunner", "Executor"]

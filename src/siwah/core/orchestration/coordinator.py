"""Run validated task plans with bounded concurrency, dependencies, and isolation."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from ...redaction import redact_secrets
from ..worktrees import SessionWorktree, SessionWorktreeError
from .planner import (
    TaskPlan,
    TaskSpec,
    conflict_predecessors,
    render_task_prompt,
)
from .settings import OrchestrationSettings

TaskStatus = Literal["completed", "failed", "cancelled"]


@dataclass(frozen=True)
class TaskRunResult:
    task_id: str
    agent_type: str
    title: str
    status: TaskStatus
    text: str = ""
    error: str | None = None
    session_id: str | None = None
    allowance: float = 0.0
    dependencies: tuple[str, ...] = ()
    worktree_path: str | None = None
    worktree_branch: str | None = None

    def to_data(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "agent_type": self.agent_type,
            "title": self.title,
            "status": self.status,
            "text": self.text,
            "error": self.error,
            "session_id": self.session_id,
            "allowance": self.allowance,
            "dependencies": list(self.dependencies),
            "worktree_path": self.worktree_path,
            "worktree_branch": self.worktree_branch,
        }


@dataclass(frozen=True)
class TaskBatchResult:
    status: TaskStatus
    tasks: tuple[TaskRunResult, ...]

    @property
    def allowance(self) -> float:
        return sum(task.allowance for task in self.tasks)

    def to_data(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "tasks": [task.to_data() for task in self.tasks],
            "subagents": [task.agent_type for task in self.tasks],
            "sessions": [task.session_id for task in self.tasks if task.session_id],
            "allowance": self.allowance,
        }


class TaskCoordinator:
    def __init__(
        self,
        *,
        manager: Any,
        plan: TaskPlan,
        settings: OrchestrationSettings | None = None,
        task_call_id: str | None = None,
        workspace: Path | str,
    ) -> None:
        self.manager = manager
        self.plan = plan
        self.settings = settings or OrchestrationSettings()
        self.task_call_id = task_call_id
        self.workspace = Path(workspace)

    async def run(self) -> TaskBatchResult:
        tasks = self.plan.tasks
        by_id = {task.id: task for task in tasks}
        dependencies = {task.id: task.dependencies for task in tasks}
        conflicts = conflict_predecessors(tasks)
        pending = [task.id for task in tasks]
        running: dict[asyncio.Task[TaskRunResult], str] = {}
        results: dict[str, TaskRunResult] = {}
        try:
            while pending or running:
                self._block_dependents(pending, by_id, dependencies, results)
                for task_id in list(pending):
                    if len(running) >= self.settings.max_concurrency:
                        break
                    if self._ready(task_id, dependencies, conflicts, results):
                        pending.remove(task_id)
                        child_results = {
                            dependency: (
                                results[dependency].title,
                                results[dependency].text,
                            )
                            for dependency in by_id[task_id].dependencies
                            if dependency in results
                        }
                        child = asyncio.create_task(self._run_one(by_id[task_id], child_results))
                        running[child] = task_id
                if not running:
                    if not pending:
                        break
                    for task_id in pending:
                        task = by_id[task_id]
                        results[task_id] = _cancelled(
                            task, "could not schedule: unresolved task dependencies"
                        )
                    pending.clear()
                    break
                done, _ = await asyncio.wait(set(running), return_when=asyncio.FIRST_COMPLETED)
                for finished in done:
                    task_id = running.pop(finished)
                    try:
                        result = finished.result()
                    except asyncio.CancelledError:
                        result = _cancelled(by_id[task_id], "task cancelled")
                    except Exception as exc:
                        result = TaskRunResult(
                            task_id=task_id,
                            agent_type=by_id[task_id].agent_type,
                            title=by_id[task_id].title,
                            status="failed",
                            error=redact_secrets(str(exc)) or type(exc).__name__,
                            dependencies=by_id[task_id].dependencies,
                        )
                    results[task_id] = result
        except asyncio.CancelledError:
            for child in running:
                child.cancel()
            if running:
                await asyncio.gather(*running, return_exceptions=True)
            raise
        ordered = tuple(results[task.id] for task in tasks if task.id in results)
        if all(task.status == "completed" for task in ordered):
            status: TaskStatus = "completed"
        elif any(task.status == "failed" for task in ordered):
            status = "failed"
        else:
            status = "cancelled"
        return TaskBatchResult(status=status, tasks=ordered)

    def _block_dependents(
        self,
        pending: list[str],
        by_id: dict[str, TaskSpec],
        dependencies: dict[str, tuple[str, ...]],
        results: dict[str, TaskRunResult],
    ) -> None:
        changed = True
        while changed:
            changed = False
            for task_id in list(pending):
                blocked = [
                    dependency
                    for dependency in dependencies[task_id]
                    if dependency in results and results[dependency].status != "completed"
                ]
                if not blocked:
                    continue
                pending.remove(task_id)
                changed = True
                reasons = ", ".join(
                    f"{dependency} {results[dependency].status}" for dependency in blocked
                )
                results[task_id] = _cancelled(by_id[task_id], f"not started: dependency {reasons}")

    @staticmethod
    def _ready(
        task_id: str,
        dependencies: dict[str, tuple[str, ...]],
        conflicts: dict[str, tuple[str, ...]],
        results: dict[str, TaskRunResult],
    ) -> bool:
        return all(
            dependency in results and results[dependency].status == "completed"
            for dependency in dependencies[task_id]
        ) and all(predecessor in results for predecessor in conflicts[task_id])

    async def _run_one(
        self,
        task: TaskSpec,
        dependency_results: dict[str, tuple[str, str]],
    ) -> TaskRunResult:
        worktree: SessionWorktree | None = None
        if task.isolation == "worktree":
            try:
                worktree = SessionWorktree.create(self.workspace, f"task-{task.id}")
            except SessionWorktreeError as exc:
                return TaskRunResult(
                    task_id=task.id,
                    agent_type=task.agent_type,
                    title=task.title,
                    status="failed",
                    error=f"worktree failed: {redact_secrets(str(exc))}",
                    dependencies=task.dependencies,
                )
        prompt = render_task_prompt(task, dependency_results)
        options: dict[str, Any] = {
            "description": task.title,
            "task_call_id": self.task_call_id,
            "task_id": task.id,
            "write_scopes": task.in_scope if task.writable else (),
            "workdir": worktree.path if worktree is not None else None,
            "context_mode": task.context_mode,
        }
        if task.permission_mode is not None:
            options["permission_mode"] = task.permission_mode
        if task.allowed_tools is not None:
            options["allowed_tools"] = task.allowed_tools
        try:
            result = await self.manager.run(task.agent_type, prompt, **options)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            return TaskRunResult(
                task_id=task.id,
                agent_type=task.agent_type,
                title=task.title,
                status="failed",
                error=redact_secrets(str(exc)) or type(exc).__name__,
                dependencies=task.dependencies,
                worktree_path=str(worktree.path) if worktree is not None else None,
                worktree_branch=worktree.branch if worktree is not None else None,
            )
        usage = getattr(result, "usage", None)
        allowance = float(getattr(usage, "allowance", 0.0) or 0.0)
        error = getattr(result, "error", None)
        if isinstance(error, str):
            error = redact_secrets(error)
        return TaskRunResult(
            task_id=task.id,
            agent_type=task.agent_type,
            title=task.title,
            status="failed" if error else "completed",
            text=str(getattr(result, "text", "") or ""),
            error=error,
            session_id=getattr(result, "session_id", None),
            allowance=allowance,
            dependencies=task.dependencies,
            worktree_path=str(worktree.path) if worktree is not None else None,
            worktree_branch=worktree.branch if worktree is not None else None,
        )


def _cancelled(task: TaskSpec, reason: str) -> TaskRunResult:
    return TaskRunResult(
        task_id=task.id,
        agent_type=task.agent_type,
        title=task.title,
        status="cancelled",
        error=reason,
        dependencies=task.dependencies,
    )


__all__ = [
    "TaskBatchResult",
    "TaskCoordinator",
    "TaskRunResult",
    "TaskStatus",
]

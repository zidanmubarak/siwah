"""Declarative multi-step workflows with parallel DAG execution."""

from __future__ import annotations

import asyncio
import json
import tomllib
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from ..config import Config
from ..tools.base import ToolRegistry
from ..tools.runtime import default_tools
from .loop import AgentLoop
from .storage import Store
from .task_budget import TaskBudget


class WorkflowError(RuntimeError):
    """Invalid workflow definition or failed execution."""


class WorkflowStep(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    prompt: str
    role: str = "main"
    model: str | None = None
    read_only: bool = False
    worktree: bool = False
    needs: list[str] = Field(default_factory=list)
    max_steps: int | None = Field(default=None, ge=0)
    max_allowance: float | None = Field(default=None, gt=0)

    @field_validator("id")
    @classmethod
    def _valid_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned or any(char.isspace() for char in cleaned):
            raise ValueError("step id must be a non-empty token without spaces")
        return cleaned


class Workflow(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str = "workflow"
    description: str = ""
    max_parallel: int = Field(default=4, ge=1, le=16)
    steps: list[WorkflowStep]

    @field_validator("steps")
    @classmethod
    def _validate_steps(cls, steps: list[WorkflowStep]) -> list[WorkflowStep]:
        ids = [step.id for step in steps]
        if len(set(ids)) != len(ids):
            raise ValueError("step ids must be unique")
        known = set(ids)
        for step in steps:
            if step.worktree and step.read_only:
                raise ValueError(f"step {step.id!r} cannot be both read_only and worktree")
            for need in step.needs:
                if need not in known:
                    raise ValueError(f"step {step.id!r} depends on unknown step {need!r}")
                if need == step.id:
                    raise ValueError(f"step {step.id!r} cannot depend on itself")
        _topological_order(steps)
        return steps


class WorkflowStepResult(BaseModel):
    id: str
    status: str
    text: str = ""
    session_id: str | None = None
    error: str | None = None
    worktree_path: str | None = None
    worktree_branch: str | None = None
    allowance: float = 0.0
    steps: int = 0


class WorkflowResult(BaseModel):
    name: str
    status: str
    steps: list[WorkflowStepResult] = Field(default_factory=list)


def load_workflow(path: Path | str) -> Workflow:
    source = Path(path)
    try:
        raw = source.read_text(encoding="utf-8")
    except OSError as exc:
        raise WorkflowError(f"Cannot read workflow: {exc}") from exc
    try:
        payload = tomllib.loads(raw) if source.suffix.lower() == ".toml" else json.loads(raw)
    except (json.JSONDecodeError, tomllib.TOMLDecodeError) as exc:
        raise WorkflowError(f"Invalid workflow syntax: {exc}") from exc
    if not isinstance(payload, dict):
        raise WorkflowError("Workflow file must contain an object")
    try:
        return Workflow.model_validate(payload)
    except ValidationError as exc:
        raise WorkflowError(f"Invalid workflow: {exc}") from exc


def workflow_plan(workflow: Workflow) -> list[list[str]]:
    """Return parallel execution layers in dependency order."""
    layers: list[list[str]] = []
    remaining = {step.id: step for step in workflow.steps}
    done: set[str] = set()
    while remaining:
        ready = sorted(step_id for step_id, step in remaining.items() if set(step.needs) <= done)
        if not ready:
            raise WorkflowError("Workflow contains a dependency cycle")
        layers.append(ready)
        for step_id in ready:
            remaining.pop(step_id, None)
            done.add(step_id)
    return layers


def _topological_order(steps: list[WorkflowStep]) -> list[str]:
    remaining = {step.id: step for step in steps}
    done: set[str] = set()
    order: list[str] = []
    while remaining:
        ready = sorted(step_id for step_id, step in remaining.items() if set(step.needs) <= done)
        if not ready:
            raise ValueError("workflow contains a dependency cycle")
        order.extend(ready)
        for step_id in ready:
            remaining.pop(step_id, None)
            done.add(step_id)
    return order


async def run_workflow(
    workflow: Workflow,
    *,
    workspace: Path,
    config: Config,
    model_override: str | None = None,
    max_allowance: float | None = None,
) -> WorkflowResult:
    from ..auth import AuthStore
    from ..providers.registry import ProviderRegistry, RoleRouter
    from .worktrees import SessionWorktree, SessionWorktreeError

    store = Store()
    registry = ProviderRegistry(config, AuthStore())
    router = RoleRouter(config, registry)
    all_tools = default_tools()
    read_only_names = {
        "read_file",
        "read_notebook",
        "glob",
        "grep",
        "repo_map",
        "symbols",
        "refs",
        "lsp_diagnostics",
        "lsp_definition",
        "lsp_hover",
        "view_image",
        "read_pdf",
        "tool_output",
        "recall",
        "lesson_search",
        "skill_list",
        "skill_view",
        "self_status",
        "memory_review",
    }
    read_tools = [tool for tool in all_tools if tool.name in read_only_names]
    results: dict[str, WorkflowStepResult] = {}

    async def emit(_event: str, _data: dict[str, Any]) -> None:
        return None

    async def notify_budget(_data: dict[str, Any]) -> None:
        return None

    budget = TaskBudget(max_allowance, notify_budget) if max_allowance is not None else None
    semaphore = asyncio.Semaphore(workflow.max_parallel)

    async def run_step(step: WorkflowStep) -> WorkflowStepResult:
        async with semaphore:
            dependency_context = "\n\n".join(
                f"### {need}\n{results[need].text.strip()}"
                for need in step.needs
                if need in results
            )
            prompt = (
                f"Workflow: {workflow.name}\n"
                f"Step: {step.id}\n"
                f"Workspace: {workspace}\n\n"
                + (
                    f"Results from previous steps:\n{dependency_context}\n\n"
                    if dependency_context
                    else ""
                )
                + f"Task:\n{step.prompt}\n\n"
                "Return a concise result with evidence and verification. Do not widen the task."
            )
            worktree = None
            step_workspace = workspace
            if step.worktree:
                try:
                    worktree = SessionWorktree.create(workspace, f"wf-{workflow.name}-{step.id}")
                    step_workspace = worktree.path
                except SessionWorktreeError as exc:
                    return WorkflowStepResult(
                        id=step.id, status="error", error=f"worktree failed: {exc}"
                    )
            model = step.model or model_override or config.roles.main
            session = store.create_session(
                cwd=str(step_workspace),
                model=model,
                title=f"workflow {workflow.name}/{step.id}"[:80],
            )
            tools = read_tools if step.read_only else all_tools
            loop = AgentLoop(
                config=config,
                store=store,
                router=router,
                tools=ToolRegistry(tools),
            )
            try:
                result = await loop.run(
                    session,
                    prompt,
                    emit=emit,
                    permission_resolver=None,
                    ask_user=None,
                    model_override=model,
                    role=step.role,
                    max_steps=step.max_steps,
                    extend_budget=step.max_steps is None or step.max_steps == 0,
                    max_allowance=step.max_allowance,
                    task_budget=budget,
                )
            except Exception as exc:
                result = None
                error = str(exc)
            else:
                error = result.error
            finally:
                await loop.close_jobs()
            if result is None:
                return WorkflowStepResult(
                    id=step.id,
                    status="error",
                    error=error,
                    worktree_path=str(worktree.path) if worktree else None,
                    worktree_branch=worktree.branch if worktree else None,
                )
            return WorkflowStepResult(
                id=step.id,
                status="error" if error else "completed",
                text=result.text,
                session_id=session.id,
                error=error,
                worktree_path=str(worktree.path) if worktree else None,
                worktree_branch=worktree.branch if worktree else None,
                allowance=result.usage.allowance,
                steps=result.steps,
            )

    try:
        for layer in workflow_plan(workflow):
            by_id = {step.id: step for step in workflow.steps}
            layer_results = await asyncio.gather(*(run_step(by_id[step_id]) for step_id in layer))
            for item in layer_results:
                results[item.id] = item
    finally:
        await registry.aclose()
        store.close()
    ordered = [results[step.id] for step in workflow.steps if step.id in results]
    status = "completed" if all(item.status == "completed" for item in ordered) else "failed"
    return WorkflowResult(name=workflow.name, status=status, steps=ordered)


__all__ = [
    "Workflow",
    "WorkflowError",
    "WorkflowResult",
    "WorkflowStep",
    "WorkflowStepResult",
    "load_workflow",
    "run_workflow",
    "workflow_plan",
]

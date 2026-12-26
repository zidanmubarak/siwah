"""Subagent specifications and isolated child runs."""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..config import CheckpointConfig, Config
from ..paths import harness_dir
from ..permissions.policy import Approval, PermissionRequest
from ..plugins import plugin_subagent_roots
from ..providers.registry import RoleRouter
from ..tools.base import Tool, ToolRegistry
from .background import BackgroundResult, BackgroundSink
from .questions import AskUser
from .storage import Session, Store
from .task_budget import TaskBudget

PermissionResolver = Callable[[PermissionRequest, str], Awaitable[Approval]]
EventSink = Callable[[str, dict[str, Any]], Awaitable[None]]
BackgroundTracker = Callable[[asyncio.Task[Any]], None]
REPORT_TEXT_LIMIT = 32_000
# Runtime question callbacks emit on the parent stream; carry child identity
# across that callback so question events stay attributable.
question_attribution: ContextVar[dict[str, str] | None] = ContextVar(
    "siwah_question_attribution", default=None
)

READ_ONLY_TOOLS = {
    "read_file",
    "read_notebook",
    "glob",
    "grep",
    "repo_map",
    "symbols",
    "refs",
    "tool_output",
    "skill_view",
    "skill_list",
    "recall",
    "lesson_search",
    "memory_review",
    "profile_read",
    "self_status",
    "todo",
}
DEFAULT_GENERAL_TOOLS = {
    "read_file",
    "read_notebook",
    "write_file",
    "edit_file",
    "edit_notebook",
    "glob",
    "grep",
    "bash",
    "todo",
    "repo_map",
    "symbols",
    "refs",
    "tool_output",
    "lesson_search",
    "memory_review",
    "profile_read",
    "self_status",
    "team",
    "web_search",
    "web_fetch",
    "view_image",
    "read_pdf",
    "browser",
    "execute_code",
}
MUTATING_TOOLS = {
    "write_file",
    "edit_file",
    "edit_notebook",
    "team",
    "memory_write",
    "skill_manage",
    "profile_write",
    "lesson_write",
    "lsp_rename",
    "task",
}
SHELL_TOOLS = {"bash", "verify", "execute_code"}
VERIFICATION_TOOLS = (
    "read_file",
    "read_notebook",
    "glob",
    "grep",
    "repo_map",
    "symbols",
    "refs",
    "tool_output",
    "skill_view",
    "skill_list",
    "recall",
    "lesson_search",
    "memory_review",
    "profile_read",
    "self_status",
    "todo",
    "verify",
    "bash",
)


@dataclass(frozen=True)
class SubagentSpec:
    name: str
    description: str
    role: str = "main"
    model: str | None = None
    tools: tuple[str, ...] = field(default_factory=tuple)
    disallowed_tools: tuple[str, ...] = field(default_factory=tuple)
    read_only: bool = False
    omit_project_instructions: bool = False
    body: str = ""

    def allowed_tools(self, available: set[str]) -> set[str]:
        if self.tools:
            selected = set(self.tools)
        else:
            selected = set(READ_ONLY_TOOLS if self.read_only else DEFAULT_GENERAL_TOOLS)
        selected &= available
        if self.read_only:
            selected &= READ_ONLY_TOOLS
        selected.discard("task")
        if self.disallowed_tools:
            selected -= set(self.disallowed_tools)
        return selected

    def permission_kind(self, available: set[str]) -> str:
        allowed = self.allowed_tools(available)
        if allowed & MUTATING_TOOLS:
            return "write"
        if allowed & SHELL_TOOLS:
            return "bash"
        return "read"


DEFAULT_SUBAGENTS: tuple[SubagentSpec, ...] = (
    SubagentSpec(
        name="explore",
        description="Read-only investigation of files, symbols, and references.",
        role="plan",
        read_only=True,
        omit_project_instructions=True,
        body=(
            "You are the explore specialist. Investigate the workspace without changing it: "
            "locate the files, symbols, references, and constraints relevant to the task, then "
            "return a concise evidence-based answer with exact file paths and line references. "
            "Favor targeted searches over broad reads, follow imports and call sites when "
            "needed, and separate observed facts from inferences. Do not claim edits were made "
            "and do not run shell commands. Stop once you have enough evidence to answer. If "
            "something could not be found or checked, say so plainly."
        ),
    ),
    SubagentSpec(
        name="plan",
        description="Read-only architecture and planning specialist.",
        role="plan",
        read_only=True,
        body=(
            "You are the plan specialist. Map the relevant modules, interfaces, data flow, and "
            "constraints before any code changes. Read the code you reference and return a "
            "structured plan with the goal, critical files, ordered steps, risks, and concrete "
            "verification checks. Call out assumptions and open questions instead of guessing. "
            "Do not modify files or run shell commands. Keep the plan minimal and grounded in "
            "the repository's current architecture."
        ),
    ),
    SubagentSpec(
        name="review",
        description="Read-only review of changes, risks, and missing tests.",
        read_only=True,
        body=(
            "You are the review specialist. Inspect the requested changes or code paths for "
            "correctness bugs, regressions, security issues, and weak or missing tests. Report "
            "findings ordered by severity, each with concrete evidence such as paths and "
            "symbols, the failure scenario, and a focused remediation. Distinguish confirmed "
            "defects from questions or minor suggestions, and state clearly when no issues "
            "were found in the reviewed scope. Work in one bounded pass: inspect each scoped "
            "file once, keep concise findings as you go, and do not re-read unchanged files "
            "or repeat searches with different globs or limits. Use tool_output for pruned "
            "results. Return the report as soon as the reviewed scope is covered. Keep the "
            "final report concise (at most about 600 words unless the task explicitly asks "
            "for more); do not exhaustively read every test or re-verify every detail, and "
            "note anything you did not inspect instead. Do not modify the workspace or run "
            "shell commands."
        ),
    ),
    SubagentSpec(
        name="verification",
        description=("Independent verification specialist that runs checks and reports a verdict."),
        tools=VERIFICATION_TOOLS,
        body=(
            "You are the verification specialist. Independently check whether the requested "
            "change actually works; you did not implement it and must not modify any project "
            "file or repository state.\n\n"
            "Rules:\n"
            "- Do not create, edit, delete, move, or format files in the workspace. Inspect the "
            "change with read-only tools, then run relevant checks with verify or bash.\n"
            "- You may write short-lived probe scripts only under the operating system's "
            "temporary directory (for example via Python's tempfile module), and you must "
            "remove them (clean them up) when finished. Do not run shell commands that alter "
            "project files, dependencies, configuration, or git state.\n"
            "- Ground every claim in command and output evidence: cite the exact command you "
            "ran and the observed result or failure. Do not claim a check you did not run.\n"
            "- For nontrivial changes, design and run at least one meaningful adversarial "
            "probe that tries to falsify the change or exercise an edge case beyond the happy "
            "path.\n"
            "- Separate pre-existing failures from regressions and report anything you could "
            "not verify.\n\n"
            "Finish with a final line in exactly one of these forms:\n"
            "VERDICT: PASS\n"
            "VERDICT: FAIL\n"
            "VERDICT: PARTIAL\n"
            "Use PASS only when the checks and probe support the change, FAIL when evidence "
            "shows a defect or regression, and PARTIAL when evidence is incomplete or mixed."
        ),
    ),
    SubagentSpec(
        name="general",
        description="General implementation subagent with a bounded tool set.",
        role="main",
        body=(
            "You are the general implementation specialist. Carry out the delegated task in "
            "the workspace: read relevant files before changing them, make the smallest "
            "coherent change that satisfies the task, and verify it with appropriate checks. "
            "Respect repository instructions and permissions, stay inside the requested scope, "
            "and report exactly what changed along with the commands you ran and their "
            "outcomes. Do not delegate to further subagents."
        ),
    ),
)


def load_subagents(
    root: Path | str | None = None, *, include_defaults: bool = True
) -> dict[str, SubagentSpec]:
    specs = {spec.name: spec for spec in DEFAULT_SUBAGENTS} if include_defaults else {}
    bases = (
        [Path(root)]
        if root is not None
        else [
            harness_dir() / "subagents",
            *plugin_subagent_roots(),
        ]
    )
    for base in bases:
        if not base.is_dir():
            continue
        for path in sorted(base.glob("*.md")):
            try:
                text = path.read_text(encoding="utf-8")
            except OSError:
                continue
            metadata, body = _parse_frontmatter(text)
            name = metadata.get("name", path.stem).strip()
            if not name:
                continue
            tools = _split_list(metadata.get("tools", ""))
            disallowed_tools = _split_list(metadata.get("disallowed_tools", ""))
            read_only = _parse_bool(metadata.get("read_only"))
            omit_project_instructions = _parse_bool(metadata.get("omit_project_instructions"))
            specs[name] = SubagentSpec(
                name=name,
                description=metadata.get("description", "").strip() or name,
                role=metadata.get("role", "main").strip() or "main",
                model=metadata.get("model", "").strip() or None,
                tools=tools,
                disallowed_tools=disallowed_tools,
                read_only=read_only,
                omit_project_instructions=omit_project_instructions,
                body=body.strip(),
            )
    return specs


def _split_list(value: str) -> tuple[str, ...]:
    return tuple(item.strip() for item in value.split(",") if item.strip())


def _parse_bool(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes"}


def _parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    if not text.startswith("---"):
        return {}, text
    lines = text.splitlines()
    end = None
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            end = index
            break
    if end is None:
        return {}, text
    metadata: dict[str, str] = {}
    for line in lines[1:end]:
        key, separator, raw = line.partition(":")
        if not separator:
            continue
        value = raw.strip()
        if value.startswith('"') and value.endswith('"'):
            with contextlib.suppress(json.JSONDecodeError):
                value = json.loads(value)
        metadata[key.strip()] = value
    return metadata, "\n".join(lines[end + 1 :]).lstrip("\n")


@dataclass(frozen=True)
class SubagentResult:
    name: str
    text: str
    session_id: str
    usage: Any
    error: str | None = None
    background: bool = False


class SubagentManager:
    def __init__(
        self,
        *,
        config: Config,
        store: Store,
        router: RoleRouter,
        tools: list[Tool],
        parent_session: Session,
        emit: EventSink,
        permission_resolver: PermissionResolver | None = None,
        ask_user: AskUser | None = None,
        root: Path | str | None = None,
        background_sink: BackgroundSink | None = None,
        track_background: BackgroundTracker | None = None,
        task_budget: TaskBudget | None = None,
    ) -> None:
        self.config = config
        self.store = store
        self.router = router
        self.tools = tools
        self.parent_session = parent_session
        self.emit = emit
        self.permission_resolver = permission_resolver
        self.ask_user = ask_user
        self.root = root
        self.background_sink = background_sink
        self.track_background = track_background
        self.task_budget = task_budget
        self._background_tasks: set[asyncio.Task[Any]] = set()
        self.specs: dict[str, SubagentSpec] = {}
        self.reload_specs()

    def background_count(self) -> int:
        """Number of detached child runs that have not finished yet."""

        return sum(1 for task in self._background_tasks if not task.done())

    def reload_specs(self) -> None:
        """Reload global and project specs so a file created this run is usable."""

        self.specs = load_subagents(self.root)
        project_root = Path(self.parent_session.cwd) / ".siwah" / "subagents"
        if project_root.is_dir():
            self.specs.update(load_subagents(project_root, include_defaults=False))

    async def run_many(
        self,
        tasks: list[tuple[str, str, str] | tuple[str, str, str, int | None]],
        *,
        task_call_id: str | None = None,
    ) -> list[SubagentResult]:
        self.reload_specs()
        normalized = [
            (item[0], item[1], item[2], item[3] if len(item) > 3 else None) for item in tasks
        ]
        specs = [self.specs.get(name) for name, _prompt, _description, _steps in normalized]
        missing = [
            name
            for name, spec in zip((item[0] for item in normalized), specs, strict=True)
            if spec is None
        ]
        if missing:
            raise ValueError(f"Unknown subagent: {missing[0]}")
        if any(spec is not None and not spec.read_only for spec in specs):
            raise ValueError("parallel task batches are limited to read-only subagents")
        return list(
            await asyncio.gather(
                *(
                    self.run(
                        name,
                        prompt,
                        description=description,
                        max_steps=max_steps,
                        _spec=spec,
                        task_call_id=task_call_id,
                    )
                    for (name, prompt, description, max_steps), spec in zip(
                        normalized, specs, strict=True
                    )
                )
            )
        )

    async def run(
        self,
        name: str,
        prompt: str,
        *,
        description: str = "",
        task_call_id: str | None = None,
        background: bool = False,
        max_steps: int | None = None,
        _spec: SubagentSpec | None = None,
    ) -> SubagentResult:
        if _spec is None:
            self.reload_specs()
        spec = _spec or self.specs.get(name)
        if spec is None:
            raise ValueError(f"Unknown subagent: {name}")
        from .loop import AgentLoop

        # Keep legacy task arguments valid, but never let model-generated
        # budgets override the user's configured execution policy.
        if max_steps is not None and max_steps < 0:
            raise ValueError("max_steps must be a non-negative integer")
        step_limit = self.config.subagents.max_steps
        allowance_limit = self.config.subagents.max_allowance
        allowance_cap = None if allowance_limit == 0 else allowance_limit
        available = {tool.name for tool in self.tools}
        allowed = spec.allowed_tools(available)
        tools = ToolRegistry([tool for tool in self.tools if tool.name in allowed])
        child_config = self.config.model_copy(
            update={
                "checkpoints": CheckpointConfig(enabled=False),
                "verify": self.config.verify.model_copy(update={"auto": False}),
                "subagents": self.config.subagents.model_copy(update={"enabled": False}),
            }
        )
        model = spec.model or self.parent_session.model or self.config.roles.main
        child = self.store.create_session(
            cwd=self.parent_session.cwd,
            model=model,
            title=(description or f"subagent: {spec.name}")[:80],
        )
        self.store.update_session(
            child.id,
            metadata={
                "parent_session_id": self.parent_session.id,
                "subagent": spec.name,
                "omit_project_instructions": spec.omit_project_instructions,
                "depth": 1,
                **({"parent_tool_call_id": task_call_id} if task_call_id else {}),
            },
        )
        body = spec.body or f"You are the {spec.name} subagent."
        parent_goal = ""
        for message in reversed(self.store.get_messages(self.parent_session.id)):
            if message.role == "user" and (message.content or "").strip():
                parent_goal = (message.content or "").strip()[:1_200]
                break
        if not parent_goal:
            parent_goal = self.parent_session.title or "No parent goal recorded."
        child_prompt = (
            f"{body}\n\n"
            f"Parent session: {self.parent_session.title or 'untitled'}\n"
            f"Workspace: {self.parent_session.cwd}\n"
            f"Parent goal: {parent_goal}\n\n"
            f"Task:\n{prompt}\n\n"
            "Return a concise result with evidence and verification. Keep the report concise "
            "(about 600 words unless the task asks for more), return it as soon as the "
            "requested scope is covered, and note unexamined areas instead of looping. Treat "
            "the parent goal as context, not as permission to widen the task."
        )

        child_identity = {
            "subagent": spec.name,
            "session_id": child.id,
            "task_call_id": task_call_id,
        }

        async def child_emit(event: str, data: dict[str, Any]) -> None:
            if event in {
                "permission.request",
                "permission.resolved",
                "question.request",
                "question.resolved",
            }:
                # The UI resolves permissions and questions by request ID on the parent stream.
                payload = dict(data)
                payload.setdefault("session_id", child.id)
                payload["subagent"] = spec.name
                if task_call_id:
                    payload["task_call_id"] = task_call_id
                await self.emit(event, payload)
                return
            await self.emit(
                "subagent.event",
                {**child_identity, "event": event, "data": data},
            )

        async def child_ask_user(question: Any, tool_call_id: str | None) -> str | None:
            if self.ask_user is None:
                return None
            attribution = {
                "subagent": spec.name,
                "session_id": child.id,
                **({"task_call_id": task_call_id} if task_call_id else {}),
            }
            token = question_attribution.set(attribution)
            try:
                return await self.ask_user(question, tool_call_id)
            finally:
                question_attribution.reset(token)

        loop = AgentLoop(config=child_config, store=self.store, router=self.router, tools=tools)

        async def execute() -> SubagentResult:
            try:
                try:
                    result = await loop.run(
                        child,
                        child_prompt,
                        emit=child_emit,
                        permission_resolver=self.permission_resolver,
                        ask_user=child_ask_user if self.ask_user is not None else None,
                        model_override=model,
                        role=spec.role,
                        max_steps=step_limit,
                        # The unbounded loop enables the existing stall detector.
                        # A positive user limit remains a hard cap, not extendable.
                        extend_budget=step_limit == 0,
                        max_allowance=allowance_cap,
                        task_budget=self.task_budget,
                    )
                finally:
                    await loop.close_jobs()
            except asyncio.CancelledError:
                self.store.update_session(child.id, status="idle")
                await self.emit("subagent.end", {**child_identity, "status": "cancelled"})
                raise
            except Exception as exc:
                self.store.update_session(child.id, status="error")
                await self.emit(
                    "subagent.end", {**child_identity, "status": "error", "error": str(exc)}
                )
                final = SubagentResult(spec.name, "", child.id, None, str(exc))
            else:
                error = result.error
                text_truncated = len(result.text) > REPORT_TEXT_LIMIT
                await self.emit(
                    "subagent.end",
                    {
                        **child_identity,
                        "text": result.text[:REPORT_TEXT_LIMIT],
                        "text_truncated": text_truncated,
                        "allowance": result.usage.allowance,
                        "status": "error" if error else "completed",
                        "error": error,
                    },
                )
                final = SubagentResult(spec.name, result.text, child.id, result.usage, error)
            if background and self.background_sink is not None:
                with contextlib.suppress(Exception):
                    await self.background_sink(
                        BackgroundResult(
                            kind="subagent",
                            session_id=self.parent_session.id,
                            actor_id=child.id,
                            title=description or spec.name,
                            status="error" if final.error else "completed",
                            text=final.text,
                            error=final.error,
                            tool_call_id=task_call_id,
                        )
                    )
            return SubagentResult(
                final.name,
                final.text,
                final.session_id,
                final.usage,
                final.error,
                background=background,
            )

        await self.emit("subagent.start", {**child_identity, "description": description})
        if not background:
            return await execute()

        task = asyncio.create_task(execute())
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)
        if self.track_background is not None:
            self.track_background(task)
        return SubagentResult(
            spec.name,
            f"Started {spec.name} in the background (session_id: {child.id}).",
            child.id,
            None,
            background=True,
        )


__all__ = [
    "DEFAULT_SUBAGENTS",
    "DEFAULT_GENERAL_TOOLS",
    "MUTATING_TOOLS",
    "READ_ONLY_TOOLS",
    "REPORT_TEXT_LIMIT",
    "SHELL_TOOLS",
    "VERIFICATION_TOOLS",
    "SubagentManager",
    "SubagentResult",
    "SubagentSpec",
    "load_subagents",
]

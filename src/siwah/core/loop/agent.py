"""The agent loop: provider streaming, tools, permissions, persistence."""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ...auth import AuthError
from ...config import Config, ConfigError
from ...harness.memory import redact_secrets
from ...hooks import HookManager
from ...jobs import Job, JobManager, JobOutput
from ...mcp.client import McpManager
from ...permissions.policy import PermissionPolicy
from ...providers.base import ProviderError
from ...providers.profiles import load_profile
from ...providers.registry import ProviderRegistry, RoleRouter
from ...redaction import register_config_secrets
from ...sandbox import Sandbox
from ...tools.base import ToolContext, ToolRegistry, ToolResult
from ...tools.filestate import FileStateCache, sync_file_read_visibility
from ..background import BackgroundResult, BackgroundSink
from ..checkpoints import CheckpointManager
from ..compaction import compact_messages, is_context_length_error
from ..context import ContextManager, effective_context_window
from ..questions import AskUser
from ..storage import Session, Store
from ..subagents import SubagentManager
from ..task_budget import TaskBudget
from ..timing import timed
from ..types import (
    SUPERSEDED_TOOL_MESSAGE,
    Message,
    MessageAttachment,
    StreamOutcome,
    ToolCall,
)
from ..verify import Verifier
from ..working_memory import render_working_memory
from .compaction import CompactionTracker
from .models import EventSink, PermissionResolver, RunResult, SteeringInbox
from .progress import (
    FILE_CHANGE_TOOLS,
    FINISHED_TODO_STATUSES,
    EvidenceTracker,
    RepeatedCallTracker,
    advance_exploration,
    has_compaction_usage,
    spending_limit,
)
from .prompting import (
    pinned_system_prompt,
    record_prompt_tools,
    restored_todos_text,
    todos_text,
    trust_project_prompt,
    write_plan,
)
from .recovery import (
    allowance_stop,
    completion_nudge,
    exploration_after_step,
    finish_run_error,
    handle_stall,
    maybe_stall_nudge,
    mentions_verification_failure,
    settle_cancelled_calls,
)
from .state import (
    emit_checkpoint,
    load_todos,
    persist_file_states,
    persist_todos,
    persist_working_memory,
    runtime_notice,
    session_hooks,
    sync_todos,
    todos_payload,
)
from .streaming import fast_compactor, provider_event_emit, timed_stream
from .tool_calls import LoopToolContext, ToolCallExecutor

_MEMORY_CUE = re.compile(
    r"(?:\b(?:ingat|inget|remember|prefer|lebih suka|kebiasaan|convention)\b|"
    r"\b(?:always|selalu)\s+(?:use|pakai|gunakan|do|lakukan|ikuti|run|jalankan|commit|write|tulis)\b|"
    r"\bnever\s+(?:use|pakai|gunakan|do|lakukan|commit|write|tulis)\b|"
    r"\bjangan pernah\b)",
    re.IGNORECASE,
)


class AgentLoop:
    def __init__(
        self,
        *,
        config: Config,
        store: Store,
        router: RoleRouter,
        tools: ToolRegistry,
        backend: Any = None,
    ) -> None:
        self.config = config
        register_config_secrets(config)
        self.store = store
        self.router = router
        self.tools = tools
        self.backend = backend
        self._job_managers: dict[str, JobManager] = {}
        self._mcp_manager = McpManager.load()
        self._policies: dict[str, PermissionPolicy] = {}
        self._loaded_extensions: set[str] = set()

    async def _load_extension_tools(self, emit: EventSink) -> None:
        from ...extensions import ExtensionError, list_extension_tools, list_extensions
        from ...redaction import redact_secrets
        from ...tools.extension import ExtensionTool, extension_tool_name

        for info in list_extensions():
            if info.error or not info.enabled or info.manifest is None:
                continue
            if info.name in self._loaded_extensions:
                continue
            manifest = info.manifest
            if (
                "tools.list" not in manifest.capabilities
                or "tools.call" not in manifest.capabilities
            ):
                self._loaded_extensions.add(info.name)
                continue
            try:
                specs = await list_extension_tools(info.name)
            except ExtensionError as exc:
                self._loaded_extensions.add(info.name)
                await emit(
                    "extension.error",
                    {"name": info.name, "error": redact_secrets(str(exc))},
                )
                continue
            self._loaded_extensions.add(info.name)
            for spec in specs:
                name = extension_tool_name(info.name, str(spec["name"]))
                self.tools.register(
                    ExtensionTool(
                        name,
                        info.name,
                        str(spec["name"]),
                        spec,
                        timeout_s=manifest.timeout_s,
                    )
                )

    async def close_jobs(self) -> None:
        for manager in self._job_managers.values():
            await manager.close()
        self._job_managers.clear()
        await self._mcp_manager.close()

    def job_manager(self, session_id: str) -> JobManager | None:
        return self._job_managers.get(session_id)

    async def mcp_status(self, *, refresh: bool = True) -> list[dict[str, Any]]:
        return await self._mcp_manager.status(refresh=refresh)

    async def restart_mcp(self, name: str) -> dict[str, Any]:
        return await self._mcp_manager.restart(name)

    def _profile(self, model_ref: str | None):
        if not model_ref or "/" not in model_ref:
            return None
        provider, _, model = model_ref.partition("/")
        try:
            return load_profile(provider, model)
        except (OSError, ValueError):
            return None

    def _needs_verifier(self) -> bool:
        return self.config.verify.auto or self.tools.get("verify") is not None

    def _should_handle_verify_failure(self, context: LoopToolContext) -> bool:
        return self.config.verify.auto and context.verify_failed

    def _should_handle_pre_existing(self, context: LoopToolContext, final_text: str) -> bool:
        return (
            self.config.verify.auto
            and context.verify_pre_existing
            and not context.verify_pre_existing_nudged
            and not mentions_verification_failure(final_text)
        )

    def _context_window(self, model_ref: str | None) -> int | None:
        if not model_ref:
            return None
        provider, _, model = model_ref.partition("/")
        if isinstance(self.router.registry, ProviderRegistry):
            catalog_model = self.router.registry.cached_model(provider, model)
            if catalog_model and catalog_model.context_window:
                return catalog_model.context_window
        profile = self._profile(model_ref)
        return profile.context_window if profile else None

    def _context_limit(self, model_ref: str | None, override: str | None) -> int | None:
        window = self._context_window(override or model_ref)
        return effective_context_window(window, self.config.context.max_context_tokens)

    def _replays_reasoning(self, model_ref: str | None, override: str | None = None) -> bool:
        ref = override or model_ref
        if not ref or "/" not in ref:
            return False
        provider, _, _ = ref.partition("/")
        preset = self.config.providers.get(provider)
        return bool(preset and preset.api == "openai_chat" and preset.replay_reasoning)

    async def _warm_catalog(self, model_ref: str | None) -> None:
        """Best-effort catalog load so context limits work in non-interactive runs."""
        if not model_ref:
            return
        provider, _, model = model_ref.partition("/")
        if not provider or not model:
            return
        registry = self.router.registry
        if not isinstance(registry, ProviderRegistry):
            return
        if registry.cached_model(provider, model) is not None:
            return
        preset = self.config.providers.get(provider)
        if preset is None or not preset.models_url:
            return
        try:
            await registry.list_models(provider)
        except (AuthError, ConfigError, ProviderError, NotImplementedError, OSError, ValueError):
            return

    async def _emit_context(
        self,
        emit: EventSink,
        model_ref: str | None,
        tokens: int,
        *,
        estimated: bool,
        pruned: int = 0,
        compacted: bool = False,
        override: str | None = None,
    ) -> None:
        if not tokens:
            return
        window = self._context_limit(model_ref, override)
        await emit(
            "context",
            {
                "tokens": tokens,
                "percent": round(min(100.0, tokens / window * 100), 2) if window else None,
                "context_window": window,
                "estimated": estimated,
                "pruned": pruned,
                "compacted": compacted,
            },
        )

    def _tool_specs(self, mode: str, ask_user: AskUser | None):
        specs = self.tools.specs()
        if ask_user is None:
            specs = [spec for spec in specs if spec.name != "ask_user"]
        if mode == "plan":
            return [
                spec
                for spec in specs
                if (tool := self.tools.get(spec.name)) is not None and tool.plan_mode
            ]
        return specs

    async def run(
        self,
        session: Session,
        prompt: str,
        *,
        emit: EventSink,
        permission_resolver: PermissionResolver | None = None,
        ask_user: AskUser | None = None,
        background_sink: BackgroundSink | None = None,
        track_background: Callable[[asyncio.Task[Any]], None] | None = None,
        track_child: Callable[[str, asyncio.Task[Any]], None] | None = None,
        job_output: JobOutput | None = None,
        model_override: str | None = None,
        role: str = "main",
        max_steps: int | None = None,
        effort: str | None = None,
        extend_budget: bool = False,
        attachments: list[MessageAttachment] | None = None,
        max_allowance: float | None = None,
        task_budget: TaskBudget | None = None,
        take_steering: SteeringInbox | None = None,
        steering_waiting: Callable[[], bool] | None = None,
        continuation: bool = False,
    ) -> RunResult:
        allowance_exhausted = spending_limit(self.store, session.id, max_allowance, task_budget)

        workspace = Path(session.cwd).resolve()
        policy = self._policies.get(session.id)
        if (
            policy is None
            or policy.workspace != workspace
            or policy.config != self.config.permissions
        ):
            policy = PermissionPolicy(workspace, self.config.permissions)
            self._policies[session.id] = policy
        if policy.is_secret(workspace):
            message = (
                "Choose a workspace outside Siwah's private runtime and credential directories."
            )
            self.store.update_session(session.id, status="idle")
            await emit(
                "error", {"code": "private_workspace", "message": message, "retryable": False}
            )
            await emit("run.end", {"reason": "error", "error": message})
            return RunResult(session_id=session.id, error=message)
        memory_cue = bool(_MEMORY_CUE.search(prompt))
        model_ref = model_override or session.model or self.config.roles.main
        session_effort = session.metadata.get("effort") if session.metadata else None
        effort = (
            effort
            or (session_effort if isinstance(session_effort, str) else None)
            or (self.config.agent.effort)
        )
        profile = self._profile(model_ref)
        await self._warm_catalog(model_ref)
        await self._load_extension_tools(emit)
        context = LoopToolContext(
            workspace=workspace,
            policy=policy,
            session_id=session.id,
            agent_config=self.config.agent,
            ask_user=ask_user,
            store=self.store,
            edit_format=profile.edit_format if profile else "search_replace",
            emit=emit,
            permission_resolver=permission_resolver,
            web_config=self.config.web,
            backend=self.backend,
            tool_registry=self.tools,
        )
        restored_todos = load_todos(self.store, session)
        context.todos = restored_todos
        if self.config.subagents.enabled:
            context.subagent_manager = SubagentManager(
                config=self.config,
                store=self.store,
                router=self.router,
                tools=self.tools.tools(),
                parent_session=session,
                emit=emit,
                permission_resolver=permission_resolver,
                ask_user=ask_user,
                background_sink=background_sink,
                track_background=track_background,
                track_child=track_child,
                task_budget=task_budget,
            )
        job_manager = self._job_managers.get(session.id)
        if job_manager is None:
            job_manager = JobManager(self.config.jobs, cwd=workspace, emit=emit)
            self._job_managers[session.id] = job_manager

        async def on_job_complete(job: Job) -> None:
            if background_sink is None:
                return
            text = "".join(job.output)[-4_000:]
            await background_sink(
                BackgroundResult(
                    kind="job",
                    session_id=session.id,
                    actor_id=job.id,
                    title=job.command,
                    status=job.status,
                    text=text,
                    error=(
                        f"Command exited with status {job.returncode}"
                        if job.status == "failed"
                        else None
                    ),
                    tool_call_id=job.tool_call_id,
                    returncode=job.returncode,
                )
            )

        job_manager.on_complete = on_job_complete
        job_manager.on_output = job_output
        context.jobs = job_manager
        context.hooks = HookManager.load()
        context.mcp = self._mcp_manager
        context.router = self.router
        if self.config.sandbox.enabled:
            context.sandbox = Sandbox(self.config.sandbox, cwd=workspace)

        checkpointer: CheckpointManager | None = None
        if self.config.checkpoints.enabled:
            candidate = CheckpointManager(workspace, session.id, store=self.store)
            if await asyncio.to_thread(candidate.ensure):
                checkpointer = candidate
                context.checkpointer = candidate
        verifier: Verifier | None = None
        if self._needs_verifier():
            verifier = Verifier(
                workspace,
                self.config.verify,
                authorize=context.authorize,
                sandbox=context.sandbox,
            )
            context.verifier = verifier
        context_manager = ContextManager(self.config.context)
        current = self.store.get_session(session.id)
        metadata = dict(current.metadata) if current else {}
        metadata.pop("last_run_error", None)
        context.file_states = FileStateCache.load(metadata.get("file_states"))
        self.store.update_session(session.id, status="running", metadata=metadata)
        await emit("status", {"state": "running"})
        if restored_todos:
            await emit("todo.update", {"items": todos_payload(restored_todos)})

        user_message_id = None
        if not continuation:
            user_message_id = f"msg_{uuid.uuid4().hex}"
            user_message = Message(role="user", content=prompt, attachments=attachments or [])
            self.store.append_message(session.id, user_message, message_id=user_message_id)
            self.store.append_trajectory(
                session.id,
                {
                    "type": "user",
                    "message_id": user_message_id,
                    "content": prompt,
                    "attachments": [item.mime for item in (attachments or [])],
                },
            )
            await emit(
                "message.start",
                {"message_id": user_message_id, "role": "user"},
            )
            await emit(
                "message.end",
                {"message_id": user_message_id, "finish_reason": "user"},
            )

        if checkpointer is not None:
            initial = await timed(
                "checkpoint", asyncio.to_thread(checkpointer.initial, user_message_id)
            )
            if initial:
                await emit_checkpoint(self.store, initial, emit)

        messages = [
            Message(
                role="system",
                content=pinned_system_prompt(
                    self.store,
                    session,
                    workspace,
                    model_ref,
                    profile.edit_format if profile else None,
                    trust_project_prompt=trust_project_prompt(),
                ),
            )
        ]
        messages.extend(self.store.get_context_messages(session.id))
        if context.hooks is not None:
            session_hook = await timed(
                "hook",
                context.hooks.run(
                    "SessionStart",
                    {"session_id": session.id, "cwd": str(workspace), "model": model_ref},
                ),
            )
            if session_hook.context:
                messages.append(Message(role="system", content=session_hook.context))
        stored_memory = metadata.get("working_memory")
        if isinstance(stored_memory, dict):
            rendered_memory = render_working_memory(stored_memory)
            if rendered_memory:
                await runtime_notice(
                    self.store,
                    session,
                    messages,
                    emit,
                    kind="working_memory",
                    content=rendered_memory,
                )
        if restored_todos:
            await runtime_notice(
                self.store,
                session,
                messages,
                emit,
                kind="restored_todos",
                content=restored_todos_text(restored_todos),
            )
        sync_file_read_visibility(messages, context.file_states)

        async def apply_steering(notes: list[tuple[str, str]]) -> None:
            nonlocal memory_cue
            for message_id, content in notes:
                safe_content = redact_secrets(content)
                message = Message(role="user", content=content)
                self.store.append_message(session.id, message, message_id=message_id)
                self.store.append_trajectory(
                    session.id,
                    {
                        "type": "user",
                        "message_id": message_id,
                        "content": safe_content,
                        "delivery": "steering",
                    },
                )
                messages.append(message)
                memory_cue = memory_cue or bool(_MEMORY_CUE.search(content))
                await emit("steering.applied", {"message_id": message_id, "content": safe_content})

        tools = self._tool_specs(session.mode, ask_user)
        context.tool_names = [spec.name for spec in tools]
        record_prompt_tools(self.store, session, tools)
        steps = 0
        final_text = ""
        pending_calls: list[ToolCall] = []
        pending_assistant_id: str | None = None
        limit = (
            max_steps
            if max_steps is not None
            # getattr keeps an older daemon/config snapshot compatible with
            # this loop module during a partial preview upgrade.
            else (
                int(getattr(self.config.agent, "interactive_max_steps", 0) or 0)
                if extend_budget
                else self.config.agent.max_steps
            )
        )
        limit = limit if limit > 0 else None
        extension = max(1, self.config.agent.step_extension)
        ceiling = max(limit or 0, self.config.agent.max_steps_ceiling)
        successful_steps: deque[bool] = deque(maxlen=extension)
        signature_window: deque[str] = deque(maxlen=extension)
        window_has_file_change = False
        unproductive_steps = 0
        repeat_tracker = RepeatedCallTracker()
        completion_nudges = 0
        stall_nudges = 0
        stall_limit = max(1, self.config.agent.stall_limit)
        stall_nudge_at = max(2, stall_limit // 2)
        exploration_nudge_first = max(10, stall_limit + 2)
        exploration_nudge_second = max(exploration_nudge_first + 10, stall_limit * 2 + 4)
        exploration_steps = 0
        exploration_nudge_stage = 0
        repeated_inspections = 0
        seen_inspection_paths: set[str] = set()
        evidence_tracker = EvidenceTracker()
        reactive_compaction_attempted = False
        consecutive_provider_failures = 0
        escalated = False
        context_notices: set[int] = set()
        include_reasoning = self._replays_reasoning(model_ref, model_override)
        executor = ToolCallExecutor(
            config=self.config,
            store=self.store,
            tools=self.tools,
            session=session,
            context=context,
            messages=messages,
            emit=emit,
            permission_resolver=permission_resolver,
        )
        compaction_tracker = CompactionTracker(
            agent=self,
            session=session,
            context=context,
            context_manager=context_manager,
            emit=emit,
            tools=tools,
            model_ref=model_ref,
            task_budget=task_budget,
            include_reasoning=include_reasoning,
        )

        try:
            while True:
                if allowance_exhausted():
                    return await allowance_stop(
                        self, session, context, steps, emit, task_budget=task_budget
                    )
                if limit is not None and steps >= limit:
                    min_unique = max(1, min(extension, 50) // 5)
                    productive_window = window_has_file_change or (
                        len(set(signature_window)) >= min_unique
                    )
                    if (
                        extend_budget
                        and limit < ceiling
                        and any(successful_steps)
                        and productive_window
                    ):
                        previous_limit = limit
                        limit = min(ceiling, limit + extension)
                        successful_steps.clear()
                        signature_window.clear()
                        window_has_file_change = False
                        await emit(
                            "budget.extended",
                            {
                                "previous_limit": previous_limit,
                                "new_limit": limit,
                                "ceiling": ceiling,
                                "steps": steps,
                            },
                        )
                        continue
                    break
                notes = take_steering() if take_steering else []
                if notes:
                    await apply_steering(notes)
                    unproductive_steps = 0
                    repeat_tracker.reset()
                    evidence_tracker.reset()
                steps += 1
                step_id = f"step_{steps}"
                context_window = self._context_limit(model_ref, model_override)
                pruned = context_manager.prune(messages, context_window=context_window)
                sync_file_read_visibility(messages, context.file_states)
                state = context_manager.state(
                    messages,
                    system_prompt=messages[0].content or "",
                    tools=tools,
                    context_window=context_window,
                    pruned=pruned,
                    include_reasoning=include_reasoning,
                )
                if compaction_tracker.can_auto_compact(state.tokens, context_window):
                    compacted = await compaction_tracker.compact(
                        messages,
                        before_tokens=state.tokens,
                        context_window=context_window,
                        pruned=pruned,
                    )
                    if compacted is not None:
                        messages, state = compacted
                        executor.messages = messages
                evidence_tracker.set_live_tool_ids(messages)
                if allowance_exhausted():
                    return await allowance_stop(
                        self, session, context, steps, emit, task_budget=task_budget
                    )
                context_notice = self._context_notice_content(state.percent, context_notices)
                if context_notice is not None:
                    await runtime_notice(
                        self.store,
                        session,
                        messages,
                        emit,
                        kind="context_threshold",
                        content=context_notice,
                    )

                assistant_id = f"msg_{uuid.uuid4().hex}"
                await emit(
                    "message.start",
                    {"message_id": assistant_id, "role": "assistant", "step_id": step_id},
                )
                provider_emit = provider_event_emit(
                    emit, assistant_id=assistant_id, step_id=step_id, task_budget=task_budget
                )

                outcome: StreamOutcome | None = None
                latency_ms = 0.0
                while outcome is None:
                    try:
                        outcome, latency_ms = await timed_stream(
                            self.router,
                            role,
                            messages=messages,
                            tools=tools,
                            session_id=session.id,
                            emit=provider_emit,
                            model_override=model_override,
                            temperature=0.0,
                            effort=effort,
                            task_budget=task_budget,
                        )
                    except ProviderError as exc:
                        message = redact_secrets(str(exc))
                        if (
                            not reactive_compaction_attempted
                            and compaction_tracker.can_attempt_reactive
                            and is_context_length_error(exc)
                        ):
                            reactive_compaction_attempted = True
                            compacted = await compaction_tracker.compact(
                                messages,
                                before_tokens=state.tokens,
                                context_window=context_window,
                                pruned=pruned,
                            )
                            if compacted is not None:
                                messages, state = compacted
                                executor.messages = messages
                                await runtime_notice(
                                    self.store,
                                    session,
                                    messages,
                                    emit,
                                    kind="reactive_compaction",
                                    content=(
                                        "[runtime notice] The provider rejected the request "
                                        "because the context was too long. The transcript was "
                                        "compacted; retrying the request once."
                                    ),
                                )
                                continue
                        consecutive_provider_failures += 1
                        escalation = self.config.escalation
                        current_model = model_override or session.model or self.config.roles.main
                        if (
                            escalation.enabled
                            and not escalated
                            and escalation.model
                            and escalation.model != current_model
                            and consecutive_provider_failures >= escalation.after_failures
                        ):
                            escalated = True
                            consecutive_provider_failures = 0
                            model_override = escalation.model
                            await emit(
                                "escalation",
                                {
                                    "from": current_model,
                                    "to": escalation.model,
                                    "reason": exc.code,
                                    "failures": escalation.after_failures,
                                },
                            )
                            break
                        await emit(
                            "error",
                            {
                                "code": exc.code,
                                "message": message,
                                "retryable": exc.retryable,
                                "details": {"status": exc.status},
                            },
                        )
                        await session_hooks(context, "SessionEnd", "error")
                        await session_hooks(context, "Stop", "error")
                        self._remember_error(
                            session.id,
                            exc.code or "provider_error",
                            message,
                            retryable=exc.retryable,
                            steps=steps,
                        )
                        self.store.update_session(session.id, status="error")
                        await sync_todos(self.store, session, context, emit)
                        await persist_file_states(self.store, session, context)
                        await emit("run.end", {"reason": "error", "error": message})
                        return RunResult(
                            session_id=session.id,
                            text=final_text,
                            steps=steps,
                            usage=self.store.usage_totals(session.id),
                            error=message,
                        )
                if outcome is None:
                    continue

                consecutive_provider_failures = 0
                # Provider call ids are untrusted and only provider-local.
                # Allocate durable, filesystem-safe identities before any event,
                # persistence, tool execution, or output offload uses them.
                outcome = outcome.model_copy(
                    update={
                        "tool_calls": [
                            call.model_copy(update={"id": f"call_{uuid.uuid4().hex}"})
                            for call in outcome.tool_calls
                        ]
                    }
                )
                self.store.update_session(session.id, model=f"{outcome.provider}/{outcome.model}")
                assistant_message = Message(
                    role="assistant",
                    content=outcome.text or None,
                    reasoning=outcome.reasoning or None,
                    tool_calls=outcome.tool_calls,
                    provider_items=outcome.provider_items,
                )
                self.store.append_message(session.id, assistant_message, message_id=assistant_id)
                # A cancellation between this append and the tool result append
                # would leave a dangling tool_calls message that every
                # OpenAI-compatible provider rejects on the next turn.
                pending_calls = list(outcome.tool_calls)
                pending_assistant_id = assistant_id
                self.store.record_usage(
                    session_id=session.id,
                    step_id=step_id,
                    provider=outcome.provider,
                    model=outcome.model,
                    usage=outcome.usage,
                )
                resolved_model = f"{outcome.provider}/{outcome.model}"
                context_window_now = self._context_limit(resolved_model, model_override)
                if outcome.usage.input_tokens > 0:
                    context_tokens = outcome.usage.input_tokens
                    context_estimated = False
                else:
                    context_tokens = state.tokens
                    context_estimated = True
                await self._emit_context(
                    emit,
                    resolved_model,
                    context_tokens,
                    estimated=context_estimated,
                    pruned=state.pruned,
                    compacted=state.compacted,
                    override=model_override,
                )
                context.context_tokens = context_tokens
                context.context_percent = (
                    round(min(100.0, context_tokens / context_window_now * 100.0), 2)
                    if context_window_now
                    else None
                )
                context.context_window = context_window_now
                context.allowance = self.store.usage_totals(session.id).allowance
                context.step = steps
                if self.config.trace.enabled:
                    self.store.record_trace(
                        session_id=session.id,
                        step_id=step_id,
                        provider=outcome.provider,
                        model=outcome.model,
                        latency_ms=latency_ms,
                        usage=outcome.usage,
                        tool_names=[call.name for call in outcome.tool_calls],
                        max_events=self.config.trace.max_events,
                    )
                self.store.append_trajectory(
                    session.id,
                    {
                        "type": "assistant",
                        "message_id": assistant_id,
                        "step_id": step_id,
                        "text": outcome.text,
                        "tool_calls": [call.model_dump() for call in outcome.tool_calls],
                        "usage": outcome.usage.model_dump(mode="json"),
                        "finish_reason": outcome.finish_reason,
                    },
                )
                await emit(
                    "message.end",
                    {
                        "message_id": assistant_id,
                        "step_id": step_id,
                        "finish_reason": outcome.finish_reason,
                    },
                )
                await emit(
                    "usage",
                    {
                        "step_id": step_id,
                        "model": f"{outcome.provider}/{outcome.model}",
                        **outcome.usage.model_dump(mode="json", exclude={"raw"}),
                        "session_allowance": self.store.usage_totals(session.id).allowance,
                    },
                )
                messages.append(assistant_message)
                final_text = outcome.text or final_text
                if allowance_exhausted():
                    return await allowance_stop(
                        self,
                        session,
                        context,
                        steps,
                        emit,
                        pending_calls=outcome.tool_calls,
                        assistant_message_id=assistant_id,
                        task_budget=task_budget,
                    )

                waiting = steering_waiting() if steering_waiting is not None else False
                notes = take_steering() if steering_waiting is None and take_steering else []
                if waiting or notes:
                    # Complete the provider's tool-call protocol without dispatching
                    # calls proposed before the correction arrived.
                    for call in outcome.tool_calls:
                        await executor.record_tool_call(
                            call,
                            ToolResult.failure(SUPERSEDED_TOOL_MESSAGE),
                            0.0,
                            assistant_id,
                            skipped=True,
                        )
                    pending_calls = []
                    pending_assistant_id = None
                    if notes:
                        await apply_steering(notes)
                    unproductive_steps = 0
                    repeat_tracker.reset()
                    evidence_tracker.reset()
                    continue

                if not outcome.tool_calls:
                    if session.mode == "plan":
                        plan_path = write_plan(workspace, final_text)
                        current = self.store.get_session(session.id)
                        metadata = dict(current.metadata) if current else {}
                        metadata["plan_path"] = str(plan_path)
                        metadata["plan_updated_at"] = datetime.now(UTC).isoformat()
                        self.store.update_session(session.id, metadata=metadata)
                        await emit(
                            "plan",
                            {
                                "path": str(plan_path),
                                "content": final_text[:8000],
                            },
                        )
                        return await self._complete(
                            session,
                            context,
                            final_text,
                            steps,
                            emit,
                            prompt=prompt,
                            messages=messages,
                        )

                    if self._should_handle_verify_failure(context):
                        if context.verify_repair_attempts < self.config.verify.max_repair_steps:
                            context.verify_repair_attempts += 1
                            await runtime_notice(
                                self.store,
                                session,
                                messages,
                                emit,
                                kind="verifier_repair",
                                content=(
                                    "The verifier found a regression or could not finish a check. "
                                    "Fix regressions and rerun the affected verification. "
                                    "Report checks that could not run as unverified. "
                                    "Do not claim that verification passed.\n\n"
                                    + (
                                        redact_secrets(context.verify_report.summary)
                                        if context.verify_report
                                        else ""
                                    )
                                ),
                                event_type="verifier",
                                event_data={
                                    "status": "retry",
                                    "attempt": context.verify_repair_attempts,
                                    "summary": (
                                        redact_secrets(context.verify_report.summary)
                                        if context.verify_report
                                        else ""
                                    ),
                                },
                            )
                            continue
                        else:
                            summary = (
                                redact_secrets(context.verify_report.summary)
                                if context.verify_report
                                else ""
                            )
                            self._remember_error(
                                session.id,
                                "verification_failed",
                                summary
                                or "The verifier is still failing; the run did not claim success",
                                steps=steps,
                            )
                            await persist_file_states(self.store, session, context)
                            self.store.update_session(session.id, status="error")
                            await emit(
                                "error",
                                {
                                    "code": "verification_failed",
                                    "message": (
                                        "The verifier is still failing; the run did not claim "
                                        "success"
                                    ),
                                    "retryable": False,
                                    "details": {"summary": summary[:4000]},
                                },
                            )
                            await emit(
                                "run.end",
                                {
                                    "reason": "verification_failed",
                                    "error": "verification_failed",
                                },
                            )
                            return RunResult(
                                session_id=session.id,
                                text=final_text,
                                steps=steps,
                                usage=self.store.usage_totals(session.id),
                                error="verification_failed",
                            )

                    if self._should_handle_pre_existing(context, final_text):
                        context.verify_pre_existing_nudged = True
                        summary = (
                            redact_secrets(context.verify_report.summary)
                            if context.verify_report
                            else ""
                        )
                        await runtime_notice(
                            self.store,
                            session,
                            messages,
                            emit,
                            kind="verifier_pre_existing",
                            content=(
                                "The verifier still reports checks that failed before "
                                "your edits. Do not claim that verification passed. Name "
                                "the failing checks and state that they are pre-existing "
                                "or unverified, then finish.\n\n" + summary
                            ),
                            event_type="verifier",
                            event_data={
                                "status": "retry",
                                "attempt": 1,
                                "summary": summary,
                            },
                        )
                        continue

                    nudge = completion_nudge(
                        context=context,
                        current_text=outcome.text or "",
                        memory_cue=memory_cue,
                        tools=self.tools,
                    )
                    min_unique = max(1, min(extension, 50) // 5)
                    can_extend = (
                        limit is not None
                        and extend_budget
                        and limit < ceiling
                        and any(successful_steps)
                        and (window_has_file_change or len(set(signature_window)) >= min_unique)
                    )
                    can_continue = limit is None or steps < limit or can_extend
                    if (
                        nudge is not None
                        and can_continue
                        and completion_nudges < max(0, self.config.agent.max_completion_nudges)
                    ):
                        message, reason = nudge
                        completion_nudges += 1
                        unfinished = [
                            item.id
                            for item in context.todos
                            if item.status not in FINISHED_TODO_STATUSES
                        ]
                        await runtime_notice(
                            self.store,
                            session,
                            messages,
                            emit,
                            kind="completion",
                            content=message,
                            event_type="completion.check",
                            event_data={
                                "status": "retry",
                                "reason": reason,
                                "attempt": completion_nudges,
                                "unfinished": unfinished,
                                "steps": steps,
                            },
                        )
                        continue

                    unfinished = [
                        item.id
                        for item in context.todos
                        if item.status not in FINISHED_TODO_STATUSES
                    ]
                    if unfinished:
                        await emit(
                            "completion.check",
                            {"status": "unfinished", "unfinished": unfinished},
                        )
                    return await self._complete(
                        session,
                        context,
                        final_text,
                        steps,
                        emit,
                        prompt=prompt,
                        messages=messages,
                    )

                step_signature = "|".join(
                    f"{call.name}:{json.dumps(call.arguments, sort_keys=True, default=str)}"
                    for call in outcome.tool_calls
                )
                results = await executor.run_batch(
                    outcome.tool_calls,
                    assistant_id,
                    steering_waiting,
                    task_budget=task_budget,
                    transform_result=evidence_tracker.deduplicate,
                )
                pending_calls = []
                pending_assistant_id = None
                step_succeeded = any(result.ok for result in results)
                step_changed_files = any(
                    (result.ok and call.name in FILE_CHANGE_TOOLS)
                    or (call.name == "task" and (result.data or {}).get("writable"))
                    for call, result in zip(outcome.tool_calls, results, strict=True)
                )
                call_signature = repeat_tracker.signature(
                    outcome.tool_calls,
                    step_signature,
                    results,
                    extend_budget=extend_budget,
                    tools=self.tools,
                )
                repeated_calls = repeat_tracker.repeated(
                    call_signature, step_succeeded=step_succeeded
                )
                if step_changed_files:
                    repeat_tracker.reset()
                    repeated_calls = False
                new_evidence = evidence_tracker.step_progress(
                    outcome.tool_calls,
                    results,
                    step_succeeded=step_succeeded,
                    step_changed_files=step_changed_files,
                )
                made_progress = step_succeeded and not repeated_calls and new_evidence
                successful_steps.append(made_progress)
                signature_window.append(step_signature)
                window_has_file_change = window_has_file_change or step_changed_files
                unproductive_steps = 0 if made_progress else unproductive_steps + 1
                exploration_steps, exploration_nudge_stage, repeated_inspections = (
                    advance_exploration(
                        changed=step_changed_files,
                        calls=outcome.tool_calls,
                        steps=exploration_steps,
                        stage=exploration_nudge_stage,
                        repeats=repeated_inspections,
                        seen=seen_inspection_paths,
                    )
                )
                await persist_todos(self.store, session, context)
                await persist_file_states(self.store, session, context)
                await persist_working_memory(
                    self.store, session, context, prompt=prompt, messages=messages
                )

                if steering_waiting is not None and steering_waiting():
                    unproductive_steps = 0
                    exploration_steps = 0
                    exploration_nudge_stage = 0
                    repeated_inspections = 0
                    seen_inspection_paths.clear()
                    repeat_tracker.reset()
                    evidence_tracker.reset()

                stall_result = await handle_stall(
                    self,
                    session,
                    context,
                    emit,
                    messages=messages,
                    enabled=extend_budget,
                    steps=steps,
                    unproductive_steps=unproductive_steps,
                    stall_limit=stall_limit,
                    final_text=final_text,
                    role=role,
                    model_override=model_override,
                    effort=effort,
                    prompt=prompt,
                    task_budget=task_budget,
                    can_finalize=evidence_tracker.has_evidence,
                )
                if stall_result is not None:
                    return stall_result

                exploration_nudge_stage = await exploration_after_step(
                    self,
                    session,
                    messages,
                    emit,
                    enabled=extend_budget,
                    changed=step_changed_files,
                    steps=steps,
                    exploration_steps=exploration_steps,
                    repeated_inspections=repeated_inspections,
                    stage=exploration_nudge_stage,
                    first=exploration_nudge_first,
                    second=exploration_nudge_second,
                )

                stall_nudges = await maybe_stall_nudge(
                    self,
                    session,
                    messages,
                    emit,
                    enabled=extend_budget,
                    unproductive_steps=unproductive_steps,
                    stall_nudge_at=stall_nudge_at,
                    stall_nudges=stall_nudges,
                    steps=steps,
                )

            await sync_todos(self.store, session, context, emit)
            await persist_file_states(self.store, session, context)
            await session_hooks(context, "SessionEnd", "max_steps")
            await session_hooks(context, "Stop", "max_steps")
            self.store.update_session(session.id, status="idle")
            await emit(
                "error",
                {
                    "code": "max_steps",
                    "message": (
                        f"Step limit reached ({steps} steps). The run did not finish; "
                        "continue with another message or raise the applicable budget "
                        "(agent.max_steps, agent.interactive_max_steps, or --max-steps)."
                    ),
                    "retryable": False,
                    "details": {"steps": steps, "limit": limit},
                },
            )
            await emit("run.end", {"reason": "max_steps"})
            return RunResult(
                session_id=session.id,
                text=final_text,
                steps=steps,
                usage=self.store.usage_totals(session.id),
                error="max_steps",
            )
        except asyncio.CancelledError:
            await settle_cancelled_calls(executor, pending_calls, pending_assistant_id)
            self.store.update_session(session.id, status="idle")
            await sync_todos(self.store, session, context, emit)
            await persist_file_states(self.store, session, context)
            self.store.append_trajectory(session.id, {"type": "cancelled"})
            await emit("run.end", {"reason": "aborted"})
            await session_hooks(context, "SessionEnd", "aborted")
            await session_hooks(context, "Stop", "aborted")
            raise
        except Exception as exc:  # keep the session consistent on unexpected errors
            return await finish_run_error(
                self, session, context, steps, emit, exc, final_text, task_budget
            )

    def _remember_error(
        self,
        session_id: str,
        code: str,
        message: str,
        *,
        retryable: bool = False,
        steps: int = 0,
    ) -> None:
        current = self.store.get_session(session_id)
        metadata = dict(current.metadata) if current else {}
        clean = redact_secrets(str(message))[:2000]
        metadata["last_run_error"] = {
            "code": code,
            "message": clean,
            "retryable": bool(retryable),
            "steps": steps,
            "at": datetime.now(UTC).isoformat(),
        }
        self.store.update_session(session_id, metadata=metadata)
        self.store.append_trajectory(
            session_id,
            {
                "type": "error",
                "code": code,
                "message": clean,
                "retryable": bool(retryable),
                "steps": steps,
            },
        )

    async def _complete(
        self,
        session: Session,
        context: ToolContext,
        final_text: str,
        steps: int,
        emit: EventSink,
        *,
        prompt: str | None = None,
        messages: list[Message] | None = None,
    ) -> RunResult:
        if isinstance(context.hooks, HookManager) and any(
            hook.event in {"SessionEnd", "Stop"} for hook in context.hooks.hooks
        ):
            await emit("status", {"state": "running", "phase": "finishing_hooks"})
        await session_hooks(context, "SessionEnd", "completed")
        await session_hooks(context, "Stop", "completed")
        self.store.update_session(session.id, status="idle")
        # Do not silently promote an item still marked in_progress. Unfinished
        # work must remain visible in the todo list for the next turn.
        await sync_todos(self.store, session, context, emit)
        await persist_file_states(self.store, session, context)
        await persist_working_memory(self.store, session, context, prompt=prompt, messages=messages)
        await emit("status", {"state": "idle"})
        await emit("run.end", {"reason": "completed"})
        return RunResult(
            session_id=session.id,
            text=final_text,
            steps=steps,
            usage=self.store.usage_totals(session.id),
        )

    async def _compact(
        self,
        session: Session,
        messages: list[Message],
        context: ToolContext,
        context_manager: ContextManager,
        emit: EventSink,
        *,
        model_ref: str | None,
        task_budget: TaskBudget | None = None,
    ) -> list[Message]:
        current = self.store.get_session(session.id)
        previous = ""
        if current is not None:
            previous = str((current.metadata or {}).get("context_summary") or "").strip()
        todo_text = todos_text(context.todos)
        working_memory_data = await persist_working_memory(
            self.store, session, context, messages=messages
        )
        working_memory = render_working_memory(working_memory_data)
        verification_text = context.verify_report.summary if context.verify_report else ""
        fast_stream = (
            fast_compactor(self.router, session_id=session.id, task_budget=task_budget)
            if self.config.roles.fast
            else None
        )
        result = await compact_messages(
            messages=messages[1:],
            todo_text=todo_text,
            previous_summary=previous,
            working_memory=working_memory,
            max_chars=self.config.context.summary_max_chars,
            working_memory_data=working_memory_data,
            verification_text=verification_text,
            fast_stream=fast_stream,
        )
        summary = result.summary
        through = self.store.max_message_seq(session.id)
        self.store.set_context_summary(session.id, summary, through)
        system_message = messages[0]
        compacted = context_manager.apply_summary(messages[1:], summary)
        merged = [system_message, *compacted]
        await emit(
            "context.compact",
            {
                "through_seq": through,
                "summary": summary[:4000],
                "source": result.source,
                "missing_sections": result.missing_sections,
                "tokens": context_manager.state(
                    merged,
                    system_prompt=system_message.content or "",
                    tools=[],
                    context_window=None,
                ).tokens,
            },
        )
        usage = result.usage
        if has_compaction_usage(usage):
            self.store.record_usage(
                session_id=session.id,
                step_id="compact",
                provider=None,
                model=model_ref,
                usage=usage,
            )
            await emit(
                "usage",
                {
                    "step_id": "compact",
                    "model": model_ref,
                    **usage.model_dump(mode="json", exclude={"raw"}),
                    "session_allowance": self.store.usage_totals(session.id).allowance,
                },
            )
        return merged

    def _context_notice_content(self, percent: float | None, seen: set[int]) -> str | None:
        if percent is None:
            return None
        for threshold in (70, 85):
            if percent < threshold or threshold in seen:
                continue
            seen.add(threshold)
            return (
                "[runtime notice] Estimated context use is "
                f"{percent:.0f}% of the model window. Prefer concise updates, avoid "
                "re-reading large files, and finish or compact soon. Use self_status "
                "if you need the current limits."
            )
        return None

    def _append_context_notice(
        self, messages: list[Message], percent: float | None, seen: set[int]
    ) -> None:
        """Append one cache-safe runtime notice when context crosses a threshold."""

        content = self._context_notice_content(percent, seen)
        if content is not None:
            messages.append(Message(role="system", content=content))

"""Daemon runtime: sessions, event buses, runs, and permission waiters."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import subprocess
import threading
import uuid
from collections import deque
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..adapt.engine import EvolutionEngine
from ..adapt.observer import _CORRECTION_HINTS
from ..adapt.promoter import HarnessRepository, Promoter
from ..adapt.state import load_state, state_path
from ..adapt.synthetic import SeedProposer, SeedReflector, seed_prober
from ..adapt.trigger import EvolutionTrigger
from ..auth import AuthError, AuthStore
from ..config import Config, ConfigError, update_agent_effort
from ..core.background import BackgroundResult, render_background_result
from ..core.checkpoints import CheckpointError, CheckpointManager
from ..core.compaction import FastCompactor, compact_messages
from ..core.context import effective_context_window, estimate_tokens
from ..core.cron import CronScheduler
from ..core.loop import AgentLoop, RunResult
from ..core.questions import Question
from ..core.review import BackgroundReview, review_prompt
from ..core.selected_undo import UndoConflict, UndoSelection, UndoUnavailable
from ..core.storage import Session, Store
from ..core.task_budget import TaskBudget
from ..core.timing import RunTiming, active_timing
from ..core.types import Message, MessageAttachment, ModelInfo, StreamOutcome, ToolSpec
from ..core.working_memory import render_working_memory
from ..harness.lessons import read_lessons
from ..harness.memory import (
    init_agents_file,
    init_project_memory,
    quick_note,
    read_memory,
    redact_secrets,
)
from ..harness.skill_usage import load_usage
from ..harness.skills import list_skills, read_skill
from ..kernel.budget import BudgetGovernor
from ..kernel.candidates import CanaryDecision, CanarySample
from ..paths import harness_dir
from ..permissions.policy import Approval, PermissionPolicy, PermissionRequest
from ..providers.openai_responses import supports_chatgpt_login
from ..providers.openrouter_auth import supports_browser_login
from ..providers.profiles import load_profile
from ..providers.registry import ProviderRegistry, RoleRouter
from ..redaction import register_config_secrets
from ..sandbox import Sandbox
from ..tools.base import EventEmitter, ToolContext, ToolRegistry
from ..tools.runtime import BashTool, default_tools
from .events import EventBus
from .schema import QuestionRequest, SelectedUndoRequest

PERMISSION_TIMEOUT_S = 300.0
QUESTION_TIMEOUT_S = 300.0
MAX_QUEUED_PROMPTS = 16
QUEUE_RETRY_DELAY_S = 0.5
BACKGROUND_RETRY_DELAY_S = 0.5
INTERRUPTED_TOOL_MESSAGE = (
    "Run interrupted before this tool result was recorded. Check the workspace before retrying."
)


def _prompt_section_group(name: str) -> str:
    if name.startswith("core.") or name in {
        "language",
        "workspace",
        "plan_mode",
        "edit_format",
        "template",
        "model",
    }:
        return "system"
    if name.startswith("instructions.") or name in {"rules", "append_system", "agents_md"}:
        return "instructions"
    if name in {"memory", "profile", "lessons", "mcp", "model_overlay"}:
        return "memory"
    if name in {"skills", "tool_guidance"}:
        return "skills"
    return "system"


def _tool_spec_tokens(specs: list[ToolSpec]) -> int:
    return sum(
        estimate_tokens(
            json.dumps(
                spec.model_dump(mode="json"),
                ensure_ascii=False,
                separators=(",", ":"),
            )
        )
        for spec in specs
    )


@dataclass(frozen=True)
class QueuedPrompt:
    id: str
    content: str
    attachments: list[MessageAttachment]


class RuntimeError_(RuntimeError):
    pass


class ShellPermissionRequired(RuntimeError):
    def __init__(self, preview: str) -> None:
        super().__init__("Shell command requires approval")
        self.preview = preview


class ShellDenied(RuntimeError):
    pass


class ConfirmationRequired(RuntimeError):
    def __init__(self, checkpoint: dict[str, Any]) -> None:
        super().__init__("Confirmation required before rewinding the workspace")
        self.checkpoint = checkpoint


class DaemonRuntime:
    def __init__(
        self,
        config: Config,
        *,
        auth: AuthStore | None = None,
        store: Store | None = None,
        registry: ProviderRegistry | None = None,
        router: RoleRouter | None = None,
        loop: AgentLoop | None = None,
    ) -> None:
        self.config = config
        register_config_secrets(config)
        self.store = store or Store()
        self.auth = auth or AuthStore()
        self.registry = registry or ProviderRegistry(config, self.auth)
        self.router = router or RoleRouter(config, self.registry)
        self.loop = loop or AgentLoop(
            config=config,
            store=self.store,
            router=self.router,
            tools=ToolRegistry(default_tools()),
        )
        self.evolution_trigger = EvolutionTrigger(
            config.evolution,
            enabled=bool(config.evolution.auto and (config.roles.reflector or config.roles.main)),
            max_allowance=config.budget.max_allowance_per_cycle,
        )
        self.cron = CronScheduler(config, self.store, self.router)
        self.started_at = datetime.now(UTC).isoformat()
        self._buses: dict[str, EventBus] = {}
        self._tasks: dict[str, asyncio.Task[Any]] = {}
        self._queues: dict[str, deque[QueuedPrompt]] = {}
        self._queue_blocked: dict[str, str] = {}
        self._queue_retries: dict[str, asyncio.TimerHandle] = {}
        self._closing = False
        self._steering: dict[str, dict[str, str]] = {}
        self._active_run_ids: dict[str, str] = {}
        self._active_children: set[str] = set()
        self._waiters: dict[str, asyncio.Future[Approval]] = {}
        self._waiter_sessions: dict[str, str] = {}
        self._questions: dict[str, tuple[QuestionRequest, asyncio.Future[str | None]]] = {}
        self._aborting: set[str] = set()
        self._background_pending: set[str] = set()
        self._task_budgets: dict[str, TaskBudget] = {}
        self._background_tasks: set[asyncio.Task[Any]] = set()
        self._background_retries: dict[str, asyncio.TimerHandle] = {}
        self._watermarks: dict[str, int] = {}
        self._operation_lock = threading.RLock()
        self._workspace_operations: set[Path] = set()

    # ------------------------------------------------------------------
    # Sessions and runs
    # ------------------------------------------------------------------
    def create_session(
        self,
        *,
        cwd: str | None,
        model: str | None,
        mode: str = "build",
        title: str | None = None,
    ) -> Session:
        workspace = Path(cwd or Path.cwd()).expanduser().resolve()
        if not workspace.is_dir():
            raise ValueError(f"Workspace does not exist: {workspace}")
        if model is None and self.config.roles.main is not None:
            model = self.config.roles.main
        return self.store.create_session(cwd=str(workspace), model=model, mode=mode, title=title)

    def get_session(self, session_id: str) -> Session | None:
        return self.store.get_session(session_id)

    def is_running(self, session_id: str) -> bool:
        task = self._tasks.get(session_id)
        return task is not None and not task.done()

    def is_child_running(self, session_id: str) -> bool:
        return session_id in self._active_children

    def is_waiting_permission(self, session_id: str) -> bool:
        return session_id in self._waiter_sessions.values()

    def list_sessions(self, limit: int = 50) -> list[Session]:
        return self.store.list_sessions(limit=limit, include_subagents=False)

    def _settle_interrupted_tools(self, session_id: str) -> int:
        """Close dangling tool calls left by a crash so context stays valid."""

        views = self.store.get_message_views(session_id)
        recorded = {
            view.get("tool_call_id")
            for view in views
            if view.get("role") == "tool" and view.get("tool_call_id")
        }
        settled = 0
        for view in views:
            if view.get("role") != "assistant":
                continue
            for call in view.get("tool_calls") or []:
                if not isinstance(call, dict):
                    continue
                call_id = call.get("id")
                if not isinstance(call_id, str) or not call_id or call_id in recorded:
                    continue
                arguments = call.get("arguments")
                if not isinstance(arguments, dict):
                    arguments = {}
                result = {
                    "ok": False,
                    "output": INTERRUPTED_TOOL_MESSAGE,
                    "error": INTERRUPTED_TOOL_MESSAGE,
                }
                self.store.record_tool_call(
                    session_id=session_id,
                    tool_call_id=call_id,
                    message_id=str(view.get("id") or "") or None,
                    name=str(call.get("name") or "tool"),
                    arguments=arguments,
                    result=result,
                    status="cancelled",
                    duration_ms=None,
                )
                self.store.append_message(
                    session_id,
                    Message(role="tool", content=INTERRUPTED_TOOL_MESSAGE, tool_call_id=call_id),
                )
                recorded.add(call_id)
                settled += 1
        return settled

    async def recover_interrupted_runs(self) -> list[str]:
        """Repair stale running sessions after an abrupt daemon stop.

        Runs interrupted by a hard crash leave their `running` status and
        `active_run` marker behind. At boot we settle dangling tool calls and
        resume one continuation automatically; repeated interruptions on the
        same session fall back to an error notice instead of looping.
        """

        resumed: list[str] = []
        for session in self.store.list_sessions(limit=200):
            metadata = dict(session.metadata or {})
            marker = metadata.pop("active_run", None)
            if session.status != "running":
                if marker is not None:
                    self.store.update_session(session.id, metadata=metadata)
                continue
            settled = self._settle_interrupted_tools(session.id)
            attempts = int(metadata.get("auto_resume_attempts") or 0)
            now = datetime.now(UTC).isoformat()
            if isinstance(marker, dict) and attempts < 1:
                metadata["auto_resume_attempts"] = attempts + 1
                metadata["run_recovery"] = {
                    "action": "auto_resume",
                    "at": now,
                    "settled_tools": settled,
                }
                self.store.update_session(session.id, status="idle", metadata=metadata)
                updated = self.store.get_session(session.id)
                if updated is None:
                    continue
                self.store.append_trajectory(
                    session.id,
                    {"type": "recovery", "action": "auto_resume", "settled_tools": settled},
                )
                try:
                    self._start_run(updated, "", continuation=True)
                except Exception as exc:
                    current = self.store.get_session(session.id)
                    failed_metadata = dict(current.metadata if current else metadata)
                    failed_metadata["last_run_error"] = {
                        "code": "run_interrupted",
                        "message": (
                            f"Could not resume the interrupted run: {redact_secrets(str(exc))}"
                        ),
                        "retryable": True,
                        "steps": 0,
                        "at": now,
                    }
                    self.store.update_session(session.id, status="error", metadata=failed_metadata)
                else:
                    resumed.append(session.id)
                continue
            message = (
                "Automatic resume was already attempted and the run was interrupted again. "
                "Send a message to continue."
                if isinstance(marker, dict)
                else "The daemon stopped before this run finished. Send a message to continue."
            )
            metadata["last_run_error"] = {
                "code": "run_interrupted",
                "message": message,
                "retryable": True,
                "steps": 0,
                "at": now,
            }
            metadata["run_recovery"] = {
                "action": "needs_retry",
                "at": now,
                "settled_tools": settled,
            }
            self.store.update_session(session.id, status="error", metadata=metadata)
            self.store.append_trajectory(
                session.id,
                {"type": "recovery", "action": "needs_retry", "settled_tools": settled},
            )
        return resumed

    def _set_active_run_marker(
        self, session: Session, run_id: str, *, continuation: bool
    ) -> Session:
        current = self.store.get_session(session.id) or session
        metadata = dict(current.metadata or {})
        if not continuation:
            metadata.pop("auto_resume_attempts", None)
            metadata.pop("run_recovery", None)
        metadata["active_run"] = {
            "run_id": run_id,
            "started_at": datetime.now(UTC).isoformat(),
            "continuation": continuation,
        }
        self.store.update_session(session.id, metadata=metadata)
        return self.store.get_session(session.id) or current

    def _clear_active_run_marker(self, session_id: str, run_id: str) -> None:
        current = self.store.get_session(session_id)
        if current is None:
            return
        metadata = dict(current.metadata or {})
        marker = metadata.get("active_run")
        if not isinstance(marker, dict) or marker.get("run_id") != run_id:
            return
        metadata.pop("active_run", None)
        metadata.pop("auto_resume_attempts", None)
        self.store.update_session(session_id, metadata=metadata)

    def bus(self, session_id: str) -> EventBus:
        return self._buses.setdefault(
            session_id, EventBus(session_id, retention=self.config.server.event_retention)
        )

    def last_event_seq(self, session_id: str) -> int:
        bus = self._buses.get(session_id)
        if bus is None:
            return 0
        task = self._tasks.get(session_id)
        if task is not None and not task.done():
            # Message deltas are streamed before the assistant row exists; a
            # watermark past them would make hydrate + replay lossy.
            return self._watermarks.get(session_id, 0)
        return bus.last_seq()

    def start_run(
        self,
        session: Session,
        content: str,
        attachments: list[MessageAttachment] | None = None,
        *,
        queued_prompt_id: str | None = None,
    ) -> tuple[str, int]:
        with self._operation_lock:
            if self._closing:
                raise RuntimeError_("Daemon is shutting down")
            workspace = Path(session.cwd).resolve()
            if any(_overlaps(workspace, root) for root in self._workspace_operations):
                raise SessionBusy("Workspace is busy with another operation")
            return self._start_run(session, content, attachments, queued_prompt_id=queued_prompt_id)

    def submit_run(
        self,
        session: Session,
        content: str,
        attachments: list[MessageAttachment] | None = None,
    ) -> tuple[str, int, str]:
        """Admit a new run only when idle. Active input uses steering instead."""

        with self._operation_lock:
            if self._closing:
                raise RuntimeError_("Daemon is shutting down")
            if self.is_running(session.id):
                raise RuntimeError_("An active run must receive corrections through steering.")
            if self._queues.get(session.id):
                raise RuntimeError_("Resolve legacy pending prompts before starting a new run.")
            run_id, event_id = self.start_run(session, content, attachments)
            return run_id, event_id, "running"

    def queue_snapshot(self, session_id: str) -> dict[str, Any]:
        with self._operation_lock:
            blocked = self._queue_blocked.get(session_id)
            items = [
                {
                    "id": item.id,
                    "preview": " ".join(redact_secrets(item.content).split())[:180],
                    "attachment_count": len(item.attachments),
                    **({"blocked_reason": blocked} if index == 0 and blocked else {}),
                }
                for index, item in enumerate(self._queues.get(session_id, ()))
            ]
            return {"event_seq": self.bus(session_id).last_seq(), "items": items}

    async def publish_queue(self, session_id: str) -> int:
        bus = self.bus(session_id)
        event = await bus.publish(
            "queue.changed", {"items": self.queue_snapshot(session_id)["items"]}
        )
        return event.seq

    def resolve_correction(self, session_id: str, message_id: str) -> bool:
        return self.store.delete_unapplied_correction(session_id, message_id)

    async def remove_queued_prompt(self, session_id: str, prompt_id: str) -> QueuedPrompt | None:
        with self._operation_lock:
            queue = self._queues.get(session_id)
            item = next((item for item in queue or () if item.id == prompt_id), None)
            if item is None or queue is None:
                return None
            removed_blocked = queue[0] is item and session_id in self._queue_blocked
            queue.remove(item)
            if not queue:
                self._queues.pop(session_id, None)
            if removed_blocked:
                self._clear_queue_block(session_id)
                self._drain_queue(session_id)
        await self.publish_queue(session_id)
        self._maybe_start_background(session_id)
        return item

    def active_run_id(self, session_id: str) -> str | None:
        return self._active_run_ids.get(session_id) if self.is_running(session_id) else None

    def steer(self, session_id: str, content: str, active_run_id: str) -> tuple[str, int]:
        with self._operation_lock:
            if self._closing or session_id in self._aborting:
                raise RuntimeError_("The run is cancelling or the daemon is shutting down.")
            task = self._tasks.get(session_id)
            inbox = self._steering.get(active_run_id)
            if (
                not task
                or task.done()
                or inbox is None
                or self._active_run_ids.get(session_id) != active_run_id
            ):
                raise RuntimeError_("This run has already finished or changed.")
            if len(inbox) >= MAX_QUEUED_PROMPTS:
                raise RuntimeError_("Too many pending corrections.")
            message_id = f"msg_{uuid.uuid4().hex}"
            inbox[message_id] = content
            return message_id, self.bus(session_id).last_seq()

    def _start_run(
        self,
        session: Session,
        content: str,
        attachments: list[MessageAttachment] | None = None,
        *,
        queued_prompt_id: str | None = None,
        continuation: bool = False,
    ) -> tuple[str, int]:
        if not session.cwd:
            raise ValueError("Session has no workspace")
        existing = self._tasks.get(session.id)
        if existing is not None and not existing.done():
            raise RuntimeError_("A run is already active for this session")
        if not session.title:
            title = content.strip().splitlines()[0][:80] if content.strip() else "Image message"
            if title:
                self.store.update_session(session.id, title=title)
        run_id = f"run_{uuid.uuid4().hex}"
        session = self._set_active_run_marker(session, run_id, continuation=continuation)
        self._active_run_ids[session.id] = run_id
        self._aborting.discard(session.id)
        self._steering[run_id] = {}
        bus = self.bus(session.id)
        ended = False

        async def emit(event_type: str, data: dict[str, Any]) -> None:
            nonlocal ended
            child_id = data.get("session_id")
            if event_type == "subagent.start" and isinstance(child_id, str) and child_id:
                self._active_children.add(child_id)
            elif event_type == "subagent.end" and isinstance(child_id, str) and child_id:
                self._active_children.discard(child_id)
            if event_type == "run.end":
                await self._publish_unapplied(
                    session.id, run_id, self._save_unapplied(session.id, run_id)
                )
            if queued_prompt_id and event_type == "message.start" and data.get("role") == "user":
                data = {
                    **data,
                    "queued_prompt_id": queued_prompt_id,
                    "content": redact_secrets(content),
                }
            envelope = await bus.publish(event_type, data, turn_id=run_id)
            if event_type == "run.end":
                ended = True
            if event_type in {
                "message.end",
                "tool.end",
                "run.end",
                "plan",
                "checkpoint",
                "steering.applied",
            }:
                self._watermarks[session.id] = envelope.seq

        async def run() -> None:
            try:
                if queued_prompt_id:
                    await self.publish_queue(session.id)
                await self._run(
                    session,
                    content,
                    attachments or [],
                    emit,
                    run_id,
                    continuation=continuation,
                )
            except asyncio.CancelledError:
                if not ended:
                    self.store.update_session(session.id, status="idle")
                    await emit("run.end", {"reason": "aborted"})
                raise
            finally:
                self._clear_active_run_marker(session.id, run_id)

        task = asyncio.create_task(run())
        self._tasks[session.id] = task
        task.add_done_callback(lambda finished: self._forget_task(session.id, finished, run_id))
        return run_id, bus.last_seq()

    def _forget_task(self, session_id: str, task: asyncio.Task[Any], run_id: str) -> None:
        with self._operation_lock:
            if self._tasks.get(session_id) is task:
                self._tasks.pop(session_id, None)
                self._active_run_ids.pop(session_id, None)
            self._aborting.discard(session_id)
            remaining = self._save_unapplied(session_id, run_id)
        if remaining:
            asyncio.create_task(self._publish_unapplied(session_id, run_id, remaining))
        self._drain_queue(session_id)
        self._maybe_start_background(session_id)
        with contextlib.suppress(Exception):
            from ..harness.skill_usage import maybe_curate

            maybe_curate()

    def _save_unapplied(self, session_id: str, run_id: str) -> dict[str, str]:
        with self._operation_lock:
            remaining = self._steering.pop(run_id, {})
            for message_id, content in remaining.items():
                self.store.record_unapplied_correction(session_id, message_id, content)
            return remaining

    async def _publish_unapplied(
        self, session_id: str, run_id: str, remaining: dict[str, str]
    ) -> None:
        for message_id, content in remaining.items():
            await self.bus(session_id).publish(
                "steering.dropped",
                {"message_id": message_id, "content": redact_secrets(content)},
                turn_id=run_id,
            )

    def _drain_queue(self, session_id: str) -> None:
        """Start the next queued prompt after the active task has finished."""

        with self._operation_lock:
            if self._closing or self.is_running(session_id):
                return
            queue = self._queues.get(session_id)
            if not queue:
                return
            session = self.store.get_session(session_id)
            if session is None:
                return
            prompt = queue[0]
            try:
                self.start_run(
                    session, prompt.content, prompt.attachments, queued_prompt_id=prompt.id
                )
            except Exception as exc:
                reason = redact_secrets(str(exc))
                if self._queue_blocked.get(session_id) != reason:
                    self._queue_blocked[session_id] = reason
                    asyncio.create_task(self.publish_queue(session_id))
                if isinstance(exc, SessionBusy) and session_id not in self._queue_retries:
                    self._queue_retries[session_id] = asyncio.get_running_loop().call_later(
                        QUEUE_RETRY_DELAY_S, self._retry_queue, session_id
                    )
                return
            queue.popleft()
            self._clear_queue_block(session_id)
            if not queue:
                self._queues.pop(session_id, None)

    def _retry_queue(self, session_id: str) -> None:
        self._queue_retries.pop(session_id, None)
        self._drain_queue(session_id)

    def _clear_queue_block(self, session_id: str) -> None:
        self._queue_blocked.pop(session_id, None)
        retry = self._queue_retries.pop(session_id, None)
        if retry is not None:
            retry.cancel()

    # ------------------------------------------------------------------
    # Background results
    # ------------------------------------------------------------------
    def _track_background_task(self, task: asyncio.Task[Any]) -> None:
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)

    async def _deliver_background_result(self, result: BackgroundResult) -> None:
        if self._closing:
            return
        session = self.store.get_session(result.session_id)
        if session is None:
            return
        text = redact_secrets(render_background_result(result))
        message_id = f"msg_{uuid.uuid4().hex}"
        self.store.append_message(
            session.id,
            Message(role="system", content=text),
            message_id=message_id,
        )
        self.store.append_trajectory(
            session.id,
            {
                "type": "background",
                "message_id": message_id,
                "kind": result.kind,
                "actor_id": result.actor_id,
                "status": result.status,
            },
        )
        bus = self.bus(session.id)
        event = {
            "message_id": message_id,
            "role": "system",
            "content": text,
            "kind": result.kind,
            "actor_id": result.actor_id,
            "status": result.status,
            "title": redact_secrets(result.title),
        }
        await bus.publish("message.start", event)
        await bus.publish("message.end", {"message_id": message_id, "finish_reason": "background"})
        await bus.publish(
            "background.result",
            {
                "kind": result.kind,
                "actor_id": result.actor_id,
                "status": result.status,
                "title": redact_secrets(result.title),
                "tool_call_id": result.tool_call_id,
            },
        )
        self._background_pending.add(session.id)
        self._maybe_start_background(session.id)

    def _maybe_start_background(self, session_id: str) -> None:
        if self._closing or session_id not in self._background_pending:
            return
        with self._operation_lock:
            if self._closing or session_id not in self._background_pending:
                return
            if self.is_running(session_id) or self._queues.get(session_id):
                return
            session = self.store.get_session(session_id)
            if session is None or not session.cwd:
                self._background_pending.discard(session_id)
                return
            try:
                self._start_run(session, "", continuation=True)
            except (SessionBusy, RuntimeError_):
                self._schedule_background_retry(session_id)
            except Exception:
                self._background_pending.discard(session_id)
            else:
                self._background_pending.discard(session_id)

    def _schedule_background_retry(self, session_id: str) -> None:
        if session_id in self._background_retries:
            return
        self._background_retries[session_id] = asyncio.get_running_loop().call_later(
            BACKGROUND_RETRY_DELAY_S, self._retry_background, session_id
        )

    def _retry_background(self, session_id: str) -> None:
        self._background_retries.pop(session_id, None)
        self._maybe_start_background(session_id)

    @contextlib.contextmanager
    def _exclusive_operation(self, session_id: str):
        """Reserve an idle workspace across awaits and worker-thread operations."""

        session = self.store.get_session(session_id)
        if session is None:
            raise ValueError(f"Session not found: {session_id}")
        workspace = Path(session.cwd).resolve()
        with self._operation_lock:
            for active_id, task in self._tasks.items():
                active = self.store.get_session(active_id)
                if (
                    not task.done()
                    and active is not None
                    and _overlaps(workspace, Path(active.cwd).resolve())
                ):
                    raise SessionBusy("Workspace has an active run; stop it before this operation")
            if any(_overlaps(workspace, root) for root in self._workspace_operations):
                raise SessionBusy("Workspace is busy with another operation")
            self._workspace_operations.add(workspace)
        try:
            yield
        finally:
            with self._operation_lock:
                self._workspace_operations.discard(workspace)

    def _run_task_budget(self, session_id: str, *, continuation: bool) -> TaskBudget | None:
        if continuation:
            return self._task_budgets.get(session_id)
        limit = self.config.agent.interactive_max_spend
        if limit is None:
            self._task_budgets.pop(session_id, None)
            return None

        async def notify(data: dict[str, Any]) -> None:
            await self.bus(session_id).publish(
                "budget.warning", data, turn_id=self._active_run_ids.get(session_id)
            )

        budget = TaskBudget(limit, notify)
        self._task_budgets[session_id] = budget
        return budget

    async def _run(
        self,
        session: Session,
        content: str,
        attachments: list[MessageAttachment],
        emit,
        run_id: str,
        *,
        continuation: bool = False,
    ) -> None:
        cancelled = False
        timing = RunTiming()
        evolution = load_state()
        tag = evolution.tag or "baseline"
        current_session = self.store.get_session(session.id) or session
        metadata = dict(current_session.metadata)
        if not metadata.get("pinned_system_prompts"):
            metadata["observation_harness_tag"] = tag
            self.store.update_session(session.id, metadata=metadata)
        matches_pinned_tag = metadata.get("observation_harness_tag") == tag
        allowance_before = self.store.usage_totals(session.id).allowance
        task_budget = self._run_task_budget(session.id, continuation=continuation)
        tools = errors = 0
        models: set[str] = set()

        async def observed_emit(event_type: str, data: dict[str, Any]) -> None:
            nonlocal tools, errors
            if event_type == "run.end":
                self.store.record_run_timing(session.id, run_id, timing.snapshot())
            if event_type == "tool.end":
                if data.get("status") != "skipped":
                    tools += 1
                    errors += int(data.get("status") != "ok")
            elif (
                event_type == "usage"
                and isinstance(data.get("model"), str)
                and data.get("step_id") != "compact"
            ):
                # Compaction reports the configured reference, not the model
                # that actually served this run. Keeping it would split one
                # valid observation into two model identities.
                models.add(data["model"])
            await emit(event_type, data)

        async def resolve_permission(request: PermissionRequest, request_id: str) -> Approval:
            return await self._resolve_permission(request, request_id, session_id=session.id)

        question_lock = asyncio.Lock()

        async def ask_user(question: Question, tool_call_id: str | None) -> str | None:
            async with question_lock:
                return await self._ask_question(session.id, question, tool_call_id, emit)

        def take_steering() -> list[tuple[str, str]]:
            with self._operation_lock:
                inbox = self._steering.get(run_id)
                if not inbox:
                    return []
                notes = list(inbox.items())
                inbox.clear()
                return notes

        def steering_waiting() -> bool:
            with self._operation_lock:
                return bool(self._steering.get(run_id))

        timing_token = active_timing.set(timing)
        run_result: RunResult | None = None
        try:
            run_result = await self.loop.run(
                session,
                content,
                emit=observed_emit,
                permission_resolver=resolve_permission,
                ask_user=ask_user,
                model_override=session.model,
                extend_budget=True,
                attachments=attachments,
                take_steering=take_steering,
                steering_waiting=steering_waiting,
                background_sink=self._deliver_background_result,
                track_background=self._track_background_task,
                continuation=continuation,
                task_budget=task_budget,
            )
        except asyncio.CancelledError:
            cancelled = True
            raise
        except Exception as exc:  # the loop already reports most failures
            self.loop._remember_error(session.id, "internal_error", str(exc))
            self.store.update_session(session.id, status="error")
            await emit(
                "error",
                {"code": "internal_error", "message": str(exc), "retryable": False},
            )
            await observed_emit("run.end", {"reason": "error", "error": str(exc)})
        finally:
            active_timing.reset(timing_token)
            self.store.record_run_timing(session.id, run_id, timing.snapshot())
            latest_evolution = load_state()
            corrected = any(hint in content.casefold() for hint in _CORRECTION_HINTS)
            allowance = max(0.0, self.store.usage_totals(session.id).allowance - allowance_before)
            if matches_pinned_tag and len(models) == 1 and latest_evolution.tag == evolution.tag:
                self.store.record_run_observation(
                    run_id=run_id,
                    session=session,
                    model=next(iter(models)),
                    tag=tag,
                    tools=tools,
                    errors=errors,
                    corrected=corrected,
                    aborted=cancelled,
                    allowance=allowance,
                )
                if latest_evolution.status == "canary" and latest_evolution.canary_tag == tag:
                    await self._record_canary_sample(
                        session,
                        tools=tools,
                        errors=errors,
                        corrected=corrected,
                        aborted=cancelled,
                        allowance=allowance,
                        emit=emit,
                    )
                from ..core_canary import record_core_canary

                core_report = record_core_canary(
                    self.config,
                    session.id,
                    surface="daemon",
                    tools=tools,
                    errors=errors,
                    corrected=corrected,
                    aborted=cancelled,
                    allowance=allowance,
                )
                if core_report is not None and core_report.get("rolled_back"):
                    with contextlib.suppress(Exception):
                        await emit(
                            "evolution.event",
                            {
                                "kind": "core_canary_rollback",
                                "tag": core_report.get("tag"),
                                "reason": "; ".join(core_report.get("reasons") or []),
                            },
                        )
            if not cancelled:
                other_active = any(
                    not task.done()
                    for session_id, task in self._tasks.items()
                    if session_id != session.id
                )
                if not other_active:
                    try:
                        trigger = self.evolution_trigger.after_session(self.store, session.id)
                    except Exception:
                        trigger = None
                    if trigger is not None and trigger.triggered:
                        with contextlib.suppress(Exception):
                            await emit(
                                "evolution.event",
                                {"kind": "triggered", "reason": trigger.reason},
                            )
            if (
                not cancelled
                and not continuation
                and run_result is not None
                and run_result.error is None
                and not run_result.aborted
                and self.config.agent.background_review
                and run_result.steps >= max(1, self.config.agent.background_review_min_steps)
            ):
                self._maybe_background_review(
                    session, run_result, resolve_permission, emit, task_budget
                )

    async def _record_canary_sample(
        self,
        session: Session,
        *,
        tools: int,
        errors: int,
        corrected: bool,
        aborted: bool,
        allowance: float,
        emit: EventEmitter,
    ) -> CanaryDecision | None:
        state = load_state()
        if state.status != "canary" or not state.canary_tag:
            return None
        sample = CanarySample(
            session_id=session.id,
            tool_error_rate=(errors / tools) if tools else 0.0,
            correction_rate=1.0 if corrected else 0.0,
            abort_rate=1.0 if aborted else 0.0,
            allowance=max(0.0, allowance),
        )
        try:
            engine = EvolutionEngine(
                harness_dir(),
                reflector=SeedReflector(),
                proposer=SeedProposer(str(harness_dir())),
                prober=seed_prober(),
                promoter=Promoter(HarnessRepository(harness_dir())),
                governor=BudgetGovernor(self.config.budget),
                gate=self.config.gate,
                canary=self.config.canary,
                model="canary",
                state_file=state_path(),
            )
            decision = engine.record_canary(sample)
        except Exception as exc:
            with contextlib.suppress(Exception):
                await emit(
                    "evolution.event",
                    {
                        "kind": "canary_error",
                        "tag": state.canary_tag,
                        "error": redact_secrets(str(exc)),
                    },
                )
            return None
        with contextlib.suppress(Exception):
            await emit(
                "evolution.event",
                {
                    "kind": "canary_rollback" if not decision.ok else "canary",
                    "tag": state.canary_tag,
                    "ok": decision.ok,
                    "reasons": decision.reasons,
                    "sessions": decision.sessions,
                },
            )
        return decision

    def _maybe_background_review(
        self,
        session: Session,
        result: RunResult,
        permission_resolver,
        emit,
        task_budget: TaskBudget | None,
    ) -> None:
        if self._closing or (task_budget is not None and task_budget.exhausted):
            return
        calls = self.store.get_tool_calls(session.id)
        if any(call.get("name") in {"lesson_write", "skill_manage"} for call in calls[-20:]):
            return
        review = BackgroundReview(
            config=self.config,
            store=self.store,
            router=self.router,
            tools=self.loop.tools.tools(),
            parent_session=session,
            emit=emit,
            permission_resolver=permission_resolver,
            track_background=self._track_background_task,
            task_budget=task_budget,
        )
        prompt = review_prompt(self.store, session, steps=result.steps)

        async def run() -> None:
            try:
                await review.start(prompt)
            except asyncio.CancelledError:
                raise
            except Exception:
                return None

        task = asyncio.create_task(run())
        self._track_background_task(task)

    async def abort(self, session_id: str) -> bool:
        with self._operation_lock:
            cleared = self._queues.pop(session_id, None)
            self._clear_queue_block(session_id)
            task = self._tasks.get(session_id)
            active = task is not None and not task.done()
            if task is not None and active:
                self._aborting.add(session_id)

                # Give a just-created task its first tick so its cancellation
                # handler can publish the terminal event.
                def request_cancel() -> None:
                    if not task.done() and not task.cancelling():
                        task.cancel()

                asyncio.get_running_loop().call_soon(request_cancel)
            else:
                self._aborting.discard(session_id)
        if cleared:
            await self.publish_queue(session_id)
            self._maybe_start_background(session_id)
        return active

    # ------------------------------------------------------------------
    # Permissions
    # ------------------------------------------------------------------
    async def _resolve_permission(
        self, request: PermissionRequest, request_id: str, *, session_id: str | None = None
    ) -> Approval:
        future: asyncio.Future[Approval] = asyncio.get_running_loop().create_future()
        self._waiters[request_id] = future
        if session_id is not None:
            self._waiter_sessions[request_id] = session_id
        try:
            return await asyncio.wait_for(future, timeout=PERMISSION_TIMEOUT_S)
        except TimeoutError:
            return Approval(decision="deny", reason="permission request timed out")
        finally:
            self._waiters.pop(request_id, None)
            self._waiter_sessions.pop(request_id, None)

    def resolve_permission(
        self,
        request_id: str,
        decision: str,
        reason: str | None = None,
        *,
        session_id: str | None = None,
    ) -> bool:
        if session_id is not None and self._waiter_sessions.get(request_id) != session_id:
            return False
        future = self._waiters.get(request_id)
        if future is None or future.done():
            return False
        if decision not in {"once", "session", "always", "deny"}:
            return False
        future.set_result(Approval(decision=decision, reason=reason))  # type: ignore[arg-type]
        return True

    async def _ask_question(
        self,
        session_id: str,
        question: Question,
        tool_call_id: str | None,
        emit: EventEmitter,
    ) -> str | None:
        from ..core.subagents import question_attribution

        attribution = question_attribution.get() or {}
        attribution_fields = {
            key: attribution[key]
            for key in ("subagent", "session_id", "task_call_id")
            if isinstance(attribution.get(key), str) and attribution.get(key)
        }
        request = QuestionRequest(
            request_id=f"qst_{uuid.uuid4().hex}",
            tool_call_id=tool_call_id,
            header=question.header,
            question=question.question,
            options=question.options,
            multiple=question.multiple,
            allow_custom=question.allow_custom,
            subagent=attribution_fields.get("subagent"),
            session_id=attribution_fields.get("session_id"),
            task_call_id=attribution_fields.get("task_call_id"),
        )
        future: asyncio.Future[str | None] = asyncio.get_running_loop().create_future()
        entry = (request, future)
        self._questions[session_id] = entry
        reason = "cancelled"
        try:
            await emit("question.request", {**request.model_dump(mode="json"), **attribution})
            answer = await asyncio.wait_for(future, timeout=QUESTION_TIMEOUT_S)
            reason = "answered" if answer is not None else "dismissed"
            return answer
        except TimeoutError:
            reason = "timeout"
            return None
        finally:
            if self._questions.get(session_id) is entry:
                self._questions.pop(session_id, None)
            await emit(
                "question.resolved",
                {"request_id": request.request_id, "reason": reason, **attribution},
            )

    def pending_question(self, session_id: str) -> QuestionRequest | None:
        pending = self._questions.get(session_id)
        return pending[0] if pending and not pending[1].done() else None

    def answer_question(self, session_id: str, request_id: str, answer: str | None) -> bool:
        if session_id in self._aborting:
            return False
        pending = self._questions.get(session_id)
        if pending is None:
            return False
        request, future = pending
        if request.request_id != request_id or future.done():
            return False
        future.set_result(request.validate_answer(answer) if answer is not None else None)
        return True

    # ------------------------------------------------------------------
    # Models and lifecycle
    # ------------------------------------------------------------------
    async def list_models(self, provider: str) -> list[ModelInfo]:
        return await self.registry.list_models(provider)

    def has_credential(self, provider: str) -> bool:
        config = self.config.providers.get(provider)
        if config is None:
            return False
        if config.auth.scheme == "none":
            return True
        if supports_chatgpt_login(config):
            return self._chatgpt_connected()
        if config.auth.env and os.environ.get(config.auth.env):
            return True
        return self.auth.configured(provider)

    def _chatgpt_connected(self) -> bool:
        try:
            return self.registry.chatgpt_auth.connected()
        except AuthError:
            return False

    async def reload_config(self, config: Config) -> None:
        """Apply a newly written config without restarting the daemon."""

        old_registry = self.registry
        additive = all(
            config.providers.get(name) == preset for name, preset in self.config.providers.items()
        )
        self.config = config
        if additive:
            old_registry.config = config
        else:
            self.registry = ProviderRegistry(
                config, self.auth, chatgpt_auth=old_registry.chatgpt_auth
            )
        self.router = RoleRouter(config, self.registry)
        self.loop.config = config
        self.loop.router = self.router
        if not additive:
            await old_registry.aclose()

    # ------------------------------------------------------------------
    # TUI support
    # ------------------------------------------------------------------
    def messages(self, session_id: str) -> list[dict[str, Any]]:
        return self.store.get_message_views(session_id)

    async def mcp_status(self, *, refresh: bool = True) -> list[dict[str, Any]]:
        return await self.loop.mcp_status(refresh=refresh)

    async def restart_mcp(self, name: str) -> dict[str, Any]:
        return await self.loop.restart_mcp(name)

    def usage(self, session: Session) -> dict[str, Any]:
        totals = self.store.usage_totals(session.id)
        context_window = effective_context_window(
            self._context_window(session.model), self.config.context.max_context_tokens
        )
        # OpenAI-style prompt/input tokens already include the cache-read subset.
        provider, _, model = (session.model or "").partition("/")
        context_tokens = (
            self.store.last_context_input(session.id, provider, model)
            if provider and model
            else None
        )
        context_percent = None
        if context_window and context_tokens is not None:
            context_percent = round(min(100.0, (context_tokens / context_window) * 100.0), 2)
        cache_hit_percent = (
            round(totals.cache_read_tokens / totals.input_tokens * 100.0, 1)
            if totals.input_tokens > 0
            else None
        )
        return {
            **totals.model_dump(mode="json"),
            "cache_hit_percent": cache_hit_percent,
            "uncached_input_tokens": max(0, totals.input_tokens - totals.cache_read_tokens),
            "avg_input_tokens": (
                round(totals.input_tokens / totals.steps, 1) if totals.steps > 0 else None
            ),
            "context_window": context_window,
            "context_tokens": context_tokens,
            "context_percent": context_percent,
        }

    def branch_summary(self, session: Session) -> dict[str, Any]:
        from ..core.context import estimate_tokens, fallback_summary

        metadata = session.metadata or {}
        messages = self.store.get_messages(session.id)
        content_messages = messages[1:] if messages and messages[0].role == "system" else messages
        todos = metadata.get("todos")
        todo_text = ""
        if isinstance(todos, list):
            lines = []
            for item in todos:
                if isinstance(item, dict):
                    status = str(item.get("status") or "pending")
                    text = str(item.get("content") or "").strip()
                    if text:
                        lines.append(f"- [{status}] {text}")
            todo_text = "\n".join(lines)
        body = fallback_summary(content_messages, todo_text)
        forked_from = metadata.get("forked_from")
        branch_root = metadata.get("branch_root")
        fork_point = metadata.get("fork_point_seq")
        header = [f"# Branch summary: {session.title or session.id}", ""]
        header.append(f"- session: `{session.id}`")
        if isinstance(forked_from, str) and forked_from:
            header.append(f"- forked from: `{forked_from}`")
        if isinstance(branch_root, str) and branch_root:
            header.append(f"- branch root: `{branch_root}`")
        if isinstance(fork_point, int):
            header.append(f"- fork point seq: {fork_point}")
        header.append(f"- messages: {len(content_messages)}")
        summary = "\n".join(header) + "\n\n" + body
        return {
            "session_id": session.id,
            "title": session.title,
            "forked_from": forked_from if isinstance(forked_from, str) else None,
            "branch_root": branch_root if isinstance(branch_root, str) else None,
            "fork_point_seq": fork_point if isinstance(fork_point, int) else None,
            "messages": len(content_messages),
            "summary": summary,
            "tokens": estimate_tokens(summary),
        }

    def context_breakdown(self, session: Session) -> dict[str, Any]:
        from ..core.context import (
            ContextManager,
            estimate_image_tokens,
            estimate_tokens,
            is_stub,
        )
        from ..harness.lessons import lessons_context
        from ..harness.memory import agents_context, memory_context
        from ..harness.prompt import (
            append_system_text,
            build_system_prompt,
            mcp_context,
            model_overlay_text,
            profile_context,
            skill_index_text,
            sticky_rules_text,
            tool_guidance_text,
        )
        from ..tools.base import ToolRegistry
        from ..tools.runtime import default_tools

        workspace = Path(session.cwd)
        mode = session.mode or "build"
        metadata = session.metadata if isinstance(session.metadata, dict) else {}
        raw_obs = metadata.get("prompt_observability")
        observability = raw_obs if isinstance(raw_obs, dict) else {}
        raw_sections = observability.get("sections")
        recorded_sections = [
            item
            for item in (raw_sections if isinstance(raw_sections, list) else [])
            if isinstance(item, dict) and isinstance(item.get("name"), str)
        ]
        observed = bool(recorded_sections)

        recorded_tool_names: list[str] = []
        raw_tool_names = observability.get("tool_names")
        if isinstance(raw_tool_names, list):
            recorded_tool_names = [name for name in raw_tool_names if isinstance(name, str)]
        raw_tools = observability.get("tools")
        if not recorded_tool_names and isinstance(raw_tools, list):
            recorded_tool_names = [
                entry["name"]
                for entry in raw_tools
                if isinstance(entry, dict) and isinstance(entry.get("name"), str)
            ]
        raw_tool_tokens = observability.get("tool_tokens")
        recorded_tool_tokens: int | None = None
        if isinstance(raw_tool_tokens, int) and not isinstance(raw_tool_tokens, bool):
            recorded_tool_tokens = max(0, raw_tool_tokens)
        elif isinstance(raw_tools, list):
            entry_tokens = [
                entry["tokens"]
                for entry in raw_tools
                if isinstance(entry, dict)
                and isinstance(entry.get("tokens"), int)
                and not isinstance(entry.get("tokens"), bool)
            ]
            if entry_tokens:
                recorded_tool_tokens = sum(max(0, value) for value in entry_tokens)
        raw_tool_count = observability.get("tool_count")
        recorded_tool_count = (
            max(0, raw_tool_count)
            if isinstance(raw_tool_count, int) and not isinstance(raw_tool_count, bool)
            else None
        )

        if observed:
            group_tokens = {"system": 0, "instructions": 0, "memory": 0, "skills": 0}
            for item in recorded_sections:
                tokens = item.get("tokens")
                if not isinstance(tokens, int) or isinstance(tokens, bool):
                    continue
                group = _prompt_section_group(str(item["name"]))
                group_tokens[group] += max(0, tokens)
            system_tokens = group_tokens["system"]
            instructions_tokens = group_tokens["instructions"]
            memory_tokens = group_tokens["memory"]
            skills_tokens = group_tokens["skills"]
        else:
            full_prompt = build_system_prompt(workspace, session.model, mode=mode)
            instructions_text = "\n".join(
                (
                    agents_context(workspace),
                    append_system_text(workspace),
                    sticky_rules_text(workspace),
                )
            )
            memory_text = "\n".join(
                (
                    memory_context(workspace),
                    profile_context(),
                    lessons_context(workspace),
                    model_overlay_text(session.model),
                    mcp_context(),
                )
            )
            skills_text = "\n".join((skill_index_text(workspace), tool_guidance_text()))
            instructions_tokens = estimate_tokens(instructions_text)
            memory_tokens = estimate_tokens(memory_text)
            skills_tokens = estimate_tokens(skills_text)
            system_tokens = max(
                0,
                estimate_tokens(full_prompt) - instructions_tokens - memory_tokens - skills_tokens,
            )

        needs_specs = recorded_tool_tokens is None or (
            not recorded_tool_names and recorded_tool_count is None
        )
        specs = ToolRegistry(default_tools()).specs() if needs_specs else []
        if recorded_tool_tokens is not None:
            tools_tokens = recorded_tool_tokens
        else:
            tools_tokens = _tool_spec_tokens(specs)
        if observed or recorded_tool_names or recorded_tool_count is not None:
            tool_names = recorded_tool_names or [spec.name for spec in specs]
            tool_count = recorded_tool_count if recorded_tool_count is not None else len(tool_names)
            tools_detail = (
                f"{tool_count} built-in tool schemas: {', '.join(tool_names)}"
                if tool_names
                else f"{tool_count} built-in tool schemas"
            )
        else:
            tools_detail = f"{len(specs)} built-in tool schemas"
        messages = self.store.get_context_messages(session.id)
        usage = self.usage(session)
        ContextManager(self.config.context).prune(
            messages, context_window=usage.get("context_window")
        )
        counts = {"user": 0, "assistant": 0, "system": 0}
        messages_tokens = 0
        tool_call_tokens = 0
        tool_call_count = 0
        tool_result_tokens = 0
        inline_tools = 0
        stubbed_tools = 0
        image_tokens = 0
        image_count = 0
        reasoning_tokens = 0
        summary_tokens = 0
        session_provider, _, _ = (session.model or "").partition("/")
        provider_preset = self.config.providers.get(session_provider)
        include_reasoning = bool(
            provider_preset
            and provider_preset.api == "openai_chat"
            and provider_preset.replay_reasoning
        )
        for message in messages:
            content = message.content or ""
            if message.role == "system" and content.startswith("[compacted context]"):
                summary_tokens += estimate_tokens(content)
                continue
            for attachment in message.attachments:
                if attachment.mime.startswith("image/"):
                    image_count += 1
                    image_tokens += estimate_image_tokens(attachment)
            if message.role == "tool":
                tool_result_tokens += estimate_tokens(content)
                if is_stub(content):
                    stubbed_tools += 1
                else:
                    inline_tools += 1
                continue
            if message.role == "assistant":
                counts["assistant"] += 1
                messages_tokens += estimate_tokens(content)
                if include_reasoning and message.reasoning:
                    reasoning_tokens += estimate_tokens(message.reasoning)
                for item in message.provider_items:
                    if isinstance(item, dict) and item.get("type") in {"reasoning", "thinking"}:
                        reasoning_tokens += estimate_tokens(
                            json.dumps(item, ensure_ascii=False, separators=(",", ":"))
                        )
                for call in message.tool_calls:
                    tool_call_count += 1
                    serialized = (
                        call.raw_arguments
                        if isinstance(call.raw_arguments, str) and call.raw_arguments
                        else json.dumps(call.arguments, ensure_ascii=False, separators=(",", ":"))
                    )
                    tool_call_tokens += estimate_tokens(serialized)
                continue
            counts[message.role] = counts.get(message.role, 0) + 1
            messages_tokens += estimate_tokens(content)
        chat_count = counts["user"] + counts["assistant"]
        sections = [
            {
                "name": "system",
                "tokens": system_tokens,
                "detail": "base template, language lock, plan mode",
            },
            {
                "name": "instructions",
                "tokens": instructions_tokens,
                "detail": "AGENTS.md, append prompt, sticky rules",
            },
            {
                "name": "memory",
                "tokens": memory_tokens,
                "detail": "memory, profile, lessons, model overlay, MCP",
            },
            {
                "name": "skills",
                "tokens": skills_tokens,
                "detail": "skill index and tool guidance",
            },
            {
                "name": "tools",
                "tokens": tools_tokens,
                "detail": tools_detail,
            },
            {
                "name": "messages",
                "tokens": messages_tokens,
                "detail": f"{chat_count} messages ({counts['user']} user, {counts['assistant']} assistant)",
            },
        ]
        if tool_call_tokens:
            sections.append(
                {
                    "name": "tool calls",
                    "tokens": tool_call_tokens,
                    "detail": f"{tool_call_count} historical tool call argument blocks",
                }
            )
        if tool_result_tokens:
            sections.append(
                {
                    "name": "tool results",
                    "tokens": tool_result_tokens,
                    "detail": f"{inline_tools} inline, {stubbed_tools} stubbed (reopen with tool_output)",
                }
            )
        if image_tokens:
            sections.append(
                {
                    "name": "images",
                    "tokens": image_tokens,
                    "detail": f"{image_count} recent image attachments",
                }
            )
        if reasoning_tokens:
            sections.append(
                {
                    "name": "reasoning",
                    "tokens": reasoning_tokens,
                    "detail": "replayed assistant reasoning and provider items",
                }
            )
        if summary_tokens:
            sections.append(
                {
                    "name": "summary",
                    "tokens": summary_tokens,
                    "detail": "compacted transcript summary",
                }
            )
        return {
            "sections": sections,
            "total": sum(int(item["tokens"]) for item in sections),
            "context_window": usage.get("context_window"),
            "context_percent": usage.get("context_percent"),
            "provider_input_tokens": usage.get("context_tokens"),
            "cache_read_tokens": usage.get("cache_read_tokens", 0),
            "cache_write_tokens": usage.get("cache_write_tokens", 0),
            "cache_hit_percent": usage.get("cache_hit_percent"),
            "uncached_input_tokens": usage.get("uncached_input_tokens", 0),
            "cost": usage.get("cost", 0.0),
            "allowance": usage.get("allowance", 0.0),
        }

    def _context_window(self, model: str | None) -> int | None:
        if not model:
            return None
        provider, _, model_id = model.partition("/")
        if not provider or not model_id:
            return None
        catalog_model = self.registry.cached_model(provider, model_id)
        if catalog_model is not None and catalog_model.context_window:
            return catalog_model.context_window
        try:
            return load_profile(provider, model_id).context_window
        except (OSError, ValueError):
            return None

    def update_session(
        self,
        session_id: str,
        *,
        model: str | None = None,
        mode: str | None = None,
        title: str | None = None,
        effort: str | None = None,
    ) -> Session | None:
        if effort is not None:
            session = self.store.get_session(session_id)
            if session is None:
                return None
            metadata = dict(session.metadata)
            if effort == "off":
                metadata.pop("effort", None)
            else:
                metadata["effort"] = effort
            self.store.update_session(session_id, metadata=metadata)
        self.store.update_session(session_id, model=model, mode=mode, title=title)
        return self.store.get_session(session_id)

    def permission_mode(self) -> str:
        return self.config.permissions.mode

    def set_permission_mode(self, mode: str) -> str:
        if mode not in {"ask", "auto-edit", "yolo"}:
            raise ValueError(f"invalid permission mode: {mode}")
        self.config = self.config.model_copy(
            update={"permissions": self.config.permissions.model_copy(update={"mode": mode})}
        )
        self.loop.config = self.config
        return mode

    def fork_session(
        self,
        session_id: str,
        title: str | None = None,
        checkpoint_id: str | None = None,
    ) -> Session:
        if checkpoint_id:
            with self._exclusive_operation(session_id):
                return self._fork_session(session_id, title, checkpoint_id)
        return self._fork_session(session_id, title, checkpoint_id)

    def _fork_session(
        self, session_id: str, title: str | None, checkpoint_id: str | None
    ) -> Session:
        checkpoint = None
        if checkpoint_id:
            # Validate before creating anything so a rejected fork has no
            # side effects.
            checkpoint = self.store.get_checkpoint(checkpoint_id)
            if checkpoint is None or checkpoint["session_id"] != session_id:
                raise ValueError(f"Checkpoint not found: {checkpoint_id}")
        forked = self.store.fork_session(session_id, title=title)
        if checkpoint is not None:
            manager = CheckpointManager(Path(forked.cwd), session_id, store=self.store)
            try:
                if not manager.restore(checkpoint["commit_hash"]):
                    raise CheckpointError("Checkpoint restore is unavailable.")
            except CheckpointError as exc:
                self.store.delete_session(forked.id)
                raise ValueError(str(exc)) from exc
            self.store.append_trajectory(
                forked.id,
                {
                    "type": "rewind",
                    "checkpoint_id": checkpoint_id,
                    "commit": checkpoint["commit_hash"],
                    "source_session": session_id,
                },
            )
        return forked

    # ------------------------------------------------------------------
    # Checkpoints and context
    # ------------------------------------------------------------------
    def checkpoints(self, session_id: str) -> list[dict[str, Any]]:
        return self.store.list_checkpoints(session_id)

    def changes(
        self,
        session_id: str,
        *,
        scope: str,
        checkpoint_id: str | None = None,
        end_checkpoint_id: str | None = None,
        file_path: str | None = None,
    ) -> dict[str, Any]:
        session = self.store.get_session(session_id)
        if session is None:
            raise ValueError("Session not found")
        workspace = Path(session.cwd)
        policy = PermissionPolicy(workspace, self.config.permissions)
        base = end_id = None
        turn_base_commit = None
        manager: CheckpointManager | None = None

        # Git reads GIT_DIR/GIT_WORK_TREE from the daemon environment and follows
        # a workspace .git file to its target. Review requests must stay inside
        # the session workspace that the permission policy approved.
        environment = {
            key: value
            for key, value in os.environ.items()
            if key
            not in {
                "GIT_DIR",
                "GIT_WORK_TREE",
                "GIT_INDEX_FILE",
                "GIT_OBJECT_DIRECTORY",
                "GIT_ALTERNATE_OBJECT_DIRECTORIES",
                "GIT_COMMON_DIR",
            }
        }
        environment["GIT_OPTIONAL_LOCKS"] = "0"

        def git(*arguments: str) -> str:
            result = subprocess.run(
                [*prefix, *arguments],
                cwd=workspace,
                env=environment,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                encoding="utf-8",
                errors="replace",
                timeout=10,
                check=False,
            )
            if result.returncode:
                raise ValueError("Changes are unavailable for this workspace or checkpoint.")
            return result.stdout

        if scope == "restore":
            if file_path is not None or end_checkpoint_id is not None:
                raise ValueError("Restore preview requires only a checkpoint ID.")
            checkpoint = self.store.get_checkpoint(checkpoint_id) if checkpoint_id else None
            if checkpoint is None or checkpoint["session_id"] != session_id:
                raise ValueError("Checkpoint not found in this session.")
            manager = CheckpointManager(workspace, session_id, store=self.store)
            if not self.config.checkpoints.enabled or not manager.git_dir.is_dir():
                return {"scope": scope, "files": [], "available": False, "truncated": False}
            prefix = ["git", "--git-dir", str(manager.git_dir), "--work-tree", str(workspace)]
            refs = [str(checkpoint["commit_hash"])]
            base = checkpoint_id
            untracked = []
        elif scope == "turn":
            manager = CheckpointManager(workspace, session_id, store=self.store)
            turn = manager.turn_range(checkpoint_id, end_checkpoint_id)
            if turn is None:
                return {"scope": scope, "files": [], "available": False, "truncated": False}
            start, end = turn
            turn_base_commit = str(start["commit_hash"])
            base = start["id"]
            end_id = end["id"]
            if not manager.git_dir.is_dir():
                return {"scope": scope, "files": [], "available": False, "truncated": False}
            prefix = ["git", "--git-dir", str(manager.git_dir), "--work-tree", str(workspace)]
            refs = [str(start["commit_hash"]), str(end["commit_hash"])]
            untracked = []
        else:
            prefix = ["git"]
            resolved = workspace.resolve()
            top = Path(git("rev-parse", "--show-toplevel").strip()).resolve()
            if top != resolved and top not in resolved.parents:
                raise ValueError("Changes are unavailable for this workspace or checkpoint.")
            # A .git file may point at any repository. Accept a normal checkout,
            # a linked worktree whose back-pointer names this workspace, or a
            # submodule owned by an ancestor repository. Use the worktree root
            # so a session opened in a repository subdirectory still works.
            git_dir = Path(git("rev-parse", "--absolute-git-dir").strip()).resolve()
            root = top
            dot_git = (root / ".git").resolve()
            owned = git_dir == dot_git or root in git_dir.parents
            if not owned and (git_dir / "gitdir").is_file():
                try:
                    linked = Path(
                        (git_dir / "gitdir").read_text(encoding="utf-8").strip()
                    ).resolve()
                except OSError:
                    linked = None
                owned = linked == dot_git
            if (
                not owned
                and git_dir.parent.name == "modules"
                and git_dir.parent.parent.name == ".git"
            ):
                superproject = git_dir.parent.parent.parent
                owned = superproject == root or superproject in root.parents
            if not owned:
                raise ValueError("Changes are unavailable for this workspace or checkpoint.")
            head = subprocess.run(
                [*prefix, "rev-parse", "--verify", "--quiet", "HEAD"],
                cwd=workspace,
                env=environment,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
                check=False,
            )
            # An unborn branch has no HEAD; diff against the empty tree so
            # staged and untracked files still appear in the review.
            refs = (
                ["HEAD"]
                if head.returncode == 0
                else [git("hash-object", "-t", "tree", "--stdin").strip()]
            )
            untracked = git("ls-files", "--others", "--exclude-standard", "-z").split("\0")[:-1]
        renames = "--no-renames" if scope == "restore" else "--find-renames"
        diff = ["diff", "--no-ext-diff", "--no-textconv", renames, "--relative"]
        entries = iter(git(*diff, "--name-status", "-z", *refs, "--").split("\0")[:-1])
        paths: list[tuple[str, str, str | None]] = []
        for status in entries:
            first = next(entries)
            if status.startswith(("R", "C")):
                paths.append((status[0], next(entries), first))
            else:
                paths.append((status[0], first, None))
        paths.extend(("?", path, None) for path in untracked)
        if scope == "restore":
            # A reset also changes index entries that may not appear in the live diff.
            indexed = git(
                "diff",
                "--cached",
                "--no-ext-diff",
                "--no-textconv",
                "--no-renames",
                "--name-only",
                "-z",
                *refs,
                "--",
            ).split("\0")[:-1]
            known = {name for _, path, old in paths for name in (path, old) if name}
            paths.extend(("M", path, None) for path in indexed if path not in known)
        files = []
        blocked = False
        for status, path, old_path in paths[:100]:
            if file_path is not None and path != file_path:
                continue
            if (
                scope == "turn"
                and manager is not None
                and turn_base_commit is not None
                and status in {"A", "D", "M"}
                and file_path is None
            ):
                # Historical diffs are immutable. Hide only files whose live bytes/mode
                # have actually returned to the selected turn's original snapshot.
                try:
                    if UndoSelection.is_restored(manager, policy, turn_base_commit, path):
                        continue
                except (UndoUnavailable, OSError, subprocess.SubprocessError):
                    pass
            actual_paths = [path, old_path] if old_path else [path]
            if any(
                policy.check(
                    PermissionRequest(
                        tool="read_file",
                        kind="read",
                        path=str(workspace / name),
                        preview="Review changes",
                    )
                )
                != "allow"
                for name in actual_paths
            ):
                blocked = True
                continue
            patch = (
                ""
                if status == "?" or file_path is None
                else git(*diff, *refs, "--", *(f":(literal){name}" for name in actual_paths))
            )
            files.append(
                {
                    "path": path,
                    "old_path": old_path,
                    "status": status,
                    "patch": redact_secrets(patch)[:24_000],
                    "truncated": len(patch) > 24_000,
                }
            )
        return {
            "scope": scope,
            "files": files,
            "base": base,
            "end": end_id,
            "available": True,
            "truncated": len(paths) > 100 or (scope == "restore" and blocked),
        }

    def selected_undo(self, session_id: str, request: SelectedUndoRequest) -> dict[str, Any]:
        if (request.action == "apply") != (request.token is not None):
            raise UndoUnavailable("Applying selected undo requires a reviewed preview token.")
        operation = (
            self._exclusive_operation(session_id)
            if request.action == "apply"
            else contextlib.nullcontext()
        )
        with operation:
            session = self.store.get_session(session_id)
            if session is None:
                raise UndoUnavailable("Session not found.")
            if session.mode == "plan":
                raise UndoUnavailable("Switch to build mode before undoing changes.")
            workspace = Path(session.cwd).resolve()
            if not self.config.checkpoints.enabled:
                raise UndoUnavailable("Selected undo requires checkpoints.")
            manager = CheckpointManager(workspace, session_id, store=self.store)
            selection = UndoSelection.load(
                manager,
                PermissionPolicy(workspace, self.config.permissions),
                request.base,
                request.end,
                request.path,
            )
            if request.action == "choices":
                return {"hunks": selection.choices()}
            plan = selection.plan(request.hunk)
            patch, token = plan.preview()
            if request.action == "preview":
                return {"patch": patch, "token": token}
            if token != request.token:
                raise UndoConflict("This file changed. Open a new undo preview.")

            def snapshot() -> str:
                checkpoint = manager.snapshot("before selected undo", allow_empty=True)
                if checkpoint is None:
                    raise UndoUnavailable("Could not preserve a checkpoint before selected undo.")
                return checkpoint

            checkpoint = plan.apply(snapshot)
            self.store.append_trajectory(
                session.id,
                {
                    "type": "selected_undo",
                    "checkpoint_id": checkpoint,
                    "base": request.base,
                    "end": request.end,
                    "path": request.path,
                    "hunk": request.hunk,
                },
            )
            return {"checkpoint_id": checkpoint}

    def create_checkpoint(self, session_id: str, label: str | None = None) -> dict[str, Any]:
        with self._exclusive_operation(session_id):
            return self._create_checkpoint(session_id, label)

    def _create_checkpoint(self, session_id: str, label: str | None) -> dict[str, Any]:
        session = self.store.get_session(session_id)
        if session is None:
            raise ValueError(f"Session not found: {session_id}")
        manager = CheckpointManager(Path(session.cwd), session.id, store=self.store)
        checkpoint_id = manager.snapshot(label or "manual checkpoint", allow_empty=True)
        if checkpoint_id is None:
            raise ValueError("Checkpoint could not be created")
        checkpoint = self.store.get_checkpoint(checkpoint_id)
        if checkpoint is None:
            raise ValueError("Checkpoint metadata is missing")
        return checkpoint

    def rewind(
        self,
        session_id: str,
        *,
        checkpoint_id: str | None = None,
        steps: int = 1,
        confirm: bool = False,
    ) -> dict[str, Any]:
        with self._exclusive_operation(session_id):
            return self._rewind(
                session_id, checkpoint_id=checkpoint_id, steps=steps, confirm=confirm
            )

    def _rewind(
        self, session_id: str, *, checkpoint_id: str | None, steps: int, confirm: bool
    ) -> dict[str, Any]:
        session = self.store.get_session(session_id)
        if session is None:
            raise ValueError(f"Session not found: {session_id}")
        checkpoints = self.store.list_checkpoints(session_id)
        if checkpoint_id:
            checkpoint = self.store.get_checkpoint(checkpoint_id)
            if checkpoint is None or checkpoint["session_id"] != session_id:
                raise ValueError(f"Checkpoint not found: {checkpoint_id}")
        else:
            index = len(checkpoints) - 1 - max(steps, 1)
            if index < 0:
                raise ValueError("No previous checkpoint is available")
            checkpoint = checkpoints[index]
        if not confirm:
            raise ConfirmationRequired(checkpoint)
        manager = CheckpointManager(Path(session.cwd), session.id, store=self.store)
        try:
            if not manager.restore(checkpoint["commit_hash"]):
                raise ValueError("Checkpoint restore is unavailable.")
        except CheckpointError as exc:
            raise ValueError(str(exc)) from exc
        self.store.append_trajectory(
            session_id,
            {
                "type": "rewind",
                "checkpoint_id": checkpoint["id"],
                "commit": checkpoint["commit_hash"],
            },
        )
        return checkpoint

    async def compact_session(self, session_id: str) -> dict[str, Any]:
        with self._exclusive_operation(session_id):
            return await self._compact_session(session_id)

    async def _compact_session(self, session_id: str) -> dict[str, Any]:
        session = self.store.get_session(session_id)
        if session is None:
            raise ValueError(f"Session not found: {session_id}")
        through = self.store.max_message_seq(session_id)
        metadata = session.metadata or {}
        previous = str(metadata.get("context_summary", ""))
        messages = self.store.get_context_messages(session_id)
        if previous and messages and messages[0].role == "system":
            messages = messages[1:]
        todo_text = "\n".join(
            f"[{item.get('status', 'pending')}] {item.get('content', '')}"
            for item in metadata.get("todos", [])
            if isinstance(item, dict)
        )
        before = sum(estimate_tokens(message.content or "") for message in messages)
        if previous:
            before += estimate_tokens(previous)
        stored_memory = metadata.get("working_memory")
        working_memory_data = stored_memory if isinstance(stored_memory, dict) else None
        working_memory = render_working_memory(working_memory_data) if working_memory_data else ""
        fast_stream: FastCompactor | None = None
        if self.config.roles.fast:

            async def emit(_event) -> None:
                return None

            async def _fast_stream(prompt_messages: list[Message]) -> StreamOutcome:
                return await self.router.stream(
                    "fast",
                    messages=prompt_messages,
                    tools=[],
                    session_id=session_id,
                    emit=emit,
                    temperature=0.0,
                    max_tokens=1200,
                )

            fast_stream = _fast_stream
        result = await compact_messages(
            messages=messages,
            todo_text=todo_text,
            previous_summary=previous,
            working_memory=working_memory,
            max_chars=self.config.context.summary_max_chars,
            working_memory_data=working_memory_data,
            fast_stream=fast_stream,
        )
        summary = result.summary
        self.store.set_context_summary(session_id, summary, through)
        usage = result.usage
        if usage.input_tokens or usage.output_tokens or usage.allowance:
            self.store.record_usage(
                session_id=session_id,
                step_id="compact",
                provider=None,
                model=session.model,
                usage=usage,
            )
        after = estimate_tokens(summary)
        return {
            "summary": summary,
            "through_seq": through,
            "before_tokens": before,
            "after_tokens": after,
        }

    def evolution_diff(self, tag: str | None = None) -> dict[str, Any]:
        import re

        state = load_state()
        repo = HarnessRepository(harness_dir())
        target = tag or state.tag or repo.latest_evolution_tag()
        if not target:
            return {"tag": None, "previous_tag": None, "diff": "", "truncated": False}
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", target):
            raise ValueError("invalid evolution tag")
        if not (repo.root / ".git").exists():
            return {"tag": target, "previous_tag": None, "diff": "", "truncated": False}
        previous = repo.previous_revision(target)
        base = previous or f"{target}^"
        result = subprocess.run(
            ["git", "diff", "--no-color", f"{base}..{target}"],
            cwd=repo.root,
            capture_output=True,
            text=True,
        )
        diff = result.stdout if result.returncode == 0 else ""
        truncated = len(diff) > 60_000
        if truncated:
            diff = diff[:60_000] + "\n... diff truncated\n"
        return {
            "tag": target,
            "previous_tag": previous,
            "diff": diff,
            "truncated": truncated,
        }

    def plan(self, session_id: str) -> dict[str, Any]:
        session = self.store.get_session(session_id)
        if session is None:
            raise ValueError(f"Session not found: {session_id}")
        path = Path(session.cwd) / ".siwah" / "plan.md"
        try:
            content = path.read_text(encoding="utf-8")
        except OSError:
            content = ""
        return {"path": str(path), "content": content, "exists": bool(content)}

    def tool_output(self, session_id: str, tool_call_id: str) -> dict[str, Any]:
        record = self.store.get_tool_call(tool_call_id)
        if record is None or record["session_id"] != session_id:
            raise ValueError(f"Tool call not found: {tool_call_id}")
        result = record.get("result") or {}
        data = result.get("data") if isinstance(result, dict) else {}
        if isinstance(data, dict) and isinstance(data.get("full_output"), str):
            output = data["full_output"]
        elif isinstance(result, dict):
            output = str(result.get("output", ""))
        else:
            output = ""
        return {
            "tool_call_id": tool_call_id,
            "name": record["name"],
            "output": output,
            "handle": data.get("handle") if isinstance(data, dict) else None,
        }

    def skills(self, workspace: Path | None = None) -> list[Any]:
        return list_skills(workspace)

    def skill(self, name: str, workspace: Path | None = None) -> Any:
        return read_skill(name, workspace)

    def memory(self, cwd: str | None = None) -> Any:
        workspace = Path(cwd or Path.cwd()).expanduser().resolve()
        if not workspace.is_dir():
            raise ValueError(f"Workspace does not exist: {workspace}")
        return read_memory(workspace)

    def learning(self, cwd: str | None = None) -> dict[str, Any]:
        workspace = Path(cwd or Path.cwd()).expanduser().resolve()
        if not workspace.is_dir():
            raise ValueError(f"Workspace does not exist: {workspace}")
        usage = load_usage()
        state = load_state()
        return {
            "skills": [
                {
                    "name": skill.name,
                    "description": skill.description,
                    "state": str(usage.get(skill.name, {}).get("state") or "active"),
                    "use_count": int(usage.get(skill.name, {}).get("use_count", 0)),
                    "created_by": str(usage.get(skill.name, {}).get("created_by") or "unknown"),
                }
                for skill in list_skills(workspace, include_archived=True)
            ],
            "lessons": [
                {
                    "cue": lesson.cue,
                    "lesson": lesson.lesson,
                    "confidence": lesson.confidence,
                    "source": lesson.source,
                    "created": lesson.created,
                }
                for lesson in read_lessons(workspace)
            ],
            "evolution_tag": state.tag,
            "evolution_status": state.status,
        }

    def init_memory(self, cwd: str) -> Any:
        workspace = Path(cwd).expanduser().resolve()
        if not workspace.is_dir():
            raise ValueError(f"Workspace does not exist: {workspace}")
        init_project_memory(workspace)
        return init_agents_file(workspace)

    def write_quick_note(self, content: str) -> Any:
        return quick_note(content)

    async def files(self, session_id: str, limit: int = 500) -> list[str]:
        session = self.store.get_session(session_id)
        if session is None:
            raise ValueError(f"Session not found: {session_id}")
        return await self.files_for_cwd(session.cwd, limit)

    async def files_for_cwd(self, cwd: str, limit: int = 500) -> list[str]:
        return await asyncio.to_thread(_list_files, Path(cwd), limit)

    def set_default_effort(self, effort: str | None) -> str | None:
        normalized = effort.strip().lower() if effort else None
        if normalized in {"", "default", "none", "off"}:
            normalized = None
        try:
            update_agent_effort(normalized)
        except (OSError, ValueError) as exc:
            raise ValueError(f"Could not save effort: {exc}") from exc
        self.config = self.config.model_copy(
            update={"agent": self.config.agent.model_copy(update={"effort": normalized})}
        )
        self.loop.config = self.config
        return normalized

    def auth_status(self) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for name, provider in self.config.providers.items():
            env_name = provider.auth.env
            chatgpt = supports_chatgpt_login(provider)
            openrouter = supports_browser_login(provider)
            result.append(
                {
                    "provider": name,
                    "api": provider.api,
                    "scheme": provider.auth.scheme,
                    "env": env_name,
                    "env_set": bool(env_name and os.environ.get(env_name)),
                    "file_set": self._chatgpt_connected()
                    if chatgpt
                    else self.auth.configured(name),
                    "browser_login": chatgpt or openrouter,
                    "browser_method": "chatgpt"
                    if chatgpt
                    else "openrouter"
                    if openrouter
                    else None,
                }
            )
        return result

    def team_board(self, session_id: str) -> dict[str, Any]:
        from ..core.team import load_board, team_id_for

        team_id = team_id_for(self.store, session_id)
        board = load_board(team_id)
        for member in board.members:
            child = self.store.get_session(member.session_id)
            if child is not None:
                member.status = child.status
        return board.model_dump(mode="json")

    def auth_login(self, provider: str, api_key: str) -> None:
        if provider not in self.config.providers:
            raise ValueError(f"Unknown provider: {provider}")
        if supports_chatgpt_login(self.config.providers[provider]):
            raise ValueError("Sign in with ChatGPT in your browser.")
        self.auth.save_key(provider, api_key)
        self.registry.invalidate_catalog(provider)

    async def run_shell(
        self, session_id: str, command: str, *, approved: bool = False, timeout_s: float = 120.0
    ) -> dict[str, Any]:
        with self._exclusive_operation(session_id):
            return await self._run_shell(
                session_id, command, approved=approved, timeout_s=timeout_s
            )

    async def _run_shell(
        self, session_id: str, command: str, *, approved: bool, timeout_s: float
    ) -> dict[str, Any]:
        session = self.store.get_session(session_id)
        if session is None:
            raise ValueError(f"Session not found: {session_id}")
        workspace = Path(session.cwd).resolve()
        policy = PermissionPolicy(workspace, self.config.permissions)
        request = PermissionRequest(
            tool="bash",
            kind="bash",
            command=command,
            preview=f"$ {redact_secrets(command)}",
        )
        decision = policy.check(request)
        if decision == "deny":
            raise ShellDenied("Command denied by policy")
        if decision == "ask" and not approved:
            raise ShellPermissionRequired(request.preview)

        async def approver(_request: PermissionRequest) -> Approval:
            return Approval(decision="once")

        context = ToolContext(
            workspace=workspace,
            policy=policy,
            session_id=session_id,
            agent_config=self.config.agent,
            approver=approver,
            router=self.router,
            sandbox=Sandbox(self.config.sandbox, cwd=workspace)
            if self.config.sandbox.enabled
            else None,
        )
        result = await BashTool().run(context, command=command, timeout_s=timeout_s)
        return {
            "ok": result.ok,
            "output": result.output,
            "exit_code": (result.data or {}).get("exit_code") if result.ok else None,
        }

    async def start_cron(self) -> None:
        """Start the opt-in local scheduler after the event loop is running."""

        await self.cron.start()

    async def close(self) -> None:
        with self._operation_lock:
            self._closing = True
            tasks = [*self._tasks.values(), *self._background_tasks]
            for retry in self._queue_retries.values():
                retry.cancel()
            self._queue_retries.clear()
            for retry in self._background_retries.values():
                retry.cancel()
            self._background_retries.clear()
            self._background_pending.clear()
            self._task_budgets.clear()
        for task in tasks:
            task.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        await self.cron.stop()
        await self.loop.close_jobs()
        await self.registry.aclose()
        self.store.close()


class SessionBusy(RuntimeError):
    """A workspace mutation conflicts with a run or another reserved operation."""


def _overlaps(left: Path, right: Path) -> bool:
    return left.is_relative_to(right) or right.is_relative_to(left)


def _list_files(root: Path, limit: int) -> list[str]:
    try:
        completed = subprocess.run(
            ["git", "-C", str(root), "-c", "core.quotepath=false", "ls-files", "-z"],
            capture_output=True,
            timeout=10,
            check=False,
        )
        if completed.returncode == 0:
            decoded = completed.stdout.decode("utf-8", errors="replace")
            files = [name for name in decoded.split("\0") if name]
            if files:
                return files[:limit]
    except (OSError, subprocess.SubprocessError):
        pass
    files: list[str] = []
    skip = {".git", "node_modules", ".venv", "venv", "dist", "build", "__pycache__"}
    for directory, dirnames, filenames in os.walk(root):
        dirnames[:] = [name for name in dirnames if name not in skip]
        for name in filenames:
            path = Path(directory) / name
            files.append(str(path.relative_to(root)).replace("\\", "/"))
            if len(files) >= limit:
                return files
    return files


__all__ = [
    "ConfigError",
    "DaemonRuntime",
    "ShellDenied",
    "ShellPermissionRequired",
]

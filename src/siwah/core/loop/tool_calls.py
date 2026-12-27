"""Tool-call validation, dispatch, permissions, and result pairing."""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from itertools import groupby

from ...config import Config
from ...harness.memory import redact_secrets
from ...hooks import HookManager
from ...permissions.policy import Approval, PermissionRequest, is_risky_command
from ...tools.base import (
    MAX_INLINE_TOOL_OUTPUT_CHARS,
    ToolContext,
    ToolRegistry,
    ToolResult,
    bound_offloaded_preview,
)
from ...tools.filestate import FileStateCache
from ..context import write_tool_output
from ..storage import Session, Store
from ..task_budget import TaskBudget
from ..timing import timed
from ..types import SUPERSEDED_TOOL_MESSAGE, Message, ToolCall
from ..verify import VerifyReport, evaluate_verification
from .arguments import _arguments_summary, edit_diff
from .models import EventSink, PermissionResolver
from .progress import FILE_CHANGE_TOOLS
from .state import emit_checkpoint

_MAX_PARALLEL_READS = 4


@dataclass
class LoopToolContext(ToolContext):
    """Observe the real tool authorization without duplicating its request."""

    before_mutation: Callable[[PermissionRequest], Awaitable[None]] | None = None
    verify_pre_existing: bool = False
    verify_pre_existing_nudged: bool = False

    async def authorize(self, request: PermissionRequest) -> tuple[bool, str | None]:
        allowed, reason = await super().authorize(request)
        if allowed and self.before_mutation is not None:
            await self.before_mutation(request)
        return allowed, reason


async def post_edit_diagnostics(context: ToolContext, call: ToolCall, result: ToolResult) -> str:
    if call.name not in {"edit_file", "write_file"} or not result.ok:
        return ""
    raw = call.arguments.get("path")
    if not isinstance(raw, str) or not raw:
        return ""
    try:
        path = context.policy.resolve(raw, write=False)
    except Exception:
        return ""
    if not path.is_file():
        return ""
    try:
        from ...repo.lsp import auto_diagnostics, format_diagnostics

        values = await auto_diagnostics(path, context.workspace, timeout=3.0)
    except Exception:
        return ""
    if not values:
        return ""
    formatted = format_diagnostics(context.workspace, path, values)
    return f"[LSP diagnostics for {path.name}]\n{formatted}" if formatted else ""


class ToolCallExecutor:
    """Execute tool calls, persist results, and publish tool protocol events."""

    def __init__(
        self,
        *,
        config: Config,
        store: Store,
        tools: ToolRegistry,
        session: Session,
        context: LoopToolContext,
        messages: list[Message],
        emit: EventSink,
        permission_resolver: PermissionResolver | None,
    ) -> None:
        self.config = config
        self.store = store
        self.tools = tools
        self.session = session
        self.context = context
        self.messages = messages
        self.emit = emit
        self.permission_resolver = permission_resolver

    async def _emit_checkpoint(self, checkpoint_id: str) -> None:
        await emit_checkpoint(self.store, checkpoint_id, self.emit)

    async def verify_tool_changes(self, context: LoopToolContext | None = None) -> str:
        target = context if context is not None else self.context
        assert target.verifier is not None
        await self.emit("verifier", {"status": "running"})
        report: VerifyReport = await timed("verifier", target.verifier.run())
        failures = report.new_failures(target.verify_baseline)
        outcome = evaluate_verification(report, target.verify_baseline)
        summary = outcome.summary
        target.verify_report = report.model_copy(update={"summary": summary})
        target.verify_failed = outcome.failed
        target.verify_pre_existing = outcome.pre_existing
        self.store.append_trajectory(
            target.session_id,
            {"type": "verification", "verdict": outcome.verdict, "summary": summary[:2000]},
        )
        await self.emit(
            "verifier",
            {
                "status": report.status,
                "verdict": outcome.verdict,
                "summary": summary[:6000],
                "new_failures": [item.name for item in failures],
            },
        )
        return summary

    async def run_batch(
        self,
        calls: list[ToolCall],
        assistant_message_id: str,
        steering_waiting: Callable[[], bool] | None = None,
        *,
        task_budget: TaskBudget | None = None,
        transform_result: Callable[[ToolCall, ToolResult], ToolResult] | None = None,
    ) -> list[ToolResult]:
        context = self.context
        hooks = context.hooks
        can_parallelize = hooks is None or (
            isinstance(hooks, HookManager)
            and not any(hook.event in {"PreToolUse", "PostToolUse"} for hook in hooks.hooks)
        )

        def parallel_read(call: ToolCall) -> bool:
            if not can_parallelize:
                return False
            tool = self.tools.get(call.name)
            return tool is not None and tool.is_concurrency_safe(call.arguments)

        # The CLI and TUI present one permission dialog at a time.
        approval_lock = asyncio.Lock()

        results: list[ToolResult] = []

        def stop_reason() -> str | None:
            if task_budget is not None and task_budget.exhausted:
                return task_budget.stop_message
            if steering_waiting is not None and steering_waiting():
                return SUPERSEDED_TOOL_MESSAGE
            return None

        async def skip_remaining(reason: str, *, verify_pending: bool = False) -> list[ToolResult]:
            detail = reason
            if verify_pending and self.config.verify.auto and context.verifier is not None:
                detail += "\n\n" + await self.verify_tool_changes(context)
            for call in calls[len(results) :]:
                result = ToolResult.failure(detail)
                detail = reason
                await self.record_tool_call(
                    call,
                    result,
                    0.0,
                    assistant_message_id,
                    skipped=True,
                )
                results.append(result)
            return results

        for is_read, group in groupby(calls, key=parallel_read):
            batch = list(group)
            if is_read and len(batch) > 1:
                for offset in range(0, len(batch), _MAX_PARALLEL_READS):
                    if detail := stop_reason():
                        return await skip_remaining(detail)
                    chunk = batch[offset : offset + _MAX_PARALLEL_READS]
                    read_contexts = [
                        replace(
                            context,
                            read_hashes={},
                            file_states=FileStateCache.load(context.file_states),
                        )
                        for _ in chunk
                    ]
                    async with asyncio.TaskGroup() as workers:
                        tasks = [
                            workers.create_task(
                                self.execute_call(
                                    context=read_context,
                                    call=call,
                                    assistant_message_id=assistant_message_id,
                                    approval_lock=approval_lock,
                                )
                            )
                            for call, read_context in zip(chunk, read_contexts, strict=True)
                        ]
                    for call, task, read_context in zip(chunk, tasks, read_contexts, strict=True):
                        result, ms = task.result()
                        if transform_result is not None:
                            result = transform_result(call, result)
                        context.read_hashes.update(read_context.read_hashes)
                        context.file_states.merge(read_context.file_states)
                        await self.record_tool_call(call, result, ms, assistant_message_id)
                        results.append(result)
                continue
            pending = False
            for index, call in enumerate(batch):
                if detail := stop_reason():
                    return await skip_remaining(detail, verify_pending=pending)
                defer = (
                    call.name in FILE_CHANGE_TOOLS
                    and index + 1 < len(batch)
                    and batch[index + 1].name in FILE_CHANGE_TOOLS
                )
                result, ms = await self.execute_call(
                    context=context,
                    call=call,
                    assistant_message_id=assistant_message_id,
                    defer_verification=defer,
                    pending_file_verification=pending,
                )
                if transform_result is not None:
                    result = transform_result(call, result)
                pending = defer and (pending or result.ok)
                await self.record_tool_call(call, result, ms, assistant_message_id)
                results.append(result)
        return results

    async def execute_call(
        self,
        *,
        context: LoopToolContext,
        call: ToolCall,
        assistant_message_id: str,
        defer_verification: bool = False,
        pending_file_verification: bool = False,
        approval_lock: asyncio.Lock | None = None,
    ) -> tuple[ToolResult, float]:
        session = self.session
        emit = self.emit
        permission_resolver = self.permission_resolver
        started = time.perf_counter()
        await emit(
            "tool.start",
            {
                "message_id": assistant_message_id,
                "tool_call_id": call.id,
                "name": call.name,
                "arguments_summary": _arguments_summary(call.name, call.arguments),
            },
        )
        if session.mode == "plan" and (
            (tool := self.tools.get(call.name)) is None or not tool.plan_mode
        ):
            result = ToolResult.failure(
                f"Tool {call.name} is unavailable in plan mode; switch to build mode first."
            )
        elif not call.arguments_valid:
            result = ToolResult.failure(
                "Invalid tool-call JSON arguments. Re-emit the tool call with valid JSON."
            )
        else:

            async def prompt_approval(request: PermissionRequest) -> Approval:
                request_id = f"perm_{uuid.uuid4().hex}"
                await emit(
                    "permission.request",
                    {
                        "request_id": request_id,
                        "tool_call_id": call.id,
                        "tool": request.tool,
                        "kind": request.kind,
                        "preview": request.preview,
                        "patterns": request.patterns,
                        "choices": ["once", "session", "always", "deny"],
                    },
                )
                if permission_resolver is None:
                    approval = Approval(decision="deny", reason="No approver available")
                else:
                    try:
                        approval = await timed(
                            "permission", permission_resolver(request, request_id)
                        )
                    except asyncio.CancelledError:
                        # Close the prompt in the public stream before the loop
                        # publishes run.end. The approval future is gone.
                        await emit(
                            "permission.resolved",
                            {
                                "request_id": request_id,
                                "decision": "deny",
                                "reason": "Run cancelled",
                            },
                        )
                        raise
                await emit(
                    "permission.resolved",
                    {
                        "request_id": request_id,
                        "decision": approval.decision,
                        "reason": approval.reason,
                    },
                )
                return approval

            async def approver(request: PermissionRequest) -> Approval:
                if approval_lock is None:
                    return await prompt_approval(request)
                async with approval_lock:
                    decision = context.policy.check(request)
                    if decision == "allow":
                        return Approval(decision="once")
                    if decision == "deny":
                        return Approval(decision="deny", reason="Permission denied by policy")
                    return await prompt_approval(request)

            context.approver = approver
            context.tool_call_id = call.id

            async def before_mutation(request: PermissionRequest) -> None:
                if request.tool != call.name:
                    return
                if (
                    request.kind == "bash"
                    and call.name == "bash"
                    and context.checkpointer is not None
                    and is_risky_command(request.command or "")
                ):
                    checkpoint_id = await timed(
                        "checkpoint",
                        asyncio.to_thread(
                            context.checkpointer.snapshot, "before risky bash", allow_empty=True
                        ),
                    )
                    if checkpoint_id:
                        await self._emit_checkpoint(checkpoint_id)
                if (
                    self.config.verify.auto
                    and request.kind == "write"
                    and call.name in FILE_CHANGE_TOOLS | {"task"}
                    and context.verifier is not None
                    and context.verify_baseline is None
                ):
                    await emit("verifier", {"status": "baseline"})
                    context.verify_baseline = await timed("verifier", context.verifier.run())

            pre_hook = None
            if context.hooks is not None:
                pre_hook = await timed(
                    "hook",
                    context.hooks.run(
                        "PreToolUse",
                        {
                            "session_id": session.id,
                            "tool": call.name,
                            "arguments": call.arguments,
                            "cwd": str(context.workspace),
                        },
                    ),
                )
            if pre_hook is not None and pre_hook.allow is False:
                result = ToolResult.failure(pre_hook.reason or "Denied by PreToolUse hook")
            else:
                context.before_mutation = before_mutation
                try:
                    result = await timed(
                        "tool", self.tools.execute(call.name, context, call.arguments)
                    )
                finally:
                    context.before_mutation = None
            if context.hooks is not None:
                hook_result = await timed(
                    "hook",
                    context.hooks.run(
                        "PostToolUse",
                        {
                            "session_id": session.id,
                            "tool": call.name,
                            "arguments": call.arguments,
                            "ok": result.ok,
                            "output": result.output[:4_000],
                        },
                    ),
                )
                if hook_result.context:
                    result = result.model_copy(
                        update={"output": result.output + "\n\n" + hook_result.context}
                    )
        if (
            self.config.verify.auto
            and context.verifier is not None
            and not defer_verification
            and (
                pending_file_verification
                or (call.name in FILE_CHANGE_TOOLS and result.ok)
                or (call.name == "task" and (result.data or {}).get("writable"))
            )
        ):
            summary = await self.verify_tool_changes(context)
            result = result.model_copy(update={"output": result.output + "\n\n" + summary})
        if (
            call.arguments_valid
            and session.mode != "plan"
            and context.checkpointer is not None
            and call.name in FILE_CHANGE_TOOLS | {"bash", "task"}
        ):
            checkpoint_id = await timed(
                "checkpoint",
                asyncio.to_thread(context.checkpointer.snapshot, f"{call.name}:{call.id}"),
            )
            if checkpoint_id:
                await self._emit_checkpoint(checkpoint_id)

        if call.name == "memory_write" and result.ok:
            context.memory_writes += 1
        return result, round((time.perf_counter() - started) * 1000, 2)

    async def record_tool_call(
        self,
        call: ToolCall,
        result: ToolResult,
        duration_ms: float,
        assistant_message_id: str,
        *,
        skipped: bool = False,
        cancelled: bool = False,
    ) -> None:
        context = self.context
        status = (
            "cancelled" if cancelled else "skipped" if skipped else "ok" if result.ok else "error"
        )
        self.store.record_tool_call(
            session_id=self.session.id,
            tool_call_id=call.id,
            message_id=assistant_message_id,
            name=call.name,
            arguments=call.arguments,
            result=result.model_dump(mode="json", exclude={"attachments"}),
            status=status,
            duration_ms=duration_ms,
        )
        self.store.append_trajectory(
            self.session.id,
            {
                "type": "tool",
                "tool_call_id": call.id,
                "name": call.name,
                "arguments": call.arguments,
                "result": result.model_dump(mode="json", exclude={"attachments"}),
                "duration_ms": duration_ms,
            },
        )
        content = result.output
        if not result.ok and result.error and result.error not in content:
            content = f"{content}\n\n[error] {result.error}".strip()
        diagnostics = await post_edit_diagnostics(context, call, result)
        if diagnostics:
            content = f"{content}\n\n{diagnostics}".strip()
        data = result.data if isinstance(result.data, dict) else {}
        limit = min(context.agent_config.tool_output_limit, MAX_INLINE_TOOL_OUTPUT_CHARS)
        if len(content) > limit:
            if call.name == "tool_output":
                content = content[:limit]
            else:
                handle = str(data.get("handle") or call.id)
                if not data.get("handle") and context.session_id:
                    write_tool_output(context.session_id, handle, content)
                    data = {**data, "handle": handle}
                content = bound_offloaded_preview(content, limit, handle)
        tool_message = Message(role="tool", content=redact_secrets(content), tool_call_id=call.id)
        self.store.append_message(self.session.id, tool_message)
        self.messages.append(tool_message)
        if result.attachments:
            attachment_message = Message(
                role="user",
                content=f"[{call.name}] attached media for {call.id}",
                attachments=result.attachments,
            )
            self.store.append_message(self.session.id, attachment_message)
            self.messages.append(attachment_message)
        full_output = data.get("full_output") if isinstance(data, dict) else None
        output_for_client = full_output if isinstance(full_output, str) else result.output
        await self.emit(
            "tool.end",
            {
                "message_id": assistant_message_id,
                "tool_call_id": call.id,
                "name": call.name,
                "status": status,
                **(
                    {"arguments_summary": _arguments_summary(call.name, call.arguments)}
                    if skipped or cancelled
                    else {}
                ),
                "duration_ms": duration_ms,
                "output": output_for_client,
                "output_summary": result.output[:2000],
                "output_handle": data.get("handle") if isinstance(data, dict) else None,
                "edited": bool(data.get("edited")) if isinstance(data, dict) else False,
                "error": result.error,
                "error_kind": result.error_kind,
            },
        )
        if call.name == "todo":
            await self.emit(
                "todo.update",
                {"items": [item.model_dump(mode="json") for item in context.todos]},
            )
        if call.name in FILE_CHANGE_TOOLS and result.ok:
            patch = data.get("diff") if isinstance(data, dict) else None
            if (not isinstance(patch, str) or not patch) and call.name == "edit_file":
                old = str(call.arguments.get("old_string", ""))
                new = str(call.arguments.get("new_string", ""))
                path = str(call.arguments.get("path", ""))
                patch = edit_diff(path, old, new)
            # write_file of a new (or unchanged) file has no patch. Synthesizing
            # one from empty old/new strings produced a bogus empty +/- card.
            if isinstance(patch, str) and patch:
                await self.emit(
                    "diff",
                    {
                        "path": str(call.arguments.get("path", "")),
                        "patch": patch,
                        "view_hint": "auto",
                    },
                )

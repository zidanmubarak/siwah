"""Recovery, stall handling, nudges, and error finalization for the agent loop."""

from __future__ import annotations

import uuid
from functools import partial
from typing import TYPE_CHECKING

from ...providers.base import ProviderError
from ...redaction import redact_secrets
from ...tools.base import ToolContext, ToolRegistry, ToolResult
from ..storage import Session
from ..task_budget import TaskBudget, TaskBudgetExceeded, budgeted_stream
from ..types import Message, ToolCall
from .models import EventSink, RunResult
from .progress import FINISHED_TODO_STATUSES, exploration_nudge
from .state import persist_file_states, runtime_notice, session_hooks, sync_todos
from .streaming import provider_event_emit

if TYPE_CHECKING:
    from .agent import AgentLoop
    from .tool_calls import ToolCallExecutor

CANCELLED_TOOL_MESSAGE = (
    "Run cancelled before this tool result was recorded. The workspace may already "
    "contain a change; re-check it before retrying."
)


def mentions_verification_failure(text: str) -> bool:
    """Return True when the answer names the pre-existing verification failure."""
    lowered = text.casefold()
    if any(
        marker in lowered
        for marker in (
            "unverified",
            "not verified",
            "could not run",
            "couldn't run",
            "checks failed",
            "tests failed",
        )
    ):
        return True
    if "fail" not in lowered and "broken" not in lowered:
        return False
    return any(
        marker in lowered
        for marker in (
            "pre-existing",
            "preexisting",
            "pre existing",
            "existing",
            "baseline",
            "before",
            "already",
            "unrelated",
            "unchanged",
        )
    )


async def settle_cancelled_calls(
    executor: ToolCallExecutor,
    calls: list[ToolCall],
    assistant_message_id: str | None,
) -> None:
    """Close the tool-call protocol for calls interrupted by cancellation.

    Providers reject an assistant message whose tool calls have no matching
    tool result. Persist a cancellation result for every call that did not
    reach ``record_tool_call`` so the session can be resumed safely.
    """

    if not calls:
        return
    recorded = {
        message.tool_call_id
        for message in executor.messages
        if message.role == "tool" and message.tool_call_id
    }
    for call in calls:
        if call.id in recorded:
            continue
        await executor.record_tool_call(
            call,
            ToolResult.failure(CANCELLED_TOOL_MESSAGE),
            0.0,
            assistant_message_id or "",
            cancelled=True,
        )


async def finish_run_error(
    agent: AgentLoop,
    session: Session,
    context: ToolContext,
    steps: int,
    emit: EventSink,
    error: Exception,
    text: str,
    task_budget: TaskBudget | None,
) -> RunResult:
    if isinstance(error, TaskBudgetExceeded):
        return await allowance_stop(agent, session, context, steps, emit, task_budget=task_budget)
    message = redact_secrets(str(error))
    await session_hooks(context, "SessionEnd", "error")
    await session_hooks(context, "Stop", "error")
    agent._remember_error(session.id, "internal_error", message, steps=steps)
    agent.store.update_session(session.id, status="error")
    await sync_todos(agent.store, session, context, emit)
    await persist_file_states(agent.store, session, context)
    await emit("error", {"code": "internal_error", "message": message, "retryable": False})
    await emit("run.end", {"reason": "error", "error": message})
    return RunResult(
        session_id=session.id,
        text=text,
        steps=steps,
        usage=agent.store.usage_totals(session.id),
        error=message,
    )


async def allowance_stop(
    agent: AgentLoop,
    session: Session,
    context: ToolContext,
    steps: int,
    emit: EventSink,
    *,
    pending_calls: list[ToolCall] | None = None,
    assistant_message_id: str | None = None,
    task_budget: TaskBudget | None = None,
) -> RunResult:
    # Complete the tool-call protocol even though no tool may execute after
    # the charged response reaches the cap. This also permits safe resume.
    task_cap_reached = task_budget is not None and task_budget.exhausted
    reason = (
        task_budget.stop_message
        if task_budget is not None and task_cap_reached
        else "Allowance limit reached; remaining tool calls were not executed."
    )
    code = "task_budget_exceeded" if task_cap_reached else "allowance_exceeded"
    for call in pending_calls or []:
        result = ToolResult.failure(reason)
        agent.store.record_tool_call(
            session_id=session.id,
            tool_call_id=call.id,
            message_id=assistant_message_id,
            name=call.name,
            arguments=call.arguments,
            result=result.model_dump(mode="json", exclude={"attachments"}),
            status="skipped",
        )
        agent.store.append_message(
            session.id, Message(role="tool", content=reason, tool_call_id=call.id)
        )
        agent.store.append_trajectory(
            session.id,
            {
                "type": "tool",
                "tool_call_id": call.id,
                "name": call.name,
                "result": result.model_dump(mode="json", exclude={"attachments"}),
            },
        )
        await emit(
            "tool.end",
            {
                "message_id": assistant_message_id,
                "tool_call_id": call.id,
                "name": call.name,
                "status": "skipped",
                "error": reason,
                "output": reason,
            },
        )
    await sync_todos(agent.store, session, context, emit)
    await persist_file_states(agent.store, session, context)
    await session_hooks(context, "SessionEnd", code)
    await session_hooks(context, "Stop", code)
    agent._remember_error(session.id, code, reason, steps=steps)
    agent.store.update_session(session.id, status="error")
    await emit("error", {"code": code, "message": reason, "retryable": False})
    await emit("run.end", {"reason": code, "error": code})
    return RunResult(
        session_id=session.id,
        steps=steps,
        usage=agent.store.usage_totals(session.id),
        error=code,
    )


async def handle_stall(
    agent: AgentLoop,
    session: Session,
    context: ToolContext,
    emit: EventSink,
    *,
    messages: list[Message],
    enabled: bool,
    steps: int,
    unproductive_steps: int,
    stall_limit: int,
    final_text: str,
    role: str,
    model_override: str | None,
    effort: str | None,
    prompt: str | None,
    task_budget: TaskBudget | None,
    can_finalize: bool,
) -> RunResult | None:
    if not enabled or unproductive_steps < stall_limit:
        return None
    if can_finalize:
        finalized = await finalize_stalled_run(
            agent,
            session,
            context,
            messages,
            emit,
            role=role,
            model_override=model_override,
            effort=effort,
            prompt=prompt,
            task_budget=task_budget,
            steps=steps,
            unproductive_steps=unproductive_steps,
        )
        if finalized is not None:
            return finalized
    await sync_todos(agent.store, session, context, emit)
    await persist_file_states(agent.store, session, context)
    await session_hooks(context, "SessionEnd", "stalled")
    await session_hooks(context, "Stop", "stalled")
    agent.store.update_session(session.id, status="idle")
    await emit(
        "error",
        {
            "code": "stalled",
            "message": (
                f"No new tool results for {unproductive_steps} consecutive "
                "steps; stopping to avoid wasting the budget. Change the "
                "approach or raise agent.stall_limit."
            ),
            "retryable": False,
        },
    )
    await emit("run.end", {"reason": "stalled"})
    return RunResult(
        session_id=session.id,
        text=final_text,
        steps=steps,
        usage=agent.store.usage_totals(session.id),
        error="stalled",
    )


async def finalize_stalled_run(
    agent: AgentLoop,
    session: Session,
    context: ToolContext,
    messages: list[Message],
    emit: EventSink,
    *,
    role: str,
    model_override: str | None,
    effort: str | None,
    prompt: str | None,
    task_budget: TaskBudget | None,
    steps: int,
    unproductive_steps: int,
) -> RunResult | None:
    final_steps = steps + 1
    step_id = f"step_{final_steps}"
    await runtime_notice(
        agent.store,
        session,
        messages,
        emit,
        kind="stall_finalize",
        content=(
            f"No new evidence was added for {unproductive_steps} consecutive steps. "
            "Tools are disabled for this final response. Do not request tools; return "
            "your final answer or report now using the evidence already gathered, and "
            "state any gaps or unverified items plainly."
        ),
        event_type="completion.check",
        event_data={
            "status": "stall_finalize",
            "steps": steps,
            "unproductive_steps": unproductive_steps,
        },
    )
    assistant_id = f"msg_{uuid.uuid4().hex}"
    await emit(
        "message.start",
        {"message_id": assistant_id, "role": "assistant", "step_id": step_id},
    )
    provider_emit = provider_event_emit(
        emit, assistant_id=assistant_id, step_id=step_id, task_budget=task_budget
    )
    try:
        outcome = await budgeted_stream(
            task_budget,
            partial(
                agent.router.stream,
                role,
                messages=messages,
                tools=[],
                session_id=session.id,
                emit=provider_emit,
                model_override=model_override,
                temperature=0.0,
                effort=effort,
            ),
        )
    except (ProviderError, TaskBudgetExceeded):
        await emit(
            "message.end",
            {"message_id": assistant_id, "step_id": step_id, "finish_reason": "error"},
        )
        return None
    text = (outcome.text or "").strip()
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
            "session_allowance": agent.store.usage_totals(session.id).allowance,
        },
    )
    agent.store.record_usage(
        session_id=session.id,
        step_id=step_id,
        provider=outcome.provider,
        model=outcome.model,
        usage=outcome.usage,
    )
    if not text:
        return None
    assistant_message = Message(
        role="assistant",
        content=text,
        reasoning=outcome.reasoning or None,
    )
    agent.store.update_session(session.id, model=f"{outcome.provider}/{outcome.model}")
    agent.store.append_message(session.id, assistant_message, message_id=assistant_id)
    agent.store.append_trajectory(
        session.id,
        {
            "type": "assistant",
            "message_id": assistant_id,
            "step_id": step_id,
            "text": text,
            "tool_calls": [],
            "usage": outcome.usage.model_dump(mode="json"),
            "finish_reason": outcome.finish_reason,
        },
    )
    messages.append(assistant_message)
    return await agent._complete(
        session,
        context,
        text,
        final_steps,
        emit,
        prompt=prompt,
        messages=messages,
    )


async def maybe_stall_nudge(
    agent: AgentLoop,
    session: Session,
    messages: list[Message],
    emit: EventSink,
    *,
    enabled: bool,
    unproductive_steps: int,
    stall_nudge_at: int,
    stall_nudges: int,
    steps: int,
) -> int:
    if not enabled or unproductive_steps != stall_nudge_at or stall_nudges >= 2:
        return stall_nudges
    stall_nudges += 1
    await runtime_notice(
        agent.store,
        session,
        messages,
        emit,
        kind="stall",
        content=(
            "Several recent tool calls failed or added no new evidence: searches "
            "returned no matches, results repeated, or reads covered lines already "
            "inspected. Use the evidence already gathered, change your approach, or "
            "finish your analysis/report now."
        ),
        event_type="completion.check",
        event_data={"status": "stall", "attempt": stall_nudges, "steps": steps},
    )
    return stall_nudges


async def exploration_after_step(
    agent: AgentLoop,
    session: Session,
    messages: list[Message],
    emit: EventSink,
    *,
    enabled: bool,
    changed: bool,
    steps: int,
    exploration_steps: int,
    repeated_inspections: int,
    stage: int,
    first: int,
    second: int,
) -> int:
    if not enabled or changed:
        return stage
    nudge, stage = exploration_nudge(
        steps=exploration_steps,
        stage=stage,
        repeats=repeated_inspections,
        first=first,
        second=second,
    )
    if nudge is None:
        return stage
    await runtime_notice(
        agent.store,
        session,
        messages,
        emit,
        kind="exploration",
        content=nudge,
        event_type="completion.check",
        event_data={
            "status": "exploration",
            "attempt": stage,
            "steps": steps,
            "repeated_references": repeated_inspections,
        },
    )
    return stage


def completion_nudge(
    *,
    context: ToolContext,
    current_text: str,
    memory_cue: bool,
    tools: ToolRegistry,
) -> tuple[str, str] | None:
    unfinished = [item for item in context.todos if item.status not in FINISHED_TODO_STATUSES]
    if unfinished:
        listing = ", ".join(
            f"{item.id} ({item.status}: {item.content[:80]})" for item in unfinished
        )
        return (
            "Completion check: the todo list still has unfinished items: "
            f"{listing}.\n\n"
            "Call the todo tool to read their details. Continue working on them now, "
            "and mark every finished item done. If an item cannot be finished, mark it "
            "blocked and explain why in the final answer. Preserve existing ids and "
            "unfinished items; do not replace the list with a new plan. Do not give "
            "the final answer while an item is pending or in_progress.",
            "todos",
        )
    if not current_text.strip():
        return (
            "Your last turn produced no answer and no tool calls. Continue the task, or "
            "give the final answer if the work is actually complete.",
            "empty",
        )
    if memory_cue and context.memory_writes == 0 and tools.get("memory_write") is not None:
        return (
            "The user expressed a durable preference or asked you to remember something. "
            "Before finishing, call memory_write with target 'user' (or 'project' for "
            "repository facts). If it is not durable, explain why.",
            "memory",
        )
    return None

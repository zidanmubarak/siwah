"""Provider stream wiring and event translation for the agent loop."""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from functools import partial

from ...providers.registry import RoleRouter
from ..compaction import FastCompactor
from ..task_budget import TaskBudget, budgeted_stream
from ..timing import timed
from ..types import Message, ProviderEvent, StreamOutcome, ToolSpec
from .models import EventSink


async def budget_emit(task_budget: TaskBudget | None, event: ProviderEvent) -> None:
    if task_budget is not None and event.type == "usage" and event.usage is not None:
        task_budget.observe_usage(event.usage)


def provider_event_emit(
    emit: EventSink,
    *,
    assistant_id: str,
    step_id: str,
    task_budget: TaskBudget | None,
) -> Callable[[ProviderEvent], Awaitable[None]]:
    async def handle(event: ProviderEvent) -> None:
        if event.type == "text.delta" and event.text:
            await emit(
                "message.delta",
                {"message_id": assistant_id, "step_id": step_id, "text": event.text},
            )
        elif event.type == "reasoning.delta" and event.text:
            await emit(
                "reasoning.delta",
                {"message_id": assistant_id, "step_id": step_id, "text": event.text},
            )
        elif event.type == "usage" and event.usage is not None and task_budget is not None:
            task_budget.observe_usage(event.usage)
        elif event.type == "retry" and event.retry is not None:
            await emit("provider.retry", event.retry.model_dump(mode="json"))
        elif event.type == "reset":
            await emit("message.reset", {"message_id": assistant_id})

    return handle


async def timed_stream(
    router: RoleRouter,
    role: str,
    *,
    messages: list[Message],
    tools: list[ToolSpec],
    session_id: str,
    emit: Callable[[ProviderEvent], Awaitable[None]],
    model_override: str | None = None,
    temperature: float = 0.0,
    effort: str | None = None,
    task_budget: TaskBudget | None = None,
) -> tuple[StreamOutcome, float]:
    started = time.perf_counter()
    outcome = await timed(
        "model",
        budgeted_stream(
            task_budget,
            partial(
                router.stream,
                role,
                messages=messages,
                tools=tools,
                session_id=session_id,
                emit=emit,
                model_override=model_override,
                temperature=temperature,
                effort=effort,
            ),
        ),
    )
    return outcome, (time.perf_counter() - started) * 1000.0


def fast_compactor(
    router: RoleRouter, *, session_id: str, task_budget: TaskBudget | None
) -> FastCompactor:
    async def stream_fast(prompt_messages: list[Message]) -> StreamOutcome:
        return await timed(
            "model",
            budgeted_stream(
                task_budget,
                partial(
                    router.stream,
                    "fast",
                    messages=prompt_messages,
                    tools=[],
                    session_id=session_id,
                    emit=partial(budget_emit, task_budget),
                    temperature=0.0,
                    max_tokens=1200,
                ),
            ),
        )

    return stream_fast

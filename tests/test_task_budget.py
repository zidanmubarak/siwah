from __future__ import annotations

import asyncio
from decimal import Decimal

import pytest

from siwah.auth import AuthStore
from siwah.config import AgentConfig
from siwah.core.task_budget import TaskBudget, TaskBudgetExceeded
from siwah.core.types import ProviderEvent, Usage
from siwah.providers.base import ProviderAdapter, ProviderError
from siwah.providers.registry import ProviderRegistry
from siwah.server.runtime import DaemonRuntime

from .conftest import ScriptedAdapter, outcome, tool_call


def _charged(usage: Usage, **kwargs):
    return outcome(**kwargs).model_copy(update={"usage": usage})


def _runtime(config, store, outcomes):
    registry = ProviderRegistry(config, AuthStore())
    adapter = ScriptedAdapter(outcomes, config.providers["mock"])
    registry._adapters["mock"] = adapter
    return DaemonRuntime(config, store=store, registry=registry), adapter


async def _end(runtime, session_id, run_id):
    stream = runtime.bus(session_id).subscribe()
    try:
        async with asyncio.timeout(5):
            async for event in stream:
                if event.type == "run.end" and event.turn_id == run_id:
                    return event
    finally:
        await stream.aclose()
    raise AssertionError("Run did not end")


@pytest.mark.parametrize("value", [0, -1, float("nan"), float("inf")])
def test_opt_in_cap_requires_a_positive_finite_value(value):
    with pytest.raises(ValueError):
        AgentConfig(interactive_max_spend=value)
    assert AgentConfig().interactive_max_spend is None


@pytest.mark.asyncio
async def test_budget_honors_reported_usage_only_and_serializes_provider_calls():
    warnings = []
    entered = asyncio.Event()
    release = asyncio.Event()
    queued_called = False

    async def notify(data):
        warnings.append(data)

    async def unknown():
        return _charged(Usage(input_tokens=250_000, output_tokens=150_000, list_cost=999))

    async def free():
        return _charged(Usage(allowance_reported=True, cost=99, cost_reported=True))

    async def charged():
        entered.set()
        await release.wait()
        return _charged(Usage(allowance=0.1, allowance_reported=True, cost=0.4, cost_reported=True))

    async def queued():
        nonlocal queued_called
        queued_called = True
        return outcome()

    budget = TaskBudget(0.1, notify)
    await budget.stream(unknown)
    await budget.stream(unknown)
    await budget.stream(free)
    assert budget.spent == 0
    assert [warning["kind"] for warning in warnings] == ["missing_usage"]
    first = asyncio.create_task(budget.stream(charged))
    async with asyncio.timeout(2):
        await entered.wait()
    second = asyncio.create_task(budget.stream(queued))
    await asyncio.sleep(0)
    release.set()
    await first
    with pytest.raises(TaskBudgetExceeded):
        await second
    assert not queued_called
    assert budget.spent == Decimal("0.1")


@pytest.mark.asyncio
async def test_budget_records_usage_from_interrupted_attempts_without_double_counting():
    warnings = []

    async def notify(data):
        warnings.append(data)

    budget = TaskBudget(1.0, notify)

    async def interrupted():
        budget.observe_usage(Usage(cost=0.6, cost_reported=True))
        budget.observe_usage(Usage(cost=0.3, cost_reported=True))
        raise RuntimeError("stream interrupted")

    with pytest.raises(RuntimeError, match="stream interrupted"):
        await budget.stream(interrupted)
    assert budget.spent == Decimal("0.9")
    assert [(item["kind"], item["reported_spend"]) for item in warnings] == [("near_limit", 0.9)]

    async def completed():
        budget.observe_usage(Usage(allowance=0.1, allowance_reported=True))
        return _charged(Usage(allowance=0.1, allowance_reported=True), text="ok")

    await budget.stream(completed)
    assert budget.spent == Decimal("1.0")
    assert len(warnings) == 1


class _RetryUsageAdapter(ProviderAdapter):
    api = "openai_chat"
    provider_name = "mock"

    def __init__(self, config) -> None:
        self.config = config
        self.calls = 0

    async def list_models(self):
        return []

    async def stream_chat(self, request, *, session_id, emit):
        self.calls += 1
        usage = Usage(allowance=0.08 if self.calls == 1 else 0.04, allowance_reported=True)
        await emit(ProviderEvent(type="usage", usage=usage))
        if self.calls == 1:
            raise ProviderError(
                "Provider stream timed out",
                code="provider_timeout",
                retryable=True,
                retry_after_s=0,
            )
        await emit(ProviderEvent(type="text.delta", text="Done."))
        return outcome(text="Done.").model_copy(update={"usage": usage})


@pytest.mark.asyncio
async def test_interactive_cap_counts_usage_reported_before_a_timeout_retry(
    config, store, sample_repo
):
    config.agent.interactive_max_spend = 0.1
    config.providers["mock"].max_retries = 1
    registry = ProviderRegistry(config, AuthStore())
    adapter = _RetryUsageAdapter(config.providers["mock"])
    registry._adapters["mock"] = adapter
    runtime = DaemonRuntime(config, store=store, registry=registry)
    session = runtime.create_session(cwd=str(sample_repo), model="mock/model-a")
    try:
        run_id, _ = runtime.start_run(session, "Say done.")
        ended = await _end(runtime, session.id, run_id)
        assert ended.data["reason"] == "task_budget_exceeded"
        assert adapter.calls == 2
        budget = runtime._task_budgets[session.id]
        assert budget.spent == Decimal("0.12")
        history = runtime.bus(session.id).history()
        warnings = [event.data for event in history if event.type == "budget.warning"]
        assert [(item["kind"], item["reported_spend"]) for item in warnings] == [
            ("near_limit", 0.08)
        ]
    finally:
        await runtime.close()


@pytest.mark.asyncio
async def test_interactive_cap_stops_tools_and_starts_fresh_for_next_user_task(
    config, store, sample_repo
):
    config.agent.interactive_max_spend = 0.1
    runtime, adapter = _runtime(
        config,
        store,
        [
            _charged(
                Usage(allowance=0.08, allowance_reported=True, cost=0.9, cost_reported=True),
                tool_calls=[tool_call("read_file", {"path": "README.md"})],
            ),
            _charged(
                Usage(cost=0.02, cost_reported=True),
                tool_calls=[tool_call("write_file", {"path": "blocked.txt", "content": "blocked"})],
            ),
            _charged(Usage(cost=0.01, cost_reported=True), text="The next task is complete."),
        ],
    )
    session = runtime.create_session(cwd=str(sample_repo), model="mock/model-a")
    store.record_usage(
        session_id=session.id,
        step_id="old",
        provider="mock",
        model="model-a",
        usage=Usage(cost=50, cost_reported=True),
    )
    try:
        run_id, _ = runtime.start_run(session, "Read README then make a file.")
        stopped = await _end(runtime, session.id, run_id)
        assert stopped.data["reason"] == "task_budget_exceeded"
        assert not (sample_repo / "blocked.txt").exists()
        history = runtime.bus(session.id).history()
        warnings = [event.data for event in history if event.type == "budget.warning"]
        assert [(item["kind"], item["reported_spend"], item["limit"]) for item in warnings] == [
            ("near_limit", 0.08, 0.1),
        ]
        tool = next(
            event
            for event in history
            if event.type == "tool.end" and event.data["name"] == "write_file"
        )
        assert tool.data["status"] == "skipped"
        assert len(adapter.requests) == 2

        continued, _ = runtime._start_run(session, "", continuation=True)
        assert (await _end(runtime, session.id, continued)).data["reason"] == "task_budget_exceeded"
        assert len(adapter.requests) == 2

        next_run, _ = runtime.start_run(session, "Complete a direct follow-up.")
        assert (await _end(runtime, session.id, next_run)).data["reason"] == "completed"
        assert len(adapter.requests) == 3
    finally:
        await runtime.close()


@pytest.mark.asyncio
async def test_automatic_compaction_counts_toward_the_cap(config, store, sample_repo):
    config.agent.interactive_max_spend = 0.1
    config.roles.fast = "mock/model-a"
    config.context.max_context_tokens = 10
    runtime, adapter = _runtime(
        config,
        store,
        [_charged(Usage(cost=0.1, cost_reported=True), text="Compacted context.")],
    )
    session = runtime.create_session(cwd=str(sample_repo), model="mock/model-a")
    try:
        run_id, _ = runtime.start_run(session, "There is a long conversation to summarize.")
        assert (await _end(runtime, session.id, run_id)).data["reason"] == "task_budget_exceeded"
        assert len(adapter.requests) == 1
        assert not adapter.requests[0].tools
        assert store.usage_totals(session.id).cost == 0.1
    finally:
        await runtime.close()


@pytest.mark.asyncio
async def test_compaction_retries_count_usage_reported_by_each_attempt(config, store, sample_repo):
    config.agent.interactive_max_spend = 0.1
    config.roles.fast = "mock/model-a"
    config.context.max_context_tokens = 10
    config.providers["mock"].max_retries = 1
    registry = ProviderRegistry(config, AuthStore())
    adapter = _RetryUsageAdapter(config.providers["mock"])
    registry._adapters["mock"] = adapter
    runtime = DaemonRuntime(config, store=store, registry=registry)
    session = runtime.create_session(cwd=str(sample_repo), model="mock/model-a")
    try:
        run_id, _ = runtime.start_run(session, "There is a long conversation to summarize.")
        assert (await _end(runtime, session.id, run_id)).data["reason"] == "task_budget_exceeded"
        assert adapter.calls == 2
        assert runtime._task_budgets[session.id].spent == Decimal("0.12")
    finally:
        await runtime.close()


@pytest.mark.asyncio
async def test_subagent_usage_blocks_remaining_parent_tools(config, store, sample_repo):
    config.agent.interactive_max_spend = 0.1
    config.subagents.enabled = True
    # Launching a shell-capable specialist asks for approval under auto-edit.
    config.permissions.mode = "yolo"
    runtime, adapter = _runtime(
        config,
        store,
        [
            _charged(
                Usage(allowance=0.02, allowance_reported=True),
                tool_calls=[
                    tool_call("task", {"subagent_type": "review", "prompt": "Inspect the README."}),
                    tool_call("write_file", {"path": "blocked.txt", "content": "blocked"}),
                ],
            ),
            _charged(Usage(cost=0.08, cost_reported=True), text="Reviewed."),
        ],
    )
    session = runtime.create_session(cwd=str(sample_repo), model="mock/model-a")
    try:
        run_id, _ = runtime.start_run(session, "Review README then write a file.")
        assert (await _end(runtime, session.id, run_id)).data["reason"] == "task_budget_exceeded"
        assert len(adapter.requests) == 2
        assert not (sample_repo / "blocked.txt").exists()
    finally:
        await runtime.close()

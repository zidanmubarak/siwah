from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

import siwah.core.loop as loop_package
from siwah.config import AgentConfig, ConfigError
from siwah.core.context import ContextState
from siwah.core.loop import (
    CANCELLED_TOOL_MESSAGE,
    FILE_CHANGE_TOOLS,
    FINISHED_TODO_STATUSES,
    AgentLoop,
    EventSink,
    HookManager,
    _arguments_summary,
    _budget_emit,
    _LoopToolContext,
    _post_edit_diagnostics,
    edit_diff,
)
from siwah.core.loop import agent as loop_agent
from siwah.core.loop import arguments as loop_arguments
from siwah.core.loop import models as loop_models
from siwah.core.loop import progress as loop_progress
from siwah.core.loop import recovery as loop_recovery
from siwah.core.loop import streaming as loop_streaming
from siwah.core.loop import tool_calls as loop_tool_calls
from siwah.core.loop.compaction import (
    MAX_AUTO_COMPACTIONS,
    MAX_COMPACTION_FAILURES,
    MAX_COMPACTION_NO_PROGRESS,
    CompactionTracker,
)
from siwah.core.loop.progress import (
    exploration_nudge,
    has_compaction_usage,
    spending_limit,
)
from siwah.core.loop.prompting import trust_project_prompt, write_plan
from siwah.core.loop.recovery import (
    completion_nudge,
    exploration_after_step,
    maybe_stall_nudge,
    mentions_verification_failure,
    settle_cancelled_calls,
)
from siwah.core.loop.state import load_todos, sync_todos
from siwah.core.loop.streaming import provider_event_emit
from siwah.core.loop.tool_calls import LoopToolContext, ToolCallExecutor, post_edit_diagnostics
from siwah.core.task_budget import TaskBudget, TaskBudgetExceeded
from siwah.core.types import (
    Message,
    ProviderEvent,
    RetryNotice,
    ToolCall,
    ToolSpec,
    Usage,
)
from siwah.permissions.policy import PermissionPolicy
from siwah.tools.base import TodoItem, ToolContext, ToolRegistry, ToolResult
from siwah.tools.filestate import FileStateCache

from .conftest import ScriptedAdapter, make_loop, outcome, tool_call

REPO_ROOT = Path(__file__).resolve().parents[1]
LOOP_DIR = REPO_ROOT / "src" / "siwah" / "core" / "loop"
EXPECTED_LOOP_MODULES = {
    "__init__",
    "agent",
    "arguments",
    "compaction",
    "models",
    "progress",
    "prompting",
    "recovery",
    "state",
    "streaming",
    "tool_calls",
}


def test_loop_package_facade_reexports_established_symbols():
    assert Path(loop_package.__file__).name == "__init__.py"
    assert loop_package.AgentLoop is loop_agent.AgentLoop
    assert loop_package.RunResult is loop_models.RunResult
    assert loop_package.EventSink is loop_models.EventSink
    assert loop_package.PermissionResolver is loop_models.PermissionResolver
    assert loop_package.SteeringInbox is loop_models.SteeringInbox
    assert loop_package.HookManager is HookManager
    assert loop_package._arguments_summary is loop_arguments._arguments_summary
    assert loop_package.edit_diff is loop_arguments.edit_diff
    assert loop_package._post_edit_diagnostics is loop_tool_calls.post_edit_diagnostics
    assert loop_package._LoopToolContext is loop_tool_calls.LoopToolContext
    assert loop_package._budget_emit is loop_streaming.budget_emit
    assert loop_package.CANCELLED_TOOL_MESSAGE is loop_recovery.CANCELLED_TOOL_MESSAGE
    assert loop_package.FILE_CHANGE_TOOLS is loop_progress.FILE_CHANGE_TOOLS
    assert loop_package.FINISHED_TODO_STATUSES is loop_progress.FINISHED_TODO_STATUSES
    for name in (
        "AgentLoop",
        "CANCELLED_TOOL_MESSAGE",
        "EventSink",
        "FILE_CHANGE_TOOLS",
        "FINISHED_TODO_STATUSES",
        "HookManager",
        "PermissionResolver",
        "RunResult",
        "SteeringInbox",
        "_LoopToolContext",
        "_arguments_summary",
        "_budget_emit",
        "_post_edit_diagnostics",
        "edit_diff",
    ):
        assert name in loop_package.__all__


def test_loop_is_a_package_without_the_old_module_file():
    assert LOOP_DIR.is_dir()
    assert not (REPO_ROOT / "src" / "siwah" / "core" / "loop.py").exists()
    assert {path.stem for path in LOOP_DIR.glob("*.py")} == EXPECTED_LOOP_MODULES
    subdirectories = [path.name for path in LOOP_DIR.iterdir() if path.is_dir()]
    assert [name for name in subdirectories if name != "__pycache__"] == []
    assert loop_package.__package__ == "siwah.core.loop"
    assert list(loop_package.__path__) == [str(LOOP_DIR)]


def _module_runtime_imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    dependencies: set[str] = set()

    def collect(statements: list[ast.stmt]) -> None:
        for node in statements:
            if isinstance(node, ast.ImportFrom):
                if node.level == 1:
                    if node.module:
                        dependencies.add(node.module.split(".")[0])
                    else:
                        dependencies.add("__init__")
            elif isinstance(node, ast.If) and _is_type_checking(node.test):
                collect(node.orelse)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue

    collect(tree.body)
    return dependencies & EXPECTED_LOOP_MODULES


def _is_type_checking(test: ast.expr) -> bool:
    if isinstance(test, ast.Name):
        return test.id == "TYPE_CHECKING"
    return isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"


def test_loop_submodules_have_no_runtime_import_cycles():
    graph = {path.stem: _module_runtime_imports(path) for path in sorted(LOOP_DIR.glob("*.py"))}
    assert set(graph) == EXPECTED_LOOP_MODULES
    for name, dependencies in graph.items():
        if name == "__init__":
            continue
        assert "agent" not in dependencies, f"{name} imports the coordinator at runtime"
        assert "__init__" not in dependencies, f"{name} imports the package root at runtime"

    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(node: str, stack: list[str]) -> None:
        if node in visiting:
            raise AssertionError("Loop import cycle: " + " -> ".join([*stack, node]))
        if node in visited:
            return
        visiting.add(node)
        for dependent in sorted(graph.get(node, set())):
            visit(dependent, [*stack, node])
        visiting.remove(node)
        visited.add(node)

    for module in sorted(graph):
        visit(module, [])


def test_loop_submodules_import_in_a_fresh_interpreter():
    modules = sorted(EXPECTED_LOOP_MODULES - {"__init__"}, reverse=True)
    code = "\n".join(
        [
            "import importlib",
            *(f"importlib.import_module('siwah.core.loop.{name}')" for name in modules),
        ]
    )
    process = subprocess.run(
        [sys.executable, "-c", code],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert process.returncode == 0, process.stdout + process.stderr


def test_agent_loop_retains_runtime_monkeypatch_seams(config, store):
    loop = make_loop(config, store, ScriptedAdapter([], config.providers["mock"]))
    for name in (
        "_compact",
        "_complete",
        "_context_limit",
        "_context_notice_content",
        "_context_window",
        "_append_context_notice",
        "_load_extension_tools",
        "_remember_error",
        "_warm_catalog",
        "close_jobs",
        "mcp_status",
        "restart_mcp",
        "run",
    ):
        assert callable(getattr(loop, name))
    assert isinstance(loop, AgentLoop)
    assert loop.config is config
    loop._context_window = lambda _model_ref: 4096  # type: ignore[method-assign]
    assert loop._context_limit("mock/model-a", None) == 4096


class _CompactionAgent:
    def __init__(self, compacted: list[Message], *, error: Exception | None = None) -> None:
        self.compacted = compacted
        self.error = error
        self.calls: list[dict[str, Any]] = []

    async def _compact(
        self,
        session: Any,
        messages: list[Message],
        context: Any,
        context_manager: Any,
        emit: EventSink,
        *,
        model_ref: str | None,
        task_budget: TaskBudget | None = None,
    ) -> list[Message]:
        self.calls.append(
            {
                "session": session,
                "messages": messages,
                "context": context,
                "context_manager": context_manager,
                "emit": emit,
                "model_ref": model_ref,
                "task_budget": task_budget,
            }
        )
        if self.error is not None:
            raise self.error
        return self.compacted


class _CompactionContextManager:
    def __init__(self, *, compact: bool = True, tokens: int = 10) -> None:
        self.compact = compact
        self.tokens = tokens
        self.should_calls: list[tuple[int, int | None]] = []
        self.state_calls: list[dict[str, Any]] = []

    def should_compact(self, tokens: int, context_window: int | None) -> bool:
        self.should_calls.append((tokens, context_window))
        return self.compact

    def state(
        self,
        messages: list[Message],
        *,
        system_prompt: str,
        tools: list[ToolSpec],
        context_window: int | None,
        pruned: int = 0,
        compacted: bool = False,
        include_reasoning: bool = False,
    ) -> ContextState:
        self.state_calls.append(
            {
                "messages": messages,
                "system_prompt": system_prompt,
                "tools": tools,
                "context_window": context_window,
                "pruned": pruned,
                "compacted": compacted,
                "include_reasoning": include_reasoning,
            }
        )
        return ContextState(tokens=self.tokens, percent=1.0, pruned=pruned, compacted=compacted)


def _make_compaction_tracker(
    *,
    agent: _CompactionAgent,
    manager: _CompactionContextManager,
    task_budget: TaskBudget | None = None,
) -> CompactionTracker:
    async def emit(_event: str, _data: dict[str, Any]) -> None:
        return None

    return CompactionTracker(
        agent=cast(Any, agent),
        session=cast(Any, SimpleNamespace(id="ses_test")),
        context=cast(Any, SimpleNamespace(file_states=FileStateCache())),
        context_manager=cast(Any, manager),
        emit=emit,
        tools=[ToolSpec(name="read_file", description="Read", parameters={})],
        model_ref="mock/model-a",
        task_budget=task_budget,
        include_reasoning=True,
    )


async def test_compaction_tracker_compacts_through_agent_and_tracks_limits():
    original = [
        Message(role="system", content="system"),
        Message(role="user", content="first"),
    ]
    compacted = [
        Message(role="system", content="system"),
        Message(role="system", content="[compacted context]\nsummary"),
    ]
    agent = _CompactionAgent(compacted)
    manager = _CompactionContextManager(tokens=5)
    emitted: list[tuple[str, dict[str, Any]]] = []

    async def emit(event: str, data: dict[str, Any]) -> None:
        emitted.append((event, data))

    session = SimpleNamespace(id="ses_test")
    context = SimpleNamespace(file_states=FileStateCache())
    tools = [ToolSpec(name="read_file", description="Read", parameters={})]
    tracker = CompactionTracker(
        agent=cast(Any, agent),
        session=cast(Any, session),
        context=cast(Any, context),
        context_manager=cast(Any, manager),
        emit=emit,
        tools=tools,
        model_ref="mock/model-a",
        task_budget=None,
        include_reasoning=True,
    )

    assert tracker.can_auto_compact(900, 1000)
    assert manager.should_calls == [(900, 1000)]
    result = await tracker.compact(original, before_tokens=900, context_window=1000, pruned=3)
    assert result == (compacted, ContextState(tokens=5, percent=1.0, pruned=3, compacted=True))
    assert agent.calls == [
        {
            "session": session,
            "messages": original,
            "context": context,
            "context_manager": manager,
            "emit": emit,
            "model_ref": "mock/model-a",
            "task_budget": None,
        }
    ]
    assert manager.state_calls[-1] == {
        "messages": compacted,
        "system_prompt": "system",
        "tools": tools,
        "context_window": 1000,
        "pruned": 3,
        "compacted": True,
        "include_reasoning": True,
    }
    assert tracker.compactions == 1
    assert tracker.no_progress == 0
    assert tracker.failures == 0
    assert tracker.can_attempt_reactive

    tracker.compactions = MAX_AUTO_COMPACTIONS
    assert not tracker.can_auto_compact(900, 1000)
    assert not tracker.can_attempt_reactive
    tracker.compactions = 0
    tracker.no_progress = MAX_COMPACTION_NO_PROGRESS
    assert not tracker.can_auto_compact(900, 1000)
    tracker.no_progress = 0
    tracker.failures = MAX_COMPACTION_FAILURES
    assert not tracker.can_auto_compact(900, 1000)


async def test_compaction_tracker_counts_no_progress_failures_and_budget_exceeded():
    original = [Message(role="system", content="system")]
    compacted = [Message(role="system", content="system")]
    manager = _CompactionContextManager(tokens=900)
    tracker = _make_compaction_tracker(agent=_CompactionAgent(compacted), manager=manager)
    assert await tracker.compact(original, before_tokens=900, context_window=1000, pruned=0)
    assert tracker.no_progress == 1
    assert await tracker.compact(original, before_tokens=900, context_window=1000, pruned=0)
    assert tracker.no_progress == 2
    assert not tracker.can_auto_compact(900, 1000)

    failing = _make_compaction_tracker(
        agent=_CompactionAgent(compacted, error=RuntimeError("boom")),
        manager=_CompactionContextManager(tokens=1),
    )
    assert await failing.compact(original, before_tokens=100, context_window=1000, pruned=0) is None
    assert failing.failures == 1
    assert failing.compactions == 0

    exhausted = _make_compaction_tracker(
        agent=_CompactionAgent(compacted, error=TaskBudgetExceeded("cap")),
        manager=_CompactionContextManager(tokens=1),
    )
    with pytest.raises(TaskBudgetExceeded):
        await exhausted.compact(original, before_tokens=100, context_window=1000, pruned=0)
    assert exhausted.failures == 0
    assert exhausted.compactions == 0


async def test_provider_event_emit_translates_events_and_observes_budget():
    emitted: list[tuple[str, dict[str, Any]]] = []

    async def emit(event: str, data: dict[str, Any]) -> None:
        emitted.append((event, data))

    class _Budget:
        def __init__(self) -> None:
            self.observed: list[Usage] = []

        def observe_usage(self, usage: Usage) -> None:
            self.observed.append(usage)

    budget = _Budget()
    handle = provider_event_emit(
        emit,
        assistant_id="msg_1",
        step_id="step_1",
        task_budget=cast(Any, budget),
    )
    usage = Usage(input_tokens=3, output_tokens=2, allowance=0.5, allowance_reported=True)
    retry = RetryNotice(
        provider="mock",
        model="model-a",
        attempt=1,
        max_attempts=3,
        delay_s=1.5,
        code="rate_limit",
        message="slow down",
    )
    await handle(ProviderEvent(type="text.delta", text="hi"))
    await handle(ProviderEvent(type="reasoning.delta", text="think"))
    await handle(ProviderEvent(type="usage", usage=usage))
    await handle(ProviderEvent(type="retry", retry=retry))
    await handle(ProviderEvent(type="reset"))
    await handle(ProviderEvent(type="finish", finish_reason="stop"))

    assert emitted == [
        ("message.delta", {"message_id": "msg_1", "step_id": "step_1", "text": "hi"}),
        ("reasoning.delta", {"message_id": "msg_1", "step_id": "step_1", "text": "think"}),
        ("provider.retry", retry.model_dump(mode="json")),
        ("message.reset", {"message_id": "msg_1"}),
    ]
    assert budget.observed == [usage]

    emitted.clear()
    budget.observed.clear()
    unbudgeted = provider_event_emit(emit, assistant_id="msg_2", step_id="step_2", task_budget=None)
    await unbudgeted(ProviderEvent(type="usage", usage=usage))
    assert emitted == []
    assert budget.observed == []

    emitted.clear()
    await _budget_emit(cast(Any, budget), ProviderEvent(type="usage", usage=usage))
    assert emitted == []
    assert budget.observed == [usage]
    await _budget_emit(None, ProviderEvent(type="usage", usage=usage))
    assert budget.observed == [usage]


def test_progress_helpers_detect_compaction_usage_and_exploration_nudges():
    assert not has_compaction_usage(Usage())
    assert has_compaction_usage(Usage(input_tokens=1))
    assert has_compaction_usage(Usage(allowance=0.01))
    assert has_compaction_usage(Usage(cost_reported=True))

    nudge, stage = exploration_nudge(steps=2, stage=0, repeats=0, first=2, second=4)
    assert stage == 1
    assert nudge is not None and "completed 2 steps" in nudge
    nudge, stage = exploration_nudge(steps=4, stage=1, repeats=3, first=2, second=4)
    assert stage == 2
    assert nudge is not None and "4 steps and 3 repeat file references" in nudge
    assert exploration_nudge(steps=1, stage=0, repeats=0, first=2, second=4) == (None, 0)
    assert exploration_nudge(steps=4, stage=2, repeats=3, first=2, second=4) == (None, 2)


def test_spending_limit_validates_caps_and_tracks_incremental_allowance(store, tmp_path):
    session = store.create_session(cwd=str(tmp_path), model="mock/model-a")
    for invalid in (-1.0, float("inf"), float("nan")):
        with pytest.raises(ConfigError):
            spending_limit(store, session.id, invalid, None)

    assert not spending_limit(store, session.id, None, None)()
    check = spending_limit(store, session.id, 2.0, None)
    assert not check()
    store.record_usage(
        session_id=session.id,
        step_id="step_1",
        provider="mock",
        model="model-a",
        usage=Usage(allowance=1.0, allowance_reported=True),
    )
    assert not check()
    store.record_usage(
        session_id=session.id,
        step_id="step_2",
        provider="mock",
        model="model-a",
        usage=Usage(allowance=1.0, allowance_reported=True),
    )
    assert check()
    assert spending_limit(store, session.id, None, TaskBudget(limit=0.0, notify=_noop))()

    budget = TaskBudget(limit=1.0, notify=_noop)
    assert not spending_limit(store, session.id, None, budget)()
    budget.observe_usage(Usage(allowance=1.0, allowance_reported=True))
    assert spending_limit(store, session.id, None, budget)()


async def _noop(_payload: dict[str, Any]) -> None:
    return None


def test_write_plan_and_trust_project_prompt(tmp_path, monkeypatch):
    plan = write_plan(tmp_path, "  Step one\nStep two  ")
    assert plan == tmp_path / ".siwah" / "plan.md"
    body = plan.read_text(encoding="utf-8")
    assert body.startswith("# Plan\n\n<!-- Generated by siwah.")
    assert body.endswith("\n\nStep one\nStep two\n")
    assert list(plan.parent.glob("*.tmp")) == []

    for value in ("1", "true", "yes", " TRUE "):
        monkeypatch.setenv("SIWAH_TRUST_PROJECT_PROMPT", value)
        assert trust_project_prompt()
    for value in ("", "0", "no", "off"):
        monkeypatch.setenv("SIWAH_TRUST_PROJECT_PROMPT", value)
        assert not trust_project_prompt()
    monkeypatch.delenv("SIWAH_TRUST_PROJECT_PROMPT", raising=False)
    assert not trust_project_prompt()


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Checks could not run in this environment.", True),
        ("The test is unverified.", True),
        ("Tests failed but they are pre-existing on main.", True),
        ("The failure is unrelated to my change.", True),
        ("The test failed and I broke it.", False),
        ("Everything passed.", False),
        ("broken", False),
    ],
)
def test_mentions_verification_failure(text: str, expected: bool):
    assert mentions_verification_failure(text) is expected


def test_completion_nudge_prioritizes_unfinished_todos_then_empty_then_memory(tmp_path):
    unfinished = [
        TodoItem(id="1", content="Write docs", status="pending"),
        TodoItem(id="2", content="Finished", status="done"),
    ]
    context = cast(Any, SimpleNamespace(todos=unfinished, memory_writes=0))
    tools = cast(
        Any, SimpleNamespace(get=lambda name: object() if name == "memory_write" else None)
    )
    nudge = completion_nudge(
        context=context, current_text="done", memory_cue=True, tools=cast(Any, tools)
    )
    assert nudge is not None
    assert nudge[1] == "todos"
    assert "1 (pending: Write docs)" in nudge[0]
    assert "2 (" not in nudge[0]

    finished_context = cast(Any, SimpleNamespace(todos=[], memory_writes=0))
    assert completion_nudge(
        context=finished_context,
        current_text="  ",
        memory_cue=True,
        tools=cast(Any, tools),
    ) == (
        "Your last turn produced no answer and no tool calls. Continue the task, or "
        "give the final answer if the work is actually complete.",
        "empty",
    )
    memory_nudge = completion_nudge(
        context=finished_context,
        current_text="Done",
        memory_cue=True,
        tools=cast(Any, tools),
    )
    assert memory_nudge is not None
    assert memory_nudge[1] == "memory"
    assert "memory_write" in memory_nudge[0]
    assert (
        completion_nudge(
            context=finished_context,
            current_text="Done",
            memory_cue=False,
            tools=cast(Any, tools),
        )
        is None
    )
    written_context = cast(Any, SimpleNamespace(todos=[], memory_writes=1))
    assert (
        completion_nudge(
            context=written_context,
            current_text="Done",
            memory_cue=True,
            tools=cast(Any, tools),
        )
        is None
    )
    without_memory_tool = cast(Any, SimpleNamespace(get=lambda _name: None))
    assert (
        completion_nudge(
            context=finished_context,
            current_text="Done",
            memory_cue=True,
            tools=cast(Any, without_memory_tool),
        )
        is None
    )


class _RecordingExecutor:
    def __init__(self, messages: list[Message]) -> None:
        self.messages = messages
        self.recorded: list[dict[str, Any]] = []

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
        self.recorded.append(
            {
                "call_id": call.id,
                "ok": result.ok,
                "error": result.error,
                "duration_ms": duration_ms,
                "assistant_message_id": assistant_message_id,
                "skipped": skipped,
                "cancelled": cancelled,
            }
        )


async def test_settle_cancelled_calls_records_only_unmatched_calls_in_order():
    messages = [Message(role="tool", content="done", tool_call_id="call_1")]
    executor = _RecordingExecutor(messages)
    calls = [
        ToolCall(id="call_1", name="read_file", arguments={}),
        ToolCall(id="call_2", name="bash", arguments={"command": "ls"}),
        ToolCall(id="call_3", name="write_file", arguments={"path": "a.txt"}),
    ]
    await settle_cancelled_calls(cast(Any, executor), calls, "msg_1")
    assert executor.recorded == [
        {
            "call_id": "call_2",
            "ok": False,
            "error": CANCELLED_TOOL_MESSAGE,
            "duration_ms": 0.0,
            "assistant_message_id": "msg_1",
            "skipped": False,
            "cancelled": True,
        },
        {
            "call_id": "call_3",
            "ok": False,
            "error": CANCELLED_TOOL_MESSAGE,
            "duration_ms": 0.0,
            "assistant_message_id": "msg_1",
            "skipped": False,
            "cancelled": True,
        },
    ]

    executor.recorded.clear()
    await settle_cancelled_calls(cast(Any, executor), [], "msg_1")
    assert executor.recorded == []

    empty_executor = _RecordingExecutor([])
    await settle_cancelled_calls(cast(Any, empty_executor), calls[1:], None)
    assert [item["assistant_message_id"] for item in empty_executor.recorded] == ["", ""]


async def test_recovery_nudges_append_messages_and_emit_completion_checks(store, tmp_path):
    session = store.create_session(cwd=str(tmp_path), model="mock/model-a")
    messages = [Message(role="user", content="task")]
    events: list[tuple[str, dict[str, Any]]] = []
    agent = cast(Any, SimpleNamespace(store=store))

    async def emit(event: str, data: dict[str, Any]) -> None:
        events.append((event, data))

    assert (
        await maybe_stall_nudge(
            agent,
            session,
            messages,
            emit,
            enabled=False,
            unproductive_steps=3,
            stall_nudge_at=3,
            stall_nudges=0,
            steps=5,
        )
        == 0
    )
    assert messages == [Message(role="user", content="task")]
    assert (
        await maybe_stall_nudge(
            agent,
            session,
            messages,
            emit,
            enabled=True,
            unproductive_steps=3,
            stall_nudge_at=3,
            stall_nudges=0,
            steps=5,
        )
        == 1
    )
    assert messages[-1].role == "system"
    assert "Several recent tool calls failed" in (messages[-1].content or "")
    assert events[-1] == (
        "completion.check",
        {"status": "stall", "attempt": 1, "steps": 5},
    )
    assert (
        await maybe_stall_nudge(
            agent,
            session,
            messages,
            emit,
            enabled=True,
            unproductive_steps=3,
            stall_nudge_at=3,
            stall_nudges=2,
            steps=5,
        )
        == 2
    )
    assert (
        await maybe_stall_nudge(
            agent,
            session,
            messages,
            emit,
            enabled=True,
            unproductive_steps=2,
            stall_nudge_at=3,
            stall_nudges=0,
            steps=5,
        )
        == 0
    )

    assert (
        await exploration_after_step(
            agent,
            session,
            messages,
            emit,
            enabled=True,
            changed=True,
            steps=5,
            exploration_steps=5,
            repeated_inspections=2,
            stage=0,
            first=2,
            second=4,
        )
        == 0
    )
    assert (
        await exploration_after_step(
            agent,
            session,
            messages,
            emit,
            enabled=True,
            changed=False,
            steps=5,
            exploration_steps=5,
            repeated_inspections=2,
            stage=0,
            first=2,
            second=4,
        )
        == 1
    )
    assert events[-1] == (
        "completion.check",
        {
            "status": "exploration",
            "attempt": 1,
            "steps": 5,
            "repeated_references": 2,
        },
    )


async def test_state_helpers_roundtrip_todos_and_emit_update(store, tmp_path):
    session = store.create_session(cwd=str(tmp_path), model="mock/model-a")
    todos = [
        TodoItem(id="1", content="Inspect", status="in_progress"),
        TodoItem(id="2", content="Edit", status="pending"),
    ]
    context = cast(Any, SimpleNamespace(todos=todos, file_states=FileStateCache()))
    events: list[tuple[str, dict[str, Any]]] = []

    async def emit(event: str, data: dict[str, Any]) -> None:
        events.append((event, data))

    await sync_todos(store, session, cast(Any, context), emit)
    updated = store.get_session(session.id)
    assert updated is not None
    payload = [item.model_dump(mode="json") for item in todos]
    assert updated.metadata["todos"] == payload
    assert load_todos(store, session) == todos
    assert events == [("todo.update", {"items": payload})]


async def test_tool_call_executor_records_statuses_and_pairs_tool_messages(config, store, tmp_path):
    session = store.create_session(cwd=str(tmp_path), model="mock/model-a")
    workspace = tmp_path / "repo"
    workspace.mkdir()
    context = ToolContext(
        workspace=workspace,
        policy=PermissionPolicy(workspace, config.permissions),
        session_id=session.id,
        agent_config=AgentConfig(),
        store=store,
    )
    messages: list[Message] = []
    events: list[tuple[str, dict[str, Any]]] = []

    async def emit(event: str, data: dict[str, Any]) -> None:
        events.append((event, data))

    executor = ToolCallExecutor(
        config=config,
        store=store,
        tools=ToolRegistry([]),
        session=session,
        context=cast(Any, context),
        messages=messages,
        emit=emit,
        permission_resolver=None,
    )
    ok_call = ToolCall(id="call_ok", name="custom", arguments={"label": "first"})
    await executor.record_tool_call(ok_call, ToolResult.success("ok output"), 12.5, "msg_1")
    error_call = ToolCall(id="call_error", name="custom", arguments={"label": "second"})
    await executor.record_tool_call(
        error_call, ToolResult.failure("bad input"), 3.0, "msg_1", skipped=True
    )
    cancelled_call = ToolCall(id="call_cancelled", name="custom", arguments={})
    await executor.record_tool_call(
        cancelled_call,
        ToolResult.failure(CANCELLED_TOOL_MESSAGE),
        0.0,
        "msg_1",
        cancelled=True,
    )

    stored = {call["id"]: call for call in store.get_tool_calls(session.id)}
    assert stored["call_ok"]["status"] == "ok"
    assert stored["call_ok"]["result"]["output"] == "ok output"
    assert stored["call_error"]["status"] == "skipped"
    assert stored["call_error"]["result"]["error"] == "bad input"
    assert stored["call_cancelled"]["status"] == "cancelled"
    assert [message.tool_call_id for message in messages] == [
        "call_ok",
        "call_error",
        "call_cancelled",
    ]
    persisted = [message for message in store.get_messages(session.id) if message.role == "tool"]
    assert [message.tool_call_id for message in persisted] == [
        "call_ok",
        "call_error",
        "call_cancelled",
    ]
    ends = [data for event, data in events if event == "tool.end"]
    assert [item["status"] for item in ends] == ["ok", "skipped", "cancelled"]
    assert [item["tool_call_id"] for item in ends] == [
        "call_ok",
        "call_error",
        "call_cancelled",
    ]
    assert "arguments_summary" not in ends[0]
    assert ends[1]["arguments_summary"] == "label=second"
    assert ends[2]["arguments_summary"] == ""
    assert ends[0]["output"] == "ok output"
    assert ends[1]["error"] == "bad input"
    assert ends[2]["error"] == CANCELLED_TOOL_MESSAGE
    assert _LoopToolContext is LoopToolContext
    assert _post_edit_diagnostics is post_edit_diagnostics
    assert _arguments_summary("custom", {"label": "x"}) == "label=x"
    assert edit_diff("a.txt", "old", "new") != ""
    assert {"edit_file", "edit_notebook", "write_file"} == FILE_CHANGE_TOOLS
    assert {"done", "blocked"} == FINISHED_TODO_STATUSES


async def test_agent_loop_run_preserves_event_and_tool_trace_order(config, store, sample_repo):
    adapter = ScriptedAdapter(
        [
            outcome(tool_calls=[tool_call("read_file", {"path": "README.md"}, "first")]),
            outcome(text="Done."),
        ],
        config.providers["mock"],
    )
    loop = make_loop(config, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    events: list[tuple[str, dict[str, Any]]] = []

    async def emit(event: str, data: dict[str, Any]) -> None:
        events.append((event, data))

    result = await loop.run(session, "Read README", emit=emit)
    assert result.error is None
    assert result.text == "Done."
    assert result.steps == 2
    names = [name for name, _ in events]
    message_starts = [index for index, name in enumerate(names) if name == "message.start"]
    message_ends = [index for index, name in enumerate(names) if name == "message.end"]
    tool_starts = [index for index, name in enumerate(names) if name == "tool.start"]
    tool_ends = [index for index, name in enumerate(names) if name == "tool.end"]
    assert len(message_starts) == len(message_ends) == 3
    assert len(tool_starts) == len(tool_ends) == 1
    assert (
        message_starts[0]
        < message_ends[0]
        < message_starts[1]
        < message_ends[1]
        < tool_starts[0]
        < tool_ends[0]
        < message_starts[2]
        < message_ends[2]
    )
    start_payloads = [data for name, data in events if name == "message.start"]
    assert start_payloads[0]["role"] == "user"
    assert [item["role"] for item in start_payloads[1:]] == ["assistant", "assistant"]
    delta_text: dict[str, list[str]] = {}
    for name, data in events:
        if name == "message.delta":
            delta_text.setdefault(data["message_id"], []).append(data["text"])
    assistant_ids = [item["message_id"] for item in start_payloads[1:]]
    assert "".join(delta_text.get(assistant_ids[0], [])) == ""
    assert "".join(delta_text[assistant_ids[1]]) == "Done."
    tool_start = next(data for name, data in events if name == "tool.start")
    tool_end = next(data for name, data in events if name == "tool.end")
    assert tool_start["tool_call_id"] == tool_end["tool_call_id"]
    assert tool_end["status"] == "ok"
    assert names.count("usage") == 2
    assert events[-1] == ("run.end", {"reason": "completed"})

    last_messages = adapter.requests[-1].messages
    assistant_index = max(
        index
        for index, message in enumerate(last_messages)
        if message.role == "assistant" and message.tool_calls
    )
    assistant = last_messages[assistant_index]
    assert assistant.tool_calls[0].id == tool_end["tool_call_id"]
    assert last_messages[assistant_index + 1].role == "tool"
    assert last_messages[assistant_index + 1].tool_call_id == assistant.tool_calls[0].id

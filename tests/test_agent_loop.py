from __future__ import annotations

import asyncio
import hashlib
import json
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from siwah.config import ContextConfig, PermissionsConfig, RolesConfig
from siwah.core.storage import Store
from siwah.core.types import StreamOutcome, Usage
from siwah.harness.memory import read_memory
from siwah.paths import trajectories_dir
from siwah.permissions.policy import Approval, PermissionRequest
from siwah.providers.base import ProviderError
from siwah.tools.base import Tool, ToolContext, ToolResult
from siwah.tools.filestate import UNCHANGED_READ_STUB

from .conftest import ScriptedAdapter, make_loop, outcome, tool_call


def approve_all():
    async def resolver(request: PermissionRequest, request_id: str) -> Approval:
        return Approval(decision="once")

    return resolver


def session_todos(store: Store, session_id: str) -> list[dict]:
    stored = store.get_session(session_id)
    assert stored is not None
    return stored.metadata["todos"]


def trajectory_records(session_id: str) -> list[dict[str, Any]]:
    path = trajectories_dir() / f"{session_id}.jsonl"
    if not path.exists():
        return []
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


async def test_batched_reads_overlap_and_keep_message_order(
    config, store, sample_repo, monkeypatch
):
    paths = {sample_repo / "README.md", sample_repo / "math_utils.py"}
    barrier = threading.Barrier(2, timeout=3)
    original = Path.read_bytes

    def read_bytes(path):
        if path in paths:
            barrier.wait()
        return original(path)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    adapter = ScriptedAdapter(
        [
            outcome(
                tool_calls=[
                    tool_call("read_file", {"path": "README.md"}, "first"),
                    tool_call("read_file", {"path": "math_utils.py"}, "second"),
                ]
            ),
            outcome(text="Done."),
        ],
        config.providers["mock"],
    )
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")

    async def emit(_event, _data):
        pass

    result = await make_loop(config, store, adapter).run(session, "Read both files", emit=emit)
    assert result.error is None
    calls = store.get_tool_calls(session.id)
    assert [(call["arguments"]["path"], call["status"]) for call in calls] == [
        ("README.md", "ok"),
        ("math_utils.py", "ok"),
    ]
    assert [
        message.tool_call_id for message in adapter.requests[-1].messages if message.role == "tool"
    ] == [call["id"] for call in calls]


class _RecordingTool(Tool):
    name = "record_tool"
    description = "Record start and end ordering."
    parameters = {
        "type": "object",
        "properties": {"label": {"type": "string"}},
        "required": [],
        "additionalProperties": False,
    }
    kind = "read"
    concurrency_safe = False

    def __init__(self, events: list[str]) -> None:
        self.events = events

    async def run(self, context: ToolContext, **arguments: Any) -> ToolResult:
        assert context.tool_call_id is not None
        label = str(arguments.get("label", ""))
        self.events.append(f"start:{label}")
        await asyncio.sleep(0.02)
        self.events.append(f"end:{label}")
        return ToolResult.success("ok")


class _ConcurrentRecordingTool(_RecordingTool):
    name = "concurrent_record_tool"
    concurrency_safe = True


class _ArgumentAwareRecordingTool(_RecordingTool):
    name = "argument_aware_record_tool"
    concurrency_safe = staticmethod(lambda arguments: not bool(arguments.get("exclusive", False)))
    parameters = {
        "type": "object",
        "properties": {
            "label": {"type": "string"},
            "exclusive": {"type": "boolean"},
        },
        "required": [],
        "additionalProperties": False,
    }


async def test_non_concurrent_tool_is_not_parallelized(config, store, sample_repo):
    events: list[str] = []
    adapter = ScriptedAdapter(
        [
            outcome(
                tool_calls=[
                    tool_call("record_tool", {"label": "first"}, "first"),
                    tool_call("record_tool", {"label": "second"}, "second"),
                ]
            ),
            outcome(text="Done."),
        ],
        config.providers["mock"],
    )
    loop = make_loop(config, store, adapter)
    loop.tools.register(_RecordingTool(events))
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")

    async def emit(_event, _data):
        pass

    result = await loop.run(session, "Run both", emit=emit)
    assert result.error is None
    assert events == ["start:first", "end:first", "start:second", "end:second"]
    calls = store.get_tool_calls(session.id)
    assert [call["arguments"]["label"] for call in calls] == ["first", "second"]


async def test_concurrent_safe_custom_tool_is_parallelized(config, store, sample_repo):
    events: list[str] = []
    adapter = ScriptedAdapter(
        [
            outcome(
                tool_calls=[
                    tool_call("concurrent_record_tool", {"label": "first"}, "first"),
                    tool_call("concurrent_record_tool", {"label": "second"}, "second"),
                ]
            ),
            outcome(text="Done."),
        ],
        config.providers["mock"],
    )
    loop = make_loop(config, store, adapter)
    loop.tools.register(_ConcurrentRecordingTool(events))
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")

    async def emit(_event, _data):
        pass

    result = await loop.run(session, "Run both concurrently", emit=emit)
    assert result.error is None
    assert events[:2] == ["start:first", "start:second"]
    assert events[2:] == ["end:first", "end:second"]
    calls = store.get_tool_calls(session.id)
    assert [call["arguments"]["label"] for call in calls] == ["first", "second"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("exclusive", "expected"),
    [
        (True, ["start:first", "end:first", "start:second", "end:second"]),
        (False, ["start:first", "start:second", "end:first", "end:second"]),
    ],
)
async def test_callable_concurrency_safe_evaluates_arguments(
    config, store, sample_repo, exclusive, expected
):
    events: list[str] = []
    adapter = ScriptedAdapter(
        [
            outcome(
                tool_calls=[
                    tool_call(
                        "argument_aware_record_tool",
                        {"label": "first", "exclusive": exclusive},
                        "first",
                    ),
                    tool_call(
                        "argument_aware_record_tool",
                        {"label": "second", "exclusive": exclusive},
                        "second",
                    ),
                ]
            ),
            outcome(text="Done."),
        ],
        config.providers["mock"],
    )
    loop = make_loop(config, store, adapter)
    loop.tools.register(_ArgumentAwareRecordingTool(events))
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")

    async def emit(_event, _data):
        pass

    result = await loop.run(session, "Run both", emit=emit)
    assert result.error is None
    assert events == expected


@pytest.mark.asyncio
async def test_legacy_four_element_pinned_prompt_key_is_reused(
    config, store, sample_repo, monkeypatch
):
    monkeypatch.delenv("SIWAH_TRUST_PROJECT_PROMPT", raising=False)
    adapter = ScriptedAdapter([outcome(text="Done.")], config.providers["mock"])
    loop = make_loop(config, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    legacy_build = json.dumps(["mock/model-a", "build", None, False])
    legacy_plan = json.dumps(["mock/model-a", "plan", None, False])
    store.update_session(
        session.id,
        metadata={
            "pinned_system_prompts": {
                legacy_build: "LEGACY BUILD PROMPT",
                legacy_plan: "LEGACY PLAN PROMPT",
            }
        },
    )

    async def emit(_event, _data):
        pass

    result = await loop.run(session, "Resume", emit=emit)
    assert result.error is None
    assert adapter.requests[0].messages[0].content == "LEGACY BUILD PROMPT"
    stored = store.get_session(session.id)
    assert stored is not None
    pinned = stored.metadata["pinned_system_prompts"]
    new_build = json.dumps(["mock/model-a", "build", None, False, False])
    new_plan = json.dumps(["mock/model-a", "plan", None, False, False])
    assert pinned[new_build] == "LEGACY BUILD PROMPT"
    assert pinned[new_plan] == "LEGACY PLAN PROMPT"
    assert legacy_build not in pinned
    assert legacy_plan not in pinned


@pytest.mark.asyncio
async def test_warm_catalog_loads_models_for_non_interactive_context(config, store, monkeypatch):
    cfg = config.model_copy(
        update={
            "providers": {
                **config.providers,
                "chatgpt": config.providers["mock"].model_copy(update={"api": "openai_responses"}),
            }
        }
    )
    adapter = ScriptedAdapter([outcome(text="Done.")], cfg.providers["chatgpt"])
    loop = make_loop(cfg, store, adapter)
    called: list[str] = []

    async def list_models(provider: str):
        called.append(provider)
        return []

    monkeypatch.setattr(loop.router.registry, "cached_model", lambda *_args: None)
    monkeypatch.setattr(loop.router.registry, "list_models", list_models)
    await loop._warm_catalog("chatgpt/model-a")
    assert called == ["chatgpt"]


@pytest.mark.asyncio
async def test_e2e_mock_fixes_bug_and_runs_tests(config, store: Store, sample_repo: Path):
    adapter = ScriptedAdapter(
        [
            outcome(
                tool_calls=[tool_call("read_file", {"path": "math_utils.py"})], allowance=0.001
            ),
            outcome(
                tool_calls=[
                    tool_call(
                        "edit_file",
                        {
                            "path": "math_utils.py",
                            "old_string": "return a - b",
                            "new_string": "return a + b",
                        },
                        "call_2",
                    )
                ],
                allowance=0.001,
            ),
            outcome(text="Fixed the failing test.", allowance=0.001),
        ],
        config.providers["mock"],
    )
    loop = make_loop(config, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    events: list[tuple[str, dict]] = []

    async def emit(event_type: str, data: dict) -> None:
        events.append((event_type, data))

    result = await loop.run(
        session,
        "Fix the failing test in math_utils.py",
        emit=emit,
        permission_resolver=approve_all(),
    )
    assert result.error is None
    assert result.text == "Fixed the failing test."
    assert result.steps == 3
    assert result.usage.allowance == pytest.approx(0.003)
    assert result.usage.steps == 3

    completed = subprocess.run(
        [sys.executable, "-m", "pytest", "-q"],
        cwd=sample_repo,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr

    messages = store.get_messages(session.id)
    assert [message.role for message in messages] == [
        "user",
        "assistant",
        "tool",
        "assistant",
        "tool",
        "assistant",
    ]
    assert len(store.get_tool_calls(session.id)) == 2
    event_types = [event_type for event_type, _data in events]
    assert "message.delta" in event_types
    assert event_types.count("tool.start") == 2
    assert event_types.count("tool.end") == 2
    assert event_types.count("usage") == 3
    assert event_types[-1] == "run.end"


@pytest.mark.asyncio
async def test_permission_denial_is_fed_back(config, store: Store, sample_repo: Path):
    config = config.model_copy(update={"permissions": PermissionsConfig(mode="ask")})
    adapter = ScriptedAdapter(
        [
            outcome(
                tool_calls=[
                    tool_call("read_file", {"path": "math_utils.py"}, "read_1"),
                    tool_call(
                        "edit_file",
                        {
                            "path": "math_utils.py",
                            "old_string": "return a - b",
                            "new_string": "return a + b",
                        },
                    ),
                ]
            ),
            outcome(text="I could not edit the file."),
        ],
        config.providers["mock"],
    )
    loop = make_loop(config, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    requests: list[PermissionRequest] = []

    async def deny(request: PermissionRequest, request_id: str) -> Approval:
        requests.append(request)
        return Approval(decision="deny", reason="not this time")

    async def emit(_event_type: str, _data: dict) -> None:
        return None

    result = await loop.run(
        session,
        "Fix the test",
        emit=emit,
        permission_resolver=deny,
    )
    assert result.error is None
    assert len(requests) == 1
    assert requests[0].tool == "edit_file"
    tool_messages = [m for m in store.get_messages(session.id) if m.role == "tool"]
    assert "not this time" in (tool_messages[-1].content or "")
    assert (sample_repo / "math_utils.py").read_text() == "def add(a, b):\n    return a - b\n"


@pytest.mark.asyncio
async def test_cancellation_emits_run_end(config, store: Store, sample_repo: Path):
    class SlowAdapter(ScriptedAdapter):
        async def stream_chat(self, request, *, session_id, emit):
            await asyncio.sleep(10)
            return outcome(text="late")

    adapter = SlowAdapter([], config.providers["mock"])
    loop = make_loop(config, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    events: list[tuple[str, dict]] = []

    async def emit(event_type: str, data: dict) -> None:
        events.append((event_type, data))

    task = asyncio.create_task(
        loop.run(
            session,
            "slow task",
            emit=emit,
            permission_resolver=approve_all(),
        )
    )
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert ("run.end", {"reason": "aborted"}) in events
    after = store.get_session(session.id)
    assert after is not None
    assert after.status == "idle"


@pytest.mark.asyncio
async def test_cancellation_while_waiting_for_permission_settles_the_tool_call(
    config, store: Store, sample_repo: Path
):
    config = config.model_copy(update={"permissions": PermissionsConfig(mode="ask")})
    adapter = ScriptedAdapter(
        [
            outcome(
                tool_calls=[
                    tool_call("read_file", {"path": "math_utils.py"}, "read_1"),
                ]
            ),
            outcome(
                tool_calls=[
                    tool_call(
                        "edit_file",
                        {
                            "path": "math_utils.py",
                            "old_string": "return a - b",
                            "new_string": "return a + b",
                        },
                        "edit_1",
                    )
                ]
            ),
        ],
        config.providers["mock"],
    )
    loop = make_loop(config, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    events: list[tuple[str, dict]] = []
    waiting = asyncio.Event()

    async def never(_request: PermissionRequest, _request_id: str) -> Approval:
        waiting.set()
        await asyncio.sleep(30)
        return Approval(decision="once")

    async def emit(event_type: str, data: dict) -> None:
        events.append((event_type, data))

    task = asyncio.create_task(
        loop.run(session, "edit the file", emit=emit, permission_resolver=never)
    )
    await asyncio.wait_for(waiting.wait(), timeout=2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    messages = store.get_messages(session.id)
    assert [message.role for message in messages] == [
        "user",
        "assistant",
        "tool",
        "assistant",
        "tool",
    ]
    assistant_call = messages[3].tool_calls[0]
    assert messages[4].tool_call_id == assistant_call.id
    assert "cancelled before this tool result" in (messages[4].content or "")
    calls = store.get_tool_calls(session.id)
    assert calls[-1]["id"] == assistant_call.id
    assert calls[-1]["status"] == "cancelled"
    assert [event_type for event_type, _data in events][-1] == "run.end"
    assert any(
        event_type == "tool.end" and data.get("status") == "cancelled"
        for event_type, data in events
    )
    assert any(
        event_type == "permission.resolved" and data.get("decision") == "deny"
        for event_type, data in events
    )
    assert (sample_repo / "math_utils.py").read_text() == "def add(a, b):\n    return a - b\n"


@pytest.mark.asyncio
async def test_max_steps(config, store: Store, sample_repo: Path):
    config = config.model_copy(update={"agent": config.agent.model_copy(update={"max_steps": 1})})
    adapter = ScriptedAdapter(
        [outcome(tool_calls=[tool_call("read_file", {"path": "README.md"})])],
        config.providers["mock"],
    )
    loop = make_loop(config, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")

    async def emit(_event_type: str, _data: dict) -> None:
        return None

    result = await loop.run(session, "loop", emit=emit, permission_resolver=approve_all())
    assert result.error == "max_steps"
    assert result.steps == 1


@pytest.mark.asyncio
async def test_interactive_runs_tolerate_an_old_agent_config_snapshot(
    config, store: Store, sample_repo: Path
):
    # A preview daemon may load a newer loop.py with an older config module.
    # Missing interactive_max_steps must fall back to "no cap", not crash.
    data = config.agent.model_dump()
    data.pop("interactive_max_steps")
    agent = SimpleNamespace(**data)
    old_config = config.model_copy(update={"agent": cast(Any, agent)})
    adapter = ScriptedAdapter([outcome(text="Done.")], config.providers["mock"])
    loop = make_loop(old_config, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")

    async def emit(_event_type: str, _data: dict) -> None:
        return None

    result = await loop.run(
        session,
        "compatibility check",
        emit=emit,
        permission_resolver=approve_all(),
        extend_budget=True,
    )
    assert result.error is None
    assert result.text == "Done."


@pytest.mark.asyncio
async def test_interactive_runs_are_not_capped_by_the_hard_step_budget(
    config, store: Store, sample_repo: Path
):
    config = config.model_copy(
        update={
            "agent": config.agent.model_copy(
                update={
                    "max_steps": 2,
                    "interactive_max_steps": 0,
                    "max_completion_nudges": 0,
                }
            )
        }
    )
    calls = [
        outcome(tool_calls=[tool_call("read_file", {"path": f"file_{index}.txt"}, f"call_{index}")])
        for index in range(55)
    ]
    for index in range(55):
        (sample_repo / f"file_{index}.txt").write_text(f"File {index}", encoding="utf-8")
    adapter = ScriptedAdapter(
        [*calls, outcome(text="Finished after a long task.")], config.providers["mock"]
    )
    loop = make_loop(config, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")

    async def emit(_event_type: str, _data: dict) -> None:
        return None

    result = await loop.run(
        session,
        "long task",
        emit=emit,
        permission_resolver=approve_all(),
        extend_budget=True,
    )
    assert result.error is None
    assert result.steps == 56
    assert result.text == "Finished after a long task."


def test_edit_diff_hunk_counts_match_lines():
    from siwah.core.loop import edit_diff

    patch = edit_diff("math_utils.py", "return a - b", "return a + b")
    assert "@@ -1,1 +1,1 @@" in patch
    assert "-return a - b" in patch
    assert "+return a + b" in patch

    multiline = edit_diff("x.py", "a\nb", "a\nc\nd")
    assert "@@ -1,2 +1,3 @@" in multiline
    assert "-a\n-b" in multiline
    assert "+a\n+c\n+d" in multiline


@pytest.mark.asyncio
async def test_write_file_new_file_does_not_emit_an_empty_diff(
    config, store: Store, sample_repo: Path
):
    adapter = ScriptedAdapter(
        [
            outcome(
                tool_calls=[
                    tool_call(
                        "write_file",
                        {"path": "new_module.py", "content": "value = 1\n"},
                    )
                ]
            ),
            outcome(text="Created the module."),
        ],
        config.providers["mock"],
    )
    loop = make_loop(config, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    events: list[tuple[str, dict]] = []

    async def emit(event_type: str, data: dict) -> None:
        events.append((event_type, data))

    result = await loop.run(
        session, "create a module", emit=emit, permission_resolver=approve_all()
    )
    assert result.error is None
    assert (sample_repo / "new_module.py").read_text(encoding="utf-8") == "value = 1\n"
    assert [data for event_type, data in events if event_type == "diff"] == []


@pytest.mark.asyncio
async def test_write_file_replacement_still_emits_a_real_diff(
    config, store: Store, sample_repo: Path
):
    target = sample_repo / "replace_me.py"
    target.write_text("old = 1\n", encoding="utf-8")
    adapter = ScriptedAdapter(
        [
            outcome(
                tool_calls=[
                    tool_call("read_file", {"path": "replace_me.py"}, "read_1"),
                    tool_call(
                        "write_file",
                        {"path": "replace_me.py", "content": "new = 2\n"},
                    ),
                ]
            ),
            outcome(text="Replaced the file."),
        ],
        config.providers["mock"],
    )
    loop = make_loop(config, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    events: list[tuple[str, dict]] = []

    async def emit(event_type: str, data: dict) -> None:
        events.append((event_type, data))

    result = await loop.run(
        session, "replace the file", emit=emit, permission_resolver=approve_all()
    )
    assert result.error is None
    diffs = [data for event_type, data in events if event_type == "diff"]
    assert len(diffs) == 1
    assert "-old = 1" in diffs[0]["patch"]
    assert "+new = 2" in diffs[0]["patch"]


@pytest.mark.asyncio
async def test_productive_step_budget_extends(config, store: Store, sample_repo: Path):
    config = config.model_copy(
        update={
            "agent": config.agent.model_copy(
                update={
                    "max_steps": 2,
                    "interactive_max_steps": 2,
                    "step_extension": 2,
                    "max_steps_ceiling": 4,
                }
            )
        }
    )
    adapter = ScriptedAdapter(
        [
            outcome(
                tool_calls=[
                    tool_call(
                        "todo",
                        {"items": [{"id": "a", "content": "work", "status": "in_progress"}]},
                    )
                ]
            ),
            outcome(
                tool_calls=[
                    tool_call(
                        "todo",
                        {"items": [{"id": "a", "content": "work", "status": "done"}]},
                    )
                ]
            ),
            outcome(text="Done."),
        ],
        config.providers["mock"],
    )
    loop = make_loop(config, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    events: list[tuple[str, dict]] = []

    async def emit(event_type: str, data: dict) -> None:
        events.append((event_type, data))

    result = await loop.run(
        session,
        "long task",
        emit=emit,
        permission_resolver=approve_all(),
        extend_budget=True,
    )
    assert result.error is None
    assert result.steps == 3
    assert any(event_type == "budget.extended" for event_type, _data in events)
    assert session_todos(store, session.id)[0]["status"] == "done"


@pytest.mark.asyncio
async def test_stalled_run_stops_before_ceiling(config, store: Store, sample_repo: Path):
    config = config.model_copy(
        update={
            "agent": config.agent.model_copy(
                update={
                    "max_steps": 5,
                    "interactive_max_steps": 5,
                    "step_extension": 5,
                    "max_steps_ceiling": 20,
                    "stall_limit": 2,
                }
            )
        }
    )
    adapter = ScriptedAdapter(
        [
            outcome(tool_calls=[tool_call("unknown_tool", {}, "call_a")]),
            outcome(tool_calls=[tool_call("unknown_tool", {}, "call_b")]),
        ],
        config.providers["mock"],
    )
    loop = make_loop(config, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    events: list[tuple[str, dict]] = []

    async def emit(event_type: str, data: dict) -> None:
        events.append((event_type, data))

    result = await loop.run(
        session,
        "stuck task",
        emit=emit,
        permission_resolver=approve_all(),
        extend_budget=True,
    )
    assert result.error == "stalled"
    assert result.steps == 2
    assert any(
        event_type == "error" and data.get("code") == "stalled" for event_type, data in events
    )


@pytest.mark.asyncio
async def test_todos_survive_across_runs_and_are_restored(config, store: Store, sample_repo: Path):
    adapter = ScriptedAdapter([outcome(text="Done.")], config.providers["mock"])
    loop = make_loop(config, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    store.update_session(
        session.id,
        metadata={
            "todos": [
                {"id": "a", "content": "first item", "status": "done"},
                {"id": "b", "content": "second item", "status": "done"},
            ]
        },
    )
    events: list[tuple[str, dict]] = []

    async def emit(event_type: str, data: dict) -> None:
        events.append((event_type, data))

    result = await loop.run(
        session,
        "continue",
        emit=emit,
        permission_resolver=approve_all(),
        extend_budget=True,
    )
    assert result.error is None
    system = "\n".join(
        message.content or ""
        for message in adapter.requests[0].messages
        if message.role == "system"
    )
    assert "Restored todo list" in system
    assert "2 todo items" in system
    assert "first item" in system
    assert "second item" in system
    assert "Preserve these ids and unfinished items" in system
    assert any(
        record.get("type") == "runtime_notice"
        and "Restored todo list" in str(record.get("content") or "")
        for record in trajectory_records(session.id)
    )
    assert not any(
        message.role == "system" and "Restored todo list" in (message.content or "")
        for message in store.get_messages(session.id)
    )
    assert any(event_type == "todo.update" for event_type, _data in events)
    todos = session_todos(store, session.id)
    assert [item["content"] for item in todos] == ["first item", "second item"]


@pytest.mark.asyncio
async def test_completion_gate_requires_todo_reconciliation(
    config, store: Store, sample_repo: Path
):
    adapter = ScriptedAdapter(
        [
            outcome(
                tool_calls=[
                    tool_call(
                        "todo",
                        {
                            "items": [
                                {"id": "a", "content": "done part", "status": "done"},
                                {"id": "b", "content": "report", "status": "in_progress"},
                            ]
                        },
                    )
                ]
            ),
            outcome(text="All done."),
            outcome(
                tool_calls=[
                    tool_call(
                        "todo",
                        {
                            "items": [
                                {"id": "a", "content": "done part", "status": "done"},
                                {"id": "b", "content": "report", "status": "done"},
                            ]
                        },
                    )
                ]
            ),
            outcome(text="All done."),
        ],
        config.providers["mock"],
    )
    loop = make_loop(config, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    events: list[tuple[str, dict]] = []

    async def emit(event_type: str, data: dict) -> None:
        events.append((event_type, data))

    result = await loop.run(
        session,
        "finish the report",
        emit=emit,
        permission_resolver=approve_all(),
        extend_budget=True,
    )
    assert result.error is None
    assert result.steps == 4
    assert any(
        event_type == "completion.check" and data.get("reason") == "todos"
        for event_type, data in events
    )
    assert "Completion check" in (adapter.requests[2].messages[-1].content or "")
    todos = session_todos(store, session.id)
    assert all(item["status"] == "done" for item in todos)


@pytest.mark.asyncio
async def test_completion_does_not_promote_unfinished_todo(config, store: Store, sample_repo: Path):
    config = config.model_copy(
        update={"agent": config.agent.model_copy(update={"max_completion_nudges": 1})}
    )
    adapter = ScriptedAdapter(
        [
            outcome(
                tool_calls=[
                    tool_call(
                        "todo",
                        {"items": [{"id": "a", "content": "report", "status": "in_progress"}]},
                    )
                ]
            ),
            outcome(text="Finished."),
            outcome(text="Finished."),
        ],
        config.providers["mock"],
    )
    loop = make_loop(config, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")

    async def emit(_event_type: str, _data: dict) -> None:
        return None

    result = await loop.run(
        session,
        "finish",
        emit=emit,
        permission_resolver=approve_all(),
        extend_budget=True,
    )
    assert result.error is None
    todos = session_todos(store, session.id)
    assert todos[0]["status"] == "in_progress"


@pytest.mark.asyncio
async def test_completed_run_emits_empty_todo_sync(config, store: Store, sample_repo: Path):
    adapter = ScriptedAdapter([outcome(text="Done.")], config.providers["mock"])
    loop = make_loop(config, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    events: list[tuple[str, dict]] = []

    async def emit(event_type: str, data: dict) -> None:
        events.append((event_type, data))

    result = await loop.run(
        session,
        "hello",
        emit=emit,
        permission_resolver=approve_all(),
        extend_budget=True,
    )
    assert result.error is None
    todo_events = [data for event_type, data in events if event_type == "todo.update"]
    assert todo_events and todo_events[-1]["items"] == []


async def test_alternating_successful_reads_trigger_stall_guard(config, store, sample_repo):
    cfg = config.model_copy(update={"agent": config.agent.model_copy(update={"stall_limit": 3})})
    adapter = ScriptedAdapter(
        [
            *[
                outcome(
                    tool_calls=[
                        tool_call(
                            "read_file",
                            {"path": "README.md" if index % 2 == 0 else "math_utils.py"},
                            f"read_{index}",
                        )
                    ]
                )
                for index in range(7)
            ],
            outcome(text="Final project review"),
        ],
        cfg.providers["mock"],
    )
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    events = []

    async def emit(event, data):
        events.append((event, data))

    result = await make_loop(cfg, store, adapter).run(
        session, "Read the project", emit=emit, extend_budget=True
    )
    assert result.error is None
    assert result.text == "Final project review"
    assert result.steps == 8
    assert all(call["status"] == "ok" for call in store.get_tool_calls(session.id))
    assert adapter.requests[-1].tools == []
    assert any(
        event == "completion.check" and data["status"] == "stall_finalize" for event, data in events
    )


@pytest.mark.asyncio
async def test_repeated_identical_calls_do_not_extend_budget(
    config, store: Store, sample_repo: Path
):
    config = config.model_copy(
        update={
            "agent": config.agent.model_copy(
                update={
                    "max_steps": 2,
                    "interactive_max_steps": 2,
                    "step_extension": 10,
                    "max_steps_ceiling": 20,
                }
            )
        }
    )
    repeated = [tool_call("read_file", {"path": "README.md"}, f"call_{index}") for index in (1, 2)]
    adapter = ScriptedAdapter(
        [outcome(tool_calls=[call]) for call in repeated],
        config.providers["mock"],
    )
    loop = make_loop(config, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")

    async def emit(_event_type: str, _data: dict) -> None:
        return None

    result = await loop.run(
        session,
        "read the same file twice",
        emit=emit,
        permission_resolver=approve_all(),
        extend_budget=True,
    )
    assert result.error == "max_steps"
    assert result.steps == 2


@pytest.mark.asyncio
async def test_final_answer_does_not_trigger_extra_self_check(
    config, store: Store, sample_repo: Path
):
    config = config.model_copy(
        update={
            "agent": config.agent.model_copy(
                update={
                    "max_steps": 6,
                    "max_completion_nudges": 1,
                }
            )
        }
    )
    adapter = ScriptedAdapter(
        [
            outcome(
                tool_calls=[
                    tool_call("read_file", {"path": "math_utils.py"}, "read_math"),
                    tool_call(
                        "edit_file",
                        {
                            "path": "math_utils.py",
                            "old_string": "return a - b",
                            "new_string": "return a + b",
                        },
                        "edit_math",
                    ),
                ]
            ),
            outcome(text="Fixed the bug."),
            outcome(text="Fixed and verified; final answer."),
        ],
        config.providers["mock"],
    )
    loop = make_loop(config, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    events: list[tuple[str, dict]] = []

    async def emit(event_type: str, data: dict) -> None:
        events.append((event_type, data))

    result = await loop.run(
        session,
        "fix the bug",
        emit=emit,
        permission_resolver=approve_all(),
        extend_budget=True,
    )
    assert result.error is None
    assert result.steps == 2
    assert result.text == "Fixed the bug."
    assert (sample_repo / "math_utils.py").read_text() == "def add(a, b):\n    return a + b\n"
    assert not any(
        event_type == "completion.check" and data.get("reason") == "self_check"
        for event_type, data in events
    )


@pytest.mark.asyncio
async def test_memory_cue_nudges_memory_write(config, store: Store, sample_repo: Path):
    config = config.model_copy(
        update={"agent": config.agent.model_copy(update={"max_completion_nudges": 2})}
    )
    adapter = ScriptedAdapter(
        [
            outcome(text="I will remember that."),
            outcome(
                tool_calls=[
                    tool_call(
                        "memory_write",
                        {"target": "user", "content": "Always use pytest -q"},
                    )
                ]
            ),
            outcome(text="Remembered."),
        ],
        config.providers["mock"],
    )
    loop = make_loop(config, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    events: list[tuple[str, dict]] = []

    async def emit(event_type: str, data: dict) -> None:
        events.append((event_type, data))

    result = await loop.run(
        session,
        "ingat: always use pytest -q",
        emit=emit,
        permission_resolver=approve_all(),
        extend_budget=True,
    )
    assert result.error is None
    assert result.steps == 3
    assert any(
        event_type == "completion.check" and data.get("reason") == "memory"
        for event_type, data in events
    )
    assert "Always use pytest -q" in read_memory(sample_repo).user.content


@pytest.mark.asyncio
async def test_memory_cue_ignores_incidental_never_in_task_text(
    config, store: Store, sample_repo: Path
):
    config = config.model_copy(
        update={"agent": config.agent.model_copy(update={"max_completion_nudges": 2})}
    )
    adapter = ScriptedAdapter([outcome(text="The flag stays cleared.")], config.providers["mock"])
    loop = make_loop(config, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    events: list[tuple[str, dict]] = []

    async def emit(event_type: str, data: dict) -> None:
        events.append((event_type, data))

    result = await loop.run(
        session,
        "Make sure the running flag is never cleared.",
        emit=emit,
        permission_resolver=approve_all(),
        extend_budget=True,
    )
    assert result.error is None
    assert result.steps == 1
    assert result.text == "The flag stays cleared."
    assert not any(
        event_type == "completion.check" and data.get("reason") == "memory"
        for event_type, data in events
    )


@pytest.mark.asyncio
async def test_empty_final_answer_is_nudged(config, store: Store, sample_repo: Path):
    config = config.model_copy(
        update={"agent": config.agent.model_copy(update={"max_completion_nudges": 1})}
    )
    adapter = ScriptedAdapter(
        [outcome(), outcome(text="Done.")],
        config.providers["mock"],
    )
    loop = make_loop(config, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    events: list[tuple[str, dict]] = []

    async def emit(event_type: str, data: dict) -> None:
        events.append((event_type, data))

    result = await loop.run(
        session,
        "do the work",
        emit=emit,
        permission_resolver=approve_all(),
        extend_budget=True,
    )
    assert result.error is None
    assert result.steps == 2
    assert result.text == "Done."
    assert any(
        event_type == "completion.check" and data.get("reason") == "empty"
        for event_type, data in events
    )


@pytest.mark.asyncio
async def test_runtime_notices_are_ephemeral_but_audited(config, store: Store, sample_repo: Path):
    config = config.model_copy(
        update={"agent": config.agent.model_copy(update={"max_completion_nudges": 1})}
    )
    adapter = ScriptedAdapter(
        [outcome(), outcome(text="Done.")],
        config.providers["mock"],
    )
    loop = make_loop(config, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    events: list[tuple[str, dict]] = []

    async def emit(event_type: str, data: dict) -> None:
        events.append((event_type, data))

    result = await loop.run(
        session,
        "do the work",
        emit=emit,
        permission_resolver=approve_all(),
        extend_budget=True,
    )
    assert result.error is None
    assert result.text == "Done."
    notice = "Your last turn produced no answer and no tool calls."
    assert any(
        event_type == "completion.check" and data.get("reason") == "empty"
        for event_type, data in events
    )
    assert any(
        message.role == "system" and notice in (message.content or "")
        for message in adapter.requests[-1].messages
    )
    notices = [
        record
        for record in trajectory_records(session.id)
        if record.get("type") == "runtime_notice"
    ]
    assert any(notice in str(record.get("content") or "") for record in notices)
    assert not any(
        message.role == "system" and notice in (message.content or "")
        for message in store.get_messages(session.id)
    )


@pytest.mark.asyncio
async def test_loop_persists_working_memory_and_injects_restored_context(
    config, store: Store, sample_repo: Path
):
    adapter = ScriptedAdapter(
        [
            outcome(tool_calls=[tool_call("read_file", {"path": "math_utils.py"}, "read_math")]),
            outcome(
                tool_calls=[
                    tool_call(
                        "edit_file",
                        {
                            "path": "math_utils.py",
                            "old_string": "return a - b",
                            "new_string": "return a + b",
                        },
                        "edit_math",
                    )
                ]
            ),
            outcome(text="Fixed the math bug."),
        ],
        config.providers["mock"],
    )
    loop = make_loop(config, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    events: list[tuple[str, dict]] = []

    async def emit(event_type: str, data: dict) -> None:
        events.append((event_type, data))

    first = await loop.run(
        session,
        "Fix the failing math test",
        emit=emit,
        permission_resolver=approve_all(),
    )
    assert first.error is None
    stored = store.get_session(session.id)
    assert stored is not None
    memory = stored.metadata["working_memory"]
    assert memory["goal"] == "Fix the failing math test"
    assert any(
        entry["path"] == "math_utils.py"
        and entry["operation"] == "edit_file"
        and entry["step"] == 2
        for entry in memory["files"]
    )
    assert memory["current_state"] == "Fixed the math bug."
    assert "def add" not in json.dumps(memory)

    second_adapter = ScriptedAdapter([outcome(text="All set.")], config.providers["mock"])
    second_loop = make_loop(config, store, second_adapter)
    second = await second_loop.run(stored, "Continue", emit=emit)
    assert second.error is None
    memory_notices = [
        message.content or ""
        for message in second_adapter.requests[0].messages
        if message.role == "system" and (message.content or "").startswith("## Working memory\n")
    ]
    assert len(memory_notices) == 1
    assert "Fix the failing math test" in memory_notices[0]
    assert "math_utils.py" in memory_notices[0]
    assert not any(
        (message.content or "").startswith("## Working memory\n")
        for message in store.get_messages(session.id)
    )


@pytest.mark.asyncio
async def test_parallel_reads_merge_file_state_into_session_metadata(
    config, store: Store, sample_repo: Path
):
    adapter = ScriptedAdapter(
        [
            outcome(
                tool_calls=[
                    tool_call("read_file", {"path": "README.md"}, "read_readme"),
                    tool_call("read_file", {"path": "math_utils.py"}, "read_math"),
                ]
            ),
            outcome(
                tool_calls=[
                    tool_call(
                        "edit_file",
                        {
                            "path": "math_utils.py",
                            "old_string": "return a - b",
                            "new_string": "return a + b",
                        },
                        "edit_math",
                    )
                ]
            ),
            outcome(text="Done."),
        ],
        config.providers["mock"],
    )
    loop = make_loop(config, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")

    async def emit(_event_type: str, _data: dict) -> None:
        return None

    result = await loop.run(
        session,
        "Read both files and fix math_utils.py",
        emit=emit,
        permission_resolver=approve_all(),
    )
    assert result.error is None
    assert (sample_repo / "math_utils.py").read_text() == "def add(a, b):\n    return a + b\n"
    calls = store.get_tool_calls(session.id)
    assert [(call["name"], call["status"]) for call in calls] == [
        ("read_file", "ok"),
        ("read_file", "ok"),
        ("edit_file", "ok"),
    ]
    stored = store.get_session(session.id)
    assert stored is not None
    entries = stored.metadata["file_states"]["entries"]
    for name in ("README.md", "math_utils.py"):
        path = str((sample_repo / name).resolve())
        assert path in entries
        expected = hashlib.sha256((sample_repo / name).read_bytes()).hexdigest()
        assert entries[path]["sha256"] == expected
        assert entries[path]["full_read"] is True
    assert "def add" not in json.dumps(entries)


@pytest.mark.asyncio
async def test_compaction_invalidates_hidden_read_state_and_reread_restores(
    config, store: Store, sample_repo: Path
):
    cfg = config.model_copy(
        update={
            "context": config.context.model_copy(
                update={
                    "max_context_tokens": 50,
                    "auto_compact_percent": 1.0,
                    "keep_recent_tool_results": 1,
                }
            )
        }
    )
    adapter = ScriptedAdapter(
        [
            outcome(tool_calls=[tool_call("read_file", {"path": "math_utils.py"}, "read_1")]),
            outcome(tool_calls=[tool_call("read_file", {"path": "README.md"}, "read_2")]),
            outcome(
                tool_calls=[
                    tool_call(
                        "write_file",
                        {
                            "path": "math_utils.py",
                            "content": "def add(a, b):\n    return a + b\n",
                        },
                        "write_1",
                    )
                ]
            ),
            outcome(tool_calls=[tool_call("read_file", {"path": "math_utils.py"}, "read_3")]),
            outcome(text="Done."),
        ],
        cfg.providers["mock"],
    )
    loop = make_loop(cfg, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")

    async def emit(_event_type: str, _data: dict) -> None:
        return None

    result = await loop.run(
        session,
        "Edit math_utils.py after compaction",
        emit=emit,
        permission_resolver=approve_all(),
    )
    assert result.error is None
    assert any(
        message.role == "system" and (message.content or "").startswith("[compacted context]")
        for request in adapter.requests
        for message in request.messages
    )
    calls = store.get_tool_calls(session.id)
    assert [(call["name"], call["status"]) for call in calls] == [
        ("read_file", "ok"),
        ("read_file", "ok"),
        ("write_file", "error"),
        ("read_file", "ok"),
    ]
    write_call = calls[2]
    assert "Read the full file first" in write_call["result"]["output"]
    reread_output = calls[3]["result"]["output"]
    assert reread_output != UNCHANGED_READ_STUB
    assert "return a - b" in reread_output
    assert (sample_repo / "math_utils.py").read_text() == "def add(a, b):\n    return a - b\n"

    stored = store.get_session(session.id)
    assert stored is not None
    entries = stored.metadata["file_states"]["entries"]
    math_path = str((sample_repo / "math_utils.py").resolve())
    readme_path = str((sample_repo / "README.md").resolve())
    assert (
        entries[math_path]["sha256"]
        == hashlib.sha256((sample_repo / "math_utils.py").read_bytes()).hexdigest()
    )
    assert entries[math_path]["full_read"] is True
    assert entries[math_path]["content_visible"] is True
    assert (
        entries[readme_path]["sha256"]
        == hashlib.sha256((sample_repo / "README.md").read_bytes()).hexdigest()
    )
    assert entries[readme_path]["full_read"] is False
    assert entries[readme_path]["content_visible"] is False


@pytest.mark.asyncio
async def test_compaction_stops_retrying_when_no_progress(config, store: Store, sample_repo: Path):
    class HugeSummaryAdapter(ScriptedAdapter):
        async def stream_chat(self, request, *, session_id, emit):
            system = request.messages[0].content or "" if request.messages else ""
            if "compact a coding-agent transcript" in system:
                self.requests.append(request)
                return StreamOutcome(
                    provider="mock",
                    model="model-a",
                    text="## Goal\n" + "x" * 20_000,
                    usage=Usage(input_tokens=10, output_tokens=5),
                    finish_reason="stop",
                )
            return await super().stream_chat(request, session_id=session_id, emit=emit)

    cfg = config.model_copy(
        update={
            "roles": RolesConfig(main="mock/model-a", fast="mock/model-a"),
            "context": ContextConfig(
                keep_recent_tool_results=10,
                auto_compact_percent=10,
                max_context_tokens=10,
            ),
            "agent": config.agent.model_copy(update={"max_steps": 8}),
        }
    )
    adapter = HugeSummaryAdapter(
        [
            *[
                outcome(tool_calls=[tool_call("read_file", {"path": "README.md"}, f"read_{i}")])
                for i in range(7)
            ],
            outcome(text="Done."),
        ],
        cfg.providers["mock"],
    )
    loop = make_loop(cfg, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    events: list[str] = []

    async def emit(event_type: str, _data: dict) -> None:
        events.append(event_type)

    result = await loop.run(session, "Keep compacting", emit=emit)
    assert result.error is None
    assert 1 <= events.count("context.compact") <= 3


@pytest.mark.asyncio
async def test_compaction_stops_after_repeated_failures(
    config, store: Store, sample_repo: Path, monkeypatch
):
    cfg = config.model_copy(
        update={
            "context": ContextConfig(
                keep_recent_tool_results=2,
                auto_compact_percent=10,
                max_context_tokens=10,
            ),
            "agent": config.agent.model_copy(update={"max_steps": 6}),
        }
    )
    adapter = ScriptedAdapter(
        [
            *[
                outcome(tool_calls=[tool_call("read_file", {"path": "README.md"}, f"read_{i}")])
                for i in range(5)
            ],
            outcome(text="Done."),
        ],
        cfg.providers["mock"],
    )
    loop = make_loop(cfg, store, adapter)
    attempts = 0

    async def failing_compact(*_args, **_kwargs):
        nonlocal attempts
        attempts += 1
        raise RuntimeError("compaction failed")

    monkeypatch.setattr(loop, "_compact", failing_compact)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    events: list[str] = []

    async def emit(event_type: str, _data: dict) -> None:
        events.append(event_type)

    result = await loop.run(session, "Keep compacting", emit=emit)
    assert result.error is None
    assert attempts == 2
    assert "context.compact" not in events


@pytest.mark.asyncio
async def test_reactive_compaction_retries_once_on_context_length_error(
    config, store: Store, sample_repo: Path
):
    class ContextLengthAdapter(ScriptedAdapter):
        def __init__(self, outcomes, provider_config):
            super().__init__(outcomes, provider_config)
            self.main_calls = 0

        async def stream_chat(self, request, *, session_id, emit):
            system = request.messages[0].content or "" if request.messages else ""
            if "compact a coding-agent transcript" in system:
                self.requests.append(request)
                return StreamOutcome(
                    provider="mock",
                    model="model-a",
                    text="## Goal\nCompacted goal\n\n## Decisions\n- keep it short",
                    usage=Usage(input_tokens=10, output_tokens=5),
                    finish_reason="stop",
                )
            self.main_calls += 1
            if self.main_calls == 1:
                raise ProviderError(
                    "This model's maximum context length is 4096 tokens.",
                    code="context_length_exceeded",
                    status=400,
                )
            return await super().stream_chat(request, session_id=session_id, emit=emit)

    cfg = config.model_copy(
        update={
            "roles": RolesConfig(main="mock/model-a", fast="mock/model-a"),
            "agent": config.agent.model_copy(update={"max_steps": 4}),
        }
    )
    adapter = ContextLengthAdapter([outcome(text="Done.")], cfg.providers["mock"])
    loop = make_loop(cfg, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    events: list[tuple[str, dict]] = []

    async def emit(event_type: str, data: dict) -> None:
        if event_type == "context.compact":
            events.append((event_type, data))

    result = await loop.run(session, "Retry after context length error", emit=emit)
    assert result.error is None
    assert result.text == "Done."
    assert adapter.main_calls == 2
    assert len(events) == 1
    assert events[0][1]["source"] == "model"
    updated = store.get_session(session.id)
    assert updated is not None
    assert "Compacted goal" in str(updated.metadata.get("context_summary") or "")
    notices = [
        record
        for record in trajectory_records(session.id)
        if record.get("type") == "runtime_notice" and record.get("kind") == "reactive_compaction"
    ]
    assert len(notices) == 1
    assert "context was too long" in notices[0]["content"].lower()
    retry_request = adapter.requests[-1]
    assert any(
        message.role == "system" and "context was too long" in (message.content or "").lower()
        for message in retry_request.messages
    )
    assert all(
        "context was too long" not in (message.content or "").lower()
        for message in store.get_messages(session.id)
    )


@pytest.mark.asyncio
async def test_reactive_compaction_retries_only_once(config, store: Store, sample_repo: Path):
    class AlwaysContextLengthAdapter(ScriptedAdapter):
        def __init__(self, outcomes, provider_config):
            super().__init__(outcomes, provider_config)
            self.main_calls = 0

        async def stream_chat(self, request, *, session_id, emit):
            system = request.messages[0].content or "" if request.messages else ""
            if "compact a coding-agent transcript" in system:
                self.requests.append(request)
                return StreamOutcome(
                    provider="mock",
                    model="model-a",
                    text="## Goal\nCompacted goal",
                    usage=Usage(input_tokens=10, output_tokens=5),
                    finish_reason="stop",
                )
            self.main_calls += 1
            raise ProviderError(
                "This model's maximum context length is 4096 tokens.",
                code="context_length_exceeded",
                status=400,
            )

    cfg = config.model_copy(
        update={
            "roles": RolesConfig(main="mock/model-a", fast="mock/model-a"),
            "agent": config.agent.model_copy(update={"max_steps": 4}),
        }
    )
    adapter = AlwaysContextLengthAdapter([], cfg.providers["mock"])
    loop = make_loop(cfg, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    events: list[str] = []

    async def emit(event_type: str, _data: dict) -> None:
        events.append(event_type)

    result = await loop.run(session, "Still too long", emit=emit)
    assert result.error is not None
    assert adapter.main_calls == 2
    assert events.count("context.compact") == 1


@pytest.mark.asyncio
async def test_ambiguous_provider_error_is_not_retried_with_compaction(
    config, store: Store, sample_repo: Path
):
    class AmbiguousAdapter(ScriptedAdapter):
        def __init__(self, outcomes, provider_config):
            super().__init__(outcomes, provider_config)
            self.main_calls = 0

        async def stream_chat(self, request, *, session_id, emit):
            system = request.messages[0].content or "" if request.messages else ""
            if "compact a coding-agent transcript" in system:
                self.requests.append(request)
                return StreamOutcome(
                    provider="mock",
                    model="model-a",
                    text="## Goal\nShould not run",
                    usage=Usage(input_tokens=10, output_tokens=5),
                    finish_reason="stop",
                )
            self.main_calls += 1
            raise ProviderError(
                "Invalid tool schema in request",
                code="provider_bad_request",
                status=400,
            )

    cfg = config.model_copy(
        update={
            "roles": RolesConfig(main="mock/model-a", fast="mock/model-a"),
            "agent": config.agent.model_copy(update={"max_steps": 4}),
        }
    )
    adapter = AmbiguousAdapter([], cfg.providers["mock"])
    loop = make_loop(cfg, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    events: list[str] = []

    async def emit(event_type: str, _data: dict) -> None:
        events.append(event_type)

    result = await loop.run(session, "Do not guess", emit=emit)
    assert result.error is not None
    assert "Invalid tool schema" in result.error
    assert adapter.main_calls == 1
    assert "context.compact" not in events
    assert not any(
        record.get("type") == "runtime_notice" and record.get("kind") == "reactive_compaction"
        for record in trajectory_records(session.id)
    )


@pytest.mark.asyncio
async def test_loop_records_prompt_observability(config, store: Store, sample_repo: Path):
    adapter = ScriptedAdapter([outcome(text="Done.")], config.providers["mock"])
    loop = make_loop(config, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")

    async def emit(_event_type: str, _data: dict) -> None:
        return None

    result = await loop.run(session, "Say hello", emit=emit)
    assert result.error is None
    stored = store.get_session(session.id)
    assert stored is not None
    metadata = stored.metadata
    observability = metadata["prompt_observability"]
    prompt_hash = observability["prompt_hash"]
    assert len(prompt_hash) == 64
    assert all(char in "0123456789abcdef" for char in prompt_hash)
    assert observability["mode"] == "build"
    assert isinstance(observability["prompt_key"], str)
    sections = observability["sections"]
    assert isinstance(sections, list) and sections
    names = [section["name"] for section in sections]
    for expected in ("language", "core.identity", "workspace"):
        assert expected in names
    for section in sections:
        assert set(section) == {"name", "source", "chars", "tokens"}
        assert section["chars"] >= 0
        assert section["tokens"] > 0
    assert set(observability) == {
        "prompt_key",
        "prompt_hash",
        "mode",
        "sections",
        "tools",
        "tool_names",
        "tool_tokens",
        "tool_count",
    }
    tool_names = observability["tool_names"]
    assert isinstance(tool_names, list) and "read_file" in tool_names
    assert observability["tool_count"] == len(tool_names)
    assert observability["tool_tokens"] > 0
    assert [entry["name"] for entry in observability["tools"]] == tool_names
    assert all(set(entry) == {"name", "tokens"} for entry in observability["tools"])
    assert sum(entry["tokens"] for entry in observability["tools"]) == observability["tool_tokens"]
    pinned = metadata["pinned_system_prompts"]
    assert isinstance(pinned, dict) and pinned
    assert all(isinstance(value, str) and value for value in pinned.values())

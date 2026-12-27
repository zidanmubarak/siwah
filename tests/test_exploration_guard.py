from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from siwah.config import ContextConfig
from siwah.core.loop.progress import EvidenceTracker, RepeatedCallTracker
from siwah.core.storage import Store
from siwah.paths import trajectories_dir
from siwah.permissions.policy import Approval, PermissionRequest
from siwah.tools.base import Tool, ToolContext, ToolRegistry, ToolResult
from siwah.tools.runtime import default_tools

from .conftest import ScriptedAdapter, make_loop, outcome, tool_call


def trajectory_notices(session_id: str) -> list[str]:
    path = trajectories_dir() / f"{session_id}.jsonl"
    if not path.exists():
        return []
    records = [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    return [
        str(record.get("content") or "")
        for record in records
        if record.get("type") == "runtime_notice"
    ]


@pytest.mark.asyncio
async def test_repeated_inspection_without_edits_gets_reminders_but_never_stops(
    config, store: Store, sample_repo: Path
):
    cfg = config.model_copy(
        update={
            "agent": config.agent.model_copy(
                update={
                    "interactive_max_steps": 0,
                    "stall_limit": 4,
                    "max_completion_nudges": 0,
                }
            ),
            "context": ContextConfig(
                keep_recent_tool_results=4,
                auto_compact_percent=65,
                max_context_tokens=None,
            ),
        }
    )
    target = sample_repo / "work.txt"
    target.write_text("\n".join(f"line {index}" for index in range(200)), encoding="utf-8")
    calls = [
        outcome(
            tool_calls=[
                tool_call(
                    "read_file",
                    {"path": "work.txt", "offset": 1 + i, "limit": 20},
                    f"read_{i}",
                )
            ]
        )
        for i in range(24)
    ]
    calls.append(outcome(text="Finished the rewrite."))
    adapter = ScriptedAdapter(calls, cfg.providers["mock"])
    loop = make_loop(cfg, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")

    events: list[tuple[str, dict]] = []

    async def emit(event_type: str, data: dict) -> None:
        events.append((event_type, data))

    result = await loop.run(session, "Rewrite the app", emit=emit, extend_budget=True)

    assert result.error is None
    assert result.text == "Finished the rewrite."
    assert result.steps == 25
    assert len(adapter.requests) == 25
    notices = trajectory_notices(session.id)
    assert any("steps without creating or editing any file" in notice for notice in notices)
    assert any("Still no file changes" in notice for notice in notices)
    request_notices = [
        message.content or ""
        for message in adapter.requests[-1].messages
        if message.role == "system"
    ]
    assert any("steps without creating or editing any file" in notice for notice in request_notices)
    assert any("Still no file changes" in notice for notice in request_notices)
    stored_notices = [
        message.content or ""
        for message in store.get_messages(session.id)
        if message.role == "system"
    ]
    assert not any(
        "steps without creating or editing any file" in notice for notice in stored_notices
    )
    assert not any("Still no file changes" in notice for notice in stored_notices)
    assert any(
        event_type == "completion.check" and data.get("status") == "exploration"
        for event_type, data in events
    )
    assert not any(
        event_type == "error" and data.get("code") == "stalled" for event_type, data in events
    )


@pytest.mark.asyncio
async def test_edit_resets_exploration_reminders(config, store: Store, sample_repo: Path):
    cfg = config.model_copy(
        update={
            "agent": config.agent.model_copy(
                update={
                    "interactive_max_steps": 0,
                    "stall_limit": 4,
                    "max_completion_nudges": 0,
                }
            )
        }
    )
    target = sample_repo / "demo.txt"
    target.write_text(
        "\n".join(["old value", *[f"line {index}" for index in range(2, 25)]]) + "\n",
        encoding="utf-8",
    )
    calls = [
        *[
            outcome(
                tool_calls=[
                    tool_call(
                        "read_file",
                        {"path": "demo.txt", "offset": 1, "limit": 1 + i},
                        f"read_{i}",
                    )
                ]
            )
            for i in range(14)
        ],
        outcome(
            tool_calls=[
                tool_call(
                    "edit_file",
                    {"path": "demo.txt", "old_string": "old", "new_string": "new"},
                    "edit_1",
                )
            ]
        ),
        *[
            outcome(
                tool_calls=[
                    tool_call(
                        "read_file",
                        {"path": "demo.txt", "offset": 1, "limit": 15 + i},
                        f"read2_{i}",
                    )
                ]
            )
            for i in range(10)
        ],
        outcome(text="Done."),
    ]
    adapter = ScriptedAdapter(calls, cfg.providers["mock"])
    loop = make_loop(cfg, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")

    async def emit(_event_type: str, _data: dict) -> None:
        return None

    result = await loop.run(session, "Edit demo", emit=emit, extend_budget=True)
    assert result.error is None
    assert result.text == "Done."
    assert target.read_text(encoding="utf-8") == (
        "\n".join(["new value", *[f"line {index}" for index in range(2, 25)]]) + "\n"
    )
    notices = trajectory_notices(session.id)
    assert any("steps without creating or editing any file" in notice for notice in notices)
    # After the edit the second streak is short enough that the second reminder never fires.
    assert not any("Still no file changes" in notice for notice in notices)
    request_notices = [
        message.content or ""
        for message in adapter.requests[-1].messages
        if message.role == "system"
    ]
    assert any("steps without creating or editing any file" in notice for notice in request_notices)
    assert not any("Still no file changes" in notice for notice in request_notices)
    stored_notices = [
        message.content or ""
        for message in store.get_messages(session.id)
        if message.role == "system"
    ]
    assert not any(
        "steps without creating or editing any file" in notice for notice in stored_notices
    )
    assert not any("Still no file changes" in notice for notice in stored_notices)


@pytest.mark.asyncio
async def test_duplicate_inspection_results_are_omitted_with_original_handle(
    config, store: Store, sample_repo: Path
):
    target = sample_repo / "notes.txt"
    target.write_text(
        "\n".join(f"line {index} needle" for index in range(1, 13)) + "\n", encoding="utf-8"
    )
    cfg = config.model_copy(
        update={
            "agent": config.agent.model_copy(
                update={"max_steps": 20, "interactive_max_steps": 0, "stall_limit": 8}
            )
        }
    )
    adapter = ScriptedAdapter(
        [
            outcome(
                tool_calls=[
                    tool_call(
                        "read_file",
                        {"path": "notes.txt", "offset": 1, "limit": 10},
                        "read_1",
                    )
                ]
            ),
            outcome(
                tool_calls=[
                    tool_call(
                        "read_file",
                        {"path": "notes.txt", "offset": 2, "limit": 5},
                        "read_2",
                    )
                ]
            ),
            outcome(
                tool_calls=[
                    tool_call(
                        "grep",
                        {"pattern": "needle", "path": "notes.txt", "max_results": 5},
                        "grep_1",
                    )
                ]
            ),
            outcome(
                tool_calls=[
                    tool_call(
                        "grep",
                        {
                            "pattern": "needle",
                            "path": "notes.txt",
                            "max_results": 5,
                            "glob": "*.txt",
                        },
                        "grep_2",
                    )
                ]
            ),
            outcome(text="Done."),
        ],
        cfg.providers["mock"],
    )
    loop = make_loop(cfg, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")

    async def emit(_event_type: str, _data: dict) -> None:
        return None

    result = await loop.run(session, "Inspect notes", emit=emit, extend_budget=True)
    assert result.error is None
    calls = store.get_tool_calls(session.id)
    assert [call["name"] for call in calls] == ["read_file", "read_file", "grep", "grep"]
    first_read, duplicate_read, first_grep, duplicate_grep = calls
    assert "line 1 needle" in first_read["result"]["output"]
    assert "line 10 needle" in first_read["result"]["output"]
    assert duplicate_read["result"]["data"]["duplicate"] is True
    assert duplicate_read["result"]["data"]["duplicate_of"] == first_read["id"]
    assert "duplicate read omitted" in duplicate_read["result"]["output"]
    assert first_read["id"] in duplicate_read["result"]["output"]
    assert first_grep["result"]["output"].count("needle") >= 5
    assert duplicate_grep["result"]["data"]["duplicate"] is True
    assert duplicate_grep["result"]["data"]["duplicate_of"] == first_grep["id"]
    assert "duplicate grep omitted" in duplicate_grep["result"]["output"]


def _stall_config(config, *, stall_limit: int = 4):
    return config.model_copy(
        update={
            "agent": config.agent.model_copy(
                update={
                    "max_steps": 50,
                    "interactive_max_steps": 0,
                    "stall_limit": stall_limit,
                    "max_completion_nudges": 0,
                }
            )
        }
    )


def test_repeated_call_tracker_detects_numeric_jitter():
    tracker = RepeatedCallTracker()
    registry = ToolRegistry(default_tools())
    step_signature = 'bash:{"command": "echo probe"}'
    first = tracker.signature(
        [tool_call("bash", {"command": "echo probe"}, "probe_1")],
        step_signature,
        [ToolResult.success("elapsed 36ms")],
        extend_budget=True,
        tools=registry,
    )
    second = tracker.signature(
        [tool_call("bash", {"command": "echo probe"}, "probe_2")],
        step_signature,
        [ToolResult.success("elapsed 33ms")],
        extend_budget=True,
        tools=registry,
    )

    assert tracker.repeated(first, step_succeeded=True) is False
    assert tracker.repeated(second, step_succeeded=True) is True


def test_tool_evidence_treats_numeric_jitter_as_unchanged():
    tracker = EvidenceTracker()
    first_call = tool_call("bash", {"command": "echo probe"}, "probe_1")
    assert tracker.new_evidence([first_call], [ToolResult.success("elapsed 36ms")])
    tracker.set_live_tool_ids(
        [SimpleNamespace(role="tool", tool_call_id="probe_1", content="elapsed 36ms")]
    )
    second_call = tool_call("bash", {"command": "echo probe"}, "probe_2")

    assert not tracker.new_evidence([second_call], [ToolResult.success("elapsed 33ms")])


class _JitterTool(Tool):
    name = "timing_probe"
    description = "Return a timing measurement that changes on every call."
    kind = "read"
    parameters = {"type": "object", "properties": {}}

    def __init__(self) -> None:
        self.calls = 0

    async def run(self, context: ToolContext, **arguments: Any) -> ToolResult:
        self.calls += 1
        return ToolResult.success(f"elapsed {self.calls * 7}ms")


@pytest.mark.asyncio
async def test_numeric_jitter_output_still_finalizes_repeated_tool(
    config, store: Store, sample_repo: Path
):
    cfg = _stall_config(config, stall_limit=2)
    adapter = ScriptedAdapter(
        [
            *[
                outcome(tool_calls=[tool_call("timing_probe", {}, f"probe_{index}")])
                for index in range(3)
            ],
            outcome(text="Final probe report"),
        ],
        cfg.providers["mock"],
    )
    loop = make_loop(cfg, store, adapter)
    loop.tools.register(_JitterTool())
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    events: list[tuple[str, dict]] = []

    async def emit(event_type: str, data: dict) -> None:
        events.append((event_type, data))

    result = await loop.run(session, "Probe timing", emit=emit, extend_budget=True)

    assert result.error is None
    assert result.text == "Final probe report"
    assert result.steps == 4
    assert len(store.get_tool_calls(session.id)) == 3
    assert adapter.requests[-1].tools == []
    assert any(
        event_type == "completion.check" and data.get("status") == "stall_finalize"
        for event_type, data in events
    )


@pytest.mark.asyncio
async def test_stall_with_evidence_finalizes_without_tools(config, store: Store, sample_repo: Path):
    cfg = _stall_config(config, stall_limit=2)
    target = sample_repo / "work.txt"
    target.write_text("\n".join(f"line {index}" for index in range(1, 21)) + "\n", encoding="utf-8")
    repeated = outcome(
        tool_calls=[
            tool_call(
                "read_file",
                {"path": "work.txt", "offset": 1, "limit": 10},
                "read_repeat",
            )
        ]
    )
    adapter = ScriptedAdapter(
        [repeated, repeated, repeated, repeated, outcome(text="FINAL REPORT")],
        cfg.providers["mock"],
    )
    loop = make_loop(cfg, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    events: list[tuple[str, dict]] = []

    async def emit(event_type: str, data: dict) -> None:
        events.append((event_type, data))

    result = await loop.run(session, "Review work.txt", emit=emit, extend_budget=True)

    assert result.error is None
    assert result.text == "FINAL REPORT"
    assert result.steps == 5
    assert adapter.requests[-1].tools == []
    final_notice = adapter.requests[-1].messages[-1]
    assert final_notice.role == "system"
    assert "tools are disabled" in (final_notice.content or "").lower()
    assert any(
        event_type == "completion.check" and data.get("status") == "stall_finalize"
        for event_type, data in events
    )
    stored_session = store.get_session(session.id)
    assert stored_session is not None
    assert stored_session.status == "idle"


@pytest.mark.asyncio
async def test_empty_feature_searches_trigger_stall_guard(config, store: Store, sample_repo: Path):
    """Repeating an absent-symbol search with new globs/limits adds no evidence."""
    cfg = _stall_config(config)
    calls = [
        outcome(
            tool_calls=[
                tool_call(
                    "grep",
                    {
                        "pattern": "onPaste",
                        "path": ".",
                        "glob": "*.py" if index % 2 else "**/*.py",
                        "max_results": 10 + index,
                    },
                    f"grep_{index}",
                )
            ]
        )
        for index in range(20)
    ]
    calls.append(outcome(text="Done."))
    adapter = ScriptedAdapter(calls, cfg.providers["mock"])
    loop = make_loop(cfg, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    events: list[tuple[str, dict]] = []

    async def emit(event_type: str, data: dict) -> None:
        events.append((event_type, data))

    result = await loop.run(session, "Find onPaste", emit=emit, extend_budget=True)

    assert result.error == "stalled"
    assert result.steps == 4
    assert any(
        event_type == "completion.check" and data.get("status") == "stall"
        for event_type, data in events
    )
    assert any(
        event_type == "error" and data.get("code") == "stalled" for event_type, data in events
    )


@pytest.mark.asyncio
async def test_repeated_matching_searches_with_new_limits_finalize_when_stalled(
    config, store: Store, sample_repo: Path
):
    """Changing only max_results returns the same evidence and triggers finalization."""
    cfg = _stall_config(config)
    target = sample_repo / "notes.txt"
    target.write_text("needle one\nneedle two\n", encoding="utf-8")
    calls = [
        outcome(
            tool_calls=[
                tool_call(
                    "grep",
                    {
                        "pattern": "needle",
                        "path": "notes.txt",
                        "max_results": 10 + index,
                    },
                    f"grep_{index}",
                )
            ]
        )
        for index in range(5)
    ]
    calls.append(outcome(text="Final search report"))
    adapter = ScriptedAdapter(calls, cfg.providers["mock"])
    loop = make_loop(cfg, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")

    async def emit(_event_type: str, _data: dict) -> None:
        return None

    result = await loop.run(session, "Read the notes", emit=emit, extend_budget=True)

    assert result.error is None
    assert result.text == "Final search report"
    assert result.steps == 6
    assert adapter.requests[-1].tools == []


@pytest.mark.asyncio
async def test_repeated_identical_bash_calls_finalize_when_stalled(
    config, store: Store, sample_repo: Path
):
    """A read-only agent looping the same shell probe must not run unbounded."""
    cfg = _stall_config(config, stall_limit=3)

    async def approve(_request: PermissionRequest, _request_id: str) -> Approval:
        return Approval(decision="once")

    repeated = [
        outcome(tool_calls=[tool_call("bash", {"command": "echo loop-output"}, f"shell_{index}")])
        for index in range(4)
    ]
    adapter = ScriptedAdapter(
        [*repeated, outcome(text="Final audit report")],
        cfg.providers["mock"],
    )
    loop = make_loop(cfg, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    events: list[tuple[str, dict]] = []

    async def emit(event_type: str, data: dict) -> None:
        events.append((event_type, data))

    result = await loop.run(
        session,
        "Audit the project read-only",
        emit=emit,
        permission_resolver=approve,
        extend_budget=True,
    )

    assert result.error is None
    assert result.text == "Final audit report"
    assert result.steps == 5
    assert len(store.get_tool_calls(session.id)) == 4
    assert adapter.requests[-1].tools == []
    assert any(
        event_type == "completion.check" and data.get("status") == "stall_finalize"
        for event_type, data in events
    )


@pytest.mark.asyncio
async def test_file_change_resets_repeat_history(config, store: Store, sample_repo: Path):
    """Re-running the same probe after an edit is fresh progress, not a loop."""
    cfg = _stall_config(config, stall_limit=2)
    target = sample_repo / "demo.txt"
    target.write_text("old value\n", encoding="utf-8")

    async def approve(_request: PermissionRequest, _request_id: str) -> Approval:
        return Approval(decision="once")

    bash = {"command": "echo loop-output"}
    script = [
        outcome(tool_calls=[tool_call("bash", bash, "shell_before")]),
        outcome(tool_calls=[tool_call("read_file", {"path": "demo.txt"}, "read_demo")]),
        outcome(
            tool_calls=[
                tool_call(
                    "edit_file",
                    {"path": "demo.txt", "old_string": "old value", "new_string": "new value"},
                    "edit_1",
                )
            ]
        ),
        outcome(tool_calls=[tool_call("bash", bash, "shell_after_1")]),
        outcome(tool_calls=[tool_call("bash", bash, "shell_after_2")]),
        outcome(tool_calls=[tool_call("bash", bash, "shell_after_3")]),
        outcome(text="Final audit report"),
    ]
    adapter = ScriptedAdapter(script, cfg.providers["mock"])
    loop = make_loop(cfg, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")

    async def emit(_event_type: str, _data: dict) -> None:
        return None

    result = await loop.run(
        session,
        "Audit and fix demo",
        emit=emit,
        permission_resolver=approve,
        extend_budget=True,
    )

    assert result.error is None
    assert result.text == "Final audit report"
    assert target.read_text(encoding="utf-8") == "new value\n"
    assert result.steps == 7
    assert len(store.get_tool_calls(session.id)) == 6
    assert adapter.requests[-1].tools == []


@pytest.mark.asyncio
async def test_overlapping_rereads_of_seen_lines_finalize_when_stalled(
    config, store: Store, sample_repo: Path
):
    """Re-reading subsets of lines already inspected is not new evidence."""
    cfg = _stall_config(config)
    target = sample_repo / "work.txt"
    target.write_text("\n".join(f"line {index}" for index in range(1, 21)) + "\n", encoding="utf-8")
    calls = [
        outcome(
            tool_calls=[
                tool_call(
                    "read_file",
                    {"path": "work.txt", "offset": 1, "limit": limit},
                    f"read_{limit}",
                )
            ]
        )
        for limit in range(20, 15, -1)
    ]
    calls.append(outcome(text="Final review report"))
    adapter = ScriptedAdapter(calls, cfg.providers["mock"])
    loop = make_loop(cfg, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")

    async def emit(_event_type: str, _data: dict) -> None:
        return None

    result = await loop.run(session, "Review work.txt", emit=emit, extend_budget=True)

    assert result.error is None
    assert result.text == "Final review report"
    assert result.steps == 6
    assert adapter.requests[-1].tools == []

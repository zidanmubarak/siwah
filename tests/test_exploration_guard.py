from __future__ import annotations

import json
from pathlib import Path

import pytest

from siwah.config import ContextConfig
from siwah.core.storage import Store
from siwah.paths import trajectories_dir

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
    target.write_text("old value\n", encoding="utf-8")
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
    assert target.read_text(encoding="utf-8") == "new value\n"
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

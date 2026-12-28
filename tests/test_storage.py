from __future__ import annotations

from pathlib import Path

import pytest

from siwah.core.storage import Store
from siwah.core.types import Message, MessageAttachment, ToolCall, Usage
from siwah.paths import ensure_home, trajectories_dir


def test_image_attachments_roundtrip_and_openai_parts(store: Store):
    session = store.create_session(cwd=".", model="mock/model-a")
    attachment = MessageAttachment(mime="image/png", data="YWJj", name="pasted.png")
    store.append_message(
        session.id, Message(role="user", content="describe this", attachments=[attachment])
    )
    stored = store.get_messages(session.id)[0]
    assert stored.attachments == [attachment]
    view = store.get_message_views(session.id)[0]
    assert view["attachments"][0]["mime"] == "image/png"
    payload = stored.to_openai()
    assert payload["content"] == [
        {"type": "text", "text": "describe this"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,YWJj"}},
    ]


def test_trace_retention_keeps_the_newest_rows(store: Store):
    session = store.create_session(cwd=".", model="mock/model-a")
    for index in range(5):
        store.record_trace(
            session_id=session.id,
            step_id=f"step_{index}",
            provider="mock",
            model="model-a",
            latency_ms=1.0,
            usage=Usage(input_tokens=1, output_tokens=1),
            tool_names=[],
            max_events=3,
        )
    assert [row["step_id"] for row in store.list_traces(session.id)] == [
        "step_2",
        "step_3",
        "step_4",
    ]


def test_sessions_messages_fts_and_usage(store: Store):
    session = store.create_session(cwd=".", model="mock/model-a", title="Demo")
    assert store.get_session(session.id) is not None
    store.append_message(session.id, Message(role="user", content="fix the parser bug"))
    store.append_message(
        session.id,
        Message(
            role="assistant",
            content="working",
            tool_calls=[ToolCall(id="call_1", name="read_file", arguments={"path": "a.py"})],
        ),
    )
    store.append_message(
        session.id, Message(role="tool", content="file contents", tool_call_id="call_1")
    )
    messages = store.get_messages(session.id)
    assert [message.role for message in messages] == ["user", "assistant", "tool"]
    assert messages[1].tool_calls[0].name == "read_file"
    hits = store.search_messages("parser")
    assert hits and hits[0]["session_id"] == session.id

    store.record_tool_call(
        session_id=session.id,
        tool_call_id="call_1",
        message_id="msg_x",
        name="read_file",
        arguments={"path": "a.py"},
        result={"ok": True, "output": "x"},
        status="ok",
    )
    assert len(store.get_tool_calls(session.id)) == 1

    store.record_usage(
        session_id=session.id,
        step_id="step_1",
        provider="mock",
        model="model-a",
        usage=Usage(input_tokens=10, output_tokens=2, allowance=0.001, cache_read_tokens=5),
    )
    store.record_usage(
        session_id=session.id,
        step_id="step_2",
        provider="mock",
        model="model-a",
        usage=Usage(input_tokens=4, output_tokens=1, allowance=0.002),
    )
    totals = store.usage_totals(session.id)
    assert totals.input_tokens == 14
    assert totals.allowance == 0.003
    assert totals.cache_read_tokens == 5
    assert totals.steps == 2

    store.append_trajectory(session.id, {"type": "note", "value": "x"})
    trajectory = store.trajectory_path(session.id)
    assert trajectory.exists()
    assert trajectory.parent.parent == trajectories_dir()


def test_message_views_restore_edit_diffs_and_legacy_timing(store: Store):
    session = store.create_session(cwd=".", model="mock/model-a", title="Demo")
    message_id = store.append_message(
        session.id,
        Message(
            role="assistant",
            content="edited",
            tool_calls=[ToolCall(id="call_edit", name="edit_file", arguments={"path": "hello.py"})],
        ),
    )
    store.record_tool_call(
        session_id=session.id,
        tool_call_id="call_edit",
        message_id=message_id,
        name="edit_file",
        arguments={"path": "hello.py"},
        result={
            "ok": True,
            "data": {
                "diff": "--- a/hello.py\n+++ b/hello.py\n",
                "full_output": "full file content",
            },
        },
        status="ok",
    )

    view = next(item for item in store.get_message_views(session.id) if item["id"] == message_id)
    assert view["diffs"] == [{"path": "hello.py", "patch": "--- a/hello.py\n+++ b/hello.py\n"}]
    assert view["tool_outputs"] == {"call_edit": "full file content"}
    assert view["tool_outcomes"]["call_edit"]["duration_ms"] is None
    store.append_trajectory(
        session.id, {"type": "tool", "tool_call_id": "call_edit", "duration_ms": 42.5}
    )
    view = next(item for item in store.get_message_views(session.id) if item["id"] == message_id)
    assert view["tool_outcomes"] == {
        "call_edit": {"status": "ok", "error": None, "duration_ms": 42.5}
    }


def test_write_file_view_strips_legacy_verifier_suffix(store: Store):
    session = store.create_session(cwd=".", model="mock/model-a", title="Demo")
    message_id = store.append_message(
        session.id,
        Message(
            role="assistant",
            tool_calls=[
                ToolCall(id="call_write", name="write_file", arguments={"path": "hello.py"})
            ],
        ),
    )
    store.record_tool_call(
        session_id=session.id,
        tool_call_id="call_write",
        message_id=message_id,
        name="write_file",
        arguments={"path": "hello.py"},
        result={
            "ok": True,
            "data": {"full_output": "file body\n\nVerifier: unavailable"},
        },
        status="ok",
    )

    view = next(item for item in store.get_message_views(session.id) if item["id"] == message_id)
    assert view["tool_outputs"] == {"call_write": "file body"}


def test_trajectory_paths_group_by_project_and_migrate_legacy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path / "home"))
    ensure_home()
    database = tmp_path / "state.db"
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    nested = repo / "packages" / "app"
    nested.mkdir(parents=True)
    worktree = tmp_path / "worktree"
    (repo / ".git" / "worktrees" / "feature").mkdir(parents=True)
    worktree.mkdir()
    (worktree / ".git").write_text(
        f"gitdir: {repo / '.git' / 'worktrees' / 'feature'}\n", encoding="utf-8"
    )
    other = tmp_path / "other-project"
    other.mkdir()

    store = Store(database)
    try:
        root_session = store.create_session(cwd=str(repo), model="mock/model-a")
        nested_session = store.create_session(cwd=str(nested), model="mock/model-a")
        worktree_session = store.create_session(cwd=str(worktree), model="mock/model-a")
        other_session = store.create_session(cwd=str(other), model="mock/model-a")
        root_path = store.trajectory_path(root_session.id)
        nested_path = store.trajectory_path(nested_session.id)
        worktree_path = store.trajectory_path(worktree_session.id)
        other_path = store.trajectory_path(other_session.id)
        assert root_path.parent == nested_path.parent == worktree_path.parent
        assert root_path.parent != other_path.parent
        assert root_path.parent.parent == trajectories_dir()
        assert "other-project" in other_path.parent.name
        store.append_trajectory(root_session.id, {"type": "note"})
        assert root_path.exists()

        legacy_session = store.create_session(cwd=str(repo), model="mock/model-a")
        nested_legacy = store.trajectory_path(legacy_session.id)
        store.append_trajectory(legacy_session.id, {"type": "note"})
        legacy_path = trajectories_dir() / f"{legacy_session.id}.jsonl"
        nested_legacy.replace(legacy_path)
    finally:
        store.close()

    reopened = Store(database)
    try:
        migrated = reopened.trajectory_path(legacy_session.id)
        assert not legacy_path.exists()
        assert migrated.parent == root_path.parent
        lines = migrated.read_text(encoding="utf-8").splitlines()
        assert len(lines) == 1 and '"seq": 1' in lines[0]
        reopened.append_trajectory(legacy_session.id, {"type": "note"})
        assert len(migrated.read_text(encoding="utf-8").splitlines()) == 2
    finally:
        reopened.close()

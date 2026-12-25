from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path
from typing import Any

from siwah.config import AgentConfig, ContextConfig, PermissionsConfig
from siwah.core.context import ContextManager, is_stub, tool_stub
from siwah.core.types import Message
from siwah.permissions.policy import Approval, PermissionPolicy, PermissionRequest
from siwah.tools.base import ToolContext
from siwah.tools.filestate import (
    UNCHANGED_READ_STUB,
    FileStateCache,
    sync_file_read_visibility,
)
from siwah.tools.fs import EditFileTool, ReadFileTool, WriteFileTool

from .conftest import ScriptedAdapter, make_loop, outcome, tool_call


def make_context(workspace: Path, **kwargs: Any) -> ToolContext:
    async def approver(request: PermissionRequest) -> Approval:
        return Approval(decision="once")

    return ToolContext(
        workspace=workspace,
        policy=PermissionPolicy(workspace, PermissionsConfig(mode="auto-edit")),
        session_id="ses_file_state",
        agent_config=AgentConfig(),
        approver=approver,
        **kwargs,
    )


def _write(workspace: Path, name: str, text: str) -> Path:
    path = workspace / name
    path.write_text(text, encoding="utf-8")
    return path


def test_read_then_edit_and_stale_detection(tmp_path: Path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    path = _write(workspace, "note.txt", "one\ntwo\n")
    context = make_context(workspace)
    context.tool_call_id = "call_read"

    read = asyncio.run(ReadFileTool().run(context, path="note.txt"))
    assert read.ok
    assert "one" in read.output
    assert "two" in read.output
    path_key = str(path.resolve())
    state = context.file_states.get(path_key)
    assert state is not None
    assert state.path == path_key
    assert state.sha256 == hashlib.sha256(path.read_bytes()).hexdigest()
    assert state.full_read is True
    assert state.offset == 1
    assert state.limit == 2000
    assert state.total_lines == 2
    assert state.source == "read"
    assert state.remote is False
    assert state.read_tool_call_id == "call_read"
    assert state.content_visible is True
    assert context.read_hashes[path_key] == state.sha256

    context.tool_call_id = "call_edit"
    edited = asyncio.run(
        EditFileTool().run(context, path="note.txt", old_string="two", new_string="TWO")
    )
    assert edited.ok
    assert path.read_text(encoding="utf-8") == "one\nTWO\n"
    updated = context.file_states.get(path_key)
    assert updated is not None
    assert updated.sha256 == hashlib.sha256(path.read_bytes()).hexdigest()
    assert updated.source == "edit"
    assert context.read_hashes[path_key] == updated.sha256

    path.write_text("external change\n", encoding="utf-8")
    stale = asyncio.run(
        EditFileTool().run(context, path="note.txt", old_string="external", new_string="x")
    )
    assert not stale.ok
    assert "stale" in (stale.error or "").lower()
    assert path.read_text(encoding="utf-8") == "external change\n"


def test_unread_existing_file_cannot_be_overwritten_or_edited(tmp_path: Path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    path = _write(workspace, "note.txt", "old\n")
    context = make_context(workspace)

    overwrite = asyncio.run(WriteFileTool().run(context, path="note.txt", content="new\n"))
    assert not overwrite.ok
    assert "Read the file before" in (overwrite.error or "")
    assert path.read_text(encoding="utf-8") == "old\n"

    edit = asyncio.run(
        EditFileTool().run(context, path="note.txt", old_string="old", new_string="new")
    )
    assert not edit.ok
    assert "Read the file before" in (edit.error or "")
    assert path.read_text(encoding="utf-8") == "old\n"

    created = asyncio.run(WriteFileTool().run(context, path="fresh.txt", content="fresh\n"))
    assert created.ok
    fresh = workspace / "fresh.txt"
    assert fresh.read_text(encoding="utf-8") == "fresh\n"
    state = context.file_states.get(str(fresh.resolve()))
    assert state is not None
    assert state.full_read is True
    assert state.source == "write"


def test_partial_read_allows_targeted_edit_but_not_whole_file_replace(tmp_path: Path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    path = _write(workspace, "note.txt", "one\ntwo\nthree\n")
    context = make_context(workspace)

    read = asyncio.run(ReadFileTool().run(context, path="note.txt", offset=2, limit=1))
    assert read.ok
    assert "two" in read.output
    assert "one" not in read.output
    assert "three" not in read.output
    path_key = str(path.resolve())
    state = context.file_states.get(path_key)
    assert state is not None
    assert state.full_read is False
    assert state.offset == 2
    assert state.limit == 1
    assert state.total_lines == 3
    assert context.read_hashes[path_key] == state.sha256

    replaced = asyncio.run(
        EditFileTool().run(context, path="note.txt", old_string="two", new_string="TWO")
    )
    assert replaced.ok
    assert path.read_text(encoding="utf-8") == "one\nTWO\nthree\n"

    overwrite = asyncio.run(WriteFileTool().run(context, path="note.txt", content="replaced\n"))
    assert not overwrite.ok
    assert "Read the full file first" in (overwrite.error or "")
    assert path.read_text(encoding="utf-8") == "one\nTWO\nthree\n"

    whole = asyncio.run(
        EditFileTool().run(context, path="note.txt", format="whole_file", content="replaced\n")
    )
    assert not whole.ok
    assert "Read the full file first" in (whole.error or "")
    assert path.read_text(encoding="utf-8") == "one\nTWO\nthree\n"


def test_unchanged_read_returns_short_stub(tmp_path: Path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    path = _write(workspace, "note.txt", "alpha\nbeta\n")
    context = make_context(workspace)
    context.tool_call_id = "read_1"

    first = asyncio.run(ReadFileTool().run(context, path="note.txt"))
    assert first.ok
    assert "alpha" in first.output
    path_key = str(path.resolve())
    state = context.file_states.get(path_key)
    assert state is not None

    context.tool_call_id = "read_2"
    second = asyncio.run(ReadFileTool().run(context, path="note.txt"))
    assert second.ok
    assert second.output == UNCHANGED_READ_STUB
    assert "alpha" not in second.output
    assert second.data is not None and second.data.get("unchanged") is True
    assert state.read_tool_call_id == "read_1"

    different = asyncio.run(ReadFileTool().run(context, path="note.txt", offset=1, limit=1))
    assert different.ok
    assert different.output != UNCHANGED_READ_STUB
    assert "alpha" in different.output
    assert "beta" not in different.output

    full = asyncio.run(ReadFileTool().run(context, path="note.txt"))
    assert full.ok
    assert full.output != UNCHANGED_READ_STUB
    assert "beta" in full.output

    assert context.file_states.mark_not_visible("read_2") is True
    context.tool_call_id = "read_3"
    visible_again = asyncio.run(ReadFileTool().run(context, path="note.txt"))
    assert visible_again.ok
    assert visible_again.output != UNCHANGED_READ_STUB
    assert "alpha" in visible_again.output
    assert context.file_states.mark_not_visible("missing") is False

    path.write_text("alpha\nbeta\ngamma\n", encoding="utf-8")
    changed = asyncio.run(ReadFileTool().run(context, path="note.txt"))
    assert changed.ok
    assert changed.output != UNCHANGED_READ_STUB
    assert "gamma" in changed.output


class FakeRemoteBackend:
    supports_fs_read = True
    supports_fs_write = True

    def __init__(self) -> None:
        self.content = "line one\nline two\n"
        self.reads = 0
        self.writes: list[tuple[str, str]] = []

    async def read_text_file(
        self, session_id: str, path: str, *, line: int = 1, limit: int = 2000
    ) -> str:
        self.reads += 1
        lines = self.content.splitlines()
        selected = lines[line - 1 : line - 1 + limit]
        return "\n".join(selected) + ("\n" if selected else "")

    async def write_text_file(self, session_id: str, path: str, content: str) -> None:
        self.writes.append((path, content))
        self.content = content


def test_remote_read_records_state(tmp_path: Path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    backend = FakeRemoteBackend()
    context = make_context(workspace, backend=backend)
    context.tool_call_id = "remote_read_1"

    first = asyncio.run(ReadFileTool().run(context, path="remote.py"))
    assert first.ok
    assert "line one" in first.output
    path_key = str((workspace / "remote.py").resolve())
    state = context.file_states.get(path_key)
    assert state is not None
    assert state.remote is True
    assert state.sha256 == hashlib.sha256(backend.content.encode("utf-8")).hexdigest()
    assert state.full_read is True
    assert state.read_tool_call_id == "remote_read_1"
    assert context.read_hashes[path_key] == state.sha256

    context.tool_call_id = "remote_read_2"
    second = asyncio.run(ReadFileTool().run(context, path="remote.py"))
    assert second.ok
    assert second.output == UNCHANGED_READ_STUB
    assert "line one" not in second.output
    assert backend.reads == 2

    backend.content = "line one\nline three\n"
    changed = asyncio.run(ReadFileTool().run(context, path="remote.py"))
    assert changed.ok
    assert changed.output != UNCHANGED_READ_STUB
    assert "line three" in changed.output


def test_file_state_cache_metadata_bounds_and_visibility():
    cache = FileStateCache()
    first = cache.record_read(
        "/ws/a.txt", b"a\n", offset=1, limit=None, total_lines=1, tool_call_id="call_a"
    )
    assert first.full_read is True
    assert first.size == 2
    partial = cache.record_read(
        "/ws/b.txt",
        b"b\nc\n",
        offset=2,
        limit=1,
        total_lines=2,
        tool_call_id="call_b",
    )
    assert partial.full_read is False
    assert partial.total_lines == 2

    loaded = FileStateCache.load(cache.to_metadata())
    assert set(loaded.entries) == {"/ws/a.txt", "/ws/b.txt"}
    a_loaded = loaded.get("/ws/a.txt")
    assert a_loaded is not None
    assert a_loaded.to_metadata() == first.to_metadata()

    assert loaded.mark_not_visible("call_b") is True
    b_loaded = loaded.get("/ws/b.txt")
    assert b_loaded is not None
    assert b_loaded.content_visible is False
    original_b = cache.get("/ws/b.txt")
    assert original_b is not None
    assert original_b.content_visible is True
    assert loaded.mark_not_visible("missing") is False

    written = loaded.record_write("/ws/a.txt", b"new\n", source="write", tool_call_id="call_w")
    assert written.full_read is True
    assert written.sha256 == hashlib.sha256(b"new\n").hexdigest()
    assert written.source == "write"
    rewritten = loaded.record_write("/ws/b.txt", b"updated\n", source="write")
    assert rewritten.full_read is True

    for index in range(FileStateCache.MAX_ENTRIES + 5):
        loaded.record_write(f"/ws/f{index}.txt", b"x", source="write")
    assert len(loaded.entries) == FileStateCache.MAX_ENTRIES
    assert loaded.get("/ws/a.txt") is None

    loaded.prune(2)
    assert len(loaded.entries) == 2
    loaded.prune(0)
    assert loaded.entries == {}

    assert FileStateCache.load(None).entries == {}
    assert FileStateCache.load({"bad": 1, "also": {"missing": "sha"}}).entries == {}


def _approve_all():
    async def resolver(request: PermissionRequest, request_id: str) -> Approval:
        return Approval(decision="once")

    return resolver


def _emit():
    async def emit(event: str, data: dict[str, Any]) -> None:
        return None

    return emit


def test_file_state_survives_across_turns_for_edit(config, store, tmp_path: Path):
    async def scenario() -> None:
        workspace = tmp_path / "persisted"
        workspace.mkdir()
        note = _write(workspace, "note.txt", "one\ntwo\n")
        path_key = str(note.resolve())

        first_adapter = ScriptedAdapter(
            [
                outcome(tool_calls=[tool_call("read_file", {"path": "note.txt"}, "read_1")]),
                outcome(text="Read note.txt."),
            ],
            config.providers["mock"],
        )
        first_loop = make_loop(config, store, first_adapter)
        session = store.create_session(cwd=str(workspace), model="mock/model-a")
        first = await first_loop.run(
            session,
            "read note.txt",
            emit=_emit(),
            permission_resolver=_approve_all(),
        )
        assert first.error is None
        stored = store.get_session(session.id)
        assert stored is not None
        persisted = stored.metadata["file_states"]
        entry = persisted["entries"][path_key]
        assert entry["sha256"] == hashlib.sha256(note.read_bytes()).hexdigest()
        assert entry["full_read"] is True
        assert entry["content_visible"] is True
        serialized = json.dumps(persisted)
        assert "one" not in serialized and "two" not in serialized
        await first_loop.close_jobs()

        second_adapter = ScriptedAdapter(
            [
                outcome(
                    tool_calls=[
                        tool_call(
                            "edit_file",
                            {
                                "path": "note.txt",
                                "old_string": "two",
                                "new_string": "TWO",
                            },
                            "edit_1",
                        )
                    ]
                ),
                outcome(text="Edited note.txt."),
            ],
            config.providers["mock"],
        )
        second_loop = make_loop(config, store, second_adapter)
        second = await second_loop.run(
            session,
            "edit note.txt",
            emit=_emit(),
            permission_resolver=_approve_all(),
        )
        assert second.error is None
        assert note.read_text(encoding="utf-8") == "one\nTWO\n"
        tool_calls = store.get_tool_calls(session.id)
        assert tool_calls[-1]["name"] == "edit_file"
        assert tool_calls[-1]["status"] == "ok"
        await second_loop.close_jobs()

        stale_workspace = tmp_path / "stale"
        stale_workspace.mkdir()
        changed = _write(stale_workspace, "note.txt", "one\ntwo\n")
        read_adapter = ScriptedAdapter(
            [
                outcome(tool_calls=[tool_call("read_file", {"path": "note.txt"}, "read_a")]),
                outcome(text="Read."),
            ],
            config.providers["mock"],
        )
        read_loop = make_loop(config, store, read_adapter)
        stale_session = store.create_session(cwd=str(stale_workspace), model="mock/model-a")
        read_result = await read_loop.run(
            stale_session,
            "read",
            emit=_emit(),
            permission_resolver=_approve_all(),
        )
        assert read_result.error is None
        await read_loop.close_jobs()

        changed.write_text("external\n", encoding="utf-8")
        stale_adapter = ScriptedAdapter(
            [
                outcome(
                    tool_calls=[
                        tool_call(
                            "edit_file",
                            {
                                "path": "note.txt",
                                "old_string": "external",
                                "new_string": "replaced",
                            },
                            "edit_stale",
                        )
                    ]
                ),
                outcome(text="Could not edit."),
            ],
            config.providers["mock"],
        )
        stale_loop = make_loop(config, store, stale_adapter)
        stale_result = await stale_loop.run(
            stale_session,
            "edit",
            emit=_emit(),
            permission_resolver=_approve_all(),
        )
        assert stale_result.error is None
        assert changed.read_text(encoding="utf-8") == "external\n"
        stale_calls = store.get_tool_calls(stale_session.id)
        assert stale_calls[-1]["name"] == "edit_file"
        assert stale_calls[-1]["status"] == "error"
        assert "stale" in stale_calls[-1]["result"]["output"].lower()
        await stale_loop.close_jobs()

    asyncio.run(scenario())


def test_pruned_read_re_read_not_fooled_by_unchanged_stub(tmp_path: Path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    path = _write(workspace, "note.txt", "alpha\nbeta\n")
    context = make_context(workspace)
    context.tool_call_id = "read_1"
    first = asyncio.run(ReadFileTool().run(context, path="note.txt"))
    assert first.ok
    assert "alpha" in first.output
    path_key = str(path.resolve())
    original = context.file_states.get(path_key)
    assert original is not None
    original_sha = original.sha256

    messages = [
        Message(role="user", content="read note.txt"),
        Message(role="tool", content=first.output, tool_call_id="read_1"),
    ]
    manager = ContextManager(ContextConfig(keep_recent_tool_results=0))
    assert manager.prune(messages, context_window=1) == 1
    assert messages[-1].content is not None and is_stub(messages[-1].content)
    sync_file_read_visibility(messages, context.file_states)
    hidden = context.file_states.get(path_key)
    assert hidden is not None
    assert hidden.content_visible is False
    assert hidden.full_read is False
    assert hidden.sha256 == original_sha

    context.tool_call_id = "read_2"
    second = asyncio.run(ReadFileTool().run(context, path="note.txt"))
    assert second.ok
    assert second.output != UNCHANGED_READ_STUB
    assert "alpha" in second.output and "beta" in second.output
    restored = context.file_states.get(path_key)
    assert restored is not None
    assert restored.content_visible is True
    assert restored.full_read is True
    assert restored.read_tool_call_id == "read_2"


def test_hidden_read_allows_targeted_edit_but_requires_fresh_full_read(tmp_path: Path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    path = _write(workspace, "note.txt", "one\ntwo\n")
    context = make_context(workspace)
    context.tool_call_id = "read_1"
    first = asyncio.run(ReadFileTool().run(context, path="note.txt"))
    assert first.ok
    path_key = str(path.resolve())
    original = context.file_states.get(path_key)
    assert original is not None
    original_sha = original.sha256

    messages = [
        Message(role="assistant", content=None),
        Message(role="tool", content=tool_stub("read_1"), tool_call_id="read_1"),
    ]
    sync_file_read_visibility(messages, context.file_states)
    hidden = context.file_states.get(path_key)
    assert hidden is not None
    assert hidden.content_visible is False
    assert hidden.full_read is False
    assert hidden.sha256 == original_sha

    context.tool_call_id = "overwrite_1"
    overwrite = asyncio.run(WriteFileTool().run(context, path="note.txt", content="replaced\n"))
    assert not overwrite.ok
    assert "Read the full file first" in (overwrite.error or "")
    whole = asyncio.run(
        EditFileTool().run(context, path="note.txt", format="whole_file", content="replaced\n")
    )
    assert not whole.ok
    assert "Read the full file first" in (whole.error or "")
    assert path.read_text(encoding="utf-8") == "one\ntwo\n"

    context.tool_call_id = "edit_1"
    targeted = asyncio.run(
        EditFileTool().run(context, path="note.txt", old_string="two", new_string="TWO")
    )
    assert targeted.ok
    assert path.read_text(encoding="utf-8") == "one\nTWO\n"
    edited = context.file_states.get(path_key)
    assert edited is not None
    assert edited.full_read is False
    assert edited.sha256 == hashlib.sha256(path.read_bytes()).hexdigest()

    context.tool_call_id = "read_2"
    reread = asyncio.run(ReadFileTool().run(context, path="note.txt"))
    assert reread.ok
    assert reread.output != UNCHANGED_READ_STUB
    assert "TWO" in reread.output
    restored = context.file_states.get(path_key)
    assert restored is not None
    assert restored.content_visible is True
    assert restored.full_read is True

    context.tool_call_id = "overwrite_2"
    replaced = asyncio.run(WriteFileTool().run(context, path="note.txt", content="done\n"))
    assert replaced.ok
    assert path.read_text(encoding="utf-8") == "done\n"


def test_sync_file_read_visibility_matches_only_non_stub_inline_messages(tmp_path: Path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    cache = FileStateCache()
    visible = cache.record_read(
        str(workspace / "a.txt"),
        b"a\n",
        offset=1,
        limit=None,
        total_lines=1,
        tool_call_id="call_a",
    )
    hidden = cache.record_read(
        str(workspace / "b.txt"),
        b"b\n",
        offset=1,
        limit=None,
        total_lines=1,
        tool_call_id="call_b",
    )
    orphan = cache.record_read(
        str(workspace / "c.txt"),
        b"c\n",
        offset=1,
        limit=None,
        total_lines=1,
        tool_call_id=None,
    )
    sha_b = hidden.sha256
    messages = [
        Message(role="tool", content="1  a", tool_call_id="call_a"),
        Message(role="tool", content=tool_stub("call_b"), tool_call_id="call_b"),
        Message(role="user", content="call_x"),
        Message(role="tool", content="1  c", tool_call_id="call_c"),
    ]
    sync_file_read_visibility(messages, cache)
    assert visible.content_visible is True
    assert visible.full_read is True
    assert hidden.content_visible is False
    assert hidden.full_read is False
    assert hidden.sha256 == sha_b
    assert orphan.content_visible is False
    assert orphan.full_read is False

    messages[1].content = "1  b"
    sync_file_read_visibility(messages, cache)
    assert hidden.content_visible is True
    assert hidden.full_read is False


def test_file_state_cache_merge_preserves_both_entries():
    left = FileStateCache()
    left.record_read("/ws/a.txt", b"a\n", offset=1, limit=None, total_lines=1, tool_call_id="a")
    right = FileStateCache()
    right.record_read("/ws/b.txt", b"b\n", offset=1, limit=None, total_lines=1, tool_call_id="b")
    left.merge(right)
    assert set(left.entries) == {"/ws/a.txt", "/ws/b.txt"}
    merged = left.get("/ws/b.txt")
    assert merged is not None
    assert merged.sha256 == hashlib.sha256(b"b\n").hexdigest()

from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path
from typing import Any

from siwah.config import AgentConfig, PermissionsConfig
from siwah.permissions.policy import Approval, PermissionPolicy, PermissionRequest
from siwah.tools.base import ToolContext
from siwah.tools.filestate import UNCHANGED_READ_STUB, FileStateCache
from siwah.tools.fs import EditFileTool, ReadFileTool, WriteFileTool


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

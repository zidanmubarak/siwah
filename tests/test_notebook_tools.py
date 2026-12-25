from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest

from siwah.config import CheckpointConfig, Config, PermissionRule, PermissionsConfig
from siwah.core.checkpoints import CheckpointManager
from siwah.core.context import tool_stub
from siwah.core.storage import Store
from siwah.core.types import Message
from siwah.permissions.policy import Approval, PermissionPolicy, PermissionRequest
from siwah.tools.base import ToolContext, ToolRegistry
from siwah.tools.filestate import sync_file_read_visibility
from siwah.tools.fs import ReadFileTool, WriteFileTool
from siwah.tools.notebook import EditNotebookTool, ReadNotebookTool

from .conftest import ScriptedAdapter, make_loop, outcome, tool_call

SAMPLE = r"""{
  "metadata": {"colab": { "name": "\u00e9" }, "kernelspec": {"name": "python3"}},
  "nbformat": 4, "nbformat_minor": 5,
  "cells": [
    {"id": "intro", "cell_type": "markdown", "source": "# Before",
      "metadata": {}, "attachments": {"image": {"image/png": "attachment-data"}}},
    {"id": "train", "cell_type": "code", "source": [
      "x = 1\n",
      "print(x)"
    ], "metadata": {"colab": {"tag": "ok"}}, "execution_count": 5,
      "outputs": [{"output_type": "stream", "name": "stdout", "text": ["old-output\n"]}]},
    {"id": "report", "cell_type": "code", "source": "y = 2",
      "metadata": {"editable": false}, "execution_count": 9,
      "outputs": [{"output_type": "stream", "name": "stdout", "text": "keep-output"}]}
  ]
}
"""


@pytest.fixture
def notebook(tmp_path: Path) -> Path:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    path = workspace / "analysis.ipynb"
    path.write_bytes(SAMPLE.encode())
    return path


def context(path: Path, *, permissions: PermissionsConfig | None = None) -> ToolContext:
    from siwah.config import AgentConfig

    return ToolContext(
        workspace=path.parent,
        policy=PermissionPolicy(path.parent, permissions or PermissionsConfig(mode="auto-edit")),
        session_id="notebook",
        agent_config=AgentConfig(),
    )


@pytest.mark.asyncio
async def test_lists_cell_previews_and_reads_exact_source_without_saved_outputs(notebook: Path):
    ctx = context(notebook)
    tool = ReadNotebookTool()
    listing = await tool.run(ctx, path=notebook.name, offset=2, limit=1)
    assert listing.ok
    assert listing.output == "Notebook contains 3 cells.\ncell 2 (code, id=train): x = 1"
    result = await tool.run(ctx, path=notebook.name, cell_id="train")
    assert result.output == "cell 2 (code, id=train)\nx = 1\nprint(x)"
    assert str(notebook.resolve()) in ctx.read_hashes
    assert "old-output" not in result.output


@pytest.mark.asyncio
async def test_edit_changes_only_selected_source_and_stale_output_fields(notebook: Path):
    ctx = context(notebook)
    assert (await ReadNotebookTool().run(ctx, path=notebook.name)).ok
    result = await EditNotebookTool().run(
        ctx, path=notebook.name, cell_id="train", source="%time x = 2\nprint(x)\n"
    )
    assert result.ok and result.data
    patch = result.data["diff"]
    assert "@@ -1,2 +1,2 @@ cell 2 (code, id=train)" in patch
    assert "-x = 1" in patch and "+%time x = 2" in patch
    assert "old-output" not in patch and "keep-output" not in patch
    expected = (
        SAMPLE.replace(r'"x = 1\n",', r'"%time x = 2\n",')
        .replace('"print(x)"', r'"print(x)\n"')
        .replace('"execution_count": 5', '"execution_count": null')
        .replace(r'[{"output_type": "stream", "name": "stdout", "text": ["old-output\n"]}]', "[]")
    )
    assert notebook.read_bytes() == expected.encode()
    assert json.loads(expected)["cells"][1]["source"] == ["%time x = 2\n", "print(x)\n"]

    # A successful edit updates the shared read hash, including across notebook cells.
    markdown = await EditNotebookTool().run(
        ctx, path=notebook.name, cell_index=1, source="# Résumé\n"
    )
    assert markdown.ok
    assert notebook.read_bytes() == expected.replace('"# Before"', '"# Résumé\\n"').encode()


@pytest.mark.asyncio
async def test_keep_selected_code_outputs_and_preserve_literal_line_endings(notebook: Path):
    text = SAMPLE.replace("\n", "\r\n")
    original = b"\xef\xbb\xbf" + text.encode()
    notebook.write_bytes(original)
    ctx = context(notebook)
    assert (await ReadNotebookTool().run(ctx, path=notebook.name)).ok
    result = await EditNotebookTool().run(
        ctx, path=notebook.name, cell_index=2, source="", clear_outputs=False
    )
    assert result.ok
    assert notebook.read_bytes() == original.replace(
        b'[\r\n      "x = 1\\n",\r\n      "print(x)"\r\n    ]', b"[]"
    )


@pytest.mark.asyncio
async def test_legacy_source_string_notebook_supports_newline_only_edit(notebook: Path):
    notebook.write_text(
        '{"cells":[{"cell_type":"markdown","metadata":{},"source":"x"}],'
        '"metadata":{},"nbformat":4,"nbformat_minor":0}',
        encoding="utf-8",
    )
    ctx = context(notebook)
    assert (await ReadNotebookTool().run(ctx, path=notebook.name)).ok
    result = await EditNotebookTool().run(ctx, path=notebook.name, cell_index=1, source="x\n")
    assert result.ok and result.data
    assert "-x\n\\ No newline at end of cell\n+x\n" in result.data["diff"]
    assert json.loads(notebook.read_bytes())["cells"][0]["source"] == "x\n"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "selector, error",
    [
        ({"cell_index": 0}, "between 1 and 3"),
        ({"cell_id": "missing"}, "missing or ambiguous"),
        ({"cell_index": 1, "cell_id": "intro"}, "exactly one"),
        ({"cell_id": "report"}, "marked read-only"),
    ],
)
async def test_invalid_or_locked_cell_selection_never_writes(notebook: Path, selector, error):
    before = notebook.read_bytes()
    ctx = context(notebook)
    assert (await ReadNotebookTool().run(ctx, path=notebook.name)).ok
    result = await EditNotebookTool().run(ctx, path=notebook.name, source="replacement", **selector)
    assert not result.ok and error in result.output
    assert notebook.read_bytes() == before


@pytest.mark.asyncio
async def test_notebook_and_file_permission_rules_are_honored(notebook: Path):
    for name in ("edit_file", "edit_notebook", "read_file", "read_notebook"):
        before = notebook.read_bytes()
        ctx = context(
            notebook,
            permissions=PermissionsConfig(
                mode="auto-edit", rules=[PermissionRule(tool=name, decision="deny")]
            ),
        )
        result = await EditNotebookTool().run(ctx, path=notebook.name, cell_index=1, source="new")
        assert not result.ok and "denied" in result.output
        assert notebook.read_bytes() == before
        if name.startswith("read"):
            assert not (await ReadNotebookTool().run(ctx, path=notebook.name)).ok
    registry = ToolRegistry([EditNotebookTool()])
    outside = await registry.execute(
        "edit_notebook",
        context(notebook),
        {"path": "../outside.ipynb", "cell_index": 1, "source": ""},
    )
    assert not outside.ok and "outside the workspace" in outside.output


@pytest.mark.asyncio
async def test_notebook_edit_rejects_external_changes_even_while_waiting_for_approval(
    notebook: Path,
):
    ctx = context(notebook, permissions=PermissionsConfig(mode="ask"))
    assert (await ReadNotebookTool().run(ctx, path=notebook.name)).ok
    external = SAMPLE.replace("keep-output", "external-output").encode()
    notebook.write_bytes(external)
    result = await EditNotebookTool().run(ctx, path=notebook.name, cell_index=1, source="new")
    assert not result.ok and "stale" in result.output
    assert notebook.read_bytes() == external

    assert (await ReadNotebookTool().run(ctx, path=notebook.name)).ok
    concurrent = external.replace(b"external-output", b"another-output")

    async def approve(request: PermissionRequest) -> Approval:
        assert request.tool == "edit_notebook" and "cell 1" in request.preview
        notebook.write_bytes(concurrent)
        return Approval(decision="once")

    ctx.approver = approve
    rerun = await EditNotebookTool().run(ctx, path=notebook.name, cell_index=1, source="new")
    assert not rerun.ok and "stale" in rerun.output
    assert notebook.read_bytes() == concurrent


@pytest.mark.asyncio
async def test_malformed_notebook_never_writes_and_do_not_normalize_noop(notebook: Path):
    ctx = context(notebook)
    assert (await ReadNotebookTool().run(ctx, path=notebook.name)).ok
    noop = await EditNotebookTool().run(ctx, path=notebook.name, cell_index=1, source="# Before")
    assert noop.ok and noop.data is None
    assert notebook.read_bytes() == SAMPLE.encode()
    for content in (
        "{",
        SAMPLE.replace('"source": "# Before"', '"source":"ignored","source": "# Before"'),
        SAMPLE.replace('"source": "# Before"', '"source": 42'),
    ):
        notebook.write_bytes(content.encode())
        await ReadNotebookTool().run(ctx, path=notebook.name)
        result = await EditNotebookTool().run(ctx, path=notebook.name, cell_index=1, source="new")
        assert not result.ok
        assert notebook.read_bytes() == content.encode()


@pytest.mark.asyncio
async def test_notebook_edit_requires_prior_read_and_records_file_state(notebook: Path):
    ctx = context(notebook)
    before = notebook.read_bytes()
    path_key = str(notebook.resolve())

    unread = await EditNotebookTool().run(ctx, path=notebook.name, cell_index=1, source="# Changed")
    assert not unread.ok
    assert "read_notebook" in unread.output
    assert notebook.read_bytes() == before
    assert ctx.file_states.get(path_key) is None

    ctx.tool_call_id = "call_read_nb"
    read = await ReadNotebookTool().run(ctx, path=notebook.name, cell_id="intro")
    assert read.ok
    state = ctx.file_states.get(path_key)
    assert state is not None
    assert state.path == path_key
    assert state.sha256 == hashlib.sha256(before).hexdigest()
    assert state.full_read is False
    assert state.source == "read_notebook"
    assert state.read_tool_call_id == "call_read_nb"
    assert ctx.read_hashes[path_key] == state.sha256

    ctx.tool_call_id = "call_edit_nb"
    edited = await EditNotebookTool().run(
        ctx, path=notebook.name, cell_id="intro", source="# After"
    )
    assert edited.ok
    updated = ctx.file_states.get(path_key)
    assert updated is not None
    assert updated.sha256 == hashlib.sha256(notebook.read_bytes()).hexdigest()
    assert updated.source == "edit_notebook"
    assert updated.read_tool_call_id == "call_edit_nb"
    assert updated.full_read is False
    assert ctx.read_hashes[path_key] == updated.sha256

    ctx.tool_call_id = "call_edit_nb_2"
    again = await EditNotebookTool().run(
        ctx, path=notebook.name, cell_id="intro", source="# After 2"
    )
    assert again.ok
    assert notebook.read_bytes() != before


@pytest.mark.asyncio
async def test_notebook_reads_are_partial_and_block_whole_file_overwrite(notebook: Path):
    ctx = context(notebook)
    path_key = str(notebook.resolve())
    before = notebook.read_bytes()

    listing = await ReadNotebookTool().run(ctx, path=notebook.name)
    assert listing.ok
    state = ctx.file_states.get(path_key)
    assert state is not None
    assert state.full_read is False
    blocked = await WriteFileTool().run(
        ctx, path=notebook.name, content='{"cells": [], "metadata": {}, "nbformat": 4}'
    )
    assert not blocked.ok
    assert "Read the full file first" in (blocked.error or "")
    assert notebook.read_bytes() == before

    selected = await ReadNotebookTool().run(ctx, path=notebook.name, cell_id="train")
    assert selected.ok
    state = ctx.file_states.get(path_key)
    assert state is not None and state.full_read is False

    ctx.tool_call_id = "edit_partial"
    edited = await EditNotebookTool().run(
        ctx, path=notebook.name, cell_id="intro", source="# Partial"
    )
    assert edited.ok
    updated = ctx.file_states.get(path_key)
    assert updated is not None
    assert updated.full_read is False
    after_edit = notebook.read_bytes()
    blocked_again = await WriteFileTool().run(
        ctx, path=notebook.name, content='{"cells": [], "metadata": {}, "nbformat": 4}'
    )
    assert not blocked_again.ok
    assert "Read the full file first" in (blocked_again.error or "")
    assert notebook.read_bytes() == after_edit

    ctx.tool_call_id = "full_read"
    full = await ReadFileTool().run(ctx, path=notebook.name)
    assert full.ok
    state = ctx.file_states.get(path_key)
    assert state is not None and state.full_read is True

    ctx.tool_call_id = "edit_after_full"
    edited_full = await EditNotebookTool().run(
        ctx, path=notebook.name, cell_id="intro", source="# After full read"
    )
    assert edited_full.ok
    preserved = ctx.file_states.get(path_key)
    assert preserved is not None
    assert preserved.full_read is True
    overwritten = await WriteFileTool().run(
        ctx,
        path=notebook.name,
        content='{"cells": [], "metadata": {}, "nbformat": 4, "nbformat_minor": 5}',
    )
    assert overwritten.ok
    assert notebook.read_text(encoding="utf-8") == (
        '{"cells": [], "metadata": {}, "nbformat": 4, "nbformat_minor": 5}'
    )


@pytest.mark.asyncio
async def test_hidden_notebook_read_stays_partial_after_targeted_edit(notebook: Path):
    ctx = context(notebook)
    path_key = str(notebook.resolve())
    ctx.tool_call_id = "read_hidden"
    assert (await ReadNotebookTool().run(ctx, path=notebook.name, cell_id="intro")).ok
    state = ctx.file_states.get(path_key)
    assert state is not None
    original_sha = state.sha256
    assert state.full_read is False

    sync_file_read_visibility(
        [Message(role="tool", content=tool_stub("read_hidden"), tool_call_id="read_hidden")],
        ctx.file_states,
    )
    hidden = ctx.file_states.get(path_key)
    assert hidden is not None
    assert hidden.content_visible is False
    assert hidden.full_read is False
    assert hidden.sha256 == original_sha

    ctx.tool_call_id = "edit_hidden"
    edited = await EditNotebookTool().run(
        ctx, path=notebook.name, cell_id="intro", source="# Hidden edit"
    )
    assert edited.ok
    updated = ctx.file_states.get(path_key)
    assert updated is not None
    assert updated.full_read is False
    assert updated.sha256 == hashlib.sha256(notebook.read_bytes()).hexdigest()
    after_edit = notebook.read_bytes()

    blocked = await WriteFileTool().run(
        ctx, path=notebook.name, content='{"cells": [], "metadata": {}, "nbformat": 4}'
    )
    assert not blocked.ok
    assert "Read the full file first" in (blocked.error or "")
    assert notebook.read_bytes() == after_edit

    ctx.tool_call_id = "full_read"
    assert (await ReadFileTool().run(ctx, path=notebook.name)).ok
    state = ctx.file_states.get(path_key)
    assert state is not None and state.full_read is True
    overwritten = await WriteFileTool().run(
        ctx,
        path=notebook.name,
        content='{"cells": [], "metadata": {}, "nbformat": 4, "nbformat_minor": 5}',
    )
    assert overwritten.ok


@pytest.mark.asyncio
@pytest.mark.skipif(shutil.which("git") is None, reason="git required for checkpoint integration")
async def test_notebook_diff_reaches_live_events_and_history_with_checkpoint(
    config: Config, store: Store, notebook: Path
):
    (notebook.parent / ".gitattributes").write_text("*.ipynb -text\n", encoding="utf-8")
    cfg = config.model_copy(update={"checkpoints": CheckpointConfig(enabled=True)})
    adapter = ScriptedAdapter(
        [
            outcome(tool_calls=[tool_call("read_notebook", {"path": notebook.name})]),
            outcome(
                tool_calls=[
                    tool_call(
                        "edit_notebook",
                        {"path": notebook.name, "cell_id": "intro", "source": "# After"},
                    )
                ]
            ),
            outcome(text="Updated the introduction."),
        ],
        cfg.providers["mock"],
    )
    loop = make_loop(cfg, store, adapter)
    session = store.create_session(cwd=str(notebook.parent), model="mock/model-a")
    events = []

    async def emit(event, data):
        events.append((event, data))

    try:
        result = await loop.run(session, "Update notebook", emit=emit)
        assert not result.error
        [(path, patch)] = [
            (data["path"], data["patch"]) for event, data in events if event == "diff"
        ]
        assert path == notebook.name
        assert "+# After" in patch and "attachment-data" not in patch
        history = store.get_message_views(session.id)
        assert any(view["diffs"] == [{"path": notebook.name, "patch": patch}] for view in history)
        checkpoint = CheckpointManager(notebook.parent, session.id, store=store)
        turn = checkpoint.turn_range()
        assert turn is not None
        before, after = turn
        [prompt_id] = [
            data["message_id"]
            for event, data in events
            if event == "message.start" and data.get("role") == "user"
        ]
        assert before["label"] == f"initial:{prompt_id}"
        assert after["label"].startswith("edit_notebook:")
        checkpoint.restore(before["commit_hash"])
        assert notebook.read_bytes() == SAMPLE.encode()
    finally:
        await loop.close_jobs()

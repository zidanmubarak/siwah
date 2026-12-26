from __future__ import annotations

import asyncio
from pathlib import Path

from siwah.config import AgentConfig, PermissionsConfig
from siwah.core.verify import VerifyReport
from siwah.permissions.policy import Approval, PermissionRequest
from siwah.tools.base import Tool, ToolContext
from siwah.tools.fs import EditFileTool, GlobTool, GrepTool, ReadFileTool, WriteFileTool
from siwah.tools.repo import RepoMapTool
from siwah.tools.runtime import BashTool, TodoTool, _looks_long_running, default_tools
from siwah.tools.task import TaskTool
from siwah.tools.verify import VerifyTool


def make_context(workspace: Path, **kwargs) -> ToolContext:
    from siwah.permissions.policy import PermissionPolicy

    async def approver(request: PermissionRequest) -> Approval:
        return Approval(decision="once")

    return ToolContext(
        workspace=workspace,
        policy=PermissionPolicy(workspace, PermissionsConfig(mode="auto-edit")),
        session_id="ses_test",
        agent_config=AgentConfig(),
        approver=approver,
        **kwargs,
    )


def test_read_write_edit_and_stale(tmp_path: Path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    context = make_context(workspace)

    written = asyncio.run(WriteFileTool().run(context, path="note.txt", content="hello\nworld\n"))
    assert written.ok
    edited = asyncio.run(
        EditFileTool().run(context, path="note.txt", old_string="world", new_string="siwah")
    )
    assert edited.ok
    assert (workspace / "note.txt").read_text() == "hello\nsiwah\n"

    (workspace / "note.txt").write_text("external change\n")
    stale = asyncio.run(
        EditFileTool().run(context, path="note.txt", old_string="external", new_string="x")
    )
    assert not stale.ok
    assert "stale" in (stale.error or "").lower()


def test_write_file_marks_replaced_files_as_edits(tmp_path: Path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    context = make_context(workspace)
    (workspace / "note.txt").write_text("old line\n", encoding="utf-8")
    read = asyncio.run(ReadFileTool().run(context, path="note.txt"))
    assert read.ok

    result = asyncio.run(WriteFileTool().run(context, path="note.txt", content="new line\n"))
    assert result.ok
    assert result.data
    assert result.data["edited"] is True
    assert result.data["full_output"] == "new line\n"
    assert "--- a/note.txt" in result.data["diff"]

    created = asyncio.run(WriteFileTool().run(context, path="fresh.txt", content="fresh\n"))
    assert created.ok
    assert created.data
    assert created.data["edited"] is False


def test_glob_and_grep(tmp_path: Path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "a.py").write_text("VALUE = 1\n")
    (workspace / "b.txt").write_text("VALUE = 2\n")
    context = make_context(workspace)

    glob = asyncio.run(GlobTool().run(context, pattern="*.py"))
    assert "a.py" in glob.output
    assert "b.txt" not in glob.output

    grep = asyncio.run(GrepTool().run(context, pattern="VALUE", glob="*.py"))
    assert "a.py:1" in grep.output
    assert "b.txt" not in grep.output


def test_repo_map_has_no_budget_knob():
    parameters = RepoMapTool().parameters
    assert "budget_tokens" not in parameters.get("properties", {})


def test_tool_descriptions_document_file_and_verification_contracts():
    read = ReadFileTool.description.lower()
    edit = EditFileTool.description.lower()
    write = WriteFileTool.description.lower()
    glob = GlobTool().description.lower()
    grep = GrepTool().description.lower()
    todo = TodoTool().description.lower()
    task = TaskTool().description.lower()
    verify = VerifyTool().description.lower()

    assert "line-number prefix" in read and "display-only" in read
    assert "read" in read and "before" in read
    assert "node_modules" in glob and "node_modules" in grep
    assert "read" in edit and "replace_all" in edit
    assert "whole file" in edit or "whole-file" in edit
    assert "read" in write and "full" in write and "overwrite" in write
    assert "replace=true" in todo and "unfinished" in todo
    assert "self-contained" in task and "evidence" in task and "verification" in task
    assert "verification" in verify and "evidence" in verify


def test_capability_metadata_classifies_read_and_plan_tools():
    assert Tool.concurrency_safe is False
    assert Tool.plan_mode is False

    tools = default_tools()
    assert all(isinstance(tool.concurrency_safe, bool) for tool in tools)
    assert all(isinstance(tool.plan_mode, bool) for tool in tools)
    assert {tool.name for tool in tools if tool.concurrency_safe} == {
        "read_file",
        "read_notebook",
        "glob",
        "grep",
        "repo_map",
        "symbols",
        "refs",
    }
    assert {tool.name for tool in tools if tool.plan_mode} == {
        "read_file",
        "read_notebook",
        "glob",
        "grep",
        "todo",
        "ask_user",
        "web_fetch",
        "skill_view",
        "skill_list",
        "recall",
        "repo_map",
        "symbols",
        "refs",
        "tool_output",
        "self_status",
        "lesson_search",
        "memory_review",
        "profile_read",
        "lsp_diagnostics",
        "lsp_definition",
        "lsp_hover",
        "mcp_resources",
        "mcp_prompts",
    }


def test_long_running_detection():
    assert _looks_long_running("python -m http.server 8123")
    assert _looks_long_running("python -m uvicorn app:app")
    assert _looks_long_running("npm run dev")
    assert _looks_long_running("vite")
    assert _looks_long_running('bash -c "uvicorn app:app"')
    assert not _looks_long_running("npx vitest run")
    assert not _looks_long_running("pytest -q")
    assert not _looks_long_running("python -m pytest -q")
    assert not _looks_long_running("""python - <<'PY'
import uvicorn
PY""")
    assert not _looks_long_running("""cat > /tmp/lic.py <<'PY'
import uvicorn
PY""")
    assert not _looks_long_running("vite build")


def test_bash_and_todo(tmp_path: Path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    context = make_context(workspace)
    result = asyncio.run(BashTool().run(context, command="echo siwah-ok"))
    assert result.ok
    assert "siwah-ok" in result.output

    server = asyncio.run(BashTool().run(context, command="python -m http.server 8123"))
    assert not server.ok
    assert server.error_kind == "long_running"
    assert "background=true" in (server.error or "")

    denied = asyncio.run(BashTool().run(context, command="cat .env"))
    assert not denied.ok
    assert denied.error_kind == "policy"
    assert "Do not retry" in (denied.error or "")

    failed = asyncio.run(BashTool().run(context, command="exit 3"))
    assert not failed.ok
    assert failed.error_kind == "exit_status"
    assert "not a harness failure" in (failed.error or "")

    todo = asyncio.run(
        TodoTool().run(
            context,
            items=[{"content": "write tests"}, {"content": "run lint"}],
        )
    )
    assert "write tests" in todo.output
    listed = asyncio.run(TodoTool().run(context))
    assert "run lint" in listed.output


def test_todo_tool_preserves_unfinished_items_and_guards_replace(tmp_path: Path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    context = make_context(workspace)
    tool = TodoTool()
    created = asyncio.run(
        tool.run(
            context,
            items=[
                {"id": "audit", "content": "audit app", "status": "in_progress"},
                {"id": "build", "content": "build app", "status": "pending"},
            ],
        )
    )
    assert created.ok

    updated = asyncio.run(tool.run(context, items=[{"id": "audit", "status": "completed"}]))
    assert updated.ok
    assert [(item.id, item.status) for item in context.todos] == [
        ("audit", "done"),
        ("build", "pending"),
    ]

    appended = asyncio.run(tool.run(context, items=[{"content": "verify app"}]))
    assert appended.ok
    assert [item.content for item in context.todos] == ["audit app", "build app", "verify app"]
    assert all(item.id for item in context.todos)
    verify_id = context.todos[2].id

    rejected = asyncio.run(
        tool.run(
            context,
            items=[{"id": "audit", "content": "audit app", "status": "done"}],
            replace=True,
        )
    )
    assert not rejected.ok
    assert "build" in (rejected.error or "")
    assert any(item.id == "build" and item.status == "pending" for item in context.todos)

    invalid = asyncio.run(tool.run(context, items=[{"id": "build", "status": "weird"}]))
    assert not invalid.ok
    assert next(item for item in context.todos if item.id == "build").status == "pending"

    asyncio.run(tool.run(context, items=[{"id": "build", "status": "blocked"}]))
    asyncio.run(tool.run(context, items=[{"id": verify_id, "status": "done"}]))
    replaced = asyncio.run(
        tool.run(context, items=[{"content": "new plan", "status": "pending"}], replace=True)
    )
    assert replaced.ok
    assert [item.content for item in context.todos] == ["new plan"]


def test_todo_completion_adds_verification_reminder_when_missing(tmp_path: Path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    context = make_context(workspace)
    assert context.verify_report is None
    tool = TodoTool()
    created = asyncio.run(
        tool.run(
            context,
            items=[
                {"id": "one", "content": "audit app", "status": "in_progress"},
                {"id": "two", "content": "build app", "status": "pending"},
                {"id": "three", "content": "document app", "status": "pending"},
            ],
        )
    )
    assert created.ok
    assert "verification_reminder" not in (created.data or {})

    completed = asyncio.run(
        tool.run(
            context,
            items=[
                {"id": "one", "status": "done"},
                {"id": "two", "status": "done"},
                {"id": "three", "status": "blocked"},
            ],
        )
    )
    assert completed.ok
    assert (
        "Verification reminder: this multi-step plan closed without a verification step. "
        "Run the project checks or the verification agent before claiming completion."
        in completed.output
    )
    assert completed.data is not None
    assert completed.data["verification_reminder"] is True


def test_todo_completion_reminder_skipped_when_verification_present_or_small(tmp_path: Path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    tool = TodoTool()

    def close_all(items: list[dict[str, str]], **kwargs):
        context = make_context(workspace, **kwargs)
        result = asyncio.run(tool.run(context, items=items))
        assert result.ok
        assert "Verification reminder" not in result.output
        assert "verification_reminder" not in (result.data or {})
        return context

    close_all(
        [
            {"content": "audit app", "status": "done"},
            {"content": "build app", "status": "done"},
            {"content": "Run tests", "status": "done"},
        ]
    )
    close_all(
        [
            {"content": "audit app", "status": "done"},
            {"content": "build app", "status": "done"},
        ]
    )
    context = make_context(workspace)
    context.verify_report = VerifyReport(status="passed")
    result = asyncio.run(
        tool.run(
            context,
            items=[
                {"content": "audit app", "status": "done"},
                {"content": "build app", "status": "done"},
                {"content": "document app", "status": "done"},
            ],
        )
    )
    assert result.ok
    assert "Verification reminder" not in result.output
    assert "verification_reminder" not in (result.data or {})

    close_all(
        [
            {"content": "audit app", "status": "done"},
            {"content": "build app", "status": "done"},
            {"content": "document app", "status": "pending"},
        ]
    )


def test_fuzzy_whitespace_and_unified_patch_edits(tmp_path: Path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    context = make_context(workspace)
    (workspace / "math_utils.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")

    read = asyncio.run(ReadFileTool().run(context, path="math_utils.py"))
    assert read.ok
    fuzzy = asyncio.run(
        EditFileTool().run(
            context,
            path="math_utils.py",
            old_string="	return a - b",
            new_string="    return a + b",
        )
    )
    assert fuzzy.ok
    assert "return a + b" in (workspace / "math_utils.py").read_text()

    read = asyncio.run(ReadFileTool().run(context, path="math_utils.py"))
    assert read.ok
    patch = (
        "--- a/math_utils.py\n"
        "+++ b/math_utils.py\n"
        "@@ -1,2 +1,2 @@\n"
        " def add(a, b):\n"
        "-    return a + b\n"
        "+    return a * b\n"
    )
    applied = asyncio.run(EditFileTool().run(context, path="math_utils.py", patch=patch))
    assert applied.ok, applied.error
    assert "return a * b" in (workspace / "math_utils.py").read_text()


def test_invalid_syntax_is_rejected_before_write(tmp_path: Path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    context = make_context(workspace)
    rejected = asyncio.run(
        WriteFileTool().run(context, path="broken.py", content="def f(:\n    pass\n")
    )
    assert not rejected.ok
    assert "syntax" in (rejected.error or "").lower()
    assert not (workspace / "broken.py").exists()

    (workspace / "ok.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    read = asyncio.run(ReadFileTool().run(context, path="ok.py"))
    assert read.ok
    invalid_edit = asyncio.run(
        EditFileTool().run(
            context,
            path="ok.py",
            old_string="return 1",
            new_string="return (",
        )
    )
    assert not invalid_edit.ok
    assert "syntax" in (invalid_edit.error or "").lower()
    assert "return 1" in (workspace / "ok.py").read_text()

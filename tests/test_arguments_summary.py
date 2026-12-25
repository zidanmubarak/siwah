from __future__ import annotations

import pytest

from siwah.core.loop import _arguments_summary


@pytest.mark.parametrize(
    "name",
    [
        "read_file",
        "write_file",
        "edit_file",
        "read_notebook",
        "edit_notebook",
        "list_dir",
        "view_image",
        "read_pdf",
        "lsp_diagnostics",
        "lsp_definition",
        "lsp_hover",
        "lsp_rename",
    ],
)
def test_path_tools_show_the_path(name: str):
    assert _arguments_summary(name, {"path": "src/app.py", "line": 4}) == "src/app.py"


def test_bash_summary_handles_workdir_and_plain_commands():
    assert (
        _arguments_summary("bash", {"command": "npm test", "workdir": "packages/web"})
        == "$ cd packages/web && npm test"
    )
    assert _arguments_summary("bash", {"command": "npm test", "workdir": "  "}) == "$ npm test"
    assert _arguments_summary("bash", {"command": "npm test"}) == "$ npm test"


def test_execute_code_uses_the_first_line_bounded_to_80_chars():
    code = "print('hello')\n" + "x" * 200
    assert _arguments_summary("execute_code", {"code": code}) == "print('hello')"
    long_line = "a" * 100
    summary = _arguments_summary("execute_code", {"code": f"{long_line}\nnext"})
    assert summary == "a" * 80
    assert len(summary) <= 80


def test_task_and_empty_arguments_are_humanized():
    assert (
        _arguments_summary(
            "task",
            {"subagent_type": "explore", "description": "Inspect parser", "prompt": "x" * 1000},
        )
        == "explore · Inspect parser"
    )
    assert _arguments_summary("task", {"subagent_type": "review", "prompt": "x" * 1000}) == (
        "review"
    )
    assert _arguments_summary("self_status", {}) == ""
    assert _arguments_summary("todo", {"action": "update", "items": [{"id": "1"}]}) == (
        "update · 1 item"
    )
    assert _arguments_summary("lsp_diagnostics", {"path": "src/app.py"}) == "src/app.py"
    assert _arguments_summary("custom", {"path": "src/x.py", "action": "open"}) == (
        "open · src/x.py"
    )
    assert not _arguments_summary("memory_write", {"content": "x" * 2000}).startswith("{")


def test_task_batches_show_count_and_roles_without_prompts():
    summary = _arguments_summary(
        "task",
        {
            "tasks": [
                {"subagent_type": "explore", "prompt": "secret-one " * 50},
                {"subagent_type": "review", "prompt": "secret-two " * 50},
            ]
        },
    )
    assert summary == "2 tasks · explore, review"
    assert "secret-" not in summary


def test_todo_summaries_show_action_counts_or_id():
    assert _arguments_summary("todo", {"action": "update", "items": []}) == "update"
    assert (
        _arguments_summary("todo", {"action": "update", "items": [{"id": "1"}, {"id": "2"}]})
        == "update · 2 items"
    )
    assert _arguments_summary("todo", {"action": "update", "id": "task-7"}) == ("update · task-7")
    assert _arguments_summary("todo", {}) == ""


def test_team_jobs_self_status_and_verify_keep_short_labels():
    assert _arguments_summary("team", {"action": "create_task", "title": "Fix bug"}) == "Fix bug"
    assert _arguments_summary("team", {"action": "spawn", "name": "alice"}) == "alice"
    assert _arguments_summary("team", {"action": "status"}) == "status"
    assert _arguments_summary("jobs", {"action": "tail", "job_id": "job_1"}) == "tail · job_1"
    assert _arguments_summary("jobs", {"action": "list"}) == "list"
    assert _arguments_summary("self_status", {"anything": "ignored"}) == ""
    assert _arguments_summary("verify", {}) == ""
    assert _arguments_summary("verify", {"unexpected": True}) == "run checks"


def test_ask_user_uses_header_or_first_question_line():
    assert (
        _arguments_summary(
            "ask_user",
            {"header": "Choose target", "question": "Which target?\nMore detail"},
        )
        == "Choose target"
    )
    assert (
        _arguments_summary("ask_user", {"question": "Which target?\nMore detail"})
        == "Which target?"
    )
    assert (
        _arguments_summary(
            "ask_user",
            {"questions": [{"header": "Scope", "question": "Which files?"}]},
        )
        == "Scope"
    )
    assert _arguments_summary("ask_user", {}) == ""


def test_primary_field_tools_use_action_prefix_and_priority():
    assert _arguments_summary("skill_manage", {"action": "create", "name": "my-skill"}) == (
        "create · my-skill"
    )
    assert _arguments_summary("skill_view", {"name": "my-skill"}) == "my-skill"
    assert _arguments_summary("lesson_search", {"query": "parser bugs"}) == "parser bugs"
    assert _arguments_summary("recall", {"query": "earlier decision"}) == "earlier decision"
    assert _arguments_summary("repo_map", {"query": "hello", "budget_tokens": 2000}) == "hello"
    assert _arguments_summary("glob", {"pattern": "**/*.ts"}) == "**/*.ts"
    assert _arguments_summary("grep", {"pattern": "def foo"}) == "def foo"
    assert _arguments_summary("web_search", {"query": "docs"}) == "docs"
    assert _arguments_summary("web_fetch", {"url": "https://example.test"}) == (
        "https://example.test"
    )
    assert (
        _arguments_summary("browser", {"action": "navigate", "url": "https://example.test"})
        == "navigate · https://example.test"
    )
    assert _arguments_summary("mcp", {"action": "add", "name": "notes"}) == "add · notes"
    assert _arguments_summary("mcp", {"action": "list"}) == "list"
    assert _arguments_summary("tool_output", {"handle": "call_1"}) == "call_1"
    assert (
        _arguments_summary("web_search", {"description": "Search docs", "query": "ignored"})
        == "Search docs"
    )
    assert _arguments_summary("profile_read", {}) == ""
    assert _arguments_summary("memory_review", {}) == ""
    assert _arguments_summary("skill_list", {}) == ""


def test_known_tools_without_primary_fields_stay_compact_and_bounded():
    summary = _arguments_summary("memory_write", {"content": "x" * 2000})
    assert summary.startswith("content=")
    assert "{" not in summary[:1]
    assert len(summary) == 500
    assert summary.endswith("…")
    profile = _arguments_summary(
        "profile_write", {"language": "English", "stack": "Python", "testing": "pytest"}
    )
    assert profile == "language=English · stack=Python · testing=pytest"


def test_unknown_tools_use_action_target_scalars_or_empty():
    assert _arguments_summary("custom", {}) == ""
    assert _arguments_summary("custom", {"title": "t", "description": "d"}) == "d"
    assert _arguments_summary("custom", {"pattern": "p", "path": "x.py"}) == "p"
    assert _arguments_summary("custom", {"action": "open", "url": "https://example.test"}) == (
        "open · https://example.test"
    )
    assert _arguments_summary("custom", {"action": "open", "path": "src/x.py"}) == (
        "open · src/x.py"
    )
    assert (
        _arguments_summary(
            "custom",
            {"alpha": "one", "beta": 2, "gamma": True, "delta": "ignored"},
        )
        == "alpha=one · beta=2 · gamma=true"
    )
    assert _arguments_summary("custom", {"meta": {"x": 1}, "items": [1, 2]}) == ""
    assert _arguments_summary("custom", {"blob": "x" * 2000}) == "blob=" + "x" * 494 + "…"

from __future__ import annotations

import json
from typing import Any

from siwah.core.types import Message, ToolCall
from siwah.core.verify import VerifyCommandResult, VerifyReport
from siwah.core.working_memory import (
    WORKING_MEMORY_MAX_CHARS,
    derive_working_memory,
    render_working_memory,
)
from siwah.tools.base import TodoItem


def _tool_call(name: str, arguments: dict[str, Any], call_id: str) -> ToolCall:
    return ToolCall(id=call_id, name=name, arguments=arguments)


def test_derive_working_memory_redacts_secrets_and_bounds_text() -> None:
    secret = "sk-" + "syntheticsecret" * 3
    long_text = "x" * 5_000
    prompt = f"Fix the bug using {secret}\n{long_text}"
    messages = [
        Message(role="user", content=prompt),
        Message(role="assistant", content=f"Working on {secret} {long_text}"),
    ]
    todos = [
        TodoItem(id="1", content=f"Handle {secret} {long_text}", status="in_progress"),
    ]

    data = derive_working_memory(
        previous=None,
        prompt=prompt,
        messages=messages,
        todos=todos,
        verify_report=VerifyReport(status="passed"),
    )

    serialized = json.dumps(data)
    assert secret not in serialized
    assert "sk-" not in serialized
    assert "[REDACTED]" in serialized
    assert len(data["goal"]) <= 500
    assert len(data["current_state"]) <= 600
    assert all(len(item) <= 500 for item in data["constraints"])
    assert len(data["todos"][0]["content"]) <= 500
    assert len(json.dumps(data)) <= WORKING_MEMORY_MAX_CHARS

    rendered = render_working_memory(data)
    assert secret not in rendered
    assert "sk-" not in rendered
    assert "[REDACTED]" in rendered
    assert len(rendered) <= WORKING_MEMORY_MAX_CHARS


def test_derive_tracks_files_todos_verification_and_next_step() -> None:
    messages = [
        Message(role="user", content="Fix math"),
        Message(
            role="assistant",
            tool_calls=[
                _tool_call(
                    "write_file",
                    {"path": "math_utils.py", "content": "def add(a, b): return a + b\n"},
                    "write_math",
                )
            ],
        ),
        Message(
            role="tool",
            content="Wrote 27 characters to math_utils.py",
            tool_call_id="write_math",
        ),
        Message(
            role="assistant",
            tool_calls=[
                _tool_call(
                    "edit_file",
                    {
                        "path": "math_utils.py",
                        "old_string": "return a + b",
                        "new_string": "return a + b  # fixed",
                    },
                    "edit_math",
                )
            ],
        ),
        Message(
            role="tool",
            content="Edited math_utils.py with search_replace",
            tool_call_id="edit_math",
        ),
        Message(
            role="assistant",
            tool_calls=[
                _tool_call(
                    "write_file",
                    {"path": "other.py", "content": "value = 1\n"},
                    "write_other",
                )
            ],
        ),
        Message(role="tool", content="Wrote 10 characters to other.py", tool_call_id="write_other"),
        Message(
            role="assistant",
            tool_calls=[
                _tool_call(
                    "edit_file",
                    {"path": "blocked.py", "old_string": "a", "new_string": "b"},
                    "edit_blocked",
                )
            ],
        ),
        Message(
            role="tool",
            content="Read the file before editing blocked.py: an existing file must be read first.",
            tool_call_id="edit_blocked",
        ),
        Message(role="assistant", content="Updated both files."),
    ]
    todos = [
        TodoItem(id="1", content="Check results", status="done"),
        TodoItem(id="2", content="Run tests", status="in_progress"),
        TodoItem(id="3", content="Finish", status="pending"),
    ]
    report = VerifyReport(
        status="failed",
        commands=[
            VerifyCommandResult(
                name="test",
                command="pytest -q",
                ok=False,
                exit_code=1,
                output="1 failed",
            ),
            VerifyCommandResult(name="lint", command="ruff check .", ok=True),
        ],
        summary="Verifier: failed",
    )

    data = derive_working_memory(
        previous=None,
        prompt="Fix math",
        messages=messages,
        todos=todos,
        verify_report=report,
    )

    assert data["goal"] == "Fix math"
    assert data["files"] == [
        {"path": "math_utils.py", "operation": "edit_file", "step": 2},
        {"path": "other.py", "operation": "write_file", "step": 3},
    ]
    assert data["todos"] == [
        {"id": "1", "content": "Check results", "status": "done"},
        {"id": "2", "content": "Run tests", "status": "in_progress"},
        {"id": "3", "content": "Finish", "status": "pending"},
    ]
    assert data["verification"] == {
        "status": "failed",
        "verdict": "failed",
        "failing_commands": ["test"],
    }
    assert data["current_state"] == "Updated both files."
    assert data["next_step"] == "Run tests"


def test_derive_ignores_failed_file_change_after_context_stub() -> None:
    from siwah.core.context import tool_stub

    messages = [
        Message(role="user", content="Fix math"),
        Message(
            role="assistant",
            tool_calls=[
                _tool_call(
                    "edit_file",
                    {"path": "failed.py", "old_string": "a", "new_string": "b"},
                    "edit_failed",
                )
            ],
        ),
        Message(role="tool", content=tool_stub("edit_failed"), tool_call_id="edit_failed"),
        Message(
            role="assistant",
            tool_calls=[
                _tool_call(
                    "write_file",
                    {"path": "ok.py", "content": "value = 1\n"},
                    "write_ok",
                )
            ],
        ),
        Message(
            role="tool",
            content="Wrote 10 characters to ok.py",
            tool_call_id="write_ok",
        ),
    ]

    data = derive_working_memory(
        previous=None,
        prompt="Fix math",
        messages=messages,
        todos=[],
        verify_report=None,
    )

    assert data["files"] == [{"path": "ok.py", "operation": "write_file", "step": 2}]


def test_derive_bounds_files_and_total_working_memory_size() -> None:
    messages = [Message(role="user", content="Touch many files")]
    for index in range(100):
        call_id = f"write_{index}"
        messages.append(
            Message(
                role="assistant",
                tool_calls=[
                    _tool_call(
                        "write_file",
                        {"path": "dir/" + "p" * 400 + f"/file{index}.py", "content": "x = 1\n"},
                        call_id,
                    )
                ],
            )
        )
        messages.append(Message(role="tool", content="Wrote 7 characters", tool_call_id=call_id))

    data = derive_working_memory(
        previous=None,
        prompt="Touch many files",
        messages=messages,
        todos=[
            TodoItem(id=str(i), content=f"Task {i} " + "y" * 1000, status="pending")
            for i in range(50)
        ],
        verify_report=None,
    )

    assert len(data["files"]) <= 80
    assert len(json.dumps(data)) <= WORKING_MEMORY_MAX_CHARS
    rendered = render_working_memory(data)
    assert len(rendered) <= WORKING_MEMORY_MAX_CHARS


def test_render_working_memory_is_stable_markdown() -> None:
    data = {
        "goal": "Fix math",
        "constraints": ["Keep tests passing", "Do not change API"],
        "files": [{"path": "math_utils.py", "operation": "edit_file", "step": 2}],
        "todos": [
            {"id": "1", "content": "Check results", "status": "done"},
            {"id": "2", "content": "Run tests", "status": "in_progress"},
        ],
        "verification": {
            "status": "failed",
            "verdict": "failed",
            "failing_commands": ["test"],
        },
        "current_state": "Updated both files.",
        "next_step": "Run tests",
    }

    first = render_working_memory(data)
    second = render_working_memory(data)
    assert first == second
    assert first.startswith("## Working memory")
    assert "### Goal\nFix math" in first
    assert "- Keep tests passing" in first
    assert "- math_utils.py (edit_file, step 2)" in first
    assert "- [in_progress] 2: Run tests" in first
    assert "status: failed; verdict: failed; failing commands: test" in first
    assert "### Current state\nUpdated both files." in first
    assert "### Next step\nRun tests" in first
    assert render_working_memory({}) == ""

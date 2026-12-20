"""Example envelopes for every event the daemon can publish.

The examples document the payload shape of each event type without running a
session. Keep the keys in sync with the emitters and ``docs/PROTOCOL.md``.
"""

from __future__ import annotations

from typing import Any

from .schema import EventEnvelope

EXAMPLE_SESSION_ID = "ses_example"
EXAMPLE_TURN_ID = "run_example"
EXAMPLE_TIMESTAMP = "2026-01-01T00:00:00Z"

EVENT_EXAMPLES: dict[str, dict[str, Any]] = {
    "status": {"state": "running"},
    "message.start": {"message_id": "msg_example", "role": "assistant"},
    "message.delta": {"message_id": "msg_example", "text": "Checking the workspace."},
    "message.end": {
        "message_id": "msg_example",
        "step_id": "step_example",
        "finish_reason": "stop",
    },
    "message.reset": {"message_id": "msg_example"},
    "reasoning.delta": {"message_id": "msg_example", "text": "Considering the next step."},
    "provider.retry": {
        "provider": "example",
        "model": "example-model",
        "attempt": 1,
        "max_attempts": 2,
        "delay_s": 1.0,
        "code": "rate_limit",
        "message": "Retrying after a rate limit.",
    },
    "tool.start": {
        "message_id": "msg_example",
        "tool_call_id": "call_example",
        "name": "bash",
        "arguments_summary": "pytest -q",
    },
    "tool.progress": {"tool_call_id": "call_example", "chunk": "collected 3 items\n"},
    "tool.end": {
        "message_id": "msg_example",
        "tool_call_id": "call_example",
        "name": "bash",
        "status": "ok",
        "duration_ms": 120.5,
        "output": "3 passed\n",
        "output_summary": "3 passed\n",
        "output_handle": None,
        "edited": False,
        "error": None,
        "error_kind": None,
    },
    "subagent.start": {
        "task_call_id": "call_task",
        "session_id": "ses_child",
        "subagent": "explore",
        "description": "Find the relevant modules.",
    },
    "subagent.event": {
        "task_call_id": "call_task",
        "session_id": "ses_child",
        "subagent": "explore",
        "event": "tool.start",
        "data": {"tool_call_id": "call_child", "name": "read_file"},
    },
    "subagent.end": {
        "task_call_id": "call_task",
        "session_id": "ses_child",
        "subagent": "explore",
        "status": "completed",
        "text": "The relevant modules are in src/example.",
    },
    "job.started": {
        "id": "job_example",
        "tool_call_id": "call_example",
        "command": "pytest -q",
        "status": "running",
        "returncode": None,
        "started_at": "2026-01-01T00:00:00Z",
        "lines_read": 0,
        "output_tail": "",
    },
    "job.progress": {
        "id": "job_example",
        "tool_call_id": "call_example",
        "command": "pytest -q",
        "status": "running",
        "returncode": None,
        "started_at": "2026-01-01T00:00:00Z",
        "lines_read": 12,
        "output_tail": "collected 3 items\n",
    },
    "job.completed": {
        "id": "job_example",
        "tool_call_id": "call_example",
        "command": "pytest -q",
        "status": "completed",
        "returncode": 0,
        "started_at": "2026-01-01T00:00:00Z",
        "lines_read": 14,
        "output_tail": "3 passed\n",
    },
    "permission.request": {
        "request_id": "perm_example",
        "tool_call_id": "call_example",
        "kind": "bash",
        "preview": {"command": "pytest -q", "cwd": "/work/repo"},
        "patterns": ["bash:pytest*"],
        "choices": ["once", "session", "always", "deny"],
    },
    "permission.resolved": {
        "request_id": "perm_example",
        "decision": "once",
        "reason": None,
    },
    "question.request": {
        "request_id": "question_example",
        "tool_call_id": "call_example",
        "header": "Choose a target",
        "question": "Which module should change?",
        "options": [
            {"label": "core", "description": "Change the agent loop."},
            {"label": "server", "description": "Change the daemon API."},
        ],
        "multiple": False,
        "allow_custom": True,
    },
    "question.resolved": {"request_id": "question_example", "reason": "answered"},
    "background.result": {
        "kind": "subagent",
        "actor_id": "ses_child",
        "status": "completed",
        "title": "Explore the codebase",
        "tool_call_id": "call_task",
    },
    "diff": {
        "path": "src/example.py",
        "patch": "--- a/src/example.py\n+++ b/src/example.py\n@@ -1 +1 @@\n-old\n+new\n",
        "view_hint": "auto",
    },
    "todo.update": {
        "items": [{"id": "1", "content": "Run the tests", "status": "in_progress"}],
    },
    "usage": {
        "step_id": "step_example",
        "model": "example/example-model",
        "input_tokens": 120,
        "output_tokens": 30,
        "reasoning_tokens": 0,
        "cache_read_tokens": 0,
        "cache_write_tokens": 0,
        "allowance": 0.01,
        "cost": 0.001,
        "allowance_reported": True,
        "cost_reported": True,
        "list_cost": 0.001,
        "billing_source": "provider",
        "session_allowance": 0.02,
    },
    "checkpoint": {
        "id": "chk_example",
        "label": "Before editing",
        "commit": "0123456789abcdef",
        "created_at": "2026-01-01T00:00:00Z",
    },
    "context": {
        "tokens": 1200,
        "percent": 1.2,
        "context_window": 100000,
        "estimated": False,
        "pruned": 0,
        "compacted": False,
    },
    "context.compact": {"through_seq": 12, "summary": "Earlier steps summarized.", "tokens": 900},
    "verifier": {
        "status": "passed",
        "verdict": "passed",
        "summary": "pytest -q passed",
        "new_failures": [],
    },
    "plan": {"path": "/work/repo/.siwah/plan.md", "content": "1. Inspect the code."},
    "evolution.event": {
        "kind": "canary",
        "tag": "evo-1",
        "ok": True,
        "reasons": [],
        "sessions": 3,
    },
    "error": {
        "code": "provider_error",
        "message": "The provider request failed.",
        "retryable": True,
    },
    "run.end": {"reason": "completed"},
    "heartbeat": {"state": "heartbeat"},
    "steering.applied": {
        "message_id": "msg_steer",
        "content": "Also update the changelog.",
    },
    "steering.dropped": {
        "message_id": "msg_steer",
        "content": "Also update the changelog.",
    },
    "budget.warning": {
        "kind": "near_limit",
        "message": "Task is near its spending cap.",
        "reported_spend": 0.8,
        "limit": 1.0,
        "unreported_responses": 0,
    },
    "budget.extended": {
        "previous_limit": 50,
        "new_limit": 100,
        "ceiling": 300,
        "steps": 51,
    },
    "completion.check": {
        "status": "retry",
        "reason": "unfinished_todos",
        "attempt": 1,
        "unfinished": ["1"],
        "steps": 12,
    },
    "escalation": {
        "from": "example/model-a",
        "to": "example/model-b",
        "reason": "provider_error",
        "failures": 2,
    },
    "queue.changed": {"items": []},
}


def event_examples() -> list[EventEnvelope]:
    """Return one example envelope for every documented event type."""
    return [
        EventEnvelope(
            id=f"evt_example_{index:02d}",
            seq=index,
            type=event_type,
            session_id=EXAMPLE_SESSION_ID,
            turn_id=EXAMPLE_TURN_ID,
            ts=EXAMPLE_TIMESTAMP,
            data=dict(data),
        )
        for index, (event_type, data) in enumerate(EVENT_EXAMPLES.items(), start=1)
    ]

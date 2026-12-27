from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import pytest
from httpx import ASGITransport

from siwah.core.storage import Store
from siwah.core.types import Message, StreamOutcome, Usage
from siwah.harness.lessons import write_lesson
from siwah.harness.skill_usage import record_event
from siwah.harness.skills import create_skill
from siwah.permissions.policy import PermissionRequest
from siwah.sandbox import Sandbox, SandboxResult
from siwah.server.app import create_app
from siwah.server.events import EventBus

from .test_server import make_runtime


async def test_learning_endpoint_reports_skills_and_lessons(config, store, sample_repo):
    runtime = await make_runtime(config, store, sample_repo)
    create_skill("verify", "Verify a change.", "Run tests.")
    record_event("verify", "create", created_by="agent")
    write_lesson(
        sample_repo,
        target="project",
        cue="Use the focused test",
        lesson="Run the focused test before the full suite.",
        evidence="pytest -q tests/test_math_utils.py",
    )
    app = create_app(config, runtime=runtime, token="test-token")
    try:
        async with httpx.AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.get(
                f"/v1/harness/learning?cwd={sample_repo.as_posix()}",
                headers={"Authorization": "Bearer test-token"},
            )
        assert response.status_code == 200
        body = response.json()
        assert body["skills"][0]["name"] == "verify"
        assert body["skills"][0]["state"] == "active"
        assert body["lessons"][0]["cue"] == "Use the focused test"
    finally:
        await runtime.close()


async def test_tool_activity_does_not_evict_running_work_first():
    bus = EventBus("session", retention=10)
    for index in range(128):
        await bus.publish(
            "job.completed",
            {"tool_call_id": f"call-{index}", "id": f"job-{index}", "status": "completed"},
        )
    await bus.publish(
        "job.started",
        {"tool_call_id": "active", "id": "active-job", "status": "running"},
    )
    await bus.publish(
        "job.completed",
        {"tool_call_id": "late", "id": "late-job", "status": "completed"},
    )
    assert any(item["data"].get("id") == "active-job" for item in bus.tool_activity())


async def test_session_tool_progress_recovers_after_event_replay_expires(
    config, store, sample_repo
):
    runtime = await make_runtime(config, store, sample_repo)
    session = runtime.create_session(cwd=str(sample_repo), model="mock/model-a")
    bus = runtime.bus(session.id)
    child = {"task_call_id": "task", "session_id": "child", "subagent": "explore"}
    await bus.publish("subagent.start", {**child, "description": "internal task prompt"})
    await bus.publish(
        "subagent.event",
        {**child, "event": "tool.start", "data": {"name": "read_file", "arguments": "raw"}},
    )
    await bus.publish(
        "job.progress",
        {
            "tool_call_id": "shell",
            "id": "job",
            "status": "running",
            "lines_read": 5,
            "output": "raw",
            "output_tail": "x" * 8_000 + "recent output",
        },
    )
    for _ in range(config.server.event_retention):
        await bus.publish("message.delta", {"text": "later"})
    assert bus.replay_gap(1)

    app = create_app(config, runtime=runtime, token="test-token")
    try:
        async with httpx.AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.get(
                f"/v1/sessions/{session.id}", headers={"Authorization": "Bearer test-token"}
            )
        assert response.status_code == 200
        assert response.json()["metadata"]["tool_activity"] == [
            {
                "seq": 2,
                "type": "subagent.event",
                "data": {
                    **child,
                    "description": "internal task prompt",
                    "start_seq": 1,
                    "trace": "[start] internal task prompt\n[tool] read_file\n",
                    "events": [],
                    "event": "tool.start",
                    "data": {"name": "read_file"},
                },
            },
            {
                "seq": 3,
                "type": "job.progress",
                "data": {
                    "tool_call_id": "shell",
                    "id": "job",
                    "status": "running",
                    "lines_read": 5,
                    "output_tail": "x" * (8_000 - len("recent output")) + "recent output",
                    "events": [
                        {
                            "kind": "job",
                            "id": "job",
                            "status": "running",
                            "lines": 5,
                            "output_tail": "x" * (4_000 - len("recent output")) + "recent output",
                        }
                    ],
                },
            },
        ]
    finally:
        await runtime.close()


async def test_tool_activity_retains_unlinked_subagents_and_first_seen_order():
    bus = EventBus("session", retention=10)
    unlinked = {"task_call_id": None, "session_id": "review-child", "subagent": "review"}
    linked = {"task_call_id": "task", "session_id": "explore-child", "subagent": "explore"}
    await bus.publish("subagent.start", {**unlinked, "description": "background review"})
    await bus.publish("subagent.start", {**linked, "description": "Inspect parser"})
    await bus.publish(
        "subagent.event",
        {**unlinked, "event": "tool.start", "data": {"name": "read_file"}},
    )
    await bus.publish("subagent.end", {**unlinked, "status": "completed", "text": "done"})
    items = bus.tool_activity()
    assert [item["data"]["session_id"] for item in items] == ["review-child", "explore-child"]
    review = items[0]["data"]
    assert review["task_call_id"] is None
    assert review["description"] == "background review"
    assert review["start_seq"] == 1
    assert review["status"] == "completed"
    assert "[start] background review" in review["trace"]
    assert "[tool] read_file" in review["trace"]
    assert "[completed]" in review["trace"]


async def test_tool_activity_records_child_permission_and_question_trace():
    bus = EventBus("parent", retention=20)
    linked = {"task_call_id": "task", "session_id": "child", "subagent": "explore"}
    await bus.publish("subagent.start", {**linked, "description": "Inspect parser"})
    await bus.publish(
        "permission.request",
        {
            **linked,
            "request_id": "perm-1",
            "tool_call_id": "call",
            "tool": "bash",
            "kind": "bash",
            "preview": "pytest  -q",
            "choices": ["once", "deny"],
        },
    )
    await bus.publish(
        "permission.resolved",
        {**linked, "request_id": "perm-1", "decision": "once"},
    )
    await bus.publish(
        "question.request",
        {
            **linked,
            "request_id": "qst-1",
            "header": "Confirm",
            "question": "Proceed?",
            "options": [],
            "multiple": False,
            "allow_custom": True,
        },
    )
    await bus.publish(
        "question.resolved",
        {**linked, "request_id": "qst-1", "reason": "answered"},
    )
    # Parent-owned requests do not get attributed to a child tool card.
    await bus.publish(
        "permission.request",
        {
            "request_id": "perm-parent",
            "session_id": "parent",
            "tool": "bash",
            "kind": "bash",
            "preview": "pytest -q",
            "choices": ["once", "deny"],
        },
    )
    items = bus.tool_activity()
    assert len(items) == 1
    assert items[0]["type"] == "question.resolved"
    data = items[0]["data"]
    assert data["task_call_id"] == "task"
    assert data["session_id"] == "child"
    assert data["start_seq"] == 1
    assert data["activity"] == "Working"
    assert "trace" in data
    trace = data["trace"]
    assert "[waiting] permission: bash · pytest -q" in trace
    assert "[resolved] permission · once" in trace
    assert "[waiting] question: Confirm · Proceed?" in trace
    assert "[resolved] question · answered" in trace
    notices = [event for event in data["events"] if event["kind"] == "notice"]
    assert [notice["tone"] for notice in notices] == ["warning", "info", "warning", "info"]
    assert "bash" in notices[0]["text"]
    assert "once" in notices[1]["text"]
    assert "Confirm" in notices[2]["text"]
    assert "answered" in notices[3]["text"]


async def test_tool_activity_snapshot_coalesces_structured_actor_events():
    bus = EventBus("session")
    child = {"task_call_id": "task", "session_id": "child", "subagent": "explore"}
    await bus.publish("subagent.start", {**child, "description": "Inspect parser"})
    await bus.publish(
        "subagent.event",
        {**child, "event": "message.start", "data": {"message_id": "m1", "role": "assistant"}},
    )
    await bus.publish(
        "subagent.event",
        {**child, "event": "message.delta", "data": {"message_id": "m1", "text": "Report"}},
    )
    await bus.publish(
        "subagent.event",
        {
            **child,
            "event": "tool.start",
            "data": {
                "tool_call_id": "c1",
                "name": "read_file",
                "arguments_summary": "src/state.ts",
            },
        },
    )
    await bus.publish(
        "subagent.event",
        {
            **child,
            "event": "tool.end",
            "data": {
                "tool_call_id": "c1",
                "name": "read_file",
                "status": "ok",
                "output": '{"a":1}',
                "duration_ms": 12,
            },
        },
    )
    await bus.publish(
        "subagent.event",
        {**child, "event": "message.end", "data": {"message_id": "m1"}},
    )
    snap = next(item for item in bus.tool_activity() if item["data"]["session_id"] == "child")[
        "data"
    ]
    assert snap["events"] == [
        {"kind": "message", "id": "m1", "text": "Report", "done": True},
        {
            "kind": "tool",
            "id": "c1",
            "name": "read_file",
            "summary": "src/state.ts",
            "status": "ok",
            "output": '{"a":1}',
            "duration_ms": 12.0,
        },
    ]


async def test_tool_activity_snapshot_resets_retried_message_and_bounds_events():
    bus = EventBus("session")
    child = {"task_call_id": "task", "session_id": "child", "subagent": "review"}
    await bus.publish(
        "subagent.event",
        {**child, "event": "message.start", "data": {"message_id": "m1", "role": "assistant"}},
    )
    await bus.publish(
        "subagent.event",
        {**child, "event": "message.delta", "data": {"message_id": "m1", "text": "old"}},
    )
    await bus.publish(
        "subagent.event",
        {**child, "event": "message.reset", "data": {"message_id": "m1"}},
    )
    await bus.publish(
        "subagent.event",
        {**child, "event": "message.delta", "data": {"message_id": "m1", "text": "new" * 10_000}},
    )
    snap = next(item for item in bus.tool_activity() if item["data"]["session_id"] == "child")[
        "data"
    ]
    message = next(event for event in snap["events"] if event["kind"] == "message")
    assert message["text"].startswith("new")
    assert len(message["text"]) == 12_000
    assert message["done"] is False


async def test_tool_activity_snapshot_keeps_messages_ahead_of_tool_events():
    bus = EventBus("session")
    child = {"task_call_id": "task", "session_id": "child", "subagent": "review"}
    for index in range(3):
        message_id = f"m{index}"
        await bus.publish(
            "subagent.event",
            {
                **child,
                "event": "message.start",
                "data": {"message_id": message_id, "role": "assistant"},
            },
        )
        await bus.publish(
            "subagent.event",
            {
                **child,
                "event": "message.delta",
                "data": {"message_id": message_id, "text": f"report {index}"},
            },
        )
        await bus.publish(
            "subagent.event",
            {
                **child,
                "event": "message.end",
                "data": {"message_id": message_id},
            },
        )
    for index in range(100):
        await bus.publish(
            "subagent.event",
            {
                **child,
                "event": "tool.end",
                "data": {
                    "tool_call_id": f"t{index}",
                    "name": "grep",
                    "status": "ok",
                },
            },
        )
    await bus.publish(
        "subagent.event",
        {
            **child,
            "event": "tool.start",
            "data": {
                "tool_call_id": "active",
                "name": "read_file",
                "arguments_summary": "README.md",
            },
        },
    )
    snap = next(item for item in bus.tool_activity() if item["data"]["session_id"] == "child")[
        "data"
    ]
    assert len(snap["events"]) <= 80
    messages = [event for event in snap["events"] if event["kind"] == "message"]
    assert [event["id"] for event in messages] == ["m0", "m1", "m2"]
    assert any(event["id"] == "active" and event["status"] == "running" for event in snap["events"])
    assert any(event["id"] == "t99" for event in snap["events"])
    assert not any(event["id"] == "t0" for event in snap["events"])


async def test_tool_activity_snapshot_keeps_active_tools_before_many_messages():
    bus = EventBus("session")
    child = {"task_call_id": "task", "session_id": "child", "subagent": "review"}
    await bus.publish(
        "subagent.event",
        {
            **child,
            "event": "tool.start",
            "data": {
                "tool_call_id": "active",
                "name": "bash",
                "arguments_summary": "pytest",
            },
        },
    )
    for index in range(80):
        await bus.publish(
            "subagent.event",
            {
                **child,
                "event": "message.start",
                "data": {"message_id": f"m{index}", "role": "assistant"},
            },
        )
    snap = next(item for item in bus.tool_activity() if item["data"]["session_id"] == "child")[
        "data"
    ]
    assert len(snap["events"]) <= 80
    assert any(
        event["kind"] == "tool" and event["id"] == "active" and event["status"] == "running"
        for event in snap["events"]
    )
    assert any(event["kind"] == "message" and event["id"] == "m79" for event in snap["events"])


async def test_tool_activity_snapshot_bounds_long_subagent_report_with_flag():
    bus = EventBus("session")
    child = {"task_call_id": "task", "session_id": "child", "subagent": "review"}
    await bus.publish(
        "subagent.end",
        {**child, "status": "completed", "text": "x" * 32_010},
    )
    long_snap = next(item for item in bus.tool_activity() if item["data"]["session_id"] == "child")[
        "data"
    ]
    assert len(long_snap["text"]) == 32_000
    assert long_snap["text_truncated"] is True

    short = {"task_call_id": "task2", "session_id": "short-child", "subagent": "explore"}
    await bus.publish("subagent.end", {**short, "status": "completed", "text": "short"})
    short_snap = next(
        item for item in bus.tool_activity() if item["data"]["session_id"] == "short-child"
    )["data"]
    assert short_snap["text"] == "short"
    assert short_snap["text_truncated"] is False

    marked = {"task_call_id": "task3", "session_id": "marked-child", "subagent": "explore"}
    await bus.publish(
        "subagent.end",
        {**marked, "status": "completed", "text": "cut", "text_truncated": True},
    )
    marked_snap = next(
        item for item in bus.tool_activity() if item["data"]["session_id"] == "marked-child"
    )["data"]
    assert marked_snap["text"] == "cut"
    assert marked_snap["text_truncated"] is True


async def test_job_snapshot_carries_bounded_events_and_command():
    bus = EventBus("session")
    await bus.publish(
        "job.started",
        {
            "tool_call_id": "shell",
            "id": "job",
            "command": "pytest -q",
            "status": "running",
            "lines_read": 0,
        },
    )
    await bus.publish(
        "job.completed",
        {
            "tool_call_id": "shell",
            "id": "job",
            "command": "pytest -q",
            "status": "completed",
            "lines_read": 3,
            "returncode": 0,
            "output_tail": "ok",
        },
    )
    snap = next(item for item in bus.tool_activity() if item["type"] == "job.completed")["data"]
    assert snap["command"] == "pytest -q"
    assert snap["events"][0]["kind"] == "job"
    assert snap["events"][0]["output_tail"].endswith("ok")


async def test_tool_activity_snapshot_records_diff_and_notices_and_prunes():
    bus = EventBus("session")
    child = {"task_call_id": "task", "session_id": "child", "subagent": "review"}
    await bus.publish(
        "subagent.event",
        {**child, "event": "message.start", "data": {"message_id": "m1", "role": "assistant"}},
    )
    await bus.publish(
        "subagent.event",
        {**child, "event": "message.delta", "data": {"message_id": "m1", "text": "Report"}},
    )
    await bus.publish(
        "subagent.event",
        {
            **child,
            "event": "tool.start",
            "data": {"tool_call_id": "running", "name": "bash", "arguments_summary": "pytest"},
        },
    )
    await bus.publish(
        "subagent.event",
        {**child, "event": "diff", "data": {"path": "src/a.ts", "patch": "--- a\n+++ b\n"}},
    )
    await bus.publish(
        "subagent.event",
        {**child, "event": "error", "data": {"code": "provider_error", "message": "boom"}},
    )
    await bus.publish(
        "subagent.event",
        {**child, "event": "budget.extended", "data": {"new_limit": 100, "steps": 51}},
    )
    mid = next(item for item in bus.tool_activity() if item["data"]["session_id"] == "child")[
        "data"
    ]
    assert any(
        event.get("kind") == "diff" and event["path"] == "src/a.ts" for event in mid["events"]
    )
    assert any(
        event.get("kind") == "notice" and event["tone"] == "error" and event["text"] == "boom"
        for event in mid["events"]
    )
    assert any(
        event.get("kind") == "notice" and event["tone"] == "warning" and "100" in event["text"]
        for event in mid["events"]
    )
    for index in range(90):
        await bus.publish(
            "subagent.event",
            {
                **child,
                "event": "error",
                "data": {"code": "provider_error", "message": f"error {index}"},
            },
        )
    snap = next(item for item in bus.tool_activity() if item["data"]["session_id"] == "child")[
        "data"
    ]
    assert len(snap["events"]) <= 80
    assert any(
        event["kind"] == "message" and event["id"] == "m1" and event["text"] == "Report"
        for event in snap["events"]
    )
    assert any(
        event["kind"] == "tool" and event["id"] == "running" and event["status"] == "running"
        for event in snap["events"]
    )
    assert snap["events"][0]["kind"] == "message"
    assert "[error] boom" in snap["trace"]
    # Bounded strings.
    await bus.publish(
        "subagent.event",
        {**child, "event": "diff", "data": {"path": "big.txt", "patch": "x" * 20_000}},
    )
    await bus.publish(
        "subagent.event",
        {**child, "event": "error", "data": {"message": "y" * 5_000}},
    )
    snap = next(item for item in bus.tool_activity() if item["data"]["session_id"] == "child")[
        "data"
    ]
    big_diff = next(event for event in snap["events"] if event.get("path") == "big.txt")
    assert len(big_diff["patch"]) == 12_000
    assert len(snap["events"]) <= 80


async def test_tool_activity_queued_subagent_trace_precedes_start():
    bus = EventBus("session", retention=10)
    child = {"task_call_id": "task", "session_id": "child", "subagent": "review"}
    await bus.publish("subagent.queued", {**child, "description": "Audit core"})
    queued = bus.tool_activity()[0]
    assert queued["type"] == "subagent.queued"
    assert queued["data"]["trace"] == "[queued] Audit core\n"
    assert queued["data"]["description"] == "Audit core"
    assert queued["data"]["start_seq"] == 1

    await bus.publish("subagent.start", {**child, "description": "Audit core"})
    started = bus.tool_activity()[0]
    assert started["type"] == "subagent.start"
    assert started["data"]["trace"] == "[queued] Audit core\n[start] Audit core\n"
    assert started["data"]["start_seq"] == 1

    await bus.publish(
        "subagent.event",
        {**child, "event": "tool.start", "data": {"name": "read_file"}},
    )
    await bus.publish("subagent.end", {**child, "status": "completed", "text": "ok"})
    done = bus.tool_activity()[0]["data"]
    assert done["trace"].startswith("[queued] Audit core\n[start] Audit core\n[tool] read_file")
    assert done["status"] == "completed"


async def test_subagent_tool_activity_trace_is_bounded():
    bus = EventBus("session", retention=10)
    child = {"task_call_id": "task", "session_id": "child", "subagent": "explore"}
    await bus.publish("subagent.start", {**child, "description": "Inspect"})
    await bus.publish(
        "subagent.event",
        {
            **child,
            "event": "tool.progress",
            "data": {"tool_call_id": "call", "chunk": "x" * 20_000 + "tail"},
        },
    )
    trace = bus.tool_activity()[0]["data"]["trace"]
    assert len(trace) <= 8_000
    assert trace.endswith("tail")
    assert "[earlier activity omitted]" in trace


async def test_question_events_and_snapshots_are_redacted():
    bus = EventBus("parent", retention=20)
    child = {"task_call_id": "task", "session_id": "child", "subagent": "explore"}
    secret = "sk-" + "a" * 24
    await bus.publish("subagent.start", {**child, "description": "Inspect parser"})
    envelope = await bus.publish(
        "question.request",
        {
            **child,
            "request_id": "qst-1",
            "header": f"Confirm {secret}",
            "question": f"Proceed with api_key={secret}?",
            "options": [],
            "multiple": False,
            "allow_custom": True,
        },
    )
    assert secret not in envelope.data["header"]
    assert secret not in envelope.data["question"]
    assert "[REDACTED]" in envelope.data["header"]
    assert "[REDACTED]" in envelope.data["question"]
    snap = next(item for item in bus.tool_activity() if item["data"]["session_id"] == "child")[
        "data"
    ]
    assert secret not in snap["trace"]
    assert secret not in str(snap["events"])
    assert "[REDACTED]" in snap["trace"]

    resolved = await bus.publish(
        "question.resolved",
        {"request_id": "qst-1", "reason": f"password={secret}"},
    )
    assert secret not in resolved.data["reason"]
    assert "[REDACTED]" in resolved.data["reason"]


async def test_tool_activity_subagent_end_settles_structured_events():
    bus = EventBus("session")
    child = {"task_call_id": "task", "session_id": "child", "subagent": "explore"}
    await bus.publish("subagent.start", {**child, "description": "Inspect"})
    await bus.publish(
        "subagent.event",
        {**child, "event": "message.start", "data": {"message_id": "m1", "role": "assistant"}},
    )
    await bus.publish(
        "subagent.event",
        {**child, "event": "message.delta", "data": {"message_id": "m1", "text": "partial"}},
    )
    await bus.publish(
        "subagent.event",
        {
            **child,
            "event": "tool.start",
            "data": {"tool_call_id": "t1", "name": "bash", "arguments_summary": "pytest"},
        },
    )
    await bus.publish(
        "subagent.event",
        {
            **child,
            "event": "job.started",
            "data": {"id": "j1", "tool_call_id": "shell", "status": "running", "lines_read": 1},
        },
    )
    await bus.publish("subagent.end", {**child, "status": "error", "error": "boom"})
    snap = next(item for item in bus.tool_activity() if item["data"]["session_id"] == "child")[
        "data"
    ]
    message = next(event for event in snap["events"] if event["kind"] == "message")
    tool = next(event for event in snap["events"] if event["kind"] == "tool")
    job = next(event for event in snap["events"] if event["kind"] == "job")
    assert message["done"] is True
    assert tool["status"] == "error"
    assert job["status"] == "failed"

    cancelled = {"task_call_id": "task2", "session_id": "child-cancel", "subagent": "review"}
    await bus.publish("subagent.start", {**cancelled, "description": "Inspect"})
    await bus.publish(
        "subagent.event",
        {**cancelled, "event": "message.start", "data": {"message_id": "m2", "role": "assistant"}},
    )
    await bus.publish(
        "subagent.event",
        {
            **cancelled,
            "event": "tool.start",
            "data": {"tool_call_id": "t2", "name": "grep", "arguments_summary": "TODO"},
        },
    )
    await bus.publish(
        "subagent.event",
        {
            **cancelled,
            "event": "job.started",
            "data": {"id": "j2", "tool_call_id": "shell2", "status": "running", "lines_read": 2},
        },
    )
    await bus.publish("subagent.end", {**cancelled, "status": "cancelled"})
    snap = next(
        item for item in bus.tool_activity() if item["data"]["session_id"] == "child-cancel"
    )["data"]
    message = next(event for event in snap["events"] if event["kind"] == "message")
    tool = next(event for event in snap["events"] if event["kind"] == "tool")
    job = next(event for event in snap["events"] if event["kind"] == "job")
    assert message["done"] is True
    assert tool["status"] == "cancelled"
    assert job["status"] == "cancelled"


@pytest.mark.asyncio
async def test_protocol_mismatch_rejected_before_session_creation(config, store, sample_repo):
    runtime = await make_runtime(config, store, sample_repo)
    app = create_app(config, runtime=runtime, token="test-token")
    try:
        async with httpx.AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            headers = {"Authorization": "Bearer test-token", "X-Siwah-Protocol": "99.0"}
            response = await client.post(
                "/v1/sessions", headers=headers, json={"cwd": str(sample_repo)}
            )
            assert response.status_code == 409
            assert response.json()["error"]["code"] == "protocol_mismatch"
            assert store.list_sessions() == []
            headers["X-Siwah-Protocol"] = "0.1"
            assert (await client.get("/v1/meta", headers=headers)).status_code == 200
    finally:
        await runtime.close()


@pytest.mark.asyncio
async def test_workspace_mutations_rejected_while_another_session_runs(
    config, store: Store, sample_repo: Path, monkeypatch
):
    runtime = await make_runtime(config, store, sample_repo)
    source = runtime.create_session(cwd=str(sample_repo), model="mock/model-a")
    other = runtime.create_session(cwd=str(sample_repo), model="mock/model-a")
    entered = asyncio.Event()
    release = asyncio.Event()

    async def waiting_run(*_args, **_kwargs):
        entered.set()
        await release.wait()

    monkeypatch.setattr(runtime.loop, "run", waiting_run)
    runtime.start_run(other, "Keep working")
    await entered.wait()
    app = create_app(config, runtime=runtime, token="test-token")
    try:
        async with httpx.AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            headers = {"Authorization": "Bearer test-token"}
            base = f"/v1/sessions/{source.id}"
            before_sessions = store.session_ids()
            for endpoint, body in [
                ("/checkpoints", {"label": "must not snapshot a changing workspace"}),
                ("/rewind", {"checkpoint_id": "missing", "confirm": True}),
                ("/fork", {"checkpoint_id": "missing"}),
                ("/shell", {"command": "echo forbidden > marker.txt", "approved": True}),
                ("/compact", {}),
            ]:
                response = await client.post(base + endpoint, headers=headers, json=body)
                assert response.status_code == 409, (endpoint, response.text)
                assert response.json()["error"]["code"] == "session_busy"
            assert not (sample_repo / "marker.txt").exists()
            assert store.list_checkpoints(source.id) == []
            assert store.session_ids() == before_sessions
            assert store.get_session(source.id).metadata == {}  # type: ignore[union-attr]
    finally:
        release.set()
        await runtime.close()


@pytest.mark.asyncio
async def test_manual_compaction_reserves_session_and_preserves_prior_summary(
    config, store: Store, sample_repo: Path, monkeypatch
):
    config.roles.fast = "mock/model-a"
    runtime = await make_runtime(config, store, sample_repo)
    session = runtime.create_session(cwd=str(sample_repo), model="mock/model-a")
    store.append_message(session.id, Message(role="user", content="Keep the original goal"))
    store.set_context_summary(session.id, "Prior decision: retain the compatibility API", 1)
    store.append_message(session.id, Message(role="user", content="Now add a regression test"))
    entered = asyncio.Event()
    release = asyncio.Event()
    prompts = []

    async def slow_summary(_role, *, messages, **_kwargs):
        prompts.extend(messages)
        entered.set()
        await release.wait()
        return StreamOutcome(provider="mock", model="model-a", text="A compact summary")

    monkeypatch.setattr(runtime.router, "stream", slow_summary)
    compaction = asyncio.create_task(runtime.compact_session(session.id))
    try:
        await entered.wait()
        with pytest.raises(RuntimeError, match="busy|active|operation"):
            runtime.start_run(session, "This message must not disappear")
        release.set()
        await compaction
        assert "Prior decision: retain the compatibility API" in prompts[-1].content
        assert len(store.get_messages(session.id)) == 2
    finally:
        release.set()
        await compaction
        await runtime.close()


@pytest.mark.asyncio
async def test_direct_shell_uses_configured_sandbox(config, store, sample_repo, monkeypatch):
    config.sandbox.enabled = True
    runtime = await make_runtime(config, store, sample_repo)
    session = runtime.create_session(cwd=str(sample_repo), model="mock/model-a")
    calls = []

    async def fake_shell(self, command, *, timeout_s=120.0, env_extra=None):
        calls.append((self.cwd, command, timeout_s))
        return SandboxResult(True, "isolated shell", 0, "mock")

    monkeypatch.setattr(Sandbox, "shell", fake_shell)
    try:
        result = await runtime.run_shell(session.id, "echo sandbox-check", approved=True)
        assert result["output"] == "isolated shell"
        assert calls == [(sample_repo.resolve(), "echo sandbox-check", 120.0)]
    finally:
        await runtime.close()


@pytest.mark.asyncio
async def test_context_meter_does_not_add_cached_tokens_twice(
    config, store, sample_repo, monkeypatch
):
    runtime = await make_runtime(config, store, sample_repo)
    session = runtime.create_session(cwd=str(sample_repo), model="mock/model-a")
    monkeypatch.setattr(runtime, "_context_window", lambda _model: 2000)
    store.record_usage(
        session_id=session.id,
        step_id="step-1",
        provider="mock",
        model=session.model,
        usage=Usage(input_tokens=1000, cache_read_tokens=800),
    )
    try:
        usage = runtime.usage(session)
        assert usage["context_tokens"] == 1000
        assert usage["context_percent"] == 50
    finally:
        await runtime.close()


@pytest.mark.asyncio
async def test_permission_decision_must_match_request_session(config, store, sample_repo):
    runtime = await make_runtime(config, store, sample_repo)
    first = runtime.create_session(cwd=str(sample_repo), model="mock/model-a")
    second = runtime.create_session(cwd=str(sample_repo), model="mock/model-a")
    request = PermissionRequest(tool="bash", kind="bash", preview="$ test")
    waiter = asyncio.create_task(
        runtime._resolve_permission(request, "perm_test", session_id=first.id)
    )
    await asyncio.sleep(0)
    app = create_app(config, runtime=runtime, token="test-token")
    try:
        async with httpx.AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            headers = {"Authorization": "Bearer test-token"}
            wrong = await client.post(
                f"/v1/sessions/{second.id}/permissions/perm_test",
                headers=headers,
                json={"decision": "once"},
            )
            assert wrong.status_code == 404
            assert not waiter.done()
            correct = await client.post(
                f"/v1/sessions/{first.id}/permissions/perm_test",
                headers=headers,
                json={"decision": "deny"},
            )
            assert correct.status_code == 200
            assert (await waiter).decision == "deny"
    finally:
        waiter.cancel()
        await asyncio.gather(waiter, return_exceptions=True)
        await runtime.close()

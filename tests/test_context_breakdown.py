from __future__ import annotations

import base64
import struct

import httpx
import pytest

from siwah.core.types import Message, MessageAttachment, ToolCall, Usage
from siwah.server.app import create_app
from siwah.server.runtime import DaemonRuntime


@pytest.mark.asyncio
async def test_context_breakdown_endpoint(config, store, sample_repo):
    session = store.create_session(cwd=str(sample_repo), model="mock/model", title="context")
    store.append_message(session.id, Message(role="user", content="Explain the context window."))
    store.append_message(
        session.id, Message(role="assistant", content="The window is split into sections.")
    )
    runtime = DaemonRuntime(config, store=store)
    try:
        breakdown = runtime.context_breakdown(store.get_session(session.id))
        assert [section["name"] for section in breakdown["sections"]] == [
            "system",
            "instructions",
            "memory",
            "skills",
            "tools",
            "messages",
        ]
        assert breakdown["total"] == sum(section["tokens"] for section in breakdown["sections"])
        assert breakdown["total"] > 0
        messages = next(item for item in breakdown["sections"] if item["name"] == "messages")
        assert messages["tokens"] > 0
        assert "2 messages" in messages["detail"]

        app = create_app(runtime.config, runtime=runtime, token="test-token")
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(
                f"/v1/sessions/{session.id}/context",
                headers={"Authorization": "Bearer test-token"},
            )
            missing = await client.get(
                "/v1/sessions/missing/context",
                headers={"Authorization": "Bearer test-token"},
            )
        assert response.status_code == 200
        payload = response.json()
        assert payload["total"] == breakdown["total"]
        assert payload["sections"][0]["name"] == "system"
        assert missing.status_code == 404
    finally:
        await runtime.close()


@pytest.mark.asyncio
async def test_context_breakdown_uses_pinned_prompt_observability(
    config, store, sample_repo, monkeypatch
):
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a", title="observed")
    store.append_message(session.id, Message(role="user", content="Inspect the context."))
    recorded_sections = [
        {"name": "language", "source": "core", "chars": 10, "tokens": 7},
        {"name": "core.identity", "source": "core", "chars": 20, "tokens": 101},
        {"name": "workspace", "source": "session", "chars": 30, "tokens": 11},
        {"name": "plan_mode", "source": "core", "chars": 40, "tokens": 13},
        {"name": "edit_format", "source": "core", "chars": 50, "tokens": 17},
        {"name": "instructions.user", "source": "harness", "chars": 60, "tokens": 23},
        {"name": "instructions.project", "source": "project", "chars": 70, "tokens": 29},
        {"name": "rules", "source": "harness", "chars": 80, "tokens": 31},
        {"name": "append_system", "source": "harness", "chars": 90, "tokens": 37},
        {"name": "memory", "source": "memory", "chars": 100, "tokens": 41},
        {"name": "profile", "source": "profile", "chars": 110, "tokens": 43},
        {"name": "lessons", "source": "lessons", "chars": 120, "tokens": 47},
        {"name": "mcp", "source": "mcp", "chars": 130, "tokens": 53},
        {"name": "model_overlay", "source": "profile", "chars": 140, "tokens": 59},
        {"name": "skills", "source": "skills", "chars": 150, "tokens": 61},
        {"name": "tool_guidance", "source": "harness", "chars": 160, "tokens": 67},
    ]
    store.update_session(
        session.id,
        metadata={
            "prompt_observability": {
                "prompt_key": '["mock/model-a", "build", null, false, false]',
                "prompt_hash": "a" * 64,
                "mode": "build",
                "sections": recorded_sections,
                "tool_names": ["alpha_tool", "beta_tool"],
                "tool_tokens": 1234,
                "tool_count": 2,
            }
        },
    )

    def fail_rebuild(*_args, **_kwargs):
        raise AssertionError("recorded prompt observability must not rebuild from the workspace")

    monkeypatch.setattr("siwah.harness.prompt.build_system_prompt", fail_rebuild)
    monkeypatch.setattr("siwah.tools.runtime.default_tools", fail_rebuild)
    runtime = DaemonRuntime(config, store=store)
    try:
        breakdown = runtime.context_breakdown(store.get_session(session.id))
    finally:
        await runtime.close()

    sections = {item["name"]: item for item in breakdown["sections"]}
    assert sections["system"]["tokens"] == 7 + 101 + 11 + 13 + 17
    assert sections["instructions"]["tokens"] == 23 + 29 + 31 + 37
    assert sections["memory"]["tokens"] == 41 + 43 + 47 + 53 + 59
    assert sections["skills"]["tokens"] == 61 + 67
    assert sections["tools"]["tokens"] == 1234
    assert "alpha_tool" in sections["tools"]["detail"]
    assert "beta_tool" in sections["tools"]["detail"]
    assert "2" in sections["tools"]["detail"]
    assert [item["name"] for item in breakdown["sections"]] == [
        "system",
        "instructions",
        "memory",
        "skills",
        "tools",
        "messages",
    ]
    assert set(breakdown) == {
        "sections",
        "total",
        "context_window",
        "context_percent",
        "provider_input_tokens",
        "cache_read_tokens",
        "cache_write_tokens",
        "cache_hit_percent",
        "uncached_input_tokens",
        "cost",
        "allowance",
    }
    assert breakdown["total"] == sum(item["tokens"] for item in breakdown["sections"])
    assert sections["system"]["detail"] == "base template, language lock, plan mode"
    assert sections["instructions"]["detail"] == "AGENTS.md, append prompt, sticky rules"
    assert sections["memory"]["detail"] == "memory, profile, lessons, model overlay, MCP"
    assert sections["skills"]["detail"] == "skill index and tool guidance"


@pytest.mark.asyncio
async def test_context_breakdown_and_usage_report_cost_meter_fields(
    config, store, sample_repo, monkeypatch
):
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a", title="usage")
    header = (
        b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + struct.pack(">II", 1264, 805) + b"\x00" * 4
    )
    attachment = MessageAttachment(
        mime="image/png",
        data=base64.b64encode(header).decode(),
        name="shot.png",
    )
    store.append_message(
        session.id,
        Message(role="user", content="Check the screenshot", attachments=[attachment]),
    )
    store.append_message(
        session.id,
        Message(
            role="assistant",
            content="I will inspect the files.",
            tool_calls=[
                ToolCall(
                    id="call_1",
                    name="bash",
                    arguments={"command": "sed -n '1,200p' big.html"},
                )
            ],
        ),
    )
    store.append_message(
        session.id,
        Message(role="tool", content="x" * 4000, tool_call_id="call_1"),
    )
    store.record_usage(
        session_id=session.id,
        step_id="step_1",
        provider="mock",
        model="model-a",
        usage=Usage(input_tokens=1000, output_tokens=100, cache_read_tokens=800),
    )
    runtime = DaemonRuntime(config, store=store)
    try:
        monkeypatch.setattr(runtime, "_context_window", lambda _model: 1_000_000)
        breakdown = runtime.context_breakdown(store.get_session(session.id))
        names = [section["name"] for section in breakdown["sections"]]
        assert "tool calls" in names
        assert "tool results" in names
        assert "images" in names
        assert breakdown["cache_hit_percent"] == 80.0
        assert breakdown["uncached_input_tokens"] == 200
        assert breakdown["context_window"] == 1_000_000
        assert breakdown["total"] == sum(section["tokens"] for section in breakdown["sections"])
        usage = runtime.usage(store.get_session(session.id))
        assert usage["cache_hit_percent"] == 80.0
        assert usage["uncached_input_tokens"] == 200
        assert usage["avg_input_tokens"] == 1000.0
    finally:
        await runtime.close()

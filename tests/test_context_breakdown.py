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

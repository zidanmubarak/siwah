from __future__ import annotations

import httpx
import pytest

from siwah.core.types import Message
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

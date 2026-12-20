from __future__ import annotations

import httpx
import pytest

from siwah.config import Config
from siwah.server.app import create_app
from siwah.server.event_schema import EVENT_EXAMPLES


@pytest.mark.asyncio
async def test_event_schema_returns_examples_for_every_event_type():
    app = create_app(Config(), token="test-token")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get(
            "/v1/events/schema", headers={"Authorization": "Bearer test-token"}
        )

    assert response.status_code == 200
    events = response.json()["events"]
    assert len(events) == len(EVENT_EXAMPLES)
    assert {item["type"] for item in events} == set(EVENT_EXAMPLES)
    assert all(item["data"] for item in events)
    assert {"tool.progress", "evolution.event", "job.progress", "steering.applied"} <= {
        item["type"] for item in events
    }

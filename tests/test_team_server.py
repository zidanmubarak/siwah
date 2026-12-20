from __future__ import annotations

import httpx
import pytest

from siwah.config import Config
from siwah.core import team as team_store
from siwah.core.storage import Store
from siwah.server.app import create_app
from siwah.server.runtime import DaemonRuntime


@pytest.mark.asyncio
async def test_session_team_endpoint_returns_board(tmp_path, monkeypatch):
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path / "home"))
    runtime = DaemonRuntime(Config(), store=Store(tmp_path / "state.db"))
    session = runtime.store.create_session(cwd=str(tmp_path), model="mock/model", title="lead")
    team_store.create_task(session.id, title="Investigate", owner="alice")
    team_store.register_member(
        session.id, name="alice", session_id="ses_child", role="explore", task_id="t1"
    )
    team_store.send_message(
        session.id, sender_id=session.id, sender_name="lead", recipient="alice", text="hello"
    )
    app = create_app(runtime.config, runtime=runtime, token="test-token")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get(
            f"/v1/sessions/{session.id}/team",
            headers={"Authorization": "Bearer test-token"},
        )
        missing = await client.get(
            "/v1/sessions/missing/team",
            headers={"Authorization": "Bearer test-token"},
        )
    assert response.status_code == 200
    payload = response.json()
    assert payload["team_id"] == session.id
    assert payload["tasks"][0]["title"] == "Investigate"
    assert payload["members"][0]["name"] == "alice"
    assert payload["messages"][0]["text"] == "hello"
    assert missing.status_code == 404

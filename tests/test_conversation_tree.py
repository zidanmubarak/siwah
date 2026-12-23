from __future__ import annotations

import httpx
import pytest

from siwah.core.types import Message
from siwah.server.app import create_app
from siwah.server.runtime import DaemonRuntime


@pytest.mark.asyncio
async def test_fork_records_branch_lineage_and_summary_endpoint(config, store, sample_repo):
    root = store.create_session(cwd=str(sample_repo), model="mock/model", title="root task")
    store.append_message(root.id, Message(role="user", content="Fix the parser bug."))
    store.append_message(root.id, Message(role="assistant", content="I will update parser.py."))
    store.append_message(root.id, Message(role="user", content="Add a regression test."))
    root = store.get_session(root.id)

    branch = store.fork_session(root.id)
    assert branch.metadata["forked_from"] == root.id
    assert branch.metadata["branch_root"] == root.id
    assert branch.metadata["fork_point_seq"] == store.max_message_seq(root.id)
    assert branch.id in {item.id for item in store.list_sessions(limit=20)}

    grandchild = store.fork_session(branch.id)
    assert grandchild.metadata["forked_from"] == branch.id
    assert grandchild.metadata["branch_root"] == root.id

    runtime = DaemonRuntime(config, store=store)
    try:
        summary = runtime.branch_summary(branch)
        assert summary["forked_from"] == root.id
        assert summary["branch_root"] == root.id
        assert summary["messages"] == 3
        assert "# Branch summary:" in summary["summary"]
        assert f"forked from: `{root.id}`" in summary["summary"]
        assert "Fix the parser bug." in summary["summary"]

        app = create_app(runtime.config, runtime=runtime, token="test-token")
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(
                f"/v1/sessions/{branch.id}/summary",
                headers={"Authorization": "Bearer test-token"},
            )
            missing = await client.get(
                "/v1/sessions/missing/summary",
                headers={"Authorization": "Bearer test-token"},
            )
        assert response.status_code == 200
        payload = response.json()
        assert payload["session_id"] == branch.id
        assert payload["forked_from"] == root.id
        assert payload["tokens"] > 0
        assert "Fix the parser bug." in payload["summary"]
        assert missing.status_code == 404
    finally:
        await runtime.close()

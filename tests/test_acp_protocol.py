from __future__ import annotations

import asyncio

import pytest

from siwah.acp import AcpServer, _prompt_parts
from siwah.core.loop import RunResult
from siwah.core.types import Message, MessageAttachment
from siwah.permissions.policy import PermissionRequest


@pytest.mark.asyncio
async def test_acp_initialize_advertises_editor_capabilities(config, store):
    server = AcpServer(config, store)
    response = await server.handle(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
    )
    assert response is not None
    capabilities = response["result"]["agentCapabilities"]
    assert capabilities["loadSession"] is True
    assert capabilities["promptCapabilities"]["image"] is True
    assert capabilities["promptCapabilities"]["embeddedContext"] is True


@pytest.mark.asyncio
async def test_acp_session_load_replays_messages(config, store, sample_repo):
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    store.append_message(session.id, Message(role="user", content="hello"))
    store.append_message(session.id, Message(role="assistant", content="hi there"))
    writes: list[dict] = []
    server = AcpServer(config, store, write=writes.append)
    await server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    response = await server.handle(
        {"jsonrpc": "2.0", "id": 2, "method": "session/load", "params": {"sessionId": session.id}}
    )
    assert response is not None
    assert response["result"] == {}
    updates = [
        item["params"]["update"] for item in writes if item.get("method") == "session/update"
    ]
    assert [update["sessionUpdate"] for update in updates] == [
        "user_message_chunk",
        "agent_message_chunk",
    ]
    assert updates[0]["content"]["text"] == "hello"


def test_acp_prompt_parts_support_text_resources_and_images():
    text, attachments = _prompt_parts(
        [
            {"type": "text", "text": "review this"},
            {"type": "resource_link", "name": "Spec", "uri": "file:///spec.md"},
            {"type": "resource", "resource": {"text": "embedded body"}},
            {"type": "image", "mimeType": "image/png", "data": "YWJj"},
        ]
    )
    assert "review this" in text
    assert "[Spec](file:///spec.md)" in text
    assert "embedded body" in text
    assert attachments == [MessageAttachment(mime="image/png", data="YWJj")]


@pytest.mark.asyncio
async def test_acp_prompt_forwards_image_attachments(config, store, sample_repo):
    seen: dict[str, object] = {}

    async def runner(session, text, emit):
        seen["text"] = text
        return RunResult(session_id=session.id, text="ok")

    server = AcpServer(config, store, runner=runner)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    attachment = MessageAttachment(mime="image/png", data="YWJj")

    async def fake_run(session, text, emit, *, attachments=None):
        seen["attachments"] = attachments
        return RunResult(session_id=session.id, text="ok")

    server._run = fake_run  # type: ignore[method-assign]
    response = await server._prompt(session, "look", "req-1", attachments=[attachment])
    assert response is not None
    assert response["result"]["stopReason"] == "end_turn"
    assert seen["attachments"] == [attachment]


@pytest.mark.asyncio
async def test_acp_permission_rpc_maps_selected_option(config, store, sample_repo):
    server = AcpServer(config, store)
    server._client_connected = True
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    captured: dict[str, object] = {}

    async def client_request(method, params):
        captured["method"] = method
        captured["params"] = params
        return {"outcome": {"outcome": "selected", "optionId": "allow_once"}}

    server._client_request = client_request  # type: ignore[method-assign]
    request = PermissionRequest(tool="write_file", kind="write", preview="Write a.py", path="a.py")
    approval = await server._approve(request, "call-1", session.id)
    assert approval.decision == "once"
    assert captured["method"] == "session/request_permission"
    params = captured["params"]
    assert isinstance(params, dict)
    assert params["sessionId"] == session.id
    assert params["toolCall"]["toolCallId"] == "call-1"
    assert params["toolCall"]["kind"] == "edit"
    assert [option["optionId"] for option in params["options"]] == [
        "allow_once",
        "allow_always",
        "reject_once",
    ]


@pytest.mark.asyncio
async def test_acp_client_request_round_trip(config, store):
    writes: list[dict] = []
    server = AcpServer(config, store, write=writes.append)
    server._client_connected = True
    task = asyncio.create_task(server._client_request("fs/read_text_file", {"path": "a.py"}))
    await asyncio.sleep(0)
    request = writes[0]
    assert request["method"] == "fs/read_text_file"
    server._resolve_client_response(
        {"jsonrpc": "2.0", "id": request["id"], "result": {"content": "file body"}}
    )
    result = await task
    assert result == {"content": "file body"}

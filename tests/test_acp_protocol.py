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


@pytest.mark.asyncio
async def test_acp_fs_and_terminal_delegation(config, store, sample_repo):
    from siwah.config import AgentConfig, PermissionsConfig
    from siwah.permissions.policy import PermissionPolicy
    from siwah.tools.base import ToolContext
    from siwah.tools.fs import ReadFileTool, WriteFileTool
    from siwah.tools.runtime import BashTool

    server = AcpServer(config, store)
    await server.handle(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "clientCapabilities": {
                    "fs": {"readTextFile": True, "writeTextFile": True},
                    "terminal": True,
                }
            },
        }
    )
    assert server.supports_fs_read and server.supports_fs_write and server.supports_terminal
    calls: list[tuple[str, dict]] = []

    async def client_request(method, params, *, timeout=300.0):
        calls.append((method, params))
        if method == "fs/read_text_file":
            return {"content": "line one\nline two"}
        if method == "terminal/create":
            return {"terminalId": "term-1"}
        if method == "terminal/wait_for_exit":
            return {"exitCode": 0}
        if method == "terminal/output":
            return {"output": "remote output"}
        return {}

    server._client_request = client_request  # type: ignore[method-assign]
    content = await server.read_text_file("ses_1", "/repo/a.py", line=2, limit=10)
    assert content == "line one\nline two"
    await server.write_text_file("ses_1", "/repo/a.py", "new body")
    exit_code, output = await server.run_terminal("ses_1", "pytest -q", cwd="/repo")
    assert (exit_code, output) == (0, "remote output")
    assert calls[0][0] == "fs/read_text_file"
    assert calls[0][1]["line"] == 2
    assert calls[1][0] == "fs/write_text_file"
    assert calls[1][1]["content"] == "new body"
    assert [name for name, _ in calls].count("terminal/create") == 1
    assert calls[-1][0] == "terminal/release"

    workspace = sample_repo
    context = ToolContext(
        workspace=workspace,
        policy=PermissionPolicy(workspace, PermissionsConfig(mode="yolo")),
        session_id="ses_1",
        agent_config=AgentConfig(),
        backend=server,
    )
    read = await ReadFileTool().run(context, path="a.py")
    assert read.ok and "line one" in read.output
    write = await WriteFileTool().run(context, path="a.py", content="print('remote')\n")
    assert write.ok and write.data is not None and write.data.get("remote") is True
    bash = await BashTool().run(context, command="echo hi")
    assert bash.ok and "remote output" in bash.output
    assert bash.data is not None and bash.data["remote"] is True

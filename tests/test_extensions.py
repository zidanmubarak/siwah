from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from siwah.cli.main import app
from siwah.extensions import (
    ExtensionError,
    call_extension_tool,
    list_extension_tools,
    list_extensions,
)
from siwah.plugins import install_plugin

from .test_plugins import _make_plugin

SERVER = r"""
import json
import os
import sys
import time


def send(payload):
    sys.stdout.write(json.dumps(payload) + "\n")
    sys.stdout.flush()


for line in sys.stdin:
    request = json.loads(line)
    request_id = request.get("id")
    method = request.get("method")
    params = request.get("params") or {}
    if method == "initialize":
        send({
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {
                "name": "demo",
                "version": "0.2.0",
                "capabilities": list(params.get("capabilities") or []),
            },
        })
        continue
    if method == "tools/list":
        send({
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {
                "tools": [
                    {
                        "name": "echo",
                        "description": "Echo text",
                        "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}},
                    },
                    {"name": "env", "description": "Report selected environment"},
                    {"name": "fail", "description": "Return an error"},
                    {"name": "hang", "description": "Never reply"},
                ]
            },
        })
        continue
    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        if name == "echo":
            send({"jsonrpc": "2.0", "id": request_id, "result": {"echo": args.get("text")}})
        elif name == "env":
            send({
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {
                    "secret": os.environ.get("SIWAH_TEST_SECRET"),
                    "extension": os.environ.get("SIWAH_EXTENSION"),
                },
            })
        elif name == "fail":
            send({"jsonrpc": "2.0", "id": request_id, "error": {"code": -32000, "message": "nope"}})
        elif name == "hang":
            time.sleep(30)
        else:
            send({"jsonrpc": "2.0", "id": request_id, "result": {"unknown": name}})
        continue
    send({"jsonrpc": "2.0", "id": request_id, "error": {"code": -32601, "message": "unknown method"}})
"""


def _make_extension(tmp_path: Path, *, capabilities: list[str] | None = None) -> Path:
    source = _make_plugin(tmp_path / "source", name="demo")
    caps = ["tools.list", "tools.call"] if capabilities is None else capabilities
    (source / "extension.json").write_text(
        json.dumps(
            {
                "name": "demo",
                "version": "0.2.0",
                "description": "Demo extension",
                "command": [sys.executable, "server.py"],
                "capabilities": caps,
                "timeout_s": 5,
            }
        ),
        encoding="utf-8",
    )
    (source / "server.py").write_text(SERVER, encoding="utf-8")
    return source


@pytest.fixture
def installed_extension(tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path / "home"))
    return install_plugin(_make_extension(tmp_path)).path


def test_extension_cli_lists_tools_and_calls_with_filtered_env(
    tmp_path, installed_extension, monkeypatch
):
    monkeypatch.setenv("SIWAH_TEST_SECRET", "must-not-leak")
    entries = list_extensions()
    assert len(entries) == 1
    assert entries[0].name == "demo" and entries[0].error is None

    runner = CliRunner()
    listed = runner.invoke(app, ["extension", "list", "--json"])
    assert listed.exit_code == 0, listed.output
    rows = json.loads(listed.output)
    assert rows[0]["name"] == "demo"
    assert rows[0]["capabilities"] == ["tools.list", "tools.call"]
    assert rows[0]["valid"] is True

    tools = runner.invoke(app, ["extension", "tools", "demo", "--json"])
    assert tools.exit_code == 0, tools.output
    tool_rows = json.loads(tools.output)
    assert [row["name"] for row in tool_rows] == ["echo", "env", "fail", "hang"]
    assert tool_rows[0]["inputSchema"]["type"] == "object"

    called = runner.invoke(
        app, ["extension", "call", "demo", "echo", "--args", '{"text": "hello"}']
    )
    assert called.exit_code == 0, called.output
    assert json.loads(called.output) == {"echo": "hello"}

    env_called = runner.invoke(app, ["extension", "call", "demo", "env"])
    assert env_called.exit_code == 0, env_called.output
    env_payload = json.loads(env_called.output)
    assert env_payload == {"secret": None, "extension": "1"}

    failed = runner.invoke(app, ["extension", "call", "demo", "fail"])
    assert failed.exit_code == 2
    assert "error in tools/call" in failed.output
    assert "nope" in failed.output

    invalid_args = runner.invoke(app, ["extension", "call", "demo", "echo", "--args", "[]"])
    assert invalid_args.exit_code == 2
    assert "JSON object" in invalid_args.output


@pytest.mark.asyncio
async def test_extension_timeout_and_capability_gate(tmp_path, monkeypatch):
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path / "home"))
    install_plugin(_make_extension(tmp_path))
    with pytest.raises(ExtensionError, match="timed out"):
        await call_extension_tool("demo", "hang", {}, timeout_s=0.2)
    tools = await list_extension_tools("demo")
    assert len(tools) == 4


@pytest.mark.asyncio
async def test_extension_without_call_capability_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path / "home"))
    source = _make_extension(tmp_path, capabilities=["tools.list"])
    install_plugin(source)
    assert await list_extension_tools("demo")
    with pytest.raises(ExtensionError, match="does not declare capability tools.call"):
        await call_extension_tool("demo", "echo", {"text": "hi"})


@pytest.mark.asyncio
async def test_extension_manifest_validation_and_command_containment(tmp_path, monkeypatch):
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path / "home"))
    source = _make_extension(tmp_path, capabilities=["fs.read"])
    install_plugin(source)
    entries = list_extensions()
    assert entries[0].error is not None
    assert "unsupported extension capabilities" in entries[0].error
    with pytest.raises(ExtensionError, match="invalid extension"):
        await list_extension_tools("demo")

    mismatch = _make_extension(tmp_path / "mismatch")
    manifest_path = mismatch / "extension.json"
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    payload["name"] = "other"
    manifest_path.write_text(json.dumps(payload), encoding="utf-8")
    install_plugin(mismatch, force=True)
    entries = list_extensions()
    assert "must match plugin name" in (entries[0].error or "")

    escape = _make_extension(tmp_path / "escape")
    manifest_path = escape / "extension.json"
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    payload["command"] = ["../outside"]
    manifest_path.write_text(json.dumps(payload), encoding="utf-8")
    install_plugin(escape, force=True)
    with pytest.raises(ExtensionError, match="stay inside"):
        await list_extension_tools("demo")


def test_plugin_install_warns_for_executable_extension(tmp_path, monkeypatch):
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path / "home"))
    source = _make_extension(tmp_path)
    runner = CliRunner()
    installed = runner.invoke(app, ["plugin", "install", str(source)])
    assert installed.exit_code == 0, installed.output
    assert "extensions=1" in installed.output
    assert "executable extensions" in installed.output

    shutil.rmtree(source, ignore_errors=True)

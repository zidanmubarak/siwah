from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from siwah.config import AgentConfig, PermissionsConfig, SandboxConfig
from siwah.permissions.policy import PermissionPolicy
from siwah.sandbox import Sandbox
from siwah.tools.base import ToolContext, ToolRegistry
from siwah.tools.code import ExecuteCodeTool
from siwah.tools.fs import ReadFileTool


def _context(tmp_path: Path) -> ToolContext:
    workspace = tmp_path / "repo"
    workspace.mkdir(exist_ok=True)
    (workspace / "a.txt").write_text("hello from file\n", encoding="utf-8")
    registry = ToolRegistry([ReadFileTool(), ExecuteCodeTool()])
    return ToolContext(
        workspace=workspace,
        policy=PermissionPolicy(workspace, PermissionsConfig(mode="yolo")),
        session_id="ses_code",
        agent_config=AgentConfig(),
        tool_registry=registry,
    )


@pytest.mark.asyncio
async def test_execute_code_calls_other_tools(tmp_path):
    context = _context(tmp_path)
    result = await ExecuteCodeTool().run(
        context,
        code=(
            "text = call_tool('read_file', path='a.txt')\nprint('GOT:' + text.splitlines()[0])\n"
        ),
    )
    assert result.ok, result.output
    assert "GOT:" in result.output and "hello from file" in result.output
    assert result.data is not None
    calls = result.data["tool_calls"]
    assert calls[0]["name"] == "read_file" and calls[0]["ok"] is True


@pytest.mark.asyncio
async def test_execute_code_blocks_recursive_execute_code(tmp_path):
    context = _context(tmp_path)
    result = await ExecuteCodeTool().run(
        context,
        code="call_tool('execute_code', code='print(1)')\n",
    )
    assert not result.ok
    assert "Recursive" in result.output or "Recursive" in (result.error or "")


@pytest.mark.asyncio
async def test_execute_code_timeout(tmp_path):
    context = _context(tmp_path)
    result = await ExecuteCodeTool().run(
        context,
        code="import time\ntime.sleep(5)\n",
        timeout_s=1,
    )
    assert not result.ok
    assert "timed out" in result.output


@pytest.mark.asyncio
async def test_execute_code_refuses_when_sandbox_enabled(tmp_path, monkeypatch):
    context = _context(tmp_path)
    context.policy = PermissionPolicy(context.workspace, PermissionsConfig(mode="ask"))
    context.sandbox = Sandbox(SandboxConfig(enabled=True), cwd=context.workspace)
    spawned: list[object] = []

    async def fail_spawn(*args, **kwargs):
        spawned.append((args, kwargs))
        raise AssertionError("execute_code must not spawn under sandbox")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fail_spawn)
    result = await ExecuteCodeTool().run(context, code="print('hi')\n")
    assert not result.ok
    assert "sandbox" in result.output
    assert result.error_kind == "policy"
    assert spawned == []

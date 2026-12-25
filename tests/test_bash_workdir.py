from __future__ import annotations

import asyncio
from pathlib import Path

from siwah.config import AgentConfig, PermissionsConfig
from siwah.core.loop import _arguments_summary
from siwah.permissions.policy import Approval, PermissionPolicy, PermissionRequest
from siwah.tools.base import ToolContext
from siwah.tools.runtime import BashTool


def make_context(workspace: Path) -> ToolContext:
    async def approver(request: PermissionRequest) -> Approval:
        return Approval(decision="once")

    return ToolContext(
        workspace=workspace,
        policy=PermissionPolicy(workspace, PermissionsConfig(mode="auto-edit")),
        session_id="ses_test",
        agent_config=AgentConfig(max_steps=4, tool_output_limit=4000, bash_timeout_s=30),
        approver=approver,
    )


def test_bash_workdir_runs_in_subdirectory_and_rejects_escape(tmp_path: Path):
    workspace = tmp_path / "ws"
    subdir = workspace / "packages" / "web"
    subdir.mkdir(parents=True)
    (subdir / "marker.txt").write_text("inside", encoding="utf-8")
    context = make_context(workspace)

    result = asyncio.run(BashTool().run(context, command="cat marker.txt", workdir="packages/web"))
    assert result.ok
    assert "inside" in result.output

    escape = asyncio.run(BashTool().run(context, command="pwd", workdir="../outside"))
    assert not escape.ok
    assert "inside the workspace" in (escape.error or "") or "stay inside" in (escape.error or "")

    absolute = asyncio.run(BashTool().run(context, command="pwd", workdir=str(subdir)))
    assert not absolute.ok
    assert "relative" in (absolute.error or "")

    missing = asyncio.run(BashTool().run(context, command="pwd", workdir="missing-dir"))
    assert not missing.ok
    assert "does not exist" in (missing.error or "")

    summary = _arguments_summary("bash", {"command": "npm test", "workdir": "packages/web"})
    assert summary == "$ cd packages/web && npm test"
    assert _arguments_summary("bash", {"command": "pytest -q"}) == "$ pytest -q"

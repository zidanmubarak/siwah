from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from siwah.config import AgentConfig, PermissionsConfig
from siwah.permissions.policy import PermissionPolicy
from siwah.tools.base import ToolContext
from siwah.tools.runtime import BashTool


def test_foreground_bash_streams_tool_progress(tmp_path: Path):
    events: list[tuple[str, dict[str, Any]]] = []

    async def emit(event: str, data: dict[str, Any]) -> None:
        events.append((event, data))

    context = ToolContext(
        workspace=tmp_path,
        policy=PermissionPolicy(tmp_path, PermissionsConfig(mode="yolo")),
        session_id="ses_progress",
        agent_config=AgentConfig(),
        tool_call_id="call_progress",
        emit=emit,
    )

    result = asyncio.run(BashTool().run(context, command="echo progress-line"))

    assert result.ok
    assert "progress-line" in result.output
    progress = [data for event, data in events if event == "tool.progress"]
    assert progress
    assert all(item["tool_call_id"] == "call_progress" for item in progress)
    assert "progress-line" in "".join(item["chunk"] for item in progress)

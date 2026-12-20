from __future__ import annotations

import base64
from pathlib import Path

import pytest

from siwah.config import AgentConfig, PermissionsConfig
from siwah.permissions.policy import PermissionPolicy
from siwah.tools import browser as browser_module
from siwah.tools.base import ToolContext
from siwah.tools.browser import BrowserTool, find_browser


class FakePage:
    def __init__(self) -> None:
        self.actions: list[tuple] = []

    def navigate(self, url: str):
        self.actions.append(("navigate", url))
        return {"url": url, "title": "Example"}

    def snapshot(self):
        return {
            "title": "Example",
            "url": "https://example.com",
            "text": "Hello page",
            "elements": [
                {"ref": "e1", "tag": "a", "text": "Docs", "href": "https://example.com/docs"}
            ],
        }

    def click(self, ref, selector):
        self.actions.append(("click", ref, selector))
        return "Clicked"

    def type_text(self, ref, selector, text, submit):
        self.actions.append(("type", ref, selector, text, submit))
        return "Typed"

    def screenshot(self):
        return b"\x89PNG\r\n\x1a\nfake"

    def evaluate(self, expression):
        self.actions.append(("evaluate", expression))
        return {"ok": True}

    def console(self):
        return [{"type": "log", "text": "hello"}]


class FakeBrowser:
    def __init__(self) -> None:
        self._page = FakePage()
        self.closed: list[str] = []

    def page(self, session_id: str):
        return self._page

    def close_page(self, session_id: str):
        self.closed.append(session_id)


def _context(tmp_path: Path) -> ToolContext:
    workspace = tmp_path / "repo"
    workspace.mkdir(exist_ok=True)
    return ToolContext(
        workspace=workspace,
        policy=PermissionPolicy(workspace, PermissionsConfig(mode="yolo")),
        session_id="ses_browser",
        agent_config=AgentConfig(),
    )


def test_find_browser_prefers_explicit_executable(tmp_path: Path, monkeypatch):
    executable = tmp_path / "browser.exe"
    executable.write_text("binary")
    monkeypatch.setenv("SIWAH_BROWSER_EXECUTABLE", str(executable))
    assert find_browser() == str(executable)


@pytest.mark.asyncio
async def test_browser_tool_actions(tmp_path, monkeypatch):
    fake = FakeBrowser()
    monkeypatch.setattr(browser_module, "_BROWSER", fake)
    context = _context(tmp_path)
    tool = BrowserTool()

    denied = await tool.run(context, action="navigate", url="file:///etc/passwd")
    assert not denied.ok
    assert "http" in denied.output

    nav = await tool.run(context, action="navigate", url="https://example.com")
    assert nav.ok and "Example" in nav.output

    snapshot = await tool.run(context, action="snapshot")
    assert snapshot.ok and "[e1]" in snapshot.output and "Hello page" in snapshot.output

    clicked = await tool.run(context, action="click", ref="e1")
    assert clicked.ok
    typed = await tool.run(context, action="type", ref="e1", text="hello", submit=True)
    assert typed.ok

    evaluated = await tool.run(context, action="evaluate", expression="1 + 1")
    assert evaluated.ok and '"ok": true' in evaluated.output

    console = await tool.run(context, action="console")
    assert console.ok and "hello" in console.output

    shot = await tool.run(context, action="screenshot", path="shot.png")
    assert shot.ok
    assert shot.attachments and shot.attachments[0].mime == "image/png"
    assert base64.b64decode(shot.attachments[0].data).startswith(b"\x89PNG")
    assert (context.workspace / "shot.png").is_file()

    closed = await tool.run(context, action="close")
    assert closed.ok
    assert fake.closed == ["ses_browser"]

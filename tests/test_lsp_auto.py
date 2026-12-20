from __future__ import annotations

from pathlib import Path

import pytest

from siwah.config import AgentConfig, PermissionsConfig
from siwah.core.loop import _post_edit_diagnostics
from siwah.core.types import ToolCall
from siwah.permissions.policy import PermissionPolicy
from siwah.repo import lsp
from siwah.repo.lsp import ServerSpec, auto_diagnostics, format_diagnostics, server_for
from siwah.tools.base import ToolContext, ToolResult


def test_server_for_supports_more_languages(monkeypatch):
    available = {
        "solargraph": "/bin/solargraph",
        "terraform-ls": "/bin/terraform-ls",
        "typescript-language-server": "/bin/tsserver",
        "yaml-language-server": "/bin/yaml-ls",
        "bash-language-server": "/bin/bash-ls",
        "taplo": "/bin/taplo",
    }
    monkeypatch.setattr(lsp, "_candidate", lambda name: available.get(name))
    ruby = server_for(Path("app.rb"))
    assert ruby == ServerSpec(("/bin/solargraph", "stdio"), "ruby")
    terraform = server_for(Path("main.tf"))
    assert terraform == ServerSpec(("/bin/terraform-ls", "serve"), "terraform")
    tsx = server_for(Path("App.tsx"))
    assert tsx and tsx.language_id == "typescriptreact"
    yaml = server_for(Path("config.yaml"))
    assert yaml == ServerSpec(("/bin/yaml-ls", "--stdio"), "yaml")
    shell = server_for(Path("run.sh"))
    assert shell == ServerSpec(("/bin/bash-ls", "start"), "shellscript")
    toml = server_for(Path("pyproject.toml"))
    assert toml == ServerSpec(("/bin/taplo", "lsp", "stdio"), "toml")
    assert server_for(Path("notes.txt")) is None


def test_format_diagnostics_is_workspace_relative(tmp_path: Path):
    path = tmp_path / "src" / "app.py"
    path.parent.mkdir()
    path.write_text("x = 1\n", encoding="utf-8")
    text = format_diagnostics(
        tmp_path,
        path,
        [
            {
                "severity": 1,
                "source": "pyright",
                "message": "Undefined name",
                "range": {"start": {"line": 2, "character": 4}},
            }
        ],
    )
    assert text == "src/app.py:3:5: error [pyright]: Undefined name"


@pytest.mark.asyncio
async def test_auto_diagnostics_honors_off_switch_and_fake_session(tmp_path: Path, monkeypatch):
    path = tmp_path / "app.py"
    path.write_text("x = 1\n", encoding="utf-8")
    monkeypatch.setenv("SIWAH_LSP_DIAGNOSTICS", "0")
    assert await auto_diagnostics(path, tmp_path) is None

    monkeypatch.setenv("SIWAH_LSP_DIAGNOSTICS", "1")
    monkeypatch.setattr(lsp, "server_for", lambda _path: ServerSpec(("/fake/lsp",), "python"))

    class FakeSession:
        def __init__(self, workspace, spec):
            self.workspace = workspace
            self.spec = spec

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return None

        async def diagnostics(self, path, *, timeout=10.0):
            return [{"severity": 2, "message": "unused", "range": {"start": {"line": 0}}}]

    monkeypatch.setattr(lsp, "LspSession", FakeSession)
    values = await auto_diagnostics(path, tmp_path)
    assert values == [{"severity": 2, "message": "unused", "range": {"start": {"line": 0}}}]


@pytest.mark.asyncio
async def test_post_edit_diagnostics_formats_into_tool_feedback(tmp_path: Path, monkeypatch):
    path = tmp_path / "app.py"
    path.write_text("x = 1\n", encoding="utf-8")
    context = ToolContext(
        workspace=tmp_path,
        policy=PermissionPolicy(tmp_path, PermissionsConfig(mode="yolo")),
        session_id="ses_test",
        agent_config=AgentConfig(),
    )

    async def fake_diagnostics(_path, _workspace, *, timeout=3.0):
        return [
            {
                "severity": 1,
                "message": "bad",
                "range": {"start": {"line": 0, "character": 0}},
            }
        ]

    monkeypatch.setattr("siwah.repo.lsp.auto_diagnostics", fake_diagnostics)
    text = await _post_edit_diagnostics(
        context,
        ToolCall(id="call_1", name="edit_file", arguments={"path": "app.py"}),
        ToolResult.success("edited"),
    )
    assert "[LSP diagnostics for app.py]" in text
    assert "app.py:1:1: error: bad" in text
    assert (
        await _post_edit_diagnostics(
            context,
            ToolCall(id="call_2", name="bash", arguments={"command": "ls"}),
            ToolResult.success("ok"),
        )
        == ""
    )

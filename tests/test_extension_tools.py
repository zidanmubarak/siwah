from __future__ import annotations

import json

import pytest

from siwah.config import PermissionsConfig
from siwah.extensions import ExtensionError, ExtensionManifest
from siwah.permissions.policy import PermissionPolicy
from siwah.plugins import install_plugin
from siwah.tools.base import ToolContext

from .conftest import ScriptedAdapter, make_loop
from .test_extensions import _make_extension


@pytest.mark.asyncio
async def test_extension_tools_are_loaded_and_permission_checked(
    tmp_path, monkeypatch, config, store
):
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path / "home"))
    install_plugin(_make_extension(tmp_path))
    loop = make_loop(config, store, ScriptedAdapter([], config.providers["mock"]))
    emitted: list[tuple[str, dict]] = []

    async def emit(event_type: str, data: dict) -> None:
        emitted.append((event_type, data))

    await loop._load_extension_tools(emit)
    tool = loop.tools.get("ext_demo_echo")
    assert tool is not None
    assert "Echo text" in (tool.description or "")
    assert tool.parameters.get("type") == "object"
    assert "text" in tool.parameters.get("properties", {})

    context = ToolContext(
        workspace=tmp_path,
        policy=PermissionPolicy(tmp_path, PermissionsConfig(mode="yolo")),
        session_id="ses_ext",
        agent_config=config.agent,
    )
    result = await loop.tools.execute("ext_demo_echo", context, {"text": "hi"})
    assert result.ok, result.error
    assert json.loads(result.output) == {"echo": "hi"}

    denied = ToolContext(
        workspace=tmp_path,
        policy=PermissionPolicy(tmp_path, PermissionsConfig(mode="ask")),
        session_id="ses_ext",
        agent_config=config.agent,
    )
    failed = await loop.tools.execute("ext_demo_echo", denied, {"text": "hi"})
    assert not failed.ok
    assert "Permission" in (failed.error or "")
    assert not emitted


def test_wasm_runtime_requires_external_wasmtime_and_contains_module(tmp_path, monkeypatch):
    from siwah.extensions import _resolve_command

    plugin_dir = tmp_path / "plugin"
    plugin_dir.mkdir()
    module = plugin_dir / "server.wasm"
    module.write_bytes(b"\0asm")
    manifest = ExtensionManifest(
        name="plugin",
        command=["server.wasm", "--flag"],
        runtime="wasm",
        capabilities=["tools.list"],
    )
    monkeypatch.setattr("siwah.extensions.shutil.which", lambda name: None)
    with pytest.raises(ExtensionError, match="wasmtime"):
        _resolve_command(manifest, plugin_dir)

    monkeypatch.setattr("siwah.extensions.shutil.which", lambda name: "/fake/wasmtime")
    assert _resolve_command(manifest, plugin_dir) == [
        "/fake/wasmtime",
        "run",
        str(module.resolve()),
        "--flag",
    ]

    outside = ExtensionManifest(
        name="plugin",
        command=["../outside.wasm"],
        runtime="wasm",
        capabilities=["tools.list"],
    )
    with pytest.raises(ExtensionError, match="stay inside"):
        _resolve_command(outside, plugin_dir)


def test_extension_tool_name_is_stable_and_bounded():
    from siwah.tools.extension import extension_tool_name

    assert extension_tool_name("demo", "echo") == "ext_demo_echo"
    long_name = extension_tool_name("a" * 64, "b" * 64)
    assert len(long_name) <= 64
    assert long_name.startswith("ext_")

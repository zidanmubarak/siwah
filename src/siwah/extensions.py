"""Safe subprocess extensions using newline-delimited JSON-RPC 2.0."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from .plugins import list_plugins

EXTENSION_MANIFEST = "extension.json"
EXTENSION_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
TOOL_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
SUPPORTED_CAPABILITIES = frozenset({"tools.list", "tools.call"})
MAX_LINE_BYTES = 1_000_000
MAX_TOOLS = 100


class ExtensionError(RuntimeError):
    """An extension manifest or RPC exchange is invalid."""


class ExtensionManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=64)
    version: str = Field(default="0.1.0", min_length=1, max_length=32)
    description: str = Field(default="", max_length=500)
    command: list[str] = Field(min_length=1, max_length=32)
    capabilities: list[str] = Field(default_factory=list)
    timeout_s: float = Field(default=30.0, ge=0.1, le=600)
    runtime: Literal["subprocess", "wasm"] = "subprocess"

    @field_validator("name")
    @classmethod
    def valid_name(cls, value: str) -> str:
        if not EXTENSION_NAME.fullmatch(value):
            raise ValueError(
                "extension name must be lowercase letters, digits, and hyphens (max 64 chars)"
            )
        return value

    @field_validator("command")
    @classmethod
    def valid_command(cls, value: list[str]) -> list[str]:
        if any(not part or "\x00" in part for part in value):
            raise ValueError("extension command arguments must be non-empty strings")
        return value

    @field_validator("capabilities")
    @classmethod
    def valid_capabilities(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("extension capabilities must be unique")
        unknown = sorted(set(value) - SUPPORTED_CAPABILITIES)
        if unknown:
            raise ValueError(f"unsupported extension capabilities: {', '.join(unknown)}")
        return value


@dataclass(frozen=True)
class ExtensionInfo:
    name: str
    path: Path
    manifest: ExtensionManifest | None = None
    error: str | None = None
    enabled: bool = True


def read_extension_manifest(path: Path) -> ExtensionManifest:
    manifest_path = path / EXTENSION_MANIFEST
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ExtensionError(f"extension manifest not found: {manifest_path}") from exc
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ExtensionError(f"cannot read {manifest_path}: {exc}") from exc
    try:
        manifest = ExtensionManifest.model_validate(payload)
    except ValidationError as exc:
        raise ExtensionError(f"invalid extension manifest {manifest_path}: {exc}") from exc
    if manifest.name != path.name:
        raise ExtensionError(
            f"extension name {manifest.name!r} must match plugin name {path.name!r}"
        )
    return manifest


def list_extensions() -> list[ExtensionInfo]:
    extensions: list[ExtensionInfo] = []
    for plugin in list_plugins():
        if not plugin.path.is_dir() or not (plugin.path / EXTENSION_MANIFEST).is_file():
            continue
        try:
            manifest = read_extension_manifest(plugin.path)
            extensions.append(
                ExtensionInfo(
                    manifest.name,
                    plugin.path,
                    manifest=manifest,
                    enabled=plugin.enabled,
                )
            )
        except ExtensionError as exc:
            extensions.append(
                ExtensionInfo(plugin.path.name, plugin.path, error=str(exc), enabled=plugin.enabled)
            )
    return extensions


def load_extension(name: str) -> ExtensionInfo:
    clean = name.strip().lower()
    if not EXTENSION_NAME.fullmatch(clean):
        raise ExtensionError(f"invalid extension name: {name}")
    for extension in list_extensions():
        if extension.name == clean:
            if extension.error or extension.manifest is None:
                raise ExtensionError(extension.error or f"invalid extension: {clean}")
            return extension
    raise ExtensionError(f"extension not installed: {clean}")


def _resolve_command(manifest: ExtensionManifest, base: Path) -> list[str]:
    first = manifest.command[0]
    if manifest.runtime == "wasm":
        root = base.resolve()
        module = (base / first).resolve()
        if module.is_absolute() and not module.is_relative_to(root):
            raise ExtensionError("extension WASM module must stay inside its plugin directory")
        if not module.is_relative_to(root):
            raise ExtensionError("extension WASM module must stay inside its plugin directory")
        if not module.is_file():
            raise ExtensionError(f"extension WASM module not found: {first}")
        wasmtime = shutil.which("wasmtime")
        if not wasmtime:
            raise ExtensionError(
                "extension requires the external wasmtime CLI on PATH; "
                'install wasmtime or use runtime = "subprocess"'
            )
        return [wasmtime, "run", str(module), *manifest.command[1:]]
    if Path(first).is_absolute():
        if not Path(first).is_file():
            raise ExtensionError(f"extension executable not found: {first}")
        executable = first
    elif "/" in first or "\\" in first or first.startswith("."):
        root = base.resolve()
        candidate = (base / first).resolve()
        if not candidate.is_relative_to(root):
            raise ExtensionError("extension executable must stay inside its plugin directory")
        if not candidate.is_file():
            raise ExtensionError(f"extension executable not found: {first}")
        executable = str(candidate)
    else:
        found = shutil.which(first)
        if not found:
            raise ExtensionError(f"extension executable not found on PATH: {first}")
        executable = found
    return [executable, *manifest.command[1:]]


def _extension_env() -> dict[str, str]:
    environment = {
        "SIWAH_EXTENSION": "1",
        "PYTHONIOENCODING": "utf-8",
        "LANG": "C.UTF-8",
    }
    for key in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP"):
        value = os.environ.get(key)
        if value:
            environment[key] = value
    return environment


class _ExtensionProcess:
    def __init__(self, manifest: ExtensionManifest, base: Path) -> None:
        self.manifest = manifest
        self.base = base
        self.process: asyncio.subprocess.Process | None = None
        self.request_id = 0

    async def __aenter__(self) -> _ExtensionProcess:
        argv = _resolve_command(self.manifest, self.base)
        try:
            self.process = await asyncio.create_subprocess_exec(
                *argv,
                cwd=str(self.base),
                env=_extension_env(),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                limit=MAX_LINE_BYTES + 1,
            )
        except OSError as exc:
            raise ExtensionError(f"cannot start extension {self.manifest.name}: {exc}") from exc
        return self

    async def __aexit__(self, *_exc: object) -> None:
        process = self.process
        if process is None:
            return
        if process.stdin is not None:
            with contextlib.suppress(OSError):
                process.stdin.close()
        if process.returncode is None:
            process.terminate()
            try:
                await asyncio.wait_for(process.wait(), timeout=2.0)
            except TimeoutError:
                process.kill()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(process.wait(), timeout=2.0)

    def _require_capability(self, method: str) -> None:
        needed = {"tools/list": "tools.list", "tools/call": "tools.call"}.get(method)
        if needed and needed not in self.manifest.capabilities:
            raise ExtensionError(
                f"extension {self.manifest.name} does not declare capability {needed}"
            )

    async def request(
        self,
        method: str,
        params: dict[str, Any],
        *,
        timeout_s: float | None = None,
    ) -> Any:
        if method != "initialize":
            self._require_capability(method)
        process = self.process
        if process is None or process.stdin is None or process.stdout is None:
            raise ExtensionError("extension process is not running")
        self.request_id += 1
        request_id = self.request_id
        payload = (
            json.dumps(
                {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params},
                ensure_ascii=False,
            )
            + "\n"
        ).encode("utf-8")
        timeout = timeout_s or self.manifest.timeout_s
        try:
            async with asyncio.timeout(timeout):
                process.stdin.write(payload)
                await process.stdin.drain()
                line = await process.stdout.readline()
        except TimeoutError as exc:
            raise ExtensionError(
                f"extension {self.manifest.name} timed out during {method}"
            ) from exc
        except (BrokenPipeError, ConnectionError, ValueError) as exc:
            raise ExtensionError(
                f"extension {self.manifest.name} failed during {method}: {exc}"
            ) from exc
        if not line:
            raise ExtensionError(f"extension {self.manifest.name} closed stdout during {method}")
        if len(line) > MAX_LINE_BYTES:
            raise ExtensionError(f"extension {self.manifest.name} response is too large")
        try:
            response = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ExtensionError(
                f"extension {self.manifest.name} returned invalid JSON during {method}"
            ) from exc
        if not isinstance(response, dict) or response.get("id") != request_id:
            raise ExtensionError(
                f"extension {self.manifest.name} returned a mismatched JSON-RPC response"
            )
        if response.get("jsonrpc") != "2.0":
            raise ExtensionError(
                f"extension {self.manifest.name} returned an invalid JSON-RPC version"
            )
        error = response.get("error")
        if error is not None:
            if isinstance(error, dict):
                message = str(error.get("message") or "error")
                code = error.get("code")
                raise ExtensionError(
                    f"extension {self.manifest.name} error in {method} ({code}): {message[:300]}"
                )
            raise ExtensionError(f"extension {self.manifest.name} error in {method}")
        return response.get("result")

    async def initialize(self) -> dict[str, Any]:
        result = await self.request(
            "initialize",
            {
                "protocolVersion": "0.1",
                "client": "siwah",
                "capabilities": list(self.manifest.capabilities),
            },
        )
        if not isinstance(result, dict):
            raise ExtensionError("extension initialize must return an object")
        returned_name = result.get("name")
        if returned_name is not None and returned_name != self.manifest.name:
            raise ExtensionError("extension initialize returned a mismatched name")
        return {
            "name": self.manifest.name,
            "version": str(result.get("version") or self.manifest.version),
            "capabilities": list(self.manifest.capabilities),
        }


def _validate_tool(record: Any) -> dict[str, Any]:
    if not isinstance(record, dict):
        raise ExtensionError("extension tools/list entries must be objects")
    name = record.get("name")
    if not isinstance(name, str) or not TOOL_NAME.fullmatch(name):
        raise ExtensionError(f"invalid extension tool name: {name!r}")
    description = record.get("description")
    schema = record.get("inputSchema", record.get("input_schema", {"type": "object"}))
    if not isinstance(schema, dict):
        raise ExtensionError(f"extension tool {name} inputSchema must be an object")
    return {
        "name": name,
        "description": str(description or "")[:1000],
        "inputSchema": schema,
    }


async def list_extension_tools(
    name: str, *, timeout_s: float | None = None
) -> list[dict[str, Any]]:
    extension = load_extension(name)
    manifest = extension.manifest
    if manifest is None:
        raise ExtensionError(f"invalid extension: {name}")
    async with _ExtensionProcess(manifest, extension.path) as process:
        await process.initialize()
        result = await process.request("tools/list", {}, timeout_s=timeout_s)
    if not isinstance(result, dict) or not isinstance(result.get("tools"), list):
        raise ExtensionError("extension tools/list must return a tools list")
    tools: list[dict[str, Any]] = []
    seen: set[str] = set()
    for record in result["tools"]:
        tool = _validate_tool(record)
        if tool["name"] in seen:
            raise ExtensionError(f"duplicate extension tool: {tool['name']}")
        seen.add(tool["name"])
        tools.append(tool)
        if len(tools) >= MAX_TOOLS:
            break
    return tools


async def call_extension_tool(
    name: str,
    tool: str,
    arguments: dict[str, Any] | None = None,
    *,
    timeout_s: float | None = None,
) -> Any:
    if not TOOL_NAME.fullmatch(tool):
        raise ExtensionError(f"invalid extension tool name: {tool!r}")
    args = arguments or {}
    if not isinstance(args, dict):
        raise ExtensionError("extension tool arguments must be a JSON object")
    extension = load_extension(name)
    manifest = extension.manifest
    if manifest is None:
        raise ExtensionError(f"invalid extension: {name}")
    async with _ExtensionProcess(manifest, extension.path) as process:
        await process.initialize()
        result = await process.request(
            "tools/call",
            {"name": tool, "arguments": args},
            timeout_s=timeout_s,
        )
    try:
        json.dumps(result, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ExtensionError(f"extension tool result is not valid JSON: {exc}") from exc
    return result


__all__ = [
    "EXTENSION_MANIFEST",
    "ExtensionError",
    "ExtensionInfo",
    "ExtensionManifest",
    "MAX_LINE_BYTES",
    "SUPPORTED_CAPABILITIES",
    "call_extension_tool",
    "list_extension_tools",
    "list_extensions",
    "load_extension",
    "read_extension_manifest",
]

"""Declarative plugin bundles.

A plugin is a directory (or zip) with ``plugin.toml`` and optional
``skills/``, ``commands/``, ``subagents/``, ``hooks/``, and ``mcp.json``.
Siwah never imports Python code from a plugin; installing a plugin only adds
harness data and MCP server definitions. Hooks still execute their configured
commands, so installing a plugin is a trust decision.

Example::

    plugin.toml
    skills/review/SKILL.md
    commands/review.md
    subagents/reviewer.md
    hooks/format.json
    mcp.json
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import tempfile
import tomllib
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .paths import siwah_home

PLUGIN_MANIFEST = "plugin.toml"
PLUGIN_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
MAX_PLUGIN_FILES = 5_000
MAX_PLUGIN_BYTES = 20 * 1024 * 1024
_IGNORED_NAMES = {".git", ".venv", "node_modules", "__pycache__", ".pytest_cache"}
_IGNORED_SUFFIXES = {".pyc", ".pyo"}


class PluginError(RuntimeError):
    pass


@dataclass(frozen=True)
class PluginInfo:
    name: str
    version: str
    description: str
    path: Path
    enabled: bool = True
    valid: bool = True
    error: str | None = None
    source: str | None = None
    checksum: str | None = None


def plugins_dir() -> Path:
    path = siwah_home() / "plugins"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _validate_name(value: str) -> str:
    name = value.strip().lower()
    if not PLUGIN_NAME.fullmatch(name):
        raise PluginError(
            "plugin name must be lowercase letters, digits, and hyphens (max 64 chars)"
        )
    return name


def _read_manifest(path: Path) -> dict[str, Any]:
    manifest = path / PLUGIN_MANIFEST
    try:
        payload = tomllib.loads(manifest.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise PluginError(f"plugin manifest not found: {manifest}") from exc
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise PluginError(f"cannot read {manifest}: {exc}") from exc
    if not isinstance(payload, dict):
        raise PluginError(f"{manifest} must contain a TOML table")
    return payload


def _manifest_info(path: Path) -> PluginInfo:
    payload = _read_manifest(path)
    fallback = path.name
    name = _validate_name(str(payload.get("name", fallback)))
    version = str(payload.get("version", "0.0.0")).strip() or "0.0.0"
    description = str(payload.get("description", "")).strip()
    source, checksum = _read_provenance(path)
    return PluginInfo(
        name=name,
        version=version,
        description=description,
        path=path,
        enabled=not (path / ".disabled").exists(),
        source=source,
        checksum=checksum,
    )


def load_plugin(path: Path | str) -> PluginInfo:
    root = Path(path).expanduser().resolve()
    if not root.is_dir():
        raise PluginError(f"plugin directory not found: {root}")
    return _manifest_info(root)


def list_plugins() -> list[PluginInfo]:
    root = plugins_dir()
    plugins: list[PluginInfo] = []
    for path in sorted(root.iterdir() if root.is_dir() else [], key=lambda item: item.name.lower()):
        if not path.is_dir() or path.name.startswith("."):
            continue
        try:
            plugins.append(_manifest_info(path))
        except PluginError as exc:
            plugins.append(
                PluginInfo(
                    name=path.name,
                    version="?",
                    description="",
                    path=path,
                    valid=False,
                    error=str(exc),
                )
            )
    return plugins


def enabled_plugin_roots() -> list[Path]:
    return [plugin.path for plugin in list_plugins() if plugin.valid and plugin.enabled]


def plugin_skill_roots() -> list[Path]:
    return [root / "skills" for root in enabled_plugin_roots() if (root / "skills").is_dir()]


def plugin_command_roots() -> list[Path]:
    return [root / "commands" for root in enabled_plugin_roots() if (root / "commands").is_dir()]


def plugin_subagent_roots() -> list[Path]:
    return [root / "subagents" for root in enabled_plugin_roots() if (root / "subagents").is_dir()]


def plugin_hook_roots() -> list[Path]:
    return [root / "hooks" for root in enabled_plugin_roots() if (root / "hooks").is_dir()]


def plugin_mcp_servers() -> dict[str, Any]:
    servers: dict[str, Any] = {}
    for root in enabled_plugin_roots():
        path = root / "mcp.json"
        if not path.is_file():
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(payload, dict):
            continue
        items = payload.get("servers", {})
        if not isinstance(items, dict):
            continue
        for name, config in items.items():
            if isinstance(name, str) and isinstance(config, dict):
                servers.setdefault(name, config)
    return servers


def _read_provenance(path: Path) -> tuple[str | None, str | None]:
    provenance = path / ".source.json"
    try:
        payload = json.loads(provenance.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None, None
    if not isinstance(payload, dict):
        return None, None
    source = payload.get("source")
    checksum = payload.get("checksum")
    return (
        source if isinstance(source, str) and source else None,
        checksum if isinstance(checksum, str) and checksum else None,
    )


def plugin_checksum(path: Path) -> str:
    root = path.resolve()
    digest = hashlib.sha256()
    for item in sorted(root.rglob("*"), key=lambda value: value.relative_to(root).as_posix()):
        relative = item.relative_to(root)
        if item.is_symlink() or _ignored(relative):
            continue
        if relative.as_posix() in {".source.json", ".disabled"}:
            continue
        if item.is_file():
            digest.update(relative.as_posix().encode("utf-8"))
            digest.update(b"\0")
            digest.update(item.read_bytes())
            digest.update(b"\0")
    return digest.hexdigest()


def _write_provenance(path: Path, source: str) -> str:
    checksum = plugin_checksum(path)
    payload = {
        "source": source,
        "checksum": checksum,
        "installed_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    (path / ".source.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return checksum


def _ignored(relative: Path) -> bool:
    return any(part in _IGNORED_NAMES for part in relative.parts) or relative.suffix in (
        _IGNORED_SUFFIXES
    )


def _scan_source(source: Path) -> None:
    total = 0
    count = 0
    for path in source.rglob("*"):
        if path.is_symlink():
            raise PluginError(f"plugin contains a symlink: {path}")
        relative = path.relative_to(source)
        if _ignored(relative):
            continue
        if path.is_file():
            count += 1
            total += path.stat().st_size
    if count > MAX_PLUGIN_FILES:
        raise PluginError(f"plugin has too many files ({count} > {MAX_PLUGIN_FILES})")
    if total > MAX_PLUGIN_BYTES:
        raise PluginError(f"plugin is too large ({total} bytes > {MAX_PLUGIN_BYTES})")


def _extract_zip(source: Path) -> tuple[Path, Path]:
    temporary = Path(tempfile.mkdtemp(prefix="siwah-plugin-"))
    try:
        with zipfile.ZipFile(source) as archive:
            for info in archive.infolist():
                name = info.filename.replace("\\", "/")
                target = (temporary / name).resolve()
                try:
                    target.relative_to(temporary.resolve())
                except ValueError as exc:
                    raise PluginError(
                        f"zip entry escapes the plugin directory: {info.filename}"
                    ) from exc
                if (info.external_attr >> 16) & 0o170000 == 0o120000:
                    raise PluginError(f"zip contains a symlink: {info.filename}")
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(info) as handle, target.open("wb") as output:
                        shutil.copyfileobj(handle, output)
        if (temporary / PLUGIN_MANIFEST).is_file():
            return temporary, temporary
        candidates = [path for path in temporary.iterdir() if path.is_dir()]
        if len(candidates) == 1 and (candidates[0] / PLUGIN_MANIFEST).is_file():
            return candidates[0], temporary
        raise PluginError("zip does not contain plugin.toml at its root")
    except Exception:
        shutil.rmtree(temporary, ignore_errors=True)
        raise


def _is_remote(source: str) -> bool:
    return source.startswith(("http://", "https://", "github:"))


def _github_archive_url(source: str) -> str | None:
    if source.startswith("github:"):
        spec = source[len("github:") :].strip()
        repo, _, branch = spec.partition("@")
        if repo.count("/") != 1 or not all(part.strip() for part in repo.split("/")):
            raise PluginError("GitHub source must look like github:owner/repo[@branch]")
        return f"https://github.com/{repo}/archive/refs/heads/{branch or 'main'}.zip"
    parsed = urlparse(source)
    if parsed.netloc.lower() not in {"github.com", "www.github.com"}:
        return None
    parts = [part for part in parsed.path.split("/") if part]
    if len(parts) < 2:
        return None
    owner, repo = parts[0], parts[1].removesuffix(".git")
    branch = "main"
    if len(parts) >= 4 and parts[2] == "tree":
        branch = "/".join(parts[3:])
    return f"https://github.com/{owner}/{repo}/archive/refs/heads/{branch}.zip"


def _download(url: str, destination: Path) -> None:
    request = urllib.request.Request(url, headers={"User-Agent": "siwah-plugin"})
    try:
        with (
            urllib.request.urlopen(request, timeout=30) as response,
            destination.open("wb") as output,
        ):
            total = 0
            while True:
                chunk = response.read(64 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_PLUGIN_BYTES:
                    raise PluginError(f"plugin download exceeds {MAX_PLUGIN_BYTES} bytes")
                output.write(chunk)
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise PluginError(f"cannot download plugin: {exc}") from exc


def _fetch_remote(source: str) -> tuple[Path, Path]:
    directory = Path(tempfile.mkdtemp(prefix="siwah-plugin-download-"))
    destination = directory / "plugin.zip"
    url = _github_archive_url(source) or source
    try:
        _download(url, destination)
    except Exception:
        shutil.rmtree(directory, ignore_errors=True)
        raise
    return destination, directory


def _toml_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _convert_claude_bundle(source: Path) -> Path:
    manifest = source / ".claude-plugin" / "plugin.json"
    try:
        payload = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PluginError(f"cannot read Claude Code plugin manifest: {exc}") from exc
    if not isinstance(payload, dict):
        raise PluginError("Claude Code plugin manifest must be a JSON object")
    name = _validate_name(str(payload.get("name") or source.name))
    version = str(payload.get("version") or "0.0.0").strip() or "0.0.0"
    description = str(payload.get("description") or "").strip()
    staging = Path(tempfile.mkdtemp(prefix="siwah-plugin-convert-"))
    try:
        for source_name, target_name in (
            ("skills", "skills"),
            ("commands", "commands"),
            ("agents", "subagents"),
            ("hooks", "hooks"),
        ):
            directory = source / source_name
            if directory.is_dir():
                shutil.copytree(
                    directory,
                    staging / target_name,
                    ignore=shutil.ignore_patterns(*_IGNORED_NAMES, "*.pyc", "*.pyo"),
                )
        mcp_path = source / ".mcp.json"
        if mcp_path.is_file():
            try:
                mcp_payload = json.loads(mcp_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise PluginError(f"cannot read Claude Code .mcp.json: {exc}") from exc
            servers = mcp_payload.get("mcpServers") if isinstance(mcp_payload, dict) else None
            if isinstance(servers, dict):
                (staging / "mcp.json").write_text(
                    json.dumps({"servers": servers}, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
        (staging / PLUGIN_MANIFEST).write_text(
            f"name = {_toml_string(name)}\n"
            f"version = {_toml_string(version)}\n"
            f"description = {_toml_string(description)}\n",
            encoding="utf-8",
        )
        return staging
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def install_plugin(
    source: Path | str,
    *,
    force: bool = False,
    expected_checksum: str | None = None,
) -> PluginInfo:
    source_text = str(source).strip()
    if not source_text:
        raise PluginError("plugin source must not be empty")
    downloaded: Path | None = None
    extracted: Path | None = None
    converted: Path | None = None
    try:
        if _is_remote(source_text):
            raw, downloaded = _fetch_remote(source_text)
            recorded_source = source_text
        else:
            raw = Path(source_text).expanduser().resolve()
            recorded_source = str(raw)
            if not raw.exists():
                raise PluginError(f"plugin source not found: {raw}")
        if raw.is_file() and raw.suffix.lower() == ".zip":
            root, extracted = _extract_zip(raw)
        else:
            root = raw
        if not root.is_dir():
            raise PluginError("plugin source must be a directory, .zip file, GitHub repo, or URL")
        if (
            not (root / PLUGIN_MANIFEST).is_file()
            and (root / ".claude-plugin" / "plugin.json").is_file()
        ):
            converted = _convert_claude_bundle(root)
            root = converted
        info = load_plugin(root)
        target_name = _validate_name(info.name)
        target = plugins_dir() / target_name
        if target.exists():
            if not force:
                raise PluginError(f"plugin already installed: {target_name} (use --force)")
            shutil.rmtree(target)
        _scan_source(root)
        shutil.copytree(
            root,
            target,
            ignore=shutil.ignore_patterns(*_IGNORED_NAMES, "*.pyc", "*.pyo"),
        )
        if expected_checksum is not None:
            actual = plugin_checksum(target)
            if actual.casefold() != expected_checksum.strip().casefold():
                shutil.rmtree(target, ignore_errors=True)
                raise PluginError(
                    f"plugin checksum mismatch: expected {expected_checksum}, got {actual}"
                )
        _write_provenance(target, recorded_source)
        return load_plugin(target)
    finally:
        for path in (converted, extracted, downloaded):
            if path is not None:
                shutil.rmtree(path, ignore_errors=True)


def plugin_capabilities(path: Path) -> dict[str, Any]:
    mcp_path = path / "mcp.json"
    mcp_servers = 0
    if mcp_path.is_file():
        try:
            payload = json.loads(mcp_path.read_text(encoding="utf-8"))
            servers = payload.get("servers", {})
            mcp_servers = len(servers) if isinstance(servers, dict) else 0
        except (OSError, json.JSONDecodeError):
            mcp_servers = 0
    counts = {
        "skills": len(list((path / "skills").glob("*/SKILL.md"))),
        "commands": len(list((path / "commands").glob("*.md"))),
        "subagents": len(list((path / "subagents").glob("*.md"))),
        "hooks": len(list((path / "hooks").glob("*.json"))),
        "mcp_servers": mcp_servers,
        "extensions": 1 if (path / "extension.json").is_file() else 0,
    }
    counts["executable_surfaces"] = counts["hooks"] + counts["mcp_servers"] + counts["extensions"]
    return counts


def update_plugin(name: str) -> PluginInfo:
    clean = _validate_name(name)
    path = plugins_dir() / clean
    if not (path / PLUGIN_MANIFEST).is_file():
        raise PluginError(f"plugin not installed: {clean}")
    source, _ = _read_provenance(path)
    if not source:
        raise PluginError(
            f"plugin {clean} has no recorded source; reinstall it with --force to enable updates"
        )
    was_enabled = not (path / ".disabled").exists()
    info = install_plugin(source, force=True)
    if not was_enabled:
        info = set_enabled(clean, False)
    return info


def set_enabled(name: str, enabled: bool) -> PluginInfo:
    clean = _validate_name(name)
    path = plugins_dir() / clean
    if not (path / PLUGIN_MANIFEST).is_file():
        raise PluginError(f"plugin not installed: {clean}")
    marker = path / ".disabled"
    if enabled:
        marker.unlink(missing_ok=True)
    else:
        marker.write_text("disabled\n", encoding="utf-8")
    return load_plugin(path)


def remove_plugin(name: str) -> bool:
    clean = _validate_name(name)
    path = plugins_dir() / clean
    if not path.is_dir():
        raise PluginError(f"plugin not installed: {clean}")
    shutil.rmtree(path)
    return True


__all__ = [
    "MAX_PLUGIN_BYTES",
    "MAX_PLUGIN_FILES",
    "PLUGIN_MANIFEST",
    "PluginError",
    "PluginInfo",
    "enabled_plugin_roots",
    "install_plugin",
    "list_plugins",
    "load_plugin",
    "plugin_command_roots",
    "plugin_capabilities",
    "plugin_checksum",
    "plugin_hook_roots",
    "plugin_mcp_servers",
    "plugin_skill_roots",
    "plugin_subagent_roots",
    "plugins_dir",
    "remove_plugin",
    "set_enabled",
    "update_plugin",
]

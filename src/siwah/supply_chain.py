"""Local SBOM generation and HMAC tamper-evidence signing."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
from datetime import UTC, datetime
from importlib import metadata as importlib_metadata
from pathlib import Path
from typing import Any

from .paths import siwah_home, write_private
from .plugins import list_plugins, plugin_checksum
from .version import __version__

PROVENANCE_KEY_ENV = "SIWAH_PROVENANCE_KEY"


class SupplyChainError(RuntimeError):
    """SBOM generation or signature verification failed."""


def provenance_key_path() -> Path:
    return siwah_home() / "provenance.key"


def _read_key_bytes(path: Path) -> bytes:
    text = path.read_text(encoding="utf-8").strip()
    try:
        raw = bytes.fromhex(text)
    except ValueError:
        raw = text.encode("utf-8")
    if len(raw) < 16:
        raise SupplyChainError(f"provenance key is too short: {path}")
    return raw


def _load_key(path: Path | None = None) -> bytes:
    env_value = os.environ.get(PROVENANCE_KEY_ENV)
    if env_value:
        raw = env_value.encode("utf-8")
        if len(raw) < 16:
            raise SupplyChainError(f"{PROVENANCE_KEY_ENV} is too short")
        return raw
    target = path or provenance_key_path()
    if not target.is_file():
        raise SupplyChainError(f"provenance key not found: {target}")
    try:
        return _read_key_bytes(target)
    except OSError as exc:
        raise SupplyChainError(f"cannot read provenance key: {exc}") from exc


def load_or_create_signing_key(path: Path | None = None) -> bytes:
    env_value = os.environ.get(PROVENANCE_KEY_ENV)
    if env_value:
        raw = env_value.encode("utf-8")
        if len(raw) < 16:
            raise SupplyChainError(f"{PROVENANCE_KEY_ENV} is too short")
        return raw
    target = path or provenance_key_path()
    if target.is_file():
        return _load_key(target)
    key = secrets.token_bytes(32)
    write_private(target, key.hex() + "\n")
    return key


def key_id_for(key: bytes) -> str:
    return hashlib.sha256(key).hexdigest()[:16]


def canonical_bytes(sbom: dict[str, Any]) -> bytes:
    return json.dumps(sbom, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )


def _metadata_value(dist: Any, key: str) -> str:
    getter = getattr(dist.metadata, "get", None)
    if callable(getter):
        return str(getter(key) or "")
    try:
        return str(dist.metadata[key] or "")
    except (KeyError, TypeError):
        return ""


def build_sbom() -> dict[str, Any]:
    """Build a CycloneDX-shaped inventory of siwah, plugins, and installed packages."""

    components: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    distributions = sorted(
        importlib_metadata.distributions(), key=lambda dist: _metadata_value(dist, "Name")
    )
    for dist in distributions:
        name = _metadata_value(dist, "Name").strip()
        version = (dist.version or "").strip()
        if not name:
            continue
        key = (name.casefold(), version)
        if key in seen:
            continue
        seen.add(key)
        component: dict[str, Any] = {
            "type": "library",
            "name": name,
            "version": version,
            "purl": f"pkg:pypi/{name.casefold().replace('_', '-')}@{version}",
        }
        license_value = (
            _metadata_value(dist, "License-Expression") or _metadata_value(dist, "License")
        ).strip()
        if license_value:
            component["licenses"] = [{"expression": license_value.splitlines()[0][:100]}]
        components.append(component)

    for plugin in list_plugins():
        if not plugin.valid:
            continue
        try:
            checksum = plugin.checksum or plugin_checksum(plugin.path)
        except OSError:
            checksum = ""
        component = {
            "type": "application",
            "name": f"plugin:{plugin.name}",
            "version": plugin.version,
            "properties": [
                {"name": "siwah:source", "value": plugin.source or "unknown"},
                {"name": "siwah:checksum", "value": checksum},
                {"name": "siwah:enabled", "value": "true" if plugin.enabled else "false"},
            ],
        }
        components.append(component)

    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "version": 1,
        "metadata": {
            "timestamp": datetime.now(UTC).isoformat(timespec="seconds"),
            "tools": [{"vendor": "siwah", "name": "siwah", "version": __version__}],
            "component": {"type": "application", "name": "siwah", "version": __version__},
        },
        "components": components,
    }


def sign_sbom(
    sbom: dict[str, Any], *, key: bytes | None = None, key_path: Path | None = None
) -> dict[str, Any]:
    secret = key or load_or_create_signing_key(key_path)
    signature = hmac.new(secret, canonical_bytes(sbom), hashlib.sha256).hexdigest()
    return {
        "algorithm": "hmac-sha256",
        "key_id": key_id_for(secret),
        "signature": signature,
        "signed_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }


def verify_sbom(
    sbom: dict[str, Any],
    signature: dict[str, Any],
    *,
    key: bytes | None = None,
    key_path: Path | None = None,
) -> tuple[bool, str]:
    if signature.get("algorithm") != "hmac-sha256":
        return False, "unsupported signature algorithm"
    provided = signature.get("signature")
    if not isinstance(provided, str) or len(provided) != 64:
        return False, "invalid signature format"
    try:
        secret = key or _load_key(key_path)
    except SupplyChainError as exc:
        return False, str(exc)
    if signature.get("key_id") and signature["key_id"] != key_id_for(secret):
        return False, "signature key id mismatch"
    expected = hmac.new(secret, canonical_bytes(sbom), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, provided):
        return False, "signature mismatch"
    return True, "ok"


def _load_json(path: Path, label: str) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise SupplyChainError(f"{label} not found: {path}") from exc
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SupplyChainError(f"cannot read {label} {path}: {exc}") from exc


def sign_file(
    path: Path,
    *,
    signature_path: Path | None = None,
    key_path: Path | None = None,
) -> Path:
    sbom = _load_json(path, "SBOM")
    if not isinstance(sbom, dict):
        raise SupplyChainError("SBOM root must be an object")
    signature = sign_sbom(sbom, key_path=key_path)
    target = signature_path or path.with_name(path.name + ".sig")
    try:
        target.write_text(json.dumps(signature, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    except OSError as exc:
        raise SupplyChainError(f"cannot write signature: {exc}") from exc
    return target


def verify_file(
    path: Path,
    *,
    signature_path: Path | None = None,
    key_path: Path | None = None,
) -> tuple[bool, str]:
    try:
        sbom = _load_json(path, "SBOM")
        signature = _load_json(signature_path or path.with_name(path.name + ".sig"), "signature")
    except SupplyChainError as exc:
        return False, str(exc)
    if not isinstance(sbom, dict) or not isinstance(signature, dict):
        return False, "SBOM and signature must be JSON objects"
    return verify_sbom(sbom, signature, key_path=key_path)


__all__ = [
    "PROVENANCE_KEY_ENV",
    "SupplyChainError",
    "build_sbom",
    "canonical_bytes",
    "key_id_for",
    "load_or_create_signing_key",
    "provenance_key_path",
    "sign_file",
    "sign_sbom",
    "verify_file",
    "verify_sbom",
]

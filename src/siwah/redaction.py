"""Secret broker and redaction helpers for runtime-exposed credentials."""

from __future__ import annotations

import os
import threading
from typing import Any

from .kernel.secrets import redact_data as _kernel_redact_data
from .kernel.secrets import redact_secrets as _kernel_redact_secrets

_LOCK = threading.RLock()
_SECRETS: dict[str, str] = {}
MIN_SECRET_LENGTH = 8


def register_secret(name: str, value: str | None) -> bool:
    """Remember a literal credential value so outputs never echo it."""

    if not value or not name:
        return False
    clean = value.strip()
    if len(clean) < MIN_SECRET_LENGTH or clean == "[REDACTED]":
        return False
    with _LOCK:
        _SECRETS[name] = clean
    return True


def clear_registered_secrets(name: str | None = None) -> None:
    with _LOCK:
        if name is None:
            _SECRETS.clear()
        else:
            _SECRETS.pop(name, None)


def registered_secret_names() -> list[str]:
    with _LOCK:
        return sorted(_SECRETS)


def register_config_secrets(config: Any) -> list[str]:
    """Register literal provider keys from the environment or auth store."""

    provider_map = getattr(config, "providers", None)
    if not isinstance(provider_map, dict):
        return []
    try:
        from .auth import AuthStore

        auth_store = AuthStore()
    except Exception:
        auth_store = None
    registered: list[str] = []
    for provider_name, provider in provider_map.items():
        auth = getattr(provider, "auth", None)
        if auth is None or getattr(auth, "scheme", "bearer") == "none":
            continue
        value: str | None = None
        if auth_store is not None:
            try:
                value = auth_store.get_key(provider_name, auth)
            except Exception:
                value = None
        elif getattr(auth, "env", None):
            value = os.environ.get(auth.env)
        if value and register_secret(f"provider:{provider_name}", value):
            registered.append(f"provider:{provider_name}")
    return registered


def redact_secrets(value: str) -> str:
    """Apply pattern redaction and replace registered literal secrets."""

    if not isinstance(value, str):
        return value
    output = _kernel_redact_secrets(value)
    with _LOCK:
        items = sorted(_SECRETS.items(), key=lambda item: len(item[1]), reverse=True)
    for name, secret in items:
        if secret in output:
            output = output.replace(secret, f"[REDACTED:{name}]")
    return output


def _redact_registered(value: Any) -> Any:
    if isinstance(value, str):
        return redact_secrets(value)
    if isinstance(value, dict):
        return {key: _redact_registered(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_redact_registered(item) for item in value]
    return value


def redact_data(value: Any) -> Any:
    """Recursively sanitize structured data with patterns and registered secrets."""

    return _redact_registered(_kernel_redact_data(value))


__all__ = [
    "clear_registered_secrets",
    "redact_data",
    "redact_secrets",
    "register_config_secrets",
    "register_secret",
    "registered_secret_names",
]

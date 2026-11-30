"""Trusted secret detection shared by admission, persistence and audit."""

from __future__ import annotations

import re
from typing import Any

_SECRET_PATTERNS = [
    re.compile(
        r"-----BEGIN (?P<key_type>(?:RSA |OPENSSH |EC |DSA |ENCRYPTED )?PRIVATE KEY)-----"
        r".*?(?:-----END (?P=key_type)-----|\Z)",
        re.DOTALL,
    ),
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\b(?:gh[pour]_|github_pat_)[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bghs_[A-Za-z0-9_-]{20,}(?:\.[A-Za-z0-9_-]+){0,2}(?![A-Za-z0-9_-])"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
    re.compile(
        r"(?i)\b(?:api[_-]?key|secret|password|token|access_token|refresh_token|client_secret)"
        r"['\"]?\s*[:=]\s*['\"]?[A-Za-z0-9_./+=-]{16,}"
    ),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{16,}"),
]


def secret_marker(value: str) -> str | None:
    """Return a generic marker, never the matched credential."""
    return next(
        ("credential-like value" for pattern in _SECRET_PATTERNS if pattern.search(value)), None
    )


def redact_secrets(value: str) -> str:
    for pattern in _SECRET_PATTERNS:
        value = pattern.sub("[REDACTED]", value)
    return value


def redact_data(value: Any) -> Any:
    """Sanitize text and keyed secret values while preserving JSON structure."""
    if isinstance(value, str):
        return redact_secrets(value)
    if isinstance(value, dict):
        safe = {}
        for key, item in value.items():
            if isinstance(item, str) and secret_marker(f"{key}={item}"):
                scrubbed = redact_secrets(item)
                safe[key] = scrubbed if scrubbed != item else "[REDACTED]"
            else:
                safe[key] = redact_data(item)
        return safe
    if isinstance(value, (list, tuple)):
        return [redact_data(item) for item in value]
    return value


__all__ = ["redact_data", "redact_secrets", "secret_marker"]

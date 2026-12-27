"""Feature-local orchestration settings read from the harness config file."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

from ...paths import config_path

DEFAULT_MAX_CONCURRENCY = 3
MAX_CONCURRENCY_LIMIT = 16
_INVALID_CONCURRENCY = (
    f"subagents.max_concurrency must be an integer between 1 and {MAX_CONCURRENCY_LIMIT}"
)


@dataclass(frozen=True)
class OrchestrationSettings:
    max_concurrency: int = DEFAULT_MAX_CONCURRENCY

    def __post_init__(self) -> None:
        value = self.max_concurrency
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(_INVALID_CONCURRENCY)
        if not 1 <= value <= MAX_CONCURRENCY_LIMIT:
            raise ValueError(_INVALID_CONCURRENCY)


def load_orchestration_settings(path: Path | str | None = None) -> OrchestrationSettings:
    """Read optional orchestration keys without modifying the protected config model."""

    target = Path(path) if path is not None else config_path()
    try:
        raw_text = target.read_text(encoding="utf-8")
    except FileNotFoundError:
        return OrchestrationSettings()
    except OSError as exc:
        raise ValueError(f"Cannot read config {target}: {exc}") from exc
    try:
        data = tomllib.loads(raw_text)
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"Invalid config {target}: {exc}") from exc
    subagents = data.get("subagents")
    if subagents is None:
        return OrchestrationSettings()
    if not isinstance(subagents, dict):
        raise ValueError(f"Invalid config {target}: [subagents] must be a table")
    if "max_concurrency" not in subagents:
        return OrchestrationSettings()
    return OrchestrationSettings(max_concurrency=subagents["max_concurrency"])


__all__ = [
    "DEFAULT_MAX_CONCURRENCY",
    "MAX_CONCURRENCY_LIMIT",
    "OrchestrationSettings",
    "load_orchestration_settings",
]

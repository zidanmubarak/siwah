"""Advisory checks for reliably dangerous configuration combinations."""

from __future__ import annotations

from dataclasses import dataclass

from .config import Config


@dataclass(frozen=True)
class ConfigWarning:
    code: str
    message: str


def config_warnings(config: Config) -> list[ConfigWarning]:
    """Return non-fatal warnings for settings that commonly break long runs."""

    warnings: list[ConfigWarning] = []
    context = config.context
    if context.auto_compact_percent > 85:
        warnings.append(
            ConfigWarning(
                "late_compaction",
                f"context.auto_compact_percent={context.auto_compact_percent:g}; compaction above "
                "85% lets long sessions grow expensive before summarizing",
            )
        )
    return warnings

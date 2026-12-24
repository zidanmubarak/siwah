"""Advisory checks for cost and reliability traps in loaded configuration."""

from __future__ import annotations

from dataclasses import dataclass

from .config import Config


@dataclass(frozen=True)
class ConfigWarning:
    code: str
    message: str


def config_warnings(config: Config) -> list[ConfigWarning]:
    """Return non-fatal warnings for settings that commonly waste money or runs."""

    warnings: list[ConfigWarning] = []
    agent = config.agent
    context = config.context
    if agent.interactive_max_steps <= 0 and agent.interactive_max_spend is None:
        warnings.append(
            ConfigWarning(
                "unbounded_interactive",
                "interactive runs have no step or spend cap; set agent.interactive_max_steps "
                "(for example 120) or agent.interactive_max_spend",
            )
        )
    if context.keep_recent_tool_results > 12:
        warnings.append(
            ConfigWarning(
                "many_inline_tool_results",
                f"context.keep_recent_tool_results={context.keep_recent_tool_results}; keeping "
                "more than 12 full results inflates every request and weakens prompt caching",
            )
        )
    if context.auto_compact_percent > 85:
        warnings.append(
            ConfigWarning(
                "late_compaction",
                f"context.auto_compact_percent={context.auto_compact_percent:g}; compaction above "
                "85% lets long sessions grow expensive before summarizing",
            )
        )
    if context.max_context_tokens is None:
        warnings.append(
            ConfigWarning(
                "no_context_cap",
                "context.max_context_tokens is unset; long sessions can grow up to the model's "
                "advertised window instead of a cost-aware cap",
            )
        )
    elif context.max_context_tokens > 250_000:
        warnings.append(
            ConfigWarning(
                "large_context_cap",
                f"context.max_context_tokens={context.max_context_tokens}; budgets above 250000 "
                "raise per-request cost sharply on long sessions",
            )
        )
    if agent.effort == "max":
        warnings.append(
            ConfigWarning(
                "max_effort",
                "agent.effort=max can produce very large reasoning output; use high unless the "
                "task genuinely needs maximum effort",
            )
        )
    return warnings

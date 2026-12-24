from __future__ import annotations

from siwah.config import AgentConfig, Config, ContextConfig
from siwah.config_audit import config_warnings


def test_config_warnings_flag_costly_defaults() -> None:
    config = Config(
        agent=AgentConfig(interactive_max_steps=0, interactive_max_spend=None, effort="max"),
        context=ContextConfig(
            keep_recent_tool_results=50,
            auto_compact_percent=95,
            max_context_tokens=None,
        ),
    )
    codes = {warning.code for warning in config_warnings(config)}
    assert codes == {
        "unbounded_interactive",
        "many_inline_tool_results",
        "late_compaction",
        "no_context_cap",
        "max_effort",
    }


def test_config_warnings_accept_bounded_settings() -> None:
    config = Config(
        agent=AgentConfig(
            interactive_max_steps=120,
            interactive_max_spend=2.0,
            step_extension=50,
            max_steps_ceiling=240,
            effort="high",
        ),
        context=ContextConfig(
            keep_recent_tool_results=8,
            auto_compact_percent=65,
            max_context_tokens=150_000,
        ),
    )
    assert config_warnings(config) == []

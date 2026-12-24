from __future__ import annotations

from siwah.config import Config, ContextConfig
from siwah.config_audit import config_warnings


def test_config_warnings_flag_late_compaction() -> None:
    config = Config(context=ContextConfig(auto_compact_percent=95))
    codes = {warning.code for warning in config_warnings(config)}
    assert codes == {"late_compaction"}


def test_config_warnings_accept_default_settings() -> None:
    config = Config(
        context=ContextConfig(
            keep_recent_tool_results=8,
            auto_compact_percent=65,
            max_context_tokens=None,
        )
    )
    assert config_warnings(config) == []

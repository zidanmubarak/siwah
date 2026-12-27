from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from siwah.cli.main import app

REPO_ROOT = Path(__file__).resolve().parents[1]
COMMANDS_DIR = REPO_ROOT / "src" / "siwah" / "cli" / "commands"

HELP_SURFACES = (
    ["--help"],
    ["auth", "--help"],
    ["models", "--help"],
    ["skills", "--help"],
    ["memory", "--help"],
    ["kernel", "--help"],
    ["mcp", "--help"],
    ["plugin", "--help"],
    ["cron", "--help"],
    ["worktree", "--help"],
    ["workflow", "--help"],
    ["policy", "--help"],
    ["sandbox", "--help"],
    ["extension", "--help"],
    ["sbom", "--help"],
    ["run", "--help"],
    ["review", "--help"],
    ["serve", "--help"],
    ["acp", "--help"],
    ["supervise", "--help"],
    ["rollback", "--help"],
    ["audit", "--help"],
    ["trace", "--help"],
    ["export", "--help"],
    ["doctor", "--help"],
    ["clean", "--help"],
    ["install-tui", "--help"],
    ["update", "--help"],
    ["uninstall", "--help"],
    ["openapi", "--help"],
)

HEAVY_MODULES = (
    "httpx",
    "siwah.auth",
    "siwah.config",
    "siwah.config_audit",
    "siwah.core.cron",
    "siwah.core.loop",
    "siwah.core.storage",
    "siwah.extensions",
    "siwah.harness.memory",
    "siwah.harness.skill_sources",
    "siwah.harness.skills",
    "siwah.kernel",
    "siwah.mcp.client",
    "siwah.plugins",
    "siwah.providers.registry",
    "siwah.providers.profiles",
    "siwah.server.app",
    "siwah.tui_install",
    "siwah.uninstall",
    "siwah.update",
)


def test_help_surfaces_render_without_loading_runtime_modules():
    code = f"""
import sys
from typer.testing import CliRunner
from siwah.cli.main import app

runner = CliRunner()
for args in {HELP_SURFACES!r}:
    result = runner.invoke(app, args)
    assert result.exit_code == 0, (args, result.output)
    assert "Usage:" in result.output, (args, result.output)
loaded = [name for name in {HEAVY_MODULES!r} if name in sys.modules]
assert not loaded, loaded
"""
    process = subprocess.run(
        [sys.executable, "-c", code],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert process.returncode == 0, process.stdout + process.stderr


def test_top_level_help_lists_command_groups_without_hidden_commands():
    result = CliRunner().invoke(app, ["--help"])
    assert result.exit_code == 0
    for name in (
        "run",
        "review",
        "auth",
        "models",
        "skills",
        "memory",
        "kernel",
        "mcp",
        "plugin",
        "cron",
        "worktree",
        "workflow",
        "policy",
        "sandbox",
        "extension",
        "sbom",
        "doctor",
        "clean",
        "install-tui",
        "update",
        "uninstall",
        "openapi",
    ):
        assert name in result.output
    assert "supervise" not in result.output


def test_invalid_arguments_preserve_exit_codes_and_messages():
    runner = CliRunner()

    bad_ui = runner.invoke(app, ["--ui", "bogus"])
    assert bad_ui.exit_code == 2
    assert "--ui must be tui or plain" in bad_ui.output

    plain = runner.invoke(app, ["--ui", "plain"])
    assert plain.exit_code == 0
    assert 'Plain mode: use `siwah run "<prompt>" --ui plain`.' in plain.output

    missing_prompt = runner.invoke(app, ["run"])
    assert missing_prompt.exit_code == 2
    assert "Missing argument" in missing_prompt.output

    unknown = runner.invoke(app, ["not-a-command"])
    assert unknown.exit_code == 2
    assert "No such command" in unknown.output


def test_main_facade_preserves_compatibility_exports_and_overrides(monkeypatch):
    from siwah import auth, config
    from siwah.cli import context as cli_context
    from siwah.cli import main as cli_main
    from siwah.cli.app import app as root_app
    from siwah.cli.commands import daemon as daemon_commands
    from siwah.cli.commands import run as run_commands
    from siwah.providers.registry import ProviderRegistry

    assert cli_main.app is root_app
    assert callable(cli_main.main)
    assert cli_main.run is run_commands.run
    assert cli_main.serve is daemon_commands.serve
    assert cli_main.console is cli_context.console
    assert cli_main.Config is config.Config
    assert cli_main.AuthStore is auth.AuthStore
    assert cli_main.ProviderRegistry is ProviderRegistry
    with pytest.raises(AttributeError):
        _ = cli_main.missing_cli_export

    sentinel = object()
    monkeypatch.setattr(cli_main, "load_config", lambda: sentinel)
    assert cli_context.load_config() is sentinel


def test_command_modules_do_not_import_each_other_or_the_facade():
    failures: list[str] = []
    package_parts = ["siwah", "cli", "commands"]
    for path in sorted(COMMANDS_DIR.glob("*.py")):
        if path.name == "__init__.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            targets: list[str] = []
            if isinstance(node, ast.Import):
                targets = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                if node.level == 0:
                    base = (node.module or "").split(".") if node.module else []
                else:
                    base = package_parts[: len(package_parts) - (node.level - 1)]
                    if node.module:
                        base += node.module.split(".")
                full = ".".join(base)
                if full:
                    targets = [full]
            for target in targets:
                if target == "siwah.cli.main" or target.startswith("siwah.cli.main."):
                    failures.append(f"{path.name}: imports facade {target}")
                if target == "siwah.cli.commands" or target.startswith("siwah.cli.commands."):
                    failures.append(f"{path.name}: imports command module {target}")
    assert not failures, failures

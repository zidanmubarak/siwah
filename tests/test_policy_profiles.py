from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from siwah.cli.main import app
from siwah.config import PermissionRule, PermissionsConfig
from siwah.permissions.policy import PermissionPolicy, PermissionRequest


def _policy(tmp_path: Path, **config) -> PermissionPolicy:
    workspace = tmp_path / "repo"
    workspace.mkdir(exist_ok=True)
    return PermissionPolicy(workspace, PermissionsConfig(**config))


def test_read_only_profile_denies_mutating_and_network_kinds(tmp_path):
    policy = _policy(tmp_path, profile="read-only", mode="yolo")
    assert policy.check(PermissionRequest(tool="read_file", kind="read", preview="read")) == "allow"
    assert (
        policy.check(PermissionRequest(tool="write_file", kind="write", preview="write")) == "deny"
    )
    assert policy.check(PermissionRequest(tool="bash", kind="bash", preview="bash")) == "deny"
    assert (
        policy.check(PermissionRequest(tool="web_fetch", kind="network", preview="fetch")) == "deny"
    )
    decision, reason = policy.evaluate(PermissionRequest(tool="bash", kind="bash", preview="x"))
    assert decision == "deny" and "read-only" in reason


def test_ci_profile_allows_write_and_bash_but_denies_network(tmp_path):
    policy = _policy(tmp_path, profile="ci", mode="ask")
    assert policy.check(PermissionRequest(tool="write_file", kind="write", preview="w")) == "allow"
    assert policy.check(PermissionRequest(tool="bash", kind="bash", preview="b")) == "allow"
    assert policy.check(PermissionRequest(tool="web_fetch", kind="network", preview="n")) == "deny"


def test_unattended_profile_still_enforces_guard_and_catastrophic_rules(tmp_path):
    policy = _policy(tmp_path, profile="unattended", mode="ask")
    assert policy.check(PermissionRequest(tool="bash", kind="bash", preview="b")) == "allow"
    assert policy.check(PermissionRequest(tool="web_fetch", kind="network", preview="n")) == "allow"
    assert (
        policy.check(PermissionRequest(tool="bash", kind="bash", preview="rm", command="rm -rf /"))
        == "deny"
    )
    assert (
        policy.check(PermissionRequest(tool="read_file", kind="read", preview="env", path=".env"))
        == "deny"
    )


def test_network_off_profile_only_denies_network(tmp_path):
    policy = _policy(tmp_path, profile="network-off", mode="ask")
    assert policy.check(PermissionRequest(tool="web_fetch", kind="network", preview="n")) == "deny"
    assert policy.check(PermissionRequest(tool="write_file", kind="write", preview="w")) == "ask"
    assert policy.check(PermissionRequest(tool="read_file", kind="read", preview="r")) == "allow"


def test_no_secrets_profile_denies_environment_dump_commands(tmp_path):
    policy = _policy(tmp_path, profile="no-secrets", mode="yolo")
    assert (
        policy.check(PermissionRequest(tool="bash", kind="bash", preview="env", command="printenv"))
        == "deny"
    )
    assert (
        policy.check(PermissionRequest(tool="bash", kind="bash", preview="env", command="env"))
        == "deny"
    )
    assert (
        policy.check(PermissionRequest(tool="bash", kind="bash", preview="set", command="set"))
        == "deny"
    )
    assert (
        policy.check(
            PermissionRequest(
                tool="bash", kind="bash", preview="pwsh", command="Get-ChildItem Env:"
            )
        )
        == "deny"
    )
    assert (
        policy.check(
            PermissionRequest(tool="bash", kind="bash", preview="echo", command="echo hello")
        )
        == "allow"
    )


def test_domain_rules_match_exact_and_subdomains(tmp_path):
    policy = _policy(
        tmp_path,
        mode="ask",
        rules=[
            PermissionRule(tool="web_fetch", domain="example.com", decision="allow"),
            PermissionRule(tool="web_fetch", domain="*.evil.test", decision="deny"),
        ],
    )
    assert (
        policy.check(
            PermissionRequest(
                tool="web_fetch", kind="network", preview="x", domain="api.example.com"
            )
        )
        == "allow"
    )
    assert (
        policy.check(
            PermissionRequest(tool="web_fetch", kind="network", preview="x", domain="evil.test")
        )
        == "ask"
    )
    assert (
        policy.check(
            PermissionRequest(tool="web_fetch", kind="network", preview="x", domain="cdn.evil.test")
        )
        == "deny"
    )
    # A URL command supplies the domain when the caller did not set it explicitly.
    assert (
        policy.check(
            PermissionRequest(
                tool="web_fetch",
                kind="network",
                preview="x",
                command="https://docs.example.com/page",
            )
        )
        == "allow"
    )


def test_policy_test_cli_outputs_and_exit_codes(tmp_path):
    runner = CliRunner()
    allowed = runner.invoke(
        app,
        [
            "policy",
            "test",
            "--profile",
            "read-only",
            "--kind",
            "write",
            "--tool",
            "write_file",
            "--cwd",
            str(tmp_path),
            "--expect",
            "deny",
            "--json",
        ],
    )
    assert allowed.exit_code == 0, allowed.output
    payload = json.loads(allowed.output)
    assert payload["decision"] == "deny"
    assert payload["profile"] == "read-only"
    assert "read-only" in payload["reason"]

    mismatch = runner.invoke(
        app,
        [
            "policy",
            "test",
            "--profile",
            "read-only",
            "--kind",
            "write",
            "--cwd",
            str(tmp_path),
            "--expect",
            "allow",
        ],
    )
    assert mismatch.exit_code == 1
    assert mismatch.output.startswith("deny:")

    invalid = runner.invoke(app, ["policy", "test", "--profile", "nope"])
    assert invalid.exit_code == 2

"""CLI command group."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

import typer

policy_app = typer.Typer(help="Inspect and test the permission policy.", no_args_is_help=True)


@policy_app.command("test")
def policy_test(
    profile: str = typer.Option("default", "--profile", help="Permission profile."),
    mode: str = typer.Option("ask", "--mode", help="ask | auto-edit | yolo."),
    tool: str = typer.Option("bash", "--tool", help="Tool name to evaluate."),
    kind: str = typer.Option("bash", "--kind", help="read | write | bash | network | user."),
    path: str | None = typer.Option(None, "--path", help="Path for the request."),
    command: str | None = typer.Option(None, "--command", help="Command or URL for the request."),
    domain: str | None = typer.Option(None, "--domain", help="Network domain for the request."),
    preview: str = typer.Option("policy test", "--preview", help="Preview text."),
    cwd: Path | None = typer.Option(None, "--cwd", help="Workspace directory."),
    expect: str | None = typer.Option(
        None, "--expect", help="Exit 1 unless the decision is allow, ask, or deny."
    ),
    json_output: bool = typer.Option(False, "--json", help="Print a JSON result."),
) -> None:
    """Evaluate one permission request and print the decision and reason."""

    from ...config import PermissionsConfig
    from ...permissions.policy import (
        POLICY_PROFILES,
        PermissionPolicy,
        PermissionRequest,
    )

    if profile not in POLICY_PROFILES:
        typer.echo("--profile must be " + ", ".join(POLICY_PROFILES), err=True)
        raise typer.Exit(2)
    if mode not in {"ask", "auto-edit", "yolo"}:
        typer.echo("--mode must be ask, auto-edit, or yolo", err=True)
        raise typer.Exit(2)
    if kind not in {"read", "write", "bash", "network", "user"}:
        typer.echo("--kind must be read, write, bash, network, or user", err=True)
        raise typer.Exit(2)
    if expect is not None and expect not in {"allow", "ask", "deny"}:
        typer.echo("--expect must be allow, ask, or deny", err=True)
        raise typer.Exit(2)
    workspace = (cwd or Path.cwd()).resolve()
    config = PermissionsConfig(mode=cast(Any, mode), profile=cast(Any, profile))
    policy = PermissionPolicy(workspace, config)
    request = PermissionRequest(
        tool=tool,
        kind=cast(Any, kind),
        preview=preview,
        path=path,
        command=command,
        domain=domain,
    )
    decision, reason = policy.evaluate(request)
    payload = {
        "decision": decision,
        "reason": reason,
        "profile": profile,
        "mode": mode,
        "tool": tool,
        "kind": kind,
        "path": path,
        "command": command,
        "domain": domain,
    }
    if json_output:
        typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        typer.echo(f"{decision}: {reason}")
    if expect is not None and decision != expect:
        raise typer.Exit(1)

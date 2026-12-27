"""CLI command group."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

import typer

sandbox_app = typer.Typer(help="Inspect the command sandbox backend.", no_args_is_help=True)


@sandbox_app.command("check")
def sandbox_check(
    backend: str = typer.Option(
        "auto", "--backend", help="auto | docker | bwrap | seatbelt | windows-job | wsl | local."
    ),
    cwd: Path | None = typer.Option(None, "--cwd", help="Workspace directory."),
    json_output: bool = typer.Option(False, "--json", help="Print JSON."),
) -> None:
    """Report which sandbox backend is selected and whether it is available."""

    import sys

    from pydantic import ValidationError

    from ...config import SandboxConfig
    from ...sandbox import Sandbox

    try:
        config = SandboxConfig(enabled=True, backend=cast(Any, backend))
        selected = Sandbox(config, cwd=cwd or Path.cwd()).backend()
    except ValidationError as exc:
        typer.echo(f"Invalid sandbox backend: {backend}", err=True)
        raise typer.Exit(2) from exc
    available = not selected.startswith("missing-")
    payload = {
        "requested": backend,
        "backend": selected,
        "available": available,
        "platform": sys.platform,
    }
    if json_output:
        typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        typer.echo(f"{selected} ({'available' if available else 'unavailable'})")
    if not available:
        raise typer.Exit(1)

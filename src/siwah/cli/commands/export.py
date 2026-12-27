"""CLI command group."""

from __future__ import annotations

import asyncio
import os
import subprocess
from pathlib import Path
from typing import cast, get_args

import typer

from .. import context


def export_session(
    session_id: str,
    format_: str = typer.Option(
        "markdown", "--format", help="markdown, json, jsonl, html, patch, or handoff."
    ),
    output: Path | None = typer.Option(None, "--output", "-o", help="Create a new file."),
) -> None:
    """Export a stored session. Without --output, print its content."""
    from ...core.session_export import ExportFormat, render_session_export
    from ...server.runtime import DaemonRuntime

    if format_ not in get_args(ExportFormat):
        raise typer.BadParameter(
            "Choose markdown, json, jsonl, html, patch, or handoff", param_hint="--format"
        )

    async def load_export():
        runtime = DaemonRuntime(context.load_config())
        try:
            session = runtime.get_session(session_id)
            if session is None:
                raise ValueError("Session not found.")
            return render_session_export(
                runtime.store, session, cast(ExportFormat, format_), runtime.changes
            )
        finally:
            await runtime.close()

    try:
        result = asyncio.run(load_export())
        if output is not None:
            fd = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
                handle.write(result.content)
    except (ValueError, context.ConfigError, OSError, subprocess.SubprocessError) as exc:
        typer.echo(f"Export failed: {exc}", err=True)
        raise typer.Exit(2) from exc
    for warning in result.warnings:
        typer.echo(warning, err=True)
    if output is None:
        typer.echo(result.content, nl=False)
    else:
        typer.echo(f"Saved {output}")

"""CLI command group."""

from __future__ import annotations

import asyncio

import typer

from .. import context


def serve(
    host: str | None = typer.Option(None, "--host"),
    port: int | None = typer.Option(None, "--port"),
) -> None:
    """Start the daemon and local HTTP + SSE API."""
    raise typer.Exit(context.run_daemon(host=host, port=port))


def acp() -> None:
    """Serve the Agent Client Protocol over stdio."""
    from ...acp import AcpServer

    try:
        config = context.load_config()
    except context.ConfigError as exc:
        typer.echo(f"Config error: {exc}", err=True)
        raise typer.Exit(2) from exc
    store = context.Store()
    server = AcpServer(config, store)
    try:
        asyncio.run(server.serve())
    finally:
        store.close()


def supervise() -> None:
    """Supervise the daemon: verify kernel, boot, and recover on failure."""
    from ..supervise import run_supervisor

    raise typer.Exit(run_supervisor())

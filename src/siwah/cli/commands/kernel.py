"""CLI command group."""

from __future__ import annotations

import json

import typer
from rich.table import Table

from .. import context
from ..context import console

kernel_app = typer.Typer(help="Inspect and verify the protected kernel.", no_args_is_help=True)


def rollback(
    tag: str | None = typer.Argument(None, help="Healthy snapshot tag; default latest."),
) -> None:
    """Restore protected kernel paths from a healthy snapshot tag."""

    result = context.rollback_to_tag(context.repo_root(), tag)
    context.audit_event(
        "rollback.manual",
        {"tag": result.tag, "ok": result.ok, "detail": result.detail},
    )
    if not result.ok:
        typer.echo(f"rollback failed: {result.detail}", err=True)
        raise typer.Exit(1)
    status = context.verify_manifest(context.repo_root())
    typer.echo(f"rolled back to {result.tag}")
    typer.echo(status.summary())
    if status.present and not status.ok:
        raise typer.Exit(1)


@kernel_app.command("verify")
def kernel_verify() -> None:
    """Verify the committed kernel manifest."""

    status = context.verify_manifest(context.repo_root())
    typer.echo(status.summary())
    if not status.present:
        raise typer.Exit(2)
    if not status.ok:
        raise typer.Exit(1)


@kernel_app.command("manifest")
def kernel_manifest(
    write: bool = typer.Option(False, "--write", help="Regenerate kernel.manifest.json."),
) -> None:
    """Show or regenerate the kernel manifest."""

    repo = context.repo_root()
    if write:
        target, data = context.write_manifest(repo)
        context.audit_event("manifest.written", {"path": str(target), "hash": data["hash"]})
        typer.echo(f"wrote {target}")
        typer.echo(f"hash {data['hash']}")
        return
    status = context.verify_manifest(repo)
    typer.echo(
        json.dumps(
            {"path": str(context.manifest_path(repo)), "summary": status.summary()}, indent=2
        )
    )
    if status.present and not status.ok:
        raise typer.Exit(1)


def audit(limit: int = typer.Option(20, "--limit", min=1, max=500)) -> None:
    """Show the newest kernel audit events."""

    events = context.read_events(limit=limit)
    if not events:
        typer.echo("no audit events")
        return
    for event in events:
        typer.echo(json.dumps(event, ensure_ascii=False))


def trace(
    session_id: str = typer.Argument(..., help="Session id."),
    limit: int = typer.Option(200, "--limit", min=1, max=10_000),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Show per-step model traces for a session."""

    store = context.Store()
    try:
        session = store.get_session(session_id)
        if session is None:
            typer.echo(f"Unknown session: {session_id}", err=True)
            raise typer.Exit(2)
        events = store.list_traces(session_id, limit=limit)
    finally:
        store.close()
    if as_json:
        typer.echo(json.dumps(events, indent=2, ensure_ascii=False))
        return
    table = Table(title=f"trace · {session_id}", box=None)
    table.add_column("step")
    table.add_column("model")
    table.add_column("latency", justify="right")
    table.add_column("tokens", justify="right")
    table.add_column("allowance", justify="right")
    table.add_column("tools")
    for event in events:
        table.add_row(
            str(event["step_id"]),
            str(event.get("model") or "-"),
            f"{float(event.get('latency_ms') or 0):.0f}ms",
            f"{event.get('input_tokens', 0)}/{event.get('output_tokens', 0)}",
            f"{float(event.get('allowance') or 0):.8f}",
            ",".join(event.get("tool_names") or []),
        )
    console.print(table)
    if not events:
        typer.echo("(no trace events)")

"""CLI command group."""

from __future__ import annotations

import json
from pathlib import Path

import typer

from .. import context
from ..context import console

memory_app = typer.Typer(help="Inspect layered memory.", no_args_is_help=True)


@memory_app.command("lessons")
def memory_lessons(
    query: str | None = typer.Option(None, "--query", help="Search lessons by keyword."),
    cwd: Path | None = typer.Option(None, "--cwd"),
) -> None:
    """Show private experience lessons or search them."""
    context.ensure_harness()
    workspace = (cwd or Path.cwd()).expanduser().resolve()
    lessons = (
        context.search_lessons(workspace, query)
        if query
        else sorted(context.read_lessons(workspace), key=lambda item: item.created, reverse=True)
    )
    typer.echo(context.format_lessons(lessons))


@memory_app.command("profile")
def memory_profile(
    set_values: list[str] | None = typer.Option(
        None, "--set", help="Set a profile field: key=value. Repeatable."
    ),
) -> None:
    """Show or update the durable local user profile."""
    if set_values:
        updates: dict[str, str] = {}
        for item in set_values:
            key, separator, value = item.partition("=")
            if not separator or not key.strip():
                typer.echo(f"Invalid profile field: {item}", err=True)
                raise typer.Exit(2)
            updates[key.strip()] = value.strip()
        try:
            context.update_profile(**updates)
        except (OSError, ValueError) as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(2) from exc
    typer.echo(json.dumps(context.read_profile(), indent=2, ensure_ascii=False))


@memory_app.command("review")
def memory_review(
    dedupe: bool = typer.Option(False, "--dedupe", help="Remove exact duplicate entries."),
    cwd: Path | None = typer.Option(None, "--cwd"),
) -> None:
    """Report duplicate and same-key-conflicting memory entries."""
    context.ensure_harness()
    workspace = (cwd or Path.cwd()).expanduser().resolve()
    if dedupe:
        typer.echo(json.dumps(context.dedupe_memory(workspace, apply=True), indent=2))
        return
    findings = [item.as_dict() for item in context.review_memory(workspace)]
    if not findings:
        typer.echo("Memory looks consistent.")
        return
    typer.echo(json.dumps(findings, indent=2))


@memory_app.command("show")
def memory_show(cwd: Path | None = typer.Option(None, "--cwd")) -> None:
    """Show user, project, and quick memory."""
    context.ensure_harness()
    workspace = (cwd or Path.cwd()).expanduser().resolve()
    snapshot = context.read_memory(workspace)
    for title, item in (
        ("user", snapshot.user),
        ("project", snapshot.project),
        ("quick", snapshot.quick),
    ):
        console.print(f"[bold]{title}[/bold] ({item.path})")
        console.print(item.content or "(empty)")
        console.print()

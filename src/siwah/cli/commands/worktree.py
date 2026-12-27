"""CLI command group."""

from __future__ import annotations

from pathlib import Path

import typer

worktree_app = typer.Typer(help="Manage isolated session worktrees.", no_args_is_help=True)


@worktree_app.command("create")
def worktree_create(
    cwd: Path | None = typer.Option(None, "--cwd", help="Repository directory."),
    name: str | None = typer.Option(None, "--name", help="Short worktree name."),
) -> None:
    """Create a persistent worktree and print its path."""

    from ...core.worktrees import SessionWorktree, SessionWorktreeError

    workspace = cwd.expanduser().resolve() if cwd is not None else Path.cwd().resolve()
    try:
        worktree = SessionWorktree.create(workspace, name)
    except SessionWorktreeError as exc:
        typer.echo(f"Cannot create worktree: {exc}", err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"{worktree.path}\t{worktree.branch}")


@worktree_app.command("list")
def worktree_list(
    cwd: Path | None = typer.Option(None, "--cwd", help="Repository directory."),
) -> None:
    """List siwah session worktrees."""

    from ...core.worktrees import SessionWorktreeError, list_worktrees

    workspace = cwd.expanduser().resolve() if cwd is not None else Path.cwd().resolve()
    try:
        worktrees = list_worktrees(workspace)
    except SessionWorktreeError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    if not worktrees:
        typer.echo("No siwah worktrees.")
        return
    for worktree in worktrees:
        typer.echo(f"{worktree.branch}\t{worktree.path}")


@worktree_app.command("remove")
def worktree_remove(
    name: str = typer.Argument(..., help="Worktree name or branch."),
    cwd: Path | None = typer.Option(None, "--cwd", help="Repository directory."),
    force: bool = typer.Option(False, "--force", help="Remove even with uncommitted changes."),
) -> None:
    """Remove a siwah session worktree."""

    from ...core.worktrees import SessionWorktreeError, find_worktree

    workspace = cwd.expanduser().resolve() if cwd is not None else Path.cwd().resolve()
    try:
        worktree = find_worktree(workspace, name)
        worktree.remove(force=force)
    except SessionWorktreeError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"Removed {worktree.branch}")


@worktree_app.command("merge")
def worktree_merge(
    name: str = typer.Argument(..., help="Worktree name or branch."),
    cwd: Path | None = typer.Option(None, "--cwd", help="Repository directory."),
) -> None:
    """Merge a committed siwah worktree branch into the current branch."""

    from ...core.worktrees import SessionWorktreeError, find_worktree

    workspace = cwd.expanduser().resolve() if cwd is not None else Path.cwd().resolve()
    try:
        worktree = find_worktree(workspace, name)
        output = worktree.merge()
    except SessionWorktreeError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    typer.echo(output)

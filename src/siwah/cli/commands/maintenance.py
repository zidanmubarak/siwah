"""CLI command group."""

from __future__ import annotations

import json
import os
import shutil
import sys
from dataclasses import asdict
from pathlib import Path

import typer

from ...version import __version__
from .. import context
from ..context import console


def doctor() -> None:
    """Check local configuration and runtime readiness."""
    context.ensure_home()
    problems = 0
    console.print(f"siwah {__version__}")
    console.print(f"home: {context.siwah_home()}")
    config_ok = True
    try:
        config = context.load_config()
    except context.ConfigError as exc:
        console.print(f"[red]config error:[/red] {exc}")
        config = context.Config()
        config_ok = False
        problems += 1
    console.print(
        f"config: {context.config_path()} ({'exists' if context.config_path().exists() else 'missing'})"
    )
    if config_ok:
        for warning in context.config_warnings(config):
            console.print(f"[yellow]config warning:[/yellow] {warning.message}")
    kernel_status = context.verify_manifest(context.repo_root())
    console.print(f"kernel: {kernel_status.summary()}")
    if kernel_status.present and not kernel_status.ok:
        problems += 1
    console.print(
        f"auth: {context.auth_path()} ({'exists' if context.auth_path().exists() else 'missing'})"
    )
    context.ensure_harness()
    console.print(f"harness: {context.harness_dir()} (skills={len(context.list_skills())})")
    project_harness = Path.cwd() / ".siwah"
    if project_harness.is_dir():
        console.print(
            f"project harness: {project_harness} "
            f"(skills={len(list((project_harness / 'skills').glob('*/SKILL.md')))}, "
            f"subagents={len(list((project_harness / 'subagents').glob('*.md')))}, "
            f"commands={len(list((project_harness / 'commands').glob('*.md')))})"
        )
    if not config.providers:
        console.print("[yellow]no providers configured[/yellow]")
    store = context.AuthStore()
    for name, provider in config.providers.items():
        env_name = provider.auth.env
        env_set = bool(env_name and os.environ.get(env_name))
        credential = (
            "none"
            if provider.auth.scheme == "none"
            else "chatgpt"
            if context.supports_chatgpt_login(provider) and context._chatgpt_connected()
            else "missing"
            if context.supports_chatgpt_login(provider)
            else "env"
            if env_set
            else "file"
            if store.configured(name)
            else "missing"
        )
        console.print(f"provider {name}: {provider.api}, credential={credential}")
    try:
        store_db = context.Store()
        report = context.inspect_home(store_db)
        store_db.close()
        console.print(f"state db: ok ({context.state_path()})")
        console.print(
            f"artifacts: checkpoints={len(report.checkpoint_dirs)} "
            f"({len(report.checkpoint_orphans)} orphaned), "
            f"trajectories={len(report.trajectory_files)} "
            f"({len(report.trajectory_orphans)} orphaned), "
            f"tool_outputs={len(report.tool_output_dirs)}"
        )
        if report.orphan_count:
            console.print(
                "[yellow]orphaned session artifacts found; run "
                "`siwah clean --sessions` (or --dry-run first).[/yellow]"
            )
        if report.log_bytes:
            console.print(f"logs: daemon.log {report.log_bytes / 1024:.1f} KiB")
        if report.tui_binary:
            staged = "yes" if report.tui_staged else "no"
            console.print(f"tui: {report.tui_binary} (staged update: {staged})")
        if report.harness_dirty:
            console.print(
                f"harness git: {len(report.harness_dirty)} changed path(s) "
                f"({', '.join(report.harness_dirty[:3])}"
                f"{', ...' if len(report.harness_dirty) > 3 else ''})"
            )
        console.print(f"mcp: {report.mcp_servers} server(s) configured")
    except Exception as exc:
        console.print(f"[red]state db error:[/red] {exc}")
        problems += 1
    console.print(f"bun: {shutil.which('bun') or 'not found (TUI source build)'}")
    if config.roles.main:
        console.print(f"main model: {config.roles.main}")
    else:
        console.print(
            "[yellow]main model not configured for headless runs; the TUI "
            "chooses a model per session (use --model or \\[roles].main for "
            "`siwah run`).[/yellow]"
        )
    if problems:
        raise typer.Exit(1)


def clean(
    sessions: bool = typer.Option(
        True, "--sessions/--no-sessions", help="Remove orphaned session artifacts."
    ),
    logs: bool = typer.Option(False, "--logs", help="Rotate daemon.log when it is large."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Show what would be removed."),
    yes: bool = typer.Option(False, "--yes", help="Do not ask for confirmation."),
) -> None:
    """Remove stale local artifacts under ~/.siwah."""
    store = context.Store()
    try:
        removed: list[Path] = []
        if sessions:
            report = context.inspect_home(store)
            count = report.orphan_count
            if (
                count
                and not dry_run
                and not yes
                and not typer.confirm(f"Remove {count} orphaned session artifact(s)?")
            ):
                raise typer.Exit(1)
            removed = context.prune_orphans(store, dry_run=dry_run)
            for path in removed[:50]:
                typer.echo(f"{'would remove' if dry_run else 'removed'} {path}")
            if len(removed) > 50:
                typer.echo(f"... and {len(removed) - 50} more")
            if not removed:
                typer.echo("No orphaned session artifacts.")
        if logs:
            rotated = context.rotate_daemon_log(dry_run=dry_run)
            if rotated:
                typer.echo(f"{'would rotate' if dry_run else 'rotated'} {rotated}")
            else:
                typer.echo("daemon.log is missing or below the rotation threshold.")
    finally:
        store.close()


def install_tui(
    force: bool = typer.Option(False, "--force", help="Download even if a binary is present."),
    version: str | None = typer.Option(
        None, "--version", help="Release version to download; defaults to this siwah version."
    ),
) -> None:
    """Download the platform TUI binary from the matching GitHub release."""
    try:
        path = context.ensure_tui_binary(version=version, force=force)
    except context.TuiInstallError as exc:
        typer.echo(f"Could not install the TUI: {exc}", err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"TUI installed to {path}")


def update(
    apply: bool = typer.Option(
        False, "--apply", help="Fast-forward the checkout and rebuild the TUI."
    ),
    refresh: bool = typer.Option(False, "--refresh", help="Ignore the cached version check."),
    json_output: bool = typer.Option(False, "--json", help="Print JSON."),
) -> None:
    """Check GitHub for a newer siwah version, or install it."""
    if apply:
        result = context.apply_update()
        if json_output:
            typer.echo(json.dumps(asdict(result), indent=2))
        else:
            console.print(("✓ " if result.ok else "✗ ") + result.detail)
            for step in result.steps:
                console.print(f"  · {step}")
            if result.ok and result.restart_required:
                console.print("Restart siwah to use the new version.")
        if not result.ok:
            raise typer.Exit(1)
        return
    status = context.check_for_update(refresh=refresh)
    if json_output:
        typer.echo(json.dumps(asdict(status), indent=2))
        return
    if status.error:
        console.print(f"[yellow]update check:[/yellow] {status.error}")
    if status.latest is None:
        console.print(f"siwah {status.current}; no remote version found")
        return
    if status.available:
        console.print(f"siwah {status.current} → {status.latest} available")
        if status.can_apply:
            console.print("Run `siwah update --apply` or `/update` in the TUI.")
        else:
            console.print(status.detail or "Run `siwah update --apply` to install the update.")
    else:
        console.print(f"siwah {status.current} is up to date (latest {status.latest}).")


def uninstall(
    purge: bool = typer.Option(
        False,
        "--purge",
        help="Delete ~/.siwah, including sessions, memory, credentials, and the source checkout.",
    ),
    keep_data: bool = typer.Option(False, "--keep-data", help="Keep ~/.siwah and private data."),
    keep_tui: bool = typer.Option(False, "--keep-tui", help="Keep the downloaded TUI binary."),
    keep_source: bool = typer.Option(
        False, "--keep-source", help="With --purge, keep the ~/.siwah/src checkout."
    ),
    yes: bool = typer.Option(False, "--yes", "-y", help="Do not prompt."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Show the plan without changing files."),
) -> None:
    """Remove the TUI and local data, then print the package-removal command."""
    if purge and keep_data:
        typer.echo("--purge and --keep-data cannot be combined", err=True)
        raise typer.Exit(2)
    data_confirmed = False
    if not purge and not keep_data and not yes and not dry_run and sys.stdin.isatty():
        purge = typer.confirm(
            f"Also delete all siwah data in {context.siwah_home()}? "
            "This removes sessions, memory, credentials, and the source checkout.",
            default=False,
        )
        data_confirmed = True
    if purge and not yes and not dry_run and not data_confirmed:
        if not sys.stdin.isatty():
            typer.echo("Pass --yes to confirm --purge in a non-interactive shell.", err=True)
            raise typer.Exit(2)
        typer.confirm(
            f"Permanently delete {context.siwah_home()}? This cannot be undone.",
            default=False,
            abort=True,
        )
    try:
        plan = context.build_uninstall_plan(
            purge=purge,
            keep_source=keep_source,
            keep_tui=keep_tui,
        )
    except context.UninstallError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc

    for line in context.plan_lines(plan):
        typer.echo(line)
    if dry_run:
        return

    result = context.execute_plan(plan)
    for path in result.removed:
        typer.echo(f"removed: {path}")
    for error in result.errors:
        typer.echo(f"error: {error}", err=True)
    for note in result.notes:
        typer.echo(f"note: {note}")
    if result.errors:
        raise typer.Exit(1)

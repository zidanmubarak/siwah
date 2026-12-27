"""CLI command group."""

from __future__ import annotations

import asyncio
import contextlib
import json
from datetime import datetime
from pathlib import Path

import typer
from rich.table import Table

from .. import context
from ..context import console

cron_app = typer.Typer(help="Schedule local agent jobs.", no_args_is_help=True)


def _cron_time(value: str | None) -> str:
    if not value:
        return "-"
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return value
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone()
    return parsed.strftime("%Y-%m-%d %H:%M")


def _cron_allow(values: list[str] | None) -> list[str]:
    allowed: list[str] = []
    for value in values or []:
        for item in value.split(","):
            normalized = item.strip().lower()
            if not normalized:
                continue
            if normalized not in {"bash", "write", "network"}:
                raise context.CronError(
                    f"unknown permission kind {normalized!r}; use bash, write, or network"
                )
            if normalized not in allowed:
                allowed.append(normalized)
    return allowed


@cron_app.command("add")
def cron_add(
    schedule: str = typer.Option(..., "--schedule", "-s", help="Five-field cron expression."),
    cwd: Path = typer.Option(..., "--cwd", help="Explicit workspace for the job."),
    prompt: str = typer.Option(..., "--prompt", "-p", help="Prompt sent on each run."),
    job_id: str | None = typer.Option(None, "--id", help="Stable job id."),
    model: str | None = typer.Option(None, "--model", help="provider/model-id override."),
    max_steps: int | None = typer.Option(None, "--max-steps", help="Model-step limit."),
    max_allowance: float | None = typer.Option(
        None, "--max-allowance", help="Per-run allowance cap."
    ),
    timeout_s: float | None = typer.Option(None, "--timeout-s", help="Wall-clock timeout."),
    allow: list[str] | None = typer.Option(
        None,
        "--allow",
        help="Grant bash, write, or network; repeatable. Read tools are always allowed.",
    ),
    disabled: bool = typer.Option(False, "--disabled", help="Store the job without scheduling it."),
) -> None:
    """Add a local scheduled job (read-only unless --allow grants more)."""

    try:
        config = context.load_config()
    except context.ConfigError as exc:
        typer.echo(f"Config error: {exc}", err=True)
        raise typer.Exit(2) from exc
    workspace = cwd.expanduser().resolve()
    if not workspace.is_dir():
        typer.echo(f"Workspace does not exist: {workspace}", err=True)
        raise typer.Exit(2)
    if model is None and config.roles.main is None:
        typer.echo(
            "No model configured. Pass --model provider/model-id or set [roles].main "
            f"in {context.config_path()}.",
            err=True,
        )
        raise typer.Exit(2)
    try:
        schedule_value = context.parse_schedule(schedule)
        kinds = _cron_allow(allow)
    except context.CronError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc
    upcoming = context.next_run(schedule_value, datetime.now().astimezone())
    if upcoming is None:
        typer.echo("Schedule has no next run within five years", err=True)
        raise typer.Exit(2)
    job = context.CronJob(
        id=job_id or context.make_job_id(prompt),
        schedule=schedule_value.expression,
        cwd=str(workspace),
        prompt=prompt,
        model=model,
        enabled=not disabled,
        allow=kinds,
        max_steps=max_steps if max_steps is not None else config.cron.max_steps,
        max_allowance=(max_allowance if max_allowance is not None else config.cron.max_allowance),
        timeout_s=timeout_s if timeout_s is not None else config.cron.timeout_s,
        next_run_at=upcoming.isoformat(),
    )
    try:
        context.CronStore().add(job)
    except context.CronError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc
    typer.echo(f"Added cron job {job.id}")
    typer.echo(f"schedule:   {job.schedule}")
    typer.echo(f"workspace:  {job.cwd}")
    typer.echo(f"next run:   {_cron_time(job.next_run_at)} (local)")
    typer.echo(
        "permissions: read-only" if not job.allow else f"permissions: read, {', '.join(job.allow)}"
    )
    typer.echo(f"limits:     {job.max_steps} steps, ${job.max_allowance:.4f}, {job.timeout_s:g}s")
    if not config.cron.enabled:
        typer.echo(
            "Automatic runs are off. Set [cron] enabled = true in "
            f"{context.config_path()} and restart the daemon (`siwah serve`)."
        )


@cron_app.command("list")
def cron_list(
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """List local scheduled jobs."""

    try:
        state = context.CronStore().load()
    except context.CronError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc
    if json_output:
        typer.echo(json.dumps(state.model_dump(mode="json"), indent=2, ensure_ascii=False))
        return
    if not state.jobs:
        typer.echo("No cron jobs. Add one with:")
        typer.echo(
            '  siwah cron add --schedule "0 9 * * *" --cwd <repo> --prompt "..." --allow bash'
        )
        return
    table = Table(title="siwah cron jobs")
    table.add_column("id")
    table.add_column("schedule")
    table.add_column("next")
    table.add_column("state")
    table.add_column("last")
    table.add_column("workspace")
    table.add_column("prompt")
    for job in sorted(state.jobs, key=lambda item: item.next_run_at or ""):
        table.add_row(
            job.id,
            job.schedule,
            _cron_time(job.next_run_at),
            "enabled" if job.enabled else "disabled",
            job.last_status or "-",
            job.cwd,
            context.redact_secrets(job.prompt)[:40].replace("\n", " "),
        )
    console.print(table)


@cron_app.command("run")
def cron_run(
    job_id: str = typer.Argument(..., help="Job id to run now."),
    json_output: bool = typer.Option(False, "--json", help="Emit the run record as JSON."),
) -> None:
    """Run one job immediately. This does not wait for its schedule."""

    cron_store = context.CronStore()
    try:
        job = cron_store.get(job_id)
    except context.CronError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc
    if job is None:
        typer.echo(f"Unknown cron job: {job_id}", err=True)
        raise typer.Exit(2)
    try:
        config = context.load_config()
    except context.ConfigError as exc:
        typer.echo(f"Config error: {exc}", err=True)
        raise typer.Exit(2) from exc
    context.ensure_home()
    store = context.Store()
    registry = context.ProviderRegistry(config, context.AuthStore())
    router = context.RoleRouter(config, registry)
    renderer = None if json_output else context.PlainRenderer()

    async def execute() -> context.CronRun:
        try:
            return await context.execute_job(
                job,
                config=config,
                store=store,
                router=router,
                emit=renderer.emit if renderer is not None else None,
            )
        finally:
            await registry.aclose()
            store.close()

    if not json_output and not job.enabled:
        typer.echo("note: job is disabled; running manually.")
    try:
        with context.run_lock(timeout_s=job.timeout_s + 120.0, wait_s=2.0):
            record = asyncio.run(execute())

            def mutate(item: context.CronJob) -> None:
                upcoming = context.next_run(
                    context.parse_schedule(item.schedule), datetime.now().astimezone()
                )
                context.apply_run(
                    item,
                    record,
                    next_run_at=upcoming.isoformat() if upcoming is not None else None,
                )

            with contextlib.suppress(context.CronError):
                cron_store.update_job(job.id, mutate, allowance=record.allowance)
    except context.CronBusy as exc:
        typer.echo(f"Cron is busy: {exc}", err=True)
        raise typer.Exit(2) from exc
    except context.CronError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc
    except KeyboardInterrupt:
        typer.echo("Aborted.", err=True)
        raise typer.Exit(130) from None
    except Exception as exc:
        typer.echo(f"cron run failed: {exc}", err=True)
        raise typer.Exit(1) from exc
    if json_output:
        typer.echo(json.dumps(record.model_dump(mode="json"), indent=2, ensure_ascii=False))
    else:
        typer.echo(
            f"cron {job.id}: {record.status} in {record.steps} step(s), "
            f"allowance ${record.allowance:.6f}"
        )
        if record.session_id:
            typer.echo(f"session: {record.session_id}")
        if record.error:
            typer.echo(f"error: {record.error}", err=True)
    if record.status != "ok":
        raise typer.Exit(1)


@cron_app.command("remove")
def cron_remove(job_id: str = typer.Argument(..., help="Job id to remove.")) -> None:
    """Remove one scheduled job."""

    try:
        removed = context.CronStore().remove(job_id)
    except context.CronError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc
    if not removed:
        typer.echo(f"Unknown cron job: {job_id}", err=True)
        raise typer.Exit(2)
    typer.echo(f"Removed cron job {job_id}")


@cron_app.command("enable")
def cron_enable(job_id: str = typer.Argument(..., help="Job id to enable.")) -> None:
    """Enable one job and schedule its next run."""

    cron_store = context.CronStore()

    def mutate(job: context.CronJob) -> None:
        job.enabled = True
        upcoming = context.next_run(
            context.parse_schedule(job.schedule), datetime.now().astimezone()
        )
        if upcoming is not None:
            job.next_run_at = upcoming.isoformat()

    try:
        job = cron_store.update_job(job_id, mutate)
    except context.CronError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc
    if job is None:
        typer.echo(f"Unknown cron job: {job_id}", err=True)
        raise typer.Exit(2)
    typer.echo(f"Enabled cron job {job_id}; next run {_cron_time(job.next_run_at)} (local)")


@cron_app.command("disable")
def cron_disable(job_id: str = typer.Argument(..., help="Job id to disable.")) -> None:
    """Disable one job without removing it."""

    try:
        job = context.CronStore().set_enabled(job_id, False)
    except context.CronError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc
    if job is None:
        typer.echo(f"Unknown cron job: {job_id}", err=True)
        raise typer.Exit(2)
    typer.echo(f"Disabled cron job {job_id}")

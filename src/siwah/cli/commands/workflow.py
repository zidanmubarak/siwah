"""CLI command group."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import typer

from .. import context

workflow_app = typer.Typer(help="Run declarative multi-agent workflows.", no_args_is_help=True)


@workflow_app.command("validate")
def workflow_validate(file: Path = typer.Argument(..., help="Workflow JSON or TOML file.")) -> None:
    """Validate a workflow and print its execution layers."""

    from ...core.workflows import WorkflowError, load_workflow, workflow_plan

    try:
        workflow = load_workflow(file)
        layers = workflow_plan(workflow)
    except WorkflowError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"{workflow.name}: {len(workflow.steps)} step(s)")
    for index, layer in enumerate(layers, 1):
        typer.echo(f"  layer {index}: {', '.join(layer)}")


@workflow_app.command("run")
def workflow_run(
    file: Path = typer.Argument(..., help="Workflow JSON or TOML file."),
    cwd: Path | None = typer.Option(None, "--cwd", help="Workspace directory."),
    model: str | None = typer.Option(None, "--model", help="provider/model-id override."),
    permission: str = typer.Option("auto-edit", "--permission", help="ask | auto-edit | yolo."),
    max_allowance: float | None = typer.Option(
        None, "--max-allowance", help="Shared spending cap for all workflow steps."
    ),
    json_output: bool = typer.Option(False, "--json", help="Print the final result as JSON."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Print the plan without running."),
) -> None:
    """Run a declarative workflow with parallel DAG steps."""

    from ...core.workflows import WorkflowError, load_workflow, run_workflow, workflow_plan

    try:
        workflow = load_workflow(file)
        layers = workflow_plan(workflow)
    except WorkflowError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc
    if dry_run:
        if json_output:
            typer.echo(json.dumps({"name": workflow.name, "layers": layers}))
        else:
            typer.echo(f"{workflow.name}: {len(workflow.steps)} step(s)")
            for index, layer in enumerate(layers, 1):
                typer.echo(f"  layer {index}: {', '.join(layer)}")
        return
    if permission not in {"ask", "auto-edit", "yolo"}:
        typer.echo("--permission must be ask, auto-edit, or yolo", err=True)
        raise typer.Exit(2)
    if max_allowance is not None and max_allowance <= 0:
        typer.echo("--max-allowance must be greater than 0", err=True)
        raise typer.Exit(2)
    try:
        config = context.load_config()
    except context.ConfigError as exc:
        typer.echo(f"Config error: {exc}", err=True)
        raise typer.Exit(2) from exc
    if model is None and config.roles.main is None:
        typer.echo(
            "No model configured. Pass --model provider/model-id or set [roles].main "
            f"in {context.config_path()}.",
            err=True,
        )
        raise typer.Exit(2)
    workspace = cwd.expanduser().resolve() if cwd is not None else Path.cwd().resolve()
    if not workspace.is_dir():
        typer.echo(f"Workspace does not exist: {workspace}", err=True)
        raise typer.Exit(2)
    config = config.model_copy(
        update={
            "permissions": config.permissions.model_copy(update={"mode": permission}),
        }
    )
    context.ensure_home()
    try:
        result = asyncio.run(
            run_workflow(
                workflow,
                workspace=workspace,
                config=config,
                model_override=model,
                max_allowance=max_allowance,
            )
        )
    except WorkflowError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    if json_output:
        typer.echo(json.dumps(result.model_dump(mode="json"), ensure_ascii=False))
    else:
        for item in result.steps:
            typer.echo(f"[{item.id}] {item.status}")
            if item.text:
                typer.echo(item.text)
            if item.error:
                typer.echo(f"error: {item.error}", err=True)
            if item.worktree_path:
                typer.echo(f"worktree: {item.worktree_path} ({item.worktree_branch})")
    if result.status != "completed":
        raise typer.Exit(1)

"""CLI command group."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import typer

from .. import context


def review(
    base: str | None = typer.Option(None, "--base", help="Review changes since this git revision."),
    staged: bool = typer.Option(False, "--staged", help="Review staged changes only."),
    commit: str | None = typer.Option(None, "--commit", help="Review one commit."),
    pr: int | None = typer.Option(None, "--pr", help="Review a GitHub pull request (needs gh)."),
    model: str | None = typer.Option(None, "--model", help="provider/model-id override."),
    cwd: Path | None = typer.Option(None, "--cwd", help="Workspace directory."),
    output_format: str = typer.Option("markdown", "--format", help="markdown | json | sarif."),
    json_output: bool = typer.Option(False, "--json", help="Shortcut for --format json."),
    fail_on: str = typer.Option(
        "none", "--fail-on", help="Exit 1 on findings at or above this severity: P0-P3."
    ),
    max_steps: int = typer.Option(20, "--max-steps", help="Hard model-step limit."),
    max_allowance: float | None = typer.Option(
        None, "--max-allowance", help="Cap provider-reported allowance or USD cost."
    ),
) -> None:
    """Review a diff with a read-only agent and report findings."""

    from ...core.code_review import (
        ReviewError,
        build_review_prompt,
        collect_diff,
        exceeds_fail_on,
        parse_review_output,
        render_markdown,
        render_sarif,
    )
    from ...core.loop import AgentLoop
    from ...tools.base import ToolRegistry
    from ...tools.runtime import default_tools

    try:
        config = context.load_config()
    except context.ConfigError as exc:
        typer.echo(f"Config error: {exc}", err=True)
        raise typer.Exit(2) from exc
    if json_output:
        output_format = "json"
    if output_format not in {"markdown", "json", "sarif"}:
        typer.echo("--format must be markdown, json, or sarif", err=True)
        raise typer.Exit(2)
    if fail_on.lower() not in {"none", "p0", "p1", "p2", "p3"}:
        typer.echo("--fail-on must be none, P0, P1, P2, or P3", err=True)
        raise typer.Exit(2)
    if max_allowance is not None and max_allowance <= 0:
        typer.echo("--max-allowance must be greater than 0", err=True)
        raise typer.Exit(2)
    if model is None and config.roles.main is None:
        typer.echo(
            "No model configured. Pass --model provider/model-id or set [roles].main "
            f"in {context.config_path()}.",
            err=True,
        )
        raise typer.Exit(2)
    workspace = cwd.expanduser().resolve() if cwd is not None else Path.cwd().resolve()
    try:
        diff = collect_diff(workspace, base=base, staged=staged, commit=commit, pr=pr)
    except ReviewError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc
    if not diff.text.strip():
        if output_format == "json":
            typer.echo(json.dumps({"summary": "No changes to review.", "findings": []}))
        elif output_format == "sarif":
            typer.echo(json.dumps(render_sarif(parse_review_output(""))))
        else:
            typer.echo("No changes to review.")
        return

    read_only_names = {
        "read_file",
        "read_notebook",
        "glob",
        "grep",
        "repo_map",
        "symbols",
        "refs",
        "lsp_diagnostics",
        "lsp_definition",
        "lsp_hover",
        "view_image",
        "read_pdf",
        "tool_output",
        "recall",
        "lesson_search",
        "skill_list",
        "skill_view",
        "self_status",
        "memory_review",
    }
    tools = [tool for tool in default_tools() if tool.name in read_only_names]
    config = config.model_copy(
        update={
            "permissions": config.permissions.model_copy(update={"mode": "yolo"}),
            "agent": config.agent.model_copy(update={"effort": config.agent.effort}),
        }
    )
    context.ensure_home()
    store = context.Store()
    registry = context.ProviderRegistry(config, context.AuthStore())
    router = context.RoleRouter(config, registry)
    agent = AgentLoop(
        config=config,
        store=store,
        router=router,
        tools=ToolRegistry(tools),
    )
    session = store.create_session(
        cwd=str(workspace),
        model=model or config.roles.main,
        title=f"review: {diff.source}",
    )
    prompt = build_review_prompt(diff, workspace)

    async def execute():
        try:
            return await agent.run(
                session,
                prompt,
                emit=lambda _event, _data: asyncio.sleep(0),
                permission_resolver=None,
                ask_user=None,
                model_override=model,
                max_steps=max_steps,
                max_allowance=max_allowance,
            )
        finally:
            close_jobs = getattr(agent, "close_jobs", None)
            if close_jobs is not None:
                await close_jobs()
            await registry.aclose()
            store.close()

    try:
        result = asyncio.run(execute())
    except KeyboardInterrupt:
        typer.echo("Aborted.", err=True)
        raise typer.Exit(130) from None
    if result.aborted:
        typer.echo("Review aborted.", err=True)
        raise typer.Exit(130)
    if result.error:
        typer.echo(f"Review failed: {result.error}", err=True)
        raise typer.Exit(1)
    report = parse_review_output(result.text)
    if output_format == "json":
        typer.echo(json.dumps(report.to_dict(), ensure_ascii=False))
    elif output_format == "sarif":
        typer.echo(json.dumps(render_sarif(report), ensure_ascii=False))
    else:
        typer.echo(render_markdown(report))
    if exceeds_fail_on(report, fail_on):
        raise typer.Exit(1)

"""CLI command group."""

from __future__ import annotations

import asyncio
import io
from pathlib import Path
from typing import Any

import typer

from .. import context


def run(
    prompt: str = typer.Argument(..., help="Task for the agent."),
    json_output: bool = typer.Option(False, "--json", help="Emit NDJSON events."),
    model: str | None = typer.Option(None, "--model", help="provider/model-id override."),
    permission: str | None = typer.Option(None, "--permission", help="ask | auto-edit | yolo"),
    auto: bool = typer.Option(
        False,
        "--auto",
        "--bypass",
        help="Auto-approve tool permissions (same as --permission yolo).",
    ),
    effort: str | None = typer.Option(
        None,
        "--effort",
        help="Reasoning effort: minimal | low | medium | high | xhigh | max.",
    ),
    cwd: Path | None = typer.Option(None, "--cwd", help="Workspace directory."),
    max_steps: int | None = typer.Option(
        None, "--max-steps", help="Hard model-step limit; 0 disables the cap."
    ),
    max_allowance: float | None = typer.Option(
        None,
        "--max-allowance",
        help="Cap provider-reported allowance or USD cost for this run.",
    ),
    ultra: int | None = typer.Option(
        None, "--ultra", min=2, max=5, help="Run N best-of-N attempts in git worktrees."
    ),
    worktree: bool = typer.Option(
        False, "--worktree", help="Run the session in a fresh git worktree."
    ),
    worktree_name: str | None = typer.Option(
        None, "--worktree-name", help="Name for the new worktree branch."
    ),
    show_reasoning: bool = typer.Option(
        False, "--show-reasoning", help="Print reasoning deltas in plain mode."
    ),
    ui: str = typer.Option("plain", "--ui", help="plain or json."),
) -> None:
    """Run one task non-interactively."""
    from ...core.best_of_n import BestOfN, BestOfNResult
    from ...core.loop import AgentLoop, RunResult
    from ...tools.base import ToolRegistry
    from ...tools.runtime import default_tools

    try:
        config = context.load_config()
    except context.ConfigError as exc:
        typer.echo(f"Config error: {exc}", err=True)
        raise typer.Exit(2) from exc
    if ui not in {"plain", "json"}:
        typer.echo("--ui must be plain or json", err=True)
        raise typer.Exit(2)
    if ui == "json":
        json_output = True
    if permission:
        if permission not in {"ask", "auto-edit", "yolo"}:
            typer.echo("--permission must be ask, auto-edit, or yolo", err=True)
            raise typer.Exit(2)
        config = config.model_copy(
            update={"permissions": config.permissions.model_copy(update={"mode": permission})}
        )
    if auto:
        config = config.model_copy(
            update={"permissions": config.permissions.model_copy(update={"mode": "yolo"})}
        )
    if effort is not None:
        normalized = effort.strip().lower()
        if normalized not in context.EFFORT_VALUES:
            typer.echo(f"--effort must be {', '.join(context.EFFORT_VALUES)}", err=True)
            raise typer.Exit(2)
        config = config.model_copy(
            update={"agent": config.agent.model_copy(update={"effort": normalized})}
        )
    if max_allowance is not None and max_allowance <= 0:
        typer.echo("--max-allowance must be greater than 0", err=True)
        raise typer.Exit(2)
    spend_limit = max_allowance if max_allowance is not None else config.agent.interactive_max_spend
    workspace = cwd.expanduser().resolve() if cwd is not None else Path.cwd().resolve()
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
    session_worktree = None
    if worktree:
        if ultra is not None:
            typer.echo("--worktree cannot be combined with --ultra", err=True)
            raise typer.Exit(2)
        from ...core.worktrees import SessionWorktree, SessionWorktreeError

        try:
            session_worktree = SessionWorktree.create(workspace, worktree_name)
        except SessionWorktreeError as exc:
            typer.echo(f"Cannot create worktree: {exc}", err=True)
            raise typer.Exit(2) from exc
        workspace = session_worktree.path

    context.ensure_home()
    store = context.Store()
    registry = context.ProviderRegistry(config, context.AuthStore())
    router = context.RoleRouter(config, registry)
    agent = AgentLoop(
        config=config,
        store=store,
        router=router,
        tools=ToolRegistry(default_tools()),
    )
    session = store.create_session(
        cwd=str(workspace),
        model=model or config.roles.main,
        title=prompt[:80],
    )
    renderer: context.PlainRenderer | context.JsonRenderer = (
        context.JsonRenderer()
        if json_output
        else context.PlainRenderer(show_reasoning=show_reasoning)
    )

    async def execute():
        task_budget: context.TaskBudget | None = None
        if ultra is not None and spend_limit is not None:

            async def notify_budget(data: dict[str, Any]) -> None:
                await renderer.emit("budget.warning", data)

            task_budget = context.TaskBudget(spend_limit, notify_budget)

        try:
            if ultra is not None:
                buffers: dict[int, io.StringIO] = {}
                permission_lock = asyncio.Lock()

                async def attempt(path: Path, index: int):
                    child = store.create_session(
                        cwd=str(path),
                        model=model or config.roles.main,
                        title=f"ultra {index + 1}: {prompt[:60]}",
                    )
                    attempt_emit: Any
                    permission_resolver: Any
                    ask_user: Any
                    if json_output:

                        async def json_emit(
                            event_type: str,
                            data: dict[str, Any],
                            _index: int = index,
                            _session_id: str = child.id,
                        ) -> None:
                            await renderer.emit(
                                event_type,
                                {
                                    **data,
                                    "attempt": _index + 1,
                                    "attempt_session_id": _session_id,
                                },
                            )

                        attempt_emit = json_emit
                        permission_resolver = renderer.ask_permission
                        ask_user = None
                    else:
                        buffer = io.StringIO()
                        buffers[index] = buffer
                        attempt_renderer = context.PlainRenderer(
                            show_reasoning=show_reasoning, stream=buffer
                        )
                        prompt_renderer = context.PlainRenderer(
                            show_reasoning=show_reasoning,
                            label=f"[attempt {index + 1}] ",
                        )

                        async def buffered_emit(
                            event_type: str,
                            data: dict[str, Any],
                            _renderer: context.PlainRenderer = attempt_renderer,
                        ) -> None:
                            await _renderer.emit(event_type, data)

                        attempt_emit = buffered_emit

                        async def plain_permission_resolver(
                            request, request_id, _renderer: context.PlainRenderer = prompt_renderer
                        ):
                            async with permission_lock:
                                return await _renderer.ask_permission(request, request_id)

                        async def plain_ask_user(
                            question,
                            tool_call_id=None,
                            _renderer: context.PlainRenderer = prompt_renderer,
                        ):
                            async with permission_lock:
                                return await _renderer.ask_user(question, tool_call_id)

                        permission_resolver = plain_permission_resolver
                        ask_user = plain_ask_user

                    result = await agent.run(
                        child,
                        prompt,
                        emit=attempt_emit,
                        permission_resolver=permission_resolver,
                        ask_user=ask_user,
                        model_override=model,
                        max_steps=max_steps,
                        extend_budget=max_steps is None or max_steps == 0,
                        task_budget=task_budget,
                    )
                    return result.error is None

                result = await BestOfN(workspace, runner=attempt, attempts=ultra).run()
                if not json_output:
                    for item in result.attempts:
                        text = buffers.get(item.index)
                        content = text.getvalue().rstrip() if text is not None else ""
                        typer.echo(
                            f"--- attempt {item.index + 1} "
                            f"({'pass' if item.passed else 'fail'}) ---"
                        )
                        if content:
                            typer.echo(content)
                return result
            result = await agent.run(
                session,
                prompt,
                emit=renderer.emit,
                permission_resolver=renderer.ask_permission,
                ask_user=None if json_output else renderer.ask_user,  # type: ignore[union-attr]
                model_override=model,
                max_steps=max_steps,
                extend_budget=max_steps is None or max_steps == 0,
                max_allowance=spend_limit,
            )
            return result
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
    if session_worktree is not None and not json_output:
        typer.echo(f"[siwah] worktree: {session_worktree.path} (branch {session_worktree.branch})")
    if ultra is not None:
        assert isinstance(result, BestOfNResult)
        if not json_output:
            winner = "no winner" if result.winner is None else f"winner {result.winner + 1}"
            typer.echo(f"best-of-n: {result.status} ({winner})")
            for attempt in result.attempts:
                typer.echo(f"  attempt {attempt.index + 1}: {'pass' if attempt.passed else 'fail'}")
            if result.reason:
                typer.echo(result.reason)
        if result.status != "promoted":
            raise typer.Exit(1)
        return
    assert isinstance(result, RunResult)
    if not json_output:
        usage = result.usage
        typer.echo(
            f"[siwah] {result.steps} step(s), {usage.input_tokens} in / "
            f"{usage.output_tokens} out, allowance ${usage.allowance:.6f}"
        )
    if result.aborted:
        if not json_output:
            typer.echo("[siwah] run aborted", err=True)
        raise typer.Exit(130)
    if result.error:
        if not json_output:
            typer.echo(f"[siwah] {result.error}", err=True)
        raise typer.Exit(1)

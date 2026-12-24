"""siwah command line interface."""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import time
import webbrowser
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast, get_args

import httpx
import typer
from rich.console import Console
from rich.table import Table

from ..adapt.promoter import HarnessRepository, PromotionError
from ..adapt.state import load_state, set_paused
from ..adapt.state import state_path as evolution_state_path
from ..auth import AuthError, AuthStore
from ..config import (
    EFFORT_VALUES,
    Config,
    ConfigError,
    ModelRef,
    add_default_providers,
    default_provider_names,
    load_config,
    update_budget_config,
)
from ..config_audit import config_warnings
from ..core.cron import (
    CronBusy,
    CronError,
    CronJob,
    CronRun,
    CronStore,
    apply_run,
    execute_job,
    make_job_id,
    next_run,
    parse_schedule,
    run_lock,
)
from ..core.storage import Store
from ..core.task_budget import TaskBudget
from ..core.types import Message, ModelInfo, ProviderEvent
from ..harness.bootstrap import ensure_harness
from ..harness.lessons import format_lessons, read_lessons, search_lessons
from ..harness.memory import read_memory, redact_secrets
from ..harness.memory_review import dedupe_memory, review_memory
from ..harness.profile import read_profile, update_profile
from ..harness.skill_sources import (
    SkillCandidate,
    SkillNotFoundError,
    SkillSourceError,
    candidate_stats,
    discover_skills,
    fetch_source,
    install_skill,
    parse_source,
    remove_skill,
    target_root,
    update_skill,
    validate_candidate,
    verify_all,
)
from ..harness.skill_usage import curate, record_event, set_pinned, state_for
from ..harness.skills import (
    list_skills,
    project_skills_dir,
    read_skill,
    skills_dir,
)
from ..harness.skills_lock import (
    LockedSkill,
    SkillLockError,
    read_lock,
    skill_dir,
    verify_skill,
)
from ..kernel import repo_root
from ..kernel.audit import audit_event, read_events
from ..kernel.budget import BudgetGovernor
from ..kernel.manifest import manifest_path, verify_manifest, write_manifest
from ..kernel.snapshot import rollback_to_tag
from ..maintenance import inspect_home, prune_orphans, rotate_daemon_log
from ..mcp.client import (
    McpError,
    McpManager,
    McpToolInfo,
    load_mcp_config,
    mcp_config_path,
    normalize_server,
    save_mcp_config,
    split_command,
)
from ..mcp.oauth import (
    McpAuthRequired,
    McpOAuthError,
    OAuthClient,
    delete_state,
    oauth_state_path,
    oauth_status,
)
from ..paths import (
    auth_path,
    config_path,
    ensure_home,
    harness_dir,
    siwah_home,
    state_path,
)
from ..plugins import (
    PluginError,
    install_plugin,
    list_plugins,
    plugin_capabilities,
    plugin_mcp_servers,
    remove_plugin,
    set_enabled,
    update_plugin,
)
from ..providers.base import ProviderError
from ..providers.chatgpt_auth import ChatGPTAuth, ChatGPTSignInPending
from ..providers.openai_responses import supports_chatgpt_login
from ..providers.openrouter_auth import OpenRouterLogin, supports_browser_login
from ..providers.profiles import (
    ModelProfile,
    load_profile,
    merge_privacy,
    probe_model,
    save_profile,
    set_privacy,
)
from ..providers.registry import ProviderRegistry, RoleRouter
from ..tui_install import TuiInstallError, ensure_tui_binary
from ..uninstall import (
    UninstallError,
    build_uninstall_plan,
    execute_plan,
    plan_lines,
)
from ..update import apply_update, check_for_update
from ..version import __version__
from .entrypoint import configure_streams
from .launch import launch_tui
from .plain_ui import JsonRenderer, PlainRenderer
from .serve import run_daemon

configure_streams()

app = typer.Typer(
    name="siwah",
    help="Self-improving coding agent harness.",
    no_args_is_help=False,
    add_completion=False,
)
auth_app = typer.Typer(help="Manage provider credentials.", no_args_is_help=True)
models_app = typer.Typer(help="List and probe models.", no_args_is_help=True)
skills_app = typer.Typer(
    help="Install, update, verify, and view harness skills.", no_args_is_help=True
)
memory_app = typer.Typer(help="Inspect layered memory.", no_args_is_help=True)
kernel_app = typer.Typer(help="Inspect and verify the protected kernel.", no_args_is_help=True)
mcp_app = typer.Typer(help="Manage MCP servers and tools.", no_args_is_help=True)
plugin_app = typer.Typer(help="Manage declarative plugin bundles.", no_args_is_help=True)
cron_app = typer.Typer(help="Schedule local agent jobs.", no_args_is_help=True)
worktree_app = typer.Typer(help="Manage isolated session worktrees.", no_args_is_help=True)
workflow_app = typer.Typer(help="Run declarative multi-agent workflows.", no_args_is_help=True)
policy_app = typer.Typer(help="Inspect and test the permission policy.", no_args_is_help=True)
benchmark_app = typer.Typer(help="Run local coding benchmark tasks.", no_args_is_help=True)
sandbox_app = typer.Typer(help="Inspect the command sandbox backend.", no_args_is_help=True)
extension_app = typer.Typer(
    help="Inspect and call safe subprocess extensions.", no_args_is_help=True
)
sbom_app = typer.Typer(help="Generate and verify a local SBOM.", no_args_is_help=True)
notifications_app = typer.Typer(help="Read local evolution notifications.", no_args_is_help=True)
app.add_typer(auth_app, name="auth")
app.add_typer(models_app, name="models")
app.add_typer(skills_app, name="skills")
app.add_typer(memory_app, name="memory")
app.add_typer(kernel_app, name="kernel")
app.add_typer(mcp_app, name="mcp")
app.add_typer(plugin_app, name="plugin")
app.add_typer(cron_app, name="cron")
app.add_typer(worktree_app, name="worktree")
app.add_typer(workflow_app, name="workflow")
app.add_typer(policy_app, name="policy")
app.add_typer(benchmark_app, name="benchmark")
app.add_typer(sandbox_app, name="sandbox")
app.add_typer(extension_app, name="extension")
app.add_typer(sbom_app, name="sbom")
app.add_typer(notifications_app, name="notifications")
console = Console()


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"siwah {__version__}")
        raise typer.Exit()


@app.callback(invoke_without_command=True)
def main(
    ctx: typer.Context,
    version: bool = typer.Option(
        False, "--version", callback=_version_callback, is_eager=True, help="Print version."
    ),
    ui: str = typer.Option("tui", "--ui", help="tui or plain."),
    allow_all: bool = typer.Option(
        False,
        "--allow-all",
        "--bypass",
        help="Start the TUI with auto-approved tools (same as /permissions yolo).",
    ),
) -> None:
    if ctx.invoked_subcommand is None:
        if ui == "plain":
            typer.echo('Plain mode: use `siwah run "<prompt>" --ui plain`.')
            return
        if ui != "tui":
            typer.echo("--ui must be tui or plain", err=True)
            raise typer.Exit(2)
        raise typer.Exit(launch_tui(allow_all=allow_all))


@app.command()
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
    from ..adapt.best_of_n import BestOfN, BestOfNResult
    from ..core.loop import AgentLoop, RunResult
    from ..tools.base import ToolRegistry
    from ..tools.runtime import default_tools

    try:
        config = load_config()
    except ConfigError as exc:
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
        if normalized not in EFFORT_VALUES:
            typer.echo(f"--effort must be {', '.join(EFFORT_VALUES)}", err=True)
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
            f"in {config_path()}.",
            err=True,
        )
        raise typer.Exit(2)
    session_worktree = None
    if worktree:
        if ultra is not None:
            typer.echo("--worktree cannot be combined with --ultra", err=True)
            raise typer.Exit(2)
        from ..core.worktrees import SessionWorktree, SessionWorktreeError

        try:
            session_worktree = SessionWorktree.create(workspace, worktree_name)
        except SessionWorktreeError as exc:
            typer.echo(f"Cannot create worktree: {exc}", err=True)
            raise typer.Exit(2) from exc
        workspace = session_worktree.path

    ensure_home()
    store = Store()
    registry = ProviderRegistry(config, AuthStore())
    router = RoleRouter(config, registry)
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
    renderer: PlainRenderer | JsonRenderer = (
        JsonRenderer() if json_output else PlainRenderer(show_reasoning=show_reasoning)
    )

    async def execute():
        task_budget: TaskBudget | None = None
        if ultra is not None and spend_limit is not None:

            async def notify_budget(data: dict[str, Any]) -> None:
                await renderer.emit("budget.warning", data)

            task_budget = TaskBudget(spend_limit, notify_budget)

        try:
            if ultra is not None:
                buffers: dict[int, io.StringIO] = {}
                permission_lock = asyncio.Lock()
                attempt_sessions: list[tuple[str, Any]] = []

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
                        attempt_renderer = PlainRenderer(
                            show_reasoning=show_reasoning, stream=buffer
                        )
                        prompt_renderer = PlainRenderer(
                            show_reasoning=show_reasoning,
                            label=f"[attempt {index + 1}] ",
                        )

                        async def buffered_emit(
                            event_type: str,
                            data: dict[str, Any],
                            _renderer: PlainRenderer = attempt_renderer,
                        ) -> None:
                            await _renderer.emit(event_type, data)

                        attempt_emit = buffered_emit

                        async def plain_permission_resolver(
                            request, request_id, _renderer: PlainRenderer = prompt_renderer
                        ):
                            async with permission_lock:
                                return await _renderer.ask_permission(request, request_id)

                        async def plain_ask_user(
                            question,
                            tool_call_id=None,
                            _renderer: PlainRenderer = prompt_renderer,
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
                    attempt_sessions.append((child.id, result))
                    return result.error is None

                result = await BestOfN(workspace, runner=attempt, attempts=ultra).run()
                from ..canary_feed import record_session_canary

                for child_id, attempt_result in attempt_sessions:
                    report = record_session_canary(
                        config, store, child_id, attempt_result, surface="cli-ultra"
                    )
                    if report is not None and report.get("rolled_back") and not json_output:
                        typer.echo(
                            "[siwah] canary rollback: " + "; ".join(report.get("reasons") or []),
                            err=True,
                        )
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
            if isinstance(result, RunResult):
                from ..canary_feed import record_session_canary

                report = record_session_canary(config, store, session.id, result, surface="cli")
                if report is not None and report.get("rolled_back"):
                    typer.echo(
                        "[siwah] canary rollback: " + "; ".join(report.get("reasons") or []),
                        err=True,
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


@app.command("review")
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

    from ..core.code_review import (
        ReviewError,
        build_review_prompt,
        collect_diff,
        exceeds_fail_on,
        parse_review_output,
        render_markdown,
        render_sarif,
    )
    from ..core.loop import AgentLoop
    from ..tools.base import ToolRegistry
    from ..tools.runtime import default_tools

    try:
        config = load_config()
    except ConfigError as exc:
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
            f"in {config_path()}.",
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
    ensure_home()
    store = Store()
    registry = ProviderRegistry(config, AuthStore())
    router = RoleRouter(config, registry)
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


@worktree_app.command("create")
def worktree_create(
    cwd: Path | None = typer.Option(None, "--cwd", help="Repository directory."),
    name: str | None = typer.Option(None, "--name", help="Short worktree name."),
) -> None:
    """Create a persistent worktree and print its path."""

    from ..core.worktrees import SessionWorktree, SessionWorktreeError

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

    from ..core.worktrees import SessionWorktreeError, list_worktrees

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

    from ..core.worktrees import SessionWorktreeError, find_worktree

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

    from ..core.worktrees import SessionWorktreeError, find_worktree

    workspace = cwd.expanduser().resolve() if cwd is not None else Path.cwd().resolve()
    try:
        worktree = find_worktree(workspace, name)
        output = worktree.merge()
    except SessionWorktreeError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    typer.echo(output)


@workflow_app.command("validate")
def workflow_validate(file: Path = typer.Argument(..., help="Workflow JSON or TOML file.")) -> None:
    """Validate a workflow and print its execution layers."""

    from ..core.workflows import WorkflowError, load_workflow, workflow_plan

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

    from ..core.workflows import WorkflowError, load_workflow, run_workflow, workflow_plan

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
        config = load_config()
    except ConfigError as exc:
        typer.echo(f"Config error: {exc}", err=True)
        raise typer.Exit(2) from exc
    if model is None and config.roles.main is None:
        typer.echo(
            "No model configured. Pass --model provider/model-id or set [roles].main "
            f"in {config_path()}.",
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
    ensure_home()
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
                raise CronError(
                    f"unknown permission kind {normalized!r}; use bash, write, or network"
                )
            if normalized not in allowed:
                allowed.append(normalized)
    return allowed


@policy_app.command("test")
def policy_test(
    profile: str = typer.Option("default", "--profile", help="Permission profile."),
    mode: str = typer.Option("ask", "--mode", help="ask | auto-edit | yolo."),
    tool: str = typer.Option("bash", "--tool", help="Tool name to evaluate."),
    kind: str = typer.Option("bash", "--kind", help="read | write | bash | network | user."),
    path: str | None = typer.Option(None, "--path", help="Path for the request."),
    command: str | None = typer.Option(None, "--command", help="Command or URL for the request."),
    domain: str | None = typer.Option(None, "--domain", help="Network domain for the request."),
    preview: str = typer.Option("policy test", "--preview", help="Preview text."),
    cwd: Path | None = typer.Option(None, "--cwd", help="Workspace directory."),
    expect: str | None = typer.Option(
        None, "--expect", help="Exit 1 unless the decision is allow, ask, or deny."
    ),
    json_output: bool = typer.Option(False, "--json", help="Print a JSON result."),
) -> None:
    """Evaluate one permission request and print the decision and reason."""

    from ..config import PermissionsConfig
    from ..permissions.policy import (
        POLICY_PROFILES,
        PermissionPolicy,
        PermissionRequest,
    )

    if profile not in POLICY_PROFILES:
        typer.echo("--profile must be " + ", ".join(POLICY_PROFILES), err=True)
        raise typer.Exit(2)
    if mode not in {"ask", "auto-edit", "yolo"}:
        typer.echo("--mode must be ask, auto-edit, or yolo", err=True)
        raise typer.Exit(2)
    if kind not in {"read", "write", "bash", "network", "user"}:
        typer.echo("--kind must be read, write, bash, network, or user", err=True)
        raise typer.Exit(2)
    if expect is not None and expect not in {"allow", "ask", "deny"}:
        typer.echo("--expect must be allow, ask, or deny", err=True)
        raise typer.Exit(2)
    workspace = (cwd or Path.cwd()).resolve()
    config = PermissionsConfig(mode=cast(Any, mode), profile=cast(Any, profile))
    policy = PermissionPolicy(workspace, config)
    request = PermissionRequest(
        tool=tool,
        kind=cast(Any, kind),
        preview=preview,
        path=path,
        command=command,
        domain=domain,
    )
    decision, reason = policy.evaluate(request)
    payload = {
        "decision": decision,
        "reason": reason,
        "profile": profile,
        "mode": mode,
        "tool": tool,
        "kind": kind,
        "path": path,
        "command": command,
        "domain": domain,
    }
    if json_output:
        typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        typer.echo(f"{decision}: {reason}")
    if expect is not None and decision != expect:
        raise typer.Exit(1)


@benchmark_app.command("validate")
def benchmark_validate(
    dataset: str = typer.Argument(..., help="JSONL, JSON, or task directory."),
    suite: str = typer.Option(
        "custom", "--suite", help="custom | swebench | terminal-bench | aider-polyglot."
    ),
    repos_dir: Path | None = typer.Option(
        None, "--repos-dir", help="Resolve repo names under this directory."
    ),
    json_output: bool = typer.Option(False, "--json", help="Print a JSON result."),
) -> None:
    """Validate a local benchmark dataset without running it."""

    from ..benchmark import BenchmarkError, load_tasks, validate_tasks

    try:
        tasks = load_tasks(dataset, suite=suite, repos_dir=repos_dir)
    except BenchmarkError as exc:
        if json_output:
            typer.echo(json.dumps({"valid": False, "errors": [str(exc)]}, ensure_ascii=False))
        else:
            typer.echo(f"invalid: {exc}", err=True)
        raise typer.Exit(2) from exc
    errors = validate_tasks(dataset, suite=suite, repos_dir=repos_dir)
    payload = {
        "valid": not errors,
        "suite": suite,
        "count": len(tasks),
        "tasks": [{"id": task.id, "repo": task.repo} for task in tasks],
        "errors": errors,
    }
    if json_output:
        typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        typer.echo(f"{len(tasks)} task(s) valid for suite {suite}")
        for task in tasks:
            typer.echo(f"  {task.id}: {task.repo}")
        for error in errors:
            typer.echo(error, err=True)
    if errors:
        raise typer.Exit(2)


@benchmark_app.command("run")
def benchmark_run(
    dataset: str = typer.Argument(..., help="JSONL, JSON, or task directory."),
    suite: str = typer.Option(
        "custom", "--suite", help="custom | swebench | terminal-bench | aider-polyglot."
    ),
    repos_dir: Path | None = typer.Option(
        None, "--repos-dir", help="Resolve repo names under this directory."
    ),
    model: str | None = typer.Option(None, "--model", help="Model override."),
    permission: str = typer.Option("yolo", "--permission", help="ask | auto-edit | yolo."),
    max_steps: int = typer.Option(20, "--max-steps", min=1),
    max_allowance: float | None = typer.Option(None, "--max-allowance", min=0.000001),
    limit: int | None = typer.Option(None, "--limit", min=1),
    only: str | None = typer.Option(None, "--only", help="Comma-separated task ids."),
    workdir: Path | None = typer.Option(
        None, "--workdir", help="Directory for temporary task workspaces."
    ),
    in_place: bool = typer.Option(
        False, "--in-place", help="Run in each task repo without copying."
    ),
    keep_workspaces: bool = typer.Option(
        False, "--keep-workspaces", help="Keep temporary workspaces after the run."
    ),
    output: Path | None = typer.Option(
        None, "--output", "-o", help="Write the report to a new file."
    ),
    format_: str = typer.Option("markdown", "--format", help="markdown or json."),
    fail_under: float | None = typer.Option(
        None, "--fail-under", help="Exit 1 below this pass rate (0..1)."
    ),
    json_output: bool = typer.Option(False, "--json", help="Print the JSON report to stdout."),
) -> None:
    """Run tasks through the agent loop and verify each with its test command."""

    from ..benchmark import BenchmarkError, BenchmarkRunner, load_tasks, render_markdown
    from ..config import ConfigError, load_config

    if permission not in {"ask", "auto-edit", "yolo"}:
        typer.echo("--permission must be ask, auto-edit, or yolo", err=True)
        raise typer.Exit(2)
    if format_ not in {"markdown", "json"}:
        typer.echo("--format must be markdown or json", err=True)
        raise typer.Exit(2)
    if fail_under is not None and not 0 <= fail_under <= 1:
        typer.echo("--fail-under must be between 0 and 1", err=True)
        raise typer.Exit(2)
    only_ids = [item.strip() for item in only.split(",") if item.strip()] if only else None
    try:
        config = load_config()
        tasks = load_tasks(dataset, suite=suite, repos_dir=repos_dir, limit=limit, only=only_ids)
    except (BenchmarkError, ConfigError) as exc:
        typer.echo(f"Benchmark error: {exc}", err=True)
        raise typer.Exit(2) from exc
    runner = BenchmarkRunner(
        config,
        suite=suite,
        model=model,
        permission_mode=permission,
        max_steps=max_steps,
        max_allowance=max_allowance,
        workdir=workdir,
        in_place=in_place,
        keep_workspaces=keep_workspaces,
    )
    report = asyncio.run(runner.run(tasks, dataset=str(Path(dataset).resolve())))
    markdown = render_markdown(report)
    json_text = report.model_dump_json(indent=2)
    if output is not None:
        try:
            fd = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
                handle.write(json_text + "\n" if format_ == "json" else markdown)
        except OSError as exc:
            typer.echo(f"Benchmark report failed: {exc}", err=True)
            raise typer.Exit(2) from exc
        typer.echo(f"Saved {output}")
    else:
        typer.echo(json_text if json_output else markdown, nl=False)
    if fail_under is not None and report.metrics.pass_rate < fail_under:
        raise typer.Exit(1)


@sandbox_app.command("check")
def sandbox_check(
    backend: str = typer.Option(
        "auto", "--backend", help="auto | docker | bwrap | seatbelt | windows-job | wsl | local."
    ),
    cwd: Path | None = typer.Option(None, "--cwd", help="Workspace directory."),
    json_output: bool = typer.Option(False, "--json", help="Print JSON."),
) -> None:
    """Report which sandbox backend is selected and whether it is available."""

    import sys

    from pydantic import ValidationError

    from ..config import SandboxConfig
    from ..sandbox import Sandbox

    try:
        config = SandboxConfig(enabled=True, backend=cast(Any, backend))
        selected = Sandbox(config, cwd=cwd or Path.cwd()).backend()
    except ValidationError as exc:
        typer.echo(f"Invalid sandbox backend: {backend}", err=True)
        raise typer.Exit(2) from exc
    available = not selected.startswith("missing-")
    payload = {
        "requested": backend,
        "backend": selected,
        "available": available,
        "platform": sys.platform,
    }
    if json_output:
        typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        typer.echo(f"{selected} ({'available' if available else 'unavailable'})")
    if not available:
        raise typer.Exit(1)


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
        config = load_config()
    except ConfigError as exc:
        typer.echo(f"Config error: {exc}", err=True)
        raise typer.Exit(2) from exc
    workspace = cwd.expanduser().resolve()
    if not workspace.is_dir():
        typer.echo(f"Workspace does not exist: {workspace}", err=True)
        raise typer.Exit(2)
    if model is None and config.roles.main is None:
        typer.echo(
            "No model configured. Pass --model provider/model-id or set [roles].main "
            f"in {config_path()}.",
            err=True,
        )
        raise typer.Exit(2)
    try:
        schedule_value = parse_schedule(schedule)
        kinds = _cron_allow(allow)
    except CronError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc
    upcoming = next_run(schedule_value, datetime.now().astimezone())
    if upcoming is None:
        typer.echo("Schedule has no next run within five years", err=True)
        raise typer.Exit(2)
    job = CronJob(
        id=job_id or make_job_id(prompt),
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
        CronStore().add(job)
    except CronError as exc:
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
            f"{config_path()} and restart the daemon (`siwah serve`)."
        )


@cron_app.command("list")
def cron_list(
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """List local scheduled jobs."""

    try:
        state = CronStore().load()
    except CronError as exc:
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
            redact_secrets(job.prompt)[:40].replace("\n", " "),
        )
    console.print(table)


@cron_app.command("run")
def cron_run(
    job_id: str = typer.Argument(..., help="Job id to run now."),
    json_output: bool = typer.Option(False, "--json", help="Emit the run record as JSON."),
) -> None:
    """Run one job immediately. This does not wait for its schedule."""

    cron_store = CronStore()
    try:
        job = cron_store.get(job_id)
    except CronError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc
    if job is None:
        typer.echo(f"Unknown cron job: {job_id}", err=True)
        raise typer.Exit(2)
    try:
        config = load_config()
    except ConfigError as exc:
        typer.echo(f"Config error: {exc}", err=True)
        raise typer.Exit(2) from exc
    ensure_home()
    store = Store()
    registry = ProviderRegistry(config, AuthStore())
    router = RoleRouter(config, registry)
    renderer = None if json_output else PlainRenderer()

    async def execute() -> CronRun:
        try:
            return await execute_job(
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
        with run_lock(timeout_s=job.timeout_s + 120.0, wait_s=2.0):
            record = asyncio.run(execute())

            def mutate(item: CronJob) -> None:
                upcoming = next_run(parse_schedule(item.schedule), datetime.now().astimezone())
                apply_run(
                    item,
                    record,
                    next_run_at=upcoming.isoformat() if upcoming is not None else None,
                )

            with contextlib.suppress(CronError):
                cron_store.update_job(job.id, mutate, allowance=record.allowance)
    except CronBusy as exc:
        typer.echo(f"Cron is busy: {exc}", err=True)
        raise typer.Exit(2) from exc
    except CronError as exc:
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
        removed = CronStore().remove(job_id)
    except CronError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc
    if not removed:
        typer.echo(f"Unknown cron job: {job_id}", err=True)
        raise typer.Exit(2)
    typer.echo(f"Removed cron job {job_id}")


@cron_app.command("enable")
def cron_enable(job_id: str = typer.Argument(..., help="Job id to enable.")) -> None:
    """Enable one job and schedule its next run."""

    cron_store = CronStore()

    def mutate(job: CronJob) -> None:
        job.enabled = True
        upcoming = next_run(parse_schedule(job.schedule), datetime.now().astimezone())
        if upcoming is not None:
            job.next_run_at = upcoming.isoformat()

    try:
        job = cron_store.update_job(job_id, mutate)
    except CronError as exc:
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
        job = CronStore().set_enabled(job_id, False)
    except CronError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc
    if job is None:
        typer.echo(f"Unknown cron job: {job_id}", err=True)
        raise typer.Exit(2)
    typer.echo(f"Disabled cron job {job_id}")


@app.command()
def serve(
    host: str | None = typer.Option(None, "--host"),
    port: int | None = typer.Option(None, "--port"),
) -> None:
    """Start the daemon and local HTTP + SSE API."""
    raise typer.Exit(run_daemon(host=host, port=port))


@app.command()
def acp() -> None:
    """Serve the Agent Client Protocol over stdio."""
    from ..acp import AcpServer

    try:
        config = load_config()
    except ConfigError as exc:
        typer.echo(f"Config error: {exc}", err=True)
        raise typer.Exit(2) from exc
    store = Store()
    server = AcpServer(config, store)
    try:
        asyncio.run(server.serve())
    finally:
        store.close()


@app.command("supervise", hidden=True)
def supervise() -> None:
    """Supervise the daemon: verify kernel, boot, and recover on failure."""
    from .supervise import run_supervisor

    raise typer.Exit(run_supervisor())


@app.command()
def rollback(
    tag: str | None = typer.Argument(None, help="Healthy tag or evo-N; default latest."),
) -> None:
    """Restore protected kernel paths or an evolution harness tag."""

    if tag and tag.startswith("evo-"):
        repo = HarnessRepository(harness_dir())
        try:
            commit = repo.rollback(tag)
        except Exception as exc:
            audit_event("evolve.rollback_manual", {"tag": tag, "ok": False, "detail": str(exc)})
            typer.echo(f"harness rollback failed: {exc}", err=True)
            raise typer.Exit(1) from exc
        audit_event("evolve.rollback_manual", {"tag": tag, "ok": True, "commit": commit})
        typer.echo(f"harness rolled back to {tag} ({commit[:12]})")
        return

    result = rollback_to_tag(repo_root(), tag)
    audit_event(
        "rollback.manual",
        {"tag": result.tag, "ok": result.ok, "detail": result.detail},
    )
    if not result.ok:
        typer.echo(f"rollback failed: {result.detail}", err=True)
        raise typer.Exit(1)
    status = verify_manifest(repo_root())
    typer.echo(f"rolled back to {result.tag}")
    typer.echo(status.summary())
    if status.present and not status.ok:
        raise typer.Exit(1)


@kernel_app.command("verify")
def kernel_verify() -> None:
    """Verify the committed kernel manifest."""

    status = verify_manifest(repo_root())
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

    repo = repo_root()
    if write:
        target, data = write_manifest(repo)
        audit_event("manifest.written", {"path": str(target), "hash": data["hash"]})
        typer.echo(f"wrote {target}")
        typer.echo(f"hash {data['hash']}")
        return
    status = verify_manifest(repo)
    typer.echo(
        json.dumps({"path": str(manifest_path(repo)), "summary": status.summary()}, indent=2)
    )
    if status.present and not status.ok:
        raise typer.Exit(1)


@app.command()
def audit(limit: int = typer.Option(20, "--limit", min=1, max=500)) -> None:
    """Show the newest kernel audit events."""

    events = read_events(limit=limit)
    if not events:
        typer.echo("no audit events")
        return
    for event in events:
        typer.echo(json.dumps(event, ensure_ascii=False))


def _profile_max_output(model: str | None) -> int | None:
    """Return the provider-declared output ceiling for a model, if known."""

    if not model:
        return None
    provider, separator, model_id = model.partition("/")
    if not separator or not model_id:
        return None
    try:
        profile = load_profile(provider, model_id)
    except (OSError, ValueError):
        return None
    if profile.max_output is not None and profile.max_output > 0:
        return profile.max_output
    return None


@app.command()
def evolve(
    action: str | None = typer.Argument(None, help="Subcommand: log."),
    pause: bool = typer.Option(False, "--pause", help="Pause evolution cycles."),
    resume: bool = typer.Option(False, "--resume", help="Resume evolution cycles."),
    reset_cooldown: bool = typer.Option(
        False,
        "--reset-cooldown",
        help="Clear the cooldown after a failed preflight (privacy/config).",
    ),
    seed: bool = typer.Option(False, "--seed", help="Run the synthetic cold-start cycle."),
    live: bool = typer.Option(
        False,
        "--live",
        help=(
            "Probe with the real eval suite. Requires SIWAH_LIVE=1, "
            "a positive --max-allowance, and a model marked training=false."
        ),
    ),
    max_allowance: float | None = typer.Option(
        None, "--max-allowance", help="Per-probe allowance cap for --live."
    ),
    probe_limit: int | None = typer.Option(
        None, "--probe-limit", help="Limit tasks per live probe (smoke runs).", min=1
    ),
    model_option: str | None = typer.Option(
        None, "--model", help="provider/model-id for live reflection and probing."
    ),
    patch_file: Path | None = typer.Option(
        None, "--patch-file", help="Run the Level 2 gate for a unified diff."
    ),
    harness_dir_option: Path | None = typer.Option(
        None, "--harness-dir", help="Override the editable harness directory."
    ),
    weekly_allowance: float | None = typer.Option(
        None, "--weekly-allowance", help="Plan weekly limit in allowance units."
    ),
    limit: int = typer.Option(50, "--limit", min=1, max=500),
) -> None:
    """Run one Level 0-1 evolution cycle, pause it, or show the audit log.

    Live mode uses the configured provider. In PowerShell set the environment
    variable first: `$env:SIWAH_LIVE="1"`. In bash use `export SIWAH_LIVE=1`.
    The selected model needs a privacy profile with `training=false`; create it
    with `siwah models probe <model>` and `siwah models privacy <model>
    --training false` only when the provider contract confirms it.

    Proposal output uses the model profile's `max_output` by default. Set
    `SIWAH_EVOLVE_MAX_TOKENS` to a positive integer for an explicit cap, or to
    `none`/`0` to omit `max_tokens` and use the provider default.
    """
    from ..adapt.engine import EvolutionEngine
    from ..adapt.level2 import Level2Evolver
    from ..adapt.models import Candidate
    from ..adapt.prober import EvalProber, ProbeError
    from ..adapt.promoter import Promoter
    from ..adapt.proposer import LLMProposer, ProposalError
    from ..adapt.reflector import PrivacyError, Reflector
    from ..adapt.synthetic import SeedProposer, SeedReflector, seed_prober

    if action == "log":
        state = load_state()
        typer.echo(f"tag {state.tag or 'evo-0'} · {state.status}")
        events = [
            event
            for event in read_events(limit=limit * 4)
            if str(event.get("event", "")).startswith("evolve.")
        ][-limit:]
        for event in events:
            typer.echo(json.dumps(event, ensure_ascii=False))
        return
    if action is not None:
        if "=" in action or action.upper().startswith("SIWAH_"):
            typer.echo(
                "It looks like you passed an environment assignment as an argument.\n"
                'PowerShell: $env:SIWAH_LIVE="1"\n'
                "bash: export SIWAH_LIVE=1\n"
                "Then rerun: siwah evolve --live --model <provider/model> "
                "--max-allowance <amount>",
                err=True,
            )
        else:
            typer.echo(
                "usage: siwah evolve [log] [--pause|--resume|--reset-cooldown|--seed]",
                err=True,
            )
        raise typer.Exit(2)
    if pause and resume:
        typer.echo("--pause and --resume are mutually exclusive", err=True)
        raise typer.Exit(2)
    if pause:
        set_paused(True)
        audit_event("evolve.paused", {"by": "cli"})
        typer.echo("evolution paused")
        return
    if resume:
        set_paused(False)
        audit_event("evolve.resumed", {"by": "cli"})
        typer.echo("evolution resumed")
        return
    if reset_cooldown:
        if pause or resume or seed or live or patch_file is not None:
            typer.echo("--reset-cooldown cannot be combined with other actions", err=True)
            raise typer.Exit(2)
        try:
            config = load_config()
        except ConfigError as exc:
            typer.echo(f"Config error: {exc}", err=True)
            raise typer.Exit(2) from exc
        BudgetGovernor(config.budget).reset_cooldown()
        audit_event("evolve.cooldown_reset", {"by": "cli"})
        typer.echo("evolution cooldown cleared")
        return
    if patch_file is not None:
        if seed or live:
            typer.echo("--patch-file cannot be combined with --seed or --live", err=True)
            raise typer.Exit(2)
        try:
            config = load_config()
        except ConfigError as exc:
            typer.echo(f"Config error: {exc}", err=True)
            raise typer.Exit(2) from exc
        path = patch_file.expanduser().resolve()
        try:
            diff = path.read_text(encoding="utf-8")
        except OSError as exc:
            typer.echo(f"Cannot read patch: {exc}", err=True)
            raise typer.Exit(2) from exc
        candidate = Candidate(
            id=f"level2-{path.stem}",
            level=2,
            kind="core_code",
            scope="global",
            target_paths=[],
            changes={},
            diff=diff,
            rationale=str(path),
            expected_metric="Level 2 gate",
            risk="core code change",
        )
        result = Level2Evolver(repo_root(), gate=config.gate).run(candidate)
        typer.echo(f"status: {result.status}")
        if result.reason:
            typer.echo(result.reason)
        if result.promotion:
            from ..core_canary import start_core_canary

            start_core_canary(
                result.promotion.tag,
                result.promotion.commit,
                result.promotion.previous_commit,
            )
            typer.echo(f"promoted as {result.promotion.tag}")
            typer.echo(f"core canary active ({config.canary.sessions} sessions)")
        if result.checks:
            typer.echo(json.dumps(result.checks, ensure_ascii=False))
        raise typer.Exit(0 if result.status == "promoted" else 1)
    if live:
        if os.environ.get("SIWAH_LIVE") != "1":
            typer.echo(
                "--live requires SIWAH_LIVE=1.\n"
                'PowerShell: $env:SIWAH_LIVE="1"\n'
                "bash: export SIWAH_LIVE=1\n"
                "Then rerun: siwah evolve --live --model <provider/model> "
                "--max-allowance <amount>",
                err=True,
            )
            raise typer.Exit(2)
        if max_allowance is None or max_allowance <= 0:
            typer.echo(
                "--live requires a positive --max-allowance (for example 0.05)",
                err=True,
            )
            raise typer.Exit(2)
    if not seed and not live:
        typer.echo(
            "Non-seed evolution requires real evaluation: use --live with "
            "SIWAH_LIVE=1 and a positive --max-allowance. "
            "Synthetic evaluation is available only with explicit --seed.",
            err=True,
        )
        raise typer.Exit(2)

    try:
        config = load_config()
    except ConfigError as exc:
        typer.echo(f"Config error: {exc}", err=True)
        raise typer.Exit(2) from exc
    if harness_dir_option is None:
        ensure_harness()
        target_harness = harness_dir()
    else:
        target_harness = harness_dir_option.expanduser().resolve()
        if not target_harness.is_dir():
            typer.echo(f"Harness directory does not exist: {target_harness}", err=True)
            raise typer.Exit(2)
    repo = HarnessRepository(target_harness)
    repo.ensure()
    weekly = weekly_allowance
    if weekly is None:
        raw = os.environ.get("SIWAH_WEEKLY_ALLOWANCE")
        if raw:
            try:
                weekly = float(raw)
            except ValueError:
                typer.echo("SIWAH_WEEKLY_ALLOWANCE must be a number", err=True)
                raise typer.Exit(2) from None
    governor = BudgetGovernor(config.budget, weekly_allowance=weekly)
    model = model_option or config.roles.reflector or config.roles.main or "seed/local"
    eval_model = (
        model_option or config.roles.eval_screen or config.roles.reflector or config.roles.main
    )
    if live and eval_model is None:
        typer.echo(
            "live evolution needs [roles].eval_screen, [roles].reflector, or [roles].main",
            err=True,
        )
        raise typer.Exit(2)

    token_override = os.environ.get("SIWAH_EVOLVE_MAX_TOKENS")
    if token_override is None:
        # No artificial siwah cap: use the provider-declared model maximum when
        # the profile has it. With no profile, omit max_tokens and let the
        # provider choose its default.
        proposal_max_tokens = _profile_max_output(model)
    else:
        normalized = token_override.strip().lower()
        if normalized in {"", "none", "unlimited", "0"}:
            proposal_max_tokens = None
        else:
            try:
                proposal_max_tokens = int(normalized)
            except ValueError:
                typer.echo(
                    "SIWAH_EVOLVE_MAX_TOKENS must be a positive integer, 'none', or 0",
                    err=True,
                )
                raise typer.Exit(2) from None
            if proposal_max_tokens <= 0:
                typer.echo(
                    "SIWAH_EVOLVE_MAX_TOKENS must be a positive integer, 'none', or 0",
                    err=True,
                )
                raise typer.Exit(2)
    store: Store | None = None
    registry: ProviderRegistry | None = None
    model_spent = 0.0
    actual_model: str | None = None

    async def cycle():
        nonlocal store, registry
        cycle_started = time.monotonic()
        if seed:
            reflector = SeedReflector()
            proposer: object = SeedProposer(str(target_harness))
            observations = []
        else:
            if (
                model_option is None
                and config.roles.reflector is None
                and config.roles.main is None
            ):
                raise ConfigError("configure [roles].reflector or [roles].main first")
            registry = ProviderRegistry(config, AuthStore())
            router = RoleRouter(config, registry)

            async def call(prompt: str) -> str:
                nonlocal model_spent, actual_model
                limit = governor.check_cycle(model_spent, time.monotonic() - cycle_started)
                if not limit.allowed:
                    raise ProbeError(limit.reason or "evolution budget exceeded")
                reported_allowance = 0.0

                async def emit(event: ProviderEvent) -> None:
                    nonlocal model_spent, reported_allowance
                    if event.usage is not None:
                        delta = max(0.0, event.usage.allowance - reported_allowance)
                        model_spent += delta
                        reported_allowance += delta

                outcome = await router.stream(
                    "reflector",
                    messages=[Message(role="user", content=prompt)],
                    tools=[],
                    session_id="evolution",
                    emit=emit,
                    model_override=model,
                    temperature=0.0,
                    max_tokens=proposal_max_tokens,
                    require_private=True,
                )
                model_spent += max(0.0, outcome.usage.allowance - reported_allowance)
                actual_model = f"{outcome.provider}/{outcome.model}"
                audit_event(
                    "evolve.model_call",
                    {
                        "model": actual_model,
                        "allowance": max(reported_allowance, outcome.usage.allowance),
                        "max_tokens": proposal_max_tokens,
                    },
                )
                limit = governor.check_cycle(model_spent, time.monotonic() - cycle_started)
                if not limit.allowed:
                    raise ProbeError(limit.reason or "evolution budget exceeded")
                return outcome.text or ""

            reflector = Reflector(call, model_used=lambda: actual_model)
            proposer = LLMProposer(call)
            observations = None
            store = Store()
        prober = (
            EvalProber(
                eval_dir=None,
                config=config,
                auth=AuthStore(),
                model=str(eval_model),
                tier="t2",
                max_steps=16,
                max_allowance=float(max_allowance or 0.0),
                runs_per_task=1,
                limit=probe_limit,
            )
            if live
            else seed_prober()
        )
        engine = EvolutionEngine(
            target_harness,
            reflector=reflector,
            proposer=proposer,
            prober=prober,
            promoter=Promoter(repo),
            governor=governor,
            gate=config.gate,
            canary=config.canary,
            model=model,
            store=store,
            state_file=evolution_state_path(),
            model_allowance=lambda: model_spent,
        )
        try:
            return await engine.run_once(observations)
        finally:
            if registry is not None:
                await registry.aclose()
            if store is not None:
                store.close()

    try:
        result = asyncio.run(cycle())
    except (
        ConfigError,
        ProposalError,
        PrivacyError,
        ProbeError,
        PromotionError,
        ProviderError,
    ) as exc:
        typer.echo(f"evolution failed: {exc}", err=True)
        raise typer.Exit(2) from exc

    if result.promotion is not None:
        typer.echo(f"promoted {result.promotion.candidate_id} as {result.promotion.tag}")
        typer.echo(f"changed: {', '.join(result.promotion.changed_paths)}")
        if result.gate:
            typer.echo(json.dumps(result.gate, ensure_ascii=False))
    else:
        typer.echo(f"status: {result.status}")
        if result.reason:
            typer.echo(result.reason)
        if result.gate:
            typer.echo(json.dumps(result.gate, ensure_ascii=False))
    if result.spent_allowance:
        typer.echo(f"probe spend: {result.spent_allowance:.8f} allowance, {result.duration_s:.1f}s")


@app.command()
def trace(
    session_id: str = typer.Argument(..., help="Session id."),
    limit: int = typer.Option(200, "--limit", min=1, max=10_000),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Show per-step model traces for a session."""

    store = Store()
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


@app.command("export")
def export_session(
    session_id: str,
    format_: str = typer.Option(
        "markdown", "--format", help="markdown, json, jsonl, html, patch, or handoff."
    ),
    output: Path | None = typer.Option(None, "--output", "-o", help="Create a new file."),
) -> None:
    """Export a stored session. Without --output, print its content."""
    from ..core.session_export import ExportFormat, render_session_export
    from ..server.runtime import DaemonRuntime

    if format_ not in get_args(ExportFormat):
        raise typer.BadParameter(
            "Choose markdown, json, jsonl, html, patch, or handoff", param_hint="--format"
        )

    async def load_export():
        runtime = DaemonRuntime(load_config())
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
    except (ValueError, ConfigError, OSError, subprocess.SubprocessError) as exc:
        typer.echo(f"Export failed: {exc}", err=True)
        raise typer.Exit(2) from exc
    for warning in result.warnings:
        typer.echo(warning, err=True)
    if output is None:
        typer.echo(result.content, nl=False)
    else:
        typer.echo(f"Saved {output}")


@auth_app.command("login")
def auth_login(
    provider: str | None = typer.Argument(None),
    api_key: bool = typer.Option(False, "--api-key", help="Use an existing API key."),
    account: str | None = typer.Option(
        None, "--account", help="Reconnect a saved ChatGPT account."
    ),
) -> None:
    """Connect a provider using browser sign-in or an API key."""
    try:
        config = load_config()
    except ConfigError as exc:
        typer.echo(f"Config error: {exc}", err=True)
        raise typer.Exit(2) from exc
    name = provider
    if name is None:
        try:
            config = add_default_providers()
        except (OSError, ConfigError) as exc:
            typer.echo(f"Config error: {exc}", err=True)
            raise typer.Exit(2) from exc
        if len(config.providers) == 1:
            name = next(iter(config.providers))
        else:
            typer.echo("Configured providers: " + ", ".join(config.providers))
            name = typer.prompt("Provider name")
    elif name not in config.providers:
        if name not in default_provider_names():
            typer.echo(f"Unknown provider '{name}'. Add it to {config_path()} first.", err=True)
            raise typer.Exit(2)
        try:
            config = add_default_providers()
        except (OSError, ConfigError) as exc:
            typer.echo(f"Config error: {exc}", err=True)
            raise typer.Exit(2) from exc
    if name not in config.providers:
        typer.echo(f"Unknown provider '{name}'. Add it to {config_path()} first.", err=True)
        raise typer.Exit(2)
    preset = config.providers[name]
    if preset.auth.scheme == "none":
        typer.echo(f"{name} does not require a credential.")
        return
    if supports_chatgpt_login(preset):
        if api_key:
            typer.echo("Use the openai provider for API-key authentication.", err=True)
            raise typer.Exit(2)
        try:
            asyncio.run(_chatgpt_login(account))
        except AuthError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(2) from exc
        typer.echo("ChatGPT account connected.")
        return
    if not api_key and supports_browser_login(preset):
        login = OpenRouterLogin()
        url = login.authorization_url()
        typer.echo(f"Open {url} and copy the one-time code after signing in.")
        with contextlib.suppress(OSError, webbrowser.Error):
            webbrowser.open(url)
        code = typer.prompt("OpenRouter sign-in code", hide_input=True)
        try:
            key = asyncio.run(login.exchange(code))
        except AuthError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(2) from exc
    else:
        key = typer.prompt(f"API key for {name}", hide_input=True)
    if not key.strip():
        typer.echo("Empty key; nothing saved.", err=True)
        raise typer.Exit(2)
    path = AuthStore().save_key(name, key.strip())
    typer.echo(f"Saved credential for {name} in {path}")


def _chatgpt_connected() -> bool:
    try:
        return ChatGPTAuth().connected()
    except AuthError:
        return False


async def _chatgpt_login(account: str | None) -> None:
    auth = ChatGPTAuth()
    try:
        flow = await auth.begin(account)
        typer.echo(f"Sign in with ChatGPT at {flow.url}")
        with contextlib.suppress(OSError, webbrowser.Error):
            await asyncio.to_thread(webbrowser.open, flow.url)
        typer.echo("Waiting for authorization in your browser. Press Ctrl+C to cancel.")
        while True:
            try:
                await auth.finish(flow.id)
                break
            except ChatGPTSignInPending:
                await asyncio.sleep(0.5)
    finally:
        auth.close()


@auth_app.command("status")
def auth_status() -> None:
    """Show which providers have credentials, without printing secrets."""
    try:
        config = load_config()
    except ConfigError as exc:
        typer.echo(f"Config error: {exc}", err=True)
        raise typer.Exit(2) from exc
    store = AuthStore()
    for name, provider in config.providers.items():
        if supports_chatgpt_login(provider):
            try:
                accounts = ChatGPTAuth().accounts()
            except AuthError as exc:
                typer.echo(f"{name}: {exc}", err=True)
                continue
            if not accounts:
                typer.echo(f"{name}: sign in with ChatGPT to add an account")
            for account in accounts:
                state = (
                    "active"
                    if account.active
                    else "connected"
                    if account.connected
                    else "signed out"
                )
                typer.echo(f"{name}: {account.label} ({state}) / {account.client_id}")
            continue
        env_name = provider.auth.env
        env_set = bool(env_name and os.environ.get(env_name))
        file_set = store.configured(name)
        typer.echo(
            f"{name}: env={env_name or '-'} {'set' if env_set else 'unset'}; "
            f"auth_file={'set' if file_set else 'unset'}"
        )


@auth_app.command("logout")
def auth_logout(
    provider: str = typer.Argument(...),
    account: str | None = typer.Option(None, "--account", help="Sign out a saved ChatGPT account."),
) -> None:
    """Remove a stored credential or sign out of ChatGPT."""
    try:
        config = load_config()
    except ConfigError:
        config = None
    preset = config.providers.get(provider) if config is not None else None
    if preset is not None and supports_chatgpt_login(preset):
        try:
            revoked = asyncio.run(ChatGPTAuth().sign_out(account))
        except AuthError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(2) from exc
        typer.echo(
            "Signed out."
            if revoked
            else "Signed out locally. Check connected apps in ChatGPT Settings."
        )
        return
    removed = AuthStore().delete_key(provider)
    typer.echo("Removed." if removed else "No stored key for that provider.")


def _training_label(provider: str, model: str) -> str:
    try:
        profile = load_profile(provider, model)
    except (OSError, ValueError):
        return "?"
    if profile.privacy.training is False:
        return "false"
    if profile.privacy.training is True:
        return "true"
    return "?"


@models_app.command("list")
def models_list(
    provider: str | None = typer.Option(None, "--provider", help="Provider name."),
) -> None:
    """List models from the configured provider endpoint."""
    try:
        config = load_config()
    except ConfigError as exc:
        typer.echo(f"Config error: {exc}", err=True)
        raise typer.Exit(2) from exc
    if not config.providers:
        typer.echo(f"No providers configured in {config_path()}.", err=True)
        raise typer.Exit(2)
    names = [provider] if provider else list(config.providers)
    if provider is None:
        # Local presets need no credential but may not be running. Only probe
        # them when explicitly requested so an offline Ollama/LM Studio server
        # does not break the catalog for credentialed providers.
        names = [name for name in names if config.providers[name].auth.scheme != "none"]
    auth_store = AuthStore()

    def has_credential(name: str) -> bool:
        item = config.providers[name]
        if item.auth.scheme == "none":
            return True
        if supports_chatgpt_login(item):
            return _chatgpt_connected()
        if item.auth.env and os.environ.get(item.auth.env):
            return True
        return auth_store.configured(name)

    missing = [name for name in names if not has_credential(name)]
    for name in missing:
        console.print(
            f"[yellow]{name}: credential missing; run `siwah` and /connect, "
            f"or `siwah auth login {name}`[/yellow]"
        )
    names = [name for name in names if has_credential(name)]
    if not names:
        typer.echo("No provider credentials available yet.", err=True)
        raise typer.Exit(2)

    table = Table(title="siwah models")
    table.add_column("id")
    table.add_column("ctx", justify="right")
    table.add_column("out", justify="right")
    table.add_column("training")
    table.add_column("tools")
    table.add_column("reasoning")

    async def fetch() -> tuple[list[tuple[str, ModelInfo]], list[str]]:
        registry = ProviderRegistry(config, AuthStore())
        rows: list[tuple[str, ModelInfo]] = []
        failures: list[str] = []
        try:
            for name in names:
                try:
                    models = await registry.list_models(name)
                except (ProviderError, AuthError, ConfigError) as exc:
                    failures.append(f"{name}: {exc}")
                    continue
                for model in models:
                    rows.append((f"{name}/{model.id}", model))
            return rows, failures
        finally:
            await registry.aclose()

    try:
        rows, failures = asyncio.run(fetch())
    except (ProviderError, AuthError, ConfigError) as exc:
        typer.echo(f"Model list failed: {exc}", err=True)
        raise typer.Exit(1) from exc
    if failures and not rows:
        typer.echo(f"Model list failed: {failures[0]}", err=True)
        raise typer.Exit(1)
    for failure in failures:
        typer.echo(f"warning: {failure}", err=True)
    for label, model in rows:
        provider_name, _, model_name = label.partition("/")
        table.add_row(
            label,
            str(model.context_window or "?"),
            str(model.max_output or "?"),
            _training_label(provider_name, model_name or model.id),
            str(model.supports_tools),
            str(model.supports_reasoning),
        )
    console.print(table)


@models_app.command("probe")
def models_probe(
    model_ref: str | None = typer.Argument(None, help="provider/model-id."),
    provider: str | None = typer.Option(None, "--provider"),
    model_id: str | None = typer.Option(None, "--model"),
) -> None:
    """Probe model capabilities and write a profile under ~/.siwah/harness/profiles."""
    try:
        config = load_config()
    except ConfigError as exc:
        typer.echo(f"Config error: {exc}", err=True)
        raise typer.Exit(2) from exc
    try:
        reference = _resolve_model_ref(config, model_ref, provider, model_id)
    except (ValueError, ConfigError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc

    async def probe() -> tuple[ModelProfile, Path]:
        registry = ProviderRegistry(config, AuthStore())
        try:
            adapter = registry.adapter(reference.provider)
            info = None
            try:
                models = await adapter.list_models()
                info = next((item for item in models if item.id == reference.model), None)
            except (ProviderError, AuthError):
                info = None
            profile = await probe_model(
                adapter,
                reference.provider,
                reference.model,
                model_info=info.model_dump(mode="json") if info else None,
            )
            try:
                previous = load_profile(reference.provider, reference.model)
            except (OSError, ValueError):
                previous = None
            profile = merge_privacy(profile, previous)
            profile.probed_at = datetime.now(UTC).isoformat()
            return profile, save_profile(profile)
        finally:
            await registry.aclose()

    try:
        profile, path = asyncio.run(probe())
    except (ProviderError, AuthError, ConfigError) as exc:
        typer.echo(f"Probe failed: {exc}", err=True)
        raise typer.Exit(1) from exc
    training = (
        "false"
        if profile.privacy.training is False
        else "true"
        if profile.privacy.training is True
        else "unmarked"
    )
    retention = (
        "?" if profile.privacy.retention_days is None else str(profile.privacy.retention_days)
    )
    typer.echo(f"Profile: {path}")
    typer.echo(
        f"api={profile.api} tools={profile.supports_tools} "
        f"parallel={profile.parallel_tool_calls} reasoning={profile.reasoning_field} "
        f"cache={profile.cache_mode} training={training} retention={retention}"
    )
    if profile.privacy.training is None:
        typer.echo(
            "evolution requires training=false; verify the provider contract, then run: "
            f"siwah models privacy {reference.provider}/{reference.model} --training false"
        )


@models_app.command("privacy")
def models_privacy(
    model_ref: str = typer.Argument(..., help="provider/model-id."),
    training: str = typer.Option(..., "--training", help="false, true, or unknown."),
    retention_days: int | None = typer.Option(None, "--retention-days", min=0),
) -> None:
    """Record a human privacy assertion used by live evolution."""

    try:
        config = load_config()
    except ConfigError as exc:
        typer.echo(f"Config error: {exc}", err=True)
        raise typer.Exit(2) from exc
    try:
        reference = _resolve_model_ref(config, model_ref, None, None)
    except (ValueError, ConfigError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc

    normalized = training.strip().lower()
    value: bool | None
    if normalized in {"false", "no", "0"}:
        value = False
    elif normalized in {"true", "yes", "1"}:
        value = True
    elif normalized in {"unknown", "unset", "none"}:
        value = None
    else:
        typer.echo("--training must be false, true, or unknown", err=True)
        raise typer.Exit(2)

    try:
        _, path = set_privacy(
            reference.provider,
            reference.model,
            training=value,
            retention_days=retention_days,
        )
    except (OSError, ValueError):
        typer.echo(
            f"No profile for {model_ref}; run `siwah models probe {model_ref}` first.",
            err=True,
        )
        raise typer.Exit(2) from None

    label = "false" if value is False else "true" if value is True else "unknown"
    typer.echo(f"privacy updated: {reference.provider}/{reference.model} training={label}")
    typer.echo(f"Profile: {path}")
    if value is False:
        typer.echo("Only use training=false when the provider contract confirms it.")


@plugin_app.command("search")
def plugin_search(
    query: str = typer.Argument("", help="Search text; empty lists every plugin."),
    index: str | None = typer.Option(None, "--index", help="Catalog JSON path or URL."),
    json_output: bool = typer.Option(False, "--json", help="Print JSON."),
) -> None:
    """Search a plugin catalog."""

    from ..catalog import CatalogError, fetch_catalog, search_catalog

    source = index or os.environ.get("SIWAH_PLUGIN_INDEX")
    if not source:
        typer.echo("No plugin index configured; pass --index or set SIWAH_PLUGIN_INDEX.", err=True)
        raise typer.Exit(2)
    try:
        entries = search_catalog(fetch_catalog(source, "plugins"), query)
    except CatalogError as exc:
        typer.echo(f"Plugin catalog failed: {exc}", err=True)
        raise typer.Exit(2) from exc
    if json_output:
        typer.echo(
            json.dumps(
                [
                    {
                        "name": entry.name,
                        "version": entry.version,
                        "description": entry.description,
                        "source": entry.source,
                        "tags": list(entry.tags),
                        "checksum": entry.checksum,
                    }
                    for entry in entries
                ],
                indent=2,
                ensure_ascii=False,
            )
        )
        return
    if not entries:
        typer.echo("No plugins matched.")
        return
    table = Table(title="plugin catalog")
    table.add_column("name")
    table.add_column("version")
    table.add_column("description")
    for entry in entries:
        table.add_row(entry.name, entry.version or "-", entry.description)
    console.print(table)


@plugin_app.command("list")
def plugin_list() -> None:
    """List installed declarative plugins."""

    infos = list_plugins()
    if not infos:
        typer.echo("No plugins installed. Install one with `siwah plugin install <path>`.")
        return
    table = Table(title="siwah plugins")
    table.add_column("name")
    table.add_column("version")
    table.add_column("status")
    table.add_column("description")
    for info in infos:
        status = "invalid" if not info.valid else "enabled" if info.enabled else "disabled"
        description = info.error or info.description
        table.add_row(info.name, info.version, status, description)
    console.print(table)


@plugin_app.command("info")
def plugin_info(name: str = typer.Argument(..., help="Plugin name.")) -> None:
    """Show one plugin and its content counts."""

    info = next((item for item in list_plugins() if item.name == name), None)
    if info is None:
        typer.echo(f"Plugin not installed: {name}", err=True)
        raise typer.Exit(2)
    typer.echo(json.dumps(info.__dict__, indent=2, default=str, ensure_ascii=False))
    typer.echo(
        "content: "
        f"skills={len(list((info.path / 'skills').glob('*/SKILL.md')))}, "
        f"commands={len(list((info.path / 'commands').glob('*.md')))}, "
        f"subagents={len(list((info.path / 'subagents').glob('*.md')))}, "
        f"hooks={len(list((info.path / 'hooks').glob('*.json')))}"
    )
    mcp_path = info.path / "mcp.json"
    if mcp_path.is_file():
        try:
            payload = json.loads(mcp_path.read_text(encoding="utf-8"))
            servers = payload.get("servers", {})
            count = len(servers) if isinstance(servers, dict) else 0
        except (OSError, json.JSONDecodeError):
            count = 0
        typer.echo(f"mcp_servers={count}")


@plugin_app.command("install")
def plugin_install(
    source: str = typer.Argument(
        ..., help="Plugin directory, .zip file, github:owner/repo[@branch], URL, or catalog name."
    ),
    force: bool = typer.Option(False, "--force", help="Replace an installed plugin."),
    index: str | None = typer.Option(None, "--index", help="Catalog JSON path or URL."),
    checksum: str | None = typer.Option(
        None, "--checksum", help="Expected SHA-256 checksum of the installed plugin tree."
    ),
) -> None:
    """Install a declarative plugin bundle or a plugin from a catalog."""

    from ..catalog import CatalogError, fetch_catalog, resolve_entry

    resolved_source = source
    expected_checksum = checksum
    index_source = index or os.environ.get("SIWAH_PLUGIN_INDEX")
    is_direct = (
        source.startswith(("http://", "https://", "github:")) or Path(source).expanduser().exists()
    )
    if not is_direct and index_source:
        try:
            entry = resolve_entry(fetch_catalog(index_source, "plugins"), source)
        except CatalogError as exc:
            typer.echo(f"Plugin install failed: {exc}", err=True)
            raise typer.Exit(2) from exc
        resolved_source = entry.source
        expected_checksum = expected_checksum or entry.checksum
    try:
        info = install_plugin(resolved_source, force=force, expected_checksum=expected_checksum)
    except PluginError as exc:
        typer.echo(f"Plugin install failed: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(f"Installed {info.name} {info.version} at {info.path}")
    if info.checksum:
        typer.echo(f"sha256 {info.checksum}")
    capabilities = plugin_capabilities(info.path)
    typer.echo(
        "capabilities: "
        f"skills={capabilities['skills']} "
        f"commands={capabilities['commands']} "
        f"subagents={capabilities['subagents']} "
        f"hooks={capabilities['hooks']} "
        f"mcp_servers={capabilities['mcp_servers']} "
        f"extensions={capabilities['extensions']}"
    )
    if capabilities["executable_surfaces"]:
        typer.echo(
            "warning: this plugin defines hooks, MCP servers, or executable extensions; "
            "review them before enabling.",
            err=True,
        )


@plugin_app.command("update")
def plugin_update(name: str = typer.Argument(..., help="Plugin name.")) -> None:
    """Reinstall an installed plugin from its recorded source."""

    try:
        info = update_plugin(name)
    except PluginError as exc:
        typer.echo(f"Plugin update failed: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(f"Updated {info.name} {info.version} at {info.path}")


@plugin_app.command("remove")
def plugin_remove(
    name: str = typer.Argument(..., help="Plugin name."),
    yes: bool = typer.Option(False, "--yes", help="Skip the confirmation prompt."),
) -> None:
    """Remove an installed plugin."""

    if not yes and not typer.confirm(f"Remove plugin {name}?"):
        raise typer.Exit(0)
    try:
        remove_plugin(name)
    except PluginError as exc:
        typer.echo(f"Plugin remove failed: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(f"Removed plugin {name}")


@plugin_app.command("enable")
def plugin_enable(name: str = typer.Argument(..., help="Plugin name.")) -> None:
    """Enable a plugin for the next session."""

    try:
        info = set_enabled(name, True)
    except PluginError as exc:
        typer.echo(f"Plugin enable failed: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(f"Enabled plugin {info.name}")


@plugin_app.command("disable")
def plugin_disable(name: str = typer.Argument(..., help="Plugin name.")) -> None:
    """Disable a plugin without removing its files."""

    try:
        info = set_enabled(name, False)
    except PluginError as exc:
        typer.echo(f"Plugin disable failed: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(f"Disabled plugin {info.name}")


def _skills_scope(path: Path | None, workspace: Path) -> str:
    if path is None:
        return "unknown"
    parent = path.parent.resolve()
    project = workspace.resolve()
    if parent.is_relative_to(project / ".siwah" / "skills"):
        return "project"
    if parent.is_relative_to(project / ".agents" / "skills") or parent.is_relative_to(
        project / ".claude" / "skills"
    ):
        return "project"
    if parent.is_relative_to(skills_dir().resolve()):
        return "global"
    return "plugin"


def _managed_skill(name: str, workspace: Path) -> tuple[LockedSkill | None, Path | None]:
    for root in (project_skills_dir(workspace), skills_dir()):
        try:
            entry = read_lock(root).skills.get(name)
        except (OSError, SkillLockError):
            continue
        if entry is not None:
            return entry, root
    return None, None


@skills_app.command("list")
def skills_list(
    verbose: bool = typer.Option(False, "--verbose", help="Show scope and provenance."),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """List skills in the editable harness."""
    ensure_harness()
    workspace = Path.cwd()
    skills = list_skills(workspace, include_unverified=True)
    if not skills:
        if json_output:
            typer.echo("[]")
        else:
            typer.echo("No skills yet. The agent can create one with skill_manage.")
        return
    rows: list[dict[str, object]] = []
    for skill in skills:
        entry, root = _managed_skill(skill.name, workspace)
        managed = entry is not None and root is not None
        if managed and skill.path is not None and entry is not None and root is not None:
            try:
                managed = skill.path.parent.resolve() == skill_dir(root, entry.installed_path)
            except (OSError, SkillLockError):
                managed = False
        rows.append(
            {
                "name": skill.name,
                "description": skill.description,
                "state": state_for(skill.name),
                "scope": _skills_scope(skill.path, workspace),
                "managed": managed,
                "path": str(skill.path) if skill.path else None,
                "commit": entry.source.commit if managed and entry is not None else None,
            }
        )
    if json_output:
        typer.echo(json.dumps(rows, indent=2))
        return
    table = Table(title="siwah skills")
    table.add_column("name")
    table.add_column("state")
    if verbose:
        table.add_column("scope")
        table.add_column("provenance")
    table.add_column("description")
    for row in rows:
        cells = [str(row["name"]), str(row["state"])]
        if verbose:
            commit = row["commit"]
            provenance = "locked" if row["managed"] else "unverified"
            if commit:
                provenance = f"locked @ {str(commit)[:12]}"
            cells.extend([str(row["scope"]), provenance])
        cells.append(str(row["description"]))
        table.add_row(*cells)
    console.print(table)


def _skills_target(global_: bool) -> Path:
    return target_root(global_, Path.cwd())


def _print_candidate(candidate: SkillCandidate, root: Path, commit: str | None) -> None:
    count, total = candidate_stats(candidate)
    typer.echo(f"  {candidate.name}: {count} files, {total} bytes, target {root / candidate.name}")
    if commit:
        typer.echo(f"    commit {commit}")


@skills_app.command("search")
def skills_search(
    query: str = typer.Argument("", help="Search text; empty lists every skill."),
    catalog: str | None = typer.Option(None, "--catalog", help="Catalog JSON path or URL."),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Search a skill catalog."""

    from ..catalog import CatalogError, fetch_catalog, search_catalog

    source = catalog or os.environ.get("SIWAH_SKILL_CATALOG")
    if not source:
        typer.echo(
            "No skill catalog configured; pass --catalog or set SIWAH_SKILL_CATALOG.",
            err=True,
        )
        raise typer.Exit(2)
    try:
        entries = search_catalog(fetch_catalog(source, "skills"), query)
    except CatalogError as exc:
        typer.echo(f"Skill catalog failed: {exc}", err=True)
        raise typer.Exit(2) from exc
    if json_output:
        typer.echo(
            json.dumps(
                [
                    {
                        "name": entry.name,
                        "description": entry.description,
                        "source": entry.source,
                        "ref": entry.ref,
                        "path": entry.path,
                        "tags": list(entry.tags),
                    }
                    for entry in entries
                ],
                indent=2,
                ensure_ascii=False,
            )
        )
        return
    if not entries:
        typer.echo("No skills matched.")
        return
    table = Table(title="skill catalog")
    table.add_column("name")
    table.add_column("source")
    table.add_column("description")
    for entry in entries:
        table.add_row(entry.name, entry.source, entry.description)
    console.print(table)


@skills_app.command("install")
def skills_install(
    name: str = typer.Argument(..., help="Catalog skill name."),
    catalog: str | None = typer.Option(None, "--catalog", help="Catalog JSON path or URL."),
    ref: str | None = typer.Option(None, "--ref", help="Override catalog ref."),
    global_: bool = typer.Option(False, "--global", help="Install into the user harness."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Fetch and validate without writing."),
    yes: bool = typer.Option(False, "--yes", help="Skip the confirmation prompt."),
    force: bool = typer.Option(False, "--force", help="Replace an existing skill."),
) -> None:
    """Install a skill by name from a catalog."""

    from ..catalog import CatalogError, fetch_catalog, resolve_entry

    source = catalog or os.environ.get("SIWAH_SKILL_CATALOG")
    if not source:
        typer.echo(
            "No skill catalog configured; pass --catalog or set SIWAH_SKILL_CATALOG.",
            err=True,
        )
        raise typer.Exit(2)
    try:
        entry = resolve_entry(fetch_catalog(source, "skills"), name)
    except CatalogError as exc:
        typer.echo(f"Skill install failed: {exc}", err=True)
        raise typer.Exit(2) from exc
    skills_add(
        source=entry.source,
        skill=[entry.name],
        all_skills=False,
        ref=ref if ref is not None else entry.ref,
        subdir=entry.path,
        global_=global_,
        list_only=False,
        dry_run=dry_run,
        yes=yes,
        force=force,
    )


@skills_app.command("add")
def skills_add(
    source: str = typer.Argument(..., help="owner/repo, Git URL, or local directory."),
    skill: list[str] | None = typer.Option(
        None, "--skill", help="Skill folder to install; repeatable."
    ),
    all_skills: bool = typer.Option(False, "--all", help="Install every skill in the source."),
    ref: str | None = typer.Option(None, "--ref", help="Branch, tag, or commit to fetch."),
    subdir: str | None = typer.Option(None, "--path", help="Limit discovery to a subdirectory."),
    global_: bool = typer.Option(False, "--global", help="Install into the user harness."),
    list_only: bool = typer.Option(False, "--list", help="List candidates without installing."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Fetch and validate without writing."),
    yes: bool = typer.Option(False, "--yes", help="Skip the confirmation prompt."),
    force: bool = typer.Option(False, "--force", help="Replace an existing skill."),
) -> None:
    """Install skills from a Git repository or local directory."""
    ensure_harness()
    if skill and all_skills:
        typer.echo("Use either --skill or --all, not both.", err=True)
        raise typer.Exit(2)
    try:
        spec = parse_source(source, ref, subdir)
        with fetch_source(spec) as fetched:
            base = fetched.root / spec.subdir if spec.subdir else fetched.root
            candidates = discover_skills(base)
            if not candidates:
                typer.echo(f"No SKILL.md found in {spec.display}.", err=True)
                raise typer.Exit(2)
            if list_only:
                suffix = f" @ {fetched.commit[:12]}" if fetched.commit else ""
                typer.echo(f"{spec.display}{suffix}")
                for candidate in candidates:
                    description = candidate.description or "(no description)"
                    typer.echo(f"  {candidate.name}: {description}")
                return
            if skill:
                by_name = {candidate.name: candidate for candidate in candidates}
                missing = [item for item in skill if item not in by_name]
                if missing:
                    available = ", ".join(sorted(by_name))
                    typer.echo(
                        f"Skill not found: {', '.join(missing)}. Available: {available}",
                        err=True,
                    )
                    raise typer.Exit(1)
                selected = [by_name[item] for item in dict.fromkeys(skill)]
            elif all_skills or len(candidates) == 1:
                selected = candidates
            else:
                typer.echo("Multiple skills found; use --skill or --all:", err=True)
                for candidate in candidates:
                    typer.echo(f"  {candidate.name}: {candidate.description}", err=True)
                raise typer.Exit(2)

            for candidate in selected:
                validate_candidate(candidate)
            root = _skills_target(global_)
            suffix = f" @ {fetched.commit}" if fetched.commit else ""
            typer.echo(f"source: {spec.display}{suffix}")
            for candidate in selected:
                _print_candidate(candidate, root, fetched.commit)
            if dry_run:
                typer.echo("dry run: nothing was written")
                return
            if not yes:
                if not sys.stdin.isatty():
                    typer.echo("Confirmation required; rerun with --yes.", err=True)
                    raise typer.Exit(2)
                if not typer.confirm("Install these skills?"):
                    typer.echo("cancelled")
                    return
            for candidate in selected:
                locked = install_skill(
                    candidate,
                    skills_root=root,
                    source=spec,
                    commit=fetched.commit,
                    force=force,
                )
                typer.echo(f"installed {locked.name} -> {root / locked.installed_path}")
            typer.echo("New skills appear in the prompt on the next session.")
    except SkillNotFoundError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    except SkillSourceError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc


@skills_app.command("info")
def skills_info(
    name: str = typer.Argument(..., help="Skill name."),
    global_: bool = typer.Option(False, "--global", help="Inspect the global lockfile."),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Show provenance and verification status for one skill."""
    ensure_harness()
    root = _skills_target(global_)
    try:
        lock = read_lock(root)
        entry = lock.skills.get(name)
        if entry is None and not global_:
            global_root = skills_dir()
            global_lock = read_lock(global_root)
            if name in global_lock.skills:
                root = global_root
                entry = global_lock.skills[name]
    except (OSError, SkillLockError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc
    result = verify_skill(root, name) if entry is not None else None
    if entry is None:
        try:
            skill = read_skill(name, Path.cwd())
        except (FileNotFoundError, ValueError) as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(1) from exc
        payload: dict[str, object] = {
            "name": skill.name,
            "description": skill.description,
            "path": str(skill.path),
            "status": "unmanaged",
        }
    else:
        payload = {
            "name": entry.name,
            "source": entry.source.to_dict(),
            "installed_path": str(root / entry.installed_path),
            "digest": entry.digest,
            "files": len(entry.files),
            "license": entry.license,
            "installed_at": entry.installed_at,
            "tool_version": entry.tool_version,
            "status": result.status if result else "unknown",
        }
        if result and result.status != "ok":
            payload["modified"] = list(result.modified)
            payload["missing"] = list(result.missing)
            payload["extra"] = list(result.extra)
    if json_output:
        typer.echo(json.dumps(payload, indent=2))
        return
    for key, value in payload.items():
        if isinstance(value, dict):
            for nested_key, nested in value.items():
                typer.echo(f"{key}.{nested_key}: {nested}")
        elif isinstance(value, list):
            rendered = ", ".join(str(item) for item in value) or "-"
            typer.echo(f"{key}: {rendered}")
        else:
            typer.echo(f"{key}: {value}")


@skills_app.command("verify")
def skills_verify(
    name: str | None = typer.Argument(None, help="Verify one skill instead of all."),
    global_: bool = typer.Option(False, "--global", help="Verify the global lockfile."),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Compare installed skills with the lockfile."""
    ensure_harness()
    root = _skills_target(global_)
    try:
        results = [verify_skill(root, name)] if name else verify_all(root)
    except (OSError, SkillLockError, ValueError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc
    if not results:
        if json_output:
            typer.echo("[]")
        else:
            typer.echo(f"No managed skills in {root}.")
        return
    payload = [
        {
            "name": result.name,
            "status": result.status,
            "modified": list(result.modified),
            "missing": list(result.missing),
            "extra": list(result.extra),
            "detail": result.detail,
        }
        for result in results
    ]
    if json_output:
        typer.echo(json.dumps(payload, indent=2))
    else:
        for row in payload:
            detail = f" ({row['detail']})" if row["detail"] else ""
            typer.echo(f"{row['name']}: {row['status']}{detail}")
            for key in ("modified", "missing", "extra"):
                values = row[key]
                if values:
                    typer.echo(f"  {key}: {', '.join(values)}")
    if any(result.status in {"modified", "missing", "invalid"} for result in results):
        raise typer.Exit(1)


@skills_app.command("update")
def skills_update(
    name: str | None = typer.Argument(None, help="Skill to update; omit with --all."),
    all_skills: bool = typer.Option(False, "--all", help="Update every managed skill."),
    check: bool = typer.Option(False, "--check", help="Report updates without writing."),
    force: bool = typer.Option(False, "--force", help="Overwrite local edits."),
    global_: bool = typer.Option(False, "--global", help="Update the global lockfile."),
) -> None:
    """Re-fetch managed skills from their recorded source."""
    ensure_harness()
    if name and all_skills:
        typer.echo("Use either a skill name or --all, not both.", err=True)
        raise typer.Exit(2)
    root = _skills_target(global_)
    try:
        lock = read_lock(root)
    except (OSError, SkillLockError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc
    names = sorted(lock.skills) if all_skills else [name] if name else []
    if not names and all_skills:
        typer.echo(f"No managed skills in {root}.")
        return
    if not names:
        typer.echo("Specify a skill name or --all.", err=True)
        raise typer.Exit(2)
    missing = [item for item in names if item not in lock.skills]
    if missing:
        typer.echo(f"Skill is not managed: {', '.join(missing)}", err=True)
        raise typer.Exit(1)
    available = False
    for item in names:
        try:
            result = update_skill(root, item, force=force, check=check)
        except SkillNotFoundError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(1) from exc
        except SkillSourceError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(2) from exc
        if result.status == "current":
            typer.echo(f"{item}: already up to date")
        elif result.status == "available":
            available = True
            old = result.old_commit or result.old_digest[7:19]
            new = result.new_commit or result.new_digest[7:19]
            typer.echo(f"{item}: update available ({old} -> {new})")
        else:
            typer.echo(f"{item}: updated -> {result.new_commit or result.new_digest[7:19]}")
    if check and available:
        raise typer.Exit(1)


@skills_app.command("remove")
def skills_remove(
    name: str = typer.Argument(..., help="Skill name."),
    yes: bool = typer.Option(False, "--yes", help="Skip the confirmation prompt."),
    force: bool = typer.Option(False, "--force", help="Delete an unmanaged skill."),
    global_: bool = typer.Option(False, "--global", help="Remove from the global harness."),
) -> None:
    """Remove a managed skill and its lockfile entry."""
    ensure_harness()
    root = _skills_target(global_)
    if not yes:
        if not sys.stdin.isatty():
            typer.echo("Confirmation required; rerun with --yes.", err=True)
            raise typer.Exit(2)
        if not typer.confirm(f"Remove {name} from {root}?"):
            typer.echo("cancelled")
            return
    try:
        target = remove_skill(root, name, force=force)
    except SkillNotFoundError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    except SkillSourceError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc
    typer.echo(f"removed {target}")


@skills_app.command("curator")
def skills_curator(
    dry_run: bool = typer.Option(False, "--dry-run", help="Report changes without saving."),
    stale_after_days: int = typer.Option(14, "--stale-after-days", min=1),
    archive_after_days: int = typer.Option(30, "--archive-after-days", min=2),
    pin: str | None = typer.Option(None, "--pin", help="Pin a skill against automation."),
    unpin: str | None = typer.Option(None, "--unpin", help="Remove a skill pin."),
) -> None:
    """Archive stale agent-created skills without deleting them."""
    ensure_harness()
    if pin and unpin:
        typer.echo("Use either --pin or --unpin, not both.", err=True)
        raise typer.Exit(2)
    if pin or unpin:
        name = pin or unpin or ""
        set_pinned(name, bool(pin))
        typer.echo(f"{'Pinned' if pin else 'Unpinned'} {name}")
        return
    try:
        result = curate(
            stale_after_days=stale_after_days,
            archive_after_days=archive_after_days,
            dry_run=dry_run,
        )
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc
    typer.echo(json.dumps(result, indent=2))


@skills_app.command("view")
def skills_view(name: str = typer.Argument(..., help="Skill name.")) -> None:
    """Print a skill's full Markdown body."""
    ensure_harness()
    try:
        skill = read_skill(name, Path.cwd())
    except (FileNotFoundError, ValueError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    with contextlib.suppress(OSError, ValueError):
        record_event(skill.name, "view")
    typer.echo(f"# {skill.name}")
    typer.echo(skill.description)
    typer.echo()
    typer.echo(skill.content)


@memory_app.command("lessons")
def memory_lessons(
    query: str | None = typer.Option(None, "--query", help="Search lessons by keyword."),
    cwd: Path | None = typer.Option(None, "--cwd"),
) -> None:
    """Show private experience lessons or search them."""
    ensure_harness()
    workspace = (cwd or Path.cwd()).expanduser().resolve()
    lessons = (
        search_lessons(workspace, query)
        if query
        else sorted(read_lessons(workspace), key=lambda item: item.created, reverse=True)
    )
    typer.echo(format_lessons(lessons))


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
            update_profile(**updates)
        except (OSError, ValueError) as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(2) from exc
    typer.echo(json.dumps(read_profile(), indent=2, ensure_ascii=False))


@memory_app.command("review")
def memory_review(
    dedupe: bool = typer.Option(False, "--dedupe", help="Remove exact duplicate entries."),
    cwd: Path | None = typer.Option(None, "--cwd"),
) -> None:
    """Report duplicate and same-key-conflicting memory entries."""
    ensure_harness()
    workspace = (cwd or Path.cwd()).expanduser().resolve()
    if dedupe:
        typer.echo(json.dumps(dedupe_memory(workspace, apply=True), indent=2))
        return
    findings = [item.as_dict() for item in review_memory(workspace)]
    if not findings:
        typer.echo("Memory looks consistent.")
        return
    typer.echo(json.dumps(findings, indent=2))


@memory_app.command("show")
def memory_show(cwd: Path | None = typer.Option(None, "--cwd")) -> None:
    """Show user, project, and quick memory."""
    ensure_harness()
    workspace = (cwd or Path.cwd()).expanduser().resolve()
    snapshot = read_memory(workspace)
    for title, item in (
        ("user", snapshot.user),
        ("project", snapshot.project),
        ("quick", snapshot.quick),
    ):
        console.print(f"[bold]{title}[/bold] ({item.path})")
        console.print(item.content or "(empty)")
        console.print()


def _mcp_pairs(values: list[str] | None, label: str) -> dict[str, str]:
    pairs: dict[str, str] = {}
    for value in values or []:
        if "=" not in value:
            raise McpError(f"{label} must use Name=Value: {value}")
        key, item = value.split("=", 1)
        if not key.strip():
            raise McpError(f"{label} has an empty name: {value}")
        pairs[key.strip()] = item.strip()
    return pairs


def _mcp_redact(config: dict[str, object]) -> dict[str, object]:
    clone = json.loads(json.dumps(config))
    for key in ("headers", "env"):
        value = clone.get(key)
        if isinstance(value, dict):
            clone[key] = {name: "***" for name in value}
    return clone


def _mcp_discover(
    manager: McpManager, server: str | None
) -> tuple[dict[str, list[McpToolInfo]], dict[str, str]]:
    async def run() -> tuple[dict[str, list[McpToolInfo]], dict[str, str]]:
        try:
            return await manager.list_tools_report(server)
        finally:
            await manager.close()

    return asyncio.run(run())


def _mcp_manager() -> McpManager:
    payload = load_mcp_config(strict=True)
    return McpManager(payload.get("servers", {}), include_plugins=True)


@mcp_app.command("path")
def mcp_path() -> None:
    """Print the MCP configuration file path."""
    ensure_harness()
    typer.echo(str(mcp_config_path()))


@mcp_app.command("list")
def mcp_list(
    tools: bool = typer.Option(False, "--tools", help="Discover tools (starts servers)."),
) -> None:
    """List configured MCP servers."""
    ensure_harness()
    try:
        manager = _mcp_manager()
    except McpError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc
    infos = manager.describe()
    if not infos:
        typer.echo(
            "No MCP servers configured. Add one with `siwah mcp add <name> "
            '--command "..."` or `--url https://...`.'
        )
        typer.echo(f"Config: {mcp_config_path()}")
        return
    table = Table(title="siwah MCP servers")
    table.add_column("name")
    table.add_column("transport")
    table.add_column("status")
    table.add_column("auth")
    table.add_column("oauth")
    table.add_column("description")
    for info in infos:
        if not info.valid:
            status = "invalid"
            description = info.error or ""
        elif not info.enabled:
            status = "disabled"
            description = info.description
        else:
            status = "enabled"
            description = info.description
        oauth = oauth_status(info.name) if info.auth == "oauth" else "-"
        table.add_row(info.name, info.transport, status, info.auth, oauth, description)
    console.print(table)
    if not tools:
        typer.echo("Use --tools to discover tool names and descriptions.")
        return
    found, errors = _mcp_discover(manager, None)
    for server, items in found.items():
        for item in items:
            typer.echo(f"{server}/{item.name}: {item.description}")
    for server, error in errors.items():
        typer.echo(f"{server}: ERROR {error}", err=True)
    if errors:
        raise typer.Exit(1)


@mcp_app.command("add")
def mcp_add(
    name: str = typer.Argument(..., help="Server name used by the mcp tool."),
    command: str | None = typer.Option(
        None, "--command", help='stdio command line, e.g. "npx -y server".'
    ),
    extra_arg: list[str] | None = typer.Option(
        None, "--arg", help="Extra stdio argument; repeatable."
    ),
    url: str | None = typer.Option(None, "--url", help="Streamable HTTP endpoint."),
    header: list[str] | None = typer.Option(
        None, "--header", help="HTTP header Name=Value; repeatable."
    ),
    bearer_token_env_var: str | None = typer.Option(
        None, "--bearer-token-env-var", help="Environment variable holding an HTTPS bearer token."
    ),
    auth: str | None = typer.Option(None, "--auth", help="HTTP auth mode: none or oauth."),
    scope: list[str] | None = typer.Option(None, "--scope", help="OAuth scope; repeatable."),
    client_id: str | None = typer.Option(
        None, "--client-id", help="Pre-registered OAuth client id."
    ),
    client_secret_env: str | None = typer.Option(
        None,
        "--client-secret-env",
        help="Environment variable holding the OAuth client secret.",
    ),
    env: list[str] | None = typer.Option(
        None, "--env", help="stdio environment Name=Value; repeatable."
    ),
    cwd: str | None = typer.Option(None, "--cwd", help="stdio working directory."),
    timeout_s: float = typer.Option(30.0, "--timeout", help="Request timeout in seconds."),
    description: str = typer.Option("", "--description", help="Short server description."),
    transport: str | None = typer.Option(None, "--transport", help="stdio or http."),
    force: bool = typer.Option(False, "--force", help="Replace an existing server."),
) -> None:
    """Add or replace an MCP server definition."""
    ensure_harness()
    try:
        if bearer_token_env_var is not None and not url:
            raise McpError("--bearer-token-env-var requires --url")
        if command and url:
            raise McpError("Use --command for stdio or --url for HTTP, not both")
        if command:
            parts = split_command(command)
            if extra_arg:
                parts.extend(extra_arg)
            config: dict[str, object] = {"transport": "stdio", "command": parts}
            if cwd:
                config["cwd"] = cwd
            environment = _mcp_pairs(env, "--env")
            if environment:
                config["env"] = environment
        elif url:
            if extra_arg or env or cwd:
                raise McpError("--arg, --env, and --cwd are only valid with --command")
            config = {"transport": "http", "url": url}
            headers = _mcp_pairs(header, "--header")
            if headers:
                config["headers"] = headers
            if bearer_token_env_var is not None:
                config["bearer_token_env_var"] = bearer_token_env_var
            if auth:
                config["auth"] = auth
            if scope:
                config["scopes"] = list(scope)
            if client_id:
                config["client_id"] = client_id
            if client_secret_env:
                config["client_secret_env"] = client_secret_env
        else:
            if auth or scope or client_id or client_secret_env:
                raise McpError(
                    "--auth, --scope, --client-id, and --client-secret-env require --url"
                )
            raise McpError("Provide --command (stdio) or --url (HTTP)")
        if transport:
            requested = transport.strip().lower()
            if requested in {"streamable-http", "streamable_http"}:
                requested = "http"
            if requested not in {"stdio", "http"}:
                raise McpError("--transport must be stdio or http")
            if requested != config["transport"]:
                raise McpError("--transport does not match --command/--url")
        if header and config["transport"] != "http":
            raise McpError("--header is only valid with --url")
        config["timeout_s"] = timeout_s
        if description:
            config["description"] = description
        config = normalize_server(name, config)
        payload = load_mcp_config(strict=True)
        servers = payload.setdefault("servers", {})
        if name in servers and not force:
            raise McpError(f"MCP server {name} already exists; use --force to replace it")
        servers[name] = config
        path = save_mcp_config(payload)
    except McpError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc
    typer.echo(f"Saved {name} ({config['transport']}) to {path}")


@mcp_app.command("remove")
def mcp_remove(
    name: str = typer.Argument(..., help="Server name to remove."),
) -> None:
    """Remove an MCP server definition."""
    ensure_harness()
    try:
        payload = load_mcp_config(strict=True, include_plugins=False)
        servers = payload.get("servers", {})
        if name not in servers:
            if name in plugin_mcp_servers():
                raise McpError(
                    f"MCP server {name} is provided by a plugin; "
                    "disable or remove the plugin instead"
                )
            raise McpError(f"Unknown MCP server: {name}")
        del servers[name]
        path = save_mcp_config(payload)
    except McpError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc
    typer.echo(f"Removed {name} from {path}")


@mcp_app.command("auth")
def mcp_auth(
    name: str = typer.Argument(..., help="HTTP MCP server configured with auth=oauth."),
    device: bool = typer.Option(
        False, "--device", help="Use the device flow instead of a browser callback."
    ),
    no_browser: bool = typer.Option(
        False, "--no-browser", help="Print the authorization URL without opening a browser."
    ),
) -> None:
    """Authorize an MCP server with OAuth (generic discovery + PKCE)."""

    ensure_harness()
    try:
        payload = load_mcp_config(strict=True)
        servers = payload.get("servers", {})
        raw = servers.get(name)
        if not isinstance(raw, dict):
            raise McpError(f"Unknown MCP server: {name}")
        config = normalize_server(name, raw)
        if config["transport"] != "http":
            raise McpError(f"MCP server {name} is not an HTTP server")
        if config.get("auth") != "oauth":
            raise McpError(f"MCP server {name} is not configured with auth=oauth")
    except McpError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc

    client = OAuthClient(
        name,
        str(config["url"]),
        client_id=config.get("client_id"),
        client_secret_env=config.get("client_secret_env"),
        scopes=config.get("scopes") or (),
        notify=lambda message: typer.echo(message),
    )

    async def run() -> None:
        try:
            await client.authorize(device=device, no_browser=no_browser)
        finally:
            await client.aclose()

    try:
        asyncio.run(run())
    except (McpAuthRequired, McpOAuthError, httpx.HTTPError) as exc:
        typer.echo(f"OAuth failed: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(f"OAuth authenticated: {name}")
    typer.echo(f"state: {oauth_state_path(name)}")


@mcp_app.command("logout")
def mcp_logout(name: str = typer.Argument(..., help="MCP server to log out.")) -> None:
    """Remove stored OAuth tokens for an MCP server."""

    ensure_harness()
    removed = delete_state(name)
    typer.echo(f"OAuth state removed: {name}" if removed else f"No OAuth state for {name}")


@mcp_app.command("show")
def mcp_show(
    name: str = typer.Argument(..., help="Server name to show."),
) -> None:
    """Show one server definition with secret values redacted."""
    ensure_harness()
    payload = load_mcp_config(strict=True)
    servers = payload.get("servers", {})
    config = servers.get(name)
    if not isinstance(config, dict):
        typer.echo(f"Unknown MCP server: {name}", err=True)
        raise typer.Exit(2)
    typer.echo(json.dumps(_mcp_redact(config), indent=2, ensure_ascii=False))


def _mcp_print_tools(server: str | None) -> None:
    ensure_harness()
    try:
        manager = _mcp_manager()
    except McpError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc
    found, errors = _mcp_discover(manager, server)
    for server_name, items in found.items():
        for item in items:
            typer.echo(f"{server_name}/{item.name}: {item.description}")
    for server_name, error in errors.items():
        typer.echo(f"{server_name}: ERROR {error}", err=True)
    if errors:
        raise typer.Exit(1)
    if not found:
        typer.echo("(no MCP tools)")


@mcp_app.command("status")
def mcp_status(
    server: str | None = typer.Argument(None, help="Optional server name."),
) -> None:
    """Check whether configured MCP servers connect and report tool counts."""
    ensure_harness()
    try:
        manager = _mcp_manager()
    except McpError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc
    infos = manager.describe()
    if server is not None and not any(info.name == server for info in infos):
        typer.echo(f"Unknown MCP server: {server}", err=True)
        raise typer.Exit(2)

    async def run() -> list[tuple[str, str, str, str, str, int, float, str]]:
        rows: list[tuple[str, str, str, str, str, int, float, str]] = []
        try:
            for info in infos:
                if server is not None and info.name != server:
                    continue
                oauth = oauth_status(info.name) if info.auth == "oauth" else "-"
                if not info.valid:
                    rows.append(
                        (
                            info.name,
                            info.transport,
                            info.auth,
                            oauth,
                            "invalid",
                            0,
                            0.0,
                            info.error or "",
                        )
                    )
                    continue
                if not info.enabled:
                    rows.append(
                        (info.name, info.transport, info.auth, oauth, "disabled", 0, 0.0, "")
                    )
                    continue
                started = time.perf_counter()
                tools, errors = await manager.list_tools_report(info.name)
                elapsed = (time.perf_counter() - started) * 1000.0
                if info.name in errors:
                    rows.append(
                        (
                            info.name,
                            info.transport,
                            info.auth,
                            oauth,
                            "error",
                            0,
                            elapsed,
                            errors[info.name],
                        )
                    )
                else:
                    rows.append(
                        (
                            info.name,
                            info.transport,
                            info.auth,
                            oauth,
                            "connected",
                            len(tools.get(info.name, [])),
                            elapsed,
                            "",
                        )
                    )
        finally:
            await manager.close()
        return rows

    rows = asyncio.run(run())
    table = Table(title="siwah MCP status")
    table.add_column("server")
    table.add_column("transport")
    table.add_column("auth")
    table.add_column("oauth")
    table.add_column("status")
    table.add_column("tools", justify="right")
    table.add_column("latency", justify="right")
    table.add_column("detail")
    for name, transport, auth, oauth, status, count, elapsed, detail in rows:
        table.add_row(
            name,
            transport,
            auth,
            oauth,
            status,
            str(count),
            f"{elapsed:.0f} ms" if elapsed else "-",
            detail,
        )
    console.print(table)
    if any(row[4] == "error" for row in rows):
        raise typer.Exit(1)


@mcp_app.command("tools")
def mcp_tools(
    server: str | None = typer.Argument(None, help="Optional server name."),
) -> None:
    """Discover tools from configured MCP servers."""
    _mcp_print_tools(server)


@mcp_app.command("test")
def mcp_test(
    server: str = typer.Argument(..., help="Server name to initialize and test."),
) -> None:
    """Initialize one MCP server and list its tools."""
    _mcp_print_tools(server)
    typer.echo(f"MCP server {server}: ok")


@app.command("eval")
def eval_suite(
    suite: str = typer.Option("golden", "--suite", help="golden, heldout, or traps."),
    harness: str = typer.Option("siwah", "--harness", help="siwah or naive."),
    tier: str = typer.Option("t3", "--tier", help="t0, t1, t2, or t3."),
    model: str | None = typer.Option(
        None,
        "--model",
        help=(
            "Model id. With --live it defaults to the configured main model; "
            "otherwise the deterministic mock harness is used."
        ),
    ),
    seed: int = typer.Option(0, "--seed"),
    runs: int = typer.Option(1, "--runs", min=1, max=10),
    max_steps: int = typer.Option(8, "--max-steps", min=1, max=100),
    limit: int | None = typer.Option(None, "--limit", min=1),
    only: str | None = typer.Option(None, "--only", help="Comma-separated task ids."),
    baseline: bool = typer.Option(False, "--baseline", help="Run the naive baseline too."),
    live: bool = typer.Option(
        False,
        "--live",
        help=(
            "Use the real provider and model. Requires SIWAH_LIVE=1, "
            "--max-allowance, and a configured provider."
        ),
    ),
    max_allowance: float | None = typer.Option(None, "--max-allowance"),
    no_cache: bool = typer.Option(False, "--no-cache"),
    write_budget: bool = typer.Option(
        False,
        "--write-budget",
        help="Write the calibrated budget table to config; requires --live.",
    ),
    as_json: bool = typer.Option(False, "--json"),
    output: Path | None = typer.Option(None, "--output", help="Report JSON path."),
    eval_dir: Path | None = typer.Option(None, "--eval-dir", help="Eval fixture root."),
) -> None:
    """Run an evaluation suite and render aggregate metrics."""
    from ..eval.mock import MOCK_MODEL
    from ..eval.report import comparison_summary, render_comparison, render_report, write_report
    from ..eval.runner import EvalRunner

    if live:
        if model is None:
            model = os.environ.get("SIWAH_LIVE_MODEL") or None
        if model is None:
            try:
                model = load_config().roles.main
            except ConfigError:
                model = None
        if not model:
            console.print(
                "[red]eval failed:[/red] --live requires a configured main model or --model"
            )
            raise typer.Exit(2)
    else:
        model = MOCK_MODEL
        if not as_json:
            typer.echo(
                "deterministic mock evaluation (no provider calls); "
                "use --live to measure a real model",
                err=True,
            )
    if write_budget and not live:
        console.print("[red]eval failed:[/red] --write-budget requires --live measurements")
        raise typer.Exit(2)
    if write_budget and tier.lower() == "t0":
        console.print("[red]eval failed:[/red] --write-budget cannot use a T0 validation run")
        raise typer.Exit(2)
    if baseline and harness != "siwah":
        console.print("[red]eval failed:[/red] --baseline compares siwah with naive")
        raise typer.Exit(2)
    runner = EvalRunner(eval_dir=eval_dir)

    async def execute(target_harness: str):
        return await runner.run(
            suite=suite,
            harness=target_harness,
            tier=tier,
            model=model,
            seed=seed,
            runs_per_task=runs,
            max_steps=max_steps,
            limit=limit,
            only=[item.strip() for item in only.split(",")] if only else None,
            use_cache=not no_cache,
            live=live,
            max_allowance=max_allowance,
        )

    try:
        report = asyncio.run(execute(harness))
        naive = asyncio.run(execute("naive")) if baseline else None
    except Exception as exc:
        console.print(f"[red]eval failed:[/red] {exc}")
        raise typer.Exit(2) from exc

    siwah_path = write_report(report, output)
    if naive is not None:
        naive_output = output.with_name(output.stem + "-naive.json") if output is not None else None
        naive_path = write_report(naive, naive_output)
    if write_budget and report.stopped_early:
        console.print("[red]eval failed:[/red] the run stopped at the allowance cap")
        raise typer.Exit(2)
    budget_path = (
        update_budget_config(report.budget_suggestion.model_dump()) if write_budget else None
    )

    if as_json:
        payload: dict[str, object] = {"siwah": report.model_dump(mode="json")}
        if naive is not None:
            payload["naive"] = naive.model_dump(mode="json")
            payload["comparison"] = comparison_summary(report, naive)
        if budget_path is not None:
            payload["budget_config"] = str(budget_path)
        typer.echo(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        console.print(render_report(report))
        if report.validation_errors:
            for error in report.validation_errors:
                console.print(f"[red]validation:[/red] {error}")
        if naive is not None:
            console.print(render_comparison(report, naive))
            summary = comparison_summary(report, naive)
            console.print(
                f"delta pass rate: {summary['delta']:+.3f}; siwah higher: {summary['siwah_higher']}"
            )
        console.print(f"report: {siwah_path}")
        if naive is not None:
            console.print(f"baseline report: {naive_path}")
        if budget_path is not None:
            console.print(f"budget config: {budget_path}")

    if report.validation_errors:
        raise typer.Exit(1)
    if report.metrics.passed < report.metrics.tasks:
        raise typer.Exit(1)


@app.command()
def doctor() -> None:
    """Check local configuration and runtime readiness."""
    ensure_home()
    problems = 0
    console.print(f"siwah {__version__}")
    console.print(f"home: {siwah_home()}")
    config_ok = True
    try:
        config = load_config()
    except ConfigError as exc:
        console.print(f"[red]config error:[/red] {exc}")
        config = Config()
        config_ok = False
        problems += 1
    console.print(f"config: {config_path()} ({'exists' if config_path().exists() else 'missing'})")
    if config_ok:
        for warning in config_warnings(config):
            console.print(f"[yellow]config warning:[/yellow] {warning.message}")
    kernel_status = verify_manifest(repo_root())
    console.print(f"kernel: {kernel_status.summary()}")
    if kernel_status.present and not kernel_status.ok:
        problems += 1
    console.print(
        f"budget: {config.budget.max_allowance_per_cycle} per cycle, "
        f"{config.budget.max_cycles_per_day} cycles/day, "
        f"reserve {config.budget.reserve_weekly_pct}%"
    )
    console.print(
        f"evolution: auto={config.evolution.auto}, "
        f"min_sessions={config.evolution.min_sessions}, "
        f"cooldown={config.evolution.cooldown_minutes}m"
    )
    console.print(f"auth: {auth_path()} ({'exists' if auth_path().exists() else 'missing'})")
    ensure_harness()
    console.print(f"harness: {harness_dir()} (skills={len(list_skills())})")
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
    store = AuthStore()
    for name, provider in config.providers.items():
        env_name = provider.auth.env
        env_set = bool(env_name and os.environ.get(env_name))
        credential = (
            "none"
            if provider.auth.scheme == "none"
            else "chatgpt"
            if supports_chatgpt_login(provider) and _chatgpt_connected()
            else "missing"
            if supports_chatgpt_login(provider)
            else "env"
            if env_set
            else "file"
            if store.configured(name)
            else "missing"
        )
        console.print(f"provider {name}: {provider.api}, credential={credential}")
    try:
        store_db = Store()
        report = inspect_home(store_db)
        store_db.close()
        console.print(f"state db: ok ({state_path()})")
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


@app.command("clean")
def clean(
    sessions: bool = typer.Option(
        True, "--sessions/--no-sessions", help="Remove orphaned session artifacts."
    ),
    logs: bool = typer.Option(False, "--logs", help="Rotate daemon.log when it is large."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Show what would be removed."),
    yes: bool = typer.Option(False, "--yes", help="Do not ask for confirmation."),
) -> None:
    """Remove stale local artifacts under ~/.siwah."""
    store = Store()
    try:
        removed: list[Path] = []
        if sessions:
            report = inspect_home(store)
            count = report.orphan_count
            if (
                count
                and not dry_run
                and not yes
                and not typer.confirm(f"Remove {count} orphaned session artifact(s)?")
            ):
                raise typer.Exit(1)
            removed = prune_orphans(store, dry_run=dry_run)
            for path in removed[:50]:
                typer.echo(f"{'would remove' if dry_run else 'removed'} {path}")
            if len(removed) > 50:
                typer.echo(f"... and {len(removed) - 50} more")
            if not removed:
                typer.echo("No orphaned session artifacts.")
        if logs:
            rotated = rotate_daemon_log(dry_run=dry_run)
            if rotated:
                typer.echo(f"{'would rotate' if dry_run else 'rotated'} {rotated}")
            else:
                typer.echo("daemon.log is missing or below the rotation threshold.")
    finally:
        store.close()


@app.command("install-tui")
def install_tui(
    force: bool = typer.Option(False, "--force", help="Download even if a binary is present."),
    version: str | None = typer.Option(
        None, "--version", help="Release version to download; defaults to this siwah version."
    ),
) -> None:
    """Download the platform TUI binary from the matching GitHub release."""
    try:
        path = ensure_tui_binary(version=version, force=force)
    except TuiInstallError as exc:
        typer.echo(f"Could not install the TUI: {exc}", err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"TUI installed to {path}")


@app.command("update")
def update(
    apply: bool = typer.Option(
        False, "--apply", help="Fast-forward the checkout and rebuild the TUI."
    ),
    refresh: bool = typer.Option(False, "--refresh", help="Ignore the cached version check."),
    json_output: bool = typer.Option(False, "--json", help="Print JSON."),
) -> None:
    """Check GitHub for a newer siwah version, or install it."""
    if apply:
        result = apply_update()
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
    status = check_for_update(refresh=refresh)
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


def _canonical_openapi(value: object) -> object:
    """Sort enum values so generated contracts do not depend on the runtime."""
    if isinstance(value, dict):
        return {
            key: (
                sorted(item)
                if key == "enum"
                and isinstance(item, list)
                and all(isinstance(entry, str) for entry in item)
                else _canonical_openapi(item)
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_canonical_openapi(item) for item in value]
    return value


@app.command("uninstall")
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
            f"Also delete all siwah data in {siwah_home()}? "
            "This removes sessions, memory, credentials, and the source checkout.",
            default=False,
        )
        data_confirmed = True
    if purge and not yes and not dry_run and not data_confirmed:
        if not sys.stdin.isatty():
            typer.echo("Pass --yes to confirm --purge in a non-interactive shell.", err=True)
            raise typer.Exit(2)
        typer.confirm(
            f"Permanently delete {siwah_home()}? This cannot be undone.",
            default=False,
            abort=True,
        )
    try:
        plan = build_uninstall_plan(
            purge=purge,
            keep_source=keep_source,
            keep_tui=keep_tui,
        )
    except UninstallError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc

    for line in plan_lines(plan):
        typer.echo(line)
    if dry_run:
        return

    result = execute_plan(plan)
    for path in result.removed:
        typer.echo(f"removed: {path}")
    for error in result.errors:
        typer.echo(f"error: {error}", err=True)
    for note in result.notes:
        typer.echo(f"note: {note}")
    if result.errors:
        raise typer.Exit(1)


@extension_app.command("list")
def extension_list(
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """List installed subprocess extensions and their capability manifests."""

    from ..extensions import list_extensions

    extensions = list_extensions()
    rows = [
        {
            "name": extension.name,
            "version": extension.manifest.version if extension.manifest else None,
            "description": extension.manifest.description if extension.manifest else "",
            "capabilities": list(extension.manifest.capabilities) if extension.manifest else [],
            "timeout_s": extension.manifest.timeout_s if extension.manifest else None,
            "valid": extension.error is None,
            "error": extension.error,
        }
        for extension in extensions
    ]
    if json_output:
        typer.echo(json.dumps(rows, indent=2, ensure_ascii=False))
        return
    if not rows:
        typer.echo("No extensions installed.")
        return
    table = Table(title="extensions")
    table.add_column("name")
    table.add_column("version")
    table.add_column("capabilities")
    table.add_column("state")
    for row in rows:
        state = "ok" if row["valid"] else f"invalid: {row['error']}"
        table.add_row(
            str(row["name"]),
            str(row["version"] or "-"),
            ",".join(row["capabilities"]) or "(none)",
            state,
        )
    console.print(table)


@extension_app.command("tools")
def extension_tools_cmd(
    name: str = typer.Argument(..., help="Extension name."),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Run the extension handshake and list its declared tools."""

    from ..extensions import ExtensionError, list_extension_tools

    try:
        tools = asyncio.run(list_extension_tools(name))
    except ExtensionError as exc:
        typer.echo(f"Extension tools failed: {exc}", err=True)
        raise typer.Exit(2) from exc
    if json_output:
        typer.echo(json.dumps(tools, indent=2, ensure_ascii=False))
        return
    if not tools:
        typer.echo("No tools declared.")
        return
    table = Table(title=f"{name} tools")
    table.add_column("name")
    table.add_column("description")
    for tool in tools:
        table.add_row(str(tool["name"]), str(tool["description"]))
    console.print(table)


@extension_app.command("call")
def extension_call_cmd(
    name: str = typer.Argument(..., help="Extension name."),
    tool: str = typer.Argument(..., help="Tool name."),
    args: str = typer.Option("{}", "--args", help="JSON object with tool arguments."),
    timeout: float | None = typer.Option(None, "--timeout", help="Override timeout in seconds."),
) -> None:
    """Call one tool on a safe subprocess extension and print its JSON result."""

    from ..extensions import ExtensionError, call_extension_tool

    try:
        parsed = json.loads(args)
    except json.JSONDecodeError as exc:
        typer.echo(f"Extension call failed: invalid --args JSON: {exc}", err=True)
        raise typer.Exit(2) from exc
    if not isinstance(parsed, dict):
        typer.echo("Extension call failed: --args must be a JSON object", err=True)
        raise typer.Exit(2)
    try:
        result = asyncio.run(call_extension_tool(name, tool, parsed, timeout_s=timeout))
    except ExtensionError as exc:
        typer.echo(f"Extension call failed: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(json.dumps(result, indent=2, ensure_ascii=False))


@sbom_app.command("generate")
def sbom_generate(
    output: Path | None = typer.Option(
        None, "--output", "-o", help="Write the SBOM JSON to a file."
    ),
    sign: bool = typer.Option(False, "--sign", help="Write a detached HMAC-SHA256 signature."),
    key: Path | None = typer.Option(
        None, "--key", help="Provenance key file (default in SIWAH_HOME)."
    ),
) -> None:
    """Generate a local CycloneDX-shaped SBOM for siwah, plugins, and installed packages."""

    from ..supply_chain import SupplyChainError, build_sbom, sign_file

    try:
        payload = json.dumps(build_sbom(), indent=2, ensure_ascii=False) + "\n"
        if output is None:
            if sign:
                typer.echo("--sign requires --output so the signature can sit beside it", err=True)
                raise typer.Exit(2)
            typer.echo(payload, nl=False)
            return
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(payload, encoding="utf-8")
        typer.echo(f"wrote {output}")
        if sign:
            signature = sign_file(output, key_path=key)
            typer.echo(f"signature {signature}")
    except (OSError, SupplyChainError) as exc:
        typer.echo(f"SBOM failed: {exc}", err=True)
        raise typer.Exit(2) from exc


@sbom_app.command("verify")
def sbom_verify(
    path: Path = typer.Argument(..., help="SBOM JSON file."),
    signature: Path | None = typer.Option(None, "--signature", help="Detached signature file."),
    key: Path | None = typer.Option(
        None, "--key", help="Provenance key file (default in SIWAH_HOME)."
    ),
) -> None:
    """Verify a detached HMAC-SHA256 signature against an SBOM file."""

    from ..supply_chain import verify_file

    ok, detail = verify_file(path, signature_path=signature, key_path=key)
    if not ok:
        typer.echo(f"SBOM signature invalid: {detail}", err=True)
        raise typer.Exit(1)
    typer.echo("SBOM signature ok")


@notifications_app.command("list")
def notifications_list(
    limit: int = typer.Option(20, "--limit", min=1, max=500, help="Maximum notifications."),
    unread: bool = typer.Option(False, "--unread", help="Only unread notifications."),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """List durable evolution notifications."""

    from ..notifications import list_notifications

    records = list_notifications(limit=limit, unread_only=unread)
    if json_output:
        typer.echo(json.dumps(records, indent=2, ensure_ascii=False))
        return
    if not records:
        typer.echo("No notifications.")
        return
    table = Table(title="notifications")
    table.add_column("when")
    table.add_column("kind")
    table.add_column("title")
    table.add_column("body")
    for record in records:
        table.add_row(
            str(record.get("ts", ""))[:19],
            "unread" if not record.get("read") else "read",
            str(record.get("title", "")),
            str(record.get("body", "")),
        )
    console.print(table)


@notifications_app.command("read")
def notifications_read(
    ids: list[str] | None = typer.Argument(None, help="Notification ids; omit to mark all read."),
) -> None:
    """Mark notifications read."""

    from ..notifications import mark_read

    changed = mark_read(ids or None)
    typer.echo(f"marked {changed} notification(s) read")


@notifications_app.command("clear")
def notifications_clear(
    yes: bool = typer.Option(False, "--yes", help="Skip confirmation."),
) -> None:
    """Delete all local notifications."""

    from ..notifications import clear_notifications, notifications_path

    if not yes and sys.stdin.isatty():
        typer.confirm(f"Delete all notifications in {notifications_path()}?", abort=True)
    removed = clear_notifications()
    typer.echo(f"removed {removed} notification(s)")


@app.command("openapi")
def openapi() -> None:
    """Print the OpenAPI schema used to generate TypeScript types."""
    from ..server.app import create_app

    schema = _canonical_openapi(create_app(Config(), runtime=None).openapi())
    typer.echo(json.dumps(schema, indent=2, sort_keys=True))


def _resolve_model_ref(
    config: Config, value: str | None, provider: str | None, model_id: str | None
) -> ModelRef:
    if value:
        return ModelRef.parse(value)
    if model_id:
        if provider:
            return ModelRef(provider=provider, model=model_id)
        main = config.roles.main
        if main:
            return ModelRef.parse(main).model_copy(update={"model": model_id})
        raise ConfigError("Pass --provider with --model")
    if config.roles.main:
        return ModelRef.parse(config.roles.main)
    raise ConfigError("Pass a provider/model-id or configure [roles].main")


if __name__ == "__main__":
    app()


__all__ = ["app", "run", "serve"]

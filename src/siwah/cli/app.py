"""siwah command application wiring."""

from __future__ import annotations

import typer

from ..version import __version__
from . import context
from .commands import (
    auth as auth_commands,
)
from .commands import (
    cron as cron_commands,
)
from .commands import (
    daemon as daemon_commands,
)
from .commands import (
    export as export_commands,
)
from .commands import (
    extension as extension_commands,
)
from .commands import (
    kernel as kernel_commands,
)
from .commands import (
    maintenance as maintenance_commands,
)
from .commands import (
    mcp as mcp_commands,
)
from .commands import (
    memory as memory_commands,
)
from .commands import (
    models as models_commands,
)
from .commands import (
    openapi as openapi_commands,
)
from .commands import (
    plugin as plugin_commands,
)
from .commands import (
    policy as policy_commands,
)
from .commands import (
    review as review_commands,
)
from .commands import (
    run as run_commands,
)
from .commands import (
    sandbox as sandbox_commands,
)
from .commands import (
    sbom as sbom_commands,
)
from .commands import (
    skills as skills_commands,
)
from .commands import (
    workflow as workflow_commands,
)
from .commands import (
    worktree as worktree_commands,
)
from .entrypoint import configure_streams

configure_streams()

app = typer.Typer(
    name="siwah",
    help="Local-first coding agent for the terminal.",
    no_args_is_help=False,
    add_completion=False,
)
app.add_typer(auth_commands.auth_app, name="auth")
app.add_typer(models_commands.models_app, name="models")
app.add_typer(skills_commands.skills_app, name="skills")
app.add_typer(memory_commands.memory_app, name="memory")
app.add_typer(kernel_commands.kernel_app, name="kernel")
app.add_typer(mcp_commands.mcp_app, name="mcp")
app.add_typer(plugin_commands.plugin_app, name="plugin")
app.add_typer(cron_commands.cron_app, name="cron")
app.add_typer(worktree_commands.worktree_app, name="worktree")
app.add_typer(workflow_commands.workflow_app, name="workflow")
app.add_typer(policy_commands.policy_app, name="policy")
app.add_typer(sandbox_commands.sandbox_app, name="sandbox")
app.add_typer(extension_commands.extension_app, name="extension")
app.add_typer(sbom_commands.sbom_app, name="sbom")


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
        raise typer.Exit(context.launch_tui(allow_all=allow_all))


app.command()(run_commands.run)
app.command("review")(review_commands.review)
app.command()(daemon_commands.serve)
app.command()(daemon_commands.acp)
app.command("supervise", hidden=True)(daemon_commands.supervise)
app.command()(kernel_commands.rollback)
app.command()(kernel_commands.audit)
app.command()(kernel_commands.trace)
app.command("export")(export_commands.export_session)
app.command()(maintenance_commands.doctor)
app.command("clean")(maintenance_commands.clean)
app.command("install-tui")(maintenance_commands.install_tui)
app.command("update")(maintenance_commands.update)
app.command("uninstall")(maintenance_commands.uninstall)
app.command("openapi")(openapi_commands.openapi)

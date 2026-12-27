"""CLI command group."""

from __future__ import annotations

import json
import os
from pathlib import Path

import typer
from rich.table import Table

from .. import context
from ..context import console

plugin_app = typer.Typer(help="Manage declarative plugin bundles.", no_args_is_help=True)


@plugin_app.command("search")
def plugin_search(
    query: str = typer.Argument("", help="Search text; empty lists every plugin."),
    index: str | None = typer.Option(None, "--index", help="Catalog JSON path or URL."),
    json_output: bool = typer.Option(False, "--json", help="Print JSON."),
) -> None:
    """Search a plugin catalog."""

    from ...catalog import CatalogError, fetch_catalog, search_catalog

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

    infos = context.list_plugins()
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

    info = next((item for item in context.list_plugins() if item.name == name), None)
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

    from ...catalog import CatalogError, fetch_catalog, resolve_entry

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
        info = context.install_plugin(
            resolved_source, force=force, expected_checksum=expected_checksum
        )
    except context.PluginError as exc:
        typer.echo(f"Plugin install failed: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(f"Installed {info.name} {info.version} at {info.path}")
    if info.checksum:
        typer.echo(f"sha256 {info.checksum}")
    capabilities = context.plugin_capabilities(info.path)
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
        info = context.update_plugin(name)
    except context.PluginError as exc:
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
        context.remove_plugin(name)
    except context.PluginError as exc:
        typer.echo(f"Plugin remove failed: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(f"Removed plugin {name}")


@plugin_app.command("enable")
def plugin_enable(name: str = typer.Argument(..., help="Plugin name.")) -> None:
    """Enable a plugin for the next session."""

    try:
        info = context.set_enabled(name, True)
    except context.PluginError as exc:
        typer.echo(f"Plugin enable failed: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(f"Enabled plugin {info.name}")


@plugin_app.command("disable")
def plugin_disable(name: str = typer.Argument(..., help="Plugin name.")) -> None:
    """Disable a plugin without removing its files."""

    try:
        info = context.set_enabled(name, False)
    except context.PluginError as exc:
        typer.echo(f"Plugin disable failed: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(f"Disabled plugin {info.name}")

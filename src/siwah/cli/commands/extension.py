"""CLI command group."""

from __future__ import annotations

import asyncio
import json

import typer
from rich.table import Table

from ..context import console

extension_app = typer.Typer(
    help="Inspect and call safe subprocess extensions.", no_args_is_help=True
)


@extension_app.command("list")
def extension_list(
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """List installed subprocess extensions and their capability manifests."""

    from ...extensions import list_extensions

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

    from ...extensions import ExtensionError, list_extension_tools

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

    from ...extensions import ExtensionError, call_extension_tool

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

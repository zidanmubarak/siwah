"""CLI command group."""

from __future__ import annotations

import asyncio
import json
import time

import typer
from rich.table import Table

from .. import context
from ..context import console

mcp_app = typer.Typer(help="Manage MCP servers and tools.", no_args_is_help=True)


def _mcp_pairs(values: list[str] | None, label: str) -> dict[str, str]:
    pairs: dict[str, str] = {}
    for value in values or []:
        if "=" not in value:
            raise context.McpError(f"{label} must use Name=Value: {value}")
        key, item = value.split("=", 1)
        if not key.strip():
            raise context.McpError(f"{label} has an empty name: {value}")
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
    manager: context.McpManager, server: str | None
) -> tuple[dict[str, list[context.McpToolInfo]], dict[str, str]]:
    async def run() -> tuple[dict[str, list[context.McpToolInfo]], dict[str, str]]:
        try:
            return await manager.list_tools_report(server)
        finally:
            await manager.close()

    return asyncio.run(run())


def _mcp_manager() -> context.McpManager:
    payload = context.load_mcp_config(strict=True)
    return context.McpManager(payload.get("servers", {}), include_plugins=True)


@mcp_app.command("path")
def mcp_path() -> None:
    """Print the MCP configuration file path."""
    context.ensure_harness()
    typer.echo(str(context.mcp_config_path()))


@mcp_app.command("list")
def mcp_list(
    tools: bool = typer.Option(False, "--tools", help="Discover tools (starts servers)."),
) -> None:
    """List configured MCP servers."""
    context.ensure_harness()
    try:
        manager = _mcp_manager()
    except context.McpError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc
    infos = manager.describe()
    if not infos:
        typer.echo(
            "No MCP servers configured. Add one with `siwah mcp add <name> "
            '--command "..."` or `--url https://...`.'
        )
        typer.echo(f"Config: {context.mcp_config_path()}")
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
        oauth = context.oauth_status(info.name) if info.auth == "oauth" else "-"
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
    context.ensure_harness()
    try:
        if bearer_token_env_var is not None and not url:
            raise context.McpError("--bearer-token-env-var requires --url")
        if command and url:
            raise context.McpError("Use --command for stdio or --url for HTTP, not both")
        if command:
            parts = context.split_command(command)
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
                raise context.McpError("--arg, --env, and --cwd are only valid with --command")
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
                raise context.McpError(
                    "--auth, --scope, --client-id, and --client-secret-env require --url"
                )
            raise context.McpError("Provide --command (stdio) or --url (HTTP)")
        if transport:
            requested = transport.strip().lower()
            if requested in {"streamable-http", "streamable_http"}:
                requested = "http"
            if requested not in {"stdio", "http"}:
                raise context.McpError("--transport must be stdio or http")
            if requested != config["transport"]:
                raise context.McpError("--transport does not match --command/--url")
        if header and config["transport"] != "http":
            raise context.McpError("--header is only valid with --url")
        config["timeout_s"] = timeout_s
        if description:
            config["description"] = description
        config = context.normalize_server(name, config)
        payload = context.load_mcp_config(strict=True)
        servers = payload.setdefault("servers", {})
        if name in servers and not force:
            raise context.McpError(f"MCP server {name} already exists; use --force to replace it")
        servers[name] = config
        path = context.save_mcp_config(payload)
    except context.McpError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc
    typer.echo(f"Saved {name} ({config['transport']}) to {path}")


@mcp_app.command("remove")
def mcp_remove(
    name: str = typer.Argument(..., help="Server name to remove."),
) -> None:
    """Remove an MCP server definition."""
    context.ensure_harness()
    try:
        payload = context.load_mcp_config(strict=True, include_plugins=False)
        servers = payload.get("servers", {})
        if name not in servers:
            if name in context.plugin_mcp_servers():
                raise context.McpError(
                    f"MCP server {name} is provided by a plugin; "
                    "disable or remove the plugin instead"
                )
            raise context.McpError(f"Unknown MCP server: {name}")
        del servers[name]
        path = context.save_mcp_config(payload)
    except context.McpError as exc:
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

    context.ensure_harness()
    try:
        payload = context.load_mcp_config(strict=True)
        servers = payload.get("servers", {})
        raw = servers.get(name)
        if not isinstance(raw, dict):
            raise context.McpError(f"Unknown MCP server: {name}")
        config = context.normalize_server(name, raw)
        if config["transport"] != "http":
            raise context.McpError(f"MCP server {name} is not an HTTP server")
        if config.get("auth") != "oauth":
            raise context.McpError(f"MCP server {name} is not configured with auth=oauth")
    except context.McpError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc

    client = context.OAuthClient(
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
    except (context.McpAuthRequired, context.McpOAuthError, context.httpx.HTTPError) as exc:
        typer.echo(f"OAuth failed: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(f"OAuth authenticated: {name}")
    typer.echo(f"state: {context.oauth_state_path(name)}")


@mcp_app.command("logout")
def mcp_logout(name: str = typer.Argument(..., help="MCP server to log out.")) -> None:
    """Remove stored OAuth tokens for an MCP server."""

    context.ensure_harness()
    removed = context.delete_state(name)
    typer.echo(f"OAuth state removed: {name}" if removed else f"No OAuth state for {name}")


@mcp_app.command("show")
def mcp_show(
    name: str = typer.Argument(..., help="Server name to show."),
) -> None:
    """Show one server definition with secret values redacted."""
    context.ensure_harness()
    payload = context.load_mcp_config(strict=True)
    servers = payload.get("servers", {})
    config = servers.get(name)
    if not isinstance(config, dict):
        typer.echo(f"Unknown MCP server: {name}", err=True)
        raise typer.Exit(2)
    typer.echo(json.dumps(_mcp_redact(config), indent=2, ensure_ascii=False))


def _mcp_print_tools(server: str | None) -> None:
    context.ensure_harness()
    try:
        manager = _mcp_manager()
    except context.McpError as exc:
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
    context.ensure_harness()
    try:
        manager = _mcp_manager()
    except context.McpError as exc:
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
                oauth = context.oauth_status(info.name) if info.auth == "oauth" else "-"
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

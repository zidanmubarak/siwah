"""CLI command group."""

from __future__ import annotations

import asyncio
import contextlib
import os
import webbrowser

import typer

from .. import context

auth_app = typer.Typer(help="Manage provider credentials.", no_args_is_help=True)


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
        config = context.load_config()
    except context.ConfigError as exc:
        typer.echo(f"Config error: {exc}", err=True)
        raise typer.Exit(2) from exc
    name = provider
    if name is None:
        try:
            config = context.add_default_providers()
        except (OSError, context.ConfigError) as exc:
            typer.echo(f"Config error: {exc}", err=True)
            raise typer.Exit(2) from exc
        if len(config.providers) == 1:
            name = next(iter(config.providers))
        else:
            typer.echo("Configured providers: " + ", ".join(config.providers))
            name = typer.prompt("Provider name")
    elif name not in config.providers:
        if name not in context.default_provider_names():
            typer.echo(
                f"Unknown provider '{name}'. Add it to {context.config_path()} first.", err=True
            )
            raise typer.Exit(2)
        try:
            config = context.add_default_providers()
        except (OSError, context.ConfigError) as exc:
            typer.echo(f"Config error: {exc}", err=True)
            raise typer.Exit(2) from exc
    if name not in config.providers:
        typer.echo(f"Unknown provider '{name}'. Add it to {context.config_path()} first.", err=True)
        raise typer.Exit(2)
    preset = config.providers[name]
    if preset.auth.scheme == "none":
        typer.echo(f"{name} does not require a credential.")
        return
    if context.supports_chatgpt_login(preset):
        if api_key:
            typer.echo("Use the openai provider for API-key authentication.", err=True)
            raise typer.Exit(2)
        try:
            asyncio.run(_chatgpt_login(account))
        except context.AuthError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(2) from exc
        typer.echo("ChatGPT account connected.")
        return
    if not api_key and context.supports_browser_login(preset):
        login = context.OpenRouterLogin()
        url = login.authorization_url()
        typer.echo(f"Open {url} and copy the one-time code after signing in.")
        with contextlib.suppress(OSError, webbrowser.Error):
            webbrowser.open(url)
        code = typer.prompt("OpenRouter sign-in code", hide_input=True)
        try:
            key = asyncio.run(login.exchange(code))
        except context.AuthError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(2) from exc
    else:
        key = typer.prompt(f"API key for {name}", hide_input=True)
    if not key.strip():
        typer.echo("Empty key; nothing saved.", err=True)
        raise typer.Exit(2)
    path = context.AuthStore().save_key(name, key.strip())
    typer.echo(f"Saved credential for {name} in {path}")


async def _chatgpt_login(account: str | None) -> None:
    auth = context.ChatGPTAuth()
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
            except context.ChatGPTSignInPending:
                await asyncio.sleep(0.5)
    finally:
        auth.close()


@auth_app.command("status")
def auth_status() -> None:
    """Show which providers have credentials, without printing secrets."""
    try:
        config = context.load_config()
    except context.ConfigError as exc:
        typer.echo(f"Config error: {exc}", err=True)
        raise typer.Exit(2) from exc
    store = context.AuthStore()
    for name, provider in config.providers.items():
        if context.supports_chatgpt_login(provider):
            try:
                accounts = context.ChatGPTAuth().accounts()
            except context.AuthError as exc:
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
        config = context.load_config()
    except context.ConfigError:
        config = None
    preset = config.providers.get(provider) if config is not None else None
    if preset is not None and context.supports_chatgpt_login(preset):
        try:
            revoked = asyncio.run(context.ChatGPTAuth().sign_out(account))
        except context.AuthError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(2) from exc
        typer.echo(
            "Signed out."
            if revoked
            else "Signed out locally. Check connected apps in ChatGPT Settings."
        )
        return
    removed = context.AuthStore().delete_key(provider)
    typer.echo("Removed." if removed else "No stored key for that provider.")

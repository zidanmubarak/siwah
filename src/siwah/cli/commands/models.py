"""CLI command group."""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime
from pathlib import Path

import typer
from rich.table import Table

from .. import context
from ..context import console

models_app = typer.Typer(help="List and probe models.", no_args_is_help=True)


def _training_label(provider: str, model: str) -> str:
    try:
        profile = context.load_profile(provider, model)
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
        config = context.load_config()
    except context.ConfigError as exc:
        typer.echo(f"Config error: {exc}", err=True)
        raise typer.Exit(2) from exc
    if not config.providers:
        typer.echo(f"No providers configured in {context.config_path()}.", err=True)
        raise typer.Exit(2)
    names = [provider] if provider else list(config.providers)
    if provider is None:
        # Local presets need no credential but may not be running. Only probe
        # them when explicitly requested so an offline Ollama/LM Studio server
        # does not break the catalog for credentialed providers.
        names = [name for name in names if config.providers[name].auth.scheme != "none"]
    auth_store = context.AuthStore()

    def has_credential(name: str) -> bool:
        item = config.providers[name]
        if item.auth.scheme == "none":
            return True
        if context.supports_chatgpt_login(item):
            return context._chatgpt_connected()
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

    async def fetch() -> tuple[list[tuple[str, context.ModelInfo]], list[str]]:
        registry = context.ProviderRegistry(config, context.AuthStore())
        rows: list[tuple[str, context.ModelInfo]] = []
        failures: list[str] = []
        try:
            for name in names:
                try:
                    models = await registry.list_models(name)
                except (context.ProviderError, context.AuthError, context.ConfigError) as exc:
                    failures.append(f"{name}: {exc}")
                    continue
                for model in models:
                    rows.append((f"{name}/{model.id}", model))
            return rows, failures
        finally:
            await registry.aclose()

    try:
        rows, failures = asyncio.run(fetch())
    except (context.ProviderError, context.AuthError, context.ConfigError) as exc:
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
        config = context.load_config()
    except context.ConfigError as exc:
        typer.echo(f"Config error: {exc}", err=True)
        raise typer.Exit(2) from exc
    try:
        reference = _resolve_model_ref(config, model_ref, provider, model_id)
    except (ValueError, context.ConfigError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc

    async def probe() -> tuple[context.ModelProfile, Path]:
        registry = context.ProviderRegistry(config, context.AuthStore())
        try:
            adapter = registry.adapter(reference.provider)
            info = None
            try:
                models = await adapter.list_models()
                info = next((item for item in models if item.id == reference.model), None)
            except (context.ProviderError, context.AuthError):
                info = None
            profile = await context.probe_model(
                adapter,
                reference.provider,
                reference.model,
                model_info=info.model_dump(mode="json") if info else None,
            )
            try:
                previous = context.load_profile(reference.provider, reference.model)
            except (OSError, ValueError):
                previous = None
            profile = context.merge_privacy(profile, previous)
            profile.probed_at = datetime.now(UTC).isoformat()
            return profile, context.save_profile(profile)
        finally:
            await registry.aclose()

    try:
        profile, path = asyncio.run(probe())
    except (context.ProviderError, context.AuthError, context.ConfigError) as exc:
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
            "If the provider contract confirms training is off for your data, record it with: "
            f"siwah models privacy {reference.provider}/{reference.model} --training false"
        )


@models_app.command("privacy")
def models_privacy(
    model_ref: str = typer.Argument(..., help="provider/model-id."),
    training: str = typer.Option(..., "--training", help="false, true, or unknown."),
    retention_days: int | None = typer.Option(None, "--retention-days", min=0),
) -> None:
    """Record a provider privacy assertion for a probed model."""

    try:
        config = context.load_config()
    except context.ConfigError as exc:
        typer.echo(f"Config error: {exc}", err=True)
        raise typer.Exit(2) from exc
    try:
        reference = _resolve_model_ref(config, model_ref, None, None)
    except (ValueError, context.ConfigError) as exc:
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
        _, path = context.set_privacy(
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


def _resolve_model_ref(
    config: context.Config, value: str | None, provider: str | None, model_id: str | None
) -> context.ModelRef:
    if value:
        return context.ModelRef.parse(value)
    if model_id:
        if provider:
            return context.ModelRef(provider=provider, model=model_id)
        main = config.roles.main
        if main:
            return context.ModelRef.parse(main).model_copy(update={"model": model_id})
        raise context.ConfigError("Pass --provider with --model")
    if config.roles.main:
        return context.ModelRef.parse(config.roles.main)
    raise context.ConfigError("Pass a provider/model-id or configure [roles].main")

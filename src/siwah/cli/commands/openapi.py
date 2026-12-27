"""CLI command group."""

from __future__ import annotations

import json

import typer

from .. import context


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


def openapi() -> None:
    """Print the OpenAPI schema used to generate TypeScript types."""
    from ...server.app import create_app

    schema = _canonical_openapi(create_app(context.Config(), runtime=None).openapi())
    typer.echo(json.dumps(schema, indent=2, sort_keys=True))

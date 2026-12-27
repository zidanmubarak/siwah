"""siwah command line interface.

Compatibility facade over :mod:`siwah.cli.app` and lazily resolved command
dependencies. Importing this module stays lightweight; command handlers resolve
providers, storage, and runtime helpers on first use.
"""

from __future__ import annotations

from typing import Any

from . import context
from .app import app
from .app import main as main
from .commands.daemon import serve
from .commands.run import run

console = context.console


def __getattr__(name: str) -> Any:
    if name == "context":
        raise AttributeError(name)
    return getattr(context, name)


if __name__ == "__main__":
    app()

__all__ = ["app", "main", "run", "serve"]

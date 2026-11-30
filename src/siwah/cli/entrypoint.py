"""Select the command before loading the full Typer command tree."""

from __future__ import annotations

import contextlib
import sys


def configure_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(AttributeError, ValueError):
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]


def main() -> int | None:
    args = sys.argv[1:]
    if args == ["supervise"]:
        from .supervise import run_supervisor

        return run_supervisor()
    if not args:
        from .launch import launch_tui

        configure_streams()
        return launch_tui()
    if args == ["serve"]:
        from .serve import run_daemon

        configure_streams()
        return run_daemon()

    from .main import app

    app()
    return None

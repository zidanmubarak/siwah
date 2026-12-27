"""Boot the HTTP daemon without loading unrelated CLI commands."""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import socket
import sys

from ..config import ConfigError, load_config
from ..core.storage import CorruptStateDatabase
from ..kernel.supervisor import STATE_DATABASE_CORRUPT_EXIT
from ..paths import config_path, runtime_path, write_private


def _port_available(host: str, port: int) -> bool:
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
        except OSError:
            return False
    return True


def _pick_free_port(host: str, preferred: int | None) -> tuple[int, bool]:
    """Return a usable port and whether a preferred port had to be replaced."""

    if preferred and preferred > 0 and _port_available(host, preferred):
        return preferred, False
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        port = int(sock.getsockname()[1])
    return port, bool(preferred and preferred > 0)


def run_daemon(*, host: str | None = None, port: int | None = None) -> int:
    """Start the daemon and local HTTP + SSE API."""
    import uvicorn

    from ..server.app import create_app
    from ..server.runtime import DaemonRuntime

    try:
        config = load_config()
    except ConfigError as exc:
        print(f"Config error: {exc}", file=sys.stderr)
        return 2
    try:
        runtime = DaemonRuntime(config, buddy_config_path=config_path())
    except CorruptStateDatabase as exc:
        print(str(exc), file=sys.stderr)
        return STATE_DATABASE_CORRUPT_EXIT
    token = os.environ.get("SIWAH_RUNTIME_TOKEN") or secrets.token_urlsafe(32)
    nonce = os.environ.get("SIWAH_SUPERVISOR_NONCE", "")
    bind_host = host or config.server.host
    requested_port = port if port is not None else config.server.port
    application = create_app(config, runtime=runtime, token=token, nonce=nonce)

    for attempt in range(3):
        bind_port, fallback = _pick_free_port(bind_host, requested_port if attempt == 0 else 0)
        if fallback and requested_port:
            print(
                f"port {requested_port} is busy; using free port {bind_port}",
                file=sys.stderr,
            )
        write_private(
            runtime_path(),
            json.dumps(
                {
                    "host": bind_host,
                    "port": bind_port,
                    "token": token,
                    "pid": os.getpid(),
                },
                indent=2,
            )
            + "\n",
        )
        print(f"siwah daemon: http://{bind_host}:{bind_port}/v1", flush=True)
        print(f"runtime credentials: {runtime_path()} (mode 600)", flush=True)
        try:
            uvicorn.run(application, host=bind_host, port=bind_port, log_level="info")
            return 0
        except (OSError, SystemExit) as exc:
            if attempt == 2:
                with contextlib.suppress(OSError):
                    runtime_path().unlink(missing_ok=True)
                print(f"could not start siwah daemon: {exc}", file=sys.stderr)
                return 1
            print(f"daemon port {bind_port} became busy; retrying", file=sys.stderr)
    return 1

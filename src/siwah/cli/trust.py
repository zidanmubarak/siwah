"""Interactive workspace consent, independent of tool permission policy."""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

from filelock import FileLock
from rich.console import Console, Group
from rich.live import Live
from rich.text import Text

from ..kernel.paths import siwah_home, write_private


def _key(workspace: Path) -> str:
    return os.path.normcase(str(workspace.resolve(strict=True)))


def _read_trust(path: Path) -> set[str]:
    if path.is_symlink():
        return set()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, UnicodeError):
        return set()
    if not isinstance(data, dict) or data.get("version") != 1:
        return set()
    entries = data.get("workspaces")
    if not isinstance(entries, list) or not all(isinstance(item, str) for item in entries):
        return set()
    return set(entries)


def _save_trust(path: Path, entries: set[str]) -> None:
    # Same-directory replace prevents a partial JSON write from granting trust.
    fd, name = tempfile.mkstemp(prefix=".workspace-trust-", dir=path.parent)
    os.close(fd)
    temporary = Path(name)
    try:
        write_private(temporary, json.dumps({"version": 1, "workspaces": sorted(entries)}) + "\n")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _read_key() -> str:
    if os.name == "nt":
        import msvcrt

        char = msvcrt.getwch()
        if char in {"\x00", "\xe0"}:
            return {"H": "up", "P": "down"}.get(msvcrt.getwch(), "")
        return char
    import select
    import termios
    import tty

    fd = sys.stdin.fileno()
    previous = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd, termios.TCSANOW)
        char = os.read(fd, 1)
        if char == b"\x1b":
            if (
                select.select([fd], [], [], 0.06)[0]
                and os.read(fd, 1) == b"["
                and select.select([fd], [], [], 0.06)[0]
            ):
                return {b"A": "up", b"B": "down"}.get(os.read(fd, 1), "")
            return "\x1b"
        return char.decode("ascii", errors="ignore") if char else "\x04"
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, previous)


def _ask(workspace: Path) -> bool:
    console = Console()
    # Default to exit. A stray Enter never grants trust.
    selected = 1
    safe_path = "".join(c if c.isprintable() else f"\\x{ord(c):02x}" for c in str(workspace))

    def view() -> Group:
        return Group(
            Text("Workspace trust", style="bold #DABB79"),
            Text(""),
            Text("Accessing workspace", style="dim"),
            Text(safe_path, style="bold"),
            Text(""),
            Text("Only continue if you trust the contents of this workspace."),
            Text(
                "Siwah may read and edit files, execute commands, and use tools "
                "according to your permission settings."
            ),
            Text(""),
            Text(
                ("› " if selected == 0 else "  ") + "1. Trust this workspace",
                style="#DABB79" if selected == 0 else "default",
            ),
            Text(
                ("› " if selected == 1 else "  ") + "2. Exit",
                style="#DABB79" if selected == 1 else "default",
            ),
            Text(""),
            Text("↑↓ or 1/2 select · Enter confirm · Esc exit", style="dim"),
        )

    with Live(
        view(), console=console, auto_refresh=False, redirect_stdout=False, redirect_stderr=False
    ) as live:
        while True:
            key = _read_key()
            if key in {"\x1b", "\x03", "\x04", "\x1a"}:
                return False
            if key in {"\r", "\n"}:
                return selected == 0
            if key in {"up", "1"}:
                selected = 0
            elif key in {"down", "2"}:
                selected = 1
            else:
                continue
            live.update(view(), refresh=True)


def confirm_workspace(workspace: Path) -> bool:
    """Remember consent for one canonical folder; never inherit parent consent."""
    key = _key(workspace)
    home = siwah_home().resolve()
    home.mkdir(parents=True, exist_ok=True)
    path = home / "workspace-trust.json"
    lock = FileLock(str(path) + ".lock", timeout=5)
    # Do not keep a cross-process lock while waiting for a human decision.
    with lock:
        if key in _read_trust(path):
            return True
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return False
    if not _ask(workspace):
        return False
    with lock:
        entries = _read_trust(path)
        entries.add(key)
        _save_trust(path, entries)
    return True

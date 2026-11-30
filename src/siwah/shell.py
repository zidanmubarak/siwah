"""Platform shell selection shared by foreground, background, and local sandbox runs."""

from __future__ import annotations

import asyncio
import contextlib
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import TypedDict

from .process import terminate_process_tree


def _git_bash() -> str | None:
    found = shutil.which("bash")
    if found and "system32" not in found.lower() and "windowsapps" not in found.lower():
        return found
    if os.name == "nt":
        program_files = os.environ.get("PROGRAMFILES") or r"C:\Program Files"
        for candidate in (
            Path(program_files) / "Git" / "bin" / "bash.exe",
            Path(program_files) / "Git" / "usr" / "bin" / "bash.exe",
        ):
            if candidate.is_file():
                return str(candidate)
    return None


def shell_argv(command: str) -> list[str]:
    """Return an argv that invokes a real shell for *command*.

    Windows uses Git Bash when available so the `bash` tool actually speaks
    POSIX shell. The cmd.exe fallback is only for machines without Git Bash.
    """

    bash = _git_bash()
    if bash:
        return [bash, "-lc", command]
    if os.name == "nt":
        return ["cmd", "/c", command]
    return ["/bin/sh", "-lc", command]


def captured_argv(argv: list[str], *, system_shell: bool = False) -> list[str]:
    if os.name != "nt":
        return argv
    # Use the real interpreter because a Windows venv launcher can leave the
    # worker running after its launcher's PID is terminated.
    executable = getattr(sys, "_base_executable", None) or sys.executable
    worker = Path(__file__).with_name("_windows_shell.py")
    mode = "shell" if system_shell else "exec"
    return [executable, "-I", "-S", str(worker), mode, *argv]


class _CaptureOptions(TypedDict, total=False):
    creationflags: int
    start_new_session: bool


class _SystemShellOptions(_CaptureOptions):
    cwd: str
    env: dict[str, str]
    stdin: int
    stdout: int
    stderr: int


def captured_spawn_options() -> _CaptureOptions:
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {"start_new_session": True}


async def capture_system_shell(
    command: str, *, cwd: Path, env: dict[str, str]
) -> asyncio.subprocess.Process:
    # Retain the native shell syntax used by verifier commands on each platform.
    options: _SystemShellOptions = {
        "cwd": str(cwd),
        "env": env,
        "stdin": asyncio.subprocess.DEVNULL,
        "stdout": asyncio.subprocess.PIPE,
        "stderr": asyncio.subprocess.STDOUT,
        **captured_spawn_options(),
    }
    if os.name == "nt":
        return await asyncio.create_subprocess_exec(
            *captured_argv([command], system_shell=True), **options
        )
    return await asyncio.create_subprocess_shell(command, **options)


async def terminate_captured_tree(process: asyncio.subprocess.Process) -> None:
    if os.name != "nt":
        await terminate_process_tree(process)
        return
    # Killing the Windows worker closes its job handle and terminates every
    # descendant, including those whose direct parent has already exited.
    if process.returncode is None:
        with contextlib.suppress(ProcessLookupError):
            process.kill()
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(process.wait(), timeout=5)


__all__ = [
    "capture_system_shell",
    "captured_argv",
    "captured_spawn_options",
    "shell_argv",
    "terminate_captured_tree",
]

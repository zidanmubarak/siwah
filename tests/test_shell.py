from __future__ import annotations

import asyncio
import os
import shutil
import sys
from pathlib import Path

import pytest

from siwah.shell import (
    capture_system_shell,
    captured_argv,
    captured_spawn_options,
    shell_argv,
    terminate_captured_tree,
)


def test_shell_argv_uses_a_real_shell():
    argv = shell_argv("echo siwah")
    assert argv[-1] == "echo siwah"
    if os.name == "nt":
        assert "bash" in argv[0].lower() or "cmd" in argv[0].lower()
        if shutil.which("bash"):
            assert "system32" not in argv[0].lower()
    else:
        assert argv[1] == "-lc"
        assert Path(argv[0]).name in {"sh", "bash", "dash", "zsh"}
        assert Path(argv[0]).is_file()


@pytest.mark.skipif(os.name != "nt", reason="Windows console isolation")
async def test_windows_powershell_uses_only_captured_streams():
    powershell = shutil.which("powershell.exe")
    if powershell is None:
        pytest.skip("Windows PowerShell is unavailable")
    process = await asyncio.create_subprocess_exec(
        *captured_argv(
            [
                powershell,
                "-NoLogo",
                "-NoProfile",
                "-Command",
                "[Console]::WriteLine('captured-out'); "
                "[Console]::Error.WriteLine('captured-err'); "
                "Read-Host 'controlled-prompt'; "
                "[Console]::WriteLine([Console]::IsInputRedirected); "
                "[Console]::WriteLine([Console]::IsOutputRedirected)",
            ]
        ),
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        **captured_spawn_options(),
    )
    try:
        output, _ = await asyncio.wait_for(process.communicate(), timeout=10)
        assert process.returncode == 0
        assert output.decode().splitlines() == ["captured-out", "captured-err", "True", "True"]
    finally:
        if process.returncode is None:
            await terminate_captured_tree(process)


@pytest.mark.skipif(os.name != "nt", reason="Windows process-tree ownership")
@pytest.mark.parametrize("complete_command", [False, True])
async def test_windows_capture_reaps_descendants(tmp_path: Path, complete_command: bool):
    script = tmp_path / "spawn_child.py"
    script.write_text(
        """import pathlib, subprocess, sys, time
ready, release, leak = map(pathlib.Path, ["child-ready", "parent-release", "leak"])
child = (
    "import pathlib,time; pathlib.Path('child-ready').touch(); time.sleep(2); "
    "pathlib.Path('leak').touch(); time.sleep(2)"
)
subprocess.Popen([sys.executable, "-c", child])
while not ready.exists():
    time.sleep(0.01)
print("ready", flush=True)
while not release.exists():
    time.sleep(0.01)
""",
        encoding="utf-8",
    )
    process = await asyncio.create_subprocess_exec(
        *captured_argv([sys.executable, str(script)]),
        cwd=tmp_path,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        **captured_spawn_options(),
    )
    assert process.stdout is not None
    try:
        assert await asyncio.wait_for(process.stdout.readline(), timeout=5) == b"ready\r\n"
        if complete_command:
            (tmp_path / "parent-release").touch()
            output, _ = await asyncio.wait_for(process.communicate(), timeout=1.5)
            assert output == b""
            assert process.returncode == 0
        else:
            reader = asyncio.create_task(process.communicate())
            await terminate_captured_tree(process)
            await asyncio.wait_for(reader, timeout=1.5)
            assert process.returncode is not None and process.returncode != 0
        assert not (tmp_path / "leak").exists()
    finally:
        if process.returncode is None:
            await terminate_captured_tree(process)


@pytest.mark.skipif(os.name != "nt", reason="Windows verifier shell capture")
async def test_verifier_system_shell_keeps_cmd_semantics(tmp_path: Path):
    process = await capture_system_shell(
        "echo first & echo %SIWAH_TEST_SHELL%",
        cwd=tmp_path,
        env={**os.environ, "SIWAH_TEST_SHELL": "second"},
    )
    try:
        output, _ = await asyncio.wait_for(process.communicate(), timeout=8)
        assert process.returncode == 0
        assert [line.rstrip() for line in output.decode().splitlines()] == ["first", "second"]
    finally:
        if process.returncode is None:
            await terminate_captured_tree(process)

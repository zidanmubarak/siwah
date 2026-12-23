from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from siwah.config import SandboxConfig
from siwah.sandbox import Sandbox


@pytest.mark.asyncio
async def test_local_sandbox_runs_a_command(tmp_path: Path):
    sandbox = Sandbox(SandboxConfig(backend="local"), cwd=tmp_path)
    result = await sandbox.run([sys.executable, "-c", "print('ok')"])
    assert result.ok
    assert result.backend == "local"
    assert "ok" in result.output


def test_docker_backend_requires_an_image(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(
        "siwah.sandbox.shutil.which",
        lambda name: "/usr/bin/docker" if name == "docker" else None,
    )
    without_image = Sandbox(SandboxConfig(image=""), cwd=tmp_path)
    assert without_image.backend() == "local"

    with_image = Sandbox(SandboxConfig(image="sandbox:latest"), cwd=tmp_path)
    assert with_image.backend() == "docker"


@pytest.mark.asyncio
async def test_explicit_docker_backend_requires_an_image(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(
        "siwah.sandbox.shutil.which",
        lambda name: "/usr/bin/docker" if name == "docker" else None,
    )
    sandbox = Sandbox(SandboxConfig(backend="docker", image=""), cwd=tmp_path)
    result = await sandbox.run(["sh", "-lc", "echo should-not-run"])
    assert not result.ok
    assert result.backend == "docker"
    assert "requires [sandbox].image" in result.output


@pytest.mark.asyncio
async def test_local_sandbox_timeout_kills_the_command(tmp_path: Path):
    sandbox = Sandbox(SandboxConfig(backend="local"), cwd=tmp_path)
    started = time.monotonic()
    result = await sandbox.run([sys.executable, "-c", "import time; time.sleep(30)"], timeout_s=0.2)
    elapsed = time.monotonic() - started
    assert not result.ok
    assert "timed out" in result.output
    assert elapsed < 5


@pytest.mark.asyncio
@pytest.mark.skipif(
    os.environ.get("SIWAH_TEST_DOCKER") != "1",
    reason="set SIWAH_TEST_DOCKER=1 to run the Docker integration test",
)
async def test_docker_sandbox_uses_the_linux_shell_and_workspace(tmp_path: Path):
    image = os.environ.get("SIWAH_TEST_DOCKER_IMAGE", "alpine:3.20")
    (tmp_path / "marker.txt").write_text("visible\n", encoding="utf-8")
    sandbox = Sandbox(SandboxConfig(backend="docker", image=image), cwd=tmp_path)
    result = await sandbox.shell("pwd && cat marker.txt")
    assert result.ok, result.output
    assert result.backend == "docker"
    assert "/workspace" in result.output
    assert "visible" in result.output


@pytest.mark.asyncio
@pytest.mark.skipif(
    os.environ.get("SIWAH_TEST_DOCKER") != "1",
    reason="set SIWAH_TEST_DOCKER=1 to run the Docker integration test",
)
async def test_docker_sandbox_timeout_removes_the_container(tmp_path: Path):
    image = os.environ.get("SIWAH_TEST_DOCKER_IMAGE", "alpine:3.20")
    sandbox = Sandbox(SandboxConfig(backend="docker", image=image), cwd=tmp_path)
    result = await sandbox.shell("sleep 30", timeout_s=1)
    assert not result.ok
    assert "timed out" in result.output
    listing = subprocess.run(
        ["docker", "ps", "-a", "--filter", "name=siwah-sandbox-", "--format", "{{.Names}}"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert f"-{os.getpid()}-" not in listing


def test_seatbelt_profile_restricts_writes_and_optional_network(tmp_path: Path):
    from siwah.sandbox import seatbelt_profile

    profile = seatbelt_profile(tmp_path, network=False)
    assert "(deny default)" in profile
    assert tmp_path.name in profile
    assert "(allow file-write*" in profile
    assert "network*" not in profile
    assert "(allow network*)" in seatbelt_profile(tmp_path, network=True)


def test_seatbelt_backend_selection_and_command(monkeypatch, tmp_path: Path):
    import siwah.sandbox as sandbox_module

    monkeypatch.setattr(sandbox_module.sys, "platform", "darwin")
    monkeypatch.setattr(
        sandbox_module.shutil,
        "which",
        lambda name: "/usr/bin/sandbox-exec" if name == "sandbox-exec" else None,
    )
    sandbox = Sandbox(SandboxConfig(backend="seatbelt", enabled=True), cwd=tmp_path)
    assert sandbox.backend() == "seatbelt"

    captured: dict[str, object] = {}

    class FakeProcess:
        returncode = 0

        async def communicate(self):
            return b"seatbelt-ok\n", None

    async def fake_exec(*argv, **kwargs):
        captured["argv"] = argv
        captured["kwargs"] = kwargs
        return FakeProcess()

    monkeypatch.setattr(sandbox_module.asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(sandbox_module, "captured_argv", lambda argv: argv)

    async def run():
        return await sandbox.shell("echo hi", timeout_s=5)

    import asyncio

    result = asyncio.run(run())
    assert result.ok and result.backend == "seatbelt"
    argv = list(captured["argv"])  # type: ignore[arg-type]
    assert argv[0] == "sandbox-exec"
    assert argv[1] == "-p"
    assert "sandbox-exec" in argv or "(deny default)" in " ".join(argv)
    assert stack_contains(argv, "sh") and stack_contains(argv, "-lc")

    monkeypatch.setattr(sandbox_module.sys, "platform", "linux")
    assert Sandbox(SandboxConfig(backend="seatbelt"), cwd=tmp_path).backend() == "missing-seatbelt"


def stack_contains(values: list[str], item: str) -> bool:
    return any(value == item for value in values)


def test_wsl_path_translation(tmp_path: Path):
    from siwah.sandbox import _wsl_path

    if os.name == "nt":
        text = str(tmp_path).replace("\\", "/")
        assert _wsl_path(tmp_path) == f"/mnt/{text[0].lower()}{text[2:]}"
    else:
        assert _wsl_path(Path("/tmp/repo")) == "/tmp/repo"


@pytest.mark.asyncio
@pytest.mark.skipif(os.name != "nt", reason="Windows Job Object backend is Windows-only")
async def test_windows_job_backend_runs_command(tmp_path: Path):
    sandbox = Sandbox(SandboxConfig(backend="windows-job"), cwd=tmp_path)
    assert sandbox.backend() == "windows-job"
    result = await sandbox.shell("echo native-ok")
    assert result.ok, result.output
    assert "native-ok" in result.output
    assert result.backend == "windows-job"


def test_sandbox_check_cli(tmp_path: Path):
    import json

    from typer.testing import CliRunner

    from siwah.cli.main import app

    runner = CliRunner()
    local = runner.invoke(
        app, ["sandbox", "check", "--backend", "local", "--cwd", str(tmp_path), "--json"]
    )
    assert local.exit_code == 0, local.output
    payload = json.loads(local.output)
    assert payload["backend"] == "local" and payload["available"] is True
    invalid = runner.invoke(app, ["sandbox", "check", "--backend", "nope"])
    assert invalid.exit_code == 2
    if os.name != "nt":
        missing = runner.invoke(app, ["sandbox", "check", "--backend", "windows-job"])
        assert missing.exit_code == 1
        assert "missing-windows-job" in missing.output

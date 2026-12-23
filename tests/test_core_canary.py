from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from siwah.canary_feed import record_surface_canary
from siwah.config import CanaryConfig, Config
from siwah.core_canary import (
    active_core_canary,
    core_canary_path,
    record_core_canary,
    start_core_canary,
)


def _repo(tmp_path: Path) -> tuple[Path, str]:
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    repo = tmp_path / "core"
    repo.mkdir()
    (repo / "app.py").write_text("one\n", encoding="utf-8")

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=repo, check=True, capture_output=True, text=True
        ).stdout.strip()

    git("init", "-q")
    git("config", "user.name", "siwah")
    git("config", "user.email", "siwah@localhost")
    git("add", "-A")
    git("commit", "-q", "-m", "one")
    previous = git("rev-parse", "HEAD")
    (repo / "app.py").write_text("one\ntwo\n", encoding="utf-8")
    git("add", "-A")
    git("commit", "-q", "-m", "two")
    git("tag", "evo-core-1")
    return repo, previous


def test_core_canary_waits_for_configured_samples_then_accepts(tmp_path, monkeypatch):
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path / "home"))
    repo, previous = _repo(tmp_path)
    config = Config(canary=CanaryConfig(sessions=2))
    start_core_canary("evo-core-1", "commit", previous, repo_path=repo)
    assert active_core_canary() is not None

    first = record_core_canary(
        config,
        "ses_1",
        surface="daemon",
        tools=4,
        errors=0,
        corrected=False,
        aborted=False,
        allowance=0.1,
    )
    assert first is not None and first["ok"] is True
    assert first["sessions"] == 1
    assert first["rolled_back"] is False
    assert core_canary_path().is_file()

    second = record_core_canary(
        config,
        "ses_2",
        surface="daemon",
        tools=4,
        errors=0,
        corrected=False,
        aborted=False,
        allowance=0.1,
    )
    assert second is not None and second["ok"] is True
    assert second["sessions"] == 2
    assert second["rolled_back"] is False
    assert not core_canary_path().exists()
    assert active_core_canary() is None


def test_core_canary_threshold_rolls_back_level2_tag(tmp_path, monkeypatch):
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path / "home"))
    repo, previous = _repo(tmp_path)
    config = Config(canary=CanaryConfig(sessions=1))
    start_core_canary("evo-core-1", "commit", previous, repo_path=repo)
    report = record_core_canary(
        config,
        "ses_bad",
        surface="daemon",
        tools=4,
        errors=3,
        corrected=True,
        aborted=False,
        allowance=0.1,
    )
    assert report is not None
    assert report["ok"] is False
    assert report["rolled_back"] is True
    assert (repo / "app.py").read_text(encoding="utf-8") == "one\n"
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True
    ).stdout.strip()
    assert head == previous
    tags = subprocess.run(
        ["git", "tag", "--list"], cwd=repo, check=True, capture_output=True, text=True
    ).stdout
    assert "evo-core-1" not in tags
    assert not core_canary_path().exists()
    audit = (tmp_path / "home" / "audit.jsonl").read_text(encoding="utf-8")
    assert "evolve.core_canary" in audit
    assert "evolve.core_canary_rollback" in audit


def test_record_surface_canary_returns_core_report_when_no_harness_canary(tmp_path, monkeypatch):
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path / "home"))
    repo, previous = _repo(tmp_path)
    start_core_canary("evo-core-1", "commit", previous, repo_path=repo)
    report = record_surface_canary(
        Config(canary=CanaryConfig(sessions=5)),
        "ses_cli",
        surface="cli",
        tools=2,
        errors=0,
        corrected=False,
        aborted=False,
        allowance=0.02,
    )
    assert report is not None
    assert report["core"] is True
    assert report["surface"] == "cli"
    assert report["sessions"] == 1
    state = json.loads(core_canary_path().read_text(encoding="utf-8"))
    assert state["samples"][0]["session_id"] == "core:cli:ses_cli"

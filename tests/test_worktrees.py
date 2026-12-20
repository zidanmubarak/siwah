from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from siwah.cli.main import app
from siwah.core.worktrees import (
    SessionWorktree,
    SessionWorktreeError,
    find_worktree,
    list_worktrees,
)


def _git(repo: Path, *args: str) -> str:
    completed = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True)
    assert completed.returncode == 0, completed.stderr
    return completed.stdout


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    (repo / "app.py").write_text("value = 1\n", encoding="utf-8")
    _git(repo, "add", "app.py")
    _git(repo, "commit", "-qm", "initial")
    return repo


def test_session_worktree_create_commit_merge_and_remove(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path / "home"))
    repo = _repo(tmp_path)
    worktree = SessionWorktree.create(repo, "feature")
    assert worktree.branch == "siwah/feature"
    assert worktree.path.is_dir()
    (worktree.path / "app.py").write_text("value = 2\n", encoding="utf-8")
    assert "value = 2" in worktree.diff()
    assert "app.py" in worktree.status()
    assert [item.branch for item in list_worktrees(repo)] == ["siwah/feature"]
    assert find_worktree(repo, "feature").path == worktree.path

    _git(worktree.path, "add", "app.py")
    _git(worktree.path, "commit", "-qm", "change value")
    output = worktree.merge()
    assert "Fast-forward" in output or "Merge" in output
    assert (repo / "app.py").read_text(encoding="utf-8") == "value = 2\n"
    worktree.remove()
    assert not worktree.path.exists()
    assert list_worktrees(repo) == []


def test_session_worktree_refuses_dirty_merge(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path / "home"))
    repo = _repo(tmp_path)
    worktree = SessionWorktree.create(repo, "dirty")
    (worktree.path / "app.py").write_text("value = 9\n", encoding="utf-8")
    with pytest.raises(SessionWorktreeError, match="uncommitted"):
        worktree.merge()
    worktree.remove(force=True)


def test_worktree_cli_lists_and_creates(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path / "home"))
    repo = _repo(tmp_path)
    result = CliRunner().invoke(app, ["worktree", "create", "--cwd", str(repo), "--name", "cli"])
    assert result.exit_code == 0, result.output
    assert "siwah/cli" in result.stdout
    listed = CliRunner().invoke(app, ["worktree", "list", "--cwd", str(repo)])
    assert listed.exit_code == 0, listed.output
    assert "siwah/cli" in listed.stdout

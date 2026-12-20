"""Persistent git worktrees for isolated sessions."""

from __future__ import annotations

import re
import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path

from ..paths import harness_dir


class SessionWorktreeError(RuntimeError):
    """A session worktree operation failed."""


@dataclass
class SessionWorktree:
    repo: Path
    path: Path
    branch: str
    base_commit: str

    @classmethod
    def create(cls, repo: Path | str, name: str | None = None) -> SessionWorktree:
        root = _repo_root(Path(repo))
        base = _git(root, "rev-parse", "HEAD").stdout.strip()
        if not base:
            raise SessionWorktreeError("Repository has no commits yet")
        slug = _slug(name or f"session-{uuid.uuid4().hex[:6]}")
        branch = f"siwah/{slug}"
        path = harness_dir() / "worktrees" / slug
        path.parent.mkdir(parents=True, exist_ok=True)
        suffix = 1
        while path.exists() or _branch_exists(root, branch):
            suffix += 1
            branch = f"siwah/{slug}-{suffix}"
            path = harness_dir() / "worktrees" / f"{slug}-{suffix}"
        completed = _git(root, "worktree", "add", "-b", branch, str(path), base, check=False)
        if completed.returncode != 0:
            raise SessionWorktreeError(completed.stderr.strip() or "cannot create worktree")
        return cls(repo=root, path=path, branch=branch, base_commit=base)

    def diff(self) -> str:
        _git(self.path, "add", "-N", ".")
        return _git(self.path, "diff", "--binary", "--no-ext-diff").stdout

    def status(self) -> str:
        return _git(self.path, "status", "--short").stdout

    def remove(self, *, force: bool = False) -> None:
        args = ["worktree", "remove"]
        if force:
            args.append("--force")
        args.append(str(self.path))
        completed = _git(self.repo, *args, check=False)
        if completed.returncode != 0:
            raise SessionWorktreeError(completed.stderr.strip() or "cannot remove worktree")
        _git(self.repo, "branch", "-D", self.branch, check=False)

    def merge(self) -> str:
        if self.status().strip():
            raise SessionWorktreeError("Worktree has uncommitted changes; commit them first")
        completed = _git(
            self.repo,
            "merge",
            "--no-edit",
            self.branch,
            check=False,
        )
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout).strip()
            raise SessionWorktreeError(detail or "merge failed; resolve conflicts manually")
        return completed.stdout.strip() or "merged"


def list_worktrees(repo: Path | str) -> list[SessionWorktree]:
    root = _repo_root(Path(repo))
    raw = _git(root, "worktree", "list", "--porcelain").stdout
    result: list[SessionWorktree] = []
    current: dict[str, str] = {}
    for line in [*raw.splitlines(), ""]:
        if not line.strip():
            path = current.get("worktree")
            branch = current.get("branch", "").removeprefix("refs/heads/")
            if path and branch.startswith("siwah/"):
                result.append(
                    SessionWorktree(
                        repo=root,
                        path=Path(path),
                        branch=branch,
                        base_commit="",
                    )
                )
            current = {}
            continue
        key, _, value = line.partition(" ")
        current[key] = value
    return result


def find_worktree(repo: Path | str, name: str) -> SessionWorktree:
    target = name.strip()
    for worktree in list_worktrees(repo):
        if worktree.branch == target or worktree.branch.removeprefix("siwah/") == target:
            return worktree
        if worktree.path.name == target:
            return worktree
    raise SessionWorktreeError(f"Unknown worktree: {name}")


def _repo_root(path: Path) -> Path:
    if not path.is_dir():
        raise SessionWorktreeError(f"Workspace does not exist: {path}")
    completed = _git(path, "rev-parse", "--show-toplevel", check=False)
    if completed.returncode != 0:
        raise SessionWorktreeError(f"Workspace is not a git repository: {path}")
    return Path(completed.stdout.strip()).resolve()


def _branch_exists(repo: Path, branch: str) -> bool:
    completed = _git(repo, "show-ref", "--verify", "--quiet", f"refs/heads/{branch}", check=False)
    return completed.returncode == 0


def _slug(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", value.strip()).strip("-._")
    return cleaned[:48] or "session"


def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    try:
        completed = subprocess.run(
            ["git", *args],
            cwd=repo,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        raise SessionWorktreeError(f"git failed: {exc}") from exc
    if check and completed.returncode != 0:
        raise SessionWorktreeError(completed.stderr.strip() or "git command failed")
    return completed


__all__ = [
    "SessionWorktree",
    "SessionWorktreeError",
    "find_worktree",
    "list_worktrees",
]

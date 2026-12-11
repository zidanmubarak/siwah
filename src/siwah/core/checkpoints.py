"""Shadow-git checkpoints for workspace rewind.

The shadow repository lives outside the user's `.git` and uses the workspace as
its work tree. Every snapshot records the non-ignored workspace state; a rewind
is a hard reset of that shadow repository, which restores tracked files exactly.
"""

from __future__ import annotations

import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any

from ..config import PermissionsConfig
from ..jobs import safe_environment
from ..paths import siwah_home
from ..permissions.policy import PermissionPolicy
from .storage import Store

_EXCLUDES = """# Managed by siwah checkpoints.
.git/
.siwah/
.tmp-live/
node_modules/
.venv/
venv/
dist/
build/
target/
__pycache__/
.pytest_cache/
.ruff_cache/
.mypy_cache/
.next/
coverage/
"""

_CREDENTIAL_GLOBS = (
    "**/.env",
    "**/.env.*",
    "**/.ssh",
    "**/.ssh/**",
    "**/.aws/credentials",
    "**/.config/gcloud",
    "**/.config/gcloud/**",
    "**/.git-credentials",
    "**/.netrc",
    "**/_netrc",
    "**/id_rsa",
    "**/id_ed25519",
    "**/credentials.json",
)


def checkpoint_git_environment() -> dict[str, str]:
    return {
        key: value
        for key, value in safe_environment().items()
        if not key.upper().startswith("GIT_")
    }


class CheckpointError(RuntimeError):
    pass


class CheckpointManager:
    def __init__(
        self,
        workspace: Path,
        session_id: str,
        *,
        store: Store,
        root: Path | None = None,
    ) -> None:
        self.workspace = workspace.resolve()
        self.session_id = session_id
        self.store = store
        home = siwah_home().resolve()
        self.git_dir = (root or (home / "checkpoints")) / session_id
        self._policy = PermissionPolicy(self.workspace, PermissionsConfig(), home=home)
        self._excluded_paths = [f":(glob,icase){pattern}" for pattern in _CREDENTIAL_GLOBS]
        if home != self.workspace and home.is_relative_to(self.workspace):
            self._excluded_paths.append(f":(literal){home.relative_to(self.workspace).as_posix()}")
        self._lock = threading.Lock()
        self._ready = False
        self._enabled = (
            shutil.which("git") is not None
            and self.workspace != home
            and not self._policy.is_secret(self.workspace)
        )

    @property
    def enabled(self) -> bool:
        return self._enabled

    def _git(self, *args: str, timeout: float = 30.0, check: bool = True, capture: bool = False):
        # Git for Windows may leave a helper process holding inherited pipes open,
        # which makes capture_output=True hang even after git exits. Only capture
        # stdout for commands whose value is needed;  discard the rest.
        completed = subprocess.run(
            [
                "git",
                "--git-dir",
                str(self.git_dir),
                "--work-tree",
                str(self.workspace),
                *args,
            ],
            cwd=str(self.workspace),
            env=checkpoint_git_environment(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            text=capture,
            encoding="utf-8" if capture else None,
            errors="surrogateescape" if capture else None,
            timeout=timeout,
            check=False,
        )
        if check and completed.returncode != 0:
            raise CheckpointError(f"git {' '.join(args)} failed with exit {completed.returncode}")
        return completed

    def ensure(self) -> bool:
        if not self._enabled:
            return False
        if self._ready:
            return True
        with self._lock:
            if self._ready:
                return True
            try:
                if not self.git_dir.exists():
                    self.git_dir.parent.mkdir(parents=True, exist_ok=True)
                    subprocess.run(
                        ["git", "init", "--bare", str(self.git_dir)],
                        env=checkpoint_git_environment(),
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=30,
                        check=True,
                    )
                self._git("config", "core.bare", "false")
                self._git("config", "core.worktree", str(self.workspace))
                self._git("config", "user.name", "siwah")
                self._git("config", "user.email", "siwah@localhost")
                exclude = self.git_dir / "info" / "exclude"
                exclude.parent.mkdir(parents=True, exist_ok=True)
                existing = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
                installed = set(existing.splitlines())
                missing = [line for line in _EXCLUDES.splitlines() if line not in installed]
                if missing:
                    separator = "\n" if existing and not existing.endswith("\n") else ""
                    exclude.write_text(
                        existing + separator + "\n".join(missing) + "\n", encoding="utf-8"
                    )
                self._ready = True
            except (OSError, subprocess.SubprocessError, CheckpointError):
                self._enabled = False
                self._ready = False
            return self._ready

    def snapshot(self, label: str, *, allow_empty: bool = False) -> str | None:
        if not self.ensure():
            return None
        with self._lock:
            try:
                tracked_private = self._git(
                    "ls-files", "--cached", "-z", "--", *self._excluded_paths, capture=True
                ).stdout
                if tracked_private:
                    # Do not keep tracking previously captured private paths or
                    # rewrite historical checkpoint data implicitly.
                    return None
                excludes = [path.replace(":(", ":(exclude,", 1) for path in self._excluded_paths]
                self._git("add", "-A", "--", ".", *excludes, timeout=60)
                staged = self._git("diff", "--cached", "--quiet", check=False)
                if staged.returncode == 0 and not allow_empty:
                    return None
                args = ["commit", "--no-gpg-sign", "-m", label or "checkpoint"]
                if allow_empty:
                    args.insert(1, "--allow-empty")
                self._git(*args, timeout=30)
                commit = (self._git("rev-parse", "HEAD", capture=True).stdout or "").strip()
            except (OSError, subprocess.SubprocessError, CheckpointError):
                return None
        if not commit:
            return None
        checkpoint_id = self.store.record_checkpoint(
            session_id=self.session_id,
            commit_hash=commit,
            label=label,
        )
        return checkpoint_id

    def turn_range(
        self, checkpoint_id: str | None = None, end_checkpoint_id: str | None = None
    ) -> tuple[dict[str, Any], dict[str, Any]] | None:
        records = self.store.list_checkpoints(self.session_id, limit=10_000)
        anchors = [
            index
            for index, row in enumerate(records)
            if is_turn_checkpoint(row["label"])
            and (checkpoint_id is None or checkpoint_id == row["id"])
        ]
        if not anchors:
            return None
        anchor = anchors[-1]
        next_turn = next(
            (i for i in range(anchor + 1, len(records)) if is_turn_checkpoint(records[i]["label"])),
            len(records),
        )
        start = records[anchor]
        candidates = [
            row
            for row in records[anchor + 1 : next_turn]
            if str(row["label"]).split(":", 1)[0]
            in {"write_file", "edit_file", "edit_notebook", "bash", "task"}
        ]
        if end_checkpoint_id is not None:
            end = next(
                (row for row in (start, *candidates) if row["id"] == end_checkpoint_id), None
            )
            if end is None:
                raise ValueError("The requested snapshot is not an edit checkpoint in this turn")
            return start, end
        return start, candidates[-1] if candidates else start

    def restore(self, commit_hash: str) -> bool:
        if not self.ensure():
            return False
        with self._lock:
            valid = self._git("cat-file", "-e", f"{commit_hash}^{{commit}}", check=False)
            if valid.returncode != 0:
                raise CheckpointError(f"Unknown checkpoint commit: {commit_hash}")
            tracked_private = self._git(
                "ls-files", "--cached", "-z", "--", *self._excluded_paths, capture=True
            ).stdout
            targets = (
                self._git("ls-tree", "-r", "-z", "--name-only", commit_hash, capture=True).stdout
                or ""
            )
            if tracked_private or any(
                self._policy.is_secret(self.workspace / path)
                for path in targets.split("\0")
                if path
            ):
                raise CheckpointError("Cannot restore a checkpoint that tracks private files")
            self._git("reset", "--hard", commit_hash, timeout=60)
        return True

    def initial(self, message_id: str | None = None) -> str | None:
        label = f"initial:{message_id}" if message_id else "initial"
        return self.snapshot(label, allow_empty=True)


def is_turn_checkpoint(label: str | None) -> bool:
    return label == "initial" or bool(label and label.startswith("initial:msg_"))


__all__ = ["CheckpointError", "CheckpointManager", "is_turn_checkpoint"]

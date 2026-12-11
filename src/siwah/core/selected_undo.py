from __future__ import annotations

import difflib
import hashlib
import json
import os
import stat
import subprocess
import tempfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from typing import Literal

from ..kernel.secrets import redact_secrets
from ..permissions.policy import PathGuardError, PermissionPolicy, PermissionRequest
from .checkpoints import CheckpointManager, checkpoint_git_environment

_MAX_BYTES = 512 * 1024
_MAX_LINES = 4_000
_MAX_PATCH = 24_000


class UndoUnavailable(ValueError):
    """The selected change cannot be restored safely."""


class UndoConflict(UndoUnavailable):
    """The live workspace no longer matches the reviewed selection."""


@dataclass(frozen=True)
class SnapshotFile:
    data: bytes
    mode: int


@dataclass(frozen=True)
class LiveFile:
    data: bytes
    mode: int
    identity: tuple[int, int, int]


@dataclass(frozen=True)
class UndoTarget:
    workspace: Path
    relative: str
    policy: PermissionPolicy

    def path(self) -> Path:
        path = PurePosixPath(self.relative)
        if (
            not path.parts
            or path.is_absolute()
            or path.as_posix() != self.relative
            or any(
                part in {"..", "."} or part.casefold() in {".git", ".siwah"} for part in path.parts
            )
            or any(ch in self.relative for ch in "\\:")
            or not self.relative.isprintable()
        ):
            raise UndoUnavailable("Selected undo requires a regular workspace file.")
        target = self.workspace.joinpath(*path.parts)
        try:
            if self.policy.resolve(target, write=True) != target or target.is_symlink():
                raise UndoUnavailable("Selected undo does not follow links.")
        except (PathGuardError, RuntimeError) as exc:
            raise UndoUnavailable("This path cannot be changed.") from exc
        checks: tuple[tuple[str, Literal["read", "write"]], ...] = (
            ("read_file", "read"),
            ("edit_file", "write"),
            ("undo_changes", "write"),
        )
        for tool, kind in checks:
            decision = self.policy.check(
                PermissionRequest(tool=tool, kind=kind, path=str(target), preview="Selected undo")
            )
            if decision == "deny" or (kind == "read" and decision != "allow"):
                raise UndoUnavailable("Selected undo is denied by the workspace policy.")
        return target

    def live(self) -> LiveFile | None:
        target = self.path()
        try:
            entry = target.lstat()
        except FileNotFoundError:
            return None
        if not stat.S_ISREG(entry.st_mode) or entry.st_mode & (stat.S_ISUID | stat.S_ISGID):
            raise UndoUnavailable("Selected undo requires a regular workspace file.")
        if entry.st_size > _MAX_BYTES:
            raise UndoUnavailable("This file is too large for selected undo.")
        with target.open("rb") as handle:
            opened = os.fstat(handle.fileno())
            if not os.path.samestat(entry, opened):
                raise UndoConflict("This file changed. Open a new undo preview.")
            data = handle.read(_MAX_BYTES + 1)
        try:
            latest = target.lstat()
        except FileNotFoundError as exc:
            raise UndoConflict("This file changed. Open a new undo preview.") from exc
        if (
            len(data) > _MAX_BYTES
            or (_identity(latest), latest.st_mode, latest.st_size)
            != (_identity(entry), entry.st_mode, entry.st_size)
            or self.path() != target
        ):
            raise UndoConflict("This file changed. Open a new undo preview.")
        return LiveFile(data, stat.S_IMODE(entry.st_mode), _identity(entry))


def _identity(entry: os.stat_result) -> tuple[int, int, int]:
    return entry.st_dev, entry.st_ino, entry.st_mtime_ns


def _git(manager: CheckpointManager, *arguments: str) -> bytes:
    completed = subprocess.run(
        [
            "git",
            "--literal-pathspecs",
            "--git-dir",
            str(manager.git_dir),
            "--work-tree",
            str(manager.workspace),
            *arguments,
        ],
        cwd=manager.workspace,
        env=checkpoint_git_environment(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=10,
        check=False,
    )
    if completed.returncode:
        raise UndoUnavailable("The selected checkpoint cannot be read.")
    return completed.stdout


def _snapshot_file(manager: CheckpointManager, commit: str, path: str) -> SnapshotFile | None:
    row = _git(manager, "ls-tree", "--full-tree", "-z", commit, "--", path)
    if not row:
        return None
    fields, _, name = row.removesuffix(b"\x00").partition(b"\t")
    mode, kind, oid = fields.split()
    if name != path.encode() or kind != b"blob" or mode not in {b"100644", b"100755"}:
        raise UndoUnavailable("Selected undo requires regular file snapshots.")
    blob = oid.decode("ascii")
    if int(_git(manager, "cat-file", "-s", blob)) > _MAX_BYTES:
        raise UndoUnavailable("This checkpoint file is too large for selected undo.")
    return SnapshotFile(_git(manager, "cat-file", "blob", blob), int(mode, 8) & 0o777)


def _lines(data: bytes) -> list[str]:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise UndoUnavailable("Selected undo requires UTF-8 text.") from exc
    if "\x00" in text:
        raise UndoUnavailable("Selected undo requires UTF-8 text.")
    return text.splitlines(keepends=True)


def _hunks(before: list[str], after: list[str]) -> Iterator[tuple[int, int, int, int]]:
    if max(len(before), len(after)) > _MAX_LINES:
        return
    for group in difflib.SequenceMatcher(None, before, after).get_grouped_opcodes(3):
        yield group[0][1], group[-1][2], group[0][3], group[-1][4]


@dataclass(frozen=True)
class UndoSelection:
    manager: CheckpointManager
    target: UndoTarget
    base: str
    end: str
    before: SnapshotFile | None
    after: SnapshotFile | None

    @classmethod
    def load(
        cls, manager: CheckpointManager, policy: PermissionPolicy, base: str, end: str, path: str
    ) -> UndoSelection:
        target = UndoTarget(manager.workspace, path, policy)
        target.path()
        turn = manager.turn_range(base, end)
        if turn is None or turn[0]["id"] == turn[1]["id"] or not manager.git_dir.is_dir():
            raise UndoUnavailable("No recorded turn change is available.")
        before, after = (_snapshot_file(manager, row["commit_hash"], path) for row in turn)
        if before == after or (before and after and before.mode != after.mode):
            raise UndoUnavailable("There is no supported content change to undo.")
        if before is None or after is None:
            tool = "write_file" if after is None else "edit_file"
            if (
                policy.check(
                    PermissionRequest(
                        tool=tool, kind="write", path=str(target.path()), preview="Selected undo"
                    )
                )
                == "deny"
            ):
                raise UndoUnavailable("Selected undo is denied by the workspace policy.")
            # A deletion plus addition can be a rename. Keep that operation atomic
            # by requiring the user to use a checkpoint rewind instead.
            names = _git(
                manager,
                "diff",
                "--find-renames",
                "--name-status",
                "-z",
                str(turn[0]["commit_hash"]),
                str(turn[1]["commit_hash"]),
            ).split(b"\x00")
            entries = iter(names[:-1])
            for change in entries:
                first = next(entries)
                if change.startswith((b"R", b"C")):
                    second = next(entries)
                    if path.encode() in {first, second}:
                        raise UndoUnavailable(
                            "Rename and copy changes require a checkpoint rewind."
                        )
        return cls(manager, target, base, end, before, after)

    def choices(self) -> list[str]:
        before = _lines(self.before.data if self.before else b"")
        after = _lines(self.after.data if self.after else b"")
        if self.before is None or self.after is None:
            return []
        return [
            f"@@ -{start + (start < stop)},{stop - start} "
            f"+{new_start + (new_start < new_stop)},{new_stop - new_start} @@"
            for start, stop, new_start, new_stop in _hunks(before, after)
        ]

    @staticmethod
    def is_restored(
        manager: CheckpointManager, policy: PermissionPolicy, base_commit: str, path: str
    ) -> bool:
        live = UndoTarget(manager.workspace, path, policy).live()
        before = _snapshot_file(manager, base_commit, path)
        if live is None or before is None:
            return live is None and before is None
        if os.name != "nt" and bool(live.mode & 0o100) != bool(before.mode & 0o100):
            return False
        data = live.data
        if b"\r\n" in data and b"\n" not in data.replace(b"\r\n", b"") and b"\r" not in before.data:
            data = data.replace(b"\r\n", b"\n")
        return data == before.data

    def plan(self, hunk: int | None) -> UndoPlan:
        live = self.target.live()
        before, after = self.before, self.after
        current = live.data if live else None
        # Git can store LF for a uniform CRLF checkout. Compare and restore in
        # the live file's style without invoking repository-defined Git filters.
        if (
            after
            and current
            and b"\r\n" in current
            and b"\n" not in current.replace(b"\r\n", b"")
            and b"\r" not in after.data
            and (before is None or b"\r" not in before.data)
        ):
            after = replace(after, data=after.data.replace(b"\n", b"\r\n"))
            if before is not None:
                before = replace(before, data=before.data.replace(b"\n", b"\r\n"))
        expected = after.data if after else None
        if (
            os.name != "nt"
            and after
            and live
            and bool(live.mode & 0o100) != bool(after.mode & 0o100)
        ):
            raise UndoConflict("File permissions changed after this turn.")
        if hunk is None:
            if current != expected:
                raise UndoConflict(
                    "The file differs from the turn checkpoint. Try undoing an untouched hunk."
                )
            result = before
        else:
            if before is None or after is None or live is None:
                raise UndoUnavailable("Hunk undo requires an existing modified file.")
            base_lines, end_lines, live_lines = (
                _lines(item.data) for item in (before, after, live)
            )
            if len(live_lines) > _MAX_LINES:
                raise UndoUnavailable("This file is too large for hunk undo.")
            choices = list(_hunks(base_lines, end_lines))
            if not 0 <= hunk < len(choices):
                raise UndoUnavailable("This hunk is no longer available.")
            start, stop, new_start, new_stop = choices[hunk]
            if live.data == after.data:
                offset = new_start
            else:
                needle = "".join(end_lines[new_start:new_stop])
                end_text = "".join(end_lines)
                live_text = "".join(live_lines)
                if not needle or end_text.count(needle) != 1 or live_text.count(needle) != 1:
                    raise UndoConflict(
                        "The hunk overlaps later edits or matching text is ambiguous."
                    )
                offset = next(
                    (
                        live_at + new_start - end_at
                        for tag, end_at, end_through, live_at, _ in difflib.SequenceMatcher(
                            None, end_lines, live_lines
                        ).get_opcodes()
                        if tag == "equal" and end_at <= new_start < new_stop <= end_through
                    ),
                    -1,
                )
                if offset < 0:
                    raise UndoConflict("The hunk overlaps later edits. Open a new preview.")
            data = "".join(
                live_lines[:offset]
                + base_lines[start:stop]
                + live_lines[offset + new_stop - new_start :]
            ).encode()
            result = SnapshotFile(data, live.mode)
        return UndoPlan(self, live, result, hunk)


@dataclass(frozen=True)
class UndoPlan:
    selection: UndoSelection
    expected: LiveFile | None
    result: SnapshotFile | None
    hunk: int | None

    def preview(self) -> tuple[str, str]:
        current = _lines(self.expected.data if self.expected else b"")
        next_lines = _lines(self.result.data if self.result else b"")
        label = self.selection.target.relative
        raw = "".join(
            line if line.endswith("\n") else line + "\n\\ No newline at end of file\n"
            for line in difflib.unified_diff(
                current,
                next_lines,
                fromfile=f"a/{label}" if self.expected else "/dev/null",
                tofile=f"b/{label}" if self.result else "/dev/null",
            )
        )
        # An empty file can still be added or removed.
        if not raw:
            raw = f"{'Restore' if self.result else 'Remove'} empty file {label}\n"
        if len(raw) > _MAX_PATCH or redact_secrets(raw) != raw:
            raise UndoUnavailable("This inverse patch cannot be displayed in full safely.")
        token = hashlib.sha256(
            json.dumps(
                (
                    self.selection.manager.session_id,
                    self.selection.base,
                    self.selection.end,
                    self.selection.target.relative,
                    self.hunk,
                    self.expected.mode if self.expected else None,
                    self.expected.identity if self.expected else None,
                )
            ).encode()
        )
        token.update(hashlib.sha256(self.expected.data if self.expected else b"").digest())
        token.update(hashlib.sha256(self.result.data if self.result else b"").digest())
        return raw, token.hexdigest()

    def apply(self, checkpoint: Callable[[], str]) -> str:
        target = self.selection.target.path()
        if not target.parent.is_dir():
            raise UndoUnavailable("The original directory no longer exists.")
        self._require_current()
        before = checkpoint()
        self._require_current()
        if self.result is None:
            target.unlink()
            return before
        fd, temporary = tempfile.mkstemp(prefix=".siwah-selected-undo-", dir=target.parent)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(self.result.data)
            os.chmod(temporary, self.expected.mode if self.expected else self.result.mode)
            self._require_current()
            if self.expected is None:
                try:
                    os.link(temporary, target)
                except FileExistsError as exc:
                    raise UndoConflict("This file changed. Open a new undo preview.") from exc
            else:
                os.replace(temporary, target)
        finally:
            Path(temporary).unlink(missing_ok=True)
        return before

    def _require_current(self) -> None:
        if self.selection.target.live() != self.expected:
            raise UndoConflict("This file changed. Open a new undo preview.")

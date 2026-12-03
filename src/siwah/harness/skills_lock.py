"""Skill provenance lockfile: schema, canonical hashes, atomic IO, verifier."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import tempfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

LOCK_VERSION = 1
LOCK_FILENAME = "skills.lock.json"
_IGNORED_DIRS = {
    ".git",
    ".siwah",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
}
_SOURCE_KINDS = {"git", "local"}


class SkillLockError(RuntimeError):
    """The lockfile is corrupt, unsafe, or uses an unsupported schema."""


@dataclass(frozen=True)
class FileRecord:
    sha256: str
    size: int

    def to_dict(self) -> dict[str, Any]:
        return {"sha256": self.sha256, "size": self.size}


@dataclass(frozen=True)
class SourceRecord:
    kind: Literal["git", "local"]
    url: str
    display: str
    subdir: str | None = None
    ref: str | None = None
    commit: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "url": self.url,
            "display": self.display,
            "subdir": self.subdir,
            "ref": self.ref,
            "commit": self.commit,
        }


@dataclass(frozen=True)
class LockedSkill:
    name: str
    source: SourceRecord
    installed_path: str
    files: dict[str, FileRecord]
    digest: str
    installed_at: str
    license: str = ""
    tool_version: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source.to_dict(),
            "installed_path": self.installed_path,
            "digest": self.digest,
            "files": {path: self.files[path].to_dict() for path in sorted(self.files)},
            "license": self.license,
            "installed_at": self.installed_at,
            "tool_version": self.tool_version,
        }


@dataclass(frozen=True)
class SkillLock:
    version: int = LOCK_VERSION
    skills: dict[str, LockedSkill] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "skills": {name: self.skills[name].to_dict() for name in sorted(self.skills)},
        }


@dataclass(frozen=True)
class VerifyResult:
    name: str
    status: Literal["ok", "unmanaged", "missing", "modified", "invalid"]
    modified: tuple[str, ...] = ()
    missing: tuple[str, ...] = ()
    extra: tuple[str, ...] = ()
    invalid_paths: tuple[str, ...] = ()
    detail: str | None = None

    @property
    def ok(self) -> bool:
        return self.status == "ok"


def lock_path(skills_root: Path) -> Path:
    """Return the lockfile next to the skills directory, not inside it."""

    return skills_root.expanduser().resolve().parent / LOCK_FILENAME


def _reject_symlink(path: Path, label: str) -> None:
    try:
        if path.is_symlink():
            raise SkillLockError(f"{label} must not be a symlink: {path}")
    except OSError as exc:
        raise SkillLockError(f"Cannot inspect {label}: {path}") from exc


def _safe_relative(value: str, *, label: str) -> str:
    rel = value.replace("\\", "/")
    pure = Path(rel)
    if (
        not rel
        or rel.startswith("/")
        or rel.endswith("/")
        or "\x00" in rel
        or ":" in rel
        or pure.is_absolute()
        or any(part in {"", ".", ".."} for part in pure.parts)
        or rel != pure.as_posix()
        or any(part.casefold() in {".git", ".siwah"} for part in pure.parts)
    ):
        raise SkillLockError(f"Unsafe {label}: {value!r}")
    return rel


def _is_link(path: Path) -> bool:
    return path.is_symlink() or bool(getattr(path, "is_junction", lambda: False)())


def _file_record(data: bytes) -> FileRecord:
    # Lockfile hashes are line-ending independent so a Windows checkout and a
    # POSIX checkout of the same skill produce the same provenance digest.
    normalized = data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    return FileRecord(sha256=hashlib.sha256(normalized).hexdigest(), size=len(normalized))


def compute_tree(root_dir: Path) -> dict[str, FileRecord]:
    """Hash every regular file below a skill directory."""

    root = root_dir.expanduser().resolve()
    if not root.is_dir():
        raise SkillLockError(f"Skill directory not found: {root}")
    files: dict[str, FileRecord] = {}
    for directory, dirnames, filenames in os.walk(root):
        base = Path(directory)
        for name in list(dirnames):
            if _is_link(base / name):
                raise SkillLockError(f"Skill contains a symlink: {base / name}")
        dirnames[:] = sorted(name for name in dirnames if name not in _IGNORED_DIRS)
        for name in sorted(filenames):
            path = base / name
            if _is_link(path):
                raise SkillLockError(f"Skill contains a symlink: {path}")
            rel = _safe_relative(path.relative_to(root).as_posix(), label="skill file")
            try:
                data = path.read_bytes()
            except OSError as exc:
                raise SkillLockError(f"Cannot read skill file: {path}") from exc
            files[rel] = _file_record(data)
    return files


def digest_tree(files: dict[str, FileRecord]) -> str:
    """Return a deterministic digest over sorted path/content-hash pairs."""

    digest = hashlib.sha256()
    for path in sorted(files):
        record = files[path]
        digest.update(path.encode("utf-8"))
        digest.update(b"\0")
        digest.update(record.sha256.encode("ascii"))
        digest.update(b"\0")
    return f"sha256:{digest.hexdigest()}"


def _source_from_dict(raw: Any) -> SourceRecord:
    if not isinstance(raw, dict):
        raise SkillLockError("source must be an object")
    kind = raw.get("kind")
    if kind not in _SOURCE_KINDS:
        raise SkillLockError(f"Unknown source kind: {kind!r}")
    url = raw.get("url")
    display = raw.get("display")
    if not isinstance(url, str) or not url:
        raise SkillLockError("source.url must be a non-empty string")
    if not isinstance(display, str) or not display:
        raise SkillLockError("source.display must be a non-empty string")
    subdir = raw.get("subdir")
    ref = raw.get("ref")
    commit = raw.get("commit")
    for label, value in (("subdir", subdir), ("ref", ref), ("commit", commit)):
        if value is not None and not isinstance(value, str):
            raise SkillLockError(f"source.{label} must be a string or null")
    return SourceRecord(
        kind=kind,  # type: ignore[arg-type]
        url=url,
        display=display,
        subdir=subdir,
        ref=ref,
        commit=commit,
    )


def _files_from_dict(raw: Any) -> dict[str, FileRecord]:
    if not isinstance(raw, dict):
        raise SkillLockError("files must be an object")
    files: dict[str, FileRecord] = {}
    for path, value in raw.items():
        if not isinstance(path, str):
            raise SkillLockError("file path keys must be strings")
        safe = _safe_relative(path, label="file path")
        if not isinstance(value, dict):
            raise SkillLockError(f"file record must be an object: {path}")
        sha256 = value.get("sha256")
        size = value.get("size")
        if not isinstance(sha256, str) or len(sha256) != 64:
            raise SkillLockError(f"invalid file sha256: {path}")
        if not isinstance(size, int) or size < 0:
            raise SkillLockError(f"invalid file size: {path}")
        files[safe] = FileRecord(sha256=sha256.lower(), size=size)
    return files


def _skill_from_dict(name: str, raw: Any) -> LockedSkill:
    if not isinstance(raw, dict):
        raise SkillLockError(f"skill entry must be an object: {name}")
    installed_path = raw.get("installed_path")
    digest = raw.get("digest")
    installed_at = raw.get("installed_at")
    if not isinstance(installed_path, str):
        raise SkillLockError(f"installed_path must be a string: {name}")
    _safe_relative(installed_path, label="installed_path")
    if not isinstance(digest, str) or not digest.startswith("sha256:"):
        raise SkillLockError(f"invalid digest: {name}")
    if not isinstance(installed_at, str) or not installed_at:
        raise SkillLockError(f"installed_at must be a non-empty string: {name}")
    files = _files_from_dict(raw.get("files"))
    license_value = raw.get("license", "")
    tool_version = raw.get("tool_version", "")
    if not isinstance(license_value, str) or not isinstance(tool_version, str):
        raise SkillLockError(f"license/tool_version must be strings: {name}")
    return LockedSkill(
        name=name,
        source=_source_from_dict(raw.get("source")),
        installed_path=installed_path,
        files=files,
        digest=digest,
        installed_at=installed_at,
        license=license_value,
        tool_version=tool_version,
    )


def read_lock(skills_root: Path) -> SkillLock:
    """Read a lockfile, returning an empty lock when it is absent."""

    path = lock_path(skills_root)
    _reject_symlink(path, "lockfile")
    if not path.exists():
        return SkillLock()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise SkillLockError(f"Cannot read skill lockfile: {path}") from exc
    if not isinstance(raw, dict):
        raise SkillLockError("lockfile root must be an object")
    version = raw.get("version")
    if version != LOCK_VERSION:
        raise SkillLockError(f"Unsupported skill lockfile version: {version!r}")
    skills = raw.get("skills")
    if not isinstance(skills, dict):
        raise SkillLockError("lockfile skills must be an object")
    parsed: dict[str, LockedSkill] = {}
    for name, value in skills.items():
        if not isinstance(name, str):
            raise SkillLockError("skill names must be strings")
        parsed[name] = _skill_from_dict(name, value)
    return SkillLock(version=version, skills=parsed)


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    _reject_symlink(path, "lockfile")
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        with contextlib.suppress(OSError):
            temp.chmod(0o600)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def write_lock(skills_root: Path, lock: SkillLock) -> None:
    """Write the lockfile atomically with a stable JSON representation."""

    if lock.version != LOCK_VERSION:
        raise SkillLockError(f"Unsupported skill lockfile version: {lock.version!r}")
    _atomic_write(
        lock_path(skills_root),
        json.dumps(lock.to_dict(), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )


def new_lock(*skills: LockedSkill) -> SkillLock:
    return SkillLock(skills={skill.name: skill for skill in skills})


def locked_skill(
    *,
    name: str,
    source: SourceRecord,
    files: dict[str, FileRecord],
    installed_path: str | None = None,
    license: str = "",
    tool_version: str = "",
    installed_at: str | None = None,
) -> LockedSkill:
    _safe_relative(installed_path or name, label="installed_path")
    return LockedSkill(
        name=name,
        source=source,
        installed_path=installed_path or name,
        files=files,
        digest=digest_tree(files),
        installed_at=installed_at or datetime.now(UTC).isoformat(),
        license=license,
        tool_version=tool_version,
    )


def skill_dir(skills_root: Path, installed_path: str) -> Path:
    """Resolve a locked skill directory, rejecting traversal and escapes."""

    _safe_relative(installed_path, label="installed_path")
    root = skills_root.expanduser().resolve()
    target = (root / installed_path).resolve()
    if not target.is_relative_to(root):
        raise SkillLockError(f"Skill path escapes the skills root: {installed_path}")
    return target


def verify_skill(skills_root: Path, name: str) -> VerifyResult:
    """Compare one locked skill against its on-disk directory."""

    lock = read_lock(skills_root)
    locked = lock.skills.get(name)
    if locked is None:
        return VerifyResult(name=name, status="unmanaged")
    try:
        target = skill_dir(skills_root, locked.installed_path)
    except SkillLockError as exc:
        return VerifyResult(name=name, status="invalid", detail=str(exc))
    if not target.is_dir():
        return VerifyResult(
            name=name,
            status="missing",
            missing=tuple(sorted(locked.files)),
            detail=f"Skill directory is missing: {target}",
        )
    try:
        actual = compute_tree(target)
    except SkillLockError as exc:
        return VerifyResult(name=name, status="invalid", detail=str(exc))
    expected = locked.files
    modified = tuple(
        sorted(path for path in expected.keys() & actual.keys() if expected[path] != actual[path])
    )
    missing = tuple(sorted(expected.keys() - actual.keys()))
    extra = tuple(sorted(actual.keys() - expected.keys()))
    digest_mismatch = digest_tree(actual) != locked.digest
    if modified or missing or extra or digest_mismatch:
        return VerifyResult(
            name=name,
            status="modified",
            modified=modified,
            missing=missing,
            extra=extra,
        )
    return VerifyResult(name=name, status="ok")


__all__ = [
    "FileRecord",
    "LOCK_FILENAME",
    "LOCK_VERSION",
    "LockedSkill",
    "SkillLock",
    "SkillLockError",
    "SourceRecord",
    "VerifyResult",
    "compute_tree",
    "digest_tree",
    "lock_path",
    "locked_skill",
    "new_lock",
    "read_lock",
    "skill_dir",
    "verify_skill",
    "write_lock",
]

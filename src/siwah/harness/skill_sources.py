"""Install third-party skills from a local directory or a Git repository."""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from filelock import FileLock, Timeout

from ..version import __version__
from .memory import secret_marker
from .skills import (
    MAX_SKILL_FILE,
    _parse_frontmatter,
    _skill_files,
    project_skills_dir,
    validate_name,
)
from .skills_lock import (
    LockedSkill,
    SkillLock,
    SkillLockError,
    SourceRecord,
    VerifyResult,
    compute_tree,
    digest_tree,
    read_lock,
    skill_dir,
    verify_skill,
    write_lock,
)

MAX_SUPPORT_FILE = 1_000_000
MAX_TOTAL_BYTES = 10_000_000
MAX_FILES = 500
MAX_GIT_BYTES = 500_000_000
GIT_TIMEOUT_S = 120
_IGNORED_DIRS = {
    ".git",
    ".siwah",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
}
_OWNER_REPO = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]*$")
_URL = re.compile(r"^(https?://|ssh://|git://|git@)", re.IGNORECASE)
_CREDENTIALS = re.compile(r"(https?://)[^/@\s]+@")
_URL_CREDENTIALS = re.compile(r"^https?://[^/@\s]+@", re.IGNORECASE)
_URL_PASSWORD = re.compile(r"^[a-z]+://[^/@\s]*:[^/@\s]*@", re.IGNORECASE)


class SkillSourceError(RuntimeError):
    """A source could not be fetched, validated, or installed."""


class SkillNotFoundError(SkillSourceError):
    """A requested skill or source entry does not exist."""


class SkillConflictError(SkillSourceError):
    """Installing would overwrite local work or an unmanaged directory."""


@dataclass(frozen=True)
class SourceSpec:
    kind: Literal["git", "local"]
    location: str
    display: str
    ref: str | None = None
    subdir: str | None = None


@dataclass(frozen=True)
class SkillCandidate:
    name: str
    path: Path
    description: str
    license: str = ""


@dataclass(frozen=True)
class FetchedSource:
    root: Path
    commit: str | None = None


@dataclass(frozen=True)
class UpdateResult:
    name: str
    status: Literal["current", "updated", "available"]
    old_commit: str | None = None
    new_commit: str | None = None
    old_digest: str = ""
    new_digest: str = ""


def _bad(value: str) -> bool:
    return (
        not value
        or value.startswith("-")
        or "\x00" in value
        or any(ord(char) < 32 for char in value)
    )


def _safe_subdir(value: str | None) -> str | None:
    if value is None:
        return None
    raw = value.replace("\\", "/")
    parts = [part for part in raw.split("/") if part]
    if (
        not parts
        or raw.startswith("/")
        or raw.endswith("/")
        or ":" in raw
        or ".." in parts
        or any(part in {".", ""} for part in parts)
        or any(part.casefold() in {".git", ".siwah"} for part in parts)
    ):
        raise SkillSourceError(f"Invalid --path: {value!r}")
    return "/".join(parts)


def _safe_ref(value: str | None) -> str | None:
    if value is None:
        return None
    ref = value.strip()
    if (
        _bad(ref)
        or not _REF.fullmatch(ref)
        or ".." in ref
        or ref.endswith("/")
        or ref.endswith(".lock")
        or "//" in ref
    ):
        raise SkillSourceError(f"Invalid --ref: {value!r}")
    return ref


def _display_from_url(url: str) -> str:
    display = re.sub(r"\.git$", "", url.rstrip("/"))
    display = re.sub(r"^(https?://|ssh://|git://)", "", display, flags=re.IGNORECASE)
    if display.startswith("git@"):
        display = display.removeprefix("git@").replace(":", "/", 1)
    else:
        display = re.sub(r"^[^/@]+@", "", display)
    return display


def parse_source(value: str, ref: str | None = None, subdir: str | None = None) -> SourceSpec:
    """Parse ``owner/repo``, a Git URL, or an existing local directory."""

    if _bad(value):
        raise SkillSourceError(f"Invalid source: {value!r}")
    clean_ref = _safe_ref(ref)
    clean_subdir = _safe_subdir(subdir)

    candidate = Path(value).expanduser()
    if candidate.is_dir():
        resolved = candidate.resolve()
        if clean_ref is not None:
            raise SkillSourceError("--ref is only valid for a Git source")
        return SourceSpec(
            kind="local",
            location=str(resolved),
            display=str(resolved),
            subdir=clean_subdir,
        )
    if _OWNER_REPO.fullmatch(value):
        repo = value.removesuffix(".git")
        url = f"https://github.com/{repo}.git"
        return SourceSpec(
            kind="git",
            location=url,
            display=f"github.com/{repo}",
            ref=clean_ref,
            subdir=clean_subdir,
        )
    if _URL.match(value):
        if _URL_CREDENTIALS.match(value) or _URL_PASSWORD.match(value):
            raise SkillSourceError(
                "Do not embed credentials in a Git URL; use your Git credential helper."
            )
        return SourceSpec(
            kind="git",
            location=value,
            display=_display_from_url(value),
            ref=clean_ref,
            subdir=clean_subdir,
        )
    raise SkillSourceError(
        f"Not a Git source or local directory: {value!r}. "
        "Use owner/repo, a Git URL, or an existing path."
    )


def _redact(text: str) -> str:
    return _CREDENTIALS.sub(r"\1***@", text)


def _git(args: list[str], cwd: Path | None = None) -> str:
    env = os.environ.copy()
    env.update(
        {
            "GIT_TERMINAL_PROMPT": "0",
            "GCM_INTERACTIVE": "Never",
            "GIT_ASKPASS": "",
            "SSH_ASKPASS": "",
            "GIT_CONFIG_NOSYSTEM": env.get("GIT_CONFIG_NOSYSTEM", "1"),
        }
    )
    command = [
        "git",
        "-c",
        "core.autocrlf=false",
        "-c",
        "core.eol=lf",
        "-c",
        "core.longpaths=true",
        *args,
    ]
    try:
        result = subprocess.run(
            command,
            cwd=str(cwd) if cwd else None,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=GIT_TIMEOUT_S,
            check=False,
        )
    except FileNotFoundError as exc:
        raise SkillSourceError("Git is required to install from a repository.") from exc
    except subprocess.TimeoutExpired as exc:
        raise SkillSourceError(f"Git timed out after {GIT_TIMEOUT_S}s.") from exc
    if result.returncode != 0:
        detail = _redact((result.stderr or result.stdout).strip())[:600]
        raise SkillSourceError(f"Git failed: {detail or command[0]}")
    return result.stdout.strip()


def _git_head(root: Path) -> str | None:
    try:
        return _git(["rev-parse", "HEAD"], cwd=root)
    except SkillSourceError:
        return None


def _tree_size(root: Path) -> int:
    total = 0
    for directory, _dirnames, filenames in os.walk(root):
        base = Path(directory)
        for name in filenames:
            with contextlib.suppress(OSError):
                total += (base / name).stat().st_size
    return total


def _reject_git_links(root: Path, subdir: str | None) -> None:
    scope = subdir or "."
    output = _git(["ls-files", "--stage", "--", scope], cwd=root)
    for line in output.splitlines():
        if not line.strip():
            continue
        mode = line.split(maxsplit=1)[0]
        if mode in {"120000", "160000"}:
            kind = "symlink" if mode == "120000" else "submodule"
            raise SkillSourceError(f"Skill source contains a {kind}: {line.split()[-1]}")
    gitmodules = root / ".gitmodules"
    if gitmodules.is_file():
        raise SkillSourceError("Skill source contains submodules; remove .gitmodules first.")


@contextlib.contextmanager
def fetch_source(spec: SourceSpec, workdir: Path | None = None) -> Iterator[FetchedSource]:
    """Fetch a source into a temporary directory and remove it afterwards."""

    if spec.kind == "local":
        root = Path(spec.location).expanduser().resolve()
        if not root.is_dir():
            raise SkillSourceError(f"Local source does not exist: {root}")
        yield FetchedSource(root=root, commit=_git_head(root))
        return

    base = workdir or Path(tempfile.gettempdir())
    base.mkdir(parents=True, exist_ok=True)
    temp = Path(tempfile.mkdtemp(prefix="siwah-skill-", dir=str(base)))
    try:
        _git(["clone", "--depth", "1", "--no-checkout", "--", spec.location, str(temp)])
        if spec.ref:
            _git(["fetch", "--depth", "1", "origin", spec.ref], cwd=temp)
            _git(["checkout", "--detach", "FETCH_HEAD"], cwd=temp)
        else:
            _git(["checkout", "--detach", "HEAD"], cwd=temp)
        if _tree_size(temp) > MAX_GIT_BYTES:
            raise SkillSourceError(f"Git checkout exceeds {MAX_GIT_BYTES} bytes.")
        _reject_git_links(temp, spec.subdir)
        commit = _git(["rev-parse", "HEAD"], cwd=temp)
        yield FetchedSource(root=temp, commit=commit)
    finally:
        shutil.rmtree(temp, ignore_errors=True)


def _is_link(path: Path) -> bool:
    return path.is_symlink() or bool(getattr(path, "is_junction", lambda: False)())


def _is_text(data: bytes) -> bool:
    if b"\x00" in data:
        return False
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def discover_skills(root: Path) -> list[SkillCandidate]:
    """Find installable skills below a fetched source root."""

    if not root.is_dir():
        raise SkillSourceError(f"Source directory does not exist: {root}")
    found: list[SkillCandidate] = []
    seen: dict[str, Path] = {}
    for path in _skill_files(root):
        name = path.parent.name
        try:
            validate_name(name)
        except ValueError as exc:
            raise SkillSourceError(
                f"Invalid skill folder {path.parent}; rename it to lowercase letters, "
                "digits, and hyphens."
            ) from exc
        try:
            if path.stat().st_size > MAX_SKILL_FILE:
                raise SkillSourceError(f"SKILL.md exceeds {MAX_SKILL_FILE} bytes: {path}")
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            raise SkillSourceError(f"Cannot read {path}") from exc
        metadata, _ = _parse_frontmatter(text)
        description = metadata.get("description", "").strip()
        candidate = SkillCandidate(
            name=name,
            path=path.parent,
            description=description,
            license=metadata.get("license", "").strip(),
        )
        key = name.casefold()
        if key in seen:
            raise SkillSourceError(
                f"Duplicate skill name {name!r}: {seen[key]} and {candidate.path}"
            )
        seen[key] = candidate.path
        found.append(candidate)
    return sorted(found, key=lambda item: item.name)


def _walk_candidate(candidate: SkillCandidate) -> Iterator[Path]:
    root = candidate.path
    for directory, dirnames, filenames in os.walk(root):
        base = Path(directory)
        for name in list(dirnames):
            child = base / name
            if _is_link(child):
                raise SkillSourceError(f"Skill contains a symlink: {child}")
        dirnames[:] = sorted(name for name in dirnames if name not in _IGNORED_DIRS)
        for name in sorted(filenames):
            yield base / name


def candidate_stats(candidate: SkillCandidate) -> tuple[int, int]:
    """Return ``(file_count, total_bytes)`` for a candidate."""

    try:
        files = compute_tree(candidate.path)
    except SkillLockError as exc:
        raise SkillSourceError(str(exc)) from exc
    return len(files), sum(record.size for record in files.values())


def validate_candidate(candidate: SkillCandidate) -> None:
    """Enforce size, symlink, and secret rules before copying anything."""

    try:
        validate_name(candidate.name)
    except ValueError as exc:
        raise SkillSourceError(str(exc)) from exc
    root = candidate.path
    if root.name != candidate.name:
        raise SkillSourceError(f"Skill folder mismatch: {root} != {candidate.name!r}")
    if not root.is_dir() or _is_link(root):
        raise SkillSourceError(f"Skill path must be a real directory: {root}")
    skill_md = root / "SKILL.md"
    if not skill_md.is_file() or _is_link(skill_md):
        raise SkillSourceError(f"SKILL.md is missing or a symlink: {root}")
    if not candidate.description.strip():
        raise SkillSourceError(f"Skill {candidate.name!r} is missing a description.")
    try:
        if skill_md.stat().st_size > MAX_SKILL_FILE:
            raise SkillSourceError(f"SKILL.md exceeds {MAX_SKILL_FILE} bytes: {root}")
    except OSError as exc:
        raise SkillSourceError(f"Cannot inspect {skill_md}") from exc

    count = 0
    total = 0
    for path in _walk_candidate(candidate):
        if _is_link(path):
            raise SkillSourceError(f"Skill contains a symlink: {path}")
        try:
            stat = path.stat()
        except OSError as exc:
            raise SkillSourceError(f"Cannot inspect {path}") from exc
        if not path.is_file():
            raise SkillSourceError(f"Skill contains a non-regular file: {path}")
        count += 1
        total += stat.st_size
        if count > MAX_FILES:
            raise SkillSourceError(f"Skill exceeds {MAX_FILES} files: {root}")
        if stat.st_size > MAX_SUPPORT_FILE:
            raise SkillSourceError(f"Skill file exceeds {MAX_SUPPORT_FILE} bytes: {path}")
        if total > MAX_TOTAL_BYTES:
            raise SkillSourceError(f"Skill exceeds {MAX_TOTAL_BYTES} bytes: {root}")
        if stat.st_size == 0:
            continue
        data = path.read_bytes()
        if _is_text(data):
            marker = secret_marker(data.decode("utf-8", errors="replace"))
            if marker:
                raise SkillSourceError(f"Refusing to install a {marker}: {path}")


def _staging_parent(skills_root: Path) -> Path:
    return skills_root.parent / ".skill-staging"


def _cleanup_staging(staging_root: Path) -> None:
    shutil.rmtree(staging_root, ignore_errors=True)
    with contextlib.suppress(OSError):
        staging_root.parent.rmdir()


@contextlib.contextmanager
def _mutation_lock(skills_root: Path) -> Iterator[None]:
    skills_root.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(str(skills_root).encode("utf-8")).hexdigest()[:16]
    lock_path = Path(tempfile.gettempdir()) / f"siwah-skills-{digest}.lock"
    lock = FileLock(str(lock_path), timeout=15)
    try:
        with lock:
            yield
    except Timeout as exc:
        raise SkillSourceError("Another skill install is already running.") from exc


def _restore(backup: Path, target: Path) -> bool:
    if not backup.exists():
        return True
    try:
        os.replace(backup, target)
        return True
    except OSError:
        return False


def _copy_skill(source: Path, target: Path) -> None:
    def ignore(_directory: str, names: list[str]) -> set[str]:
        return {name for name in names if name in _IGNORED_DIRS}

    shutil.copytree(source, target, symlinks=True, ignore=ignore)


def _source_record(spec: SourceSpec, commit: str | None) -> SourceRecord:
    return SourceRecord(
        kind=spec.kind,
        url=spec.location,
        display=spec.display,
        subdir=spec.subdir,
        ref=spec.ref,
        commit=commit,
    )


def install_skill(
    candidate: SkillCandidate,
    *,
    skills_root: Path,
    source: SourceSpec,
    commit: str | None,
    force: bool,
    expected_name: str | None = None,
    tool_version: str = __version__,
) -> LockedSkill:
    """Stage, validate, and atomically install one skill."""

    validate_candidate(candidate)
    if expected_name is not None and candidate.name != expected_name:
        raise SkillNotFoundError(
            f"Source no longer provides skill {expected_name!r}; found {candidate.name!r}."
        )
    root = skills_root.expanduser().resolve()
    if candidate.path.resolve().is_relative_to(root):
        raise SkillSourceError("Source is inside the target skills directory.")
    root.mkdir(parents=True, exist_ok=True)

    with _mutation_lock(root):
        try:
            lock = read_lock(root)
        except SkillLockError as exc:
            raise SkillSourceError(str(exc)) from exc
        existing = lock.skills.get(candidate.name)
        target = root / candidate.name
        if target.exists() or _is_link(target):
            if _is_link(target):
                raise SkillConflictError(f"Refusing to replace a symlink: {target}")
            if existing is None and not force:
                raise SkillConflictError(
                    f"{target} already exists and is not managed. Use --force to replace it."
                )
            if existing is not None and not force:
                raise SkillConflictError(
                    f"{candidate.name} is already installed. Use skills update or --force."
                )

        staging_root = _staging_parent(root) / uuid.uuid4().hex
        staging = staging_root / candidate.name
        backup = staging_root / ".backup"
        staging_root.mkdir(parents=True, exist_ok=False)
        keep_backup = False
        try:
            _copy_skill(candidate.path, staging)
            try:
                installed = compute_tree(staging)
            except SkillLockError as exc:
                raise SkillSourceError(str(exc)) from exc
            validate_candidate(
                SkillCandidate(
                    name=candidate.name,
                    path=staging,
                    description=candidate.description,
                    license=candidate.license,
                )
            )
            if target.exists() or _is_link(target):
                os.replace(target, backup)
            try:
                os.replace(staging, target)
            except OSError as exc:
                if not _restore(backup, target):
                    keep_backup = True
                    raise SkillSourceError(
                        f"Cannot install {candidate.name}: {exc}; previous copy is in {backup}"
                    ) from exc
                raise SkillSourceError(f"Cannot install {candidate.name}: {exc}") from exc

            locked = LockedSkill(
                name=candidate.name,
                source=_source_record(source, commit),
                installed_path=candidate.name,
                files=installed,
                digest=digest_tree(installed),
                installed_at=_now(),
                license=candidate.license,
                tool_version=tool_version,
            )
            updated = SkillLock(
                version=lock.version,
                skills={**lock.skills, locked.name: locked},
            )
            try:
                write_lock(root, updated)
            except (OSError, SkillLockError) as exc:
                shutil.rmtree(target, ignore_errors=True)
                if not _restore(backup, target):
                    keep_backup = True
                    raise SkillSourceError(
                        f"Cannot write the skill lockfile: {exc}; previous copy is in {backup}"
                    ) from exc
                raise SkillSourceError(f"Cannot write the skill lockfile: {exc}") from exc
            return locked
        finally:
            if keep_backup:
                shutil.rmtree(staging, ignore_errors=True)
            else:
                _cleanup_staging(staging_root)


def _now() -> str:
    from datetime import UTC, datetime

    return datetime.now(UTC).isoformat()


def update_skill(
    skills_root: Path,
    name: str,
    *,
    force: bool = False,
    check: bool = False,
    tool_version: str = __version__,
) -> UpdateResult:
    """Re-fetch a locked skill and install the newest content."""

    root = skills_root.expanduser().resolve()
    try:
        lock = read_lock(root)
    except SkillLockError as exc:
        raise SkillSourceError(str(exc)) from exc
    locked = lock.skills.get(name)
    if locked is None:
        raise SkillNotFoundError(f"Skill is not managed by a lockfile: {name}")
    current = verify_skill(root, name)
    if current.status in {"modified", "invalid"} and not force:
        raise SkillConflictError(f"{name} has local changes; review them or rerun with --force.")
    if current.status == "missing" and not force:
        # A deleted managed directory is safe to restore without --force.
        force = True

    spec = SourceSpec(
        kind=locked.source.kind,
        location=locked.source.url,
        display=locked.source.display,
        ref=locked.source.ref,
        subdir=locked.source.subdir,
    )
    with fetch_source(spec) as fetched:
        base = fetched.root / locked.source.subdir if locked.source.subdir else fetched.root
        candidates = discover_skills(base)
        candidate = next((item for item in candidates if item.name == name), None)
        if candidate is None:
            raise SkillNotFoundError(f"Source no longer provides skill {name!r}.")
        validate_candidate(candidate)
        try:
            files = compute_tree(candidate.path)
        except SkillLockError as exc:
            raise SkillSourceError(str(exc)) from exc
        new_digest = digest_tree(files)
        commit = fetched.commit or locked.source.commit
        changed = (
            new_digest != locked.digest
            or (spec.kind == "git" and commit != locked.source.commit)
            or current.status == "missing"
        )
        if not changed:
            return UpdateResult(
                name=name,
                status="current",
                old_commit=locked.source.commit,
                new_commit=commit,
                old_digest=locked.digest,
                new_digest=new_digest,
            )
        if check:
            return UpdateResult(
                name=name,
                status="available",
                old_commit=locked.source.commit,
                new_commit=commit,
                old_digest=locked.digest,
                new_digest=new_digest,
            )
        install_skill(
            candidate,
            skills_root=root,
            source=spec,
            commit=commit,
            force=True,
            expected_name=name,
            tool_version=tool_version,
        )
        return UpdateResult(
            name=name,
            status="updated",
            old_commit=locked.source.commit,
            new_commit=commit,
            old_digest=locked.digest,
            new_digest=new_digest,
        )


def remove_skill(skills_root: Path, name: str, *, force: bool = False) -> Path:
    """Remove one managed (or, with ``force``, unmanaged) skill directory."""

    validate_name(name)
    root = skills_root.expanduser().resolve()
    with _mutation_lock(root):
        try:
            lock = read_lock(root)
        except SkillLockError as exc:
            raise SkillSourceError(str(exc)) from exc
        locked = lock.skills.get(name)
        if locked is None and not force:
            raise SkillConflictError(f"{name} is not managed; rerun with --force to delete it.")
        try:
            target = skill_dir(root, locked.installed_path if locked else name)
        except SkillLockError as exc:
            raise SkillSourceError(str(exc)) from exc
        if not target.exists() and not _is_link(target):
            if locked is not None:
                try:
                    write_lock(
                        root,
                        SkillLock(
                            version=lock.version,
                            skills={k: v for k, v in lock.skills.items() if k != name},
                        ),
                    )
                except (OSError, SkillLockError) as exc:
                    raise SkillSourceError(f"Cannot update the skill lockfile: {exc}") from exc
            return target
        if _is_link(target):
            raise SkillConflictError(f"Refusing to remove a symlink: {target}")

        staging_root = _staging_parent(root) / uuid.uuid4().hex
        staging_root.mkdir(parents=True, exist_ok=False)
        backup = staging_root / ".backup"
        keep_backup = False
        try:
            os.replace(target, backup)
            try:
                if locked is not None:
                    write_lock(
                        root,
                        SkillLock(
                            version=lock.version,
                            skills={k: v for k, v in lock.skills.items() if k != name},
                        ),
                    )
            except (OSError, SkillLockError) as exc:
                if not _restore(backup, target):
                    keep_backup = True
                    raise SkillSourceError(
                        f"Cannot update the skill lockfile: {exc}; previous copy is in {backup}"
                    ) from exc
                raise SkillSourceError(f"Cannot update the skill lockfile: {exc}") from exc
        finally:
            if not keep_backup:
                _cleanup_staging(staging_root)
    return target


def verify_all(skills_root: Path) -> list[VerifyResult]:
    root = skills_root.expanduser().resolve()
    lock = read_lock(root)
    return [verify_skill(root, name) for name in sorted(lock.skills)]


def target_root(global_: bool = False, workspace: Path | None = None) -> Path:
    if global_:
        from .skills import skills_dir

        return skills_dir()
    return project_skills_dir(workspace or Path.cwd())


__all__ = [
    "FetchedSource",
    "SkillCandidate",
    "SkillConflictError",
    "SkillNotFoundError",
    "SkillSourceError",
    "SourceSpec",
    "UpdateResult",
    "candidate_stats",
    "discover_skills",
    "fetch_source",
    "install_skill",
    "parse_source",
    "remove_skill",
    "target_root",
    "update_skill",
    "validate_candidate",
    "verify_all",
]

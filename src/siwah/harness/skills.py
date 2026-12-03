"""SKILL.md discovery, validation, and management."""

from __future__ import annotations

import contextlib
import fnmatch
import hashlib
import json
import os
import re
import shutil
import tempfile
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from ..paths import harness_dir
from ..plugins import plugin_skill_roots
from .memory import secret_marker
from .skill_usage import archived_names
from .skills_lock import SkillLockError, read_lock

MAX_DESCRIPTION = 500
MAX_SKILL_BODY = 64_000
MAX_SKILL_FILE = 64_000
MAX_LINT_DESCRIPTION = 80
SKILL_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_SKIP_SKILL_DIRS = {
    ".git",
    ".hg",
    ".svn",
    ".venv",
    "venv",
    "node_modules",
    "dist",
    "build",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    "target",
}


_IGNORE_FILES = (".gitignore", ".ignore", ".fdignore")
_IgnoreRule = tuple[Path, str]


def _load_ignore_rules(directory: Path, inherited: list[_IgnoreRule]) -> list[_IgnoreRule]:
    rules = list(inherited)
    for name in _IGNORE_FILES:
        path = directory / name
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            value = line.strip()
            if not value or value.startswith("#"):
                continue
            if value.startswith("\\#"):
                value = value[1:]
            rules.append((directory, value))
    return rules


def _ignored(path: Path, *, directory: bool, rules: list[_IgnoreRule]) -> bool:
    for base, pattern in reversed(rules):
        try:
            relative_to_base = path.relative_to(base).as_posix()
        except ValueError:
            continue
        negated = pattern.startswith("!")
        value = pattern[1:] if negated else pattern
        if not value:
            continue
        if value.startswith("/"):
            value = value[1:]
        target = relative_to_base
        name = path.name
        matched = False
        if value.endswith("/"):
            if directory:
                value = value.rstrip("/")
                matched = fnmatch.fnmatchcase(name, value) or fnmatch.fnmatchcase(target, value)
        elif "/" in value:
            matched = fnmatch.fnmatchcase(target, value)
            if not matched and value.endswith("/**"):
                matched = fnmatch.fnmatchcase(target, value[:-3]) or target.startswith(
                    value[:-3] + "/"
                )
        else:
            matched = fnmatch.fnmatchcase(name, value) or fnmatch.fnmatchcase(target, value)
        if matched:
            return not negated
    return False


def _skill_files(root: Path) -> list[Path]:
    """Find SKILL.md files recursively; a skill root is not traversed further."""

    if not root.is_dir():
        return []
    found: list[Path] = []

    def walk(directory: Path, inherited: list[_IgnoreRule]) -> None:
        rules = _load_ignore_rules(directory, inherited)
        try:
            skill = directory / "SKILL.md"
            if (
                skill.is_file()
                and not skill.is_symlink()
                and not _ignored(skill, directory=False, rules=rules)
            ):
                found.append(skill)
                return
            children = sorted(directory.iterdir(), key=lambda item: item.name.lower())
        except OSError:
            return
        for child in children:
            if child.is_symlink() or child.name in _SKIP_SKILL_DIRS or not child.is_dir():
                continue
            if _ignored(child, directory=True, rules=rules):
                continue
            walk(child, rules)

    walk(root, [])
    return found


@dataclass(frozen=True)
class SkillSummary:
    name: str
    description: str
    disable_model_invocation: bool = False
    path: Path | None = None


@dataclass(frozen=True)
class SkillRoot:
    path: Path
    scope: Literal["project", "global", "plugin"]


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    content: str
    path: Path
    disable_model_invocation: bool = False
    license: str = ""
    compatibility: str = ""
    allowed_tools: str = ""


def _frontmatter_bool(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def skills_dir() -> Path:
    path = harness_dir() / "skills"
    path.mkdir(parents=True, exist_ok=True)
    return path


def project_skills_dir(workspace: Path) -> Path:
    return workspace.expanduser().resolve() / ".siwah" / "skills"


def _scoped_skill_roots(workspace: Path | None = None) -> list[SkillRoot]:
    roots: list[SkillRoot] = []
    if workspace is not None:
        project = workspace.expanduser().resolve()
        roots.extend(
            [
                SkillRoot(project_skills_dir(project), "project"),
                SkillRoot(project / ".agents" / "skills", "project"),
                SkillRoot(project / ".claude" / "skills", "project"),
            ]
        )
    roots.extend(SkillRoot(path, "plugin") for path in plugin_skill_roots())
    roots.append(SkillRoot(skills_dir(), "global"))
    return roots


def _skill_roots(workspace: Path | None = None) -> list[Path]:
    return [root.path for root in _scoped_skill_roots(workspace)]


def validate_name(name: str) -> str:
    value = name.strip()
    if not SKILL_NAME.fullmatch(value):
        raise ValueError("skill name must be lowercase letters, digits, and hyphens (max 64 chars)")
    return value


def skill_path(name: str, workspace: Path | None = None) -> Path:
    clean = validate_name(name)
    for root in _skill_roots(workspace):
        for path in _skill_files(root):
            if path.parent.name == clean:
                return path
    return skills_dir() / clean / "SKILL.md"


def _parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    if not text.startswith("---"):
        return {}, text
    lines = text.splitlines()
    end = None
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            end = index
            break
    if end is None:
        return {}, text
    metadata: dict[str, str] = {}
    index = 1
    while index < end:
        line = lines[index]
        index += 1
        if ":" not in line:
            continue
        key, _, raw = line.partition(":")
        key = key.strip()
        value = raw.strip()
        if value in {">", "|", ">-", "|-", ">+", "|+"}:
            block: list[str] = []
            while index < end and (
                not lines[index].strip() or lines[index].startswith((" ", "\t"))
            ):
                block.append(lines[index].strip())
                index += 1
            if value.startswith(">"):
                value = " ".join(part for part in block if part)
            else:
                value = "\n".join(block).strip("\n")
            metadata[key] = value
            continue
        if value.startswith('"') and value.endswith('"'):
            with contextlib.suppress(json.JSONDecodeError):
                value = json.loads(value)
        elif value.startswith("'") and value.endswith("'"):
            value = value[1:-1]
        metadata[key] = value
    body = "\n".join(lines[end + 1 :]).lstrip("\n")
    return metadata, body


def _render(name: str, description: str, content: str, *, base: str | None = None) -> str:
    metadata, _ = _parse_frontmatter(base) if base else ({}, "")
    lines = ["---", f"name: {json.dumps(name)}", f"description: {json.dumps(description)}"]
    for key, value in metadata.items():
        if key in {"name", "description"}:
            continue
        if "\n" in value:
            lines.append(f"{key}: |")
            lines.extend(f"  {part}" for part in value.splitlines())
        else:
            lines.append(f"{key}: {json.dumps(value)}")
    lines.extend(["---", "", content.strip()])
    return "\n".join(lines) + "\n"


def _summary(path: Path, text: str) -> SkillSummary | None:
    try:
        name = validate_name(path.parent.name)
    except ValueError:
        return None
    metadata, body = _parse_frontmatter(text)
    description = metadata.get("description", "").strip()
    if not description:
        description = next((line.strip() for line in body.splitlines() if line.strip()), "")
    return SkillSummary(
        name=name,
        description=description[:MAX_DESCRIPTION],
        disable_model_invocation=_frontmatter_bool(metadata.get("disable-model-invocation")),
        path=path,
    )


def skills_policy() -> str:
    """Return ``all`` (1.x default) or ``locked`` (opt-in trust gate)."""

    value = os.environ.get("SIWAH_SKILLS_POLICY", "all").strip().lower() or "all"
    if value not in {"all", "locked"}:
        warnings.warn(
            f"Unknown SIWAH_SKILLS_POLICY={value!r}; using 'all'.",
            RuntimeWarning,
            stacklevel=2,
        )
        return "all"
    return value


def _locked_project_paths(skills_root: Path) -> set[str]:
    try:
        lock = read_lock(skills_root)
    except (OSError, SkillLockError):
        # Fail closed: an unreadable or corrupt lockfile must not advertise
        # unverified skills.
        return set()
    paths = {entry.installed_path for entry in lock.skills.values()}
    return paths


def list_skills(
    workspace: Path | None = None,
    *,
    include_archived: bool = False,
    include_unverified: bool = False,
) -> list[SkillSummary]:
    skills: list[SkillSummary] = []
    seen: set[str] = set()
    archived = set() if include_archived else archived_names()
    policy = skills_policy()
    project_locked = (
        _locked_project_paths(project_skills_dir(workspace))
        if workspace is not None and policy == "locked" and not include_unverified
        else None
    )
    managed_root = project_skills_dir(workspace) if workspace is not None else None
    for root in _scoped_skill_roots(workspace):
        if project_locked is not None and root.scope == "project" and root.path != managed_root:
            # The installer only writes .siwah/skills. Other project roots have
            # no lockfile of their own, so the locked policy does not trust them.
            continue
        locked = project_locked if root.scope == "project" else None
        for path in _skill_files(root.path):
            if locked is not None:
                try:
                    relative = path.parent.relative_to(root.path).as_posix()
                except ValueError:
                    continue
                if relative not in locked:
                    continue
            try:
                summary = _summary(path, path.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                continue
            if summary and summary.name not in seen and summary.name not in archived:
                seen.add(summary.name)
                skills.append(summary)
    return skills


def read_skill(name: str, workspace: Path | None = None) -> Skill:
    clean = validate_name(name)
    path = skill_path(clean, workspace)
    if path.is_file():
        text = path.read_text(encoding="utf-8", errors="replace")
        metadata, body = _parse_frontmatter(text)
        description = metadata.get("description", "").strip()
        if not description:
            description = next((line.strip() for line in body.splitlines() if line.strip()), "")
        return Skill(
            name=clean,
            description=description,
            content=body,
            path=path,
            disable_model_invocation=_frontmatter_bool(metadata.get("disable-model-invocation")),
            license=metadata.get("license", "").strip(),
            compatibility=metadata.get("compatibility", "").strip(),
            allowed_tools=metadata.get("allowed-tools", "").strip(),
        )
    raise FileNotFoundError(f"Skill not found: {name}")


def _validate_content(name: str, description: str, content: str) -> None:
    validate_name(name)
    if not description.strip():
        raise ValueError("skill description is required")
    if len(description) > MAX_DESCRIPTION:
        raise ValueError(f"skill description exceeds {MAX_DESCRIPTION} characters")
    if not content.strip():
        raise ValueError("skill content is empty")
    if len(content) > MAX_SKILL_BODY:
        raise ValueError(f"skill content exceeds {MAX_SKILL_BODY} characters")
    marker = secret_marker(description + "\n" + content)
    if marker:
        raise ValueError(f"refusing to store a {marker}")


def _content_hash(content: str) -> str:
    return hashlib.sha256(content.strip().encode("utf-8")).hexdigest()


def _duplicate_content(name: str, content: str) -> str | None:
    target = _content_hash(content)
    for summary in list_skills():
        if summary.name == name:
            continue
        try:
            other = read_skill(summary.name)
        except (FileNotFoundError, ValueError, OSError):
            continue
        if _content_hash(other.content) == target:
            return summary.name
    return None


def _write(
    path: Path, description: str, content: str, name: str, *, base: str | None = None
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = _render(name, description, content, base=base)
    fd, temp_name = tempfile.mkstemp(prefix=".SKILL.", dir=str(path.parent))
    temp = Path(temp_name)
    try:
        with open(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        with contextlib.suppress(OSError):
            temp.chmod(0o600)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def create_skill(name: str, description: str, content: str, *, overwrite: bool = False) -> Skill:
    clean = validate_name(name)
    _validate_content(clean, description, content)
    if skill_path(clean).exists() and not overwrite:
        raise ValueError(f"Skill already exists: {clean}")
    duplicate = _duplicate_content(clean, content)
    if duplicate:
        raise ValueError(f"Skill content duplicates '{duplicate}'")
    _write(skill_path(clean), description, content, clean)
    return read_skill(clean)


def update_skill(
    name: str,
    *,
    description: str | None = None,
    content: str | None = None,
    workspace: Path | None = None,
) -> Skill:
    path = skill_path(name, workspace)
    if not path.is_file():
        raise FileNotFoundError(f"Skill not found: {name}")
    base = path.read_text(encoding="utf-8")
    current = read_skill(name, workspace)
    next_description = description if description is not None else current.description
    next_content = content if content is not None else current.content
    _validate_content(name, next_description, next_content)
    duplicate = _duplicate_content(name, next_content)
    if duplicate:
        raise ValueError(f"Skill content duplicates '{duplicate}'")
    _write(path, next_description, next_content, name, base=base)
    return read_skill(name, workspace)


def delete_skill(name: str, workspace: Path | None = None) -> bool:
    directory = skill_path(name, workspace).parent
    if not directory.is_dir():
        return False
    shutil.rmtree(directory)
    return True


def skill_file_path(name: str, relative: str, workspace: Path | None = None) -> Path:
    """Resolve a support file inside one skill and reject traversal."""

    clean = validate_name(name)
    base = skill_path(clean, workspace).parent.resolve()
    value = Path(relative)
    if value.is_absolute() or any(part in {"..", ""} for part in value.parts):
        raise ValueError("skill file path must stay inside the skill directory")
    if value.as_posix() == "SKILL.md":
        raise ValueError("edit SKILL.md through update or patch, not write_file")
    target = (base / value).resolve()
    if not target.is_relative_to(base):
        raise ValueError("skill file path escapes the skill directory")
    return target


def list_skill_files(name: str, workspace: Path | None = None) -> list[str]:
    base = skill_path(name, workspace).parent
    if not base.is_dir():
        return []
    files: list[str] = []
    for path in sorted(base.rglob("*")):
        if not path.is_file() or path.name == "SKILL.md":
            continue
        files.append(path.relative_to(base).as_posix())
    return files


def write_skill_file(name: str, relative: str, content: str, workspace: Path | None = None) -> Path:
    target = skill_file_path(name, relative, workspace)
    if not content.strip():
        raise ValueError("skill file content is empty")
    if len(content) > MAX_SKILL_FILE:
        raise ValueError(f"skill file exceeds {MAX_SKILL_FILE} characters")
    marker = secret_marker(content)
    if marker:
        raise ValueError(f"refusing to store a {marker}")
    _write_file(target, content)
    return target


def _write_file(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=".skill.", dir=str(path.parent))
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(content)
        with contextlib.suppress(OSError):
            temp.chmod(0o600)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def remove_skill_file(name: str, relative: str, workspace: Path | None = None) -> bool:
    target = skill_file_path(name, relative, workspace)
    if not target.is_file():
        return False
    target.unlink()
    return True


def lint_skill(name: str, workspace: Path | None = None) -> list[str]:
    """Return authoring warnings for one skill; never mutates it."""

    try:
        skill = read_skill(name, workspace)
    except (FileNotFoundError, OSError, ValueError) as exc:
        return [str(exc)]
    issues: list[str] = []
    if len(skill.description) > MAX_LINT_DESCRIPTION:
        issues.append(
            f"description is {len(skill.description)} characters; keep it under "
            f"{MAX_LINT_DESCRIPTION}"
        )
    if not skill.description.strip():
        issues.append("description is empty")
    lowered = skill.content.casefold()
    if not any(
        marker in lowered
        for marker in ("when to use", "use this", "trigger", "gunakan saat", "kapan")
    ):
        issues.append("body has no explicit trigger or 'when to use' section")
    if secret_marker(skill.content):
        issues.append("body looks like it contains a credential")
    for relative in list_skill_files(name, workspace):
        path = skill_file_path(name, relative, workspace)
        try:
            if path.stat().st_size > MAX_SKILL_FILE:
                issues.append(f"{relative} exceeds {MAX_SKILL_FILE} bytes")
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            issues.append(f"{relative} is unreadable")
            continue
        marker = secret_marker(text)
        if marker:
            issues.append(f"{relative} looks like it contains a {marker}")
    if not any(relative.startswith("scripts/") for relative in list_skill_files(name, workspace)):
        issues.append("no scripts/ helper; add one if the procedure runs deterministic commands")
    return issues


MAX_INDEX_CHARS = 8_000
MAX_INDEX_DESCRIPTION = 120


def skill_index_text(workspace: Path | None = None) -> str:
    skills = [skill for skill in list_skills(workspace) if not skill.disable_model_invocation]
    if not skills:
        return ""
    lines = [
        "## Available skills",
        "Call skill_view with a name to load its full instructions.",
    ]
    lines.extend(f"- {skill.name}: {skill.description[:MAX_INDEX_DESCRIPTION]}" for skill in skills)
    text = "\n".join(lines)
    if len(text) > MAX_INDEX_CHARS:
        text = (
            text[:MAX_INDEX_CHARS].rstrip()
            + f"\n... {len(skills)} skills truncated; use skill_list"
        )
    return text

"""Compose the system prompt from editable harness data."""

from __future__ import annotations

import re
from pathlib import Path

from ..config import PermissionsConfig
from ..mcp.client import mcp_context
from ..paths import harness_dir
from ..permissions.policy import PermissionPolicy
from ..providers.profiles import profile_path
from .bootstrap import ensure_harness
from .defaults import DEFAULT_SYSTEM_PROMPT
from .lessons import lessons_context
from .memory import agents_context, memory_context
from .profile import profile_context, read_profile
from .skills import skill_index_text

MAX_TOOL_GUIDANCE = 8_000
MAX_MODEL_OVERLAY = 4_000
MAX_APPEND_PROMPT = 8_000

LANGUAGE_LOCK = """## Language
- Write all user-facing prose in the same language as the user's latest message.
  Never switch languages mid-run, even after long tool output or a context
  switch. If the latest message is ambiguous, keep the language of the previous
  user message. If there is no clear user language, use English.
- Keep code, identifiers, paths, shell commands, and commit messages in English.
- Do not use Chinese unless the user writes in Chinese."""


def language_preference_text() -> str:
    """Render the saved profile language as a top-level instruction."""

    language = read_profile().get("language")
    if not isinstance(language, str) or not language.strip():
        return ""
    return f"""## User language preference
{language.strip()}
Follow this preference unless the latest user message clearly requests another language."""


def _read(path: Path, limit: int) -> str:
    try:
        value = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    if len(value) > limit:
        return value[:limit] + f"\n... truncated {len(value) - limit} characters"
    return value


def tool_guidance_text() -> str:
    root = ensure_harness() / "tool_guidance"
    parts: list[str] = []
    for path in sorted(root.glob("*.md"), key=lambda item: item.name.lower()):
        try:
            content = path.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            continue
        if content:
            parts.append(content)
    text = "\n\n".join(parts)
    if len(text) > MAX_TOOL_GUIDANCE:
        text = text[:MAX_TOOL_GUIDANCE] + "\n... tool guidance truncated"
    return text


def model_overlay_text(model_ref: str | None) -> str:
    if not model_ref or "/" not in model_ref:
        return ""
    provider, _, model = model_ref.partition("/")
    if not provider or not model:
        return ""
    try:
        path = profile_path(provider, model).parent / "system_append.md"
    except (OSError, ValueError):
        return ""
    return _read(path, MAX_MODEL_OVERLAY).strip()


_PLACEHOLDER = re.compile(r"\{\{([a-z_]+)\}\}")


def _fill_all(template: str, values: dict[str, str]) -> str:
    """Substitute placeholders once; inserted values are never re-scanned."""

    used: set[str] = set()

    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in values:
            return match.group(0)
        used.add(name)
        return values[name]

    prompt = _PLACEHOLDER.sub(replace, template)
    appended = [
        value.strip() for name, value in values.items() if name not in used and value.strip()
    ]
    if appended:
        prompt = prompt.rstrip() + "\n\n" + "\n\n".join(appended)
    return prompt


def _safe_read(path: Path, workspace: Path, limit: int) -> str:
    """Refuse prompt files that resolve into private runtime or credential paths."""

    try:
        policy = PermissionPolicy(workspace, PermissionsConfig())
        if policy.is_secret(path):
            return ""
        policy.resolve(path, write=False)
    except (OSError, RuntimeError, ValueError):
        return ""
    return _read(path, limit)


def _append_source(path: Path, heading: str, limit: int, workspace: Path) -> str:
    value = _safe_read(path, workspace, limit).strip()
    if not value:
        return ""
    return f"## {heading}\n{value}"


def sticky_rules_text(workspace: Path) -> str:
    """Read always-apply user and project rules."""

    parts = [
        _append_source(
            harness_dir() / "RULES.md",
            "User rules",
            MAX_APPEND_PROMPT,
            workspace,
        ),
        _append_source(
            workspace.expanduser().resolve() / ".siwah" / "RULES.md",
            "Project rules",
            MAX_APPEND_PROMPT,
            workspace,
        ),
    ]
    return "\n\n".join(part for part in parts if part)


def append_system_text(workspace: Path) -> str:
    """Read user and project append-only system instructions."""

    parts = [
        _append_source(
            harness_dir() / "APPEND_SYSTEM.md",
            "User system instructions",
            MAX_APPEND_PROMPT,
            workspace,
        ),
        _append_source(
            workspace.expanduser().resolve() / ".siwah" / "APPEND_SYSTEM.md",
            "Project system instructions",
            MAX_APPEND_PROMPT,
            workspace,
        ),
    ]
    return "\n\n".join(part for part in parts if part)


def prompt_template(
    workspace: Path,
    *,
    model_ref: str | None = None,
    trust_project_prompt: bool = False,
) -> str:
    """Choose the system prompt template.

    A trusted project ``.siwah/SYSTEM.md`` wins, then
    ``profiles/<provider>__<model>/system.md``, then the user
    ``harness/SYSTEM.md``, then the legacy ``prompts/system.md``.
    """

    root = ensure_harness()
    if trust_project_prompt:
        project = workspace.expanduser().resolve() / ".siwah" / "SYSTEM.md"
        value = _safe_read(project, workspace, 32_000).strip()
        if value:
            return value
    if model_ref and "/" in model_ref:
        provider, _, model = model_ref.partition("/")
        try:
            model_path = profile_path(provider, model).parent / "system.md"
        except (OSError, ValueError):
            model_path = None
        if model_path is not None:
            value = _safe_read(model_path, workspace, 32_000).strip()
            if value:
                return value
    value = _safe_read(root / "SYSTEM.md", workspace, 32_000).strip()
    if value:
        return value
    return _safe_read(root / "prompts" / "system.md", workspace, 32_000) or DEFAULT_SYSTEM_PROMPT


PLAN_MODE_PROMPT = """## Plan mode

You are in read-only plan mode. Do not modify files, run shell commands, or
claim a change was made. Investigate the repository with the read-only tools,
then produce a concrete ordered plan: goal, files to change, steps, risks, and
verification commands. The harness writes your final answer to
`.siwah/plan.md`; the user can edit it, switch to build mode, and ask you to
execute it. Use the todo tool to keep the plan's steps visible.
"""


def build_system_prompt(
    workspace: Path,
    model_ref: str | None = None,
    *,
    mode: str = "build",
    edit_format: str | None = None,
    trust_project_prompt: bool = False,
) -> str:
    """Build a deterministic prompt from harness data and current memory.

    Editing `~/.siwah/harness/prompts/system.md` or `harness/SYSTEM.md` changes
    behavior without a code change. Placeholders position generated sections;
    sections without a placeholder are appended so memory, skills, and append
    instructions are not silently lost.

    ``workspace/.siwah/SYSTEM.md`` is privileged and only read when
    ``trust_project_prompt`` is true. ``workspace/.siwah/APPEND_SYSTEM.md`` is
    append-only and is always read.
    """

    template = prompt_template(
        workspace,
        model_ref=model_ref,
        trust_project_prompt=trust_project_prompt,
    )
    prompt = _fill_all(
        template,
        {
            "workspace": str(workspace),
            "model": model_ref or "not configured",
            "memory": memory_context(workspace),
            "profile": profile_context(),
            "lessons": lessons_context(workspace),
            "skills": skill_index_text(workspace),
            "tool_guidance": tool_guidance_text(),
            "agents_md": agents_context(workspace),
            "mcp": mcp_context(),
            "model_overlay": model_overlay_text(model_ref),
            "append_system": append_system_text(workspace),
            "rules": sticky_rules_text(workspace),
        },
    )
    # Old generated prompts and custom templates may predate the language lock.
    # Inject it at the top so a long run cannot drift into another language.
    prefix: list[str] = []
    preference = language_preference_text()
    if preference:
        prefix.append(preference)
    if LANGUAGE_LOCK not in prompt:
        prefix.append(LANGUAGE_LOCK)
    if prefix:
        prompt = "\n\n".join(prefix) + "\n\n" + prompt
    if mode == "plan":
        prompt = prompt.rstrip() + "\n\n" + PLAN_MODE_PROMPT
    if edit_format:
        prompt = (
            prompt.rstrip()
            + "\n\n## Edit format\n"
            + f"Prefer the `{edit_format}` format for edit_file changes when it fits. "
            + "The tool also supports search_replace, unified_diff, and whole_file.\n"
        )
    return prompt.rstrip() + "\n"

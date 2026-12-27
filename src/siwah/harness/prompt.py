"""Compose the system prompt from editable harness data."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from ..config import PermissionsConfig
from ..mcp.client import mcp_context
from ..paths import harness_dir
from ..permissions.policy import PermissionPolicy
from ..providers.profiles import profile_path
from .bootstrap import ensure_harness
from .defaults import DEFAULT_CORE_SECTIONS, DEFAULT_SYSTEM_PROMPT, LANGUAGE_LOCK
from .lessons import lessons_context
from .memory import (
    INSTRUCTIONS_HEADER,
    PROJECT_GUIDANCE_HEADER,
    agents_context,
    memory_context,
)
from .profile import profile_context, read_profile
from .sections import PromptBundle, PromptSection, bundle_prompt
from .skills import skill_index_text

MAX_TOOL_GUIDANCE = 8_000
MAX_MODEL_OVERLAY = 4_000
MAX_APPEND_PROMPT = 8_000


def language_preference_text() -> str:
    """Render the saved profile language as a top-level instruction."""

    language = read_profile().get("language")
    if not isinstance(language, str) or not language.strip():
        return ""
    return f"""## User language preference
{language.strip()}
Follow this preference unless the latest user message clearly requests another language."""


def language_section_text() -> str:
    """Combine the saved language preference with the language lock."""

    parts = [language_preference_text(), LANGUAGE_LOCK]
    return "\n\n".join(part for part in parts if part)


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


def sticky_rules_text(workspace: Path, *, trust_project_prompt: bool = False) -> str:
    """Read always-apply user rules and, when trusted, project rules."""

    parts = [
        _append_source(
            harness_dir() / "RULES.md",
            "User rules",
            MAX_APPEND_PROMPT,
            workspace,
        ),
    ]
    if trust_project_prompt:
        parts.append(
            _append_source(
                workspace.expanduser().resolve() / ".siwah" / "RULES.md",
                "Project rules",
                MAX_APPEND_PROMPT,
                workspace,
            )
        )
    return "\n\n".join(part for part in parts if part)


def append_system_text(workspace: Path, *, trust_project_prompt: bool = False) -> str:
    """Read user append-only instructions and, when trusted, project ones."""

    parts = [
        _append_source(
            harness_dir() / "APPEND_SYSTEM.md",
            "User system instructions",
            MAX_APPEND_PROMPT,
            workspace,
        ),
    ]
    if trust_project_prompt:
        parts.append(
            _append_source(
                workspace.expanduser().resolve() / ".siwah" / "APPEND_SYSTEM.md",
                "Project system instructions",
                MAX_APPEND_PROMPT,
                workspace,
            )
        )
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
then produce a concrete ordered plan with these Markdown headings:

## Goal
## Files
## Steps
## Risks
## Verification

Under Verification, list the exact commands or checks that will prove the change
works. The harness writes your final answer to `.siwah/plan.md`; the user can
edit it, switch to build mode, and ask you to execute it. Use the todo tool to
keep the plan's steps visible.
"""


def _edit_format_text(edit_format: str) -> str:
    return (
        "## Edit format\n"
        f"Prefer the `{edit_format}` format for edit_file changes when it fits. "
        "The tool also supports search_replace, unified_diff, and whole_file.\n"
    )


def _placeholder_values(
    workspace: Path,
    model_ref: str | None,
    *,
    trust_project_prompt: bool = False,
    omit_project_instructions: bool = False,
    memory_scope: str | None = None,
) -> dict[str, str]:
    allow_project = trust_project_prompt and not omit_project_instructions
    return {
        "workspace": str(workspace),
        "model": model_ref or "not configured",
        "memory": memory_context(workspace, scope=memory_scope),
        "profile": profile_context(),
        "lessons": lessons_context(workspace),
        "skills": skill_index_text(workspace),
        "tool_guidance": tool_guidance_text(),
        "agents_md": (
            ""
            if omit_project_instructions
            else agents_context(workspace, trust_project_prompt=trust_project_prompt)
        ),
        "mcp": mcp_context(),
        "model_overlay": model_overlay_text(model_ref),
        "append_system": append_system_text(workspace, trust_project_prompt=allow_project),
        "rules": sticky_rules_text(workspace, trust_project_prompt=allow_project),
    }


def _instruction_sections(
    workspace: Path,
    text: str | None = None,
    *,
    trust_project_prompt: bool = False,
) -> list[PromptSection]:
    raw = (
        agents_context(workspace, trust_project_prompt=trust_project_prompt).strip()
        if text is None
        else text.strip()
    )
    if not raw:
        return []
    try:
        harness_root = harness_dir().resolve()
    except OSError:
        harness_root = harness_dir()
    grouped: dict[tuple[str, str], list[str]] = {}
    split_pattern = (
        rf"\n\n(?=(?:{re.escape(INSTRUCTIONS_HEADER)}|{re.escape(PROJECT_GUIDANCE_HEADER)}))"
    )
    for part in re.split(split_pattern, raw):
        chunk = part.strip()
        if not chunk:
            continue
        header, _, _ = chunk.partition("\n")
        name = "instructions.project"
        source = "project"
        if header.startswith(PROJECT_GUIDANCE_HEADER):
            pass
        elif header.startswith(INSTRUCTIONS_HEADER):
            path_text = header[len(INSTRUCTIONS_HEADER) :].strip()
            try:
                if Path(path_text).expanduser().resolve().parent == harness_root:
                    name = "instructions.user"
                    source = "harness"
            except OSError:
                pass
        grouped.setdefault((name, source), []).append(chunk)
    return [
        PromptSection(name, "\n\n".join(chunks), source=source)
        for (name, source), chunks in grouped.items()
    ]


_DEFAULT_SECTION_SOURCES = {
    "memory": "memory",
    "profile": "profile",
    "lessons": "lessons",
    "skills": "skills",
    "tool_guidance": "harness",
    "mcp": "mcp",
    "model_overlay": "profile",
    "rules": "harness",
    "append_system": "harness",
}


def _tail_sections(mode: str, edit_format: str | None) -> list[PromptSection]:
    sections: list[PromptSection] = []
    if mode == "plan":
        sections.append(PromptSection("plan_mode", PLAN_MODE_PROMPT.strip(), source="core"))
    if edit_format:
        sections.append(
            PromptSection("edit_format", _edit_format_text(edit_format).strip(), source="core")
        )
    return sections


def _default_sections(
    workspace: Path,
    model_ref: str | None,
    values: dict[str, str],
    *,
    mode: str,
    edit_format: str | None,
    omit_project_instructions: bool,
) -> list[PromptSection]:
    sections = [
        PromptSection("language", language_section_text(), source="core"),
        *(PromptSection(name, content, source="core") for name, content in DEFAULT_CORE_SECTIONS),
        PromptSection(
            "workspace",
            f"Workspace: {workspace}\nActive model: {model_ref or 'not configured'}",
            source="session",
        ),
    ]
    if not omit_project_instructions:
        sections.extend(_instruction_sections(workspace, values["agents_md"]))
    for name in (
        "memory",
        "profile",
        "lessons",
        "skills",
        "tool_guidance",
        "mcp",
        "model_overlay",
        "rules",
        "append_system",
    ):
        content = values[name].strip()
        if content:
            sections.append(
                PromptSection(name, content, source=_DEFAULT_SECTION_SOURCES.get(name, "harness"))
            )
    sections.extend(_tail_sections(mode, edit_format))
    return sections


def _custom_prompt_and_sections(
    template: str,
    values: dict[str, str],
    *,
    mode: str,
    edit_format: str | None,
) -> tuple[str, list[PromptSection]]:
    prompt = _fill_all(template, values)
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
        prompt = prompt.rstrip() + "\n\n" + _edit_format_text(edit_format)
    rendered = prompt.rstrip() + "\n"

    sections: list[PromptSection] = []
    if prefix:
        sections.append(PromptSection("language", "\n\n".join(prefix), source="core"))
    sections.append(PromptSection("template", template.strip(), source="template"))
    for name, value in values.items():
        stripped = value.strip()
        if stripped:
            sections.append(PromptSection(name, stripped, source="placeholder"))
    sections.extend(_tail_sections(mode, edit_format))
    return rendered, sections


def build_prompt_bundle(
    workspace: Path,
    model_ref: str | None = None,
    *,
    mode: str = "build",
    edit_format: str | None = None,
    trust_project_prompt: bool = False,
    omit_project_instructions: bool = False,
    memory_scope: str | None = None,
) -> PromptBundle:
    """Build a deterministic prompt bundle from harness data and current memory.

    Editing `~/.siwah/harness/prompts/system.md` or `harness/SYSTEM.md` changes
    behavior without a code change. Placeholders position generated sections;
    sections without a placeholder are appended so memory, skills, and append
    instructions are not silently lost.

    ``workspace/.siwah/SYSTEM.md``, ``.siwah/APPEND_SYSTEM.md``, and
    ``.siwah/RULES.md`` are privileged and only read when
    ``trust_project_prompt`` is true; user harness versions are always read.
    ``omit_project_instructions`` skips workspace instruction files, project
    append/rules, and instruction sections while keeping the core prompt, tool
    guidance, and memory. ``memory_scope`` narrows which memory layers are
    included (``all``, ``none``, ``user``, or ``project``).
    """

    template = prompt_template(
        workspace,
        model_ref=model_ref,
        trust_project_prompt=trust_project_prompt,
    )
    values = _placeholder_values(
        workspace,
        model_ref,
        trust_project_prompt=trust_project_prompt,
        omit_project_instructions=omit_project_instructions,
        memory_scope=memory_scope,
    )
    if template.strip() == DEFAULT_SYSTEM_PROMPT.strip():
        sections = _default_sections(
            workspace,
            model_ref,
            values,
            mode=mode,
            edit_format=edit_format,
            omit_project_instructions=omit_project_instructions,
        )
        return bundle_prompt(sections)
    rendered, sections = _custom_prompt_and_sections(
        template,
        values,
        mode=mode,
        edit_format=edit_format,
    )
    return PromptBundle(
        text=rendered,
        sections=tuple(sections),
        hash=hashlib.sha256(rendered.encode("utf-8")).hexdigest(),
    )


def build_system_prompt(
    workspace: Path,
    model_ref: str | None = None,
    *,
    mode: str = "build",
    edit_format: str | None = None,
    trust_project_prompt: bool = False,
    omit_project_instructions: bool = False,
    memory_scope: str | None = None,
) -> str:
    """Build a deterministic prompt string; returns the bundle text."""

    return build_prompt_bundle(
        workspace,
        model_ref,
        mode=mode,
        edit_format=edit_format,
        trust_project_prompt=trust_project_prompt,
        omit_project_instructions=omit_project_instructions,
        memory_scope=memory_scope,
    ).text

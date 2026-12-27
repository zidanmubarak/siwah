"""System prompt pinning, prompt observability, and plan file helpers."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from ...harness.memory import redact_secrets
from ...harness.prompt import build_prompt_bundle
from ...harness.sections import PromptBundle
from ...tools.base import TodoItem, ToolSpec
from ..context import estimate_tokens
from ..storage import Session, Store


def trust_project_prompt() -> bool:
    return os.environ.get("SIWAH_TRUST_PROJECT_PROMPT", "").strip().lower() in {
        "1",
        "true",
        "yes",
    }


def todos_text(todos: list[Any]) -> str:
    return "\n".join(f"[{item.status}] {item.id}: {item.content}" for item in todos)


def restored_todos_text(todos: list[TodoItem]) -> str:
    counts: dict[str, int] = {}
    for item in todos:
        counts[item.status] = counts.get(item.status, 0) + 1
    summary = ", ".join(f"{count} {status}" for status, count in sorted(counts.items()))
    listing = "\n".join(f"- [{item.status}] {item.id}: {item.content}" for item in todos)
    return (
        "## Restored todo list\n\n"
        f"The session has {len(todos)} todo items ({summary}):\n{listing}\n\n"
        "Preserve these ids and unfinished items. Update them by id with the todo tool; "
        "do not replace the list with a new plan. If an item is no longer relevant, mark "
        "it blocked and state why instead of deleting it."
    )


def prompt_observability_metadata(key: str, mode: str, bundle: PromptBundle) -> dict[str, Any]:
    return {
        "prompt_key": key,
        "prompt_hash": bundle.hash,
        "mode": mode,
        "sections": [
            {
                "name": section.name,
                "source": section.source,
                "chars": len(section.content),
                "tokens": estimate_tokens(section.content),
            }
            for section in bundle.sections
        ],
    }


def record_prompt_tools(store: Store, session: Session, specs: list[ToolSpec]) -> None:
    current = store.get_session(session.id)
    if current is None:
        return
    metadata = dict(current.metadata)
    observability = metadata.get("prompt_observability")
    if not isinstance(observability, dict):
        return
    entries = [
        {
            "name": spec.name,
            "tokens": estimate_tokens(
                json.dumps(
                    spec.model_dump(mode="json"),
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
            ),
        }
        for spec in specs
    ]
    updated = dict(observability)
    updated["tools"] = entries
    updated["tool_names"] = [entry["name"] for entry in entries]
    updated["tool_tokens"] = sum(int(entry["tokens"]) for entry in entries)
    updated["tool_count"] = len(entries)
    metadata["prompt_observability"] = updated
    store.update_session(session.id, metadata=metadata)


def _memory_scope(metadata: dict[str, Any]) -> str | None:
    value = metadata.get("memory_scope")
    if isinstance(value, str) and value.strip() in {"none", "user", "project"}:
        return value.strip()
    return None


def _pinned_key(
    model_ref: str | None,
    mode: str,
    edit_format: str | None,
    trust_project_prompt: bool,
    omit_project_instructions: bool,
    memory_scope: str | None,
) -> str:
    parts: list[Any] = [
        model_ref,
        mode,
        edit_format,
        trust_project_prompt,
        omit_project_instructions,
    ]
    if memory_scope is not None:
        parts.append(memory_scope)
    return json.dumps(parts)


def pinned_system_prompt(
    store: Store,
    session: Session,
    workspace: Path,
    model_ref: str | None,
    edit_format: str | None,
    *,
    trust_project_prompt: bool = False,
) -> str:
    current = store.get_session(session.id)
    metadata = dict(current.metadata) if current else {}
    omit_project_instructions = bool(metadata.get("omit_project_instructions", False))
    memory_scope = _memory_scope(metadata)
    saved = metadata.get("pinned_system_prompts")
    prompts = dict(saved) if isinstance(saved, dict) else {}
    key = _pinned_key(
        model_ref,
        session.mode,
        edit_format,
        trust_project_prompt,
        omit_project_instructions,
        memory_scope,
    )
    migrated_legacy_keys = False
    if not omit_project_instructions and memory_scope is None:
        legacy_modes = ["build", "plan"]
        if session.mode not in legacy_modes:
            legacy_modes.append(session.mode)
        for mode in legacy_modes:
            legacy_mode_key = json.dumps([model_ref, mode, edit_format, trust_project_prompt])
            mode_key = _pinned_key(model_ref, mode, edit_format, trust_project_prompt, False, None)
            if mode_key not in prompts and isinstance(prompts.get(legacy_mode_key), str):
                prompts[mode_key] = prompts[legacy_mode_key]
                prompts.pop(legacy_mode_key, None)
                migrated_legacy_keys = True
        if migrated_legacy_keys:
            metadata["pinned_system_prompts"] = prompts
    existing_observability = metadata.get("prompt_observability")
    has_current_observability = (
        isinstance(existing_observability, dict)
        and existing_observability.get("prompt_key") == key
        and isinstance(existing_observability.get("sections"), list)
    )

    def build(mode: str) -> PromptBundle:
        return build_prompt_bundle(
            workspace,
            model_ref,
            mode=mode,
            edit_format=edit_format,
            trust_project_prompt=trust_project_prompt,
            omit_project_instructions=omit_project_instructions,
            memory_scope=memory_scope,
        )

    if isinstance(prompts.get(key), str):
        if not has_current_observability:
            mode = session.mode or "build"
            metadata["prompt_observability"] = prompt_observability_metadata(key, mode, build(mode))
            store.update_session(session.id, metadata=metadata)
        elif migrated_legacy_keys:
            store.update_session(session.id, metadata=metadata)
        return prompts[key]
    # Render both modes together so a later plan/build switch does not
    # accidentally activate a promoted prompt in an existing session.
    selected: PromptBundle | None = None
    for mode in ("build", "plan"):
        mode_key = _pinned_key(
            model_ref,
            mode,
            edit_format,
            trust_project_prompt,
            omit_project_instructions,
            memory_scope,
        )
        if mode_key not in prompts:
            bundle = build(mode)
            prompts[mode_key] = redact_secrets(bundle.text)
            if mode_key == key:
                selected = bundle
    if selected is None:
        mode = session.mode or "build"
        selected = build(mode)
        prompts[key] = redact_secrets(selected.text)
    metadata["pinned_system_prompts"] = prompts
    metadata["prompt_observability"] = prompt_observability_metadata(
        key, session.mode or "build", selected
    )
    store.update_session(session.id, metadata=metadata)
    return prompts[key]


def write_plan(workspace: Path, text: str) -> Path:
    path = workspace / ".siwah" / "plan.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    body = (
        "# Plan\n\n"
        "<!-- Generated by siwah. Edit this file, then switch to build mode and "
        "run /execute-plan. -->\n\n"
        f"{text.strip()}\n"
    )
    temporary = path.with_suffix(".tmp")
    temporary.write_text(body, encoding="utf-8")
    temporary.replace(path)
    return path

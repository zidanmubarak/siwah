"""Render local session records for sharing or continuing a task."""

from __future__ import annotations

import html
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from ..kernel.secrets import redact_secrets
from .storage import Session, Store

ExportFormat = Literal["markdown", "json", "jsonl", "html", "patch", "handoff"]
ChangeReader = Callable[..., dict[str, Any]]
MAX_EXPORT_BYTES = 8 * 1024 * 1024


@dataclass(frozen=True)
class SessionExport:
    filename: str
    content: str
    warnings: list[str]


def render_session_export(
    store: Store,
    session: Session,
    format_: ExportFormat,
    changes: ChangeReader,
) -> SessionExport:
    warnings: list[str] = []
    if format_ == "patch":
        content = _patch(session.id, changes, warnings)
        extension = "patch"
    else:
        rows = store.get_message_views(session.id)
        messages = [_message(row) for row in rows if row["role"] in {"user", "assistant"}]
        title = redact_secrets(session.title or "Untitled session")
        if format_ == "json":
            content = (
                json.dumps(
                    {
                        "schema_version": 1,
                        "session": {
                            "id": session.id,
                            "title": title,
                            "model": redact_secrets(session.model or "") or None,
                            "mode": session.mode,
                            "created_at": session.created_at,
                            "updated_at": session.updated_at,
                        },
                        "messages": messages,
                        "usage": store.usage_totals(session.id).model_dump(mode="json"),
                    },
                    ensure_ascii=False,
                    indent=2,
                )
                + "\n"
            )
            extension = "json"
        elif format_ == "handoff":
            content = _handoff(store, session, title, rows, messages)
            extension = "handoff.md"
        elif format_ == "jsonl":
            content = _jsonl(session, title, messages)
            extension = "jsonl"
        elif format_ == "html":
            content = _html(title, messages)
            extension = "html"
        else:
            content = _markdown(title, messages)
            extension = "md"
    if len(content.encode("utf-8")) > MAX_EXPORT_BYTES:
        raise ValueError(
            "This export exceeds the size limit. Use the handoff for a shorter record."
        )
    return SessionExport(f"siwah-{session.id}.{extension}", content, warnings)


def _message(row: dict[str, Any]) -> dict[str, Any]:
    outcomes = row.get("tool_outcomes") or {}
    return {
        "role": row["role"],
        "content": redact_secrets(row.get("content") or ""),
        "created_at": row.get("created_at"),
        "unapplied": row.get("delivery") == "unapplied",
        "attachment_count": len(row.get("attachments") or []),
        "tools": [
            {
                "name": redact_secrets(str(call.get("name") or "")),
                "status": outcomes.get(call.get("id"), {}).get("status", "unknown"),
            }
            for call in row.get("tool_calls") or []
            if isinstance(call, dict)
        ],
    }


def _markdown(title: str, messages: list[dict[str, Any]]) -> str:
    parts = [f"# {title}", "", "Attachments, raw tool data, and reasoning are omitted."]
    for message in messages:
        role = message["role"].capitalize()
        marker = " (unapplied correction)" if message["unapplied"] else ""
        parts += ["", f"## {role}{marker}", "", message["content"]]
        if message["attachment_count"]:
            parts += ["", f"Attachments omitted: {message['attachment_count']}"]
        if message["tools"]:
            tools = ", ".join(f"{tool['name']} ({tool['status']})" for tool in message["tools"])
            parts += ["", f"Tools: {tools}"]
    return "\n".join(parts).rstrip() + "\n"


def _jsonl(session: Session, title: str, messages: list[dict[str, Any]]) -> str:
    lines = [
        json.dumps(
            {
                "type": "session",
                "schema_version": 1,
                "session": {
                    "id": session.id,
                    "title": title,
                    "model": redact_secrets(session.model or "") or None,
                    "mode": session.mode,
                    "created_at": session.created_at,
                    "updated_at": session.updated_at,
                },
            },
            ensure_ascii=False,
        )
    ]
    for message in messages:
        lines.append(json.dumps({"type": "message", **message}, ensure_ascii=False))
    return "\n".join(lines) + "\n"


def _html(title: str, messages: list[dict[str, Any]]) -> str:
    parts = [
        "<!doctype html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{html.escape(title)}</title>",
        "<style>",
        "body{font-family:system-ui,-apple-system,Segoe UI,sans-serif;line-height:1.55;"
        "max-width:860px;margin:2rem auto;padding:0 1rem;color:#1f2328;background:#fff}",
        "h1{font-size:1.5rem}section{border-top:1px solid #d0d7de;padding:1rem 0}",
        ".role{font-weight:600;text-transform:uppercase;font-size:.78rem;letter-spacing:.04em;"
        "color:#57606a}.meta{font-size:.82rem;color:#57606a}.content{white-space:pre-wrap;"
        "overflow-wrap:anywhere}",
        "</style>",
        "</head>",
        "<body>",
        f"<h1>{html.escape(title)}</h1>",
        '<p class="meta">Attachments, raw tool data, and reasoning are omitted.</p>',
    ]
    for message in messages:
        marker = " (unapplied correction)" if message["unapplied"] else ""
        role = html.escape(message["role"].capitalize() + marker)
        parts.append("<section>")
        parts.append(f'<div class="role">{role}</div>')
        if message.get("created_at"):
            parts.append(f'<div class="meta">{html.escape(str(message["created_at"]))}</div>')
        parts.append(f'<div class="content">{html.escape(message["content"])}</div>')
        if message["attachment_count"]:
            parts.append(f'<p class="meta">Attachments omitted: {message["attachment_count"]}</p>')
        if message["tools"]:
            tools = ", ".join(f"{tool['name']} ({tool['status']})" for tool in message["tools"])
            parts.append(f'<p class="meta">Tools: {html.escape(tools)}</p>')
        parts.append("</section>")
    parts += ["</body>", "</html>"]
    return "\n".join(parts) + "\n"


def _handoff(
    store: Store,
    session: Session,
    title: str,
    rows: list[dict[str, Any]],
    messages: list[dict[str, Any]],
) -> str:
    parts = [
        f"# Handoff: {title}",
        "",
        f"Source session: {session.id}",
        f"Status: {session.status}",
    ]
    latest_request = next(
        (
            item["content"]
            for item in reversed(messages)
            if item["role"] == "user" and not item["unapplied"]
        ),
        "",
    )
    parts += ["", "## Most recent request", "", latest_request[:2400] or "No request recorded."]
    summary = session.metadata.get("context_summary")
    if isinstance(summary, str) and summary:
        parts += ["", "## Recorded context summary", "", redact_secrets(summary)[:4500]]
    outcomes = [
        item["content"] for item in messages if item["role"] == "assistant" and item["content"]
    ]
    if outcomes:
        parts += ["", "## Recent assistant notes", ""]
        parts.extend(note[:1600] + "\n" for note in outcomes[-3:])
    paths: dict[str, None] = {}
    workspace = Path(session.cwd)
    for row in rows:
        for diff in row.get("diffs") or []:
            if not diff.get("path"):
                continue
            path = Path(diff["path"])
            if path.is_absolute():
                if not path.is_relative_to(workspace):
                    continue
                path = path.relative_to(workspace)
            if ".." not in path.parts:
                paths[redact_secrets(path.as_posix())] = None
    parts += ["", "## Changed files recorded by tools", ""]
    parts.extend(f"- {path}" for path in list(paths)[-30:])
    if not paths:
        parts.append("No file changes recorded by tools.")
    parts += [
        "",
        "## Latest recorded verification",
        "",
        store.latest_verification(session.id) or "No verifier result recorded.",
    ]
    parts += ["", "## Open tasks", ""]
    raw_todos = session.metadata.get("todos")
    todos = (
        [
            (
                redact_secrets(str(item.get("status", "pending"))),
                redact_secrets(item["content"])[:300],
            )
            for item in raw_todos[:20]
            if isinstance(item, dict)
            and isinstance(item.get("content"), str)
            and item.get("status") != "done"
        ]
        if isinstance(raw_todos, list)
        else []
    )
    parts.extend(f"- [{status}] {content}" for status, content in todos)
    if not todos:
        parts.append("No open tasks recorded.")
    return "\n".join(parts).rstrip() + "\n"


def _patch(session_id: str, changes: ChangeReader, warnings: list[str]) -> str:
    overview = changes(session_id, scope="turn")
    if not overview.get("available"):
        raise ValueError("Patch export requires a recorded turn checkpoint.")
    if overview.get("truncated"):
        warnings.append("The turn contains more files than the patch export can include.")
    patches = []
    for item in overview["files"]:
        detail = changes(
            session_id,
            scope="turn",
            checkpoint_id=overview["base"],
            end_checkpoint_id=overview["end"],
            file_path=item["path"],
        )
        matches = detail["files"]
        if not matches:
            warnings.append("A path is no longer available for export.")
            continue
        patch = matches[0]["patch"]
        if (
            not patch
            or matches[0]["truncated"]
            or "[REDACTED]" in patch
            or redact_secrets(patch) != patch
            or "Binary files " in patch
            or "GIT binary patch" in patch
        ):
            warnings.append(
                f"Omitted unsafe or incomplete patch for {redact_secrets(item['path'])}."
            )
            continue
        patches.append(patch.rstrip("\n") + "\n")
    if not patches:
        raise ValueError("The latest checkpointed turn has no shareable patch.")
    return "".join(patches)

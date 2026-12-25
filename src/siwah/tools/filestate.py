"""Durable-friendly file state tracking for read-before-edit contracts."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ..core.types import Message

UNCHANGED_READ_STUB = "File unchanged since last read; the earlier read result is still current."


def _utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")


def _int_or_none(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def _mtime_ns(path: str) -> int | None:
    try:
        return Path(path).stat().st_mtime_ns
    except OSError:
        return None


@dataclass
class FileState:
    path: str
    sha256: str
    mtime_ns: int | None = None
    size: int = 0
    full_read: bool = False
    offset: int = 1
    limit: int | None = None
    total_lines: int | None = None
    source: str = "read"
    remote: bool = False
    read_tool_call_id: str | None = None
    content_visible: bool = True
    updated_at: str = ""

    def to_metadata(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "sha256": self.sha256,
            "mtime_ns": self.mtime_ns,
            "size": self.size,
            "full_read": self.full_read,
            "offset": self.offset,
            "limit": self.limit,
            "total_lines": self.total_lines,
            "source": self.source,
            "remote": self.remote,
            "read_tool_call_id": self.read_tool_call_id,
            "content_visible": self.content_visible,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_metadata(cls, raw: object) -> FileState:
        if not isinstance(raw, Mapping):
            raise ValueError("File state metadata must be a mapping")
        path = raw.get("path")
        sha256 = raw.get("sha256")
        if not isinstance(path, str) or not isinstance(sha256, str):
            raise ValueError("File state metadata requires string path and sha256")
        size_value = _int_or_none(raw.get("size"))
        offset_value = _int_or_none(raw.get("offset"))
        full_read = raw.get("full_read")
        source = raw.get("source")
        remote = raw.get("remote")
        tool_call_id = raw.get("read_tool_call_id")
        content_visible = raw.get("content_visible")
        updated_at = raw.get("updated_at")
        return cls(
            path=path,
            sha256=sha256,
            mtime_ns=_int_or_none(raw.get("mtime_ns")),
            size=size_value if size_value is not None and size_value >= 0 else 0,
            full_read=full_read if isinstance(full_read, bool) else False,
            offset=offset_value if offset_value is not None and offset_value >= 1 else 1,
            limit=_int_or_none(raw.get("limit")),
            total_lines=_int_or_none(raw.get("total_lines")),
            source=source if isinstance(source, str) and source else "read",
            remote=remote if isinstance(remote, bool) else False,
            read_tool_call_id=tool_call_id if isinstance(tool_call_id, str) else None,
            content_visible=content_visible if isinstance(content_visible, bool) else True,
            updated_at=updated_at if isinstance(updated_at, str) else "",
        )


class FileStateCache:
    MAX_ENTRIES = 200

    def __init__(self) -> None:
        self.entries: dict[str, FileState] = {}

    def get(self, path: str) -> FileState | None:
        return self.entries.get(path)

    @classmethod
    def load(cls, raw: object) -> FileStateCache:
        cache = cls()
        if isinstance(raw, FileStateCache):
            for state in raw.entries.values():
                loaded = FileState.from_metadata(state.to_metadata())
                cache.entries[loaded.path] = loaded
            cache.prune()
            return cache
        if not isinstance(raw, Mapping):
            return cache
        payload: object = raw.get("entries") if "entries" in raw else raw
        if not isinstance(payload, Mapping):
            return cache
        for key, value in payload.items():
            if not isinstance(value, Mapping):
                continue
            entry = dict(value)
            if "path" not in entry and isinstance(key, str):
                entry["path"] = key
            try:
                state = FileState.from_metadata(entry)
            except ValueError:
                continue
            cache.entries[state.path] = state
        cache.prune()
        return cache

    def to_metadata(self) -> dict[str, Any]:
        return {
            "version": 1,
            "entries": {path: state.to_metadata() for path, state in self.entries.items()},
        }

    def record_read(
        self,
        path: str,
        raw: bytes,
        *,
        offset: int,
        limit: int | None,
        total_lines: int,
        tool_call_id: str | None,
        source: str = "read",
        remote: bool = False,
    ) -> FileState:
        full_read = offset == 1 and (limit is None or limit >= total_lines)
        state = FileState(
            path=path,
            sha256=hashlib.sha256(raw).hexdigest(),
            mtime_ns=None if remote else _mtime_ns(path),
            size=len(raw),
            full_read=full_read,
            offset=offset,
            limit=limit,
            total_lines=total_lines,
            source=source,
            remote=remote,
            read_tool_call_id=tool_call_id,
            content_visible=True,
            updated_at=_utc_now(),
        )
        return self._store(state)

    def record_write(
        self,
        path: str,
        content: bytes,
        *,
        source: str = "write",
        tool_call_id: str | None = None,
    ) -> FileState:
        text = content.decode("utf-8", errors="replace")
        state = FileState(
            path=path,
            sha256=hashlib.sha256(content).hexdigest(),
            mtime_ns=_mtime_ns(path),
            size=len(content),
            full_read=True,
            offset=1,
            limit=None,
            total_lines=len(text.splitlines()),
            source=source,
            remote=False,
            read_tool_call_id=tool_call_id,
            content_visible=True,
            updated_at=_utc_now(),
        )
        return self._store(state)

    def mark_not_visible(self, tool_call_id: str) -> bool:
        if not tool_call_id:
            return False
        marked = False
        for state in self.entries.values():
            if state.read_tool_call_id == tool_call_id:
                state.content_visible = False
                marked = True
        return marked

    def merge(self, other: FileStateCache) -> None:
        for state in other.entries.values():
            copy = FileState.from_metadata(state.to_metadata())
            existing = self.entries.get(copy.path)
            if existing is not None and existing.updated_at > copy.updated_at:
                continue
            self.entries[copy.path] = copy
        self.prune()

    def prune(self, max_entries: int = MAX_ENTRIES) -> None:
        limit = max(max_entries, 0)
        excess = len(self.entries) - limit
        if excess <= 0:
            return
        ordered = sorted(
            enumerate(self.entries.items()),
            key=lambda item: (item[1][1].updated_at, item[0]),
        )
        for _, (path, _) in ordered[:excess]:
            del self.entries[path]

    def _store(self, state: FileState) -> FileState:
        self.entries.pop(state.path, None)
        self.entries[state.path] = state
        self.prune()
        return state


def sync_file_read_visibility(messages: Sequence[Message], cache: FileStateCache) -> None:
    """Keep cached read visibility aligned with active, non-stub tool results.

    A state is visible only while its originating read/write tool message is
    still an inline, non-stub message in the active context. Hidden states keep
    their content hash for stale-write protection but lose ``full_read`` so a
    whole-file overwrite requires a fresh full read.
    """

    from ..core.context import is_stub

    visible_ids: set[str] = set()
    for message in messages:
        if getattr(message, "role", None) != "tool":
            continue
        call_id = getattr(message, "tool_call_id", None)
        if not isinstance(call_id, str) or not call_id:
            continue
        if not is_stub(getattr(message, "content", None)):
            visible_ids.add(call_id)
    for state in cache.entries.values():
        visible = bool(state.read_tool_call_id) and state.read_tool_call_id in visible_ids
        state.content_visible = visible
        if not visible:
            state.full_read = False


__all__ = [
    "UNCHANGED_READ_STUB",
    "FileState",
    "FileStateCache",
    "sync_file_read_visibility",
]

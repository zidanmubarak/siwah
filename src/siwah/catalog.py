"""Load and search local or HTTP plugin/skill catalogs."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

MAX_CATALOG_BYTES = 2_000_000


class CatalogError(ValueError):
    """A catalog cannot be loaded or an entry is missing."""


@dataclass(frozen=True)
class CatalogEntry:
    name: str
    source: str
    description: str = ""
    version: str | None = None
    ref: str | None = None
    path: str | None = None
    tags: tuple[str, ...] = ()
    checksum: str | None = None
    homepage: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


def _read_catalog(source: str | Path) -> Any:
    text_source = str(source).strip()
    if not text_source:
        raise CatalogError("catalog source must not be empty")
    if text_source.startswith(("http://", "https://")):
        request = urllib.request.Request(text_source, headers={"User-Agent": "siwah-catalog"})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                data = response.read(MAX_CATALOG_BYTES + 1)
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            raise CatalogError(f"cannot fetch catalog: {exc}") from exc
        if len(data) > MAX_CATALOG_BYTES:
            raise CatalogError(f"catalog exceeds {MAX_CATALOG_BYTES} bytes")
        try:
            return json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise CatalogError(f"invalid catalog JSON: {exc}") from exc
    path = Path(text_source).expanduser()
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise CatalogError(f"cannot read catalog {path}: {exc}") from exc
    if len(data) > MAX_CATALOG_BYTES:
        raise CatalogError(f"catalog exceeds {MAX_CATALOG_BYTES} bytes")
    try:
        return json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CatalogError(f"invalid catalog JSON in {path}: {exc}") from exc


def _optional_str(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _normalize_entry(record: Any, *, kind: str) -> CatalogEntry:
    if not isinstance(record, dict):
        raise CatalogError("catalog entries must be objects")
    name = _optional_str(record.get("name"))
    source = _optional_str(record.get("source"))
    if not name:
        raise CatalogError("catalog entry is missing name")
    if not source:
        raise CatalogError(f"catalog entry {name} is missing source")
    tags_raw = record.get("tags")
    tags = (
        tuple(str(tag).strip() for tag in tags_raw if str(tag).strip())
        if isinstance(tags_raw, list)
        else ()
    )
    known = {
        "name",
        "source",
        "description",
        "version",
        "ref",
        "path",
        "tags",
        "checksum",
        "homepage",
    }
    extra = {key: value for key, value in record.items() if key not in known}
    extra["kind"] = kind
    return CatalogEntry(
        name=name,
        source=source,
        description=str(record.get("description") or "").strip(),
        version=_optional_str(record.get("version")),
        ref=_optional_str(record.get("ref")),
        path=_optional_str(record.get("path")),
        tags=tags,
        checksum=_optional_str(record.get("checksum")),
        homepage=_optional_str(record.get("homepage")),
        extra=extra,
    )


def fetch_catalog(source: str | Path, kind: str) -> list[CatalogEntry]:
    if kind not in {"plugins", "skills"}:
        raise CatalogError(f"unknown catalog kind: {kind}")
    payload = _read_catalog(source)
    records: Any = payload
    if isinstance(payload, dict):
        records = payload.get(kind)
        if records is None:
            records = payload.get("entries")
        if records is None:
            records = payload.get("items")
    if not isinstance(records, list):
        raise CatalogError(f"catalog must contain a '{kind}' list")
    entries: list[CatalogEntry] = []
    seen: set[str] = set()
    for record in records:
        entry = _normalize_entry(record, kind=kind)
        if entry.name in seen:
            raise CatalogError(f"duplicate catalog entry: {entry.name}")
        seen.add(entry.name)
        entries.append(entry)
    return entries


def search_catalog(entries: list[CatalogEntry], query: str = "") -> list[CatalogEntry]:
    terms = [term.casefold() for term in query.split() if term.strip()]
    if not terms:
        return list(entries)

    def score(entry: CatalogEntry) -> tuple[int, str]:
        haystack = " ".join(
            (
                entry.name,
                entry.description,
                entry.source,
                entry.path or "",
                entry.ref or "",
                " ".join(entry.tags),
            )
        ).casefold()
        if not all(term in haystack for term in terms):
            return (-1, entry.name)
        matches = sum(1 for term in terms if term in haystack)
        return (matches, entry.name)

    matches = [entry for entry in entries if score(entry)[0] >= 0]
    return sorted(matches, key=lambda entry: (-score(entry)[0], entry.name.casefold()))


def resolve_entry(entries: list[CatalogEntry], name: str) -> CatalogEntry:
    target = name.strip()
    for entry in entries:
        if entry.name == target:
            return entry
    raise CatalogError(f"catalog entry not found: {name}")


__all__ = [
    "CatalogEntry",
    "CatalogError",
    "MAX_CATALOG_BYTES",
    "fetch_catalog",
    "resolve_entry",
    "search_catalog",
]

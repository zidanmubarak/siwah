"""Structured, hash-stable prompt sections."""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class PromptSection:
    name: str
    content: str
    source: str = "core"
    cache_policy: str = "session"


@dataclass(frozen=True)
class PromptBundle:
    text: str
    sections: tuple[PromptSection, ...]
    hash: str


def bundle_prompt(sections: Iterable[PromptSection]) -> PromptBundle:
    kept = tuple(section for section in sections if section.content.strip())
    text = "\n\n".join(section.content for section in kept)
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return PromptBundle(text=text, sections=kept, hash=digest)


def section_metadata(bundle: PromptBundle) -> list[dict[str, Any]]:
    return [
        {
            "name": section.name,
            "source": section.source,
            "cache_policy": section.cache_policy,
            "chars": len(section.content),
        }
        for section in bundle.sections
    ]

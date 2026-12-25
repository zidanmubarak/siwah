"""Shared compaction orchestration and provider context-length classification."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from ..config import ConfigError
from ..providers.base import ProviderError
from .context import (
    compaction_prompt,
    fallback_summary,
    fit_summary,
    merge_compaction_summary,
    parse_summary_sections,
)
from .task_budget import TaskBudgetExceeded
from .types import Message, StreamOutcome, Usage

FastCompactor = Callable[[list[Message]], Awaitable[StreamOutcome]]

_CONTEXT_LENGTH_CODES = {
    "context_length_exceeded",
    "context_length_error",
    "context_window_exceeded",
    "prompt_too_long",
    "request_too_large",
}
_CONTEXT_LENGTH_MARKERS = (
    "context_length_exceeded",
    "context length exceeded",
    "maximum context length",
    "max context length",
    "exceeds the maximum context",
    "exceeds maximum context",
    "exceeds the context window",
    "context window exceeded",
    "context window is full",
    "prompt is too long",
    "input is too long",
    "input exceeds the context",
    "input exceeds the maximum",
    "exceeds the maximum number of tokens",
    "reduce the length of the messages",
)


@dataclass(frozen=True)
class CompactionResult:
    summary: str
    source: str
    missing_sections: list[str]
    usage: Usage


def is_context_length_error(exc: Exception) -> bool:
    """Return True only for clear provider context-length failures."""

    code = str(getattr(exc, "code", "") or "").strip().casefold()
    if code in _CONTEXT_LENGTH_CODES:
        return True
    message = str(exc).casefold()
    body = getattr(exc, "body", None)
    body_text = body.casefold() if isinstance(body, str) else ""
    haystack = f"{message}\n{body_text}"
    if any(marker in haystack for marker in _CONTEXT_LENGTH_MARKERS):
        return True
    status = getattr(exc, "status", None)
    return status == 413


async def compact_messages(
    *,
    messages: list[Message],
    todo_text: str,
    previous_summary: str,
    working_memory: str,
    max_chars: int,
    working_memory_data: dict[str, Any] | None = None,
    verification_text: str = "",
    fast_stream: FastCompactor | None = None,
) -> CompactionResult:
    """Compact a transcript with a fast model when possible, else deterministically."""

    transcript = [
        message
        for message in messages
        if not (
            message.role == "system" and (message.content or "").startswith("[compacted context]")
        )
    ]
    fallback = fallback_summary(
        transcript,
        todo_text,
        working_memory=working_memory_data,
        verification_text=verification_text,
    )
    candidate = ""
    usage = Usage()
    if fast_stream is not None:
        try:
            outcome = await fast_stream(
                compaction_prompt(
                    transcript,
                    todo_text,
                    previous_summary=previous_summary,
                    working_memory=working_memory,
                )
            )
        except (ConfigError, ProviderError, TaskBudgetExceeded):
            pass
        else:
            usage = outcome.usage
            if outcome.text and outcome.text.strip():
                candidate = outcome.text.strip()
    summary, missing = merge_compaction_summary(candidate, fallback, previous=previous_summary)
    candidate_sections = parse_summary_sections(candidate)
    source = (
        "model"
        if candidate and any(body.strip() for body in candidate_sections.values())
        else "fallback"
    )
    summary = fit_summary(summary, max_chars)
    return CompactionResult(
        summary=summary,
        source=source,
        missing_sections=missing,
        usage=usage,
    )


__all__ = [
    "CompactionResult",
    "FastCompactor",
    "compact_messages",
    "is_context_length_error",
]

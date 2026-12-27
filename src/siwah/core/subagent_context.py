"""Bounded, pairing-safe parent context filtering for forked subagents."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass

from .types import Message, ToolCall

MAX_FORK_MESSAGES = 40
MAX_FORK_CONTEXT_CHARS = 16_000
MAX_FORK_MESSAGE_CHARS = 4_000
MAX_FORK_TOOL_RESULT_CHARS = 2_000
MAX_FORK_TOOL_CALL_CHARS = 2_000
MAX_FORK_TOOL_CALLS = 8
MAX_FORK_GROUP_CHARS = 8_000
_TRUNCATED_MESSAGE = "\n... truncated fork message"
_TRUNCATED_TOOL = "\n... truncated fork tool output"
_OMITTED_ATTACHMENT = "[attachment omitted]"


@dataclass(frozen=True)
class _Group:
    messages: tuple[Message, ...]
    chars: int


def filter_fork_messages(
    messages: Sequence[Message],
    *,
    max_messages: int = MAX_FORK_MESSAGES,
    max_chars: int = MAX_FORK_CONTEXT_CHARS,
) -> list[Message]:
    """Keep the newest complete, bounded parent history for a fork run.

    System messages, reasoning, attachments, provider items, and raw tool
    arguments are removed. Assistant tool calls are kept only with the exact
    matching tool results; incomplete pairs and orphan tool results are
    dropped so the seeded transcript stays protocol-valid. Older groups are
    dropped whole once a bound is reached, and chronological order is kept.
    """

    if max_messages <= 0 or max_chars <= 0:
        return []
    groups: list[_Group] = []
    index = 0
    total = len(messages)
    while index < total:
        message = messages[index]
        if message.role == "system":
            index += 1
            continue
        if message.role == "tool":
            index += 1
            continue
        if message.role == "assistant" and message.tool_calls:
            end = index + 1
            tool_messages: list[Message] = []
            while end < total and messages[end].role == "tool":
                tool_messages.append(messages[end])
                end += 1
            group = _tool_call_group(message, tool_messages)
            if group is not None:
                groups.append(group)
            index = end
            continue
        group = _plain_group(message)
        if group is not None:
            groups.append(group)
        index += 1

    selected: list[_Group] = []
    used_messages = 0
    used_chars = 0
    for group in reversed(groups):
        if used_messages + len(group.messages) > max_messages:
            break
        if used_chars + group.chars > max_chars:
            break
        selected.append(group)
        used_messages += len(group.messages)
        used_chars += group.chars
    selected.reverse()
    return [message for group in selected for message in group.messages]


def _truncate(text: str, limit: int, marker: str) -> str:
    if len(text) <= limit:
        return text
    if limit <= 0:
        return ""
    if len(marker) >= limit:
        return text[:limit]
    return text[: limit - len(marker)] + marker


def _images_placeholder(content: str, attachments: Sequence[object]) -> str:
    cleaned = content.strip()
    if attachments:
        return f"{cleaned}\n{_OMITTED_ATTACHMENT}" if cleaned else _OMITTED_ATTACHMENT
    return cleaned


def _plain_group(message: Message) -> _Group | None:
    content = _truncate(message.content or "", MAX_FORK_MESSAGE_CHARS, _TRUNCATED_MESSAGE)
    if message.role == "user":
        content = _images_placeholder(content, message.attachments)
    else:
        content = content.strip()
    if not content:
        return None
    cleaned = Message(role=message.role, content=content)
    return _Group((cleaned,), len(content))


def _invalid_calls(message: Message, tool_messages: Sequence[Message]) -> bool:
    calls = list(message.tool_calls)
    if not calls or len(calls) > MAX_FORK_TOOL_CALLS:
        return True
    if len(tool_messages) != len(calls):
        return True
    ids: list[str] = []
    for call in calls:
        if not isinstance(call.id, str) or not call.id.strip():
            return True
        if not isinstance(call.name, str) or not call.name.strip():
            return True
        args = call.arguments
        if not isinstance(args, dict):
            return True
        serialized = json.dumps(
            args,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
            default=str,
        )
        if len(serialized) > MAX_FORK_TOOL_CALL_CHARS:
            return True
        ids.append(call.id)
    if len(set(ids)) != len(ids):
        return True
    result_ids: list[str] = []
    for result in tool_messages:
        result_id = result.tool_call_id
        if not isinstance(result_id, str) or not result_id.strip():
            return True
        result_ids.append(result_id)
    return len(set(result_ids)) != len(result_ids) or set(result_ids) != set(ids)


def _estimate_group(messages: Sequence[Message]) -> int:
    total = 0
    for message in messages:
        total += len(message.content or "") + len(message.tool_call_id or "")
        for call in message.tool_calls:
            serialized = json.dumps(
                call.arguments,
                ensure_ascii=False,
                separators=(",", ":"),
                sort_keys=True,
                default=str,
            )
            total += len(call.id) + len(call.name) + len(serialized)
    return total


def _tool_call_group(message: Message, tool_messages: Sequence[Message]) -> _Group | None:
    assistant_content = _truncate(
        message.content or "", MAX_FORK_MESSAGE_CHARS, _TRUNCATED_MESSAGE
    ).strip()
    if _invalid_calls(message, tool_messages):
        if not assistant_content:
            return None
        cleaned = Message(role="assistant", content=assistant_content)
        return _Group((cleaned,), len(assistant_content))

    calls = list(message.tool_calls)
    results_by_id = {result.tool_call_id: result for result in tool_messages}
    truncated_results: dict[str, str] = {}
    for call in calls:
        result = results_by_id[call.id]
        truncated_results[call.id] = _truncate(
            result.content or "", MAX_FORK_TOOL_RESULT_CHARS, _TRUNCATED_TOOL
        )

    def build(active_calls: Sequence[ToolCall]) -> tuple[list[Message], int]:
        builder: list[Message] = []
        if assistant_content or active_calls:
            builder.append(
                Message(
                    role="assistant",
                    content=assistant_content,
                    tool_calls=[
                        ToolCall(
                            id=call.id,
                            name=call.name,
                            arguments=dict(call.arguments),
                            raw_arguments=None,
                            arguments_valid=call.arguments_valid,
                        )
                        for call in active_calls
                    ],
                )
            )
        active_ids = {call.id for call in active_calls}
        for result in tool_messages:
            if result.tool_call_id in active_ids:
                builder.append(
                    Message(
                        role="tool",
                        content=truncated_results[result.tool_call_id],
                        tool_call_id=result.tool_call_id,
                    )
                )
        return builder, _estimate_group(builder)

    active = list(calls)
    built, chars = build(active)
    while chars > MAX_FORK_GROUP_CHARS and active:
        active.pop()
        built, chars = build(active)
    if not built:
        return None
    return _Group(tuple(built), chars)


__all__ = [
    "MAX_FORK_CONTEXT_CHARS",
    "MAX_FORK_GROUP_CHARS",
    "MAX_FORK_MESSAGE_CHARS",
    "MAX_FORK_MESSAGES",
    "MAX_FORK_TOOL_CALLS",
    "MAX_FORK_TOOL_CALL_CHARS",
    "MAX_FORK_TOOL_RESULT_CHARS",
    "filter_fork_messages",
]

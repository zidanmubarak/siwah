"""Reopen a tool result that was pruned or offloaded."""

from __future__ import annotations

from typing import Any

from ..core.context import read_tool_output, tool_output_path
from ..harness.memory import redact_secrets
from ..permissions.policy import PermissionRequest
from .base import (
    MAX_INLINE_TOOL_OUTPUT_CHARS,
    Tool,
    ToolContext,
    ToolResult,
    integer_property,
    object_schema,
    string_property,
)


class ToolOutputTool(Tool):
    name = "tool_output"
    description = (
        "Reopen stored tool output by handle in pages. Use offset and max_chars to "
        "continue through large outputs."
    )
    kind = "read"
    plan_mode = True
    parameters = object_schema(
        {
            "handle": string_property("The tool call id shown in the pruned result or tool card."),
            "offset": integer_property("0-based character offset to start from.", 0),
            "max_chars": integer_property("Maximum characters to return per page (capped).", 20000),
        },
        ["handle"],
    )

    async def run(self, context: ToolContext, **arguments: Any) -> ToolResult:
        handle = str(arguments.get("handle", "")).strip()
        if not handle:
            return ToolResult.failure("handle is required")
        try:
            tool_output_path(context.session_id, handle)
        except ValueError:
            return ToolResult.failure("Invalid tool output handle")
        allowed, reason = await context.authorize(
            PermissionRequest(
                tool=self.name,
                kind="read",
                preview=f"Reopen tool output {handle}",
            )
        )
        if not allowed:
            return ToolResult.failure(reason or "Tool output denied")
        limit = min(max(int(arguments.get("max_chars", 20_000)), 1), MAX_INLINE_TOOL_OUTPUT_CHARS)
        offset = max(int(arguments.get("offset", 0)), 0)
        output: str | None = None
        if context.store is not None:
            record = context.store.get_tool_call(handle)
            if record and record["session_id"] == context.session_id:
                result = record.get("result") or {}
                data = result.get("data") if isinstance(result, dict) else {}
                if isinstance(data, dict) and isinstance(data.get("full_output"), str):
                    output = data["full_output"]
                elif isinstance(result, dict) and isinstance(result.get("output"), str):
                    output = result["output"]
        if output is None:
            output = read_tool_output(context.session_id, handle)
        if output is None:
            return ToolResult.failure(f"No stored output for handle {handle}")
        output = redact_secrets(output)
        total = len(output)
        if offset >= total and total > 0:
            return ToolResult.success(
                f"(offset {offset} is beyond the end of {handle}; total {total} characters)",
                data={
                    "handle": handle,
                    "offset": offset,
                    "total_chars": total,
                    "next_offset": None,
                },
            )
        if total <= limit and offset == 0:
            return ToolResult.success(
                output,
                data={"handle": handle, "offset": 0, "total_chars": total, "next_offset": None},
            )
        page_limit = max(1, limit - 220)
        page = output[offset : offset + page_limit]
        next_offset = offset + len(page)
        details = [f"chars {offset + 1}-{next_offset} of {total}"]
        if next_offset < total:
            details.append(
                f'next: call tool_output(handle="{handle}", offset={next_offset}, max_chars={limit})'
            )
        suffix = "\n... " + "; ".join(details)
        return ToolResult.success(
            f"{page}{suffix}",
            data={
                "handle": handle,
                "offset": offset,
                "total_chars": total,
                "next_offset": next_offset if next_offset < total else None,
                "truncated": next_offset < total,
            },
        )


__all__ = ["ToolOutputTool"]

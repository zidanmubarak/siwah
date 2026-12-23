"""Agent tools backed by installed subprocess/WASM extensions."""

from __future__ import annotations

import copy
import hashlib
import json
from typing import Any

from ..extensions import ExtensionError, call_extension_tool
from ..permissions.policy import PermissionRequest
from .base import Tool, ToolContext, ToolResult


def extension_tool_name(extension: str, tool: str) -> str:
    candidate = f"ext_{extension}_{tool}".replace(".", "_")
    if len(candidate) <= 64:
        return candidate
    digest = hashlib.sha256(candidate.encode("utf-8")).hexdigest()[:8]
    return f"ext_{extension[:20]}_{tool[:28]}_{digest}"[:64]


class ExtensionTool(Tool):
    kind = "network"

    def __init__(
        self,
        name: str,
        extension: str,
        extension_tool: str,
        spec: dict[str, Any],
        *,
        timeout_s: float | None = None,
    ) -> None:
        self.name = name
        self.extension = extension
        self.extension_tool = extension_tool
        self.timeout_s = timeout_s
        self.description = str(
            spec.get("description") or f"Extension tool {extension}/{extension_tool}"
        )
        schema_value = spec.get("inputSchema", spec.get("input_schema"))
        if not isinstance(schema_value, dict):
            schema_value = {"type": "object"}
        schema: dict[str, Any] = copy.deepcopy(schema_value)
        schema["type"] = schema.get("type") or "object"
        if schema["type"] == "object":
            schema["properties"] = schema.get("properties") or {}
            # Extensions may accept free-form objects; providers still require
            # a concrete JSON schema object per tool.
            schema["additionalProperties"] = schema.get("additionalProperties", True)
        self.parameters = schema

    async def run(self, context: ToolContext, **arguments: Any) -> ToolResult:
        preview = f"extension {self.extension}/{self.extension_tool}"
        allowed, reason = await context.authorize(
            PermissionRequest(
                tool=self.name,
                kind="network",
                preview=preview,
                command=f"{self.extension}/{self.extension_tool}",
                patterns=[f"{self.extension}:{self.extension_tool}"],
            )
        )
        if not allowed:
            return ToolResult.failure(reason or "Extension call denied")
        try:
            result = await call_extension_tool(
                self.extension,
                self.extension_tool,
                arguments,
                timeout_s=self.timeout_s,
            )
        except ExtensionError as exc:
            return ToolResult.failure(f"Extension call failed: {exc}")
        output = json.dumps(result, ensure_ascii=False, indent=2)
        return ToolResult.success(
            output,
            data={"extension": self.extension, "tool": self.extension_tool},
        )


__all__ = ["ExtensionTool", "extension_tool_name"]

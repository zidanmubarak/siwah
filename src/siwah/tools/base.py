"""Tool protocol, registry, and permission bridge."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypeGuard

from pydantic import BaseModel, Field

from ..config import AgentConfig
from ..core.questions import AskUser
from ..core.types import MessageAttachment, ToolSpec
from ..permissions.policy import Approval, Approver, PermissionPolicy, PermissionRequest
from ..redaction import redact_data
from ..taint import annotate_untrusted_output
from .filestate import FileStateCache

if TYPE_CHECKING:
    from ..core.checkpoints import CheckpointManager
    from ..core.storage import Store
    from ..core.verify import Verifier, VerifyReport


class ToolResult(BaseModel):
    ok: bool
    output: str
    error: str | None = None
    error_kind: str | None = None
    data: dict[str, Any] | None = None
    # Binary attachments are kept out of model_dump output so tool history
    # and trajectory logs stay small; the loop re-injects them as a user
    # message immediately after the tool result.
    attachments: list[MessageAttachment] = Field(default_factory=list)

    @classmethod
    def success(
        cls,
        output: str,
        data: dict[str, Any] | None = None,
        *,
        attachments: list[MessageAttachment] | None = None,
    ) -> ToolResult:
        return cls(ok=True, output=output, data=data, attachments=attachments or [])

    @classmethod
    def failure(
        cls,
        error: str,
        *,
        error_kind: str | None = None,
        data: dict[str, Any] | None = None,
    ) -> ToolResult:
        return cls(ok=False, output=error, error=error, error_kind=error_kind, data=data)


EventEmitter = Callable[[str, dict[str, Any]], Awaitable[None]]
PermissionResolver = Callable[[PermissionRequest, str], Awaitable[Approval]]


class TodoItem(BaseModel):
    id: str
    content: str
    status: str = "pending"


@dataclass
class ToolContext:
    workspace: Path
    policy: PermissionPolicy
    session_id: str
    agent_config: AgentConfig
    approver: Approver | None = None
    ask_user: AskUser | None = None
    todos: list[TodoItem] = field(default_factory=list)
    read_hashes: dict[str, str] = field(default_factory=dict)
    file_states: FileStateCache = field(default_factory=FileStateCache)
    store: Store | None = None
    tool_call_id: str | None = None
    edit_format: str = "search_replace"
    checkpointer: CheckpointManager | None = None
    verifier: Verifier | None = None
    verify_baseline: VerifyReport | None = None
    verify_report: VerifyReport | None = None
    verify_repair_attempts: int = 0
    verify_failed: bool = False
    memory_writes: int = 0
    context_tokens: int | None = None
    context_percent: float | None = None
    context_window: int | None = None
    allowance: float = 0.0
    tool_names: list[str] = field(default_factory=list)
    step: int = 0
    emit: EventEmitter | None = None
    permission_resolver: PermissionResolver | None = None
    subagent_manager: Any = None
    jobs: Any = None
    hooks: Any = None
    mcp: Any = None
    sandbox: Any = None
    router: Any = None
    web_config: Any = None
    backend: Any = None
    tool_registry: Any = None
    taint_events: list[dict[str, Any]] = field(default_factory=list)

    async def authorize(self, request: PermissionRequest) -> tuple[bool, str | None]:
        decision = self.policy.check(request)
        if decision == "deny":
            return (
                False,
                "Permission denied by policy. Do not retry the same access through another "
                "tool or script. Use an allowed path, an environment variable, or a template "
                "such as .env.example.",
            )
        if decision == "allow":
            return True, None
        if self.approver is None:
            return False, "Permission required but no interactive approver is available"
        approval: Approval = await self.approver(request)
        self.policy.approve(request, approval)
        if approval.decision == "deny":
            return False, approval.reason or "User denied permission"
        return True, None


ConcurrencySafe = bool | Callable[[dict[str, Any]], bool]


class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    kind: str = "read"
    concurrency_safe: ConcurrencySafe = False
    plan_mode: bool = False

    def is_concurrency_safe(self, arguments: dict[str, Any]) -> bool:
        value = self.concurrency_safe
        if callable(value):
            try:
                return bool(value(arguments))
            except Exception:
                return False
        return bool(value)

    def spec(self) -> ToolSpec:
        return ToolSpec(name=self.name, description=self.description, parameters=self.parameters)

    async def run(self, context: ToolContext, **arguments: Any) -> ToolResult:
        raise NotImplementedError


def _child_path(path: str, key: str) -> str:
    return f"{path}.{key}" if path else key


def _index_path(path: str, index: int) -> str:
    return f"{path}[{index}]" if path else f"[{index}]"


def _is_int(value: Any) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> TypeGuard[int | float]:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _describe_type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def _matches_type(value: Any, expected: str) -> bool:
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "null":
        return value is None
    if expected == "integer":
        if _is_int(value):
            return True
        return isinstance(value, float) and value.is_integer()
    if expected == "number":
        return _is_number(value)
    return False


def _json_equal(left: Any, right: Any) -> bool:
    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left == right
    if _is_number(left) and _is_number(right):
        return left == right
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(
            _json_equal(a, b) for a, b in zip(left, right, strict=True)
        )
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(
            _json_equal(left[key], right[key]) for key in left
        )
    return type(left) is type(right) and left == right


def _validate_tool_value(schema: dict[str, Any], value: Any, path: str, errors: list[str]) -> None:
    label = path or "arguments"

    schema_type = schema.get("type")
    if isinstance(schema_type, str):
        expected_types = [schema_type]
    elif isinstance(schema_type, list):
        expected_types = [item for item in schema_type if isinstance(item, str)]
    else:
        expected_types = []
    if expected_types and not any(_matches_type(value, item) for item in expected_types):
        errors.append(
            f"{label}: expected {' or '.join(expected_types)}, got {_describe_type(value)}"
        )

    enum_values = schema.get("enum")
    if isinstance(enum_values, list) and not any(
        _json_equal(value, option) for option in enum_values
    ):
        rendered = ", ".join(repr(option) for option in enum_values[:8])
        suffix = "..." if len(enum_values) > 8 else ""
        errors.append(f"{label}: must be one of {rendered}{suffix}")

    any_of = schema.get("anyOf")
    if isinstance(any_of, list):
        matched = False
        for branch in any_of:
            if not isinstance(branch, dict):
                continue
            branch_errors: list[str] = []
            _validate_tool_value(branch, value, path, branch_errors)
            if not branch_errors:
                matched = True
                break
        if not matched:
            errors.append(f"{label}: does not match any allowed schema")

    if isinstance(value, dict):
        properties = schema.get("properties")
        property_schemas: dict[str, Any] = properties if isinstance(properties, dict) else {}
        required = schema.get("required")
        if isinstance(required, list):
            for required_name in required:
                if isinstance(required_name, str) and required_name not in value:
                    errors.append(f"{_child_path(path, required_name)}: is required")
        additional = schema.get("additionalProperties")
        for key, item in value.items():
            child = _child_path(path, key)
            if key in property_schemas:
                property_schema = property_schemas[key]
                if isinstance(property_schema, dict):
                    _validate_tool_value(property_schema, item, child, errors)
            elif additional is False:
                errors.append(f"{child}: is not an allowed argument")

    if isinstance(value, list):
        min_items = schema.get("minItems")
        if _is_int(min_items) and len(value) < min_items:
            errors.append(f"{label}: must contain at least {min_items} items")
        max_items = schema.get("maxItems")
        if _is_int(max_items) and len(value) > max_items:
            errors.append(f"{label}: must contain at most {max_items} items")
        items_schema = schema.get("items")
        if isinstance(items_schema, dict):
            for index, item in enumerate(value):
                _validate_tool_value(items_schema, item, _index_path(path, index), errors)

    if _is_number(value):
        minimum = schema.get("minimum")
        if _is_number(minimum) and value < minimum:
            errors.append(f"{label}: must be >= {minimum}")
        maximum = schema.get("maximum")
        if _is_number(maximum) and value > maximum:
            errors.append(f"{label}: must be <= {maximum}")


def validate_tool_arguments(schema: dict[str, Any], arguments: dict[str, Any]) -> list[str]:
    """Return field-path errors for JSON-native tool arguments that violate the schema."""
    errors: list[str] = []
    if not isinstance(schema, dict):
        return errors
    _validate_tool_value(schema, arguments, "", errors)
    return errors


class ToolRegistry:
    def __init__(self, tools: list[Tool]) -> None:
        self._tools = {tool.name: tool for tool in tools}

    def specs(self) -> list[ToolSpec]:
        return [tool.spec() for tool in self._tools.values()]

    def register(self, tool: Tool) -> bool:
        if tool.name in self._tools:
            return False
        self._tools[tool.name] = tool
        return True

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def tools(self) -> list[Tool]:
        return list(self._tools.values())

    async def execute(
        self, name: str, context: ToolContext, arguments: dict[str, Any]
    ) -> ToolResult:
        tool = self.get(name)
        if tool is None:
            return ToolResult.failure(f"Unknown tool: {name}")
        errors = validate_tool_arguments(tool.parameters, arguments)
        if errors:
            return ToolResult.failure(
                f"Invalid arguments for {name}: {'; '.join(errors[:5])}",
                error_kind="invalid_arguments",
            )
        try:
            result = await tool.run(context, **arguments)
        except TypeError as exc:
            result = ToolResult.failure(f"Invalid arguments for {name}: {exc}")
        except Exception as exc:  # tools must never crash the loop
            result = ToolResult.failure(f"{name} failed: {exc}")
        result = result.model_copy(update=redact_data(result.model_dump(exclude={"attachments"})))
        annotated, markers = annotate_untrusted_output(result.output, name)
        if markers:
            event = {"source": name, "markers": markers}
            context.taint_events.append(event)
            data = dict(result.data or {})
            data["taint"] = event
            result = result.model_copy(update={"output": annotated, "data": data})
            if context.emit is not None:
                await context.emit("security.taint", event)
        limit = min(context.agent_config.tool_output_limit, MAX_INLINE_TOOL_OUTPUT_CHARS)
        if name != "tool_output" and len(result.output) > limit:
            from ..core.context import write_tool_output

            full = result.output
            handle = context.tool_call_id
            data = dict(result.data or {})
            if handle and context.session_id:
                output_path = write_tool_output(context.session_id, handle, full)
                data["handle"] = handle
                data["full_output"] = full
                data["output_path"] = str(output_path)
                summary = bound_offloaded_preview(full, limit, handle)
            else:
                summary = full[:limit] + f"\n... truncated {len(full) - limit} characters"
            result = result.model_copy(update={"output": summary, "data": data})
        return result


MAX_INLINE_TOOL_OUTPUT_CHARS = 24_000


def bound_offloaded_preview(full: str, limit: int, handle: str) -> str:
    """Return a bounded inline preview that still points at the output handle."""

    if len(full) <= limit:
        return full
    note = f"\n... handle={handle} (call tool_output(handle, offset, max_chars) to reopen)"
    if len(note) >= limit:
        minimal = f" handle={handle}"
        if len(minimal) >= limit:
            return full[:limit]
        return f"{full[: limit - len(minimal)]}{minimal}"
    truncation = f"\n... truncated {len(full)} characters"
    budget = max(1, limit - len(note) - len(truncation))
    preview = f"{full[:budget]}{truncation}{note}"
    return preview[:limit] if len(preview) > limit else preview


def object_schema(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": required or [],
        "additionalProperties": False,
    }


def string_property(description: str, default: str | None = None) -> dict[str, Any]:
    prop: dict[str, Any] = {"type": "string", "description": description}
    if default is not None:
        prop["default"] = default
    return prop


def integer_property(description: str, default: int | None = None) -> dict[str, Any]:
    prop: dict[str, Any] = {"type": "integer", "description": description}
    if default is not None:
        prop["default"] = default
    return prop


def boolean_property(description: str, default: bool = False) -> dict[str, Any]:
    return {"type": "boolean", "description": description, "default": default}


__all__ = [
    "Approval",
    "ConcurrencySafe",
    "Tool",
    "ToolContext",
    "ToolRegistry",
    "ToolResult",
    "TodoItem",
    "boolean_property",
    "integer_property",
    "object_schema",
    "string_property",
    "validate_tool_arguments",
]

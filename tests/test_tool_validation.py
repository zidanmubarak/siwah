"""Tests for central tool argument validation."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from siwah.config import AgentConfig, PermissionsConfig
from siwah.permissions.policy import PermissionPolicy
from siwah.tools.base import (
    Tool,
    ToolContext,
    ToolRegistry,
    ToolResult,
    validate_tool_arguments,
)
from siwah.tools.fs import ReadFileTool
from siwah.tools.runtime import JobsTool, TodoTool


def make_context(workspace: Path) -> ToolContext:
    return ToolContext(
        workspace=workspace,
        policy=PermissionPolicy(workspace, PermissionsConfig(mode="yolo")),
        session_id="ses_validation",
        agent_config=AgentConfig(),
    )


def make_workspace(tmp_path: Path) -> Path:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "README.md").write_text("hello validation\n", encoding="utf-8")
    return workspace


async def test_missing_required_argument_is_invalid_arguments(tmp_path: Path):
    workspace = make_workspace(tmp_path)
    registry = ToolRegistry([ReadFileTool()])

    result = await registry.execute("read_file", make_context(workspace), {})

    assert not result.ok
    assert result.error_kind == "invalid_arguments"
    assert result.error is not None
    assert "path" in result.error


async def test_unknown_argument_rejected_when_additional_properties_false(tmp_path: Path):
    workspace = make_workspace(tmp_path)
    registry = ToolRegistry([ReadFileTool()])

    result = await registry.execute(
        "read_file",
        make_context(workspace),
        {"path": "README.md", "extra": 1},
    )

    assert not result.ok
    assert result.error_kind == "invalid_arguments"
    assert result.error is not None
    assert "extra" in result.error


async def test_wrong_type_and_enum_are_rejected(tmp_path: Path):
    workspace = make_workspace(tmp_path)
    context = make_context(workspace)
    registry = ToolRegistry([TodoTool(), JobsTool()])

    wrong_type = await registry.execute("todo", context, {"items": "bad"})
    assert not wrong_type.ok
    assert wrong_type.error_kind == "invalid_arguments"
    assert wrong_type.error is not None
    assert "items" in wrong_type.error

    bad_enum = await registry.execute("jobs", context, {"action": "explode"})
    assert not bad_enum.ok
    assert bad_enum.error_kind == "invalid_arguments"
    assert bad_enum.error is not None
    assert "action" in bad_enum.error

    nested_enum = await registry.execute(
        "todo",
        context,
        {"items": [{"id": "1", "content": "task", "status": "weird"}]},
    )
    assert not nested_enum.ok
    assert nested_enum.error_kind == "invalid_arguments"
    assert nested_enum.error is not None
    assert "items[0].status" in nested_enum.error


async def test_todo_status_aliases_pass_registry_validation(tmp_path: Path):
    from siwah.tools.runtime import TodoTool

    workspace = make_workspace(tmp_path)
    registry = ToolRegistry([TodoTool()])
    aliases = {
        "active": "in_progress",
        "complete": "done",
        "completed": "done",
        "canceled": "blocked",
        "cancelled": "blocked",
    }
    for index, (alias, canonical) in enumerate(aliases.items()):
        context = make_context(workspace)
        result = await registry.execute(
            "todo",
            context,
            {"items": [{"id": f"task-{index}", "content": "task", "status": alias}]},
        )
        assert result.ok, result.error
        assert len(context.todos) == 1
        assert context.todos[0].status == canonical


async def test_valid_arguments_pass_validation(tmp_path: Path):
    workspace = make_workspace(tmp_path)
    context = make_context(workspace)
    registry = ToolRegistry([ReadFileTool(), TodoTool()])

    read = await registry.execute("read_file", context, {"path": "README.md"})
    assert read.ok, read.error
    assert "hello validation" in read.output

    read_window = await registry.execute(
        "read_file", context, {"path": "README.md", "offset": 1, "limit": 1}
    )
    assert read_window.ok, read_window.error
    assert "hello validation" in read_window.output

    todo = await registry.execute(
        "todo",
        context,
        {"items": [{"id": "1", "content": "task", "status": "pending"}]},
    )
    assert todo.ok, todo.error
    assert "task" in todo.output


def test_validate_tool_arguments_supports_anyof_and_type_list():
    schema = {
        "type": "object",
        "properties": {
            "value": {"anyOf": [{"type": "string"}, {"type": "integer"}]},
            "maybe": {"type": ["string", "null"]},
        },
        "additionalProperties": False,
    }

    assert validate_tool_arguments(schema, {"value": "ok", "maybe": None}) == []
    assert validate_tool_arguments(schema, {"value": 3, "maybe": "set"}) == []

    value_errors = validate_tool_arguments(schema, {"value": 1.5})
    assert len(value_errors) == 1
    assert value_errors[0].startswith("value:")

    maybe_errors = validate_tool_arguments(schema, {"maybe": 3})
    assert len(maybe_errors) == 1
    assert maybe_errors[0].startswith("maybe:")


def test_validate_tool_arguments_reports_nested_paths_and_constraints():
    schema = {
        "type": "object",
        "properties": {
            "name": {"type": "string"},
            "count": {"type": "integer", "minimum": 1, "maximum": 5},
            "ratio": {"type": "number"},
            "flag": {"type": "boolean"},
            "nothing": {"type": "null"},
            "tags": {
                "type": "array",
                "minItems": 1,
                "maxItems": 2,
                "items": {"type": "string"},
            },
            "meta": {
                "type": "object",
                "properties": {"id": {"type": "integer"}},
                "required": ["id"],
                "additionalProperties": False,
            },
        },
        "required": ["name"],
        "additionalProperties": False,
    }

    valid: dict[str, Any] = {
        "name": "sample",
        "count": 3,
        "ratio": 1.5,
        "flag": True,
        "nothing": None,
        "tags": ["one", "two"],
        "meta": {"id": 1},
    }
    assert validate_tool_arguments(schema, valid) == []

    missing = validate_tool_arguments(schema, {"meta": {}})
    assert "name: is required" in missing
    assert "meta.id: is required" in missing

    too_low = validate_tool_arguments(schema, {"name": "sample", "count": 0})
    assert any(error.startswith("count:") for error in too_low)
    too_high = validate_tool_arguments(schema, {"name": "sample", "count": 6})
    assert any(error.startswith("count:") for error in too_high)

    wrong_scalars = validate_tool_arguments(
        schema,
        {"name": "sample", "ratio": True, "flag": 1, "nothing": "none"},
    )
    assert any(error.startswith("ratio:") for error in wrong_scalars)
    assert any(error.startswith("flag:") for error in wrong_scalars)
    assert any(error.startswith("nothing:") for error in wrong_scalars)

    empty_tags = validate_tool_arguments(schema, {"name": "sample", "tags": []})
    assert any(error.startswith("tags:") for error in empty_tags)
    many_tags = validate_tool_arguments(schema, {"name": "sample", "tags": ["one", "two", "three"]})
    assert any(error.startswith("tags:") for error in many_tags)
    bad_item = validate_tool_arguments(schema, {"name": "sample", "tags": ["one", 2]})
    assert any(error.startswith("tags[1]:") for error in bad_item)

    extra = validate_tool_arguments(
        schema,
        {"name": "sample", "meta": {"id": 1, "oops": True}, "unknown": 1},
    )
    assert "meta.oops: is not an allowed argument" in extra
    assert "unknown: is not an allowed argument" in extra


def test_validate_tool_arguments_ignores_unknown_keywords_and_enum_bool_distinction():
    schema = {
        "type": "object",
        "$comment": "unknown keywords are ignored",
        "properties": {
            "code": {"type": "string", "pattern": "^[A-Z]+$", "format": "custom"},
            "choice": {"enum": [1, True, "a"]},
            "extra": {"type": "string"},
        },
        "required": ["code"],
        "additionalProperties": True,
    }

    assert validate_tool_arguments(schema, {"code": "lowercase", "anything": 4}) == []
    assert validate_tool_arguments(schema, {"code": "X", "choice": True}) == []
    assert validate_tool_arguments(schema, {"code": "X", "choice": 1}) == []
    assert validate_tool_arguments(schema, {"code": "X", "choice": 2}) != []
    assert validate_tool_arguments(schema, {"code": "X", "choice": False}) != []


def test_validate_tool_arguments_handles_absent_properties_and_nullable_root():
    assert validate_tool_arguments({"type": "object"}, {"anything": 1}) == []
    assert validate_tool_arguments({"type": "object", "additionalProperties": False}, {}) == []
    errors = validate_tool_arguments({"type": "object", "additionalProperties": False}, {"x": 1})
    assert errors == ["x: is not an allowed argument"]

    root_errors = validate_tool_arguments({"type": ["object", "null"]}, {"x": 1})
    assert root_errors == []


async def test_type_error_fallback_remains(tmp_path: Path):
    class UncheckedTool(Tool):
        name = "unchecked"
        description = "Raise a TypeError from run."
        parameters: dict[str, Any] = {}

        async def run(self, context: ToolContext, **arguments: Any) -> ToolResult:
            raise TypeError("unexpected keyword argument")

    registry = ToolRegistry([UncheckedTool()])
    result = await registry.execute("unchecked", make_context(tmp_path), {"bad": 1})

    assert not result.ok
    assert "Invalid arguments for unchecked" in (result.error or "")

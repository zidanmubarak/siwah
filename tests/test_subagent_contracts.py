"""Phase 2: declarative subagent contracts, context modes, and permission caps."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from siwah.config import Config
from siwah.core.loop.prompting import pinned_system_prompt
from siwah.core.storage import Store
from siwah.core.subagent_context import (
    MAX_FORK_MESSAGE_CHARS,
    MAX_FORK_TOOL_CALL_CHARS,
    MAX_FORK_TOOL_RESULT_CHARS,
    filter_fork_messages,
)
from siwah.core.subagents import (
    MAX_DEFINITION_FILE,
    MAX_DEFINITION_SKILLS,
    MAX_PRELOAD_SKILL_CHARS,
    SubagentDefinitionError,
    SubagentManager,
    SubagentSpec,
    load_subagents,
)
from siwah.core.types import Message, MessageAttachment, ToolCall
from siwah.core.worktrees import SessionWorktree
from siwah.harness.memory import memory_context, quick_note, write_memory
from siwah.harness.prompt import build_prompt_bundle

from .conftest import ScriptedAdapter, make_loop, outcome


async def _emit(_event: str, _data: dict[str, Any]) -> None:
    return None


def _manager(
    config: Config,
    store: Store,
    workspace: Path,
    *,
    adapter: ScriptedAdapter | None = None,
    root: Path | None = None,
) -> tuple[SubagentManager, Any, ScriptedAdapter, Any]:
    adapter = adapter or ScriptedAdapter([], config.providers["mock"])
    loop = make_loop(config, store, adapter)
    parent = store.create_session(cwd=str(workspace), model="mock/model-a", title="Parent session")
    manager = SubagentManager(
        config=config,
        store=store,
        router=loop.router,
        tools=loop.tools.tools(),
        parent_session=parent,
        emit=_emit,
        root=root or workspace / ".missing-global-subagents",
    )
    return manager, loop, adapter, parent


def _message_text(messages: list[Message]) -> str:
    return "\n".join(message.content or "" for message in messages)


def test_filter_fork_messages_keeps_valid_pairs_and_strips_untrusted_extras() -> None:
    messages = [
        Message(role="system", content="SYSTEM-PROMPT-SECRET"),
        Message(role="tool", content="ORPHAN", tool_call_id="orphan"),
        Message(
            role="user",
            content="Inspect README",
            attachments=[MessageAttachment(mime="image/png", data="aGVsbG8=", name="a.png")],
        ),
        Message(
            role="assistant",
            content="Looking",
            reasoning="hidden reasoning",
            provider_items=[{"type": "reasoning", "text": "hidden"}],
            tool_calls=[
                ToolCall(
                    id="c1",
                    name="read_file",
                    arguments={"path": "README.md"},
                    raw_arguments='{ "path": "README.md" }',
                    arguments_valid=False,
                )
            ],
        ),
        Message(role="tool", content="README-BODY", tool_call_id="c1"),
        Message(role="assistant", content="Final answer", reasoning="hidden"),
    ]
    filtered = filter_fork_messages(messages)
    assert [message.role for message in filtered] == ["user", "assistant", "tool", "assistant"]
    user = filtered[0]
    assert user.content == "Inspect README\n[attachment omitted]"
    assert not user.attachments
    call_message = filtered[1]
    assert call_message.content == "Looking"
    assert call_message.reasoning is None
    assert not call_message.provider_items
    assert [call.id for call in call_message.tool_calls] == ["c1"]
    call = call_message.tool_calls[0]
    assert call.arguments == {"path": "README.md"}
    assert call.arguments_valid is False
    assert call.raw_arguments is None
    assert filtered[2].content == "README-BODY"
    assert filtered[2].tool_call_id == "c1"
    final = filtered[3]
    assert final.content == "Final answer"
    assert final.reasoning is None


def test_filter_fork_messages_drops_incomplete_or_invalid_tool_pairs() -> None:
    messages = [
        Message(
            role="assistant",
            tool_calls=[ToolCall(id="c1", name="read_file", arguments={"path": "a"})],
        ),
        Message(role="user", content="No matching tool result"),
        Message(
            role="assistant",
            content="Partial content",
            tool_calls=[
                ToolCall(id="c2", name="read_file", arguments={"path": "a"}),
                ToolCall(id="c3", name="read_file", arguments={"path": "b"}),
            ],
        ),
        Message(role="tool", content="only-one", tool_call_id="c2"),
        Message(
            role="assistant",
            tool_calls=[
                ToolCall(
                    id="big",
                    name="bash",
                    arguments={"command": "x" * (MAX_FORK_TOOL_CALL_CHARS + 10)},
                )
            ],
        ),
        Message(role="tool", content="result", tool_call_id="big"),
        Message(role="assistant", content="   "),
        Message(role="tool", content="orphan", tool_call_id="missing"),
    ]
    filtered = filter_fork_messages(messages)
    assert [message.role for message in filtered] == ["user", "assistant"]
    assert filtered[0].content == "No matching tool result"
    assert filtered[1].content == "Partial content"
    assert filtered[1].tool_calls == []


def test_filter_fork_messages_truncates_huge_messages_and_tool_output() -> None:
    huge_user = "u" * (MAX_FORK_MESSAGE_CHARS + 500)
    huge_tool = "t" * (MAX_FORK_TOOL_RESULT_CHARS + 500)
    messages = [
        Message(role="user", content=huge_user),
        Message(
            role="assistant",
            tool_calls=[ToolCall(id="c1", name="bash", arguments={"command": "ls"})],
        ),
        Message(role="tool", content=huge_tool, tool_call_id="c1"),
        Message(role="assistant", content="a" * (MAX_FORK_MESSAGE_CHARS + 500)),
    ]
    filtered = filter_fork_messages(messages)
    assert len(filtered) == 4
    assert len(filtered[0].content or "") == MAX_FORK_MESSAGE_CHARS
    assert (filtered[0].content or "").endswith("... truncated fork message")
    assert len(filtered[2].content or "") == MAX_FORK_TOOL_RESULT_CHARS
    assert (filtered[2].content or "").endswith("... truncated fork tool output")
    assert len(filtered[3].content or "") == MAX_FORK_MESSAGE_CHARS


def test_filter_fork_messages_newest_groups_respect_budgets_and_order() -> None:
    messages = [Message(role="user", content=f"m{index:03d}" + "x" * 100) for index in range(6)]
    filtered = filter_fork_messages(messages, max_chars=450)
    assert [(message.content or "")[:4] for message in filtered] == [
        "m002",
        "m003",
        "m004",
        "m005",
    ]
    filtered = filter_fork_messages(messages, max_messages=2)
    assert [(message.content or "")[:4] for message in filtered] == ["m004", "m005"]
    assert filter_fork_messages(messages, max_messages=0) == []
    assert filter_fork_messages(messages, max_chars=0) == []
    assert filter_fork_messages([]) == []


def test_filter_fork_messages_drops_oversized_group_whole() -> None:
    messages = [
        Message(role="user", content="older"),
        Message(
            role="assistant",
            tool_calls=[
                ToolCall(id="c1", name="read_file", arguments={"path": "a"}),
                ToolCall(id="c2", name="read_file", arguments={"path": "b"}),
            ],
        ),
        Message(role="tool", content="r" * 400, tool_call_id="c1"),
        Message(role="tool", content="r" * 400, tool_call_id="c2"),
        Message(role="user", content="newest"),
    ]
    filtered = filter_fork_messages(messages, max_chars=500)
    assert [message.content for message in filtered] == ["newest"]


def test_filter_fork_messages_bounds_tool_group_size() -> None:
    calls = [
        ToolCall(id=f"c{index}", name="read_file", arguments={"path": f"{index}"})
        for index in range(5)
    ]
    messages = [
        Message(role="assistant", tool_calls=calls),
        *[Message(role="tool", content="r" * 2000, tool_call_id=call.id) for call in calls],
    ]
    filtered = filter_fork_messages(messages)
    assert [call.id for call in filtered[0].tool_calls] == ["c0", "c1", "c2"]
    assert [message.tool_call_id for message in filtered[1:]] == ["c0", "c1", "c2"]


def test_load_subagents_parses_full_declarative_contract(tmp_path: Path) -> None:
    root = tmp_path / "subagents"
    root.mkdir()
    (root / "analyst.md").write_text(
        "---\n"
        "name: analyst\n"
        'description: "Analyze the repo"\n'
        "when_to_use: Use for read-only analysis\n"
        "role: plan\n"
        "model: mock/model-b\n"
        "tools: read_file, glob, read_file\n"
        "disallowed_tools: glob\n"
        "read_only: true\n"
        "omit_project_instructions: true\n"
        "permission_mode: read\n"
        "skills: demo, demo\n"
        "memory_scope: project\n"
        "isolation: shared\n"
        "background: true\n"
        "max_steps: 12\n"
        "context_mode: fork\n"
        "---\n"
        "Analyze carefully.\n",
        encoding="utf-8",
    )
    spec = load_subagents(root, include_defaults=False)["analyst"]
    assert spec.name == "analyst"
    assert spec.description == "Analyze the repo"
    assert spec.when_to_use == "Use for read-only analysis"
    assert spec.role == "plan"
    assert spec.model == "mock/model-b"
    assert spec.tools == ("read_file", "glob")
    assert spec.disallowed_tools == ("glob",)
    assert spec.read_only is True
    assert spec.omit_project_instructions is True
    assert spec.permission_mode == "read"
    assert spec.skills == ("demo",)
    assert spec.memory_scope == "project"
    assert spec.isolation == "shared"
    assert spec.background is True
    assert spec.max_steps == 12
    assert spec.context_mode == "fork"
    assert spec.body == "Analyze carefully."
    assert spec.allowed_tools({"read_file", "glob", "write_file"}) == {"read_file"}


def test_load_subagents_keeps_legacy_minimal_definitions(tmp_path: Path) -> None:
    root = tmp_path / "subagents"
    root.mkdir()
    (root / "minimal.md").write_text("Just a plain body.\n", encoding="utf-8")
    (root / "described.md").write_text(
        "---\nname: described\nwhen_to_use: Usage hint\n---\nBody.\n", encoding="utf-8"
    )
    (root / "defaults.md").write_text(
        "---\ndescription: Fallback description\n---\nBody.\n", encoding="utf-8"
    )
    specs = load_subagents(root, include_defaults=False)
    assert specs["minimal"].description == "minimal"
    assert specs["minimal"].body == "Just a plain body."
    assert specs["minimal"].context_mode == "fresh"
    assert specs["minimal"].permission_mode is None
    assert specs["described"].description == "Usage hint"
    assert specs["described"].when_to_use == "Usage hint"
    assert specs["defaults"].description == "Fallback description"
    assert specs["defaults"].name == "defaults"


@pytest.mark.parametrize(
    ("content", "match"),
    [
        ("---\nname: bad\nmystery: 1\n---\nBody\n", "unknown field"),
        ("---\nname: bad name!\n---\nBody\n", "name must be"),
        ("---\nname: bad\nrole: admin\n---\nBody\n", "role must be one of"),
        ("---\nname: bad\nmodel: nomodel\n---\nBody\n", "model:"),
        ("---\nname: bad\nread_only: maybe\n---\nBody\n", "read_only must be true or false"),
        ("---\nname: bad\nmax_steps: -1\n---\nBody\n", "max_steps must be a non-negative"),
        ("---\nname: bad\ncontext_mode: parent\n---\nBody\n", "context_mode must be one of"),
        (
            "---\nname: bad\npermission_mode: admin\n---\nBody\n",
            "permission_mode must be one of",
        ),
        ("---\nname: bad\nmemory_scope: team\n---\nBody\n", "memory_scope must be one of"),
        ("---\nname: bad\nisolation: container\n---\nBody\n", "isolation must be one of"),
        (
            "---\nname: bad\nread_only: true\npermission_mode: write\n---\nBody\n",
            "conflicts with read_only: true",
        ),
        (
            "---\nname: bad\nread_only: true\nisolation: worktree\n---\nBody\n",
            "cannot be combined with isolation: worktree",
        ),
        ("---\nname: bad\nskills: Bad_Skill\n---\nBody\n", "skill name must be lowercase"),
        (
            "---\nname: bad\nskills: "
            + ", ".join(f"s{i}" for i in range(MAX_DEFINITION_SKILLS + 1))
            + "\n---\nBody\n",
            r"entries \(max 16\)",
        ),
        ("---\nname: broken\nbody\n", "unterminated frontmatter"),
        ('---\nname: "unterminated\n---\nBody\n', "invalid quoted value"),
        ("---\njusttext\n---\nBody\n", "expected 'key: value' frontmatter"),
        ('---\nname: bad\ndescription: "x" y\n---\nBody\n', "invalid quoted value"),
    ],
)
def test_load_subagents_rejects_invalid_definitions_with_actionable_errors(
    tmp_path: Path, content: str, match: str
) -> None:
    root = tmp_path / "subagents"
    root.mkdir()
    path = root / "bad.md"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(SubagentDefinitionError, match=match) as info:
        load_subagents(root, include_defaults=False)
    assert str(path) in str(info.value)


def test_load_subagents_rejects_oversized_definition_file(tmp_path: Path) -> None:
    root = tmp_path / "subagents"
    root.mkdir()
    path = root / "huge.md"
    path.write_text("---\nname: huge\n---\n" + "x" * MAX_DEFINITION_FILE, encoding="utf-8")
    with pytest.raises(SubagentDefinitionError, match="exceeds 64000 characters"):
        load_subagents(root, include_defaults=False)


@pytest.mark.asyncio
async def test_subagent_manager_collects_definition_errors_and_keeps_valid_specs(
    config: Config, store: Store, sample_repo: Path
) -> None:
    project = sample_repo / ".siwah" / "subagents"
    project.mkdir(parents=True)
    (project / "good.md").write_text(
        "---\nname: good\ndescription: Good specialist\nread_only: true\n"
        "tools: read_file\n---\nLook.\n",
        encoding="utf-8",
    )
    (project / "broken.md").write_text(
        "---\nname: broken\nread_only: maybe\n---\nBody.\n", encoding="utf-8"
    )
    manager, _loop, _adapter, _parent = _manager(config, store, sample_repo)
    assert "good" in manager.specs
    assert "broken" not in manager.specs
    assert len(manager.definition_errors) == 1
    error = manager.definition_errors[0]
    assert "broken.md" in str(error)
    assert "read_only must be true or false" in str(error)
    with pytest.raises(ValueError, match="Unknown subagent: broken"):
        await manager.run("broken", "x")


@pytest.mark.asyncio
async def test_subagent_manager_fork_seeds_filtered_parent_context(
    config: Config, store: Store, sample_repo: Path
) -> None:
    adapter = ScriptedAdapter(
        [outcome(text="fork answer"), outcome(text="fresh answer")],
        config.providers["mock"],
    )
    manager, _loop, adapter, parent = _manager(config, store, sample_repo, adapter=adapter)
    readme = sample_repo / "README.md"
    state_entry = {
        "path": str(readme),
        "sha256": "a" * 64,
        "size": 9,
        "full_read": True,
        "offset": 1,
        "source": "read",
        "updated_at": "2026-01-01T00:00:00+00:00",
    }
    store.update_session(
        parent.id,
        metadata={
            "context_summary": "PARENT-SUMMARY",
            "context_compacted_through": 0,
            "working_memory": {
                "goal": "PARENT-WORKING-GOAL",
                "constraints": ["PARENT-CONSTRAINT"],
            },
            "file_states": {"version": 1, "entries": {state_entry["path"]: state_entry}},
        },
    )
    store.append_message(parent.id, Message(role="user", content="PRIOR-USER-CONTEXT"))
    store.append_message(
        parent.id,
        Message(
            role="assistant",
            content="Checking",
            reasoning="hidden parent reasoning",
            tool_calls=[
                ToolCall(
                    id="prior_call",
                    name="read_file",
                    arguments={"path": "README.md"},
                    raw_arguments='{"path": "README.md"}',
                )
            ],
        ),
    )
    store.append_message(
        parent.id, Message(role="tool", content="PRIOR-TOOL-RESULT", tool_call_id="prior_call")
    )
    store.append_message(parent.id, Message(role="assistant", content="PRIOR-ANSWER"))
    store.append_message(parent.id, Message(role="user", content="PARENT-GOAL-TEXT"))

    fork_result = await manager.run("explore", "FORK-TASK", context_mode="fork")
    assert fork_result.error is None
    assert fork_result.text == "fork answer"
    fork_child = store.get_session(fork_result.session_id)
    assert fork_child is not None
    fork_metadata = fork_child.metadata
    assert fork_metadata["context_mode"] == "fork"
    assert fork_metadata["forked_messages"] == 5
    assert fork_metadata["forked_chars"] > 0
    assert fork_metadata["context_summary"] == "PARENT-SUMMARY"
    assert fork_metadata["context_compacted_through"] == 0
    assert fork_metadata["permission_mode"] == "bash"
    assert fork_metadata["permission_kind"] == "bash"
    working_memory = fork_metadata["working_memory"]
    assert working_memory["goal"] == "PARENT-WORKING-GOAL"
    assert "PARENT-CONSTRAINT" in working_memory["constraints"]
    file_state = fork_metadata["file_states"]["entries"][state_entry["path"]]
    assert file_state["sha256"] == "a" * 64
    assert file_state["size"] == 9

    fork_messages = store.get_messages(fork_child.id)
    assert [message.role for message in fork_messages[:5]] == [
        "user",
        "assistant",
        "tool",
        "assistant",
        "user",
    ]
    assert fork_messages[0].content == "PRIOR-USER-CONTEXT"
    assert fork_messages[1].content == "Checking"
    assert fork_messages[1].tool_calls[0].raw_arguments is None
    assert fork_messages[1].reasoning is None
    assert fork_messages[2].content == "PRIOR-TOOL-RESULT"
    assert fork_messages[3].content == "PRIOR-ANSWER"
    assert fork_messages[4].content == "PARENT-GOAL-TEXT"
    assert fork_messages[5].role == "user"
    assert "Task:\nFORK-TASK" in (fork_messages[5].content or "")
    fork_request_text = _message_text(adapter.requests[0].messages)
    for marker in (
        "PRIOR-USER-CONTEXT",
        "PRIOR-TOOL-RESULT",
        "PRIOR-ANSWER",
        "PARENT-SUMMARY",
        "PARENT-WORKING-GOAL",
        "PARENT-CONSTRAINT",
        "PARENT-GOAL-TEXT",
        "Context mode: fork",
    ):
        assert marker in fork_request_text
    assert "hidden parent reasoning" not in fork_request_text

    fresh_result = await manager.run("explore", "FRESH-TASK")
    assert fresh_result.error is None
    assert fresh_result.text == "fresh answer"
    fresh_child = store.get_session(fresh_result.session_id)
    assert fresh_child is not None
    fresh_metadata = fresh_child.metadata
    assert fresh_metadata["context_mode"] == "fresh"
    assert "context_summary" not in fresh_metadata
    assert "context_compacted_through" not in fresh_metadata
    assert "forked_messages" not in fresh_metadata
    assert "PARENT-WORKING-GOAL" not in json.dumps(fresh_metadata.get("working_memory", {}))
    assert fresh_metadata.get("file_states", {}).get("entries", {}) == {}
    fresh_messages = store.get_messages(fresh_child.id)
    assert [message.role for message in fresh_messages] == ["user", "assistant"]
    assert "Task:\nFRESH-TASK" in (fresh_messages[0].content or "")
    fresh_request_text = _message_text(adapter.requests[1].messages)
    for marker in (
        "PRIOR-USER-CONTEXT",
        "PRIOR-TOOL-RESULT",
        "PRIOR-ANSWER",
        "PARENT-SUMMARY",
        "PARENT-WORKING-GOAL",
        "PARENT-CONSTRAINT",
    ):
        assert marker not in fresh_request_text
    assert "PARENT-GOAL-TEXT" in fresh_request_text
    assert "Context mode: fresh" in fresh_request_text


def test_memory_context_scope_filters_layers(store: Store, tmp_path: Path) -> None:
    workspace = tmp_path / "repo"
    workspace.mkdir()
    write_memory(workspace, target="user", content="USER-MEMORY-FACT")
    write_memory(workspace, target="project", content="PROJECT-MEMORY-FACT")
    quick_note("QUICK-NOTE-FACT")
    all_text = memory_context(workspace)
    assert "## User memory\nUSER-MEMORY-FACT" in all_text
    assert "## Project memory\nPROJECT-MEMORY-FACT" in all_text
    assert "QUICK-NOTE-FACT" in all_text
    assert all_text == memory_context(workspace, scope="all")
    project = memory_context(workspace, scope="project")
    assert "PROJECT-MEMORY-FACT" in project
    assert "USER-MEMORY-FACT" not in project
    assert "QUICK-NOTE-FACT" not in project
    user = memory_context(workspace, scope="user")
    assert "USER-MEMORY-FACT" in user
    assert "QUICK-NOTE-FACT" in user
    assert "PROJECT-MEMORY-FACT" not in user
    assert memory_context(workspace, scope="none") == ""
    assert memory_context(workspace, scope="unknown") == all_text


def test_prompt_bundle_and_pinned_prompt_respect_memory_scope(
    config: Config, store: Store, sample_repo: Path
) -> None:
    write_memory(sample_repo, target="user", content="USER-MEMORY-FACT")
    write_memory(sample_repo, target="project", content="PROJECT-MEMORY-FACT")
    quick_note("QUICK-NOTE-FACT")
    full = build_prompt_bundle(sample_repo).text
    assert "USER-MEMORY-FACT" in full
    assert "PROJECT-MEMORY-FACT" in full
    assert "QUICK-NOTE-FACT" in full
    scoped = build_prompt_bundle(sample_repo, memory_scope="project").text
    assert "PROJECT-MEMORY-FACT" in scoped
    assert "USER-MEMORY-FACT" not in scoped
    assert "QUICK-NOTE-FACT" not in scoped
    none_text = build_prompt_bundle(sample_repo, memory_scope="none").text
    for marker in ("USER-MEMORY-FACT", "PROJECT-MEMORY-FACT", "QUICK-NOTE-FACT"):
        assert marker not in none_text

    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    default_prompt = pinned_system_prompt(store, session, sample_repo, "mock/model-a", None)
    default_key = json.dumps(["mock/model-a", "build", None, False, False])
    stored = store.get_session(session.id)
    assert stored is not None
    assert stored.metadata["pinned_system_prompts"][default_key] == default_prompt
    assert "PROJECT-MEMORY-FACT" in default_prompt

    store.update_session(session.id, metadata={"memory_scope": "project"})
    scoped_prompt = pinned_system_prompt(store, session, sample_repo, "mock/model-a", None)
    scoped_key = json.dumps(["mock/model-a", "build", None, False, False, "project"])
    stored = store.get_session(session.id)
    assert stored is not None
    assert stored.metadata["pinned_system_prompts"][scoped_key] == scoped_prompt
    assert "PROJECT-MEMORY-FACT" in scoped_prompt
    assert "USER-MEMORY-FACT" not in scoped_prompt
    assert "QUICK-NOTE-FACT" not in scoped_prompt


def test_subagent_spec_permission_caps_narrow_without_widening() -> None:
    available = {"read_file", "write_file", "edit_file", "bash", "task"}
    spec = SubagentSpec(
        name="capped",
        description="Capped specialist",
        tools=("read_file", "write_file", "edit_file", "bash", "task"),
        permission_mode="bash",
    )
    assert spec.allowed_tools(available) == {"read_file", "bash"}
    # A requested write cap cannot widen the declarative bash cap.
    assert spec.allowed_tools(available, permission_mode="write") == {"read_file", "bash"}
    assert spec.allowed_tools(available, permission_mode="read") == {"read_file"}
    assert spec.permission_kind(available) == "bash"
    assert spec.permission_kind(available, permission_mode="read") == "read"
    assert spec.effective_permission_mode("write") == "bash"
    assert spec.effective_permission_mode("read") == "read"

    read_only = SubagentSpec(
        name="reader",
        description="Reader",
        tools=("read_file", "write_file", "bash", "task"),
        read_only=True,
    )
    assert read_only.allowed_tools(available, permission_mode="write") == {"read_file"}
    assert read_only.permission_kind(available) == "read"

    disallowed = SubagentSpec(
        name="no_shell",
        description="No shell",
        tools=("read_file", "bash", "write_file"),
        disallowed_tools=("bash", "write_file"),
    )
    assert disallowed.allowed_tools(available) == {"read_file"}
    assert disallowed.permission_kind(available) == "read"


def test_resolve_step_limit_uses_strictest_positive_limit() -> None:
    from siwah.core.subagents import _resolve_step_limit

    assert _resolve_step_limit(0, None) == 0
    assert _resolve_step_limit(None, None) == 0
    assert _resolve_step_limit(5, None) == 5
    assert _resolve_step_limit(0, 3) == 3
    assert _resolve_step_limit(5, 3) == 3
    assert _resolve_step_limit(2, 9) == 2
    assert _resolve_step_limit(0, 0) == 0
    with pytest.raises(ValueError, match="max_steps must be a non-negative integer"):
        _resolve_step_limit(None, -1)
    with pytest.raises(ValueError, match="max_steps must be a non-negative integer"):
        _resolve_step_limit(None, True)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_subagent_manager_rejects_invalid_caps_before_creating_children(
    config: Config, store: Store, sample_repo: Path
) -> None:
    manager, _loop, _adapter, _parent = _manager(config, store, sample_repo)
    before = len(store.list_sessions(limit=100))
    with pytest.raises(ValueError, match="context_mode must be one of"):
        await manager.run("explore", "x", context_mode="parent")
    with pytest.raises(ValueError, match="permission_mode must be one of"):
        await manager.run("explore", "x", permission_mode="admin")
    strict = SubagentSpec(name="strict", description="strict", read_only=True, tools=("read_file",))
    with pytest.raises(ValueError, match="read-only subagent requires permission_mode 'read'"):
        await manager.run("strict", "x", _spec=strict, permission_mode="write")
    with pytest.raises(ValueError, match="cannot widen"):
        await manager.run("explore", "x", allowed_tools=("write_file",))
    negative_steps = SubagentSpec(name="x", description="x", max_steps=-1)
    with pytest.raises(ValueError, match="max_steps must be a non-negative integer"):
        await manager.run("x", "x", _spec=negative_steps)
    bad_context = SubagentSpec(name="x", description="x", context_mode="parent")
    with pytest.raises(ValueError, match="context_mode must be one of"):
        await manager.run("x", "x", _spec=bad_context)
    bad_permission = SubagentSpec(name="x", description="x", permission_mode="admin")
    with pytest.raises(ValueError, match="permission_mode must be one of"):
        await manager.run("x", "x", _spec=bad_permission)
    bad_memory = SubagentSpec(name="x", description="x", memory_scope="team")
    with pytest.raises(ValueError, match="memory_scope must be one of"):
        await manager.run("x", "x", _spec=bad_memory)
    bad_skills = SubagentSpec(name="x", description="x", skills=("Bad_Skill",))
    with pytest.raises(ValueError, match="invalid subagent skill"):
        await manager.run("x", "x", _spec=bad_skills)
    read_only_worktree = SubagentSpec(
        name="wt",
        description="wt",
        read_only=True,
        isolation="worktree",
        tools=("read_file",),
    )
    with pytest.raises(ValueError, match="cannot use worktree isolation"):
        await manager.run("wt", "x", _spec=read_only_worktree)
    write_worktree = SubagentSpec(
        name="wt2",
        description="wt2",
        isolation="worktree",
        tools=("read_file", "write_file"),
    )
    with pytest.raises(ValueError, match="cannot use worktree isolation"):
        await manager.run("wt2", "x", _spec=write_worktree, permission_mode="read")
    assert len(store.list_sessions(limit=100)) == before


@pytest.mark.asyncio
async def test_subagent_manager_narrows_tools_and_records_permission_caps(
    config: Config, store: Store, sample_repo: Path
) -> None:
    adapter = ScriptedAdapter(
        [outcome(text="capped result"), outcome(text="read capped result")],
        config.providers["mock"],
    )
    manager, _loop, adapter, parent = _manager(config, store, sample_repo, adapter=adapter)
    result = await manager.run(
        "general",
        "run capped",
        permission_mode="bash",
        allowed_tools=("read_file", "bash"),
    )
    assert result.error is None
    assert result.text == "capped result"
    child = store.get_session(result.session_id)
    assert child is not None
    assert child.metadata["permission_mode"] == "bash"
    assert child.metadata["permission_kind"] == "bash"
    assert child.metadata["allowed_tools"] == ["bash", "read_file"]
    assert child.metadata["parent_session_id"] == parent.id
    assert {spec.name for spec in adapter.requests[0].tools} == {"bash", "read_file"}

    read_result = await manager.run(
        "general", "run read capped", permission_mode="read", allowed_tools=("read_file",)
    )
    assert read_result.error is None
    assert read_result.text == "read capped result"
    read_child = store.get_session(read_result.session_id)
    assert read_child is not None
    assert read_child.metadata["permission_mode"] == "read"
    assert read_child.metadata["permission_kind"] == "read"
    assert read_child.metadata["allowed_tools"] == ["read_file"]
    assert {spec.name for spec in adapter.requests[1].tools} == {"read_file"}


@pytest.mark.asyncio
async def test_subagent_manager_preloads_bounded_skills_into_child_prompt(
    config: Config, store: Store, sample_repo: Path
) -> None:
    skills = sample_repo / ".siwah" / "skills"
    (skills / "demo").mkdir(parents=True)
    (skills / "demo" / "SKILL.md").write_text(
        "---\nname: demo\ndescription: Demo skill\n---\nDEMO_SKILL_BODY\n",
        encoding="utf-8",
    )
    bulk = "B" * (MAX_PRELOAD_SKILL_CHARS + 1000)
    (skills / "big").mkdir(parents=True)
    (skills / "big" / "SKILL.md").write_text(
        f"---\nname: big\ndescription: Big skill\n---\n{bulk}\n",
        encoding="utf-8",
    )
    definitions = sample_repo / ".siwah" / "subagents"
    definitions.mkdir(parents=True)
    (definitions / "skilled.md").write_text(
        "---\nname: skilled\ndescription: Skill user\nread_only: true\n"
        "tools: read_file, write_file, bash\n"
        "skills: demo, big, missing-skill\n---\nUse the skills.\n",
        encoding="utf-8",
    )
    adapter = ScriptedAdapter([outcome(text="skill done")], config.providers["mock"])
    manager, _loop, adapter, _parent = _manager(config, store, sample_repo, adapter=adapter)
    result = await manager.run("skilled", "apply skills")
    assert result.error is None
    assert result.text == "skill done"
    child = store.get_session(result.session_id)
    assert child is not None
    assert child.metadata["skills"] == ["demo", "big", "missing-skill"]
    request = adapter.requests[0]
    prompt = _message_text([message for message in request.messages if message.role == "user"])
    assert "## Preloaded skills" in prompt
    assert "### demo" in prompt
    assert "DEMO_SKILL_BODY" in prompt
    assert "### big" in prompt
    assert "... skill content truncated" in prompt
    assert bulk not in prompt
    assert "### missing-skill" in prompt
    assert "(unavailable in this workspace)" in prompt
    assert {spec.name for spec in request.tools} == {"read_file"}


@pytest.mark.asyncio
async def test_subagent_memory_scope_limits_system_prompt_memory(
    config: Config, store: Store, sample_repo: Path
) -> None:
    write_memory(sample_repo, target="user", content="USER-MEMORY-FACT")
    write_memory(sample_repo, target="project", content="PROJECT-MEMORY-FACT")
    quick_note("QUICK-NOTE-FACT")
    definitions = sample_repo / ".siwah" / "subagents"
    definitions.mkdir(parents=True)
    (definitions / "project-mind.md").write_text(
        "---\nname: project-mind\ndescription: Project memory reader\nread_only: true\n"
        "tools: read_file\nmemory_scope: project\n---\nUse project memory.\n",
        encoding="utf-8",
    )
    adapter = ScriptedAdapter([outcome(text="scoped done")], config.providers["mock"])
    manager, _loop, adapter, _parent = _manager(config, store, sample_repo, adapter=adapter)
    result = await manager.run("project-mind", "inspect")
    assert result.error is None
    assert result.text == "scoped done"
    child = store.get_session(result.session_id)
    assert child is not None
    assert child.metadata["memory_scope"] == "project"
    system = adapter.requests[0].messages[0]
    assert system.role == "system"
    assert "PROJECT-MEMORY-FACT" in (system.content or "")
    assert "USER-MEMORY-FACT" not in (system.content or "")
    assert "QUICK-NOTE-FACT" not in (system.content or "")


@pytest.mark.asyncio
async def test_subagent_manager_worktree_isolation_uses_fresh_workspace(
    config: Config, store: Store, tmp_path: Path
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    for args in (
        ("init", "-q"),
        ("config", "user.email", "test@example.com"),
        ("config", "user.name", "Test"),
    ):
        subprocess.run(["git", *args], cwd=repo, check=True)
    (repo / "app.py").write_text("value = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "app.py"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "initial"], cwd=repo, check=True)
    definitions = repo / ".siwah" / "subagents"
    definitions.mkdir(parents=True)
    (definitions / "isolated.md").write_text(
        "---\nname: isolated\ndescription: Isolated implementer\n"
        "tools: read_file, write_file, bash\nisolation: worktree\n---\n"
        "Edit inside the isolated worktree.\n",
        encoding="utf-8",
    )
    adapter = ScriptedAdapter([outcome(text="isolated answer")], config.providers["mock"])
    manager, _loop, adapter, parent = _manager(config, store, repo, adapter=adapter)
    state_entry = {
        "path": str(repo / "app.py"),
        "sha256": "b" * 64,
        "size": 11,
        "full_read": True,
        "updated_at": "2026-01-01T00:00:00+00:00",
    }
    store.update_session(
        parent.id,
        metadata={
            "context_summary": "PARENT-SUMMARY",
            "context_compacted_through": 0,
            "working_memory": {"goal": "PARENT-GOAL"},
            "file_states": {"version": 1, "entries": {state_entry["path"]: state_entry}},
        },
    )
    store.append_message(parent.id, Message(role="user", content="PARENT-USER-TEXT"))
    result = await manager.run("isolated", "edit app.py", context_mode="fork")
    child = store.get_session(result.session_id)
    worktree_path = child.metadata.get("worktree_path") if child is not None else None
    try:
        assert result.error is None
        assert result.text == "isolated answer"
        assert child is not None
        metadata = child.metadata
        assert worktree_path is not None
        assert worktree_path != str(repo)
        assert Path(worktree_path).is_dir()
        assert Path(child.cwd) == Path(worktree_path)
        assert metadata["worktree_branch"] == "siwah/subagent-isolated"
        assert metadata["worktree_of"] == str(repo)
        assert metadata["context_mode"] == "fork"
        assert metadata["forked_messages"] == 1
        assert metadata["context_summary"] == "PARENT-SUMMARY"
        assert metadata["working_memory"]["goal"] == "PARENT-GOAL"
        # Read state is bound to the parent workspace and must not leak into a worktree.
        assert metadata.get("file_states", {}).get("entries", {}) == {}
        prompt = _message_text(
            [message for message in adapter.requests[0].messages if message.role == "user"]
        )
        assert f"Workspace: {worktree_path}" in prompt
        assert "Context mode: fork" in prompt
        assert "Task:\nedit app.py" in prompt
        assert "PARENT-USER-TEXT" in _message_text(adapter.requests[0].messages)
    finally:
        if worktree_path and Path(worktree_path).exists():
            SessionWorktree(
                repo=repo,
                path=Path(worktree_path),
                branch="siwah/subagent-isolated",
                base_commit="",
            ).remove(force=True)

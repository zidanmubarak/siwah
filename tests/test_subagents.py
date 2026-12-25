from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from siwah.config import AgentConfig, Config, PermissionRule, PermissionsConfig
from siwah.core.storage import Session, Store
from siwah.core.subagents import (
    DEFAULT_SUBAGENTS,
    SubagentManager,
    SubagentResult,
    load_subagents,
)
from siwah.harness.prompt import build_prompt_bundle
from siwah.permissions.policy import Approval, PermissionPolicy, PermissionRequest
from siwah.tools.base import ToolContext
from siwah.tools.runtime import default_tools
from siwah.tools.task import TaskTool

from .conftest import ScriptedAdapter, make_loop, outcome, tool_call


def _context(tmp_path: Path, manager: Any, *, approver: Any | None = None) -> ToolContext:
    rules = [PermissionRule(tool="task", decision="ask")] if approver is not None else []
    return ToolContext(
        workspace=tmp_path,
        policy=PermissionPolicy(tmp_path, PermissionsConfig(rules=rules)),
        session_id="ses_parent",
        agent_config=AgentConfig(),
        approver=approver,
        subagent_manager=manager,
    )


def test_custom_subagent_loader_and_read_only_filter(tmp_path: Path):
    root = tmp_path / "subagents"
    root.mkdir()
    (root / "reviewer.md").write_text(
        "---\nname: reviewer\ndescription: Review changes\nread_only: true\n"
        "tools: read_file, write_file, task\n---\nReview carefully.\n",
        encoding="utf-8",
    )
    specs = load_subagents(root)
    spec = specs["reviewer"]
    assert spec.read_only
    assert spec.allowed_tools({"read_file", "write_file", "task"}) == {"read_file"}


def test_subagent_specs_reload_after_file_created(config: Config, store: Store, sample_repo: Path):
    loop = make_loop(config, store, ScriptedAdapter([], config.providers["mock"]))
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")

    async def emit(_event_type: str, _data: dict) -> None:
        return None

    root = sample_repo / "global-subagents"
    root.mkdir()
    manager = SubagentManager(
        config=config,
        store=store,
        router=loop.router,
        tools=[],
        parent_session=session,
        emit=emit,
        root=root,
    )
    (root / "bx-explorer.md").write_text(
        "---\nname: bx-explorer\ndescription: Explore code without edits\n"
        "read_only: true\n---\nReport with EXPLORER-OK.\n",
        encoding="utf-8",
    )
    manager.reload_specs()
    assert "bx-explorer" in manager.specs
    assert manager.specs["bx-explorer"].read_only


@pytest.mark.asyncio
async def test_task_tool_returns_isolated_child_result(tmp_path: Path):
    class FakeManager:
        async def run(self, name: str, prompt: str, *, description: str = "", **_: Any):
            return SubagentResult(
                name=name,
                text=f"found: {prompt}",
                session_id="ses_child",
                usage=None,
            )

    tool = TaskTool()
    result = await tool.run(
        _context(tmp_path, FakeManager()),
        subagent_type="explore",
        prompt="inspect the repo",
    )
    assert result.ok
    assert "found: inspect the repo" in result.output
    assert result.data is not None and result.data["session_id"] == "ses_child"


@pytest.mark.asyncio
@pytest.mark.parametrize(("configured_limit", "requested_limit"), [(0, 1), (3, 1), (3, 0)])
async def test_agent_loop_runs_a_child_session(
    config, store: Store, sample_repo: Path, configured_limit: int, requested_limit: int
):
    config = config.model_copy(
        update={"subagents": config.subagents.model_copy(update={"max_steps": configured_limit})}
    )
    adapter = ScriptedAdapter(
        [
            outcome(
                tool_calls=[
                    tool_call(
                        "task",
                        {
                            "subagent_type": "explore",
                            "prompt": "inspect README",
                            "description": "readme",
                            "max_steps": requested_limit,
                        },
                    )
                ]
            ),
            outcome(tool_calls=[tool_call("read_file", {"path": "README.md"})]),
            outcome(text="child found the README"),
            outcome(text="parent done"),
        ],
        config.providers["mock"],
    )
    loop = make_loop(config, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")

    events: list[tuple[str, dict[str, Any]]] = []

    async def emit(event: str, data: dict) -> None:
        events.append((event, data))

    result = await loop.run(session, "delegate the inspection", emit=emit, max_steps=5)

    assert result.text == "parent done"
    children = [
        item
        for item in store.list_sessions(limit=10)
        if item.metadata.get("parent_session_id") == session.id
    ]
    assert len(children) == 1
    assert children[0].metadata["subagent"] == "explore"
    assert children[0].metadata["depth"] == 1
    parent_call = store.get_tool_calls(session.id)[0]["id"]
    assert children[0].metadata["parent_tool_call_id"] == parent_call
    child_events = [(name, data) for name, data in events if name.startswith("subagent.")]
    assert child_events[0][0] == "subagent.start"
    assert all(
        data["task_call_id"] == parent_call and data["session_id"] == children[0].id
        for _name, data in child_events
    )
    assert any(
        name == "subagent.event"
        and data["event"] == "message.start"
        and data["data"]["role"] == "assistant"
        for name, data in child_events
    )
    assert child_events[-1][0] == "subagent.end"
    assert child_events[-1][1]["status"] == "completed"
    parent_results = [
        message.content for message in adapter.requests[-1].messages if message.role == "tool"
    ]
    assert parent_results == ["child found the README"]


async def test_aborting_parent_reports_cancelled_child(config, store: Store, sample_repo: Path):
    class BlockingAdapter(ScriptedAdapter):
        async def stream_chat(self, request, *, session_id, emit):
            if self.requests:
                child_started.set()
                await asyncio.Future()
            return await super().stream_chat(request, session_id=session_id, emit=emit)

    child_started = asyncio.Event()
    adapter = BlockingAdapter(
        [outcome(tool_calls=[tool_call("task", {"subagent_type": "explore", "prompt": "wait"})])],
        config.providers["mock"],
    )
    loop = make_loop(config, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    events: list[tuple[str, dict[str, Any]]] = []

    async def emit(event: str, data: dict) -> None:
        events.append((event, data))

    task = asyncio.create_task(loop.run(session, "delegate", emit=emit, max_steps=5))
    try:
        await asyncio.wait_for(child_started.wait(), timeout=3)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    child_end = next(data for name, data in events if name == "subagent.end")
    assert child_end["status"] == "cancelled"
    child = store.get_session(child_end["session_id"])
    assert child is not None and child.status == "idle"
    assert len(adapter.requests) == 1


def test_subagent_manager_specs_include_defaults(tmp_path: Path):
    async def emit(_event: str, _data: dict) -> None:
        return None

    store = Store(tmp_path / "state.db")
    manager = SubagentManager(
        config=Config(),
        store=store,
        router=object(),  # type: ignore[arg-type]
        tools=[],
        parent_session=Session(id="ses", cwd=str(tmp_path), created_at="now", updated_at="now"),
        emit=emit,
        root=tmp_path / "empty",
    )
    assert {"explore", "general", "review"} <= set(manager.specs)
    store.close()


def test_builtin_agents_include_verification_specialist(store: Store):
    specs = load_subagents()
    assert {"explore", "plan", "review", "verification", "general"} <= set(specs)
    assert specs["explore"].read_only
    assert specs["explore"].role == "plan"
    assert specs["explore"].omit_project_instructions is True
    assert specs["plan"].read_only
    assert specs["plan"].role == "plan"
    assert specs["review"].read_only

    verification = specs["verification"]
    assert verification.read_only is False
    available = {tool.name for tool in default_tools()}
    allowed = verification.allowed_tools(available)
    assert {"bash", "verify", "read_file"} <= allowed
    assert not allowed & {
        "write_file",
        "edit_file",
        "edit_notebook",
        "team",
        "memory_write",
        "skill_manage",
        "task",
    }
    assert verification.permission_kind(available) == "bash"
    assert specs["explore"].permission_kind(available) == "read"
    assert specs["plan"].permission_kind(available) == "read"
    assert specs["review"].permission_kind(available) == "read"
    assert specs["general"].permission_kind(available) == "write"
    body = verification.body.lower()
    assert "adversarial" in body and "temporary" in body
    assert "VERDICT: PASS" in verification.body
    assert "VERDICT: FAIL" in verification.body
    assert "VERDICT: PARTIAL" in verification.body


def test_read_only_specs_keep_strict_tools_and_never_gain_shell(tmp_path: Path):
    root = tmp_path / "subagents"
    root.mkdir()
    (root / "strict.md").write_text(
        "---\nname: strict\ndescription: Strict read-only specialist\nread_only: true\n"
        "tools: read_file,write_file,bash,verify,task\n---\nRead only.\n",
        encoding="utf-8",
    )
    spec = load_subagents(root)["strict"]
    available = {"read_file", "write_file", "bash", "verify", "task"}
    assert spec.allowed_tools(available) == {"read_file"}
    assert spec.permission_kind(available) == "read"
    assert spec.allowed_tools(available | {"edit_file"}) == {"read_file"}


@pytest.mark.asyncio
async def test_frontmatter_disallowed_and_omit_flags(
    tmp_path: Path, config: Config, store: Store, sample_repo: Path
):
    root = tmp_path / "subagents"
    root.mkdir()
    (root / "quiet.md").write_text(
        "---\nname: quiet\ndescription: Quiet investigator\n"
        "tools: read_file, glob, grep, write_file\n"
        "disallowed_tools: glob, task\n"
        "omit_project_instructions: true\n---\nInspect quietly.\n",
        encoding="utf-8",
    )
    spec = load_subagents(root, include_defaults=False)["quiet"]
    assert spec.disallowed_tools == ("glob", "task")
    assert spec.omit_project_instructions is True
    available = {"read_file", "glob", "grep", "write_file", "task"}
    assert spec.allowed_tools(available) == {"read_file", "grep", "write_file"}

    (sample_repo / "AGENTS.md").write_text("PROJECT-INSTRUCTION-MARKER\n", encoding="utf-8")
    assert "PROJECT-INSTRUCTION-MARKER" in build_prompt_bundle(sample_repo).text
    omitted = build_prompt_bundle(sample_repo, omit_project_instructions=True).text
    assert "PROJECT-INSTRUCTION-MARKER" not in omitted

    adapter = ScriptedAdapter([outcome(text="child done")], config.providers["mock"])
    loop = make_loop(config, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")

    async def emit(_event: str, _data: dict) -> None:
        return None

    manager = SubagentManager(
        config=config,
        store=store,
        router=loop.router,
        tools=loop.tools.tools(),
        parent_session=session,
        emit=emit,
        root=root,
    )
    result = await manager.run("quiet", "inspect the project")
    child = store.get_session(result.session_id)
    assert child is not None
    assert child.metadata["subagent"] == "quiet"
    assert child.metadata["omit_project_instructions"] is True
    system = adapter.requests[0].messages[0]
    assert system.role == "system"
    assert "PROJECT-INSTRUCTION-MARKER" not in (system.content or "")
    await loop.close_jobs()


@pytest.mark.asyncio
async def test_task_tool_authorization_kind_reflects_capability(tmp_path: Path):
    specs = {spec.name: spec for spec in DEFAULT_SUBAGENTS}

    class FakeManager:
        def __init__(self) -> None:
            self.specs = specs
            self.tools = default_tools()
            self.launched: list[str] = []

        def reload_specs(self) -> None:
            return None

        async def run(self, name: str, prompt: str, *, description: str = "", **_: Any):
            self.launched.append(name)
            return SubagentResult(name, f"done {name}", "ses_child", None)

    manager = FakeManager()
    requested: list[PermissionRequest] = []

    async def approve(request: PermissionRequest) -> Approval:
        requested.append(request)
        return Approval(decision="once")

    tool = TaskTool()
    for name, expected_kind in (
        ("verification", "bash"),
        ("general", "write"),
        ("explore", "read"),
    ):
        before = len(requested)
        result = await tool.run(
            _context(tmp_path, manager, approver=approve),
            subagent_type=name,
            prompt=f"run {name}",
            description=f"{name} task",
        )
        assert result.ok
        assert len(requested) == before + 1
        request = requested[-1]
        assert request.kind == expected_kind
        assert name in request.preview and f"{name} task" in request.preview
    assert manager.launched == ["verification", "general", "explore"]


@pytest.mark.asyncio
async def test_background_handoff_keeps_structured_fields(
    tmp_path: Path, config: Config, store: Store, sample_repo: Path
):
    adapter = ScriptedAdapter([outcome(text="child background result")], config.providers["mock"])
    loop = make_loop(config, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    delivered: asyncio.Queue[Any] = asyncio.Queue()

    async def emit(_event: str, _data: dict) -> None:
        return None

    async def sink(result: Any) -> None:
        await delivered.put(result)

    manager = SubagentManager(
        config=config,
        store=store,
        router=loop.router,
        tools=loop.tools.tools(),
        parent_session=session,
        emit=emit,
        background_sink=sink,
    )
    context = _context(tmp_path, manager)
    context.session_id = session.id
    result = await TaskTool().run(
        context,
        subagent_type="explore",
        prompt="inspect README",
        description="background README",
        background=True,
    )
    assert result.ok
    data = result.data or {}
    for field in ("subagent", "session_id", "allowance", "error", "background", "writable"):
        assert field in data
    assert data["subagent"] == "explore"
    assert data["session_id"]
    assert data["allowance"] == 0.0
    assert data["error"] is None
    assert data["background"] is True
    assert data["writable"] is False

    background = await asyncio.wait_for(delivered.get(), timeout=5)
    assert background.kind == "subagent"
    assert background.actor_id == data["session_id"]
    assert background.status == "completed"
    assert background.text == "child background result"
    await loop.close_jobs()

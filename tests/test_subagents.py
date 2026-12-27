from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from siwah.auth import AuthStore
from siwah.config import AgentConfig, Config, PermissionRule, PermissionsConfig, VerifyConfig
from siwah.core.storage import Session, Store
from siwah.core.subagents import (
    DEFAULT_SUBAGENTS,
    MUTATING_TOOLS,
    SHELL_TOOLS,
    SubagentManager,
    SubagentResult,
    SubagentSpec,
    load_subagents,
)
from siwah.harness.prompt import build_prompt_bundle
from siwah.permissions.policy import Approval, PermissionPolicy, PermissionRequest
from siwah.providers.registry import ProviderRegistry
from siwah.server.runtime import DaemonRuntime
from siwah.tools.base import Tool, ToolContext, ToolResult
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


def _approve_all():
    async def approve(_request: PermissionRequest, _request_id: str) -> Approval:
        return Approval(decision="once")

    return approve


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

    result = await loop.run(
        session,
        "delegate the inspection",
        emit=emit,
        max_steps=5,
        permission_resolver=_approve_all(),
    )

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
    child_request = adapter.requests[1]
    child_prompt = "\n".join(
        message.content or "" for message in child_request.messages if message.role == "user"
    )
    assert "about 600 words unless the task" in child_prompt
    parent_results = [
        message.content for message in adapter.requests[-1].messages if message.role == "tool"
    ]
    assert parent_results == ["child found the README"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("report", "expected_len", "truncated"),
    [("x" * 120, 50, True), ("short report", 12, False)],
)
async def test_subagent_end_bounds_report_text(
    config,
    store: Store,
    sample_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    report: str,
    expected_len: int,
    truncated: bool,
):
    import siwah.core.subagents as subagents

    monkeypatch.setattr(subagents, "REPORT_TEXT_LIMIT", 50)
    adapter = ScriptedAdapter(
        [
            outcome(
                tool_calls=[
                    tool_call(
                        "task",
                        {"subagent_type": "explore", "prompt": "inspect README"},
                    )
                ]
            ),
            outcome(text=report),
            outcome(text="parent done"),
        ],
        config.providers["mock"],
    )
    loop = make_loop(config, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    events: list[tuple[str, dict[str, Any]]] = []

    async def emit(event: str, data: dict) -> None:
        events.append((event, data))

    result = await loop.run(
        session,
        "delegate",
        emit=emit,
        max_steps=5,
        permission_resolver=_approve_all(),
    )
    assert result.text == "parent done"
    end = next(data for name, data in events if name == "subagent.end")
    assert len(end["text"]) == expected_len
    assert end["text_truncated"] is truncated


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

    task = asyncio.create_task(
        loop.run(
            session,
            "delegate",
            emit=emit,
            max_steps=5,
            permission_resolver=_approve_all(),
        )
    )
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


@pytest.mark.asyncio
async def test_run_many_surfaces_queued_children_with_bounded_concurrency(
    config: Config,
    store: Store,
    sample_repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    class GatedAdapter(ScriptedAdapter):
        def __init__(self, outcomes, provider_config) -> None:
            super().__init__(outcomes, provider_config)
            self.active = 0
            self.max_active = 0
            self.release = asyncio.Event()

        async def stream_chat(self, request, *, session_id, emit):
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            try:
                await self.release.wait()
                return await super().stream_chat(request, session_id=session_id, emit=emit)
            finally:
                self.active -= 1

    config_file = tmp_path / "config.toml"
    config_file.write_text("[subagents]\nmax_concurrency = 2\n", encoding="utf-8")
    monkeypatch.setenv("SIWAH_CONFIG", str(config_file))
    adapter = GatedAdapter(
        [outcome(text="child report") for _ in range(4)], config.providers["mock"]
    )
    loop = make_loop(config, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    events: list[tuple[str, dict[str, Any]]] = []

    async def emit(event: str, data: dict[str, Any]) -> None:
        events.append((event, data))

    manager = SubagentManager(
        config=config,
        store=store,
        router=loop.router,
        tools=loop.tools.tools(),
        parent_session=session,
        emit=emit,
    )
    batch: list[tuple[str, str, str] | tuple[str, str, str, int | None]] = [
        ("explore", f"inspect {name}", f"Part {index}", None)
        for index, name in enumerate("abcd", 1)
    ]

    async def wait_for_events() -> None:
        while (
            sum(1 for name, _ in events if name == "subagent.start") < 2
            or sum(1 for name, _ in events if name == "subagent.queued") < 2
        ):
            await asyncio.sleep(0.005)

    run = asyncio.create_task(manager.run_many(batch, task_call_id="call_batch"))
    try:
        await asyncio.wait_for(wait_for_events(), timeout=3)
        assert adapter.max_active == 2
        queued_before = [data for name, data in events if name == "subagent.queued"]
        started_before = [data for name, data in events if name == "subagent.start"]
        assert [data["description"] for data in queued_before] == ["Part 3", "Part 4"]
        assert len({data["session_id"] for data in queued_before}) == 2
        assert {data["session_id"] for data in queued_before}.isdisjoint(
            data["session_id"] for data in started_before
        )
        assert all(data["task_call_id"] == "call_batch" for data in queued_before)
        assert all(data["background"] is False for data in queued_before)
        assert adapter.release.is_set() is False
        adapter.release.set()
        results = await asyncio.wait_for(run, timeout=5)
    finally:
        if not run.done():
            run.cancel()
            await asyncio.gather(run, return_exceptions=True)
        await loop.close_jobs()

    assert adapter.max_active == 2
    assert [result.text for result in results] == ["child report"] * 4
    starts = [
        (index, data) for index, (name, data) in enumerate(events) if name == "subagent.start"
    ]
    queued = [
        (index, data) for index, (name, data) in enumerate(events) if name == "subagent.queued"
    ]
    assert [data["description"] for _, data in queued] == ["Part 3", "Part 4"]
    assert [data["description"] for _, data in starts] == ["Part 1", "Part 2", "Part 3", "Part 4"]
    queued_at = {data["session_id"]: index for index, data in queued}
    for index, data in starts:
        child_id = data["session_id"]
        if child_id in queued_at:
            assert queued_at[child_id] < index
        child = store.get_session(child_id)
        assert child is not None
        assert child.metadata["parent_session_id"] == session.id
    ends = [(index, data) for index, (name, data) in enumerate(events) if name == "subagent.end"]
    assert len(ends) == 4
    assert all(data["status"] == "completed" for _, data in ends)
    assert all(
        index > queued_at[data["session_id"]]
        for index, data in ends
        if data["session_id"] in queued_at
    )


@pytest.mark.asyncio
async def test_cancelling_run_many_settles_queued_child(
    config: Config,
    store: Store,
    sample_repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    class BlockingAdapter(ScriptedAdapter):
        async def stream_chat(self, request, *, session_id, emit):
            await asyncio.Future()

    config_file = tmp_path / "config.toml"
    config_file.write_text("[subagents]\nmax_concurrency = 1\n", encoding="utf-8")
    monkeypatch.setenv("SIWAH_CONFIG", str(config_file))
    adapter = BlockingAdapter([outcome(text="unused")], config.providers["mock"])
    loop = make_loop(config, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    events: list[tuple[str, dict[str, Any]]] = []

    async def emit(event: str, data: dict[str, Any]) -> None:
        events.append((event, data))

    manager = SubagentManager(
        config=config,
        store=store,
        router=loop.router,
        tools=loop.tools.tools(),
        parent_session=session,
        emit=emit,
    )
    batch: list[tuple[str, str, str] | tuple[str, str, str, int | None]] = [
        ("explore", "inspect first", "First"),
        ("explore", "inspect second", "Second"),
    ]
    run = asyncio.create_task(manager.run_many(batch, task_call_id="call_batch"))
    try:
        async with asyncio.timeout(3):
            while (
                sum(1 for name, _ in events if name == "subagent.start") < 1
                or sum(1 for name, _ in events if name == "subagent.queued") < 1
            ):
                await asyncio.sleep(0.005)
        run.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run
    finally:
        if not run.done():
            run.cancel()
            await asyncio.gather(run, return_exceptions=True)
        await loop.close_jobs()

    starts = [data for name, data in events if name == "subagent.start"]
    queued = [data for name, data in events if name == "subagent.queued"]
    ends = [data for name, data in events if name == "subagent.end"]
    assert [data["description"] for data in starts] == ["First"]
    assert [data["description"] for data in queued] == ["Second"]
    assert len(ends) == 2
    assert {data["status"] for data in ends} == {"cancelled"}
    assert {data["session_id"] for data in ends} == {
        starts[0]["session_id"],
        queued[0]["session_id"],
    }
    for data in ends:
        child = store.get_session(data["session_id"])
        assert child is not None and child.status == "idle"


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
    assert specs["explore"].read_only is False
    assert specs["explore"].role == "plan"
    assert specs["explore"].omit_project_instructions is True
    assert specs["plan"].read_only is False
    assert specs["plan"].role == "plan"
    assert specs["review"].read_only is False
    available = {tool.name for tool in default_tools()}
    mutating = {
        "write_file",
        "edit_file",
        "edit_notebook",
        "team",
        "memory_write",
        "skill_manage",
        "task",
    }
    for name in ("explore", "plan", "review"):
        spec = specs[name]
        assert spec.permission_mode == "bash"
        allowed = spec.allowed_tools(available)
        assert {"bash", "read_file", "grep", "glob"} <= allowed
        assert not allowed & mutating
        assert not allowed & MUTATING_TOOLS
        assert "verify" not in allowed
        assert spec.permission_kind(available) == "bash"
        assert spec.allowed_tools(available, permission_mode="read") == (allowed - SHELL_TOOLS)
        assert spec.permission_kind(available, permission_mode="read") == "read"

    verification = specs["verification"]
    assert verification.read_only is False
    allowed = verification.allowed_tools(available)
    assert {"bash", "verify", "read_file"} <= allowed
    assert not allowed & mutating
    assert verification.permission_kind(available) == "bash"
    assert specs["general"].permission_kind(available) == "write"
    body = verification.body.lower()
    assert "adversarial" in body and "temporary" in body
    assert "VERDICT: PASS" in verification.body
    assert "VERDICT: FAIL" in verification.body
    assert "VERDICT: PARTIAL" in verification.body
    for name in ("explore", "plan", "review"):
        specialist_body = specs[name].body.lower()
        assert "read-only shell inspection" in specialist_body
        assert "git status" in specialist_body
        assert (
            "never modify" in specialist_body
            or "without mutating" in specialist_body
            or "without modifying" in specialist_body
        )
    review_body = specs["review"].body.lower()
    assert "do not re-read" in review_body
    assert "return the report" in review_body
    assert "600 words" in review_body
    assert "do not exhaustively" in review_body


def test_read_only_specs_keep_strict_tools_and_never_gain_shell(tmp_path: Path):
    root = tmp_path / "subagents"
    root.mkdir()
    (root / "strict.md").write_text(
        "---\nname: strict\ndescription: Strict read-only specialist\nread_only: true\n"
        "tools: read_file,write_file,bash,verify,task,lsp_rename,profile_write,"
        "lesson_write,execute_code\n---\nRead only.\n",
        encoding="utf-8",
    )
    spec = load_subagents(root)["strict"]
    available = {
        "read_file",
        "write_file",
        "bash",
        "verify",
        "task",
        "lsp_rename",
        "profile_write",
        "lesson_write",
        "execute_code",
    }
    assert spec.allowed_tools(available) == {"read_file"}
    assert spec.permission_kind(available) == "read"
    assert spec.allowed_tools(available | {"edit_file"}) == {"read_file"}


def test_subagent_classification_covers_builtin_write_and_shell_tools():
    for tool in default_tools():
        if tool.kind == "write":
            assert tool.name in MUTATING_TOOLS
        elif tool.kind == "bash":
            assert tool.name in SHELL_TOOLS or tool.name in MUTATING_TOOLS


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
        ("explore", "bash"),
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
    before = len(requested)
    result = await tool.run(
        _context(tmp_path, manager, approver=approve),
        subagent_type="explore",
        prompt="run explore capped",
        description="capped explore",
        permission_mode="read",
    )
    assert result.ok
    assert len(requested) == before + 1
    assert requested[-1].kind == "read"
    assert "Launch read subagent explore: capped explore" in requested[-1].preview
    assert result.data is not None and result.data["writable"] is False
    assert manager.launched == ["verification", "general", "explore", "explore"]


@pytest.mark.asyncio
async def test_task_tool_batch_authorizes_non_mutating_shell_and_rejects_writers(
    tmp_path: Path,
):
    specs = {spec.name: spec for spec in DEFAULT_SUBAGENTS}

    class BatchManager:
        def __init__(self) -> None:
            self.specs = specs
            self.tools = default_tools()
            self.batches: list[list[tuple[Any, ...]]] = []

        def reload_specs(self) -> None:
            return None

        async def run_many(self, tasks: list[tuple[Any, ...]], **_: Any):
            self.batches.append(tasks)
            return [
                SubagentResult(name, f"done {prompt}", f"ses_{index}", None)
                for index, (name, prompt, *_rest) in enumerate(tasks)
            ]

    manager = BatchManager()
    requested: list[PermissionRequest] = []

    async def approve(request: PermissionRequest) -> Approval:
        requested.append(request)
        return Approval(decision="once")

    result = await TaskTool().run(
        _context(tmp_path, manager, approver=approve),
        tasks=[
            {"subagent_type": "explore", "prompt": "inspect files"},
            {"subagent_type": "review", "prompt": "review diff"},
        ],
    )
    assert result.ok
    assert len(requested) == 1
    assert requested[0].kind == "bash"
    assert requested[0].preview == "Launch 2 bash subagents"
    expected_batch = [
        ("explore", "inspect files", "", None),
        ("review", "review diff", "", None),
    ]
    assert manager.batches == [expected_batch]
    assert "done inspect files" in result.output
    assert "done review diff" in result.output

    rejected = await TaskTool().run(
        _context(tmp_path, manager, approver=approve),
        tasks=[{"subagent_type": "general", "prompt": "edit files"}],
    )
    assert not rejected.ok
    assert "limited to non-mutating subagents" in (rejected.error or "")
    assert manager.batches == [expected_batch]
    assert len(requested) == 1


@pytest.mark.asyncio
async def test_explore_subagent_runs_shell_with_permission(
    config: Config, store: Store, sample_repo: Path
):
    adapter = ScriptedAdapter(
        [
            outcome(tool_calls=[tool_call("bash", {"command": "echo SHELL-OK"}, "shell_1")]),
            outcome(text="shell inspection done"),
        ],
        config.providers["mock"],
    )
    loop = make_loop(config, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    requests: list[PermissionRequest] = []

    async def emit(_event: str, _data: dict) -> None:
        return None

    async def approve(request: PermissionRequest, _request_id: str) -> Approval:
        requests.append(request)
        return Approval(decision="once")

    manager = SubagentManager(
        config=config,
        store=store,
        router=loop.router,
        tools=loop.tools.tools(),
        parent_session=session,
        emit=emit,
        permission_resolver=approve,
    )
    result = await manager.run("explore", "inspect with shell")
    try:
        assert result.error is None
        assert result.text == "shell inspection done"
        calls = store.get_tool_calls(result.session_id)
        assert [call["name"] for call in calls] == ["bash"]
        assert calls[0]["status"] == "ok"
        assert "SHELL-OK" in json.dumps(calls[0]["result"])
        assert any(request.tool == "bash" and request.kind == "bash" for request in requests)
        child_tools = {tool.name for tool in adapter.requests[0].tools}
        assert {"bash", "read_file"} <= child_tools
        assert "write_file" not in child_tools
        child = store.get_session(result.session_id)
        assert child is not None and child.metadata["permission_kind"] == "bash"
    finally:
        await loop.close_jobs()


@pytest.mark.asyncio
async def test_explore_subagent_stops_repeating_identical_shell_and_reports(
    config: Config, store: Store, sample_repo: Path
):
    cfg = config.model_copy(
        update={
            "agent": config.agent.model_copy(
                update={
                    "max_steps": 50,
                    "interactive_max_steps": 0,
                    "stall_limit": 3,
                    "max_completion_nudges": 0,
                }
            )
        }
    )
    repeated = [
        outcome(tool_calls=[tool_call("bash", {"command": "echo LOOP-PROBE"}, f"probe_{index}")])
        for index in range(4)
    ]
    adapter = ScriptedAdapter(
        [*repeated, outcome(text="Final subagent audit report")],
        cfg.providers["mock"],
    )
    loop = make_loop(cfg, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")

    async def emit(_event: str, _data: dict) -> None:
        return None

    manager = SubagentManager(
        config=cfg,
        store=store,
        router=loop.router,
        tools=loop.tools.tools(),
        parent_session=session,
        emit=emit,
        permission_resolver=_approve_all(),
    )
    result = await manager.run("explore", "audit the project read-only")
    try:
        assert result.error is None
        assert result.text == "Final subagent audit report"
        calls = store.get_tool_calls(result.session_id)
        assert [call["name"] for call in calls] == ["bash"] * 4
        assert adapter.requests[-1].tools == []
    finally:
        await loop.close_jobs()


@pytest.mark.asyncio
async def test_explore_subagent_finalizes_on_jittered_shell_output(
    config: Config, store: Store, sample_repo: Path
):
    cfg = config.model_copy(
        update={
            "agent": config.agent.model_copy(
                update={
                    "max_steps": 50,
                    "interactive_max_steps": 0,
                    "stall_limit": 3,
                    "max_completion_nudges": 0,
                }
            )
        }
    )
    command = (
        "c=$(cat counter 2>/dev/null || echo 0); echo $((c+1)) > counter; echo LOOP-PROBE-$((c+1))"
    )
    repeated = [
        outcome(tool_calls=[tool_call("bash", {"command": command}, f"probe_{index}")])
        for index in range(4)
    ]
    adapter = ScriptedAdapter(
        [*repeated, outcome(text="Final jittered audit report")],
        cfg.providers["mock"],
    )
    loop = make_loop(cfg, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")

    async def emit(_event: str, _data: dict) -> None:
        return None

    manager = SubagentManager(
        config=cfg,
        store=store,
        router=loop.router,
        tools=loop.tools.tools(),
        parent_session=session,
        emit=emit,
        permission_resolver=_approve_all(),
    )
    result = await manager.run("explore", "audit the project read-only")
    try:
        assert result.error is None
        assert result.text == "Final jittered audit report"
        calls = store.get_tool_calls(result.session_id)
        assert [call["name"] for call in calls] == ["bash"] * 4
        assert adapter.requests[-1].tools == []
    finally:
        await loop.close_jobs()


@pytest.mark.asyncio
async def test_explore_subagent_read_cap_strips_shell(
    config: Config, store: Store, sample_repo: Path
):
    adapter = ScriptedAdapter([outcome(text="read only")], config.providers["mock"])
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
    )
    result = await manager.run("explore", "inspect", permission_mode="read")
    try:
        assert result.error is None
        assert result.text == "read only"
        child_tools = {tool.name for tool in adapter.requests[0].tools}
        assert "bash" not in child_tools
        assert "read_file" in child_tools
        child = store.get_session(result.session_id)
        assert child is not None
        assert child.metadata["permission_mode"] == "read"
        assert child.metadata["permission_kind"] == "read"
    finally:
        await loop.close_jobs()


@pytest.mark.asyncio
async def test_subagent_manager_run_many_rejects_mutating_specs(
    config: Config, store: Store, sample_repo: Path
):
    loop = make_loop(config, store, ScriptedAdapter([], config.providers["mock"]))
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")

    async def emit(_event: str, _data: dict) -> None:
        return None

    manager = SubagentManager(
        config=config,
        store=store,
        router=loop.router,
        tools=default_tools(),
        parent_session=session,
        emit=emit,
    )
    before = len(store.list_sessions(limit=50))
    with pytest.raises(ValueError, match="limited to non-mutating subagents"):
        await manager.run_many([("general", "mutate", "")])
    assert len(store.list_sessions(limit=50)) == before
    await loop.close_jobs()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tool_name", "expected_kind"),
    [
        ("lsp_rename", "write"),
        ("profile_write", "write"),
        ("lesson_write", "write"),
        ("execute_code", "bash"),
    ],
)
async def test_task_tool_authorization_covers_custom_write_and_code_specs(
    tmp_path: Path, tool_name: str, expected_kind: str
):
    spec = SubagentSpec(
        name="custom",
        description="Custom specialist",
        tools=(tool_name, "task"),
    )

    class FakeManager:
        def __init__(self) -> None:
            self.specs = {"custom": spec}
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

    result = await TaskTool().run(
        _context(tmp_path, manager, approver=approve),
        subagent_type="custom",
        prompt=f"run {tool_name}",
        description="custom task",
    )

    assert result.ok, result.error
    assert len(requested) == 1
    assert requested[0].kind == expected_kind
    assert requested[0].preview.startswith(f"Launch {expected_kind} subagent custom")
    assert manager.launched == ["custom"]
    assert spec.allowed_tools({tool.name for tool in default_tools()}) == {tool_name}


@pytest.mark.asyncio
async def test_verification_subagent_verify_tool_runs_real_verifier(
    config: Config, store: Store, sample_repo: Path
):
    python = Path(sys.executable).as_posix()
    (sample_repo / "check.py").write_text(
        "import sys\nprint('synthetic verification failure')\nsys.exit(1)\n",
        encoding="utf-8",
    )
    cfg = config.model_copy(
        update={
            "verify": VerifyConfig(
                auto=False,
                retry_flaky=False,
                commands={"test": f'"{python}" check.py'},
            ),
            "permissions": PermissionsConfig(mode="ask"),
        }
    )
    adapter = ScriptedAdapter(
        [
            outcome(tool_calls=[tool_call("verify", {}, "verify_call")]),
            outcome(text="VERDICT: FAIL\nSynthetic check failed."),
        ],
        cfg.providers["mock"],
    )
    loop = make_loop(cfg, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    requests: list[PermissionRequest] = []

    async def approve(request: PermissionRequest, _request_id: str) -> Approval:
        requests.append(request)
        return Approval(decision="once")

    async def emit(_event: str, _data: dict) -> None:
        return None

    manager = SubagentManager(
        config=cfg,
        store=store,
        router=loop.router,
        tools=loop.tools.tools(),
        parent_session=session,
        emit=emit,
        permission_resolver=approve,
    )
    result = await manager.run("verification", "run the configured check")
    try:
        assert result.error is None
        assert result.text.startswith("VERDICT: FAIL")
        assert len(adapter.requests) == 2
        calls = store.get_tool_calls(result.session_id)
        assert len(calls) == 1
        assert calls[0]["name"] == "verify"
        assert calls[0]["status"] == "error"
        assert calls[0]["result"]["data"] == {
            "status": "failed",
            "verdict": "failed",
            "commands": ["test"],
        }
        assert any(
            request.kind == "bash" and request.preview.startswith("Verifier test:")
            for request in requests
        )
        tool_messages = [
            message.content for message in adapter.requests[1].messages if message.role == "tool"
        ]
        assert any(
            content is not None and "Verifier: failed" in content for content in tool_messages
        )
    finally:
        await loop.close_jobs()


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

    async def approve(_request: PermissionRequest) -> Approval:
        return Approval(decision="once")

    manager = SubagentManager(
        config=config,
        store=store,
        router=loop.router,
        tools=loop.tools.tools(),
        parent_session=session,
        emit=emit,
        background_sink=sink,
    )
    context = _context(tmp_path, manager, approver=approve)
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
    assert data["writable"] is True

    background = await asyncio.wait_for(delivered.get(), timeout=5)
    assert background.kind == "subagent"
    assert background.actor_id == data["session_id"]
    assert background.status == "completed"
    assert background.text == "child background result"
    await loop.close_jobs()


@pytest.mark.asyncio
async def test_read_only_subagent_report_survives_task_wording(
    tmp_path: Path, config: Config, store: Store, sample_repo: Path
):
    config = config.model_copy(
        update={"agent": config.agent.model_copy(update={"max_completion_nudges": 2})}
    )
    adapter = ScriptedAdapter([outcome(text="Findings report")], config.providers["mock"])
    loop = make_loop(config, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    events: list[tuple[str, dict]] = []

    async def emit(event_type: str, data: dict) -> None:
        events.append((event_type, data))

    manager = SubagentManager(
        config=config,
        store=store,
        router=loop.router,
        tools=loop.tools.tools(),
        parent_session=session,
        emit=emit,
    )
    result = await manager.run("explore", "Audit ensure the running flag is never cleared")
    assert result.error is None
    assert result.text == "Findings report"
    assert len(adapter.requests) == 1
    assert not any(
        event_type == "completion.check" and data.get("reason") == "memory"
        for event_type, data in events
    )


class QuestionEmitterTool(Tool):
    name = "emit_question"
    description = "Emit a question request and resolution through the child stream."
    parameters = {"type": "object", "properties": {}}
    kind = "read"

    async def run(self, context: ToolContext, **arguments: Any) -> ToolResult:
        assert context.emit is not None
        await context.emit(
            "question.request",
            {
                "request_id": "q-child",
                "question": "Proceed?",
                "tool_call_id": context.tool_call_id,
                "header": "Confirm",
                "options": [],
                "multiple": False,
                "allow_custom": True,
            },
        )
        await context.emit(
            "question.resolved",
            {"request_id": "q-child", "reason": "answered"},
        )
        return ToolResult.success("answered")


@pytest.mark.asyncio
async def test_child_question_events_forward_with_subagent_attribution(
    config: Config, store: Store, sample_repo: Path
):
    adapter = ScriptedAdapter(
        [
            outcome(tool_calls=[tool_call("emit_question", {}, "ask_call")]),
            outcome(text="child done"),
        ],
        config.providers["mock"],
    )
    loop = make_loop(config, store, adapter)
    parent = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    events: list[tuple[str, dict[str, Any]]] = []

    async def emit(event: str, data: dict) -> None:
        events.append((event, data))

    manager = SubagentManager(
        config=config,
        store=store,
        router=loop.router,
        tools=[QuestionEmitterTool()],
        parent_session=parent,
        emit=emit,
    )
    spec = SubagentSpec(name="asker", description="Asks questions", tools=("emit_question",))
    try:
        result = await manager.run("asker", "ask the user", _spec=spec, task_call_id="call_parent")
        assert result.error is None
        request = next(data for name, data in events if name == "question.request")
        assert request["request_id"] == "q-child"
        assert request["subagent"] == "asker"
        assert request["session_id"] == result.session_id
        assert request["task_call_id"] == "call_parent"
        resolved = next(data for name, data in events if name == "question.resolved")
        assert resolved == {
            "request_id": "q-child",
            "reason": "answered",
            "subagent": "asker",
            "session_id": result.session_id,
            "task_call_id": "call_parent",
        }
        assert not any(
            name == "subagent.event"
            and data.get("event") in {"question.request", "question.resolved"}
            for name, data in events
        )
    finally:
        await loop.close_jobs()


async def _wait_event(runtime: DaemonRuntime, session_id: str, name: str):
    async with asyncio.timeout(5):
        stream = runtime.bus(session_id).subscribe()
        try:
            async for event in stream:
                if event.type == name:
                    return event
        finally:
            await stream.aclose()
    raise AssertionError(f"Missing {name}")


@pytest.mark.asyncio
async def test_child_ask_user_question_events_carry_attribution(
    config: Config, store: Store, sample_repo: Path
):
    subagents = sample_repo / ".siwah" / "subagents"
    subagents.mkdir(parents=True)
    (subagents / "asker.md").write_text(
        "---\nname: asker\ndescription: Asks the user\ntools: ask_user\n---\n"
        "Ask the user for confirmation.\n",
        encoding="utf-8",
    )
    adapter = ScriptedAdapter(
        [
            outcome(
                tool_calls=[
                    tool_call(
                        "task",
                        {
                            "subagent_type": "asker",
                            "prompt": "ask the user",
                            "description": "Confirm",
                        },
                        "call_task",
                    )
                ]
            ),
            outcome(
                tool_calls=[
                    tool_call(
                        "ask_user",
                        {
                            "header": "Confirm",
                            "question": "Proceed with the change?",
                            "options": [{"label": "Yes"}, {"label": "No"}],
                            "allow_custom": False,
                        },
                        "call_ask",
                    )
                ]
            ),
            outcome(text="child done"),
            outcome(text="parent done"),
        ],
        config.providers["mock"],
    )
    auth = AuthStore()
    registry = ProviderRegistry(config, auth)
    registry._adapters["mock"] = adapter
    runtime = DaemonRuntime(config, store=store, auth=auth, registry=registry)
    session = runtime.create_session(cwd=str(sample_repo), model="mock/model-a")
    try:
        runtime.start_run(session, "Delegate a confirmation question.")
        asked = await _wait_event(runtime, session.id, "question.request")
        assert asked.data["question"] == "Proceed with the change?"
        assert asked.data["subagent"] == "asker"
        parent_call = next(
            event
            for event in runtime.bus(session.id).history()
            if event.type == "tool.start" and event.data.get("name") == "task"
        )
        assert asked.data["task_call_id"] == parent_call.data["tool_call_id"]
        child_session_id = asked.data["session_id"]
        assert isinstance(child_session_id, str) and child_session_id != session.id
        pending = runtime.pending_question(session.id)
        assert pending is not None
        assert pending.subagent == "asker"
        assert pending.session_id == child_session_id
        assert pending.task_call_id == parent_call.data["tool_call_id"]
        assert runtime.answer_question(session.id, asked.data["request_id"], "Yes")
        resolved = await _wait_event(runtime, session.id, "question.resolved")
        assert resolved.data["request_id"] == asked.data["request_id"]
        assert resolved.data["reason"] == "answered"
        assert resolved.data["subagent"] == "asker"
        assert resolved.data["session_id"] == child_session_id
        assert resolved.data["task_call_id"] == parent_call.data["tool_call_id"]
        await _wait_event(runtime, session.id, "run.end")
    finally:
        await runtime.close()

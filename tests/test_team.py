from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from pathlib import Path

import pytest

from siwah.config import AgentConfig, PermissionsConfig
from siwah.core import team as team_store
from siwah.core.storage import Store
from siwah.core.subagents import SubagentManager, SubagentResult
from siwah.permissions.policy import Approval, PermissionPolicy, PermissionRequest
from siwah.tools.base import ToolContext
from siwah.tools.team import TeamTool

from .conftest import ScriptedAdapter, make_loop, outcome


def test_team_board_tasks_members_and_messages(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path / "home"))
    team_id = "ses_lead"
    task = team_store.create_task(team_id, title="Investigate failing test", description="pytest")
    assert task.id == "t1"
    second = team_store.create_task(team_id, title="Fix it", owner="alice")
    assert second.id == "t2"
    updated = team_store.update_task(team_id, "t1", status="in_progress", owner="bob")
    assert updated.status == "in_progress" and updated.owner == "bob"
    with pytest.raises(team_store.TeamError):
        team_store.update_task(team_id, "t1", status="invalid")
    with pytest.raises(team_store.TeamError):
        team_store.update_task(team_id, "missing", status="done")

    member = team_store.register_member(
        team_id, name="alice", session_id="ses_child", role="explore", task_id="t2"
    )
    assert member.name == "alice"
    team_store.send_message(
        team_id, sender_id="ses_lead", sender_name="lead", recipient="alice", text="check logs"
    )
    unread = team_store.inbox(team_id, session_id="ses_child", member_name="alice")
    assert [message.text for message in unread] == ["check logs"]
    assert team_store.inbox(team_id, session_id="ses_child", member_name="alice") == []
    assert (
        len(
            team_store.inbox(
                team_id, session_id="ses_child", member_name="alice", include_read=True
            )
        )
        == 1
    )
    team_store.send_message(
        team_id, sender_id="ses_child", sender_name="alice", recipient="lead", text="done"
    )
    lead_inbox = team_store.inbox(team_id, session_id="ses_lead")
    assert lead_inbox[0].sender_name == "alice"
    board = team_store.load_board(team_id)
    assert "t1" in team_store.format_board(board)
    assert "alice" in team_store.format_board(board)


def test_team_id_walks_to_root_session(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path / "home"))
    store = Store()
    try:
        root = store.create_session(cwd=str(tmp_path), model="mock/model", title="lead")
        child = store.create_session(cwd=str(tmp_path), model="mock/model", title="child")
        store.update_session(child.id, metadata={"parent_session_id": root.id})
        grandchild = store.create_session(cwd=str(tmp_path), model="mock/model", title="grand")
        store.update_session(grandchild.id, metadata={"parent_session_id": child.id})
        assert team_store.team_id_for(store, grandchild.id) == root.id
    finally:
        store.close()


@pytest.mark.asyncio
async def test_team_tool_creates_tasks_messages_and_spawns_teammate(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path / "home"))
    store = Store()
    workspace = tmp_path / "repo"
    workspace.mkdir()
    try:
        lead = store.create_session(cwd=str(workspace), model="mock/model", title="lead")
        context = ToolContext(
            workspace=workspace,
            policy=PermissionPolicy(workspace, PermissionsConfig(mode="yolo")),
            session_id=lead.id,
            agent_config=AgentConfig(),
            store=store,
        )
        tool = TeamTool()
        created = await tool.run(context, action="create_task", title="Write tests")
        assert created.ok and created.data is not None and created.data["task_id"] == "t1"

        spawned_calls: list[dict] = []

        class FakeManager:
            async def run(
                self, name, prompt, *, description="", background=False, task_call_id=None, **kwargs
            ):
                spawned_calls.append(
                    {
                        "name": name,
                        "prompt": prompt,
                        "description": description,
                        "background": background,
                        "task_call_id": task_call_id,
                    }
                )
                child = store.create_session(cwd=str(workspace), model="mock/model", title="alice")
                store.update_session(child.id, metadata={"parent_session_id": lead.id})
                return SubagentResult(name, "started", child.id, None, background=True)

        context.subagent_manager = FakeManager()
        context.tool_call_id = "call_team"
        spawned = await tool.run(
            context,
            action="spawn",
            name="alice",
            prompt="Investigate the failing test",
            role="explore",
            task_id="t1",
        )
        assert spawned.ok, spawned.output
        assert spawned.data is not None
        child_session_id = spawned.data["session_id"]
        assert spawned_calls[0]["name"] == "explore"
        assert spawned_calls[0]["background"] is True
        assert spawned_calls[0]["task_call_id"] == "call_team"
        assert "alice" in spawned_calls[0]["prompt"]

        board = team_store.load_board(lead.id)
        assert board.members[0].name == "alice"
        assert board.tasks[0].owner == "alice"
        assert board.tasks[0].status == "in_progress"

        sent = await tool.run(context, action="message", to="alice", text="focus on auth")
        assert sent.ok
        child_context = ToolContext(
            workspace=workspace,
            policy=PermissionPolicy(workspace, PermissionsConfig(mode="yolo")),
            session_id=str(child_session_id),
            agent_config=AgentConfig(),
            store=store,
        )
        inbox = await tool.run(child_context, action="inbox")
        assert inbox.ok and "focus on auth" in inbox.output
        updated = await tool.run(
            child_context, action="update_task", task_id="t1", status="done", result="fixed"
        )
        assert updated.ok
        status = await tool.run(context, action="status")
        assert status.ok and "done" in status.output and "alice" in status.output
    finally:
        store.close()


@pytest.mark.asyncio
async def test_team_spawn_links_subagent_start_to_team_tool_call(
    config, store: Store, sample_repo: Path
):
    adapter = ScriptedAdapter([outcome(text="teammate finished")], config.providers["mock"])
    loop = make_loop(config, store, adapter)
    lead = store.create_session(cwd=str(sample_repo), model="mock/model-a", title="lead")
    events: list[tuple[str, dict]] = []
    finished = asyncio.Event()

    async def emit(event: str, data: dict) -> None:
        events.append((event, data))
        if event == "subagent.end":
            finished.set()

    manager = SubagentManager(
        config=config,
        store=store,
        router=loop.router,
        tools=loop.tools.tools(),
        parent_session=lead,
        emit=emit,
    )
    context = ToolContext(
        workspace=sample_repo,
        policy=PermissionPolicy(sample_repo, PermissionsConfig(mode="yolo")),
        session_id=lead.id,
        agent_config=AgentConfig(),
        store=store,
        subagent_manager=manager,
        tool_call_id="call_team",
    )
    try:
        spawned = await TeamTool().run(
            context,
            action="spawn",
            name="alice",
            prompt="Inspect the README",
            role="explore",
        )
        assert spawned.ok, spawned.output
        start = next(data for name, data in events if name == "subagent.start")
        assert start["task_call_id"] == "call_team"
        assert start["subagent"] == "explore"
        assert start["description"] == "alice"
        await asyncio.wait_for(finished.wait(), timeout=5)
    finally:
        await loop.close_jobs()


@pytest.mark.asyncio
async def test_team_mutations_require_write_permission(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path / "home"))
    store = Store()
    workspace = tmp_path / "repo"
    workspace.mkdir()
    requests: list[PermissionRequest] = []

    async def deny_write(request: PermissionRequest) -> Approval:
        requests.append(request)
        return Approval(decision="deny", reason="write permission denied")

    try:
        lead = store.create_session(cwd=str(workspace), model="mock/model", title="lead")
        context = ToolContext(
            workspace=workspace,
            policy=PermissionPolicy(workspace, PermissionsConfig()),
            session_id=lead.id,
            agent_config=AgentConfig(),
            approver=deny_write,
            store=store,
        )
        tool = TeamTool()
        for arguments in (
            {"action": "create_task", "title": "Blocked task"},
            {"action": "update_task", "task_id": "t1", "status": "done"},
            {"action": "message", "to": "alice", "text": "Blocked message"},
            {"action": "spawn", "name": "alice", "prompt": "Blocked spawn"},
        ):
            result = await tool.run(context, **arguments)
            assert not result.ok
            assert "denied" in (result.error or "").lower()
        assert [(request.kind, request.preview) for request in requests] == [
            ("write", "Team create_task"),
            ("write", "Team update_task"),
            ("write", "Team message"),
            ("write", "Team spawn"),
        ]
        board = team_store.load_board(lead.id)
        assert board.tasks == []
        assert board.messages == []
        assert board.members == []
        assert (await tool.run(context, action="status")).ok
        assert (await tool.run(context, action="list_tasks")).ok

        read_only_context = ToolContext(
            workspace=workspace,
            policy=PermissionPolicy(workspace, PermissionsConfig(profile="read-only")),
            session_id=lead.id,
            agent_config=AgentConfig(),
            store=store,
        )
        denied = await tool.run(read_only_context, action="create_task", title="Blocked task")
        assert not denied.ok and "denied" in (denied.error or "").lower()
        assert (await tool.run(read_only_context, action="status")).ok
        assert (await tool.run(read_only_context, action="list_tasks")).ok
        assert (await tool.run(read_only_context, action="inbox")).ok
    finally:
        store.close()


def test_team_concurrent_process_writes_preserve_tasks(tmp_path: Path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("SIWAH_HOME", str(home))
    team_id = "ses_concurrent"
    script = (
        "from siwah.core import team\n"
        "for index in range(10):\n"
        f"    team.create_task({team_id!r}, title=f'task {{index}}')\n"
    )
    env = {**os.environ, "SIWAH_HOME": str(home)}
    workers = [subprocess.Popen([sys.executable, "-c", script], env=env) for _ in range(2)]
    try:
        for worker in workers:
            assert worker.wait(timeout=60) == 0
    finally:
        for worker in workers:
            if worker.poll() is None:
                worker.kill()
                worker.wait()
    board = team_store.load_board(team_id)
    assert len(board.tasks) == 20
    assert len({task.id for task in board.tasks}) == 20

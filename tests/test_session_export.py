import json

import httpx
import pytest
from typer.testing import CliRunner

from siwah.cli.main import app as cli
from siwah.core.checkpoints import CheckpointManager
from siwah.core.session_export import ExportFormat, render_session_export
from siwah.core.storage import Store
from siwah.core.types import Message, MessageAttachment, ToolCall
from siwah.server.app import create_app
from siwah.server.runtime import DaemonRuntime


def test_export_omits_private_prompt_data_and_builds_handoff(store, sample_repo):
    session = store.create_session(
        cwd=str(sample_repo),
        model=None,
        title="Notebook project",
    )
    store.update_session(
        session.id,
        metadata={
            "context_summary": "Use an isolated train/test split.",
            "todos": [{"content": "Compare metrics", "status": "pending"}],
            "pinned_system_prompts": {"main": "PRIVATE PROMPT"},
        },
    )
    session = store.get_session(session.id)
    assert session is not None
    credential = "ghp_" + "A" * 30
    image_name = "private-image.png"
    image = MessageAttachment(mime="image/png", data="YWJj", name=image_name)
    store.append_message(
        session.id,
        Message(role="user", content=f"Train the model using {credential}", attachments=[image]),
    )
    store.append_message(
        session.id,
        Message(
            role="assistant",
            content="Prepared train.py.",
            reasoning="PRIVATE REASONING",
            tool_calls=[
                ToolCall(id="call_x", name="bash", arguments={"command": "PRIVATE COMMAND"})
            ],
        ),
    )
    store.append_message(
        session.id, Message(role="tool", content="PRIVATE OUTPUT", tool_call_id="call_x")
    )
    store.append_trajectory(session.id, {"type": "verification", "summary": "pytest: passed"})

    def no_changes(*args, **kwargs):
        raise AssertionError("Only patch export should read git changes")

    exported = render_session_export(store, session, "json", no_changes)
    result = json.loads(exported.content)
    assert result["schema_version"] == 1
    assert result["messages"][0]["attachment_count"] == 1
    assert result["messages"][1]["tools"] == [{"name": "bash", "status": "unknown"}]
    formats: tuple[ExportFormat, ...] = ("json", "markdown", "handoff", "html", "jsonl")
    for format_ in formats:
        content = render_session_export(store, session, format_, no_changes).content
        for private in (credential, "PRIVATE ", image.data, image_name, str(sample_repo)):
            assert private not in content
        assert "[REDACTED]" in content
    html_export = render_session_export(store, session, "html", no_changes)
    assert html_export.filename.endswith(".html")
    assert "<!doctype html>" in html_export.content
    assert "Prepared train.py." in html_export.content
    assert "<script" not in html_export.content
    jsonl_export = render_session_export(store, session, "jsonl", no_changes)
    assert jsonl_export.filename.endswith(".jsonl")
    lines = [json.loads(line) for line in jsonl_export.content.splitlines()]
    assert lines[0]["type"] == "session"
    assert lines[0]["session"]["title"] == "Notebook project"
    assert [line["role"] for line in lines[1:]] == ["user", "assistant"]
    handoff = render_session_export(store, session, "handoff", no_changes).content
    assert "pytest: passed" in handoff
    assert "Compare metrics" in handoff
    assert "isolated train/test split" in handoff


def test_patch_uses_pinned_checkpoint_and_omits_redacted_files(store, sample_repo):
    session = store.create_session(cwd=str(sample_repo), model=None)
    clean = (
        "diff --git a/main.py b/main.py\n--- a/main.py\n+++ b/main.py\n@@ -1 +1 @@\n-old\n+new\n"
    )

    def changes(_session_id, *, scope, checkpoint_id=None, end_checkpoint_id=None, file_path=None):
        assert scope == "turn"
        if file_path is None:
            return {
                "available": True,
                "base": "start",
                "end": "end",
                "files": [{"path": "main.py"}, {"path": "credentials.txt"}],
            }
        assert (checkpoint_id, end_checkpoint_id) == ("start", "end")
        return {
            "files": [
                {"truncated": False, "patch": clean if file_path == "main.py" else "[REDACTED]"}
            ]
        }

    exported = render_session_export(store, session, "patch", changes)
    assert exported.content == clean
    assert exported.filename.endswith(".patch")
    assert exported.warnings and "credentials.txt" in exported.warnings[0]


@pytest.mark.asyncio
async def test_export_endpoint_requires_local_auth(config, store, sample_repo):
    runtime = DaemonRuntime(config, store=store)
    session = runtime.create_session(cwd=str(sample_repo), model=None)
    app = create_app(config, runtime=runtime, token="test-token")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        path = f"/v1/sessions/{session.id}/export?format=markdown"
        assert (await client.get(path)).status_code == 401
        response = await client.get(path, headers={"Authorization": "Bearer test-token"})
        assert response.status_code == 200
        assert response.json()["filename"].endswith(".md")


def test_cli_export_creates_new_file_without_overwriting(tmp_path, monkeypatch):
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path / "home"))
    store = Store()
    try:
        session = store.create_session(cwd=str(tmp_path), model=None)
        store.append_message(session.id, Message(role="user", content="Export me."))
    finally:
        store.close()
    target = tmp_path / "transcript.json"
    command = ["export", session.id, "--format", "json", "-o", str(target)]
    runner = CliRunner()
    result = runner.invoke(cli, command)
    assert result.exit_code == 0, result.output
    initial = target.read_bytes()
    assert json.loads(initial)["messages"][0]["content"] == "Export me."
    assert runner.invoke(cli, command).exit_code == 2
    assert target.read_bytes() == initial


def test_export_patch_reads_a_real_checkpoint(config, store, sample_repo):
    runtime = DaemonRuntime(config, store=store)
    session = runtime.create_session(cwd=str(sample_repo), model=None)
    manager = CheckpointManager(sample_repo, session.id, store=store)
    assert manager.initial()
    path = sample_repo / "exported.txt"
    path.write_text("change from this turn\n", encoding="utf-8")
    assert manager.snapshot("write_file: exported.txt")
    path.write_text("newer unrecorded changes\n", encoding="utf-8")
    exported = render_session_export(store, session, "patch", runtime.changes)
    assert "+change from this turn" in exported.content
    assert "newer unrecorded changes" not in exported.content

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from siwah.cli.main import app
from siwah.config import AuthConfig, Config, ProviderConfig, RolesConfig
from siwah.core.loop import RunResult
from siwah.core.workflows import (
    WorkflowError,
    WorkflowStep,
    load_workflow,
    run_workflow,
    workflow_plan,
)


def _workflow_file(tmp_path: Path, payload: dict) -> Path:
    path = tmp_path / "workflow.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_load_workflow_and_plan_layers(tmp_path: Path):
    path = _workflow_file(
        tmp_path,
        {
            "name": "team",
            "steps": [
                {"id": "explore", "prompt": "look", "read_only": True},
                {"id": "review", "prompt": "review", "read_only": True},
                {"id": "fix", "prompt": "fix", "needs": ["explore", "review"]},
            ],
        },
    )
    workflow = load_workflow(path)
    assert workflow_plan(workflow) == [["explore", "review"], ["fix"]]


def test_workflow_validation_rejects_cycles_and_unknown_dependencies(tmp_path: Path):
    path = _workflow_file(
        tmp_path,
        {
            "steps": [
                {"id": "a", "prompt": "a", "needs": ["b"]},
                {"id": "b", "prompt": "b", "needs": ["a"]},
            ]
        },
    )
    with pytest.raises(WorkflowError, match="cycle|Invalid workflow"):
        load_workflow(path)
    path.write_text(
        json.dumps({"steps": [{"id": "a", "prompt": "a", "needs": ["missing"]}]}),
        encoding="utf-8",
    )
    with pytest.raises(WorkflowError, match="unknown step|Invalid workflow"):
        load_workflow(path)
    with pytest.raises(ValueError):
        WorkflowStep(id="bad id", prompt="x")


@pytest.mark.asyncio
async def test_run_workflow_passes_dependency_output_and_read_only_tools(tmp_path, monkeypatch):
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path / "home"))
    workspace = tmp_path / "repo"
    workspace.mkdir()
    config = Config(
        providers={
            "mock": ProviderConfig(
                api="openai_chat",
                base_url="https://mock.invalid/v1",
                auth=AuthConfig(scheme="none"),
            )
        },
        roles=RolesConfig(main="mock/model-a"),
    )
    config.permissions.mode = "yolo"
    seen: list[dict] = []

    async def fake_run(self, session, prompt, **kwargs):
        seen.append(
            {
                "title": session.title,
                "prompt": prompt,
                "tools": sorted(tool.name for tool in self.tools.tools()),
            }
        )
        return RunResult(session_id=session.id, text=f"result for {session.title}")

    monkeypatch.setattr("siwah.core.loop.AgentLoop.run", fake_run)
    workflow = load_workflow(
        _workflow_file(
            tmp_path,
            {
                "name": "wf",
                "steps": [
                    {"id": "explore", "prompt": "inspect", "read_only": True},
                    {"id": "fix", "prompt": "implement", "needs": ["explore"]},
                ],
            },
        )
    )
    result = await run_workflow(workflow, workspace=workspace, config=config)
    assert result.status == "completed"
    assert [item.id for item in result.steps] == ["explore", "fix"]
    explore = next(item for item in seen if item["title"].endswith("/explore"))
    fix = next(item for item in seen if item["title"].endswith("/fix"))
    assert "write_file" not in explore["tools"]
    assert "write_file" in fix["tools"]
    assert "result for workflow wf/explore" in fix["prompt"]


def test_workflow_cli_dry_run_and_validation(tmp_path: Path):
    path = _workflow_file(
        tmp_path,
        {
            "name": "demo",
            "steps": [
                {"id": "a", "prompt": "one"},
                {"id": "b", "prompt": "two", "needs": ["a"]},
            ],
        },
    )
    result = CliRunner().invoke(app, ["workflow", "validate", str(path)])
    assert result.exit_code == 0, result.output
    assert "layer 1: a" in result.stdout
    assert "layer 2: b" in result.stdout
    dry = CliRunner().invoke(app, ["workflow", "run", str(path), "--dry-run", "--json"])
    assert dry.exit_code == 0, dry.output
    payload = json.loads(dry.stdout)
    assert payload == {"name": "demo", "layers": [["a"], ["b"]]}

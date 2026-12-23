from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from siwah.benchmark import (
    BenchmarkError,
    BenchmarkRunner,
    TaskExecution,
    load_tasks,
)
from siwah.benchmark.report import render_markdown
from siwah.cli.main import app


def _repo(tmp_path: Path, name: str = "repo") -> Path:
    repo = tmp_path / name
    repo.mkdir(parents=True)
    (repo / "README.md").write_text("demo\n", encoding="utf-8")
    return repo


def _write_jsonl(path: Path, records: list[dict]) -> Path:
    path.write_text("\n".join(json.dumps(record) for record in records) + "\n", encoding="utf-8")
    return path


def test_load_tasks_normalizes_aliases_and_suites(tmp_path):
    repo = _repo(tmp_path)
    dataset = _write_jsonl(
        tmp_path / "tasks.jsonl",
        [
            {
                "instance_id": "swe-1",
                "problem_statement": "Fix the bug",
                "repo": repo.name,
                "test_cmd": "exit 0",
                "max_steps": 4,
            },
            {
                "task_id": "aider-1",
                "prompt": "Add feature",
                "repo_path": str(repo),
                "verify": "exit 0",
                "setup": "exit 0",
                "metadata": {"category": "demo"},
            },
        ],
    )
    tasks = load_tasks(dataset, suite="swebench", repos_dir=tmp_path)
    assert [task.id for task in tasks] == ["swe-1", "aider-1"]
    assert tasks[0].prompt == "Fix the bug"
    assert tasks[0].max_steps == 4
    assert tasks[1].setup_cmd == "exit 0"
    assert tasks[1].test_cmd == "exit 0"
    assert tasks[1].metadata["category"] == "demo"

    limited = load_tasks(dataset, repos_dir=tmp_path, limit=1, only=["swe-1"])
    assert [task.id for task in limited] == ["swe-1"]
    with pytest.raises(BenchmarkError, match="unknown task ids"):
        load_tasks(dataset, repos_dir=tmp_path, only=["missing"])


def test_load_tasks_rejects_missing_verification_and_repo(tmp_path):
    repo = _repo(tmp_path)
    missing_verify = _write_jsonl(
        tmp_path / "no-verify.jsonl",
        [{"id": "t1", "prompt": "Do it", "repo": str(repo)}],
    )
    with pytest.raises(BenchmarkError, match="missing test_cmd"):
        load_tasks(missing_verify)
    missing_repo = _write_jsonl(
        tmp_path / "no-repo.jsonl",
        [{"id": "t1", "prompt": "Do it", "repo": "absent", "test_cmd": "exit 0"}],
    )
    with pytest.raises(BenchmarkError, match="repository not found"):
        load_tasks(missing_repo, repos_dir=tmp_path)


def test_load_tasks_from_directory_of_task_files(tmp_path):
    dataset = tmp_path / "dataset"
    for task_id, prompt in (("t1", "First"), ("t2", "Second")):
        directory = dataset / task_id
        directory.mkdir(parents=True)
        (directory / "task.json").write_text(
            json.dumps({"id": task_id, "instruction": prompt, "test_cmd": "exit 0"}),
            encoding="utf-8",
        )
    # Per-task directories default to themselves as the repo.
    tasks = load_tasks(dataset)
    assert [task.id for task in tasks] == ["t1", "t2"]
    assert all(Path(task.repo).is_dir() for task in tasks)


@pytest.mark.asyncio
async def test_runner_passes_fails_and_reports_metrics(tmp_path):
    repo = _repo(tmp_path)
    seen: list[str] = []

    async def executor(task, workspace: Path) -> TaskExecution:
        seen.append(task.id)
        return TaskExecution(
            text=f"done {task.id}",
            steps=3,
            input_tokens=10,
            output_tokens=5,
            cache_read_tokens=4,
            allowance=0.25,
            cost=0.01,
            tool_errors=1,
        )

    tasks = [
        load_tasks(
            _write_jsonl(
                tmp_path / "one.jsonl",
                [{"id": "pass", "prompt": "p", "repo": str(repo), "test_cmd": "exit 0"}],
            )
        )[0],
        load_tasks(
            _write_jsonl(
                tmp_path / "two.jsonl",
                [{"id": "fail", "prompt": "f", "repo": str(repo), "test_cmd": "exit 3"}],
            )
        )[0],
    ]
    runner = BenchmarkRunner(
        _config(tmp_path),
        suite="custom",
        workdir=tmp_path / "work",
        executor=executor,
    )
    report = await runner.run(tasks, dataset="fixture")
    assert seen == ["pass", "fail"]
    assert [item.status for item in report.tasks] == ["passed", "failed"]
    assert report.metrics.total == 2
    assert report.metrics.passed == 1
    assert report.metrics.pass_rate == 0.5
    assert report.metrics.tool_errors == 2
    assert report.metrics.input_tokens == 20
    assert report.metrics.total_allowance == 0.5
    assert not list((tmp_path / "work").glob("*"))
    markdown = render_markdown(report)
    assert "# Siwah benchmark report" in markdown
    assert "| pass | passed |" in markdown
    assert "| fail | failed |" in markdown


@pytest.mark.asyncio
async def test_runner_handles_setup_failure_error_and_timeout(tmp_path):
    repo = _repo(tmp_path)

    async def executor(task, workspace: Path) -> TaskExecution:
        if task.id == "error":
            return TaskExecution(error="provider failed")
        if task.id == "timeout":
            await asyncio.sleep(1)
        return TaskExecution(text="ok")

    records = [
        {
            "id": "setup",
            "prompt": "p",
            "repo": str(repo),
            "setup_cmd": "exit 7",
            "test_cmd": "exit 0",
        },
        {"id": "error", "prompt": "p", "repo": str(repo), "test_cmd": "exit 0"},
        {
            "id": "timeout",
            "prompt": "p",
            "repo": str(repo),
            "test_cmd": "exit 0",
            "timeout_s": 0.05,
        },
    ]
    tasks = load_tasks(_write_jsonl(tmp_path / "tasks.jsonl", records))
    runner = BenchmarkRunner(_config(tmp_path), workdir=tmp_path / "work", executor=executor)
    report = await runner.run(tasks)
    statuses = {item.id: item.status for item in report.tasks}
    assert statuses == {"setup": "setup_failed", "error": "error", "timeout": "timeout"}
    assert report.metrics.setup_failures == 1
    assert report.metrics.errors == 1
    assert report.metrics.timeouts == 1
    assert report.metrics.passed == 0


def test_benchmark_cli_validate(tmp_path):
    repo = _repo(tmp_path)
    dataset = _write_jsonl(
        tmp_path / "tasks.jsonl",
        [{"id": "cli-task", "prompt": "p", "repo": str(repo), "test_cmd": "exit 0"}],
    )
    runner = CliRunner()
    valid = runner.invoke(app, ["benchmark", "validate", str(dataset), "--json"])
    assert valid.exit_code == 0, valid.output
    payload = json.loads(valid.output)
    assert payload["valid"] is True
    assert payload["count"] == 1
    invalid = runner.invoke(app, ["benchmark", "validate", str(tmp_path / "missing.jsonl")])
    assert invalid.exit_code == 2


def _config(tmp_path: Path):
    from siwah.config import Config

    return Config.model_validate(
        {
            "providers": {
                "mock": {
                    "api": "openai_chat",
                    "base_url": "https://mock.invalid/v1",
                    "models_url": "https://mock.invalid/v1/models",
                    "auth": {"scheme": "none"},
                }
            },
            "roles": {"main": "mock/model"},
            "permissions": {"mode": "yolo"},
        }
    )


@pytest.mark.asyncio
async def test_runner_maps_agent_loop_result(tmp_path):
    from types import SimpleNamespace

    from siwah.core.loop import RunResult
    from siwah.core.storage import UsageTotals

    runner = BenchmarkRunner(_config(tmp_path))
    task = load_tasks(
        _write_jsonl(
            tmp_path / "task.jsonl",
            [
                {
                    "id": "mapped",
                    "prompt": "Check mapping",
                    "repo": str(_repo(tmp_path)),
                    "test_cmd": "exit 0",
                }
            ],
        )
    )[0]
    captured: dict[str, object] = {}

    class FakeLoop:
        async def run(self, session, prompt, **kwargs):
            captured["session"] = session
            captured["prompt"] = prompt
            captured["kwargs"] = kwargs
            return RunResult(
                session_id=session.id,
                text="done",
                steps=2,
                usage=UsageTotals(
                    input_tokens=12,
                    output_tokens=4,
                    cache_read_tokens=3,
                    allowance=0.4,
                    cost=0.02,
                ),
            )

    runner._store = SimpleNamespace(  # type: ignore[assignment]
        create_session=lambda **kwargs: SimpleNamespace(id="ses_bench", **kwargs)
    )
    runner._loop = FakeLoop()  # type: ignore[assignment]
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    execution = await runner._execute(task, workspace)
    assert execution.text == "done"
    assert execution.steps == 2
    assert execution.input_tokens == 12
    assert execution.allowance == pytest.approx(0.4)
    assert captured["prompt"] == "Check mapping"

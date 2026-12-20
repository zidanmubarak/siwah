from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import cast

from typer.testing import CliRunner

from siwah.cli import main as cli_main
from siwah.cli.main import app
from siwah.config import AuthConfig, Config, ProviderConfig, RolesConfig
from siwah.core.code_review import (
    ReviewReport,
    collect_diff,
    exceeds_fail_on,
    parse_review_output,
    render_markdown,
    render_sarif,
)
from siwah.core.loop import RunResult


def _git(repo: Path, *args: str) -> None:
    completed = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True)
    assert completed.returncode == 0, completed.stderr


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    (repo / "app.py").write_text("value = 1\n", encoding="utf-8")
    _git(repo, "add", "app.py")
    _git(repo, "commit", "-qm", "initial")
    return repo


def test_collect_diff_working_tree_staged_and_base(tmp_path: Path):
    repo = _repo(tmp_path)
    (repo / "app.py").write_text("value = 2\n", encoding="utf-8")
    (repo / "new.py").write_text("new = True\n", encoding="utf-8")
    diff = collect_diff(repo)
    assert "value = 2" in diff.text
    assert "new = True" in diff.text
    assert "new.py" in diff.untracked
    assert "app.py" in diff.files

    _git(repo, "add", "app.py")
    staged = collect_diff(repo, staged=True)
    assert "value = 2" in staged.text
    assert "new.py" not in staged.text

    (repo / "app.py").write_text("value = 3\n", encoding="utf-8")
    base = collect_diff(repo, base="HEAD")
    assert "value = 3" in base.text


def test_review_output_parsing_markdown_and_sarif():
    text = """```json
{"summary": "One issue.", "findings": [
  {"severity": "HIGH", "file": "app.py", "line": 12, "title": "Bad input", "body": "Validate it.", "confidence": 0.9}
]}
```"""
    report = parse_review_output(text)
    assert report.parsed
    assert report.summary == "One issue."
    assert report.findings[0].normalized_severity == "P1"
    assert report.findings[0].line == 12
    assert exceeds_fail_on(report, "P1")
    assert not exceeds_fail_on(report, "P0")
    markdown = render_markdown(report)
    assert "[P1]" in markdown and "app.py:12" in markdown
    sarif = render_sarif(report)
    assert sarif["version"] == "2.1.0"
    assert sarif["runs"][0]["results"][0]["ruleId"] == "siwah.review.P1"
    assert (
        sarif["runs"][0]["results"][0]["locations"][0]["physicalLocation"]["region"]["startLine"]
        == 12
    )


def test_review_output_falls_back_to_raw_text():
    report = parse_review_output("Looks fine to me.")
    assert not report.parsed
    assert report.findings == []
    assert render_markdown(report) == "Looks fine to me."
    assert isinstance(report, ReviewReport)


def test_review_command_uses_read_only_tools_and_emits_json(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    (repo / "app.py").write_text("value = 2\n", encoding="utf-8")
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path / "home"))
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
    monkeypatch.setattr(cli_main, "load_config", lambda: config)
    seen: dict[str, object] = {}

    async def fake_run(self, session, prompt, **kwargs):
        seen["tools"] = sorted(tool.name for tool in self.tools.tools())
        seen["prompt"] = prompt
        return RunResult(
            session_id=session.id,
            text=json.dumps(
                {
                    "summary": "Found one bug.",
                    "findings": [
                        {
                            "severity": "P1",
                            "file": "app.py",
                            "line": 1,
                            "title": "Incorrect value",
                            "body": "Should stay 1.",
                        }
                    ],
                }
            ),
        )

    monkeypatch.setattr("siwah.core.loop.AgentLoop.run", fake_run)
    result = CliRunner().invoke(
        app,
        ["review", "--cwd", str(repo), "--format", "json", "--fail-on", "P1"],
    )
    assert result.exit_code == 1, result.output
    payload = json.loads(result.stdout)
    assert payload["findings"][0]["severity"] == "P1"
    tools = cast(list[str], seen["tools"])
    assert "read_file" in tools
    assert "write_file" not in tools
    assert "edit_file" not in tools
    assert "bash" not in tools
    assert "diff --git" in str(seen["prompt"])

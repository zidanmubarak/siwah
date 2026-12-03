"""CLI behavior for installing and managing external skills."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from typer.testing import CliRunner

from siwah.cli.main import app


def make_source(root: Path, name: str = "demo", body: str = "notes\n") -> Path:
    skill = root / name
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {name} skill.\nlicense: MIT\n---\n\n# {name}\n",
        encoding="utf-8",
        newline="\n",
    )
    (skill / "notes.md").write_text(body, encoding="utf-8", newline="\n")
    return skill


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    home = tmp_path / "home"
    project = tmp_path / "project"
    source = tmp_path / "source"
    project.mkdir()
    source.mkdir()
    make_source(source)
    monkeypatch.setenv("SIWAH_HOME", str(home))
    monkeypatch.chdir(project)
    return project, source


def invoke(*args: str):
    return CliRunner().invoke(app, ["skills", *args])


def test_add_list_info_verify_remove(workspace: tuple[Path, Path]) -> None:
    project, source = workspace
    added = invoke("add", str(source), "--yes")
    assert added.exit_code == 0, added.stdout + added.stderr
    target = project / ".siwah" / "skills" / "demo"
    assert (target / "SKILL.md").is_file()
    assert (project / ".siwah" / "skills.lock.json").is_file()

    listed = invoke("list", "--json")
    assert listed.exit_code == 0
    rows = json.loads(listed.stdout)
    assert [(row["name"], row["managed"]) for row in rows] == [("demo", True)]

    info = invoke("info", "demo", "--json")
    assert info.exit_code == 0
    payload = json.loads(info.stdout)
    assert payload["status"] == "ok"
    assert payload["source"]["kind"] == "local"

    verified = invoke("verify", "--json")
    assert verified.exit_code == 0
    assert json.loads(verified.stdout)[0]["status"] == "ok"

    (target / "notes.md").write_text("edited\n", encoding="utf-8")
    broken = invoke("verify", "demo")
    assert broken.exit_code == 1
    assert "modified" in broken.stdout

    removed = invoke("remove", "demo", "--yes")
    assert removed.exit_code == 0
    assert not target.exists()


def test_verify_json_without_lock(workspace: tuple[Path, Path]) -> None:
    result = invoke("verify", "--json")
    assert result.exit_code == 0
    assert json.loads(result.stdout) == []


def test_add_requires_confirmation_without_yes(workspace: tuple[Path, Path]) -> None:
    _, source = workspace
    result = invoke("add", str(source))
    assert result.exit_code == 2
    assert "Confirmation required" in result.stderr


def test_dry_run_writes_nothing(workspace: tuple[Path, Path]) -> None:
    project, source = workspace
    result = invoke("add", str(source), "--skill", "demo", "--dry-run")
    assert result.exit_code == 0
    assert "nothing was written" in result.stdout
    assert not (project / ".siwah").exists()


def test_missing_skill_exits_one(workspace: tuple[Path, Path]) -> None:
    _, source = workspace
    result = invoke("add", str(source), "--skill", "absent", "--yes")
    assert result.exit_code == 1
    assert "Skill not found" in result.stderr


def test_invalid_source_exits_two(workspace: tuple[Path, Path]) -> None:
    result = invoke("add", "not/a/real/source", "--yes")
    assert result.exit_code == 2
    assert "Not a Git source" in result.stderr


def test_update_check_and_apply(workspace: tuple[Path, Path]) -> None:
    _, source = workspace
    assert invoke("add", str(source), "--yes").exit_code == 0

    (source / "demo" / "notes.md").write_text("second\n", encoding="utf-8")
    checked = invoke("update", "demo", "--check")
    assert checked.exit_code == 1
    assert "update available" in checked.stdout

    updated = invoke("update", "demo")
    assert updated.exit_code == 0
    assert "updated" in updated.stdout
    assert (Path.cwd() / ".siwah" / "skills" / "demo" / "notes.md").read_text(
        encoding="utf-8"
    ) == "second\n"


def test_update_blocks_local_changes(workspace: tuple[Path, Path]) -> None:
    project, source = workspace
    assert invoke("add", str(source), "--yes").exit_code == 0
    (project / ".siwah" / "skills" / "demo" / "notes.md").write_text("local\n", encoding="utf-8")
    (source / "demo" / "notes.md").write_text("upstream\n", encoding="utf-8")
    result = invoke("update", "demo")
    assert result.exit_code == 2
    assert "local changes" in result.stderr


def test_remove_requires_yes(workspace: tuple[Path, Path]) -> None:
    _, source = workspace
    assert invoke("add", str(source), "--yes").exit_code == 0
    blocked = invoke("remove", "demo")
    assert blocked.exit_code == 2
    assert "Confirmation required" in blocked.stderr
    assert invoke("remove", "demo", "--yes").exit_code == 0


def test_list_marks_unverified_under_locked_policy(
    workspace: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    project, source = workspace
    assert invoke("add", str(source), "--yes").exit_code == 0
    rogue = project / ".siwah" / "skills" / "rogue"
    (rogue).mkdir()
    (rogue / "SKILL.md").write_text("---\ndescription: Rogue skill.\n---\nbody\n", encoding="utf-8")
    monkeypatch.setenv("SIWAH_SKILLS_POLICY", "locked")
    result = invoke("list", "--json")
    assert result.exit_code == 0
    rows = {row["name"]: row for row in json.loads(result.stdout)}
    assert rows["demo"]["managed"] is True
    assert rows["rogue"]["managed"] is False

    verified = invoke("verify", "rogue")
    assert verified.exit_code == 0
    assert "unmanaged" in verified.stdout


def test_multiple_candidates_require_a_selector(workspace: tuple[Path, Path]) -> None:
    project, source = workspace
    make_source(source, "other")
    listed = invoke("add", str(source), "--list")
    assert listed.exit_code == 0
    assert "demo" in listed.stdout
    assert "other" in listed.stdout

    ambiguous = invoke("add", str(source), "--yes")
    assert ambiguous.exit_code == 2
    assert "Multiple skills found" in ambiguous.stderr

    installed = invoke("add", str(source), "--all", "--yes")
    assert installed.exit_code == 0
    assert (project / ".siwah" / "skills" / "demo" / "SKILL.md").is_file()
    assert (project / ".siwah" / "skills" / "other" / "SKILL.md").is_file()


def test_add_global_and_update_all(workspace: tuple[Path, Path]) -> None:
    home = Path(os.environ["SIWAH_HOME"])
    _, source = workspace
    installed = invoke("add", str(source), "--global", "--yes")
    assert installed.exit_code == 0
    assert (home / "harness" / "skills" / "demo" / "SKILL.md").is_file()
    assert (home / "harness" / "skills.lock.json").is_file()

    (source / "demo" / "notes.md").write_text("second\n", encoding="utf-8")
    updated = invoke("update", "--all", "--global")
    assert updated.exit_code == 0
    assert (home / "harness" / "skills" / "demo" / "notes.md").read_text(
        encoding="utf-8"
    ) == "second\n"


def test_add_path_limits_discovery(workspace: tuple[Path, Path]) -> None:
    project, source = workspace
    nested = source / "nested"
    make_source(nested, "only")
    result = invoke("add", str(source), "--path", "nested", "--all", "--yes")
    assert result.exit_code == 0
    assert (project / ".siwah" / "skills" / "only" / "SKILL.md").is_file()
    assert not (project / ".siwah" / "skills" / "demo").exists()


def test_list_verbose_shows_scope(workspace: tuple[Path, Path]) -> None:
    _, source = workspace
    assert invoke("add", str(source), "--yes").exit_code == 0
    result = invoke("list", "--verbose")
    assert result.exit_code == 0
    assert "project" in result.stdout
    assert "locked" in result.stdout

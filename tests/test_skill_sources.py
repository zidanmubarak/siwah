"""Skill source parsing, validation, installation, trust policy, and updates."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from siwah.harness.skill_sources import (
    SkillCandidate,
    SkillConflictError,
    SkillSourceError,
    SourceSpec,
    discover_skills,
    fetch_source,
    install_skill,
    parse_source,
    remove_skill,
    update_skill,
    validate_candidate,
)
from siwah.harness.skills import list_skills, read_skill
from siwah.harness.skills_lock import lock_path, read_lock, verify_skill


def make_skill(root: Path, name: str = "demo", description: str = "Demo skill.") -> Path:
    path = root / name
    path.mkdir(parents=True)
    (path / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {description}\nlicense: MIT\n---\n\n# {name}\n",
        encoding="utf-8",
        newline="\n",
    )
    (path / "notes.md").write_text("notes\n", encoding="utf-8", newline="\n")
    return path


def candidate(root: Path, name: str = "demo") -> SkillCandidate:
    path = make_skill(root, name)
    return SkillCandidate(name=name, path=path, description="Demo skill.", license="MIT")


def local_source(path: Path) -> SourceSpec:
    return SourceSpec(kind="local", location=str(path), display=str(path))


def test_parse_owner_repo() -> None:
    spec = parse_source("wshobson/agents")
    assert spec.kind == "git"
    assert spec.location == "https://github.com/wshobson/agents.git"
    assert spec.display == "github.com/wshobson/agents"


def test_parse_git_url() -> None:
    https = parse_source("https://github.com/example/skills.git")
    assert https.display == "github.com/example/skills"
    ssh = parse_source("git@github.com:example/skills.git")
    assert ssh.display == "github.com/example/skills"


def test_parse_rejects_embedded_credentials() -> None:
    with pytest.raises(SkillSourceError, match="credential helper"):
        parse_source("https://user:secret@github.com/example/skills.git")


def test_parse_local_directory(tmp_path: Path) -> None:
    source = tmp_path / "vendor"
    source.mkdir()
    spec = parse_source(str(source))
    assert spec.kind == "local"
    assert spec.location == str(source.resolve())


def test_parse_prefers_existing_relative_path(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / "vendor" / "skills").mkdir(parents=True)
    monkeypatch.chdir(tmp_path)
    spec = parse_source("vendor/skills")
    assert spec.kind == "local"


@pytest.mark.parametrize(
    ("source", "ref", "subdir"),
    [
        ("", None, None),
        ("-upload-pack", None, None),
        ("owner/repo", "-evil", None),
        ("owner/repo", "main..next", None),
        ("owner/repo", "main", "../outside"),
        ("owner/repo", "main", "/absolute"),
        ("owner/repo", "main", ".git/hooks"),
    ],
)
def test_parse_rejects_unsafe_values(source: str, ref: str | None, subdir: str | None) -> None:
    with pytest.raises(SkillSourceError):
        parse_source(source, ref, subdir)


def test_discover_multiple_and_nested(tmp_path: Path) -> None:
    make_skill(tmp_path, "one")
    make_skill(tmp_path / "nested", "two")
    found = discover_skills(tmp_path)
    assert [item.name for item in found] == ["one", "two"]


def test_discover_rejects_invalid_folder_name(tmp_path: Path) -> None:
    make_skill(tmp_path, "Bad_Name")
    with pytest.raises(SkillSourceError, match="Invalid skill folder"):
        discover_skills(tmp_path)


def test_discover_rejects_case_insensitive_duplicates(tmp_path: Path) -> None:
    make_skill(tmp_path, "demo")
    make_skill(tmp_path / "nested", "demo")
    with pytest.raises(SkillSourceError, match="Duplicate"):
        discover_skills(tmp_path)


def test_validate_requires_description(tmp_path: Path) -> None:
    path = make_skill(tmp_path, "demo")
    (path / "SKILL.md").write_text("---\nname: demo\n---\nbody\n", encoding="utf-8")
    with pytest.raises(SkillSourceError, match="missing a description"):
        validate_candidate(SkillCandidate("demo", path, ""))


def test_validate_rejects_oversized_support_file(tmp_path: Path) -> None:
    item = candidate(tmp_path)
    (item.path / "large.bin").write_bytes(b"x" * 1_000_001)
    with pytest.raises(SkillSourceError, match="exceeds"):
        validate_candidate(item)


def test_validate_rejects_secret_content(tmp_path: Path) -> None:
    item = candidate(tmp_path)
    (item.path / "notes.md").write_text("token=sk-" + "a" * 24, encoding="utf-8")
    with pytest.raises(SkillSourceError, match="credential"):
        validate_candidate(item)


def test_validate_rejects_symlink(tmp_path: Path) -> None:
    item = candidate(tmp_path)
    outside = tmp_path / "outside.md"
    outside.write_text("outside\n", encoding="utf-8")
    try:
        (item.path / "link.md").symlink_to(outside)
    except OSError:
        pytest.skip("Symlink creation requires Developer Mode or elevation")
    with pytest.raises(SkillSourceError, match="symlink"):
        validate_candidate(item)


def test_install_local_writes_target_and_lock(tmp_path: Path) -> None:
    root = tmp_path / ".siwah" / "skills"
    item = candidate(tmp_path / "source")
    locked = install_skill(
        item,
        skills_root=root,
        source=local_source(tmp_path / "source"),
        commit=None,
        force=False,
    )
    assert (root / "demo" / "SKILL.md").is_file()
    assert read_lock(root).skills["demo"] == locked
    assert locked.digest.startswith("sha256:")
    assert locked.license == "MIT"
    assert not (root.parent / ".skill-staging").exists()
    assert verify_skill(root, "demo").status == "ok"


def test_install_existing_unmanaged_requires_force(tmp_path: Path) -> None:
    root = tmp_path / ".siwah" / "skills"
    item = candidate(tmp_path / "source")
    install_skill(
        item, skills_root=root, source=local_source(tmp_path / "source"), commit=None, force=False
    )
    (root / "demo" / "manual.md").write_text("manual\n", encoding="utf-8")
    with pytest.raises(SkillConflictError, match="already installed"):
        install_skill(
            item,
            skills_root=root,
            source=local_source(tmp_path / "source"),
            commit=None,
            force=False,
        )
    install_skill(
        item, skills_root=root, source=local_source(tmp_path / "source"), commit=None, force=True
    )
    assert not (root / "demo" / "manual.md").exists()


def test_install_rejects_managed_overwrite_without_force(tmp_path: Path) -> None:
    root = tmp_path / ".siwah" / "skills"
    item = candidate(tmp_path / "source")
    spec = local_source(tmp_path / "source")
    install_skill(item, skills_root=root, source=spec, commit=None, force=False)
    with pytest.raises(SkillConflictError):
        install_skill(item, skills_root=root, source=spec, commit=None, force=False)


def test_install_rejects_unmanaged_directory_without_force(tmp_path: Path) -> None:
    root = tmp_path / ".siwah" / "skills"
    (root / "demo").mkdir(parents=True)
    (root / "demo" / "SKILL.md").write_text("---\ndescription: old\n---\n", encoding="utf-8")
    item = candidate(tmp_path / "source")
    with pytest.raises(SkillConflictError, match="not managed"):
        install_skill(
            item,
            skills_root=root,
            source=local_source(tmp_path / "source"),
            commit=None,
            force=False,
        )


def test_install_rejects_source_inside_target(tmp_path: Path) -> None:
    root = tmp_path / ".siwah" / "skills"
    item = candidate(root, "demo")
    with pytest.raises(SkillSourceError, match="inside the target"):
        install_skill(item, skills_root=root, source=local_source(root), commit=None, force=False)


def test_update_blocks_local_changes(tmp_path: Path) -> None:
    root = tmp_path / ".siwah" / "skills"
    source = tmp_path / "source"
    item = candidate(source)
    install_skill(
        item, skills_root=root, source=local_source(tmp_path / "source"), commit=None, force=False
    )
    (root / "demo" / "notes.md").write_text("edited\n", encoding="utf-8")
    with pytest.raises(SkillConflictError, match="local changes"):
        update_skill(root, "demo", check=True)


def test_update_local_content_and_check(tmp_path: Path) -> None:
    root = tmp_path / ".siwah" / "skills"
    source = tmp_path / "source"
    item = candidate(source)
    install_skill(item, skills_root=root, source=local_source(source), commit=None, force=False)
    assert update_skill(root, "demo", check=True).status == "current"

    (source / "demo" / "notes.md").write_text("new\n", encoding="utf-8")
    checked = update_skill(root, "demo", check=True)
    assert checked.status == "available"
    assert (root / "demo" / "notes.md").read_text(encoding="utf-8") == "notes\n"

    updated = update_skill(root, "demo")
    assert updated.status == "updated"
    assert (root / "demo" / "notes.md").read_text(encoding="utf-8") == "new\n"
    assert verify_skill(root, "demo").status == "ok"


def test_update_reinstalls_missing_managed_skill(tmp_path: Path) -> None:
    root = tmp_path / ".siwah" / "skills"
    source = tmp_path / "source"
    install_skill(
        candidate(source),
        skills_root=root,
        source=local_source(source),
        commit=None,
        force=False,
    )
    shutil.rmtree(root / "demo")
    assert update_skill(root, "demo").status in {"current", "updated"}
    assert (root / "demo" / "SKILL.md").is_file()


def test_remove_managed_and_unmanaged(tmp_path: Path) -> None:
    root = tmp_path / ".siwah" / "skills"
    source = tmp_path / "source"
    install_skill(
        candidate(source),
        skills_root=root,
        source=local_source(source),
        commit=None,
        force=False,
    )
    removed = remove_skill(root, "demo")
    assert not removed.exists()
    assert "demo" not in read_lock(root).skills

    (root / "manual").mkdir(parents=True)
    with pytest.raises(SkillConflictError):
        remove_skill(root, "manual")
    remove_skill(root, "manual", force=True)
    assert not (root / "manual").exists()


def test_install_rolls_back_when_lockfile_write_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / ".siwah" / "skills"
    source = tmp_path / "source"
    item = candidate(source)
    spec = local_source(source)
    install_skill(item, skills_root=root, source=spec, commit=None, force=False)
    before = (root / "demo" / "notes.md").read_text(encoding="utf-8")
    (source / "demo" / "notes.md").write_text("second\n", encoding="utf-8")

    def boom(*_args: object, **_kwargs: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("siwah.harness.skill_sources.write_lock", boom)
    with pytest.raises(SkillSourceError, match="lockfile"):
        install_skill(item, skills_root=root, source=spec, commit=None, force=True)
    assert (root / "demo" / "notes.md").read_text(encoding="utf-8") == before
    assert read_lock(root).skills["demo"].digest


def test_lockfile_is_at_the_sibling_location(tmp_path: Path) -> None:
    root = tmp_path / ".siwah" / "skills"
    install_skill(
        candidate(tmp_path / "source"),
        skills_root=root,
        source=local_source(tmp_path / "source"),
        commit=None,
        force=False,
    )
    assert lock_path(root) == tmp_path / ".siwah" / "skills.lock.json"


def test_policy_locked_hides_unverified_project_skill(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path / "home"))
    project = tmp_path / "project"
    global_skill = make_skill(tmp_path / "home" / "harness" / "skills", "demo", "Global demo.")
    assert global_skill.is_dir()
    make_skill(project / ".siwah" / "skills", "demo", "Project demo.")

    monkeypatch.setenv("SIWAH_SKILLS_POLICY", "all")
    assert [skill.description for skill in list_skills(project)] == ["Project demo."]

    monkeypatch.setenv("SIWAH_SKILLS_POLICY", "locked")
    assert [skill.description for skill in list_skills(project)] == ["Global demo."]
    visible = list_skills(project, include_unverified=True)
    assert [(skill.name, skill.description) for skill in visible] == [
        ("demo", "Project demo."),
    ]
    assert read_skill("demo", project).description == "Project demo."

    install_skill(
        SkillCandidate(
            "demo", make_skill(tmp_path / "source", "demo", "Project demo."), "Project demo."
        ),
        skills_root=project / ".siwah" / "skills",
        source=local_source(tmp_path / "source"),
        commit=None,
        force=True,
    )
    assert [skill.description for skill in list_skills(project)] == ["Project demo."]


def test_policy_locked_only_trusts_the_installed_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path / "home"))
    project = tmp_path / "project"
    make_skill(project / ".agents" / "skills", "agent-demo")
    monkeypatch.setenv("SIWAH_SKILLS_POLICY", "all")
    assert [skill.name for skill in list_skills(project)] == ["agent-demo"]
    monkeypatch.setenv("SIWAH_SKILLS_POLICY", "locked")
    assert list_skills(project) == []
    assert [skill.name for skill in list_skills(project, include_unverified=True)] == ["agent-demo"]


def test_policy_unknown_falls_back_to_all(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path / "home"))
    project = tmp_path / "project"
    make_skill(project / ".siwah" / "skills", "demo")
    monkeypatch.setenv("SIWAH_SKILLS_POLICY", "weird")
    with pytest.warns(RuntimeWarning, match="Unknown SIWAH_SKILLS_POLICY"):
        skills = list_skills(project)
    assert [skill.name for skill in skills] == ["demo"]


def _git(cwd: Path, *args: str) -> None:
    result = subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise AssertionError(result.stderr or result.stdout)


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_git_source_install_and_update(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "tests@example.com")
    _git(repo, "config", "user.name", "Tests")
    make_skill(repo / "skills", "demo")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "initial")

    spec = SourceSpec(kind="git", location=str(repo), display="local/repo")
    with fetch_source(spec) as fetched:
        assert fetched.commit is not None
        found = discover_skills(fetched.root / "skills")
        assert [item.name for item in found] == ["demo"]
        root = tmp_path / ".siwah" / "skills"
        install_skill(
            found[0],
            skills_root=root,
            source=spec,
            commit=fetched.commit,
            force=False,
        )
        assert read_lock(root).skills["demo"].source.commit == fetched.commit

    (repo / "skills" / "demo" / "notes.md").write_text("second\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "second")
    result = update_skill(root, "demo")
    assert result.status == "updated"
    assert (root / "demo" / "notes.md").read_text(encoding="utf-8") == "second\n"

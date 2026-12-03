"""Lockfile schema, canonical digests, atomic IO, and verification."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from siwah.harness.skills_lock import (
    LOCK_FILENAME,
    LOCK_VERSION,
    FileRecord,
    SkillLock,
    SkillLockError,
    SourceRecord,
    compute_tree,
    digest_tree,
    lock_path,
    locked_skill,
    new_lock,
    read_lock,
    verify_skill,
    write_lock,
)


def make_skill(root: Path, name: str = "demo") -> Path:
    skill = root / name
    (skill / "references").mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "---\nname: demo\ndescription: Demo skill\n---\n\n# Demo\n",
        encoding="utf-8",
        newline="\n",
    )
    (skill / "references" / "guide.md").write_text(
        "guide\nsecond line\n", encoding="utf-8", newline="\n"
    )
    return skill


def source() -> SourceRecord:
    return SourceRecord(
        kind="git",
        url="https://github.com/example/skills.git",
        display="github.com/example/skills",
        subdir="skills",
        ref="main",
        commit="a" * 40,
    )


def test_lock_path_sits_next_to_skills_root(tmp_path: Path) -> None:
    assert lock_path(tmp_path / "skills") == tmp_path / LOCK_FILENAME


def test_lock_roundtrip(tmp_path: Path) -> None:
    skills_root = tmp_path / "skills"
    skill = make_skill(skills_root)
    files = compute_tree(skill)
    locked = locked_skill(
        name="demo",
        source=source(),
        files=files,
        license="MIT",
        tool_version="1.4.0",
        installed_at="2026-12-03T10:00:00+00:00",
    )
    write_lock(skills_root, new_lock(locked))

    loaded = read_lock(skills_root)
    assert loaded.version == LOCK_VERSION
    assert loaded.skills["demo"] == locked
    assert loaded.skills["demo"].digest == digest_tree(files)
    assert set(loaded.skills["demo"].files) == {"SKILL.md", "references/guide.md"}

    raw = json.loads(lock_path(skills_root).read_text(encoding="utf-8"))
    assert raw["version"] == 1
    assert raw["skills"]["demo"]["source"]["commit"] == "a" * 40
    assert raw["skills"]["demo"]["installed_path"] == "demo"


def test_missing_lockfile_is_empty(tmp_path: Path) -> None:
    assert read_lock(tmp_path / "absent") == SkillLock()


def test_unknown_version_is_rejected(tmp_path: Path) -> None:
    skills_root = tmp_path / "skills"
    skills_root.mkdir()
    lock_path(skills_root).write_text('{"version": 99, "skills": {}}', encoding="utf-8")
    with pytest.raises(SkillLockError, match="Unsupported"):
        read_lock(skills_root)


def test_corrupt_json_is_rejected(tmp_path: Path) -> None:
    skills_root = tmp_path / "skills"
    skills_root.mkdir()
    lock_path(skills_root).write_text("{not json", encoding="utf-8")
    with pytest.raises(SkillLockError, match="Cannot read"):
        read_lock(skills_root)


@pytest.mark.parametrize(
    "payload",
    [
        {"version": 1, "skills": []},
        {"version": 1, "skills": {"demo": {"installed_path": "../escape"}}},
        {
            "version": 1,
            "skills": {
                "demo": {
                    "source": {"kind": "git", "url": "u", "display": "d"},
                    "installed_path": "demo",
                    "digest": "sha256:" + "0" * 64,
                    "installed_at": "now",
                    "files": {"../outside.md": {"sha256": "0" * 64, "size": 1}},
                }
            },
        },
        {
            "version": 1,
            "skills": {
                "demo": {
                    "source": {"kind": "tarball", "url": "u", "display": "d"},
                    "installed_path": "demo",
                    "digest": "sha256:" + "0" * 64,
                    "installed_at": "now",
                    "files": {},
                }
            },
        },
    ],
)
def test_invalid_lockfile_shapes_are_rejected(tmp_path: Path, payload: object) -> None:
    skills_root = tmp_path / "skills"
    skills_root.mkdir()
    lock_path(skills_root).write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(SkillLockError):
        read_lock(skills_root)


def test_digest_ignores_file_order_and_line_endings(tmp_path: Path) -> None:
    first = make_skill(tmp_path / "one")
    second = make_skill(tmp_path / "two")
    (second / "SKILL.md").write_bytes((second / "SKILL.md").read_bytes().replace(b"\n", b"\r\n"))
    (second / "references" / "guide.md").write_bytes(
        (second / "references" / "guide.md").read_bytes().replace(b"\n", b"\r\n")
    )

    left = compute_tree(first)
    right = compute_tree(second)
    assert left == right
    assert digest_tree(left) == digest_tree(dict(reversed(list(right.items()))))


def test_digest_changes_with_content(tmp_path: Path) -> None:
    skill = make_skill(tmp_path / "skills")
    before = digest_tree(compute_tree(skill))
    (skill / "references" / "guide.md").write_text("changed\n", encoding="utf-8")
    assert digest_tree(compute_tree(skill)) != before


def test_verify_ok(tmp_path: Path) -> None:
    skills_root = tmp_path / "skills"
    skill = make_skill(skills_root)
    locked = locked_skill(name="demo", source=source(), files=compute_tree(skill))
    write_lock(skills_root, new_lock(locked))

    result = verify_skill(skills_root, "demo")
    assert result.status == "ok"
    assert result.ok


def test_verify_reports_modified_missing_and_extra(tmp_path: Path) -> None:
    skills_root = tmp_path / "skills"
    skill = make_skill(skills_root)
    locked = locked_skill(name="demo", source=source(), files=compute_tree(skill))
    write_lock(skills_root, new_lock(locked))

    (skill / "SKILL.md").write_text("edited\n", encoding="utf-8")
    (skill / "references" / "guide.md").unlink()
    (skill / "extra.md").write_text("extra\n", encoding="utf-8")

    result = verify_skill(skills_root, "demo")
    assert result.status == "modified"
    assert result.modified == ("SKILL.md",)
    assert result.missing == ("references/guide.md",)
    assert result.extra == ("extra.md",)


def test_verify_missing_directory(tmp_path: Path) -> None:
    skills_root = tmp_path / "skills"
    skill = make_skill(skills_root)
    locked = locked_skill(name="demo", source=source(), files=compute_tree(skill))
    write_lock(skills_root, new_lock(locked))
    os.replace(skill, tmp_path / "moved")

    result = verify_skill(skills_root, "demo")
    assert result.status == "missing"
    assert "references/guide.md" in result.missing


def test_verify_unmanaged(tmp_path: Path) -> None:
    make_skill(tmp_path / "skills")
    result = verify_skill(tmp_path / "skills", "demo")
    assert result.status == "unmanaged"


def test_verify_refuses_corrupt_lock(tmp_path: Path) -> None:
    skills_root = tmp_path / "skills"
    skills_root.mkdir()
    lock = {
        "version": 1,
        "skills": {
            "demo": {
                "source": {"kind": "git", "url": "u", "display": "d"},
                "installed_path": "../../escape",
                "digest": "sha256:" + "0" * 64,
                "installed_at": "now",
                "files": {},
            }
        },
    }
    lock_path(skills_root).write_text(json.dumps(lock), encoding="utf-8")
    with pytest.raises(SkillLockError, match="Unsafe installed_path"):
        verify_skill(skills_root, "demo")


def test_write_lock_leaves_no_temp_files(tmp_path: Path) -> None:
    skills_root = tmp_path / "skills"
    skill = make_skill(skills_root)
    write_lock(
        skills_root,
        new_lock(locked_skill(name="demo", source=source(), files=compute_tree(skill))),
    )
    assert [path.name for path in tmp_path.iterdir()] == ["skills", LOCK_FILENAME]


def test_write_lock_replaces_existing_file(tmp_path: Path) -> None:
    skills_root = tmp_path / "skills"
    skills_root.mkdir()
    first = SkillLock()
    write_lock(skills_root, first)
    write_lock(skills_root, SkillLock(skills={}))
    assert read_lock(skills_root) == SkillLock()


@pytest.mark.skipif(os.name != "nt", reason="Windows-specific symlink privilege handling")
def test_windows_symlink_rejected_when_supported(tmp_path: Path) -> None:
    target = tmp_path / "real.json"
    target.write_text('{"version": 1, "skills": {}}', encoding="utf-8")
    link = tmp_path / LOCK_FILENAME
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("Symlink creation requires Developer Mode or elevation")
    with pytest.raises(SkillLockError, match="symlink"):
        read_lock(tmp_path / "skills")


def test_file_records_serialize_sorted() -> None:
    records = {
        "b.md": FileRecord(sha256="b" * 64, size=2),
        "a.md": FileRecord(sha256="a" * 64, size=1),
    }
    locked = locked_skill(
        name="demo",
        source=source(),
        files=records,
        installed_at="2026-12-03T00:00:00+00:00",
    )
    payload = locked.to_dict()
    assert list(payload["files"]) == ["a.md", "b.md"]
    assert payload["digest"] == digest_tree(records)

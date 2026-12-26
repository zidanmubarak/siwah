from __future__ import annotations

from pathlib import Path

import pytest

from siwah.config import PermissionsConfig
from siwah.kernel.guard import is_protected, protected_display_paths
from siwah.permissions.policy import PathGuardError, PermissionPolicy, PermissionRequest


def _checkout(root: Path) -> None:
    (root / "src" / "siwah" / "kernel").mkdir(parents=True)
    (root / "src" / "siwah" / "kernel" / "guard.py").write_text("", encoding="utf-8")
    (root / "kernel.manifest.json").write_text("{}\n", encoding="utf-8")


def test_protected_paths_cover_the_security_boundary(tmp_path: Path):
    _checkout(tmp_path)
    for name in (
        "src/siwah/kernel/guard.py",
        "src/siwah/permissions/policy.py",
        "src/siwah/auth.py",
        "src/siwah/config.py",
        "src/siwah/redaction.py",
        "src/siwah/sandbox.py",
        "src/siwah/taint.py",
        "kernel.manifest.json",
    ):
        assert is_protected(tmp_path / name, workspace=tmp_path)
    for name in (
        "src/siwah/core/loop.py",
        "src/siwah/cli/main.py",
        "tests/kernel/test_guard.py",
        "evals/golden/example.json",
        "pyproject.toml",
    ):
        assert not is_protected(tmp_path / name, workspace=tmp_path)
    assert "src/siwah/kernel" in protected_display_paths()
    assert "kernel.manifest.json" in protected_display_paths()


def test_unrelated_workspace_is_not_treated_as_a_siwah_checkout(tmp_path: Path):
    workspace = tmp_path / "project"
    (workspace / "evals").mkdir(parents=True)
    (workspace / "src" / "siwah" / "kernel").mkdir(parents=True)
    for name in (
        "evals/task.json",
        "src/siwah/kernel/guard.py",
        "kernel.manifest.json",
    ):
        assert not is_protected(workspace / name, workspace=workspace)


def test_permission_policy_denies_only_security_critical_writes(tmp_path: Path):
    workspace = tmp_path / "workspace"
    _checkout(workspace)
    (workspace / "src" / "siwah" / "core").mkdir(parents=True)
    (workspace / "src" / "siwah" / "core" / "loop.py").write_text("", encoding="utf-8")
    policy = PermissionPolicy(workspace, PermissionsConfig())

    for name in (
        "src/siwah/kernel/guard.py",
        "src/siwah/sandbox.py",
        "src/siwah/permissions/policy.py",
        "kernel.manifest.json",
    ):
        with pytest.raises(PathGuardError):
            policy.resolve(name, write=True)
        assert (
            policy.check(
                PermissionRequest(
                    tool="write_file",
                    kind="write",
                    preview="x",
                    path=name,
                )
            )
            == "deny"
        )

    assert (
        policy.check(
            PermissionRequest(
                tool="write_file",
                kind="write",
                preview="x",
                path="src/siwah/core/loop.py",
            )
        )
        == "ask"
    )
    assert (
        policy.check(
            PermissionRequest(
                tool="write_file",
                kind="write",
                preview="x",
                path="src/siwah/cli/main.py",
            )
        )
        == "ask"
    )

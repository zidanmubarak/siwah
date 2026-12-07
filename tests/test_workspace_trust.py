from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from siwah.cli import launch, trust


def test_consent_is_remembered_for_exact_folder(tmp_path, monkeypatch):
    home = tmp_path / "home"
    workspace = tmp_path / "project"
    workspace.mkdir()
    child = workspace / "child"
    child.mkdir()
    monkeypatch.setenv("SIWAH_HOME", str(home))
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(sys, "stdout", SimpleNamespace(isatty=lambda: True))
    answers = iter([True, False])
    monkeypatch.setattr(trust, "_ask", lambda _: next(answers))
    assert trust.confirm_workspace(workspace)
    assert trust.confirm_workspace(workspace / ".")
    assert not trust.confirm_workspace(child)
    assert (home / "workspace-trust.json").is_file()


def test_corrupt_registry_never_grants_trust(tmp_path, monkeypatch):
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path))
    (tmp_path / "workspace-trust.json").write_text("{broken", encoding="utf-8")
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(sys, "stdout", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(trust, "_ask", lambda _: False)
    assert not trust.confirm_workspace(tmp_path)


def test_denial_precedes_daemon_and_executable_discovery(tmp_path, monkeypatch):
    monkeypatch.setenv("SIWAH_WORKSPACE", str(tmp_path))
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(sys, "stdout", SimpleNamespace(isatty=lambda: True))
    checked: list[Path] = []

    def deny(path: Path) -> bool:
        checked.append(path)
        return False

    def unexpected():
        raise AssertionError("No startup action before trust")

    monkeypatch.setattr(trust, "confirm_workspace", deny)
    monkeypatch.setattr(launch, "_find_tui_binary", unexpected)
    monkeypatch.setattr(launch, "_ensure_daemon", unexpected)
    assert launch.launch_tui() == 1
    assert checked == [tmp_path.resolve()]


@pytest.mark.parametrize(
    "keys, expected",
    [
        (["\r"], False),
        (["up", "\r"], True),
        (["1", "\x1b"], False),
        (["1", "2", "\r"], False),
        (["1", "\r"], True),
    ],
)
def test_trust_requires_explicit_selection(tmp_path, monkeypatch, keys, expected):
    sequence = iter(keys)
    monkeypatch.setattr(trust, "_read_key", lambda: next(sequence))
    assert trust._ask(tmp_path) is expected

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from siwah.cli.main import app
from siwah.kernel.audit import audit_event
from siwah.kernel.snapshot import SnapshotResult
from siwah.kernel.supervisor import BootJournal, BootResult, Supervisor
from siwah.notifications import list_notifications, notifications_path


def _ok_status():
    from siwah.kernel.manifest import ManifestStatus

    return ManifestStatus(present=True, ok=True, expected_hash="a" * 64, actual_hash="a" * 64)


def _audit(events: list[tuple[str, dict]]):
    def write(event: str, data: dict) -> dict:
        events.append((event, data))
        return {}

    return write


def test_clean_boot_journal_is_terminal(tmp_path: Path):
    journal_path = tmp_path / "boot-journal.jsonl"
    supervisor = Supervisor(
        tmp_path,
        boot=lambda _on_healthy: BootResult(True, 0),
        rollback=lambda _repo: SnapshotResult(False, None, "unused"),
        verify=lambda _repo: _ok_status(),
        snapshot=lambda _repo, _hash: None,
        audit=_audit([]),
        journal_path=journal_path,
    )
    assert supervisor.run() == 0
    entries = BootJournal(journal_path).entries()
    events = [entry["event"] for entry in entries]
    assert events == ["supervisor.start", "boot.clean_exit"]
    assert BootJournal(journal_path).pending_failures() is None


def test_restarted_supervisor_recovers_pending_failures_and_rolls_back(tmp_path: Path):
    journal_path = tmp_path / "boot-journal.jsonl"
    previous = BootJournal(journal_path)
    previous.append("supervisor.start", recovered_failures=0)
    previous.append("boot.failed", failures=1, healthy=False, exit_code=1, error="boom")

    events: list[tuple[str, dict]] = []
    rolled: list[Path] = []
    supervisor = Supervisor(
        tmp_path,
        boot=lambda _on_healthy: BootResult(False, 1, "boom"),
        rollback=lambda repo: (
            rolled.append(repo) or SnapshotResult(True, "kernel-healthy-aaaa", "restored")
        ),
        verify=lambda _repo: _ok_status(),
        snapshot=lambda _repo, _hash: None,
        audit=_audit(events),
        journal_path=journal_path,
    )
    assert supervisor.run() == 1
    assert rolled == [tmp_path.resolve()]
    recovered = [data for name, data in events if name == "boot.journal_recovered"]
    assert recovered and recovered[0]["previous_boot"] == previous.boot_id
    assert recovered[0]["failures"] == 1
    assert recovered[0]["incomplete"] is True
    assert any(name == "rollback.auto" for name, _ in events)
    entries = BootJournal(journal_path).entries()
    assert entries[-1]["event"] == "rollback.auto"
    assert entries[-1]["boot_id"] != previous.boot_id


def test_incomplete_previous_boot_without_failures_is_reported(tmp_path: Path):
    journal_path = tmp_path / "boot-journal.jsonl"
    previous = BootJournal(journal_path)
    previous.append("supervisor.start", recovered_failures=0)
    events: list[tuple[str, dict]] = []
    supervisor = Supervisor(
        tmp_path,
        boot=lambda _on_healthy: BootResult(True, 0),
        rollback=lambda _repo: SnapshotResult(False, None, "unused"),
        verify=lambda _repo: _ok_status(),
        snapshot=lambda _repo, _hash: None,
        audit=_audit(events),
        journal_path=journal_path,
    )
    assert supervisor.run() == 0
    recovered = [data for name, data in events if name == "boot.journal_recovered"]
    assert recovered and recovered[0]["failures"] == 0
    assert recovered[0]["incomplete"] is True


def test_evolution_audit_creates_durable_notifications(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path))
    audit_event("evolve.promoted", {"tag": "evo-2", "candidate": "cand-1"})
    audit_event("evolve.canary", {"tag": "evo-2", "ok": False, "reasons": ["tool-error threshold"]})
    audit_event("boot.ok", {"ignored": True})
    records = list_notifications(limit=10)
    assert len(records) == 2
    assert records[0]["title"] == "Evolution promoted"
    assert records[0]["kind"] == "success"
    assert "evo-2" in records[0]["body"]
    assert records[1]["title"] == "Canary threshold exceeded"
    assert records[1]["kind"] == "warning"
    assert notifications_path() == tmp_path / "notifications.jsonl"
    assert (tmp_path / "notifications.jsonl").is_file()

    runner = CliRunner()
    listed = runner.invoke(app, ["notifications", "list", "--json"])
    assert listed.exit_code == 0, listed.output
    rows = json.loads(listed.output)
    assert len(rows) == 2
    assert rows[0]["read"] is False

    read = runner.invoke(app, ["notifications", "read"])
    assert read.exit_code == 0, read.output
    assert all(item["read"] for item in list_notifications(limit=10))
    assert (
        runner.invoke(app, ["notifications", "list", "--unread", "--json"]).output.strip() == "[]"
    )

    cleared = runner.invoke(app, ["notifications", "clear", "--yes"])
    assert cleared.exit_code == 0, cleared.output
    assert list_notifications(limit=10) == []


def test_notification_payload_redacts_secrets(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path))
    literal = "sk-" + "notificationsecret" * 3
    audit_event("evolve.rejected", {"candidate": "cand-2", "reason": f"bad {literal}"})
    records = list_notifications(limit=10)
    assert records
    assert literal not in records[0]["body"]
    content = (tmp_path / "notifications.jsonl").read_text(encoding="utf-8")
    assert literal not in content

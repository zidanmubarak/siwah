from __future__ import annotations

import subprocess
from pathlib import Path

import httpx
from httpx import ASGITransport

from siwah.config import Config, PermissionRule
from siwah.core.checkpoints import CheckpointManager
from siwah.core.storage import Store
from siwah.server.app import create_app
from siwah.server.runtime import DaemonRuntime


class UndoFixture:
    def __init__(self, config: Config, store: Store, repo: Path) -> None:
        config.checkpoints.enabled = True
        self.runtime = DaemonRuntime(config, store=store)
        self.session = store.create_session(cwd=str(repo), model="mock/model-a")
        self.app = create_app(config, runtime=self.runtime, token="test-token")
        self.url = f"/v1/sessions/{self.session.id}/changes/undo"
        self.selection: dict[str, str] = {}

    def start(self) -> None:
        self.selection["base"] = self.runtime.create_checkpoint(self.session.id, "initial")["id"]

    def end(self) -> None:
        self.selection["end"] = self.runtime.create_checkpoint(self.session.id, "edit_file:test")[
            "id"
        ]

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=ASGITransport(app=self.app),
            base_url="http://test",
            headers={"Authorization": "Bearer test-token"},
        )

    async def undo(
        self, client: httpx.AsyncClient, path: str, action: str, **kwargs
    ) -> httpx.Response:
        return await client.post(
            self.url, json={**self.selection, "path": path, "action": action, **kwargs}
        )


async def test_selected_undo_reverses_only_a_reviewed_hunk(
    config: Config, store: Store, sample_repo: Path
):
    fixture = UndoFixture(config, store, sample_repo)
    target = sample_repo / "selected.txt"
    original = "".join(f"line {index}\n" for index in range(1, 32))
    target.write_bytes(original.encode())
    fixture.start()
    changed = original.replace("line 6\n", "first change\n").replace("line 23\n", "second change\n")
    target.write_bytes(changed.encode())
    fixture.end()
    later = "local edit\n" + changed.replace("line 30\n", "later work\n")
    target.write_bytes(later.encode())
    async with fixture.client() as client:
        choices = await fixture.undo(client, "selected.txt", "choices")
        assert choices.status_code == 200, choices.text
        assert len(choices.json()["hunks"]) == 2
        assert (await fixture.undo(client, "selected.txt", "preview")).status_code == 409
        preview = await fixture.undo(client, "selected.txt", "preview", hunk=0)
        assert preview.status_code == 200, preview.text
        patch = preview.json()["patch"]
        assert "+line 6" in patch and "-first change" in patch
        assert "second change" not in patch and target.read_bytes().decode() == later
        local_after_preview = later + "another local edit\n"
        target.write_bytes(local_after_preview.encode())
        stale = await fixture.undo(
            client, "selected.txt", "apply", hunk=0, token=preview.json()["token"]
        )
        assert stale.status_code == 409, stale.text
        assert target.read_bytes().decode() == local_after_preview
        preview = await fixture.undo(client, "selected.txt", "preview", hunk=0)
        assert preview.status_code == 200, preview.text
        applied = await fixture.undo(
            client, "selected.txt", "apply", hunk=0, token=preview.json()["token"]
        )
        assert applied.status_code == 200, applied.text
        backup_id = applied.json()["checkpoint_id"]
        backup = store.get_checkpoint(backup_id)
        assert backup is not None and backup["label"] == "before selected undo"
        current = local_after_preview.replace("first change\n", "line 6\n")
        assert target.read_bytes().decode() == current
        second = await fixture.undo(client, "selected.txt", "preview", hunk=1)
        assert second.status_code == 200, second.text
        target.write_bytes(current.replace("second change\n", "overlapping local edit\n").encode())
        assert (
            await fixture.undo(
                client, "selected.txt", "apply", hunk=1, token=second.json()["token"]
            )
        ).status_code == 409


async def test_selected_file_undo_preserves_the_user_git_index(
    config: Config, store: Store, sample_repo: Path, monkeypatch
):
    fixture = UndoFixture(config, store, sample_repo)
    initial = sample_repo / "existing.txt"
    initial.write_bytes(b"tracked text without newline")
    subprocess.run(["git", "init", "-q", str(sample_repo)], check=True)
    subprocess.run(["git", "-C", str(sample_repo), "add", "existing.txt"], check=True)
    index = sample_repo / ".git" / "index"
    git_index = index.read_bytes()
    monkeypatch.setenv("GIT_INDEX_FILE", str(index))
    fixture.start()
    initial.unlink()
    added = sample_repo / "added.txt"
    added.write_bytes(b"created by agent")
    fixture.end()
    async with fixture.client() as client:
        for name in ("existing.txt", "added.txt"):
            preview = await fixture.undo(client, name, "preview")
            assert preview.status_code == 200, preview.text
            assert "No newline at end of file" in preview.json()["patch"]
            apply = await fixture.undo(client, name, "apply", token=preview.json()["token"])
            assert apply.status_code == 200, apply.text
            remaining = fixture.runtime.changes(fixture.session.id, scope="turn")
            assert name not in {entry["path"] for entry in remaining["files"]}
    assert initial.read_bytes() == b"tracked text without newline"
    assert not added.exists()
    assert index.read_bytes() == git_index
    # A new edit should become visible again instead of being hidden forever.
    initial.write_bytes(b"a later edit")
    remaining = fixture.runtime.changes(fixture.session.id, scope="turn")
    assert "existing.txt" in {entry["path"] for entry in remaining["files"]}


async def test_restore_preview_reports_index_and_live_paths_without_rewinding(
    config: Config, store: Store, sample_repo: Path
):
    fixture = UndoFixture(config, store, sample_repo)
    target = sample_repo / "existing.txt"
    target.write_bytes(b"base\n")
    fixture.start()
    target.write_bytes(b"indexed\n")
    fixture.end()
    shadow_index = CheckpointManager(sample_repo, fixture.session.id, store=store).git_dir / "index"
    before = shadow_index.read_bytes()
    target.write_bytes(b"base\n")
    url = f"/v1/sessions/{fixture.session.id}/changes"
    async with fixture.client() as client:
        params = {"scope": "restore", "checkpoint_id": fixture.selection["base"]}
        preview = await client.get(url, params=params)
        assert preview.status_code == 200, preview.text
        data = preview.json()
        assert data["base"] == fixture.selection["base"]
        assert data["available"] and not data["truncated"]
        assert "existing.txt" in {entry["path"] for entry in data["files"]}
        assert (
            await client.get(url, params={**params, "file_path": "existing.txt"})
        ).status_code == 400
    assert target.read_bytes() == b"base\n"
    assert shadow_index.read_bytes() == before


async def test_selected_undo_rejects_mismatched_checkpoints_denial_and_busy_workspace(
    config: Config, store: Store, sample_repo: Path
):
    fixture = UndoFixture(config, store, sample_repo)
    target = sample_repo / "selected.txt"
    target.write_bytes(b"before\n")
    fixture.start()
    target.write_bytes(b"after\n")
    fixture.end()
    async with fixture.client() as client:
        invalid = await fixture.undo(
            client, "selected.txt", "preview", end=fixture.selection["base"]
        )
        assert invalid.status_code == 400
        assert (await fixture.undo(client, "../outside", "preview")).status_code == 400
        assert (await fixture.undo(client, ".env", "preview")).status_code == 400
        for reserved in (".SIWAH/project.md", ".Git/config"):
            assert (await fixture.undo(client, reserved, "preview")).status_code == 400
        assert (await fixture.undo(client, "selected.txt", "apply")).status_code == 400
        preview = await fixture.undo(client, "selected.txt", "preview")
        token = preview.json()["token"]
        with fixture.runtime._exclusive_operation(fixture.session.id):
            moving = await fixture.undo(client, "selected.txt", "apply", token=token)
            assert moving.status_code == 409, moving.text
        config.permissions.rules.append(PermissionRule(tool="edit_file", decision="deny"))
        rejected = await fixture.undo(client, "selected.txt", "apply", token=token)
        assert rejected.status_code == 400, rejected.text
        assert "policy" in rejected.json()["error"]["message"]
    assert target.read_bytes() == b"after\n"


async def test_selected_undo_preserves_uniform_crlf_for_an_existing_file(
    config: Config, store: Store, sample_repo: Path
):
    fixture = UndoFixture(config, store, sample_repo)
    (sample_repo / ".gitattributes").write_bytes(b"selected.txt text eol=crlf\n")
    target = sample_repo / "selected.txt"
    target.write_bytes(b"regular text\r\nprevious line\r\n")
    fixture.start()
    target.write_bytes(b"regular text\r\nchanged line\r\n")
    fixture.end()
    async with fixture.client() as client:
        preview = await fixture.undo(client, "selected.txt", "preview")
        assert preview.status_code == 200, preview.text
        apply = await fixture.undo(client, "selected.txt", "apply", token=preview.json()["token"])
        assert apply.status_code == 200, apply.text
    assert target.read_bytes() == b"regular text\r\nprevious line\r\n"

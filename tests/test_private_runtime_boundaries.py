from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from siwah.config import PermissionsConfig
from siwah.core.checkpoints import CheckpointError, CheckpointManager
from siwah.core.context import read_tool_output
from siwah.core.storage import Store
from siwah.harness.memory import agents_context, init_agents_file, read_memory, write_memory
from siwah.jobs import safe_environment
from siwah.paths import siwah_home
from siwah.permissions.policy import PathGuardError, PermissionPolicy, PermissionRequest
from siwah.server.events import EventBus
from siwah.tools.base import Tool, ToolContext, ToolRegistry, ToolResult

from .conftest import ScriptedAdapter, make_loop
from .test_context import _context

_PAT = "github_pat_" + "syntheticFixture_" * 4
_APP_TOKEN = "ghs_fixtureID_" + "header-1234567890.payload-test.signature-example"


@pytest.mark.parametrize("mode", ["ask", "auto-edit", "yolo"])
def test_private_runtime_paths_remain_protected_inside_parent_workspace(tmp_path, mode):
    home = tmp_path / "local-state"
    policy = PermissionPolicy(tmp_path, PermissionsConfig(mode=mode, deny_paths=[]), home=home)
    for path in (
        "state.db",
        "state.db-wal",
        "state-before-redaction.db",
        "state-recovery-fixture/state.sqlite",
        "backup-redaction/state.sqlite",
        "runtime.json",
        "auth.json",
        "chatgpt/auth.json",
        "mcp-auth/github.json",
        "harness/mcp.json",
        "trajectories/session.jsonl",
        "trajectories/siwah-cli-dev-1234abcd/session.jsonl",
        "tool_outputs/session/tool.txt",
        "checkpoints/session/config",
        "src/src/siwah/cli/main.py",
    ):
        for write in (False, True):
            with pytest.raises(PathGuardError, match="secret-like"):
                policy.resolve(home / path, write=write)
    assert policy.resolve(home / "harness" / "prompts" / "system.md")
    assert policy.resolve("src/siwah/cli/main.py")
    assert policy.resolve("state.db")  # A separate application can own its own file.


def test_shell_policy_denies_literal_private_operands_even_in_yolo(tmp_path: Path):
    home = tmp_path / "local-state"
    policy = PermissionPolicy(tmp_path, PermissionsConfig(mode="yolo"), home=home)
    for command in (
        "cat .env",
        "Get-Content './.ENV.local'",
        'Get-Content "./local-state/state.db"',
        'Set-Content "./local-state/state-recovery-fixture/state.db" test',
        'sqlite3 "./local-state/backup-redaction/state.db"',
        'cat "./local-state/src/src/siwah/cli/main.py"',
        'echo text >"./local-state/runtime.json"',
    ):
        assert policy.check(PermissionRequest("bash", "bash", "", command=command)) == "deny"
    assert policy.check(PermissionRequest("bash", "bash", "", command="git status")) == "allow"


def test_shell_policy_allows_env_templates_cwd_paths_and_heredocs(tmp_path: Path):
    workspace = tmp_path / "workspace"
    elsewhere = tmp_path / "elsewhere"
    workspace.mkdir()
    elsewhere.mkdir()
    policy = PermissionPolicy(workspace, PermissionsConfig(mode="yolo"))

    def allowed(command: str) -> bool:
        return policy.check(PermissionRequest("bash", "bash", "", command=command)) == "allow"

    assert allowed("cat .env.example")
    assert allowed("cat .env.sample")
    assert allowed("cat .env.template")
    assert allowed("cat env.example")
    assert not allowed(f"cd {elsewhere} && touch .env")
    assert not allowed(f"cd {elsewhere} && cat .env")
    assert allowed(f"cd {elsewhere} && cat .env.example")
    assert allowed("""python - <<'PY'
from pathlib import Path
print('.env')
PY""")
    assert allowed("""cat > docs/guide.md <<'MD'
Use .env.example, never .env.
MD""")
    assert not allowed("""echo "cat <<EOF"
cat .env
EOF""")
    assert not allowed("cat .env")
    assert not allowed("cat .env.local")
    assert not allowed(f"cd {elsewhere} && cat .env.local")


def test_credential_environment_filters_known_names_values_and_provider_alias(monkeypatch):
    monkeypatch.setenv("FIXTURE_APIKEY", "opaque-credential")
    monkeypatch.setenv("FIXTURE_ACCESS_KEY", "opaque-credential")
    monkeypatch.setenv("UNRELATED_ALIAS_WITH_PAT", _PAT)
    monkeypatch.setenv("MODEL_ALIAS", "opaque-provider-credential")
    monkeypatch.setenv("UNRELATED_APP_VALUE", "ordinary-setting")
    filtered = safe_environment({"model_alias"})
    assert {
        "FIXTURE_APIKEY",
        "FIXTURE_ACCESS_KEY",
        "UNRELATED_ALIAS_WITH_PAT",
        "MODEL_ALIAS",
    }.isdisjoint(filtered)
    assert filtered["UNRELATED_APP_VALUE"] == "ordinary-setting"


@pytest.mark.asyncio
async def test_installed_checkout_session_stops_before_loading_guidance(config, store, monkeypatch):
    source = siwah_home() / "src"
    source.mkdir(parents=True)
    (source / "AGENTS.md").write_text("private guidance fixture", encoding="utf-8")
    session = store.create_session(cwd=str(source), model="mock/model-a")
    adapter = ScriptedAdapter([], config.providers["mock"])
    loop = make_loop(config, store, adapter)
    events = []

    async def emit(event, data):
        events.append((event, data))

    async def no_catalog(_model):
        pytest.fail("A private workspace must not trigger provider or guidance loading")

    monkeypatch.setattr(loop, "_warm_catalog", no_catalog)
    try:
        result = await loop.run(session, "inspect source", emit=emit)
        assert result.error and "private runtime" in result.error
        assert [kind for kind, _ in events] == ["error", "run.end"]
        assert not store.get_messages(session.id)
    finally:
        await loop.close_jobs()


def test_linked_workspace_guidance_and_memory_leave_private_targets_unread(
    tmp_path, store, monkeypatch
):
    workspace = tmp_path / "workspace"
    (workspace / ".siwah").mkdir(parents=True)
    private = siwah_home() / "src" / "fixture.md"
    private.parent.mkdir()
    private.write_text("private fixture", encoding="utf-8")
    paths = (workspace / "AGENTS.md", workspace / ".siwah" / "project.md")
    try:
        for path in paths:
            path.symlink_to(private)
    except OSError:
        original_resolve = Path.resolve

        def resolve(path, *args, **kwargs):
            if path in paths:
                return private
            return original_resolve(path, *args, **kwargs)

        monkeypatch.setattr(Path, "resolve", resolve)

    assert "private fixture" not in agents_context(workspace)
    assert read_memory(workspace).project.content == ""
    with pytest.raises(ValueError, match="protected path"):
        init_agents_file(workspace)
    with pytest.raises(ValueError, match="protected path"):
        write_memory(workspace, target="project", content="new sample")
    assert private.read_text(encoding="utf-8") == "private fixture"


@pytest.mark.asyncio
async def test_tool_results_and_offload_are_redacted_before_presentation(store, sample_repo):
    class FixtureTool(Tool):
        name = "fixture"
        description = ""
        parameters = {}

        async def run(self, context: ToolContext, **arguments) -> ToolResult:
            return ToolResult(
                ok=False,
                output=f"Before {_PAT}\nSecond credential {_APP_TOKEN}\n" + ("safe output\n" * 20),
                error=f"Failure {_PAT}",
                data={"nested": {"access_token": "opaqueFixtureValue0001"}},
            )

    context = _context(sample_repo, store=store)
    context.tool_call_id = "call_fixture"
    context.agent_config = context.agent_config.model_copy(update={"tool_output_limit": 80})
    result = await ToolRegistry([FixtureTool()]).execute("fixture", context, {})
    assert result.data and result.data["nested"]["access_token"] == "[REDACTED]"
    assert _PAT not in result.model_dump_json()
    assert _APP_TOKEN not in result.model_dump_json()
    saved = read_tool_output(context.session_id, context.tool_call_id)
    assert saved and _PAT not in saved and _APP_TOKEN not in saved and "[REDACTED]" in saved

    event_data = {"preview": f"tool output {_PAT}", "patch": f"+{_APP_TOKEN}"}
    event = await EventBus(context.session_id).publish("diff", event_data)
    assert event.data == {"preview": "tool output [REDACTED]", "patch": "+[REDACTED]"}
    assert event_data["patch"] == f"+{_APP_TOKEN}"


@pytest.mark.skipif(shutil.which("git") is None, reason="git is required")
def test_checkpoint_avoids_private_files_and_blocks_legacy_restore(
    store: Store, tmp_path, monkeypatch
):
    workspace = tmp_path / "workspace"
    home = workspace / "custom-local-state"
    (home / "src").mkdir(parents=True)
    monkeypatch.setenv("SIWAH_HOME", str(home))
    (home / "state.db").write_bytes(b"synthetic state")
    (home / "src" / "internal.py").write_text("fixture", encoding="utf-8")
    (workspace / "nested").mkdir()
    (workspace / ".gitignore").write_text("!**/.env\n", encoding="utf-8")
    (workspace / ".env").write_text("fixture", encoding="utf-8")
    (workspace / "nested" / ".env").write_text("fixture", encoding="utf-8")
    (workspace / "main.txt").write_text("ordinary user file", encoding="utf-8")
    session = store.create_session(cwd=str(workspace), model=None)
    manager = CheckpointManager(workspace, session.id, store=store)
    assert manager.initial()
    tracked = manager._git("ls-tree", "-r", "--name-only", "HEAD", capture=True).stdout.splitlines()
    assert set(tracked) == {".gitignore", "main.txt"}

    manager._git("add", "--force", "--", ".env")
    manager._git("commit", "--no-gpg-sign", "-m", "historical fixture")
    legacy = manager._git("rev-parse", "HEAD", capture=True).stdout.strip()
    (workspace / ".env").write_text("updated fixture", encoding="utf-8")
    assert manager.snapshot("after a local change") is None
    with pytest.raises(CheckpointError, match="tracks private files"):
        manager.restore(legacy)
    assert (workspace / ".env").read_text(encoding="utf-8") == "updated fixture"

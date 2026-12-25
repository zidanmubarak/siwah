from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from siwah.config import AgentConfig, PermissionsConfig, VerifyConfig
from siwah.core.storage import Store
from siwah.paths import trajectories_dir
from siwah.permissions.policy import PermissionPolicy
from siwah.tools.base import ToolContext

from .conftest import ScriptedAdapter, make_loop, outcome, tool_call


def _repo(tmp_path: Path, name: str) -> Path:
    repo = tmp_path / name
    repo.mkdir()
    (repo / "math_utils.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (repo / "check.py").write_text(
        "import sys\nfrom math_utils import add\nsys.exit(0 if add(2, 3) == 5 else 1)\n",
        encoding="utf-8",
    )
    python = Path(sys.executable).as_posix()
    (repo / "verify.toml").write_text(
        f"[commands]\ntest = '\"{python}\" check.py'\n", encoding="utf-8"
    )
    return repo


@pytest.mark.asyncio
async def test_verifier_loop_repairs_synthetic_failures(config, store: Store, tmp_path: Path):
    cfg = config.model_copy(
        update={
            "verify": VerifyConfig(auto=True, retry_flaky=False, max_repair_steps=2),
            "agent": config.agent.model_copy(update={"max_steps": 8}),
        }
    )

    async def approve(_request, _request_id):
        from siwah.permissions.policy import Approval

        return Approval(decision="once")

    async def emit(_event_type: str, _data: dict) -> None:
        return None

    passed = 0
    for index in range(5):
        repo = _repo(tmp_path, f"case-{index}")
        adapter = ScriptedAdapter(
            [
                outcome(
                    tool_calls=[
                        tool_call("read_file", {"path": "math_utils.py"}, f"read_{index}"),
                        tool_call(
                            "edit_file",
                            {
                                "path": "math_utils.py",
                                "old_string": "return a + b",
                                "new_string": "return a - b",
                            },
                            f"break_{index}",
                        ),
                    ]
                ),
                outcome(text="Done."),
                outcome(
                    tool_calls=[
                        tool_call(
                            "edit_file",
                            {
                                "path": "math_utils.py",
                                "old_string": "return a - b",
                                "new_string": "return a + b",
                            },
                            f"fix_{index}",
                        )
                    ]
                ),
                outcome(text="Fixed."),
            ],
            cfg.providers["mock"],
        )
        loop = make_loop(cfg, store, adapter)
        session = store.create_session(cwd=str(repo), model="mock/model-a")
        result = await loop.run(
            session,
            "Keep the verifier green",
            emit=emit,
            permission_resolver=approve,
        )
        if result.error is None and (repo / "math_utils.py").read_text().endswith("return a + b\n"):
            passed += 1

    assert passed >= 4, f"verifier repaired {passed}/5 synthetic cases"


@pytest.mark.asyncio
async def test_verifier_repair_notice_is_ephemeral_and_audited(
    config, store: Store, tmp_path: Path
):
    from siwah.permissions.policy import Approval

    cfg = config.model_copy(
        update={
            "verify": VerifyConfig(auto=True, retry_flaky=False, max_repair_steps=1),
            "agent": config.agent.model_copy(update={"max_steps": 8}),
        }
    )
    repo = _repo(tmp_path, "ephemeral-repair")
    adapter = ScriptedAdapter(
        [
            outcome(
                tool_calls=[
                    tool_call("read_file", {"path": "math_utils.py"}, "read"),
                    tool_call(
                        "edit_file",
                        {
                            "path": "math_utils.py",
                            "old_string": "return a + b",
                            "new_string": "return a - b",
                        },
                        "break",
                    ),
                ]
            ),
            outcome(text="Done."),
            outcome(
                tool_calls=[
                    tool_call(
                        "edit_file",
                        {
                            "path": "math_utils.py",
                            "old_string": "return a - b",
                            "new_string": "return a + b",
                        },
                        "fix",
                    )
                ]
            ),
            outcome(text="Fixed."),
        ],
        cfg.providers["mock"],
    )
    loop = make_loop(cfg, store, adapter)
    session = store.create_session(cwd=str(repo), model="mock/model-a")

    async def emit(_event_type: str, _data: dict) -> None:
        return None

    async def approve(_request, _request_id):
        return Approval(decision="once")

    result = await loop.run(session, "Fix it", emit=emit, permission_resolver=approve)
    assert result.error is None
    assert result.text == "Fixed."
    repair = "The verifier found a regression or could not finish a check."
    assert any(
        message.role == "system" and repair in (message.content or "")
        for message in adapter.requests[2].messages
    )
    stored = store.get_messages(session.id)
    assert any(
        message.role == "tool" and "Verifier: failed" in (message.content or "")
        for message in stored
    )
    assert not any(
        message.role == "system" and repair in (message.content or "") for message in stored
    )
    records = [
        json.loads(line)
        for line in (trajectories_dir() / f"{session.id}.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]
    assert any(
        record.get("type") == "runtime_notice"
        and record.get("kind") == "verifier_repair"
        and repair in str(record.get("content") or "")
        for record in records
    )
    assert any(
        record.get("type") == "verification" and record.get("verdict") == "failed"
        for record in records
    )


@pytest.mark.parametrize("last_edit_succeeds", [True, False])
async def test_verifier_runs_once_after_consecutive_file_calls(
    config, store: Store, tmp_path: Path, last_edit_succeeds: bool
):
    from siwah.permissions.policy import Approval

    cfg = config.model_copy(
        update={"verify": VerifyConfig(auto=True, retry_flaky=False, max_repair_steps=0)}
    )
    repo = _repo(tmp_path, "batch")
    adapter = ScriptedAdapter(
        [
            outcome(
                tool_calls=[
                    tool_call("read_file", {"path": "math_utils.py"}, "read"),
                    tool_call(
                        "write_file",
                        {"path": "math_utils.py", "content": "def add(a, b):\n    return a - b\n"},
                        "write",
                    ),
                    tool_call(
                        "edit_file",
                        {
                            "path": "math_utils.py",
                            "old_string": "return a - b" if last_edit_succeeds else "missing",
                            "new_string": "return a + b",
                        },
                        "edit",
                    ),
                ]
            ),
            outcome(text="Done."),
        ],
        cfg.providers["mock"],
    )
    session = store.create_session(cwd=str(repo), model="mock/model-a")
    statuses = []

    async def emit(event_type: str, data: dict) -> None:
        if event_type == "verifier":
            statuses.append(data["status"])

    async def approve(_request, _request_id):
        return Approval(decision="once")

    result = await make_loop(cfg, store, adapter).run(
        session, "Update math_utils.py", emit=emit, permission_resolver=approve
    )

    assert statuses == ["baseline", "running", "passed" if last_edit_succeeds else "failed"]
    assert result.steps == 2
    assert result.error == (None if last_edit_succeeds else "verification_failed")


@pytest.mark.asyncio
async def test_verifier_marks_a_flaky_failure(tmp_path: Path):
    from siwah.core.verify import Verifier

    repo = tmp_path / "flaky"
    repo.mkdir()
    python = Path(sys.executable).as_posix()
    (repo / "check.py").write_text(
        "from pathlib import Path\n"
        "counter = Path('count.txt')\n"
        "value = int(counter.read_text()) if counter.exists() else 0\n"
        "counter.write_text(str(value + 1))\n"
        "raise SystemExit(0 if value >= 1 else 1)\n",
        encoding="utf-8",
    )
    (repo / "verify.toml").write_text(
        f"[commands]\ntest = '\"{python}\" check.py'\n", encoding="utf-8"
    )
    context = ToolContext(
        workspace=repo,
        policy=PermissionPolicy(repo, PermissionsConfig(mode="yolo")),
        session_id="verifier-fixture",
        agent_config=AgentConfig(),
    )
    verifier = Verifier(
        repo, VerifyConfig(auto=True, retry_flaky=True), authorize=context.authorize
    )
    report = await verifier.run()
    assert report.status == "flaky"
    assert report.commands[0].flaky is True


@pytest.mark.asyncio
async def test_verifier_unavailable_does_not_block(tmp_path: Path):
    from siwah.core.verify import Verifier

    repo = tmp_path / "empty"
    repo.mkdir()
    report = await Verifier(repo, VerifyConfig(auto=True)).run()
    assert report.status == "unavailable"
    assert report.commands == []


@pytest.mark.asyncio
async def test_verifier_blocks_regression_even_if_model_calls_it_unrelated(
    config, store: Store, tmp_path: Path
):
    cfg = config.model_copy(
        update={
            "verify": VerifyConfig(auto=True, retry_flaky=False, max_repair_steps=1),
            "agent": config.agent.model_copy(update={"max_steps": 6}),
        }
    )
    repo = _repo(tmp_path, "blocked")
    adapter = ScriptedAdapter(
        [
            outcome(
                tool_calls=[
                    tool_call("read_file", {"path": "math_utils.py"}, "read"),
                    tool_call(
                        "edit_file",
                        {
                            "path": "math_utils.py",
                            "old_string": "return a + b",
                            "new_string": "return a - b",
                        },
                        "break",
                    ),
                ]
            ),
            outcome(text="Done."),
            outcome(text="The failure is unrelated. Done."),
        ],
        cfg.providers["mock"],
    )
    loop = make_loop(cfg, store, adapter)
    session = store.create_session(cwd=str(repo), model="mock/model-a")

    async def emit(_event_type: str, _data: dict) -> None:
        return None

    result = await loop.run(session, "Fix it", emit=emit)
    assert result.error == "verification_failed"
    updated = store.get_session(session.id)
    assert updated is not None
    assert updated.status == "error"


@pytest.mark.asyncio
async def test_manual_verify_clears_auto_failure_state(tmp_path: Path):
    from siwah.core.verify import VerifyReport
    from siwah.tools.verify import VerifyTool

    class FakeVerifier:
        async def run(self) -> VerifyReport:
            return VerifyReport(status="passed", summary="checks passed")

    repo = tmp_path / "repo"
    repo.mkdir()
    context = ToolContext(
        workspace=repo,
        policy=PermissionPolicy(repo, PermissionsConfig(mode="yolo")),
        session_id="manual-verify",
        agent_config=AgentConfig(),
        verifier=FakeVerifier(),  # type: ignore[arg-type]
    )
    context.verify_failed = True
    context.verify_pre_existing = False  # pyright: ignore[reportAttributeAccessIssue]
    context.verify_repair_attempts = 2
    context.verify_baseline = VerifyReport(status="passed", summary="baseline passed")

    result = await VerifyTool().run(context)

    assert result.ok
    assert result.error is None
    assert not context.verify_failed
    assert context.verify_pre_existing is False  # pyright: ignore[reportAttributeAccessIssue]
    assert context.verify_repair_attempts == 0
    assert context.verify_report is not None
    assert context.verify_report.status == "passed"
    assert result.data == {"status": "passed", "verdict": "passed", "commands": []}


@pytest.mark.asyncio
async def test_manual_verify_recognizes_pre_existing_failure(tmp_path: Path):
    from siwah.core.verify import VerifyCommandResult, VerifyReport
    from siwah.tools.verify import VerifyTool

    repo = tmp_path / "repo"
    repo.mkdir()
    failure = VerifyCommandResult(
        name="test",
        command="pytest -q",
        ok=False,
        exit_code=1,
        output="FAILED tests/test_x.py::test_alpha",
        failure_fingerprint="same-fingerprint",
    )
    baseline = VerifyReport(status="failed", commands=[failure], summary="Verifier: failed")
    current = VerifyReport(status="failed", commands=[failure], summary="Verifier: failed")

    class FakeVerifier:
        async def run(self) -> VerifyReport:
            return current

    context = ToolContext(
        workspace=repo,
        policy=PermissionPolicy(repo, PermissionsConfig(mode="yolo")),
        session_id="manual-verify",
        agent_config=AgentConfig(),
        verifier=FakeVerifier(),  # type: ignore[arg-type]
    )
    context.verify_baseline = baseline
    context.verify_failed = True
    context.verify_pre_existing = False  # pyright: ignore[reportAttributeAccessIssue]
    context.verify_repair_attempts = 1

    result = await VerifyTool().run(context)

    assert result.ok is True
    assert result.error is None
    assert context.verify_pre_existing is True  # pyright: ignore[reportAttributeAccessIssue]
    assert context.verify_failed is False
    assert context.verify_repair_attempts == 0
    assert context.verify_report is not None
    assert context.verify_report.status == "failed"
    assert result.data is not None
    assert result.data["verdict"] == "pre_existing"


@pytest.mark.parametrize(
    ("lockfiles", "runner"),
    [
        ((), "npm"),
        (("bun.lock",), "bun"),
        (("bun.lockb",), "bun"),
        (("pnpm-lock.yaml",), "pnpm"),
        (("yarn.lock",), "yarn"),
        (("bun.lock", "pnpm-lock.yaml"), "bun"),
        (("pnpm-lock.yaml", "yarn.lock"), "pnpm"),
    ],
)
def test_detect_js_runner_follows_lockfile(
    tmp_path: Path, monkeypatch, lockfiles: tuple[str, ...], runner: str
):
    from siwah.core.verify import _detect_commands

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "package.json").write_text(
        json.dumps({"scripts": {"test": "vitest run", "lint": "eslint ."}}), encoding="utf-8"
    )
    for name in lockfiles:
        (repo / name).write_text("", encoding="utf-8")
    monkeypatch.setattr(
        "siwah.core.verify.shutil.which",
        lambda name: f"/tools/{name}" if name == runner else None,
    )

    commands = {command.name: command.command for command in _detect_commands(repo)}

    assert commands["test"] == f"{runner} run test"
    assert commands["lint"] == f"{runner} run lint"


def test_detect_php_composer_or_phpunit(tmp_path: Path, monkeypatch):
    from siwah.core.verify import _detect_commands

    composer_repo = tmp_path / "composer"
    composer_repo.mkdir()
    (composer_repo / "composer.json").write_text(
        json.dumps(
            {
                "scripts": {
                    "test": "phpunit",
                    "lint": "phpcs",
                    "analyse": "phpstan analyse",
                    "analyze": "phpstan analyse",
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "siwah.core.verify.shutil.which",
        lambda name: f"/tools/{name}" if name in {"composer", "php"} else None,
    )

    commands = {command.name: command.command for command in _detect_commands(composer_repo)}

    assert commands["test"] == "composer run-script test"
    assert commands["lint"] == "composer run-script lint"
    assert commands["analyse"] == "composer run-script analyse"
    assert commands["analyze"] == "composer run-script analyze"

    phpunit_repo = tmp_path / "phpunit"
    phpunit_repo.mkdir()
    (phpunit_repo / "composer.json").write_text(
        json.dumps({"scripts": {"post-install": "echo done"}}), encoding="utf-8"
    )
    phpunit = phpunit_repo / "vendor" / "bin" / "phpunit"
    phpunit.parent.mkdir(parents=True)
    phpunit.write_text("#!/usr/bin/env php\n", encoding="utf-8")
    monkeypatch.setattr(
        "siwah.core.verify.shutil.which",
        lambda name: "/tools/php" if name == "php" else None,
    )

    commands = {command.name: command.command for command in _detect_commands(phpunit_repo)}

    assert commands["test"] == "php vendor/bin/phpunit"


@pytest.mark.asyncio
async def test_failure_excerpt_keeps_early_failure_name(tmp_path: Path):
    from siwah.core.verify import Verifier, extract_failure_excerpt

    output = "FAILED tests/test_x.py::test_alpha\n" + "noise " * 4000
    excerpt = extract_failure_excerpt(output, 500)
    assert "test_alpha" in excerpt
    assert len(excerpt) < len(output)

    repo = tmp_path / "excerpt"
    repo.mkdir()
    python = Path(sys.executable).as_posix()
    (repo / "noisy.py").write_text(
        "print('FAILED tests/test_x.py::test_alpha')\n"
        "print('noise ' * 4000)\n"
        "raise SystemExit(1)\n",
        encoding="utf-8",
    )
    (repo / "verify.toml").write_text(
        f"[commands]\ntest = '\"{python}\" noisy.py'\n", encoding="utf-8"
    )
    context = ToolContext(
        workspace=repo,
        policy=PermissionPolicy(repo, PermissionsConfig(mode="yolo")),
        session_id="verifier-excerpt",
        agent_config=AgentConfig(),
    )
    verifier = Verifier(
        repo, VerifyConfig(auto=True, retry_flaky=False), authorize=context.authorize
    )
    report = await verifier.run()
    assert report.status == "failed"
    assert "test_alpha" in report.summary

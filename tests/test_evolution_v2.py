from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from siwah.adapt.state import load_state, save_state, state_path
from siwah.canary_feed import record_session_canary, record_surface_canary
from siwah.config import CanaryConfig, Config, GateConfig
from siwah.eval.models import EvalMetrics
from siwah.kernel.candidates import EvolutionState
from siwah.kernel.gate import evaluate_gate
from siwah.paths import harness_dir

from .test_server import make_runtime


def _metrics(passed: int, tasks: int = 10, *, allowance: float = 0.1, steps: int = 20):
    return EvalMetrics(
        tasks=tasks,
        passed=passed,
        pass_rate=passed / tasks,
        steps=steps,
        allowance=allowance,
    )


def test_default_gate_keeps_legacy_behavior():
    decision = evaluate_gate(_metrics(7), _metrics(9), GateConfig())
    assert decision.accepted
    assert "statistical_gain" not in decision.checks
    assert decision.delta_interval is None


def test_statistical_gate_rejects_small_sample_gain_and_accepts_large_sample():
    config = GateConfig(statistical_confidence=0.95)
    small = evaluate_gate(_metrics(7), _metrics(9), config)
    assert not small.accepted
    assert small.checks["statistical_gain"] is False
    assert small.delta_interval is not None
    assert any("not statistically significant" in reason for reason in small.reasons)

    large = evaluate_gate(_metrics(70, 100), _metrics(85, 100), config)
    assert large.accepted, large.reasons
    assert large.checks["statistical_gain"] is True
    assert large.statistical_significant is True
    assert large.delta_interval is not None and large.delta_interval[0] > 0
    assert large.statistical_confidence == 0.95

    steps_only = evaluate_gate(_metrics(8, steps=20), _metrics(8, steps=17), config)
    assert steps_only.accepted
    assert steps_only.checks["statistical_gain"] is True

    empty = evaluate_gate(
        EvalMetrics(tasks=0, passed=0, pass_rate=0.0),
        _metrics(9),
        config,
    )
    assert not empty.accepted
    assert any("non-empty baseline and candidate tasks" in reason for reason in empty.reasons)


def test_statistical_confidence_bounds_are_validated():
    with pytest.raises(ValueError):
        GateConfig(statistical_confidence=1.0)
    with pytest.raises(ValueError):
        GateConfig(statistical_confidence=-0.1)


def test_canary_surface_feeds_pending_sample(tmp_path, monkeypatch):
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path))
    monkeypatch.delenv("SIWAH_CONFIG", raising=False)
    harness_dir().mkdir(parents=True, exist_ok=True)
    assert (
        record_surface_canary(
            Config(canary=CanaryConfig(sessions=10)),
            "ses_idle",
            surface="cli",
            tools=2,
            errors=0,
            corrected=False,
            aborted=False,
            allowance=0.01,
        )
        is None
    )

    save_state(EvolutionState(status="canary", tag="evo-7", canary_tag="evo-7", canary_samples=[]))
    report = record_surface_canary(
        Config(canary=CanaryConfig(sessions=10)),
        "ses_cli",
        surface="cli",
        tools=4,
        errors=1,
        corrected=True,
        aborted=False,
        allowance=0.25,
    )
    assert report is not None
    assert report["ok"] is True
    assert report["tag"] == "evo-7"
    assert report["surface"] == "cli"
    assert report["sessions"] == 1
    state = load_state()
    assert len(state.canary_samples) == 1
    sample = state.canary_samples[0]
    assert sample["session_id"] == "cli:ses_cli"
    assert sample["tool_error_rate"] == pytest.approx(0.25)
    assert sample["correction_rate"] == 1.0
    assert sample["allowance"] == pytest.approx(0.25)

    audit_path = tmp_path / "audit.jsonl"
    kinds = []
    for line in audit_path.read_text(encoding="utf-8").splitlines():
        entry = json.loads(line)
        kinds.append(entry.get("event") or entry.get("kind"))
    assert "evolve.canary_surface" in kinds
    assert state_path() == tmp_path / "evolution.json"


def test_session_canary_helper_handles_ultra_attempt_sessions(tmp_path, monkeypatch, store):
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path))
    monkeypatch.delenv("SIWAH_CONFIG", raising=False)
    harness_dir().mkdir(parents=True, exist_ok=True)
    save_state(EvolutionState(status="canary", tag="evo-8", canary_tag="evo-8", canary_samples=[]))
    session = store.create_session(cwd=str(tmp_path), model="mock/model-a")
    store.record_tool_call(
        session_id=session.id,
        tool_call_id="call_ok",
        message_id=None,
        name="read_file",
        arguments={},
        result={"ok": True},
        status="ok",
    )
    store.record_tool_call(
        session_id=session.id,
        tool_call_id="call_err",
        message_id=None,
        name="bash",
        arguments={},
        result={"ok": False},
        status="error",
    )
    result = SimpleNamespace(
        text="That is wrong, try again",
        usage=SimpleNamespace(allowance=0.4),
        aborted=False,
    )
    report = record_session_canary(
        Config(canary=CanaryConfig(sessions=10)),
        store,
        session.id,
        result,
        surface="cli-ultra",
    )
    assert report is not None
    assert report["surface"] == "cli-ultra"
    sample = load_state().canary_samples[0]
    assert sample["session_id"] == f"cli-ultra:{session.id}"
    assert sample["tool_error_rate"] == 0.5
    assert sample["correction_rate"] == 1.0
    assert sample["allowance"] == 0.4


@pytest.mark.asyncio
async def test_evolution_diff_endpoint_returns_tag_diff(tmp_path, monkeypatch, config, store):
    import shutil
    import subprocess

    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path))
    repo = tmp_path / "harness"
    repo.mkdir()
    (repo / "prompts").mkdir()

    def git(*args):
        return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True)

    git("init", "-q")
    git("config", "user.name", "siwah")
    git("config", "user.email", "siwah@localhost")
    (repo / "prompts" / "system.md").write_text("one\n", encoding="utf-8")
    git("add", "-A")
    git("commit", "-q", "-m", "one")
    git("tag", "evo-1")
    (repo / "prompts" / "system.md").write_text("one\ntwo\n", encoding="utf-8")
    git("add", "-A")
    git("commit", "-q", "-m", "two")
    git("tag", "evo-2")

    runtime = await make_runtime(config, store, tmp_path)
    try:
        payload = runtime.evolution_diff("evo-2")
        assert payload["tag"] == "evo-2"
        assert payload["previous_tag"] == "evo-1"
        assert "+two" in payload["diff"]
        with pytest.raises(ValueError, match="invalid evolution tag"):
            runtime.evolution_diff("../bad tag")
        import httpx

        from siwah.server.app import create_app

        app = create_app(config, runtime=runtime, token="test-token")
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(
                "/v1/evolution/diff?tag=evo-2",
                headers={"Authorization": "Bearer test-token"},
            )
        assert response.status_code == 200
        assert "+two" in response.json()["diff"]
    finally:
        await runtime.close()

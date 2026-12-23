from __future__ import annotations

import json

import pytest

from siwah.adapt.state import load_state, save_state, state_path
from siwah.canary_feed import record_surface_canary
from siwah.config import CanaryConfig, Config, GateConfig
from siwah.eval.models import EvalMetrics
from siwah.kernel.candidates import EvolutionState
from siwah.kernel.gate import evaluate_gate
from siwah.paths import harness_dir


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

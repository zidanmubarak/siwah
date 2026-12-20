from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from siwah.adapt.promoter import HarnessRepository
from siwah.adapt.state import load_state, save_state
from siwah.config import CanaryConfig, Config
from siwah.core.storage import Store
from siwah.kernel.candidates import EvolutionState
from siwah.server.runtime import DaemonRuntime


@pytest.mark.asyncio
async def test_daemon_canary_sample_rolls_back_a_regressing_harness(tmp_path: Path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("SIWAH_HOME", str(home))
    harness = home / "harness"
    (harness / "prompts").mkdir(parents=True)
    prompt = harness / "prompts" / "system.md"
    prompt.write_text("baseline prompt\n", encoding="utf-8")
    repo = HarnessRepository(harness)
    repo.ensure()
    baseline = repo.head()
    prompt.write_text("promoted prompt\n", encoding="utf-8")
    repo.commit("promote", paths=["prompts/system.md"])
    repo.tag("evo-1")
    save_state(
        EvolutionState(
            tag="evo-1",
            status="canary",
            canary_tag="evo-1",
            canary_previous_commit=baseline,
            canary_samples=[],
        )
    )

    runtime = DaemonRuntime(
        Config(canary=CanaryConfig(sessions=1)), store=Store(tmp_path / "state.db")
    )
    session = runtime.store.create_session(cwd=str(tmp_path), model="mock/model-a")
    events: list[tuple[str, dict[str, Any]]] = []

    async def emit(event: str, data: dict[str, Any]) -> None:
        events.append((event, data))

    try:
        decision = await runtime._record_canary_sample(
            session,
            tools=4,
            errors=3,
            corrected=False,
            aborted=False,
            allowance=0.1,
            emit=emit,
        )
    finally:
        await runtime.close()

    assert decision is not None
    assert decision.ok is False
    assert prompt.read_text(encoding="utf-8") == "baseline prompt\n"
    assert load_state().status == "rolled_back"
    assert events[-1][0] == "evolution.event"
    assert events[-1][1]["kind"] == "canary_rollback"
    assert events[-1][1]["tag"] == "evo-1"

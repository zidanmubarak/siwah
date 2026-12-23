"""Post-promotion canary tracking for Level 2 core promotions."""

from __future__ import annotations

import contextlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .config import Config
from .kernel import repo_root
from .kernel.audit import audit_event
from .kernel.canary import CanaryBaseline, CanaryMonitor
from .kernel.candidates import CanarySample
from .kernel.level2 import CoreRepository
from .paths import siwah_home, write_private


def core_canary_path() -> Path:
    return siwah_home() / "core-canary.json"


def _load(path: Path | None = None) -> dict[str, Any] | None:
    target = path or core_canary_path()
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict) or not payload.get("tag"):
        return None
    return payload


def _save(state: dict[str, Any], path: Path | None = None) -> None:
    target = path or core_canary_path()
    write_private(target, json.dumps(state, indent=2, ensure_ascii=False) + "\n")


def start_core_canary(
    tag: str,
    commit: str,
    previous_commit: str,
    *,
    repo_path: Path | None = None,
) -> Path:
    """Begin monitoring sessions after a Level 2 promotion."""

    state = {
        "tag": tag,
        "commit": commit,
        "previous_commit": previous_commit,
        "repo": str((repo_path or repo_root()).resolve()),
        "started_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "samples": [],
    }
    target = core_canary_path()
    _save(state, target)
    return target


def active_core_canary() -> dict[str, Any] | None:
    return _load()


def record_core_canary(
    config: Config,
    session_id: str,
    *,
    surface: str,
    tools: int,
    errors: int,
    corrected: bool,
    aborted: bool,
    allowance: float,
) -> dict[str, Any] | None:
    """Feed one completed run into the active Level 2 canary."""

    state = _load()
    if state is None:
        return None
    sample = CanarySample(
        session_id=f"core:{surface}:{session_id}",
        tool_error_rate=(errors / tools) if tools else 0.0,
        correction_rate=1.0 if corrected else 0.0,
        abort_rate=1.0 if aborted else 0.0,
        allowance=max(0.0, float(allowance)),
    )
    samples = [item for item in state.get("samples", []) if isinstance(item, dict)]
    samples.append(sample.model_dump(mode="json"))
    sessions = max(1, int(config.canary.sessions))
    if len(samples) < sessions:
        state["samples"] = samples
        _save(state)
        return {
            "ok": True,
            "core": True,
            "tag": state["tag"],
            "surface": surface,
            "reasons": [f"waiting for {sessions} sessions"],
            "sessions": len(samples),
            "rolled_back": False,
        }
    monitor = CanaryMonitor(config.canary, CanaryBaseline())
    for item in samples:
        try:
            monitor.record(CanarySample.model_validate(item))
        except ValueError:
            continue
    decision = monitor.evaluate()
    report: dict[str, Any] = {
        "ok": decision.ok,
        "core": True,
        "tag": state["tag"],
        "surface": surface,
        "reasons": list(decision.reasons),
        "sessions": decision.sessions,
        "rolled_back": False,
    }
    audit_event(
        "evolve.core_canary",
        {
            "tag": state["tag"],
            "ok": decision.ok,
            "reasons": decision.reasons,
            "sessions": decision.sessions,
        },
    )
    if not decision.ok:
        previous = str(state.get("previous_commit") or "")
        try:
            repo = CoreRepository(str(state.get("repo") or repo_root()))
            if previous:
                repo.rollback(previous, tag=str(state["tag"]))
            report["rolled_back"] = True
            audit_event(
                "evolve.core_canary_rollback",
                {"tag": state["tag"], "ok": True, "reason": "; ".join(decision.reasons)},
            )
        except Exception as exc:
            report["error"] = str(exc)
            report["rolled_back"] = False
            audit_event(
                "evolve.core_canary_rollback",
                {"tag": state["tag"], "ok": False, "reason": str(exc)},
            )
    with contextlib.suppress(OSError):
        core_canary_path().unlink(missing_ok=True)
    return report


__all__ = [
    "active_core_canary",
    "core_canary_path",
    "record_core_canary",
    "start_core_canary",
]

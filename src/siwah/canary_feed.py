"""Feed non-daemon run surfaces into the active evolution canary."""

from __future__ import annotations

from typing import Any

from .adapt.promoter import HarnessRepository, Promoter
from .adapt.state import load_state, state_path
from .adapt.synthetic import SeedProposer, SeedReflector, seed_prober
from .config import Config
from .kernel.audit import audit_event
from .kernel.budget import BudgetGovernor
from .kernel.candidates import CanarySample
from .kernel.evolution import EvolutionEngine
from .paths import harness_dir


def record_session_canary(
    config: Config,
    store: Any,
    session_id: str,
    result: Any,
    *,
    surface: str,
) -> dict[str, Any] | None:
    """Derive a canary sample from a completed run and its stored tool calls."""

    from .adapt.observer import _CORRECTION_HINTS

    calls = store.get_tool_calls(session_id)
    errors = sum(
        1
        for call in calls
        if call.get("status") == "error"
        or (isinstance(call.get("result"), dict) and call["result"].get("ok") is False)
    )
    text = str(getattr(result, "text", "") or "").casefold()
    corrected = any(hint in text for hint in _CORRECTION_HINTS)
    usage = getattr(result, "usage", None)
    allowance = float(getattr(usage, "allowance", 0.0) or 0.0)
    return record_surface_canary(
        config,
        session_id,
        surface=surface,
        tools=len(calls),
        errors=errors,
        corrected=corrected,
        aborted=bool(getattr(result, "aborted", False)),
        allowance=allowance,
    )


def record_surface_canary(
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
    """Record one completed run when a promotion canary is active.

    Returns ``None`` when no canary is active. Errors are reported as an
    ``ok: False`` dictionary rather than raising into the run path.
    """

    from .core_canary import record_core_canary

    core_report = record_core_canary(
        config,
        session_id,
        surface=surface,
        tools=tools,
        errors=errors,
        corrected=corrected,
        aborted=aborted,
        allowance=allowance,
    )
    state = load_state()
    if state.status != "canary" or not state.canary_tag:
        return core_report
    sample = CanarySample(
        session_id=f"{surface}:{session_id}",
        tool_error_rate=(errors / tools) if tools else 0.0,
        correction_rate=1.0 if corrected else 0.0,
        abort_rate=1.0 if aborted else 0.0,
        allowance=max(0.0, allowance),
    )
    try:
        engine = EvolutionEngine(
            harness_dir(),
            reflector=SeedReflector(),
            proposer=SeedProposer(str(harness_dir())),
            prober=seed_prober(),
            promoter=Promoter(HarnessRepository(harness_dir())),
            governor=BudgetGovernor(config.budget),
            gate=config.gate,
            canary=config.canary,
            model="canary",
            state_file=state_path(),
        )
        decision = engine.record_canary(sample)
    except Exception as exc:
        report = {
            "ok": False,
            "tag": state.canary_tag,
            "surface": surface,
            "error": str(exc),
            "reasons": [],
            "sessions": 0,
            "rolled_back": False,
        }
        audit_event(
            "evolve.canary_surface",
            {
                "surface": surface,
                "session_id": session_id,
                "tag": state.canary_tag,
                "ok": False,
                "error": str(exc),
            },
        )
        return report
    report = {
        "ok": decision.ok,
        "tag": state.canary_tag,
        "surface": surface,
        "reasons": list(decision.reasons),
        "sessions": decision.sessions,
        "rolled_back": (not decision.ok) and bool(state.canary_tag),
    }
    audit_event(
        "evolve.canary_surface",
        {
            "surface": surface,
            "session_id": session_id,
            "tag": state.canary_tag,
            "ok": decision.ok,
            "sessions": decision.sessions,
        },
    )
    return report


__all__ = ["record_session_canary", "record_surface_canary"]

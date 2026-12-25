from __future__ import annotations

from pathlib import Path

import pytest

from siwah.config import ContextConfig, RolesConfig
from siwah.core.context import (
    SUMMARY_SECTIONS,
    fit_summary,
    merge_compaction_summary,
    parse_summary_sections,
)
from siwah.core.storage import Store
from siwah.core.types import Message, StreamOutcome, Usage

from .conftest import ScriptedAdapter, make_loop, outcome
from .test_server import make_runtime


def _fallback() -> str:
    return "\n\n".join(
        [
            "## Goal\nFix the parser",
            "## Decisions\n- keep public API",
            "## Files touched\n- src/parser.py",
            "## Todos\n- [in_progress] add regression test",
            "## Open errors\n- test_parser failed",
        ]
    )


def test_merge_compaction_summary_merges_previous_sections_without_nesting():
    first, _ = merge_compaction_summary(
        "## Goal\nRewrite UI\n\n## Decisions\n- keep API",
        _fallback(),
        previous="Prior decision: retain compatibility",
    )
    second, _ = merge_compaction_summary(
        "## Goal\nRewrite UI v2\n\n## Decisions\n- keep API\n- add smoke test",
        _fallback().replace("src/parser.py", "src/new.py"),
        previous=first,
    )
    assert second.count("## Previous context") == 1
    assert "## Previous context\nPrior decision: retain compatibility" in second
    assert "## Previous context\n## Previous context" not in second
    assert second.count("## Goal") == 1
    assert "src/parser.py" in second
    assert "src/new.py" in second
    assert "keep API" in second and "add smoke test" in second


def test_merge_compaction_summary_keeps_prior_goal_and_files_for_empty_live_update():
    first, _ = merge_compaction_summary(
        "## Goal\nRewrite UI\n\n## Decisions\n- keep API", _fallback()
    )
    merged, _missing = merge_compaction_summary(
        "## Decisions\n- add smoke test",
        "## Goal\n(not captured)\n\n## Decisions\n(none)\n\n## Files touched\n(none)\n\n"
        "## Todos\n(none)\n\n## Open errors\n(none)",
        previous=first,
    )
    assert "## Goal\nRewrite UI" in merged
    assert "src/parser.py" in merged
    assert "keep API" in merged and "add smoke test" in merged


def test_fit_summary_trims_previous_context_and_keeps_latest_sections():
    previous = "\n".join(f"- old note {index} " + "x" * 80 for index in range(20))
    summary = "\n\n".join(
        [
            "## Previous context\n" + previous,
            "## Goal\nShip the fix",
            "## Decisions\n- keep current decision",
            "## Files touched\n- src/current.py",
            "## Todos\n- [done] done item",
            "## Open errors\n- none",
        ]
    )
    fitted = fit_summary(summary, 500)
    assert len(fitted) <= 500
    for section in SUMMARY_SECTIONS:
        assert f"## {section}" in fitted
    assert "Ship the fix" in fitted
    assert "src/current.py" in fitted
    assert len(fitted) < len(summary)


def test_parse_summary_sections_aliases_and_unknown_headings():
    parsed = parse_summary_sections(
        "## Goal\ng\n\n## Files\nf.py\n\n## Notes\nignored\n\n## Files touched\nreal.py"
    )
    assert parsed == {"Goal": "g", "Files touched": "f.py"}


def test_merge_compaction_summary_fills_missing_sections_and_preserves_previous():
    merged, missing = merge_compaction_summary(
        "## Goal\nModel goal\n\n## Decisions\n- model decision",
        _fallback(),
        previous="Prior decision: retain the compatibility API",
    )
    assert missing == ["Files touched", "Todos", "Open errors"]
    assert merged.startswith("## Previous context\nPrior decision: retain the compatibility API")
    assert "Model goal" in merged and "model decision" in merged
    assert "src/parser.py" in merged
    assert "[in_progress] add regression test" in merged
    assert "test_parser failed" in merged
    for section in SUMMARY_SECTIONS:
        assert f"## {section}" in merged

    junk, missing_junk = merge_compaction_summary("A compact summary", _fallback())
    assert missing_junk == list(SUMMARY_SECTIONS)
    assert "Fix the parser" in junk
    assert "A compact summary" not in junk

    valid, missing_valid = merge_compaction_summary(_fallback(), _fallback())
    assert missing_valid == []
    assert "Fix the parser" in valid


def test_fit_summary_keeps_sections_within_budget():
    body = "\n\n".join(
        [
            "## Goal\n" + "goal " * 30,
            "## Decisions\n" + "\n".join(f"- decision {index} " + "x" * 30 for index in range(12)),
            "## Files touched\n" + "\n".join(f"- file_{index}.py" for index in range(20)),
            "## Todos\n- [pending] task one\n- [done] task two",
            "## Open errors\n- failed run " + "e" * 60,
        ]
    )
    for limit in (120, 240, 500):
        fitted = fit_summary(body, limit)
        assert len(fitted) <= limit
        for section in SUMMARY_SECTIONS:
            assert f"## {section}" in fitted

    tiny = fit_summary(body, 40)
    assert len(tiny) <= 40


@pytest.mark.asyncio
async def test_loop_compaction_validates_model_summary_and_keeps_previous(
    config, store: Store, sample_repo: Path
):
    class PartialAdapter(ScriptedAdapter):
        async def stream_chat(self, request, *, session_id, emit):
            system = request.messages[0].content or "" if request.messages else ""
            if "compact a coding-agent transcript" in system:
                self.requests.append(request)
                return StreamOutcome(
                    provider="mock",
                    model="model-a",
                    text="## Goal\nCompacted goal\n\n## Decisions\n- keep it short",
                    usage=Usage(input_tokens=10, output_tokens=5),
                    finish_reason="stop",
                )
            return await super().stream_chat(request, session_id=session_id, emit=emit)

    cfg = config.model_copy(
        update={
            "roles": RolesConfig(main="mock/model-a", fast="mock/model-a"),
            "context": ContextConfig(
                keep_recent_tool_results=2,
                auto_compact_percent=10,
                max_context_tokens=1000,
            ),
            "agent": config.agent.model_copy(update={"max_steps": 4}),
        }
    )
    adapter = PartialAdapter([outcome(text="Done.")], cfg.providers["mock"])
    loop = make_loop(cfg, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    store.set_context_summary(session.id, "Earlier decision: retain API", 0)
    events: list[tuple[str, dict]] = []

    async def emit(event_type: str, data: dict) -> None:
        if event_type == "context.compact":
            events.append((event_type, data))

    result = await loop.run(session, "Compact with partial model output", emit=emit)
    assert result.error is None
    updated = store.get_session(session.id)
    assert updated is not None
    summary = str(updated.metadata.get("context_summary") or "")
    assert "## Previous context\nEarlier decision: retain API" in summary
    assert "Compacted goal" in summary
    for section in SUMMARY_SECTIONS:
        assert f"## {section}" in summary
    assert events, "expected a context.compact event"
    assert events[-1][1]["source"] == "model"
    assert set(events[-1][1]["missing_sections"]) == {"Files touched", "Todos", "Open errors"}


@pytest.mark.asyncio
async def test_manual_compaction_rejects_unstructured_fast_output(
    config, store: Store, sample_repo: Path, monkeypatch
):
    config.roles.fast = "mock/model-a"
    runtime = await make_runtime(config, store, sample_repo)
    session = runtime.create_session(cwd=str(sample_repo), model="mock/model-a")
    store.set_context_summary(session.id, "Prior decision: keep API", 0)
    store.append_message(session.id, Message(role="user", content="Keep the original goal"))

    async def junk_stream(_role, **_kwargs):
        return StreamOutcome(provider="mock", model="model-a", text="A compact summary")

    monkeypatch.setattr(runtime.router, "stream", junk_stream)
    try:
        result = await runtime.compact_session(session.id)
        summary = result["summary"]
        assert "A compact summary" not in summary
        assert "Prior decision: keep API" in summary
        assert "Keep the original goal" in summary
        for section in SUMMARY_SECTIONS:
            assert f"## {section}" in summary
    finally:
        await runtime.close()

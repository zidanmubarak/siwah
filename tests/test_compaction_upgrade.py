from __future__ import annotations

from pathlib import Path

import pytest

from siwah.config import ConfigError, ContextConfig, RolesConfig
from siwah.core.compaction import compact_messages, is_context_length_error
from siwah.core.context import (
    SUMMARY_SECTIONS,
    compaction_prompt,
    fallback_summary,
    fit_summary,
    merge_compaction_summary,
    parse_summary_sections,
)
from siwah.core.storage import Store
from siwah.core.task_budget import TaskBudgetExceeded
from siwah.core.types import Message, StreamOutcome, Usage
from siwah.providers.base import ProviderError

from .conftest import ScriptedAdapter, make_loop, outcome, tool_call
from .test_server import make_runtime


def _fallback() -> str:
    return "\n\n".join(
        [
            "## Goal\nFix the parser",
            "## User constraints\n- Never break the public API",
            "## Decisions\n- keep public API",
            "## Files touched\n- src/parser.py",
            "## Todos\n- [in_progress] add regression test",
            "## Verification\nstatus: failed; verdict: failed; failing commands: pytest",
            "## Open errors\n- test_parser failed",
            "## Current state\nparser fix in progress",
            "## Next step\nrun pytest",
        ]
    )


def test_extended_sections_present_in_fallback_and_merge():
    messages = [
        Message(role="user", content="Fix the parser"),
        Message(role="user", content="Do not break the public API"),
        Message(role="assistant", content="I will edit src/parser.py"),
        Message(
            role="assistant",
            tool_calls=[
                tool_call("write_file", {"path": "src/parser.py", "content": "x"}, "call_w")
            ],
        ),
        Message(role="tool", content="error: parser failed", tool_call_id="call_w"),
    ]
    working_memory = {
        "goal": "Fix the parser",
        "constraints": ["Do not break the public API"],
        "files": [{"path": "src/parser.py", "operation": "write_file", "step": 1}],
        "todos": [{"id": "1", "content": "add regression test", "status": "pending"}],
        "verification": {
            "status": "failed",
            "verdict": "failed",
            "failing_commands": ["pytest tests/test_parser.py"],
        },
        "current_state": "parser edited",
        "next_step": "run pytest",
    }
    summary = fallback_summary(
        messages,
        "- [pending] add regression test",
        working_memory=working_memory,
        verification_text="pytest failed: assertion error",
    )
    positions = [summary.index(f"## {section}") for section in SUMMARY_SECTIONS]
    assert positions == sorted(positions)
    assert "Fix the parser" in summary
    assert "Do not break the public API" in summary
    assert "I will edit src/parser.py" in summary
    assert "src/parser.py" in summary
    assert "add regression test" in summary
    assert "pytest failed: assertion error" in summary
    assert "parser failed" in summary
    assert "parser edited" in summary
    assert "run pytest" in summary

    legacy_previous = "\n\n".join(
        [
            "Prior decision: keep legacy behavior",
            "## Goal\nLegacy goal",
            "## Decisions\n- legacy decision",
            "## Files touched\n- legacy.py",
            "## Todos\n- [pending] legacy todo",
            "## Open errors\n- legacy error",
        ]
    )
    fallback = "\n\n".join(
        [
            "## Goal\n(not captured)",
            "## User constraints\n- model constraint",
            "## Decisions\n- current decision",
            "## Files touched\n(none)",
            "## Todos\n- [pending] current todo",
            "## Verification\nstatus: passed; verdict: passed",
            "## Open errors\n(none)",
            "## Current state\ncurrent work",
            "## Next step\nverify",
        ]
    )
    merged, _missing = merge_compaction_summary(
        "## Goal\n(not captured)\n\n## Decisions\n- new decision",
        fallback,
        previous=legacy_previous,
    )
    assert "Legacy goal" in merged
    assert "legacy.py" in merged
    assert "legacy decision" in merged and "new decision" in merged
    assert "current todo" in merged
    assert "status: passed" in merged
    assert "current work" in merged and "verify" in merged
    assert merged.count("## Previous context") == 1
    for section in SUMMARY_SECTIONS:
        assert merged.count(f"## {section}") == 1
    merged_again, _ = merge_compaction_summary(merged, fallback, previous=merged)
    assert merged_again.count("## Previous context") == 1
    for section in SUMMARY_SECTIONS:
        assert merged_again.count(f"## {section}") == 1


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
    assert "add regression test" in merged


def test_fit_summary_trims_previous_context_and_keeps_latest_sections():
    previous = "\n".join(f"- old note {index} " + "x" * 80 for index in range(20))
    summary = "\n\n".join(
        [
            "## Previous context\n" + previous,
            "## Goal\nShip the fix",
            "## User constraints\n- Keep the API",
            "## Decisions\n- keep current decision",
            "## Files touched\n- src/current.py",
            "## Todos\n- [done] done item",
            "## Verification\nstatus: passed; verdict: passed",
            "## Open errors\n- none",
            "## Current state\nready to ship",
            "## Next step\ncommit",
        ]
    )
    fitted = fit_summary(summary, 600)
    assert len(fitted) <= 600
    for section in SUMMARY_SECTIONS:
        assert f"## {section}" in fitted
    assert "Ship the fix" in fitted
    assert "src/current.py" in fitted
    assert len(fitted) < len(summary)


def test_compaction_prompt_samples_categories_without_losing_early_goal():
    secret = "sk-" + "testcredential" * 4
    messages = [
        Message(role="user", content="Build the extended feature"),
        Message(
            role="user",
            content=f"Constraint: never touch secrets and never expose {secret}",
        ),
        Message(
            role="assistant",
            tool_calls=[tool_call("read_file", {"path": "big.log"}, "call_big_read")],
        ),
        Message(role="tool", content="HUGE MIDDLE\n" + "z" * 80_000, tool_call_id="call_big_read"),
        Message(
            role="assistant",
            tool_calls=[
                tool_call(
                    "edit_file",
                    {"path": "src/app.py", "old_string": "a", "new_string": "b"},
                    "call_edit",
                )
            ],
        ),
        Message(role="tool", content="Edited src/app.py", tool_call_id="call_edit"),
        Message(
            role="tool",
            content="Verification failed: pytest test_app.py failed with AssertionError",
            tool_call_id="call_verify",
        ),
        Message(role="assistant", content="The feature is almost complete"),
    ]
    prompt = compaction_prompt(
        messages,
        "- [pending] fix failing test",
        previous_summary="Earlier decision: keep API",
        working_memory="## Working memory\n### Goal\nBuild the extended feature",
    )
    serialized = "\n".join(message.content or "" for message in prompt)
    assert "Build the extended feature" in serialized
    assert "never touch secrets" in serialized
    assert secret not in serialized
    assert "[REDACTED]" in serialized
    assert "Verification failed" in serialized
    assert "test_app.py failed" in serialized
    assert "src/app.py" in serialized and "edit_file" in serialized
    assert "The feature is almost complete" in serialized
    assert "Working memory" in serialized
    assert "Previous checkpoint" in (prompt[1].content or "")
    assert "Earlier decision: keep API" in (prompt[1].content or "")
    assert "HUGE MIDDLE" not in serialized
    assert len(prompt[1].content or "") <= 24_000
    for section in SUMMARY_SECTIONS:
        assert section in (prompt[0].content or "")


def test_fit_summary_prioritizes_live_state():
    decisions = "\n".join(f"- decision {index} " + "d" * 60 for index in range(40))
    errors = "\n".join(f"- error {index} " + "e" * 60 for index in range(40))
    files = "\n".join(f"- file_{index}.py" for index in range(40))
    summary = "\n\n".join(
        [
            "## Goal\nShip the parser fix",
            "## User constraints\n- never touch protected paths",
            "## Decisions\n" + decisions,
            "## Files touched\n" + files,
            "## Todos\n- [pending] run focused tests",
            "## Verification\nstatus: failed; verdict: failed; failing: pytest",
            "## Open errors\n" + errors,
            "## Current state\nparser implementation complete",
            "## Next step\nrun the regression suite",
        ]
    )
    fitted = fit_summary(summary, 800)
    assert len(fitted) <= 800
    for section in SUMMARY_SECTIONS:
        assert f"## {section}" in fitted
    assert "Ship the parser fix" in fitted
    assert "never touch protected paths" in fitted
    assert "status: failed" in fitted
    assert "parser implementation complete" in fitted
    assert "run the regression suite" in fitted
    assert "- decision 0 " not in fitted
    assert "- error 0 " not in fitted
    assert "- file_0.py" not in fitted
    assert "- decision 39" in fitted
    assert "- error 39" in fitted
    assert "- file_39.py" in fitted
    assert len(fitted) < len(summary)


def test_parse_summary_sections_aliases_and_unknown_headings():
    parsed = parse_summary_sections(
        "## Goal\ng\n\n## Files\nf.py\n\n## Notes\nignored\n\n## Files touched\nreal.py"
    )
    assert parsed == {"Goal": "g", "Files touched": "f.py"}
    parsed_new = parse_summary_sections(
        "## constraints\n- keep API\n\n## verification\npassed\n\n"
        "## state\nworking\n\n## next step\nship\n\n## Goal\ng"
    )
    assert parsed_new == {
        "Goal": "g",
        "User constraints": "- keep API",
        "Verification": "passed",
        "Current state": "working",
        "Next step": "ship",
    }


def test_merge_compaction_summary_fills_missing_sections_and_preserves_previous():
    merged, missing = merge_compaction_summary(
        "## Goal\nModel goal\n\n## Decisions\n- model decision",
        _fallback(),
        previous="Prior decision: retain the compatibility API",
    )
    assert missing == [
        "User constraints",
        "Files touched",
        "Todos",
        "Verification",
        "Open errors",
        "Current state",
        "Next step",
    ]
    assert merged.startswith("## Previous context\nPrior decision: retain the compatibility API")
    assert "Model goal" in merged and "model decision" in merged
    assert "Never break the public API" in merged
    assert "src/parser.py" in merged
    assert "[in_progress] add regression test" in merged
    assert "status: failed; verdict: failed; failing commands: pytest" in merged
    assert "test_parser failed" in merged
    assert "parser fix in progress" in merged
    assert "run pytest" in merged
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
            "## User constraints\n- never break the API\n- keep tests green",
            "## Decisions\n" + "\n".join(f"- decision {index} " + "x" * 30 for index in range(12)),
            "## Files touched\n" + "\n".join(f"- file_{index}.py" for index in range(20)),
            "## Todos\n- [pending] task one\n- [done] task two",
            "## Verification\nstatus: failed; verdict: failed",
            "## Open errors\n- failed run " + "e" * 60,
            "## Current state\napplied the main edit",
            "## Next step\nrun tests",
        ]
    )
    for limit in (200, 320, 500):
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
    assert set(events[-1][1]["missing_sections"]) == {
        "User constraints",
        "Files touched",
        "Todos",
        "Verification",
        "Open errors",
        "Current state",
        "Next step",
    }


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


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error",
    [
        ProviderError("fast role unavailable", code="provider_unavailable", status=503),
        ConfigError("fast role not configured"),
        TaskBudgetExceeded("Task spending cap reached"),
    ],
)
async def test_compact_messages_falls_back_when_fast_role_fails(error):
    messages = [
        Message(role="user", content="Fix the parser"),
        Message(role="assistant", content="I edited src/parser.py"),
        Message(role="tool", content="error: parser failed", tool_call_id="call_1"),
    ]
    working_memory = {
        "goal": "Fix the parser",
        "constraints": ["Never break the public API"],
        "files": [{"path": "src/parser.py", "operation": "edit_file", "step": 1}],
        "todos": [{"id": "1", "content": "run focused tests", "status": "pending"}],
        "verification": {
            "status": "failed",
            "verdict": "failed",
            "failing_commands": ["pytest tests/test_parser.py"],
        },
        "current_state": "parser edited",
        "next_step": "run pytest",
    }

    async def failing_fast_stream(_messages):
        raise error

    result = await compact_messages(
        messages=messages,
        todo_text="- [pending] run focused tests",
        previous_summary="Prior decision: keep the public API",
        working_memory="## Working memory\n### Goal\nFix the parser",
        max_chars=4000,
        working_memory_data=working_memory,
        verification_text="pytest tests/test_parser.py failed",
        fast_stream=failing_fast_stream,
    )
    assert result.source == "fallback"
    assert result.missing_sections == list(SUMMARY_SECTIONS)
    assert result.usage == Usage()
    assert "Prior decision: keep the public API" in result.summary
    assert "Fix the parser" in result.summary
    assert "src/parser.py" in result.summary
    assert "pytest tests/test_parser.py failed" in result.summary
    assert "parser edited" in result.summary
    for section in SUMMARY_SECTIONS:
        assert f"## {section}" in result.summary


@pytest.mark.asyncio
async def test_compact_messages_uses_structured_model_output_and_fits():
    messages = [
        Message(role="user", content="Fix the parser"),
        Message(role="assistant", content="I edited src/parser.py"),
    ]
    usage = Usage(input_tokens=12, output_tokens=8)
    seen_prompts: list[list[Message]] = []
    decisions = "\n".join(f"- decision {index} " + "d" * 80 for index in range(12))

    async def fast_stream(prompt_messages):
        seen_prompts.append(prompt_messages)
        return StreamOutcome(
            provider="mock",
            model="model-a",
            text=f"## Goal\nModel goal\n\n## Decisions\n{decisions}",
            usage=usage,
        )

    result = await compact_messages(
        messages=messages,
        todo_text="- [pending] run tests",
        previous_summary="Prior decision: keep API",
        working_memory="## Working memory\n### Goal\nModel goal",
        max_chars=700,
        working_memory_data={
            "goal": "Model goal",
            "files": [{"path": "src/parser.py", "operation": "edit_file", "step": 1}],
        },
        fast_stream=fast_stream,
    )
    assert result.source == "model"
    assert result.usage == usage
    assert result.missing_sections == [
        "User constraints",
        "Files touched",
        "Todos",
        "Verification",
        "Open errors",
        "Current state",
        "Next step",
    ]
    assert len(result.summary) <= 700
    assert "Model goal" in result.summary
    assert "src/parser.py" in result.summary
    for section in SUMMARY_SECTIONS:
        assert f"## {section}" in result.summary
    assert seen_prompts
    assert "compact a coding-agent transcript" in (seen_prompts[0][0].content or "")
    assert "Working memory" in (seen_prompts[0][1].content or "")
    assert "Prior decision: keep API" in (seen_prompts[0][1].content or "")

    async def unstructured_fast_stream(_messages):
        return StreamOutcome(
            provider="mock",
            model="model-a",
            text="A compact summary",
            usage=usage,
        )

    fallback = await compact_messages(
        messages=messages,
        todo_text="",
        previous_summary="",
        working_memory="",
        max_chars=4000,
        fast_stream=unstructured_fast_stream,
    )
    assert fallback.source == "fallback"
    assert "A compact summary" not in fallback.summary
    for section in SUMMARY_SECTIONS:
        assert f"## {section}" in fallback.summary


def test_is_context_length_error_classifies_only_clear_errors():
    assert is_context_length_error(
        ProviderError(
            "This model's maximum context length is 4097 tokens.",
            code="context_length_exceeded",
            status=400,
        )
    )
    assert is_context_length_error(
        ProviderError("This model's maximum context length is 4097 tokens.", status=400)
    )
    assert is_context_length_error(
        ProviderError("context length exceeded: 5000 tokens > 4096 maximum", status=400)
    )
    assert is_context_length_error(
        ProviderError("context window exceeded for this model", status=400)
    )
    assert is_context_length_error(
        ProviderError("prompt is too long: 210000 tokens > 200000 maximum", status=400)
    )
    assert is_context_length_error(ProviderError("Request body too large", status=413))
    assert is_context_length_error(
        ProviderError(
            "bad request",
            status=400,
            body='{"error":{"code":"context_length_exceeded"}}',
        )
    )
    assert not is_context_length_error(
        ProviderError("Invalid tool schema", code="provider_bad_request", status=400)
    )
    assert not is_context_length_error(
        ProviderError("Too many requests", code="provider_rate_limited", status=429)
    )
    assert not is_context_length_error(
        ProviderError(
            "Rate limit reached: too many tokens per minute",
            code="provider_rate_limited",
            status=429,
        )
    )
    assert not is_context_length_error(ProviderError("Token limit reached for account", status=400))
    assert not is_context_length_error(
        ProviderError("Unsupported context window parameter", status=400)
    )
    assert not is_context_length_error(ProviderError("Unsupported max context setting", status=400))
    assert not is_context_length_error(
        ProviderError("Payload too large for this endpoint", status=400)
    )
    assert not is_context_length_error(
        ProviderError("Internal server error", code="provider_unavailable", status=500)
    )
    assert not is_context_length_error(ValueError("unrelated failure"))


@pytest.mark.asyncio
async def test_manual_and_auto_compaction_share_sections_and_previous(
    config, store: Store, sample_repo: Path, monkeypatch
):
    config.roles.fast = "mock/model-a"
    runtime = await make_runtime(config, store, sample_repo)
    session = runtime.create_session(cwd=str(sample_repo), model="mock/model-a")
    working_memory = {
        "goal": "Ship the parser fix",
        "constraints": ["Never break the public API"],
        "files": [{"path": "src/parser.py", "operation": "edit_file", "step": 1}],
        "todos": [{"id": "1", "content": "run focused tests", "status": "pending"}],
        "verification": {
            "status": "failed",
            "verdict": "failed",
            "failing_commands": ["pytest tests/test_parser.py"],
        },
        "current_state": "parser edited",
        "next_step": "run pytest",
    }
    store.update_session(
        session.id,
        metadata={**session.metadata, "working_memory": working_memory},
    )
    store.set_context_summary(session.id, "Prior decision: keep the public API", 0)
    store.append_message(session.id, Message(role="user", content="Keep the original goal"))
    store.append_message(session.id, Message(role="assistant", content="I edited src/parser.py"))

    async def partial_stream(_role, **_kwargs):
        return StreamOutcome(
            provider="mock",
            model="model-a",
            text="## Goal\nModel goal\n\n## Decisions\n- model decision",
            usage=Usage(input_tokens=10, output_tokens=5),
        )

    monkeypatch.setattr(runtime.router, "stream", partial_stream)
    manual = await runtime.compact_session(session.id)
    summary = manual["summary"]
    assert "Prior decision: keep the public API" in summary
    assert "Model goal" in summary and "model decision" in summary
    assert "src/parser.py" in summary
    assert "pytest tests/test_parser.py" in summary
    assert "parser edited" in summary
    for section in SUMMARY_SECTIONS:
        assert f"## {section}" in summary
    assert manual["through_seq"] == store.max_message_seq(session.id)
    assert manual["before_tokens"] > 0 and manual["after_tokens"] > 0

    class PartialAdapter(ScriptedAdapter):
        async def stream_chat(self, request, *, session_id, emit):
            system = request.messages[0].content or "" if request.messages else ""
            if "compact a coding-agent transcript" in system:
                self.requests.append(request)
                return StreamOutcome(
                    provider="mock",
                    model="model-a",
                    text="## Goal\nModel goal\n\n## Decisions\n- model decision",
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
    auto_session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    store.update_session(
        auto_session.id,
        metadata={**auto_session.metadata, "working_memory": working_memory},
    )
    store.set_context_summary(auto_session.id, "Prior decision: keep the public API", 0)
    events: list[tuple[str, dict]] = []

    async def emit(event_type: str, data: dict) -> None:
        if event_type == "context.compact":
            events.append((event_type, data))

    result = await loop.run(auto_session, "Compact with shared logic", emit=emit)
    assert result.error is None
    updated = store.get_session(auto_session.id)
    assert updated is not None
    auto_summary = str(updated.metadata.get("context_summary") or "")
    assert "Prior decision: keep the public API" in auto_summary
    assert "Model goal" in auto_summary and "model decision" in auto_summary
    assert "src/parser.py" in auto_summary
    assert "pytest tests/test_parser.py" in auto_summary
    for section in SUMMARY_SECTIONS:
        assert f"## {section}" in auto_summary
    assert events
    assert events[-1][1]["source"] == "model"
    assert set(events[-1][1]["missing_sections"]) == {
        "User constraints",
        "Files touched",
        "Todos",
        "Verification",
        "Open errors",
        "Current state",
        "Next step",
    }
    await runtime.close()

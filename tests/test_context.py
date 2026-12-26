from __future__ import annotations

import asyncio
import base64
import json
import struct
from pathlib import Path

import pytest

from siwah.config import AgentConfig, ContextConfig, PermissionsConfig
from siwah.core.context import (
    DEFAULT_EFFECTIVE_CONTEXT_WINDOW,
    STUB_PREFIX,
    SUMMARY_SECTIONS,
    ContextManager,
    compaction_prompt,
    context_tokens,
    estimate_image_tokens,
    estimate_tokens,
    fallback_summary,
    is_stub,
    prune_tool_messages,
)
from siwah.core.storage import Store
from siwah.core.types import (
    Message,
    MessageAttachment,
    ModelInfo,
    StreamOutcome,
    ToolCall,
    Usage,
)
from siwah.permissions.policy import Approval, PermissionRequest
from siwah.tools.base import Tool, ToolContext, ToolRegistry, ToolResult
from siwah.tools.output import ToolOutputTool

from .conftest import ScriptedAdapter, make_loop, outcome, tool_call


def test_compaction_redacts_all_transcript_sources_before_truncating():
    secret = "sk-" + "testcredential" * 4
    messages = [
        Message(
            role="assistant",
            content="Inspect the configuration",
            tool_calls=[tool_call("bash", {"command": "x" * 279 + " " + secret})],
        )
    ]
    prompt = compaction_prompt(
        messages, f"[pending] inspect {secret}", previous_summary=f"Earlier token: {secret}"
    )
    serialized = "\n".join(message.content or "" for message in prompt)
    assert secret not in serialized
    assert "sk-testcredential" not in serialized
    assert "[REDACTED]" in serialized
    assert secret in messages[0].tool_calls[0].arguments["command"]


def _context(workspace: Path, **kwargs) -> ToolContext:
    from siwah.permissions.policy import PermissionPolicy

    async def approver(_request: PermissionRequest) -> Approval:
        return Approval(decision="once")

    return ToolContext(
        workspace=workspace,
        policy=PermissionPolicy(workspace, PermissionsConfig(mode="auto-edit")),
        session_id="ses_context",
        agent_config=AgentConfig(tool_output_limit=200),
        approver=approver,
        **kwargs,
    )


class LongOutputTool(Tool):
    name = "long_output"
    description = "Return a deliberately long result."
    kind = "read"
    parameters = {"type": "object", "properties": {}}

    async def run(self, context: ToolContext, **arguments):
        return ToolResult.success("x" * 5000)


def test_large_output_is_offloaded_and_reopened(tmp_path: Path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    store = Store(tmp_path / "state.db")
    context = _context(workspace, store=store, tool_call_id="call_long")
    result = asyncio.run(ToolRegistry([LongOutputTool()]).execute("long_output", context, {}))
    assert result.ok
    assert "handle=call_long" in result.output
    assert result.data and result.data.get("full_output") == "x" * 5000
    output_path = Path(str(result.data.get("output_path")))
    assert output_path.exists()
    reopened = asyncio.run(ToolOutputTool().run(context, handle="call_long"))
    assert reopened.ok
    assert len(reopened.output) == 5000
    store.close()


def test_large_output_is_bounded_inline_even_with_large_config(tmp_path: Path):
    class HugeOutputTool(Tool):
        name = "huge_output"
        description = "Return a huge result."
        kind = "read"
        parameters = {"type": "object", "properties": {}}

        async def run(self, context: ToolContext, **arguments):
            return ToolResult.success("x" * 30_000)

    workspace = tmp_path / "ws"
    workspace.mkdir()
    store = Store(tmp_path / "state.db")
    context = _context(workspace, store=store, tool_call_id="call_huge")
    context.agent_config = context.agent_config.model_copy(update={"tool_output_limit": 100_000})
    result = asyncio.run(ToolRegistry([HugeOutputTool()]).execute("huge_output", context, {}))
    assert result.ok
    assert len(result.output) <= 24_000
    assert len(result.output) > 20_000
    assert "handle=call_huge" in result.output
    assert result.data and result.data.get("full_output") == "x" * 30_000
    store.close()


def test_tool_output_reopens_in_pages_without_reoffloading(tmp_path: Path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    store = Store(tmp_path / "state.db")
    content = "".join(f"{index % 10}" for index in range(30_000))
    store.record_tool_call(
        session_id="ses_context",
        tool_call_id="call_big",
        message_id=None,
        name="read_file",
        arguments={"path": "big.txt"},
        result={"ok": True, "output": content},
        status="ok",
    )
    context = _context(workspace, store=store, tool_call_id="call_reopen")
    context.agent_config = context.agent_config.model_copy(update={"tool_output_limit": 100_000})
    tool = ToolOutputTool()
    registry = ToolRegistry([tool])
    first = asyncio.run(
        registry.execute("tool_output", context, {"handle": "call_big", "max_chars": 100_000})
    )
    assert first.ok
    assert len(first.output) <= 24_000
    assert first.output.startswith(content[:1000])
    assert first.data is not None
    assert first.data.get("handle") == "call_big"
    assert first.data.get("full_output") is None
    assert "handle=call_reopen" not in first.output
    next_offset = first.data.get("next_offset")
    assert isinstance(next_offset, int) and 0 < next_offset < len(content)
    assert f"offset={next_offset}" in first.output

    second = asyncio.run(
        registry.execute(
            "tool_output",
            context,
            {"handle": "call_big", "offset": next_offset, "max_chars": 100_000},
        )
    )
    assert second.ok
    assert len(second.output) <= 24_000
    assert second.data is not None
    assert second.data.get("handle") == "call_big"
    assert second.data.get("offset") == next_offset
    assert second.output.startswith(content[next_offset : next_offset + 1000])
    store.close()


def test_prune_tool_messages_keeps_recent_results():
    messages = [
        Message(role="tool", content="old-1", tool_call_id="call_1"),
        Message(role="tool", content="old-2", tool_call_id="call_2"),
        Message(role="tool", content="new-1", tool_call_id="call_3"),
        Message(role="tool", content="new-2", tool_call_id="call_4"),
    ]
    pruned = prune_tool_messages(messages, keep_recent=2)
    assert pruned == 2
    assert messages[0].content is not None and messages[0].content.startswith(STUB_PREFIX)
    assert "call_1" in (messages[0].content or "")
    assert messages[1].content is not None and messages[1].content.startswith(STUB_PREFIX)
    assert messages[2].content == "new-1"
    assert messages[3].content == "new-2"


def test_prune_tool_messages_shrinks_old_args_and_images():
    large = "x" * 500
    messages = [
        Message(
            role="user",
            content="old screenshot",
            attachments=[MessageAttachment(mime="image/png", data="YWJj", name="old-shot.png")],
        ),
        Message(
            role="assistant",
            tool_calls=[
                ToolCall(
                    id="call_1",
                    name="write_file",
                    arguments={"path": "a.js", "content": large},
                    raw_arguments=json.dumps({"path": "a.js", "content": large}),
                )
            ],
        ),
        Message(role="tool", content="old-" + large, tool_call_id="call_1"),
        Message(role="user", content="second"),
        Message(
            role="assistant",
            tool_calls=[
                ToolCall(
                    id="call_2",
                    name="write_file",
                    arguments={"path": "b.js", "content": large},
                )
            ],
        ),
        Message(role="tool", content="recent-result", tool_call_id="call_2"),
        Message(role="user", content="third"),
        Message(
            role="user",
            content="latest screenshot",
            attachments=[MessageAttachment(mime="image/png", data="ZGVm", name="latest.png")],
        ),
    ]
    pruned = prune_tool_messages(messages, keep_recent=1)
    assert pruned == 1
    assert messages[0].attachments == []
    assert "old-shot.png" in (messages[0].content or "")
    assert "earlier image omitted" in (messages[0].content or "")
    old_args = messages[1].tool_calls[0].arguments
    assert old_args == {"path": "a.js", "content": "[pruned]"}
    assert messages[1].tool_calls[0].raw_arguments is None
    assert "write_file a.js" in (messages[2].content or "")
    assert messages[4].tool_calls[0].arguments["content"] == large
    assert messages[5].content == "recent-result"
    assert messages[7].attachments and messages[7].attachments[0].name == "latest.png"


def test_prune_tool_messages_to_budget_keeps_a_working_set_and_respects_floor():
    manager = ContextManager(ContextConfig(keep_recent_tool_results=2))
    messages = [
        Message(role="tool", content="x" * 1000, tool_call_id=f"call_{index}")
        for index in range(10)
    ]
    assert manager.prune(messages, context_window=5000) == 6
    inline = [message for message in messages if not is_stub(message.content)]
    assert len(inline) == 4
    assert all(message.content == "x" * 1000 for message in inline)
    assert all((message.content or "").startswith(STUB_PREFIX) for message in messages[:6])


def test_prune_tool_messages_to_budget_keeps_everything_under_budget():
    manager = ContextManager(ContextConfig(keep_recent_tool_results=2))
    messages = [
        Message(role="tool", content="small result", tool_call_id=f"call_{index}")
        for index in range(12)
    ]
    assert manager.prune(messages, context_window=100_000) == 0
    assert all(not is_stub(message.content) for message in messages)


def test_prune_tool_messages_to_budget_never_goes_below_keep_floor():
    manager = ContextManager(ContextConfig(keep_recent_tool_results=2))
    messages = [
        Message(role="tool", content="x" * 4000, tool_call_id=f"call_{index}") for index in range(6)
    ]
    assert manager.prune(messages, context_window=5000) == 4
    inline = [message for message in messages if not is_stub(message.content)]
    assert len(inline) == 2
    assert [message.tool_call_id for message in inline] == ["call_4", "call_5"]


def test_prune_prefers_old_bulk_results_over_writes_and_verify():
    manager = ContextManager(ContextConfig(keep_recent_tool_results=2))
    calls = [
        ("call_write", "write_file", {"path": "src/app.py"}, "w" * 400),
        ("call_verify", "verify", {}, "v" * 400),
        ("call_read_big", "read_file", {"path": "big.log"}, "r" * 6400),
        ("call_read_small", "read_file", {"path": "small.log"}, "s" * 400),
        ("call_edit", "edit_file", {"path": "src/app.py"}, "e" * 400),
    ]
    messages: list[Message] = []
    for call_id, name, arguments, result in calls:
        messages.append(
            Message(
                role="assistant",
                tool_calls=[ToolCall(id=call_id, name=name, arguments=arguments)],
            )
        )
        messages.append(Message(role="tool", content=result, tool_call_id=call_id))

    pruned = manager.prune(messages, context_window=5000)
    assert pruned == 1
    results = {message.tool_call_id: message for message in messages if message.role == "tool"}
    assert (results["call_read_big"].content or "").startswith(STUB_PREFIX)
    assert "read_file big.log" in (results["call_read_big"].content or "")
    assert (results["call_read_small"].content or "") == "s" * 400
    assert results["call_write"].content == "w" * 400
    assert results["call_verify"].content == "v" * 400
    assert results["call_edit"].content == "e" * 400
    inline = [message for message in results.values() if not is_stub(message.content)]
    assert len(inline) >= 2
    big_call = next(
        call for message in messages for call in message.tool_calls if call.id == "call_read_big"
    )
    assert big_call.arguments == {"path": "big.log"}
    write_call = next(
        call for message in messages for call in message.tool_calls if call.id == "call_write"
    )
    assert write_call.arguments == {"path": "src/app.py"}


def test_max_context_tokens_caps_advertised_model_window(config, store, sample_repo, monkeypatch):
    cfg = config.model_copy(update={"context": ContextConfig(max_context_tokens=1000)})
    loop = make_loop(cfg, store, ScriptedAdapter([], cfg.providers["mock"]))
    monkeypatch.setattr(loop, "_context_window", lambda _model: 1_000_000)
    assert loop._context_limit("mock/model-a", None) == 1000


def test_default_context_limit_uses_large_provider_window(config, store, sample_repo, monkeypatch):
    assert config.context.max_context_tokens is None
    loop = make_loop(config, store, ScriptedAdapter([], config.providers["mock"]))
    monkeypatch.setattr(loop, "_context_window", lambda _model: 1_000_000)
    assert loop._context_limit("mock/model-a", None) == 1_000_000


def test_default_context_limit_uses_smaller_provider_window_and_fallback(
    config, store, sample_repo, monkeypatch
):
    loop = make_loop(config, store, ScriptedAdapter([], config.providers["mock"]))
    monkeypatch.setattr(loop, "_context_window", lambda _model: 32_000)
    assert loop._context_limit("mock/model-a", None) == 32_000
    monkeypatch.setattr(loop, "_context_window", lambda _model: None)
    assert loop._context_limit("mock/model-a", None) == DEFAULT_EFFECTIVE_CONTEXT_WINDOW


@pytest.mark.asyncio
async def test_warm_catalog_loads_openai_chat_context_window(config, store, sample_repo):
    class CatalogAdapter(ScriptedAdapter):
        def __init__(self, provider_config):
            super().__init__([], provider_config)
            self._models: dict[str, ModelInfo] = {}

        async def list_models(self) -> list[ModelInfo]:
            model = ModelInfo(
                id="model-a",
                name="Model A",
                context_window=1_000_000,
                max_output=8_000,
                supports_tools=True,
            )
            self._models = {model.id: model}
            return [model]

        def cached_model(self, model: str) -> ModelInfo | None:
            return self._models.get(model)

    adapter = CatalogAdapter(config.providers["mock"])
    loop = make_loop(config, store, adapter)
    await loop._warm_catalog("mock/model-a")
    assert loop._context_window("mock/model-a") == 1_000_000
    assert loop._context_limit("mock/model-a", None) == 1_000_000


@pytest.mark.asyncio
async def test_context_events_report_provider_usage_without_pre_call_estimates(
    config, store: Store, sample_repo: Path, monkeypatch
):
    cfg = config.model_copy(
        update={
            "context": ContextConfig(auto_compact_percent=100),
            "agent": config.agent.model_copy(update={"max_steps": 4}),
        }
    )
    adapter = ScriptedAdapter(
        [
            StreamOutcome(
                provider="mock",
                model="model-a",
                tool_calls=[tool_call("read_file", {"path": "README.md"})],
                usage=Usage(input_tokens=1_000, output_tokens=10),
                finish_reason="tool_calls",
            ),
            StreamOutcome(
                provider="mock",
                model="model-a",
                text="Done.",
                usage=Usage(input_tokens=3_000, output_tokens=10),
                finish_reason="stop",
            ),
        ],
        cfg.providers["mock"],
    )
    loop = make_loop(cfg, store, adapter)
    monkeypatch.setattr(loop, "_context_window", lambda _model: 1_000_000)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    events: list[dict] = []

    async def emit(event_type: str, data: dict) -> None:
        if event_type == "context":
            events.append(dict(data))

    result = await loop.run(session, "Inspect README", emit=emit)
    assert result.error is None
    assert [(event["tokens"], event["estimated"], event["context_window"]) for event in events] == [
        (1_000, False, 1_000_000),
        (3_000, False, 1_000_000),
    ]


@pytest.mark.asyncio
async def test_context_event_falls_back_to_estimate_when_provider_omits_usage(
    config, store: Store, sample_repo: Path, monkeypatch
):
    cfg = config.model_copy(
        update={
            "context": ContextConfig(auto_compact_percent=100),
            "agent": config.agent.model_copy(update={"max_steps": 4}),
        }
    )
    adapter = ScriptedAdapter(
        [
            StreamOutcome(
                provider="mock",
                model="model-a",
                text="Done.",
                usage=Usage(input_tokens=0, output_tokens=0),
                finish_reason="stop",
            )
        ],
        cfg.providers["mock"],
    )
    loop = make_loop(cfg, store, adapter)
    monkeypatch.setattr(loop, "_context_window", lambda _model: 1_000_000)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    events: list[dict] = []

    async def emit(event_type: str, data: dict) -> None:
        if event_type == "context":
            events.append(dict(data))

    result = await loop.run(session, "Inspect README", emit=emit)
    assert result.error is None
    assert len(events) == 1
    assert events[0]["estimated"] is True
    assert events[0]["tokens"] > 0
    assert events[0]["context_window"] == 1_000_000


@pytest.mark.asyncio
async def test_auto_compaction_continues_past_third_checkpoint(config, store, sample_repo):
    cfg = config.model_copy(
        update={
            "context": ContextConfig(
                keep_recent_tool_results=1,
                auto_compact_percent=10,
                max_context_tokens=10,
            ),
            "agent": config.agent.model_copy(update={"max_steps": 7}),
        }
    )
    adapter = ScriptedAdapter(
        [
            *[
                outcome(tool_calls=[tool_call("read_file", {"path": "README.md"}, f"read_{i}")])
                for i in range(6)
            ],
            outcome(text="Done."),
        ],
        cfg.providers["mock"],
    )
    loop = make_loop(cfg, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    events: list[str] = []

    async def emit(event_type: str, _data: dict) -> None:
        events.append(event_type)

    result = await loop.run(session, "Keep compacting", emit=emit)
    assert result.error is None
    assert events.count("context.compact") >= 4


def test_context_manager_prunes_in_cache_friendly_batches():
    manager = ContextManager(ContextConfig(keep_recent_tool_results=2))
    messages = [
        Message(role="tool", content="x" * 400, tool_call_id=f"call_{index}") for index in range(4)
    ]
    # 4 results x 100 estimated tokens = 400 tokens, below 35% of 2000 (700).
    assert manager.prune(messages, context_window=2000) == 0
    messages.append(Message(role="tool", content="x" * 1400, tool_call_id="call_4"))
    # 350 extra tokens push the batch over the high watermark (700); prune down
    # toward the 22% target (440 tokens) while respecting the keep floor.
    assert manager.prune(messages, context_window=2000) == 3
    assert all((message.content or "").startswith(STUB_PREFIX) for message in messages[:3])
    assert [message.content for message in messages[3:]] == ["x" * 400, "x" * 1400]


def test_context_tokens_include_recent_image_estimates():
    header = (
        b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + struct.pack(">II", 1264, 805) + b"\x00" * 4
    )
    attachment = MessageAttachment(
        mime="image/png",
        data=base64.b64encode(header).decode(),
        name="screen.png",
    )
    assert estimate_image_tokens(attachment) == 1105
    message = Message(role="user", content="inspect this", attachments=[attachment])
    assert context_tokens([message], system_prompt="", tools=[]) >= 1105


def test_fallback_summary_is_structured():
    messages = [
        Message(role="user", content="Fix the parser"),
        Message(role="assistant", content="I will edit parser.py"),
        Message(role="tool", content="error: parser failed", tool_call_id="call_1"),
    ]
    summary = fallback_summary(messages, "[pending] 1: run tests")
    assert "## Goal" in summary
    assert "Fix the parser" in summary
    assert "## Decisions" in summary
    assert "## Open errors" in summary
    assert "parser failed" in summary


@pytest.mark.asyncio
async def test_stable_prefix_and_cache_read_ratio(config, store: Store, sample_repo: Path):
    cfg = config.model_copy(
        update={
            "agent": config.agent.model_copy(update={"max_steps": 6}),
        }
    )
    usage = Usage(input_tokens=1000, output_tokens=50, cache_read_tokens=800)
    adapter = ScriptedAdapter(
        [
            StreamOutcome(
                provider="mock",
                model="model-a",
                tool_calls=[tool_call("read_file", {"path": "math_utils.py"})],
                usage=usage,
                finish_reason="tool_calls",
            ),
            StreamOutcome(
                provider="mock",
                model="model-a",
                tool_calls=[
                    tool_call(
                        "edit_file",
                        {
                            "path": "math_utils.py",
                            "old_string": "return a - b",
                            "new_string": "return a + b",
                        },
                        "call_2",
                    )
                ],
                usage=usage,
                finish_reason="tool_calls",
            ),
            StreamOutcome(
                provider="mock",
                model="model-a",
                text="Done.",
                usage=usage,
                finish_reason="stop",
            ),
        ],
        cfg.providers["mock"],
    )
    loop = make_loop(cfg, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")

    async def approve(_request, _request_id):
        return Approval(decision="once")

    async def emit(_event_type: str, _data: dict) -> None:
        return None

    result = await loop.run(session, "Fix the test", emit=emit, permission_resolver=approve)
    assert result.error is None
    assert len(adapter.requests) == 3
    first = adapter.requests[0]
    for request in adapter.requests[1:]:
        assert request.messages[0].content == first.messages[0].content
        assert [tool.name for tool in request.tools] == [tool.name for tool in first.tools]
    ratio = result.usage.cache_read_tokens / max(1, result.usage.input_tokens)
    assert ratio >= 0.7


@pytest.mark.asyncio
async def test_auto_compaction_persists_a_summary(config, store: Store, sample_repo: Path):
    cfg = config.model_copy(
        update={
            "context": ContextConfig(
                keep_recent_tool_results=2,
                auto_compact_percent=10,
                max_context_tokens=1000,
            ),
            "agent": config.agent.model_copy(update={"max_steps": 4}),
        }
    )
    adapter = ScriptedAdapter([outcome(text="Done.")], cfg.providers["mock"])
    loop = make_loop(cfg, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    events: list[tuple[str, dict]] = []

    async def emit(event_type: str, data: dict) -> None:
        if event_type == "context.compact":
            events.append((event_type, data))

    result = await loop.run(session, "Compact please", emit=emit)
    assert result.error is None
    updated = store.get_session(session.id)
    assert updated is not None
    summary = str(updated.metadata.get("context_summary") or "")
    assert summary
    for section in SUMMARY_SECTIONS:
        assert f"## {section}" in summary
    assert events
    assert events[-1][1]["source"] == "fallback"
    assert events[-1][1]["missing_sections"] == list(SUMMARY_SECTIONS)
    context_messages = store.get_context_messages(session.id)
    assert context_messages[0].role == "system"
    assert "[compacted context]" in (context_messages[0].content or "")


def test_keep_recent_tool_results_uses_budget_working_set(config):
    messages = [
        Message(role="tool", content="x" * 4000, tool_call_id=f"call_{index}")
        for index in range(40)
    ]
    manager = ContextManager(config.context)
    assert manager.prune(messages, context_window=1_000_000) == 0
    assert all(not is_stub(message.content) for message in messages)


def test_context_manager_limits_working_set_for_large_window():
    manager = ContextManager(ContextConfig(keep_recent_tool_results=8))
    messages = [
        Message(role="tool", content="x" * 4000, tool_call_id=f"call_{index}")
        for index in range(60)
    ]
    pruned = manager.prune(messages, context_window=DEFAULT_EFFECTIVE_CONTEXT_WINDOW)
    inline = [message for message in messages if not is_stub(message.content)]
    assert pruned == 28
    assert len(inline) == 32
    assert sum(estimate_tokens(message.content or "") for message in inline) <= int(
        DEFAULT_EFFECTIVE_CONTEXT_WINDOW * 0.22
    )


def test_context_manager_prunes_count_in_batches():
    manager = ContextManager(ContextConfig(keep_recent_tool_results=8))
    messages = [
        Message(role="tool", content="ok", tool_call_id=f"call_{index}") for index in range(66)
    ]
    assert manager.prune(messages, context_window=1_000_000) == 34
    assert len([message for message in messages if not is_stub(message.content)]) == 32
    messages.append(Message(role="tool", content="ok", tool_call_id="call_66"))
    assert manager.prune(messages, context_window=1_000_000) == 0


def test_prune_preserves_path_and_bounds_large_write_arguments():
    manager = ContextManager(ContextConfig(keep_recent_tool_results=4))
    large = "x" * 40_000
    messages = [
        Message(
            role="assistant",
            tool_calls=[
                ToolCall(
                    id="call_big",
                    name="write_file",
                    arguments={"path": "src/app.js", "content": large},
                    raw_arguments=json.dumps({"path": "src/app.js", "content": large}),
                )
            ],
        ),
        Message(role="tool", content="Wrote src/app.js", tool_call_id="call_big"),
    ]
    assert manager.prune(messages, context_window=DEFAULT_EFFECTIVE_CONTEXT_WINDOW) == 0
    assert messages[0].tool_calls[0].arguments == {"path": "src/app.js", "content": "[pruned]"}
    assert messages[0].tool_calls[0].raw_arguments is None
    assert messages[1].content == "Wrote src/app.js"


def test_pruned_tool_arguments_remain_schema_shaped():
    from siwah.tools.base import validate_tool_arguments
    from siwah.tools.fs import GrepTool, WriteFileTool

    large = "x" * 40_000
    grep_call = ToolCall(
        id="call_grep",
        name="grep",
        arguments={
            "pattern": "needle",
            "path": "src",
            "glob": "*.py",
            "max_results": 50,
        },
    )
    write_call = ToolCall(
        id="call_write",
        name="write_file",
        arguments={"path": "src/app.py", "content": large},
    )
    messages = [
        Message(role="assistant", tool_calls=[grep_call]),
        Message(role="tool", content="src/app.py:1: needle", tool_call_id="call_grep"),
        Message(role="assistant", tool_calls=[write_call]),
        Message(role="tool", content="Wrote src/app.py", tool_call_id="call_write"),
    ]
    assert prune_tool_messages(messages, keep_recent=0) == 2
    pruned_grep = messages[0].tool_calls[0].arguments
    pruned_write = messages[2].tool_calls[0].arguments
    assert "_pruned" not in pruned_grep
    assert "_pruned" not in pruned_write
    assert pruned_grep["pattern"] == "needle"
    assert pruned_write["path"] == "src/app.py"
    assert pruned_write["content"] == "[pruned]"
    assert validate_tool_arguments(GrepTool().parameters, pruned_grep) == []
    assert validate_tool_arguments(WriteFileTool().parameters, pruned_write) == []


def test_context_tokens_counts_replayed_reasoning_and_provider_items():
    plain = Message(role="assistant", content="ok")
    thinking = Message(
        role="assistant",
        content="ok",
        provider_items=[{"type": "thinking", "thinking": "t" * 4000, "signature": "s" * 200}],
    )
    assert context_tokens([thinking], system_prompt="", tools=[]) > (
        context_tokens([plain], system_prompt="", tools=[]) + 900
    )
    reasoning = Message(role="assistant", content="ok", reasoning="r" * 4000)
    without = context_tokens([reasoning], system_prompt="", tools=[])
    with_reasoning = context_tokens([reasoning], system_prompt="", tools=[], include_reasoning=True)
    assert with_reasoning - without >= 1000


def test_fallback_summary_keeps_files_after_pruning():
    messages = [
        Message(role="user", content="Rewrite the app"),
        Message(
            role="assistant",
            tool_calls=[
                ToolCall(
                    id="call_write",
                    name="write_file",
                    arguments={"path": "src/a.js", "content": "x" * 4000},
                )
            ],
        ),
        Message(role="tool", content="Wrote src/a.js", tool_call_id="call_write"),
        Message(
            role="assistant",
            tool_calls=[
                ToolCall(
                    id="call_edit",
                    name="edit_file",
                    arguments={"path": "src/b.js", "old_string": "a" * 100, "new_string": "b"},
                )
            ],
        ),
        Message(role="tool", content="Edited src/b.js", tool_call_id="call_edit"),
    ]
    assert prune_tool_messages(messages, keep_recent=0) == 2
    summary = fallback_summary(messages)
    assert "src/a.js" in summary
    assert "src/b.js" in summary


@pytest.mark.asyncio
async def test_loop_prunes_old_tool_results(config, store: Store, sample_repo: Path):
    big_files = [f"big_{index}.txt" for index in range(8)]
    for name in big_files:
        (sample_repo / name).write_text("x" * 4000, encoding="utf-8")
    cfg = config.model_copy(
        update={
            "context": ContextConfig(
                keep_recent_tool_results=2,
                max_context_tokens=5000,
                auto_compact_percent=1000,
            ),
            "agent": config.agent.model_copy(update={"max_steps": 12}),
        }
    )
    adapter = ScriptedAdapter(
        [
            *[
                outcome(tool_calls=[tool_call("read_file", {"path": name}, f"read_{index}")])
                for index, name in enumerate(big_files)
            ],
            outcome(text="Done."),
        ],
        cfg.providers["mock"],
    )
    loop = make_loop(cfg, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")

    async def emit(_event_type: str, _data: dict) -> None:
        return None

    result = await loop.run(session, "Read a lot", emit=emit)
    assert result.error is None
    tool_messages = [message for message in adapter.requests[-1].messages if message.role == "tool"]
    assert len(tool_messages) == 8
    assert all((message.content or "").startswith(STUB_PREFIX) for message in tool_messages[:6])
    assert all(
        not (message.content or "").startswith(STUB_PREFIX) for message in tool_messages[-2:]
    )


@pytest.mark.asyncio
async def test_fast_role_compaction_uses_the_summary(config, store: Store, sample_repo: Path):
    from siwah.config import RolesConfig

    class CompactingAdapter(ScriptedAdapter):
        async def stream_chat(self, request, *, session_id, emit):
            system = request.messages[0].content or "" if request.messages else ""
            if "compact a coding-agent transcript" in system:
                from siwah.core.types import StreamOutcome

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
    adapter = CompactingAdapter([outcome(text="Done.")], cfg.providers["mock"])
    loop = make_loop(cfg, store, adapter)
    session = store.create_session(cwd=str(sample_repo), model="mock/model-a")
    events: list[tuple[str, dict]] = []

    async def emit(event_type: str, data: dict) -> None:
        if event_type == "context.compact":
            events.append((event_type, data))

    result = await loop.run(session, "Compact with the fast role", emit=emit)
    assert result.error is None
    updated = store.get_session(session.id)
    assert updated is not None
    summary = str(updated.metadata.get("context_summary"))
    assert "Compacted goal" in summary
    for section in SUMMARY_SECTIONS:
        assert f"## {section}" in summary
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

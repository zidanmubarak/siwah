from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from siwah.auth import AuthStore
from siwah.config import AuthConfig, Config, ProviderConfig, RolesConfig, default_config_text
from siwah.core.types import ChatRequest, Message, MessageAttachment, ToolCall, ToolSpec
from siwah.providers.anthropic import AnthropicAdapter
from siwah.providers.gemini import GeminiAdapter, VertexGeminiAdapter
from siwah.providers.openai_responses import OpenAIResponsesAdapter
from siwah.providers.registry import ProviderRegistry


def _anthropic_sse(*events: dict) -> str:
    lines: list[str] = []
    for event in events:
        lines.append(f"event: {event['type']}\n")
        lines.append(f"data: {json.dumps(event)}\n\n")
    return "".join(lines)


def _gemini_sse(*chunks: dict) -> str:
    return "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks)


def _config(**overrides) -> ProviderConfig:
    values = {
        "api": "anthropic_messages",
        "base_url": "https://api.example.test",
        "models_url": "https://api.example.test/v1/models",
        "auth": AuthConfig(scheme="bearer", env="TEST_PROVIDER_KEY"),
        "headers": {"User-Agent": "siwah/{version}"},
    }
    values.update(overrides)
    return ProviderConfig(**values)


@pytest.mark.asyncio
async def test_anthropic_streams_text_reasoning_tools_usage_and_cache(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("TEST_PROVIDER_KEY", "sk-ant-test")
    seen: list[httpx.Request] = []
    body = _anthropic_sse(
        {
            "type": "message_start",
            "message": {
                "usage": {
                    "input_tokens": 100,
                    "cache_read_input_tokens": 40,
                    "cache_creation_input_tokens": 10,
                }
            },
        },
        {
            "type": "content_block_start",
            "index": 0,
            "content_block": {"type": "thinking", "thinking": ""},
        },
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "thinking_delta", "thinking": "think"},
        },
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "signature_delta", "signature": "sig-1"},
        },
        {"type": "content_block_stop", "index": 0},
        {"type": "content_block_start", "index": 1, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "Hel"}},
        {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "lo"}},
        {"type": "content_block_stop", "index": 1},
        {
            "type": "content_block_start",
            "index": 2,
            "content_block": {
                "type": "tool_use",
                "id": "toolu_1",
                "name": "read_file",
                "input": {},
            },
        },
        {
            "type": "content_block_delta",
            "index": 2,
            "delta": {"type": "input_json_delta", "partial_json": '{"path":'},
        },
        {
            "type": "content_block_delta",
            "index": 2,
            "delta": {"type": "input_json_delta", "partial_json": ' "a.py"}'},
        },
        {"type": "content_block_stop", "index": 2},
        {
            "type": "message_delta",
            "delta": {"stop_reason": "tool_use"},
            "usage": {"output_tokens": 20},
        },
        {"type": "message_stop"},
    )

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=body)

    adapter = AnthropicAdapter(
        "anthropic",
        _config(),
        AuthStore(tmp_path / "auth.json"),
        transport=httpx.MockTransport(handler),
    )
    events = []

    async def emit(event):
        events.append(event)

    outcome = await adapter.stream_chat(
        ChatRequest(
            model="claude-test",
            messages=[
                Message(role="system", content="Follow the repo rules."),
                Message(
                    role="user",
                    content="inspect this",
                    attachments=[MessageAttachment(mime="image/png", data="YWJj")],
                ),
                Message(
                    role="assistant",
                    content="checking",
                    tool_calls=[ToolCall(id="toolu_0", name="read_file", arguments={"path": "x"})],
                ),
                Message(role="tool", tool_call_id="toolu_0", content="file body"),
            ],
            tools=[
                ToolSpec(
                    name="read_file",
                    description="Read a file.",
                    parameters={"type": "object", "properties": {"path": {"type": "string"}}},
                )
            ],
            max_tokens=512,
        ),
        session_id="ses_anthropic",
        emit=emit,
    )
    await adapter.aclose()

    request = seen[0]
    assert str(request.url) == "https://api.example.test/v1/messages"
    assert request.headers["x-api-key"] == "sk-ant-test"
    assert request.headers["anthropic-version"]
    payload = json.loads(request.content)
    assert payload["model"] == "claude-test"
    assert payload["stream"] is True
    assert payload["max_tokens"] == 512
    assert payload["system"][0]["text"] == "Follow the repo rules."
    assert payload["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert payload["tools"][0]["name"] == "read_file"
    assert payload["tools"][0]["input_schema"]["properties"]["path"]["type"] == "string"
    assert payload["messages"][0]["role"] == "user"
    assert payload["messages"][0]["content"][1]["type"] == "image"
    assert payload["messages"][0]["content"][1]["source"]["media_type"] == "image/png"
    assert payload["messages"][1]["content"][1]["type"] == "tool_use"
    assert payload["messages"][2]["content"][0]["type"] == "tool_result"
    assert payload["messages"][2]["content"][0]["tool_use_id"] == "toolu_0"

    assert outcome.text == "Hello"
    assert outcome.reasoning == "think"
    assert outcome.tool_calls[0].id == "toolu_1"
    assert outcome.tool_calls[0].name == "read_file"
    assert outcome.tool_calls[0].arguments == {"path": "a.py"}
    assert outcome.finish_reason == "tool_calls"
    assert outcome.usage.input_tokens == 150
    assert outcome.usage.output_tokens == 20
    assert outcome.usage.cache_read_tokens == 40
    assert outcome.usage.cache_write_tokens == 10
    assert outcome.provider_items
    assert outcome.provider_items[0]["type"] == "thinking"
    assert outcome.provider_items[0]["signature"] == "sig-1"
    assert any(event.type == "usage" for event in events)


@pytest.mark.asyncio
async def test_anthropic_lists_models_and_paginates(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("TEST_PROVIDER_KEY", "sk-ant-test")
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if "after_id" not in str(request.url):
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "claude-a",
                            "display_name": "Claude A",
                            "type": "model",
                        }
                    ],
                    "has_more": True,
                    "last_id": "claude-a",
                },
            )
        return httpx.Response(
            200,
            json={"data": [{"id": "claude-b", "display_name": "Claude B"}], "has_more": False},
        )

    adapter = AnthropicAdapter(
        "anthropic",
        _config(),
        AuthStore(tmp_path / "auth.json"),
        transport=httpx.MockTransport(handler),
    )
    models = await adapter.list_models()
    await adapter.aclose()
    assert [(model.id, model.name) for model in models] == [
        ("claude-a", "Claude A"),
        ("claude-b", "Claude B"),
    ]
    assert "after_id=claude-a" in str(seen[1].url)
    assert models[0].native_api == "anthropic_messages"


@pytest.mark.asyncio
async def test_gemini_streams_text_reasoning_function_call_and_usage(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("TEST_PROVIDER_KEY", "gemini-test")
    seen: list[httpx.Request] = []
    body = _gemini_sse(
        {"candidates": [{"content": {"role": "model", "parts": [{"text": "Hi "}]}}]},
        {
            "candidates": [
                {"content": {"role": "model", "parts": [{"text": "thinking", "thought": True}]}}
            ]
        },
        {"candidates": [{"content": {"role": "model", "parts": [{"text": "there"}]}}]},
        {
            "candidates": [
                {
                    "content": {
                        "role": "model",
                        "parts": [
                            {"functionCall": {"name": "read_file", "args": {"path": "a.py"}}}
                        ],
                    },
                    "finishReason": "STOP",
                }
            ],
            "usageMetadata": {
                "promptTokenCount": 50,
                "candidatesTokenCount": 7,
                "thoughtsTokenCount": 2,
                "cachedContentTokenCount": 10,
            },
        },
    )

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=body)

    adapter = GeminiAdapter(
        "gemini",
        _config(api="gemini", base_url="https://gemini.example.test"),
        AuthStore(tmp_path / "auth.json"),
        transport=httpx.MockTransport(handler),
    )
    events = []

    async def emit(event):
        events.append(event)

    outcome = await adapter.stream_chat(
        ChatRequest(
            model="gemini-test",
            messages=[
                Message(role="system", content="Follow the repo rules."),
                Message(
                    role="user",
                    content="look at this",
                    attachments=[MessageAttachment(mime="image/png", data="YWJj")],
                ),
                Message(
                    role="assistant",
                    tool_calls=[ToolCall(id="call_1", name="read_file", arguments={"path": "x"})],
                ),
                Message(role="tool", tool_call_id="call_1", content="file body"),
            ],
            tools=[
                ToolSpec(
                    name="read_file",
                    description="Read a file.",
                    parameters={"type": "object", "properties": {"path": {"type": "string"}}},
                )
            ],
            temperature=0.2,
            max_tokens=300,
        ),
        session_id="ses_gemini",
        emit=emit,
    )
    await adapter.aclose()

    request = seen[0]
    assert "models/gemini-test:streamGenerateContent" in str(request.url)
    assert "alt=sse" in str(request.url)
    assert request.headers["x-goog-api-key"] == "gemini-test"
    payload = json.loads(request.content)
    assert payload["systemInstruction"]["parts"][0]["text"] == "Follow the repo rules."
    assert payload["tools"][0]["functionDeclarations"][0]["name"] == "read_file"
    assert payload["contents"][0]["role"] == "user"
    assert payload["contents"][0]["parts"][1]["inlineData"]["mimeType"] == "image/png"
    assert payload["contents"][1]["role"] == "model"
    assert payload["contents"][1]["parts"][0]["functionCall"]["name"] == "read_file"
    assert payload["contents"][2]["role"] == "user"
    assert payload["contents"][2]["parts"][0]["functionResponse"]["name"] == "read_file"
    assert payload["generationConfig"]["maxOutputTokens"] == 300

    assert outcome.text == "Hi there"
    assert outcome.reasoning == "thinking"
    assert outcome.tool_calls[0].name == "read_file"
    assert outcome.tool_calls[0].arguments == {"path": "a.py"}
    assert outcome.finish_reason == "tool_calls"
    assert outcome.usage.input_tokens == 50
    assert outcome.usage.output_tokens == 9
    assert outcome.usage.reasoning_tokens == 2
    assert outcome.usage.cache_read_tokens == 10
    assert any(event.type == "usage" for event in events)


@pytest.mark.asyncio
async def test_gemini_lists_models(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("TEST_PROVIDER_KEY", "gemini-test")

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["x-goog-api-key"] == "gemini-test"
        return httpx.Response(
            200,
            json={
                "models": [
                    {
                        "name": "models/gemini-test",
                        "displayName": "Gemini Test",
                        "inputTokenLimit": 100000,
                        "outputTokenLimit": 8192,
                        "supportedGenerationMethods": ["generateContent"],
                    },
                    {
                        "name": "models/embedding-test",
                        "displayName": "Embedding",
                        "supportedGenerationMethods": ["embedContent"],
                    },
                ]
            },
        )

    adapter = GeminiAdapter(
        "gemini",
        _config(api="gemini", base_url="https://gemini.example.test"),
        AuthStore(tmp_path / "auth.json"),
        transport=httpx.MockTransport(handler),
    )
    models = await adapter.list_models()
    await adapter.aclose()
    assert [(model.id, model.name, model.context_window, model.max_output) for model in models] == [
        ("gemini-test", "Gemini Test", 100000, 8192)
    ]
    assert models[0].native_api == "gemini"


@pytest.mark.asyncio
async def test_generic_openai_responses_uses_bearer_and_flat_tools(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("TEST_PROVIDER_KEY", "sk-openai-test")
    seen: list[httpx.Request] = []
    body = "".join(
        f"data: {json.dumps(event)}\n\n"
        for event in [
            {"type": "response.output_text.delta", "delta": "Done"},
            {
                "type": "response.completed",
                "response": {
                    "output": [
                        {
                            "type": "message",
                            "content": [{"type": "output_text", "text": "Done"}],
                        }
                    ],
                    "usage": {"input_tokens": 11, "output_tokens": 3},
                },
            },
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=body)

    adapter = OpenAIResponsesAdapter(
        "openai",
        _config(api="openai_responses", base_url="https://api.openai.example/v1"),
        auth=AuthStore(tmp_path / "auth.json"),
        chatgpt=False,
        transport=httpx.MockTransport(handler),
    )

    async def emit(_event):
        return None

    outcome = await adapter.stream_chat(
        ChatRequest(
            model="gpt-test",
            messages=[
                Message(role="user", content="hello"),
                Message(
                    role="assistant",
                    tool_calls=[ToolCall(id="call_1", name="read_file", arguments={"path": "a"})],
                ),
                Message(role="tool", tool_call_id="call_1", content="body"),
            ],
            tools=[
                ToolSpec(
                    name="read_file",
                    description="Read a file.",
                    parameters={"type": "object", "properties": {}},
                )
            ],
        ),
        session_id="ses_responses",
        emit=emit,
    )
    await adapter.aclose()

    request = seen[0]
    assert str(request.url) == "https://api.openai.example/v1/responses"
    assert request.headers["authorization"] == "Bearer sk-openai-test"
    payload = json.loads(request.content)
    assert payload["tools"][0]["type"] == "function"
    assert payload["tools"][0]["name"] == "read_file"
    assert "function" not in payload["tools"][0]
    calls = [item for item in payload["input"] if item.get("type") == "function_call"]
    assert calls and "namespace" not in calls[0]
    assert outcome.text == "Done"
    assert outcome.usage.input_tokens == 11


def test_default_config_includes_native_provider_presets():
    text = default_config_text()
    assert "[providers.anthropic]" in text
    assert 'api = "anthropic_messages"' in text
    assert "[providers.gemini]" in text
    assert 'api = "gemini"' in text
    assert "[providers.ollama]" in text
    assert "[providers.lmstudio]" in text
    assert "[providers.github-copilot]" in text


@pytest.mark.asyncio
async def test_azure_openai_uses_api_key_header_and_api_version(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("TEST_PROVIDER_KEY", "azure-secret")
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        body = (
            'data: {"choices":[{"delta":{"content":"ok"},"finish_reason":"stop"}],'
            '"usage":{"prompt_tokens":1,"completion_tokens":1}}\n\n'
            "data: [DONE]\n\n"
        )
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=body)

    from siwah.providers.openai_chat import OpenAIChatAdapter

    adapter = OpenAIChatAdapter(
        "azure",
        _config(
            api="openai_chat",
            base_url="https://resource.openai.azure.com/openai/deployments/demo",
            models_url="https://resource.openai.azure.com/openai/models",
            api_version="2025-04-01-preview",
            auth=AuthConfig(scheme="api_key", env="TEST_PROVIDER_KEY"),
        ),
        AuthStore(tmp_path / "auth.json"),
        transport=httpx.MockTransport(handler),
    )

    async def emit(_event):
        return None

    try:
        outcome = await adapter.stream_chat(
            ChatRequest(model="deployment", messages=[Message(role="user", content="hi")]),
            session_id="ses_azure",
            emit=emit,
        )
    finally:
        await adapter.aclose()
    assert outcome.text == "ok"
    assert seen[0].headers["api-key"] == "azure-secret"
    assert "authorization" not in seen[0].headers
    assert "api-version=2025-04-01-preview" in str(seen[0].url)


@pytest.mark.asyncio
async def test_vertex_gemini_uses_oauth_bearer_and_project_path(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("TEST_PROVIDER_KEY", "vertex-token")
    seen: list[httpx.Request] = []
    body = _gemini_sse(
        {
            "candidates": [
                {"content": {"role": "model", "parts": [{"text": "ok"}]}, "finishReason": "STOP"}
            ],
            "usageMetadata": {"promptTokenCount": 3, "candidatesTokenCount": 1},
        }
    )

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=body)

    adapter = VertexGeminiAdapter(
        "vertex",
        _config(
            api="vertex_gemini",
            base_url=(
                "https://us-central1-aiplatform.googleapis.com/v1/projects/demo/"
                "locations/us-central1/publishers/google"
            ),
            models_url=(
                "https://us-central1-aiplatform.googleapis.com/v1/projects/demo/"
                "locations/us-central1/publishers/google/models"
            ),
        ),
        AuthStore(tmp_path / "auth.json"),
        transport=httpx.MockTransport(handler),
    )

    async def emit(_event):
        return None

    try:
        outcome = await adapter.stream_chat(
            ChatRequest(model="gemini-2.5-pro", messages=[Message(role="user", content="hi")]),
            session_id="ses_vertex",
            emit=emit,
        )
    finally:
        await adapter.aclose()
    assert outcome.text == "ok"
    assert "/models/gemini-2.5-pro:streamGenerateContent" in str(seen[0].url)
    assert "alt=sse" in str(seen[0].url)
    assert seen[0].headers["authorization"] == "Bearer vertex-token"
    assert "x-goog-api-key" not in seen[0].headers


@pytest.mark.asyncio
async def test_registry_dispatches_native_provider_families(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("TEST_PROVIDER_KEY", "key")
    config = Config(
        providers={
            "anthropic": _config(),
            "gemini": _config(api="gemini", base_url="https://gemini.example.test"),
            "local": _config(api="openai_chat", auth=AuthConfig(scheme="none")),
            "responses": _config(api="openai_responses", base_url="https://api.openai.example/v1"),
        },
        roles=RolesConfig(main="anthropic/claude-test"),
    )
    registry = ProviderRegistry(
        config,
        AuthStore(tmp_path / "auth.json"),
        transport=httpx.MockTransport(lambda _r: httpx.Response(500)),
    )
    try:
        assert isinstance(registry.adapter("anthropic"), AnthropicAdapter)
        assert isinstance(registry.adapter("gemini"), GeminiAdapter)
        assert registry.adapter("responses").__class__.__name__ == "OpenAIResponsesAdapter"
    finally:
        await registry.aclose()

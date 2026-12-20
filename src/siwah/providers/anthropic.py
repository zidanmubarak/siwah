"""Anthropic Messages API adapter."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import httpx

from ..auth import AuthStore
from ..config import ProviderConfig
from ..core.types import ChatRequest, ModelInfo, ProviderEvent, StreamOutcome, Usage
from ..version import __version__
from .base import EventSink, ProviderAdapter, ProviderError
from .fixtures import append_exchange
from .openai_chat import (
    _assemble_tool_calls,
    _credential_values,
    _http_error,
    _model_info,
    _redact,
    _stream_error,
)

ANTHROPIC_VERSION = "2023-06-01"
DEFAULT_MAX_TOKENS = 8192
EFFORT_MAP = {
    "minimal": "low",
    "low": "low",
    "medium": "medium",
    "high": "high",
    "xhigh": "high",
    "max": "max",
}
FINISH_REASONS = {
    "end_turn": "stop",
    "stop_sequence": "stop",
    "max_tokens": "length",
    "tool_use": "tool_calls",
    "refusal": "content_filter",
    "pause_turn": "stop",
}


class AnthropicAdapter(ProviderAdapter):
    api = "anthropic_messages"

    def __init__(
        self,
        provider_name: str,
        config: ProviderConfig,
        auth: AuthStore,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        record_path: Path | None = None,
    ) -> None:
        self.provider_name = provider_name
        self.config = config
        self._auth = auth
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(config.timeout_s, connect=config.connect_timeout_s),
            transport=transport,
        )
        self._record_path = record_path
        self._models: dict[str, ModelInfo] = {}

    def cached_model(self, model: str) -> ModelInfo | None:
        return self._models.get(model)

    def clear_catalog(self) -> None:
        self._models.clear()

    async def aclose(self) -> None:
        await self._client.aclose()

    def _api_root(self) -> str:
        base = self.config.base_url.rstrip("/")
        return base if base.endswith("/v1") else f"{base}/v1"

    def _headers(self, session_id: str) -> dict[str, str]:
        headers = {
            key: value.format(version=__version__, session_id=session_id)
            for key, value in self.config.headers.items()
        }
        headers.setdefault("User-Agent", f"siwah/{__version__}")
        headers.setdefault("Accept", "text/event-stream")
        headers.setdefault("Content-Type", "application/json")
        headers.setdefault("anthropic-version", ANTHROPIC_VERSION)
        if self.config.auth.scheme == "bearer":
            headers["x-api-key"] = self._auth.require_key(self.provider_name, self.config.auth)
        return headers

    async def list_models(self) -> list[ModelInfo]:
        url = self.config.models_url or f"{self._api_root()}/models"
        headers = self._headers("models")
        secrets = _credential_values(headers)
        models: list[ModelInfo] = []
        after_id: str | None = None
        for _page in range(20):
            params: dict[str, Any] = {"limit": 1000}
            if after_id:
                params["after_id"] = after_id
            try:
                response = await self._client.get(url, headers=headers, params=params)
                response.raise_for_status()
            except httpx.HTTPStatusError as exc:
                raise _http_error(
                    exc.response.status_code, exc.response.text, secrets=secrets
                ) from None
            except httpx.HTTPError as exc:
                raise ProviderError(
                    _redact(f"Models request failed: {exc}", secrets),
                    code="models_unavailable",
                    retryable=True,
                ) from None
            try:
                payload = response.json()
            except ValueError:
                raise ProviderError(
                    "Models response was not valid JSON", code="models_bad_response"
                ) from None
            entries = payload.get("data") if isinstance(payload, dict) else None
            if not isinstance(entries, list):
                raise ProviderError(
                    "Models response did not contain a data list", code="models_bad_response"
                )
            for entry in entries:
                if not isinstance(entry, dict) or not isinstance(entry.get("id"), str):
                    continue
                item = {
                    **entry,
                    "name": entry.get("display_name") or entry.get("name"),
                }
                model = _model_info(item).model_copy(update={"native_api": self.api})
                models.append(model)
            has_more = isinstance(payload, dict) and payload.get("has_more") is True
            last_id = payload.get("last_id") if isinstance(payload, dict) else None
            if not has_more or not isinstance(last_id, str) or last_id == after_id:
                break
            after_id = last_id
        self._models = {model.id: model for model in models}
        return models

    async def stream_chat(
        self,
        request: ChatRequest,
        *,
        session_id: str,
        emit: EventSink,
    ) -> StreamOutcome:
        payload = _payload(request, prompt_cache=getattr(self.config, "prompt_cache", True))
        headers = self._headers(session_id)
        secrets = _credential_values(headers)
        url = f"{self._api_root()}/messages"
        raw_lines: list[str] = []
        status = 0
        response_headers: dict[str, str] = {}
        text_parts: list[str] = []
        reasoning_parts: list[str] = []
        blocks: dict[int, dict[str, Any]] = {}
        partials: dict[int, dict[str, str]] = {}
        provider_items: list[dict[str, Any]] = []
        usage_raw: dict[str, Any] = {}
        finish_reason: str | None = None
        saw_terminal = False
        request_started = time.monotonic()

        try:
            async with self._client.stream("POST", url, headers=headers, json=payload) as response:
                status = response.status_code
                response_headers = dict(response.headers)
                if status >= 400:
                    body = (await response.aread()).decode("utf-8", errors="replace")
                    raise _http_error(
                        status, body, response.headers.get("retry-after"), secrets=secrets
                    )
                async for line in response.aiter_lines():
                    if not line:
                        continue
                    raw_lines.append(line)
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if not data:
                        continue
                    try:
                        event = json.loads(data)
                    except json.JSONDecodeError as exc:
                        raise ProviderError(
                            f"Malformed stream event: {_redact(data, secrets)[:160]}",
                            code="provider_bad_stream",
                            retryable=True,
                        ) from exc
                    if not isinstance(event, dict):
                        continue
                    kind = event.get("type")
                    if kind == "message_start":
                        message = event.get("message")
                        if isinstance(message, dict) and isinstance(message.get("usage"), dict):
                            usage_raw.update(message["usage"])
                    elif kind == "content_block_start":
                        _start_block(blocks, event)
                    elif kind == "content_block_delta":
                        await _delta_block(blocks, event, emit, text_parts, reasoning_parts)
                    elif kind == "content_block_stop":
                        _stop_block(
                            blocks,
                            event,
                            partials,
                            provider_items,
                        )
                    elif kind == "message_delta":
                        delta = event.get("delta")
                        if isinstance(delta, dict) and delta.get("stop_reason"):
                            finish_reason = FINISH_REASONS.get(
                                str(delta["stop_reason"]), str(delta["stop_reason"])
                            )
                        usage = event.get("usage")
                        if isinstance(usage, dict):
                            usage_raw.update(usage)
                    elif kind == "message_stop":
                        saw_terminal = True
                        break
                    elif kind == "error":
                        raise _stream_error(event.get("error") or event, secrets=secrets)
        except httpx.TimeoutException as exc:
            kind = type(exc).__name__
            detail = str(exc).strip() or "transport did not provide a detail"
            host = httpx.URL(self.config.base_url).host
            raise ProviderError(
                _redact(
                    f"Provider stream timed out ({kind}) after {self.config.timeout_s:g}s "
                    f"for {request.model} at {host}: {detail}. Retry, switch model, or raise "
                    "the provider timeout_s.",
                    secrets,
                ),
                code="provider_timeout",
                retryable=True,
            ) from None
        except httpx.HTTPError as exc:
            elapsed = time.monotonic() - request_started
            kind = type(exc).__name__
            detail = str(exc).strip() or "transport did not provide a detail"
            host = httpx.URL(self.config.base_url).host
            raise ProviderError(
                _redact(
                    f"Provider transport failed ({kind}) after {elapsed:.1f}s "
                    f"for {request.model} at {host}: {detail}",
                    secrets,
                ),
                code="provider_transport",
                retryable=True,
            ) from None

        if not saw_terminal:
            raise ProviderError(
                "Provider stream ended without message_stop",
                code="provider_bad_stream",
                retryable=True,
            )

        tool_calls = _assemble_tool_calls(partials)
        usage = _usage(usage_raw)
        outcome = StreamOutcome(
            provider=self.provider_name,
            model=request.model,
            text="".join(text_parts),
            reasoning="".join(reasoning_parts),
            tool_calls=tool_calls,
            usage=usage,
            finish_reason=finish_reason or ("tool_calls" if tool_calls else "stop"),
            provider_items=provider_items,
        )
        await emit(ProviderEvent(type="usage", usage=usage))
        await emit(ProviderEvent(type="finish", finish_reason=outcome.finish_reason))
        if self._record_path is not None:
            append_exchange(
                self._record_path,
                url=url,
                request_body=payload,
                status=status,
                response_headers=response_headers,
                response_body="\n".join(raw_lines),
            )
        return outcome


def _start_block(blocks: dict[int, dict[str, Any]], event: dict[str, Any]) -> None:
    index = event.get("index")
    content = event.get("content_block")
    if not isinstance(index, int) or not isinstance(content, dict):
        return
    kind = content.get("type")
    block: dict[str, Any] = {"type": kind}
    if kind == "tool_use":
        block.update(
            {
                "id": str(content.get("id") or ""),
                "name": str(content.get("name") or ""),
                "initial_input": content.get("input"),
                "arguments": "",
            }
        )
    elif kind == "thinking":
        block.update({"thinking": str(content.get("thinking") or ""), "signature": ""})
    elif kind == "text":
        block["text"] = str(content.get("text") or "")
    blocks[index] = block


async def _delta_block(
    blocks: dict[int, dict[str, Any]],
    event: dict[str, Any],
    emit: EventSink,
    text_parts: list[str],
    reasoning_parts: list[str],
) -> None:
    index = event.get("index")
    delta = event.get("delta")
    if not isinstance(index, int) or not isinstance(delta, dict):
        return
    block = blocks.setdefault(index, {"type": delta.get("type")})
    kind = delta.get("type")
    if kind == "text_delta":
        text = str(delta.get("text") or "")
        if text:
            block["text"] = str(block.get("text") or "") + text
            text_parts.append(text)
            await emit(ProviderEvent(type="text.delta", text=text))
    elif kind == "thinking_delta":
        text = str(delta.get("thinking") or "")
        if text:
            block["thinking"] = str(block.get("thinking") or "") + text
            reasoning_parts.append(text)
            await emit(ProviderEvent(type="reasoning.delta", text=text))
    elif kind == "signature_delta":
        block["signature"] = str(block.get("signature") or "") + str(delta.get("signature") or "")
    elif kind == "input_json_delta":
        fragment = str(delta.get("partial_json") or "")
        if fragment:
            block["arguments"] = str(block.get("arguments") or "") + fragment
            await emit(
                ProviderEvent(
                    type="tool_call.delta",
                    index=index,
                    tool_call_id=str(block.get("id") or "") or None,
                    tool_name=str(block.get("name") or "") or None,
                    arguments_delta=fragment,
                )
            )


def _stop_block(
    blocks: dict[int, dict[str, Any]],
    event: dict[str, Any],
    partials: dict[int, dict[str, str]],
    provider_items: list[dict[str, Any]],
) -> None:
    index = event.get("index")
    if not isinstance(index, int):
        return
    block = blocks.pop(index, None)
    if not isinstance(block, dict):
        return
    if block.get("type") == "thinking":
        thinking = str(block.get("thinking") or "")
        signature = str(block.get("signature") or "")
        if thinking:
            item: dict[str, Any] = {"type": "thinking", "thinking": thinking}
            if signature:
                item["signature"] = signature
            provider_items.append(item)
    elif block.get("type") == "tool_use":
        arguments = str(block.get("arguments") or "")
        if not arguments and isinstance(block.get("initial_input"), dict):
            arguments = json.dumps(block["initial_input"], ensure_ascii=False)
        partials[index] = {
            "id": str(block.get("id") or ""),
            "name": str(block.get("name") or ""),
            "arguments": arguments,
        }


def _usage(raw: dict[str, Any]) -> Usage:
    input_tokens = _as_int(raw.get("input_tokens"))
    cache_read = _as_int(raw.get("cache_read_input_tokens"))
    cache_write = _as_int(raw.get("cache_creation_input_tokens"))
    output_tokens = _as_int(raw.get("output_tokens"))
    return Usage(
        input_tokens=input_tokens + cache_read + cache_write,
        output_tokens=output_tokens,
        cache_read_tokens=cache_read,
        cache_write_tokens=cache_write,
        raw=raw,
    )


def _as_int(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def _payload(request: ChatRequest, *, prompt_cache: bool = True) -> dict[str, Any]:
    system_parts: list[str] = []
    messages: list[dict[str, Any]] = []
    for message in request.messages:
        if message.role == "system":
            if message.content:
                system_parts.append(message.content)
            continue
        if message.role == "user":
            blocks: list[dict[str, Any]] = []
            if message.content:
                blocks.append({"type": "text", "text": message.content})
            for attachment in message.attachments:
                if attachment.mime.startswith("image/"):
                    blocks.append(
                        {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": attachment.mime,
                                "data": attachment.data,
                            },
                        }
                    )
            if blocks:
                _append_message(messages, {"role": "user", "content": blocks})
        elif message.role == "assistant":
            blocks = []
            for item in message.provider_items:
                if isinstance(item, dict) and item.get("type") == "thinking":
                    blocks.append(item)
            if message.content:
                blocks.append({"type": "text", "text": message.content})
            for call in message.tool_calls:
                blocks.append(
                    {
                        "type": "tool_use",
                        "id": call.id,
                        "name": call.name,
                        "input": call.arguments,
                    }
                )
            if blocks:
                _append_message(messages, {"role": "assistant", "content": blocks})
        elif message.role == "tool":
            block = {
                "type": "tool_result",
                "tool_use_id": message.tool_call_id or "",
                "content": message.content or "",
            }
            if (
                messages
                and messages[-1]["role"] == "user"
                and all(part.get("type") == "tool_result" for part in messages[-1]["content"])
            ):
                messages[-1]["content"].append(block)
            else:
                messages.append({"role": "user", "content": [block]})

    payload: dict[str, Any] = {
        "model": request.model,
        "max_tokens": request.max_tokens or DEFAULT_MAX_TOKENS,
        "messages": messages,
        "stream": True,
    }
    if system_parts:
        system: list[dict[str, Any]] = [{"type": "text", "text": "\n\n".join(system_parts)}]
        if prompt_cache:
            system[0]["cache_control"] = {"type": "ephemeral"}
        payload["system"] = system
    if request.tools:
        payload["tools"] = [
            {
                "name": tool.name,
                "description": tool.description,
                "input_schema": tool.parameters,
            }
            for tool in request.tools
        ]
    if request.temperature is not None:
        payload["temperature"] = request.temperature
    if request.effort:
        effort = EFFORT_MAP.get(request.effort, request.effort)
        payload["output_config"] = {"effort": effort}
    payload.update(request.extra)
    return payload


def _append_message(messages: list[dict[str, Any]], message: dict[str, Any]) -> None:
    # Anthropic expects alternating roles. Merge adjacent messages with the
    # same role instead of sending a request the API will reject.
    if messages and messages[-1]["role"] == message["role"]:
        messages[-1]["content"].extend(message["content"])
    else:
        messages.append(message)


__all__ = ["AnthropicAdapter"]

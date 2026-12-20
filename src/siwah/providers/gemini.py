"""Google Gemini API adapter."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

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
)

FINISH_REASONS = {
    "STOP": "stop",
    "MAX_TOKENS": "length",
    "SAFETY": "content_filter",
    "RECITATION": "content_filter",
    "BLOCKLIST": "content_filter",
    "PROHIBITED_CONTENT": "content_filter",
    "SPII": "content_filter",
    "IMAGE_SAFETY": "content_filter",
    "MALFORMED_FUNCTION_CALL": "provider_error",
    "UNEXPECTED_TOOL_CALL": "provider_error",
}
THINKING_BUDGETS = {
    "minimal": 1024,
    "low": 2048,
    "medium": 4096,
    "high": 8192,
    "xhigh": 16384,
    "max": 24576,
}


class GeminiAdapter(ProviderAdapter):
    api = "gemini"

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
        if base.endswith("/v1beta") or base.endswith("/v1"):
            return base
        return f"{base}/v1beta"

    def _headers(self, session_id: str) -> dict[str, str]:
        headers = {
            key: value.format(version=__version__, session_id=session_id)
            for key, value in self.config.headers.items()
        }
        headers.setdefault("User-Agent", f"siwah/{__version__}")
        headers.setdefault("Accept", "text/event-stream")
        headers.setdefault("Content-Type", "application/json")
        if self.config.auth.scheme == "bearer":
            headers["x-goog-api-key"] = self._auth.require_key(self.provider_name, self.config.auth)
        return headers

    async def list_models(self) -> list[ModelInfo]:
        url = self.config.models_url or f"{self._api_root()}/models"
        headers = self._headers("models")
        secrets = _credential_values(headers)
        models: list[ModelInfo] = []
        page_token: str | None = None
        for _page in range(20):
            params: dict[str, Any] = {"pageSize": 1000}
            if page_token:
                params["pageToken"] = page_token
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
            entries = payload.get("models") if isinstance(payload, dict) else None
            if not isinstance(entries, list):
                raise ProviderError(
                    "Models response did not contain a models list", code="models_bad_response"
                )
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                methods = entry.get("supportedGenerationMethods")
                if isinstance(methods, list) and "generateContent" not in methods:
                    continue
                raw_name = entry.get("name")
                if not isinstance(raw_name, str) or not raw_name:
                    continue
                model_id = raw_name.removeprefix("models/")
                item = {
                    "id": model_id,
                    "name": entry.get("displayName") or model_id,
                    "limit": {
                        "context": entry.get("inputTokenLimit"),
                        "output": entry.get("outputTokenLimit"),
                    },
                }
                model = _model_info(item).model_copy(
                    update={"native_api": self.api, "supports_tools": True}
                )
                models.append(model)
            next_token = payload.get("nextPageToken") if isinstance(payload, dict) else None
            if not isinstance(next_token, str) or not next_token or next_token == page_token:
                break
            page_token = next_token
        self._models = {model.id: model for model in models}
        return models

    async def stream_chat(
        self,
        request: ChatRequest,
        *,
        session_id: str,
        emit: EventSink,
    ) -> StreamOutcome:
        payload = _payload(request)
        headers = self._headers(session_id)
        secrets = _credential_values(headers)
        model_id = request.model.removeprefix("models/")
        url = f"{self._api_root()}/models/{quote(model_id, safe='-._~')}:streamGenerateContent"
        raw_lines: list[str] = []
        status = 0
        response_headers: dict[str, str] = {}
        text_parts: list[str] = []
        reasoning_parts: list[str] = []
        partials: dict[int, dict[str, str]] = {}
        provider_items: list[dict[str, Any]] = []
        usage_raw: dict[str, Any] = {}
        finish_reason: str | None = None
        saw_terminal = False
        request_started = time.monotonic()

        try:
            async with self._client.stream(
                "POST", url, headers=headers, params={"alt": "sse"}, json=payload
            ) as response:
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
                        chunk = json.loads(data)
                    except json.JSONDecodeError as exc:
                        raise ProviderError(
                            f"Malformed stream event: {_redact(data, secrets)[:160]}",
                            code="provider_bad_stream",
                            retryable=True,
                        ) from exc
                    if not isinstance(chunk, dict):
                        continue
                    if isinstance(chunk.get("usageMetadata"), dict):
                        usage_raw.update(chunk["usageMetadata"])
                    feedback = chunk.get("promptFeedback")
                    if isinstance(feedback, dict) and feedback.get("blockReason"):
                        raise ProviderError(
                            f"Prompt blocked by provider: {feedback['blockReason']}",
                            code="content_filter",
                            retryable=False,
                        )
                    candidates = chunk.get("candidates")
                    if not isinstance(candidates, list) or not candidates:
                        continue
                    candidate = candidates[0]
                    if not isinstance(candidate, dict):
                        continue
                    content = candidate.get("content")
                    parts = content.get("parts") if isinstance(content, dict) else None
                    if isinstance(parts, list):
                        for part in parts:
                            if not isinstance(part, dict):
                                continue
                            await _handle_part(
                                part,
                                emit,
                                text_parts,
                                reasoning_parts,
                                partials,
                                provider_items,
                            )
                    raw_finish = candidate.get("finishReason")
                    if isinstance(raw_finish, str) and raw_finish:
                        if raw_finish == "MALFORMED_FUNCTION_CALL":
                            raise ProviderError(
                                "Provider returned a malformed function call",
                                code="provider_bad_stream",
                                retryable=True,
                            )
                        finish_reason = FINISH_REASONS.get(raw_finish, raw_finish.lower())
                        saw_terminal = True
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
                "Provider stream ended without a finish reason",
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
            finish_reason="tool_calls" if tool_calls and finish_reason == "stop" else finish_reason,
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


async def _handle_part(
    part: dict[str, Any],
    emit: EventSink,
    text_parts: list[str],
    reasoning_parts: list[str],
    partials: dict[int, dict[str, str]],
    provider_items: list[dict[str, Any]],
) -> None:
    if part.get("thought") is True:
        thought = part.get("text")
        if isinstance(thought, str) and thought:
            reasoning_parts.append(thought)
            await emit(ProviderEvent(type="reasoning.delta", text=thought))
        return
    text = part.get("text")
    if isinstance(text, str) and text:
        text_parts.append(text)
        await emit(ProviderEvent(type="text.delta", text=text))
        return
    call = part.get("functionCall")
    if not isinstance(call, dict):
        return
    name = call.get("name")
    if not isinstance(name, str) or not name:
        return
    args = call.get("args")
    arguments = json.dumps(args if isinstance(args, dict) else {}, ensure_ascii=False)
    index = len(partials)
    call_id = f"call_{index}"
    partials[index] = {"id": call_id, "name": name, "arguments": arguments}
    provider_items.append({"type": "gemini_part", "part": part})
    await emit(
        ProviderEvent(
            type="tool_call.delta",
            index=index,
            tool_call_id=call_id,
            tool_name=name,
            arguments_delta=arguments,
        )
    )


def _usage(raw: dict[str, Any]) -> Usage:
    prompt = _as_int(raw.get("promptTokenCount"))
    candidates = _as_int(raw.get("candidatesTokenCount"))
    thoughts = _as_int(raw.get("thoughtsTokenCount"))
    cached = _as_int(raw.get("cachedContentTokenCount"))
    return Usage(
        input_tokens=prompt,
        output_tokens=candidates + thoughts,
        reasoning_tokens=thoughts,
        cache_read_tokens=cached,
        raw=raw,
    )


def _as_int(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def _payload(request: ChatRequest) -> dict[str, Any]:
    system_parts: list[str] = []
    contents: list[dict[str, Any]] = []
    call_names: dict[str, str] = {}
    for message in request.messages:
        if message.role == "system":
            if message.content:
                system_parts.append(message.content)
            continue
        if message.role == "user":
            parts: list[dict[str, Any]] = []
            if message.content:
                parts.append({"text": message.content})
            for attachment in message.attachments:
                parts.append(
                    {
                        "inlineData": {
                            "mimeType": attachment.mime,
                            "data": attachment.data,
                        }
                    }
                )
            if parts:
                _append_content(contents, "user", parts)
        elif message.role == "assistant":
            for call in message.tool_calls:
                call_names[call.id] = call.name
            parts = []
            if message.content:
                parts.append({"text": message.content})
            replayed = [
                item["part"]
                for item in message.provider_items
                if isinstance(item, dict)
                and item.get("type") == "gemini_part"
                and isinstance(item.get("part"), dict)
            ]
            if replayed:
                parts.extend(replayed)
            else:
                for call in message.tool_calls:
                    parts.append(
                        {
                            "functionCall": {
                                "name": call.name,
                                "args": call.arguments,
                            }
                        }
                    )
            if parts:
                _append_content(contents, "model", parts)
        elif message.role == "tool":
            name = call_names.get(message.tool_call_id or "", "tool")
            parts = [
                {
                    "functionResponse": {
                        "name": name,
                        "response": {"content": message.content or ""},
                    }
                }
            ]
            _append_content(contents, "user", parts)

    payload: dict[str, Any] = {"contents": contents}
    if system_parts:
        payload["systemInstruction"] = {"parts": [{"text": "\n\n".join(system_parts)}]}
    if request.tools:
        payload["tools"] = [
            {
                "functionDeclarations": [
                    {
                        "name": tool.name,
                        "description": tool.description,
                        "parameters": tool.parameters,
                    }
                    for tool in request.tools
                ]
            }
        ]
    generation: dict[str, Any] = {}
    if request.temperature is not None:
        generation["temperature"] = request.temperature
    if request.max_tokens is not None:
        generation["maxOutputTokens"] = request.max_tokens
    if request.effort:
        generation["thinkingConfig"] = {
            "thinkingBudget": THINKING_BUDGETS.get(request.effort, 4096)
        }
    if generation:
        payload["generationConfig"] = generation
    payload.update(request.extra)
    return payload


def _append_content(contents: list[dict[str, Any]], role: str, parts: list[dict[str, Any]]) -> None:
    if contents and contents[-1]["role"] == role:
        contents[-1]["parts"].extend(parts)
    else:
        contents.append({"role": role, "parts": parts})


class VertexGeminiAdapter(GeminiAdapter):
    """Gemini on Google Cloud Vertex AI (OAuth bearer token, project in base_url)."""

    api = "vertex_gemini"

    def _api_root(self) -> str:
        return self.config.base_url.rstrip("/")

    def _headers(self, session_id: str) -> dict[str, str]:
        headers = {
            key: value.format(version=__version__, session_id=session_id)
            for key, value in self.config.headers.items()
        }
        headers.setdefault("User-Agent", f"siwah/{__version__}")
        headers.setdefault("Accept", "text/event-stream")
        headers.setdefault("Content-Type", "application/json")
        if self.config.auth.scheme == "bearer":
            headers["Authorization"] = (
                f"Bearer {self._auth.require_key(self.provider_name, self.config.auth)}"
            )
        elif self.config.auth.scheme == "api_key":
            headers["x-goog-api-key"] = self._auth.require_key(self.provider_name, self.config.auth)
        return headers

    async def list_models(self) -> list[ModelInfo]:
        models = await super().list_models()
        normalized = [
            model.model_copy(update={"id": model.id.rsplit("/", 1)[-1]}) for model in models
        ]
        self._models = {model.id: model for model in normalized}
        return normalized


__all__ = ["GeminiAdapter", "VertexGeminiAdapter"]

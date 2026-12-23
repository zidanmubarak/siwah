"""Agent Client Protocol (ACP) stdio bridge.

Implements the v1 editor surface: initialize, session/new, session/load,
session/prompt, session/cancel, image and embedded-context prompt blocks, and
bidirectional session/request_permission RPC. Tool execution stays local to
the agent; permission requests are sent to the editor when connected.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import sys
from collections.abc import Awaitable, Callable
from typing import Any

from .auth import AuthStore
from .config import Config
from .core.loop import AgentLoop, RunResult
from .core.storage import Session, Store
from .core.types import MessageAttachment
from .providers.registry import ProviderRegistry, RoleRouter
from .tools.base import ToolRegistry
from .tools.runtime import default_tools
from .version import __version__

EventSink = Callable[[str, dict[str, Any]], Awaitable[None]]
Runner = Callable[[Session, str, EventSink], Awaitable[RunResult]]


class AcpError(RuntimeError):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class AcpServer:
    def __init__(
        self,
        config: Config,
        store: Store,
        *,
        runner: Runner | None = None,
        write: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.config = config
        self.store = store
        self._runner = runner
        self._write = write or self._stdout_write
        self._sessions: dict[str, Session] = {}
        self._tasks: dict[str, asyncio.Task[Any]] = {}
        self._replies: set[asyncio.Task[Any]] = set()
        self._pending: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._next_request_id = 1
        self._client_connected = False
        self._client_capabilities: dict[str, Any] = {}
        self._initialized = False

    async def handle(self, message: dict[str, Any]) -> dict[str, Any] | None:
        method = message.get("method")
        request_id = message.get("id")
        raw_params = message.get("params")
        params: dict[str, Any] = raw_params if isinstance(raw_params, dict) else {}
        if method == "initialize":
            self._initialized = True
            capabilities = params.get("clientCapabilities")
            self._client_capabilities = capabilities if isinstance(capabilities, dict) else {}
            return self._result(
                request_id,
                {
                    "protocolVersion": 1,
                    "agentCapabilities": {
                        "loadSession": True,
                        "promptCapabilities": {
                            "image": True,
                            "audio": False,
                            "embeddedContext": True,
                        },
                        "mcpCapabilities": {"http": False, "sse": False},
                    },
                    "agentInfo": {"name": "siwah", "title": "siwah", "version": __version__},
                    "authMethods": [],
                },
            )
        if method == "session/new":
            if not self._initialized:
                return self._error(request_id, -32000, "initialize required")
            cwd = str(params.get("cwd", ""))
            if not cwd or not (cwd.startswith("/") or (len(cwd) > 2 and cwd[1] == ":")):
                return self._error(request_id, -32602, "cwd must be absolute")
            model = self.config.roles.main
            session = self.store.create_session(cwd=cwd, model=model, title="acp")
            self._sessions[session.id] = session
            return self._result(request_id, {"sessionId": session.id})
        if method == "session/prompt":
            if not self._initialized:
                return self._error(request_id, -32000, "initialize required")
            session_id = str(params.get("sessionId", ""))
            session = self._sessions.get(session_id) or self.store.get_session(session_id)
            if session is None:
                return self._error(request_id, -32002, "unknown session")
            text, attachments = _prompt_parts(params.get("prompt"))
            if not text and not attachments:
                return self._error(request_id, -32602, "prompt must contain text or an image")
            return await self._prompt(session, text, request_id, attachments=attachments)
        if method == "session/cancel":
            session_id = str(params.get("sessionId", ""))
            task = self._tasks.get(session_id)
            if task is not None:
                task.cancel()
            return None
        if method == "session/load":
            if not self._initialized:
                return self._error(request_id, -32000, "initialize required")
            session_id = str(params.get("sessionId", ""))
            session = self._sessions.get(session_id) or self.store.get_session(session_id)
            if session is None:
                return self._error(request_id, -32002, "unknown session")
            self._sessions[session.id] = session
            self._replay(session)
            return self._result(request_id, {})
        if method in {"shutdown", "exit"}:
            return self._result(request_id, {})
        return self._error(request_id, -32601, f"unknown method: {method}")

    async def serve(self, *, stdin: Any = None, stdout: Any = None) -> None:
        input_stream = stdin or sys.stdin
        output_stream = stdout or sys.stdout
        self._client_connected = True
        try:
            while True:
                line = await asyncio.to_thread(input_stream.readline)
                if not line:
                    break
                try:
                    message = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(message, dict):
                    continue
                if "method" not in message and "id" in message:
                    self._resolve_client_response(message)
                    continue
                if message.get("method") == "session/prompt":
                    # Keep reading stdin while the turn runs so session/cancel
                    # and client RPC responses can reach the active task.
                    task = asyncio.create_task(self._reply_to(message, output_stream))
                    self._replies.add(task)
                    task.add_done_callback(self._replies.discard)
                    continue
                response = await self.handle(message)
                if response is not None:
                    output_stream.write(json.dumps(response, ensure_ascii=False) + "\n")
                    output_stream.flush()
            # EOF must not discard responses for prompts already admitted.
            if self._replies:
                await asyncio.gather(*self._replies)
        finally:
            self._client_connected = False
            for future in self._pending.values():
                if not future.done():
                    future.set_exception(AcpError(-32000, "ACP client disconnected"))
            self._pending.clear()

    async def _reply_to(self, message: dict[str, Any], output_stream: Any) -> None:
        response: dict[str, Any] | None = None
        try:
            response = await self.handle(message)
        except asyncio.CancelledError:
            response = self._result(message.get("id"), {"stopReason": "cancelled"})
        except Exception as exc:  # keep the JSON-RPC stream alive
            print(f"acp: prompt failed: {exc}", file=sys.stderr, flush=True)
            response = self._error(message.get("id"), -32603, f"internal error: {exc}")
        if response is not None:
            output_stream.write(json.dumps(response, ensure_ascii=False) + "\n")
            output_stream.flush()

    async def _prompt(
        self,
        session: Session,
        text: str,
        request_id: Any,
        *,
        attachments: list[MessageAttachment] | None = None,
    ) -> dict[str, Any] | None:
        existing = self._tasks.get(session.id)
        if existing is not None and not existing.done():
            return self._error(request_id, -32000, "A prompt is already active for this session")

        async def emit(event: str, data: dict[str, Any]) -> None:
            update = _acp_update(event, data)
            if update is not None:
                self._write(
                    {
                        "jsonrpc": "2.0",
                        "method": "session/update",
                        "params": {"sessionId": session.id, "update": update},
                    }
                )

        task = asyncio.create_task(self._run(session, text, emit, attachments=attachments))
        self._tasks[session.id] = task
        try:
            result = await task
        except asyncio.CancelledError:
            return self._result(request_id, {"stopReason": "cancelled"})
        finally:
            if self._tasks.get(session.id) is task:
                self._tasks.pop(session.id, None)
        if result.error is not None:
            return self._error(request_id, -32603, f"prompt failed: {result.error}")
        return self._result(request_id, {"stopReason": "end_turn"})

    async def _run(
        self,
        session: Session,
        text: str,
        emit: EventSink,
        *,
        attachments: list[MessageAttachment] | None = None,
    ) -> RunResult:
        if self._runner is not None:
            return await self._runner(session, text, emit)
        registry = ProviderRegistry(self.config, AuthStore())
        router = RoleRouter(self.config, registry)
        loop = AgentLoop(
            config=self.config,
            store=self.store,
            router=router,
            tools=ToolRegistry(default_tools()),
            backend=self,
        )

        async def approve(request, request_id):
            from .permissions.policy import Approval

            if not self._client_connected:
                return Approval(
                    decision="deny",
                    reason="ACP client permission requests are not supported; use the TUI to approve",
                )
            try:
                return await self._approve(request, request_id, session.id)
            except (AcpError, TimeoutError):
                return Approval(
                    decision="deny",
                    reason="ACP client did not answer the permission request",
                )

        try:
            result = await loop.run(
                session,
                text,
                emit=emit,
                permission_resolver=approve,
                model_override=session.model,
                extend_budget=True,
                attachments=attachments,
            )
        finally:
            await loop.close_jobs()
            await registry.aclose()
        from .adapt.observer import _CORRECTION_HINTS
        from .canary_feed import record_surface_canary

        calls = self.store.get_tool_calls(session.id)
        errors = sum(
            1
            for call in calls
            if call.get("status") == "error"
            or (isinstance(call.get("result"), dict) and call["result"].get("ok") is False)
        )
        corrected = any(hint in (result.text or "").casefold() for hint in _CORRECTION_HINTS)
        record_surface_canary(
            self.config,
            session.id,
            surface="acp",
            tools=len(calls),
            errors=errors,
            corrected=corrected,
            aborted=bool(getattr(result, "aborted", False)),
            allowance=result.usage.allowance,
        )
        return result

    @property
    def supports_fs_read(self) -> bool:
        fs = self._client_capabilities.get("fs")
        return isinstance(fs, dict) and fs.get("readTextFile") is True

    @property
    def supports_fs_write(self) -> bool:
        fs = self._client_capabilities.get("fs")
        return isinstance(fs, dict) and fs.get("writeTextFile") is True

    @property
    def supports_terminal(self) -> bool:
        return self._client_capabilities.get("terminal") is True

    async def read_text_file(
        self,
        session_id: str,
        path: str,
        *,
        line: int | None = None,
        limit: int | None = None,
    ) -> str:
        params: dict[str, Any] = {"sessionId": session_id, "path": path}
        if line is not None:
            params["line"] = line
        if limit is not None:
            params["limit"] = limit
        result = await self._client_request("fs/read_text_file", params, timeout=60.0)
        content = result.get("content")
        if not isinstance(content, str):
            raise AcpError(-32603, "ACP fs/read_text_file returned no content")
        return content

    async def write_text_file(self, session_id: str, path: str, content: str) -> None:
        await self._client_request(
            "fs/write_text_file",
            {"sessionId": session_id, "path": path, "content": content},
            timeout=60.0,
        )

    async def run_terminal(
        self,
        session_id: str,
        command: str,
        *,
        cwd: str,
        timeout_s: float = 300.0,
    ) -> tuple[int, str]:
        if os.name == "nt":
            shell, shell_args = "cmd.exe", ["/c", command]
        else:
            shell, shell_args = "/bin/sh", ["-lc", command]
        created = await self._client_request(
            "terminal/create",
            {
                "sessionId": session_id,
                "command": shell,
                "args": shell_args,
                "cwd": cwd,
            },
            timeout=30.0,
        )
        terminal_id = created.get("terminalId")
        if not isinstance(terminal_id, str) or not terminal_id:
            raise AcpError(-32603, "ACP terminal/create returned no terminalId")
        try:
            waited = await self._client_request(
                "terminal/wait_for_exit",
                {"sessionId": session_id, "terminalId": terminal_id},
                timeout=max(30.0, timeout_s + 10.0),
            )
            exit_code_raw = waited.get("exitCode")
            try:
                exit_code = int(exit_code_raw) if exit_code_raw is not None else 0
            except (TypeError, ValueError):
                exit_code = 1
            if waited.get("signal"):
                exit_code = exit_code or 1
            output_result = await self._client_request(
                "terminal/output",
                {"sessionId": session_id, "terminalId": terminal_id},
                timeout=30.0,
            )
            output = str(output_result.get("output") or "")
            return exit_code, output
        finally:
            with contextlib.suppress(AcpError, TimeoutError):
                await self._client_request(
                    "terminal/release",
                    {"sessionId": session_id, "terminalId": terminal_id},
                    timeout=10.0,
                )

    async def _approve(self, request: Any, request_id: str, session_id: str):
        from .permissions.policy import Approval

        kinds = {"read": "read", "write": "edit", "bash": "execute", "network": "fetch"}
        tool_call: dict[str, Any] = {
            "toolCallId": request_id,
            "title": request.preview,
            "kind": kinds.get(request.kind, "other"),
            "status": "pending",
        }
        if request.path:
            tool_call["locations"] = [{"path": request.path}]
        options = [
            {"optionId": "allow_once", "name": "Allow once", "kind": "allow_once"},
            {"optionId": "allow_always", "name": "Always allow", "kind": "allow_always"},
            {"optionId": "reject_once", "name": "Reject", "kind": "reject_once"},
        ]
        result = await self._client_request(
            "session/request_permission",
            {"sessionId": session_id, "toolCall": tool_call, "options": options},
        )
        outcome = result.get("outcome") if isinstance(result, dict) else None
        if not isinstance(outcome, dict) or outcome.get("outcome") != "selected":
            return Approval(decision="deny", reason="Permission request cancelled")
        option_id = str(outcome.get("optionId") or "")
        if option_id == "allow_once":
            return Approval(decision="once")
        if option_id == "allow_always":
            return Approval(decision="always")
        return Approval(decision="deny", reason="Permission denied in editor")

    async def _client_request(
        self, method: str, params: dict[str, Any], *, timeout: float = 300.0
    ) -> dict[str, Any]:
        if not self._client_connected:
            raise AcpError(-32000, "ACP client is not connected")
        request_id = self._next_request_id
        self._next_request_id += 1
        loop = asyncio.get_running_loop()
        future: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._pending[request_id] = future
        self._write({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        try:
            response = await asyncio.wait_for(future, timeout=timeout)
        finally:
            self._pending.pop(request_id, None)
        if isinstance(response, dict) and response.get("error"):
            error = response["error"]
            message = error.get("message") if isinstance(error, dict) else str(error)
            raise AcpError(-32000, str(message))
        result = response.get("result") if isinstance(response, dict) else {}
        return result if isinstance(result, dict) else {}

    def _resolve_client_response(self, message: dict[str, Any]) -> None:
        request_id = message.get("id")
        if not isinstance(request_id, int):
            return
        future = self._pending.get(request_id)
        if future is None or future.done():
            return
        future.set_result(message)

    def _replay(self, session: Session) -> None:
        for message in self.store.get_messages(session.id):
            if not message.content:
                continue
            if message.role == "user":
                update = {
                    "sessionUpdate": "user_message_chunk",
                    "content": {"type": "text", "text": message.content},
                }
            elif message.role == "assistant":
                update = {
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": message.content},
                }
            else:
                continue
            self._write(
                {
                    "jsonrpc": "2.0",
                    "method": "session/update",
                    "params": {"sessionId": session.id, "update": update},
                }
            )

    def _result(self, request_id: Any, result: dict[str, Any]) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": request_id, "result": result}

    def _error(self, request_id: Any, code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}

    @staticmethod
    def _stdout_write(payload: dict[str, Any]) -> None:
        sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
        sys.stdout.flush()


def _prompt_parts(prompt: Any) -> tuple[str, list[MessageAttachment]]:
    if not isinstance(prompt, list):
        return "", []
    parts: list[str] = []
    attachments: list[MessageAttachment] = []
    for block in prompt:
        if not isinstance(block, dict):
            continue
        kind = block.get("type")
        if kind == "text":
            parts.append(str(block.get("text", "")))
        elif kind == "resource_link":
            name = str(block.get("name") or block.get("title") or "resource")
            uri = str(block.get("uri") or "")
            parts.append(f"[{name}]({uri})" if uri else name)
        elif kind == "resource":
            resource = block.get("resource")
            if isinstance(resource, dict):
                text = resource.get("text")
                if isinstance(text, str):
                    parts.append(text)
                elif resource.get("uri"):
                    parts.append(str(resource["uri"]))
        elif kind == "image":
            data = block.get("data")
            mime = block.get("mimeType")
            if isinstance(data, str) and isinstance(mime, str) and data:
                attachments.append(MessageAttachment(mime=mime, data=data))
    return "\n".join(part for part in parts if part), attachments


def _prompt_text(prompt: Any) -> str:
    return _prompt_parts(prompt)[0]


def _acp_update(event: str, data: dict[str, Any]) -> dict[str, Any] | None:
    if event == "message.delta" and data.get("text"):
        return {
            "sessionUpdate": "agent_message_chunk",
            "messageId": data.get("message_id"),
            "content": {"type": "text", "text": str(data["text"])},
        }
    if event == "reasoning.delta" and data.get("text"):
        return {
            "sessionUpdate": "agent_thought_chunk",
            "content": {"type": "text", "text": str(data["text"])},
        }
    if event == "tool.start":
        return {
            "sessionUpdate": "tool_call",
            "toolCallId": data.get("tool_call_id"),
            "title": str(data.get("name", "tool")),
            "kind": "other",
            "status": "pending",
        }
    if event == "tool.end":
        return {
            "sessionUpdate": "tool_call_update",
            "toolCallId": data.get("tool_call_id"),
            "status": "completed" if data.get("status") == "ok" else "failed",
        }
    return None


__all__ = ["AcpError", "AcpServer"]

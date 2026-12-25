"""Programmatic tool calling: run Python that can invoke Siwah tools."""

from __future__ import annotations

import asyncio
import contextlib
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

from ..jobs import safe_environment
from ..permissions.policy import PermissionRequest
from ..shell import captured_spawn_options
from .base import Tool, ToolContext, ToolResult, integer_property, object_schema, string_property

BRIDGE_PREFIX = "@@SIWAH_TOOL@@"
BOOTSTRAP = r"""
import json
import sys

code_path = sys.argv[1]

def call_tool(name, **kwargs):
    payload = {"name": name, "arguments": kwargs}
    sys.stdout.write("\n" + "@@SIWAH_TOOL@@" + json.dumps(payload) + "\n")
    sys.stdout.flush()
    line = sys.stdin.readline()
    if not line:
        raise RuntimeError("siwah tool bridge closed")
    response = json.loads(line)
    if not response.get("ok"):
        raise RuntimeError(response.get("error") or response.get("output") or "tool failed")
    return response.get("output", "")

with open(code_path, "r", encoding="utf-8") as handle:
    source = handle.read()
exec(compile(source, "<siwah-code>", "exec"), {"__name__": "__main__", "call_tool": call_tool})
"""


class ExecuteCodeTool(Tool):
    name = "execute_code"
    description = (
        "Run Python in a subprocess that can call other Siwah tools through "
        "call_tool(name, **arguments). Use for loops, batch processing, or a "
        "pipeline that genuinely needs Python computation or many tool calls in "
        "one round. Print results to stdout. Use read_file, grep, and glob to "
        "inspect workspace files instead of printing file slices from Python."
    )
    kind = "bash"
    parameters = object_schema(
        {
            "code": string_property("Python source code to execute."),
            "timeout_s": integer_property("Timeout in seconds (default 120, max 600).", 120),
        },
        ["code"],
    )

    async def run(self, context: ToolContext, **arguments: Any) -> ToolResult:
        if context.sandbox is not None:
            return ToolResult.failure(
                "execute_code is unavailable while a command sandbox is active; "
                "use bash or file tools instead.",
                error_kind="policy",
            )
        code = str(arguments.get("code") or "")
        if not code.strip():
            return ToolResult.failure("code must not be empty")
        allowed, reason = await context.authorize(
            PermissionRequest(
                tool=self.name,
                kind="bash",
                preview=f"Execute Python ({len(code)} chars)",
                command="python",
            )
        )
        if not allowed:
            return ToolResult.failure(reason or "Code execution denied", error_kind="policy")
        registry = context.tool_registry
        if registry is None:
            return ToolResult.failure("Tool registry is unavailable for execute_code")
        timeout = min(
            max(float(arguments.get("timeout_s", 120)), 1.0),
            600.0,
        )
        excluded_env = (
            {
                provider.auth.env
                for provider in context.router.config.providers.values()
                if provider.auth.env
            }
            if context.router is not None
            else set()
        )
        with tempfile.NamedTemporaryFile(
            "w", suffix=".py", encoding="utf-8", delete=False
        ) as handle:
            handle.write(code)
            code_path = Path(handle.name)
        try:
            return await self._execute(context, registry, code_path, timeout, excluded_env)
        finally:
            with contextlib.suppress(OSError):
                code_path.unlink(missing_ok=True)

    async def _execute(
        self,
        context: ToolContext,
        registry: Any,
        code_path: Path,
        timeout: float,
        excluded_env: set[str],
    ) -> ToolResult:
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-u",
            "-c",
            BOOTSTRAP,
            str(code_path),
            cwd=str(context.workspace),
            env=safe_environment(excluded_env),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            **captured_spawn_options(),
        )
        if process.stdin is None or process.stdout is None or process.stderr is None:
            return ToolResult.failure("execute_code could not open subprocess pipes")
        stdin: asyncio.StreamWriter = process.stdin
        stdout: asyncio.StreamReader = process.stdout
        stderr: asyncio.StreamReader = process.stderr
        stdout_chunks: list[str] = []
        tool_calls: list[dict[str, Any]] = []

        async def read_stdout() -> None:
            while True:
                line = await stdout.readline()
                if not line:
                    break
                text = line.decode("utf-8", errors="replace")
                marker = text.find(BRIDGE_PREFIX)
                if marker != -1:
                    if marker > 0:
                        stdout_chunks.append(text[:marker])
                    payload_text = text[marker + len(BRIDGE_PREFIX) :].strip()
                    try:
                        payload = json.loads(payload_text)
                    except json.JSONDecodeError:
                        stdout_chunks.append(text)
                        continue
                    name = str(payload.get("name") or "")
                    arguments = payload.get("arguments")
                    if name == self.name or not isinstance(arguments, dict):
                        response = {"ok": False, "error": "Recursive or invalid tool call"}
                    else:
                        result = await registry.execute(name, context, arguments)
                        tool_calls.append(
                            {
                                "name": name,
                                "ok": result.ok,
                                "output": result.output[:500],
                            }
                        )
                        response = {
                            "ok": result.ok,
                            "output": result.output,
                            "error": result.error,
                        }
                    stdin.write((json.dumps(response) + "\n").encode("utf-8"))
                    await stdin.drain()
                else:
                    stdout_chunks.append(text)

        stdout_task = asyncio.create_task(read_stdout())
        stderr_task = asyncio.create_task(stderr.read())

        async def cleanup() -> None:
            if process.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    process.terminate()
                try:
                    await asyncio.wait_for(process.wait(), timeout=3)
                except TimeoutError:
                    with contextlib.suppress(ProcessLookupError):
                        process.kill()
            for task in (stdout_task, stderr_task):
                if not task.done():
                    task.cancel()
            for task in (stdout_task, stderr_task):
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task

        try:
            _, stderr_raw = await asyncio.wait_for(
                asyncio.gather(stdout_task, stderr_task), timeout=timeout
            )
            await process.wait()
        except asyncio.CancelledError:
            await cleanup()
            raise
        except TimeoutError:
            await cleanup()
            return ToolResult.failure(
                f"execute_code timed out after {timeout:g}s", error_kind="timeout"
            )
        stdout_text = "".join(stdout_chunks).strip()
        stderr_text = stderr_raw.decode("utf-8", errors="replace").strip()
        output_parts = [part for part in (stdout_text, stderr_text) if part]
        output = "\n".join(output_parts) if output_parts else "(no output)"
        if process.returncode:
            return ToolResult(
                ok=False,
                output=output,
                error=f"Python exited with status {process.returncode}",
                error_kind="exit_status",
                data={"exit_code": process.returncode, "tool_calls": tool_calls},
            )
        return ToolResult.success(output, data={"exit_code": 0, "tool_calls": tool_calls})


__all__ = ["ExecuteCodeTool"]

"""Shell, todo, user-question, and web tools."""

from __future__ import annotations

import asyncio
import contextlib
import html
import ipaddress
import re
import shlex
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import httpx
from pydantic import ValidationError

from ..core.questions import Question
from ..jobs import safe_environment, stop_and_drain
from ..permissions.policy import PermissionRequest, command_segments
from ..redaction import redact_secrets
from ..shell import captured_argv, captured_spawn_options, shell_argv
from ..shell import terminate_captured_tree as terminate_process_tree
from .base import (
    TodoItem,
    Tool,
    ToolContext,
    ToolResult,
    boolean_property,
    integer_property,
    object_schema,
    string_property,
)

_SERVER_PROGRAMS = {"uvicorn", "gunicorn"}
_SERVER_MODULES = {"http.server", "uvicorn", "gunicorn"}


def _program_name(token: str) -> str:
    name = Path(token).name.casefold()
    for suffix in (".exe", ".com", ".bat", ".cmd"):
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return name


async def _read_with_progress(
    process: asyncio.subprocess.Process, context: ToolContext
) -> tuple[bytes, bytes | None]:
    """Collect stdout while publishing redacted chunks for live tool cards."""
    chunks: list[bytes] = []
    assert process.stdout is not None
    while True:
        chunk = await process.stdout.read(16 * 1024)
        if not chunk:
            break
        chunks.append(chunk)
        if context.emit is not None and context.tool_call_id:
            text = redact_secrets(chunk.decode("utf-8", errors="replace"))
            if text:
                with contextlib.suppress(Exception):
                    await context.emit(
                        "tool.progress", {"tool_call_id": context.tool_call_id, "chunk": text}
                    )
    await process.wait()
    return b"".join(chunks), None


def _looks_long_running(command: str) -> bool:
    return any(_segment_is_server(tokens) for tokens in command_segments(command))


def _segment_is_server(tokens: list[str]) -> bool:
    if not tokens:
        return False
    program = _program_name(tokens[0])
    args = [token.casefold() for token in tokens[1:]]
    if program in _SERVER_PROGRAMS:
        return True
    if program == "vite":
        return args[:1] != ["build"]
    if program == "next":
        return "dev" in args
    if program == "webpack":
        return "serve" in args
    if program == "flask":
        return "run" in args
    if program == "django-admin":
        return "runserver" in args
    if program in {"npm", "pnpm", "yarn", "bun"}:
        return args[:1] in (["dev"], ["serve"], ["start"]) or args[:2] in (
            ["run", "dev"],
            ["run", "serve"],
            ["run", "start"],
        )
    if program in {"npx", "pnpx"}:
        return bool(args) and _segment_is_server(args)
    if program == "uv":
        return args[:1] == ["run"] and _segment_is_server(args[1:])
    if program in {"python", "python3", "py"}:
        if "-m" in args:
            position = args.index("-m")
            module = args[position + 1] if position + 1 < len(args) else ""
            if module in _SERVER_MODULES:
                return True
            if module == "flask" and "run" in args[position + 2 :]:
                return True
        return any(arg.endswith("manage.py") for arg in args) and "runserver" in args
    if program in {"bash", "sh", "zsh", "cmd", "powershell", "pwsh"}:
        for position, arg in enumerate(args):
            if arg == "/c" or (arg.startswith("-") and "c" in arg[1:]):
                return _looks_long_running(" ".join(args[position + 1 :]))
    return False


class BashTool(Tool):
    name = "bash"
    description = (
        "Run a shell command in the workspace and return its combined output. "
        "Every call starts in the workspace root; the working directory is not "
        "shared between calls. Use workspace-relative paths and pass workdir for "
        "a subdirectory instead of prefixing the command with cd. Do not cd to "
        "the workspace root or an absolute path to it. "
        "Commands use POSIX/bash syntax (Git Bash on Windows when available). "
        "Use background=true for servers and watchers."
    )
    kind = "bash"
    parameters = object_schema(
        {
            "command": string_property("Shell command to run."),
            "workdir": string_property(
                "Optional subdirectory relative to the workspace root. Prefer this "
                "over a leading cd in the command."
            ),
            "timeout_s": integer_property("Timeout in seconds (default 300, max 600).", 300),
            "background": {
                "type": "boolean",
                "description": "Start a background job instead of waiting for completion.",
            },
        },
        ["command"],
    )

    async def run(self, context: ToolContext, **arguments: Any) -> ToolResult:
        command = str(arguments["command"])
        raw_workdir = str(arguments.get("workdir") or "").strip()
        shown_command = redact_secrets(command)
        excluded_env = (
            {
                provider.auth.env
                for provider in context.router.config.providers.values()
                if provider.auth.env
            }
            if context.router is not None
            else set()
        )
        preview = f"$ (in {raw_workdir}) {shown_command}" if raw_workdir else f"$ {shown_command}"
        allowed, reason = await context.authorize(
            PermissionRequest(
                tool=self.name,
                kind="bash",
                command=command,
                preview=preview,
            )
        )
        if not allowed:
            return ToolResult.failure(reason or "Command denied", error_kind="policy")
        workspace_root = context.workspace.resolve()
        cwd = workspace_root
        if raw_workdir:
            candidate = Path(raw_workdir)
            if candidate.is_absolute():
                return ToolResult.failure("workdir must be relative to the workspace root")
            resolved = (workspace_root / candidate).resolve()
            if resolved != workspace_root and workspace_root not in resolved.parents:
                return ToolResult.failure("workdir must stay inside the workspace")
            if not resolved.is_dir():
                return ToolResult.failure(f"workdir does not exist: {raw_workdir}")
            cwd = resolved
        if bool(arguments.get("background")):
            if context.sandbox is not None:
                return ToolResult.failure(
                    "Background commands with a configured sandbox are not supported. "
                    "Run in the foreground; refusing to launch an unsandboxed host job."
                )
            manager = context.jobs
            if manager is None:
                return ToolResult.failure("Background jobs are unavailable")
            try:
                job = await manager.start(
                    command,
                    tool_call_id=context.tool_call_id,
                    emit=context.emit,
                    excluded_env=excluded_env,
                    cwd=cwd,
                )
            except RuntimeError as exc:
                return ToolResult.failure(redact_secrets(str(exc)))
            return ToolResult.success(
                f"started {job.id}: {shown_command}",
                data={"job_id": job.id, "background": True},
            )
        if _looks_long_running(command):
            return ToolResult.failure(
                "This command looks like a long-running server or watcher. "
                "Use background=true and poll it with jobs, or run a bounded test with "
                "timeout_s. Do not repeat it unchanged.",
                error_kind="long_running",
            )
        timeout = min(float(arguments.get("timeout_s", context.agent_config.bash_timeout_s)), 600.0)
        backend = context.backend
        if (
            backend is not None
            and getattr(backend, "supports_terminal", False)
            and context.sandbox is None
        ):
            try:
                exit_code, output = await backend.run_terminal(
                    context.session_id,
                    command,
                    cwd=str(cwd),
                    timeout_s=timeout,
                )
            except Exception as exc:
                return ToolResult.failure(f"ACP terminal failed: {exc}")
            output = redact_secrets(output)
            if exit_code != 0:
                return ToolResult(
                    ok=False,
                    output=output,
                    error=(
                        f"Command exited with status {exit_code}. This is command output, "
                        "not a harness failure; inspect it and change the command or code. Do not "
                        "repeat it unchanged."
                    ),
                    error_kind="exit_status",
                    data={"exit_code": exit_code, "remote": True},
                )
            return ToolResult.success(
                output or "(no output)", data={"exit_code": 0, "remote": True}
            )
        if context.sandbox is not None:
            sandbox_command = (
                command
                if cwd == workspace_root
                else f"cd -- {shlex.quote(raw_workdir)} && {command}"
            )
            sandboxed = await context.sandbox.shell(sandbox_command, timeout_s=timeout)
            return ToolResult(
                ok=sandboxed.ok,
                output=redact_secrets(sandboxed.output),
                error=None
                if sandboxed.ok
                else (
                    f"Sandbox command exited with {sandboxed.returncode}. This is command "
                    "output, not a harness failure; inspect it and change the command."
                ),
                error_kind=None if sandboxed.ok else "exit_status",
                data={"exit_code": sandboxed.returncode, "sandbox": sandboxed.backend},
            )
        process = await asyncio.create_subprocess_exec(
            *captured_argv(shell_argv(command)),
            cwd=str(cwd),
            env=safe_environment(excluded_env),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            **captured_spawn_options(),
        )
        stream_progress = context.emit is not None and bool(context.tool_call_id)
        reader = asyncio.create_task(
            _read_with_progress(process, context) if stream_progress else process.communicate()
        )
        try:
            stdout, _ = await asyncio.wait_for(asyncio.shield(reader), timeout=timeout)
        except asyncio.CancelledError:
            await stop_and_drain(process, reader, terminate=terminate_process_tree)
            raise
        except TimeoutError:
            data = await stop_and_drain(process, reader, terminate=terminate_process_tree)
            partial = redact_secrets(data.decode("utf-8", errors="replace"))
            message = (
                f"Command timed out after {timeout:g}s: {shown_command}. "
                "Increase timeout_s (max 600), run a server with background=true, or split "
                "the command. Do not repeat it unchanged."
            )
            if partial:
                message += f"\n\nPartial output before timeout:\n{partial}"
            return ToolResult.failure(message, error_kind="timeout")
        output = redact_secrets(stdout.decode("utf-8", errors="replace"))
        if process.returncode != 0:
            return ToolResult(
                ok=False,
                output=output,
                error=(
                    f"Command exited with status {process.returncode}. This is command output, "
                    "not a harness failure; inspect it and change the command or code. Do not "
                    "repeat it unchanged."
                ),
                error_kind="exit_status",
            )
        return ToolResult.success(output or "(no output)", data={"exit_code": 0})


class JobsTool(Tool):
    name = "jobs"
    description = "List, tail, or kill background shell jobs."
    kind = "read"
    parameters = object_schema(
        {
            "action": {
                "type": "string",
                "enum": ["list", "tail", "kill"],
                "description": "Job operation.",
            },
            "job_id": string_property("Job id for tail or kill."),
            "lines": integer_property("Number of tail lines.", 200),
        },
        ["action"],
    )

    async def run(self, context: ToolContext, **arguments: Any) -> ToolResult:
        manager = context.jobs
        if manager is None:
            return ToolResult.failure("Background jobs are unavailable")
        action = str(arguments["action"])
        if action == "list":
            jobs = [job.summary() for job in manager.list()]
            if not jobs:
                return ToolResult.success("(no background jobs)")
            return ToolResult.success(
                "\n".join(
                    f"{job['id']} {job['status']} rc={job['returncode']} {job['command']}"
                    for job in jobs
                ),
                data={"jobs": jobs},
            )
        job_id = str(arguments.get("job_id", ""))
        if not job_id:
            return ToolResult.failure("job_id is required")
        try:
            if action == "tail":
                output = manager.tail(job_id, int(arguments.get("lines", 200)))
                return ToolResult.success(output or "(no output)", data={"job_id": job_id})
            if action == "kill":
                killed = await manager.kill(job_id)
                return ToolResult.success(
                    f"{'killed' if killed else 'already stopped'} {job_id}",
                    data={"job_id": job_id, "killed": killed},
                )
        except KeyError:
            return ToolResult.failure(f"Unknown job: {job_id}")
        return ToolResult.failure(f"Unknown jobs action: {action}")


_TODO_STATUSES = {"pending", "in_progress", "done", "blocked"}
_TODO_STATUS_ALIASES = {
    "active": "in_progress",
    "complete": "done",
    "completed": "done",
    "canceled": "blocked",
    "cancelled": "blocked",
}


class TodoTool(Tool):
    name = "todo"
    description = (
        "Read or update the session todo list. Omit `items` to read. Provided items "
        "update existing ids or add new items without deleting other items. Keep "
        "unfinished items and mark work done or blocked as it finishes. Set "
        "`replace=true` only to replace the whole list; this is rejected when it "
        "would drop pending or in_progress items."
    )
    kind = "read"
    plan_mode = True
    parameters = object_schema(
        {
            "items": {
                "type": "array",
                "description": "Todo items to update or add. Omit to read the current list.",
                "items": {
                    "type": "object",
                    "properties": {
                        "id": {
                            "type": "string",
                            "description": "Existing item id to update; omit to add a new item.",
                        },
                        "content": {
                            "type": "string",
                            "description": "Task description; required when adding a new item.",
                        },
                        "status": {
                            "type": "string",
                            "description": (
                                "pending, in_progress/active, done/complete/completed, or "
                                "blocked/canceled/cancelled."
                            ),
                            "enum": [
                                "pending",
                                "in_progress",
                                "done",
                                "blocked",
                                "active",
                                "complete",
                                "completed",
                                "canceled",
                                "cancelled",
                            ],
                        },
                    },
                    "additionalProperties": False,
                },
            },
            "replace": {
                "type": "boolean",
                "description": "Replace the entire list; refused if unfinished items would be dropped.",
                "default": False,
            },
        }
    )

    async def run(self, context: ToolContext, **arguments: Any) -> ToolResult:
        items = arguments.get("items")
        replace = bool(arguments.get("replace", False))
        if items is not None:
            if not isinstance(items, list):
                return ToolResult.failure("items must be a list of todo objects.")
            parsed: list[dict[str, str]] = []
            for position, item in enumerate(items, start=1):
                if not isinstance(item, dict):
                    return ToolResult.failure(f"Todo item {position} must be an object.")
                raw_id = item.get("id")
                item_id = str(raw_id).strip() if raw_id is not None else ""
                raw_content = item.get("content")
                content = str(raw_content).strip() if raw_content is not None else ""
                status = ""
                raw_status = item.get("status")
                if raw_status is not None and str(raw_status).strip():
                    status = str(raw_status).strip().lower()
                    status = _TODO_STATUS_ALIASES.get(status, status)
                    if status not in _TODO_STATUSES:
                        return ToolResult.failure(
                            f"Unknown todo status '{raw_status}'. Use pending, in_progress, "
                            "done, or blocked."
                        )
                parsed.append({"id": item_id, "content": content, "status": status})

            if replace:
                incoming_ids = {entry["id"] for entry in parsed if entry["id"]}
                dropped = [
                    item
                    for item in context.todos
                    if item.status not in {"done", "blocked"} and item.id not in incoming_ids
                ]
                if dropped:
                    listing = "; ".join(
                        f"{item.id} ({item.status}): {item.content}" for item in dropped
                    )
                    return ToolResult.failure(
                        "Refusing to replace the todo list because it would drop unfinished "
                        f"items: {listing}. Keep their ids (marking them done or blocked if "
                        "appropriate) or omit replace=true to update and add items without "
                        "deleting existing ones."
                    )
                replacement: list[TodoItem] = []
                used_ids: set[str] = set()
                next_id = 1
                for entry in parsed:
                    content = entry["content"]
                    item_id = entry["id"]
                    if not content:
                        if item_id:
                            return ToolResult.failure(
                                f"Todo item '{item_id}' is missing content; a replacement list "
                                "must include content for every item."
                            )
                        return ToolResult.failure("Every new todo item requires content.")
                    if not item_id:
                        while str(next_id) in used_ids:
                            next_id += 1
                        item_id = str(next_id)
                        next_id += 1
                    if item_id in used_ids:
                        return ToolResult.failure(f"Duplicate todo id '{item_id}'.")
                    used_ids.add(item_id)
                    replacement.append(
                        TodoItem(
                            id=item_id,
                            content=content,
                            status=entry["status"] or "pending",
                        )
                    )
                context.todos = replacement
            else:
                todos = [item.model_copy() for item in context.todos]
                by_id = {item.id: item for item in todos}
                numeric_ids = [int(item_id) for item_id in by_id if item_id.isdigit()]
                next_id = max(numeric_ids, default=0) + 1
                for entry in parsed:
                    item_id = entry["id"]
                    content = entry["content"]
                    status = entry["status"]
                    if item_id and item_id in by_id:
                        target = by_id[item_id]
                        if content:
                            target.content = content
                        if status:
                            target.status = status
                        continue
                    if not content:
                        if item_id:
                            return ToolResult.failure(
                                f"Todo id '{item_id}' does not exist and has no content; "
                                "new items require content."
                            )
                        return ToolResult.failure("New todo items require content.")
                    if not item_id:
                        while str(next_id) in by_id:
                            next_id += 1
                        item_id = str(next_id)
                        next_id += 1
                    new_item = TodoItem(
                        id=item_id,
                        content=content,
                        status=status or "pending",
                    )
                    todos.append(new_item)
                    by_id[item_id] = new_item
                context.todos = todos

        lines = [f"[{item.status}] {item.id}: {item.content}" for item in context.todos]
        output = "\n".join(lines) or "(no todos)"
        data: dict[str, Any] = {"count": len(context.todos)}
        if (
            len(context.todos) >= 3
            and all(item.status in {"done", "blocked"} for item in context.todos)
            and not any(
                re.search(
                    r"verify|verif|test|lint|typecheck|type-check|check|validate",
                    item.content,
                    re.IGNORECASE,
                )
                for item in context.todos
            )
            and context.verify_report is None
        ):
            output += (
                "\nVerification reminder: this multi-step plan closed without a "
                "verification step. Run the project checks or the verification agent "
                "before claiming completion."
            )
            data["verification_reminder"] = True
        return ToolResult.success(output, data=data)


_QUESTION_OPTION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "label": string_property("Short choice label."),
        "description": string_property("One-line explanation of the choice."),
    },
    "required": ["label"],
    "additionalProperties": False,
}

_QUESTION_ITEM_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "header": string_property("Very short label (max 30 characters)."),
        "question": string_property("Complete question for the user."),
        "options": {
            "type": "array",
            "description": (
                "Distinct choices in display order. Keep labels to 1-5 words. "
                "Do not add a separate free-form option."
            ),
            "maxItems": 8,
            "items": _QUESTION_OPTION_SCHEMA,
        },
        "multiple": boolean_property("Allow selecting more than one choice.", False),
        "allow_custom": boolean_property("Allow an answer other than a listed choice.", True),
    },
    "required": ["question"],
    "additionalProperties": False,
}


class AskUserTool(Tool):
    name = "ask_user"
    description = (
        "Ask one or more questions and wait for the user's answers. Supply concise options "
        "when the user can choose between specific directions; set multiple=true for a "
        "multi-select question. A custom answer is available by default. If you recommend "
        "an option, put it first and end its label with (Recommended)."
    )
    kind = "user"
    plan_mode = True
    parameters = object_schema(
        {
            "question": string_property("Question for the user; omit when using questions."),
            "header": string_property("Very short label (max 30 characters)."),
            "options": {
                "type": "array",
                "description": (
                    "Distinct choices in display order. Keep labels to 1-5 words. "
                    "Do not add a separate free-form option."
                ),
                "maxItems": 8,
                "items": _QUESTION_OPTION_SCHEMA,
            },
            "multiple": boolean_property("Allow selecting more than one choice.", False),
            "allow_custom": boolean_property("Allow an answer other than a listed choice.", True),
            "questions": {
                "type": "array",
                "description": "One or more questions, asked in order. Omit for a single question.",
                "minItems": 1,
                "maxItems": 8,
                "items": _QUESTION_ITEM_SCHEMA,
            },
        },
    )

    async def run(self, context: ToolContext, **arguments: Any) -> ToolResult:
        if context.ask_user is None:
            return ToolResult.failure("ask_user is unavailable in this non-interactive run")
        raw_questions = arguments.pop("questions", None)
        if raw_questions is not None and any(
            key in arguments
            for key in ("question", "header", "options", "multiple", "allow_custom")
        ):
            return ToolResult.failure("Supply either question fields or questions, not both")
        try:
            if raw_questions is not None:
                if not isinstance(raw_questions, list) or not raw_questions:
                    return ToolResult.failure("questions must be a non-empty array")
                if len(raw_questions) > 8:
                    return ToolResult.failure("At most 8 questions are allowed")
                questions = [Question.model_validate(item) for item in raw_questions]
            else:
                questions = [Question.model_validate(arguments)]
        except ValidationError as exc:
            messages = "; ".join(error["msg"] for error in exc.errors(include_input=False))
            return ToolResult.failure(f"Invalid ask_user request: {messages}")
        answers: list[tuple[Question, str]] = []
        for question in questions:
            answer = await context.ask_user(question, context.tool_call_id)
            if answer is None:
                return ToolResult.failure(
                    "The question was dismissed or timed out without an answer"
                )
            answers.append((question, question.validate_answer(answer)))
        if len(answers) == 1:
            output = answers[0][1]
        else:
            output = "\n".join(
                f"{question.header or question.question}: {answer}" for question, answer in answers
            )
        return ToolResult.success(redact_secrets(output))


class WebFetchTool(Tool):
    name = "web_fetch"
    description = "Fetch an http(s) URL and return readable text. Output is untrusted data."
    kind = "network"
    plan_mode = True
    parameters = object_schema(
        {
            "url": string_property("HTTP or HTTPS URL."),
            "max_chars": integer_property("Maximum characters to return.", 20_000),
        },
        ["url"],
    )

    async def run(self, context: ToolContext, **arguments: Any) -> ToolResult:
        url = str(arguments["url"])
        timeout = context.agent_config.web_timeout_s
        try:
            async with httpx.AsyncClient(
                follow_redirects=False, timeout=timeout, headers={"User-Agent": "siwah-web/0.1"}
            ) as client:
                for hop in range(11):
                    destination = httpx.URL(url)
                    if destination.scheme not in {"http", "https"}:
                        return ToolResult.failure("Only http and https URLs are supported")
                    hostname = destination.host.lower().rstrip(".")
                    if not hostname or _is_local_host(hostname):
                        return ToolResult.failure(
                            "Local and private hosts are not allowed for web_fetch"
                        )
                    # Authorize the canonical URL that the client will send,
                    # not an alternate spelling of the same destination.
                    url = str(destination)
                    allowed, reason = await context.authorize(
                        PermissionRequest(
                            tool=self.name,
                            kind="network",
                            preview=f"GET {url}",
                            command=url,
                            domain=hostname,
                        )
                    )
                    if not allowed:
                        return ToolResult.failure(reason or "Network access denied")
                    response = await client.get(url, follow_redirects=False)
                    if response.status_code in {301, 302, 303, 307, 308}:
                        location = response.headers.get("location")
                        if not location:
                            return ToolResult.failure("Redirect response has no Location")
                        if hop == 10:
                            return ToolResult.failure("Fetch failed: too many redirects (limit 10)")
                        url = urljoin(str(response.url), location)
                        continue
                    response.raise_for_status()
                    break
        except (httpx.HTTPError, httpx.InvalidURL, ValueError) as exc:
            return ToolResult.failure(f"Fetch failed: {exc}")
        content_type = response.headers.get("content-type", "")
        text = response.text
        if "html" in content_type:
            text = _html_to_text(text)
        limit = min(max(int(arguments.get("max_chars", 20_000)), 1), 200_000)
        if len(text) > limit:
            text = text[:limit] + f"\n... truncated {len(text) - limit} characters"
        return ToolResult.success(
            text, data={"status": response.status_code, "url": str(response.url)}
        )


def _is_local_host(hostname: str) -> bool:
    hostname = hostname.lower().rstrip(".")
    if hostname in {"localhost", "localhost.localdomain"} or hostname.endswith(
        (".localhost", ".local")
    ):
        return True
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        # Reject non-canonical numeric/legacy IPv4 forms instead of relying on
        # platform-specific resolver interpretation (e.g. 127.1 or 2130706433).
        return bool(re.fullmatch(r"[0-9.]+", hostname)) or any(
            part.lower().startswith("0x") for part in hostname.split(".")
        )
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return not address.is_global


def _html_to_text(value: str) -> str:
    value = re.sub(r"(?is)<(script|style).*?</\1>", " ", value)
    value = re.sub(r"(?s)<[^>]+>", " ", value)
    value = html.unescape(value)
    return re.sub(r"[ \t\r\f\v]+", " ", value).strip()


def default_tools() -> list[Tool]:
    from .browser import BrowserTool
    from .code import ExecuteCodeTool
    from .fs import EditFileTool, GlobTool, GrepTool, ReadFileTool, WriteFileTool
    from .harness import (
        MemoryReviewTool,
        MemoryWriteTool,
        ProfileReadTool,
        ProfileWriteTool,
        RecallTool,
        SkillListTool,
        SkillManageTool,
        SkillViewTool,
    )
    from .lessons import LessonSearchTool, LessonWriteTool
    from .lsp import LspDefinitionTool, LspDiagnosticsTool, LspHoverTool, LspRenameTool
    from .mcp import McpPromptsTool, McpResourcesTool, McpTool
    from .media import ReadPdfTool, ViewImageTool
    from .notebook import EditNotebookTool, ReadNotebookTool
    from .output import ToolOutputTool
    from .repo import RefsTool, RepoMapTool, SymbolsTool
    from .status import SelfStatusTool
    from .task import TaskTool
    from .team import TeamTool
    from .verify import VerifyTool
    from .web import WebSearchTool

    return [
        ReadFileTool(),
        WriteFileTool(),
        EditFileTool(),
        ReadNotebookTool(),
        EditNotebookTool(),
        GlobTool(),
        GrepTool(),
        BashTool(),
        JobsTool(),
        TodoTool(),
        AskUserTool(),
        SelfStatusTool(),
        VerifyTool(),
        WebFetchTool(),
        WebSearchTool(),
        ViewImageTool(),
        ReadPdfTool(),
        BrowserTool(),
        TeamTool(),
        ExecuteCodeTool(),
        MemoryWriteTool(),
        MemoryReviewTool(),
        ProfileReadTool(),
        ProfileWriteTool(),
        LessonWriteTool(),
        LessonSearchTool(),
        SkillManageTool(),
        SkillViewTool(),
        SkillListTool(),
        RecallTool(),
        RepoMapTool(),
        SymbolsTool(),
        RefsTool(),
        LspDiagnosticsTool(),
        LspDefinitionTool(),
        LspHoverTool(),
        LspRenameTool(),
        ToolOutputTool(),
        TaskTool(),
        McpTool(),
        McpResourcesTool(),
        McpPromptsTool(),
    ]

"""Permission policy and path guard.

This is an application-level boundary, not a sandbox. A deliberately malicious
`bash` command can still leave the workspace; the README must say so. The guard
prevents accidental writes and protects the kernel/eval areas from the agent.
"""

from __future__ import annotations

import fnmatch
import re
import shlex
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from ..config import PermissionRule, PermissionsConfig
from ..kernel import repo_root as siwah_repo_root
from ..kernel.guard import is_protected as is_protected_path
from ..paths import harness_dir

Decision = Literal["allow", "ask", "deny"]
ApprovalDecision = Literal["once", "session", "always", "deny"]
POLICY_PROFILES = (
    "default",
    "read-only",
    "ci",
    "unattended",
    "network-off",
    "no-secrets",
)

_RUNTIME_DIRECTORIES = (
    "backup-redaction",
    "bin",
    "chatgpt",
    "checkpoints",
    "logs",
    "mcp-auth",
    "src",
    "tool_outputs",
    "trajectories",
)
_RUNTIME_FILES = ("auth.json", "runtime.json", "supervisor.key", "harness/mcp.json")
_CREDENTIAL_NAMES = {".env", ".git-credentials", ".netrc", "_netrc"}
_ENV_TEMPLATES = {".env.example", ".env.sample", ".env.template", "env.example", "env.sample"}
_SHELL_PROGRAMS = {"sh", "bash", "zsh", "dash", "ksh", "cmd", "powershell", "pwsh"}


class PathGuardError(RuntimeError):
    """A path is outside the allowed roots or is explicitly protected."""


@dataclass(frozen=True)
class PermissionRequest:
    tool: str
    kind: Literal["read", "write", "bash", "network", "user"]
    preview: str
    path: str | None = None
    command: str | None = None
    domain: str | None = None
    patterns: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Approval:
    decision: ApprovalDecision
    reason: str | None = None


Approver = Callable[[PermissionRequest], Awaitable[Approval]]


class PermissionPolicy:
    def __init__(
        self,
        workspace: Path,
        config: PermissionsConfig,
        *,
        home: Path | None = None,
        extra_write_roots: list[Path] | None = None,
    ) -> None:
        self.workspace = workspace.resolve()
        self.config = config
        self.home = (home or harness_dir().parent).resolve()
        self._runtime_directories = tuple(
            (self.home / name).resolve() for name in _RUNTIME_DIRECTORIES
        )
        self._runtime_files = tuple((self.home / name).resolve() for name in _RUNTIME_FILES)
        self._state_path = (self.home / "state.db").resolve()
        self.extra_write_roots = [path.resolve() for path in (extra_write_roots or [])]
        self._session_allow: set[str] = set()

    # ------------------------------------------------------------------
    # Paths
    # ------------------------------------------------------------------
    def _roots(self, write: bool) -> list[Path]:
        roots = [self.workspace, harness_dir().resolve()]
        if write:
            roots.extend(self.extra_write_roots)
        return roots

    def resolve(self, raw: str | Path, *, write: bool = False) -> Path:
        path = Path(raw)
        if not path.is_absolute():
            path = self.workspace / path
        try:
            resolved = path.resolve(strict=False)
        except OSError as exc:
            raise PathGuardError(f"Cannot resolve path {raw}: {exc}") from exc
        if self.is_secret(path) or (resolved != path and self.is_secret(resolved)):
            raise PathGuardError(f"Access to secret-like path is denied: {raw}")
        # The workspace-relative guard is bypassed when the session cwd is itself
        # inside a protected tree; also check against this installation's root.
        root = siwah_repo_root()
        if self.is_protected(resolved) or (
            _is_relative_to(resolved, root) and is_protected_path(resolved, workspace=root)
        ):
            raise PathGuardError(f"Protected path is denied: {raw}")
        if not any(_is_relative_to(resolved, root) for root in self._roots(write)):
            raise PathGuardError(f"Path is outside the workspace: {raw}")
        return resolved

    def is_secret(self, path: Path) -> bool:
        candidates = [path.name, path.as_posix()]
        try:
            resolved = path.resolve()
            if self._is_private_runtime(path) or self._is_private_runtime(resolved):
                return True
            parts = tuple(part.lower() for part in resolved.parts)
            name = resolved.name.lower()
            if (
                ".ssh" in parts
                or parts[-2:] == (".aws", "credentials")
                or (".config", "gcloud") in pairwise(parts)
            ):
                return True
            if name in _ENV_TEMPLATES:
                return False
            if name in _CREDENTIAL_NAMES or name.startswith(".env."):
                return True
            candidates.append(resolved.relative_to(self.workspace).as_posix())
        except (OSError, ValueError):
            pass
        return any(
            fnmatch.fnmatch(candidate, pattern) or fnmatch.fnmatch(path.name, pattern)
            for candidate in candidates
            for pattern in self.config.deny_paths
        )

    def _is_private_runtime(self, path: Path) -> bool:
        child = path.relative_to(self.home).parts if path.is_relative_to(self.home) else ()
        return (
            path in self._runtime_files
            or any(path.is_relative_to(directory) for directory in self._runtime_directories)
            or (bool(child) and child[0].lower().startswith("state-recovery-"))
            or (
                path.parent in (self.home, self._state_path.parent)
                and fnmatch.fnmatch(path.name, "state*.db*")
            )
            or path == self._state_path
        )

    def _shell_mentions_secret_path(self, command: str) -> bool:
        if self.is_secret(self.workspace):
            return True
        cwd = self.workspace
        for tokens in _command_segments(command):
            program = _program_name(tokens[0])
            arguments = tokens[1:]
            if program in {"cd", "pushd", "chdir"}:
                target = next((arg for arg in arguments if not arg.startswith("-")), "")
                if target and "$" not in target and "`" not in target:
                    path = Path(target).expanduser()
                    resolved = path if path.is_absolute() else cwd / path
                    try:
                        resolved = resolved.resolve(strict=False)
                    except OSError:
                        continue
                    if self.is_secret(resolved):
                        return True
                    cwd = resolved
                continue
            for argument in arguments:
                if argument.startswith("-") and "=" in argument:
                    argument = argument.split("=", 1)[1].strip("'\"")
                try:
                    name = re.sub(r"^\d*[<>]+", "", argument).strip("'\"")
                    if not name or name.startswith("<<") or name in {"|", "&&", "||"}:
                        continue
                    path = Path(name).expanduser()
                    resolved = path if path.is_absolute() else cwd / path
                    if self.is_secret(resolved):
                        return True
                except (OSError, RuntimeError, ValueError):
                    continue
        return False

    def is_protected(self, path: Path) -> bool:
        """Kernel, evals, kernel tests, and the manifest are never agent-writable."""

        return is_protected_path(path, workspace=self.workspace)

    # ------------------------------------------------------------------
    # Decisions
    # ------------------------------------------------------------------
    def evaluate(self, request: PermissionRequest) -> tuple[Decision, str]:
        if request.path:
            write = request.kind == "write"
            try:
                self.resolve(request.path, write=write)
            except PathGuardError as exc:
                return "deny", str(exc)
        if request.command and (
            self._shell_mentions_secret_path(request.command)
            or _is_catastrophic_command(request.command)
        ):
            return "deny", "command denied by safety rules"
        if (
            self.config.profile == "no-secrets"
            and request.command
            and _is_env_dump_command(request.command)
        ):
            return "deny", "command denied by no-secrets profile"

        # Later rules win, so a specific deny can override an earlier broad allow.
        for rule in reversed(self.config.rules):
            if self._rule_matches(rule, request):
                return rule.decision, f"rule matched ({rule.decision})"

        key = self._key(request)
        if key in self._session_allow or f"{request.tool}:*" in self._session_allow:
            return "allow", "approved in this session"

        profile_decision = self._profile_decision(request)
        if profile_decision is not None:
            return profile_decision, f"profile {self.config.profile}"

        if request.kind == "read":
            return "allow", "read allowed"
        if request.kind == "write":
            decision = "allow" if self.config.mode in {"auto-edit", "yolo"} else "ask"
            return decision, f"mode {self.config.mode}"
        if request.kind == "bash":
            decision = "allow" if self.config.mode == "yolo" else "ask"
            return decision, f"mode {self.config.mode}"
        if request.kind == "network":
            decision = "allow" if self.config.mode == "yolo" else "ask"
            return decision, f"mode {self.config.mode}"
        return "ask", "requires approval"

    def check(self, request: PermissionRequest) -> Decision:
        decision, _reason = self.evaluate(request)
        return decision

    def _profile_decision(self, request: PermissionRequest) -> Decision | None:
        profile = self.config.profile
        if profile == "default":
            return None
        if profile == "read-only":
            if request.kind in {"write", "bash", "network"}:
                return "deny"
            return None
        if profile == "ci":
            if request.kind == "network":
                return "deny"
            if request.kind in {"write", "bash"}:
                return "allow"
            return None
        if profile == "unattended":
            if request.kind in {"read", "write", "bash", "network"}:
                return "allow"
            return None
        if profile == "network-off":
            if request.kind == "network":
                return "deny"
            return None
        return None

    def approve(self, request: PermissionRequest, approval: Approval) -> None:
        if approval.decision in {"session", "always"}:
            self._session_allow.add(self._key(request))
            if approval.decision == "always":
                self._session_allow.add(f"{request.tool}:*")

    def _key(self, request: PermissionRequest) -> str:
        return f"{request.tool}:{request.path or request.command or ''}"

    def _rule_matches(self, rule: PermissionRule, request: PermissionRequest) -> bool:
        if rule.tool and not fnmatch.fnmatch(request.tool, rule.tool):
            return False
        if rule.path:
            value = request.path or ""
            if not fnmatch.fnmatch(value, rule.path):
                try:
                    relative = str(Path(value).resolve().relative_to(self.workspace))
                except (OSError, ValueError):
                    relative = value
                if not fnmatch.fnmatch(relative, rule.path):
                    return False
        if rule.domain:
            domain = request.domain
            if not domain and request.command:
                parsed = urlparse(request.command)
                domain = parsed.hostname
            if not _domain_matches(rule.domain, domain or ""):
                return False
        if not rule.command:
            return True
        return bool(request.command and fnmatch.fnmatch(request.command, rule.command))


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _domain_matches(pattern: str, domain: str) -> bool:
    expected = pattern.strip().casefold().rstrip(".")
    actual = domain.strip().casefold().rstrip(".")
    if not expected or not actual:
        return False
    if expected == "*":
        return True
    if fnmatch.fnmatch(actual, expected):
        return True
    if "*" not in expected and "?" not in expected:
        return actual == expected or actual.endswith("." + expected)
    return False


def _is_env_dump_command(command: str) -> bool:
    for tokens in _command_segments(command):
        program = _program_name(tokens[0])
        args = [token.casefold() for token in tokens[1:]]
        if program == "printenv":
            return True
        if program == "env":
            return True
        if program == "set" and not args:
            return True
        if program == "export" and (not args or "-p" in args):
            return True
        if program in {"get-childitem", "gci", "dir", "ls"} and any(
            arg.startswith("env:") for arg in args
        ):
            return True
    return False


_DESTRUCTIVE = [
    "rm -rf",
    "rm -r",
    "git clean -f",
    "git reset --hard",
    "git push --force",
    "git push -f",
    "del /s",
    "rd /s",
    "remove-item -recurse",
    "truncate -s 0",
]


_HEREDOC_MARKER = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_-]*)\1")


def _heredoc_markers(line: str) -> list[tuple[str, bool]]:
    """Return heredoc delimiters that are outside quotes and comments."""

    markers: list[tuple[str, bool]] = []
    quote = ""
    escaped = False
    index = 0
    while index < len(line):
        character = line[index]
        if escaped:
            escaped = False
        elif quote:
            if character == "\\" and quote == '"':
                escaped = True
            elif character == quote:
                quote = ""
        elif character in {"'", '"'}:
            quote = character
        elif character == "#" and (index == 0 or line[index - 1].isspace()):
            break
        elif line.startswith("<<", index) and not line.startswith("<<<", index):
            match = _HEREDOC_MARKER.match(line, index)
            if match:
                markers.append((match.group(2), line.startswith("<<-", index)))
                index = match.end()
                continue
        index += 1
    return markers


def _strip_heredocs(command: str) -> str:
    lines = command.splitlines()
    kept: list[str] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        kept.append(line)
        index += 1
        for delimiter, strip_tabs in _heredoc_markers(line):
            while index < len(lines):
                candidate = lines[index]
                index += 1
                if (candidate.lstrip(chr(9)) if strip_tabs else candidate) == delimiter:
                    break
    return chr(10).join(kept)


def command_segments(command: str) -> list[list[str]]:
    """Return executable shell segments without heredoc bodies."""

    return _command_segments(command)


def _command_segments(command: str) -> list[list[str]]:
    command = _strip_heredocs(command)
    normalized = command.replace("\r", "\n")
    for separator in ("&&", "||", ";", "|", "\n"):
        normalized = normalized.replace(separator, "\n")
    segments: list[list[str]] = []
    for chunk in normalized.split("\n"):
        chunk = chunk.strip()
        if not chunk:
            continue
        try:
            tokens = shlex.split(chunk, posix=False)
        except ValueError:
            tokens = chunk.split()
        tokens = [token.strip("'\"") for token in tokens if token]
        if tokens:
            segments.append(tokens)
    return segments


def _program_name(token: str) -> str:
    name = Path(token).name.casefold()
    for suffix in (".exe", ".com", ".bat", ".cmd"):
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return name


def _shell_command_text(program: str, arguments: list[str]) -> str:
    """Return the command passed to a shell's inline-command flag."""

    lowered = [argument.casefold() for argument in arguments]
    if program == "cmd":
        flags = {"/c", "/k"}
    elif program in {"powershell", "pwsh"}:
        flags = {"-command", "-c"}
    else:
        for index, argument in enumerate(lowered):
            if (
                len(argument) > 1
                and argument[0] == "-"
                and argument[1] != "-"
                and "c" in argument[1:]
            ):
                return " ".join(arguments[index + 1 :])
        return ""
    for index, argument in enumerate(lowered):
        if argument in flags:
            return " ".join(arguments[index + 1 :])
    return ""


def _is_root_target(token: str) -> bool:
    cleaned = token.strip("'\"").casefold()
    if cleaned in {"/", "/*", "~", "~/*", "c:\\", "c:/", "c:\\*", "c:/*"}:
        return True
    return re.fullmatch(r"[a-z]:[\\/]?", cleaned) is not None


def _is_catastrophic_command(command: str) -> bool:
    compact = command.replace(" ", "").casefold()
    if ":(){:|:&};:" in compact:
        return True
    for tokens in _command_segments(command):
        program = _program_name(tokens[0])
        args = [token.casefold() for token in tokens[1:]]
        if program in {"shutdown", "reboot", "halt", "poweroff"}:
            return True
        if program in _SHELL_PROGRAMS:
            inner = _shell_command_text(program, tokens[1:])
            if inner and _is_catastrophic_command(inner):
                return True
        if program == "mkfs" or program.startswith("mkfs."):
            return True
        if (
            program == "dd"
            and any(arg.startswith("if=") for arg in args)
            and any(arg.startswith("of=/dev/") or arg.startswith("of=\\\\.\\") for arg in args)
        ):
            return True
        if program == "format" and any(arg.startswith("c:") for arg in args):
            return True
        recursive = any(
            arg.startswith("-") and ("r" in arg or "recurse" in arg) for arg in args
        ) or any(arg in {"/s", "-s", "-recurse"} for arg in args)
        targets = [
            arg for arg in args if not arg.startswith("-") and re.fullmatch(r"/[a-z]", arg) is None
        ]
        if recursive and any(_is_root_target(target) for target in targets):
            return True
    return False


def _is_destructive_command(command: str) -> bool:
    normalized = " ".join(command.lower().split())
    return any(pattern in normalized for pattern in _DESTRUCTIVE)


def is_risky_command(command: str) -> bool:
    """True for commands that can destroy workspace state."""

    return _is_catastrophic_command(command) or _is_destructive_command(command)

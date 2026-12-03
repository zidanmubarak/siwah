"""Custom slash commands stored in harness commands/*.md."""

from __future__ import annotations

import contextlib
import json
import re
import shlex
from dataclasses import dataclass
from pathlib import Path

from .paths import harness_dir
from .plugins import plugin_command_roots

_ARGUMENT = re.compile(
    r"\$\{@(?::-([^}]*)|:(\d+)(?::(\d+))?)\}"
    r"|\$\{(\d+)(?::-([^}]*))?\}"
    r"|\$(ARGUMENTS|@)"
    r"|\$([1-9])"
)


def _split_arguments(text: str) -> list[str]:
    try:
        return shlex.split(text, posix=True)
    except ValueError:
        return text.split()


def _expand_arguments(body: str, arguments: str) -> str:
    args = _split_arguments(arguments)

    def replace(match: re.Match[str]) -> str:
        all_default = match.group(1)
        start = match.group(2)
        length = match.group(3)
        index = match.group(4)
        index_default = match.group(5)
        keyword = match.group(6)
        single = match.group(7)
        if all_default is not None:
            return " ".join(args) if args else all_default
        if start is not None:
            first = max(1, int(start))
            selected = args[first - 1 :]
            if length is not None:
                selected = selected[: max(0, int(length))]
            return " ".join(selected)
        if index is not None:
            position = int(index)
            if position <= len(args):
                return args[position - 1]
            return index_default or ""
        if keyword is not None:
            return " ".join(args)
        if single is not None:
            position = int(single)
            return args[position - 1] if position <= len(args) else ""
        return match.group(0)

    return _ARGUMENT.sub(replace, body)


@dataclass(frozen=True)
class CommandSpec:
    name: str
    description: str
    body: str
    path: Path
    argument_hint: str = ""

    def render(self, arguments: str) -> str:
        if _ARGUMENT.search(self.body):
            return _expand_arguments(self.body, arguments)
        if arguments:
            return self.body.rstrip() + "\n\n" + arguments
        return self.body


def commands_dir() -> Path:
    path = harness_dir() / "commands"
    path.mkdir(parents=True, exist_ok=True)
    return path


def project_commands_dir(workspace: Path) -> Path:
    return workspace.expanduser().resolve() / ".siwah" / "commands"


def _parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    if not text.startswith("---"):
        return {}, text
    lines = text.splitlines()
    end = None
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            end = index
            break
    if end is None:
        return {}, text
    metadata: dict[str, str] = {}
    for line in lines[1:end]:
        key, separator, raw = line.partition(":")
        if not separator:
            continue
        value = raw.strip()
        if value.startswith('"') and value.endswith('"'):
            with contextlib.suppress(json.JSONDecodeError):
                value = json.loads(value)
        metadata[key.strip()] = value
    return metadata, "\n".join(lines[end + 1 :]).lstrip("\n")


def list_commands(root: Path | str | None = None) -> list[CommandSpec]:
    base = Path(root) if root is not None else commands_dir()
    if not base.is_dir():
        return []
    commands: list[CommandSpec] = []
    for path in sorted(base.glob("*.md")):
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        metadata, body = _parse_frontmatter(text)
        name = metadata.get("name", path.stem).strip().lstrip("/")
        if not name:
            continue
        description = metadata.get("description", "").strip()
        if not description:
            description = next((line.strip() for line in body.splitlines() if line.strip()), name)
        commands.append(
            CommandSpec(
                name=name,
                description=description[:500],
                body=body.strip(),
                path=path,
                argument_hint=metadata.get("argument-hint", "").strip(),
            )
        )
    return commands


def list_commands_for(workspace: Path | None = None) -> list[CommandSpec]:
    roots: list[Path] = []
    if workspace is not None:
        roots.append(project_commands_dir(workspace))
    roots.extend(plugin_command_roots())
    roots.append(commands_dir())
    commands: list[CommandSpec] = []
    seen: set[str] = set()
    for root in roots:
        for command in list_commands(root):
            if command.name in seen:
                continue
            seen.add(command.name)
            commands.append(command)
    return commands


def find_command(name: str, root: Path | str | None = None) -> CommandSpec | None:
    clean = name.strip().lstrip("/")
    return next((command for command in list_commands(root) if command.name == clean), None)


__all__ = [
    "CommandSpec",
    "commands_dir",
    "find_command",
    "list_commands",
    "list_commands_for",
    "project_commands_dir",
]

"""Read and edit Jupyter notebook cells without rewriting their JSON document."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from difflib import unified_diff
from pathlib import Path
from typing import Any, Literal

from ..permissions.policy import PermissionRequest
from .base import (
    Tool,
    ToolContext,
    ToolResult,
    boolean_property,
    integer_property,
    object_schema,
    string_property,
)
from .fs import _commit_file, _stale_message

_MAX_BYTES = 32 * 1024 * 1024
_SPACE = re.compile(r"[ \t\r\n]*")
_DECODER = json.JSONDecoder()
_SELECTORS = {
    "cell_index": integer_property("1-based cell index. Omit when selecting a cell by ID."),
    "cell_id": string_property("Jupyter cell ID. Omit when selecting a cell by index."),
}


def _read_notebook(path: Path) -> tuple[bytes, str, list[Any]]:
    if path.suffix.lower() != ".ipynb":
        raise ValueError(f"Expected a .ipynb notebook: {path}")
    with path.open("rb") as file:
        raw = file.read(_MAX_BYTES + 1)
    if len(raw) > _MAX_BYTES:
        raise ValueError(f"Notebook exceeds the {_MAX_BYTES // (1024 * 1024)} MiB size limit")
    text = raw.decode("utf-8-sig")
    notebook = json.loads(text)
    if (
        not isinstance(notebook, dict)
        or type(notebook.get("nbformat")) is not int
        or notebook["nbformat"] != 4
    ):
        raise ValueError("Expected an nbformat 4 notebook")
    cells = notebook.get("cells")
    if not isinstance(cells, list):
        raise ValueError("Notebook cells must be a JSON array")
    return raw, text, cells


def _select_cell(cells: list[Any], cell_index: Any, cell_id: Any) -> tuple[int, dict[str, Any]]:
    if (cell_index is None) == (cell_id is None):
        raise ValueError("Select exactly one cell using cell_index or cell_id")
    if cell_id is not None:
        if not isinstance(cell_id, str) or not cell_id:
            raise ValueError("cell_id must be a nonempty string")
        matches = [
            i
            for i, cell in enumerate(cells)
            if isinstance(cell, dict) and cell.get("id") == cell_id
        ]
        if len(matches) != 1:
            raise ValueError("Cell ID is missing or ambiguous")
        index = matches[0]
    else:
        if type(cell_index) is not int or not 1 <= cell_index <= len(cells):
            raise ValueError(f"cell_index must be between 1 and {len(cells)}")
        index = cell_index - 1
    cell = cells[index]
    if not isinstance(cell, dict):
        raise ValueError(f"Cell {index + 1} is not a JSON object")
    return index, cell


def _cell_source(cell: dict[str, Any]) -> str:
    source = cell.get("source")
    if isinstance(source, str):
        return source
    if isinstance(source, list) and all(isinstance(line, str) for line in source):
        return "".join(source)
    raise ValueError("Cell source must be a string or an array of strings")


def _cell_label(index: int, cell: dict[str, Any]) -> str:
    kind = cell.get("cell_type")
    if kind not in ("code", "markdown", "raw"):
        kind = "unknown"
    cell_id = cell.get("id")
    suffix = (
        f", id={cell_id}"
        if isinstance(cell_id, str) and re.fullmatch(r"[\w-]{1,64}", cell_id, re.ASCII)
        else ""
    )
    return f"cell {index + 1} ({kind}{suffix})"


def _skip_space(text: str, start: int) -> int:
    match = _SPACE.match(text, start)
    assert match is not None
    return match.end()


def _fields(text: str, start: int, keys: set[str]) -> dict[str, tuple[int, int]]:
    """Find writable values in an already parsed JSON object."""
    spans: dict[str, tuple[int, int]] = {}
    cursor = _skip_space(text, start + 1)
    while text[cursor] != "}":
        key, end = _DECODER.raw_decode(text, cursor)
        left = _skip_space(text, _skip_space(text, end) + 1)
        _, right = _DECODER.raw_decode(text, left)
        if key in keys:
            if key in spans:
                raise ValueError(f"Notebook contains a duplicate {key} field")
            spans[key] = (left, right)
        cursor = _skip_space(text, right)
        if text[cursor] == ",":
            cursor = _skip_space(text, cursor + 1)
    return spans


def _source_json(original: str, source: str) -> str:
    if original.startswith('"'):
        return json.dumps(source, ensure_ascii=False)
    lines = source.splitlines(keepends=True)
    if not lines:
        return "[]"
    start = original[1 : _skip_space(original, 1)]
    end = original[:-1][len(original[:-1].rstrip(" \t\r\n")) :]
    if len(start) == len(original) - 2:
        return json.dumps(lines, ensure_ascii=False)
    separator = f",{start}" if "\n" in start else ", "
    packed = separator.join(json.dumps(line, ensure_ascii=False) for line in lines)
    return f"[{start}{packed}{end}]"


def _updated_notebook(text: str, index: int, source: str, *, clear_outputs: bool) -> str:
    array_start, _ = _fields(text, _skip_space(text, 0), {"cells"})["cells"]
    cursor = _skip_space(text, array_start + 1)
    for _ in range(index):
        _, end = _DECODER.raw_decode(text, cursor)
        cursor = _skip_space(text, _skip_space(text, end) + 1)
    names = {"source", "execution_count", "outputs"} if clear_outputs else {"source"}
    fields = _fields(text, cursor, names)
    start, end = fields["source"]
    replacements = [(start, end, _source_json(text[start:end], source))]
    if clear_outputs:
        for name, replacement in (("outputs", "[]"), ("execution_count", "null")):
            if name not in fields:
                raise ValueError(f"Code cell is missing {name}")
            start, end = fields[name]
            replacements.append((start, end, replacement))
    for start, end, replacement in sorted(replacements, reverse=True):
        text = text[:start] + replacement + text[end:]
    return text


def _cell_diff(path: Path, label: str, before: str, after: str) -> str:
    patch = unified_diff(
        before.splitlines(keepends=True),
        after.splitlines(keepends=True),
        fromfile=f"a/{path.name}",
        tofile=f"b/{path.name}",
    )
    rows = []
    for row in patch:
        if row.startswith("@@ "):
            rows.append(f"{row.rstrip()} {label}\n")
        elif row.endswith("\n"):
            rows.append(row)
        else:
            rows.extend([f"{row}\n", "\\ No newline at end of cell\n"])
    return "".join(rows)


class ReadNotebookTool(Tool):
    name = "read_notebook"
    description = (
        "Read source from a Jupyter .ipynb notebook by cell index or ID, or list cell previews. "
        "Saved outputs, attachments, and metadata are not returned."
    )
    concurrency_safe = True
    plan_mode = True
    parameters = object_schema(
        {
            "path": string_property("Path to an existing .ipynb file in the workspace."),
            **_SELECTORS,
            "offset": integer_property("First cell to list, 1-based.", 1),
            "limit": integer_property("Maximum cell previews to list.", 20),
        },
        ["path"],
    )

    async def run(self, context: ToolContext, **arguments: Any) -> ToolResult:
        path = context.policy.resolve(arguments["path"], write=False)
        preview = f"Read notebook cells from {path}"
        if (
            context.policy.check(PermissionRequest("read_file", "read", preview, str(path)))
            == "deny"
        ):
            return ToolResult.failure("Notebook read denied by file policy")
        allowed, reason = await context.authorize(
            PermissionRequest(self.name, "read", preview, str(path))
        )
        if not allowed:
            return ToolResult.failure(reason or "Notebook read denied")
        try:
            raw, _, cells = await asyncio.to_thread(_read_notebook, path)
            if arguments.get("cell_index") is not None or arguments.get("cell_id") is not None:
                index, cell = _select_cell(
                    cells, arguments.get("cell_index"), arguments.get("cell_id")
                )
                output = f"{_cell_label(index, cell)}\n{_cell_source(cell)}"
            else:
                offset = max(1, int(arguments.get("offset", 1)))
                limit = min(100, max(1, int(arguments.get("limit", 20))))
                entries = [f"Notebook contains {len(cells)} cells."]
                for index, cell in enumerate(cells[offset - 1 : offset - 1 + limit], offset - 1):
                    if not isinstance(cell, dict):
                        entries.append(f"cell {index + 1} (invalid)")
                        continue
                    source = _cell_source(cell).lstrip()
                    summary = source.partition("\n")[0].rstrip()
                    if len(summary) > 120:
                        summary = summary[:120] + "…"
                    entries.append(f"{_cell_label(index, cell)}: {summary}")
                output = "\n".join(entries)
        except (OSError, ValueError) as exc:
            return ToolResult.failure(f"Cannot read notebook {path}: {exc}")
        state = context.file_states.record_read(
            str(path),
            raw,
            offset=1,
            limit=None,
            total_lines=len(cells),
            tool_call_id=context.tool_call_id,
            source="read_notebook",
            remote=False,
        )
        # Notebook reads show cell previews or one selected cell, never the
        # whole file; a full read_file is required before whole-file overwrite.
        state.full_read = False
        context.read_hashes[str(path)] = state.sha256
        return ToolResult.success(output)


class EditNotebookTool(Tool):
    name = "edit_notebook"
    kind = "write"
    description = (
        "Replace the source of one Jupyter notebook cell and show a source-only diff. "
        "Use read_notebook to identify the cell first. Other cells and metadata are preserved."
    )
    parameters = object_schema(
        {
            "path": string_property("Path to an existing .ipynb file in the workspace."),
            **_SELECTORS,
            "source": string_property("Complete replacement source for the selected cell."),
            "clear_outputs": boolean_property(
                "Clear outputs and execution count of edited code.", True
            ),
        },
        ["path", "source"],
    )

    async def run(self, context: ToolContext, **arguments: Any) -> ToolResult:
        path = context.policy.resolve(arguments["path"], write=True)
        source = arguments["source"]
        if not isinstance(source, str):
            return ToolResult.failure("source must be a string")
        clear_requested = arguments.get("clear_outputs", True)
        if not isinstance(clear_requested, bool):
            return ToolResult.failure("clear_outputs must be a boolean")
        inherited_policies: tuple[tuple[str, Literal["read", "write"]], ...] = (
            ("read_file", "read"),
            ("read_notebook", "read"),
            ("edit_file", "write"),
            (self.name, "write"),
        )
        for name, kind in inherited_policies:
            request = PermissionRequest(tool=name, kind=kind, path=str(path), preview="")
            if context.policy.check(request) == "deny":
                return ToolResult.failure("Notebook edit denied by file policy")
        prior_full_read = False
        try:
            raw, text, cells = await asyncio.to_thread(_read_notebook, path)
            state = context.file_states.get(str(path))
            if state is None:
                return ToolResult.failure(
                    f"Read the notebook before editing {path}: call read_notebook first."
                )
            actual = hashlib.sha256(raw).hexdigest()
            if state.sha256 != actual:
                return ToolResult.failure(_stale_message(path))
            prior_full_read = state.full_read and state.content_visible
            index, cell = _select_cell(cells, arguments.get("cell_index"), arguments.get("cell_id"))
            label = _cell_label(index, cell)
            previous = _cell_source(cell)
            if source == previous:
                return ToolResult.success(f"No source changes in {path}, {label}")
            metadata = cell.get("metadata")
            if isinstance(metadata, dict) and metadata.get("editable") is False:
                return ToolResult.failure(f"Notebook {label} is marked read-only")
            clear_outputs = cell.get("cell_type") == "code" and clear_requested
            updated = await asyncio.to_thread(
                _updated_notebook, text, index, source, clear_outputs=clear_outputs
            )
            if raw.startswith(b"\xef\xbb\xbf"):
                updated = "\ufeff" + updated
            content = updated.encode("utf-8")
            if len(content) > _MAX_BYTES:
                return ToolResult.failure("Edited notebook would exceed the notebook size limit")
            patch = await asyncio.to_thread(_cell_diff, path, label, previous, source)
        except (OSError, ValueError) as exc:
            return ToolResult.failure(f"Cannot edit notebook {path}: {exc}")
        preview = f"Edit {path}, {label}"
        if clear_outputs:
            preview += " and clear its saved outputs"
        allowed, reason = await context.authorize(
            PermissionRequest(self.name, "write", preview, str(path))
        )
        if not allowed:
            return ToolResult.failure(reason or "Notebook edit denied")
        error = _commit_file(context, self.name, arguments["path"], path, updated, raw)
        if error:
            return ToolResult.failure(error)
        updated_state = context.file_states.record_write(
            str(path),
            content,
            source="edit_notebook",
            tool_call_id=context.tool_call_id,
        )
        # A cell edit is targeted: it must not upgrade a partial or hidden
        # read into whole-file overwrite eligibility.
        updated_state.full_read = prior_full_read
        context.read_hashes[str(path)] = updated_state.sha256
        suffix = " and cleared its saved outputs" if clear_outputs else ""
        return ToolResult.success(
            f"Edited {path}, {label}{suffix}",
            data={"edited": True, "diff": patch},
        )

"""Image and PDF inspection tools."""

from __future__ import annotations

import asyncio
import base64
import re
import zlib
from pathlib import Path
from typing import Any

from ..core.types import MessageAttachment
from ..permissions.policy import PermissionRequest
from .base import Tool, ToolContext, ToolResult, integer_property, object_schema, string_property

MAX_IMAGE_BYTES = 10_000_000
MAX_PDF_BYTES = 50_000_000


class ViewImageTool(Tool):
    name = "view_image"
    description = (
        "Attach a local PNG, JPEG, GIF, or WebP image so you can inspect it with vision. "
        "Use for screenshots, diagrams, and visual errors."
    )
    kind = "read"
    parameters = object_schema(
        {"path": string_property("Path relative to the workspace, or an absolute workspace path.")},
        ["path"],
    )

    async def run(self, context: ToolContext, **arguments: Any) -> ToolResult:
        path = context.policy.resolve(arguments["path"], write=False)
        allowed, reason = await context.authorize(
            PermissionRequest(
                tool=self.name,
                kind="read",
                path=str(path),
                preview=f"View image {path}",
            )
        )
        if not allowed:
            return ToolResult.failure(reason or "Read denied")
        return await asyncio.to_thread(self._read, path, arguments)

    def _read(self, path: Path, arguments: dict[str, Any]) -> ToolResult:
        if not path.is_file():
            return ToolResult.failure(f"File not found: {arguments['path']}")
        size = path.stat().st_size
        if size > MAX_IMAGE_BYTES:
            return ToolResult.failure(
                f"Image is too large ({size} bytes); limit is {MAX_IMAGE_BYTES} bytes"
            )
        raw = path.read_bytes()
        mime = _image_mime(raw)
        if mime is None:
            return ToolResult.failure("Unsupported image format; use PNG, JPEG, GIF, or WebP")
        encoded = base64.b64encode(raw).decode("ascii")
        return ToolResult.success(
            f"Attached image {path} ({mime}, {size} bytes).",
            data={"path": str(path), "mime": mime, "bytes": size},
            attachments=[MessageAttachment(mime=mime, data=encoded, name=path.name)],
        )


class ReadPdfTool(Tool):
    name = "read_pdf"
    description = (
        "Extract readable text from a local PDF file. Useful for specs, reports, and documentation. "
        "Scanned image-only PDFs need OCR and are reported as having no extractable text."
    )
    kind = "read"
    parameters = object_schema(
        {
            "path": string_property(
                "Path relative to the workspace, or an absolute workspace path."
            ),
            "max_chars": integer_property("Maximum characters to return.", 20_000),
        },
        ["path"],
    )

    async def run(self, context: ToolContext, **arguments: Any) -> ToolResult:
        path = context.policy.resolve(arguments["path"], write=False)
        allowed, reason = await context.authorize(
            PermissionRequest(
                tool=self.name,
                kind="read",
                path=str(path),
                preview=f"Read PDF {path}",
            )
        )
        if not allowed:
            return ToolResult.failure(reason or "Read denied")
        return await asyncio.to_thread(self._read, path, arguments)

    def _read(self, path: Path, arguments: dict[str, Any]) -> ToolResult:
        if not path.is_file():
            return ToolResult.failure(f"File not found: {arguments['path']}")
        size = path.stat().st_size
        if size > MAX_PDF_BYTES:
            return ToolResult.failure(
                f"PDF is too large ({size} bytes); limit is {MAX_PDF_BYTES} bytes"
            )
        raw = path.read_bytes()
        if not raw.lstrip().startswith(b"%PDF"):
            return ToolResult.failure("File is not a PDF")
        text = _extract_pdf_text(raw).strip()
        if not text:
            return ToolResult.failure(
                "No extractable text found in this PDF; it may be scanned or encrypted"
            )
        limit = min(max(int(arguments.get("max_chars", 20_000)), 1_000), 200_000)
        if len(text) > limit:
            text = text[:limit] + f"\n... truncated {len(text) - limit} characters"
        return ToolResult.success(
            text,
            data={"path": str(path), "bytes": size, "characters": len(text)},
        )


def _image_mime(raw: bytes) -> str | None:
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if raw.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if raw.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    return None


def _extract_pdf_text(raw: bytes) -> str:
    try:
        from pypdf import PdfReader  # type: ignore[import-not-found]

        reader = PdfReader(raw)
        pages = [(page.extract_text() or "").strip() for page in reader.pages]
        text = "\n\n".join(page for page in pages if page).strip()
        if text:
            return text
    except Exception:
        pass
    chunks: list[str] = []
    for match in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", raw, re.S):
        body = match.group(1)
        prefix = raw[max(0, match.start() - 400) : match.start()]
        if b"FlateDecode" in prefix:
            try:
                body = zlib.decompress(body)
            except zlib.error:
                continue
        text = _extract_content_text(body.decode("latin-1", errors="replace"))
        if text:
            chunks.append(text)
    return "\n\n".join(chunks)


def _extract_content_text(content: str) -> str:
    lines: list[str] = []
    for block in re.finditer(r"\bBT\b(.*?)\bET\b", content, re.S):
        extracted = _extract_block_text(block.group(1))
        if extracted.strip():
            lines.append(extracted.strip())
    return "\n".join(lines)


def _extract_block_text(block: str) -> str:
    output: list[str] = []
    pending: list[str] = []
    index = 0
    length = len(block)
    while index < length:
        char = block[index]
        if char == "(":
            value, index = _read_literal_string(block, index)
            pending.append(value)
            continue
        if char == "<" and index + 1 < length and block[index + 1] != "<":
            end = block.find(">", index + 1)
            if end == -1:
                break
            pending.append(_decode_hex_string(block[index + 1 : end]))
            index = end + 1
            continue
        if char == "[":
            index += 1
            items: list[str] = []
            while index < length and block[index] != "]":
                inner = block[index]
                if inner == "(":
                    value, index = _read_literal_string(block, index)
                    items.append(value)
                    continue
                if inner == "<" and index + 1 < length and block[index + 1] != "<":
                    end = block.find(">", index + 1)
                    if end == -1:
                        break
                    items.append(_decode_hex_string(block[index + 1 : end]))
                    index = end + 1
                    continue
                index += 1
            pending.append("".join(items))
            index = min(index + 1, length)
            continue
        if char == "/" or char == "%":
            # Skip names and comments; they are not text.
            while index < length and not block[index].isspace():
                index += 1
            continue
        if char.isspace() or char in "[]<>{}":
            index += 1
            continue
        start = index
        while index < length and not block[index].isspace() and block[index] not in "()<>[]{}/%":
            index += 1
        token = block[start:index]
        if token in {"Tj", "TJ", "'", '"'}:
            if pending:
                output.append("".join(pending))
                pending = []
        elif token in {"Td", "TD", "T*", "Tm", "ET"} and output and not output[-1].endswith("\n"):
            output.append("\n")
    if pending:
        output.append("".join(pending))
    return "".join(output)


def _read_literal_string(text: str, start: int) -> tuple[str, int]:
    index = start + 1
    depth = 1
    buffer: list[str] = []
    while index < len(text):
        char = text[index]
        if char == "\\":
            index += 1
            if index >= len(text):
                break
            escaped = text[index]
            mapping = {
                "n": "\n",
                "r": "\r",
                "t": "\t",
                "b": "\b",
                "f": "\f",
                "(": "(",
                ")": ")",
                "\\": "\\",
            }
            if escaped in mapping:
                buffer.append(mapping[escaped])
                index += 1
            elif escaped in "\r\n":
                if escaped == "\r" and index + 1 < len(text) and text[index + 1] == "\n":
                    index += 2
                else:
                    index += 1
            elif escaped.isdigit():
                digits = escaped
                index += 1
                while index < len(text) and len(digits) < 3 and text[index].isdigit():
                    digits += text[index]
                    index += 1
                buffer.append(chr(int(digits, 8) & 0xFF))
            else:
                buffer.append(escaped)
                index += 1
            continue
        if char == "(":
            depth += 1
            buffer.append(char)
            index += 1
            continue
        if char == ")":
            depth -= 1
            index += 1
            if depth == 0:
                break
            buffer.append(char)
            continue
        buffer.append(char)
        index += 1
    return _decode_pdf_bytes("".join(buffer).encode("latin-1", errors="replace")), index


def _decode_hex_string(value: str) -> str:
    cleaned = re.sub(r"\s+", "", value)
    if len(cleaned) % 2:
        cleaned += "0"
    try:
        raw = bytes.fromhex(cleaned)
    except ValueError:
        return ""
    return _decode_pdf_bytes(raw)


def _decode_pdf_bytes(raw: bytes) -> str:
    if raw.startswith(b"\xfe\xff"):
        return raw[2:].decode("utf-16-be", errors="replace")
    if raw.startswith(b"\xff\xfe"):
        return raw[2:].decode("utf-16-le", errors="replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1", errors="replace")


__all__ = ["ReadPdfTool", "ViewImageTool"]

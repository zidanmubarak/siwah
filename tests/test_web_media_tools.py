from __future__ import annotations

import base64
import json
import zlib
from pathlib import Path

import httpx
import pytest

from siwah.config import AgentConfig, PermissionsConfig, WebConfig
from siwah.permissions.policy import PermissionPolicy
from siwah.tools.base import ToolContext
from siwah.tools.media import ReadPdfTool, ViewImageTool
from siwah.tools.web import WebSearchTool, _search_with_client, parse_duckduckgo_html


def _context(tmp_path: Path, web: WebConfig | None = None) -> ToolContext:
    workspace = tmp_path / "repo"
    workspace.mkdir(exist_ok=True)
    return ToolContext(
        workspace=workspace,
        policy=PermissionPolicy(workspace, PermissionsConfig(mode="yolo")),
        session_id="ses_test",
        agent_config=AgentConfig(),
        web_config=web or WebConfig(),
    )


def test_duckduckgo_html_parser_extracts_ranked_results():
    body = """
    <div class="result">
      <a rel="nofollow" class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fdocs&amp;rut=abc">Example docs</a>
      <a class="result__snippet" href="#">Docs for <b>Example</b></a>
    </div>
    <div class="result">
      <a class="result__a" href="https://second.example/path">Second result</a>
      <div class="result__snippet">Another snippet</div>
    </div>
    """
    results = parse_duckduckgo_html(body, limit=5)
    assert results == [
        {
            "title": "Example docs",
            "url": "https://example.com/docs",
            "snippet": "Docs for Example",
        },
        {
            "title": "Second result",
            "url": "https://second.example/path",
            "snippet": "Another snippet",
        },
    ]


@pytest.mark.asyncio
async def test_web_search_backends_use_expected_requests(monkeypatch):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if "tavily" in str(request.url):
            return httpx.Response(
                200,
                json={"results": [{"title": "T", "url": "https://t.example", "content": "S"}]},
            )
        if "brave" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "web": {
                        "results": [{"title": "B", "url": "https://b.example", "description": "S"}]
                    }
                },
            )
        return httpx.Response(
            200,
            json={"results": [{"title": "X", "url": "https://x.example", "content": "S"}]},
        )

    monkeypatch.setenv("TAVILY_API_KEY", "tv-key")
    monkeypatch.setenv("BRAVE_API_KEY", "br-key")
    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        used, results = await _search_with_client(client, "tavily", "query", 3, WebConfig())
        assert used == "tavily" and results[0]["title"] == "T"
        used, results = await _search_with_client(client, "brave", "query", 3, WebConfig())
        assert used == "brave" and results[0]["title"] == "B"
        used, results = await _search_with_client(
            client, "searxng", "query", 3, WebConfig(searxng_url="https://searx.example")
        )
        assert used == "searxng" and results[0]["title"] == "X"
    assert seen[0].headers["content-type"].startswith("application/json")
    assert json.loads(seen[0].content)["api_key"] == "tv-key"
    assert seen[1].headers["x-subscription-token"] == "br-key"
    assert "searx.example/search" in str(seen[2].url)


@pytest.mark.asyncio
async def test_web_search_tool_authorizes_and_formats_untrusted_results(tmp_path, monkeypatch):
    async def fake_search(client, backend, query, limit, config):
        return backend, [
            {"title": "Result one", "url": "https://example.com/1", "snippet": "First snippet"}
        ]

    monkeypatch.setattr("siwah.tools.web._search_with_client", fake_search)
    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        "siwah.tools.web.httpx.AsyncClient",
        lambda **kwargs: real_client(transport=httpx.MockTransport(lambda _r: httpx.Response(200))),
    )
    context = _context(tmp_path, WebConfig(search_backend="duckduckgo"))
    result = await WebSearchTool().run(context, query="siwah agent", max_results=3)
    assert result.ok
    assert "Untrusted web search results" in result.output
    assert "Result one" in result.output
    assert "https://example.com/1" in result.output
    assert result.data and result.data["backend"] == "duckduckgo"


@pytest.mark.asyncio
async def test_view_image_returns_attachment(tmp_path):
    context = _context(tmp_path)
    image = context.workspace / "shot.png"
    raw = b"\x89PNG\r\n\x1a\n" + b"0" * 20
    image.write_bytes(raw)
    result = await ViewImageTool().run(context, path="shot.png")
    assert result.ok
    assert result.attachments and result.attachments[0].mime == "image/png"
    assert base64.b64decode(result.attachments[0].data) == raw
    assert result.data and result.data["bytes"] == len(raw)
    bad = context.workspace / "notes.txt"
    bad.write_text("not an image")
    failure = await ViewImageTool().run(context, path="notes.txt")
    assert not failure.ok


@pytest.mark.asyncio
async def test_read_pdf_extracts_plain_and_compressed_streams(tmp_path):
    context = _context(tmp_path)
    plain = (
        b"%PDF-1.4\n1 0 obj\n<< /Length 44 >>\nstream\n"
        b"BT /F1 12 Tf (Hello PDF) Tj ET\nendstream\nendobj\n%%EOF\n"
    )
    (context.workspace / "plain.pdf").write_bytes(plain)
    result = await ReadPdfTool().run(context, path="plain.pdf")
    assert result.ok
    assert "Hello PDF" in result.output

    compressed_body = zlib.compress(b"BT (Compressed text) Tj ET")
    compressed = (
        b"%PDF-1.4\n1 0 obj\n<< /Filter /FlateDecode >>\nstream\n"
        + compressed_body
        + b"\nendstream\nendobj\n%%EOF\n"
    )
    (context.workspace / "compressed.pdf").write_bytes(compressed)
    result = await ReadPdfTool().run(context, path="compressed.pdf")
    assert result.ok
    assert "Compressed text" in result.output

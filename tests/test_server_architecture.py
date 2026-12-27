from __future__ import annotations

import ast
import hashlib
import hmac
from pathlib import Path
from typing import Any

import httpx
import pytest
from httpx import ASGITransport

from siwah.config import Config
from siwah.server.app import create_app

REPO_ROOT = Path(__file__).resolve().parents[1]
ROUTE_MODULES_DIR = REPO_ROOT / "src" / "siwah" / "server" / "routes"

HTTP_METHODS = {"get", "post", "put", "patch", "delete"}

EXPECTED_ROUTES = {
    ("DELETE", "/v1/sessions/{session_id}/corrections/{message_id}"),
    ("DELETE", "/v1/sessions/{session_id}/queue/{prompt_id}"),
    ("GET", "/v1/auth/chatgpt/accounts"),
    ("GET", "/v1/auth/status"),
    ("GET", "/v1/commands"),
    ("GET", "/v1/events/schema"),
    ("GET", "/v1/files"),
    ("GET", "/v1/harness/learning"),
    ("GET", "/v1/harness/memory"),
    ("GET", "/v1/harness/skills"),
    ("GET", "/v1/harness/skills/{name}"),
    ("GET", "/v1/health"),
    ("GET", "/v1/mcp"),
    ("GET", "/v1/meta"),
    ("GET", "/v1/models"),
    ("GET", "/v1/permissions/mode"),
    ("GET", "/v1/sessions"),
    ("GET", "/v1/sessions/{session_id}"),
    ("GET", "/v1/sessions/{session_id}/changes"),
    ("GET", "/v1/sessions/{session_id}/checkpoints"),
    ("GET", "/v1/sessions/{session_id}/context"),
    ("GET", "/v1/sessions/{session_id}/events"),
    ("GET", "/v1/sessions/{session_id}/export"),
    ("GET", "/v1/sessions/{session_id}/messages"),
    ("GET", "/v1/sessions/{session_id}/plan"),
    ("GET", "/v1/sessions/{session_id}/question"),
    ("GET", "/v1/sessions/{session_id}/summary"),
    ("GET", "/v1/sessions/{session_id}/team"),
    ("GET", "/v1/sessions/{session_id}/tasks"),
    ("GET", "/v1/sessions/{session_id}/tasks/{task_id}"),
    ("GET", "/v1/sessions/{session_id}/tasks/{task_id}/output"),
    ("GET", "/v1/sessions/{session_id}/timing"),
    ("GET", "/v1/sessions/{session_id}/tool_calls/{tool_call_id}"),
    ("GET", "/v1/sessions/{session_id}/usage"),
    ("GET", "/v1/update"),
    ("PATCH", "/v1/sessions/{session_id}"),
    ("POST", "/v1/agent/effort"),
    ("POST", "/v1/auth/browser/{provider}"),
    ("POST", "/v1/auth/browser/{provider}/complete"),
    ("POST", "/v1/auth/chatgpt/sign-out"),
    ("POST", "/v1/auth/login"),
    ("POST", "/v1/harness/init"),
    ("POST", "/v1/harness/note"),
    ("POST", "/v1/mcp/{name}/restart"),
    ("POST", "/v1/permissions/mode"),
    ("POST", "/v1/providers/defaults"),
    ("POST", "/v1/sessions"),
    ("POST", "/v1/sessions/{session_id}/abort"),
    ("POST", "/v1/sessions/{session_id}/buddy"),
    ("POST", "/v1/sessions/{session_id}/changes/undo"),
    ("POST", "/v1/sessions/{session_id}/checkpoints"),
    ("POST", "/v1/sessions/{session_id}/compact"),
    ("POST", "/v1/sessions/{session_id}/fork"),
    ("POST", "/v1/sessions/{session_id}/messages"),
    ("POST", "/v1/sessions/{session_id}/permissions/{request_id}"),
    ("POST", "/v1/sessions/{session_id}/questions/{request_id}"),
    ("POST", "/v1/sessions/{session_id}/rewind"),
    ("POST", "/v1/sessions/{session_id}/shell"),
    ("POST", "/v1/sessions/{session_id}/tasks/{task_id}/cancel"),
    ("POST", "/v1/update"),
}


def test_create_app_registers_the_complete_route_inventory():
    schema = create_app(Config(), runtime=None, token="test-token").openapi()
    routes = {
        (method.upper(), path)
        for path, operations in schema["paths"].items()
        for method in operations
        if method in HTTP_METHODS
    }
    assert routes == EXPECTED_ROUTES
    operations = [
        operation
        for path_ops in schema["paths"].values()
        for method, operation in path_ops.items()
        if method in HTTP_METHODS
    ]
    assert all(operation["tags"] == ["siwah"] for operation in operations)


@pytest.mark.asyncio
async def test_app_factory_wires_auth_middleware_nonce_and_runtime_errors():
    app = create_app(Config(), runtime=None, token="test-token", nonce="test-nonce")
    headers = {"Authorization": "Bearer test-token"}
    async with httpx.AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        unauthorized = await client.get("/v1/meta")
        assert unauthorized.status_code == 401
        assert unauthorized.json()["error"]["code"] == "unauthorized"

        meta = await client.get("/v1/meta", headers=headers)
        assert meta.status_code == 200
        assert meta.json()["protocol"] == "0.1"

        mismatch = await client.get("/v1/meta", headers={**headers, "x-siwah-protocol": "9.9"})
        assert mismatch.status_code == 409
        assert mismatch.json()["error"]["code"] == "protocol_mismatch"

        expected_proof = hmac.new(b"test-nonce", b"challenge-1", hashlib.sha256).hexdigest()
        health = await client.get(
            "/v1/health",
            headers={**headers, "x-siwah-challenge": "challenge-1"},
        )
        assert health.status_code == 200
        assert health.headers["x-siwah-proof"] == expected_proof

        commands = await client.get("/v1/commands", headers=headers)
        assert commands.status_code == 200
        assert "commands" in commands.json()

        for path in (
            "/v1/sessions",
            "/v1/mcp",
            "/v1/harness/skills",
            "/v1/auth/status",
            "/v1/sessions/missing/events",
            "/v1/permissions/mode",
            "/v1/sessions/missing/checkpoints",
            "/v1/files",
            "/v1/models",
        ):
            response = await client.get(path, headers=headers)
            assert response.status_code == 503, (path, response.text)
            assert response.json()["error"]["code"] == "runtime_unavailable"


@pytest.mark.asyncio
async def test_app_lifespan_runs_runtime_hooks_once_in_order():
    events: list[str] = []

    class Auth:
        def close(self) -> None:
            events.append("auth.close")

    class Registry:
        chatgpt_auth = Auth()

    class Runtime:
        config = Config()
        registry = Registry()

        async def recover_interrupted_runs(self) -> None:
            events.append("recover")

        async def start_cron(self) -> None:
            events.append("start_cron")

        async def close(self) -> None:
            events.append("close")

    runtime: Any = Runtime()
    app = create_app(runtime.config, runtime=runtime, token="test-token")
    async with app.router.lifespan_context(app):
        assert events == ["recover", "start_cron"]
    assert events == ["recover", "start_cron", "auth.close", "close"]


def test_app_module_preserves_compatibility_hooks():
    from siwah.server import app as server_app
    from siwah.server.routes import auth as auth_routes

    assert server_app.PROTOCOL_VERSION == "0.1"
    assert server_app.webbrowser is auth_routes.webbrowser
    assert server_app.error_payload("sample", "message") == {
        "error": {"code": "sample", "message": "message", "retryable": False}
    }


def test_route_modules_do_not_import_app_factory_or_each_other():
    failures: list[str] = []
    package_parts = ["siwah", "server", "routes"]
    for path in sorted(ROUTE_MODULES_DIR.glob("*.py")):
        if path.name == "__init__.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            targets: list[str] = []
            if isinstance(node, ast.Import):
                targets = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                if node.level == 0:
                    base = (node.module or "").split(".") if node.module else []
                else:
                    base = package_parts[: len(package_parts) - (node.level - 1)]
                    if node.module:
                        base += node.module.split(".")
                full = ".".join(base)
                if full:
                    targets = [full]
            for target in targets:
                if target == "siwah.server.app" or target.startswith("siwah.server.app."):
                    failures.append(f"{path.name}: imports app factory {target}")
                if target == "siwah.server.routes" or target.startswith("siwah.server.routes."):
                    failures.append(f"{path.name}: imports route module {target}")
    assert not failures, failures

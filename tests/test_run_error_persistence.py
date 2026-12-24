from __future__ import annotations

import pytest

from siwah.core.types import StreamOutcome
from siwah.providers.base import ProviderError

from .conftest import ScriptedAdapter, make_loop, outcome


class FailingAdapter(ScriptedAdapter):
    async def stream_chat(self, request, *, session_id: str, emit) -> StreamOutcome:
        raise ProviderError(
            "Provider stream failed after retries",
            code="provider_http_error",
            retryable=False,
            status=502,
        )


@pytest.mark.asyncio
async def test_provider_failure_is_persisted_in_session_metadata(tmp_path, config, store):
    adapter = FailingAdapter([], config.providers["mock"])
    loop = make_loop(config, store, adapter)
    session = store.create_session(cwd=str(tmp_path), model="mock/model-a")

    async def emit(_event_type: str, _data: dict) -> None:
        return None

    result = await loop.run(session, "hello", emit=emit)
    assert result.error is not None
    current = store.get_session(session.id)
    assert current is not None
    assert current.status == "error"
    error = current.metadata.get("last_run_error")
    assert error is not None
    assert error["code"] == "provider_http_error"
    assert "stream failed" in error["message"]

    # A later successful run clears the stale error from metadata.
    success = ScriptedAdapter([outcome(text="ok")], config.providers["mock"])
    loop = make_loop(config, store, success)
    result = await loop.run(current, "retry", emit=emit)
    assert result.error is None
    refreshed = store.get_session(session.id)
    assert refreshed is not None
    assert refreshed.status == "idle"
    assert "last_run_error" not in refreshed.metadata

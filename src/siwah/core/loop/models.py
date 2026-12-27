"""Shared loop result model and callback aliases."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ...permissions.policy import Approval, PermissionRequest
from ..storage import UsageTotals

EventSink = Callable[[str, dict[str, Any]], Awaitable[None]]
PermissionResolver = Callable[[PermissionRequest, str], Awaitable[Approval]]
SteeringInbox = Callable[[], list[tuple[str, str]]]


class RunResult(BaseModel):
    model_config = ConfigDict(extra="ignore")

    session_id: str
    text: str = ""
    steps: int = 0
    usage: UsageTotals = Field(default_factory=UsageTotals)
    aborted: bool = False
    error: str | None = None

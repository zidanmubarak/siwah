"""An optional per-task cap on spend actually reported by providers."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from decimal import Decimal
from typing import Any

from .types import StreamOutcome, Usage


class TaskBudgetExceeded(RuntimeError):
    """The task's last reported usage reached its configured cap."""


async def budgeted_stream(
    budget: TaskBudget | None, request: Callable[[], Awaitable[StreamOutcome]]
) -> StreamOutcome:
    if budget is None:
        return await request()
    return await budget.stream(request)


class TaskBudget:
    def __init__(
        self,
        limit: float,
        notify: Callable[[dict[str, Any]], Awaitable[None]],
    ) -> None:
        self.limit = Decimal(str(limit))
        self._notify = notify
        self.spent = Decimal(0)
        self._unreported = 0
        self._warned = False
        self._reported_during_call = False
        self._pending: list[dict[str, Any]] | None = None
        # One in-flight paid request per budget. A child and its parent cannot
        # both clear the limit check before either receives its usage.
        self._lock = asyncio.Lock()

    @property
    def exhausted(self) -> bool:
        return self.spent >= self.limit

    @property
    def stop_message(self) -> str:
        return (
            f"Task spending cap reached (${self.spent:f} reported against a ${self.limit:f} cap). "
            "Remaining tool calls were not executed."
        )

    def observe_usage(self, usage: Usage) -> None:
        """Record usage as soon as a provider reports it.

        Streaming adapters emit usage before their request returns. Recording
        it here keeps a retried or interrupted attempt inside the cap instead
        of trusting only the final ``StreamOutcome``.
        """
        self._reported_during_call = True
        warning = self._record(usage)
        if warning is not None and self._pending is not None:
            self._pending.append(warning)

    async def stream(self, request: Callable[[], Awaitable[StreamOutcome]]) -> StreamOutcome:
        warnings: list[dict[str, Any]] = []
        try:
            async with self._lock:
                if self.exhausted:
                    raise TaskBudgetExceeded(self.stop_message)
                self._reported_during_call = False
                self._pending = warnings
                try:
                    outcome = await request()
                finally:
                    self._pending = None
                if not self._reported_during_call:
                    warning = self._record(outcome.usage)
                    if warning is not None:
                        warnings.append(warning)
                return outcome
        finally:
            for warning in warnings:
                await self._notify(warning)

    def _record(self, usage: Usage) -> dict[str, Any] | None:
        kind = ""
        message = ""
        if usage.allowance_reported:
            self.spent += Decimal(str(usage.allowance))
        elif usage.cost_reported:
            self.spent += Decimal(str(usage.cost))
        else:
            self._unreported += 1
            if self._unreported == 1:
                kind = "missing_usage"
                message = (
                    "Provider did not report allowance or cost. The task cap covers reported usage."
                )
        if (
            not kind
            and not self._warned
            and not self.exhausted
            and self.spent >= self.limit * Decimal("0.8")
        ):
            self._warned = True
            kind = "near_limit"
            message = (
                f"Task is near its spending cap (${self.spent:f} reported of ${self.limit:f})."
            )
        if not kind:
            return None
        return {
            "kind": kind,
            "message": message,
            "reported_spend": float(self.spent),
            "limit": float(self.limit),
            "unreported_responses": self._unreported,
        }

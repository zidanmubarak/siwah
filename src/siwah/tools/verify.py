"""Run the project verifier on demand."""

from __future__ import annotations

from typing import Any

from ..core.verify import evaluate_verification
from .base import Tool, ToolContext, ToolResult, object_schema


class VerifyTool(Tool):
    name = "verify"
    description = (
        "Run the project's configured verification (tests, lint, and type checks) now. "
        "Use it before claiming a change is complete, cite the concrete evidence, and "
        "report failures or skipped checks honestly."
    )
    kind = "bash"
    parameters = object_schema({})

    async def run(self, context: ToolContext, **arguments: Any) -> ToolResult:
        if context.verifier is None:
            return ToolResult.failure("Verifier is unavailable for this session")
        report = await context.verifier.run()
        outcome = evaluate_verification(report, context.verify_baseline)
        context.verify_report = report.model_copy(update={"summary": outcome.summary})
        context.verify_failed = outcome.failed
        # Tracked on the loop's ToolContext subclass for auto-verifier nudges.
        context.verify_pre_existing = outcome.pre_existing  # pyright: ignore[reportAttributeAccessIssue]
        if not outcome.failed:
            context.verify_repair_attempts = 0
        ok = not outcome.failed
        return ToolResult(
            ok=ok,
            output=outcome.summary,
            error=None if ok else "verification failed",
            data={
                "status": report.status,
                "verdict": outcome.verdict,
                "commands": [item.name for item in report.commands],
            },
        )


__all__ = ["VerifyTool"]

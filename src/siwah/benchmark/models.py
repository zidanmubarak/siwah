"""Benchmark data models and aggregate metrics."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class BenchmarkTask(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    prompt: str
    repo: str
    test_cmd: str
    setup_cmd: str | None = None
    max_steps: int | None = None
    timeout_s: float = 600.0
    metadata: dict[str, Any] = Field(default_factory=dict)


class TaskExecution(BaseModel):
    model_config = ConfigDict(extra="ignore")

    text: str = ""
    steps: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    allowance: float = 0.0
    cost: float = 0.0
    error: str | None = None
    aborted: bool = False
    tool_errors: int = 0


class BenchmarkTaskResult(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    status: Literal["passed", "failed", "error", "timeout", "setup_failed"]
    passed: bool = False
    duration_ms: float = 0.0
    steps: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    allowance: float = 0.0
    cost: float = 0.0
    tool_errors: int = 0
    error: str | None = None
    verify_exit_code: int | None = None
    output_excerpt: str = ""
    verify_output_excerpt: str = ""


class BenchmarkMetrics(BaseModel):
    model_config = ConfigDict(extra="ignore")

    total: int = 0
    passed: int = 0
    failed: int = 0
    errors: int = 0
    timeouts: int = 0
    setup_failures: int = 0
    pass_rate: float = 0.0
    avg_steps: float = 0.0
    avg_duration_ms: float = 0.0
    total_allowance: float = 0.0
    avg_allowance: float = 0.0
    total_cost: float = 0.0
    avg_cost: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    tool_errors: int = 0


class BenchmarkReport(BaseModel):
    model_config = ConfigDict(extra="ignore")

    format_version: int = 1
    suite: str
    dataset: str
    model: str | None = None
    permission: str = "yolo"
    started_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds"))
    duration_s: float = 0.0
    tasks: list[BenchmarkTaskResult] = Field(default_factory=list)
    metrics: BenchmarkMetrics = Field(default_factory=BenchmarkMetrics)


def aggregate_metrics(results: list[BenchmarkTaskResult]) -> BenchmarkMetrics:
    total = len(results)
    passed = sum(1 for item in results if item.passed)
    failed = sum(1 for item in results if item.status == "failed")
    errors = sum(1 for item in results if item.status == "error")
    timeouts = sum(1 for item in results if item.status == "timeout")
    setup_failures = sum(1 for item in results if item.status == "setup_failed")
    total_allowance = sum(item.allowance for item in results)
    total_cost = sum(item.cost for item in results)
    return BenchmarkMetrics(
        total=total,
        passed=passed,
        failed=failed,
        errors=errors,
        timeouts=timeouts,
        setup_failures=setup_failures,
        pass_rate=round(passed / total, 4) if total else 0.0,
        avg_steps=round(sum(item.steps for item in results) / total, 2) if total else 0.0,
        avg_duration_ms=round(sum(item.duration_ms for item in results) / total, 1)
        if total
        else 0.0,
        total_allowance=round(total_allowance, 6),
        avg_allowance=round(total_allowance / total, 6) if total else 0.0,
        total_cost=round(total_cost, 6),
        avg_cost=round(total_cost / total, 6) if total else 0.0,
        input_tokens=sum(item.input_tokens for item in results),
        output_tokens=sum(item.output_tokens for item in results),
        cache_read_tokens=sum(item.cache_read_tokens for item in results),
        cache_write_tokens=sum(item.cache_write_tokens for item in results),
        tool_errors=sum(item.tool_errors for item in results),
    )

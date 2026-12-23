"""Render benchmark reports as Markdown."""

from __future__ import annotations

from .models import BenchmarkReport


def render_markdown(report: BenchmarkReport) -> str:
    metrics = report.metrics
    lines = [
        "# Siwah benchmark report",
        "",
        f"- Suite: `{report.suite}`",
        f"- Dataset: `{report.dataset}`",
        f"- Model: `{report.model or 'not configured'}`",
        f"- Permission mode: `{report.permission}`",
        f"- Started: {report.started_at}",
        f"- Duration: {report.duration_s:.2f}s",
        "",
        "## Summary",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Total | {metrics.total} |",
        f"| Passed | {metrics.passed} |",
        f"| Pass rate | {metrics.pass_rate * 100:.1f}% |",
        f"| Failed | {metrics.failed} |",
        f"| Errors | {metrics.errors} |",
        f"| Timeouts | {metrics.timeouts} |",
        f"| Setup failures | {metrics.setup_failures} |",
        f"| Avg steps | {metrics.avg_steps:.2f} |",
        f"| Avg duration | {metrics.avg_duration_ms:.1f} ms |",
        f"| Input / output tokens | {metrics.input_tokens} / {metrics.output_tokens} |",
        f"| Cache read / write | {metrics.cache_read_tokens} / {metrics.cache_write_tokens} |",
        f"| Allowance | {metrics.total_allowance:.6f} |",
        f"| Cost | {metrics.total_cost:.6f} |",
        f"| Tool errors | {metrics.tool_errors} |",
        "",
        "## Tasks",
        "",
        "| Task | Status | Steps | Duration (ms) | Allowance | Cost | Error |",
        "|---|---|---:|---:|---:|---:|---|",
    ]
    for task in report.tasks:
        error = (task.error or "").replace("|", "\\|").replace("\n", " ")[:80]
        lines.append(
            f"| {task.id} | {task.status} | {task.steps} | {task.duration_ms:.1f} | "
            f"{task.allowance:.6f} | {task.cost:.6f} | {error} |"
        )
    return "\n".join(lines) + "\n"


__all__ = ["render_markdown"]

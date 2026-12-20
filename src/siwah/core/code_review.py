"""Diff collection and output helpers for `siwah review`."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

MAX_DIFF_CHARS = 200_000
SEVERITIES = ("P0", "P1", "P2", "P3")


class ReviewError(RuntimeError):
    """A review could not collect a diff or parse its own output."""


class ReviewFinding(BaseModel):
    severity: str = "P2"
    file: str = ""
    line: int | None = None
    title: str = ""
    body: str = ""
    confidence: float | None = None

    @property
    def normalized_severity(self) -> str:
        value = self.severity.strip().upper()
        aliases = {
            "CRITICAL": "P0",
            "BLOCKER": "P0",
            "HIGH": "P1",
            "MAJOR": "P1",
            "MEDIUM": "P2",
            "MODERATE": "P2",
            "LOW": "P3",
            "MINOR": "P3",
            "NIT": "P3",
        }
        value = aliases.get(value, value)
        return value if value in SEVERITIES else "P2"

    @property
    def level(self) -> str:
        return {"P0": "error", "P1": "error", "P2": "warning", "P3": "note"}[
            self.normalized_severity
        ]


class ReviewReport(BaseModel):
    summary: str = ""
    findings: list[ReviewFinding] = Field(default_factory=list)
    raw: str = ""
    parsed: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "summary": self.summary,
            "findings": [
                {
                    "severity": item.normalized_severity,
                    "file": item.file,
                    "line": item.line,
                    "title": item.title,
                    "body": item.body,
                    "confidence": item.confidence,
                }
                for item in self.findings
            ],
            "parsed": self.parsed,
            "raw": self.raw,
        }


class ReviewDiff(BaseModel):
    text: str = ""
    files: list[str] = Field(default_factory=list)
    untracked: list[str] = Field(default_factory=list)
    source: str = "working tree"
    truncated: bool = False


def collect_diff(
    workspace: Path,
    *,
    base: str | None = None,
    staged: bool = False,
    commit: str | None = None,
    pr: int | None = None,
) -> ReviewDiff:
    if not workspace.is_dir():
        raise ReviewError(f"Workspace does not exist: {workspace}")
    selected = [bool(base), staged, bool(commit), pr is not None]
    if sum(selected) > 1:
        raise ReviewError("Choose only one of --base, --staged, --commit, or --pr")
    if pr is not None:
        if shutil.which("gh") is None:
            raise ReviewError("Reviewing a PR requires the GitHub CLI (`gh`) on PATH")
        text = _run(
            ["gh", "pr", "diff", str(pr), "--color=never"],
            workspace,
            "gh pr diff",
        )
        return _finish(text, "pull request", workspace, include_untracked=False)
    _ensure_git(workspace)
    if staged:
        text = _git(workspace, "diff", "--cached", "--no-color", "--no-ext-diff", "--unified=80")
        return _finish(text, "staged changes", workspace, include_untracked=False)
    if commit:
        text = _git(
            workspace,
            "show",
            "--format=",
            "--no-color",
            "--no-ext-diff",
            "--unified=80",
            commit,
        )
        return _finish(text, f"commit {commit}", workspace, include_untracked=False)
    if base:
        try:
            merge_base = _git(workspace, "merge-base", base, "HEAD").strip()
        except ReviewError:
            merge_base = base
        text = _git(workspace, "diff", merge_base, "--no-color", "--no-ext-diff", "--unified=80")
        return _finish(text, f"changes since {base}", workspace)
    text = _git(workspace, "diff", "HEAD", "--no-color", "--no-ext-diff", "--unified=80")
    return _finish(text, "working tree", workspace)


def _finish(
    text: str, source: str, workspace: Path, *, include_untracked: bool = True
) -> ReviewDiff:
    untracked: list[str] = []
    if include_untracked:
        raw = _git(workspace, "ls-files", "--others", "--exclude-standard", "-z")
        untracked = [item for item in raw.split("\0") if item]
    files = sorted(
        {
            match.group(1)
            for match in re.finditer(r"^\+\+\+ b/(.+)$", text, re.M)
            if match.group(1) != "/dev/null"
        }
    )
    if untracked:
        extra: list[str] = []
        for name in untracked:
            path = workspace / name
            try:
                if not path.is_file() or path.stat().st_size > 50_000:
                    continue
                body = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            extra.append(
                f"diff --git a/{name} b/{name}\nnew file mode 100644\n"
                f"--- /dev/null\n+++ b/{name}\n@@ -0,0 +1,{len(body.splitlines())} @@\n"
                + "\n".join(f"+{line}" for line in body.splitlines())
            )
        if extra:
            text = "\n\n".join([text, *extra]).strip()
    truncated = False
    if len(text) > MAX_DIFF_CHARS:
        text = text[:MAX_DIFF_CHARS] + f"\n... diff truncated at {MAX_DIFF_CHARS} characters"
        truncated = True
    if not text.strip():
        return ReviewDiff(text="", source=source, untracked=untracked)
    return ReviewDiff(
        text=text,
        files=sorted(set(files) | set(untracked)),
        untracked=untracked,
        source=source,
        truncated=truncated,
    )


def _ensure_git(workspace: Path) -> None:
    try:
        _git(workspace, "rev-parse", "--is-inside-work-tree")
    except ReviewError as exc:
        raise ReviewError(f"Workspace is not a git repository: {workspace}") from exc


def _git(workspace: Path, *args: str) -> str:
    return _run(["git", *args], workspace, "git " + " ".join(args[:2]))


def _run(command: list[str], workspace: Path, label: str) -> str:
    try:
        completed = subprocess.run(
            command,
            cwd=workspace,
            capture_output=True,
            check=False,
        )
    except OSError as exc:
        raise ReviewError(f"{label} failed: {exc}") from exc
    if completed.returncode != 0:
        detail = completed.stderr.decode("utf-8", errors="replace").strip()
        raise ReviewError(f"{label} failed: {detail or 'unknown error'}")
    return completed.stdout.decode("utf-8", errors="replace")


def build_review_prompt(diff: ReviewDiff, workspace: Path) -> str:
    return f"""Review the following changes in {workspace}.

You are a read-only code reviewer. Do not modify files. Inspect surrounding code when needed.
Look for concrete correctness bugs, security issues, data loss, regressions, race conditions,
missing validation, and missing tests. Do not report style preferences or speculative nits.
Only report findings you can tie to a changed file and line in the diff.

Return ONLY a JSON object with this shape:
{{
  "summary": "one or two sentence overview",
  "findings": [
    {{
      "severity": "P0|P1|P2|P3",
      "file": "relative/path.py",
      "line": 123,
      "title": "short finding title",
      "body": "why it is a problem and what to change",
      "confidence": 0.0
    }}
  ]
}}
Use P0 for catastrophic issues, P1 for serious bugs/security, P2 for moderate issues, P3 for
minor but real problems. If there are no findings, return {{"summary": "...", "findings": []}}.

Review source: {diff.source}
Files changed: {", ".join(diff.files) if diff.files else "(see diff)"}
Untracked files: {", ".join(diff.untracked) if diff.untracked else "(none)"}
Diff truncated: {"yes" if diff.truncated else "no"}

Diff:
```diff
{diff.text}
```
"""


def parse_review_output(text: str) -> ReviewReport:
    raw = text.strip()
    candidate = _extract_json(raw)
    if candidate is not None:
        try:
            payload = json.loads(candidate)
        except json.JSONDecodeError:
            payload = None
        if isinstance(payload, dict) and isinstance(payload.get("findings"), list):
            findings: list[ReviewFinding] = []
            for item in payload["findings"]:
                if not isinstance(item, dict):
                    continue
                line = item.get("line")
                try:
                    line_number = int(line) if line is not None else None
                except (TypeError, ValueError):
                    line_number = None
                confidence = item.get("confidence")
                try:
                    confidence_value = float(confidence) if confidence is not None else None
                except (TypeError, ValueError):
                    confidence_value = None
                findings.append(
                    ReviewFinding(
                        severity=str(item.get("severity") or "P2"),
                        file=str(item.get("file") or ""),
                        line=line_number,
                        title=str(item.get("title") or ""),
                        body=str(item.get("body") or ""),
                        confidence=confidence_value,
                    )
                )
            return ReviewReport(
                summary=str(payload.get("summary") or ""),
                findings=findings,
                raw=raw,
                parsed=True,
            )
    return ReviewReport(summary=raw, findings=[], raw=raw, parsed=False)


def _extract_json(text: str) -> str | None:
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    if fence:
        return fence.group(1)
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        return text[start : end + 1]
    return None


def render_markdown(report: ReviewReport) -> str:
    lines: list[str] = []
    if report.summary:
        lines.append(report.summary.strip())
        lines.append("")
    if not report.findings:
        if not report.parsed:
            return report.raw
        lines.append("No findings.")
        return "\n".join(lines).strip()
    for finding in sorted(report.findings, key=lambda item: item.normalized_severity):
        location = finding.file or "(unknown file)"
        if finding.line is not None:
            location = f"{location}:{finding.line}"
        title = f" {finding.title}" if finding.title else ""
        lines.append(f"- **[{finding.normalized_severity}]** `{location}`{title}")
        if finding.body:
            for body_line in finding.body.strip().splitlines():
                lines.append(f"  {body_line}")
    return "\n".join(lines).strip()


def render_sarif(report: ReviewReport) -> dict[str, Any]:
    rules = [
        {
            "id": f"siwah.review.{severity}",
            "name": f"siwah-review-{severity}",
            "shortDescription": {"text": f"Siwah review finding {severity}"},
        }
        for severity in SEVERITIES
    ]
    results: list[dict[str, Any]] = []
    for finding in report.findings:
        severity = finding.normalized_severity
        message = finding.body or finding.title or "Review finding"
        result: dict[str, Any] = {
            "ruleId": f"siwah.review.{severity}",
            "level": finding.level,
            "message": {"text": f"{finding.title}: {message}" if finding.title else message},
        }
        if finding.file:
            region: dict[str, Any] = {}
            if finding.line is not None and finding.line > 0:
                region["startLine"] = finding.line
            location: dict[str, Any] = {"artifactLocation": {"uri": finding.file}}
            if region:
                location["region"] = region
            result["locations"] = [{"physicalLocation": location}]
        results.append(result)
    return {
        "version": "2.1.0",
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "siwah",
                        "informationUri": "https://github.com/siwah-ai/siwah",
                        "rules": rules,
                    }
                },
                "results": results,
            }
        ],
    }


def exceeds_fail_on(report: ReviewReport, fail_on: str | None) -> bool:
    if not fail_on or fail_on == "none":
        return False
    threshold = fail_on.strip().upper()
    if threshold not in SEVERITIES:
        return False
    limit = SEVERITIES.index(threshold)
    return any(SEVERITIES.index(item.normalized_severity) <= limit for item in report.findings)


__all__ = [
    "ReviewDiff",
    "ReviewError",
    "ReviewFinding",
    "ReviewReport",
    "build_review_prompt",
    "collect_diff",
    "exceeds_fail_on",
    "parse_review_output",
    "render_markdown",
    "render_sarif",
]

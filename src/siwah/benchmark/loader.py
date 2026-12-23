"""Load local benchmark tasks from JSONL, JSON, or task directories."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .models import BenchmarkTask

SUITES = ("custom", "swebench", "terminal-bench", "aider-polyglot")
_TASK_FILES = ("tasks.jsonl", "tasks.json", "manifest.json", "benchmark.jsonl")


class BenchmarkError(ValueError):
    """A benchmark dataset or task is invalid."""


def _first(record: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        value = record.get(key)
        if value not in (None, ""):
            return value
    return None


def _read_file(path: Path) -> list[dict[str, Any]]:
    if path.suffix.lower() == ".jsonl":
        records: list[dict[str, Any]] = []
        for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                value = json.loads(line)
            except json.JSONDecodeError as exc:
                raise BenchmarkError(f"{path}:{line_number}: invalid JSON: {exc}") from exc
            if not isinstance(value, dict):
                raise BenchmarkError(f"{path}:{line_number}: each JSONL line must be an object")
            records.append(value)
        return records
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BenchmarkError(f"cannot read {path}: {exc}") from exc
    if isinstance(payload, list):
        records = payload
    elif isinstance(payload, dict) and isinstance(payload.get("tasks"), list):
        records = payload["tasks"]
    elif isinstance(payload, dict):
        records = [payload]
    else:
        raise BenchmarkError(f"{path} must contain a task list or a tasks object")
    if not all(isinstance(item, dict) for item in records):
        raise BenchmarkError(f"{path}: every task entry must be an object")
    return records  # type: ignore[return-value]


def _discover(dataset: Path) -> tuple[Path | None, list[dict[str, Any]]]:
    for name in _TASK_FILES:
        candidate = dataset / name
        if candidate.is_file():
            return candidate, _read_file(candidate)
    records: list[dict[str, Any]] = []
    for child in sorted(dataset.iterdir()):
        if not child.is_dir():
            continue
        for name in ("task.json", "manifest.json", "task.jsonl"):
            candidate = child / name
            if not candidate.is_file():
                continue
            for record in _read_file(candidate):
                if not record.get("repo") and not record.get("repo_path"):
                    record = {**record, "repo_path": str(child)}
                records.append(record)
            break
    if not records:
        raise BenchmarkError(
            f"{dataset}: no benchmark task files found "
            f"(expected one of {', '.join(_TASK_FILES)} or per-task subdirectories)"
        )
    return None, records


def _resolve_repo(
    raw: str,
    *,
    task_id: str,
    base: Path,
    repos_dir: Path | None,
) -> Path:
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        local = (base / candidate).resolve()
        if local.exists():
            candidate = local
        elif repos_dir is not None:
            candidate = (repos_dir / candidate).resolve()
    else:
        candidate = candidate.resolve()
    if not candidate.is_dir():
        hint = f" (repos-dir: {repos_dir})" if repos_dir is not None else ""
        raise BenchmarkError(f"task {task_id}: repository not found: {raw}{hint}")
    return candidate


def _normalize(
    record: dict[str, Any],
    *,
    suite: str,
    base: Path,
    repos_dir: Path | None,
) -> BenchmarkTask:
    task_id = str(_first(record, "id", "instance_id", "task_id", "name") or "").strip()
    if not task_id:
        raise BenchmarkError("benchmark task is missing an id/instance_id/task_id")
    prompt = str(
        _first(record, "prompt", "problem_statement", "instruction", "question") or ""
    ).strip()
    if not prompt:
        raise BenchmarkError(f"task {task_id}: missing prompt/problem_statement/instruction")
    repo_raw = _first(record, "repo_path", "repo", "repository", "workdir")
    if not isinstance(repo_raw, str) or not repo_raw.strip():
        raise BenchmarkError(f"task {task_id}: missing repo_path/repo")
    repo = _resolve_repo(repo_raw, task_id=task_id, base=base, repos_dir=repos_dir)
    test_cmd = _first(record, "test_cmd", "verify", "verify_cmd", "eval_cmd", "test_command")
    if not isinstance(test_cmd, str) or not test_cmd.strip():
        raise BenchmarkError(
            f"task {task_id}: missing test_cmd/verify command "
            "(the harness runs a local verification command, not an external evaluator)"
        )
    setup_value = _first(record, "setup_cmd", "setup", "prepare_cmd")
    setup_cmd = (
        str(setup_value).strip() if isinstance(setup_value, str) and setup_value.strip() else None
    )
    max_steps_value = _first(record, "max_steps")
    max_steps: int | None = None
    if max_steps_value is not None:
        try:
            max_steps = int(max_steps_value)
        except (TypeError, ValueError) as exc:
            raise BenchmarkError(f"task {task_id}: max_steps must be an integer") from exc
        if max_steps <= 0:
            raise BenchmarkError(f"task {task_id}: max_steps must be positive")
    timeout_value = _first(record, "timeout_s", "timeout")
    try:
        timeout_s = float(timeout_value) if timeout_value is not None else 600.0
    except (TypeError, ValueError) as exc:
        raise BenchmarkError(f"task {task_id}: timeout_s must be a number") from exc
    if timeout_s <= 0:
        raise BenchmarkError(f"task {task_id}: timeout_s must be positive")
    metadata = dict(record["metadata"]) if isinstance(record.get("metadata"), dict) else {}
    metadata.update(
        {
            key: value
            for key, value in record.items()
            if key
            not in {
                "id",
                "instance_id",
                "task_id",
                "name",
                "prompt",
                "problem_statement",
                "instruction",
                "question",
                "repo",
                "repo_path",
                "repository",
                "workdir",
                "test_cmd",
                "verify",
                "verify_cmd",
                "eval_cmd",
                "test_command",
                "setup_cmd",
                "setup",
                "prepare_cmd",
                "max_steps",
                "timeout_s",
                "timeout",
                "metadata",
            }
        }
    )
    metadata["suite"] = suite
    return BenchmarkTask(
        id=task_id,
        prompt=prompt,
        repo=str(repo),
        test_cmd=test_cmd.strip(),
        setup_cmd=setup_cmd,
        max_steps=max_steps,
        timeout_s=timeout_s,
        metadata=metadata,
    )


def load_tasks(
    dataset: Path | str,
    *,
    suite: str = "custom",
    repos_dir: Path | str | None = None,
    limit: int | None = None,
    only: list[str] | None = None,
) -> list[BenchmarkTask]:
    if suite not in SUITES:
        raise BenchmarkError(f"unknown suite '{suite}'; expected one of {', '.join(SUITES)}")
    path = Path(dataset).expanduser().resolve()
    if not path.exists():
        raise BenchmarkError(f"dataset not found: {dataset}")
    base = path.parent if path.is_file() else path
    if path.is_dir():
        source_file, records = _discover(path)
        if source_file is not None:
            base = source_file.parent
    else:
        records = _read_file(path)
    repos_root = Path(repos_dir).expanduser().resolve() if repos_dir is not None else None
    tasks: list[BenchmarkTask] = []
    seen: set[str] = set()
    for record in records:
        task = _normalize(record, suite=suite, base=base, repos_dir=repos_root)
        if task.id in seen:
            raise BenchmarkError(f"duplicate task id: {task.id}")
        seen.add(task.id)
        tasks.append(task)
    if only:
        wanted = {item.strip() for item in only if item.strip()}
        tasks = [task for task in tasks if task.id in wanted]
        missing = sorted(wanted - {task.id for task in tasks})
        if missing:
            raise BenchmarkError(f"unknown task ids: {', '.join(missing)}")
    if limit is not None:
        if limit <= 0:
            raise BenchmarkError("limit must be positive")
        tasks = tasks[:limit]
    if not tasks:
        raise BenchmarkError("dataset contains no tasks")
    return tasks


def validate_tasks(
    dataset: Path | str,
    *,
    suite: str = "custom",
    repos_dir: Path | str | None = None,
) -> list[str]:
    try:
        tasks = load_tasks(dataset, suite=suite, repos_dir=repos_dir)
    except BenchmarkError as exc:
        return [str(exc)]
    errors: list[str] = []
    for task in tasks:
        if not Path(task.repo).is_dir():
            errors.append(f"task {task.id}: repository not found: {task.repo}")
        if not task.test_cmd.strip():
            errors.append(f"task {task.id}: empty test_cmd")
    return errors


__all__ = ["BenchmarkError", "SUITES", "load_tasks", "validate_tasks"]

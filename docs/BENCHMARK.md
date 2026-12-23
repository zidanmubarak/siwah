# Benchmarks

`siwah benchmark` runs local coding tasks through the same agent loop used by
normal sessions and verifies each task with a shell command. The harness is
offline-first: it does not download datasets, check out repositories, or claim
official benchmark scores. Bring your own local checkouts and task manifest.

## Task format

A dataset is a JSONL or JSON file (or a directory containing `tasks.jsonl`,
`tasks.json`, `manifest.json`, or per-task `*/task.json`). Each record needs:

| Field | Aliases | Meaning |
|---|---|---|
| `id` | `instance_id`, `task_id`, `name` | Unique task id. |
| `prompt` | `problem_statement`, `instruction`, `question` | Prompt sent to the agent. |
| `repo` | `repo_path`, `repository`, `workdir` | Local repository path, or a repo name under `--repos-dir`. |
| `test_cmd` | `verify`, `verify_cmd`, `eval_cmd`, `test_command` | Verification command; exit 0 passes. |
| `setup_cmd` | `setup`, `prepare_cmd` | Optional command before the agent runs. |
| `max_steps` | | Optional step cap for this task. |
| `timeout_s` | `timeout` | Agent timeout in seconds (default 600). |

Example:

```json
{"id": "fix-auth", "prompt": "Fix the failing auth test.", "repo": "../repos/app", "test_cmd": "pytest -q", "timeout_s": 300}
```

`--suite` accepts `custom`, `swebench`, `terminal-bench`, and `aider-polyglot`.
The suite name is recorded in the report and task metadata; all suites use the
same local manifest fields, including `repo`/`repo_path` and an explicit
`test_cmd`. Official SWE-bench test-patch applicators and leaderboards are not
bundled.

Repositories are copied to temporary workspaces by default, so the source
checkout is not modified. Use `--in-place` to run directly in the repository or
`--keep-workspaces` to inspect temporary workspaces after the run.

## Commands

```bash
siwah benchmark validate tasks.jsonl --repos-dir ../repos
siwah benchmark run tasks.jsonl --repos-dir ../repos --model provider/model \
  --max-steps 20 --max-allowance 0.50 --output report.json --format json
siwah benchmark run tasks.jsonl --limit 5 --only fix-auth --permission yolo
```

`--permission` defaults to `yolo` because benchmarks run unattended; use a
sandbox and isolated repositories for untrusted tasks. `--fail-under 0.8` exits
1 when the pass rate is below the threshold. Reports include per-task status,
steps, duration, token/cache counts, allowance, cost, tool errors, and truncated
output excerpts. `run` writes the report to stdout unless `--output` is given;
`--json` prints JSON.

## Sandboxing and limits

Benchmark setup and verification commands use `[sandbox]` when enabled; agent
shell commands use the same command sandbox. The runner does not provision
containers or install missing dependencies for a task. If a task needs a
particular toolchain, put that in `setup_cmd` or use a prepared image and
`sandbox.backend = "docker"`. Background jobs under a configured sandbox remain
unsupported and fail closed.

A report is evidence for the local dataset and model configuration used. It is
not an official SWE-bench, Terminal-Bench, or Aider score unless you run the
upstream evaluator against the same predictions.

# CLI reference

The `siwah` command is a Typer application. Running it without a subcommand
starts the TUI when the terminal is interactive. Before starting the daemon or
TUI for a new folder, the launcher asks whether you trust the exact workspace.
Consent is stored in `workspace-trust.json` under `SIWAH_HOME` (normally
`~/.siwah`). Remove that file to require consent again. Consent does not change
tool permissions, sandbox boundaries, or the behavior of headless commands;
it is an interactive startup check, not a sandbox.

```bash
siwah                                  # TUI (starts the daemon if needed)
siwah --version
siwah --ui plain                       # hint only; use `siwah run ... --ui plain`
siwah --allow-all                      # TUI with yolo permissions
```

## Global options

| Option | Values | Meaning |
|---|---|---|
| `--version` | flag | Print `siwah <version>` and exit. |
| `--ui` | `tui`, `plain` | Select the interface when no subcommand is given. `plain` without a subcommand only prints a hint. |
| `--allow-all`, `--bypass` | flag | Start the TUI with auto-approved tools, equivalent to `/permissions yolo`. |

### Redirect an active task

Type a normal message and press Enter to redirect an active run. The current
tool or parallel read group can finish. Siwah skips remaining calls from the
previous instruction and shows the correction when the next model step starts.
No new FIFO prompt is created. If a separate run is intended, wait until the
session is idle. Attachments require an idle session; rejected submissions
keep the draft and attachments in the editor.

If a task ends before a correction is applied, the transcript marks it as
unapplied. Open `/pending` to edit it or submit it again. Legacy pending
inputs can still be recovered from this dialog.

Press Esc to cancel an active task. Your prompt draft stays in the editor.

### Answer agent questions

If you invite clarification and the task leaves a meaningful decision open,
the agent can ask before making changes. It may ask several questions in order,
or allow multiple selections when that fits the decision. Use the arrows and
Enter to pick a suggested answer; for multi-select, Space toggles choices and
Enter submits them. Tab opens the custom answer field when available. Esc
dismisses the question. Press Esc again from the prompt to cancel the active
run, and use `/quit` to exit siwah. Siwah resumes the current task with your
answer. Open a new session for the latest default prompt and guidance.

### Learn from a session

Use `/learn [focus]` when a task produced a reusable procedure or insight. Siwah
checks existing skills, updates a matching one, or records one concise lesson
with cue, evidence, and confidence. Lessons are private memory; skills belong to
the editable harness. Do not use `/learn` for one-off task details or secrets.
Use `/learned` to inspect the current skill/lesson graph and evolution state.

Background review is opt-in because it spends extra allowance. In
`~/.siwah/harness/config.toml`:

```toml
[agent]
background_review = true
background_review_min_steps = 10
background_review_role = "fast"
```

After a successful run above the threshold, a child reviewer may write one
lesson or skill. It never edits code or the parent context.

### Follow background work

Start one delegated subagent with `task` and `background=true`. The parent
continues immediately, while the subagent shows its progress on the task card.
When it finishes, Siwah adds a background notice and resumes the parent with
the result. Background shell jobs show their status and output line count in
the transcript and deliver the same kind of notice when they finish. Use the
existing job tools to read the output or stop a background command.

### Inspect a tool call

Tool calls appear as compact rows in the transcript. Click a tool row to
expand its available details, including the full shell command, output, or
diff. Click a child row to inspect recent subagent activity or background job
output. Failed calls show a diagnostic beneath the collapsed row when one is
available.

### Find text in the current session

Use `/find` to search the current transcript, or `/find <text>` to prefill
the search. Results show excerpts from messages, file changes, and tool
output. Use the arrow keys to move between results and Enter to jump to
the selected message.

### Export or hand off a session

Run `/export` for a Markdown transcript, `/export json` for a versioned
archive, `/export jsonl` for one JSON object per message, `/export html` for a
self-contained HTML transcript, or `/export patch` for the latest checkpointed
turn. Use `/handoff` to prepare a continuation note from the conversation,
recorded changes, open tasks, and latest recorded verification. Review the
preview before pressing Enter to save in the workspace or C to copy. Saving
requires a new file name.

Use `/context` to inspect an estimated breakdown of the current context window:
base system prompt, instructions, memory, skills, tool schemas, and messages,
plus provider input tokens, cache read/write, cost, and allowance.

Exports omit attachments, raw tool output, tool arguments, and private
reasoning. Siwah redacts recognized credentials and skips patch files that
cannot be exported safely in full. Review the result before sharing it.

```text
siwah export SESSION_ID --format json -o transcript.json
siwah export SESSION_ID --format jsonl -o transcript.jsonl
siwah export SESSION_ID --format html -o transcript.html
siwah export SESSION_ID --format handoff
```

Use the handoff as context in a new session. A continuation note contains
conversation and progress data for review.

### Conversation tree and branch summary

`/tree` shows the current project's sessions as a fork lineage: forks record
`forked_from`, `branch_root`, and `fork_point_seq` in session metadata and are
indented under their parent with `fork@N`. Tab switches between the current
project and all sessions; selecting a branch opens it. `/summary` shows a
deterministic `# Branch summary` for the active branch (goal, decisions, files
touched, todos, open errors) with fork lineage and message count, backed by
`GET /v1/sessions/{session_id}/summary`.

### Edit a Jupyter or Colab notebook

Ask Siwah to inspect a local `.ipynb` file. Its `read_notebook` and
`edit_notebook` tools address nbformat 4 cells by their one-based position
or stable cell ID and show the changed source as a per-cell diff. An edited
code cell's output and execution count are cleared by default. Request
`clear_outputs=false` to keep them. Other cells, outputs, and notebook
metadata are preserved. Run the edited cells in your notebook environment.

### Terminal appearance and diff navigation

Use `/theme` and the arrow keys to preview a theme. Press Enter to apply
it or Esc to close the picker. In an expanded diff with several hunks,
click **prev** or **next** to jump between hunks. While those controls have
focus, use `[` and `]` to navigate with the keyboard.

Use `/timing` to inspect elapsed model, permission, tool, verification,
checkpoint, hook and other time for the latest daemon task in the session.

### Review changes in the TUI

Use `/changes` for the latest turn, `/changes <initial-checkpoint-id>` for an
earlier turn, or `/changes workspace` to review Git changes separately. Search
or use the arrow keys to select a file, press Enter to open its patch, then
press Esc to return to the file list. Untracked workspace files are listed by
name. Turn review uses recorded checkpoints and is available when checkpoints
are enabled.

In a checkpointed turn's file view, press U to choose a whole-file undo or
an individual hunk. Review the inverse patch and confirm with Enter. Siwah
checks that the live file still matches the preview and makes a backup
checkpoint before writing. A hunk can preserve disjoint edits in the same
file. Siwah rejects ambiguous or overlapping changes, protected paths, and
unsupported file changes such as renames.

Use `/turns` to jump to a previous chat or restore its linked checkpoint.
Use `/checkpoints` to browse turn checkpoints or show all retained entries.
The restore dialog previews tracked paths that differ from the checkpoint.
Press R to refresh the preview after editing, Enter to restore, or F to fork
the session and restore the same checkpoint in the shared workspace. Use
Page Up and Page Down to review a long list. Restoring changes workspace files
and can overwrite later edits or untracked files that are in the way.

## Command index

| Command | Purpose |
|---|---|
| [`run`](#run) | Run one task non-interactively |
| `export` | Read a stored session as Markdown, JSON, JSONL, HTML, a handoff, or a patch |
| [`review`](#review) | Review a diff with a read-only agent |
| [`worktree`](#worktree) | Manage isolated session worktrees |
| [`workflow`](#workflow) | Run declarative multi-agent workflows |
| [`policy`](#policy) | Evaluate permission profiles, rules, and domains |
| [`benchmark`](#benchmark) | Run local coding benchmark tasks |
| [`sandbox`](#sandbox) | Inspect the command sandbox backend |
| [`extension`](#extension) | Inspect and call safe subprocess extensions |
| [`sbom`](#sbom) | Generate and verify a local SBOM |
| [`notifications`](#notifications) | Read local evolution notifications |
| [`cron`](#cron) | Schedule local agent jobs |
| [`serve`](#serve) | Start the daemon and local HTTP + SSE API |
| [`acp`](#acp) | Serve the Agent Client Protocol over stdio |
| [`evolve`](#evolve) | Run, pause, or inspect evolution |
| [`rollback`](#rollback) | Restore protected paths or a harness tag |
| [`audit`](#audit) | Show kernel audit events |
| [`trace`](#trace) | Show per-step traces for a session |
| [`eval`](#eval) | Run an evaluation suite |
| [`doctor`](#doctor) | Check local readiness |
| [`clean`](#clean) | Remove stale local artifacts |
| [`install-tui`](#install-tui) | Download the platform TUI binary |
| [`update`](#update) | Check for or apply an update |
| [`uninstall`](#uninstall) | Remove siwah and optionally its data |
| [`openapi`](#openapi) | Print the OpenAPI schema |
| [`auth`](#auth) | Manage provider credentials |
| [`models`](#models) | List and probe models |
| [`skills`](#skills) | Install, update, verify, list, and view skills |
| [`memory`](#memory) | Inspect memory, lessons, and the user profile |
| [`mcp`](#mcp) | Manage MCP servers |
| [`kernel`](#kernel) | Verify or regenerate the kernel manifest |

## `run`

```text
siwah run PROMPT [OPTIONS]
```

Run one task and exit. The default UI is `plain`; `--json` (or `--ui json`)
emits newline-delimited JSON events instead of human-readable output.

| Option | Default | Meaning |
|---|---|---|
| `--json` | off | Emit NDJSON events. |
| `--model` | role `main` | `provider/model-id` override. |
| `--permission` | config (`ask`) | `ask`, `auto-edit`, or `yolo`. |
| `--auto`, `--bypass` | off | Alias for `--permission yolo`. |
| `--effort` | config | `minimal`, `low`, `medium`, `high`, `xhigh`, or `max`. |
| `--cwd` | current directory | Workspace directory. |
| `--max-steps` | config | Hard model-step limit; `0` disables the cap for this run. |
| `--max-allowance` | config | Cap provider-reported allowance or USD cost for this run; overrides `agent.interactive_max_spend`. |
| `--ultra` | off | Run 2–5 best-of-N attempts in git worktrees. Requires a clean repository. |
| `--worktree` | off | Run the session in a fresh persistent git worktree. |
| `--worktree-name` | auto | Branch name suffix for `--worktree`. |
| `--show-reasoning` | off | Print reasoning deltas in plain mode. |
| `--ui` | `plain` | `plain` or `json`. |

Examples:

```bash
siwah run "Fix the failing test in this repo" --permission auto-edit
siwah run "Plan the refactor" --effort max --auto
siwah run "Summarize the project" --json
siwah run "..." --ui plain
siwah run "..." --model opencode-go/<model-id>
siwah run "..." --ultra 3
siwah run "..." --worktree --worktree-name fix-auth
```

`--ultra` creates parallel worktrees, applies the first passing attempt to the
main worktree, and exits nonzero if no attempt passes. It refuses a dirty
repository. In plain mode each attempt's output is buffered and printed under a
labeled heading after the race, so concurrent transcripts do not interleave;
permission prompts are serialized with an attempt label. In JSON mode every
event carries `attempt` and `attempt_session_id`. A shared budget from
`--max-allowance` or `agent.interactive_max_spend` caps all attempts together.

`--worktree` creates a persistent worktree under
`~/.siwah/harness/worktrees/` on a `siwah/<name>` branch and runs the session
there. The worktree is kept after the run so you can inspect, commit, merge, or
remove it with `siwah worktree`. It cannot be combined with `--ultra`.

## `review`

```text
siwah review [--base REV | --staged | --commit REV | --pr N] [OPTIONS]
```

Review a diff with a read-only agent. The command collects the diff, excludes
write/edit/bash tools, asks the model for structured findings, and prints
Markdown by default. `--format json` and `--format sarif` emit machine-readable
reports for CI. Use `--fail-on P1` to exit 1 when a finding at or above that
severity exists.

| Option | Meaning |
|---|---|
| `--base REV` | Review changes since `REV` (includes working-tree changes). |
| `--staged` | Review staged changes only. |
| `--commit REV` | Review one commit. |
| `--pr N` | Review a GitHub PR using the `gh` CLI. |
| `--format` | `markdown`, `json`, or `sarif`. `--json` is a shortcut. |
| `--fail-on` | `none`, `P0`, `P1`, `P2`, or `P3`. |
| `--max-allowance` | Cap spending for the review. |

The repository includes `.github/workflows/review.yml`: configure the
`SIWAH_CONFIG_TOML` secret and a provider key secret to post review comments on
pull requests.

## `worktree`

```text
siwah worktree create [--cwd PATH] [--name NAME]
siwah worktree list [--cwd PATH]
siwah worktree merge NAME [--cwd PATH]
siwah worktree remove NAME [--cwd PATH] [--force]
```

Session worktrees live under `~/.siwah/harness/worktrees/` and use
`siwah/<name>` branches. `merge` requires the worktree to be clean and merges
its branch into the repository's current branch; resolve conflicts manually.

## `workflow`

```text
siwah workflow validate FILE
siwah workflow run FILE [--cwd PATH] [--model MODEL] [--permission MODE]
                         [--max-allowance N] [--json] [--dry-run]
```

Workflows are JSON or TOML files with a list of steps. Each step has an `id`,
`prompt`, and optional `role`, `model`, `read_only`, `worktree`, `needs`,
`max_steps`, and `max_allowance`. Steps run in dependency layers; independent
steps run in parallel up to `max_parallel` (default 4). Dependency output is
included in downstream prompts. Read-only steps receive only read tools;
`worktree` steps run in a fresh session worktree.

```json
{
  "name": "review-and-fix",
  "steps": [
    {"id": "explore", "prompt": "Map the failing area", "read_only": true},
    {"id": "fix", "prompt": "Implement the smallest fix", "needs": ["explore"], "worktree": true}
  ]
}
```

`workflow run` defaults to `--permission auto-edit`; pass `--permission yolo`
for fully unattended steps that need shell commands.

## `policy`

```text
siwah policy test [--profile PROFILE] [--mode MODE] [--tool TOOL] [--kind KIND]
                  [--path PATH] [--command COMMAND] [--domain DOMAIN]
                  [--cwd PATH] [--expect allow|ask|deny] [--json]
```

Evaluates one permission request against the path guard, profiles, rules, and
mode, then prints the decision and reason. Profiles are `default`, `read-only`,
`ci`, `unattended`, `network-off`, and `no-secrets`. `--expect` exits 1 when
the decision differs; invalid options exit 2. Use it to test permission rules
and domain policies before running an unattended session.

## `benchmark`

```text
siwah benchmark validate DATASET [--suite SUITE] [--repos-dir PATH] [--json]
siwah benchmark run DATASET [--suite SUITE] [--repos-dir PATH] [--model MODEL]
                     [--permission ask|auto-edit|yolo] [--max-steps N]
                     [--max-allowance N] [--limit N] [--only IDS]
                     [--workdir PATH] [--in-place] [--keep-workspaces]
                     [--output PATH] [--format markdown|json]
                     [--fail-under RATE] [--json]
```

Runs local benchmark tasks through the normal agent loop and verifies each task
with its `test_cmd` (exit 0 passes). Suites are `custom`, `swebench`,
`terminal-bench`, and `aider-polyglot`; they share the local manifest format
with explicit repository paths and verification commands. Repositories are
copied to temporary workspaces unless `--in-place` is set. `validate` exits 2 on
invalid datasets; `run` exits 1 when `--fail-under` is not met. See
[Benchmarks](BENCHMARK.md).

## `sandbox`

```text
siwah sandbox check [--backend auto|docker|bwrap|seatbelt|windows-job|wsl|local]
                    [--cwd PATH] [--json]
```

Prints the selected sandbox backend and whether it is available. Explicit
`seatbelt` requires macOS `sandbox-exec`, `bwrap` requires bubblewrap, `wsl`
requires Windows with `wsl.exe`, and `windows-job` requires Windows. Exit 1 when
the selected backend is unavailable. See [Configuration](CONFIGURATION.md).

## `extension`

```text
siwah extension list [--json]
siwah extension tools NAME [--json]
siwah extension call NAME TOOL [--args JSON] [--timeout SECONDS]
```

Inspects and calls a subprocess extension declared by `extension.json` inside
an installed plugin. `list` validates manifests and capabilities; `tools` runs
the JSON-RPC handshake and lists tool schemas; `call` invokes one tool and
prints its JSON result. Calls are refused unless the manifest declares the
required capability. See [Extensions](EXTENSIONS.md).

## `sbom`

```text
siwah sbom generate [--output PATH] [--sign] [--key PATH]
siwah sbom verify FILE [--signature PATH] [--key PATH]
```

`generate` prints or writes a CycloneDX-shaped SBOM for siwah, installed
packages, and plugins (with source and checksum properties). `--sign` writes a
detached `<file>.sig` HMAC-SHA256 record using `~/.siwah/provenance.key` or
`SIWAH_PROVENANCE_KEY`; `verify` checks it and exits 1 on mismatch. This is
local tamper-evidence, not a publisher public-key signature. See
[Security](SECURITY.md).

## `notifications`

```text
siwah notifications list [--limit N] [--unread] [--json]
siwah notifications read [IDS...]
siwah notifications clear [--yes]
```

Lists, marks read, and clears durable notifications in
`~/.siwah/notifications.jsonl` for evolution promotions, rejections, canary
thresholds, rollbacks, and budget blocks. Notification payloads are redacted
and capped at 500 entries. See [Evolution](EVOLUTION.md).

## `cron`

```text
siwah cron add --schedule "0 9 * * *" --cwd PATH --prompt TEXT [OPTIONS]
siwah cron list [--json]
siwah cron run ID [--json]
siwah cron enable ID
siwah cron disable ID
siwah cron remove ID
```

Cron jobs are local only. Siwah stores them in
`~/.siwah/harness/cron.json` (mode 600) and never delivers results to Slack,
email, or another platform. Schedules use five numeric fields
(`minute hour day-of-month month day-of-week`) in the machine's local timezone.
`*/n`, `a-b`, `a-b/n`, and comma lists are supported; names such as `MON` are
not.

```bash
siwah cron add \
  --schedule "0 9 * * 1-5" \
  --cwd ~/repo \
  --prompt "Triage failed tests and report the smallest fix" \
  --allow bash \
  --max-allowance 0.5 \
  --timeout-s 900
```

| Option | Meaning |
|---|---|
| `--schedule`, `-s` | Five-field cron expression. Required. |
| `--cwd` | Explicit workspace. Required; the job fails if it disappears. |
| `--prompt`, `-p` | Prompt sent to a fresh session on each run. Required. |
| `--id` | Stable id; default is a short slug plus a random suffix. |
| `--model` | `provider/model-id` override; defaults to `[roles].main`. |
| `--max-steps` | Model-step limit for one run. |
| `--max-allowance` | Allowance cap for one run. |
| `--timeout-s` | Wall-clock timeout for one run. |
| `--allow` | Grant `bash`, `write`, or `network`; repeatable. |
| `--disabled` | Store the job without enabling it. |

Jobs are read-only by default. `--allow bash` permits shell commands,
`--allow write` permits workspace edits, and `--allow network` permits web and
MCP calls. An explicit deny rule in `[permissions]` still applies. Avoid
putting credentials in the prompt or schedule file.

Automatic execution is opt-in and requires both `[cron] enabled = true` in
`config.toml` and a running daemon (`siwah serve`, or the daemon started by the
TUI). `cron run` works manually even when automatic runs are disabled. The
daemon starts one job at a time and also enforces
`[cron].max_daily_allowance`. Missed runs are skipped by default
(`catch_up = false`) instead of starting a cost spike after downtime.

Each run creates a normal session titled `cron <id>: ...`, so use `siwah trace`
or the TUI history to inspect it. Subagents are disabled during a scheduled run
so the per-run allowance cap covers every model call. A run lock prevents the
daemon and a manual `cron run` from overlapping; stale locks are cleaned up
after the job timeout.

## `serve`

```text
siwah serve [--host HOST] [--port PORT]
```

Start the daemon in the foreground. The default host and port come from
`[server]` (`127.0.0.1` and an ephemeral port). If a fixed port is busy, the
daemon falls back to a free port and prints it. The actual endpoint, token, and
PID are written to `~/.siwah/runtime.json` with mode 600.

```bash
siwah serve
siwah serve --host 127.0.0.1 --port 8765
```

Use `siwah serve` for debugging. Normal use goes through the launcher and the
supervisor.

If SQLite reports a corrupt session database, the launcher displays its path
and `siwah serve` exits with code 78. Keep the database and its SQLite sidecar
files and restore a verified backup while the daemon is stopped. Preserve
session artifacts until recovery is complete. For other startup failures,
inspect `~/.siwah/logs/daemon.log`.

## `acp`

```text
siwah acp
```

Start an Agent Client Protocol v1 bridge over stdin/stdout. It supports
`initialize`, `session/new`, `session/prompt`, `session/cancel`, and
`session/update`. Text prompts only. Requests requiring interactive approval are
denied, because client permission dialogs are not implemented. See
[SDK](SDK.md#acp-bridge).

## `evolve`

```text
siwah evolve [log] [OPTIONS]
```

Run one Level 0–1 cycle, pause or resume evolution, or show the audit log. With
no `--seed` or `--live`, the command refuses to run.

| Option | Meaning |
|---|---|
| `log` | Show the latest evolution audit events instead of running a cycle. |
| `--pause` | Pause before the next cycle. |
| `--resume` | Resume cycles. |
| `--reset-cooldown` | Clear only the cooldown timestamp after a failed preflight; daily cycles and allowance remain. |
| `--seed` | Run the deterministic cold-start synthetic cycle. |
| `--live` | Probe with the real evaluation suite. Requires `SIWAH_LIVE=1`, a positive `--max-allowance`, and a model marked `training=false`. |
| `--max-allowance` | Per-probe allowance cap for `--live`. |
| `--probe-limit` | Limit tasks per live probe (minimum 1). |
| `--model` | `provider/model-id` for live reflection and probing. The model needs a privacy profile; see [Evolution](EVOLUTION.md#before-a-live-cycle). |
| `--patch-file` | Run the Level 2 gate for a unified diff. |
| `--harness-dir` | Override the editable harness directory. |
| `--weekly-allowance` | Weekly allowance budget; falls back to `SIWAH_WEEKLY_ALLOWANCE`. |
| `--limit` | Number of log events (1–500, default 50). |

Examples:

```powershell
$env:SIWAH_LIVE = "1"
siwah models probe opencode-go/<model-id>
siwah models privacy opencode-go/<model-id> --training false
siwah evolve --live --model opencode-go/<model-id> --max-allowance 0.05
```

```bash
siwah evolve --seed
siwah evolve --live --seed --probe-limit 2
siwah evolve --patch-file fix-edit-file.diff
siwah evolve --pause
siwah evolve --resume
siwah evolve --reset-cooldown
siwah evolve log
```

`--patch-file` cannot be combined with `--seed` or `--live`. `--pause` and
`--resume` are mutually exclusive. `--reset-cooldown` is a standalone recovery
action after a privacy or configuration preflight; it does not bypass the daily
cycle or allowance limits. A Level 2 patch exits 0 only when it is promoted.

Proposal output defaults to the model profile's `max_output`. Override it with
`SIWAH_EVOLVE_MAX_TOKENS`: a positive integer sets an explicit cap, while `none`
or `0` omits `max_tokens`. See [Evolution](EVOLUTION.md#proposal-output-budget).

## `rollback`

```text
siwah rollback [TAG]
```

Restore protected paths from a healthy tag, or restore the harness when the tag
starts with `evo-`. With no tag, the latest healthy tag is used. Dirty or
conflicting rollbacks are refused rather than discarding your edits.

```bash
siwah rollback
siwah rollback kernel-healthy-<hash12>
siwah rollback evo-12
```

## `audit`

```text
siwah audit [--limit N]
```

Print the newest hash-chained audit events as JSON, one per line. `--limit`
accepts 1–500 and defaults to 20.

## `trace`

```text
siwah trace SESSION_ID [--limit N] [--json]
```

Show per-step model, latency, tokens, allowance, and tool names for a session.
`--limit` accepts 1–10000 and defaults to 200. An unknown session exits 2.

## `eval`

```text
siwah eval [OPTIONS]
```

Run an evaluation suite and print aggregate metrics.

| Option | Default | Meaning |
|---|---|---|
| `--suite` | `golden` | `golden`, `heldout`, or `traps`. |
| `--harness` | `siwah` | `siwah` or `naive`. |
| `--tier` | `t3` | `t0` structural, `t1` screen, `t2` relevant tasks, `t3` full suite. |
| `--model` | unset | Live model reference; defaults to the configured main model with `--live`. Without `--live`, the deterministic mock harness is used. |
| `--seed` | `0` | Task seed. |
| `--runs` | `1` | Runs per task (1–10). |
| `--max-steps` | `8` | Step budget per task (1–100). |
| `--limit` | unset | Limit the number of tasks. |
| `--only` | unset | Comma-separated task IDs. |
| `--baseline` | off | Also run the fixed naive baseline. Only valid with `--harness siwah`. |
| `--live` | off | Use the real provider and model; requires `SIWAH_LIVE=1` and a positive `--max-allowance`. |
| `--max-allowance` | unset | Allowance cap for a live run. |
| `--no-cache` | off | Ignore the baseline cache. |
| `--write-budget` | off | Write a calibrated `[budget]` table; requires live, non-T0 data. |
| `--json` | off | Print the report as JSON. |
| `--output` | unset | Report path. |
| `--eval-dir` | unset | Evaluation fixture root. |

```bash
siwah eval --suite golden
siwah eval --suite golden --baseline
siwah eval --suite golden --tier t0
siwah eval --suite golden --only golden-verifier-01 --baseline --no-cache
siwah eval --suite traps
SIWAH_LIVE=1 siwah eval --suite golden --live --model opencode-go/<model-id> --max-allowance 0.05
```

Without `--live`, the command runs the deterministic mock harness and prints a
notice to stderr. With `--live` and no `--model`, it uses the configured
`[roles].main` model and the configured provider credentials. The mock harness
is never used for a live run.

`--write-budget` refuses mock measurements, T0 runs, and runs stopped at the
allowance cap. Evaluation needs a source checkout or an explicit eval directory;
see [Evaluation](EVALUATION.md).

## `doctor`

```text
siwah doctor
```

Report the version, home, config, kernel manifest, budget, evolution settings,
auth file, harness, project-local counts, providers, state database, artifacts,
logs, TUI binary, Bun, and main model. Cost and reliability config warnings are
printed for unbounded interactive runs, oversized tool history, late or
uncapped context compaction, and `effort = max`. Exit 1 when a problem is
detected.

## `clean`

```text
siwah clean [OPTIONS]
```

Remove stale local artifacts under `~/.siwah`.

| Option | Default | Meaning |
|---|---|---|
| `--sessions`, `--no-sessions` | sessions on | Remove artifacts for sessions that no longer exist in `state.db`. |
| `--logs` | off | Rotate `daemon.log` when it exceeds the threshold. |
| `--dry-run` | off | Show what would be removed. |
| `--yes` | off | Do not ask for confirmation. |

Run `siwah clean --sessions --dry-run` first.

## `install-tui`

```text
siwah install-tui [--force] [--version X.Y.Z]
```

Download the matching compiled TUI binary from the GitHub release into
`~/.siwah/bin/`. The SHA256 checksum from the release is verified before the
binary is activated. The first interactive launch does this automatically when
no binary is present; set `SIWAH_TUI_AUTO_DOWNLOAD=0` to disable that.

## `skills curator`

```text
siwah skills curator [--dry-run] [--stale-after-days N] [--archive-after-days N]
                     [--pin NAME | --unpin NAME]
```

Archive stale agent-created skills by inactivity. Archive is a state, not a
delete; pinned skills are never touched. `--pin NAME` and `--unpin NAME` mark a
skill as pinned or release it. Usage metadata stays ignored in the harness
repository.

## `update`

```text
siwah update [OPTIONS]
```

Check the latest release for a newer version, or apply it. An editable source
checkout reads git tags; a uv tool install reads the PyPI JSON API and falls
back to `git ls-remote` for notifications. When no version tags exist, the
upstream branch version is used as a fallback.

| Option | Meaning |
|---|---|
| `--apply` | Fast-forward a checkout, or upgrade a uv tool install with uv. |
| `--refresh` | Ignore the one-hour check cache. |
| `--json` | Print JSON. |

For a checkout, `--apply` fast-forwards the source, reinstalls dependencies, and
rebuilds the TUI. A dirty checkout is refused. For `uv tool install siwah`,
`--apply` runs `uv tool upgrade siwah` and refreshes the downloaded TUI binary;
on Windows the TUI update is staged as `siwah-tui[.exe].next`. If uv reports a
locked environment, close the TUI and daemon, then run `uv tool upgrade siwah`
and `siwah install-tui`.

## `uninstall`

```text
siwah uninstall [--purge | --keep-data] [--keep-tui] [--keep-source] [--yes] [--dry-run]
```

Close any running siwah TUI first. Remove the downloaded TUI and optionally all
local data. The command stops the local daemon first. It does not delete the
running package command itself;
instead it prints the final `uv tool uninstall siwah` or `pipx uninstall siwah`
command to run after the process exits. The standalone uninstaller below
removes both the package and data in one step.

| Option | Meaning |
|---|---|
| `--keep-data` | Keep `~/.siwah` (default when `--yes` is used without a data flag). |
| `--purge` | Delete all of `~/.siwah`, including sessions, memory, credentials, and `~/.siwah/src`. |
| `--keep-source` | With `--purge`, preserve the `~/.siwah/src` checkout. |
| `--keep-tui` | Keep the TUI binary. |
| `--yes`, `-y` | Do not prompt. `--purge` requires this in a non-interactive shell. |
| `--dry-run` | Print the plan without changing files. |

`--purge` asks for confirmation interactively. It never removes uv, Bun, Python,
or shared PATH entries. If the package is not managed by uv or pipx, the command
still cleans local data and prints how to remove the package with the original
installer. A standalone uninstaller is available for broken installations:

```text
# Windows PowerShell
irm https://raw.githubusercontent.com/zidanmubarak/siwah/main/scripts/install/uninstall.ps1 | iex

# macOS/Linux
curl -fsSL https://raw.githubusercontent.com/zidanmubarak/siwah/main/scripts/install/uninstall.sh | sh
```

Set `SIWAH_KEEP_DATA=1` to preserve `~/.siwah`. The standalone uninstaller
removes data by default.

## `openapi`

```text
siwah openapi
```

Print the OpenAPI 3.1 schema used to generate TypeScript types. Redirect it to a
file when you need an SDK contract snapshot.

## `auth`

```text
siwah auth login [PROVIDER] [--api-key] [--account CLIENT_ID]
siwah auth status
siwah auth logout PROVIDER [--account CLIENT_ID]
```

- `siwah auth login chatgpt` opens ChatGPT in a browser. Eligible requests
  use the authorized ChatGPT plan or credit balance. Run this on the same
  machine as the browser so the loopback callback can reach Siwah.
  Use `--account CLIENT_ID` to reconnect a saved account; `auth status` lists it.
- `siwah auth login openrouter` opens OpenRouter in a browser. Paste the
  one-time authorization code into Siwah when prompted. Use `--api-key` to
  supply an existing OpenRouter key instead.
- `login` uses hidden input for providers that require API keys. `status`
  shows which credentials are available. `logout` removes the stored
  credential or signs out of ChatGPT.

## `models`

```text
siwah models list [--provider NAME]
siwah models probe [MODEL_REF] [--provider NAME] [--model ID]
siwah models privacy MODEL_REF --training false|true|unknown [--retention-days N]
```

- `list` reads the live catalog. Without `--provider`, all configured providers
  are queried. Providers without credentials are reported and skipped. The
  `training` column shows the privacy assertion stored in the model profile
  (`false`, `true`, or `?` when unmarked).
- `probe` writes a capability profile under
  `~/.siwah/harness/profiles/<provider>__<model>/` and reports
  `training=unmarked` when the provider catalog has no privacy metadata.
- `privacy` records a human assertion in an existing profile. Live evolution
  requires `--training false`; only set it when the provider contract confirms
  that the model does not train on the data. Re-probing preserves an existing
  privacy assertion.

## `skills`

```text
siwah skills add SOURCE [--skill NAME ... | --all] [--ref REF] [--path SUBDIR]
                         [--global] [--list] [--dry-run] [--yes] [--force]
siwah skills list [--verbose] [--json]
siwah skills search [QUERY] [--catalog URL_OR_PATH] [--json]
siwah skills install NAME [--catalog URL_OR_PATH] [--ref REF] [--global] [--yes] [--force]
siwah skills info NAME [--global] [--json]
siwah skills verify [NAME] [--global] [--json]
siwah skills update [NAME | --all] [--check] [--force] [--global]
siwah skills remove NAME [--yes] [--force] [--global]
siwah skills view NAME
siwah skills curator [--dry-run] [--stale-after-days N] [--archive-after-days N]
                     [--pin NAME | --unpin NAME]
```

Skills can include `scripts/`, `references/`, and `templates/` support files,
loaded on demand with `skill_view name=... file_path=...`. `skill_manage` also
supports `write_file`, `remove_file`, `list_files`, and `lint`. The installer
only copies files; it never runs a skill script.

### `skills add`

Install one or more third-party skills from GitHub (`owner/repo`), a Git URL, or
a local directory. The default target is `<workspace>/.siwah/skills/<name>/`;
`--global` targets `~/.siwah/harness/skills/<name>/`.

| Option | Meaning |
|---|---|
| `--skill NAME` | Install one folder by name. Repeat for several skills. |
| `--all` | Install every discovered skill. Exclusive with `--skill`. |
| `--ref REF` | Branch, tag, or commit. The resolved commit is recorded. |
| `--path SUBDIR` | Limit discovery to a repository subdirectory. |
| `--global` | Install into the user harness instead of the project. |
| `--list` | Fetch and list candidates without installing. |
| `--dry-run` | Fetch and validate without writing anything. |
| `--yes` | Skip confirmation for automation. |
| `--force` | Replace an existing skill, including an unmanaged directory. |

If the source contains one skill and no selector is given, siwah asks for
confirmation. If it contains several, pass `--skill` or `--all`; otherwise the
command lists them and exits with code 2. A successful install writes the skill
directory and `.siwah/skills.lock.json` (or the global lockfile).

Git access uses the local `git` executable and your existing credential helper.
Siwah does not call the GitHub API. Symlinks, submodules, path traversal, and
secret-like file content are rejected. See [Skills](SKILLS.md) for the full
security model.

### `skills list`, `info`, and `verify`

`list` prints the name, state, and description of project, plugin, and global
skills. `--verbose` adds scope and lock status; `--json` emits the same data for
CI. Under `SIWAH_SKILLS_POLICY=locked`, `list --verbose` marks unverified
project skills as `unverified` instead of silently omitting them.

`info NAME` prints the recorded source, commit, digest, license, install time,
and verification result for a managed skill, or the path of an unmanaged skill.
`verify [NAME]` compares the lockfile with the installed files and exits 1 for a
modified, missing, or invalid result. `--json` is intended for CI.

### `skills update` and `remove`

`update NAME` re-fetches the recorded source and installs new content only when
the directory still matches the lockfile. Local edits require `--force`.
`--check` writes nothing and exits 1 when a commit or file digest changed.
`--all` updates every managed skill.

`remove NAME` deletes a managed directory and its lockfile entry. An unmanaged
directory requires `--force`. Without `--yes`, an interactive terminal is asked
for confirmation; a non-interactive run exits 2.

### Exit codes

| Code | Meaning |
|---|---|
| `0` | Success, no change, or a declined confirmation. |
| `1` | Skill not found, verification mismatch, or `update --check` found an update. |
| `2` | Source, validation, Git, confirmation, or conflict error. |

`view` prints the full Markdown body. `curator` archives stale agent-created
skills by inactivity; archive is a state, not a delete, and pinned skills are
exempt. The daemon also runs the deterministic curator at most once per day
after a session; set `SIWAH_CURATOR=0` to disable it.

## `memory`

```text
siwah memory show [--cwd PATH]
siwah memory lessons [--query TEXT] [--cwd PATH]
siwah memory review [--dedupe] [--cwd PATH]
siwah memory profile [--set key=value ...]
```

Print user, project, and quick memory with their file paths. `--cwd` selects the
workspace used to resolve project memory. `lessons` prints or searches the
private experience store under `~/.siwah/memory/lessons.md` and the current
project's `.siwah/lessons.md`. `review` reports exact duplicates and same-key
conflicts; `--dedupe` removes exact duplicates only. `profile` shows or updates
the local user model (language, stack, testing, preferences, risk tolerance).

## `mcp`

```text
siwah mcp path
siwah mcp list [--tools]
siwah mcp add NAME (--command CMD | --url URL) [OPTIONS]
siwah mcp auth NAME [--device] [--no-browser]
siwah mcp logout NAME
siwah mcp remove NAME
siwah mcp show NAME
siwah mcp status [SERVER]
siwah mcp tools [SERVER]
siwah mcp test SERVER
```

`add` options:

| Option | Meaning |
|---|---|
| `--command` | stdio command line, for example `"npx -y server"`. |
| `--arg` | Extra stdio argument; repeatable. |
| `--url` | Streamable HTTP endpoint. |
| `--header` | HTTP header `Name=Value`; repeatable. Only with `--url`. |
| `--bearer-token-env-var` | Environment variable holding an HTTPS bearer token. Only the variable name is stored. |
| `--auth` | HTTP auth mode: `none` or `oauth`. |
| `--scope` | OAuth scope; repeatable. Only with `--url --auth oauth`. |
| `--client-id` | Pre-registered OAuth client id. |
| `--client-secret-env` | Environment variable holding the OAuth client secret. |
| `--env` | stdio environment `Name=Value`; repeatable. |
| `--cwd` | stdio working directory. |
| `--timeout` | Request timeout in seconds (default 30). |
| `--description` | Short server description. |
| `--transport` | `stdio` or `http`; must match the command or URL. |
| `--force` | Replace an existing server. |

`--arg`, `--env`, and `--cwd` are only valid with `--command`. `--header` is only
valid with `--url`. `--auth oauth` cannot be combined with a static
`Authorization` header. `--bearer-token-env-var` requires an HTTPS URL and cannot
be combined with OAuth or an explicit `Authorization` header. `show` redacts
header and environment values. `list`
shows `auth` and `oauth` status (`missing`, `authenticated`, `refreshable`,
`expired`, or `invalid`). `status` prints connected/error, tool count, latency,
and OAuth status. `list --tools`, `tools`, and `test` exit 1 when a server fails
to connect.

For a hosted server that accepts a bearer token, pass the environment variable
name. For example, set `GITHUB_PAT_TOKEN` to your GitHub personal access token
in the environment where Siwah is started.

```bash
siwah mcp add github --url https://api.githubcopilot.com/mcp/ --bearer-token-env-var GITHUB_PAT_TOKEN
siwah mcp test github
```

Relaunch Siwah to pick up a new token or configuration. GitHub documents this
endpoint in its [remote setup guide](https://github.com/github/github-mcp-server/blob/main/docs/installation-guides/install-codex.md).

For OAuth, `add` stores metadata only; the login is a separate explicit step:

```bash
siwah mcp add context7 \
  --url https://mcp.context7.com/mcp/oauth \
  --auth oauth --scope profile --scope email
siwah mcp auth context7                  # browser + loopback callback
siwah mcp auth context7 --device         # headless/SSH
siwah mcp auth context7 --no-browser     # print the URL yourself
siwah mcp logout context7
```

`auth` performs generic protected-resource/authorization-server discovery,
dynamic client registration when supported, PKCE, token exchange, and refresh.
Tokens live in `~/.siwah/mcp-auth/<server>.json` mode 600, not in `mcp.json`.
Use `--client-id`/`--client-secret-env` for a server that does not support
dynamic registration.

Agents can also read MCP resources and prompt templates through the
`mcp_resources` tool (`list`, `read`) and the `mcp_prompts` tool (`list`,
`get`). Resource and prompt lists are cached per daemon; `read` and `get`
require the normal network permission and their content is untrusted data.

## `plugin`

```text
siwah plugin install PATH_OR_ZIP_OR_URL [--force] [--index URL_OR_PATH] [--checksum SHA256]
siwah plugin update NAME
siwah plugin list
siwah plugin info NAME
siwah plugin search [QUERY] [--index URL_OR_PATH] [--json]
siwah plugin enable NAME
siwah plugin disable NAME
siwah plugin remove NAME [--yes]
```

Plugins are declarative bundles of skills, commands, subagents, hooks, and MCP
servers. They are copied to `~/.siwah/plugins/<name>/`; no Python code is
imported. `install` accepts a directory, zip file, `github:owner/repo[@branch]`,
HTTP(S) URL, or a name from a plugin catalog (`--index` or
`SIWAH_PLUGIN_INDEX`), records the source and SHA-256 checksum, prints a
capability summary, and converts Claude Code plugin bundles. `update` reinstalls
from the recorded source. `list` shows enabled/disabled/invalid status, `info`
shows component counts, and `remove` asks for confirmation unless `--yes` is
passed. Loaders read plugins at session start, so start a new session after
changing one. See [Plugins](PLUGINS.md).

## `kernel`

```text
siwah kernel verify
siwah kernel manifest [--write]
```

- `verify` checks the committed SHA-256 manifest. Exit 0 when it matches, 1 on a
  mismatch, and 2 when no manifest is present.
- `manifest` prints the manifest path and status. `--write` regenerates it and
  is a human-only operation. Do not run it as part of a normal agent task.

## Hidden command

`siwah supervise` is hidden and launcher-managed. It verifies the kernel
manifest, starts the daemon with a one-boot token and challenge nonce, checks the
HMAC proof on `/v1/health`, and rolls back protected paths after two consecutive
failed boots. Use `siwah` rather than calling it directly.

## Exit codes

| Code | Meaning |
|---|---|
| `0` | Success. For `eval`, every selected task passed and validation was clean. |
| `1` | Operation failed: run error, eval failure, update failure, doctor problem, TUI launch failure, or an explicit negative result. |
| `2` | Usage, configuration, or validation error; also used for an unknown session and missing prerequisites. |
| `130` | Interrupted (Ctrl+C / `KeyboardInterrupt`). |

For `--ultra`, exit 1 means no attempt was promoted. For a Level 2
`--patch-file`, exit 1 means the patch was rejected. For `siwah update --apply`,
exit 1 means the update could not be applied.

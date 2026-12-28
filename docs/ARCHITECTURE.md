# Architecture

siwah is split so that the daemon owns sessions, tools, provider calls,
permissions, checkpoints, and accounting while clients talk to it over local
HTTP + SSE.

## Process model

```text
siwah (launcher)
  │
  ├─ supervisor                         [protected]
  │    ├─ verifies the kernel manifest
  │    ├─ starts the daemon with a one-boot token and challenge nonce
  │    ├─ verifies the HMAC proof on /v1/health
  │    └─ rolls back protected paths after two failed boots
  │
  └─ siwah daemon (FastAPI, loopback HTTP + SSE)
       ├─ session and run ownership
       ├─ tools, permissions, provider calls, accounting
       └─ checkpoints, verifier, memory, skills, MCP, jobs
            ▲
            │ HTTP + SSE, local bearer token
            │
       ┌────┴──────────────┬───────────────┬──────────────┐
       │                   │               │              │
   siwah-tui         siwah run        ACP bridge     editor clients
  (OpenTUI/Solid)     (headless)       (stdio)
```

The launcher starts `siwah supervise` when no healthy daemon is running. The
supervisor starts `siwah serve`, waits for a healthy endpoint, and then launches
the TUI as a client. The TUI never calls a provider directly.

The daemon binds `127.0.0.1` on an ephemeral port by default. It writes the
actual host, port, token, and PID to `~/.siwah/runtime.json` (mode 600). If a
fixed port is busy, it falls back to a free port and retries a bind race up to
three times.

## Layers and trust boundaries

| Layer | Contents | Who may change it |
|---|---|---|
| **Kernel** | `src/siwah/kernel/`, `src/siwah/permissions/`, `src/siwah/auth.py`, `src/siwah/config.py`, `src/siwah/paths.py`, `src/siwah/process.py`, `src/siwah/redaction.py`, `src/siwah/sandbox.py`, `src/siwah/taint.py` (see `src/siwah/kernel/boundary.py`), and `kernel.manifest.json` | Humans only; protected from agent writes |
| **Core** | The rest of `src/siwah/` | The agent and the user, through normal editing |
| **Harness data** | `~/.siwah/harness/` (a git repository) | The agent and the user, through direct editing |

The trust rule is simple: an agent that can edit its permission checks, secret
handling, or rollback mechanism has no guarantee. The kernel therefore owns the
path guard, boundary inventory, manifest, audit chain, snapshot/rollback, and
supervisor. Protected paths are denied to agent writes while ordinary source and
harness data remain editable.

These are application-level controls, not an OS sandbox. A deliberately
malicious shell command can still escape the workspace unless the opt-in command
sandbox is enabled.

Prompt and instruction trust is part of the same boundary. Workspace
instruction files are loaded only from the workspace root (plus the user harness
file and `<workspace>/.siwah/AGENTS.md`) and are framed as subordinate project
guidance, not authoritative instructions. Project `.siwah/SYSTEM.md`,
`.siwah/APPEND_SYSTEM.md`, and `.siwah/RULES.md` are ignored unless the operator
sets `SIWAH_TRUST_PROJECT_PROMPT=1` for the launch; `@import` expansion is
confined to the workspace or harness root. Repository content, web pages, MCP
descriptions, and tool results remain untrusted data.

## Repository layout

```text
siwah/
├─ pyproject.toml
├─ src/siwah/
│  ├─ kernel/        protected guard, boundary, manifest, audit, snapshot,
│  │                 supervisor
│  ├─ core/          agent loop, sessions, checkpoints, context, compaction,
│  │                 working memory, verifier, plan mode, subagents,
│  │                 orchestration, task runtime, Buddy companion settings,
│  │                 workflows, worktrees, trajectories
│  ├─ providers/     OpenAI-compatible adapter, streaming, accounting,
│  │                 profiles, repair, fixtures
│  ├─ tools/         read/edit/search/bash/todo/web, file state, memory, skills,
│  │                 recall, repo map, tool output, task, jobs, MCP, syntax
│  ├─ repo/          file index, tree-sitter symbols, repo map, git, LSP
│  ├─ permissions/   path guard and permission rules
│  ├─ server/        FastAPI app, route modules, dependency wiring, schemas,
│  │                 SSE bus, runtime
│  ├─ harness/       bootstrap, prompt composition, memory, skills,
│  │                 skill source install and provenance lockfile
│  ├─ mcp/           stdio and HTTP JSON-RPC, generic OAuth 2.1
│  ├─ cli/           Typer command modules and plain/JSON renderers
│  ├─ sandbox.py     Docker/bubblewrap command sandbox
│  ├─ acp.py         Agent Client Protocol stdio bridge
│  ├─ hooks.py       local hook runner
│  ├─ jobs.py        process-local background jobs
│  ├─ commands.py    custom slash-command loader
│  └─ plugins.py     declarative plugin bundle loader
├─ ui/tui/           OpenTUI + Solid interface and generated API types
└─ tests/
```

## Agent loop

The loop is deliberately boring and observable:

1. Build a stable context prefix from a deterministic sectioned prompt bundle:
   system prompt sections, tool definitions, skill index, project memory,
   instruction files, and pinned user rules.
2. Append the user message and any queued or steering input.
3. Call the role's model with streaming.
4. Normalize deltas, persist messages and tool calls, and emit SSE events.
5. Execute tools through the permission layer.
6. Feed compact, structured results back into context.
7. Stop on a final answer, an explicit budget stop, cancellation, a stall, or a
   hard error.

The stable prefix is deterministic and append-only during a session, which lets
provider-side prompt caching work. Large tool output is offloaded to a file and
replaced by a handle. Context pruning and structured compaction keep long
sessions within the model window.

Operational reminders (completion, stall, exploration, restored working
memory/todos, verifier nudges, context thresholds, reactive compaction) are
appended as ephemeral in-memory system notices for the next request and recorded
in the trajectory as redacted `runtime_notice` events; they are not stored as
durable system messages. Deterministic working memory is persisted in session
metadata and restored at the start of the next run.

Compaction validates fast-model output against the canonical nine sections
(Goal, User constraints, Decisions, Files touched, Todos, Verification, Open
errors, Current state, Next step), fills missing or unstructured sections from a
deterministic fallback built from working memory, todos, verification state, and
the transcript, and merges prior summary sections into the canonical sections so
repeated compactions do not nest headings or duplicate the transcript summary;
legacy free-text prior context stays under one `## Previous context` block.
Summaries are trimmed to `summary_max_chars` by dropping oldest lines from
Decisions, Open errors, and Files touched first while retaining every section
heading. Automatic and manual compaction share one helper; automatic compaction
stops retrying when token state fails to improve twice or failures repeat, and a
clear provider context-length error triggers one reactive compaction and retry.
The `context.compact` event records `source` (`model` or `fallback`) and
`missing_sections`. The loop records non-sensitive prompt observability metadata
(prompt hash, section names/sources/sizes/token estimates, tool names/tokens)
in session metadata for `/context` breakdown, without storing raw prompt text in
that metadata.

One session has at most one active run. Prompts submitted during an active run
become steering corrections; legacy queued prompts are still drained for
compatibility when present. Cancellation is cooperative: the daemon stops
scheduling steps, cancels the provider stream, emits `run.end`, and leaves the
session resumable.

## Tool contracts and file state

Tool calls are validated centrally against each tool's declared JSON schema
before execution; invalid arguments return a structured `invalid_arguments`
failure naming field paths and never crash the loop. Tool classes declare
capability metadata: `concurrency_safe` marks inspection tools that may run in a
parallel batch, and `plan_mode` marks tools available in read-only plan mode.
Plan mode uses the capability metadata instead of a hardcoded tool list.

Durable file state lives in session metadata under `file_states` (bounded to
200 entries; canonical path, SHA-256, size, mtime, read range, full-read and
content-visibility flags, source, and remote marker only, never file contents)
and is hydrated at run start and persisted after tool batches and at run end.
Existing files must be read before editing or overwriting: a missing state or
mismatched hash fails with a read-before-edit or stale error. Partial reads
allow targeted `search_replace` or `unified_diff` edits, but a whole-file
overwrite (`write_file` on an existing file or `edit_file` with
`format="whole_file"`/content) requires a fresh full read. Re-reading an
unchanged visible file/range returns a short unchanged-file stub. Pruning or
compaction hides read results; hidden states keep their hash for stale-edit
protection but lose visibility and full-read status until re-read. Notebook
reads are always partial and targeted notebook edits preserve the prior
full-read flag. ACP-backed reads/writes use the client-visible digest and a
remote marker; see known gaps for remote limitations.

## Multi-agent orchestration

Subagents, the team board, background work, and workflows share one lifecycle
built on ordinary child sessions and the normal permission policy:

1. **Launch.** The lead session starts a child through `task` or a `team`
   `spawn`. Launch authorization matches the child's effective tools (`read`,
   `bash`, or `write`). Read-only tasks can run together in a `tasks` batch;
   batch tasks beyond `[subagents].max_concurrency` wait in FIFO order,
   announce themselves with `subagent.queued`, and appear as `pending` agent
   tasks until a slot frees and `subagent.start` fires. `team` spawn is
   available from the lead session only.
2. **Child session.** Each child is a session row with `parent_session_id`,
   `subagent`, and `depth = 1`, its own tool allowlist, checkpoints and nested
   subagents disabled, `[subagents]` step and allowance limits, and the
   parent's task budget. Children cannot launch further children.
3. **Shared controls.** Child tool calls go through the same path guard,
   permission policy, secret handling, and sandbox as the parent. Child
   permission and question events are forwarded to the parent stream with
   `subagent`, `session_id`, and optional `task_call_id` attribution; linked
   `task` calls drive the TUI activity cards and full transcript viewer.
4. **Completion.** A finished child emits `subagent.end` with a report bounded
   to 32,000 characters (`text_truncated` when cut). Foreground results return
   as the `task` result. Background subagents, team teammates, and shell jobs
   deliver one `BackgroundResult` to the parent: the daemon records a delimited,
   untrusted system message, publishes `background.result`, and starts a
   continuation when the parent is idle.
5. **Team coordination.** `team` keeps a shared JSON board per root session
   under `~/.siwah/harness/teams/` with tasks, members, and messages. Board
   writes authorize as `write`, and read-modify-write is serialized with a
   cross-process file lock.
6. **Batch workflows.** `siwah workflow` runs declarative DAG steps in
   dependency layers with per-step `read_only` or `worktree` isolation, roles,
   and limits. It is a CLI batch runner over the same `AgentLoop` and session
   store, not a second runtime.
7. **Structured plans.** `task` with a structured `plan` validates 1–32 tasks
   before dispatch. Each task supplies an id, title, description, objective,
   prompt, completion criteria, in-scope and out-of-scope paths, context, agent
   type, dependencies, and report format, plus optional isolation (`shared` or
   `worktree`), `permission_mode` (`read`, `write`, or `bash`), a narrower
   `allowed_tools` subset, and `context_mode` (`fresh` or `fork`). Plan launch
   authorizes as the highest capability required by any task.
8. **Scheduling.** `TaskCoordinator` runs a plan with bounded concurrency
   (`[subagents].max_concurrency`, default 3, range 1–16). Dependencies are
   satisfied only by completed tasks; a failed or cancelled dependency cancels
   its dependents while unrelated siblings continue. Tasks with overlapping
   write scopes are serialized through conflict predecessors. Dependency
   reports fed into a dependent child's prompt are bounded (4,000 characters
   per dependency, 12,000 total). Worktree-isolated tasks create a session
   worktree named `task-<id>`.
9. **Forked context.** `context_mode = "fork"` seeds a child session with a
   filtered copy of the parent transcript (at most 40 messages and 16,000
   characters, dropping system messages, reasoning, attachments, raw tool
   arguments, and orphaned or incomplete tool pairs, and truncating long
   entries and tool results). Forked history is context data, not system
   instruction; `fresh` remains the default.
10. **Task runtime.** The daemon records task rows in the `tasks` SQLite table
    (capped at 200 per session) and owns their lifecycle: `pending`,
    `running`, and terminal `completed`, `failed`, or `cancelled`. It publishes
    `task.created`, `task.started`, `task.progress`, `task.output`,
    `task.permission_required`, `task.completed`, `task.failed`, and
    `task.cancelled` on the parent session's SSE stream. Shell output is stored
    under `~/.siwah/task-outputs/` up to 2,000,000 bytes per task with a
    4,000-character preview and output events throttled to at most one every
    0.25 seconds; agent task output resolves to the child session's latest
    assistant message. Output can be paged through the daemon API up to
    1,000,000 characters per request. Background agent tasks and shell tasks
    can be cancelled, and cancellation is reported only after the daemon
    confirms a terminal state.

Built-in subagents are `explore`, `plan`, `review`, and `verification`
(read-only; `verification` also has `verify` and `bash` under the normal
permission and sandbox policy), plus `general` for implementation. Custom
subagents load from `~/.siwah/harness/subagents/`, project
`.siwah/subagents/`, and plugins; project entries override global entries with
the same name.

## Buddy companion (optional)

Buddy is a daemon-owned, read-only companion, disabled by default. It is not a
second runtime or an autonomous agent:

- Settings come from `[buddy]` and optional `[roles].buddy` in the harness
  config, loaded without rewriting the file (`enabled`, `visible`,
  `notifications`, `muted`, `notification_frequency`, `style`, and `role`).
- `POST /v1/sessions/{id}/buddy` builds a bounded prompt from workspace and
  session identity, recent conversation excerpts, optional selected context,
  bounded history, and the question, then calls the existing provider router
  with no tools and a read-only contract.
- It does not persist turns, create sessions, mutate messages, inspect files,
  or request permissions. Provider and configuration errors are redacted and
  reported without leaking secrets.
- The TUI renders Buddy as a static pixel hornbill (never animated), offers
  `Alt+H` to copy a delimited advice brief into the composer (never sends or
  applies it), and emits optional local notifications only when enabled,
  unmuted, and the user is not typing or inside a dialog.

## Provider layer

Providers are configuration, not code. The implemented adapter families are
`openai_chat`, `openai_responses`, `anthropic_messages`, `gemini`, and
`vertex_gemini`; unknown families are rejected at startup. The adapter
normalizes content, reasoning, tool calls, usage, errors, and finish events into
one internal schema, so the loop does not branch on the provider.

Design rules:

- **Config, not constants.** Model IDs, prices, limits, and endpoints come from
  config or the models endpoint. Source code never embeds a model catalog.
- **Allowance accounting.** For OpenCode Go, siwah accounts with
  `usage.opencode.allowance`, not `usage.cost` (which is zero inside the plan).
  `cost_field` makes the field configurable per provider.
- **Profiles are measured.** `siwah models probe` writes the capability profile.
  A profile is evidence from the endpoint and a probe, not a guess.
- **Retry and repair.** Backoff honors `Retry-After`, fallback roles handle
  retryable failures, and the adapter repairs truncated JSON, partial tool
  arguments, and text-embedded tool calls where possible.
- **Secrets stay local.** Keys are resolved from the environment or
  `~/.siwah/auth.json` and are never written to logs or trajectories.

## Storage

| Path | Contents |
|---|---|
| `~/.siwah/state.db` | SQLite sessions, messages, tool calls, tasks, traces, usage |
| `~/.siwah/trajectories/<project>/<session-id>.jsonl` | JSONL trajectory sidecars grouped by workspace project |
| `~/.siwah/checkpoints/<session-id>/` | Shadow git snapshots per session |
| `~/.siwah/tool_outputs/<session>/` | Offloaded tool output |
| `~/.siwah/task-outputs/` | Bounded shell task output files |
| `~/.siwah/harness/` | Git-backed editable harness |
| `~/.siwah/audit.jsonl` | Hash-chained audit events |
| `~/.siwah/runtime.json` | Current daemon endpoint and token |
| `~/.siwah/logs/daemon.log` | Daemon and supervisor logs |

Sessions are global, but the TUI lists the current project by default. The
project is inferred from the session working directory. Trajectory sidecars
live under a deterministic, filesystem-safe project folder derived from the
resolved workspace root (with a short path hash); sessions opened in
subdirectories or worktrees of a repository share that repository's project
folder. Legacy flat `~/.siwah/trajectories/<session-id>.jsonl` files are moved
into their project folder when the state store opens, and maintenance scans
nested trajectory folders for orphaned files. Session metadata also stores
bounded file-state hashes (no file contents), redacted working memory, prompt
observability metadata, pinned prompts, and todos.

## Server and protocol

The daemon exposes a versioned local HTTP + SSE API. The full contract is in
[PROTOCOL.md](PROTOCOL.md). Key properties:

- local bearer token created per daemon start;
- `GET /v1/meta` handshake with protocol version and capabilities;
- one active run per session, cooperative abort;
- SSE events with monotonic per-session sequence numbers and replay;
- Pydantic v2 schemas as the source of truth;
- generated TypeScript types committed under `ui/tui/src/api/schema.d.ts`;
- CI regenerates the OpenAPI document and types and fails on drift.

The protocol version is independent of the application version. At 1.8.0 the
protocol is `0.1`; changes within that minor are additive. Omission of the
`X-Siwah-Protocol` header is supported for local clients; an incompatible
supplied header returns `409`.

## Permissions and the path guard

A tool request is checked in this order:

1. The path guard resolves and confines any path. Reads and writes must stay
   inside the workspace or `~/.siwah/harness/`; protected and secret-like paths
   are denied.
2. Catastrophic shell commands are denied, even in `yolo`.
3. Configured permission rules are evaluated from last to first. A matching
   rule returns `allow`, `ask`, or `deny`.
4. Session approvals are applied.
5. The mode default applies: reads are allowed; writes are allowed in
   `auto-edit` and `yolo`; shell and network are allowed only in `yolo`.

The guard is an application-level control inside the tool layer. It is not a
kernel sandbox and does not constrain a shell command that intentionally writes
elsewhere. See [Security](SECURITY.md).

The tool layer also authorizes team mutations as write requests and serializes
team board read-modify-write with a cross-process file lock; MCP discovery
actions that contact a server require network permission first. Task plans
authorize as the highest capability (`read`, `bash`, or `write`) required by
any task in the plan; child tool calls still pass through their own permission
checks, and forwarded child permission or question requests resolve only
through the parent session. Buddy has no tools and cannot request permission.
When a command sandbox is configured, `execute_code` refuses to run and
background commands fail closed rather than falling back to the host.

## Kernel, supervisor, and rollback

The kernel owns:

- the protected path inventory and path guard;
- the SHA-256 kernel manifest (CRLF/LF stable);
- the hash-chained audit log;
- snapshot and rollback primitives;
- the supervisor.

A healthy boot creates an annotated `kernel-healthy-<hash12>` tag signed with an
HMAC key at `~/.siwah/supervisor.key`. Unsigned or forged tags are ignored.
Rollback checks out only the protected paths and leaves the rest of the
workspace untouched.

The supervisor passes a one-boot token and challenge nonce to the daemon and
verifies an HMAC proof on `/v1/health`. `runtime.json` never contains the nonce.
After two consecutive failed boots, the supervisor rolls back protected paths
and stops the failed daemon so a stale process cannot hold the port.

`siwah kernel manifest --write` is a human-only operation. It is not available to
the agent and should only run after a deliberate, reviewed change to protected
code.

## TUI

The TUI is a TypeScript client built with OpenTUI and Solid. It can run as a
compiled binary or from Bun source with `--conditions=browser`. It consumes only
the generated API client and does not hand-write HTTP calls.

The default `next` document layout centers a bounded shell (content width up to
132 columns, dock up to 136) and offers `/tasks` for the daemon activity
inspector (task list and detail, paged output, child transcripts, and confirmed
cancellation) and `/buddy` for the optional read-only companion dialog. Both
rely only on the daemon API; local dialog state is cleared across session and
snapshot boundaries.

The launcher searches for the binary in this order:

1. `SIWAH_TUI_BINARY`;
2. `$SIWAH_HOME/bin/siwah-tui[.exe]`;
3. `~/.siwah/bin/siwah-tui[.exe]`;
4. the directory containing the `siwah` executable;
5. `PATH`;
6. the repository's `ui/tui/dist/`.

If no binary and no Bun source are available, `siwah` exits with a clear message.
`siwah run ... --ui plain` does not need the TUI.

## Design principles

- **Local-first.** No hosted gateway, no account service, no telemetry.
- **Config over constants.** Provider facts are data, not source code.
- **Data, not instructions.** File contents, web pages, MCP descriptions, and
  tool results are untrusted data.
- **Append-only events.** SSE deltas are not rewritten; clients tolerate
  duplicate IDs and reconnects.
- **Safe defaults.** `ask` permissions, loopback binding, no network in the
  sandbox, dirty-repository refusal for updates and worktree runs.
- **Honest limits.** Application-level guards are documented as such.

## Known architectural gaps

- Bedrock SigV4 signing and provider families beyond the five documented adapters
  are not implemented.
- The daemon speaks loopback TCP; unix sockets are not implemented.
- ACP remote file-state checks rely on the digest and content returned by the
  client backend; siwah cannot independently verify remote file existence or
  freshness, and a remote read that fills the requested limit is treated as
  partial, so whole-file remote overwrite can require a shorter complete read.
- The verification subagent's `bash` and `verify` tools run under the normal
  permission policy and configured sandbox, not a dedicated hard sandbox. Its
  tool allowlist blocks project-mutating tools and its prompt forbids project
  mutations, but a shell command could technically mutate files or repository
  state; temp-only probe scripts are a prompt rule, not an enforced sandbox.
- Declarative parallel workflows remain CLI batch workflows (`siwah workflow`);
  this architecture does not add an interactive workflow runtime or change
  workflow semantics.
- Buddy is optional, disabled by default, and stateless: it gives read-only
  advice through the main provider router without tools and does not persist
  its own turns or act on the workspace. "Hand off to main agent" only copies
  a bounded brief into the composer. Buddy notifications are client-side TUI
  notices, not daemon events, and are suppressed while disabled, muted, or the
  user is interacting.
- Task records live in the daemon database and task output files beside it;
  background shell jobs and cancellable agent tasks remain process-local and do
  not survive a daemon restart. Task plans are single-level (children cannot
  launch further children), and only background agent tasks and shell tasks
  can be cancelled. Task output is bounded to 2,000,000 bytes per task and
  previews to 4,000 characters; task records are capped at 200 per session.
  The TUI activity inspector loads up to 100 recent tasks per reload and pages
  task output up to 1,000,000 characters.
- State is not encrypted at rest. Use full-disk encryption and appropriate file
  permissions if that matters for your threat model.

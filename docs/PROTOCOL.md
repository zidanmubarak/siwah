# Daemon protocol

Status: **stable for siwah 1.8.1**. Protocol version: `0.1`.

The protocol version is independent of the application version. Within protocol
`0.1`, changes are additive: new optional fields and endpoints may appear, but
existing fields and event names are not repurposed. A client must refuse a
protocol version it does not understand.

This document is the contract for the siwah daemon and its clients. Anything not
described here is an implementation detail.

## 1. Transport

- Local only: loopback TCP on an ephemeral port, or a fixed port from `[server]`.
  Unix sockets are not implemented.
- A bearer token is created when the daemon starts. Every request must send
  `Authorization: Bearer <token>`.
- The token, host, port, and PID are written to `~/.siwah/runtime.json` with mode
  600. The supervisor's one-boot nonce is never written there.
- No CORS. No remote binding by default. Binding to a non-loopback interface is
  possible with `--host`, but there is no TLS and no user model; do not expose
  the daemon to a network you do not trust.
- Request bodies are JSON (`application/json`). Event streams are
  `text/event-stream`.
- The API version is carried in the handshake and in the path (`/v1/...`).
- Tokens, prompts, tool output, and provider keys are redacted from logs.

## 2. Handshake

`GET /v1/meta` returns:

```json
{
  "name": "siwah",
  "version": "1.8.1",
  "protocol": "0.1",
  "daemon_started_at": "2026-11-19T00:00:00Z",
  "default_effort": null,
  "config_warnings": [],
  "capabilities": {
    "sse_resume": true,
    "permission_modes": ["ask", "auto-edit", "yolo"],
    "permission_profile": "default",
    "features": [
      "sessions", "permissions", "interactive_questions", "openapi",
      "files", "fork", "shell", "auth", "providers", "skills", "memory",
      "checkpoints", "rewind", "compact", "plan", "verify", "repomap",
      "tasks", "buddy", "update"
    ]
  },
  "buddy": {
    "enabled": false,
    "visible": true,
    "notifications": false,
    "muted": false,
    "notification_frequency": "normal",
    "style": "minimal",
    "read_only": true
  }
}
```

`buddy` reports the daemon's current `[buddy]` configuration; default values are
shown above, and `read_only` is always `true`.

The TUI sends `X-Siwah-Protocol: 0.1` on HTTP and SSE requests. If a supplied
header is incompatible, the daemon returns `409` with `code=protocol_mismatch`.
Header omission remains supported for local clients.

`/v1/health` returns the daemon health state. When the daemon was started by the
supervisor and the request carries `X-Siwah-Challenge`, the response includes
`X-Siwah-Proof`, an HMAC of the challenge with the one-boot nonce.

## 3. Endpoints

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/v1/meta` | Handshake and capabilities |
| `GET` | `/v1/health` | Health and optional supervisor proof |
| `GET` | `/v1/models` | Model catalog and capability profiles |
| `GET` | `/v1/events/schema` | One example envelope per event type (`type` identifies the event, `data` shows its payload shape) |
| `GET` | `/v1/openapi.json` | OpenAPI 3.1 document (inspected by tooling and tests) |
| `POST` | `/v1/sessions` | Create a session (`cwd`, `model`, `mode`, `title`) |
| `GET` | `/v1/sessions` | List sessions |
| `GET` | `/v1/sessions/{session_id}` | Session metadata and messages |
| `PATCH` | `/v1/sessions/{session_id}` | Update model, mode, title, or effort |
| `GET` | `/v1/sessions/{session_id}/messages` | Message history |
| `GET` | `/v1/sessions/{session_id}/export` | Preview a redacted export with the `format` query parameter |
| `POST` | `/v1/sessions/{session_id}/changes/undo` | List selections, preview or apply a checkpoint-backed file or hunk undo |
| `POST` | `/v1/sessions/{session_id}/messages` | Admit a user message and start a run |
| `GET` | `/v1/sessions/{session_id}/usage` | Token, allowance, and context summary |
| `GET` | `/v1/sessions/{session_id}/context` | Estimated context breakdown by section with cache and cost |
| `GET` | `/v1/sessions/{session_id}/summary` | Deterministic branch summary with fork lineage and token estimate |
| `POST` | `/v1/sessions/{session_id}/abort` | Cancel the active run |
| `GET` | `/v1/sessions/{session_id}/tasks` | List task records (`include_terminal` default `true`, `limit` 1–200 default 100) |
| `GET` | `/v1/sessions/{session_id}/tasks/{task_id}` | Read one task record |
| `GET` | `/v1/sessions/{session_id}/tasks/{task_id}/output` | Page task output (`offset` ≥ 0, `limit` 1–1,000,000 default 200,000) |
| `POST` | `/v1/sessions/{session_id}/tasks/{task_id}/cancel` | Cancel a cancellable background task |
| `POST` | `/v1/sessions/{session_id}/buddy` | Ask the optional read-only Buddy companion |
| `GET` | `/v1/sessions/{session_id}/events` | SSE stream (`after` / `Last-Event-ID`) |
| `POST` | `/v1/sessions/{session_id}/fork` | Copy a session, optionally restore a checkpoint |
| `POST` | `/v1/sessions/{session_id}/shell` | Direct shell command; `409` when approval is needed |
| `POST` | `/v1/sessions/{session_id}/permissions/{request_id}` | Approve or deny a pending request |
| `GET` | `/v1/sessions/{session_id}/question` | Read the pending question or null |
| `POST` | `/v1/sessions/{session_id}/questions/{request_id}` | Answer or dismiss the pending question |
| `GET` | `/v1/sessions/{session_id}/checkpoints` | List checkpoints |
| `GET` | `/v1/sessions/{id}/changes` | List changes, load one patch with `file_path`, or preview a checkpoint restore |
| `GET` | `/v1/sessions/{session_id}/timing` | Latest daemon task elapsed times in milliseconds |
| `GET` | `/v1/sessions/{session_id}/team` | Team task board, members, and messages for the session's root team |
| `DELETE` | `/v1/sessions/{id}/corrections/{message_id}` | Dismiss a recovered unapplied correction |
| `POST` | `/v1/sessions/{session_id}/checkpoints` | Create a manual checkpoint |
| `POST` | `/v1/sessions/{session_id}/rewind` | Restore a checkpoint (`confirm=true` required) |
| `POST` | `/v1/sessions/{session_id}/compact` | Persist a structured context summary |
| `GET` | `/v1/sessions/{session_id}/plan` | Read `<repo>/.siwah/plan.md` |
| `GET` | `/v1/sessions/{session_id}/tool_calls/{tool_call_id}` | Reopen a tool result |
| `GET` | `/v1/files` | Workspace files for `@` completion (`session_id` or `cwd`) |
| `GET` | `/v1/commands` | Custom slash commands and bodies |
| `GET` | `/v1/harness/skills` | Skill names and descriptions |
| `GET` | `/v1/harness/skills/{name}` | Full skill body |
| `GET` | `/v1/harness/memory` | User, project, and quick memory |
| `GET` | `/v1/harness/learning` | Skill usage and lessons |
| `POST` | `/v1/harness/init` | Create project memory and an `AGENTS.md` scan |
| `POST` | `/v1/harness/note` | Append a quick note |
| `GET` | `/v1/permissions/mode` | Current daemon permission mode |
| `POST` | `/v1/permissions/mode` | Set `ask`, `auto-edit`, or `yolo` |
| `POST` | `/v1/agent/effort` | Persist the default reasoning effort |
| `GET` | `/v1/auth/status` | Credential presence and adapter family (`api`), never values |
| `POST` | `/v1/auth/login` | Store a provider key |
| `POST` | `/v1/auth/browser/{provider}` | Start ChatGPT or OpenRouter browser sign-in |
| `POST` | `/v1/auth/browser/{provider}/complete` | Finish browser sign-in |
| `GET` | `/v1/auth/chatgpt/accounts` | List saved ChatGPT accounts, never tokens |
| `POST` | `/v1/auth/chatgpt/sign-out` | Sign out a saved ChatGPT account |
| `POST` | `/v1/providers/defaults` | Add missing built-in provider presets and reload |
| `GET` | `/v1/mcp` | MCP server status |
| `POST` | `/v1/mcp/{name}/restart` | Restart one MCP server |
| `GET` | `/v1/update` | Check the latest release tag; `refresh=true` bypasses the cache |
| `POST` | `/v1/update` | Fast-forward a source checkout and rebuild the TUI |

Notes:

- `PATCH /v1/sessions/{id}` accepts `model`, `mode` (`build` or `plan`), `title`,
  and `effort` (`minimal`, `low`, `medium`, `high`, `xhigh`, `max`, or `off`).
  Session effort overrides `[agent].effort` and is forwarded as
  `reasoning_effort` when the provider supports it.
- The permission mode is daemon-wide. `yolo` is the auto-bypass mode and still
  keeps the path guard and catastrophic-command denial. The TUI shows an `AUTO`
  badge while it is active.
- Session responses include `last_event_seq`. A client that hydrates messages
  from the database should start its SSE stream after that sequence; replaying
  older deltas on top of hydrated messages duplicates text and tool cards.
- `GET /v1/models` without `provider` enumerates every configured provider.
  A provider that fails includes an `error` field instead of failing the whole
  catalog. A provider with no credential is reported as missing without a
  network request. Successful provider lists may be reused for 30 seconds.
- `GET /v1/mcp?refresh=false` reports configured servers and their last
  observed status without connecting. An enabled server that has not been
  checked is `unprobed`. The default `refresh=true` checks enabled servers
  with bounded concurrency. `POST /v1/mcp/{name}/restart` reconnects that
  server only.
- `POST /v1/providers/defaults` appends missing built-in provider presets to the
  config without replacing existing provider tables, then reloads the registry.
  It is safe to call when providers already exist.
- `/v1/update` reads the highest release tag and falls back to the version in
  `pyproject.toml` on the checkout's upstream branch only when no version tags
  exist. It caches a successful check for one hour. `POST` refuses a dirty
  checkout, performs `git merge --ff-only`, rebuilds the TUI when Bun is
  available, and returns `restart_required`. It never embeds a GitHub token and
  relies on the normal git credential helper.
- `/v1/meta` includes `default_effort` from `[agent].effort` and advisory
  `config_warnings` for settings that make long runs unreliable, such as late
  compaction. Model summaries include `efforts`, the values advertised by the
  provider. `/usage` and `/context` also report `cache_hit_percent`,
  `uncached_input_tokens`, and (for `/usage`) `avg_input_tokens`.
- Task endpoints return `TaskView` records: `id`, `type` (`agent`, `shell`, or
  `workflow`), `parent_session_id`, `child_session_id`,
  `originating_tool_call_id`, `title`, `description`, `status` (`pending`,
  `running`, `completed`, `failed`, or `cancelled`), `progress_message`,
  `created_at`, `started_at`, `updated_at`, `completed_at`,
  `output_reference`, `output_preview`, `error`, `cancel_supported`, and
  `metadata`. Lists are newest first and omit other parent sessions' tasks.
  `GET .../output` returns `task_id`, `kind` (`session`, `file`, or `none`),
  `available`, paged `text`, `offset`, `bytes`, `truncated`, `complete`,
  `preview`, `child_session_id`, and `output_reference`. Agent task output is
  the child session's latest non-empty assistant message; shell task output is
  the bounded file under `~/.siwah/task-outputs/` (2,000,000 bytes per task).
  A missing or unreadable output file degrades to `available: false` with the
  stored preview and reference.
- `POST .../tasks/{task_id}/cancel` returns the updated `TaskView`. Cancelling
  an already-terminal task returns that record unchanged. A task without
  cancel support returns `409 task_not_cancellable`; cancellation that the
  daemon cannot confirm within five seconds returns `409
  task_cancel_unconfirmed` with `retryable: true`; other invalid task
  operations return `409 task_state_error` or `400 task_error`. Unknown
  sessions and tasks return `404 session_not_found` and `404 task_not_found`.
- `POST /v1/sessions/{session_id}/buddy` accepts a strict body with `message`
  (1–8,000 characters), optional `selected_context` (up to 8,000 characters),
  and optional `history` (up to 12 `{role: "user" | "assistant", content}`
  items of 1–4,000 characters). It returns `reply`, `provider`, `model`,
  `read_only: true`, and `handoff_available: true`. Buddy is disabled by
  default; disabled requests return `409 buddy_disabled`, missing provider
  output or configuration returns `409 buddy_unavailable`, and provider
  failures return `502 buddy_provider_error` with the provider's `retryable`
  flag. Buddy turns are stateless: the endpoint never persists messages, emits
  session events, or requests permissions.

## 4. SSE stream

SSE frames use standard `id:`, `event:`, and `data:` lines. `event` is the event
type; `data` is a JSON envelope.

```text
id: 42
event: message.delta
data: {"v":1,"id":"evt_01...","seq":42,"type":"message.delta","session_id":"ses_01...","turn_id":"trn_01...","ts":"2026-11-19T00:00:01.234Z","data":{"message_id":"msg_01...","text":"Hello"}}
```

The stream emits a `heartbeat` event after 15 seconds without another event.
Clients should ignore it for display purposes.

Clients reconnect with `Last-Event-ID: 42` or `?after=42`. The server replays
durable events after that sequence, or returns `409` when the event is no longer
retained or the cursor is ahead of the current bus epoch. The `409` detail
includes `code=replay_unavailable` and the bus's current `last_seq`; the client
should hydrate stored messages and resume after that snapshot.

Event IDs are opaque strings for clients, even though the current implementation
uses the sequence number. `seq` is monotonic per session.

## 5. Event types

| Type | Data |
|---|---|
| `status` | `{state: "idle" \| "running" \| "waiting_permission" \| "aborting", phase?: "finishing_hooks"}` |
| `message.start` | `{message_id, role}` |
| `message.delta` | `{message_id, text}` |
| `message.end` | `{message_id, step_id?, finish_reason}` |
| `message.reset` | `{message_id}` — clear transient output before a retry |
| `reasoning.delta` | `{message_id, text}` |
| `provider.retry` | `{provider, model, attempt, max_attempts, delay_s, code, message}` |
| `tool.start` | `{message_id, tool_call_id, name, arguments_summary}` |
| `tool.progress` | `{tool_call_id, chunk}` — foreground shell output while the command runs |
| `subagent.queued` | `{task_call_id, session_id, subagent, description, background}` — a batch task waiting for a concurrency slot |
| `subagent.start` | `{task_call_id, session_id, subagent, description, background}` |
| `subagent.event` | `{task_call_id, session_id, subagent, event, data}` |
| `subagent.end` | `{task_call_id, session_id, subagent, status, text?, text_truncated?, allowance?, error?}` |
| `task.created`, `task.started`, `task.completed`, `task.failed`, `task.cancelled` | `TaskView` fields without `metadata` or `description`: `{id, type, parent_session_id, child_session_id, originating_tool_call_id, title, status, progress_message, created_at, started_at, updated_at, completed_at, output_reference, output_preview, error, cancel_supported}` |
| `task.progress` | task event fields plus `message` |
| `task.output` | task event fields plus `chunk`, `bytes`, `truncated` |
| `task.permission_required` | task event fields plus `tool`, `preview`, `request_id`, `kind` |
| `job.started`, `job.progress`, `job.completed` | `{id, tool_call_id, command, status, returncode, started_at, lines_read, output_tail?}` |
| `tool.end` | `{message_id, tool_call_id, name, status, duration_ms, output, output_summary, output_handle, edited, error, error_kind}` |
| `permission.request` | `{request_id, tool_call_id, kind, preview, patterns, choices}`; child subagent requests also carry `subagent`, `session_id`, and optional `task_call_id` |
| `permission.resolved` | `{request_id, decision, reason?}`; child subagent resolutions also carry `subagent`, `session_id`, and optional `task_call_id` |
| `question.request` | `{request_id, tool_call_id, header?, question, options: [{label, description?}], multiple, allow_custom}`; child subagent requests also carry `subagent`, `session_id`, and optional `task_call_id` |
| `question.resolved` | `{request_id, reason}` with reason `answered`, `dismissed`, `cancelled`, or `timeout`; child subagent questions also carry `subagent`, `session_id`, and optional `task_call_id` |
| `background.result` | `{kind, actor_id, status, title, tool_call_id?}` for a completed subagent or shell job |
| `diff` | `{path, patch, view_hint}` |
| `todo.update` | `{items: [{id, content, status}]}` |
| `usage` | `{step_id, model, input_tokens, output_tokens, reasoning_tokens, cache_read_tokens, cache_write_tokens, allowance, cost, allowance_reported, cost_reported, list_cost, billing_source, session_allowance}` |
| `checkpoint` | `{id, label?, commit, created_at}` |
| `context` | `{tokens, percent, context_window, estimated, pruned, compacted}` |
| `context.compact` | `{through_seq, summary, source, missing_sections, tokens}` |
| `security.taint` | `{source, markers}` when untrusted tool output matches injection patterns |
| `extension.error` | `{name, error}` when an installed extension fails to load or handshake |
| `verifier` | `{status, verdict?, summary?, attempt?, new_failures?}` |
| `plan` | `{path, content}` |
| `error` | `{code, message, retryable, details?}` |
| `run.end` | `{reason, error?}` |
| `heartbeat` | `{state: "heartbeat"}` |
| `steering.applied` | `{message_id, content}` |
| `steering.dropped` | `{message_id, content}` |
| `budget.warning` | `{kind, message, reported_spend, limit, unreported_responses}` |
| `budget.extended` | `{previous_limit, new_limit, ceiling, steps}` |
| `completion.check` | `{status, reason?, attempt?, unfinished?, steps?, unproductive_steps?}`; status includes `stall_finalize` when a stalled run with evidence requests a tools-disabled final response |
| `escalation` | `{from, to, reason, failures}` |
| `queue.changed` | `{items}` for legacy queued prompts |

Deltas are append-only. A client must tolerate duplicate IDs (apply
idempotently) and out-of-order reconnects. The server does not emit a delta after
`message.end` for that message.

## 6. Permission flow

The session detail response may include recent job and subagent progress in
`metadata.tool_activity`. Each entry has `seq`, `type`, and a compact `data`
payload for the tool card. Snapshots are transient state from the daemon's
memory; they expire when the daemon restarts and bounded storage evicts
terminal entries first. Shell job events and snapshots can include a recent
output excerpt of up to 8,000 characters after redaction, and job snapshots keep
the last non-empty `command` (up to 500 characters). Subagent snapshots include
`description`, `start_seq`, and a bounded `trace` (up to 8,000 characters) of
nested activity, alongside a bounded result (up to 32,000 characters, with
`text_truncated: true` when the child report exceeded that limit) or error when
complete. A batch child that must wait for a concurrency slot emits
`subagent.queued` before `subagent.start`; its snapshot trace appends
`[queued]` ahead of `[start]`, and its agent task is recorded as `pending`
until the child starts. The legacy `trace` is retained for compatibility and
clients that predate structured events. Session responses report a subagent
child session as `running` while its task is active and settle stale rows to
`idle` when no task owns them. Child-attributed
`permission.request`/`permission.resolved` and
`question.request`/`question.resolved` events append `[waiting]`/`[resolved]`
entries to that trace, add a structured notice, and record the latest `activity`
label, so reconnects do not lose child interaction history. Linked subagents are
keyed by task call and child session ID; unlinked subagents are keyed by child
session ID. Updates keep first-seen ordering and extend the trace in place. The
snapshot can restore progress after events leave the SSE replay window.

Subagent and job snapshots also include an additive, bounded `events` array of
structured activity entries (at most 80 entries). Entry shapes:

| Kind | Fields |
|---|---|
| `message` | `{kind, id, text, done}` — assistant message text (up to 12,000 characters); `message.start`/`message.delta` populate it, `message.end` sets `done`, and `message.reset` clears `text` and `done` |
| `tool` | `{kind, id, name, summary, status, output?, error?, duration_ms?, edited?}` — `tool.start` sets `running`, `tool.progress` appends bounded output, and `tool.end` records the terminal status, output/error (each up to 4,000 characters), duration, and edit flag; `summary` is bounded to 500 characters |
| `job` | `{kind, id, status, lines, command?, returncode?, output_tail?}` — `command` (up to 500 characters), `lines` (from `lines_read`), `returncode`, and `output_tail` (up to 4,000 characters) follow the latest job event; `job.completed` defaults status to `completed` |
| `diff` | `{kind, path, patch}` — recorded from nested `diff` events; `path` up to 500 characters and `patch` up to 12,000 characters |
| `notice` | `{kind, tone, text}` — `tone` is `info`, `warning`, or `error`; `text` is bounded to 2,000 characters, and notices record nested `error`, `budget.extended`, and child permission/question request/resolved events |

`message`, `tool`, and `job` entries with the same `kind` and `id` are
coalesced in place; `diff` and `notice` entries are appended. When the list
exceeds 80 entries, the oldest non-message entries are dropped first while
keeping the latest message and any active (`running` or `pending`) tool or job
entries; messages are dropped only if messages alone exceed the cap, keeping the
newest and the last message. All text fields in snapshots remain bounded after
redaction. The TUI uses persisted child session messages and tool calls for its
full transcript viewer; historical permission, question, budget, and runtime
notices are not replayed there and remain in the parent actor timeline while
retained by this bounded snapshot.

### Background results

`task` with `background=true` returns immediately with a child session ID.
When that child or a background shell job finishes, the daemon appends a
`system` message containing a delimited, untrusted JSON result and emits
`background.result`. If the parent is idle, it starts a continuation run
without adding a synthetic user message. If the parent is still running, the
result is delivered after the current run and any legacy queued prompts finish.

### Task runtime and activity inspector

The daemon records agent and shell tasks as they run and publishes task events
on the parent session's SSE stream. `task.created` and `task.started` mark a
task pending then running; `task.progress` updates the progress message;
`task.output` carries throttled shell output chunks (at most one event per
0.25 seconds) with cumulative `bytes` and a `truncated` flag.
`task.permission_required` records a child's pending permission request with
its `request_id`, tool, and preview. `task.completed`, `task.failed`, and
`task.cancelled` are terminal; terminal records are immutable. Clients should
treat task event payloads as snapshots for the task `id`, tolerate duplicates,
and reload through the task endpoints after reconnect or snapshot limits.
Output responses support paging; `complete` is false when more text follows
`offset + len(text)`, and the TUI loads up to 1,000,000 characters per task.

### Buddy companion

Buddy is an optional read-only companion disabled by default. The daemon
builds a bounded prompt from the session, recent conversation excerpts,
selected context, supplied history, and the question, then calls the provider
router with no tools. It does not inspect files, run commands, edit files,
create sessions, request permissions, or persist its own turns; the client
supplies history and displays the reply locally. `/v1/meta` advertises the
current Buddy status. Provider and configuration errors are redacted before
they are returned or displayed.

### Agent questions

An interactive `ask_user` call asks one or more questions in order. Each
question has a short optional header, a question, and options with labels and
optional descriptions. When `multiple` is true, the client joins the selected
labels with newlines; a custom answer is one additional line. The client replies
with `{"answer": "Option label or custom answer"}` or `{"dismissed": true}`.
Replies are scoped to the originating session. Dismissal or timeout returns a
tool error to the model. Cancelling the run cancels the question.

On reconnect, the client can retrieve the current question from
`GET /v1/sessions/{session_id}/question`. Use `request_id` to match replies and
resolution events. The resolution event does not broadcast the answer text.
Live `question.request` and `question.resolved` events from a child subagent
carry `subagent`, `session_id`, and optional `task_call_id` for attribution;
the pending-question response includes the same optional attribution fields
(`null` or omitted for top-level questions).

### Tool permissions

`permission.request` includes a human-readable preview and the available choices:

```json
{
  "request_id": "perm_01...",
  "tool_call_id": "call_01...",
  "kind": "bash",
  "preview": {"command": "pytest -q", "cwd": "/work/repo"},
  "patterns": ["bash:pytest*"],
  "choices": ["once", "session", "always", "deny"]
}
```

The client responds with:

```json
{"decision": "once", "reason": null}
```

The server emits `permission.resolved`, then continues or returns a tool error.
A missing response keeps the run in `waiting_permission`; it never auto-approves.
A deny decision is fed back to the model as a tool error with the user's reason,
not as a silent failure. Pending daemon approvals expire as denial after 300
seconds.

Decisions must use the originating top-level session endpoint. An unrelated
session cannot resolve a pending request, including a forwarded child request.
Workspace-changing operations (direct shell, checkpoints, rewind, restoring a
fork) reserve overlapping workspaces until completion and return
`409 session_busy` while a run or conflicting operation owns that workspace.
Compaction is rejected while the session has an active run.

Use `GET /v1/sessions/{id}/changes?scope=restore&checkpoint_id=...` for a
read-only preview of paths affected by a checkpoint restore. The comparison
uses the current workspace and the session's shadow Git index. The response
is marked `truncated` when paths are omitted by limits or policy. Untracked
files are outside this preview and can still obstruct or be affected by a
restore. The session list omits subagent sessions. Their IDs remain usable
with the session detail endpoint.

The ACP bridge advertises `loadSession`, image and embedded-context prompts, and
bidirectional client permission requests (`session/request_permission`). When
the client declares `fs.readTextFile`, `fs.writeTextFile`, or `terminal`
capabilities, `read_file`, `write_file`, and foreground `bash` calls are
delegated to the editor through `fs/read_text_file`, `fs/write_text_file`, and
`terminal/create` + `terminal/wait_for_exit` + `terminal/output` +
`terminal/release`. Sandboxed commands, background jobs, and `edit_file` stay on
the local implementation. Configuring a shell sandbox never enables an
unsandboxed background fallback; sandboxed background jobs are currently
unsupported.

## 7. Errors

HTTP errors use:

```json
{
  "error": {
    "code": "provider_rate_limited",
    "message": "provider returned 429",
    "retryable": true,
    "details": {"retry_after_s": 20, "model": "provider/model"}
  }
}
```

Provider errors are classified, not passed through raw. Error codes are stable;
new codes are added rather than changing an existing meaning. Secrets and full
headers are never included in error details.

## 8. Schema and code generation

- Pydantic v2 models are the source of truth for request, response, and event
  payloads.
- The daemon exposes OpenAPI 3.1 at `/v1/openapi.json`.
- CI regenerates `ui/tui/openapi.json` and `ui/tui/src/api/schema.d.ts` and fails
  when the committed files drift.
- The TUI consumes only the generated client. It must not hand-write HTTP calls.
- Contract tests validate event schemas, request schemas, version mismatch
  handling, and SSE resume after a dropped connection.

## 9. Cancellation and lifecycle

- `POST /abort` clears legacy queued prompts and immediately acknowledges that the
  active task was asked to cancel. The SSE `run.end` with
  `reason = "aborted"` confirms the stop after active tool or stream cleanup.
  Session-end hooks may still finish under the daemon's workspace guard.
- Cancelling a pending approval emits `permission.resolved` with a `deny`
  decision and a cancellation reason before `run.end`.
- If cancellation lands after an assistant message with tool calls is stored,
  the loop persists one `cancelled` tool result for every call that did not
  finish. A `cancelled` result means the workspace may already contain a
  partial change; the next turn must re-check it before retrying.
- Closing an SSE connection does not abort the run. The run continues and the
  client can resume from the last event ID.
- Daemon shutdown aborts active runs, persists their state, and emits an audit
  entry. Clean shutdown cancels runs and clears the active-run marker. If the
  daemon is killed abruptly while a run is active, startup settles any dangling
  tool calls and resumes that run once as a continuation. A second consecutive
  interruption falls back to an error notice (`run_interrupted`) instead of
  looping forever.

## 10. Compatibility policy

Within protocol `0.1`:

- add optional fields rather than changing existing types;
- add endpoints rather than repurposing paths;
- add event types; clients must ignore unknown event types;
- keep error codes stable;
- keep SSE sequence semantics per session.

Breaking changes require a protocol minor or major bump and a client-side refusal
of unsupported versions. The current protocol does not yet use a content
negotiation header beyond `X-Siwah-Protocol`.

## 11. Known gaps

- Unix sockets and Windows named pipes are not implemented.
- Remote deployment has no authentication beyond a local bearer token and no TLS.
- ACP is a separate stdio contract; the daemon HTTP API does not proxy it.
- Event retention is in memory per session (`[server].event_retention`, default
  2000). A restart creates a new bus epoch; clients must hydrate from the
  database and resume from the returned sequence.
- The OpenAPI document is a tooling and SDK contract, not a promise that every
  endpoint is stable outside the compatibility policy above.
- Task cancellation is supported for background agent tasks and shell tasks
  only; workflow tasks and foreground tasks are not cancellable through the
  task endpoint, and background jobs do not survive a daemon restart.
- Buddy is stateless and read-only: there is no server-side Buddy
  conversation history, no Buddy tool use, and no daemon event stream for
  Buddy; the TUI keeps bounded turns and sends them locally.


A message submission during an active run defaults to steering. It may include
`steer_run_id` to target that exact run; a stale ID returns 409. Attachments
require an idle session. A successful steering submission acknowledges receipt
with `status: "steering"`. The `steering.applied` event identifies the durable
user message. `steering.dropped` identifies a correction the run ended before
applying. The messages endpoint includes it as a transcript-only record with
`delivery: "unapplied"`. New submissions never create a next-task FIFO entry.

For legacy compatibility, the session detail includes a `prompt_queue` snapshot with the current
`event_seq` and ordered prompt summaries. Each summary has a stable ID,
a short preview, an attachment count, and a blocked reason when applicable.
`queue.changed` supplies the updated summaries. A queued run's first user
`message.start` includes its `queued_prompt_id` and content. An authenticated
`DELETE /v1/sessions/{session_id}/queue/{prompt_id}` cancels a pending
entry and returns its text and attachments for optional draft recovery.
An authenticated
`DELETE /v1/sessions/{session_id}/corrections/{message_id}` removes an
unapplied correction after the user sends it as a follow-up or restores it
to the editor.

Message records can include `tool_outcomes` keyed by tool-call ID. An
outcome carries the final status, an optional error, and an optional
duration in milliseconds. Live `tool.end` events use `skipped` when
steering supersedes a call before dispatch and include its argument summary.

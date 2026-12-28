# Changelog

All notable public changes are recorded here. The format follows Keep a
Changelog, and the project uses semantic versioning.

## [1.8.1] — 2026-12-28

### Changed

- Group JSONL trajectory sidecars by project workspace under
  `~/.siwah/trajectories/<project>/<session-id>.jsonl`, using a deterministic
  filesystem-safe folder name derived from the resolved workspace root;
  subdirectories and worktrees of a repository share its project folder.
  Legacy flat trajectory files for existing sessions are migrated when the
  state store opens, and maintenance scans and prunes nested trajectory folders.

### Fixed

- Remove the fixed 64-result inline tool-result cap so pruning triggers only
  when inline tool results exceed 35% of the effective context window and drops
  to roughly 22% (or `keep_recent_tool_results`), instead of pruning every ~33
  small results on large-window models. This preserves working memory and
  prompt-cache continuity and prevents pruned results from inviting repeated
  reads.

## [1.8.0] — 2026-12-27

### Added

- Add structured `task` plans validated before dispatch (1–32 tasks): required
  `id`, `title`, `description`, `objective`, `prompt`, `completion_criteria`,
  `in_scope`, `out_of_scope`, `context`, `agent_type`, `dependencies`, and
  `report_format`, plus optional `isolation` (`shared` or `worktree`),
  `permission_mode` (`read`, `write`, or `bash`), narrower `allowed_tools`, and
  `context_mode` (`fresh` or `fork`). Plan launch authorizes as the highest
  capability any task requires, and dependency reports are bounded (4,000
  characters each, 12,000 total).
- Add `TaskCoordinator` bounded-concurrency scheduling with
  `[subagents].max_concurrency` (default 3, range 1–16): dependencies gate
  scheduling, failed or cancelled dependencies cancel dependents while
  unrelated siblings continue, overlapping write scopes serialize, worktree
  tasks create `task-<id>` session worktrees, and individual task errors are
  isolated and redacted.
- Add subagent `context_mode="fork"` with filtered, bounded parent history (at
  most 40 messages and 16,000 characters; system messages, reasoning,
  attachments, raw tool arguments, and orphaned or incomplete tool pairs are
  dropped; long messages and tool results are truncated), per-call
  `permission_mode`, narrower `allowed_tools`, and worktree isolation for
  single and planned tasks.
- Add default orchestration prompt guidance (`core.orchestration`) and tool
  guidance for structured `task` plans, dependency handoffs, write scopes,
  parallel read-only work, and background delegation.
- Add the first-class daemon task runtime: persisted task records in
  `state.db` (capped at 200 per session), lifecycle states `pending`,
  `running`, `completed`, `failed`, and `cancelled`, task events (`task.created`,
  `task.started`, `task.progress`, `task.output`, `task.permission_required`,
  `task.completed`, `task.failed`, `task.cancelled`), bounded shell output
  files under `~/.siwah/task-outputs/` (2,000,000 bytes per task, 4,000-character
  preview, throttled output events), and agent task output resolved from the
  child session's latest assistant message.
- Add daemon task endpoints: `GET /v1/sessions/{id}/tasks`,
  `GET /v1/sessions/{id}/tasks/{task_id}`,
  `GET /v1/sessions/{id}/tasks/{task_id}/output` (paged up to 1,000,000
  characters), and `POST /v1/sessions/{id}/tasks/{task_id}/cancel` with
  confirmed cancellation and `task_not_cancellable`, retryable
  `task_cancel_unconfirmed`, `task_state_error`, and `task_not_found` errors.
  `subagent.start` gains `background`, and `/v1/meta` capabilities include
  `tasks` and `buddy` alongside the existing feature list.
- Add the optional read-only Buddy companion: `[buddy]` and `[roles].buddy`
  settings read without rewriting `config.toml`, `POST /v1/sessions/{id}/buddy`
  with bounded message, selected context, and history (stateless, no tools,
  redacted errors), `/v1/meta` `buddy` status, and `buddy` capability; disabled
  by default.
- Add the TUI activity inspector (`/tasks`): task list and detail, child
  session link, full child transcript on `t`, paged output on Enter or `o` up
  to 1,000,000 characters with stored preview fallback, confirmed stop on `c`,
  reload on `r`, and ordered idempotent task-event merging with immutable
  terminal records.
- Add the TUI Buddy dialog (`/buddy [question]`): read-only turns with bounded
  local history (up to six turns), a static pixel hornbill with labeled
  idle/thinking/success/caution/muted states (never animated), disabled-state
  explanation with no model calls, retryable errors that keep the question,
  `Alt+H` handoff brief into the composer without sending, and optional gated
  local notifications for task and verifier activity.
- Add "next" document layout refinements: centered shell capped at 132 content
  columns (136 for the dock), welcome identity with version-only meta and
  contextual setup hints inside the welcome body, long-reply collapse, removal
  of `YOU`/`SIWAH` transcript labels with one shared left inset, gap-free
  tool-only steps, a compact single-row footer with context usage, effort, and
  workspace state plus transient notices only, activity-bar
  runtime/cancel/background status, updated command discovery, and
  narrow/monochrome readability.
- Render diff-like tool output such as `git diff` as an embedded
  syntax-colored diff with file headers and `+`/`-` counts in tool cards,
  truncate oversized diffs and tool output inline with an omitted-lines notice
  (up to 1,000 lines in tool cards and 200 in actor timelines), and add a
  clickable `▾ collapse` control at the bottom of expanded `next` tool cards so
  long output can be closed without scrolling back to the header.
- Render expanded tool output flush with the row header, strip backend
  `read_file` line numbers to a single gutter that preserves the starting line,
  print duplicated failed-tool error/output text once, remove the separate
  full-output dialog and its button, and hide the prompt-box status line during
  an active run unless a prompt is queued or the run is cancelling.
- Enable read-only shell inspection for the built-in non-mutating subagents:
  `explore`, `plan`, and `review` now include `bash` (still excluding
  mutating, verifier, and delegation tools) and cap at permission mode `bash`,
  so delegated specialists can run commands such as `git status`, `git diff`,
  and `git log` through the normal per-call permission checks and sandbox.
  `permission_mode = "read"` still strips shell tools; custom
  `read_only: true` specs stay strict; parallel batches accept bash-capable
  non-mutating specialists and reject mutating specs.
- Add mocked reliability regression coverage for provider, loop, runtime, child
  subagent, task, coordinator, worktree, and Best-of-N error redaction and
  containment; degraded task output; malformed task rows and event payloads;
  EventBus secret redaction; permission timeout cleanup; and end-to-end child
  permission attribution.
- Announce batch subagent tasks waiting for a `[subagents].max_concurrency`
  slot with `subagent.queued`, bounded `[queued]` card traces, and pending
  agent tasks recorded before the child starts; linked and unlinked queued
  children stay visible as `Queued` in TUI cards until a slot frees.

### Changed

- Refocus siwah on local-first terminal coding by removing the evaluation
  suites, benchmark runner, self-evolution lifecycle, canary monitoring, and
  evolution notifications from the CLI, daemon, TUI, configuration, and docs.
  Checkpoints, rewind, worktrees, best-of-N, and `siwah rollback` for kernel
  recovery remain.
- Redesign the protected path boundary: `src/siwah/kernel/`,
  `src/siwah/permissions/`, and the auth, config, paths, process, redaction,
  sandbox, and taint modules are protected and covered by the kernel manifest;
  ordinary CLI, provider, and core files are editable during normal development
  again.
- Split oversized CLI and server entrypoints into command and route modules and
  move the agent loop into `src/siwah/core/loop/` while preserving existing
  import paths; read new orchestration and Buddy settings directly from the
  config file without changing the protected config model.
- Load legacy configuration files containing removed sections
  (`[evolution]`, `[gate]`, `[canary]`, `[budget]`, `[roles.reflector]`,
  `[roles.eval_screen]`) without failing startup, and preserve those sections
  when other settings are updated.
- Ignore unknown historical session event types in the TUI so existing
  sessions from earlier versions still load; removed `evolution.event` frames
  are treated as legacy data.
- Move best-of-N and worktree helpers for `siwah run --ultra` into
  `src/siwah/core/`.
- Redesign TUI subagent and background presentation: child rows sit on a
  status-colored tree rail with a right-aligned activity chip and an expanded
  summary of event and tool counts, tool timeline rows stay single-line with
  clipped targets that reveal the full command on expansion, background job
  output previews the last eight lines while copying the full tail, and
  completion cards show `actor · events · tools` metadata, preview long
  reports behind a `Show full report` disclosure, and combine the transcript
  and activity actions in one row. The background activity summary now also
  includes the latest child's current activity.

### Fixed

- Detect repeated tool calls with equivalent results across all registered
  tools, including shell commands and outputs that differ only in volatile
  numbers such as timing jitter, so agents and subagents looping the same probe
  stop extending the run and finalize with a tools-disabled report instead of
  looping until cancelled; successful shell results now also count as gathered
  evidence and file changes reset repeat history.
- Queue concurrent TUI permission requests in arrival order so each request
  keeps its own child attribution label, the head prompt resolves before the
  next, and the dialog reports how many more requests are waiting instead of
  overwriting earlier subagent prompts.
- Surface every batch subagent task from launch: children beyond
  `[subagents].max_concurrency` now announce themselves with `subagent.queued`
  and a `Queued` card state instead of staying hidden until a concurrency slot
  frees, which made a four-task batch appear to run only three agents.
- Redact registered literal secrets in sensitive SSE event payloads by using
  `siwah.redaction.redact_data` for `diff`, `error`, `run.end`, `verifier`,
  `tool.*`, `job.*`, `permission.*`, `question.*`, `subagent.*`, and `task.*`
  events.
- Contain and redact failures across background task observation, subagent
  children, plan coordination, worktree creation, and best-of-N cleanup so
  unrelated work continues, unexpected exceptions do not leak secrets, and
  degraded task output or malformed task rows/event payloads fall back safely
  instead of failing requests.

### Removed

- `siwah eval`, `siwah benchmark`, `siwah evolve`, and `siwah notifications`
  commands, the `docs/EVALUATION.md`, `docs/EVOLUTION.md`, and
  `docs/BENCHMARK.md` guides, and the `evals/` task suites.
- TUI `/evolve`, `/rollback`, `/pause`, and `/resume` commands and the
  evolution dialog and footer state.
- Daemon `/v1/evolution`, `/v1/evolution/diff`, `/v1/evolution/pause`, and
  `/v1/evolution/rollback` endpoints, and the `evolution.event` SSE event type.
- `[evolution]`, `[gate]`, `[canary]`, and `[budget]` configuration sections
  and the `reflector` and `eval_screen` roles.

## [1.7.0] — 2026-12-26

### Added

- Add a deterministic sectioned prompt bundle with named sections, refreshed default instructions covering architecture-first multi-file workflow, read-before-modify, minimal changes, diagnosis before retrying, truthful verification and reporting, risky-action caution, and delegation discipline, structured plan headings (`Goal`, `Files`, `Steps`, `Risks`, `Verification`), and updated per-tool descriptions. Unedited 1.6.3 default prompts and tool guidance upgrade automatically; custom edits are preserved.
- Add built-in subagents `explore`, `plan`, `review`, `verification`, and `general`; custom subagents support `disallowed_tools` and `omit_project_instructions`; `read_only: true` keeps strict read-only tools; `task` launch authorization reflects capability (`read`, `bash`, or `write`); background single-task handoff keeps structured status fields.
- Persist deterministic, redacted working memory in session metadata and restore it as an ephemeral notice; expand compaction to nine canonical sections (Goal, User constraints, Decisions, Files touched, Todos, Verification, Open errors, Current state, Next step) with category-sampled prompts and category-aware pruning; share compaction logic between automatic and manual compaction with progress/failure guards and one-shot reactive compaction on clear context-length errors.
- Record non-sensitive prompt observability metadata (prompt hash, section names/sources/sizes/token estimates, tool names/tokens/count) and use it for `/context` breakdowns with legacy fallback.
- Add central tool argument validation returning `invalid_arguments` with field paths; add tool capability metadata (`concurrency_safe`, `plan_mode`) for parallel scheduling and plan-mode filtering; persist bounded file states (hashes and metadata only) across turns; enforce read-before-edit and full-read requirements for whole-file replacement, return unchanged-read stubs, invalidate hidden reads after pruning or compaction, and track notebook read/edit state.
- Add an advisory verification reminder when a todo plan with at least three items is fully done or blocked without mentioning verification and no verifier report exists.
- Add accessible TUI theme tokens for syntax, Markdown, diff hunk/meta rows, and badge foregrounds, with WCAG AA built-in palettes, hue-preserving 256/16-color degradation that keeps diff and selection surfaces distinct and foregrounds readable, three-digit hex custom theme colors, and improved truecolor detection.
- Render TUI Markdown with a safe inline parser (nested emphasis, code spans, escapes, identifier-safe underscores, links, and images), hierarchical headings, width-bounded tables that stack when narrow, concise fence labels, and tokenized Mermaid art with width-bounded source fallback; expand cross-line syntax highlighting across common languages.
- Link TUI subagent activity to its originating `task` or `team` call with child descriptions, bounded traces, and hydrated `tool_activity` entries carrying `description`, `start_seq`, and `trace`; retain unlinked background actors, attribute live child permission and question events, render structured background-result cards, and show active background work in the idle activity bar.
- Render structured actor timelines in expanded TUI tool cards for linked subagents and background jobs, with Markdown child reports, tool/job/diff/notice entries, expandable activity on unlinked background completion cards, bounded `tool_activity` snapshot `events`, and a legacy trace fallback; the backend snapshots bounded structured actor events and job commands.
- Add a full child transcript dialog opened from subagent cards: it loads persisted child messages, Markdown, tool calls/results, and diffs with windowed earlier-message loading and `r` refresh, without switching the active session; shell job cards never show the subagent transcript action.

### Changed

- Load instruction files only from the user harness and workspace root, frame project instructions as subordinate guidance, and require `SIWAH_TRUST_PROJECT_PROMPT=1` for project `.siwah/SYSTEM.md`, `.siwah/APPEND_SYSTEM.md`, and `.siwah/RULES.md`; confine `@import` expansion to the relevant root and ignore ancestor instruction files.
- Keep operational runtime reminders ephemeral in memory and audit them as redacted `runtime_notice` trajectory events instead of storing durable system messages; public events and payloads are unchanged.
- Authorize team board mutations as `write` and serialize board read-modify-write with a cross-process file lock; require network permission before MCP discovery actions contact a server; make `execute_code` refuse to run while a command sandbox is active.
- Expand verifier auto-detection with lockfile-aware JavaScript runners (`bun`, `pnpm`, `yarn`, `npm`) and PHP (`composer` scripts or `vendor/bin/phpunit`), preserve early failure lines in bounded output, and unify automatic and manual verdict handling so a passing manual verify clears stale failure state and pre-existing failures are recognized consistently.
- Humanize tool-call argument summaries across TUI and plain/ACP events for built-in, task, todo, team, jobs, ask_user, primary-field, and unknown tools without exposing raw JSON or task prompts; pretty-print and sanitize tool output (ANSI/OSC/CSI stripping, bounded live progress, distinct status glyphs) with copyable JSON code blocks.
- Clarify TUI diffs with a clickable auto/unified/split mode label, aligned split headers and wrapped continuations, full-row hunk/meta styling, per-file headers, hunk navigation, displayed-row counts, and a 600-row truncation notice.
- Make TUI footers and task docks width-aware and consistent: keep mode and permission visible, fit optional connection/context/effort/plan/evolution fields, show plan and evolution notices in both layouts, round context percentages consistently across summary, pulse, cost dialog, and footers, and add a clickable todo dock header with an overflow cue.

### Fixed

- Preserve long subagent reports up to 32,000 characters in `subagent.end` events and `tool_activity` snapshots with an additive `text_truncated` flag; prioritize message events when pruning bounded actor snapshots so earlier Markdown stays visible, show truncation cues in cards, and report active child sessions as `running` until their task finishes.
- Stop read-only exploration loops from draining an entire run: the stall guard now treats empty searches, repeated search results, and re-reads whose lines were already inspected as unproductive, and the stall nudge points analysis runs at finishing their report. Glob/grep descriptions state that dependency directories such as `node_modules` are skipped, and the built-in review specialist is instructed to make one bounded pass and return its report.
- Keep large outputs usable and stop duplicate inspection loops: `tool_output` now pages stored output with `offset` and `max_chars`, pages are never re-offloaded, and inline offload previews use the full 24,000-character budget. Duplicate reads, searches, and list calls return a compact stub pointing to the earlier call handle while that result is live in context, and re-reads after pruning are allowed again. When the stall guard trips after evidence was gathered, Siwah makes one tools-disabled finalization request for the report before falling back to `stalled`. Subagent, review, and long-task prompts now ask for bounded reports, one scoped pass, and paged output reuse on very large projects.
- Retry truncated provider streams (`provider_bad_stream`) when only partial reasoning was streamed by resetting the preview before replay; partial visible text still blocks replay to avoid duplicate output.
- Keep pruned historical tool-call arguments schema-shaped by preserving bounded keys and value types and replacing oversized strings with `[pruned]`, instead of injecting a synthetic `_pruned` marker or dropping required fields such as grep patterns.
- Require reading an existing file before editing or overwriting it; reject stale, unread, or partial-read whole-file replacements with clear errors, and prevent pruned or compacted reads from returning misleading unchanged stubs.
- Stop the completion memory nudge from matching routine task wording such as `never` and from firing in read-only subagents without `memory_write`, preserving subagent reports.
- Prevent team board concurrent writes from losing updates, MCP discovery from contacting servers without network authorization, and `execute_code` from spawning when a command sandbox is configured.
- Make the verification specialist's `verify` tool run the configured verifier while keeping automatic post-edit verification disabled for children, and preserve the user's verifier settings in child sessions.
- Block project instruction `@import` expansion from reading trust-gated `.siwah/SYSTEM.md`, `.siwah/APPEND_SYSTEM.md`, and `.siwah/RULES.md` without `SIWAH_TRUST_PROJECT_PROMPT`.
- Classify custom subagents that allow `lsp_rename`, `profile_write`, `lesson_write`, or `execute_code` correctly in `task` launch authorization; evaluate callable `concurrency_safe` tools per argument; accept documented todo status aliases through registry validation; ignore stubbed failed file-change results in working memory; and reuse legacy four-element pinned prompt keys on resume.
- Correct stale ACP capability notes in the SDK guide and workspace-root instruction and trust wording in the getting-started guide.
- Stabilize TUI question and permission panels: windowed option lists with counters and wheel scrolling, preview PageUp/PageDown and overflow cues, submitting state and repeat-action guards, effective cancel-key labels, child attribution, and in-bounds wrapped previews.
- Repair TUI dialogs and resource states: visible modal borders, wheel-scrollable windowed lists with range cues, consistent header/Esc close and nested back navigation, retryable resource errors instead of indefinite loading, compact scrollable `/connect` with clickable accounts, provider error feedback, and a clickable update badge.
- Preserve TUI drafts and state: Esc cancels an active run while keeping the draft, Esc dismisses inline pickers without clearing the draft, double-Esc rewind requires an idle session with no active picker/draft/dialog/permission/question, image-chip removal preserves surrounding whitespace, expanded tools survive same-session resync, hydrated running tools keep start time, cancel/abort/error settles running background work visually, duplicate SSE error toasts are removed, and subagent detail traces are sanitized.
- Harden TUI rendering and reconnect state: unlinked background actors such as background review render transient sanitized completion cards without persisted transcript messages, inline Markdown delimiter matching is linear on unmatched markers, terminal-default themes avoid unpaired light-on-transparent badges, keep terminal-default overlay fills, and use high-contrast modal borders, indented code preserves nested indentation, split ANSI/OSC progress chunks sanitize cleanly, permission/question text is sanitized, and child permission/question traces plus pending-question attribution hydrate after reconnect.
- Report the provider's model context window directly by default instead of implicitly capping it at 150,000 tokens; unknown provider windows still fall back to 150,000, and `context.max_context_tokens` remains an explicit optional cap. Display provider-reported input tokens as the canonical context meter instead of alternating local pre-call estimates with provider totals, so the meter no longer jumps between approximate and exact readings each step.

## [1.6.3] — 2026-12-25

### Fixed

- Bound the effective context budget to 150,000 tokens when `context.max_context_tokens` is unset and the provider advertises a huge or unknown window, warm provider model catalogs for `openai_chat` providers too, and report the effective window consistently in loop events, `/usage`, and `/context`.
- Fix cache collapse during pruning: count-triggered batches now prune with headroom instead of mutating the transcript every few results, and per-result inline output is bounded at 24,000 characters while keeping the full output handle.
- Preserve working-memory provenance across pruning and compaction: pruned tool-call arguments keep file paths, stubbed results name their tool/path, oversized argument payloads are bounded, prior compaction sections merge without nested `## Previous context` duplication, and stale placeholders no longer erase prior goals or files.
- Count replayed reasoning and provider thinking items in context estimates and surface them in `/context`.
- Make todo lists durable working memory: `todo` updates/appends by id instead of replacing the whole list, refuses a replacement that drops pending or in-progress items, validates statuses, restored todo prompts include item contents, empty todo syncs are emitted, and finishing a run no longer silently promotes in-progress items to done.
- Tighten default system prompt and runtime guidance against replacing unfinished todo plans, stale todo UI on empty lists, creating unrequested notes files, and expanding scope beyond the user's request. Unedited existing default prompts and tool guidance upgrade automatically.

## [1.6.2] — 2026-12-24

### Fixed

- Rework context pruning to preserve working memory: inline tool results are pruned in cache-friendly batches only when they exceed a budget proportional to the provider context window, `keep_recent_tool_results` is a floor, and historical pruned tool-call arguments collapse to a tiny marker. This stops long codebase inspections from becoming a re-read loop.
- Use the provider's reported context window by default again: `context.max_context_tokens` is now unset unless explicitly configured.
- Add working-memory guidance and non-blocking exploration reminders for runs that inspect files without editing; no new step cap or hard exploration stop is added. Interactive runs keep `interactive_max_steps = 0` (no cap).
- Clarify that `execute_code` is for computation and batched tool calls, not a file-reading substitute, and default tool guidance points model inspection to `read_file`, `tool_output`, and scoped searches.

## [1.6.1] — 2026-12-24

### Fixed

- Persist a terminal run's failure as redacted `last_run_error` session metadata plus an error trajectory, and restore the failure notice when reopening the session; daemon-level exceptions now persist `status="error"` too.
- Classify retryable in-band stream errors (rate limit, overloaded/unavailable, timeout) and allow the router to reset partial previews and retry them.
- Reset the escalation failure counter after each successful provider response.
- Align collapsed tool error diagnostics and display-limit notes with expanded output, show a disclosure marker on expandable tool rows, collapse repeated blank Markdown lines, and show line counts on collapsed reasoning rows.
- Lower default context budgets (`keep_recent_tool_results=8`, `auto_compact_percent=65`, `max_context_tokens=150000`), prune tool results in cache-friendly batches, and count image attachment tokens in context estimates.
- Upgrade the default system prompt with intent-recovery guidance: infer the most useful goal from vague or incomplete requests, form a clear internal brief, make reversible assumptions, deliver a polished complete result, and reserve clarifying questions for choices that materially change architecture, public API, data safety, or are expensive to undo. Unedited older default prompts upgrade automatically; user edits are preserved.
- Add an optional `workdir` argument to `bash` for subdirectories inside the workspace, state in the tool description and tool guidance that every call starts in the workspace root without persistent cwd, and render legacy `cd <subdir> && ...` tool previews as `<subdir> › ...` in the TUI ledger.
- Show a live elapsed timer and the last two output lines on collapsed running tool cards, and include the active directory and command preview in the activity bar while a bash tool runs.
- Add advisory config warnings for cost and reliability traps in `siwah doctor`, `/v1/meta` (`config_warnings`), and the TUI `/doctor` dialog.
- Persist an active-run marker, settle dangling tool calls after an abrupt daemon stop, and automatically resume the interrupted run once as a continuation; repeated interruptions surface a `run_interrupted` error notice instead of looping.
- Expand context and usage meters: `/context` now reflects the pruned active request with separate tool-call, tool-result, image, and summary sections, and `/context` plus `/cost` expose cache-hit percentage, uncached input, and average input per step.
- Shrink historical tool-call arguments once their results are stubbed, omit image payloads outside the latest three user messages from model context, honor `context.max_context_tokens` as a cap even when a model advertises a larger window, and allow more than three automatic compactions in long runs.
- Render long transcripts in pages (latest 180 messages with an explicit earlier-messages control), tighten user-card spacing, add a scroll-position percentage and off-screen run-notice hint in the activity line, auto-hide completed task strips, add copy controls to expanded shell output, and stop background work before the TUI exits.

## [1.6.0] — 2026-12-23

### Added

- Add native `anthropic_messages` and `gemini` provider adapters with streaming, tool calls, vision input, usage/cache accounting, reasoning replay, and model catalogs. Generalize `openai_responses` to API-key providers and add `openai-responses`, `ollama`, `lmstudio`, and `github-copilot` presets. `/connect` now shows the provider API family.
- Add `vertex_gemini` for Vertex AI Gemini with OAuth bearer tokens, Azure OpenAI support through `openai_chat` with `auth.scheme = "api_key"` and `api_version`, and documented Bedrock OpenAI-compatible setup.
- Add `web_search` (Tavily, Brave, SearXNG, DuckDuckGo), `view_image`, `read_pdf`, `browser` (local Chrome automation), and `execute_code` (programmatic tool calling over a subprocess bridge) tools. Tool results can carry image attachments that the loop injects into the next model turn.
- Add agent teams: a local shared task board and inbox (`team` tool), teammate spawning with roles, inter-agent messages, and an `/agents` TUI dialog backed by `GET /v1/sessions/{session_id}/team`.
- Add HTML and JSONL session export formats, and `/context` with an estimated context-window breakdown backed by `GET /v1/sessions/{session_id}/context`.
- Expand plugin installs: accept GitHub repositories and HTTP(S) URLs, record source/checksum provenance, add `siwah plugin update`, and convert Claude Code plugin bundles (`.claude-plugin/plugin.json`, `agents/`, `.mcp.json`).
- Add plugin and skill catalogs: `plugin search`, catalog-based plugin install with checksum verification and capability warnings, plus `skills search` and `skills install` from a local or HTTP(S) catalog.
- Add permission profiles (`read-only`, `ci`, `unattended`, `network-off`, `no-secrets`), domain-aware network rules, and `siwah policy test`; `/v1/meta` reports the active profile.
- Add the `benchmark` command with local JSONL/JSON task validation, workspace isolation, agent-loop execution, verification commands, JSON/Markdown reports, and `--fail-under`; add macOS Seatbelt, Windows Job Object, and WSL sandbox backends plus `siwah sandbox check`.
- Add conversation fork lineage (`forked_from`, `branch_root`, `fork_point_seq`), a `/tree` conversation-branch dialog, and `/summary` with deterministic branch summaries backed by `GET /v1/sessions/{session_id}/summary`.
- Add safe subprocess extensions: `extension.json` capability manifests, JSON-RPC stdio handshake (`initialize`, `tools/list`, `tools/call`), filtered environment, timeouts, output limits, `siwah extension list|tools|call`, and plugin capability warnings for executable extensions.
- Expose successful extension tool declarations as permission-checked agent tools (`ext_<extension>_<tool>`), emitting `extension.error` on load failure; add optional `runtime: "wasm"` execution through an external `wasmtime` CLI with no bundled runtime.
- Harden compaction: validate fast-model summaries against canonical sections, merge missing/unstructured output with the deterministic fallback, preserve previous checkpoints verbatim, trim by section without dropping headings, and add `source`/`missing_sections` to `context.compact`.
- Add an in-process secret broker that redacts literal provider credentials from tool output, storage, exports, and shell output; add taint warnings plus `security.taint` events and TUI toasts for prompt-injection patterns in untrusted tool output.
- Add `siwah sbom generate|verify` with a CycloneDX-shaped package/plugin inventory and local HMAC-SHA256 tamper-evidence signing.
- Evolution v2 (part 1): add opt-in `[gate].statistical_confidence` with a two-proportion confidence interval for pass-rate gains (`statistical_gain`, `delta_interval` in gate decisions), and feed headless `siwah run` and ACP runs into the active canary monitor via `evolve.canary_surface` audit events.
- Evolution v2 (part 2): add a supervisor boot journal (`~/.siwah/boot-journal.jsonl`) that recovers pending failures across supervisor restarts (`boot.journal_recovered`), and durable redacted evolution notifications in `~/.siwah/notifications.jsonl` with `siwah notifications list|read|clear`.
- Evolution v2 (part 3): feed `siwah run --ultra` attempt sessions into the active canary, add `GET /v1/evolution/diff`, and make TUI `/evolve` show a tag diff with explicit `y`/`n` approval before rollback.
- Evolution v2 (part 4): add a Level 2 core canary (`~/.siwah/core-canary.json`) fed by daemon, CLI, and ACP runs; a threshold breach rolls the core repository back to the previous commit and deletes the promoted tag.
- Add `siwah review` with working-tree, staged, commit, base, and GitHub PR diffs; Markdown, JSON, and SARIF output; read-only tool enforcement; and `--fail-on`. Add a pull-request review workflow.
- Add persistent session worktrees (`siwah run --worktree`, `siwah worktree`) and declarative parallel multi-agent workflows (`siwah workflow`).
- ACP now advertises `loadSession`, supports image and embedded-context prompt blocks, replays history on `session/load`, sends bidirectional `session/request_permission` requests to the editor, and delegates `read_file`, `write_file`, and foreground `bash` to client filesystem/terminal methods when advertised.
- Expand managed LSP discovery to 25+ language/file types and run best-effort post-edit diagnostics inside the tool feedback loop.
- Add `siwah run --max-allowance` and enforce `agent.interactive_max_spend` in headless runs. `--ultra` now shares one budget across all attempts.
- Stream redacted `tool.progress` events from foreground shell commands, and return example envelopes for every event type from `/v1/events/schema`.
- Feed daemon run observations into the canary monitor for active Level 0/1 promotions and roll the harness repository back when configured thresholds are exceeded.
- Enforce `trace.max_events` per session by pruning older trace rows, and surface evolution events in the TUI.

### Changed

- `--ultra` buffers plain output per attempt, serializes labeled permission prompts, and adds `attempt` and `attempt_session_id` to JSON events.
- Automatic evolution is opt-in (`[evolution].auto` defaults to `false`) and requires `SIWAH_LIVE=1`; it spawns a bounded `siwah evolve --live --max-allowance <budget>` cycle and skips without consuming cooldown when live evaluation is off.
- Remove no-op settings `agent.self_check_min_steps`, `agent.max_retries`, and `subagents.max_depth`; unknown keys remain ignored for config compatibility.
- Return JSON-RPC errors for failed ACP prompts instead of `max_turn_requests`.
- Use the same platform asset names in the release build script as `install-tui`, fixing the Intel macOS naming mismatch.

### Fixed

- Make TUI reliability tests use the system temp directory instead of personal Windows paths, and align protocol event payload documentation with the emitters.

## [1.5.4] — 2026-12-11

### Added

- Preview tracked workspace changes before restoring or forking from a checkpoint. Open a linked checkpoint from `/turns`, or browse recent checkpoints with `/checkpoints`.
- Show Markdown link destinations and enable HTTP(S) and existing workspace-relative file links in terminals that support hyperlinks.

### Fixed

- Keep recent checkpoints available in chronological order, and hide selected-undo changes once the affected files match their starting snapshot.
- Keep subagent sessions out of the main session list, and add spacing between tool-only messages and the assistant text that follows them.

## [1.5.3] — 2026-12-10

### Added

- Open a subagent or background job row to inspect recent activity or output. The daemon keeps a bounded snapshot for clients that reconnect.

### Changed

- Subagents use the step limit in user configuration. The default has no step cap and keeps spending limits and stall detection active. Legacy `task` arguments still parse, and positive limits in existing config files remain in force.

### Fixed

- Wrap long Markdown table cells without dropping text and stack columns when space is tight.

## [1.5.2] — 2026-12-10

### Changed

- Show tool calls in compact, single-line rows. Shell previews shorten leading directory changes and reveal the full command when expanded.

### Fixed

- Remove blank space between tool-only assistant messages in both TUI layouts.
- Keep shell failure diagnostics visible when long output is collapsed or reaches the expanded display limit.

## [1.5.1] — 2026-12-07

### Added

- Ask for explicit workspace trust before the launcher starts the daemon or TUI. Consent is stored per canonical folder in `workspace-trust.json` under `SIWAH_HOME`; a corrupt or missing registry never grants trust, and consent does not change tool permissions or sandbox boundaries.

### Changed

- Messages sent during an active run now become steering corrections instead of a FIFO prompt. Attachments and empty corrections require an idle session; `/steer` and `/queue` are removed, while `/pending` recovers unapplied corrections and legacy pending inputs.
- Remove duplicate queue and usage chrome from the TUI activity bar and composer. The active-run footer keeps the mode, permission, context, and status information that remain actionable.

### Fixed

- Reject steering while a run is cancelling or the daemon is shutting down.
- Keep the draft and attachments in the editor when a running submission cannot be accepted.

## [1.5.0] — 2026-12-07

### Added

- Add the Zen TUI layout: a centered welcome composer, activity and context pulse lines, dock palette, floating dialogs, task flow, permission and question gates, and session navigation without a permanent top bar.
- Add terminal-style tool cards with copy controls, syntax-highlighted code and diffs, bounded large output, and clearer expand/collapse behavior.
- Add serialized session polling, resilient toast lifecycle handling, and draft preservation across dialogs, gates, resizes, and session switches.

### Changed

- Redesign the transcript around the composer dock. User prompts now render as a distinct prompt surface, assistant prose stays borderless, and task progress collapses to one flow row by default.
- Improve markdown rendering with syntax-highlighted fences, compact inline code, wrapped tables, and mermaid fallbacks.
- Remove the permanent top bar and move session, run, queue, context, and workspace status into the activity line and footer.
- Expand the default system prompt with detailed working discipline: determine scope from the request, prefer the smallest correct change, treat verification as read-only, report out-of-scope bugs separately, avoid editing tests to make checks pass, use dedicated tools, preserve user work, and do not commit unless asked. Unedited default prompts upgrade on the next launch; customized prompts are preserved.

### Fixed

- Allow safe environment templates such as `.env.example` while keeping `.env` and `.env.local` protected. Shell policy now ignores heredoc bodies and resolves `cd` paths, avoiding false denials for `/tmp/.env` and documentation/test heredocs.
- Detect long-running servers from the actual top-level command instead of scanning heredoc or test text. The bash tool now reports `policy`, `long_running`, `timeout`, and `exit_status` error kinds, appends command errors to the model-visible tool result, and defaults to a 300-second timeout with actionable retry guidance.
- Add prompt rules that forbid `.env` access and retrying denied access or failed commands unchanged.

## [1.4.9] — 2026-12-05

### Added

- Add the Netra provider preset with its Chat Completions and models endpoints, `NETRA_API_KEY` bearer auth, request label, reconnect policy, and live catalog discovery. The current catalog exposes DeepSeek V4.1 Flash and its opt-in uncensored variant.

## [1.4.8] — 2026-12-04

### Fixed

- The TUI now reloads `runtime.json`, health-checks the new endpoint, and reconnects when the daemon restarts on a different port. The launcher shares a daemon across TUI instances and stops it only after the last client exits.
- Add `/paste-image` so terminals that intercept clipboard shortcuts can still attach an image from the host clipboard.

## [1.4.7] — 2026-12-03

### Fixed

- Improve image paste across platforms: read the host clipboard through OpenTUI on Windows, macOS, Linux, and WSL, accept `Cmd+V` and `Ctrl+Shift+V`, detect image bytes without a MIME hint, and convert clipboard image paths into attachments.

## [1.4.6] — 2026-12-03

### Changed

- Raise the default subagent step budget from 8 to 24. The `task` tool now accepts a per-task `max_steps` override, with `0` meaning unlimited. Set `subagents.max_steps = 0` and `subagents.max_allowance = 0` to remove both caps.

## [1.4.5] — 2026-12-03

### Fixed

- Add a global language lock to the default and composed system prompt so long runs keep the user's language and do not drift into Chinese after tool output or context switches. Saved `profile.language` preferences are injected near the top of the prompt.

## [1.4.4] — 2026-12-03

### Added

- Reconnect and retry provider transport failures during a run instead of ending the session. Partial previews are reset before each retry, the backoff is configurable, and transport errors now include the exception type, model, host, and elapsed time.
- Add `reconnect`, `reconnect_max_attempts`, and `reconnect_max_delay_s` provider settings; `reconnect_max_attempts = 0` waits until the provider returns.

## [1.4.3] — 2026-12-03

### Changed

- Ctrl+C now only copies the current selection; Escape is the only run-cancel shortcut, and `/quit` is the only way to exit the TUI.

## [1.4.2] — 2026-12-03

### Changed

- Tag releases now build one wheel, publish it to PyPI, and reuse the same artifact for the GitHub Release.

## [1.4.1] — 2026-12-03

### Added

- Add `siwah skills add`, `update`, `remove`, `verify`, and `info` for installing third-party skills from GitHub, a Git URL, or a local directory.
- Record skill provenance in `.siwah/skills.lock.json` with the resolved commit, per-file SHA-256 hashes, license, and installer version.
- Add the opt-in `SIWAH_SKILLS_POLICY=locked` trust gate; `all` remains the 1.x default.

## [1.4.0] — 2026-12-03

### Added

- Load `AGENTS.override.md`, `CLAUDE.md`, user-level harness instructions, and project `.siwah/AGENTS.md` alongside the existing `AGENTS.md` chain.
- Support user and project `APPEND_SYSTEM.md`, user `SYSTEM.md`, and opt-in project `.siwah/SYSTEM.md` prompt overrides.
- Expand custom command arguments with `$1`–`$9`, `$@`, defaults, and slices.
- Discover project skills from `.agents/skills` and `.claude/skills`, and load skills explicitly with `/skill:NAME`.
- Support `@path` imports in instruction files and sticky user/project `RULES.md`.
- Discover nested `SKILL.md` files recursively, honor local ignore files, and parse Agent Skills `disable-model-invocation`, `license`, `compatibility`, and `allowed-tools` frontmatter.
- Allow a model profile `system.md` to replace the prompt template for that model.
- Support custom TUI theme JSON files from the harness and project directories, plus Obsidian Dark, Ivory Light, Classic Navy, and Terminal Native palettes.
- Add the document TUI as the default layout with no top bar, no role labels, a minimal adaptive composer, a quiet status footer, document-style dialogs, and inline permission blocks. `classic` remains available as a fallback.
- Render fenced Mermaid diagrams as Unicode terminal art.
- Add a project-grouped `/tree` session view and document-style dialogs in the default layout.
- Move permission requests into the transcript in the document layout.

### Fixed

- Persist a cancelled tool result when a run stops while a tool is waiting for approval or execution, so the next provider request does not receive an assistant `tool_calls` message without matching tool results.
- Emit `permission.resolved` with a denial reason when a pending approval is cancelled.

## [1.3.4] — 2026-11-30

### Changed

- Start the TUI and daemon without loading unrelated CLI commands.
- Show model and MCP pickers immediately while catalogs and connection checks load.
- Reuse recent model catalogs and probe MCP servers concurrently with a bounded limit.

### Fixed

- Remove the 8,000-character quick-note validation and route long or multiline `#` prompts to the agent.

## [1.3.3] — 2026-11-30

### Fixed

- Remove read-only Git object files during `siwah uninstall --purge` on Windows.

## [1.3.2] — 2026-11-30

### Fixed

- Publish the 1.3.1 reliability fixes to PyPI after a cross-platform type-check correction in the Windows shell helper.

## [1.3.1] — 2026-11-30

### Fixed

- Keep Windows shell prompts out of the TUI and clean up child processes when a command stops.
- Show cancellation progress and reconcile the run if its final event is missed.
- Protect installation files and credentials from agent tools and redact recognized credentials from tool output.
- Report corrupt session databases without retrying the daemon or rolling back code.

## [1.3.0] — 2026-11-30

### Added

- Preview and export sessions as Markdown, versioned JSON, or a checkpointed patch.
- Prepare session handoffs from recorded progress and verification.
- Read and edit Jupyter notebook cells and review changes with per-cell diffs.
- Preview and undo individual files or hunks from a checkpointed turn.
- Set an optional interactive task cap based on provider-reported allowance or cost.

### Fixed

- Reject reserved checkpoint paths case-insensitively on Windows.
- Refresh the changes dialog after applying a selected undo.
- Count usage reported before a provider retry or interrupted stream against the task cap.

## [1.2.0] — 2026-11-28

### Added

- Use language-server diagnostics, definitions, hover, and guarded rename tools.
- Add skill scripts/references/templates with path checks and authoring lint.
- Optionally review successful sessions in the background to capture lessons or skills.
- Schedule local jobs with explicit workspaces, locks, timeouts, and allowance caps.
- Summarize recall matches with the fast model while preserving source ids.
- List and read MCP resources and prompt templates through agent tools.
- Remove the TUI and optionally all local data with `siwah uninstall`, with a safe final package-removal step.

### Changed

- Check PyPI for uv tool updates and apply them with `uv tool upgrade siwah`.

## [1.1.0] — 2026-11-27

### Added

- Answer agent questions in an inline panel with suggested choices or a custom response.
- Follow subagent progress and background shell job status from the active session.
- Run one subagent in the background and resume the parent with its result.
- Deliver completed background jobs and subagents as resumable system notices.
- Ask several questions in one call and select multiple options per question.
- Download and verify the platform TUI binary on first launch from PyPI.
- Inspect live context, allowance, tools, background work, and verification with `self_status`.
- Record and search private experience lessons, and turn a session into a skill with `/learn`.
- Track skill usage and archive stale agent-created skills with a scheduled curator.
- Inspect the learned skill/lesson graph and evolution state with `/learned`.
- Review duplicate or conflicting memory and maintain a durable local user profile.

### Changed

- Base update notices on the latest release tag instead of the public branch head.
- Publish releases directly to PyPI; TestPyPI is no longer part of the release flow.

### Fixed

- Ask about unresolved requirements before editing when the user invites clarification.
- Keep pending questions and answers consistent across abort and reconnect races.
- Prevent a background job kill from masking a successful exit.
- Preserve question drafts while permission prompts overlap.
- Reject bidi and format controls in question text.

## [1.0.5] — 2026-11-26

### Added

- Configure remote MCP servers with a bearer token from an environment variable.
- Connect OpenRouter and eligible ChatGPT accounts through browser sign-in.
- Add provider presets and model discovery for DeepSeek and Command Code.

### Changed

- Refine terminal layout, focus, tool cards, permission panels, and session tabs.
- Use the available transcript width and give inline Markdown code a text-only accent.
- Preview theme colors in `/theme` and navigate hunks in expanded diffs.
- Accelerate mouse and trackpad scrolling through long transcripts.
- Build source installs and updates directly into the managed TUI binary directory.
- Start the daemon supervisor through a lightweight CLI entry point.
- Use provider-reported usage, cost, and model-specific reasoning options where available.

### Fixed

- Cancel active runs from the composer and permission prompt without waiting for daemon cleanup.
- Reinstall Python dependencies when updating a source checkout.

## [1.0.4] — 2026-11-25

### Changed

- Use the Hornbill mascot on the terminal welcome screen and in the public brand assets.

### Fixed

- Stop forcing a second self-check after an otherwise complete answer.
- Clarify in the default prompt that an unchanged file can be edited again after a successful write or edit.
- Run one verification pass for consecutive file edits in the same model turn.
- Run independent built-in file reads and searches concurrently when tool hooks are inactive.
- Show when end-of-session hooks are running in the TUI.
- Stop stalled interactive runs that repeatedly receive identical local read results.
- Drain stdio MCP subprocess pipes at shutdown and enforce a response deadline when
  a server sends unrelated messages.
- Classify verifier outcomes using the pre-edit baseline and the actual check results.
- Search project history, including compacted messages, and open a bounded message window.
- Search the full skill catalog in build and plan modes with `skill_list`.
- Review net turn diffs with `/changes` and workspace diffs with `/changes workspace`.
- Restore drafts, cursor position, and attachments per session tab.
- Show the active verifier or hook phase and elapsed time in the TUI.
- Record matched pre- and post-promotion run observations for manual canary review.
- Compare two replay reports per task, with pass outcomes, time, and allowance deltas.
- Send a correction to an active task with `/steer` or queue a separate task with `/queue`.
- Apply steering before dispatching another tool and verify edits already completed.
- Use `/pending` to manage the session queue and recover unapplied corrections.
- Keep queued prompts when a workspace is busy and stop dispatching them at shutdown.
- Preserve tool outcomes and timings after reopening a session, including skipped calls.
- Keep the queue count visible in narrow terminals and click it to open `/pending`.
- Search messages, file paths, and tool output in the current session with `/find`.
- Inspect wall-time spent on model calls, permissions, tools, checks, checkpoints,
  and hooks with `/timing`.
- Load the Changes file list before fetching individual patches.
- Detect alternating or cycling reads that return identical results.
- Keep workspace change review inside the session repository and support repositories with no commit yet.
- Require the agent to acknowledge pre-existing verifier failures instead of accepting an "all tests pass" claim.
- Remove a recovered unapplied correction from `/pending` after sending or editing it.
- Terminate an MCP server that finishes starting after shutdown.
- Treat allowance-skipped tool calls as skipped instead of failed.
- Ignore compaction usage when matching canary observations to the actual model.
- Compare heldout evaluation reports by aggregate metrics.

## [1.0.3] — 2026-11-23

### Fixed

- Proposal calls now use the model profile's `max_output` instead of a fixed
  16k cap, with one repair retry when the model returns non-JSON or truncated
  JSON. This covers candidates that rewrite a full prompt file instead of a
  small fragment.

### Added

- `SIWAH_EVOLVE_MAX_TOKENS` overrides the proposal output ceiling. A positive
  integer sets an explicit cap; `none` or `0` omits `max_tokens` and uses the
  provider default.
- Generic OAuth 2.1 support for streamable HTTP MCP servers: protected-resource
  and authorization-server discovery, authorization code + PKCE, dynamic client
  registration, device flow, refresh, and token storage under
  `~/.siwah/mcp-auth/` with mode 600.
- `siwah mcp auth`, `siwah mcp logout`, and `siwah mcp status`.
- Declarative plugin bundles for skills, commands, subagents, hooks, and MCP
  servers, with `siwah plugin install/list/info/enable/disable/remove`.
- `public/docs/PLUGINS.md` and MCP OAuth documentation.

### Changed

- MCP server configuration accepts `auth = "oauth"`, `scopes`, `client_id`, and
  `client_secret_env`. A static `Authorization` header is rejected when OAuth is
  enabled.
- GitHub Release pages are generated from the matching version section only;
  `scripts/release_notes.py` extracts it from `CHANGELOG.md`.
- `AGENTS.md` now requires explicit maintainer approval before any version bump,
  tag, GitHub Release, or TestPyPI/PyPI publication.

## [1.0.2] — 2026-11-22

Patch release for live evolution and installation ergonomics.

### Fixed

- Evolution error messages now show the exact PowerShell and bash environment
  syntax for `SIWAH_LIVE`; passing `SIWAH_LIVE=1` as a command argument is
  explained instead of looking like a usage error.
- A privacy preflight failure no longer consumes a cycle or starts a cooldown.
  `siwah evolve --reset-cooldown` clears a cooldown left by older failed
  preflights without resetting daily cycle or allowance accounting.
- Candidate parsing normalizes common model drift (`scope: "agent"`, string
  evidence, string level/paths) and retries one schema repair before failing.
- Re-probing a model preserves an existing privacy assertion instead of silently
  clearing it.

### Added

- `siwah models privacy <provider/model> --training false|true|unknown` records
  the human privacy assertion required by live evolution.
- `siwah models list` shows the `training` status and `siwah models probe`
  reports `training=unmarked` with the exact remediation command.
- PyPI installation instructions, including the separate TUI binary and
  `SIWAH_TUI_BINARY` fallback.

### Changed

- Evolution, CLI, configuration, security, and troubleshooting docs now cover
  live prerequisites, privacy profiles, cooldowns, candidate repair, and the two
  expected TUI binary locations.

## [1.0.1] — 2026-11-19

Patch release for the public install and release pipeline.

### Fixed

- The Windows and Unix bootstraps detect a pre-public checkout with unrelated
  history and print a clear migration message instead of a raw fast-forward
  error.
- Release checksum generation no longer includes `SHA256SUMS` in its own hash
  list.

### Changed

- The README terminal preview inlines SVG text styling so it renders
  consistently on GitHub and image proxies.

## [1.0.0] — 2026-11-19

First public release.

### Added

- A local Python daemon with a FastAPI HTTP + SSE API, SQLite session storage,
  and a versioned protocol.
- An OpenTUI + Solid terminal interface with streaming Markdown, tool cards,
  unified and split diffs, task progress, session tabs, image paste, persisted
  prompt history, five themes, and a `NO_COLOR` mode.
- A headless `siwah run` command with plain and NDJSON output.
- An Agent Client Protocol v1 stdio bridge for editors.
- Configuration-driven providers over OpenAI Chat Completions-compatible
  endpoints, with live model discovery, capability probes, role routing,
  fallback models, and per-step allowance accounting.
- File, edit, search, shell, web, todo, repository-map, symbol, reference,
  memory, skill, recall, tool-output, subagent, job, and MCP tools.
- Layered memory and an editable, git-backed harness for prompts, tool guidance,
  skills, commands, subagents, hooks, profiles, and MCP configuration.
- Project-local overrides under `<repo>/.siwah/` and `AGENTS.md` discovery.
- Permission modes (`ask`, `auto-edit`, `yolo`), per-tool/path/command rules, a
  default secret deny list, and catastrophic-command denial.
- An application-level path guard with protected source and evaluation paths.
- An opt-in Docker or bubblewrap command sandbox with an explicitly
  non-isolated local fallback.
- Shadow-git checkpoints, `/undo`, `/rewind`, fork-from-checkpoint, and a
  checkpoint browser.
- A project verifier with language auto-detection and a bounded repair loop.
- Read-only plan mode and `/execute-plan`.
- Context pruning, large-output offload, structured compaction, and a live
  context meter.
- Parallel best-of-N attempts in git worktrees (`siwah run --ultra`).
- Evaluation suites: 30 golden tasks, 3 public heldout samples, and 3 traps;
  mock and live modes; T0–T3 tiers; baseline comparison; report export.
- Evolution Levels 0–2 with a safety gate, worktree review for core patches,
  diff limits, budget governor, canary monitor, tags, rollback, and a
  hash-chained audit trail.
- A protected kernel manifest, a supervisor with HMAC boot proofing, healthy
  boot tags, and automatic rollback after two failed boots.
- Source bootstrap installers for Windows and macOS/Linux, a compiled TUI
  binary, a wheel, checksums, and a TestPyPI verification path.
- Public documentation for setup, configuration, the CLI, architecture, the
  protocol, the SDK surfaces, evaluation, evolution, security, terminal support,
  development, releasing, and troubleshooting.

### Changed

- The public install path uses `github.com/zidanmubarak/siwah` on `main` and does
  not require a GitHub login.
- The source bootstrap keeps an editable checkout so `/update` can fast-forward
  and rebuild the TUI.
- Version `1.0.0` is the first public package; TestPyPI is used for release
  verification before final PyPI publication.

### Security

- Provider keys are stored in `~/.siwah/auth.json` with mode 600 and are read
  from the environment first.
- The daemon writes a per-start bearer token to `~/.siwah/runtime.json` with mode
  600 and binds loopback by default.
- The supervisor's one-boot nonce is never written to `runtime.json`.
- Memory and skill writes reject credential-like content; recall results are
  redacted.
- Updates use the normal git credential helper, refuse dirty checkouts, and never
  embed a GitHub token.

### Known limitations

- The path guard is application-level. A malicious `bash` command can escape the
  workspace unless the opt-in sandbox is enabled.
- Only the OpenAI Chat Completions-compatible provider family is implemented.
- Evolution canary sampling and automatic post-session rollback are not
  end-to-end.
- Level 2 recovery from a delayed daemon boot failure is not fully journaled.
- ACP is minimal: text prompts only, no client permission dialogs, no
  `loadSession`, no filesystem or terminal methods.
- macOS Terminal and iTerm2 are not verified.
- The full heldout suite is distributed separately from the public repository.
- Some model-specific harness overlays may not resolve consistently through the
  gate and loader.
- A wheel install does not include the TUI binary or evaluation fixtures.

## 0.9.x — pre-release series

The 0.9.x line was the final pre-1.0 development series. It introduced:

- the Python core loop, session storage, provider streaming, tool calls, and
  accounting;
- the OpenTUI + Solid terminal interface, including the streaming transcript,
  tool cards, diffs, panels, themes, and compiled TUI binary;
- checkpoints, the verifier, plan mode, context compaction, and tool-output
  offload;
- subagents, MCP, hooks, background jobs, custom commands, memory, and skills;
- the command sandbox, best-of-N worktrees, and the ACP bridge;
- evaluation suites and the evolution gate, canary, budget, and rollback work;
- kernel protection, the manifest, audit chain, and supervisor;
- release artifacts and a TestPyPI-first packaging flow.

These builds were distributed for testing and are superseded by 1.0.0. They are
not supported for new installs.

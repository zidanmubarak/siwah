# siwah TUI

OpenTUI + Solid terminal interface for the siwah daemon.

## Run

```bash
# from the repository root
uv run siwah                 # launcher: starts the daemon if needed, then the TUI
# or with an existing daemon
uv run siwah serve           # in one terminal
SIWAH_SERVER=http://127.0.0.1:8765 SIWAH_TOKEN=<token> \
  bun --conditions=browser ui/tui/src/index.tsx
```

The launcher uses `ui/tui/dist/siwah-tui[.exe]` when it exists, otherwise Bun
source. It requires Bun 1.3.14+ (or a compiled binary) and a terminal. Use
`siwah run "<prompt>" --ui plain` when no terminal is available.

Build the compiled binary with `bun run build` (see `build.ts`). It must use
`Bun.build` with `@opentui/solid/bun-plugin`; plain `bun build --compile`
breaks Solid reactivity because Bun's JSX transform evaluates expressions once.
The build bundles the current platform's OpenTUI native package and externalizes
the others, so compiled output targets Windows, macOS and glibc Linux. On musl,
run the Bun source instead.

An installed wheel does not include the TUI binary. The launcher searches
`SIWAH_TUI_BINARY`, `~/.siwah/bin/siwah-tui[.exe]`, the executable directory,
PATH, and the repository `ui/tui/dist`; place the release binary in
`~/.siwah/bin` or set the override. The wheel-only fallback is
`siwah run "..." --ui plain`.

Environment:

| Variable | Purpose |
|---|---|
| `SIWAH_SERVER`, `SIWAH_TOKEN` | Explicit daemon endpoint and local token |
| `SIWAH_HOME` | Isolated `~/.siwah` directory (tests and demos) |
| `SIWAH_SESSION` | Open this session at startup |
| `SIWAH_WORKSPACE` | Workspace for sessions created by the TUI |
| `SIWAH_THEME` | Built-in or custom theme name; the document layout defaults to `obsidian-dark` (`siwah-dark` and `siwah-light` are also built in) |
| `NO_COLOR` | Selects the `mono` theme |

## Features

- Streaming Markdown with a safe inline parser (nested emphasis, code spans,
  backslash escapes, identifier-safe underscores, links, and images),
  hierarchical headings, ordered/unordered/task lists, quotes, and fenced code
  with concise labels. Tables wrap cells by display width and stack when narrow;
  fenced `mermaid` blocks render as Unicode art when they fit and fall back to a
  framed source with a width notice.
- Syntax-highlighted code and `read_file` output across common languages,
  including multi-line strings, block comments, and template literals.
- Streaming tool cards: a humanized command/path summary (never raw argument
  JSON), an 8-line preview, and header-click expansion per card (up to 1,000
  lines); expanded shell output has a copy control. Output is sanitized for
  ANSI/OSC/control sequences, JSON output is pretty-printed and copyable, live
  progress is bounded, and status glyphs distinguish running, ok, error,
  cancelled, and skipped. Diff-like shell output renders as an embedded
  syntax-colored diff with file headers and `+`/`-` counts, and expanded `next`
  cards show a clickable `▾ collapse` control at the bottom so a long diff can
  be closed without scrolling back to its header. One-line reasoning is plain
  text without a fold; collapsed multi-line reasoning shows its line count.
- Expanded tool cards render output inline up to 1,000 lines (200 in compact
  actor timelines, 600 diff rows) with an omitted-lines notice; failed tool
  cards print a shared error/output message once.
- Next document layout: the shell is capped at 132 content columns (136 for the
  dock) and centered on wider terminals. The welcome screen shows the hornbill
  mark, version-only meta, and contextual setup hints inside the welcome body;
  long replies collapse with an expand control and expanded tools separate from
  the next reply. Transcript `YOU`/`SIWAH` labels are gone and messages and tool
  rows share one left inset; consecutive tool-only steps stack without blank
  gaps. A compact single-row footer shows context usage, effort, and workspace
  state, adding a second row only for transient notices such as connection
  loss, high context, or ChatGPT plan; runtime activity, provider retries,
  cancellation cues, and background work live in the activity bar above the
  composer. The footer keeps labeled controls readable on short terminals and
  in monochrome/`NO_COLOR` output.
- Activity inspector (`/tasks`): lists daemon task records with type, status,
  elapsed time, and latest progress, with a detail pane and child-session link.
  Enter or `o` opens paged output (`↑`/`↓`, `j`/`k`, Page Up/Page Down,
  Home/End, `r` reload, Enter or `m` load more) up to 1,000,000 characters and
  falls back to the stored preview when output is unavailable. `t` opens the
  full child transcript on agent tasks (notifying when none exists), `c` stops
  a cancellable background task only after daemon confirmation (keeping the
  task and reloading when cancellation is unsupported or unconfirmed), and `r`
  reloads the list. Empty, narrow, and uncancellable states are handled.
- Buddy companion (`/buddy [question]`): optional and disabled by default. The
  dialog is titled `buddy · read-only companion` and states that Buddy cannot
  edit files or call tools. When enabled, it keeps up to six local turns,
  sends bounded history/context, shows a static pixel hornbill with labeled
  idle/thinking/success/caution/muted states (compact or text fallback on
  narrow terminals, never animated), retries retryable failures with the
  question kept, and offers `Alt+H` / "Hand off to main agent" to copy a
  delimited advice brief into the composer without sending it. Local Buddy
  notifications for task and verifier activity are off by default, respect
  `muted`, `notifications`, `notification_frequency`, deduplication, and
  suppressed while typing or in a dialog; disabled Buddy makes no model calls.
- Custom motion language: a `▁▂▃▄` dune pulse for running tools and reasoning,
  and a moving sand wave beside the model in the status bar while a run is
  active.
- Status bar and footer: the classic footer keeps mode and permission visible
  while fitting model, connection, context, effort, and ChatGPT plan fields when
  they fit; the `next` footer stays on one row with context percent/size,
  effort, and workspace unless a notice needs room. Context percentages round
  consistently across the summary, pulse, cost dialog, and footers, and plan
  notices appear in both layouts. Context usage appears in the composer stats
  and footer; `/cost` reports tokens, allowance, and cost.
- Multi-line prompt; Enter send; Ctrl+N newline (Shift+Enter where the terminal
  reports it, plus Alt+Enter and `\`+Enter fallbacks); `↑` recalls the last
  prompt and Ctrl+R opens the full history;
  `/` fuzzy command palette; `@` workspace file completion;
  `!` direct shell; `#` quick memory note; Tab build/plan; Ctrl+P command palette;
  Ctrl+R history. Esc cancels an active run while keeping the draft, dismisses
  an inline picker without clearing the draft, or clears a selection/draft on
  subsequent presses. Double Esc within 500 ms opens rewind only when idle with
  an open session and no active picker, draft, dialog, permission, or question.
  Ctrl+C copies a transcript or prompt selection and never exits. Use `/quit`
  to exit siwah. Click a tool card header to expand or collapse it.
- Image paste: Ctrl+V, Cmd+V, or Ctrl+Shift+V reads the host clipboard when the
  terminal forwards it; binary image paste and pasted image paths also work. If
  the terminal intercepts the shortcut, run `/paste-image` or paste the image
  path as text. Image chips wrap at the real composer width, removing one
  preserves surrounding draft whitespace, and the tiny-terminal warning stays on
  one row. The selected model must accept image input for the image to be
  analyzed.
- Inline permission panel above the prompt with command/diff preview and
  once/session/always/deny choices; it does not cover the transcript. It shows a
  submitting state while awaiting approval, ignores repeat actions, labels the
  effective cancel key, keeps long wrapped previews bounded with a disclosure,
  and attributes requests from child subagents. Question panels keep a stable
  windowed option list with a selected/total counter and wheel scrolling, scroll
  long questions and option descriptions with PageUp/PageDown and overflow cues,
  and show child attribution.
- Panels use a visible modal border, wheel-scrollable windowed lists with range
  cues, consistent header/Esc close and nested back navigation, and retryable
  resource errors (`r`). The compact `/connect` dialog scrolls and its account
  rows are clickable; unavailable model providers report their error instead of
  ignoring selection; the update badge is clickable.
- Two-column model and session lists with ellipsis and no mid-word wrapping.
  Model rows show the model id plus provider/context/output/tools/privacy/pricing;
  session rows show relative time, model, and workspace name. Sessions are
  project-scoped by default; Tab in `/sessions` toggles all projects.
- Prompt history is persisted per project, so Ctrl+R survives restarts and
  imports prompts from the last opened project session.
- Diffs default to unified below 120 columns and side-by-side at 120+ when the
  content area is at least 100 columns wide. Click the mode label to cycle
  `auto`/`unified`/`split`; the label explains when split needs 100+ columns.
  Split headers and wrapped continuation lines align with code columns, hunk and
  metadata rows use full-row styling, multi-file patches show per-file headers,
  `[`/`]` navigate hunks, counts reflect displayed rows, and output truncates at
  600 displayed rows with a notice.
- `@` file completion works before the first session; the launcher pins the
  workspace to the directory where `siwah` was invoked.
- Long transcripts render the latest 180 messages first, with a clickable
  earlier-messages row to load older pages. The activity line above the composer
  carries run state, retry and cancellation cues, active background work, and
  the scroll percentage and any off-screen run notice while scrolled away.
- Live todo/plan dock shows progress, the current task, and status; it hides
  itself once every task is done. Click the dock header to expand or collapse it
  (or open `/todos` when the terminal is too short), overflow shows
  `+N more · scroll`, and `/todos` opens the full filterable list.
- `/connect` lists configured providers, explains where provider config lives,
  and masks typed or pasted API keys as `*` (the key is never rendered).
- Panels: sessions, models, cost, checkpoints, skills, memory, agents, tasks,
  buddy, connect, doctor, theme. Model lists include context/output, tool
  support, privacy and pricing hints; providers that fail are shown as
  unavailable instead of silently disappearing. Resource dialogs show
  retryable errors instead of indefinite loading, nested dialogs close back to
  their parent list, and the command palette and inline completion menus
  support wheel navigation. The help overlay lists the current panel set
  (`/skills /memory /mcp /agents /tasks /buddy /connect /doctor /theme`) and
  the command palette omits removed legacy commands.
- Nine built-in themes: `siwah-dark`, `siwah-light`, `obsidian-dark`,
  `ivory-light`, `classic-navy`, `tokyo-night`, `solarized`,
  `terminal-native`, and `mono`. The document layout defaults to `obsidian-dark`
  when no theme is configured. Information always has a text or symbol channel,
  not only color. Concrete built-in palettes meet WCAG AA contrast for text,
  syntax, Markdown, diff, selection, and badge pairs, and modal borders use a
  boundary color at 3:1 or more against their surface; 256/16-color terminals
  get palette-approximated colors that keep diff/selection surfaces distinct
  and foregrounds readable. `mono` and `terminal-native` leave default text,
  background, and surface colors to the terminal; `mono` badges use inverse
  terminal-default text and overlays in both themes use terminal-default fills,
  so contrast follows the terminal's own palette rather than assuming a dark
  background. `NO_COLOR` selects `mono`.
- Subagents and background work: child activity is linked to its originating
  `task` or `team` call, labeled with the child description, and keeps a bounded
  trace (nested tools, messages, jobs, progress, errors, and permission/question
  events). Hydrated `tool_activity` snapshots restore descriptions, start order,
  traces, structured event timelines, and child permission/question attribution.
  Expanded tool cards render the structured timeline for linked subagents and
  background jobs: child assistant messages and completion reports render as
  Markdown, tool entries show summarized calls with expandable output (up to 200
  lines), errors, and duration, job entries show the command, status, line
  count, exit code, and output tail, diffs render embedded, and errors, budget
  notices, and permission/question events render as info, warning, or error
  notices. When a snapshot has no structured events, the card falls back to the
  bounded legacy trace (up to 200 recent lines). Unlinked background actors are
  tracked separately; completed ones (such as background review) render
  transient sanitized completion cards in the transcript without adding a
  persisted transcript message, and their completion cards can expand the same
  activity timeline. Persisted background results render as structured cards,
  and the activity bar shows a summary of active background work while idle.

`/skills` lists harness skills and opens their full body; `/memory` shows user,
project, and quick memory; `/init` creates `<repo>/.siwah/project.md`; and `#`
appends a quick note through the daemon. `/checkpoints` lists the shadow-git
snapshots; Enter opens a confirmation, `f` forks the session from that
checkpoint, and `/undo` or `/rewind` restores an earlier state. `/compact`
persists a structured context summary. `/plan` switches to read-only plan mode;
the run writes `<repo>/.siwah/plan.md`, which the user can edit, and
`/execute-plan` sends that file back for build-mode execution.

## Providers

On first run the daemon writes `~/.siwah/harness/config.toml` with `opencode-go` and
`openai` templates. `/connect` lists those providers; selecting one stores the
key in `~/.siwah/auth.json` and models are read from the live endpoint. No
manual TOML edit is needed. If an already-running daemon has an empty provider
map, open `/connect` and press Enter to create the defaults.

## Configuration

Optional `~/.siwah/harness/tui.json` (or `SIWAH_TUI_CONFIG`) overrides keybinds
and the startup theme:

```json
{
  "theme": "siwah-dark",
  "keybinds": {
    "palette": "ctrl+p",
    "history": "ctrl+r",
    "help": "?",
    "mode": "tab",
    "cancel": "escape",
    "copy": "ctrl+c"
  }
}
```

Missing or invalid values fall back to the defaults. Custom themes accept
three- or six-digit hex colors and `transparent` for the 36 theme tokens
(including syntax, Markdown, diff hunk/meta, and badge foregrounds). `NO_COLOR`
selects the `mono` theme, and 256/16-color terminals get palette-approximated
colors.

## Tests and benchmarks

```bash
cd ui/tui
bun install
bun run typecheck
bun run lint
bun run test                 # snapshots + resize/paste/typing + 10k inline output
bun run build                # compiled binary; needs the OpenTUI Solid plugin
bun run bench                # streaming frame/echo/resize metrics
```

Runtime warnings are written to
`$SIWAH_HOME/logs/tui-warnings.log` (default `~/.siwah/logs/tui-warnings.log`)
instead of stderr, so they cannot overwrite the prompt.

`docs/TERMINAL-SUPPORT.md` records the terminal coverage that could be verified
on development machines. `assets/terminal-preview.svg` is a static preview, not
a recording, and may not match your font, theme, or terminal.

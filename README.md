<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="assets/logo-light.svg">
    <img src="assets/logo-light.svg" alt="siwah wordmark with the Hornbill mascot" width="320">
  </picture>
</p>

<p align="center">
  <strong>A self-improving terminal coding agent harness.</strong><br>
  Plan, build, verify, and evolve in one local session.
</p>

<p align="center">
  <a href="https://github.com/zidanmubarak/siwah/actions/workflows/ci.yml"><img src="https://github.com/zidanmubarak/siwah/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-green.svg" alt="License: MIT"></a>
  <a href="https://www.python.org/downloads/"><img src="https://img.shields.io/badge/python-3.11%2B-blue.svg" alt="Python 3.11+"></a>
  <a href="https://bun.sh/"><img src="https://img.shields.io/badge/bun-1.3.14%2B-black.svg" alt="Bun 1.3.14+"></a>
</p>

> **Status:** `1.7.0` is the current version. The source bootstrap is the
> primary install.

**siwah** is a coding agent that runs in your terminal. A local Python daemon
owns sessions, tools, provider calls, permissions, checkpoints, and accounting.
A TypeScript terminal UI renders the work, while a headless runner and an Agent
Client Protocol (ACP) bridge speak to the same daemon.

The harness is editable: prompts, tool guidance, skills, commands, subagents,
hooks, and model profiles live in a git-backed directory under `~/.siwah/`.
siwah can improve that data through an evaluation-gated evolution loop, and can
gate patches to its own core code. The kernel, evaluation fixtures, and recovery
paths are protected from the agent. It is local-first: no hosted service, no
telemetry, and no hardcoded model IDs, prices, or limits.

![The siwah document layout with a flowing transcript, tool blocks, inline permission, adaptive composer, and two-line footer](assets/terminal-preview.svg)

## Features

- **Workflow:** streaming agent loop, file/edit/search/shell/web tools, verifier
  with repair loop, checkpoints, undo/rewind/fork, plan mode, compaction,
  offload, queueing, memory, recall, `/context` breakdown, and HTML/JSONL/JSON/
  Markdown session export.
- **Research tools:** `web_search` (Tavily, Brave, SearXNG, DuckDuckGo),
  `web_fetch`, `view_image` for vision models, `read_pdf` for text PDFs,
  `browser` for local Chrome automation, `execute_code` for programmatic tool
  calling, and optional post-edit LSP diagnostics.
- **Multi-agent:** background subagents, `siwah workflow` DAGs, and a shared
  team board with `team` tool tasks, teammate spawning, and inter-agent
  messaging; open `/agents` in the TUI to inspect the board.
- **Review and isolation:** `siwah review` with Markdown/JSON/SARIF output,
  read-only review tools, GitHub PR workflow, persistent session worktrees
  (`siwah run --worktree`, `siwah worktree`), declarative parallel multi-agent
  workflows (`siwah workflow`), a local `siwah benchmark` harness for verified
  coding tasks, and conversation branches with `/tree` lineage and `/summary`.
- **Terminal:** OpenTUI + Solid document layout, flowing Markdown transcript,
  compact tool cards, semantic diffs, inline permission, adaptive composer,
  two-line status footer, Mermaid art, session tree, image paste, custom themes,
  `NO_COLOR`, and persisted history. `--ui plain` is the no-Bun fallback.
- **Providers:** OpenAI Chat Completions-compatible endpoints (including Azure
  OpenAI `api-key` and GitHub Copilot presets), native Anthropic Messages, native
  Gemini and Vertex AI Gemini, OpenAI Responses (ChatGPT plan or API key), and
  local Ollama/LM Studio presets; live model discovery, `/connect`, capability
  probes, role routing, fallback, effort, prompt caching, and per-step
  allowance accounting.
- **Safety:** `ask`/`auto-edit`/`yolo`, permission profiles (`read-only`, `ci`,
  `unattended`, `network-off`, `no-secrets`), domain-aware rules and
  `siwah policy test`, path guard, secret deny list, in-process secret broker
  for literal provider credentials, taint warnings for untrusted tool output,
  catastrophic-command denial, opt-in Docker/bubblewrap/Seatbelt/Windows
  Job/WSL sandbox, `siwah sandbox check`, kernel manifest, supervisor rollback,
  dirty-repository refusal, and local SBOM generation/signing (`siwah sbom`).
- **Extensibility:** editable prompts, guidance, skills, commands, subagents,
  profiles, hooks, and MCP; plugin installs from directories, zips, GitHub
  repositories, URLs, or catalogs with source/checksum verification, capability
  warnings, `plugin update`, and Claude Code bundle conversion; safe subprocess
  and optional external-wasmtime extensions with JSON-RPC capability manifests
  (`siwah extension`), exposed as permission-checked agent tools; skill catalogs
  for search and install; project overrides under `.siwah/`; background jobs.
- **Third-party skills:** `siwah skills add owner/repo --skill NAME` installs
  a project skill with a provenance lockfile; `SIWAH_SKILLS_POLICY=locked` is
  an opt-in trust gate for unmanaged project skills.
- **MCP auth:** stdio and streamable HTTP servers, generic OAuth 2.1 discovery,
  PKCE, dynamic client registration, device flow for headless sessions, refresh,
  and tokens stored outside `mcp.json`.
- **Plugins:** declarative bundles of skills, commands, subagents, hooks, and MCP
  servers; no Python code is imported. Install with `siwah plugin install`.
- **Evaluation:** golden, heldout, and traps; mock and live modes; T0–T3 tiers;
  evolution Levels 0–2 with budget, canary, tags, rollback, and audit.

## Terminal UI

The default TUI is a single-column document layout. The top bar and per-message
role labels are gone; the transcript flows directly, tools keep a compact
left rule and expandable output, and permission requests appear inline.

- The composer starts as one line and grows with wrapped input, capped and
  scrollable for long prompts.
- Usage, context, model, mode, permission, repository, and shortcuts live in a
  separate two-line footer.
- `Ctrl+P` opens the command palette; `/tree` shows conversation branches
  and fork lineage, and `/summary` summarizes the active branch.
- `/theme` switches between nine built-in palettes (Obsidian Dark is the
  document-layout default; also Ivory Light, Classic Navy, Terminal Native,
  Tokyo Night, Solarized, Siwah Dark, Siwah Light, and NO_COLOR mono) and custom
  JSON themes. Built-in palettes meet WCAG AA contrast, and 256/16-color
  terminals get readable palette-approximated colors.
- `SIWAH_TUI_LAYOUT=classic` or `"layout": "classic"` in
  `~/.siwah/harness/tui.json` restores the previous shell.
- Fenced `mermaid` blocks render as Unicode terminal art when they fit.

## Requirements

- Python 3.11+ and [uv](https://docs.astral.sh/uv/)
- [Bun](https://bun.sh/) 1.3.14+ for the TUI from source (a compiled binary does
  not need Bun)
- Git for checkouts, checkpoints, and updates
- A provider supported by one of the built-in adapter families (or an
  OpenAI Chat Completions-compatible endpoint)

## Install

The bootstrap installs `uv` and Bun when missing, clones siwah to
`~/.siwah/src`, installs the editable `siwah` tool, and builds the TUI binary.

Windows PowerShell:

```powershell
irm https://raw.githubusercontent.com/zidanmubarak/siwah/main/scripts/install/bootstrap.ps1 | iex
```

macOS/Linux:

```bash
curl -fsSL https://raw.githubusercontent.com/zidanmubarak/siwah/main/scripts/install/bootstrap.sh | bash
```

Open a new terminal and run `siwah`. The checkout in `~/.siwah/src` is what
`/update` and `siwah update --apply` fast-forward.

The editable install keeps the TUI source discoverable, so `/update` can
fast-forward the checkout and rebuild the binary. The compiled TUI is written to
`ui/tui/dist/siwah-tui[.exe]` and is found automatically. For a manual checkout,
see [Getting started](docs/GETTING-STARTED.md). The source checkout remains the
primary install for `/update`. See [Releasing](docs/RELEASING.md).

### PyPI

```bash
uv tool install siwah       # recommended
# or: pip install siwah
```

The wheel contains the CLI, daemon, and evaluation engine, but not the
platform-specific TUI binary. On the first interactive launch, `siwah` downloads
the matching `siwah-tui-<platform>-<arch>` asset from the release and verifies
its SHA256 checksum. You can also run `siwah install-tui`, place the binary in
`~/.siwah/bin/` (Windows: `siwah-tui.exe`), or point `SIWAH_TUI_BINARY` at it.
Without a binary, `siwah run "..." --ui plain` works; a source checkout can
also run the TUI with Bun.

PyPI installs update with `uv tool upgrade siwah` or `pip install -U siwah`.
`/update` applies only to the editable source checkout installed by the
bootstrap. Evaluation from a wheel needs `SIWAH_EVAL_DIR` pointing at a source
checkout's `evals/` tree.

## Quickstart

Start the TUI with `siwah`. The launcher starts the daemon through the
supervisor if needed. Run `/connect`, choose a provider, and paste the API key
(stored in `~/.siwah/auth.json`, mode 600). Run `/models`, choose a model, and
send a task such as: `Find the failing test, explain the cause, and fix it.`

For headless use:

```bash
siwah run "Fix the failing test in this repo" --permission auto-edit
siwah run "Summarize the project" --json
siwah run "Plan the refactor" --effort high --model opencode-go/<model-id>
```

`siwah run` uses `ask` by default. In a non-interactive environment, pass
`--permission auto-edit` for file edits or `--permission yolo` for shell
commands too. `--auto` and `--bypass` alias `yolo`; the path guard and
catastrophic-command denial remain active.

Add providers and role targets in `~/.siwah/harness/config.toml`; siwah writes
`opencode-go` and `openai` templates on first run. Restart siwah after editing
provider or role settings. Credentials come from the configured environment
variable first, then the auth file. Legacy `~/.siwah/config.toml` files are
migrated on first load. See [Configuration](docs/CONFIGURATION.md).

## MCP and plugins

Add a remote MCP server without OAuth:

```bash
siwah mcp add context7 --url https://mcp.context7.com/mcp
siwah mcp test context7
```

To use GitHub's hosted MCP server, set `GITHUB_PAT_TOKEN` in your launch
environment to a [GitHub personal access token](https://github.com/settings/personal-access-tokens),
then run these commands. The hosted server requires only HTTPS access from Siwah.

```bash
siwah mcp add github --url https://api.githubcopilot.com/mcp/ --bearer-token-env-var GITHUB_PAT_TOKEN
siwah mcp test github
```

Use `--force` on the add command to replace an existing local `github` entry.
Relaunch Siwah from the environment with the token, then open `/mcp`.

For servers that advertise OAuth, use `auth=oauth` and complete the login once:

```bash
siwah mcp add context7-oauth --url https://mcp.context7.com/mcp/oauth \
  --auth oauth --scope profile --scope email
siwah mcp auth context7-oauth          # add --device on a headless/SSH host
siwah mcp list                          # oauth=authenticated
```

Discovery, PKCE, dynamic client registration, refresh, and device flow are
generic. Tokens are stored in `~/.siwah/mcp-auth/<server>.json` with mode 600,
not in `mcp.json`. See [Configuration](docs/CONFIGURATION.md#mcp-servers).

Plugins bundle harness data and MCP servers:

```bash
siwah plugin install ./my-plugin
siwah plugin list
```

They are declarative; hooks still execute commands, so install only trusted
bundles. See [Plugins](docs/PLUGINS.md).

Third-party skills install per project with a lockfile:

```bash
siwah skills add owner/repo --skill async-python-patterns --yes
siwah skills verify
siwah skills update async-python-patterns --check
```

The installer copies files only; it never runs skill scripts. The lockfile at
`.siwah/skills.lock.json` records the resolved commit and per-file hashes. Set
`SIWAH_SKILLS_POLICY=locked` to hide unmanaged project skills from the automatic
index. See [Skills](docs/SKILLS.md).

## Permissions

| Mode | File edits | Shell and network | Typical use |
|---|---|---|---|
| `ask` | prompt | prompt | Interactive work; the default |
| `auto-edit` | allow | prompt | Agent-driven refactors with a human watching |
| `yolo` | allow | allow | Deliberate unattended runs |

In the TUI, `/permissions` cycles the modes; `AUTO` appears in `yolo`.
`siwah --allow-all` (alias `--bypass`) starts the TUI in `yolo`. Rules can be
added per tool, path, or command with `allow`, `ask`, or `deny`; the last matching
rule wins. Default deny paths include `.env` files, SSH keys, AWS and GCloud
credentials, and `credentials.json`.

`yolo` still denies catastrophic commands that target the filesystem root,
disks, or shutdown. It does not turn the path guard into an operating-system
sandbox. See [Security](docs/SECURITY.md).

## Checkpoints and plan mode

Each session gets a shadow git repository under
`~/.siwah/checkpoints/<session-id>/`; your project `.git` is not modified.
`/undo` restores the previous checkpoint, `/rewind N` targets N steps back and
can fork, and `/checkpoints` lists snapshots (Enter restores, `f` forks).
`/compact` summarizes the model context without changing the transcript.
`/plan` enters read-only plan mode and writes `<repo>/.siwah/plan.md`;
`/execute-plan` sends the edited plan back in build mode.

## Subagents, MCP, hooks, and jobs

`task` launches isolated child sessions. `explore` and `review` are read-only;
`general` can implement. Custom specs live in
`~/.siwah/harness/subagents/*.md` or `<repo>/.siwah/subagents/*.md`. Children
cannot launch further children, and read-only batches can run in parallel.

MCP servers are configured in `~/.siwah/harness/mcp.json` or managed with
`siwah mcp add`, `list`, `status`, `show`, and `remove`. The client supports
stdio and streamable HTTP, follows tool pagination, and treats every MCP
description and result as untrusted data. Resources and prompts are available
through `mcp_resources` and `mcp_prompts`; sampling and server-initiated
requests are out of scope.

Hooks live in `~/.siwah/harness/hooks/*.json`; a `PreToolUse` hook can deny a
call, while `PostToolUse` and session hooks can add context. Custom slash
commands live in the harness or project `commands/` directory. `bash` accepts
`background=true`; `jobs` lists, tails, and kills process-local jobs. On Windows,
`bash` uses Git Bash when available; `cmd.exe` is only a fallback.

## Sandbox, best-of-N, and ACP

The command sandbox is opt-in:

```toml
[sandbox]
enabled = true
backend = "auto"        # docker, bwrap, seatbelt, windows-job, wsl, local
image = "alpine:3.20"   # any image with the project's runtime
network = false
```

`auto` picks Docker when an image is configured, bubblewrap on Linux, Seatbelt
on macOS, and Windows Job Object containment on Windows; `wsl` runs inside
WSL2. Seatbelt denies by default with writes limited to the workspace and temp
directories; Windows Job Object contains process trees but is not filesystem
isolation. The local fallback is explicitly non-isolated. Sandboxed background
commands fail closed rather than running unsandboxed. Use
`siwah sandbox check` to inspect the selected backend.

`siwah run --ultra N` runs 2–5 attempts in separate git worktrees and applies the
first passing attempt to a clean main worktree. It requires a clean repository.
Plain mode buffers each attempt and prints labeled transcripts after the race;
JSON events include `attempt` and `attempt_session_id`. A shared budget from
`--max-allowance` or `agent.interactive_max_spend` caps all attempts together.

`siwah acp` starts an ACP v1 stdio bridge for editors. It supports text, image,
resource, and resource-link prompts, `loadSession` history replay, and
bidirectional `session/request_permission` dialogs. When the editor advertises
the capabilities, `read_file`, `write_file`, and foreground `bash` are delegated
to the client's filesystem and terminal methods. Audio prompts remain
unsupported. `siwah run --json` and the daemon OpenAPI remain the primary
headless surfaces.

## Evaluation

```bash
siwah eval --suite golden
siwah eval --suite golden --baseline
siwah eval --suite golden --tier t0
siwah eval --suite traps
siwah eval --suite heldout
```

The public repository contains 30 golden tasks, 3 sample heldout tasks, and 3
traps. The full heldout suite is distributed separately and is loaded from
`SIWAH_HELDOUT_DIR`, or point `SIWAH_EVAL_DIR` at a complete evaluation tree.
Evaluation and evolution therefore need a source checkout or an explicit eval
directory; a wheel install alone is not enough.

Mock runs are deterministic and cost no allowance. Live runs are opt-in:

```bash
SIWAH_LIVE=1 siwah eval --suite golden --live \
  --model opencode-go/<model-id> --max-allowance 0.05 --max-steps 16
```

Reports include pass rate, steps, tokens, allowance, duration, tool-error rate,
cache-read ratio, and trap results. Heldout reports expose aggregate metrics
only. See [Evaluation](docs/EVALUATION.md).

## Evolution

| Level | What changes | Gate |
|---|---|---|
| 0 | Harness data, such as a prompt or guidance file | Safety validation and a T0 smoke probe |
| 1 | Multi-file harness data | T1 screening against a baseline, then a T2 gate |
| 2 | Core code outside protected paths | Isolated worktree, diff limits, tests, lint, type check, smoke boot, T0–T3 |

```powershell
$env:SIWAH_LIVE = "1"
siwah models probe opencode-go/<model-id>
siwah models privacy opencode-go/<model-id> --training false
siwah evolve --live --model opencode-go/<model-id> --max-allowance 0.05
```

```bash
export SIWAH_LIVE=1
siwah evolve --seed                          # deterministic cold-start cycle
siwah evolve --live --seed --probe-limit 2   # cheap live smoke
siwah evolve --pause
siwah evolve --reset-cooldown                # after a privacy/config preflight failure
siwah evolve log
siwah evolve --patch-file fix.diff           # Level 2 gate
siwah rollback evo-N                         # restore a harness tag
```

`--live` requires `SIWAH_LIVE=1` in the same process, a real model, and a
positive per-probe `--max-allowance`. The model must also have a privacy profile
with `training=false`; `siwah models probe` reports `training=unmarked` when the
provider catalog does not state it. Only mark `training=false` when the provider
contract confirms it. Without `--live`, only an explicit `--seed` cycle runs; it
is a smoke fixture, not evidence of coding quality. Promotions are committed and
tagged, and the canary monitor records samples against configured thresholds.
A privacy or config preflight failure no longer consumes a cycle; use
`siwah evolve --reset-cooldown` if an older failed cycle left a cooldown behind.

Automatic post-session evolution is opt-in: `[evolution].auto` defaults to
`false`, and enabling it still requires `SIWAH_LIVE=1` in the daemon environment
plus a configured model. The trigger spawns a bounded live cycle with
`--max-allowance` from the configured budget; without live evaluation it is
skipped without consuming the cooldown. Daemon runs against an active canary tag
feed the canary monitor, and a threshold breach rolls the harness repository
back automatically. Headless `siwah run` sessions and Level 2 cycles do not feed
the canary monitor.

Kill switches: `SIWAH_EVOLVE=off`, `SIWAH_EVOLVE_AUTO=0`, and
`siwah evolve --pause`. The default budget allows 1.0 allowance per cycle, three
cycles per day, a 40% weekly reserve, a 60-minute cooldown, and 45 minutes of
wall time. See [Evolution](docs/EVOLUTION.md).

## Known limitations

- The path guard is an **application-level guard**. A deliberately malicious
  `bash` command can still write outside the workspace unless the opt-in sandbox
  is configured. The local sandbox fallback is not isolation; `windows-job`
  contains processes but does not provide filesystem isolation, and `wsl`
  isolation depends on the WSL setup.
- The benchmark harness runs local manifests and local verification commands. It
  does not download datasets, apply official SWE-bench test patches, or certify
  official benchmark scores.
- The built-in provider adapter families are `openai_chat`,
  `openai_responses` (ChatGPT plan or API key), `anthropic_messages`, `gemini`,
  and `vertex_gemini`, with local Ollama/LM Studio and GitHub Copilot presets.
  Azure OpenAI works through `openai_chat` with `auth.scheme = "api_key"` and
  `api_version`; Bedrock can be used through its OpenAI-compatible endpoint with
  an API key. AWS SigV4 credential signing for Bedrock is not implemented.
- Canary sampling covers level 0/1 promotions from daemon sessions; headless
  `siwah run` sessions and Level 2 cycles do not feed it. Level 2 recovery from
  a delayed daemon boot failure is not fully journaled.
- ACP supports text, image, resource, and resource-link prompts, `loadSession`
  replay, client permission dialogs, and optional client filesystem/terminal
  delegation for `read_file`, `write_file`, and foreground `bash`. `edit_file`,
  background jobs, and sandboxed commands stay on the local implementation;
  audio prompts are unsupported.
- Agent teams share a local task board and inbox through the `team` tool, and
  `/agents` shows the board in the TUI. Cross-session messaging outside a team
  is not exposed, and team boards are local to one machine. `siwah workflow`
  remains the declarative option for unattended parallel DAG runs.
- macOS Terminal and iTerm2 were not verified for 1.5.1. Windows Terminal, tmux,
  SSH, and Windows/WSL environments were verified. See
  [Terminal support](docs/TERMINAL-SUPPORT.md).
- The full heldout suite is not public; the public samples are for format
  inspection. A wheel install does not include the TUI binary or eval fixtures.
- Some model-specific harness overlays for complex model IDs may not resolve
  through both the gate and the loader.

## Architecture

```text
siwah (launcher)
  └─ supervisor (protected)
       └─ siwah daemon (FastAPI, HTTP + SSE)
            ├─ TUI (OpenTUI + Solid)
            ├─ siwah run (headless)
            ├─ ACP bridge
            └─ editor clients
```

- `src/siwah/kernel/` — protected guard, manifest, audit, snapshot, budget,
  gate, canary, supervisor, and evolution orchestration.
- `src/siwah/core/` — agent loop, SQLite sessions, checkpoints, context,
  verifier, plan mode, subagents, workflows, worktrees, and trajectories.
- `src/siwah/providers/` — OpenAI Chat/Responses, Anthropic Messages, and Gemini
  adapters, streaming, tool calls, usage and allowance accounting, profiles,
  and repair.
- `src/siwah/tools/` — filesystem, edit, search, shell, todo, web search/fetch,
  image/PDF, memory, skill, recall, repo-map, tool-output, task, jobs, MCP, and
  syntax tools.
- `src/siwah/server/` — local HTTP + SSE protocol and OpenAPI.
- `src/siwah/adapt/` — evolution candidates, probing, promotion, canary,
  Level 2 worktrees, and best-of-N.
- `ui/tui/` — TypeScript terminal interface with generated API types.
- `evals/` — protected golden, heldout, and trap fixtures.

The daemon owns one active run per session. Clients never call providers
directly. Protected paths are enumerated in
`src/siwah/kernel/boundary.py`: the kernel, `src/siwah/eval/`, `src/siwah/cli/`,
most of `src/siwah/adapt/`, `evals/`, `tests/kernel/`, `kernel.manifest.json`,
and the bootstrap/config/auth/profile loaders and `pyproject.toml`. See
[Architecture](docs/ARCHITECTURE.md) and the [protocol](docs/PROTOCOL.md).

## Development

```bash
uv sync --extra dev
uv run ruff check .
uv run ruff format --check .
uv run pyright
uv run pytest

cd ui/tui && bun install && bun run lint && bun run typecheck && bun run test
```

Generated OpenAPI types are committed under `ui/tui/src/api/schema.d.ts`; CI
regenerates them and fails on drift. Build release artifacts with
`uv run python scripts/build-release.py`. See [Development](docs/DEVELOPMENT.md)
and [Releasing](docs/RELEASING.md).

## Status and roadmap

`1.7.0` is the current version. The source bootstrap is the supported
install. Near-term work focuses on broader provider families, stronger
isolation, and macOS terminal verification. No dates are promised. See
[CHANGELOG.md](CHANGELOG.md).

## Contributing

Issues and pull requests are welcome. During 1.0.x, accepted changes may be
ported to the maintainers' canonical development tree before a release, so your
change may land in a later sync rather than as a direct merge. Read
[CONTRIBUTING.md](CONTRIBUTING.md) first. Do not change a protected path listed
in `src/siwah/kernel/boundary.py` without maintainer approval.

For security reports, follow [SECURITY.md](SECURITY.md). Do not include API
keys, tokens, or private data in an issue.

## License

MIT. Copyright (c) 2026 Zidan Mubarak. See [LICENSE](LICENSE).

## Acknowledgements

siwah adopts **design patterns** from three open projects and respects their
licenses. No source code is copied from them.

- [opencode](https://github.com/sst/opencode) (MIT) — client/server and SSE
  architecture, permission model, provider abstraction, session storage, and
  OpenTUI + Solid terminal patterns.
- [Hermes Agent](https://github.com/NousResearch/hermes-agent) (MIT) — layered
  memory, skills created and repaired after use, session recall, and curator
  ideas.
- [Harness²](https://github.com/google-research/harness2) (Apache-2.0) — editable
  harness components and the Propose–Probe–Compose evolution loop.

The terminal interface is built with [OpenTUI](https://opentui.com/),
[Solid](https://www.solidjs.com/), and [Bun](https://bun.sh/). Mermaid fences
are rendered with [lovely-mermaid](https://github.com/xl0/lovely-mermaid)
(Apache-2.0). The daemon uses
[FastAPI](https://fastapi.tiangolo.com/), [Pydantic](https://docs.pydantic.dev/),
and [uvicorn](https://www.uvicorn.org/).

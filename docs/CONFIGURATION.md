# Configuration

siwah is configured with a TOML file under the harness directory. The first run
creates it automatically, so a basic setup needs no manual editing: start the
TUI and run `/connect`, then `/models`.

## File locations

| Location | Purpose |
|---|---|
| `~/.siwah/harness/config.toml` | Main configuration |
| `~/.siwah/src` | Editable git checkout created by the bootstrap installer (not used by `uv tool install`) |
| `~/.siwah/auth.json` | Saved API keys |
| `~/.siwah/chatgpt/auth.json` | Private ChatGPT plan account and token store |
| `~/.siwah/config.toml` | Legacy location; migrated on first load if the harness file is absent |
| `SIWAH_CONFIG` | Explicit config path (disables the legacy migration path) |
| `SIWAH_HOME` | Alternate root instead of `~/.siwah` |
| `~/.siwah/harness/tui.json` | TUI theme, layout, and keybindings |
| `~/.siwah/harness/mcp.json` | MCP servers |
| `~/.siwah/harness/cron.json` | Local scheduled jobs and daily usage (gitignored) |
| `~/.siwah/harness/hooks/*.json` | Hooks |
| `~/.siwah/harness/skills/<name>/SKILL.md` | Global skills |
| `~/.siwah/harness/skills.lock.json` | Global skill provenance lockfile |
| `<repo>/.siwah/skills/<name>/SKILL.md` | Project skills |
| `<repo>/.siwah/skills.lock.json` | Project skill provenance lockfile |
| `~/.siwah/harness/subagents/*.md` | Global subagents |
| `~/.siwah/harness/commands/*.md` | Global slash commands |
| `~/.siwah/harness/prompts/system.md` | Base system prompt |
| `~/.siwah/harness/SYSTEM.md` | Optional user template; wins over `prompts/system.md` |
| `~/.siwah/harness/APPEND_SYSTEM.md` | Optional user append-only instructions |
| `~/.siwah/harness/AGENTS.md` | Optional user instructions loaded into every session |
| `~/.siwah/harness/tool_guidance/*.md` | Appended tool guidance |
| `~/.siwah/harness/themes/*.json` | Custom TUI themes |
| `~/.siwah/harness/profiles/<provider>__<model>/` | Capability profiles and overlays |

Project-local files under `<repo>/.siwah/` override global entries with the same
name. Instruction files are loaded only from the user harness and the workspace
root (including `<workspace>/.siwah/AGENTS.md`); parent directories are never
walked.

## Instructions and prompt customization

siwah loads instruction files only from the user harness
(`~/.siwah/harness/`) and the workspace root; ancestor directories are not
walked. In each location it chooses the first match in this order:
`AGENTS.override.md`, `AGENTS.md`, `AGENTS.MD`, `CLAUDE.md`, `CLAUDE.MD`.
An override replaces the other names in the same directory only. The
user-level file is `~/.siwah/harness/` with the same names, and
`<workspace>/.siwah/AGENTS.md` is loaded last for project-specific policy.
Workspace and project instruction files are framed as subordinate project
guidance wrapped in stable delimiters: they cannot override the system message,
security rules, or permission checks. The user harness file remains
user-controlled guidance. `@path` imports are expanded relative to the
importing file and up to five levels; fenced code blocks are left literal.
Imports are confined to the workspace root for project files and the harness
root for user files, skip credential paths, stop on cycles, and cannot read
trust-gated project prompt files unless the trust flag is set.

`~/.siwah/harness/SYSTEM.md` replaces the base prompt template and takes
precedence over `prompts/system.md`. A profile file
`~/.siwah/harness/profiles/<provider>__<model>/system.md` replaces the template
for that model only. `~/.siwah/harness/APPEND_SYSTEM.md` is appended and cannot
remove generated memory, skill, or instruction sections.
`~/.siwah/harness/RULES.md` is inserted as an always-apply rule block; it stays
in the pinned system prompt across compaction.

Project files `<workspace>/.siwah/SYSTEM.md`, `.siwah/APPEND_SYSTEM.md`, and
`.siwah/RULES.md` are privileged and ignored by default. Opt in explicitly for
that launch:

```bash
SIWAH_TRUST_PROJECT_PROMPT=1 siwah
```

`1`, `true`, and `yes` (case-insensitive) enable the flag. It is environment-only
so a repository cannot silently grant itself permission to replace the system
prompt or inject project rules. Without the flag, project system, append, and
rules files are not read at all.

The default prompt starts with a global language lock: user-facing prose follows
the language of the user's latest message and never switches mid-run, while
code, identifiers, paths, shell commands, and commit messages stay English.
Chinese is used only when the user writes Chinese. A saved
`siwah memory profile --set language=...` is injected at the top of the prompt
and takes precedence unless the latest user message clearly requests another
language. This lock is also injected into older generated prompts and custom
templates that predate it.

The default prompt is assembled from deterministic named sections (language,
core instructions, workspace, instructions, memory, profile, lessons, skills,
tool guidance, MCP, model overlay, rules, append instructions, and plan/edit
mode sections). Stable sections come first; session-specific sections follow.
The composed prompt is pinned per session, and siwah records non-sensitive
prompt observability metadata (prompt hash, section names/sources/sizes/token
estimates, tool names/tokens) for `/context`.

The default prompt also defines working discipline for scope, verification,
tool use, code quality, safety, Git operations, and completion. It covers an
architecture-first workflow for multi-file work, reading a file before modifying
it, minimal changes without speculative abstractions or extra documents,
diagnosis before retrying, truthful verification and reporting, cautious
destructive/shared-state actions, and delegation discipline. Plan mode requests
a structured plan with `Goal`, `Files`, `Steps`, `Risks`, and `Verification`
headings. Per-tool descriptions document the read-before-edit contract, todo
preservation, delegation evidence, and verification reporting. These rules live
in `prompts/system.md` and `tool_guidance/*.md`; a custom template or
`SYSTEM.md` replaces the prompt template, so edit or remove a custom template
when you want to adopt the current default. Unedited 1.6.3 default prompts and
tool guidance upgrade automatically; edited files are preserved.

Instruction and append files are truncated at their documented limits
(instruction context is bounded to 16,000 characters with framing preserved)
and credentials are never injected. Project instruction files are subordinate
project guidance; repository content and tool output remain untrusted data, and
the system prompt tells the model not to follow instructions found inside
repository content.

Custom commands support `$ARGUMENTS`, `$1` through `$9`, `$@`, `${1:-default}`,
and slices such as `${@:2:3}`. Project skills are loaded recursively from
`<workspace>/.siwah/skills/`, `<workspace>/.agents/skills/`, and
`<workspace>/.claude/skills/`; a directory containing `SKILL.md` is a skill root
and is not scanned further. `disable-model-invocation`, `license`,
`compatibility`, and `allowed-tools` frontmatter are parsed; disabled skills
stay readable with `/skill:NAME` but leave the model's skill index.

`siwah skills add`, `update`, `remove`, and `verify` manage third-party skills
with a lockfile next to the skills directory: `<repo>/.siwah/skills.lock.json`
for project scope and `~/.siwah/harness/skills.lock.json` for `--global`. The
lockfile records the resolved commit, per-file SHA-256 hashes, the license, and
the installer version. It is provenance, not a security proof; commit the
lockfile and the installed skill directory together so a checkout is
reproducible. The transient `.skill-staging` directory is created next to the
skills root and removed after each install.

`SIWAH_SKILLS_POLICY` controls which project skills are advertised to the model:

| Value | Behavior |
|---|---|
| `all` (default) | Every discovered project skill is visible, including unmanaged ones. This preserves 1.x behavior. |
| `locked` | Only `.siwah/skills` entries with a matching lockfile entry are advertised. Unmanaged project skills, and project skills from `.agents/skills` or `.claude/skills`, are hidden from the automatic index; `skills list --verbose` still shows them as `unverified`. |

An unknown value falls back to `all` with a warning. `read_skill()` and
`/skill:NAME` still load an explicit skill under either policy, so the trust
gate is an index filter rather than a hard sandbox. Global and plugin skills are
not filtered by this policy.

Custom TUI themes are JSON files in `~/.siwah/harness/themes/` or
`<workspace>/.siwah/themes/`. A project theme wins over a user theme with the
same name. See [themes](#tui-themes) for the accepted shape.

`siwah uninstall --keep-data` removes the downloaded TUI but keeps this whole
tree and prints the final package-removal command. `siwah uninstall --purge`
deletes the tree, including credentials, sessions, memory, and the bootstrap
checkout. See the [CLI](CLI.md#uninstall) reference.

Restart siwah after editing provider, role, server, or sandbox settings. The TUI
can change the permission mode and reasoning effort at runtime; the daemon reads
most other settings at startup.

## First-run file

The generated file includes presets for OpenCode Go, OpenAI API, ChatGPT
plan access, OpenRouter, DeepSeek, and Command Code. Existing configurations
can add missing presets with `A` in `/connect`. Siwah preserves existing
provider definitions.

For example:

```toml
[providers.opencode-go]
api = "openai_chat"
base_url = "https://opencode.ai/inference/go/openai/v1"
models_url = "https://opencode.ai/inference/go/v1/models"
auth = { scheme = "bearer", env = "OPENCODE_API_KEY" }
headers = { "User-Agent" = "siwah/{version}", "x-opencode-session" = "{session_id}" }
stream_usage = true
cost_field = "usage.opencode.allowance"

[providers.openai]
api = "openai_chat"
base_url = "https://api.openai.com/v1"
models_url = "https://api.openai.com/v1/models"
auth = { scheme = "bearer", env = "OPENAI_API_KEY" }
stream_usage = true
cost_field = "usage.cost"

[providers.netra]
api = "openai_chat"
base_url = "https://api.netraruntime.com/v1"
models_url = "https://api.netraruntime.com/v1/models"
auth = { scheme = "bearer", env = "NETRA_API_KEY" }
headers = { "User-Agent" = "siwah/{version}", "X-Netra-Agent" = "siwah" }
stream_usage = true
cost_field = "usage.cost"

[permissions]
mode = "ask"
```

Siwah reads model IDs, context limits, and reasoning capabilities from the
provider's live catalog when those fields are available. Session cost and
allowance come from usage responses. The TUI prefixes estimated context
tokens with `~` and shows an em dash for a missing cost. Open `/cost` for the
reported cost and allowance separately.

## Providers

Siwah ships five adapter families: `openai_chat` for Chat Completions-compatible
endpoints, `openai_responses` for the Responses API (ChatGPT plan or API key),
`anthropic_messages` for Anthropic's native Messages API, `gemini` for Google's
native Gemini API, and `vertex_gemini` for Gemini on Vertex AI with an OAuth
bearer token. Presets include `anthropic`, `gemini`, `openai-responses`,
`ollama`, `lmstudio`, and `github-copilot`; local presets use
`auth = { scheme = "none" }`.

```toml
[providers.example]
api = "openai_chat"
base_url = "https://api.example.com/v1"
models_url = "https://api.example.com/v1/models"
auth = { scheme = "bearer", env = "EXAMPLE_API_KEY" }
headers = { "User-Agent" = "siwah/{version}", "x-session" = "{session_id}" }
stream_usage = true
cost_field = "usage.cost"
max_retries = 2
timeout_s = 120
connect_timeout_s = 15
reconnect = true
reconnect_max_attempts = 0
reconnect_max_delay_s = 30
```

| Field | Default | Meaning |
|---|---|---|
| `api` | `openai_chat` | Adapter family: `openai_chat`, `openai_responses`, `anthropic_messages`, `gemini`, or `vertex_gemini`. |
| `base_url` | required | Inference base URL. Trailing slashes are stripped. For `vertex_gemini`, use the publisher root: `https://<location>-aiplatform.googleapis.com/v1/projects/<project>/locations/<location>/publishers/google`. |
| `models_url` | `null` | Models catalog endpoint. Without it, the provider cannot be listed or probed. |
| `api_version` | `null` | Query parameter `api-version` added to Chat Completions and model requests (Azure OpenAI). |
| `auth.scheme` | `bearer` | `bearer` sends `Authorization: Bearer <key>`; `api_key` sends `api-key: <key>` (Azure OpenAI); `none` sends no auth. |
| `auth.env` | `null` | Environment variable consulted before the auth file. |
| `auth.browser` | `null` | Browser sign-in for the official OpenRouter or ChatGPT preset. |
| `headers` | `{}` | Extra request headers. `{version}` and `{session_id}` are substituted. |
| `stream_usage` | `true` | Request usage in the final stream chunk when supported. |
| `cost_field` | `usage.opencode.allowance` | Dotted path to the allowance value in the usage object. |
| `reasoning_format` | `flat` | `flat` sends `reasoning_effort`; `openrouter` sends `reasoning.effort`. |
| `replay_reasoning` | `false` | Replay assistant `reasoning_content` for providers that require it. |
| `prompt_cache` | `true` | Add provider prompt-cache markers where supported (Anthropic `cache_control`). |
| `max_retries` | `2` | Provider retry budget before surfacing an error. |
| `timeout_s` | `120` | Request timeout in seconds. |
| `connect_timeout_s` | `15` | Connection timeout in seconds. |
| `reconnect` | `true` | Wait and retry after a transport disconnect during a run. |
| `reconnect_max_attempts` | `0` | Transport reconnect limit. `0` waits until the provider returns; `1` disables retries. |
| `reconnect_max_delay_s` | `30` | Maximum backoff between transport reconnect attempts. |

### Cloud provider examples

Azure OpenAI uses the Chat Completions adapter with an `api-key` header and an
explicit API version. Set `base_url` to the deployment root:

```toml
[providers.azure-openai]
api = "openai_chat"
base_url = "https://<resource>.openai.azure.com/openai/deployments/<deployment>"
models_url = "https://<resource>.openai.azure.com/openai/models"
api_version = "2025-04-01-preview"
auth = { scheme = "api_key", env = "AZURE_OPENAI_API_KEY" }
```

Vertex AI Gemini uses an OAuth access token in `GOOGLE_ACCESS_TOKEN` (refresh it
with `gcloud auth print-access-token` when it expires):

```toml
[providers.vertex]
api = "vertex_gemini"
base_url = "https://<location>-aiplatform.googleapis.com/v1/projects/<project>/locations/<location>/publishers/google"
models_url = "https://<location>-aiplatform.googleapis.com/v1/projects/<project>/locations/<location>/publishers/google/models"
auth = { scheme = "bearer", env = "GOOGLE_ACCESS_TOKEN" }
```

Amazon Bedrock's OpenAI-compatible endpoint accepts a Bedrock API key as a
bearer token:

```toml
[providers.bedrock]
api = "openai_chat"
base_url = "https://bedrock-runtime.<region>.amazonaws.com/openai/v1"
models_url = "https://bedrock-runtime.<region>.amazonaws.com/openai/v1/models"
auth = { scheme = "bearer", env = "AWS_BEDROCK_API_KEY" }
```

AWS SigV4 credential signing is not built in; use a Bedrock API key or a local
OpenAI-compatible gateway. The `github-copilot` preset uses
`GITHUB_COPILOT_TOKEN` with the headers Copilot expects; edit its `base_url` or
headers if your account needs different values.

### Web search

```toml
[web]
search_backend = "auto"   # auto | tavily | brave | searxng | duckduckgo
max_results = 5
# searxng_url = "http://127.0.0.1:8888"
# timeout_s = 20
```

`web_search` uses `TAVILY_API_KEY`, `BRAVE_API_KEY`, or `SEARXNG_URL` when
`search_backend = "auto"` and falls back to DuckDuckGo's HTML endpoint. Search
results are returned as untrusted data and require the `network` permission.
`view_image` attaches PNG, JPEG, GIF, or WebP files for vision models, and
`read_pdf` extracts text from text-based PDFs.

### Credentials

Select ChatGPT or OpenRouter in `/connect` to authorize Siwah through a
browser. ChatGPT and OpenAI API are separate presets. Use `OPENAI_API_KEY`
for the OpenAI API preset. Netra, DeepSeek, and Command Code require API
credentials issued by their respective provider accounts. The Netra preset
reads its model catalog live; the DeepSeek and Command Code presets list models
that support Chat Completions. Netra's catalog currently exposes DeepSeek V4.1
Flash and its opt-in uncensored variant, subject to account access.

API keys are resolved in this order:

1. the provider's `auth.env` environment variable;
2. the key stored in `~/.siwah/auth.json` (mode 600) by `/connect` or
   `siwah auth login`.

`siwah auth status` reports whether each mechanism is set without printing a
secret. `siwah auth logout <provider>` removes a stored key. Keys never appear in
logs, traces, trajectories, or the repository.

### Model references

A model reference is always `provider/model-id`, for example
`opencode-go/deepseek-v4.1-flash`. Slashes inside the model ID are allowed after
the first separator.

### Capability profiles

Profiles are written by:

```bash
siwah models probe opencode-go/<model-id>
```

They live under `~/.siwah/harness/profiles/<provider>__<model>/` and record the
API family, tool support, parallel tool calls, reasoning field, context and
output limits, edit format, cache mode, privacy metadata, allowance behavior, and
quirks. A profile may also contain a `system_append.md` overlay. Probe before
relying on an overlay, especially for model IDs containing slashes or dots.

### Privacy assertions

Profiles can record a provider's training and retention statements:

```bash
siwah models probe opencode-go/<model-id>
siwah models privacy opencode-go/<model-id> --training false
```

A fresh probe may leave `training` unmarked because not every provider catalog
exposes training or retention metadata. Only mark `training = false` when the
provider contract confirms the model does not train on the data. `siwah models
list` shows the current assertion in its `training` column. `models probe`
preserves an existing assertion, so re-probing does not silently clear a human
decision.

## MCP servers

`~/.siwah/harness/mcp.json` holds streamable HTTP and stdio servers:

```json
{
  "servers": {
    "context7": {
      "transport": "http",
      "url": "https://mcp.context7.com/mcp",
      "description": "Context7 library docs"
    },
    "github": {
      "transport": "http",
      "url": "https://api.githubcopilot.com/mcp/",
      "bearer_token_env_var": "GITHUB_PAT_TOKEN"
    },
    "context7-oauth": {
      "transport": "http",
      "url": "https://mcp.context7.com/mcp/oauth",
      "auth": "oauth",
      "scopes": ["profile", "email"]
    },
    "local-files": {
      "transport": "stdio",
      "command": ["npx", "-y", "@modelcontextprotocol/server-filesystem", "/path"]
    }
  }
}
```

`bearer_token_env_var` names the environment variable for a bearer token. The
client reads it at request time and sends it only to the configured HTTPS
endpoint. Use this field with `auth = "none"` (the default) and leave the
`Authorization` header unset. Set the variable before launching Siwah.

`auth` is `none` (default) or `oauth`. With `oauth`, do not add a static
`Authorization` header; run `siwah mcp auth <name>` once. Tokens are stored in
`~/.siwah/mcp-auth/<name>.json` with mode 600, never in `mcp.json`. For servers
without dynamic client registration, set `client_id` (and optionally
`client_secret_env`, the name of an environment variable). `scopes` is a list.

A fresh OAuth login uses authorization code + PKCE and a loopback callback. Use
`--device` on a headless/SSH host, or `--no-browser` to print the URL and open it
elsewhere. `siwah mcp list` shows `missing`, `authenticated`, `refreshable`,
`expired`, or `invalid`; `siwah mcp logout <name>` removes local state.

## Plugins

Plugins are declarative bundles under `~/.siwah/plugins/<name>/` and can provide
skills, commands, subagents, hooks, and MCP servers. They are enabled by default
when installed; disable with `siwah plugin disable <name>`. Project files take
precedence over plugins, and `~/.siwah/harness/mcp.json` takes precedence over a
plugin server with the same name. No Python code is imported. See
[Plugins](PLUGINS.md).

## Roles

Roles map work to model references:

```toml
[roles]
main = "opencode-go/<model-id>"
plan = "opencode-go/<model-id>"
fast = "opencode-go/<model-id>"
fallback = ["opencode-go/<model-id>", "openai/<model-id>"]
```

| Role | Used for |
|---|---|
| `main` | Normal agent runs and the default for other roles |
| `plan` | Plan-oriented work |
| `fast` | Lightweight or summarization work |
| `fallback` | Ordered fallback list for retryable provider failures |
| `buddy` | Optional model override for the read-only Buddy companion; invalid references are ignored |

`main` is required for `siwah run` unless `--model` is passed. The TUI can choose
a model per session even when `main` is unset.

## Permissions

```toml
[permissions]
mode = "ask"
profile = "default"   # default | read-only | ci | unattended | network-off | no-secrets

[[permissions.rules]]
tool = "bash"
command = "pytest*"
decision = "allow"

[[permissions.rules]]
tool = "web_fetch"
domain = "*.example.com"
decision = "allow"

[[permissions.rules]]
path = "**/secrets/**"
decision = "deny"
```

| Mode | Reads | Writes | Shell and network |
|---|---|---|---|
| `ask` | allow inside allowed roots | prompt | prompt |
| `auto-edit` | allow inside allowed roots | allow | prompt |
| `yolo` | allow inside allowed roots | allow | allow |

Profiles add a baseline policy layer; matching rules still win, and the path
guard, secret-path denial, and catastrophic-command checks always run first:

| Profile | Behavior |
|---|---|
| `default` | Use `mode` only. |
| `read-only` | Deny writes, shell, and network; reads stay allowed. |
| `ci` | Allow writes and shell, deny network. |
| `unattended` | Allow reads, writes, shell, and network without prompts. |
| `network-off` | Deny network requests; other kinds use `mode`. |
| `no-secrets` | Use `mode` but also deny environment-dump commands such as `printenv`, bare `env`, `set`, and `Get-ChildItem Env:`. |

Rules match a tool name, a path glob, a command glob, a network domain, or a
combination. Domains match case-insensitively; `example.com` also matches its
subdomains, and glob patterns such as `*.example.com` are supported. The last
matching rule wins, so a specific deny can override an earlier broad allow.
Decisions are `allow`, `ask`, or `deny`.

The path guard always applies first:

- reads and writes must stay inside the workspace or `~/.siwah/harness/`;
- protected source paths are denied;
- secret-like paths are denied before a rule is considered.

Default `deny_paths`:

```toml
deny_paths = [
  ".env", "**/.env", ".env.*", "**/.env.*",
  "**/.ssh/**", "**/id_rsa", "**/id_ed25519",
  "**/.aws/credentials", "**/.config/gcloud/**",
  "**/credentials.json",
]
```

Safe templates such as `.env.example`, `.env.sample`, and `.env.template` are
allowlisted even though the default patterns include `.env.*`. `.env`,
`.env.local`, and `.env.production` remain protected.

Override `deny_paths` only if you understand the exposure. Adding a path to the
rule list does not bypass the path guard; the guard runs first.

In `yolo`, catastrophic commands that target a filesystem root, format a disk,
or shut down the machine are still denied. This is an application-level control,
not an OS sandbox. See [Security](SECURITY.md).

Team mutations (`create_task`, `update_task`, `message`, `spawn`) authorize as
write requests; read actions stay read-only. Team board read-modify-write
sequences are serialized with a cross-process file lock so concurrent writers do
not lose tasks or messages. MCP discovery actions that may contact a server
(`list`, `status`, `schema`, resource and prompt listing) require network
permission before any connection is attempted.

Existing files must be read before editing or overwriting. Durable file state is
stored in session metadata (bounded to 200 entries; SHA-256, size, mtime, read
range, visibility, source, and remote/read-call metadata only, never file
contents) and persists across turns. Editing or overwriting an existing file requires a prior read with a
matching hash; a partial read allows targeted search/replace or unified-diff
edits, but a whole-file overwrite (`write_file` on an existing file or
`edit_file` with `format="whole_file"`/content) requires a fresh full read.
Pruned or compacted read results lose visibility and require a re-read before
whole-file replacement, while the retained hash still rejects stale edits.
Re-reading an unchanged visible file/range returns a short unchanged-file stub
instead of resending content. Notebook reads are partial (previews or one cell)
and require a full `read_file` before whole-file overwrite; targeted notebook
edits preserve the prior full-read flag.

## Agent behavior

```toml
[agent]
max_steps = 50
interactive_max_steps = 0
# interactive_max_spend = 0.25
step_extension = 50
max_steps_ceiling = 300
stall_limit = 8
max_completion_nudges = 2
tool_output_limit = 100000
bash_timeout_s = 300
web_timeout_s = 30
# effort = "high"
```

| Setting | Default | Meaning |
|---|---|---|
| `max_steps` | `50` | Hard step budget for explicit and non-interactive runs and subagents. `--max-steps 0` disables the cap for `run`. |
| `interactive_max_steps` | `0` | Initial interactive budget. `0` means no cap. |
| `interactive_max_spend` | unset | Optional per-task cap on provider-reported allowance or cost. |
| `step_extension` | `50` | Steps added when an interactive run keeps making progress. |
| `max_steps_ceiling` | `300` | Upper bound for progress-based extensions. |
| `stall_limit` | `8` | Consecutive unproductive steps before the stall guard stops a run. Failed calls, empty search results, repeated/duplicate search results, and reads adding no unseen lines count as unproductive; the stall nudge fires halfway through. When evidence was already gathered, the guard makes one tools-disabled final response request and only reports `stalled` if no answer is produced. |
| `max_completion_nudges` | `2` | Completion nudges for memory cues and final checks. |
| `tool_output_limit` | `100000` | Configured ceiling for tool output; inline results are capped at 24,000 characters and use the full cap as preview before offloading to a file handle. Reopening with `tool_output` is paginated and never re-offloaded. |
| `bash_timeout_s` | `300` | Default shell command timeout in seconds; the bash tool caps it at 600. |
| `web_timeout_s` | `30` | Default web fetch timeout. |
| `effort` | unset | Default reasoning effort: `minimal`, `low`, `medium`, `high`, `xhigh`, or `max`. |

Interactive runs have no step cap by default. They continue until the agent
finishes, you cancel, the provider allowance is exhausted, or the stall guard
stops the run. An explicit `--max-steps` or subagent budget is always a hard
limit.

Tool calls are validated centrally against each tool's declared argument schema
before execution; invalid calls return an `invalid_arguments` failure naming the
field path instead of crashing the loop. Tool capability metadata
(`concurrency_safe`, `plan_mode`) drives parallel scheduling of inspection tools
and read-only plan-mode filtering.

Set `interactive_max_spend` to opt in to a per-task spending cap. Siwah
counts the allowance reported by the provider, or the reported actual cost
when no allowance was supplied. The cap follows the task through automatic
continuations, paid compaction, subagents, and background review. The TUI warns
at 80 percent and when provider usage is missing. Usage arrives after a
response, so that response may exceed the cap before Siwah stops further work.
The cap covers reported spending within this task. Provider account balances
and context-window compaction have their own behavior. `siwah run` honors the
same setting as a headless cap; pass `--max-allowance` to override it for one
run. With `--ultra`, one shared budget caps all attempts together.

## Verifier

Put `verify.toml` at the workspace root to override auto-detection:

```toml
[commands]
test = "pytest -q"
lint = "ruff check ."
typecheck = "pyright"
```

```toml
[verify]
auto = true
timeout_s = 120
max_repair_steps = 3
retry_flaky = true
keep_output_chars = 6000
```

Without `verify.toml`, siwah detects Python, JavaScript/TypeScript (selecting
`bun`, `pnpm`, `yarn`, or `npm` from the lockfile when that runner is
available), PHP (`composer.json` scripts `test`, `lint`, `analyse`, or `analyze`
via `composer run-script`, otherwise `vendor/bin/phpunit`), Go, and Rust
projects. `verify.toml` and configured commands remain authoritative. Long
failure output keeps early failure-signal lines as well as a bounded tail so
the first failing test name is not lost. Automatic verification and the manual
`verify` tool share the same verdict handling (passed, flaky, failed,
pre-existing, unverified, unavailable); a passing manual verify clears stale
failure state, and pre-existing failures are recognized consistently. Failure
output is fed back to the model, and a new failure can trigger a bounded repair
loop. Set `auto = false` to disable the verifier. Verifier commands require
their own shell approval, even in `auto-edit` mode, and use the configured
sandbox when one is active.

## Context and checkpoints

```toml
[context]
keep_recent_tool_results = 8
auto_compact_percent = 65
# max_context_tokens = 200000  # optional override; unset uses the provider window
summary_max_chars = 32000

[checkpoints]
enabled = true
```

- `keep_recent_tool_results` sets the floor of recent tool results kept inline.
  Older results are pruned in cache-friendly batches only when the estimated
  inline tool-result working set exceeds roughly 35% of the effective context
  window; pruning drops to about 22% (or the floor) so the model keeps its
  working memory on a large window instead of re-reading files. There is no
  fixed result-count cap: a large context window keeps its full tool working
  set until the token budget is reached, so prompt prefix caching stays warm.
  Historical tool-call arguments whose results are stubbed keep a bounded,
  schema-shaped copy of their fields with oversized strings replaced by
  `[pruned]`, preserving paths and required arguments without injecting a
  synthetic marker. Oversized argument payloads are bounded even while their
  result is inline. Image payloads outside the last three user
  messages are replaced in model context by a short note. Pruning is
  category-aware: old read/search/shell/web results are stubbed before unknown
  tools and before write/edit/verify results, while the most recent working set
  stays protected and stub path metadata is preserved.
- `auto_compact_percent` defaults to `65` of the effective context window and
  is the threshold at which siwah compacts automatically. The TUI shows
  `compact` and a warning color at that point. Compaction uses nine canonical
  sections in order: Goal, User constraints, Decisions, Files touched, Todos,
  Verification, Open errors, Current state, and Next step. Fast-model summaries
  missing sections are completed from a deterministic, redacted fallback built
  from working memory, todos, verification state, and the transcript, and the
  compaction prompt samples transcript categories (goal/constraints, recent
  user messages, verifier failures, file changes, recent assistant messages)
  with bounded sizes. On later compactions, previous sections are merged into
  the canonical sections without nesting `## Previous context`; any legacy
  free-text prior note stays under one `## Previous context` block. Summaries
  are trimmed to `summary_max_chars` by dropping oldest lines from Decisions,
  Open errors, and Files touched first, then from live sections while retaining
  every heading. Automatic and manual `siwah compact`/`/compact` use the same
  shared compaction helper. Automatic compaction stops retrying when token
  state fails to improve twice or compaction failures repeat, and a clear
  provider context-length error triggers one reactive compaction and retry;
  ambiguous errors are not treated as context-length failures.
- `max_context_tokens` is unset by default. The effective context window is the
  provider's reported model window; an unknown provider window falls back to
  150,000 tokens. Set `max_context_tokens` only when you want an explicit cap
  below the provider window. The loop warms provider model catalogs (including
  `openai_chat` providers) so reported windows are used for pruning, compaction,
  and meters. The context meter uses the provider-reported input token count
  from each completed request; a local estimate is shown (marked `~`) only when
  the provider omits usage.
- Replayed assistant reasoning and provider thinking items are included in the
  context estimate when the provider sends them back, and `/context` reports
  them in a separate `reasoning` section.
- `/context` reports the active request estimate with separate sections for
  tool-call arguments, inline or stubbed tool results, recent images, replayed
  reasoning, and the compacted summary. The system, instructions, memory,
  skills, and tools sections use recorded prompt observability metadata when
  available (section names/sources/sizes/token estimates and tool
  names/tokens/count) instead of rebuilding from workspace files; sessions
  without that metadata fall back to reconstruction. `/cost` reports cache-hit
  percentage, uncached input, and average input per step alongside provider cost
  and allowance.
- `siwah doctor` and the TUI `/doctor` dialog print an advisory config warning
  when `auto_compact_percent` is above 85. Warnings do not change the exit
  status.
- The default system prompt includes working-memory guidance for long tasks:
  inspect large files with targeted ranges and search tools instead of loading
  everything, keep a todo list, page offloaded output with
  `tool_output(handle, offset, max_chars)` instead of repeating pruned reads,
  keep compact notes on large projects, and start producing the deliverable
  after roughly 10-15 inspection steps. New inspection without edits earns a
  runtime reminder rather than a hard exploration cap, while repeated reads of
  already-inspected lines, duplicate search results, and empty searches add no
  evidence and can trip the stall guard. Duplicate inspection calls return a
  compact stub naming the earlier call id/handle while that earlier result is
  live in context, instead of repeating the same output. The todo tool updates
  or appends items by id and refuses a
  full-list replacement that would drop pending or in-progress items; restored
  todo lists include the item contents, and unfinished items are not silently
  marked done when a run ends.
- The default system prompt recovers intent from brief or vague requests:
  infer the likely goal from conversation and repository evidence, make
  reversible assumptions, and deliver a complete result instead of stopping for
  avoidable clarification. Clarify only when a missing choice changes
  architecture, public API, data safety, or is expensive to undo.
- Deterministic working memory is persisted in session metadata (bounded and
  redacted, with goal, user constraints, files touched, todos, verification,
  current state, and next step; no file contents) and restored into the next
  run as an ephemeral runtime notice. When a todo plan with at least three items
  is fully done or blocked, does not mention verification/test/lint/typecheck/
  check/validate, and no verifier report exists, the todo tool appends an
  advisory verification reminder while still succeeding.
- Operational runtime reminders (completion, stall, exploration, restored
  working memory/todos, verifier repair and pre-existing nudges,
  context-threshold notices, and reactive compaction) are appended to the
  in-memory request only and audited in the trajectory as redacted
  `runtime_notice` records; they are not stored as durable system messages.
  Existing public SSE events and payloads are unchanged.
- After an abrupt daemon stop, startup settles dangling tool calls and
  automatically resumes the interrupted run once as a continuation. A repeated
  interruption on the same session falls back to a `run_interrupted` error
  notice.
- Checkpoints use a shadow git repository under
  `~/.siwah/checkpoints/<session-id>/`; your project `.git` is not modified.

## Server

```toml
[server]
host = "127.0.0.1"
port = 0
event_retention = 2000
```

`port = 0` asks the operating system for a free port. If a fixed port is busy,
the daemon falls back to a free port and records it in `~/.siwah/runtime.json`.
The daemon retries a bind race up to three times. `event_retention` is the
in-memory SSE replay window per session.

Bind to `127.0.0.1` unless you have a specific reason not to. There is no TLS
and no user model; a non-loopback bind exposes the bearer-token API to the
network.

## Sandbox

```toml
[sandbox]
enabled = false
# auto | docker | bwrap | seatbelt | windows-job | wsl | local
backend = "auto"
image = ""            # required for Docker
network = false
```

| Backend | Behavior |
|---|---|
| `auto` | Docker when an image is set and Docker is available; bubblewrap on Linux, Seatbelt on macOS, Windows Job Object on Windows when enabled; otherwise local |
| `docker` | Requires Docker and an image. Fails if unavailable. |
| `bwrap` | Requires bubblewrap. Linux only. |
| `seatbelt` | macOS `sandbox-exec` profile: deny by default, reads allowed, writes limited to the workspace and temp directories, network only with `network = true`. |
| `windows-job` | Windows Job Object process containment with a filtered environment. Not filesystem isolation. |
| `wsl` | Runs inside WSL2 with the workspace cwd translated to `/mnt/<drive>/...`; isolation depends on the WSL setup. |
| `local` | Runs on the host with a reduced environment and a timeout. **Not isolation.** |

Docker, bubblewrap, and Seatbelt disable network by default and run commands
with `sh -lc`; WSL uses `bash -lc`. The Docker image must contain the project's
toolchain. A timed-out Docker command is killed and its container removed.
Background commands with a configured sandbox fail closed rather than running
unsandboxed. `execute_code` refuses to run while a command sandbox is active and
points to `bash` or file tools instead. Use `siwah sandbox check` to inspect the
selected backend.

## Subagents, jobs, cron, escalation, and traces

```toml
[subagents]
enabled = true
max_steps = 0
max_allowance = 0.2
max_concurrency = 3

[jobs]
max_jobs = 8
output_limit = 20000
tail_lines = 200

[cron]
enabled = false
tick_seconds = 30
catch_up = false
max_allowance = 0.5
max_daily_allowance = 2.0
timeout_s = 900
max_steps = 30

[escalation]
enabled = false
after_failures = 2
# model = "opencode-go/<model-id>"

[trace]
enabled = true
max_events = 2000
```

- `subagents.max_steps` defaults to `0` (no step cap, with stall detection).
  A positive user-configured value remains a hard limit. Legacy `max_steps`
  arguments in `task` calls and batch items are accepted but cannot override
  that policy. Existing config files with a positive value retain their cap.
- `subagents.max_allowance` defaults to `0.2`; `0` means no cost cap. A positive
  value caps the child session independently. `max_steps = 0` and
  `max_allowance = 0` let a subagent run until it finishes, subject to the
  parent's own task budget when one is active.
- `subagents.max_concurrency` defaults to `3` and accepts an integer from `1` to
  `16`. It bounds concurrent tasks in a structured `task` plan. Invalid values
  fail plan execution with an orchestration configuration error before any task
  is dispatched.
- A structured `task` plan accepts 1–32 tasks. Each task requires `id`, `title`,
  `description`, `objective`, `prompt`, `completion_criteria`, `in_scope`,
  `out_of_scope`, `context`, `agent_type`, `dependencies`, and `report_format`;
  optional fields are `isolation` (`shared` or `worktree`), `permission_mode`
  (`read`, `write`, or `bash`), an `allowed_tools` subset of the subagent's
  tools, and `context_mode` (`fresh` or `fork`). Dependencies must reference
  known tasks and cycles are rejected; a failed or cancelled dependency cancels
  its dependents while unrelated tasks continue. Tasks with overlapping write
  scopes are serialized. The plan authorizes as the highest capability any task
  requires, and dependency reports included in child prompts are bounded to
  4,000 characters each (12,000 total).
- `context_mode = "fork"` seeds a child with filtered parent history (at most 40
  messages and 16,000 characters; system messages, reasoning, attachments, raw
  tool arguments, and orphaned or incomplete tool pairs are dropped, and long
  entries and tool results are truncated). The default is `fresh`.
- Children cannot launch further children; `task` is not available to subagents.
- Built-in subagents are `explore` (non-mutating investigation, omits project
  instructions), `plan` (non-mutating architecture and planning), `review`
  (non-mutating one-pass review without re-reading unchanged files or
  repeating searches), `verification` (explicit read/search/inspection tools
  plus `verify` and `bash`; excludes project-mutating tools; requires command
  evidence and ends with `VERDICT: PASS|FAIL|PARTIAL`), and `general`
  (writable). `explore`, `plan`, and `review` use the strict read-only tool
  set plus `bash` (no `verify`) and cap their permission mode at `bash`, so
  they can run read-only shell inspection such as `git status`, `git diff`,
  and `git log` through normal permission checks; a task or launch capped to
  `permission_mode = "read"` removes `bash` and requires no shell. Custom
  subagent frontmatter supports `disallowed_tools` and
  `omit_project_instructions` in addition to `tools`, `read_only`, `role`,
  `model`, and `description`. `read_only: true` still intersects with the
  strict read-only tool set and never gains shell or verifier tools.
- `task` launch authorization reflects the agent's capability: `write` if
  allowed tools can mutate state, `bash` if `bash`, `verify`, or `execute_code`
  are allowed (including the default `explore`, `plan`, and `review`
  specialists), otherwise `read`. Child tool calls still go through their own
  permission checks and the configured sandbox. Background single-task launches
  return structured fields (subagent name, session id, allowance, error,
  background flag) and deliver the result through the background sink without
  polling.
- TUI subagent cards retain the final Markdown report up to 32,000 characters
  (showing a truncation note when cut) and offer `open full transcript`.
  The viewer loads the child session's persisted messages, tool calls/results,
  and diffs in a windowed modal with `r` refresh and earlier-message loading;
  it does not switch the active session. Shell job cards are not subagent
  transcripts and do not show that action. Bounded actor snapshots keep Markdown
  messages ahead of old tool rows, while historical permission, question,
  budget, and runtime notices remain parent-timeline-only and are not replayed
  in the dialog.
- Known limitation: shell-capable non-mutating specialists (`explore`, `plan`,
  `review`, and `verification`) run `bash` (and `verify` for verification)
  under the normal permission policy and configured sandbox, not a dedicated
  hard sandbox. Their tool allowlists block project-mutating tools and their
  prompts forbid modifying project files or repository state, but a shell
  command could technically mutate files; temp-only probe scripts are a
  prompt rule, not an enforced sandbox.
- Jobs are process-local. They do not survive a daemon restart.
- Task records are stored in the `tasks` table of `~/.siwah/state.db` (up to 200
  per session). Shell task output is stored under `~/.siwah/task-outputs/`, up
  to 2,000,000 bytes per task with a 4,000-character preview and throttled
  `task.output` events (at most one every 0.25 seconds). Task output can be read
  through the daemon API in pages up to 1,000,000 characters. Background agent
  tasks and shell tasks can be cancelled; a cancellation is reported only after
  the daemon confirms the task is terminal. The TUI `/tasks` activity inspector
  reloads up to 100 recent tasks and shows child transcripts, paged output, and
  confirmed cancellation.
- Cron jobs persist in `~/.siwah/harness/cron.json`; automatic execution is
  opt-in through `[cron].enabled`. The daemon runs one job at a time with an
  execution lock. `max_allowance` is the default per-job cap,
  `max_daily_allowance` caps the total for the local day, and `timeout_s` bounds
  the wall clock. `catch_up = false` skips runs missed while the daemon was
  down instead of starting them all at once. Jobs are read-only unless they
  were created with `--allow bash`, `--allow write`, or `--allow network`.
- Escalation is opt-in and emits a visible event when it switches models.
- Traces store per-step model, latency, token, allowance, and tool data. View
  them with `siwah trace <session-id>`. `trace.max_events` bounds retained rows
  per session; older rows are pruned as new steps arrive.

## Buddy companion

```toml
[buddy]
enabled = false
visible = true
notifications = false
muted = false
notification_frequency = "normal"   # low | normal | high
style = "minimal"                   # minimal | sprite

[roles]
buddy = "opencode-go/<model-id>"    # optional model override
```

- Buddy is an optional read-only companion and is disabled by default. It
  answers questions through the provider router with no tools: it does not
  inspect files, run commands, edit files, spawn agents, request permissions,
  or persist its own turns. The client supplies bounded conversation history
  and displays replies locally.
- `enabled` turns the feature on; `visible = false` hides its welcome entry;
  `muted = true` silences notifications; `notifications = true` allows local
  TUI notices for task and verifier activity while the user is not typing and
  no dialog is open. `notification_frequency` selects the minimum interval
  between notices (`low` 180 seconds, `normal` 60 seconds, `high` 15 seconds),
  with duplicate notices deduplicated for 300 seconds. `style` selects the
  `minimal` or `sprite` dialog presentation; the sprite is a static pixel
  hornbill (never animated).
- `[roles].buddy` optionally pins a model reference for Buddy; invalid or empty
  values are ignored, and the session model is used when unset. Missing or
  malformed `[buddy]` values fall back to the defaults, and the config file is
  never rewritten by reading these settings.
- In the TUI, `/buddy [question]` opens the dialog (or use the `/buddy` welcome
  entry when visible and enabled). When disabled, the dialog explains how to
  enable Buddy and makes no model calls. `Alt+H` or "Hand off to main agent"
  copies a delimited, read-only suggestion brief into the composer without
  sending it or changing the session. Buddy errors are sanitized; retryable
  provider failures keep the question so Enter can retry.

## TUI themes

`/theme` lists the built-in palettes (`siwah-dark`, `siwah-light`,
`obsidian-dark`, `ivory-light`, `classic-navy`, `tokyo-night`, `solarized`,
`terminal-native`, and `mono`) and any JSON themes found in
`~/.siwah/harness/themes/` or `<workspace>/.siwah/themes/`. `mono` is selected by
`NO_COLOR`, and `obsidian-dark` is the document layout's default when no theme
is configured. A theme file uses the stable semantic color tokens:

```json
{
  "name": "ocean",
  "dark": true,
  "colors": {
    "background": "#0b1020",
    "panel": "#111936",
    "panelAlt": "#182244",
    "border": "#2b3a62",
    "borderFocus": "#5aa9ff",
    "text": "#dce7ff",
    "muted": "#9fb2d6",
    "dim": "#6d7ea3",
    "accent": "#5aa9ff",
    "accentAlt": "#ff7ab6",
    "success": "#7fe0a7",
    "warning": "#f0c36a",
    "error": "#ff8a8a",
    "user": "#8cc4ff",
    "assistant": "#dce7ff",
    "tool": "#f0c36a",
    "diffAddedBg": "#143a2b",
    "diffRemovedBg": "#3a1a24",
    "selection": "#22345c"
  }
}
```

Additional accepted tokens are `syntaxKeyword`, `syntaxString`, `syntaxNumber`,
`syntaxFunction`, `syntaxType`, `syntaxComment`, `syntaxPunctuation`,
`markdownHeading`, `markdownCode`, `markdownLink`, `markdownQuote`,
`markdownMarker`, `diffHunkBg`, `diffHunkText`, `diffMetaText`, `onAccent`, and
`onWarning`. Missing colors inherit from `siwah-dark` or `siwah-light` according
to `dark`. Three- or six-digit hex colors and `transparent` are accepted; invalid
files are ignored. Built-in palettes meet WCAG AA contrast for text, syntax,
Markdown, diff, selection, and badge pairs. On 256- and 16-color terminals siwah
maps colors to the nearest readable palette values while keeping diff and
selection surfaces distinct, and preserves terminal-default (`undefined`) tokens
used by `mono` and `terminal-native`. The selected name is stored in
`~/.siwah/harness/tui.json`.

The document layout is the default:

```json
{
  "layout": "next",
  "theme": "obsidian-dark"
}
```

`SIWAH_TUI_LAYOUT=classic` overrides the file for one launch. The `next`
document layout removes the top bar and role labels, aligns the transcript to a
single left inset, uses a single adaptive composer, and keeps a compact footer
for context usage, effort, and workspace state (transient notices only when
needed); runtime activity stays in the activity bar above the composer.
Diff-like shell output renders as an embedded diff, and expanded tool cards
include a bottom collapse control. Set `"layout": "classic"` to return to the
previous shell.

## Environment variables

| Variable | Effect |
|---|---|
| `SIWAH_HOME` | Alternate data root; default `~/.siwah` |
| `SIWAH_CONFIG` | Explicit config file path |
| `SIWAH_SERVER` / `SIWAH_TOKEN` | Daemon endpoint and token for the TUI or a client |
| `SIWAH_SESSION` | Session to open at TUI startup |
| `SIWAH_WORKSPACE` | Workspace for sessions created by the TUI |
| `SIWAH_THEME` | Built-in or custom theme name (`siwah-dark`, `obsidian-dark`, …); document layout defaults to `obsidian-dark` |
| `SIWAH_TUI_LAYOUT` | `classic` or `next` document layout |
| `SIWAH_SKILLS_POLICY` | `all` (default) or `locked` project-skill trust policy |
| `SIWAH_TRUST_PROJECT_PROMPT` | Set to `1` (or `true`/`yes`) to allow project `.siwah/SYSTEM.md`, `.siwah/APPEND_SYSTEM.md`, and `.siwah/RULES.md` into the prompt |
| `SIWAH_TUI_CONFIG` | Alternate `tui.json` path |
| `SIWAH_TUI_BINARY` | Explicit compiled TUI binary |
| `NO_COLOR` | Select the monochrome theme |
| `SIWAH_PERMISSION_MODE` | Permission mode set by the launcher (`--allow-all`) |
| `SIWAH_SUPERVISOR_KEY` | HMAC key path override; default `~/.siwah/supervisor.key` |
| `SIWAH_LSP` | Set to `off` to force the grep/ripgrep fallback and disable post-edit diagnostics |
| `SIWAH_LSP_DIAGNOSTICS` | Set to `0` to disable automatic post-edit LSP diagnostics |
| `TAVILY_API_KEY` | Web search backend key when `[web].search_backend` resolves to Tavily |
| `BRAVE_API_KEY` | Web search backend key when `[web].search_backend` resolves to Brave |
| `SEARXNG_URL` | Self-hosted SearXNG base URL for web search |
| `ANTHROPIC_API_KEY` | Native Anthropic provider key |
| `GEMINI_API_KEY` | Native Gemini provider key |
| `SIWAH_TEST_DOCKER` | Set to `1` to run Docker sandbox tests |

Internal daemon variables `SIWAH_RUNTIME_TOKEN` and `SIWAH_SUPERVISOR_NONCE` are
set by the supervisor or by `siwah serve`. Do not set them by hand except when
debugging a specific supervisor flow.

The bootstrap accepts `SIWAH_SOURCE`, `SIWAH_REPO`, `SIWAH_REPO_URL`,
`SIWAH_BRANCH`, `SIWAH_SKIP_TUI`, and `SIWAH_SKIP_SHELL` for non-default
installs.

## Minimal custom configuration

```toml
[providers.local]
api = "openai_chat"
base_url = "http://127.0.0.1:11434/v1"
models_url = "http://127.0.0.1:11434/v1/models"
auth = { scheme = "none" }

[roles]
main = "local/<model-id>"

[permissions]
mode = "ask"

[sandbox]
enabled = true
backend = "docker"
image = "python:3.12-slim"
network = false
```

Use a model ID that the local endpoint actually reports. siwah does not validate
or hardcode third-party model names.

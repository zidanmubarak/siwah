# siwah

siwah is a terminal coding agent built on the 1.7.0 codebase. It keeps the
agent loop, provider layer, TUI, sessions, and extension system, and adds
siwah's permission model, checkpoints, recovery, verification, plan mode, and
workflow tools.

This is the `v2` development line (`2.0.0-dev.0`). It is source-installed
while it is still unstable. There is no npm release or binary release yet.

## Install from source

Requirements: Node.js 22.19 or newer, Git, and npm.

```bash
git clone https://github.com/zidanmubarak/siwah.git
cd siwah
git switch v2
npm ci --ignore-scripts
npm run hydrate:model-data
npm run build
node packages/coding-agent/dist/bundle/cli.js --version
```

The version command should print:

```text
siwah 2.0.0-dev.0 (base 1.7.0)
```

`npm run hydrate:model-data` downloads model metadata from `models.dev`. If the
generated data is already present, `npm run build:offline` avoids the network.

Run the built CLI in the directory you want it to work in:

```bash
node /path/to/siwah/packages/coding-agent/dist/bundle/cli.js
```

Or install a local command:

```bash
cd packages/coding-agent
npm link
siwah --version
```

The configuration directory is `~/.siwah/agent/`. A legacy
`PI_CODING_AGENT_DIR` is still accepted, but new installs should use
`SIWAH_CODING_AGENT_DIR`, or `--agent-dir`.

## Features

- Streaming agent loop with read, edit, write, bash, grep, find, and image
  tools.
- `ask`, `auto-edit`, and `yolo` permission modes; workspace and secret-path
  guards; catastrophic-command denial; credential redaction.
- Read-only plan mode, todos, structured questions, and harness import.
- Shadow checkpoints, undo, rewind, and a verifier repair loop.
- Multi-provider model layer: OpenAI-compatible APIs, Anthropic, Google,
  Bedrock, OpenRouter, and custom providers.
- TUI with Markdown, diffs, themes, `NO_COLOR`, and an ASCII fallback.
- Extensions, skills, prompt templates, MCP servers, and codemode scripts.

## Permissions

The permission layer is an application-level guard, not an OS sandbox. Use a
container or VM when you need filesystem, process, or network isolation. See
[docs/PERMISSIONS.md](docs/PERMISSIONS.md),
[docs/RECOVERY.md](docs/RECOVERY.md), and
[docs/WORKFLOW.md](docs/WORKFLOW.md).

## Packages

| Package | Description |
|---|---|
| **[@zidanmubarak/chord](packages/chord)** | Object runtime for apps across processes: contracts, documents, stores, links, plugins, HTTP, workers, and clients |
| **[@zidanmubarak/siwah-telemetry](packages/telemetry)** | Vendor-neutral telemetry contracts and typed schemas |
| **[@zidanmubarak/siwah-ai](packages/ai)** | Unified multi-provider LLM API |
| **[@zidanmubarak/siwah-durable](packages/durable)** | Durable conversation, task, and document runtime |
| **[@zidanmubarak/siwah-agent-core](packages/agent)** | Agent runtime with tool calling and state management |
| **[@zidanmubarak/siwah-coding-agent](packages/coding-agent)** | Interactive coding agent CLI |
| **[@zidanmubarak/siwah-tui](packages/tui)** | Terminal UI library with differential rendering |

## Compatibility names

Some names stay unchanged because they are API, storage, or wire contracts:

- `piConfig` in `package.json` is the package manifest schema.
- `PI_*` environment variables remain accepted where they existed before.
- Extensions receive the API global `pi`; existing extensions keep working.
- Durable entry and document kinds keep the `pi.*` prefix.
- Provider API ids keep `pi-messages`, `pi-decision`, and `pi-image`.

The product, executable, config directory, npm package scope, and user-facing
strings use `siwah`.

## Development

```bash
npm install --ignore-scripts
npm run build
npm run check
./test.sh
node packages/coding-agent/dist/bundle/cli.js
```

`npm run check` runs formatting, lint, type checks, entry-graph checks, and the
browser smoke test. Tests are separate.

## Contributing

Open a branch from `v2`, make the change, run `npm run check` and the relevant
tests, then open a pull request. See [CONTRIBUTING.md](CONTRIBUTING.md) and
[AGENTS.md](AGENTS.md) for the repository rules.

## License

MIT. siwah is derived from the MIT-licensed the 1.7.0 base codebase; the original
copyright notice is kept in [LICENSE](LICENSE).

# Install siwah 2.x

siwah 2.x is installed from source while it is in development. There is no
public siwah npm package, binary release, or bootstrap installer yet. The
upstream installer cannot install or upgrade siwah; do not use it.

## Requirements

- Node.js 22.19 or newer
- Git
- npm
- A terminal supported by siwah's TUI (Windows Terminal or Git Bash on Windows)

## Source install

```bash
git clone https://github.com/zidanmubarak/siwah.git
cd siwah
git switch v2
npm ci --ignore-scripts
npm run hydrate:model-data
npm run build
node packages/coding-agent/dist/bundle/cli.js --version
```

`npm run hydrate:model-data` downloads model metadata from `models.dev`. A
release-aligned checkout may already contain the generated data; in that case
use `npm run build:offline` to avoid the network.

The development executable is `siwah`. The configuration directory is
`~/.siwah/agent/`, using the standard agent layout. Sessions, themes, extensions,
skills, prompt templates, and `permissions.json` live there.

## Run

From a project directory:

```bash
node /path/to/siwah/packages/coding-agent/dist/bundle/cli.js
```

Or add a local launcher to your shell. Unix:

```bash
alias siwah='node /path/to/siwah/packages/coding-agent/dist/bundle/cli.js'
```

PowerShell:

```powershell
function siwah { node "C:\path\to\siwah\packages\coding-agent\dist\bundle\cli.js" @args }
```

`cd packages/coding-agent && npm link` also creates a `siwah` command, but
the source bundle is the supported path until a release artifact exists.

Run `/login` inside the TUI to configure a provider. Default startup is
offline except for the provider request you explicitly make; remote catalogs,
update checks, and tool downloads are opt-in. See `docs/NETWORK.md`.

## Update

```bash
git pull --ff-only
npm ci --ignore-scripts
npm run hydrate:model-data
npm run build
```

Never run `siwah update`; core self-update is disabled. Do not run the
upstream `npm run publish` or `npm run release:*` scripts from this checkout.

## Isolated test install

To test without touching a real home directory:

```bash
HOME=/tmp/siwah-home USERPROFILE=/tmp/siwah-home \
  node packages/coding-agent/dist/bundle/cli.js --version
```

On PowerShell set `HOME` and `USERPROFILE` in the same session. The test home
is independent of `~/.siwah`.

## Troubleshooting

- `--version` should print `siwah 2.0.0-dev.0 (base 1.7.0)`.
- If model data is missing, run `npm run hydrate:model-data` or restore the
  release-aligned generated data before `npm run build:offline`.
- On Windows, the bash tool needs Git Bash. Set `shellPath` in settings if it is
  not found automatically.
- Run `npm run check` for lint, formatting, type checks, and entry-graph
  validation. Tests are run separately with `./test.sh` or the targeted package suites.

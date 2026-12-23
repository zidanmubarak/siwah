# Plugins

A siwah plugin is a **declarative bundle** of harness data. It can add skills,
slash commands, subagents, hooks, and MCP servers. Siwah never imports Python
code from a plugin, so installing a plugin does not add executable code to the
agent process.

Hooks are the exception to "no code": a hook is a command that runs when its
event fires. Install plugins only from sources you trust.

Plugins are global. For a third-party skill that belongs to one repository, use
`siwah skills add owner/repo --skill NAME` instead: it installs into
`<workspace>/.siwah/skills/` and records provenance in
`<workspace>/.siwah/skills.lock.json`. See [Skills](SKILLS.md).

## Format

```text
my-plugin/
├─ plugin.toml
├─ skills/
│  └─ review/
│     └─ SKILL.md
├─ commands/
│  └─ review.md
├─ subagents/
│  └─ reviewer.md
├─ hooks/
│  └─ format.json
└─ mcp.json
```

`plugin.toml`:

```toml
name = "my-plugin"
version = "0.1.0"
description = "Project review helpers"
author = "Your Name"
license = "MIT"
homepage = "https://example.com/my-plugin"
```

`name` must be lowercase letters, digits, and hyphens. All other files are
optional. Limits: 5,000 files and 20 MB per plugin. Symlinks and zip entries
that escape the plugin directory are rejected.

Each component uses the same format as the corresponding harness directory:

- `skills/<name>/SKILL.md` — agentskills.io-style skill;
- `commands/*.md` — slash command with optional frontmatter and `$ARGUMENTS`;
- `subagents/*.md` — subagent spec with frontmatter;
- `hooks/*.json` — the JSON hook contract;
- `mcp.json` — a `{ "servers": { ... } }` object using the normal MCP schema.

## Install and manage

```bash
siwah plugin install ./my-plugin
siwah plugin install ./my-plugin.zip
siwah plugin install github:owner/repo[@branch]
siwah plugin install https://example.com/my-plugin.zip
siwah plugin update my-plugin
siwah plugin list
siwah plugin info my-plugin
siwah plugin disable my-plugin
siwah plugin enable my-plugin
siwah plugin remove my-plugin
```

`install` copies the bundle to `~/.siwah/plugins/<name>/` and records its
source and a SHA-256 checksum in `.source.json`. `update` reinstalls from the
recorded source while preserving the enabled/disabled state. Remote sources are
downloaded over HTTP(S); GitHub shorthand and `https://github.com/owner/repo`
URLs download the repository archive. `remove` asks for confirmation unless you
pass `--yes`. `disable` leaves the files in place and makes the loaders ignore
them. `install` prints a capability summary and warns when a plugin defines
hooks, MCP servers, or executable extensions. A plugin may also contain an
`extension.json` subprocess extension; see [Extensions](EXTENSIONS.md).

## Plugin catalogs

A plugin catalog is a JSON file or HTTP(S) endpoint with a `plugins` list:

```json
{
  "plugins": [
    {
      "name": "demo",
      "version": "1.2.3",
      "description": "Demo bundle",
      "source": "github:owner/demo@main",
      "checksum": "<sha256 from siwah plugin info>",
      "tags": ["demo"]
    }
  ]
}
```

```bash
siwah plugin search demo --index ./plugins-index.json
siwah plugin install demo --index ./plugins-index.json
SIWAH_PLUGIN_INDEX=https://example.com/plugins.json siwah plugin search
```

If the catalog entry has `checksum`, installation verifies the installed plugin
tree against it and removes the copy on mismatch. Direct paths, archives,
GitHub sources, and URLs still work without a catalog. Review the capability
summary and any hook/MCP warning before enabling a third-party plugin.

Claude Code plugin bundles (`.claude-plugin/plugin.json`, `skills/`,
`commands/`, `agents/`, `hooks/`, `.mcp.json`) are converted on install:
`agents/` becomes `subagents/`, `.mcp.json`'s `mcpServers` become `mcp.json`'s
`servers`, and a `plugin.toml` is generated from the JSON manifest. Review the
installed files before enabling a converted bundle.

The loaders read plugins at session start. Start a new session (or restart the
daemon) after installing, enabling, or disabling a plugin. The TUI command
palette reloads on demand, but a pinned system prompt may not mention a new
skill until the next session.

## Precedence

- Project files (`.siwah/skills`, `.siwah/commands`, `.siwah/subagents`) win.
- Enabled plugins come next.
- The global harness in `~/.siwah/harness/` is the fallback.

For MCP servers, your own `~/.siwah/harness/mcp.json` wins over a plugin with the
same server name. A plugin-provided server cannot be deleted with
`siwah mcp remove`; disable or remove the plugin instead.

## Example: Context7 bundle

`plugin.toml`:

```toml
name = "context7"
version = "0.1.0"
description = "Context7 documentation lookup"
```

`mcp.json`:

```json
{
  "servers": {
    "context7": {
      "transport": "http",
      "url": "https://mcp.context7.com/mcp/oauth",
      "auth": "oauth",
      "scopes": ["profile", "email"],
      "description": "Context7 library docs"
    }
  }
}
```

Install and authorize:

```bash
siwah plugin install ./context7
siwah mcp auth context7
siwah mcp test context7
```

The `mcp auth` flow is generic OAuth discovery, not Context7-specific. For a
headless machine use `siwah mcp auth context7 --device`; for a remote terminal
use `--no-browser` and open the printed URL yourself.

## Security

- A plugin is data, but hooks execute commands and MCP servers receive tool
  calls. Install only bundles you trust.
- Plugin MCP servers use the same permission rules as user-configured servers.
- A plugin cannot edit the kernel, evaluation fixtures, or manifest.
- Do not put API keys or OAuth tokens in `plugin.toml` or `mcp.json`. Use the
  OAuth flow, an environment variable through `client_secret_env`, or the normal
  MCP headers with the understanding that headers are stored on disk.
- Removing a plugin deletes only `~/.siwah/plugins/<name>/`; it does not delete
  OAuth state. Use `siwah mcp logout <server>` for that.

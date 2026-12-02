# @zidanmubarak/siwah-coding-agent

The siwah coding agent CLI: a terminal agent with read, edit, write, bash,
grep, find, and image tools, sessions, providers, extensions, permissions,
checkpoints, recovery, and plan mode.

This package is part of the siwah source monorepo. There is no published npm
release yet.

## Run from source

From the repository root:

```bash
npm ci --ignore-scripts
npm run hydrate:model-data
npm run build
node packages/coding-agent/dist/bundle/cli.js
```

Or link the package:

```bash
cd packages/coding-agent
npm link
siwah
```

The config directory is `~/.siwah/agent/`.

## Documentation

- [CLI](docs/cli.md)
- [Providers](docs/providers.md)
- [Models](docs/models.md)
- [Extensions](docs/extensions.md)
- [Themes](docs/themes.md)
- [Skills](docs/skills.md)
- [Prompt templates](docs/prompt-templates.md)
- [MCP](docs/mcp.md)

## License

MIT. The original upstream copyright notice is kept in the repository
`LICENSE`.

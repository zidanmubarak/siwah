# Network behavior

siwah has no hosted service of its own and no telemetry. This document lists
every outbound path outside the selected model provider, user-configured MCP
servers, and URLs the user opens deliberately.

## Default startup

A default TUI startup with no configured packages or MCP servers makes no
outbound request. The startup path only checks local files and local binaries.

| Path | Default | Trigger | Opt-in |
|---|---|---|---|
| Selected model provider | Provider requests only after a prompt or explicit provider action | User sends a message; `/login`; model refresh when credentials change | Configure a provider |
| MCP servers | Off until a server is configured | Session start for configured servers; `/mcp`; `siwah mcp` | User `mcp.json` |
| Configured siwah/npm/git packages | Off until packages are configured | Startup resource load, `/reload`, `/new`, `/resume`, `/fork`, `install`, `update --extensions` | User package settings or commands |
| pi.dev release check | **Off** | None | `SIWAH_ALLOW_PI_VERSION_CHECK=1` |
| pi.dev remote model catalog | **Off** | None at startup | `SIWAH_REMOTE_MODEL_CATALOG=1` |
| GitHub `rg`/`fd` download | **Off** | `grep`/`find`/TUI tool setup when a binary is missing | `SIWAH_ALLOW_TOOL_DOWNLOAD=1` |
| Configured-package update check | **Off** | TUI startup | `SIWAH_CHECK_EXTENSION_UPDATES=1` |
| siwah core self-update | **Disabled** | `siwah update` exits 1 without installing | None |
| `/share` | **Removed** | None | None |
| Radius provider, login, MCP, artifacts | **Disabled** | None | None |
| `/bug` upload | **Removed**; local zip only | `/bug` writes a zip in the current directory | None |
| `/llama` model picker | Off until the user opens it | User chooses a model; the local llama.cpp server fetches it | User action |
| siwah/npm/git package install or update | Off until the user configures or runs it | User command or configured package resource | User settings/command |
| Telemetry/analytics | **None**; no sender exists | None | None |

## Detailed paths

### pi.dev

| Consumer | URL | State |
|---|---|---|
| Version check | `https://pi.dev/api/latest-version` | Opt-in only; `SIWAH_ALLOW_PI_VERSION_CHECK=1` |
| Remote model catalog | `https://pi.dev/api/models/providers/<id>` | Opt-in only; `SIWAH_REMOTE_MODEL_CATALOG=1`; override with `SIWAH_MODEL_CATALOG_URL` |
| Installer metadata | `https://pi.dev/api/installer/releases/...` | Reachable only from the disabled self-update code; `siwah update` refuses before it |
| Installer hints | `https://pi.dev/install.sh`, `install.ps1` | Dead text in the disabled self-update path |
| Changelog link | `https://pi.dev/changelog` | Only in the disabled update notification; `/changelog` reads the local package changelog |
| Share viewer | `https://pi.dev/session/#...` | `/share` is removed |
| MCP OAuth Client ID Metadata Document | `https://pi.dev/oauth/client.json` | Removed. siwah uses dynamic client registration and never claims siwah's document |

The opt-in catalog is a siwah-hosted service. Enabling it sends a siwah User-Agent
and the provider IDs requested. If that service is unavailable or unwilling to
serve siwah, leave it off. There is no siwah-hosted equivalent.

### Radius

Radius is removed from the built-in provider list, the provider registry ignores
`oauth: "radius"` config entries, and the login/MCP/artifact flows are
unreachable. `/bug` no longer uploads to `radius.pi.dev`; it only writes a local
zip. The old Radius implementation files remain as dead code to keep the
upstream diff reviewable, but no reachable path calls them.

`radius.pi.dev` also appears in the build-time model catalog sources and in the
dead provider files. It is not contacted by the runtime or the normal build
once model data is pinned (see below).

### MCP OAuth

`siwah` identifies itself to MCP authorization servers as `siwah` and uses
dynamic client registration. It does not send a Client ID Metadata Document
URL. A server that requires a Client ID Metadata Document cannot be used; the
sign-in fails with a clear error and the limitation is recorded here.

### rg and fd

The TUI checks for system `rg` and `fd` at startup. If one is missing, it
reports a warning and does not download it. Set `SIWAH_ALLOW_TOOL_DOWNLOAD=1`
to restore the GitHub release download. `PI_OFFLINE=1` still suppresses all
downloads.

### Build-time model data

`npm run build` fetches model metadata and writes the gitignored
`packages/ai/src/providers/data/`. Build-time sources are:

| Source | URL |
|---|---|
| models.dev v2 | `https://models.dev/experimental/v2.0/api.json` |
| models.dev decision metadata | `https://models.dev/models.json?type=decision` |
| NVIDIA NIM | `https://integrate.api.nvidia.com/v1/models` |
| OpenRouter | `https://openrouter.ai/api/v1/models` |
| Vercel AI Gateway | `https://ai-gateway.vercel.sh/v1/models` |
| Radius | `https://radius.pi.dev/v1/config` |

These requests are anonymous and happen only during an explicit build or model
data hydration. `npm run build:offline` avoids them and uses the existing
`packages/ai/src/providers/data/` directory.

### `/llama` and packages

The optional `/llama` extension searches Hugging Face and asks the local
llama.cpp server to download a model when the user selects one. Package
install/update sends the selected npm or git source to the registry or remote
the user configured. These are user-initiated actions, not startup traffic.
`PI_OFFLINE=1` disables package updates; the `/llama` extension has no separate
offline gate.

### Telemetry and crash handling

`enableAnalytics` and `trackingId` remain as inert settings for compatibility;
there is no sender in the repository. The first-run screen is a siwah welcome
without an analytics opt-in. Crash logs are local files and are included in a
`/bug` zip only when the user creates one.

## OpenCode Go

OpenCode Go is a built-in provider. Its built-in catalog is generated at build
time and contains its chat models. With the remote catalog off, siwah does not
refresh that list at startup, so a newly added OpenCode Go model appears only
after a new build or after the user opts into `SIWAH_REMOTE_MODEL_CATALOG=1`.
OpenRouter has the same tradeoff: its built-in catalog is used instead of a
key-specific list until the remote catalog is enabled. Provider requests still
carry `siwah/<version>` and a stable `x-opencode-session` per conversation.

## Verification

- `packages/coding-agent/test/siwah-phase2.test.ts` covers default-off version
  and catalog checks, disabled self-update, `NO_COLOR`, siwah themes, and the
  identity.
- `packages/coding-agent/test/siwah-opencode.test.ts` uses a local fake HTTP
  server and asserts the `siwah/2.0.0-dev.0` User-Agent, `x-opencode-client:
  siwah`, and stable `x-opencode-session` for one conversation and a different
  value for another.
- `packages/coding-agent/test/tools-manager.test.ts` asserts no download
  without the opt-in.
- `packages/coding-agent/test/version-check.test.ts` covers the opt-in gate.
- `packages/coding-agent/test/mcp-oauth-refresh.test.ts` covers dynamic client
  registration and the rejection of an explicit CIMD request.

A startup capture with a preload that logs `fetch`, `http(s).request`, and
`net.connect` recorded only the preload's own load marker. No outbound call was
made at 120x40 without `PI_OFFLINE`. The screen showed the expected
"Automatic download is disabled" warning for the missing `fd`. Running
`siwah update` and `siwah update --models` with the same preload also
recorded no call; both exited 1 with the disabled message.

## Deliberate non-goals

- No siwah-hosted model catalog, share viewer, installer, telemetry, or crash
  upload service.
- No automatic update check. `siwah update` is a deliberate no-op with an
  error exit code; update siwah through its own source or release channel.
- Provider requests, user MCP servers, user package sources, and URLs the user
  opens are outside this table by definition.

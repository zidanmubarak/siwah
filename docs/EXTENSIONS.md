# Extensions

A plugin can expose a subprocess extension through `extension.json` in the
plugin directory. Extensions speak newline-delimited JSON-RPC 2.0 over stdio and
declare their host capabilities in a manifest. They are opt-in executable code;
the plugin loader does not start them automatically.

## Manifest

```json
{
  "name": "demo",
  "version": "0.1.0",
  "description": "Example tools",
  "command": ["python", "server.py"],
  "capabilities": ["tools.list", "tools.call"],
  "timeout_s": 30,
  "runtime": "subprocess"
}
```

- `runtime` is `subprocess` by default. `wasm` runs a WASM module inside the
  plugin directory through the external `wasmtime` CLI (`wasmtime run MODULE`
  with arguments from `command[1:]`) and fails closed with a clear error when
  `wasmtime` is not on `PATH`. The WASM runtime is not bundled by siwah.

- `name` must match the plugin directory name.
- `command` is an argv list, not a shell string. Absolute executables and PATH
  lookups are allowed; relative executables must stay inside the plugin
  directory. Relative script arguments resolve against the plugin directory.
- `capabilities` is a subset of `tools.list` and `tools.call`. Any other value
  makes the manifest invalid. A method call is refused unless its capability is
  declared.
- `timeout_s` bounds each RPC exchange (default 30 seconds).

## Protocol

The host starts the process with a filtered environment (no provider keys,
tokens, or arbitrary variables), stdin/stdout pipes, discarded stderr, and the
plugin directory as cwd. It sends:

1. `initialize` with `{"protocolVersion": "0.1", "client": "siwah",
   "capabilities": [...]}`; the result must include the matching `name` and may
   include `version`.
2. `tools/list` (requires `tools.list`) returning
   `{"tools": [{"name", "description", "inputSchema"}]}`.
3. `tools/call` (requires `tools.call`) with
   `{"name": "...", "arguments": {...}}`.

Responses must be JSON-RPC 2.0 objects with the matching request id, within the
1 MB line limit and the configured timeout. A timed-out or crashed extension is
terminated and reported as an error; stderr is discarded and never printed.

## Commands

```bash
siwah plugin install ./demo
siwah extension list [--json]
siwah extension tools demo [--json]
siwah extension call demo echo --args '{"text":"hello"}'
```

`plugin install` includes `extensions=...` in its capability summary and warns
when a bundle contains extensions, hooks, or MCP servers.

## Agent tools

At the start of a run, enabled plugins with both `tools.list` and `tools.call`
capabilities are loaded as agent tools named `ext_<extension>_<tool>` (truncated
with a hash if needed). Tool calls are permission-checked with kind `network`
and preview `extension <extension>/<tool>`; a denied call never starts the
extension. Load or handshake failures emit `extension.error` (redacted) and a
TUI toast without failing the run. Newly installed extensions are picked up on
the next run; disabled plugins are skipped.

## Known limitations

- WASM support depends on an external `wasmtime` executable on `PATH`; siwah
  does not bundle a WASM runtime or grant WASI filesystem/network preopens.
- The filtered environment and capability manifest limit accidental secret
  exposure and undeclared host calls, but an extension process still runs with
  the user's OS permissions. Use OS-native sandboxing and trusted sources for
  untrusted code.

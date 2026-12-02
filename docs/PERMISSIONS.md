# Permissions

siwah 2.x authorizes tool calls in the core agent session, not only in an
extension. The mandatory check runs after every extension `tool_call` handler
and before the tool executes, so it sees the final argument object that
execution will use. An extension cannot turn it off, `--no-extensions` cannot
skip it, and a later extension cannot mutate the arguments after the check.

The hidden `siwah-security` extension adds the user-facing pieces: the
`--permission`, `--allow-all`, and `--bypass` flags, `/permissions`, and the
footer mode indicator. It is appended to `DefaultResourceLoader` even when
extensions are disabled and is neither built-in nor replaceable.

## Modes

| Mode | Reads | Writes (`write`, `edit`) | Shell (`bash`, `powershell`) | Other tools |
|---|---|---|---|---|
| `ask` (default) | allow | ask | ask | ask |
| `auto-edit` | allow | allow | ask | ask |
| `yolo` | allow | allow | allow | allow |

`ask` means the call needs approval. The approval dialog offers `Allow once`,
`Allow for session`, `Always allow`, and `Deny`. A session approval is keyed by
tool and path or command. `Always allow` covers the tool for the rest of the
session.

Switch modes in the TUI with `/permissions` (cycles `ask` -> `auto-edit` ->
`yolo`) or `/permissions <mode>`. Start in a mode with
`--permission <mode>`, `--allow-all`, or `--bypass`; the last two are aliases
for `yolo`. Startup precedence is `--allow-all`/`--bypass`, then
`--permission`, then `SIWAH_PERMISSION_MODE`, then the config file. Because
extension boolean flags are parsed by the generic unknown flag parser, write
`--allow-all` before a `-p` message or after the message, not directly before a
bare prompt.

When no interactive UI exists, every call that needs approval is denied. That
includes print mode, JSON mode, a non-interactive SDK session, and a subagent
child process. The failure is explicit; it never silently allows the call.

Plan mode enables a separate core read-only policy. It allows reads and an
allowlist of shell inspection commands, denies writes and unknown tools, and
cannot be overridden by rules, session approvals, or `yolo`. See
`docs/WORKFLOW.md`.

## Rules

Rules live in `permissions.json` under the siwah agent directory:

- default: `~/.siwah/agent/permissions.json`
- override: `SIWAH_PERMISSIONS_FILE=/path/to/permissions.json`

```json
{
  "mode": "ask",
  "rules": [
    { "tool": "bash", "command": "git *", "decision": "allow" },
    { "tool": "bash", "command": "git push *", "decision": "deny" },
    { "tool": "write", "path": "src/**", "decision": "allow" },
    { "tool": "read", "path": "vendor/**", "decision": "deny" }
  ],
  "denyPaths": ["**/private/**"]
}
```

Rules are checked from last to first, so a later rule overrides an earlier one.
A rule matches when every field it sets matches. `tool`, `path`, and `command`
use the same glob syntax: `*` matches within a path segment or text, `**`
matches across path separators, and `?` matches one character. Path rules match
absolute paths, workspace-relative paths, or the file name. Command rules match
the whole command string.

`denyPaths` adds glob patterns to the default secret deny list. Entries cannot
remove a default pattern.

## Path guard

File tool arguments are resolved against the session workspace. Reads are
allowed inside the workspace, the agent directory, and the shipped siwah
documentation/examples. Writes are allowed only inside the workspace. Both the
literal path and its real path must be inside an allowed root. That blocks
`..` traversal, symlinks, Windows junctions, drive-letter paths, UNC paths, and
other variants that resolve outside the workspace.

Windows paths compare case-insensitively; other platforms compare
case-sensitively. A path that is itself secret-like is denied before the root
check, so case variants of `.env` are denied on every platform.

The default secret deny list covers:

- `.env`, `.env*`, and nested variants
- `.ssh` directories and private keys (`id_rsa`, `id_dsa`, `id_ecdsa`,
  `id_ed25519`)
- `.aws/credentials`
- `.config/gcloud`
- `credentials.json`
- `.git-credentials`, `.netrc`, `_netrc`
- the siwah agent `auth.json`, `models.json`, debug log, `mcp-auth`,
  `sessions`, state database/backup/recovery files, and the checkpoint repository

File-tool writes to the permissions file and the siwah security sources are
also refused. Shell commands are not fully path-checked, so this is not a
sandbox guarantee for code that can invoke a shell.

Shell arguments are checked as well. A literal operand that resolves to a
secret-like path is denied even in `yolo`. A literal operand that is inside the
workspace but resolves outside it through a symlink or junction is also denied
in every mode. Destructive commands that target a filesystem root, a raw disk,
or system shutdown are denied in every mode, including common wrappers such as
`bash -c`, `cmd /c`, and `powershell -Command`. The checks are quote-aware token
scans, not a shell parser; computed paths and code inside an interpreter remain
outside the guard.

The guard is an application-level policy. It is **not** an OS sandbox. A
process that already has filesystem access, an extension running outside a tool
call, a raw temp file, or a command built through variables and substitutions
is outside its reach. Use an OS/container sandbox when isolation is required.

## Credential redaction

Tool results are scanned before they enter the transcript, session JSONL, or
public event listeners. Redaction replaces known token formats (including
OpenCode `oc_sk_...` keys, GitHub tokens, OpenAI-style keys, AWS/Google/Slack
tokens), private key blocks, bearer tokens, and keyed secrets such as
`token=...` or `password: ...` with `[REDACTED]`. It applies to:

- text blocks in tool result content
- `details` and `structuredContent`
- nested codemode/`ctx.executeTool` call arguments and errors recorded on the
  parent result
- streaming `tool_execution_update` partial results
- interactive `!` bash command and output before they are stored in the session

Object keys participate in matching, so `{ "token": "..." }` and
`{ "password": "..." }` are redacted even when the value has no recognizable
prefix. Image blocks are left untouched.

Known limits:

- an extension `tool_result` handler runs before the core redaction and sees the
  raw result; extensions are trusted code
- assistant tool-call arguments are not rewritten in the transcript
- full-output temp files keep the raw bytes; the path stays in `details`
- `tool_execution_start` arguments are emitted before execution and are not
  rewritten
- direct `tool.execute()`, `pi.exec()`, and extension code that does its own I/O
  are not tool calls and do not pass the core guard

## Entry points

Every model-issued tool call in an `AgentSession` goes through the same core
guard: built-in file tools, `bash`/`powershell`, extension tools, MCP tools,
`subagent`, and nested codemode calls. Nested calls carry `parentToolCallId`,
are validated, and are authorized again before execution.

A custom SDK `ResourceLoader` does not get the `siwah-security` extension, so it
has no approval dialog, `/permissions`, or footer status. The core guard still
runs: `ask` denies without a UI unless the SDK provides one. Include
`siwahPermissionsExtension` in the loader and bind a UI to get the same
behavior as the CLI.

Subagents run in a child process with their own session and policy. The parent
approves the `subagent` tool call; the child must approve its own calls. In
non-interactive child modes, ask decisions fail closed.

# Recovery, checkpoints, and verification

Phase 4 adds a built-in `siwah-recovery` extension. It uses a shadow Git
repository outside the project's `.git`, selected file/hunk undo, and a
verifier-in-the-loop repair budget. It does not change the project `.git`
index, stash, or refs.

## Checkpoints

The extension creates one shadow repository per session under the siwah agent
directory:

```text
<agent-dir>/siwah-checkpoints/<session>/repo.git
```

It uses the workspace as its work tree but always passes `--git-dir` and
`--work-tree`, and strips inherited `GIT_*` environment variables. The project's
own `.git` is excluded from snapshots and is never used for add, commit, or
reset.

Snapshots are created lazily:

- an `initial` snapshot before the first file-changing tool call in a prompt
- a `write:<call-id>` or `edit:<call-id>` snapshot after a successful file tool
- a `bash:<call-id>`/`powershell:<call-id>` snapshot after a shell call
- a `task:<call-id>` snapshot after a task tool call
- a `before risky bash` snapshot before destructive shell patterns
- a `before selected undo` backup before applying a selected undo

Common generated directories and `.git`, `.pi`, `.siwah`, `.siwah-next`,
`node_modules`, build output, caches, and the agent directory are excluded.
Credential-like paths are excluded from snapshots and checked again before a
restore. A checkpoint that already tracks a credential path is refused.

## Commands

| Command | Behavior |
|---|---|
| `/checkpoints` | List the session's checkpoint records |
| `/undo` | Restore the checkpoint before the latest one |
| `/undo <path>` | Undo the whole-file change in the latest turn |
| `/undo <path> hunk <n>` | Undo one hunk from the latest turn |
| `/rewind` | Select a checkpoint to restore |
| `/rewind <steps>` | Restore a checkpoint `steps` records back |
| `/changes` | Review files changed in the latest turn |
| `/changes workspace` | Review the user's uncommitted Git diff |
| `/changes <checkpoint-id>` | Review a specific initial checkpoint's turn |
| `/verify` | Run the project verifier manually |

Every restore or selected undo asks for confirmation. `/changes` shows the
inverse patch, then offers whole-file and per-hunk undo. A selected undo first
creates a `before selected undo` checkpoint. Whole-file undo writes only when
the live file still matches the turn's end state. Hunk undo applies a patch only
when its context matches; disjoint local edits are preserved and overlapping
edits are rejected. Rename and copy changes require a checkpoint rewind.

`--no-checkpoints` disables checkpoint recording for the run. The extension is
a built-in extension, so `--no-extensions` also disables it. A custom SDK
`ResourceLoader` must include `siwahRecoveryExtension` to get these commands.

## Conversation rewind

siwah's `/tree`, `/fork`, and `/clone` rewind, branch, or copy the conversation.
They do not restore workspace files. siwah checkpoints restore files and do not
rewind the conversation. Use `/tree` for the conversation and `/rewind` for the
workspace; neither operation implies the other.

## Verifier

`verify.toml` at the workspace root is authoritative:

```toml
[commands]
test = "npm test"
lint = "npm run lint"
typecheck = "npm run typecheck"
```

Only the `[commands]` table is parsed; values may be double-quoted JSON strings
or single-quoted strings. Without `verify.toml`, the verifier detects:

- Node `package.json` scripts `test`, `lint`, `typecheck`, and `type-check`,
  using the lockfile's runner when installed (`bun`, `pnpm`, `yarn`, or `npm`)
- Python `pytest`, `ruff`, and `pyright` when the modules/commands exist
- `go test ./...` and `go vet ./...`
- `cargo test`

A verifier command runs through the same siwah permission controller as the
`bash` tool. In `ask`/`auto-edit` it needs approval; in `yolo` it runs without a
prompt. Without a UI, an approval-required verifier is reported as denied and
unverified.

On the first write or edit tool call of a prompt, the verifier records a
baseline. At `agent_before_settle`, after edits, it runs again and compares full
failure fingerprints. It distinguishes:

- **new failures** (regressions or incomplete/denied checks)
- **pre-existing failures** present in the baseline
- **flaky** test runs that fail once and pass on one retry
- **unavailable** projects with no detected commands

New failures trigger at most three repair continuations. The repair message
contains the verifier summary and tells the model not to claim success. After
the budget is exhausted, a visible `siwah-verifier-failed` entry says the task
is unverified. When only pre-existing failures remain, one reminder asks the
model to name them and not claim verification passed. An aborted run skips
verification, and a verifier process is terminated when the run signal aborts.

`--no-verify` disables automatic repair checks for the run but leaves `/verify`
available.

## Limits

- This is not an OS sandbox. The shadow repository is an application-level
  recovery layer, not isolation from a process with filesystem access.
- Ignored files are not snapshotted, so a rewind leaves them untouched.
- The project's `.git` index and stash are preserved, but a checkpoint restore
  overwrites tracked workspace files; confirm before restoring.
- Git filters or global excludes can affect shadow snapshots. The shadow repo
  sets `core.autocrlf=false`, but it does not bypass arbitrary clean/smudge
  filters.
- The verifier trusts the project's `verify.toml` command list after the
  permission gate; do not run untrusted verifier commands with an approval
  policy that allows them automatically.

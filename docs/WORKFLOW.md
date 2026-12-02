# Plan mode, todos, questions, and harness import

Phase 5 adds the built-in `siwah-workflow` extension. It provides a read-only
plan mode, a visible todo list, the `ask_user` tool, and an optional copy-only
importer for 1.x harness resources.

## Plan mode

Switch with `/plan` (or start with `--plan`), and leave with `/build`. In plan
mode:

- `write` and `edit` are removed from the active tool set and denied by the
  core permission policy even if a call is replayed.
- Shell commands are allowed only when every pipeline segment is on the
  read-only allowlist. `ls`, `cat`, `head`, `tail`, `grep`, `rg`, `find`
  without `-delete`/`-exec`, `git status`, `git diff`, `git log`, `git show`,
  `git grep`, and similar inspection commands are allowed. Redirection, shell
  substitution, `git checkout`, `git reset`, `rm`, package scripts, and
  interpreters are denied.
- Secret-path and catastrophic-command checks still run first. `git show
  HEAD:.env` is treated as a secret operand.
- Rules and session approvals cannot override plan mode. Unknown tools are
  denied, except `ask_user`, `todo`, and `tool_search`.
- The final assistant answer is written to `.siwah/plan.md`. Edit the file
  if needed, then run `/execute-plan`; it switches back to build mode and asks
  the agent to execute the plan step by step.

`/todos` shows the current list. The `todo` tool replaces or reads it; item
statuses are `pending`, `in_progress`, `done`, and `blocked`. The footer shows a
compact progress summary and the TUI shows a widget.

The read-only guard is an application-level policy, not an OS sandbox. It
prevents the normal tool pipeline from changing files, but trusted extension
code, a direct process outside the tools, and an already-running shell are
outside its reach.

## User questions

The `ask_user` tool asks one question or up to eight independent questions:

```json
{
  "question": "Where should this run?",
  "header": "Target",
  "options": [
    { "label": "Local", "description": "Use the current machine" },
    { "label": "Container", "description": "Use the project container" }
  ],
  "multiple": false,
  "allow_custom": true
}
```

- Options are limited to eight distinct labels; a custom answer is available
  unless `allow_custom` is false.
- `multiple` uses a repeated selector; selected items are toggled with `[x]`,
  and `Done` submits them.
- Several questions use `questions: [...]`; one object per question.
- Non-interactive modes fail closed with an explanatory error.
- Answers are returned in the tool result and redacted by the normal tool-result
  redaction layer before reaching the session.

## Import 1.x harness resources

Run:

```text
/import-harness
```

This is a preview. Add `--apply` to copy:

```text
/import-harness --apply
```

The source is `~/.siwah/harness/` (or `$SIWAH_HOME/harness`) and the destination
is the siwah agent directory (`~/.siwah/agent`). The importer copies:

- `skills/**` to `skills/**`
- `commands/*.md` to `prompts/<name>.md` using the frontmatter `name` when
  present
- `tool_guidance/*.md` concatenated into `APPEND_SYSTEM.md`

It never overwrites an existing destination. It skips configuration and
credential-bearing data by default: `config.toml`, `auth.json`, `mcp.json`,
`tui.json`, `cron.json`, `profiles/`, `hooks/`, and `subagents/`. Text resources
that contain credential-like values are skipped. The 1.x `prompts/system.md` is
not copied because it uses 1.x template placeholders; merge it manually.

Only the user-level 1.x harness is imported. Project `.siwah/` resources are not
copied, and project resources in 2.x remain gated by siwah project trust. The
importer is optional and does not run on startup.

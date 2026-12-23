# Skills

A skill is a directory containing `SKILL.md` plus optional support files. The
agent sees a short name and description in its prompt and loads the full body
only when it calls `skill_view` or when a user invokes `/skill:NAME`.

Skills are data. Siwah does not import or execute code from a skill. A skill can
describe a shell command or show a script file, but the normal permission policy
still applies before anything runs.

## Format

```text
my-skill/
├─ SKILL.md
├─ references/
│  └─ patterns.md
└─ templates/
   └─ example.py
```

`SKILL.md` starts with YAML frontmatter:

```markdown
---
name: async-python-patterns
description: Use when writing or reviewing asyncio code.
license: MIT
compatibility: siwah >= 1.4
allowed-tools: read_file, edit_file, bash
---

# Async Python patterns

...
```

`description` is required for an externally installed skill. `license`,
`compatibility`, and `allowed-tools` are recorded or displayed but are not
enforced as a sandbox. `disable-model-invocation: true` keeps the skill
readable with `/skill:NAME` but removes it from the automatic index.

The skill folder name is the skill name. It must be lowercase letters, digits,
and hyphens, at most 64 characters. Siwah does not silently rename a folder.

Limits for `siwah skills add`:

| Limit | Value |
|---|---|
| `SKILL.md` | 64 KB |
| One support file | 1 MB |
| Total installed files | 500 files, 10 MB |
| Git checkout | 500 MB |

Symlinks, submodules, non-regular files, paths outside the skill directory, and
secret-like content are rejected.

## Discovery

Project skills are read recursively from:

```text
<workspace>/.siwah/skills/
<workspace>/.agents/skills/
<workspace>/.claude/skills/
```

A directory containing `SKILL.md` is a skill root and is not scanned further.
Ignore files are honored. Plugin skills and `~/.siwah/harness/skills/` follow.
A project skill with the same name wins over a global or plugin skill.

## Install from a source

```bash
# List candidates without writing anything
siwah skills add owner/repo --list

# Install selected folders
siwah skills add owner/repo --skill async-python-patterns --skill python-testing --yes

# Install every skill in a repository subdirectory
siwah skills add owner/repo --path skills --all --yes

# Pin a tag or commit
siwah skills add owner/repo --skill async-python-patterns --ref v1.2.3 --yes

# Local vendor directory for offline or private testing
siwah skills add ./vendor/skills --skill async-python-patterns --yes

# Global harness instead of the current project
siwah skills add owner/repo --skill async-python-patterns --global --yes
```

`owner/repo` expands to `https://github.com/owner/repo.git`. Full HTTPS, SSH,
and `git@host:path` URLs are accepted. Git is required for remote sources and
uses the local credential helper; siwah never prints credentials from Git
errors.

The default project target is `<workspace>/.siwah/skills/<name>/`. The global
target is `~/.siwah/harness/skills/<name>/`.

## Skill catalogs

A skill catalog is a JSON file or HTTP(S) endpoint with a `skills` list:

```json
{
  "skills": [
    {
      "name": "async-python-patterns",
      "description": "Async Python patterns",
      "source": "owner/repo",
      "ref": "v1.2.3",
      "path": "skills",
      "tags": ["python", "async"]
    }
  ]
}
```

Search and install by name with `--catalog`, or set `SIWAH_SKILL_CATALOG`:

```bash
siwah skills search async --catalog ./skills-index.json
siwah skills install async-python-patterns --catalog ./skills-index.json --global --yes
```

Catalog entries point at the same sources accepted by `skills add` (Git
repositories or local directories); the normal validation and lockfile rules
still apply. The catalog itself is untrusted data: names, descriptions, and
sources are displayed for review, and no skill is installed without the usual
confirmation or `--yes`.

`--dry-run` fetches and validates but writes nothing. Without `--yes`, siwah
shows the source, resolved commit, file count, size, and target, then asks for
confirmation. A non-interactive run without `--yes` exits with code 2.

## Lockfile

Every successful install writes a lockfile next to the skills directory:

```text
<workspace>/.siwah/skills.lock.json
~/.siwah/harness/skills.lock.json
```

Example:

```json
{
  "version": 1,
  "skills": {
    "async-python-patterns": {
      "source": {
        "kind": "git",
        "url": "https://github.com/wshobson/agents.git",
        "display": "github.com/wshobson/agents",
        "subdir": "plugins/agents/skills",
        "ref": "main",
        "commit": "1a2b3c4d5e6f..."
      },
      "installed_path": "async-python-patterns",
      "digest": "sha256:...",
      "files": {
        "SKILL.md": {"sha256": "...", "size": 3210}
      },
      "license": "MIT",
      "installed_at": "2026-12-03T10:00:00+00:00",
      "tool_version": "1.5.1"
    }
  }
}
```

`commit` is always the resolved commit SHA, even when `--ref` was a branch or
tag. `digest` is a canonical hash over sorted path and content hashes. File
hashes normalize CRLF to LF so a Windows checkout and a POSIX checkout of the
same skill produce the same digest.

The lockfile is written atomically and must be a regular file, not a symlink. A
corrupt or unknown-version lockfile stops install, update, and remove. Commands
that read skills may treat affected entries as unmanaged or, under the locked
policy, hide them.

Commit both the installed skill directory and the lockfile if the project should
be reproducible. The lockfile records provenance; it does not prove that the
upstream content is safe.

## Update, verify, and remove

```bash
siwah skills list --verbose
siwah skills info async-python-patterns
siwah skills verify
siwah skills verify async-python-patterns --json
siwah skills update async-python-patterns --check
siwah skills update --all
siwah skills remove async-python-patterns --yes
```

`update` compares the installed tree with the lockfile first. If a file changed,
the command stops and asks for `--force`; it does not silently discard local
work. `--check` writes nothing and exits 1 when a commit or file digest changed.
`update` also restores a managed skill directory that was deleted.

`verify` reports `ok`, `modified`, `missing`, `extra`, or `invalid` paths and
exits 1 on a mismatch. `remove` deletes the directory and its lockfile entry;
an unmanaged directory requires `--force`.

## Trust policy

The 1.x default is permissive:

```bash
SIWAH_SKILLS_POLICY=all   # default
```

Every discovered project skill is advertised to the model. To require
provenance for project skills:

```bash
SIWAH_SKILLS_POLICY=locked
```

Under `locked`, only `.siwah/skills` entries with a matching lockfile entry are
added to the automatic skill index. Unmanaged project skills, and project skills
from `.agents/skills` or `.claude/skills`, are hidden. `siwah skills list --verbose`
still shows them as `unverified`, and `/skill:NAME` can still load them
explicitly. If the project skill is hidden, a global or plugin skill with the
same name can be used instead. Unknown policy values fall back to `all` with a
warning.

The gate is an index filter, not a sandbox. A skill that is explicitly loaded
still follows the normal permission policy for any tool it asks the agent to
run.

## Security notes

- The installer copies files. It never executes a skill script, hook, or
  post-install command.
- Symlinks, submodules, path traversal, Windows drive paths, and `.git` or
  `.siwah` path components are rejected.
- Git runs with terminal prompts disabled, `core.autocrlf=false`,
  `core.eol=lf`, and a timeout.
- File count, file size, total size, and secret-like content are checked before
  the target is replaced.
- The new tree is staged outside the skills directory, validated again, then
  moved into place. A failed lockfile write restores the previous directory.
- Two installers cannot mutate the same skills root concurrently.
- Environment variables and credential helpers stay in the user's Git
  configuration; siwah does not write them into the lockfile.

## Example: JudolGuard

```bash
siwah skills add your-org/judolguard-skills --skill judolguard --ref v1.0.0 --yes
siwah skills verify judolguard
```

This installs `.siwah/skills/judolguard/`, writes
`.siwah/skills.lock.json`, and records the resolved commit. Later:

```bash
siwah skills update judolguard --check
siwah skills update judolguard
```

If the skill is edited locally, `update` refuses to overwrite it until you review
the diff and pass `--force`.

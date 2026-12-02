# Security Policy

siwah is a local coding agent. It runs with the permissions of the user that
starts it. The local account, files writable by that account, the workspace,
shell startup files, environment variables, and the siwah configuration are
inside the same trust boundary as the siwah process.

siwah is not an OS sandbox. Use a container or virtual machine when you need
filesystem, process, or network isolation. Extensions and skills are trusted
local code; install only what you reviewed.

## Reporting a vulnerability

Report security issues through GitHub Security Advisories for
`zidanmubarak/siwah`. Do not open a public issue for a security-sensitive
report.

Include:

- a description of the issue and its impact;
- steps to reproduce, a proof of concept, or relevant logs;
- the affected package, version, commit, or configuration;
- any known mitigations.

Remove API keys, tokens, and other secrets from the report.

## In scope

- Security-boundary bypasses in the shipped packages, CLI, APIs, or repository
  code.
- Cases where siwah grants write access or crosses an operating-system
  privilege boundary.
- Credential handling bugs in siwah-owned code.

## Out of scope

- Local code execution or sandboxing behavior that follows from running a local
  agent.
- Behavior of user-installed extensions, skills, packages, or tools.
- Prompt injection from repository content, comments, or model output.
- Risks from working in untrusted repositories.
- Reports that require an attacker to already have write access to the user's
  home directory, workspace, environment, shell configuration, or siwah state.
- Third-party credentials controlled by the user.
- Public internet exposure of a local installation.
- Denial-of-service claims that require trusted local input.

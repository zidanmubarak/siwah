# Contributing to siwah

## The one rule

Understand your code. If you cannot explain what a change does and how it
interacts with the rest of the system, the pull request will be closed. Using an
AI assistant is fine; submitting generated code you do not understand is not.

## Development

1. Branch from `v2`.
2. Install with `npm ci --ignore-scripts`.
3. Make the change.
4. Run `npm run check`.
5. Run the relevant tests. Use `./test.sh` for the package suites, or a
   targeted test from the package root.
6. Open a pull request against `v2`.

Read [AGENTS.md](AGENTS.md) before changing code. It defines the repository
layout, code style, test commands, dependency rules, and release checks.

## Pull requests

- Keep the change focused.
- Explain the problem, the behavior before and after, and how you tested it.
- Do not weaken or delete a test to make a change pass.
- Do not add a dependency without a reason. Direct registry dependencies stay
  pinned to exact versions.
- Do not commit generated model data from `packages/ai/src/providers/data/`.
- Do not commit secrets, local agent state, or files under `.siwah/` that belong
  to your machine.

## Issues

Include the siwah version, operating system, Node version, the command you ran,
and the smallest reproduction you can produce. Remove API keys and other
secrets before posting logs.

## License

By contributing, you agree that your contribution is licensed under the MIT
license used by this repository.

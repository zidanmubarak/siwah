# Releasing

This page is for maintainers. Releases are explicit: the build script never
publishes, and no release is rebuilt or retagged after publication.

Keep the public branch at the last published release. Develop and commit
unreleased work in the private checkout, and sync/push the public repository
only as part of a versioned release.

The 1.4.2 release uses this order:

1. source bootstrap (primary install);
2. PyPI publication for package installs.

## Commit boundaries

Keep feature and fix commits separate from release metadata. A normal commit may
contain code, tests, generated contracts, and the kernel manifest. Changelog
entries belong in a separate `docs(changelog)` commit. Version fields,
lockfiles, and the final changelog section belong in the approved
`release: siwah X.Y.Z` commit.

## Version synchronization

Update every version location together:

- `pyproject.toml` (`[project].version`);
- `src/siwah/version.py` (`__version__`);
- `ui/tui/package.json` (`version`);
- `ui/tui/src/index.tsx` (`siwah-tui X.Y.Z`);
- `uv.lock` (the editable `siwah` package version);
- `bun.lock` (the `ui/tui` workspace version);
- `ui/tui/openapi.json` (`info.version`, generated from the Python app);
- current install examples that name a version.

Then refresh the lockfiles:

```bash
uv lock
cd ui/tui && bun install
```

`pyproject.toml` and `src/siwah/version.py` are part of the protected inventory.
A version bump requires a deliberate human update of the kernel manifest:

```bash
uv run siwah kernel manifest --write
uv run siwah kernel verify
```

Only a maintainer performs this. Do not change kernel implementation or
evaluation tasks for a version bump. Restore any temporary local edit permission
afterward and keep the permission change out of the commit.

## Pre-release gate

Run the full gate from a clean checkout:

```bash
uv run ruff check .
uv run ruff format --check .
uv run pyright
uv run pytest

cd ui/tui
bun run lint
bun run typecheck
bun run test
bun run build
cd ../..

uv run siwah kernel verify
```

Regenerate the API contract and confirm it is clean:

```bash
uv run siwah openapi > ui/tui/openapi.json
cd ui/tui && bun run generate:types && cd ../..
git diff --exit-code -- ui/tui/openapi.json ui/tui/src/api/schema.d.ts
```

Run a packaging smoke test in a clean environment before tagging. At minimum:

```bash
uv build --wheel --out-dir dist
uv venv .tmp-release --clear
uv pip install --python .tmp-release/Scripts/python.exe dist/siwah-*.whl
.tmp-release/Scripts/siwah.exe --version
```

Use `.tmp-release/bin/python` and `.tmp-release/bin/siwah` on Unix. The wheel
does not contain the TUI binary; verify `--ui plain` works without it.

## Commit and tag

```bash
git add -A
git commit -m "release: siwah 1.4.2"
git tag -a v1.4.2 -m "siwah 1.4.2"
git push origin main
git push origin v1.4.2
```

The update checker reads the highest release tag matching `vX.Y.Z` and falls
back to `pyproject.toml` on `origin/main` only when no version tags exist. An
ordinary commit is not announced in the TUI. GitHub Releases are useful for
humans and release notes; `/update` does not require a Release object.

## Build artifacts

```bash
uv run python scripts/build-release.py
```

Artifacts are written to `dist/` (gitignored):

- `siwah-<version>-py3-none-any.whl` — the Python package;
- `siwah-tui-<platform>-<arch>[.exe]` — the compiled TUI for the current
  platform, when Bun is available;
- `SHA256SUMS` — SHA-256 for every artifact.

The wheel is platform-independent. The TUI binary is not: build it on each
supported platform (or in a matching CI runner) and attach the matching binary to
the release. Do not advertise a binary for a platform you did not build.

To create a shareable test bundle:

```bash
uv run python scripts/package-bundle.py
```

This writes `dist/siwah-<version>-<platform>-<arch>.zip` with the wheel, TUI
binary, `SHA256SUMS`, `install.ps1`, `install.sh`, and a short README.

## GitHub Release

Pushing a `vX.Y.Z` tag runs `.github/workflows/release.yml`. The workflow:

1. builds the wheel once in the `pypi` job and uploads it as an artifact;
2. publishes that exact wheel to PyPI;
3. builds the TUI binary on Linux, Windows, and macOS;
4. creates the GitHub Release with the same wheel artifact, the platform
   binaries, the bootstrap scripts, and `SHA256SUMS`.

The GitHub Release body contains only that version's changelog section.
`CHANGELOG.md` keeps the full project history; the workflow extracts the matching
section with `scripts/release_notes.py`. A release fails if the version has no
matching `## [x.y.z]` section, so add the changelog entry before tagging.

Never rebuild the wheel for the Release page. The wheel attached to GitHub must
be byte-for-byte the artifact uploaded to PyPI.

## PyPI publication

The tag workflow publishes to PyPI automatically. It uses the repository secret
`PYPI_API_TOKEN` as the `__token__` password and uploads the wheel built by the
`pypi` job. The GitHub Release job downloads the same artifact, so the wheel hash
in `SHA256SUMS` matches the hash on PyPI.

1. Confirm the version is still unclaimed before tagging.
2. Push the tag and let `release.yml` build once and publish.
3. Verify `pip`/`uv` install in a clean environment. The first interactive
   launch downloads the matching TUI binary and verifies its checksum.
4. Compare the PyPI hash with the GitHub Release asset and `SHA256SUMS`.

Never commit a PyPI token, and never put one in a command captured in logs.
`pyproject.toml` and the tag are the source of truth; do not rebuild or replace an
artifact after publication. The manual `.github/workflows/publish.yml` dispatch is
only a fallback for an already-published GitHub Release whose wheel is missing
from PyPI; it downloads that release wheel instead of rebuilding it.

## Post-release

- Verify `siwah update` sees the new version from `origin/main`.
- Verify a clean source checkout can run `/update` and rebuild the TUI.
- Verify the wheel install and the TUI binary install.
- Check that the GitHub Release assets and `SHA256SUMS` agree.
- Update the changelog and close the release issue.
- Announce known limitations, especially any unverified platform or opt-in
  feature.

## Release checklist

- [ ] Version synced in every location.
- [ ] `uv lock` and `bun install` refreshed.
- [ ] Kernel manifest regenerated by a maintainer and verified.
- [ ] Ruff, Ruff format, Pyright, and pytest pass.
- [ ] TUI lint, typecheck, tests, and build pass.
- [ ] OpenAPI types are in sync.
- [ ] Wheel smoke test passes.
- [ ] Changelog is updated and `scripts/release_notes.py vX.Y.Z` returns only
      that version's section.
- [ ] Tag `vX.Y.Z` is created and pushed.
- [ ] Tag workflow published one wheel to PyPI and attached the same hash to the
      GitHub Release.
- [ ] Artifacts and checksums are attached to the GitHub Release.
- [ ] PyPI wheel is installed and verified in a clean environment.
- [ ] Update feed and install paths are checked.

# Releasing

One flow for every release; the pushed tag does the rest. `vX.Y.Z` = stable, `vX.Y.Z-rcN` / `-betaN` = pre-release (never "latest").
The release page gets install commands, "what's new" from `CHANGELOG.md`, the upgrade command, requirements and checksums.

## Before the tag

1. Write the entries under `## [Unreleased]` in `CHANGELOG.md`.
2. `uv sync --locked && uv run pytest && uv run pytest -m e2e` (all green; skips only for missing node/Windows-only items).
3. Licenses: `uv run python tools/third_party.py` and commit if it changed (a test fails when it is stale).
4. Vulnerabilities: `uv export --frozen --no-hashes --all-groups --no-emit-project > /tmp/r.txt && uvx pip-audit -r /tmp/r.txt --no-deps --disable-pip`;
   frontend: POST `config/assets.json` versions to `https://registry.npmjs.org/-/npm/v1/security/advisories/bulk` (empty `{}` = none).
5. Frontend libs changed? `uv run qubit assets` and commit `config/assets.lock.json`. UI changed? `uv run python tools/screenshots.py` and commit `docs/img/`.
6. CI green on `main` (Windows, macOS, Linux, fresh-install job).

## Cut it

```bash
uv run python tools/release.py 1.0.1 --rc 1       # pyproject + uv.lock + CHANGELOG date + commit + tag v1.0.1-rc1 (never pushes)
gh workflow run release.yml -f dry_run=true       # optional preview: assets + RELEASE_NOTES.md as the artifact "release-v<version>"
git push origin HEAD v1.0.1-rc1                   # release.yml: check -> full CI -> build -> publish -> verify on 3 OS (5 shells)
uv run python tools/release.py 1.0.1              # after the rc looks right: tag v1.0.1 on the same commit (no new commit), then push it
git push origin v1.0.1
```

`release.yml` fails (and publishes nothing) if the tag, `pyproject.toml`, `uv.lock` and the CHANGELOG section disagree, or if CI is red.
After publishing, `verify` runs the REAL command (latest URL; pinned URL for a pre-release) in a clean folder: `qubit version` must equal the
tag, `qubit doctor` and the server start must pass. A red `verify` means the release is bad: delete it (below), fix, tag again.

## Delete / replace a release

```bash
gh release delete v1.0.0 --yes --cleanup-tag      # the release and the remote tag
git tag -d v1.0.0                                 # the local tag, then tools/release.py can tag again
```

## Notes

- Assets: `qubit-X.tar.gz`, `qubit-X.zip` (`git archive`, top folder `qubit-X/`), `SHA256SUMS`, `get-qubit.sh`, `get-qubit.ps1` (version baked in at build time).
- Update mode replaces tracked files only: files deleted upstream stay on disk. A Windows `.venv` file in use makes `uv sync` fail: run `uv run python -m qubit update`.
- Fresh machine or VM, each OS, before a big release: the README command, then `start` and the null test.

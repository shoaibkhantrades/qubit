# Releasing

1. Bump `version` in `pyproject.toml` and the matching `[[package]] name = "qubit"` entry in `uv.lock` (`uv lock`); add a `CHANGELOG.md` section.
2. `uv sync --locked && uv run pytest && uv run pytest -m e2e` (all green; skips only for missing node/Windows-only items).
3. Licenses: `uv run python tools/third_party.py` and commit if it changed (a test fails when it is stale).
4. Vulnerabilities: `uv export --frozen --no-hashes --all-groups --no-emit-project > /tmp/r.txt && uvx pip-audit -r /tmp/r.txt --no-deps --disable-pip`;
   frontend: POST `config/assets.json` versions to `https://registry.npmjs.org/-/npm/v1/security/advisories/bulk` (empty `{}` = none).
5. Frontend libs changed? `uv run qubit assets` and commit `config/assets.lock.json`.
6. Screenshots: refresh `docs/img/` from `tests/e2e/shots/` if the UI changed.
7. CI green on `main` (Windows, macOS, Linux, including the fresh-install job).
8. Fresh machine or VM, each OS: run the one-command install from `README.md`, then `start` and the null test.
9. `git tag vX.Y.Z && git push --follow-tags`, then `gh release create vX.Y.Z --title "Qubit X.Y.Z" --notes-file <changelog section>`.

# Contributing

Thanks for helping. Qubit is a small, dense code base; please keep changes small too.

- **Setup**: `uv sync`, then `uv run python -m qubit assets` (frontend libraries) and `uv run qubit start`.
- **Tests**: `uv run pytest -q` must pass on your OS (CI runs Windows, macOS and Linux).
- **Browser tests** (UI changes): `uv sync --group e2e`, `uv run playwright install chromium`, `uv run pytest -m e2e`. A new UI feature gets one test there.
- **Docs rule**: behaviour or API change = update `docs/CLAUDE.md` (it is the source of truth, also for AI assistants) and add a line under `[Unreleased]` in `CHANGELOG.md`.
- **Screenshots**: after a visible UI change run `uv run python tools/screenshots.py` and commit the updated `docs/img/*.png`.
- **No new dependency** unless there is a strong reason: the Python list is short on purpose, there is no Node, no CDN and no build step. Frontend libraries are pinned in `config/assets.json`.
- **Honesty**: no claims the code does not back up. Research results on synthetic data prove the code runs, never an edge.
- **Cross-platform**: Windows paths, LF/CRLF (`.bat`/`.ps1` are CRLF, ASCII only), UTF-8.
- **Releases** are cut by the maintainer: `docs/RELEASING.md`.
- **Bugs and ideas**: open an issue with the template. Security problems: `SECURITY.md`.
- **Conduct**: be kind and constructive; the [Contributor Covenant](https://www.contributor-covenant.org/version/2/1/code_of_conduct/) is our standard.

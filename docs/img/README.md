# Images

| file | what | made by |
|---|---|---|
| `banner.svg` | README banner (hand-written SVG, brand colours, system fonts; readable on light and dark pages) | by hand |
| `social.png` | 1280x640 social preview, rendered from `banner.svg` | `tools/screenshots.py` |
| `editor-console.png` `output-perf.png` `sweep-landscape.png` `verify-verdict.png` `chart-gallery.png` `table-plot-dialog.png` | real UI screenshots (1600x1000) | `tools/screenshots.py` |

Refresh all of them (needs `uv sync --group e2e`, `uv run playwright install chromium`, `uv run python -m qubit assets` once):

```bash
uv run python tools/screenshots.py                 # or: --only social,sweep
```

The screenshots use synthetic data with fixed seeds and an empty temporary data folder, so they do not depend on what is stored on your
machine. Never replace them with mock-ups. Upload `social.png` by hand in Settings -> Social preview (GitHub has no API for it).

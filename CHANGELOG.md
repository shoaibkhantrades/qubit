# Changelog

All notable changes. Versions follow [semver](https://semver.org); the version lives in `pyproject.toml` only
(`qubit version` prints it, the git tag is `v<version>`).

## [1.0.0] - 2026-12-06

First public release. A local, free, open-source quant research environment for Windows, macOS and Linux.
It is a research tool, not financial advice.

### Highlights by phase

- **P1 Walking skeleton**: browser editor (Monaco), console (xterm), runner (one process per Run, Stop kills the tree),
  loopback-only server with per-session token, one-command installers (`install.sh`, `install.ps1`), `qubit doctor`.
- **P2 / P2.5 / P2.6 Output viewer**: `qb.show` result protocol (text, metrics, tables, Plotly, HTML, images);
  virtual tables with server-side sort/filter/search, CSV export; run history and restore; zoom LOD for long series;
  pop-out window; table to chart; summaries; offline HTML report.
- **P3 Crypto data**: Binance Vision (free public files, no API key) to Parquet, checksum-verified, resumable;
  `qb.load / pull / update / sql`, catalog, gaps, verify, CSV import, delisted symbols kept (survivorship bias).
- **P4 Research library**: `qb.perf`, `qb.backtest`, `qb.ta` (look-ahead tested), `qb.stats`, `qb.study`
  (daily / by / event / relation / crosstab / seasonality), `qb.across`, Result + view registry, cookbook examples.
- **P5 Chart registry**: `qb.chart(type, df, ...)` with Plotly and ECharts charts, editable from the Output panel.
- **P6 Optimization + edge verification**: numba sweep engine (`qb.sweep`, kernels, resumable store),
  `qb.verify` (Deflated Sharpe, PBO, random-timing nulls, Monte Carlo, robustness, walk-forward, FDR, SPA),
  `null_test` honesty demo.
- **P7 Editor power**: Ruff diagnostics/format, Jedi completion/hover/signature/definition, Problems panel,
  `# %%` session cells (Jupyter-like) and a real terminal.
- **P8 Studio + exotic charts**: Studio mode for recording/exporting (16:9, 9:16, 1:1, 4:3; PNG/SVG),
  D3 item kind and world maps, the remaining Plotly/ECharts types (120+ chart types in total).
- **P9a CI**: unit + headless-browser (Playwright) tests and a fresh-install job on Windows, macOS and Linux.
- **P9b Release**: README rewrite, `qubit uninstall`, version single source, `THIRD_PARTY_LICENSES.md` (generated),
  `SECURITY.md`, `docs/PROMPTS.md`, examples index, release checklist.

### Security (P9b review)

- All 12 vendored frontend libraries now have a committed sha512 in `config/assets.lock.json` (four were trusted
  on first download before); a test keeps it that way.
- ECharts `lines` series is refused (CVE-2026-45249, tooltip XSS in ECharts < 6.1) in `qb.show` and in the viewer.
- Copying a folder in the Explorer no longer follows symlinks inside it (could copy files from outside the workspace).
- `pip-audit` on the locked dependencies: no known vulnerabilities at release time.

### Known limitations

See "Limitations" in `README.md`.

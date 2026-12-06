# Qubit

A local, free, open-source quant **research** environment for Windows, macOS and Linux. Write Python in a browser editor,
press Run, and get tables, charts and metrics. A small library (`qb`) covers crypto data, research functions, 120+ charts,
fast parameter sweeps and checks that tell you whether an "edge" is real or just luck.

Research tool, not financial advice.

<!-- Screenshots: add real PNGs to docs/img/ (see docs/img/README.md), then reference them here. -->

## Install (one command)

Needs Git and an internet connection. Everything else (uv, Python 3.12, packages) is installed for you, without admin rights.

**Git Bash / macOS / Linux**

```bash
git clone https://github.com/shoaibkhantrades/qubit.git && cd qubit && bash install.sh
```

**Windows PowerShell**

```powershell
git clone https://github.com/shoaibkhantrades/qubit.git; cd qubit; .\install.ps1
```

If PowerShell blocks the script: `powershell -ExecutionPolicy Bypass -File .\install.ps1`.

## 1-minute demo: install, start, null test

1. Start: `bash start.sh` (Windows: double-click `start.bat`; macOS: `start.command`). The browser opens.
2. In the Explorer open `examples/verify/01_null_test.py` and press **Run**.
3. It sweeps 100,000 strategy variants on pure random noise, picks the best one (its in-sample Sharpe looks good) and runs
   `qb.verify`, which should say **FAIL**. That is the point: the best of many random variants always looks like an edge.
   It takes tens of seconds on a 2-core machine (the first run also compiles numba code).

## Features

- **Data**: Binance Vision public files (free, no API key, UTC) to Parquet; checksum-verified, resumable; `qb.load`, `qb.pull`, `qb.sql`.
- **Research functions**: `qb.ta` indicators, `qb.stats` tests with confidence intervals, `qb.study` (day, event, seasonality, relation), `qb.across` (same test on many coins), `qb.backtest`, `qb.perf`.
- **Performance**: numba sweep engine for 100k+ variants, resumable result store, replay of any variant.
- **Verify**: `qb.verify` (Deflated Sharpe, PBO, random-timing nulls, Monte Carlo, walk-forward, FDR, SPA) with a plain verdict and reasons.
- **Charts**: `qb.chart(type, df, ...)`, 120+ types (Plotly, ECharts, D3, maps), editable in the Output panel.
- **Studio mode**: clean 16:9, 9:16, 1:1, 4:3 views to export PNG/SVG.
- **Session**: `# %%` cells with variables kept between runs, Ruff diagnostics/format, Jedi completion, a real terminal.

## Quick tour

Open `workspace/examples/README.md` for the file-to-feature table. Start with `hello.py`, then `research_demo.py`,
the `cookbook/` folder (six research questions), `sweep/` and `verify/`.

## Use with Claude (or another AI)

Upload `docs/CLAUDE.md` to the assistant and ask for a script; `docs/PROMPTS.md` has a prompt template and a checklist
(look-ahead, trial count, time zone, data, costs). `CLAUDE.md` starts with an index of the exact API.

## Requirements

Git, internet for the install and for downloading data, about 600 MB of disk for the environment (more for stored data:
1m candles for many symbols grow quickly). Windows 10+, macOS or Linux; a modern Chromium/Firefox/Safari browser.

## Commands

`qubit start | doctor | update | uninstall | version | assets | data ... | sweep-bench` (run as `uv run qubit <command>`).
`qubit update` pulls the latest code and refreshes dependencies. `qubit uninstall` removes `.venv` and `.qubit` after asking, and
asks separately before deleting stored data or sweep results; your `workspace/` is never touched.

## Troubleshooting

- `uv run qubit doctor` checks the install and says what is wrong; `uv run qubit data doctor` tests the connection to the data server.
- "uv was installed but is not on PATH": open a new terminal and run the install command again (it is safe to re-run).
- Frontend libraries fail to download: check your proxy/connection, then `uv run qubit assets`.
- Port in use: `uv run qubit start --port 8765`.
- Page says the session expired or 403: use the link printed in the terminal (it contains a fresh token each start).
- No data found: `qb.pull("BTCUSDT", start="2024-01")` first; demos fall back to synthetic data and say so.

## Data

Binance Vision (data.binance.vision): free public monthly/daily files, no key. Timestamps are UTC. 1m candles are stored; other
intervals are derived. Funding rates for perpetuals are available. Delisted symbols are kept to avoid survivorship bias.

## Limitations

- Bar-based research: no order book, no latency model; backtests fill at the next bar's open with fixed fee/slippage in bps.
- One data provider (Binance Vision) and crypto only.
- Not a trading bot: no live data, no order execution, no broker connections.
- Single local user; the server only listens on 127.0.0.1. Not meant to be exposed to a network.
- `qb.verify` lowers the chance of fooling yourself; it cannot prove an edge will persist.
- The Windows terminal (ConPTY) is tested by hand, not in automated tests.

## Security

See `SECURITY.md` (how to report) and the "Security model" section of `docs/CLAUDE.md`.

## License

MIT, see `LICENSE`. Third-party packages and their licenses: `THIRD_PARTY_LICENSES.md`.
Changes: `CHANGELOG.md`.

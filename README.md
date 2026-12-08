<p align="center">
  <img src="docs/img/banner.svg" alt="Qubit: local quant research. Write Python, press Run, check if the edge is real." width="100%">
</p>

<p align="center">
  <a href="https://github.com/shoaibkhantrades/qubit/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/shoaibkhantrades/qubit?label=release&color=00C2FF"></a>
  <a href="https://github.com/shoaibkhantrades/qubit/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/shoaibkhantrades/qubit/actions/workflows/ci.yml/badge.svg"></a>
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/github/license/shoaibkhantrades/qubit?color=blue"></a>
  <img alt="Python 3.12" src="https://img.shields.io/badge/python-3.12-3776AB">
  <img alt="Platforms: Windows, macOS, Linux" src="https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux-555">
  <img alt="Local-first, no telemetry" src="https://img.shields.io/badge/local--first-no%20telemetry-16C784">
</p>

<p align="center"><b>A local, free, open-source quant <i>research</i> environment.</b><br>Research tool, not financial advice.</p>

## What it is

Qubit runs on your computer and opens in your browser. You write Python in an editor, press **Run**, and get tables, charts and
metrics. A small library, `qb`, covers crypto market data, research functions, 120+ charts, fast parameter sweeps and checks that tell
you whether an "edge" is real or just luck.

## Why

- **Honest by design**: `qb.verify` is designed to say **FAIL** on noise. The first demo proves it on 100,000 random variants.
- **Local-first**: your code, data and results stay on your machine. No account, no API key, no telemetry.
- **Fast enough to explore**: a numba sweep engine tests 100k+ variants of a strategy in tens of seconds on a 2-core machine.
- **One install command**: no git, no admin rights. uv, Python 3.12 and every package are set up for you.

## Install

Open a terminal in an **empty folder**: Qubit is installed into the **current folder**. You need an internet connection.

**macOS / Linux / Git Bash**

```bash
curl -fsSL https://github.com/shoaibkhantrades/qubit/releases/latest/download/get-qubit.sh | bash
```

**Windows PowerShell**

```powershell
irm https://github.com/shoaibkhantrades/qubit/releases/latest/download/get-qubit.ps1 | iex
```

The command downloads the newest stable release, checks its SHA-256 checksum, then sets everything up. If the current folder is not
empty, Qubit goes into a `qubit-<version>` subfolder and nothing is overwritten. Pick the folder yourself with
`... | bash -s -- --dir lab` (PowerShell: run `$env:QUBIT_DIR = "lab"` first).

- **Update**: in the Qubit folder run `uv run python -m qubit update` (or run the install command again there). Your `workspace/`
  (except `examples/`), `data/` and `sweeps/` are never touched; replaced files are saved in `.qubit/backup-<time>/`.
- **A specific version**: every [release page](https://github.com/shoaibkhantrades/qubit/releases) has its own pinned command.

<details>
<summary>From source (developers)</summary>

`git clone https://github.com/shoaibkhantrades/qubit.git`, then `bash install.sh` (PowerShell: `.\install.ps1`, or
`powershell -ExecutionPolicy Bypass -File .\install.ps1` if it is blocked). See [CONTRIBUTING.md](CONTRIBUTING.md).

</details>

## 60-second tour

1. **Start**: `bash start.sh` (Windows: double-click `start.bat`; macOS: `start.command`). The browser opens.
2. **Run**: open `examples/verify/01_null_test.py` in the Explorer and press **Run**. It sweeps 100,000 variants on pure random noise, picks
   the best one (its in-sample Sharpe looks good) and runs `qb.verify`, which should say **FAIL**. That is the point: the best of many random
   variants always looks like an edge. Tens of seconds on a 2-core machine; the first run also compiles numba code.
3. **Output**: tables, charts and verdicts appear on the right, grouped in tabs.

<table>
  <tr>
    <td width="33%"><img src="docs/img/editor-console.png" alt="Editor with an example script, the console and the Output panel"></td>
    <td width="33%"><img src="docs/img/output-perf.png" alt="Output panel with performance tabs: monthly returns heatmap"></td>
    <td width="33%"><img src="docs/img/verify-verdict.png" alt="Edge verification verdict on random noise"></td>
  </tr>
  <tr>
    <td align="center">Write and run</td>
    <td align="center">Read the Output</td>
    <td align="center">Check the edge</td>
  </tr>
</table>

## Features

| | What you get | Start with |
|---|---|---|
| **Data** | Binance Vision public files (free, no key, UTC) stored as Parquet; checksum-verified, resumable | `qb.pull`, `qb.load`, `qb.sql` |
| **Research** | Indicators, statistical tests with confidence intervals, day / event / seasonality studies, the same test on many coins, backtest, position sizing and performance, signal diagnostics (IC, decay, quantile spread, turnover), a look-ahead check for your own signals | `qb.ta`, `qb.stats`, `qb.study`, `qb.across`, `qb.backtest`, `qb.costs`, `qb.size`, `qb.signal`, `qb.perf`, `qb.check_lookahead` |
| **Sweep** | numba engine, 100k+ variants, resumable result store, replay of any variant | `qb.sweep`, `qb.kernel` |
| **Reproduce** | Each Qubit run writes a `manifest.json`: script hash, data fingerprints, sweep ids, seed, engine and package versions, git commit (no environment variables or personal paths); never changes a number | `qb.seed`, `qb.manifest`, `qb.manifest.add`, `qb.runs` (list and compare runs) |
| **Verify** | Deflated Sharpe (counts every sweep you ran on the same data via a trial ledger), PBO, random-timing nulls, Monte Carlo, walk-forward, FDR, SPA; a plain verdict with reasons | `qb.verify`, `qb.ledger` |
| **Charts** | 120+ chart types (Plotly, ECharts, D3, maps), editable in the Output panel | `qb.chart("?")` |
| **Editor** | Monaco with Ruff diagnostics and format, Jedi completion, snippets | `Run` / `Ctrl+Enter` |
| **Session** | `# %%` cells with variables kept between runs | `examples/session_demo.py` |
| **Terminal** | A real shell inside the browser, project environment on `PATH` | bottom panel |

## Gallery

All screenshots come from the real UI on **synthetic data** (fixed seed), made by `tools/screenshots.py`.

<table>
  <tr>
    <td width="50%"><img src="docs/img/editor-console.png" alt="Editor, console and Output"><br><sub>Editor, console and Output</sub></td>
    <td width="50%"><img src="docs/img/output-perf.png" alt="Performance tabs with the monthly returns heatmap"><br><sub>Performance tabs: monthly heatmap</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/img/sweep-landscape.png" alt="Sweep landscape heatmap"><br><sub>Sweep landscape</sub></td>
    <td width="50%"><img src="docs/img/verify-verdict.png" alt="Edge verification verdict"><br><sub>Edge verification verdict</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/img/chart-gallery.png" alt="Three chart types side by side"><br><sub>Three of the 120+ chart types</sub></td>
    <td width="50%"><img src="docs/img/table-plot-dialog.png" alt="Table with the Plot dialog"><br><sub>Table with the Plot dialog</sub></td>
  </tr>
</table>

## Use with Claude (or another AI)

1. Upload [`docs/CLAUDE.md`](docs/CLAUDE.md) to the assistant. It starts with an index of the exact `qb` API.
2. Use a prompt from [`docs/PROMPTS.md`](docs/PROMPTS.md) and ask for a script (it has a checklist: look-ahead, trial count, time zone, data, costs).
3. Save the script in `workspace/`, press **Run**, and run `qb.verify` before you believe a result.

## Examples

[`workspace/examples/README.md`](workspace/examples/README.md) maps every file to a feature. Start with `hello.py`, then `research_demo.py`,
the `cookbook/` folder (six research questions), `sweep/` and `verify/`. Scripts that need market data fall back to synthetic data and say so.

## FAQ

**Is it a trading bot?** No. There is no live data, order execution or broker connection. It is for research.

**Does it send my code or data anywhere?** No telemetry or analytics. The network is used only to install (uv, Python, packages, frontend
libraries), to download market data you ask for (`data.binance.vision`), and by `qubit update` / `qubit version --check` (GitHub releases).
Once installed and with data stored, it works offline.

**Does a PASS from `qb.verify` mean the strategy will make money?** No. It means the result is unlikely to be pure data snooping on that
data and cost model. It cannot prove an edge will persist.

**Which data and markets?** Binance Vision spot and USD-M futures files, crypto only, UTC. Only 1m candles are stored; other intervals are
derived. Delisted symbols are kept to avoid survivorship bias.

**Where is my work stored?** `workspace/` (your scripts), `data/` (Parquet), `sweeps/` (sweep results). Updates never touch them.

## Troubleshooting

<details>
<summary>Common problems</summary>

- `uv run qubit doctor` checks the install and says what is wrong; `uv run qubit data doctor` tests the connection to the data server.
- "uv was installed but is not on PATH": open a new terminal and run the install command again (it is safe to re-run).
- Frontend libraries fail to download: check your proxy/connection, then `uv run qubit assets`.
- Port in use: `uv run qubit start --port 8765`.
- Page says the session expired or 403: use the link printed in the terminal (it contains a fresh token each start).
- No data found: `qb.pull("BTCUSDT", start="2024-01")` first; demos fall back to synthetic data and say so.
- Commands: `qubit start | doctor | update | uninstall | version | assets | data ... | sweep-bench` (run as `uv run qubit <command>`).

</details>

## Limitations

- Bar-level research: no order book, no latency model; fee and slippage in bps (`qb.backtest` also takes per-bar slippage, e.g. `qb.costs.impact_slippage`; sweeps take a scalar only; no maker/taker split, queue position or partial fills). Sweeps fill at the next bar's open; `qb.backtest` fills at
  the next bar's close by default (one bar later than a sweep, said in its notes): pass `price="open"` to match the sweep.
- One symbol per sweep; no portfolio backtests. Crypto data only, from one provider (Binance Vision).
- No live data, order execution or broker connections.
- Single local user: the server listens on 127.0.0.1 only and is not meant to be exposed to a network.
- `qb.verify` lowers the chance of fooling yourself; it cannot prove an edge will persist. The trial ledger only counts sweeps run with `qb.sweep`
  and trials you log with `qb.ledger.add`; looks you never logged are not in N.
- The Windows terminal (ConPTY) is tested by hand, not in automated tests.

Requirements: Windows 10+, macOS or Linux; a modern Chromium, Firefox or Safari browser; about 600 MB of disk for the environment (more
for stored data: 1m candles for many symbols grow quickly).

## Roadmap

No dates. Ideas, roughly in this order: more chart types, more data providers (one registry entry each), COIN-M market verification,
a debugger, inline cell outputs, multiple sessions. See `CHANGELOG.md` for what shipped.

## Docs, security, license

[Docs index](docs/README.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Changelog](CHANGELOG.md)

MIT, see [`LICENSE`](LICENSE). Third-party packages and their licenses: [`THIRD_PARTY_LICENSES.md`](THIRD_PARTY_LICENSES.md).

*Qubit is a research tool, not financial advice.*

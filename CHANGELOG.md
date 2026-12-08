# Changelog

All notable changes. Versions follow [semver](https://semver.org); the version lives in `pyproject.toml` only
(`qubit version` prints it, the git tag is `v<version>`).

## [Unreleased]

### Research

- **M0b spike (research only)**: golden strategy G1 on NautilusTrader 1.231.0 (own uv project `spikes/nautilus/`, Python 3.12, `pandas<3`) through
  `ParquetDataCatalog`, with next-open and default fill variants, timing benchmarks, and a third engine in `spikes/compare.py`. `qb/`, `qubit/`, `tests/`
  and the root dependencies untouched.
- **M0a spike (research only)**: throwaway scripts in `spikes/` (not part of Qubit; `qb/`, `qubit/`, `tests/` and the root dependencies untouched) comparing
  the native `qb.backtest` with vectorbt 1.0.0 (own uv project `spikes/vectorbt/`, Python 3.12, `plotly<7`) on one golden strategy (SMA 20/50 long/short,
  BTCUSDT um 1h, last 3 years, fill at the next open, 4 bps/side) and benchmarking 10,000 / 100,000-variant sweeps. Outputs are git-ignored (`spikes/.gitignore`).

### Added

- **Signal diagnostics** (Q7a; engine, sweep, verify and `qb.backtest` untouched, no numeric change elsewhere): new `qb.signal` (`qb/signal.py`, pure functions, inputs never mutated, LazyFrame collected, `ValueError` on bad input): `ic` (Spearman / Pearson vs the forward return `close[t+lag+h]/close[t+lag]-1`, default `lag=1`), `decay` (IC at horizons 1..64 with `.half_life`), `quantiles` (equal-frequency buckets: mean return in bps, hit rate, top-minus-bottom spread, monotonicity), `turnover` (autocorrelation, half-life, rank change, sign flips, `breakeven_bps` = gross edge / turnover, crude) and `report` (all four, a text card plus tables in tab "Signal"; no verdict word). Every t / p is Newey-West HAC with lag `h-1` (the naive t only as `t_naive`); bucket cut points are full-sample ranks (analysis only, said in the notes) unless `lookback=N` (ranks from the previous N bars, causal, checked with `qb.check_lookahead`). Single asset and in-sample: no cross-sectional IC, no neutralisation, no out-of-sample claim. Registered like `qb.ledger` (`qb/__init__.py` lazy table + `TYPE_CHECKING`). Tests: `tests/test_signal.py` (planted signal with lag 0 vs 1, noise seeds, AR(1) decay, HAC vs `qb.stats.ols` and vs naive, buckets, causal lookback, turnover and break-even hand example, validation, no mutation, 1M-row timing).
- **Run list and compare** (Q6b; read-only, runner / server / engine / sweep untouched, no numeric change): new `qb.runs` (`qb/runs.py`): `table(root=None, limit=50)` (one row per run, newest first: id, script, started, seconds, status, engine_version, git_commit, dirty, n_data, n_sweeps, seed + up to 4 headline numbers of the first metrics card), `load(id)` (`{meta, manifest, metrics}`) and `compare(a, b, show=True)` -> `Comparison` (`inputs` = only the differences in script, data fingerprints, engine, packages, git, seed, sweep ids and `qb.manifest.add` notes; `metrics` with delta and pct; `same_*` flags; plain-English `notes`); `show=True` / `qb.show(c)` fills the Compare tab. Missing, partial or corrupt run files are skipped, never a crash; outside a run pass `root=`. It cannot see unrecorded seeds or edited data. Tests in `tests/test_runs.py`.
- **Reproducibility manifest** (Q6a; no numeric change, engine and sweep ids untouched): every Qubit run folder gets a `manifest.json` (`qb.manifest()` returns the same dict, also outside Qubit): schema, run id, script (relative path) + sha256, start time, Python / platform, versions of qubit / numpy / polars / numba, `engine_version`, git `{commit, branch, dirty}` (local, 3 s timeouts, null if not a repo), last seed, the data fingerprint of every `qb.load` (the same hash as the sweep's `data` fingerprint), the sweeps used (id, name, kernel, rows, data hash; idempotent by id) and your own `qb.manifest.add(**json_notes)` (<= 10 KB). New `qb.seed(n)` seeds `random` + numpy and returns `np.random.default_rng(n)`. Written atomically; a failed write or any error inside the manifest code never breaks `qb.load` / `qb.sweep`; lists capped at 200, duplicates stored once; no environment variables, home paths, user or host names. Not captured: seeds a script creates itself, data edited after the run, uncommitted changes (only `git.dirty`). Tests: `tests/test_manifest.py`.
- **Position sizing** (Q5; engine, sweep, verify and `qb.backtest` untouched): new `qb.size` (pure functions, df not mutated, LazyFrame collected, `ValueError` on bad input) returning `Sized` (dict + attributes) with a target `position` in [-1, 1] and the recommended `leverage`, so the result runs as `qb.backtest(df, position=s.position, leverage=s.leverage)`. `vol_target(df, signal, target_vol=0.20, window=96, max_leverage=3.0, periods_per_year=None, floor_vol=1e-6)`: `clip(signal x target_vol / realized_vol / max_leverage, -1, 1)`, realized vol = rolling std of close-to-close returns of bars up to the PREVIOUS bar (shift(1)), annualised (periods per year inferred from `ts`, 365 d/yr), warm-up bars = 0; extra fields `scale`, `capped_frac`, `n_warmup`. `fixed_fractional(signal, stop_pct, risk_pct=0.01, max_leverage=3.0)`: `sign x min(risk_pct / stop_pct / max_leverage, 1)` (scalar or per-bar stop); the loss at the stop equals `risk_pct` only if the stop fills. `kelly_fraction(returns, cap=0.5, shrink=0.5)` -> float (`shrink x mean / var`, clipped to [0, cap], 0 for non-positive mean; in-sample statistic). Not modelled: portfolio vol target, the strategy's own vol, intrabar stops / gaps, margin. Tests: `tests/test_size.py` (constant vol, doubling vol, clipping, no look-ahead via `qb.check_lookahead`, backtest vol near target, hand values, bad inputs).
- **Per-bar slippage in the sweep engine** (Q4b; default OFF = results, trades and sweep ids bit-identical, `engine.VERSION` stays "1"): `qb.sweep(..., slippage=None | pl.Series | np.ndarray | list | pl.Expr)`
  (one value in bps per bar, len == len(data), finite, >= 0, else `ValueError`; an Expr is evaluated on the sweep frame) = an EXTRA cost charged at the execution bar k on the executed position change, like
  `qb.backtest(price="open", slippage_bps=array)`: bar k's cost rate is `lev x (fee + slippage_bps + slip[k]) / 1e4` (stop / liquidation exits fill inside candle k-1 and are charged at the bar where the engine
  already booked their exit cost); `cost={"slippage_bps"}` keeps working and adds. Engine: `engine.simulate(..., slip=)` (bps), `make_chunk` run keyword `slip=` (fraction per bar), `_sim` gets one more
  array argument (`slp`); zeros(1) = none, adding 0.0 is exact (tested bit-identical, also with zeros). Computed once; used by the chunks, the returns pass, `replay`, `replay_fn`. Fingerprint
  `{mean_bps, max_bps, hash}` in the sweep id and `meta.json` (`slippage`) ONLY when given; `qb.sweep_load(..., slippage=)` needs the same array (fingerprint checked, `ValueError` otherwise); progress
  card line `Slippage: per-bar, mean X bps, max Y bps`; `replay` notes it. `qb.verify`: the cost stress (`costs x2` ...) scales the per-bar part too (`replay_fn` multiplies it), `Test.slippage` /
  `v.info["slippage"]` / the axis title say `per-bar slippage included: yes/no`; no threshold or verdict change (the `random` tests still use the scalar bps only). Build arrays with
  `qb.costs.range_slippage` / `impact_slippage(df, notional)`. Tests: zeros bit-identical, constant array == scalar, engine == `qb.backtest` (constant position, SMA cross), id / resume / `sweep_load`,
  verify stress, `QB_NOJIT=1` == numba.
- **Per-bar slippage** (Q4a; engine, sweep, verify untouched): new `qb.costs` (`range_slippage`, `impact_slippage`, `describe`; pure functions returning a `pl.Series` "slippage_bps") and `qb.backtest(slippage_bps=)` now also accepts a `pl.Series` / `np.ndarray` / `list` / `pl.Expr` with one value per bar (len(df), finite, >= 0; otherwise `ValueError`). The value at execution bar k is charged with `fee_bps` on the position change executed at k. A scalar gives bit-identical results to before (tested); array use adds one `.notes` line (`per-bar slippage: mean/p95/max`), `.params["slippage_bps"]` holds the mean and `.params["slippage_per_bar"]` is True. `impact_slippage` uses volatility from bars up to the previous one only. Not modelled: maker/taker, queue position, partial fills, impact on later bars. `qb.sweep(slippage=)` takes the same arrays since Q4b.
- **Leverage / liquidation display** (Q3b-2b, no numeric change; engine, sweep, verify untouched): `qb.backtest` with `leverage > 1` adds one `.notes` line that it does not model liquidation and points to `qb.sweep(..., liquidation=True)` + replay (none at leverage <= 1). The sweep `best_params` view adds a `Liquidation` row: the sweep's setting (`isolated margin, mmr 0.5%, fee 0 bps`), or in amber `leverage L, no liquidation model` when leverage > 1 without liquidation; nothing otherwise.
- **Liquidations check in `qb.verify`** (Q3b-2a): new NON-core check `liquidations` = `nliq` of the chosen variant's `replay_fn` run, `THRESHOLDS["liquidations"] = (0, 2)` (PASS 0, WARN 1-2, FAIL >= 3; counted like any non-core check: a FAIL makes the verdict WARN, never FAIL). `nliq > 0` adds the reason line `the chosen variant is liquidated N times at leverage L`; leverage > 1 without `liquidation` in the sweep meta adds `WARN: leverage L, liquidation not modelled` (a line only). Leverage 1, no replay or no `nliq`: no row, verdicts / reasons identical. Engine, sweep and `qb.backtest` untouched.
- **Liquidation in `qb.sweep`** (Q3b-1b, default OFF = ids and numbers bit-identical, `engine.VERSION` stays "1", engine arithmetic untouched):
  `qb.sweep(..., liquidation=None | True | {"mmr": 0.005, "fee_bps": 0})` (True = defaults) runs the Q3b-1a isolated-margin model in the chunks, the returns
  pass, `replay` and `replay_fn`. Validated up front (`0 <= mmr < 0.5`, `fee_bps >= 0`, unknown keys raise). It is part of the sweep id and of `meta.json`
  (`liquidation`) only when given; `qb.sweep_load` replays with it from meta. `SweepResult.replay`: `bt.costs["liquidations"]` and a `N liquidations` line in
  `bt.notes` when N > 0. Leverage > 1 without `liquidation=` does not raise: `meta["notes"]` and a `Note` row on the progress card say that losses are not
  capped at the margin. `qb.verify` is unchanged (only its `replay_fn` based tests see the model).
- **Liquidation in the engine** (Q3b-1a, engine only, default OFF = bit-identical, `engine.VERSION` stays "1"): `engine.simulate(..., liq=True, mmr=0.005,
  liq_fee_bps=0)` / `make_chunk` run keywords. Isolated-margin level from the entry exposure `E = lev x |target|` (`ep x (1 -+ 1/E +- mmr)`), checked on each held
  candle like the stops (gap fills at the open; the adverse level closer to the entry wins; take-profit after both), closes like a stop (latch), charges cost +
  `liq_fee_bps x E`, held-candle returns floored at -1. `simulate` returns `nliq` and per-trade `reasons` (0 signal, 1 stop/tp/trail, 2 max_hold, 3 liquidation,
  4 end); trades layout and METRICS unchanged. The `qb.sweep` switch comes next.
- **Funding in the sweep engine** (Q3a): `qb.sweep(..., funding=frame)` (`ts` + `funding_rate`, as `qb.load(kind="funding")`) charges perpetual funding to the
  held position: longs pay a positive rate. Events are rounded to the second and belong to the first bar with `ts >= e`; the position held through the
  previous candle pays `-position x leverage x rate` in the same return leg as the gross candle return (`engine.funding_array`; `engine.simulate(..., fr=)`
  also returns `"funding"`). Events before the first bar or after the last are ignored and counted (`meta["funding_ignored"]`). The funding fingerprint
  is part of the sweep id and of `meta.json` only when `funding=` is given, so existing sweep ids and every result without funding are unchanged
  (`engine.VERSION` stays `"1"`; no-funding numbers are bit-identical). `qb.sweep_load(..., funding=)` needs the same frame to replay and raises when
  it is missing or different. `SweepResult.replay` carries the total in `bt.costs["funding"]`. `qb.verify`: cost / delay stress replays keep applying
  funding; `Test.funding` and `v.info["funding"]` say yes/no; the random tests include it. No threshold or verdict change. `qb.backtest` is unchanged and
  agrees with the engine for events on bar boundaries (it books an event inside a bar one bar earlier: documented in the Research library).
- **Trial ledger** (Q2): `qb.ledger`, an append-only `trials.jsonl` in the sweep store folder. Every new `qb.sweep` adds one record (once per sweep id: loading a
  finished sweep, resuming an already recorded one and `bench=True` add nothing); `qb.ledger.add(n, note, symbol=None, step_ms=None)` logs trials made by hand;
  `qb.ledger.table()`, `n_trials(...)` (scope `"data"` = same symbol or data hash, same step, overlapping period; `"all"`) and `summary(...)` read it.
  There is no delete or reset: archive by moving the file.
- **Ledger-aware DSR**: `qb.verify(..., trials="ledger"|None|int, ledger_scope="data"|"all")`. N for the Deflated Sharpe Ratio = this sweep's rows + the trials of
  all other ledger records on the same data (`int` = `max(rows, int)`; `trials=None` = the old behaviour, same numbers). The variance of the Sharpes is still the
  sweep's own (an approximation: other trials are assumed to be as dispersed). New `v.info` / `v.facts()` keys `n_trials_sweep`, `n_trials_ledger_extra`,
  `n_trials_total`, a `.reasons` line when extra trials were counted, and the numbers in the Verdict tab. A single backtest with `data=` reports the ledger
  count and stays capped at WARN (no DSR). Sweep ids, `engine.VERSION` and all engine numbers are unchanged.
- **`qb.check_lookahead(fn, df, cuts=12, warmup=None, seed=0, tol=1e-9, params=(), symbol_col=None)`** (Q1a): a truncation test for your own
  signals (polars Expr, callable or `@qb.kernel`). At seeded cut points it checks that the signal on the first m bars is the same as on the full
  data, and that replacing every later bar with random noise does not change earlier rows. Returns a `Test` (`ok`, first bad row, `message`).
  Passing is evidence, not proof: only the tested cuts are checked.
- **Backtest fill-timing note** (Q1b): with the default `price="close"`, `delay >= 1` and an `open` column, `qb.backtest` adds one line to
  `.notes`: the fill is at the close of bar t+delay, one bar later than `qb.sweep` (open of t+delay); use `price="open"` to match the sweep.
  The `backtest_summary` Setup line now shows the fill rule (`fills=close of t+1`). No numbers change and the default stays `price="close"`.

### Fixed

- README limitations said backtests fill at the next bar's open; that is true for sweeps and `qb.backtest(price="open")`, not for the
  `qb.backtest` default (next bar's close).

## [1.1.0] - 2026-12-06

### Added

- **GitHub polish.** New README (banner, badges, install, tour, feature grid, gallery, FAQ, limitations), `docs/img/banner.svg`, `docs/README.md`,
  `tools/screenshots.py` (real UI screenshots from synthetic data + the social preview), issue forms, PR template, `CONTRIBUTING.md`,
  `CITATION.cff` and Dependabot config. `tests/test_release.py` checks README links, images, banner and CI badge.

## [1.0.1] - 2026-12-06

### Added

- **Release flow.** Every GitHub release now carries `get-qubit.sh` / `get-qubit.ps1` (version baked in), `qubit-X.tar.gz`, `qubit-X.zip` and
  `SHA256SUMS`, and a release page with the install commands, "what's new" from this file, the upgrade command, requirements and checksums.
  `curl -fsSL https://github.com/shoaibkhantrades/qubit/releases/latest/download/get-qubit.sh | bash` (PowerShell: `irm .../get-qubit.ps1 | iex`)
  installs the newest stable release into the current folder: no git, no admin rights, SHA-256 verified, archive paths checked before extracting.
  In an existing Qubit folder it updates: `workspace/` (except `examples/`), `data/`, `sweeps/`, `.qubit/` and `.venv/` are never touched and replaced
  files are saved in `.qubit/backup-<time>/`. Files that a newer release deleted stay on disk.
- `qubit update` on an install without `.git` finds the newest release (from the `releases/latest` redirect, no API) and runs that release's script;
  a git checkout still does `git pull --ff-only` + `uv sync`. `qubit version --check` reports a newer release and never fails offline.
- `.github/workflows/release.yml` (tag `v*`; `-rcN`/`-betaN` = pre-release; manual run = dry run), `tools/release.py` (bump, check, build),
  `tools/release_notes.py`, `docs/RELEASING.md`, `tests/test_bootstrap.py`.

### Changed

- `install.sh` / `install.ps1` no longer need git and use `uv sync --locked`. The README install section uses the one-command installer.
- `ci.yml` is reusable (`workflow_call`) and no longer runs a second time on tag pushes.

### Removed

- **Studio mode** (the P8a recording stage: `frontend/studio.js`, the card menu entry, the `#studio` header button, the
  Alt+Shift+S shortcut, the `studio=` argument of `qb.show` and friends). Why: it was built for YouTube-style recording,
  which this research tool does not need; it cost a modal stage, ~130 lines of look code threaded through the Plotly,
  ECharts and D3 renderers, and an e2e test (the 4K export) that timed out. Card export (PNG, PNG 4K, SVG, PNG light for
  print, copy image), pop-out, the HTML report and themes are unchanged.
- **Breaking for old scripts**: `qb.show(..., studio=...)` (and `qb.plot/table/metrics/text/html/image/echarts`) now raise
  `TypeError`, and `qb.chart(..., studio=...)` raises `ValueError` (unknown argument). Nothing is silently ignored:
  delete the `studio=` argument from your scripts.
- The browser forgets the saved Studio settings (localStorage key `qubit.studio`) on the next page load.

### Fixed

- `qb.chart("chernoff", ...)`: the row-name role is now `label` (was `id`, which collided with the card `id=` argument, so the
  chart could not be called through `qb.chart` and `chart_gallery_d.py` crashed). Migrate: `id="name"` -> `label="name"`.
- The e2e chart-gallery render check now accepts `circle`, `text`, `rect` and `line` marks, not only `path`, so D3 charts
  that draw circles or words (circle packing, word cloud) are checked correctly.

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

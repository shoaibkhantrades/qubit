# spikes/ — M0a / M0b engine spike

> **THROWAWAY RESEARCH, NOT PART OF QUBIT.** Nothing here is imported by `qb/`, `qubit/` or `tests/`, nothing is packaged,
> and the root `pyproject.toml` gets no new dependency. Delete the folder when the multi-engine design is locked.

Goal: facts before designing the multi-engine platform (VectorBT / NautilusTrader / LEAN):
1. Do Qubit's native `qb.backtest` and **vectorbt 1.0.0** give the same answer for one fully specified strategy on the same data?
2. What do large parameter sweeps cost (seconds, variants/s, memory) in each engine?

## Golden strategy G1 (`common.py`)

BTCUSDT, Binance USDT-M futures (`market="um"`), 1h, last 3 years from `qb.load`. SMA(20) vs SMA(50) on close: target +1 if fast > slow,
-1 if fast < slow, 0 while either is NaN. Signal known at the CLOSE of bar t, executed at the OPEN of bar t+1. Fee 4 bps per side on traded
notional, no slippage, no funding, leverage 1, full-equity compounding, flip = close + reopen at the same open (two fills, both pay fee).

## Files

| file | env | what |
|---|---|---|
| `common.py` | both | G1 constants, `qb.load` loader, plain-loop reference model, canonical `result_<engine>.json` writer |
| `export_data.py` | Qubit | writes `_data/btcusdt_1h.parquet` (ts = bar open, epoch ms int64; open high low close volume) |
| `run_native.py` | Qubit | G1 with `qb.backtest(price="open", delay=1, fee_bps=4, slippage_bps=0)` -> `result_native.json` |
| `vectorbt/` | own uv project | `pyproject.toml` (Python 3.12, `vectorbt==1.0.0`, `plotly<7`), `uv.lock` |
| `vectorbt/run_vbt.py` | vectorbt | G1 with `Portfolio.from_orders` -> `result_vectorbt.json` |
| `vectorbt/bench_vbt.py` | vectorbt | sweeps of 10,000 / 100,000 variants in batches of 1,000 columns -> `bench_vectorbt.json` |
| `bench_native.py` | Qubit | the same grids with `qb.sweep(..., bench=True)` + one 10,000 run with `returns="top"` -> `bench_native.json` |
| `compare.py` | any Python | prints the comparison tables |

Outputs (`result_*.json`, `bench_*.json`), `_data/` and `.venv/` folders are git-ignored by `spikes/.gitignore`.

## Run (Git Bash, from the repo root `/d/Qubit`)

```bash
uv run python spikes/export_data.py
uv run python spikes/run_native.py
cd spikes/vectorbt && uv sync && uv run python run_vbt.py && uv run python bench_vbt.py && cd ../..
uv run python spikes/bench_native.py
uv run python spikes/compare.py
```

Options: `bench_vbt.py --full` (run all 100 batches of the 100,000 grid instead of 10 + extrapolation), `--sample-batches N`,
`--batch 500` (if RAM is short: one 1,000-column batch peaks around 4.5 GB on 26k rows).
`bench_native.py --kernel NAME --fast-key fast --slow-key slow` if the built-in SMA-cross kernel or its grid keys are not auto-detected
(the script prints `qb.sweep`'s real signature and stores it in `bench_native.json`).
Every script prints a clear `ERROR:` line and exits non-zero on failure.

## M0b: NautilusTrader (`nautilus/`)

Own uv project: Python 3.12, **`nautilus_trader==1.231.0`** (it has a `cp312` `win_amd64` wheel), `pandas<3` (with pandas 3
`BarDataWrangler.process` fails with `buffer source array is read-only`), `psutil`.

| file | what |
|---|---|
| `nautilus/run_nautilus.py` | G1 through `ParquetDataCatalog` -> `result_nautilus.json` (needs `_data/btcusdt_1h.parquet`) |
| `nautilus/bench_nautilus.py` | conversion, best of 3, 20 runs in 1 process and in 4 spawned processes -> `bench_nautilus.json` |

```bash
cd spikes/nautilus && uv sync && uv run python run_nautilus.py && uv run python bench_nautilus.py && cd ../..
uv run python spikes/compare.py
```

- **Instrument**: `TestInstrumentProvider.btcusdt_perp_binance()` (tick 0.1, lot step 0.001) with maker = taker = 4 bps.
- **Bar timestamps**: a Bar's `ts_event` should be its CLOSE time. The wrangler copies the index unchanged, so the script shifts it by +1h.
- **Fills**: with default bar execution a market order sent in `on_bar` fills at the close of the **signal** bar. A 1 ns latency model
  fills at the close of the next bar. The reported result (`next_open`) uses `bar_execution=False` plus one synthetic quote per bar at
  open + 1 ns. All variants are in `result_nautilus.json` under `variants`; `latency` is diagnostic only (stale positions, rejected orders).
- **Funding / leverage**: each run probes both. In 1.231.0 a `FundingRateUpdate` did not change the balance, and an order of about 3x the
  balance filled at `default_leverage=1`. Liquidation was not tested.
- The catalog is written to `nautilus/_catalog/` (the bench uses and then removes `nautilus/_catalog_bench/`).

## Reading the results

- **total_return** is reported as each engine marks it: native at the **last bar's open** (`price="open"`), vectorbt at the **last close**.
  Compare the rows "marked at last close" / "marked at last open" for an apples-to-apples number.
- **reference rows**: a plain Python loop of G1 in two variants: `rebalanced` (constant ±1 x equity exposure every bar = what a compounding
  return series means; exact two-fill fees) and `hold_units` (units fixed between fills = what an order engine does).
  vectorbt should equal `hold_units`; native should be very close to `rebalanced` (see its flip-fee note).
- **trades matched**: one-to-one on entry timestamp + side, exactly and with a 1-bar tolerance; non-zero unmatched counts mean the engines
  disagree on fill timing.
- **bar timestamp convention**: `YES` means the first entry is stamped with the open time of bar t+1 (t = signal bar).
- **benchmarks**: `how = extrapolated` means mean seconds per batch x number of batches. vectorbt's first call compiles numba
  (`warmup_compile_s`, timed separately). The native `returns="top"` run is a real sweep (stored + one trial-ledger record);
  on a re-run it may be loaded from the store (flagged `maybe_cached`).

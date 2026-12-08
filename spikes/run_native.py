"""M0a spike (THROWAWAY): golden strategy G1 on Qubit's native qb.backtest -> spikes/result_native.json.
Run in the Qubit env from the repo root: uv run python spikes/run_native.py  (after spikes/export_data.py)"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import DATA_FILE, FEE_BPS, INIT_CASH, LEVERAGE, SLIPPAGE_BPS, fail, first_signal_info, g1_target, reference, trade, write_result  # noqa: E402


def main():
    if not DATA_FILE.exists():
        fail(f"{DATA_FILE} not found: run `uv run python spikes/export_data.py` first")
    import numpy as np
    import polars as pl
    import qb
    df = pl.read_parquet(DATA_FILE).with_columns(pl.from_epoch("ts", time_unit="ms").dt.replace_time_zone("UTC").alias("ts_dt"))
    ts_ms, o, c = df["ts"].to_numpy(), df["open"].to_numpy(), df["close"].to_numpy()
    target = g1_target(c)
    frame = df.select(pl.col("ts_dt").alias("ts"), "open", "high", "low", "close", "volume")
    t0 = time.perf_counter()
    try:
        bt = qb.backtest(frame, position=target, price="open", delay=1, fee_bps=FEE_BPS, slippage_bps=SLIPPAGE_BPS, leverage=LEVERAGE, init_cash=INIT_CASH, sizing="compound")
    except Exception as e:
        fail(f"qb.backtest failed: {type(e).__name__}: {e}")
    rt = time.perf_counter() - t0
    ratio = float(bt.equity["equity"][-1]) / INIT_CASH          # marked at the last bar's OPEN (price="open")
    x_last = float(bt.position["position"][-1])
    tr = bt.trades.with_columns(pl.col("entry_ts").dt.epoch("ms"), pl.col("exit_ts").dt.epoch("ms"))
    trades = [trade(*r) for r in tr.select("entry_ts", "exit_ts", "side", "entry_px", "exit_px").iter_rows()]
    ref = reference(o, c, target)
    flips = int(((np.sign(target[1:]) * np.sign(target[:-1])) < 0).sum())
    try:
        import importlib.metadata as md
        ver = md.version("qubit")
    except Exception:
        ver = "unknown"
    notes = [f"qb.backtest: {n}" for n in bt.notes] + [
        "fills: qb.backtest(price='open', delay=1): target known at the close of t, filled at the open of t+1; returns open-to-open",
        "final_equity_ratio / total_return are marked at the LAST BAR'S OPEN (price='open'); total_return_close_marked re-marks the last bar at its close",
        "the last trade is closed at the last bar's open by qb.backtest (exit_px = last open)",
        f"flip fee: qb.backtest splits a flip into a closing and an opening leg and charges fee_bps on each ({flips} flips): two fills, both pay fee. "
        "NOT exact: the closing leg's fee is fee x |x[k-1]| x equity at the PREVIOUS open (before bar k's move), the exact two-fill fee is on the notional at the fill "
        "(equity after the move); the opening leg is exact. Error per fill = fee x bar return (second order). "
        f"Measured: native {ratio:.8f} vs exact plain-loop reference {ref['rebalanced_open']:.8f} (rel diff {ratio / ref['rebalanced_open'] - 1:+.3e})",
        "shorts: qb.backtest compounds x[k-1] * g[k], i.e. a constant -1 x equity exposure every bar (free implicit rebalancing); an order engine holding fixed "
        f"units differs on short legs (reference hold_units {ref['hold_units_open']:.8f})",
    ]
    write_result("native", f"qubit {ver} (qb.backtest)", ts_ms, trades, ratio, rt, notes,
                 total_return_close_marked=ratio * (1 + x_last * (c[-1] / o[-1] - 1)) - 1, fill_rule="open of t+1", marked_at="open",
                 reference={k: v - 1 for k, v in ref.items()}, n_flips=flips, **first_signal_info(ts_ms, target))


if __name__ == "__main__":
    main()

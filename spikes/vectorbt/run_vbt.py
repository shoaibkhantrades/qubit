"""M0a spike (THROWAWAY): golden strategy G1 on vectorbt 1.0.0 -> spikes/result_vectorbt.json.
Run in its own env: cd spikes/vectorbt && uv sync && uv run python run_vbt.py  (after spikes/export_data.py in the Qubit env)"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from common import DATA_FILE, FAST, FEE_BPS, INIT_CASH, SLOW, fail, first_signal_info, reference, trade, write_result  # noqa: E402

# Differences vs the older (0.2x) docs / pitfalls found while porting to the installed 1.0.0 (checked with help() and the installed source):
API_NOTES = [
    "vectorbt 1.0.0 imports plotly at import time and registers a theme with `scattermapbox`, removed in plotly 7: `import vectorbt` fails with plotly 7.x -> pinned plotly<7",
    "init_cash must be a FLOAT: init_cash=1 (int) is read as InitCashMode.AutoAlign (=1, infinite cash) and targetpercent then raises 'Attempt to go in long direction infinitely'",
    "new keyword `engine` ('auto' | 'numba' | 'rust') on Portfolio.from_orders etc.; 'auto' uses the optional vectorbt-rust package if installed, else numba",
    "from_orders signature otherwise as in 0.2x: size, size_type, direction, price, fees, size_granularity (default NaN = none), val_price (default inf = order price), allow_partial (default True)",
    "pandas 2.x: freq='1h' (the 0.2x docs use '1H', deprecated)",
]


def build(df, fast=FAST, slow=SLOW):
    """G1 with plain pandas rolling means. target known at the close of t; shifted one bar -> executed at the open of bar t+1.
    Orders only where the executed target changes (NaN = no order), so a held position is never rebalanced."""
    import numpy as np
    d = df["close"].rolling(fast).mean() - df["close"].rolling(slow).mean()
    target = np.sign(d).fillna(0.0)
    ex = target.shift(1).fillna(0.0)
    return target, ex.where(ex.ne(ex.shift(1).fillna(0.0)))


def main():
    if not DATA_FILE.exists():
        fail(f"{DATA_FILE} not found: run `uv run python spikes/export_data.py` from the repo root (Qubit env) first")
    import numpy as np
    import pandas as pd
    import vectorbt as vbt
    from vectorbt._engine import resolve_engine
    raw = pd.read_parquet(DATA_FILE)
    df = raw.set_index(pd.to_datetime(raw["ts"], unit="ms", utc=True))   # index = bar OPEN time (qb convention)
    target, size = build(df)
    times = []
    for _ in range(2):  # 1st call includes numba compilation (cold), 2nd is warm
        t0 = time.perf_counter()
        try:
            pf = vbt.Portfolio.from_orders(df["close"], size, size_type="targetpercent", direction="both", price=df["open"], fees=FEE_BPS / 1e4,
                                           init_cash=float(INIT_CASH), size_granularity=np.nan, freq="1h")
            ratio = float(pf.final_value()) / INIT_CASH
        except Exception as e:
            fail(f"vbt.Portfolio.from_orders failed: {type(e).__name__}: {e}")
        times.append(time.perf_counter() - t0)
    rt = times[1]
    ts_ms = raw["ts"].to_numpy()
    r = pf.trades.records          # ExitTrades: a reversal order is split into the closing trade and the new one at the same timestamp
    trades = [trade(ts_ms[a], ts_ms[b], 1 if dr == 0 else -1, ep, xp) for a, b, dr, ep, xp in zip(r["entry_idx"], r["exit_idx"], r["direction"], r["entry_price"], r["exit_price"])]
    o, c = df["open"].to_numpy(), df["close"].to_numpy()
    cash_last, units_last = float(pf.cash().iloc[-1]), float(pf.assets().iloc[-1])
    ref = reference(o, c, target.to_numpy())
    n_orders = int(pf.orders.count())
    notes = API_NOTES + [
        f"runtime_s = warm call {times[1]:.3f} s; cold first call incl. numba compile {times[0]:.3f} s",
        f"engine resolved: {resolve_engine(None)} (settings['engine']={vbt.settings['engine']!r})",
        "fills: Portfolio.from_orders(price=open, size_type='targetpercent', direction='both'); index = bar open time, so a fill at row t+1 is stamped with the open time of t+1",
        f"flip = ONE order of 2 units of exposure ({n_orders} orders); fees are proportional to the order value, so the fee total equals two fills; ExitTrades splits it into two trades",
        "long entry: allow_partial shrinks the order so notional + fee = cash (exposure 1/(1+fee)); short entry: notional = value, fee from proceeds",
        "positions are held in fixed units between orders (no rebalancing): a short's exposure drifts with price, unlike qb.backtest's compounding return model",
        "final_equity_ratio / total_return are marked at the LAST BAR'S CLOSE (pf.final_value); total_return_open_marked re-marks at the last open; "
        "an open last trade has exit_px = last close (qb.backtest: last open)",
        f"plain-loop reference hold_units (close-marked) {ref['hold_units_close'] - 1:+.8f} vs vectorbt {ratio - 1:+.8f}",
    ]
    write_result("vectorbt", f"vectorbt {vbt.__version__}", ts_ms, trades, ratio, rt, notes,
                 total_return_open_marked=(cash_last + units_last * o[-1]) / INIT_CASH - 1, fill_rule="open of t+1", marked_at="close",
                 runtime_cold_s=round(times[0], 4), reference={k: v - 1 for k, v in ref.items()}, n_orders=n_orders, **first_signal_info(ts_ms, target.to_numpy()))


if __name__ == "__main__":
    main()

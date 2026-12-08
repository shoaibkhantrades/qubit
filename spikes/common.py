"""M0a spike (THROWAWAY research, not part of Qubit): golden strategy G1 constants, data loader, canonical result writer.
Importable from the Qubit env AND from the spikes/vectorbt env: only stdlib + numpy at import time (qb / polars are imported lazily)."""
import json
import platform
import sys
from pathlib import Path

import numpy as np

SPIKES = Path(__file__).resolve().parent
DATA_DIR = SPIKES / "_data"
DATA_FILE = DATA_DIR / "btcusdt_1h.parquet"

# --- golden strategy G1 -----------------------------------------------------------------------------------------------
SYMBOL, MARKET, INTERVAL, YEARS = "BTCUSDT", "um", "1h", 3
FAST, SLOW = 20, 50          # SMA(fast) vs SMA(slow) on close
FEE_BPS, SLIPPAGE_BPS = 4.0, 0.0   # 4 bps per side on traded notional, no slippage
LEVERAGE, INIT_CASH = 1.0, 1.0     # full-equity compounding, no funding
# target +1 when fast > slow, -1 when fast < slow, 0 while either SMA is NaN (and on exact equality);
# known at the CLOSE of bar t, executed at the OPEN of bar t+1; a flip = close + reopen at the same open (two fills, both pay fee).
DAY_MS = 86_400_000


def fail(msg, code=1):
    """Print a clear error and exit non-zero."""
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(code)


def load_frame():
    """qb.load(BTCUSDT, 1h, um) -> polars frame (ts as epoch-ms int64, open high low close volume), last YEARS years (all if less)."""
    import polars as pl
    import qb
    df = qb.load(SYMBOL, interval=INTERVAL, market=MARKET, columns=["open", "high", "low", "close", "volume"])
    if isinstance(df, pl.LazyFrame):
        df = df.collect()
    if df.height == 0:
        fail(f"qb.load({SYMBOL!r}, {INTERVAL!r}, {MARKET!r}) returned no rows: pull the data first (qb.pull)")
    ts = pl.col("ts").dt.epoch("ms") if df.schema["ts"].is_temporal() else pl.col("ts").cast(pl.Int64)
    df = df.select(ts.cast(pl.Int64).alias("ts"), *[pl.col(c).cast(pl.Float64) for c in ("open", "high", "low", "close", "volume")]).sort("ts")
    return df.filter(pl.col("ts") >= df["ts"][-1] - YEARS * 365 * DAY_MS)


def sma(x, w):
    """Simple moving average over the last w values (NaN for the first w-1)."""
    out = np.full(len(x), np.nan)
    if len(x) >= w:
        out[w - 1:] = np.lib.stride_tricks.sliding_window_view(x, w).mean(axis=1)
    return out


def g1_target(close, fast=FAST, slow=SLOW):
    """Target position per bar, known at that bar's close: sign(SMA_fast - SMA_slow), 0 while either is NaN."""
    d = sma(close, fast) - sma(close, slow)
    return np.where(np.isnan(d), 0.0, np.sign(d))


def first_signal_info(ts_ms, target):
    """Signal bar of the first non-zero target and the open time of the bar after it (where the first fill is expected)."""
    nz = np.flatnonzero(target != 0)
    if not len(nz) or nz[0] + 1 >= len(ts_ms):
        return {"first_signal_bar_ts_ms": None, "expected_first_entry_ts_ms": None}
    return {"first_signal_bar_ts_ms": int(ts_ms[nz[0]]), "expected_first_entry_ts_ms": int(ts_ms[nz[0] + 1])}


def reference(open_, close, target, fee_bps=FEE_BPS):
    """Plain-loop reference of G1 (fills at the open of t+1, flip = two fills, each fee x |notional at the fill|). Two models:
    'rebalanced': constant exposure |1| x equity every bar (what a compounding return series x[k-1] * g[k] means, = qb.backtest's model);
    'hold_units': units fixed between fills (what an order-based engine such as vectorbt does; a short's exposure drifts).
    Entry notional in hold_units: long = cash after closing / (1 + fee), short = account value before the fill; in rebalanced: equity, fee taken after.
    Returns final equity ratios, marked at the last bar's open and at its close."""
    f, n = fee_bps / 1e4, len(open_)
    ex = np.r_[0.0, target[:-1]]                 # position executed at the open of bar k = target known at the close of k-1
    E, cash, u = 1.0, 1.0, 0.0
    for k in range(1, n):
        o, xp, x = open_[k], ex[k - 1], ex[k]
        E *= 1 + xp * (o / open_[k - 1] - 1)
        if x != xp:
            E -= f * abs(xp) * E                 # closing fill, on the notional held at this open
            E -= f * abs(x) * E                  # opening fill
            V = cash + u * o                     # account value at this open, before any fill (vectorbt sizes targetpercent from it)
            if u:
                cash += u * o - f * abs(u) * o
                u = 0.0
            if x:
                N = cash / (1 + f) if x > 0 else V   # long: cash pays notional + fee; short: notional = pre-fill value, fee from proceeds
                u, cash = x * N / o, cash - x * N - f * N
    xl = ex[-1]
    return {"rebalanced_open": E, "rebalanced_close": E * (1 + xl * (close[-1] / open_[-1] - 1)),
            "hold_units_open": cash + u * open_[-1], "hold_units_close": cash + u * close[-1]}


def trade(entry_ts_ms, exit_ts_ms, side, entry_px, exit_px):
    return {"entry_ts_ms": int(entry_ts_ms), "exit_ts_ms": int(exit_ts_ms), "side": int(side), "entry_px": float(entry_px), "exit_px": float(exit_px)}


def write_result(engine, engine_version, ts_ms, trades, final_equity_ratio, runtime_s, notes, **extra):
    """Canonical result_<engine>.json in spikes/. `trades`: list of trade() dicts (all of them: compare.py matches trade by trade)."""
    res = {"engine": engine, "engine_version": str(engine_version), "python": platform.python_version(), "rows": int(len(ts_ms)),
           "first_ts_ms": int(ts_ms[0]), "last_ts_ms": int(ts_ms[-1]), "total_return": float(final_equity_ratio) - 1.0,
           "n_trades": len(trades), "final_equity_ratio": float(final_equity_ratio), "first3_trades": trades[:3], "last3_trades": trades[-3:],
           "runtime_s": round(float(runtime_s), 4), "notes": list(notes), **extra, "trades": trades}
    path = SPIKES / f"result_{engine}.json"
    path.write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(f"wrote {path.relative_to(SPIKES.parent)}: total_return {res['total_return']:+.6f}, {res['n_trades']} trades, {runtime_s:.3f} s")
    return res


def peak_rss_mb():
    """Peak RSS of this process in MB via psutil (Windows: peak working set; elsewhere ru_maxrss, else current RSS); None without psutil."""
    try:
        import psutil
    except ImportError:
        return None
    mi = psutil.Process().memory_info()
    if hasattr(mi, "peak_wset"):
        return round(mi.peak_wset / 2**20, 1)
    try:
        import resource
        return round(max(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, mi.rss / 2**20), 1)  # Linux: KB
    except ImportError:
        return round(mi.rss / 2**20, 1)


def grid_sizes():
    """Sweep grids: fast in [2..101] (100 values) x slow in [20..20+k), k = 100 -> 10,000 and k = 1,000 -> 100,000 combinations."""
    fast = list(range(2, 102))
    return {n: (fast, list(range(20, 20 + n // len(fast)))) for n in (10_000, 100_000)}

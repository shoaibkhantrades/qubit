"""qb.costs: per-bar slippage models for `qb.backtest(..., slippage_bps=<Series>)`. Pure functions (no state, df not mutated, LazyFrame collected),
each returns a pl.Series "slippage_bps" with len(df) rows (bps paid on the notional traded at that bar).
These are COST inputs only: slip[k] is charged when a trade executes at bar k. Never use them as a signal (they use the range / volume of the fill bar).
Not modelled: maker/taker split, queue position, partial fills, impact on later bars (every bar is costed independently)."""
import numpy as np
import polars as pl


def _frame(df, cols):
    df = df.collect() if isinstance(df, pl.LazyFrame) else df
    miss = [c for c in cols if c not in df.columns]
    if miss:
        raise ValueError(f"df needs columns {cols} (missing {miss}; got {df.columns})")
    return df


def _out(a, floor_bps, cap_bps):
    a = np.clip(a, floor_bps, cap_bps)
    return pl.Series("slippage_bps", a.astype("float64"))


def range_slippage(df, frac=0.1, floor_bps=0.0, cap_bps=None):
    """Slippage = frac x (high - low) / close x 1e4 bps per bar, clipped to [floor_bps, cap_bps] (cap None = no cap). A null / non-finite bar gets floor_bps.
    COST input only: it is paid at the fill bar and uses that bar's own range, so it must never feed a signal."""
    if not (np.isfinite(frac) and frac >= 0) or not (np.isfinite(floor_bps) and floor_bps >= 0):
        raise ValueError(f"frac and floor_bps must be finite and >= 0 (got frac={frac}, floor_bps={floor_bps})")
    if cap_bps is not None and not (cap_bps >= floor_bps):
        raise ValueError(f"cap_bps must be None or >= floor_bps (got cap_bps={cap_bps}, floor_bps={floor_bps})")
    df = _frame(df, ["high", "low", "close"])
    h, lo, c = (df[k].cast(pl.Float64).to_numpy() for k in ("high", "low", "close"))
    with np.errstate(all="ignore"):
        a = frac * (h - lo) / c * 1e4
    return _out(np.where(np.isfinite(a), a, floor_bps), floor_bps, np.inf if cap_bps is None else cap_bps)


def impact_slippage(df, notional, coef=0.1, window=24, floor_bps=0.0, cap_bps=100.0, volume_col=None):
    """Square-root impact: slip = coef x sigma_bps x sqrt(notional / bar_quote_volume), clipped to [floor_bps, cap_bps].
    sigma_bps = rolling std (`window` bars) of close-to-close log returns in bps, shifted by one bar: sigma at row k uses closes up to bar k-1 only (no look-ahead).
    bar_quote_volume = the `quote_volume` column if present, else volume x close; `volume_col` names a column of QUOTE volume that overrides both. The fill bar's own volume is used (it is a cost, not a signal).
    Warm-up rows (no sigma yet) and null / zero volume get cap_bps (conservative). `notional` is in the quote currency (e.g. USDT) per trade of full size; real trades of
    a fraction of it still pay this bps (a deliberate simplification). COST input only."""
    if not (np.isfinite(notional) and notional > 0):
        raise ValueError(f"notional must be > 0 (got {notional})")
    if int(window) != window or window < 2:
        raise ValueError(f"window must be an int >= 2 (got {window})")
    if not (np.isfinite(coef) and coef >= 0):
        raise ValueError(f"coef must be >= 0 (got {coef})")
    if not (np.isfinite(floor_bps) and floor_bps >= 0 and np.isfinite(cap_bps) and cap_bps >= floor_bps):
        raise ValueError(f"need 0 <= floor_bps <= cap_bps, finite (got floor_bps={floor_bps}, cap_bps={cap_bps})")
    df = _frame(df, ["close"] + ([volume_col] if volume_col else []))
    if volume_col:
        qv = df[volume_col].cast(pl.Float64)
    elif "quote_volume" in df.columns:
        qv = df["quote_volume"].cast(pl.Float64)
    elif "volume" in df.columns:
        qv = df["volume"].cast(pl.Float64) * df["close"].cast(pl.Float64)
    else:
        raise ValueError(f"df needs `quote_volume`, `volume` or volume_col= (got {df.columns})")
    sig = df["close"].cast(pl.Float64).log().diff().rolling_std(int(window)).shift(1).to_numpy() * 1e4  # null -> nan; row k sees returns up to bar k-1
    v = qv.to_numpy()
    with np.errstate(all="ignore"):
        a = coef * sig * np.sqrt(notional / v)
    ok = np.isfinite(sig) & np.isfinite(v) & (v > 0) & np.isfinite(a)
    return _out(np.where(ok, a, cap_bps), floor_bps, cap_bps)


def describe(slip):
    """{mean, median, p95, max} in bps of a slippage Series / array / list (for qb.show / printing)."""
    a = np.asarray(slip.to_numpy() if isinstance(slip, pl.Series) else slip, dtype=float)
    if not a.size:
        raise ValueError("describe: empty slippage")
    return {"mean": float(np.mean(a)), "median": float(np.median(a)), "p95": float(np.percentile(a, 95)), "max": float(np.max(a))}

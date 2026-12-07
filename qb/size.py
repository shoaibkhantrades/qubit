"""qb.size: position-sizing helpers for `qb.backtest(df, position=s.position, leverage=s.leverage)`. Pure functions (no state, df not mutated, LazyFrame collected).
Contract: targets are fractions in [-1, 1] and `leverage` is a separate constant multiplier (exposure = leverage x |target|), so each sizer returns a target in [-1, 1]
plus the recommended leverage (= max_leverage). Every estimate at row k uses data up to bar k-1 only (shift(1) after computing); warm-up bars give position 0.
Not modelled: portfolio-level vol target, the vol of the strategy itself (only the asset's close-to-close vol is used), intrabar stops / gaps / slippage at the stop, margin or liquidation."""
import numpy as np
import polars as pl


class Sized(dict):
    """dict with attribute access (like qb.stats Test): `position` (pl.Series in [-1, 1]), `leverage` (float), plus per-helper fields."""
    __getattr__ = dict.get

    def __repr__(self):
        return "Sized(" + ", ".join(f"{k}=<Series n={len(v)}>" if isinstance(v, pl.Series) else f"{k}={v!r}" for k, v in self.items()) + ")"


def _frame(df, cols):
    df = df.collect() if isinstance(df, pl.LazyFrame) else df
    if not isinstance(df, pl.DataFrame):
        raise ValueError(f"df must be a polars DataFrame / LazyFrame (got {type(df).__name__})")
    miss = [c for c in cols if c not in df.columns]
    if miss:
        raise ValueError(f"df needs columns {cols} (missing {miss}; got {df.columns})")
    return df


def _pos_num(x, name, lo_open=0.0):
    if isinstance(x, bool) or not np.isscalar(x) or not (np.isfinite(x) and x > lo_open):
        raise ValueError(f"{name} must be a finite number > {lo_open:g} (got {x!r})")
    return float(x)


def _arr(x, n, name, df=None):
    """signal / stop as float64 array of length n (scalar broadcasts; Series, ndarray, list; Expr only when df is given)."""
    if isinstance(x, pl.Expr):
        if df is None:
            raise ValueError(f"{name}: a pl.Expr is only accepted by vol_target (evaluated on df)")
        x = df.select(x.alias(name)).to_series()
        if len(x) == 1 and n > 1:  # a literal / scalar expression broadcasts
            x = pl.Series(name, np.full(n, x[0], dtype="float64"))
    if isinstance(x, pl.Series):
        x = x.cast(pl.Float64).fill_null(float("nan")).to_numpy()
    elif np.isscalar(x) and not isinstance(x, (str, bytes)):
        x = np.full(n, x, dtype="float64")
    else:
        try:
            x = np.asarray(x, dtype="float64")
        except (TypeError, ValueError):
            raise ValueError(f"{name} must be numeric (Series, ndarray, list or scalar)")
    if x.ndim != 1 or len(x) != n:
        raise ValueError(f"{name} must have {n} values, one per bar (got shape {x.shape})")
    return x


def _ppy(df, periods_per_year):
    if periods_per_year is not None:
        return _pos_num(periods_per_year, "periods_per_year")
    if "ts" not in df.columns:
        raise ValueError("periods_per_year=None needs a `ts` column to infer the bar step; pass periods_per_year= explicitly")
    ts = df["ts"]
    if len(ts) < 3:
        raise ValueError("need at least 3 bars to infer periods_per_year")
    step = np.median(np.diff(ts.cast(pl.Datetime("us")).dt.epoch("us").to_numpy().astype("float64"))) / 1e6  # seconds
    if not step > 0:
        raise ValueError("cannot infer periods_per_year: non-positive median ts step")
    return 365.0 * 86400.0 / step  # 365 d/yr like the rest of Qubit


def vol_target(df, signal, target_vol=0.20, window=96, max_leverage=3.0, periods_per_year=None, floor_vol=1e-6):
    """Volatility targeting. scale[k] = target_vol / realized_vol[k] (uncapped), position = clip(signal x scale / max_leverage, -1, 1), leverage = max_leverage.
    realized_vol[k] = rolling std (`window` bars, ddof 1) of close-to-close returns up to bar k-1 (shift(1): no look-ahead), annualised by sqrt(periods_per_year)
    (None = inferred from the median `ts` step, 365 d/yr), floored at `floor_vol`. Warm-up bars (no vol yet, or null / non-finite signal) get position 0 and scale NaN.
    signal = pl.Series | np.ndarray | list | pl.Expr (evaluated on df), len(df), typically in [-1, 1] (a +-1 direction or a fraction).
    Returns Sized: position (pl.Series), leverage, scale (pl.Series, uncapped, NaN in warm-up), capped_frac (share of post-warm-up bars with signal != 0 where the target is clipped at +-1, i.e. the
    max_leverage cap binds), n_warmup. Run as `qb.backtest(df, position=s.position, leverage=s.leverage, price="open")`.
    Estimates the ASSET's vol, not the strategy's (a strategy that is flat half the time realises less than target_vol); the realised vol of the backtest differs from the target by vol clustering and the cap."""
    target_vol = _pos_num(target_vol, "target_vol")
    max_leverage = _pos_num(max_leverage, "max_leverage")
    floor_vol = _pos_num(floor_vol, "floor_vol")
    if int(window) != window or window < 2:
        raise ValueError(f"window must be an int >= 2 (got {window})")
    df = _frame(df, ["close"])
    n = df.height
    sig = _arr(signal, n, "signal", df)
    ann = np.sqrt(_ppy(df, periods_per_year))
    ret = df["close"].cast(pl.Float64).pct_change()
    vol = ret.rolling_std(int(window)).shift(1).to_numpy() * ann  # null -> nan; row k sees returns up to bar k-1 only
    with np.errstate(all="ignore"):
        scale = target_vol / np.maximum(vol, floor_vol)
        raw = sig * scale / max_leverage
    ok = np.isfinite(vol) & np.isfinite(raw)
    scale = np.where(np.isfinite(vol), scale, np.nan)
    pos = np.where(ok, np.clip(raw, -1.0, 1.0), 0.0)
    live = ok & (sig != 0)
    capped = float(np.mean(np.abs(raw[live]) > 1.0)) if live.any() else 0.0
    return Sized(position=pl.Series("position", pos.astype("float64")), leverage=max_leverage, scale=pl.Series("scale", scale.astype("float64")),
                 capped_frac=capped, n_warmup=int((~np.isfinite(vol)).sum()))


def fixed_fractional(signal, stop_pct, risk_pct=0.01, max_leverage=3.0):
    """Fixed-fractional risk: exposure = risk_pct / stop_pct (equity fraction x leverage), position = sign(signal) x min(risk_pct / stop_pct / max_leverage, 1), leverage = max_leverage.
    stop_pct = distance to the stop as a fraction of price (0.02 = 2%): a number or a per-bar Series / array / list (same length as signal, > 0, finite). risk_pct = equity fraction lost at the stop.
    signal = pl.Series | np.ndarray | list (only its sign is used; null / NaN = 0). Returns Sized: position (pl.Series), leverage, exposure (pl.Series, = |position| x leverage), capped_frac (share of non-flat bars where
    risk_pct / stop_pct / max_leverage > 1, i.e. the risk is NOT reached because the cap binds).
    The equity loss at the stop equals risk_pct ONLY if the stop really fills at its level: gaps, slippage, fees, intrabar order and liquidation are not included, and this helper does not place the stop (pass sl_pct yourself to the engine)."""
    risk_pct = _pos_num(risk_pct, "risk_pct")
    max_leverage = _pos_num(max_leverage, "max_leverage")
    if isinstance(signal, pl.Expr) or isinstance(stop_pct, pl.Expr):
        raise ValueError("fixed_fractional takes Series / array / list / scalar (a pl.Expr is only accepted by vol_target)")
    if np.isscalar(signal) and not isinstance(signal, (str, bytes)):
        raise ValueError("signal must be a per-bar Series / array / list (a scalar has no length)")
    sig = _arr(signal, len(signal), "signal")
    n = len(sig)
    stop = _arr(stop_pct, n, "stop_pct")
    if not (np.isfinite(stop).all() and (stop > 0).all()):
        raise ValueError("stop_pct must be finite and > 0 (a fraction of price, e.g. 0.02)")
    sgn = np.where(np.isfinite(sig), np.sign(sig), 0.0)
    mag = risk_pct / stop / max_leverage
    pos = sgn * np.minimum(mag, 1.0)
    live = sgn != 0
    capped = float(np.mean(mag[live] > 1.0)) if live.any() else 0.0
    return Sized(position=pl.Series("position", pos.astype("float64")), leverage=max_leverage, exposure=pl.Series("exposure", np.abs(pos) * max_leverage), capped_frac=capped)


def kelly_fraction(returns, cap=0.5, shrink=0.5):
    """Continuous Kelly fraction f = mean / variance of per-period returns (ddof 1), times `shrink`, clipped to [0, cap]; 0 for a non-positive mean (or zero variance). Returns a float.
    f is the leverage / fraction of equity to hold, in the units of the input returns (simple per-period returns of one unit of exposure, e.g. `bt.returns`; a Backtest-like object is not unpacked: pass the Series).
    It is a statistic of an IN-SAMPLE series: mean and variance are estimated with error, so f is optimistic and overfit when the series came from a searched strategy. Use shrink < 1 and a cap, and read it
    with the ledger / `qb.verify` caveats (trial count, DSR, PBO). Full Kelly maximises long-run growth only if the estimates are true; it ignores fat tails, autocorrelation and costs not already in the returns."""
    cap = _pos_num(cap, "cap")
    if isinstance(shrink, bool) or not (np.isscalar(shrink) and np.isfinite(shrink) and 0 < shrink <= 1):
        raise ValueError(f"shrink must be in (0, 1] (got {shrink!r})")
    if isinstance(returns, pl.DataFrame) or isinstance(returns, str):
        raise ValueError("returns must be a Series / array / list of per-period returns")
    try:
        r = np.asarray(returns.to_numpy() if isinstance(returns, pl.Series) else returns, dtype="float64")
    except (TypeError, ValueError):
        raise ValueError("returns must be numeric (Series, ndarray or list)")
    if r.ndim != 1:
        raise ValueError(f"returns must be 1-D (got shape {r.shape})")
    r = r[np.isfinite(r)]
    if len(r) < 2:
        raise ValueError(f"need at least 2 finite returns (got {len(r)})")
    m, v = float(r.mean()), float(r.var(ddof=1))
    if not m > 0 or not v > 0:
        return 0.0
    return float(min(max(shrink * m / v, 0.0), cap))

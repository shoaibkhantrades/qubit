"""qb.check_lookahead: truncation test for USER signal code (the same idea that guards qb.ta, see tests/test_ta_stats.py).
A signal has no look-ahead when its value at row t depends on rows <= t only, so (1) removing the bars after a cut and
(2) replacing them with random noise must leave every value before the cut unchanged. Passing is evidence, not proof:
only the tested cuts are checked."""
import inspect, math

import numpy as np
import polars as pl

OHLCV = ("open", "high", "low", "close", "volume")
MAX_WORK = 50_000_000  # n * cuts rows evaluated at most
CAUSES = ("shift(-k) / negative shift, whole-sample mean/std/quantile/min/max (e.g. a z-score over the full series), rank over the full series, "
          "centered rolling window (center=True), backward fill (fill_null(strategy='backward') / bfill), or a kernel loop reading index i+1")

try:
    from .stats import Test
except ImportError:  # qb copied without stats: same shape (dict with attribute access)
    class Test(dict):
        __getattr__ = dict.__getitem__


def _is_kernel(fn) -> bool:  # numba dispatcher, or (QB_NOJIT) a plain f(o,h,l,c,v,ts,*params)
    if hasattr(fn, "py_func"):
        return True
    try:
        ps = [p for p in inspect.signature(fn).parameters.values() if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
    except (TypeError, ValueError):
        return False
    return len(ps) >= 6


def _arrays(df: pl.DataFrame) -> tuple:  # fresh float64 o,h,l,c,v + ts (int64 epoch ms, = kernel contract) so a kernel can never touch df
    miss = [c for c in OHLCV if c not in df.columns]
    if miss:
        raise ValueError(f"check_lookahead: a kernel needs columns {OHLCV} + ts; missing {miss}")
    a = [np.array(df[c].cast(pl.Float64).to_numpy(), dtype=np.float64) for c in OHLCV]
    ts = df["ts"]
    t = ts.dt.epoch("ms") if ts.dtype.is_temporal() else ts.cast(pl.Int64)
    return (*a, np.array(t.to_numpy(), dtype=np.int64))


def _col(x, what: str) -> np.ndarray:
    if isinstance(x, pl.Series):
        if not (x.dtype.is_numeric() or x.dtype == pl.Boolean):
            raise TypeError(f"check_lookahead: {what} column {x.name!r} is {x.dtype}, not numeric")
        return x.cast(pl.Float64).to_numpy().astype(np.float64)
    a = np.asarray(x)
    if a.dtype.kind in "biuf":
        return a.astype(np.float64)
    try:  # lists with None
        return np.array([np.nan if v is None else v for v in a.tolist()], dtype=np.float64)
    except (TypeError, ValueError):
        raise TypeError(f"check_lookahead: {what} returned non-numeric values (dtype {a.dtype})") from None


def _matrix(out, n: int, what: str) -> tuple[np.ndarray, list]:
    """Signal output -> (n, k) float64 matrix (null -> NaN, bool -> 0/1) + column names."""
    if isinstance(out, pl.LazyFrame):
        out = out.collect()
    if isinstance(out, pl.DataFrame):
        names, cols = out.columns, [out[c] for c in out.columns]
    elif isinstance(out, pl.Series):
        names, cols = [out.name], [out]
    elif isinstance(out, tuple) and out and all(np.ndim(c) == 1 for c in out):  # kernel returning several arrays
        names, cols = [f"out{i}" for i in range(len(out))], list(out)
    elif isinstance(out, (np.ndarray, list, tuple)):
        a = np.asarray(out, dtype=object) if isinstance(out, (list, tuple)) else out
        if a.ndim == 1:
            names, cols = ["signal"], [a]
        elif a.ndim == 2:
            names, cols = [f"out{i}" for i in range(a.shape[1])], [a[:, i] for i in range(a.shape[1])]
        else:
            raise ValueError(f"check_lookahead: {what} returned a {a.ndim}-d array; expected one value per row")
    else:
        raise TypeError(f"check_lookahead: {what} returned {type(out).__name__}; expected a Series, numpy array, list or DataFrame")
    if not cols:
        raise ValueError(f"check_lookahead: {what} returned no columns")
    for c in cols:
        if len(c) != n:
            raise ValueError(f"check_lookahead: {what} returned {len(c)} values for {n} rows (one value per row of df is required)")
    return np.column_stack([_col(c, what) for c in cols]), names


def _evaluator(fn, params):
    if isinstance(fn, pl.Expr) or (isinstance(fn, (list, tuple)) and fn and all(isinstance(e, pl.Expr) for e in fn)):
        return lambda d: d.select(fn)
    if not callable(fn):
        raise TypeError("check_lookahead: fn must be a callable(df), a polars Expr (or list of Exprs) or a @qb.kernel f(o,h,l,c,v,ts,*params)")
    if _is_kernel(fn):
        f = getattr(fn, "py_func", fn)  # plain Python: same code with or without numba / QB_NOJIT
        return lambda d: f(*_arrays(d), *params)
    if params:
        raise TypeError("check_lookahead: params are only passed to @qb.kernel functions; use a lambda for callable(df)")
    return fn


def _cuts(n_steps: int, warmup: int, cuts: int, rng) -> list[int]:  # stratified random over [warmup, n_steps-2], both ends always included
    lo, hi = warmup, n_steps - 2
    if hi <= lo:
        return [hi]
    e = np.linspace(lo + 1, hi, max(cuts - 2, 0) + 1).astype(int)
    return sorted({lo, hi, *(int(rng.integers(a, b)) for a, b in zip(e[:-1], e[1:]) if b > a)})


def _noise(df: pl.DataFrame, rng) -> dict:  # positive, roughly OHLC-consistent random bars on the df's price / volume scale
    n = df.height
    med = lambda c, d: float(np.nanmedian(x)) if c in df.columns and np.isfinite(x := df[c].cast(pl.Float64).to_numpy()).any() and np.nanmedian(x) > 0 else d
    p, v = med("close", 100.0), med("volume", 1000.0)
    o, c = p * np.exp(rng.normal(0, 0.3, n)), p * np.exp(rng.normal(0, 0.3, n))
    h, l = np.maximum(o, c) * (1 + 0.02 * np.abs(rng.normal(size=n))), np.minimum(o, c) / (1 + 0.02 * np.abs(rng.normal(size=n)))
    return {k: a for k, a in zip(OHLCV, (o, h, l, c, v * np.exp(rng.normal(0, 1, n)))) if k in df.columns}


def _with_noise(df: pl.DataFrame, noise: dict, future: np.ndarray) -> pl.DataFrame:
    cols = []
    for k, a in noise.items():
        s = df[k]
        x = np.where(future, a, s.cast(pl.Float64).to_numpy())
        cols.append(pl.Series(k, np.round(x) if s.dtype.is_integer() else x).cast(s.dtype))
    return df.with_columns(cols)


def check_lookahead(fn, df, cuts=12, warmup=None, seed=0, tol=1e-9, params=(), symbol_col=None) -> Test:
    """Detect look-ahead in a user signal: its value at row t must not change when bars after t are removed or replaced by noise.
    fn: callable(df) -> Series | numpy array | list | DataFrame (one value per row); a polars Expr or list of Exprs (df.select);
    or a @qb.kernel f(o,h,l,c,v,ts,*params) (called through .py_func with float64 arrays, ts = int64 epoch ms; extra args in `params`).
    `cuts` cut points (seeded, spread over [warmup, n-2], warmup default max(50, n//20)); at each cut m: (1) fn(df.head(m)) vs full[:m],
    (2) bars >= m replaced by random positive OHLCV noise, rows < m must not change. NaN == NaN, |diff| <= tol counts as equal.
    symbol_col: several symbols in one frame -> cut by time (rows with ts < cut timestamp), not by row. df is never modified.
    Returns a Test: ok, n_cuts, n_bad, first_bad_row, first_bad_ts, max_abs_diff (inf = NaN vs number), message. qb.show(r) shows it."""
    if isinstance(df, pl.LazyFrame):
        df = df.collect()
    if not isinstance(df, pl.DataFrame):
        raise TypeError(f"check_lookahead: df must be a polars DataFrame or LazyFrame, got {type(df).__name__}")
    if "ts" not in df.columns:
        raise ValueError("check_lookahead: df has no 'ts' column (bar timestamps are needed to place the cuts)")
    if symbol_col is not None and symbol_col not in df.columns:
        raise ValueError(f"check_lookahead: symbol_col {symbol_col!r} is not a column of df")
    n, ev, rng = df.height, _evaluator(fn, tuple(params)), np.random.default_rng(seed)
    times = df["ts"].unique().sort() if symbol_col else None
    steps = len(times) if symbol_col else n  # cut positions: rows, or distinct timestamps
    if steps < 3:
        raise ValueError(f"check_lookahead: need at least 3 {'timestamps' if symbol_col else 'rows'}, got {steps}")
    warmup = min(max(50, steps // 20) if warmup is None else int(warmup), steps - 2)
    note, want = "", int(cuts)
    if n * want > MAX_WORK:
        cuts = max(2, MAX_WORK // n)
        note = f" (cuts reduced from {want} to {cuts} to keep the work under {MAX_WORK // 1_000_000}M rows)"
    full, names = _matrix(ev(df), n, "fn(df)")
    noise, ts = _noise(df, rng), df["ts"]
    cps = _cuts(steps, warmup, int(cuts), rng)
    bad_cuts, first, worst, why = set(), None, 0.0, None
    with np.errstate(invalid="ignore"):
        for m in cps:
            keep = (ts < times[m]).to_numpy() if symbol_col else np.arange(n) < m
            ref = full[keep]
            for probe, d in (("removed", df.filter(keep) if symbol_col else df.head(m)), ("replaced with random noise", _with_noise(df, noise, ~keep))):
                got, nm = _matrix(ev(d), d.height, f"fn(df) at cut {m}")
                if probe != "removed":
                    got = got[keep]
                if got.shape != ref.shape:
                    raise ValueError(f"check_lookahead: fn returned {got.shape[1]} columns at cut {m} but {ref.shape[1]} on the full df")
                same = (got == ref) | (np.isnan(got) & np.isnan(ref)) | (np.abs(got - ref) <= tol)
                if same.all():
                    continue
                bad_cuts.add(m)
                diff = np.abs(got - ref)[~same]
                worst = max(worst, float(np.where(np.isnan(diff), np.inf, diff).max()))
                r_loc, c_loc = np.argwhere(~same)[0]
                row = int(np.flatnonzero(keep)[r_loc])
                if first is None or row < first:
                    first, why = row, (probe, m, names[c_loc])
    if first is None:
        msg = (f"no look-ahead found: the signal before each of {len(cps)} cut points stayed the same when later bars were removed or replaced "
               f"with random noise{note}. This is evidence, not proof: only these cuts were tested.")
        return Test(ok=True, n_cuts=len(cps), n_bad=0, first_bad_row=None, first_bad_ts=None, max_abs_diff=0.0, message=msg)
    probe, m, col = why
    at = f"timestamp {times[m]}" if symbol_col else f"row {m}"
    msg = (f"look-ahead: {'column ' + repr(col) + ' of the ' if len(names) > 1 else ''}signal at row {first} ({ts[first]}) changed when the bars from "
           f"{at} on were {probe}: it uses future data. Wrong at {len(bad_cuts)} of {len(cps)} cuts, max abs diff {worst:.6g}{note}. Usual causes: {CAUSES}.")
    return Test(ok=False, n_cuts=len(cps), n_bad=len(bad_cuts), first_bad_row=first, first_bad_ts=str(ts[first]),
                max_abs_diff=worst if math.isfinite(worst) else float("inf"), message=msg)

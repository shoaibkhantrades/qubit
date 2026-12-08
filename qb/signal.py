"""qb.signal: single-asset signal diagnostics (IC, IC decay, quantile spread, turnover and cost break-even). Pure analysis helpers: inputs are
never mutated, a LazyFrame is collected, bad input raises ValueError. Engine, sweep and qb.backtest are not touched. ONE asset, IN-SAMPLE.

Conventions
- `signal`: pl.Series / np.ndarray / list / pl.Expr (evaluated on `df`) = the value KNOWN AT THE CLOSE of each bar. `df`: price frame in time order with `close`
  (`ts` optional, must be sorted if present).
- Forward return of bar t, horizon h, lag L: close[t+L+h] / close[t+L] - 1 (simple). Default lag=1: a signal known at the close of bar t cannot be traded
  before the next bar. lag=0 is valid ONLY if you trade at that very close. The last L+h bars have no full window and are dropped (never filled).
- NaN / inf in the signal (or a non-finite return) are dropped pairwise and counted in `notes`.
- Overlapping forward returns (h > 1) are dependent: every t / p is Newey-West HAC (Bartlett, lag h-1, no small-sample correction; for h=1 the heteroskedasticity
  robust lag-0 variance) on the TIME grid (dropped rows contribute zero moments, so the lag structure survives gaps). The naive t is only `t_naive`.
- Buckets: lookback=None ranks over the FULL sample = look-ahead, analysis only (not a tradable rule, said in the notes). lookback=N ranks bar t among the
  previous N bars only (bar t excluded): causal, tradable.
Not: a cross-sectional IC, factor neutralisation, multiple-testing correction, out-of-sample proof or a verdict (that is qb.verify)."""
import math
import operator

import numpy as np
import polars as pl

from .stats import Test, _p

DEFAULT_HORIZONS = (1, 2, 4, 8, 16, 32, 64)
MIN_ROWS = 30
CLOSING = "Signal diagnostics are in-sample unless you split the data; run qb.verify on a strategy before trusting them."


class _Few(ValueError):
    """Too few usable rows (decay skips such horizons, everything else raises)."""


class Decay(pl.DataFrame):
    """DataFrame `horizon ic t p n` plus `.half_life` (first horizon after the peak with |ic| < half the max |ic|, else None) and `.notes` (list after a call)."""
    half_life = None
    notes: tuple = ()


# ---- validation / conversion ----
def _int(v, name, lo):
    try:
        i = operator.index(v)
    except TypeError:
        raise ValueError(f"{name} must be an integer, got {v!r}") from None
    if isinstance(v, bool) or i < lo:
        raise ValueError(f"{name} must be an integer >= {lo}, got {v!r}")
    return i


def _hl(horizon, lag):
    return _int(horizon, "horizon", 1), _int(lag, "lag", 0)


def _frame(df):
    if isinstance(df, pl.LazyFrame):
        df = df.collect()
    if not isinstance(df, pl.DataFrame):
        raise ValueError("df must be a polars DataFrame / LazyFrame with a `close` column")
    if "close" not in df.columns:
        raise ValueError("df needs a `close` column")
    if "ts" in df.columns and not df["ts"].is_sorted():
        raise ValueError("df must be sorted by `ts` (forward returns assume time order)")
    return df


def _num(s, what):
    if isinstance(s, pl.Series):
        if not (s.dtype.is_numeric() or s.dtype == pl.Boolean):
            raise ValueError(f"{what} must be numeric, got {s.dtype}")
        return s.cast(pl.Float64).to_numpy().astype("float64", copy=True)
    try:
        a = np.array(s, dtype="float64", copy=True)
    except (TypeError, ValueError):
        raise ValueError(f"{what} must be numeric") from None
    if a.ndim != 1:
        raise ValueError(f"{what} must be one-dimensional, got shape {a.shape}")
    return a


def _inputs(signal, df):
    """-> (signal array, close array, number of NaN/inf signal values). Copies; df and signal are never touched."""
    df = _frame(df)
    c = _num(df["close"], "close")
    if isinstance(signal, pl.Expr):
        signal = df.select(signal.alias("_signal")).to_series()
    x = _num(signal, "signal")
    if len(x) != len(c):
        raise ValueError(f"signal has {len(x)} values but df has {len(c)} rows")
    bad = int((~np.isfinite(x)).sum())
    if bad == len(x):
        raise ValueError("signal is all NaN / inf")
    return x, c, bad


def _pairs(x, c, h, lag):
    """-> (signal on the grid of bars that have a forward window, forward return, mask of finite pairs)."""
    n = len(c)
    m = n - lag - h
    if m <= 0:
        raise _Few(f"horizon {h} + lag {lag} leave no forward window in {n} bars")
    with np.errstate(all="ignore"):
        y = c[lag + h:] / c[lag:n - h] - 1
    xs = x[:m]
    ok = np.isfinite(xs) & np.isfinite(y)
    if ok.sum() < MIN_ROWS:
        raise _Few(f"fewer than {MIN_ROWS} usable rows ({int(ok.sum())}) for horizon {h}, lag {lag}")
    return xs, y, ok


def _notes(bad, h, lag):
    out = [f"{bad} signal value(s) NaN/inf dropped pairwise"] if bad else []
    out.append(f"last {lag + h} bar(s) dropped: no full forward window (never filled)")
    if lag == 0:
        out.append("lag=0: valid only if you trade at the close of the signal bar")
    out.append(f"{h}-bar forward returns overlap: t and p are Newey-West HAC (lag {h - 1}); the naive t (t_naive) overstates significance" if h > 1
               else "t and p are heteroskedasticity-robust (HAC lag 0)")
    return out


# ---- numerics ----
def _rank(a):
    """Average ranks 1..n (ties share the mean rank), O(n log n) and vectorised (same values as qb.stats.rankdata)."""
    o = np.argsort(a, kind="stable")
    s = a[o]
    new = np.r_[True, s[1:] != s[:-1]]
    st = np.flatnonzero(new)
    en = np.r_[st[1:], len(a)]
    r = np.empty(len(a))
    r[o] = ((st + en - 1) / 2 + 1)[np.cumsum(new) - 1]
    return r


def _hac(xv, yv, ok, L):
    """OLS slope of y on x (+ intercept) over the rows `ok` of a time grid, with Newey-West HAC t (Bartlett, lag L) and the classic t.
    Rows outside `ok` contribute zero score, so the lag structure of the grid survives dropped rows. -> (slope, t_hac, t_naive, n)."""
    x, y = xv[ok], yv[ok]
    n = len(x)
    xc, yc = x - x.mean(), y - y.mean()
    sxx = float(xc @ xc)
    if n < 3 or sxx <= 0:
        return np.nan, np.nan, np.nan, n
    b = float(xc @ yc) / sxx
    e = yc - b * xc
    u = np.zeros(len(xv))
    u[ok] = xc * e
    S = float(u @ u)
    for k in range(1, min(L, len(u) - 1) + 1):
        S += 2 * (1 - k / (L + 1)) * float(u[k:] @ u[:-k])
    se = math.sqrt(max(S, 0.0)) / sxx
    se0 = math.sqrt(max(float(e @ e) / (n - 2), 0.0) / sxx)
    return b, (b / se if se > 0 else np.nan), (b / se0 if se0 > 0 else np.nan), n


def _ic_core(x, c, h, lag, method):
    xs, y, ok = _pairs(x, c, h, lag)
    if method == "spearman":
        xv, yv = np.zeros(len(xs)), np.zeros(len(xs))
        xv[ok], yv[ok] = _rank(xs[ok]), _rank(y[ok])
    else:
        xv, yv = xs, y
    xk, yk = xv[ok], yv[ok]
    sx, sy = xk.std(), yk.std()
    r = float(np.corrcoef(xk, yk)[0, 1]) if sx > 0 and sy > 0 else np.nan
    _, t, t0, n = _hac(xv, yv, ok, h - 1)
    return {"ic": r, "t": float(t), "p": float(_p(t, n - 2, "two-sided")), "n": int(n), "t_naive": float(t0), "nw_lags": h - 1}


def _method(method):
    if method not in ("spearman", "pearson"):
        raise ValueError(f"method must be 'spearman' or 'pearson', got {method!r}")
    return method


# ---- public API ----
def ic(signal, df, horizon=1, lag=1, method="spearman") -> Test:
    """Information coefficient: correlation (Spearman rank, or `method="pearson"`) of the signal at the close of bar t with the forward return
    close[t+lag+horizon]/close[t+lag]-1. lag=1 (default) = traded at the next bar; lag=0 only if you trade at that very close.
    -> Test(ic, t, p, n, horizon, lag, method, nw_lags, t_naive, notes). t / p are Newey-West HAC (lag horizon-1; df n-2): with horizon > 1 the forward
    returns overlap, so never quote t_naive. One asset, in-sample: not a cross-sectional IC."""
    h, lag = _hl(horizon, lag)
    method = _method(method)
    x, c, bad = _inputs(signal, df)
    r = _ic_core(x, c, h, lag, method)
    return Test(test="ic", **r, horizon=h, lag=lag, method=method, notes=_notes(bad, h, lag))


def decay(signal, df, horizons=DEFAULT_HORIZONS, lag=1, method="spearman") -> Decay:
    """IC at several horizons -> polars DataFrame `horizon ic t p n` (t / p HAC with lag horizon-1) with `.half_life` = the first horizon AFTER the peak where
    |ic| falls below half of the max |ic| (None if it never does) and `.notes`. Horizons without >= 30 usable rows are skipped and said."""
    lag = _int(lag, "lag", 0)
    method = _method(method)
    try:
        hs = sorted({_int(h, "horizon", 1) for h in horizons})
    except TypeError:
        raise ValueError("horizons must be a sequence of integers") from None
    if not hs:
        raise ValueError("horizons is empty")
    x, c, bad = _inputs(signal, df)
    rows, skipped = [], []
    for h in hs:
        try:
            r = _ic_core(x, c, h, lag, method)
        except _Few:
            skipped.append(h)
            continue
        rows.append((h, r["ic"], r["t"], r["p"], r["n"]))
    if not rows:
        raise ValueError(f"fewer than {MIN_ROWS} usable rows for every horizon in {hs}")
    out = Decay(rows, schema={"horizon": pl.Int64, "ic": pl.Float64, "t": pl.Float64, "p": pl.Float64, "n": pl.Int64}, orient="row")
    a = np.abs(np.array([r[1] for r in rows]))
    hl = None
    if np.isfinite(a).any():
        pk = int(np.nanargmax(a))
        below = np.flatnonzero(a[pk + 1:] < a[pk] / 2)
        hl = rows[pk + 1 + int(below[0])][0] if len(below) else None
    notes = [f"{bad} signal value(s) NaN/inf dropped pairwise"] if bad else []
    notes.append(f"horizon h: forward return close[t+{lag}+h]/close[t+{lag}]-1; t and p are Newey-West HAC with lag h-1 (naive t is wrong for h > 1)")
    if lag == 0:
        notes.append("lag=0: valid only if you trade at the close of the signal bar")
    if skipped:
        notes.append(f"horizons {skipped} skipped: fewer than {MIN_ROWS} usable rows")
    notes.append(f"IC half-life: {hl}" if hl is not None else "IC half-life: none (|ic| never falls below half of its maximum after the peak)")
    out.half_life, out.notes = hl, notes
    return out


def _causal_pct(xs, N, minpast):
    """Rank of bar t among the previous N bars (bar t excluded), in [0, 1]; ties count half; NaN when fewer than `minpast` finite past values.
    Loops over the N window offsets (vectorised over bars): O(n N)."""
    m = len(xs)
    less, eq, cnt = (np.zeros(m, dtype="int32") for _ in range(3))
    for k in range(1, min(N, m - 1) + 1):
        a, b = xs[:m - k], xs[k:]
        less[k:] += a < b
        eq[k:] += a == b
        cnt[k:] += np.isfinite(a)
    with np.errstate(all="ignore"):
        pct = (less + 0.5 * eq) / cnt
    pct[(cnt < minpast) | ~np.isfinite(xs)] = np.nan
    return pct


def quantiles(signal, df, q=5, horizon=1, lag=1, lookback=None) -> Test:
    """Equal-frequency buckets of the signal (bucket 1 = lowest) and the forward return per bucket (bps).
    lookback=None: cut points from FULL-sample ranks = look-ahead, analysis only, NOT a tradable rule (said in the notes). lookback=N (>= 2q): the rank of bar t
    among the previous N bars only (bar t excluded, ties count half; bars with fewer than max(q, N//2) finite past values are dropped and counted) = causal.
    Ties share a bucket; fewer distinct values than q, or an empty bucket, reduce q (said in the notes).
    -> Test(table, spread_bps, spread_t, spread_t_naive, monotonic_rho, monotonic, q, q_requested, n, ..., notes); table = `bucket n mean_ret_bps std_bps hit_rate`.
    spread = top minus bottom bucket mean; spread_t is Newey-West HAC (lag horizon-1; spread_t_naive only for reference).
    monotonic_rho = Spearman of bucket index vs mean return, monotonic = rho >= 0.8 (a falling pattern, rho <= -0.8, is said in the notes)."""
    h, lag = _hl(horizon, lag)
    q = _int(q, "q", 2)
    if lookback is not None:
        lookback = _int(lookback, "lookback", 2 * q)
    x, c, bad = _inputs(signal, df)
    xs, y, ok = _pairs(x, c, h, lag)
    notes = _notes(bad, h, lag)
    if lookback is None:
        keep = ok
        pct = np.full(len(xs), np.nan)
        pct[ok] = (_rank(xs[ok]) - 0.5) / ok.sum()
        notes.append("lookback=None: bucket cut points use FULL-sample ranks (look-ahead): analysis only, NOT a tradable rule; use lookback=N for the causal version")
    else:
        pct = _causal_pct(xs, lookback, max(q, lookback // 2))
        keep = ok & np.isfinite(pct)
        notes.append(f"lookback={lookback}: bucket of bar t = its rank among the previous {lookback} bars only (causal, tradable); "
                     f"{int(ok.sum() - keep.sum())} early bar(s) without enough history dropped")
        if keep.sum() < MIN_ROWS:
            raise ValueError(f"fewer than {MIN_ROWS} usable rows ({int(keep.sum())}) after the lookback warm-up")
    idx = np.flatnonzero(keep)
    p, yk = pct[idx], y[idx]
    qe = min(q, len(np.unique(xs[idx])))
    if qe < 2:
        raise ValueError("signal is constant: cannot form buckets")
    while qe >= 2:
        b = np.minimum((p * qe).astype(int), qe - 1)
        cnt = np.bincount(b, minlength=qe)
        if (cnt > 0).all():
            break
        qe -= 1
    else:
        raise ValueError("cannot form two non-empty buckets")
    if qe < q:
        notes.append(f"q reduced from {q} to {qe}: fewer distinct signal values than buckets (ties share a bucket) or empty buckets")
    mean = np.bincount(b, yk, qe) / cnt
    dev = yk - mean[b]
    std = np.sqrt(np.bincount(b, dev * dev, qe) / np.maximum(cnt - 1, 1))
    hit = np.bincount(b, (yk > 0).astype(float), qe) / cnt
    table = pl.DataFrame({"bucket": np.arange(1, qe + 1), "n": cnt, "mean_ret_bps": mean * 1e4, "std_bps": std * 1e4, "hit_rate": hit})
    sel = (b == 0) | (b == qe - 1)
    ok2, xv = np.zeros(len(xs), dtype=bool), np.zeros(len(xs))
    ok2[idx[sel]] = True
    xv[idx[b == qe - 1]] = 1.0
    sp, st, st0, _ = _hac(xv, y, ok2, h - 1)
    rb, rm = _rank(np.arange(1.0, qe + 1)), _rank(mean)
    rho = float(np.corrcoef(rb, rm)[0, 1]) if rm.std() > 0 else np.nan
    if np.isfinite(rho) and rho <= -0.8:
        notes.append("falling pattern: higher signal buckets have LOWER forward returns (rho <= -0.8); not flagged monotonic (that is for a rising pattern)")
    return Test(test="quantiles", table=table, spread_bps=float(sp * 1e4) if np.isfinite(sp) else np.nan, spread_t=float(st), spread_t_naive=float(st0),
                spread_p=float(_p(st, cnt[0] + cnt[-1] - 2, "two-sided")), monotonic_rho=rho, monotonic=bool(np.isfinite(rho) and rho >= 0.8),
                q=int(qe), q_requested=q, n=int(len(idx)), horizon=h, lag=lag, lookback=lookback, nw_lags=h - 1, notes=notes)


def turnover(signal, df=None, horizon=1, lag=1) -> Test:
    """How fast the signal changes, and (with `df`) the cost at which its sign-edge is eaten.
    autocorr1 (lag-1 autocorrelation; a constant signal counts as 1.0), half_life = AR(1) half-life ln(.5)/ln(autocorr1) in bars (inf if autocorr1 >= 1, 0 if <= 0),
    mean_abs_rank_change (mean |change| of the full-sample rank-normalised signal in (0,1) per bar), flips_per_1000 (bars per 1000 where sign(signal) reverses
    + to - or - to +), unit_turnover (mean |change of sign(signal)| per bar: a reversal counts 2, entering from 0 counts 1).
    With df: edge_bps = mean(sign(signal) x forward return) / horizon x 1e4 (per bar) and breakeven_bps = |edge_bps| / unit_turnover = the one-way cost per unit
    traded at which the gross edge is eaten (inf if the position never changes).
    CRUDE: sign only (centre the signal first: a signal that is always positive, like RSI, is a constant long), in-sample means, the horizon edge spread evenly
    over its bars, no size-dependent slippage, no funding, ignores that costs and edge are correlated. A screen, not a backtest: use qb.backtest for costs."""
    h, lag = _hl(horizon, lag)
    if df is None:
        if isinstance(signal, pl.Expr):
            raise ValueError("a pl.Expr signal needs df")
        x = _num(signal, "signal")
        bad = int((~np.isfinite(x)).sum())
        if bad == len(x):
            raise ValueError("signal is all NaN / inf")
        c = None
    else:
        x, c, bad = _inputs(signal, df)
    fin = np.isfinite(x)
    if fin.sum() < MIN_ROWS:
        raise ValueError(f"fewer than {MIN_ROWS} usable rows ({int(fin.sum())})")
    notes = [f"{bad} signal value(s) NaN/inf: transitions touching them are skipped"] if bad else []
    pair = fin[1:] & fin[:-1]
    a, b = x[1:][pair], x[:-1][pair]
    if len(a) < 2:
        raise ValueError("no consecutive finite signal values")
    if a.std() > 0 and b.std() > 0:
        ac = float(np.corrcoef(a, b)[0, 1])
    elif a.std() == 0 and b.std() == 0:
        ac = 1.0
        notes.append("constant signal: autocorr1 set to 1.0")
    else:
        ac = np.nan
    half = np.inf if ac >= 1 else 0.0 if ac <= 0 else math.log(0.5) / math.log(ac) if np.isfinite(ac) else np.nan
    u = np.full(len(x), np.nan)
    u[fin] = (_rank(x[fin]) - 0.5) / fin.sum()
    s = np.sign(x)
    s0, s1 = s[1:][pair], s[:-1][pair]
    unit = float(np.abs(s0 - s1).mean())
    out = Test(test="turnover", autocorr1=ac, half_life=float(half), mean_abs_rank_change=float(np.abs(u[1:][pair] - u[:-1][pair]).mean()),
               flips_per_1000=float(1000 * (s0 * s1 < 0).mean()), unit_turnover=unit, n=int(fin.sum()), notes=notes)
    if (s[fin] == s[fin][0]).all():
        notes.append("signal never changes sign: sign(signal) is a constant long / short; centre it (e.g. rsi - 50) for a meaningful break-even")
    if c is not None:
        xs, y, ok = _pairs(x, c, h, lag)
        edge = float(np.mean(np.sign(xs[ok]) * y[ok]) / h * 1e4)
        be = abs(edge) / unit if unit > 0 else (np.inf if edge != 0 else np.nan)
        out.update(edge_bps=edge, breakeven_bps=float(be), horizon=h, lag=lag)
        notes.append("breakeven_bps = |edge_bps| / unit_turnover (one-way cost per unit traded); crude: sign only, in-sample, no funding, no size-dependent slippage")
    return out


def _f(v, fmt):
    return "n/a" if v is None or (isinstance(v, float) and not np.isfinite(v)) else format(v, fmt)


def report(signal, df, horizon=1, lag=1, q=5, lookback=None, show=True) -> dict:
    """Runs ic, decay (default horizons plus `horizon`), quantiles and turnover and, with show=True, qb.show-s a text card (headline: IC and HAC t, spread,
    decay half-life, break-even; notes; closing sentence) plus the decay and bucket tables and a turnover card in tab "Signal" (lazy import of qb).
    Returns {ic, decay, quantiles, turnover, text}. No verdict is produced (that is qb.verify's job); everything is in-sample."""
    h, lag = _hl(horizon, lag)
    r_ic = ic(signal, df, horizon=h, lag=lag)
    r_dec = decay(signal, df, horizons=sorted({*DEFAULT_HORIZONS, h}), lag=lag)
    r_q = quantiles(signal, df, q=q, horizon=h, lag=lag, lookback=lookback)
    r_t = turnover(signal, df, horizon=h, lag=lag)
    lead = (f"IC {_f(r_ic.ic, '+.4f')} (HAC t {_f(r_ic.t, '.2f')}, p {_f(r_ic.p, '.3g')}, n {r_ic.n}, horizon {h}, lag {lag}); "
            f"top-minus-bottom spread {_f(r_q.spread_bps, '+.1f')} bps over {r_q.q} buckets (HAC t {_f(r_q.spread_t, '.2f')}); "
            f"IC half-life {r_dec.half_life if r_dec.half_life is not None else 'none'} bars; "
            f"cost break-even {_f(r_t.breakeven_bps, '.1f')} bps one-way (crude).")
    notes = list(dict.fromkeys([*r_ic.notes, *(n for n in r_dec.notes if "skipped" in n), *r_q.notes, *r_t.notes]))
    text = "\n".join([lead, "", *(f"- {n}" for n in notes), "", CLOSING])
    if show:
        import qb
        qb.text(text, title="Signal diagnostics", tab="Signal")
        qb.table(pl.DataFrame(r_dec), title="IC decay", tab="Signal")
        qb.table(r_q.table, title=f"Buckets ({'full-sample ranks, analysis only' if lookback is None else f'causal, lookback {lookback}'})", tab="Signal")
        qb.show(r_t, title="Turnover", tab="Signal")
    return {"ic": r_ic, "decay": r_dec, "quantiles": r_q, "turnover": r_t, "text": text}

"""qb.signal: single-asset signal diagnostics (IC, IC decay, quantile spread, turnover and cost break-even). Pure analysis helpers:
nothing here touches the engine, the sweep or `qb.backtest`.
Conventions. `signal` = any aligned series of numbers known at the CLOSE of each bar (pl.Series, np.ndarray, list, or a pl.Expr evaluated
on `df`); `df` = price frame in time order with a `close` column (`ts` optional: if present it must be sorted). Forward return of bar t
with horizon h and lag L: close[t+L+h] / close[t+L] - 1 (simple). Default lag=1: a signal known at the close of bar t cannot be traded
before the next bar. lag=0 is valid ONLY if you really trade at that very close. Rows without a full forward window (the last L+h bars)
are dropped, never filled; NaN / inf in the signal (or in the returns) are dropped pairwise and counted in `notes`.
Overlapping forward returns (h > 1) make neighbouring observations dependent, so EVERY t / p here is Newey-West HAC (Bartlett weights,
lag h-1, no small-sample correction) on the time-aligned moments (dropped rows leave zeros, so the lag structure is kept); the naive t
is reported next to it as `t_naive` / `spread_t_naive` only to show the difference.
Bucket cut points: `lookback=None` = full-sample ranks (analysis only, NOT a tradable rule); `lookback=N` = rank of the value among the
previous N bars only (current bar excluded = no look-ahead; this is the tradable version, checked with `qb.check_lookahead`).
Not here: cross-sectional IC (one asset only), factor neutralisation, out-of-sample proof. These are in-sample descriptions of one
series: `qb.verify` is the judge of a strategy."""
import math

import numpy as np
import polars as pl

from . import stats as st
from .stats import Test

HORIZONS = (1, 2, 4, 8, 16, 32, 64)
MIN_N = 30
END = "Signal diagnostics are in-sample unless you split the data; run qb.verify on a strategy before trusting them."


# ---------------------------------------------------------------- inputs
def _int(v, name, lo):
    if isinstance(v, bool) or not isinstance(v, (int, np.integer)):
        raise ValueError(f"{name} must be an integer, got {v!r}")
    if v < lo:
        raise ValueError(f"{name} must be >= {lo}, got {v}")
    return int(v)


def _frame(df) -> pl.DataFrame:
    if isinstance(df, pl.LazyFrame):
        df = df.collect()
    if not isinstance(df, pl.DataFrame):
        raise ValueError("df must be a polars DataFrame or LazyFrame")
    if "close" not in df.columns:
        raise ValueError("df needs a 'close' column")
    if not df["close"].dtype.is_numeric():
        raise ValueError("df['close'] must be numeric")
    if "ts" in df.columns and df["ts"].null_count() == 0 and not df["ts"].is_sorted():
        raise ValueError("df must be sorted by ts (ascending)")
    return df


def _close(df) -> np.ndarray:
    c = df["close"].cast(pl.Float64).fill_null(np.nan).to_numpy()
    f = np.isfinite(c)
    if not f.any():
        raise ValueError("close has no finite values")
    if (c[f] <= 0).any():
        raise ValueError("close must be > 0")
    return c


def _sig(signal, df=None) -> np.ndarray:
    """signal -> new float64 array (never a view of the input). Expr needs df; length must match df when df is given."""
    if isinstance(signal, pl.Expr):
        if df is None:
            raise ValueError("a pl.Expr signal needs df to be evaluated on")
        signal = df.select(signal.alias("signal")).to_series()
    if isinstance(signal, pl.Series):
        if not (signal.dtype.is_numeric() or signal.dtype == pl.Boolean):
            raise ValueError(f"signal must be numeric, got {signal.dtype}")
        a = signal.cast(pl.Float64).fill_null(np.nan).to_numpy().copy()
    else:
        try:
            a = np.asarray(signal)
            if a.dtype.kind == "O":
                a = a.astype("float64")
        except (TypeError, ValueError):
            raise ValueError("signal must be numeric") from None
        if a.dtype.kind not in "biuf":
            raise ValueError(f"signal must be numeric, got dtype {a.dtype}")
        a = a.astype("float64")  # copy
    if a.ndim != 1:
        raise ValueError(f"signal must be 1-D, got shape {a.shape}")
    if df is not None and len(a) != len(df):
        raise ValueError(f"signal has {len(a)} values but df has {len(df)} rows")
    if not np.isfinite(a).any():
        raise ValueError("signal has no finite values (all NaN/inf)")
    return a


def _inputs(signal, df):
    df = _frame(df)
    return _sig(signal, df), _close(df)


def _fwd(c, h, L) -> np.ndarray:
    """Forward return of bar t (t < n-L-h): c[t+L+h] / c[t+L] - 1. The last L+h bars have none and are dropped."""
    n = len(c)
    if n - L - h < MIN_N:
        raise ValueError(f"fewer than {MIN_N} usable rows: {n} bars with horizon {h} and lag {L} leave {max(n - L - h, 0)}")
    with np.errstate(all="ignore"):
        return c[L + h:] / c[L:n - h] - 1


def _rank(a) -> np.ndarray:
    return pl.Series(a).rank("average").to_numpy()


def _lrv(z, L) -> float:
    """Bartlett long-run variance of the sum of z: g0 + 2 sum_{l<=L} (1 - l/(L+1)) g_l (python loop over lags, not bars)."""
    L = min(int(L), len(z) - 1)
    v = float(z @ z)
    for k in range(1, L + 1):
        v += 2 * (1 - k / (L + 1)) * float(z[k:] @ z[:-k])
    return v


def _fp(p) -> str:
    return "n/a" if not np.isfinite(p) else "<0.001" if p < 1e-3 else f"{p:.3f}"


_HAC_ALL = "t and p are Newey-West HAC with lag horizon-1 (overlapping forward returns); the naive t would overstate"


def _conv(L) -> list:
    n = [f"forward return of bar t = close[t+{L}+h] / close[t+{L}] - 1 (simple); the signal is known at the close of bar t"]
    if L == 0:
        n.append("lag=0: valid only if you can trade at the close of the signal bar itself; with the usual next-bar fill use lag=1")
    return n


def _hac_note(h) -> str:
    return (f"t and p are Newey-West HAC (Bartlett, lag {h - 1}): forward returns overlap by {h - 1} bars, the naive t would overstate" if h > 1
            else "horizon 1: returns do not overlap; t uses the heteroskedasticity-robust (HAC lag 0) variance")


def _drops(s, f, L, h) -> list:
    m = len(f)
    out = [f"{L + h} last bar(s) dropped: no full forward window"] if L + h else []
    bad = int((~np.isfinite(s[:m])).sum())
    if bad:
        out.append(f"{bad} NaN/inf signal value(s) dropped (pairwise)")
    badf = int((np.isfinite(s[:m]) & ~np.isfinite(f)).sum())
    if badf:
        out.append(f"{badf} bar(s) dropped: forward return not finite (missing close)")
    return out


# ---------------------------------------------------------------- ic
def _ic(s, c, h, L, method) -> Test:
    f = _fwd(c, h, L)
    m = len(f)
    s = s[:m]
    ok = np.isfinite(s) & np.isfinite(f)
    k = int(ok.sum())
    if k < MIN_N:
        raise ValueError(f"fewer than {MIN_N} usable rows after dropping non-finite values ({k})")
    x, y = s[ok], f[ok]
    if method == "spearman":
        x, y = _rank(x), _rank(y)
    x, y = x - x.mean(), y - y.mean()
    sxx, syy, sxy = float(x @ x), float(y @ y), float(x @ y)
    notes = _conv(L) + [_hac_note(h)]
    notes += _drops(s, f, L, h)
    if sxx <= 0 or syy <= 0:
        notes.append("signal (or returns) constant over the usable rows: IC undefined")
        r = t = t0 = np.nan
    else:
        r = sxy / math.sqrt(sxx * syy)
        b = sxy / sxx
        z = np.zeros(m)
        z[ok] = x * (y - b * x)  # moment x_t * e_t on the time grid, zero where a row was dropped
        se = math.sqrt(max(_lrv(z, h - 1), 0.0)) / sxx
        t = b / se if se > 0 else np.nan
        t0 = r * math.sqrt((k - 2) / max(1 - r * r, 1e-300))
    return Test(test="signal_ic", ic=float(r), t=float(t), p=float(st._p(t, k - 2, "two-sided")), n=k, horizon=h, lag=L, method=method,
                nw_lags=h - 1, t_naive=float(t0), notes=notes)


def _method(method):
    if method not in ("spearman", "pearson"):
        raise ValueError(f"method must be 'spearman' or 'pearson', got {method!r}")
    return method


def ic(signal, df, horizon=1, lag=1, method="spearman") -> Test:
    """Information coefficient of `signal` (known at the close of bar t) vs the forward return close[t+lag+horizon]/close[t+lag]-1:
    Spearman rank correlation (or `method="pearson"`). Test(ic, t, p, n, horizon, lag, method, nw_lags, t_naive, notes).
    t / p are Newey-West HAC with lag horizon-1 (overlapping returns); `t_naive` is the plain correlation t, shown only for contrast.
    lag=1 (default) = the signal is traded at the next bar; lag=0 is valid only if you trade at that close. The last lag+horizon bars
    are dropped, NaN/inf are dropped pairwise (counted in `notes`). Single asset, in-sample: not a cross-sectional IC."""
    h, L = _int(horizon, "horizon", 1), _int(lag, "lag", 0)
    s, c = _inputs(signal, df)
    return _ic(s, c, h, L, _method(method))


# ---------------------------------------------------------------- decay
class Decay(pl.DataFrame):
    """polars DataFrame (horizon, ic, t, p, n) with `.half_life` and `.notes`; `.table` = the plain DataFrame."""
    @property
    def table(self) -> pl.DataFrame:
        return pl.DataFrame(self.to_dict())


def _half_life(hs, ic):
    """First horizon AFTER the one with the largest |ic| where |ic| < half of that maximum; None if there is none."""
    a = np.abs(np.asarray(ic, dtype="float64"))
    if not np.isfinite(a).any():
        return None
    k = int(np.nanargmax(a))
    i = np.flatnonzero(a[k + 1:] < a[k] / 2)
    return int(hs[k + 1 + i[0]]) if len(i) else None


def _decay(s, c, hs, L, method):
    rows, skipped, err = [], [], None
    for h in hs:
        try:
            rows.append(_ic(s, c, h, L, method))
        except ValueError as e:
            skipped.append(h)
            err = e
    if not rows:
        raise err
    hl = _half_life([r.horizon for r in rows], [r.ic for r in rows])
    notes = _conv(L) + [_HAC_ALL]
    notes += [f"half_life = {hl} bars (first horizon after the peak where |IC| < half of the max |IC|)" if hl else "half_life = None (|IC| never falls below half of its maximum over these horizons)"]
    if skipped:
        notes.append(f"horizons {skipped} skipped: too few usable rows")
    notes += [x for x in _drops(s, _fwd(c, rows[0].horizon, L), L, rows[0].horizon) if "NaN" in x]
    d = Decay({"horizon": [r.horizon for r in rows], "ic": [r.ic for r in rows], "t": [r.t for r in rows], "p": [r.p for r in rows], "n": [r.n for r in rows]})
    d.half_life, d.notes = hl, notes
    return d


def decay(signal, df, horizons=HORIZONS, lag=1, method="spearman") -> Decay:
    """IC at several horizons: polars DataFrame horizon, ic, t (HAC lag h-1), p, n, plus `.half_life` (first horizon after the peak where
    |ic| < half of the max |ic|, else None) and `.notes`. Horizons with too few usable rows are skipped (said in the notes).
    Same conventions as `ic` (lag=1 default; single asset, in-sample)."""
    L, method = _int(lag, "lag", 0), _method(method)
    hs = sorted({_int(h, "horizon", 1) for h in horizons})
    if not hs:
        raise ValueError("horizons is empty")
    s, c = _inputs(signal, df)
    return _decay(s, c, hs, L, method)


# ---------------------------------------------------------------- quantiles
def _roll_pct(s, W, minv) -> np.ndarray:
    """Share of the PREVIOUS W values <= s_t (ties count half; the current bar excluded), NaN when fewer than minv finite values or s_t not finite."""
    n = len(s)
    cs = np.r_[0, np.cumsum(np.isfinite(s))]
    t = np.arange(n)
    valid = cs[t] - cs[np.maximum(t - W, 0)]
    win = np.lib.stride_tricks.sliding_window_view(np.r_[np.full(W, np.nan), s], W)[:n]  # row t = s[t-W:t]
    out, B = np.full(n, np.nan), max(1, 4_000_000 // W)
    for i in range(0, n, B):  # chunks of rows, not bars: memory B x W
        w, x = win[i:i + B], s[i:i + B, None]
        out[i:i + B] = ((w < x).sum(1) + 0.5 * (w == x).sum(1)) / np.maximum(valid[i:i + B], 1)
    out[(valid < minv) | ~np.isfinite(s)] = np.nan
    return out


def _bucket_idx(s, q, lookback) -> np.ndarray:
    """Bucket 0..q-1 per bar, -1 where undefined. lookback None: full-sample rank (ties share the lowest rank = the same bucket); else the
    rank among the previous `lookback` bars only (causal; needs >= max(q, lookback//2) finite past values)."""
    out, fin = np.full(len(s), -1, dtype="int64"), np.isfinite(s)
    if lookback is None:
        out[fin] = np.minimum(np.floor((pl.Series(s[fin]).rank("min").to_numpy() - 1) * q / fin.sum()), q - 1)
    else:
        p = _roll_pct(s, lookback, max(q, lookback // 2))
        g = np.isfinite(p)
        out[g] = np.minimum(np.floor(p[g] * q), q - 1)
    return out


def quantiles(signal, df, q=5, horizon=1, lag=1, lookback=None) -> Test:
    """Equal-frequency buckets of the signal and the mean forward return per bucket (forward return as in `ic`).
    Test(table, spread_bps, spread_t, spread_t_naive, spread_p, monotonic_rho, monotonic, q, n, horizon, lag, lookback, nw_lags, notes).
    `table` columns: bucket (1 = lowest signal), n, mean_ret_bps, std_bps, hit_rate (share of returns > 0). `spread_bps` = top minus bottom
    bucket; `spread_t` is HAC (lag horizon-1, on the time grid), `spread_t_naive` the Welch t. `monotonic_rho` = Spearman of bucket index vs
    mean return, `monotonic` = rho >= 0.8 (a falling pattern shows rho <= -0.8: the signal works inverted).
    lookback=None: cut points from FULL-sample ranks = analysis only, NOT tradable. lookback=N (>= 2q): rank among the previous N bars
    only (current bar excluded) = causal. Ties share a bucket (sizes can differ); fewer distinct values than q (or empty buckets) reduce q, said in `notes`."""
    q, h, L = _int(q, "q", 2), _int(horizon, "horizon", 1), _int(lag, "lag", 0)
    if lookback is not None:
        lookback = _int(lookback, "lookback", 2 * q)
    s, c = _inputs(signal, df)
    f = _fwd(c, h, L)
    m = len(f)
    s = s[:m]
    ok = np.isfinite(s) & np.isfinite(f)
    if ok.sum() < MIN_N:
        raise ValueError(f"fewer than {MIN_N} usable rows after dropping non-finite values ({int(ok.sum())})")
    notes = _conv(L) + [_hac_note(h)] + _drops(s, f, L, h)
    nu = len(np.unique(s[ok]))
    if nu < 2:
        raise ValueError("signal has fewer than 2 distinct values")
    if nu < q:
        notes.append(f"only {nu} distinct signal values: q reduced from {q} to {nu}")
        q = nu
    b = _bucket_idx(np.where(ok, s, np.nan) if lookback is None else s, q, lookback)
    use = (b >= 0) & np.isfinite(f)
    if lookback is None:
        notes.append("bucket cut points use FULL-sample ranks (look-ahead): analysis only, not a tradable rule; pass lookback=N for causal ranks")
    else:
        notes.append(f"bucket cut points from the previous {lookback} bars only (current bar excluded, no look-ahead = tradable); "
                     f"{int((ok & ~use).sum())} bar(s) dropped for lack of {max(q, lookback // 2)} past values")
    if use.sum() < MIN_N:
        raise ValueError(f"fewer than {MIN_N} usable rows with a bucket ({int(use.sum())})")
    u, di = np.unique(b[use], return_inverse=True)
    k, fu = len(u), f[use]
    if k < 2:
        raise ValueError("fewer than 2 non-empty buckets")
    if k < q:
        notes.append(f"{q - k} empty bucket(s) dropped (ties): {k} buckets")
    n_b = np.bincount(di, minlength=k)
    mean = np.bincount(di, fu, minlength=k) / n_b
    dev = fu - mean[di]
    ss = np.bincount(di, dev * dev, minlength=k)
    std = np.sqrt(ss / np.maximum(n_b - 1, 1))
    hit = np.bincount(di, (fu > 0).astype(float), minlength=k) / n_b
    table = pl.DataFrame({"bucket": np.arange(1, k + 1), "n": n_b, "mean_ret_bps": mean * 1e4, "std_bps": std * 1e4, "hit_rate": hit})
    nt, nb = int(n_b[-1]), int(n_b[0])
    d = float(mean[-1] - mean[0])
    a = np.where(di == k - 1, 1 / nt, np.where(di == 0, -1 / nb, 0.0))
    z = np.zeros(m)
    z[np.flatnonzero(use)] = a * dev
    se = math.sqrt(max(_lrv(z, h - 1), 0.0))
    t = d / se if se > 0 else np.nan
    se0 = math.sqrt(ss[-1] / max(nt - 1, 1) / nt + ss[0] / max(nb - 1, 1) / nb)
    t0 = d / se0 if se0 > 0 else np.nan
    rk = st.rankdata(mean)
    rho = float(np.corrcoef(np.arange(k), rk)[0, 1]) if rk.std() > 0 else np.nan
    if np.isfinite(rho) and rho <= -0.8:
        notes.append("falling pattern (rho <= -0.8): monotonic is False but the signal works inverted")
    return Test(test="signal_quantiles", q=k, spread_bps=d * 1e4, spread_t=float(t), spread_t_naive=float(t0),
                spread_p=float(st._p(t, nt + nb - 2, "two-sided")), monotonic_rho=rho, monotonic=bool(rho >= 0.8), n=int(use.sum()),
                horizon=h, lag=L, lookback=lookback, nw_lags=h - 1, table=table, notes=notes)


# ---------------------------------------------------------------- turnover
def turnover(signal, df=None, horizon=1, lag=1) -> Test:
    """How fast the signal changes and what that costs. Test(autocorr1, half_life, mean_abs_rank_change, flips_per_1000, unit_turnover, n,
    edge_bps, breakeven_bps, notes). Over consecutive finite bars: `autocorr1` = lag-1 autocorrelation; `half_life` (bars) = ln(0.5)/ln(autocorr1)
    (AR(1) shape; 0 when autocorr1 <= 0, inf when the signal never changes); `mean_abs_rank_change` = mean |change| of the rank-normalised
    signal (full-sample ranks in (0,1)) per bar; `flips_per_1000` = changes of sign(signal) per 1000 bars; `unit_turnover` = mean |change of
    sign(signal)| per bar (a reversal counts 2, an entry or exit 1).
    With df: `edge_bps` = mean(sign(signal) x forward return) / horizon x 1e4 (gross bps per bar; flat bars count 0), and
    breakeven_bps = |edge_bps| / unit_turnover = the one-way cost in bps per unit of position traded at which the gross edge is eaten
    (None when the signal never changes). CRUDE: sign only (no sizing), in-sample means, the horizon edge spread evenly over its bars,
    no slippage growth with size, funding or holding rules; a rough size of the cost hurdle, not a cost model. Use `qb.backtest` for costs."""
    h, L = _int(horizon, "horizon", 1), _int(lag, "lag", 0)
    c = None
    if df is not None:
        s, c = _inputs(signal, df)
    else:
        s = _sig(signal)
    fin = np.isfinite(s)
    pair = fin[1:] & fin[:-1]
    npair = int(pair.sum())
    if npair < MIN_N - 1:
        raise ValueError(f"fewer than {MIN_N} usable rows: {npair + 1} (NaN/inf break the consecutive pairs)")
    cur, prev = s[1:][pair], s[:-1][pair]
    notes = []
    if cur.std() > 0 and prev.std() > 0:
        ac = float(np.corrcoef(cur, prev)[0, 1])
        hl = math.inf if ac >= 1 - 1e-12 else 0.0 if ac <= 0 else math.log(0.5) / math.log(ac)
    else:
        ac, hl = np.nan, math.inf
        notes.append("signal constant over the usable bars: autocorr1 undefined, no changes")
    u = np.full(len(s), np.nan)
    u[fin] = (_rank(s[fin]) - 0.5) / fin.sum()
    rc = float(np.abs(u[1:] - u[:-1])[pair].mean())
    sg = np.sign(s)
    dsg = np.abs(sg[1:] - sg[:-1])[pair]
    out = dict(autocorr1=ac, half_life=float(hl), mean_abs_rank_change=rc, flips_per_1000=float((dsg > 0).mean() * 1000), unit_turnover=float(dsg.mean()),
               n=npair + 1, horizon=h, lag=L, edge_bps=None, breakeven_bps=None)
    if c is not None:
        f = _fwd(c, h, L)
        ss = s[:len(f)]
        ok = np.isfinite(ss) & np.isfinite(f)
        if ok.sum() < MIN_N:
            raise ValueError(f"fewer than {MIN_N} usable rows after dropping non-finite values ({int(ok.sum())})")
        edge = float(np.mean(np.sign(ss[ok]) * f[ok])) / h * 1e4
        out["edge_bps"] = edge
        out["breakeven_bps"] = abs(edge) / out["unit_turnover"] if out["unit_turnover"] > 0 else None
        notes += _conv(L) + ["breakeven_bps = |edge_bps| / unit_turnover: one-way cost (bps per unit of position traded) at which the gross edge is eaten; "
                             "crude (sign only, in-sample means, horizon edge spread evenly over its bars, no size-dependent slippage, no funding)"]
        if out["breakeven_bps"] is None:
            notes.append("the signal never changes sign: no turnover, costs never bind")
        if edge < 0:
            notes.append("edge_bps < 0: sign(signal) loses before costs (the inverted position earns |edge_bps|); breakeven_bps is for that inverted position")
    return Test(test="signal_turnover", notes=notes, **out)


# ---------------------------------------------------------------- report
def _x(v, f="{:.2f}", none="n/a"):
    return none if v is None or (isinstance(v, float) and not np.isfinite(v)) else f.format(v)


def report(signal, df, horizon=1, lag=1, q=5, lookback=None, show=True) -> dict:
    """Run `ic`, `decay` (default horizons plus `horizon`), `quantiles` and `turnover` and (show=True) qb.show a text card with the headline
    sentence and the tables in tab "Signal". Returns {"ic", "decay", "quantiles", "turnover", "text"}. No verdict word: that is `qb.verify`'s job.
    Conventions and the HAC rule: see the module docstring (lag=1 default, lookback=None = full-sample bucket ranks, analysis only)."""
    h, L = _int(horizon, "horizon", 1), _int(lag, "lag", 0)
    df = _frame(df)
    s = _sig(signal, df)  # an Expr is evaluated once
    hs = sorted(set(HORIZONS) | {h})
    parts = {"ic": ic(s, df, h, L), "decay": decay(s, df, hs, L), "quantiles": quantiles(s, df, q, h, L, lookback), "turnover": turnover(s, df, h, L)}
    i, d, qs, tv = parts["ic"], parts["decay"], parts["quantiles"], parts["turnover"]
    head = (f"{i.method.capitalize()} IC {_x(i.ic, '{:+.4f}')} at horizon {h} bar(s), lag {L} (HAC t = {_x(i.t)}, p = {_fp(i.p)}, n = {i.n:,}); "
            f"top-minus-bottom of {qs.q} buckets {_x(qs.spread_bps, '{:+.1f}')} bps per {h} bar(s) (HAC t = {_x(qs.spread_t)}, "
            f"{'causal ranks, lookback ' + str(qs.lookback) if qs.lookback else 'full-sample ranks, not tradable'}); "
            f"IC half-life {str(d.half_life) + ' bars' if d.half_life else 'none within the horizons tested'}; "
            f"break-even one-way cost {_x(tv.breakeven_bps, '{:.1f} bps')} (crude: sign signal, gross edge / turnover).")
    notes = [n for n in dict.fromkeys(n for p in parts.values() for n in p.notes) if n != _HAC_ALL or h == 1]
    text = head + "\n\nNotes:\n" + "\n".join(f"- {n}" for n in notes) + "\n\n" + END
    parts["text"] = text
    if show:
        import qb  # lazy: qb.show is the result protocol
        qb.show(text, title="Signal diagnostics", tab="Signal", id="signal_card")
        qb.show(d.table, title="IC decay", tab="Signal", id="signal_decay")
        qb.show(qs.table, title=f"Forward return by signal bucket (horizon {h})", tab="Signal", id="signal_quantiles")
        qb.show({k: (round(v, 6) if isinstance(v, float) else v) for k, v in tv.items()
                 if k != "test" and np.isscalar(v) and not (isinstance(v, float) and not math.isfinite(v))}, title="Turnover", tab="Signal", id="signal_turnover")
    return parts

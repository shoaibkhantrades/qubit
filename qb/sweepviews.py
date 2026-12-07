"""Views of a qb.sweep result (registry: `@view(..., result="sweep")`). Big sweeps are sampled or aggregated before anything reaches the browser
(a 1M-variant sweep draws the same few thousand points); equity views need stored daily returns and say why when they are missing."""
from datetime import datetime, timezone

import numpy as np

from . import charts as ch
from .engine import METRICS
from .result import view

DEN = 200_000  # scatter -> 2-D density above this many variants


def _v(sw, cols=None):
    """Collected variants table (only the columns asked for)."""
    t = sw.table
    return (t.select(cols) if cols else t).collect()


def _score(sw, m=None):
    from .sweep import LOWER
    m = m or sw.meta["metric"]
    return m, (-1.0 if m in LOWER else 1.0)


def _axis(x, nb=40):
    """Axis values -> (bin index per row, tick labels): distinct values when <= 60, else `nb` equal-width bins."""
    u = np.unique(x[np.isfinite(x)])
    if len(u) <= 60:
        return np.searchsorted(u, x), [f"{a:g}" for a in u]
    e = np.linspace(u[0], u[-1], nb + 1)
    return np.clip(np.searchsorted(e, x, side="right") - 1, 0, nb - 1), [f"{(a + b) / 2:.4g}" for a, b in zip(e[:-1], e[1:])]


def importance(sw, m=None) -> dict:
    """Main-effect variance explained per parameter: share of the metric's variance carried by the group means over that parameter's values/bins (0..1)."""
    m = m or sw.meta["metric"]
    d = _v(sw, [*sw.params, m])
    y = d[m].cast(float).to_numpy()
    ok = np.isfinite(y)
    out = {}
    for p in sw.params:
        i, lab = _axis(d[p].cast(float).to_numpy())
        k = ok & (i < len(lab))
        cnt = np.bincount(i[k], minlength=len(lab))
        mu = np.bincount(i[k], y[k], len(lab)) / np.maximum(cnt, 1)
        tot = y[k].var() * k.sum()
        out[p] = float((cnt * (mu - y[k].mean()) ** 2).sum() / tot) if tot > 0 else 0.0
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))


@view("overview", tab="Overview", result="sweep", title="Sweep overview")
def _(sw):
    m, M = sw.meta, sw.meta["metric"]
    d = _v(sw, list(dict.fromkeys([M, "total_return", "sharpe"])))
    x = d[M].drop_nulls().to_numpy()
    x = x[np.isfinite(x)]
    f = lambda a: f"{a:.3f}" if len(x) else "-"
    dt = m["data"]
    day = lambda t: datetime.fromtimestamp(t / 1000, timezone.utc).strftime("%Y-%m-%d")
    rng = f"{dt.get('symbol', '')} {day(dt['first_ts'])} .. {day(dt['last_ts'])} ({dt['rows']:,} bars)".strip()
    return {"Variants": f"{m['variants']:,}", "Runtime": f"{m['runtime_s']:,.1f} s", "Variants / s": f"{m['variants_per_s']:,.0f}", f"Best {M}": f(x.min() if M in ("vol", "turnover") and len(x) else (x.max() if len(x) else 0)),
            "Median": f(np.median(x) if len(x) else 0), "P90": f(np.percentile(x, 90) if len(x) else 0),
            "% positive": f"{d['total_return'].gt(0).mean() * 100:.1f}%", "% Sharpe > 1": f"{d['sharpe'].gt(1).mean() * 100:.1f}%", "Data": rng,
            "Returns stored": f"{m['returns_stored']:,} ({m['returns_policy']})", "Setup": f"{m['kernel']} | delay={m['delay']} | cost={m['bps']:g} bp | lev={m['lev']:g} | {m['sizing']} | engine v{m['engine_version']}"}


@view("best_params", tab="Overview", result="sweep", title="Best variant", needs={"variants": 1})
def _(sw):
    try:
        b = sw.best()
    except ValueError as e:
        return str(e)
    out = {**{k: f"{b[k]:g}" for k in sw.params}, **{k: f"{b[k]:.4g}" for k in ("sharpe", "total_return", "cagr", "max_dd", "n_trades", "win_rate") if b.get(k) is not None}, "id": str(b["id"])}
    if (b.get("n_trades") or 0) < 30:  # the best Sharpe of many variants often comes from a handful of trades
        out["Warning"] = {"value": f"only {b['n_trades']:.0f} trades: noise. sw.top(min_trades=30) ranks variants with enough trades", "color": "amber"}
    liq, lev = sw.meta.get("liquidation"), sw.meta.get("lev", 1)
    if liq:
        out["Liquidation"] = f"isolated margin, mmr {liq['mmr'] * 100:g}%, fee {liq['fee_bps']:g} bps"
    elif lev > 1:
        out["Liquidation"] = {"value": f"leverage {lev:g}, no liquidation model", "color": "amber"}
    return out


@view("landscape", tab="Landscape", result="sweep", title="Sharpe vs max drawdown", needs={"variants": 2}, height=380)
def _(sw):
    d = _v(sw, ["sharpe", "max_dd", "n_trades"]).drop_nulls()
    if d.height > DEN:
        return ch.spec("density_2d", d, x="max_dd", y="sharpe", title=f"{d.height:,} variants (density)")
    return ch.spec("scatter", d, x="max_dd", y="sharpe", color="n_trades", title=f"{d.height:,} variants (colour = trades)")


@view("metric_hist", tab="Landscape", result="sweep", title="Metric distribution", needs={"variants": 2}, height=300)
def _(sw):
    m = sw.meta["metric"]
    x = _v(sw, [m])[m].drop_nulls().to_numpy()
    return ch.histogram(x[np.isfinite(x)], bins=60, xtitle=m, title=f"{m} over all variants")


@view("importance", tab="Landscape", result="sweep", title="Parameter importance", needs={"params": 1}, height=300)
def _(sw):
    imp = importance(sw)
    return ch.bar(list(imp), list(imp.values()), name="variance explained", fmt=".0%", title=f"Main-effect share of {sw.meta['metric']} variance"), {}


def _pair(sw, k):
    """Heatmap of the k-th most important parameter pair: best metric over all the other parameters."""
    m, sg = _score(sw)
    imp = list(importance(sw))
    a, b = [(imp[i], imp[j]) for i in range(len(imp)) for j in range(i + 1, len(imp))][k]
    d = _v(sw, [a, b, m])
    y = d[m].cast(float).to_numpy()
    (ia, la), (ib, lb) = _axis(d[a].cast(float).to_numpy()), _axis(d[b].cast(float).to_numpy())
    ok = np.isfinite(y)
    z = np.full((len(lb), len(la)), -np.inf if sg > 0 else np.inf)
    (np.maximum if sg > 0 else np.minimum).at(z, (ib[ok], ia[ok]), y[ok])
    z[~np.isfinite(z)] = np.nan
    return ch.heatmap(z, la, lb, xtitle=a, ytitle=b, title=f"best {m} over the other parameters: {a} x {b}", zmid=0 if m in ("sharpe", "total_return", "cagr", "calmar", "sortino") else None), {"height": 420}


for _k in range(3):  # the 3 most important pairs, one card each
    view(f"heatmap_{_k + 1}", tab="Landscape", result="sweep", title=f"Parameter heatmap {_k + 1}", needs={"params": 2 if _k == 0 else 3})(lambda sw, k=_k: _pair(sw, k))


@view("parallel", tab="Landscape", result="sweep", title="Parallel coordinates", needs={"params": 2}, height=420)
def _(sw):
    m = sw.meta["metric"]
    d = _v(sw, [*sw.params[:11], m]).drop_nulls()
    top = d.sort(m, descending=_score(sw)[1] > 0).head(2500)
    rest = d.sample(min(2500, d.height), seed=0)
    return ch.spec("parallel_coordinates", top.vstack(rest).unique(maintain_order=True), cols=[*sw.params[:11], m], color=m, title=f"top 2,500 + random 2,500 of {d.height:,} variants")


@view("top50", tab="Top", result="sweep", title="Top 50 variants", needs={"variants": 1})
def _(sw):
    return sw.top(50).drop("row", "stored"), {"formats": {"total_return": {"percent": 1}, "cagr": {"percent": 1}, "max_dd": {"percent": 1}, "vol": {"percent": 1}, "win_rate": {"percent": 1}, "exposure": {"percent": 1}}}


@view("variants", tab="Top", result="sweep", title="All variants", needs={"variants": 1})
def _(sw):
    return sw.table.drop("row", "stored"), {"sort": "-" + sw.meta["metric"]} if _score(sw)[1] > 0 else {"sort": sw.meta["metric"]}


def _equity(sw, rows):
    R = np.asarray(sw.returns[rows], float)
    return np.cumprod(1 + R, axis=1) if sw.meta["sizing"] != "fixed" else 1 + np.cumsum(R, axis=1)


def _dates(sw):
    return (np.arange(sw.returns.shape[1]) + sw.meta["day0"]).astype("datetime64[D]")


def _stored_by_rank(sw, k):
    """Row indices (in returns.npy) of the stored variants, best first by the sweep metric."""
    import polars as pl
    m, sg = _score(sw)
    t = sw.table.filter(pl.col("row") >= 0).select(["row", m]).collect().drop_nulls()
    return t.sort(m, descending=sg > 0)["row"].head(k).to_numpy()


@view("equity_fan", tab="Top", result="sweep", title="Equity of the top variants (fan)", needs={"returns_stored": 3}, height=380)
def _(sw):
    import polars as pl
    E = _equity(sw, np.sort(_stored_by_rank(sw, 50)))
    q = np.percentile(E, [5, 25, 50, 75, 95], axis=0)
    return ch.spec("fan_chart", pl.DataFrame({"date": _dates(sw), **{f"p{p}": q[i] for i, p in enumerate((5, 25, 50, 75, 95))}}), x="date", y=["p5", "p25", "p50", "p75", "p95"], title="Top-50 stored variants: equity percentiles")


@view("best_vs_median", tab="Top", result="sweep", title="Best vs median equity", needs={"returns_stored": 2}, height=360)
def _(sw):
    best = _stored_by_rank(sw, 1)
    E = _equity(sw, np.sort(best))
    med = np.median(_equity(sw, np.arange(min(sw.returns.shape[0], 2000))), axis=0)
    return ch.line(_dates(sw), {"best variant": E[0], "median of stored variants": med}, fmt=".2f", title="Equity (start = 1)"), {}

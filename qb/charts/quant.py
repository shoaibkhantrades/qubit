"""P8c Tier B quant charts (Plotly): performance (drawdown, monthly_returns, event_fan), classifier evaluation (roc_curve, pr_curve, calibration,
confusion_matrix, lift_curve), regression / estimates (residuals, forest, error_bar, tornado) and market structure (depth_chart, volume_profile,
heikin_ashi, horizon, rolling_stat). numpy/polars only, summaries computed here (a million rows stay a few KB). The pure helpers (dd_curve
month_table fan_stats rank_counts calib_bins confusion gains ols_resid ...) are what tests/test_charts_q.py checks by hand."""
import numpy as np

from . import GL, L, SCATTER_MAX, _pl, agg, arr, chart, clean, demo, fin, heatmap
from .comp import _tree
from .dist import GROUPS, groups, kde

CAP = 2000  # curve points sent to the browser (ROC/PR/lift are exact up to this many distinct thresholds)


def _rng(seed=0):
    return np.random.default_rng(seed)


def _pt(v):
    """One axis value as a JSON-safe scalar (datetime64 -> ISO string)."""
    return str(v) if isinstance(v, np.datetime64) else float(v)


def _thin(n, cap=CAP):
    """Indices of at most `cap` points out of n, always keeping the first and the last."""
    return np.arange(n) if n <= cap else np.unique(np.linspace(0, n - 1, cap).astype(int))


def _xy(df, r, xk="x", yk="y"):
    d = clean(df, [r[xk], r[yk]]).sort(r[xk])
    return arr(d[r[xk]]), d[r[yk]].cast(_pl().Float64).to_numpy()


# ------------------------------- drawdown -------------------------------
def dd_curve(v, kind="equity"):
    """Underwater curve: equity / running peak - 1 (kind='returns' compounds 1 + r first, starting at 1). Always <= 0, 0 at every new high."""
    v = np.asarray(v, float)
    if kind == "returns":
        if (v <= -1).any():
            raise ValueError("drawdown: a return <= -100% makes the equity curve non-positive")
        v = np.cumprod(1 + v)
    if (v <= 0).any():
        raise ValueError("drawdown: equity must be > 0 (use kind='returns' for returns)")
    return v / np.maximum.accumulate(v) - 1


def _s_dd():
    r = _rng(10).standard_t(4, 500) * 0.012 + 0.0006
    return _pl().DataFrame({"ts": np.datetime64("2023-01-01", "ms") + np.arange(500) * np.timedelta64(86_400_000, "ms"), "equity": np.cumprod(1 + r)}), dict(x="ts", y="equity")


@chart("drawdown", "time", "x:time|num y:num", opts=("kind",), tier="B", sample=_s_dd)
def drawdown(df, r, o):
    """Underwater curve: how far the equity is below its running peak (kind=equity default | returns); the deepest point is marked."""
    x, y = _xy(df, r)
    dd = dd_curve(y, o.get("kind", "equity"))
    i = int(dd.argmin())
    note = [{"x": _pt(x[i]), "y": float(dd[i]), "text": f"max {dd[i]:.1%}", "showarrow": True, "arrowhead": 2, "ay": 28, "ax": 0}] if dd[i] < 0 else []
    return {"data": [{"type": "scattergl" if len(x) > GL else "scatter", "mode": "lines", "name": "drawdown", "x": x, "y": dd, "fill": "tozeroy", "fillcolor": "@loss/30", "line": {"color": "@loss", "width": 1.5},
                      "hovertemplate": "%{x}<br>%{y:.2%}<extra></extra>"}], "layout": L(r, o, y="drawdown", annotations=note, showlegend=False, yaxis={"tickformat": ".0%"})}


# ------------------------------- monthly_returns -------------------------------
def month_table(ts, ret):
    """ts (datetime64), simple returns -> (years, M[year, 12] compounded monthly return, NaN where no data, year[ ] compounded return)."""
    ts, ret = np.asarray(ts).astype("datetime64[ms]"), np.asarray(ret, float)
    if (ret <= -1).any():
        raise ValueError("monthly_returns: a return <= -100% cannot be compounded")
    m = ts.astype("datetime64[M]")
    um, inv = np.unique(m, return_inverse=True)
    lr = np.bincount(inv, weights=np.log1p(ret))
    yr, mo = um.astype("datetime64[Y]").astype(int) + 1970, um.astype(int) % 12
    years = np.unique(yr)
    M = np.full((len(years), 12), np.nan)
    M[np.searchsorted(years, yr), mo] = np.expm1(lr)
    return years, M, np.array([np.expm1(lr[yr == y].sum()) for y in years])


def _s_mr():
    r = _rng(11).normal(0.0008, 0.011, 900)
    return _pl().DataFrame({"ts": np.datetime64("2022-03-01", "ms") + np.arange(900) * np.timedelta64(86_400_000, "ms"), "ret": r}), dict(x="ts", y="ret")


@chart("monthly_returns", "time", "x:time y:num", opts=("kind",), tier="B", sample=_s_mr)
def monthly_returns(df, r, o):
    """Year x month table of compounded returns with the year total in the last column (y = returns, or kind=equity for an equity curve)."""
    x, y = _xy(df, r)
    if o.get("kind", "returns") == "equity":
        if (y <= 0).any() or len(y) < 2:
            raise ValueError("monthly_returns: equity must be > 0 with at least 2 rows")
        x, y = x[1:], y[1:] / y[:-1] - 1
    years, M, tot = month_table(x, y)
    z = np.c_[M, tot]
    txt = [["" if np.isnan(v) else f"{v * 100:+.1f}" for v in row] for row in z]
    sp = heatmap(z, ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec", "Year"], [str(v) for v in years], text=txt, fmt=".2%", title=None)
    sp["data"][0]["xgap"] = sp["data"][0]["ygap"] = 1
    sp["data"][0]["colorbar"] = {"tickformat": ".0%"}
    return sp


# ------------------------------- event_fan -------------------------------
def fan_stats(t, y, qs=(0.1, 0.25, 0.5, 0.75, 0.9)):
    """Per distinct t across events -> (ts, mean, {q: quantile (linear)}, n events per t)."""
    t, y = np.asarray(t, float), np.asarray(y, float)
    ts, inv = np.unique(t, return_inverse=True)
    mean = np.bincount(inv, weights=y) / np.bincount(inv)
    o = np.argsort(inv, kind="stable")
    parts = np.split(y[o], np.cumsum(np.bincount(inv))[:-1])
    return ts, mean, {q: np.array([np.quantile(p, q) for p in parts]) for q in qs}, np.array([len(p) for p in parts])


def _s_ef():
    rg, ev = _rng(12), 60
    t = np.arange(-10, 21)
    p = np.cumsum(rg.normal(0.0, 0.01, (ev, len(t))), axis=1) + np.where(t >= 0, 0.002 * (t + 1), 0)
    p -= p[:, [10]]
    return _pl().DataFrame({"event": np.repeat(np.arange(ev), len(t)), "t": np.tile(t, ev), "y": p.ravel()}), dict(t="t", y="y", event="event")


@chart("event_fan", "time", "t:num y:num event:cat|num", opts=("paths", "seed"), tier="B", sample=_s_ef)
def event_fan(df, r, o):
    """Event-study fan: one path per event (t = bars from the event, y = outcome), mean and median, 25-75% and 10-90% bands over events; paths=N thin paths drawn (default 30, seeded)."""
    d = clean(df, [r["t"], r["y"], r["event"]])
    ts, mean, q, n = fan_stats(d[r["t"]].to_numpy(), d[r["y"]].cast(_pl().Float64).to_numpy())
    tr = []
    ids = d[r["event"]].unique().sort().to_list()
    for e in _rng(int(o.get("seed", 0))).permutation(len(ids))[: int(o.get("paths", 30))]:
        s = d.filter(_pl().col(r["event"]) == ids[e]).sort(r["t"])
        tr.append({"type": "scatter", "mode": "lines", "x": s[r["t"]].to_numpy(), "y": s[r["y"]].to_numpy(), "line": {"color": "@dim/25", "width": 0.8}, "showlegend": False, "hoverinfo": "skip"})
    for lo, hi, a in ((0.1, 0.9, 15), (0.25, 0.75, 28)):
        tr += [{"type": "scatter", "mode": "lines", "x": ts, "y": q[lo], "line": {"width": 0}, "showlegend": False, "hoverinfo": "skip"},
               {"type": "scatter", "mode": "lines", "x": ts, "y": q[hi], "line": {"width": 0}, "fill": "tonexty", "fillcolor": f"@accent/{a}", "name": f"{lo:.0%}-{hi:.0%} of events"}]
    tr += [{"type": "scatter", "mode": "lines", "x": ts, "y": q[0.5], "name": "median", "line": {"color": "@violet", "width": 1.5, "dash": "dot"}},
           {"type": "scatter", "mode": "lines", "x": ts, "y": mean, "name": f"mean (n={int(n.max())} events)", "line": {"color": "@amber", "width": 2.5}, "customdata": n, "hovertemplate": "t=%{x}<br>%{y:.4g}<br>n=%{customdata}<extra>mean</extra>"}]
    return {"data": tr, "layout": L(r, o, x="t (bars from event)", y=r["y"], shapes=[{"type": "line", "xref": "x", "yref": "paper", "x0": 0, "x1": 0, "y0": 0, "y1": 1, "line": {"color": "@dim", "dash": "dot", "width": 1}}])}


# ------------------------------- classifier evaluation -------------------------------
def rank_counts(score, y):
    """Scores high -> low, ties merged: (distinct thresholds, cumulative true positives, false positives at each, P, N). y is boolean."""
    s, y = np.asarray(score, float), np.asarray(y, bool)
    o = np.argsort(-s, kind="stable")
    s, y = s[o], y[o]
    k = np.r_[np.nonzero(np.diff(s))[0], len(s) - 1]
    tp = np.cumsum(y)[k]
    return s[k], tp, (k + 1) - tp, int(y.sum()), int((~y).sum())


def roc_points(score, y):
    """(fpr, tpr, thresholds, AUC): starts at (0, 0); AUC = trapezoid area = P(score of a random positive > random negative) + half the ties."""
    thr, tp, fp, P, N = rank_counts(score, y)
    fpr, tpr = np.r_[0, fp / N], np.r_[0, tp / P]
    return fpr, tpr, np.r_[np.nan, thr], float(np.trapezoid(tpr, fpr))


def pr_points(score, y):
    """(recall, precision, thresholds, AP): AP = sum (R_k - R_k-1) * P_k, the step definition (no interpolation); points at distinct thresholds."""
    thr, tp, fp, P, _ = rank_counts(score, y)
    rec, prec = tp / P, tp / (tp + fp)
    return rec, prec, thr, float(np.sum(np.diff(np.r_[0, rec]) * prec))


def _sy(df, r, o):
    """score, boolean y for the positive class (pos=<label>, default the largest of exactly two labels)."""
    d = clean(df, [r["score"], r["label"]])
    lv = sorted(d[r["label"]].unique().to_list())
    if len(lv) < 2:
        raise ValueError("needs both classes (positives and negatives) in the label column")
    pos = o.get("pos", lv[-1] if len(lv) == 2 else None)
    if pos is None or str(pos) not in [str(v) for v in lv]:
        raise ValueError(f"{r['label']!r} has labels {lv}: pass pos=<the positive label>" if len(lv) > 2 or pos is None else f"pos={pos!r} is not one of {lv}")
    y = (d[r["label"]].cast(_pl().Utf8) == str(pos)).to_numpy()
    if y.all() or not y.any():
        raise ValueError("needs both classes (positives and negatives) in the label column")
    return d[r["score"]].cast(_pl().Float64).to_numpy(), y, pos


def _s_cls(seed=13, n=1500):
    rg = _rng(seed)
    y = rg.random(n) < 0.3
    s = 1 / (1 + np.exp(-(rg.normal(-0.9, 1.1, n) + 1.4 * y)))
    return _pl().DataFrame({"score": s, "won": np.where(y, "win", "loss")}), dict(score="score", label="won", pos="win")


@chart("roc_curve", "relationship", "score:num label:cat", opts=("pos",), tier="B", sample=_s_cls)
def roc_curve(df, r, o):
    """ROC curve with AUC: true-positive rate vs false-positive rate over every distinct score threshold; label = two classes (pos=<label> picks the positive, default the larger label)."""
    s, y, pos = _sy(df, r, o)
    f, t, th, auc = roc_points(s, y)
    i = _thin(len(f))
    return {"data": [{"type": "scatter", "mode": "lines", "name": f"ROC (AUC {auc:.3f})", "x": f[i], "y": t[i], "customdata": th[i], "line": {"color": "@accent", "width": 2}, "fill": "tozeroy", "fillcolor": "@accent/12",
                      "hovertemplate": "FPR %{x:.3f}<br>TPR %{y:.3f}<br>score >= %{customdata:.4g}<extra></extra>"},
                     {"type": "scatter", "mode": "lines", "name": "chance", "x": [0, 1], "y": [0, 1], "line": {"color": "@dim", "dash": "dot", "width": 1}, "hoverinfo": "skip"}],
            "layout": L(r, o, x="false positive rate", y=f"true positive rate (positive = {pos})", xaxis={"range": [0, 1]}, yaxis={"range": [0, 1.02], "scaleanchor": "x"}, showlegend=True)}


@chart("pr_curve", "relationship", "score:num label:cat", opts=("pos",), tier="B", sample=_s_cls)
def pr_curve(df, r, o):
    """Precision-recall curve with average precision (step definition, no interpolation) and the base-rate line; better than ROC when positives are rare."""
    s, y, pos = _sy(df, r, o)
    rec, prec, th, ap = pr_points(s, y)
    i = _thin(len(rec))
    return {"data": [{"type": "scatter", "mode": "lines", "name": f"PR (AP {ap:.3f})", "x": np.r_[0, rec[i]], "y": np.r_[prec[0], prec[i]], "line": {"color": "@accent", "width": 2, "shape": "vh"}, "customdata": np.r_[th[0], th[i]],
                      "hovertemplate": "recall %{x:.3f}<br>precision %{y:.3f}<br>score >= %{customdata:.4g}<extra></extra>"},
                     {"type": "scatter", "mode": "lines", "name": f"base rate {y.mean():.3f}", "x": [0, 1], "y": [y.mean()] * 2, "line": {"color": "@dim", "dash": "dot", "width": 1}, "hoverinfo": "skip"}],
            "layout": L(r, o, x="recall", y=f"precision (positive = {pos})", xaxis={"range": [0, 1]}, yaxis={"range": [0, 1.02]}, showlegend=True)}


def calib_bins(s, y, bins=10, strategy="uniform"):
    """(mean predicted, observed rate, count) per non-empty bin; uniform = equal-width on [0, 1], quantile = equal counts."""
    s, y = np.asarray(s, float), np.asarray(y, float)
    e = np.linspace(0, 1, bins + 1) if strategy == "uniform" else np.quantile(s, np.linspace(0, 1, bins + 1))
    b = np.clip(np.searchsorted(e, s, side="right") - 1, 0, bins - 1)
    n = np.bincount(b, minlength=bins)
    k = n > 0
    return (np.bincount(b, s, bins)[k] / n[k], np.bincount(b, y, bins)[k] / n[k], n[k])


@chart("calibration", "relationship", "score:num label:cat", opts=("pos", "strategy"), tier="B", sample=_s_cls)
def calibration(df, r, o):
    """Reliability diagram: observed positive rate vs mean predicted probability per bin (bins=10, strategy=uniform|quantile); Brier score and expected calibration error in the legend. Scores must be probabilities in [0, 1]."""
    s, y, pos = _sy(df, r, o)
    if s.min() < 0 or s.max() > 1:
        raise ValueError("calibration: scores must be probabilities in [0, 1]")
    st, nb = o.get("strategy", "uniform"), int(o.get("bins", 10))
    if st not in ("uniform", "quantile"):
        raise ValueError("calibration: strategy must be uniform or quantile")
    p, f, n = calib_bins(s, y, nb, st)
    brier, ece = float(np.mean((s - y) ** 2)), float(np.sum(n / n.sum() * np.abs(f - p)))
    return {"data": [{"type": "bar", "name": "count", "x": p, "y": n, "yaxis": "y2", "marker": {"color": "@dim/25"}, "width": 0.8 / nb, "hovertemplate": "n=%{y}<extra></extra>"},
                     {"type": "scatter", "mode": "lines", "name": "perfect", "x": [0, 1], "y": [0, 1], "line": {"color": "@dim", "dash": "dot", "width": 1}, "hoverinfo": "skip"},
                     {"type": "scatter", "mode": "lines+markers", "name": f"observed (Brier {brier:.3f}, ECE {ece:.3f})", "x": p, "y": f, "customdata": n, "line": {"color": "@accent", "width": 2}, "marker": {"size": 7, "color": "@accent"},
                      "hovertemplate": "predicted %{x:.3f}<br>observed %{y:.3f}<br>n=%{customdata}<extra></extra>"}],
            "layout": L(r, o, x="mean predicted probability", y=f"observed rate (positive = {pos})", xaxis={"range": [0, 1]}, yaxis={"range": [0, 1.02]},
                         yaxis2={"overlaying": "y", "side": "right", "showgrid": False, "range": [0, 6 * int(n.max())], "showticklabels": False}, showlegend=True)}


def _order(vals):
    try:
        return sorted(vals, key=float)
    except ValueError:
        return sorted(vals)


def confusion(actual, pred):
    """(labels, M[actual, predicted] counts) over the union of the labels (numeric labels sorted as numbers)."""
    a, p = [str(v) for v in actual], [str(v) for v in pred]
    lab = _order(set(a) | set(p))
    ix = {v: i for i, v in enumerate(lab)}
    M = np.zeros((len(lab), len(lab)), int)
    np.add.at(M, ([ix[v] for v in a], [ix[v] for v in p]), 1)
    return lab, M


def _s_cm():
    rg = _rng(14)
    a = rg.choice(["down", "flat", "up"], 600, p=[0.3, 0.4, 0.3])
    p = np.where(rg.random(600) < 0.55, a, rg.choice(["down", "flat", "up"], 600))
    return _pl().DataFrame({"actual": a, "pred": p}), dict(actual="actual", pred="pred")


@chart("confusion_matrix", "relationship", "actual:cat pred:cat", tier="B", sample=_s_cm)
def confusion_matrix(df, r, o):
    """Counts of actual (rows) vs predicted (columns) class with the accuracy in the axis title; normalize=percent shows each row as % of its actual class (recall on the diagonal)."""
    d = clean(df, [r["actual"], r["pred"]])
    lab, M = confusion(d[r["actual"]].to_list(), d[r["pred"]].to_list())
    if not M.sum():
        raise ValueError("confusion_matrix: no rows")
    pct = o.get("normalize") == "percent"
    Z = 100 * M / np.maximum(M.sum(1, keepdims=True), 1) if pct else M
    txt = [[f"{M[i, j]}<br>{Z[i, j]:.0f}%" if pct else str(M[i, j]) for j in range(len(lab))] for i in range(len(lab))]
    sp = heatmap(Z, lab, lab, text=txt, zmid=None, fmt=".3g", xtitle=f"predicted (accuracy {np.trace(M) / M.sum():.1%}, n={int(M.sum())})", ytitle="actual")
    sp["data"][0]["xgap"] = sp["data"][0]["ygap"] = 2
    return sp


def gains(score, y):
    """(share of the population taken, share of positives captured) when acting on the highest scores first, ties merged; starts at (0, 0)."""
    _, tp, fp, P, N = rank_counts(score, y)
    return np.r_[0, (tp + fp) / (P + N)], np.r_[0, tp / P]


@chart("lift_curve", "relationship", "score:num label:cat", opts=("pos", "kind"), tier="B", sample=_s_cls)
def lift_curve(df, r, o):
    """Cumulative gains (kind=gains, default) or lift (kind=lift = gains / share taken): how many positives the top x% of scores capture versus picking at random."""
    s, y, pos = _sy(df, r, o)
    x, g = gains(s, y)
    i = _thin(len(x))
    x, g = x[i], g[i]
    k = o.get("kind", "gains")
    if k not in ("gains", "lift"):
        raise ValueError("lift_curve: kind must be gains or lift")
    base = {"type": "scatter", "mode": "lines", "line": {"color": "@dim", "dash": "dot", "width": 1}, "hoverinfo": "skip"}
    if k == "gains":
        pf = y.mean()
        tr = [{**base, "name": "random", "x": [0, 1], "y": [0, 1]}, {**base, "name": "perfect", "x": [0, pf, 1], "y": [0, 1, 1], "line": {"color": "@amber", "dash": "dot", "width": 1}},
              {"type": "scatter", "mode": "lines", "name": "model", "x": x, "y": g, "line": {"color": "@accent", "width": 2}, "hovertemplate": "top %{x:.1%} of rows<br>captures %{y:.1%} of positives<extra></extra>"}]
        return {"data": tr, "layout": L(r, o, x="share of rows taken (highest score first)", y=f"share of positives captured ({pos})", xaxis={"range": [0, 1], "tickformat": ".0%"}, yaxis={"range": [0, 1.02], "tickformat": ".0%"}, showlegend=True)}
    m = x > 0
    return {"data": [{**base, "name": "random", "x": [0, 1], "y": [1, 1]}, {"type": "scatter", "mode": "lines", "name": "model", "x": x[m], "y": g[m] / x[m], "line": {"color": "@accent", "width": 2}, "hovertemplate": "top %{x:.1%}<br>lift %{y:.2f}x<extra></extra>"}],
            "layout": L(r, o, x="share of rows taken (highest score first)", y="lift (x random)", xaxis={"range": [0, 1], "tickformat": ".0%"}, showlegend=True)}


# ------------------------------- residuals -------------------------------
def ols_resid(x, y):
    """Simple OLS y = a + b x -> (slope, intercept, fitted, residuals)."""
    x, y = np.asarray(x, float), np.asarray(y, float)
    sxx = ((x - x.mean()) ** 2).sum()
    if sxx == 0:
        raise ValueError("residuals: x is constant")
    b = ((x - x.mean()) * (y - y.mean())).sum() / sxx
    a = y.mean() - b * x.mean()
    return b, a, a + b * x, y - (a + b * x)


def _s_res():
    rg = _rng(15)
    x = rg.uniform(0, 10, 400)
    return _pl().DataFrame({"x": x, "y": 1 + 0.5 * x + 0.04 * x ** 2 + rg.normal(0, 0.4, 400)}), dict(x="x", y="y")


@chart("residuals", "relationship", "x:num y:num", tier="B", sample=_s_res)
def residuals(df, r, o):
    """OLS residuals of y on x against the fitted values, with +-2 sd lines and the mean residual per fitted-value decile (a curve there = non-linearity); > 200k points are sampled (badge `sampled`)."""
    d = clean(df, [r["x"], r["y"]])
    b, a, f, e = ols_resid(d[r["x"]].to_numpy(), d[r["y"]].to_numpy())
    n, sd = len(e), float(e.std(ddof=2)) if len(e) > 2 else float(e.std())
    k = np.arange(n) if n <= SCATTER_MAX else np.unique(np.linspace(0, n - 1, SCATTER_MAX).astype(int))
    q = np.clip(np.searchsorted(np.quantile(f, np.linspace(0, 1, 11)[1:-1]), f, side="right"), 0, 9)
    cnt = np.bincount(q, minlength=10)
    ok = cnt > 0
    xs = [float(f.min()), float(f.max())]
    sp = {"data": [{"type": "scattergl" if len(k) > GL else "scatter", "mode": "markers", "name": f"residual (y = {a:.3g} + {b:.3g} x)", "x": f[k], "y": e[k], "marker": {"size": 5, "color": "@accent/55"}, "hovertemplate": "fitted %{x:.4g}<br>residual %{y:.4g}<extra></extra>"},
                     {"type": "scatter", "mode": "lines+markers", "name": "mean per decile", "x": (np.bincount(q, f, 10)[ok] / cnt[ok]), "y": (np.bincount(q, e, 10)[ok] / cnt[ok]), "line": {"color": "@amber", "width": 2}, "marker": {"size": 6}},
                     *[{"type": "scatter", "mode": "lines", "name": nm, "x": xs, "y": [v, v], "line": {"color": "@dim", "dash": ds, "width": 1}, "hoverinfo": "skip", "showlegend": nm == "+-2 sd"} for nm, v, ds in (("zero", 0, "solid"), ("+-2 sd", 2 * sd, "dot"), ("-2 sd", -2 * sd, "dot"))]],
          "layout": L(r, o, x="fitted", y="residual", showlegend=True)}
    if len(k) < n:
        sp["sampled"] = [n, len(k)]
    return sp


# ------------------------------- forest -------------------------------
def _s_forest():
    rg = _rng(16)
    est = rg.normal(0.04, 0.05, 9).round(3)
    se = rg.uniform(0.01, 0.04, 9)
    return _pl().DataFrame({"study": [f"Strategy {c}" for c in "ABCDEFGHI"], "est": est, "lo": (est - 1.96 * se).round(3), "hi": (est + 1.96 * se).round(3), "n": rg.integers(40, 400, 9)}), dict(y="study", est="est", lo="lo", hi="hi", weight="n")


@chart("forest", "comparison", "y:cat est:num lo:num hi:num weight:num?", opts=("ref",), tier="B", sample=_s_forest)
def forest(df, r, o):
    """Forest plot: one estimate with its interval (lo..hi) per row, reference line at ref (default 0; 1 for ratios, then log=True); optional weight sets the marker area; sort=value orders by estimate; rows whose interval misses ref are amber."""
    d = clean(df, [r["y"], r["est"], r["lo"], r["hi"]] + ([r["weight"]] if r.get("weight") else []))
    est, lo, hi = (d[r[k]].cast(_pl().Float64).to_numpy() for k in ("est", "lo", "hi"))
    if ((lo > est) | (est > hi)).any():
        raise ValueError("forest: every row needs lo <= est <= hi")
    lb, ref = d[r["y"]].cast(_pl().Utf8).to_list(), float(o.get("ref", 0))
    ix = np.argsort(est, kind="stable") if o.get("sort") in ("value", "-value") else np.arange(len(est))
    ix = ix[::-1] if o.get("sort") == "-value" else ix
    sz = np.full(len(est), 9.0)
    if r.get("weight"):
        w = d[r["weight"]].cast(_pl().Float64).to_numpy()
        sz = 6 + 14 * np.sqrt(w / w.max())
    out = (lo > ref) | (hi < ref)
    return {"data": [{"type": "scatter", "mode": "markers", "name": "estimate", "x": est[ix], "y": [lb[i] for i in ix], "marker": {"symbol": "square", "size": sz[ix], "color": ["@amber" if out[i] else "@accent" for i in ix]},
                      "error_x": {"type": "data", "symmetric": False, "array": (hi - est)[ix], "arrayminus": (est - lo)[ix], "thickness": 1.6, "width": 4, "color": "@dim"},
                      "customdata": np.c_[lo, hi][ix], "hovertemplate": "%{y}<br>%{x:.4g} [%{customdata[0]:.4g}, %{customdata[1]:.4g}]<extra></extra>"}],
            "layout": L(r, o, x=r["est"], y="", yaxis={"type": "category", "autorange": "reversed"}, showlegend=False,
                         shapes=[{"type": "line", "xref": "x", "yref": "paper", "x0": ref, "x1": ref, "y0": 0, "y1": 1, "line": {"color": "@dim", "dash": "dot", "width": 1}}], **({"xaxis": {"type": "log"}} if o.get("log") else {}))}


# ------------------------------- error_bar -------------------------------
def mean_ci(v, kind="ci", level=0.95):
    """(mean, lo, hi) of a sample: kind=ci Student-t interval of the mean, se = mean +- s/sqrt(n), sd = mean +- s (ddof 1)."""
    v = np.asarray(v, float)
    n, m = len(v), float(v.mean())
    s = float(v.std(ddof=1)) if n > 1 else 0.0
    if kind == "sd":
        h = s
    elif kind == "se":
        h = s / np.sqrt(n)
    elif kind == "ci":
        from ..stats import t_ppf
        h = t_ppf((1 + level) / 2, n - 1) * s / np.sqrt(n) if n > 1 else 0.0
    else:
        raise ValueError("error_bar: kind must be ci, se or sd")
    return m, m - h, m + h


def _s_eb():
    rg = _rng(17)
    return _pl().DataFrame({"hour": np.repeat([f"{h:02d}h" for h in range(0, 24, 4)], 80), "ret": rg.normal(0.0004, 0.01, 480) + np.repeat([0.002, -0.001, 0, 0.003, -0.002, 0.001], 80)}), dict(x="hour", y="ret")


@chart("error_bar", "comparison", "x:cat|num y:num", opts=("kind", "level"), tier="B", sample=_s_eb)
def error_bar(df, r, o):
    """Mean per group with whiskers: kind=ci (default, Student-t interval, level=0.95), se or sd; n per group in the hover. Whiskers that miss the dotted zero line are amber."""
    from .dist import groups
    g = groups(df, r["x"], r["y"])
    st = np.array([mean_ci(v, o.get("kind", "ci"), float(o.get("level", 0.95))) for _, v in g])
    n = np.array([len(v) for _, v in g])
    out = (st[:, 1] > 0) | (st[:, 2] < 0)
    return {"data": [{"type": "scatter", "mode": "markers", "name": "mean", "x": [k for k, _ in g], "y": st[:, 0], "customdata": np.c_[st[:, 1], st[:, 2], n], "marker": {"size": 9, "color": ["@amber" if b else "@accent" for b in out]},
                      "error_y": {"type": "data", "symmetric": False, "array": st[:, 2] - st[:, 0], "arrayminus": st[:, 0] - st[:, 1], "thickness": 1.6, "width": 5, "color": "@dim"},
                      "hovertemplate": "%{x}<br>%{y:.4g} [%{customdata[0]:.4g}, %{customdata[1]:.4g}]<br>n=%{customdata[2]}<extra></extra>"}],
            "layout": L(r, o, y=f"mean({r['y']}), whiskers {o.get('kind', 'ci')}", xaxis={"type": "category"}, showlegend=False,
                        shapes=[{"type": "line", "xref": "paper", "yref": "y", "x0": 0, "x1": 1, "y0": 0, "y1": 0, "line": {"color": "@dim", "dash": "dot", "width": 1}}])}


# ------------------------------- tornado -------------------------------
def tornado_order(lo, hi):
    """Row order by span |hi - lo|, widest first (stable)."""
    return np.argsort(-np.abs(np.asarray(hi, float) - np.asarray(lo, float)), kind="stable")


def _s_tornado():
    return _pl().DataFrame({"param": ["fee_bps", "slippage_bps", "lookback", "threshold", "leverage", "delay"], "lo": [1.1, 1.3, 0.6, 0.9, 0.2, 0.5], "hi": [1.6, 1.5, 1.7, 1.2, 1.9, 1.5]}), dict(y="param", lo="lo", hi="hi", base=1.2)


@chart("tornado", "comparison", "y:cat lo:num hi:num", opts=("base",), tier="B", sample=_s_tornado)
def tornado(df, r, o):
    """Sensitivity (tornado) chart: for each input the output at its low and high case (lo, hi) as a bar from the base-case output (base=<value>, required); widest swing on top, top=N keeps the largest."""
    if o.get("base") is None:
        raise ValueError("tornado: pass base=<the output at the base case>")
    d = clean(df, [r["y"], r["lo"], r["hi"]])
    lo, hi, lb = d[r["lo"]].to_numpy().astype(float), d[r["hi"]].to_numpy().astype(float), d[r["y"]].cast(_pl().Utf8).to_list()
    b, i = float(o["base"]), tornado_order(d[r["lo"]], d[r["hi"]])[: int(o.get("top", 30))]
    mk = lambda nm, v, c: {"type": "bar", "orientation": "h", "name": nm, "y": [lb[k] for k in i], "x": (v - b)[i], "base": b, "marker": {"color": c}, "customdata": v[i], "hovertemplate": "%{y}<br>" + nm + ": %{customdata:.4g}<extra></extra>"}
    return {"data": [mk("low case", lo, "@loss"), mk("high case", hi, "@gain")], "layout": L(r, o, x=f"output (base case {b:.4g})", y="", yaxis={"type": "category", "autorange": "reversed"}, barmode="overlay", showlegend=True,
                                                                                        shapes=[{"type": "line", "xref": "x", "yref": "paper", "x0": b, "x1": b, "y0": 0, "y1": 1, "line": {"color": "@dim", "width": 1.5}}])}


# ------------------------------- depth_chart -------------------------------
def stair(p, c):
    """Staircase through (price, cumulative size): starts on the axis at the first price; the same shape serves bids (prices descending) and asks (ascending)."""
    p, c = np.asarray(p, float), np.asarray(c, float)
    return np.repeat(p, 2), np.r_[0, np.repeat(c, 2)[:-1]]


def depth(price, size, is_bid):
    """Order-book depth -> (bid prices desc, cumulative bid size, ask prices asc, cumulative ask size); equal prices are summed."""
    price, size, is_bid = np.asarray(price, float), np.asarray(size, float), np.asarray(is_bid, bool)
    out = []
    for m, desc in ((is_bid, True), (~is_bid, False)):
        p, inv = np.unique(price[m], return_inverse=True)
        s = np.bincount(inv, weights=size[m], minlength=len(p))
        if desc:
            p, s = p[::-1], s[::-1]
        out += [p, np.cumsum(s)]
    return tuple(out)


def _s_depth():
    rg = _rng(18)
    b, a = 100 - np.arange(1, 41) * 0.05, 100.05 + np.arange(0, 40) * 0.05
    return _pl().DataFrame({"price": np.r_[b, a], "size": rg.gamma(2.0, 3.0, 80).round(2), "side": ["bid"] * 40 + ["ask"] * 40}), dict(price="price", size="size", side="side")


@chart("depth_chart", "time", "price:num size:num side:cat", opts=("bid",), tier="B", sample=_s_depth)
def depth_chart(df, r, o):
    """Order-book depth: cumulative size resting at or beyond each price, bids (green) and asks (red) as filled staircases around the mid price. side = two labels (bid=<label> names the bid side; default the one containing 'bid' or 'buy'). A crossed book is an error."""
    d = clean(df, [r["price"], r["size"], r["side"]])
    lv = sorted(set(d[r["side"]].cast(_pl().Utf8).to_list()))
    bid = o.get("bid") or next((v for v in lv if v.lower().startswith(("bid", "buy"))), None)
    if len(lv) != 2 or str(bid) not in lv:
        raise ValueError(f"depth_chart: side needs exactly two labels (got {lv}); pass bid=<the bid label>")
    bp, bc, ap, ac = depth(d[r["price"]].to_numpy(), d[r["size"]].to_numpy(), (d[r["side"]].cast(_pl().Utf8) == str(bid)).to_numpy())
    if not len(bp) or not len(ap):
        raise ValueError("depth_chart: needs both bid and ask rows")
    if bp[0] >= ap[0]:
        raise ValueError(f"depth_chart: crossed book (best bid {bp[0]:.6g} >= best ask {ap[0]:.6g})")
    mid, mk = (bp[0] + ap[0]) / 2, lambda nm, p, c, col: {"type": "scatter", "mode": "lines", "name": nm, "x": stair(p, c)[0], "y": stair(p, c)[1], "fill": "tozeroy", "fillcolor": f"{col}/25", "line": {"color": col, "width": 1.5}, "hovertemplate": "%{x:.6g}<br>%{y:.4g}<extra>" + nm + "</extra>"}
    return {"data": [mk("bids", bp, bc, "@gain"), mk("asks", ap, ac, "@loss")], "layout": L(r, o, x=f"price (mid {mid:.6g}, spread {ap[0] - bp[0]:.4g})", y="cumulative size", showlegend=True,
                                                                                                 shapes=[{"type": "line", "xref": "x", "yref": "paper", "x0": mid, "x1": mid, "y0": 0, "y1": 1, "line": {"color": "@dim", "dash": "dot", "width": 1}}])}


# ------------------------------- volume_profile -------------------------------
def vol_profile(price, vol, bins=40, va=0.7):
    """Volume per price bin (equal width over min..max, last bin closed) -> (edges, sums, POC bin, (value-area lo bin, hi bin)). The value area starts at the
    point of control and takes the larger neighbouring bin until it holds `va` of the volume."""
    price, vol = np.asarray(price, float), np.asarray(vol, float)
    if (vol < 0).any():
        raise ValueError("volume_profile: volume must be >= 0")
    s, e = np.histogram(price, bins=bins, weights=vol)
    poc = int(s.argmax())
    lo = hi = poc
    acc = s[poc]
    while acc < va * s.sum() and (lo > 0 or hi < bins - 1):
        a, b = (s[lo - 1] if lo > 0 else -1), (s[hi + 1] if hi < bins - 1 else -1)
        if a >= b:
            lo, acc = lo - 1, acc + a
        else:
            hi, acc = hi + 1, acc + b
    return e, s, poc, (lo, hi)


@chart("volume_profile", "time", "y:num volume:num", opts=("va",), tier="B", sample=demo("ohlc", y="close", volume="volume", bins=24))
def volume_profile(df, r, o):
    """Volume by price level (bins=40): horizontal bars, amber = point of control (busiest bin), cyan = value area (va=0.7 of the volume), grey = rest. Each row's whole volume is put in the bin of its price (no intrabar distribution)."""
    d = clean(df, [r["y"], r["volume"]])
    e, s, poc, (lo, hi) = vol_profile(d[r["y"]].to_numpy(), d[r["volume"]].to_numpy(), int(o.get("bins", 40)), float(o.get("va", 0.7)))
    mid = (e[:-1] + e[1:]) / 2
    col = ["@amber" if i == poc else "@accent" if lo <= i <= hi else "@dim/40" for i in range(len(s))]
    return {"data": [{"type": "bar", "orientation": "h", "name": "volume", "x": s, "y": mid, "width": float(e[1] - e[0]), "marker": {"color": col, "line": {"width": 0}}, "customdata": np.c_[e[:-1], e[1:]],
                      "hovertemplate": "%{customdata[0]:.6g} to %{customdata[1]:.6g}<br>volume %{x:.4g}<extra></extra>"}],
            "layout": L(r, o, x=f"volume (POC {mid[poc]:.6g}, value area {e[lo]:.6g} to {e[hi + 1]:.6g})", y=r["y"], bargap=0, showlegend=False)}


# ------------------------------- heikin_ashi -------------------------------
def heikin_ashi(o, h, l, c):
    """Heikin-Ashi candles: close = (O+H+L+C)/4, open = (previous HA open + previous HA close)/2 (first: (O+C)/2), high/low = extreme of the real high/low and the HA body."""
    o, h, l, c = (np.asarray(v, float) for v in (o, h, l, c))
    hc = (o + h + l + c) / 4
    ho = np.empty_like(hc)
    ho[0] = (o[0] + c[0]) / 2
    for i in range(1, len(hc)):
        ho[i] = (ho[i - 1] + hc[i - 1]) / 2
    return ho, np.maximum.reduce([h, ho, hc]), np.minimum.reduce([l, ho, hc]), hc


@chart("heikin_ashi", "time", "x:time|num|cat open:num high:num low:num close:num", opts=("max_points",), tier="B", sample=demo("ohlc", x="ts", open="open", high="high", low="low", close="close"))
def heikin_ashi_chart(df, r, o):
    """Heikin-Ashi candles (smoothed: HA close = mean of OHLC, HA open = mean of the previous HA body). Computed over ALL rows, then the last max_points (default 5000) bars are drawn (badge `sampled`). Prices are averages, not tradable levels."""
    d = clean(df, [r["x"], r["open"], r["high"], r["low"], r["close"]]).sort(r["x"])
    ho, hh, hl, hc = heikin_ashi(*(d[r[k]].to_numpy() for k in ("open", "high", "low", "close")))
    n, cap = len(hc), int(o.get("max_points", 5000))
    k = slice(max(0, n - cap), n)
    sp = {"data": [{"type": "candlestick", "name": "Heikin-Ashi", "x": arr(d[r["x"]])[k], "open": ho[k], "high": hh[k], "low": hl[k], "close": hc[k]}], "layout": L(r, o, y="price (Heikin-Ashi)", xaxis={"rangeslider": {"visible": False}}, showlegend=False)}
    if n > cap:
        sp["sampled"] = [n, cap]
    return sp


# ------------------------------- horizon -------------------------------
def fold(v, h, bands=3):
    """Horizon folding: (positive layers, negative layers), layer k = clip(+-v - (k-1) h, 0, h); values beyond bands * h saturate."""
    v = np.asarray(v, float)
    f = lambda s: [np.clip(s * v - k * h, 0, h) for k in range(bands)]
    return f(1), f(-1)


def _s_horizon():
    rg, n = _rng(19), 200
    ts = np.datetime64("2024-01-01", "ms") + np.arange(n) * np.timedelta64(86_400_000, "ms")
    cols = {s: rg.normal(0, 1, n).cumsum() * sd for s, sd in (("BTC", 0.02), ("ETH", 0.03), ("SOL", 0.045), ("BNB", 0.015))}
    return _pl().DataFrame({"ts": np.tile(ts, 4), "sym": np.repeat(list(cols), n), "ret": np.concatenate([v for v in cols.values()])}), dict(x="ts", y="ret", color="sym")


@chart("horizon", "time", "x:time|num y:num color:cat?", opts=("bands",), tier="B", sample=_s_horizon)
def horizon(df, r, o):
    """Horizon chart: one thin row per series (top=12 largest), the value folded into bands=3 layers (darker = further from 0; cyan above, red below) on ONE shared scale so rows compare; values beyond the last band saturate. Long series are averaged to 2000 steps (badge `sampled`)."""
    pl, nb = _pl(), int(o.get("bands", 3))
    from . import split
    ser, tot = [], 0
    for lb, d in split(clean(df, [r["x"], r["y"]] + ([r["color"]] if r.get("color") else [])), r.get("color"), 12):
        d = d.sort(r["x"])
        x, y = arr(d[r["x"]]), d[r["y"]].cast(pl.Float64).to_numpy()
        tot = max(tot, len(y))
        if len(y) > 2000:
            k = np.array_split(np.arange(len(y)), 2000)
            x, y = x[[a[0] for a in k]], np.array([y[a].mean() for a in k])
        ser.append((lb or r["y"], x, y))
    h = max(float(np.abs(y).max()) for _, _, y in ser) / nb or 1.0
    n, gap = len(ser), 0.02
    rh, lay, tr = (1 - gap * (n - 1)) / n, {}, []
    for i, (lb, x, y) in enumerate(ser):
        top, k = 1 - i * (rh + gap), "" if i == 0 else str(i + 1)
        lay["yaxis" + k] = {"domain": [top - rh, top], "range": [0, h], "showticklabels": False, "showgrid": False, "zeroline": False, "fixedrange": True}
        lay["xaxis" + k] = {"anchor": "y" + k, "showticklabels": i == n - 1, "showgrid": False, **({"matches": "x"} if k else {})}
        pos, neg = fold(y, h, nb)
        for sgn, layers, col in ((1, pos, "@accent"), (-1, neg, "@loss")):
            for j, v in enumerate(layers):
                hv = {"customdata": y, "hovertemplate": f"{lb}: " + "%{customdata:.4g}<extra></extra>"} if j == nb - 1 else {"hoverinfo": "skip"}
                tr.append({"type": "scatter", "mode": "lines", "x": x, "y": v, "fill": "tozeroy", "fillcolor": f"{col}/{30 + 22 * j}", "line": {"width": 0}, "xaxis": "x" + k, "yaxis": "y" + k, "showlegend": False, **hv})
        lay.setdefault("annotations", []).append({"text": lb, "xref": "paper", "yref": "paper", "x": 0, "y": top - rh / 2, "xanchor": "right", "showarrow": False, "xshift": -6})
    lay["margin"] = {"l": 90}
    sp = {"data": tr, "layout": {**lay, "showlegend": False, "title": {"text": f"horizon: {r['y']} (band = {h:.4g}, {nb} layers)"}}}
    if tot > 2000:
        sp["sampled"] = [tot, 2000]
    return sp


# ------------------------------- rolling_stat -------------------------------
def rolling(y, w):
    """Trailing window w -> (mean, std ddof 1), NaN for the first w-1 rows (uses rows <= t only)."""
    y = np.asarray(y, float)
    z = y - y.mean()
    c1, c2 = np.r_[0, np.cumsum(z)], np.r_[0, np.cumsum(z * z)]
    s1, s2 = c1[w:] - c1[:-w], c2[w:] - c2[:-w]
    m = np.full(len(y), np.nan)
    sd = m.copy()
    if len(y) >= w:
        m[w - 1:] = s1 / w + y.mean()
        sd[w - 1:] = np.sqrt(np.maximum(s2 - s1 * s1 / w, 0) / (w - 1))
    return m, sd


def _s_roll():
    r = _rng(20).standard_t(4, 700) * 0.012
    r[250:450] += 0.0015
    return _pl().DataFrame({"ts": np.datetime64("2022-01-01", "ms") + np.arange(700) * np.timedelta64(86_400_000, "ms"), "ret": r}), dict(x="ts", y="ret", window=60, stat="sharpe")


@chart("rolling_stat", "time", "x:time|num y:num", opts=("stat", "ppy"), tier="B", sample=_s_roll)
def rolling_stat(df, r, o):
    """Trailing rolling statistic of y (window=30): stat=mean (band = 95% CI of the mean), std, or sharpe (annualised with ppy=365, band = Lo 2002 standard error). Needs window >= 3 rows; the first window-1 rows are empty."""
    w, st = int(o.get("window", 30)), o.get("stat", "mean")
    if st not in ("mean", "std", "sharpe") or w < 3:
        raise ValueError("rolling_stat: stat must be mean, std or sharpe and window >= 3")
    x, y = _xy(df, r)
    m, sd = rolling(y, w)
    ppy = float(o.get("ppy", 365))
    with np.errstate(divide="ignore", invalid="ignore"):
        if st == "mean":
            v, se, nm = m, sd / np.sqrt(w), f"mean({r['y']}), {w} rows"
        elif st == "std":
            v, se, nm = sd, None, f"std({r['y']}), {w} rows"
        else:
            sr = m / sd
            v, se, nm = sr * np.sqrt(ppy), np.sqrt((1 + 0.5 * sr * sr) / w) * np.sqrt(ppy), f"Sharpe, {w} rows, x sqrt({ppy:g})"
    tr = []
    if se is not None:
        tr += [{"type": "scatter", "mode": "lines", "x": x, "y": v - 1.96 * se, "line": {"width": 0}, "showlegend": False, "hoverinfo": "skip"},
               {"type": "scatter", "mode": "lines", "x": x, "y": v + 1.96 * se, "line": {"width": 0}, "fill": "tonexty", "fillcolor": "@accent/20", "name": "95% band"}]
    tr.append({"type": "scattergl" if len(x) > GL else "scatter", "mode": "lines", "x": x, "y": v, "name": nm, "line": {"color": "@accent", "width": 1.8}})
    return {"data": tr, "layout": L(r, o, y=nm, showlegend=True, shapes=[{"type": "line", "xref": "paper", "yref": "y", "x0": 0, "x1": 1, "y0": 0, "y1": 0, "line": {"color": "@dim", "dash": "dot", "width": 1}}])}


# ------------------------------- seasonal_subseries -------------------------------
def subseries(ts, y, period="month", how="mean"):
    """Cycle plot data: {cycle index: (years, value per year)}; period = month (0..11), weekday (Mon = 0) or quarter (0..3); several rows of one (cycle, year) are aggregated by `how` (mean | sum)."""
    ts = np.asarray(ts).astype("datetime64[ms]")
    D = ts.astype("datetime64[D]").astype(int)
    cyc = {"month": ts.astype("datetime64[M]").astype(int) % 12, "weekday": (D + 3) % 7, "quarter": (ts.astype("datetime64[M]").astype(int) % 12) // 3}[period]
    yr = ts.astype("datetime64[Y]").astype(int) + 1970
    out = {}
    for c in np.unique(cyc):
        m = cyc == c
        ys = np.unique(yr[m])
        out[int(c)] = (ys, np.array([getattr(np, how)(np.asarray(y, float)[m & (yr == v)]) for v in ys]))
    return out


def _s_ss():
    rg = _rng(21)
    ts = np.datetime64("2018-01-01", "ms") + np.arange(72) * np.timedelta64(30 * 86_400_000, "ms")
    return _pl().DataFrame({"ts": ts, "ret": rg.normal(0.01, 0.06, 72) + 0.03 * np.sin(np.arange(72) * 2 * np.pi / 12.17)}), dict(x="ts", y="ret", period="month")


@chart("seasonal_subseries", "time", "x:time y:num", opts=("period", "how"), tier="B", sample=_s_ss)
def seasonal_subseries(df, r, o):
    """Seasonal sub-series (cycle) plot: one small line per month (period=month | weekday | quarter) across the years, with the cycle mean as a dotted bar; seasonality shows as means that differ more than the within-cycle wiggle. Rows of one cycle+year are averaged (how=mean | sum)."""
    per, how = o.get("period", "month"), o.get("how", "mean")
    if per not in ("month", "weekday", "quarter") or how not in ("mean", "sum"):
        raise ValueError("seasonal_subseries: period must be month|weekday|quarter and how mean|sum")
    x, y = _xy(df, r)
    ss = subseries(x, y, per, how)
    names = {"month": "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), "weekday": "Mon Tue Wed Thu Fri Sat Sun".split(), "quarter": ["Q1", "Q2", "Q3", "Q4"]}[per]
    allyrs = np.unique(np.concatenate([v[0] for v in ss.values()]))
    span = max(len(allyrs) - 1, 1)
    xs, ys, mx, my = [], [], [], []
    for c, (yrs, v) in sorted(ss.items()):
        px = c + 0.1 + 0.8 * (yrs - allyrs[0]) / span
        xs += [*px, None]
        ys += [*v, None]
        mx += [c + 0.1, c + 0.9, None]
        my += [v.mean(), v.mean(), None]
    return {"data": [{"type": "scatter", "mode": "lines+markers", "name": f"{how} per year", "x": xs, "y": ys, "line": {"color": "@accent", "width": 1.2}, "marker": {"size": 4}, "hovertemplate": "%{y:.4g}<extra></extra>"},
                     {"type": "scatter", "mode": "lines", "name": "cycle mean", "x": mx, "y": my, "line": {"color": "@amber", "width": 3}, "hoverinfo": "y"}],
            "layout": L(r, o, x=f"{per} (left to right inside each: {int(allyrs[0])} to {int(allyrs[-1])})", y=r["y"], xaxis={"tickvals": [c + 0.5 for c in sorted(ss)], "ticktext": [names[c] for c in sorted(ss)], "showgrid": False}, showlegend=True)}


# ------------------------------- spaghetti -------------------------------
def _s_spag():
    rg, n = _rng(22), 120
    return _pl().DataFrame({"t": np.tile(np.arange(n), 60), "run": np.repeat(np.arange(60), n), "equity": np.cumprod(1 + rg.normal(0.001, 0.02, (60, n)), axis=1).ravel()}), dict(x="t", y="equity", color="run")


@chart("spaghetti", "time", "x:time|num y:num color:cat|num", opts=("seed",), tier="B", sample=_s_spag)
def spaghetti(df, r, o):
    """Many paths on one axis (colour = path id, top=200 drawn: a seeded random sample, badge `sampled`) as thin grey lines with the median across paths at each x highlighted; paths must share x values (the median uses the paths present at each x)."""
    pl = _pl()
    d = clean(df, [r["x"], r["y"], r["color"]]).sort(r["x"])
    ids = d[r["color"]].unique().sort().to_list()
    keep = ids if len(ids) <= int(o.get("top", 200)) else sorted(_rng(int(o.get("seed", 0))).choice(len(ids), int(o.get("top", 200)), replace=False))
    keep = ids if keep is ids else [ids[i] for i in keep]
    if d.height * len(keep) / max(len(ids), 1) > 400_000:
        raise ValueError("spaghetti: too many points (> 400k); thin x first or lower top=")
    med = d.group_by(r["x"]).agg(pl.col(r["y"]).cast(pl.Float64).median()).sort(r["x"])
    xs, ys = [], []
    for _, p in d.filter(pl.col(r["color"]).is_in(keep)).partition_by(r["color"], as_dict=True, maintain_order=True).items():
        xs += [*arr(p[r["x"]]), None]
        ys += [*p[r["y"]].cast(pl.Float64).to_list(), None]
    gl = len(xs) > GL
    sp = {"data": [{"type": "scattergl" if gl else "scatter", "mode": "lines", "name": f"{len(keep)} paths", "x": xs, "y": ys, "line": {"color": "@dim/30", "width": 0.8}, "hoverinfo": "skip"},
                   {"type": "scatter", "mode": "lines", "name": f"median of {len(ids)} paths", "x": arr(med[r["x"]]), "y": med[r["y"]].to_numpy(), "line": {"color": "@amber", "width": 2.5}}], "layout": L(r, o, showlegend=True)}
    if len(keep) < len(ids):
        sp["sampled"] = [len(ids), len(keep)]
    return sp


# ------------------------------- range_area -------------------------------
def _s_range():
    rg, n = _rng(23), 150
    m = np.cumsum(rg.normal(0, 0.4, n)) + 50
    w = rg.uniform(1.0, 3.0, n)
    return _pl().DataFrame({"ts": np.datetime64("2024-01-01", "ms") + np.arange(n) * np.timedelta64(86_400_000, "ms"), "lo": m - w, "hi": m + w, "mid": m}), dict(x="ts", lo="lo", hi="hi", mid="mid")


@chart("range_area", "time", "x:time|num lo:num hi:num mid:num?", tier="B", sample=_s_range)
def range_area(df, r, o):
    """Shaded band between a lower and an upper series (min/max, confidence or high/low range) with an optional centre line; rows with lo > hi are an error."""
    d = clean(df, [r["x"], r["lo"], r["hi"]] + ([r["mid"]] if r.get("mid") else [])).sort(r["x"])
    lo, hi = d[r["lo"]].cast(_pl().Float64).to_numpy(), d[r["hi"]].cast(_pl().Float64).to_numpy()
    if (lo > hi).any():
        raise ValueError(f"range_area: lo > hi in {int((lo > hi).sum())} rows")
    x, tt = arr(d[r["x"]]), "scattergl" if d.height > GL else "scatter"
    tr = [{"type": tt, "mode": "lines", "name": r["lo"], "x": x, "y": lo, "line": {"color": "@accent", "width": 1}}, {"type": tt, "mode": "lines", "name": r["hi"], "x": x, "y": hi, "line": {"color": "@accent", "width": 1}, "fill": "tonexty", "fillcolor": "@accent/20"}]
    if r.get("mid"):
        tr.append({"type": tt, "mode": "lines", "name": r["mid"], "x": x, "y": d[r["mid"]].cast(_pl().Float64).to_numpy(), "line": {"color": "@amber", "width": 2}})
    return {"data": tr, "layout": L(r, o, y="value", showlegend=True)}


# ======================= P8c part 2 (Tier B, Plotly): split_violin funnel_area icicle lag_plot joint letter_value =======================
def _fin2(a, b):
    a, b = np.asarray(a, float), np.asarray(b, float)
    m = np.isfinite(a) & np.isfinite(b)
    return a[m], b[m]


def _cap_idx(n, cap, seed=0):
    """Sorted seeded sample of at most `cap` of n row indices (all of them when n <= cap)."""
    return np.arange(n) if n <= cap else np.sort(_rng(seed).choice(n, cap, replace=False))


# ------------------------------- split_violin -------------------------------
def half_groups(df, x, y, c, top=GROUPS):
    """[(x label, [values of level 0, values of level 1])] (finite values, levels sorted by name) -> (groups, [level names]). Exactly 2 colour levels."""
    d = df.select(x, c, y).drop_nulls([x, c])
    lv = sorted(d[c].cast(_pl().Utf8).unique().to_list())
    if len(lv) != 2:
        raise ValueError(f"split_violin: colour column {c!r} needs exactly 2 levels, found {len(lv)}: {lv[:6]}")
    d = d.with_columns(_pl().col(x).cast(_pl().Utf8), _pl().col(c).cast(_pl().Utf8))
    out = []
    for k, p in sorted(d.partition_by(x, as_dict=True).items(), key=lambda t: t[0][0]):
        out.append((k[0], [(lambda s: s[np.isfinite(s)])(p.filter(_pl().col(c) == v)[y].cast(_pl().Float64).to_numpy()) for v in lv]))
    if len(out) > top:
        out = sorted(out, key=lambda t: -sum(len(v) for v in t[1]))[:top]
        out.sort(key=lambda t: t[0])
    return out, lv


def _s_sv():
    rg, n = _rng(30), 600
    return _pl().DataFrame({"x": rg.choice(["Asia", "London", "New York"], n), "side": rg.choice(["long", "short"], n), "ret": rg.standard_t(5, n) * 0.01 + rg.choice([0.002, -0.001], n)}), dict(y="ret", x="x", color="side")


@chart("split_violin", "distribution", "y:num x:cat color:cat", tier="B", sample=_s_sv)
def split_violin(df, r, o):
    """Two-sided violin per x group: the two levels of the colour column share one axis, one half each (left = first level by name), on ONE density scale so halves compare; inner line = median of each half."""
    gs, lv = half_groups(df, r["x"], r["y"], r["color"], o.get("top", GROUPS))
    cur, med, n = [], [], 0
    for i, (_, parts) in enumerate(gs):
        for s, v in zip((-1, 1), parts):
            if len(v) < 2 or np.ptp(v) == 0:
                continue
            g, d = kde(v, 128, lo=v.min(), hi=v.max())
            cur.append((i, s, g, d, float(np.median(v))))
    if not cur:
        raise ValueError("split_violin: every half has fewer than 2 distinct values")
    dmax = max(c[3].max() for c in cur)
    tr = []
    for k, (col, name) in enumerate(zip(("@accent", "@amber"), lv)):
        xs, ys, mx, my = [], [], [], []
        for i, s, g, d, m in (c for c in cur if c[1] == (-1, 1)[k]):
            w = 0.45 * d / dmax
            xs += [np.r_[i, i + s * w, i], [np.nan]]
            ys += [np.r_[g[0], g, g[-1]], [np.nan]]
            mx += [i, i + s * 0.3, np.nan]
            my += [m, m, np.nan]
            n += 1
        if xs:
            tr.append({"type": "scatter", "mode": "lines", "name": name, "x": np.concatenate(xs), "y": np.concatenate(ys), "fill": "toself", "fillcolor": col + "/45", "line": {"color": col, "width": 1.5}, "hoverinfo": "name+y"})
            tr.append({"type": "scatter", "mode": "lines", "name": f"median {name}", "x": mx, "y": my, "line": {"color": "@text", "width": 2}, "showlegend": False, "hovertemplate": "median %{y:.4g}<extra>" + name + "</extra>"})
    return {"data": tr, "layout": L(r, o, xaxis={"tickvals": list(range(len(gs))), "ticktext": [g for g, _ in gs], "range": [-0.7, len(gs) - 0.3]}, showlegend=True)}


# ------------------------------- funnel_area -------------------------------
def stage_sums(labels, values):
    """Sum per stage in order of FIRST appearance (stage order matters in a funnel) -> (labels, sums); negative values are an error."""
    acc = {}
    for s, v in zip(labels, values):
        acc[s] = acc.get(s, 0.0) + float(v)
    if acc and min(acc.values()) < 0:
        raise ValueError("funnel_area needs non-negative values")
    return list(acc), np.array(list(acc.values()))


def _s_fa():
    return _pl().DataFrame({"stage": ["Visited", "Signed up", "Funded", "Traded", "Retained 30d"], "n": [10_000, 4_200, 1_800, 700, 410]}), dict(stage="stage", value="n")


@chart("funnel_area", "composition", "stage:cat value:num", tier="B", sample=_s_fa)
def funnel_area(df, r, o):
    """Funnel as one area-proportional trapezoid stack (stage order = first appearance in the data, sums per stage, <= 30 stages); text = value and share of the FIRST stage. Area is not the conversion rate: read the labels."""
    d = clean(df, [r["stage"], r["value"]])
    lb, v = stage_sums(d[r["stage"]].cast(_pl().Utf8).to_list(), d[r["value"]].cast(_pl().Float64).to_list())
    if not len(v) or v.sum() <= 0 or v[0] <= 0:
        raise ValueError("funnel_area: the first stage must have a value > 0")
    if len(v) > 30:
        raise ValueError(f"funnel_area: {len(v)} stages is too many for a funnel (limit 30); filter or group first")
    return {"data": [{"type": "funnelarea", "labels": lb, "values": v, "text": [f"{x / v[0]:.1%} of first" for x in v], "textinfo": "label+value+text", "hovertemplate": "%{label}<br>%{value:,.4g}<br>%{text}<extra></extra>"}], "layout": {"showlegend": False, "margin": {"t": 50, "l": 10, "r": 10, "b": 10}}}


# ------------------------------- icicle -------------------------------
@chart("icicle", "composition", "path:cat* value:num?", tier="B", sample=demo("hier", path=["region", "sector", "asset"], value="value"))
def icicle(df, r, o):
    """Hierarchy as stacked rectangles (root on top, one row per level); path = columns from the root down, value summed up the tree (rows counted without value); width = value."""
    return _tree(df, r, o, "icicle")


# ------------------------------- lag_plot -------------------------------
def lag_pairs(v, k=1):
    """y(t-k), y(t) as two arrays over time order; a pair with a missing / non-finite value is dropped (the lag is NOT closed over gaps)."""
    v = np.asarray(v, float)
    if not 1 <= k < len(v) - 2:
        raise ValueError(f"lag_plot: lag must be 1 <= lag < n - 2 (n = {len(v)}), got {k}")
    return _fin2(v[:-k], v[k:])


def _s_lag():
    rg = _rng(31)
    e, y = rg.normal(size=400), np.zeros(400)
    for t in range(1, 400):
        y[t] = 0.7 * y[t - 1] + e[t]  # AR(1): lag-1 correlation about 0.7
    return _pl().DataFrame({"y": y}), dict(y="y", lag=1)


@chart("lag_plot", "relationship", "y:num", opts=("lag", "max_points"), tier="B", sample=_s_lag)
def lag_plot(df, r, o):
    """y(t) against y(t-lag) in data order (lag=1 default): a cloud along the dotted diagonal = autocorrelation, a ring = oscillation, structure at some lag = seasonality. r (Pearson) in the legend; max_points seeded sample (badge `sampled`)."""
    try:
        k = int(o.get("lag", 1))
    except (TypeError, ValueError):
        raise ValueError("lag_plot: lag must be an integer")
    a, b = lag_pairs(df[r["y"]].cast(_pl().Float64).to_numpy(), k)
    if len(a) < 3:
        raise ValueError("lag_plot: fewer than 3 finite pairs")
    rr = float(np.corrcoef(a, b)[0, 1]) if a.std() > 0 and b.std() > 0 else float("nan")
    n, cap = len(a), int(o.get("max_points", SCATTER_MAX))
    i = _cap_idx(n, cap)
    lo, hi = float(min(a.min(), b.min())), float(max(a.max(), b.max()))
    sp = {"data": [{"type": "scattergl" if len(i) > GL // 4 else "scatter", "mode": "markers", "name": f"lag {k}, r = {rr:.3f}, n = {n:,}", "x": a[i], "y": b[i], "marker": {"size": 5, "opacity": 0.6, "color": "@accent"}},
                   {"type": "scatter", "mode": "lines", "name": "y(t) = y(t-lag)", "x": [lo, hi], "y": [lo, hi], "line": {"dash": "dot", "color": "@dim"}, "hoverinfo": "skip"}],
          "layout": L(r, o, x=f"{r['y']}(t-{k})", y=f"{r['y']}(t)", showlegend=True)}
    if n > cap:
        sp["sampled"] = [n, cap]
    return sp


# ------------------------------- joint -------------------------------
def _s_joint():
    rg = _rng(32)
    x = rg.normal(size=1500)
    return _pl().DataFrame({"x": x, "y": 0.6 * x + rg.standard_t(6, 1500) * 0.6}), dict(x="x", y="y")


@chart("joint", "relationship", "x:num y:num", opts=("max_points",), tier="B", sample=_s_joint)
def joint(df, r, o):
    """Scatter with marginal histograms (top = x, right = y; bins=40). Histograms are counted over ALL rows; only the scatter is sampled above max_points (badge `sampled`). Marginal axes follow the zoom of the main plot."""
    d = clean(df, [r["x"], r["y"]])
    x, y = d[r["x"]].cast(_pl().Float64).to_numpy(), d[r["y"]].cast(_pl().Float64).to_numpy()
    if len(x) < 3:
        raise ValueError("joint: needs at least 3 finite rows")
    n, cap, b = len(x), int(o.get("max_points", SCATTER_MAX)), int(o.get("bins", 40))
    i = _cap_idx(n, cap)
    hx, ex = np.histogram(x, bins=b)
    hy, ey = np.histogram(y, bins=b)
    mid = lambda e: (e[:-1] + e[1:]) / 2
    bar = {"color": "@accent/55"}
    ax = lambda **k: {"showgrid": False, **k}
    sp = {"data": [{"type": "scattergl" if len(i) > GL // 4 else "scatter", "mode": "markers", "name": "rows", "x": x[i], "y": y[i], "marker": {"size": 5, "opacity": 0.55, "color": "@accent"}},
                   {"type": "bar", "name": r["x"], "x": mid(ex), "y": hx, "xaxis": "x2", "yaxis": "y2", "marker": bar, "hovertemplate": "%{x:.4g}<br>%{y} rows<extra></extra>"},
                   {"type": "bar", "name": r["y"], "x": hy, "y": mid(ey), "orientation": "h", "xaxis": "x3", "yaxis": "y3", "marker": bar, "hovertemplate": "%{y:.4g}<br>%{x} rows<extra></extra>"}],
          "layout": L(r, o, xaxis={"domain": [0, 0.8]}, yaxis={"domain": [0, 0.8]}, showlegend=False, bargap=0.02,
                      xaxis2=ax(domain=[0, 0.8], anchor="y2", matches="x", showticklabels=False), yaxis2=ax(domain=[0.82, 1], anchor="x2"),
                      xaxis3=ax(domain=[0.82, 1], anchor="y3"), yaxis3=ax(domain=[0, 0.8], anchor="x3", matches="y", showticklabels=False))}
    if n > cap:
        sp["sampled"] = [n, cap]
    return sp


# ------------------------------- letter_value -------------------------------
def letter_values(v, k=None):
    """Letter-value summary (Hofmann et al. 2017) of a sample -> (median, [(lo, hi) per level, level 1 = fourths, k levels], outliers beyond the last level).
    Depth d1 = (n+1)/2, d(i+1) = (floor(d_i)+1)/2; a half-integer depth averages two order statistics; the last level may be min/max. Default k = max(1, floor(log2 n) - 3)."""
    v = np.sort(np.asarray(v, float))
    n = len(v)
    if n < 8:
        raise ValueError("letter_value needs at least 8 values per group")
    at = lambda d: (v[int(d) - 1] + v[int(np.ceil(d)) - 1]) / 2  # order statistic at 1-based depth d (average when d is a half)
    k = max(1, int(np.log2(n)) - 3) if k is None else int(k)
    d, lv = (n + 1) / 2, []
    for _ in range(k):
        d = (np.floor(d) + 1) / 2
        lv.append((at(d), at(n + 1 - d)))
        if d <= 1:
            break
    return at((n + 1) / 2), lv, v[(v < lv[-1][0]) | (v > lv[-1][1])]


def _s_lv():
    rg = _rng(33)
    return _pl().DataFrame({"sym": rg.choice(["BTC", "ETH", "SOL"], 3000), "ret": rg.standard_t(3, 3000) * np.array([0.8, 1.0, 1.4])[rg.integers(0, 3, 3000)]}), dict(y="ret", x="sym")


@chart("letter_value", "distribution", "y:num x:cat?", opts=("k",), tier="B", sample=_s_lv)
def letter_value(df, r, o):
    """Letter-value plot (boxen): nested boxes = fourths, eighths, sixteenths ... (k levels, default floor(log2 n) - 3, widest = fourths), amber median, dots beyond the last box. Shows the tails of a big sample that a box plot hides; groups with fewer than 8 values are skipped; at most 1000 outlier dots per group (badge `sampled`)."""
    gs = [(n, v) for n, v in groups(df, r.get("x"), r["y"], o.get("top", GROUPS)) if len(v) >= 8]
    if not gs:
        raise ValueError("letter_value: no group has at least 8 finite values")
    res = [(i, n, letter_values(v, o.get("k")), len(v)) for i, (n, v) in enumerate(gs)]
    K = max(len(s[1]) for _, _, s, _ in res)
    tr, mx, my, ox, oy, tot = [], [], [], [], [], 0
    for j in reversed(range(K)):  # outermost level first: the wider inner boxes are painted over it
        xs, ys = [], []
        for i, n, (m, lv, out), cnt in res:
            if j < len(lv):
                w = 0.4 * (len(lv) - j) / len(lv)
                xs += [[i - w, i + w, i + w, i - w, i - w, np.nan]]
                ys += [[lv[j][0], lv[j][0], lv[j][1], lv[j][1], lv[j][0], np.nan]]
        pct = 100 * 0.5 ** (j + 2)
        tr.append({"type": "scatter", "mode": "lines", "fill": "toself", "name": f"level {j + 1}: {pct:.3g}% - {100 - pct:.3g}%", "x": np.concatenate(xs), "y": np.concatenate(ys), "fillcolor": f"@accent/{max(22, 82 - 12 * j)}", "line": {"color": "@accent", "width": 1}, "hoveron": "fills", "hoverinfo": "name"})
    for i, n, (m, lv, out), cnt in res:
        mx += [i - 0.4, i + 0.4, np.nan]
        my += [m, m, np.nan]
        keep = out[_thin(len(out), 1000)]
        ox += [np.full(len(keep), i)]
        oy += [keep]
        tot += len(out)
    kept = int(sum(len(a) for a in oy))
    tr += [{"type": "scatter", "mode": "lines", "name": "median", "x": mx, "y": my, "line": {"color": "@amber", "width": 2.5}, "hovertemplate": "median %{y:.4g}<extra></extra>"},
           {"type": "scatter", "mode": "markers", "name": "beyond the last box", "x": np.concatenate(ox), "y": np.concatenate(oy), "marker": {"size": 4, "color": "@dim"}, "hovertemplate": "%{y:.4g}<extra>beyond the last box</extra>"}]
    sp = {"data": tr, "layout": L(r, o, y=r["y"], xaxis={"tickvals": list(range(len(gs))), "ticktext": [n for n, _ in gs], "range": [-0.7, len(gs) - 0.3]}, showlegend=False)}
    if tot > kept:
        sp["sampled"] = [tot, kept]
    return sp


# ------------------------------- bland_altman -------------------------------
def ba_stats(a, b):
    """Bland-Altman agreement of two measurements -> (mean of the pair, difference a - b, bias = mean difference, sd of the differences (ddof=1), lower, upper limit = bias -/+ 1.96 sd)."""
    a, b = _fin2(a, b)
    if len(a) < 3:
        raise ValueError("bland_altman: needs at least 3 finite pairs")
    d = a - b
    bias, sd = float(d.mean()), float(d.std(ddof=1))
    return (a + b) / 2, d, bias, sd, bias - 1.96 * sd, bias + 1.96 * sd


def _s_ba():
    rg = _rng(34)
    t = rg.normal(100, 15, 300)
    return _pl().DataFrame({"model": t + rg.normal(1.5, 4, 300) + 0.02 * (t - 100), "market": t}), dict(a="model", b="market")


@chart("bland_altman", "relationship", "a:num b:num", opts=("max_points",), tier="B", sample=_s_ba)
def bland_altman(df, r, o):
    """Agreement plot of two measurements of the same thing (model vs market, two data vendors): difference a - b against the mean of the pair, with the bias line and the 95% limits of agreement (bias +- 1.96 sd). A trend of the cloud = the disagreement depends on the level. Statistics use all rows; max_points samples the dots only (badge `sampled`)."""
    d = clean(df, [r["a"], r["b"]])
    m, diff, bias, sd, lo, hi = ba_stats(d[r["a"]].cast(_pl().Float64).to_numpy(), d[r["b"]].cast(_pl().Float64).to_numpy())
    n, cap = len(m), int(o.get("max_points", SCATTER_MAX))
    i = _cap_idx(n, cap)
    xs = [float(m.min()), float(m.max())]
    ln = lambda name, y, col, dash: {"type": "scatter", "mode": "lines", "name": name, "x": xs, "y": [y, y], "line": {"color": col, "dash": dash, "width": 1.5}, "hovertemplate": name + "<extra></extra>"}
    sp = {"data": [{"type": "scattergl" if len(i) > GL // 4 else "scatter", "mode": "markers", "name": f"n = {n:,}", "x": m[i], "y": diff[i], "marker": {"size": 5, "opacity": 0.6, "color": "@accent"}},
                   ln(f"bias {bias:.4g}", bias, "@amber", "solid"), ln(f"+1.96 sd {hi:.4g}", hi, "@violet", "dash"), ln(f"-1.96 sd {lo:.4g}", lo, "@violet", "dash")],
          "layout": L(r, o, x=f"mean of {r['a']} and {r['b']}", y=f"{r['a']} - {r['b']}", showlegend=True)}
    if n > cap:
        sp["sampled"] = [n, cap]
    return sp


# ------------------------------- rug -------------------------------
RUG_MAX = 5000  # tick marks drawn at most (the density always uses every value)


@chart("rug", "distribution", "x:num", opts=("bw", "max_points"), tier="B", sample=demo("ts", x="ret"))
def rug(df, r, o):
    """Density curve with a rug under it: one short tick per raw value (equal values overlap, so ties are invisible), so you see where the data really is and how thin the tails are. Gaussian KDE over all values (Silverman bandwidth unless bw=...); at most max_points (default 5000) ticks (badge `sampled`)."""
    v = fin(df[r["x"]])
    if len(v) < 2:
        raise ValueError("rug: needs at least 2 finite values")
    g, d = kde(v, 256, o.get("bw"))
    cap = int(o.get("max_points", RUG_MAX))
    t = v[_cap_idx(len(v), cap)]
    mk = {"symbol": "line-ns-open", "size": 14, "color": "@accent", "opacity": 0.55, "line": {"color": "@accent", "width": 1}}
    sp = {"data": [{"type": "scatter", "mode": "lines", "name": "density", "x": g, "y": d, "fill": "tozeroy", "fillcolor": "@accent/18", "line": {"color": "@accent", "width": 1.5}},
                   {"type": "scatter", "mode": "markers", "name": f"{len(v):,} values", "x": t, "y": np.zeros(len(t)), "yaxis": "y2", "marker": mk, "hovertemplate": "%{x:.5g}<extra></extra>"}],
          "layout": L(r, o, y="density", showlegend=False, yaxis={"domain": [0.12, 1]},
                      yaxis2={"domain": [0, 0.08], "anchor": "x", "range": [-1, 1], "showticklabels": False, "showgrid": False, "zeroline": False, "fixedrange": True})}
    if len(v) > cap:
        sp["sampled"] = [len(v), cap]
    return sp


# ------------------------------- polar_line -------------------------------
def polar_ticks(period, n=None):
    """Angular tick positions (degrees) and labels in the units of theta for a full turn = `period` (12 ticks, or one per unit for an integer period of 3..24)."""
    n = n or (int(period) if float(period).is_integer() and 3 <= period <= 24 else 12)
    return (np.arange(n) * 360 / n).tolist(), [f"{k * period / n:g}" for k in range(n)]


@chart("polar_line", "time", "theta:num r:num", opts=("period", "closed"), tier="B", sample=demo("ts", theta="hour", r="volume", agg="sum", period=24, closed=True))
def polar_line(df, r, o):
    """Line on a polar axis: theta in the units of one turn (period=360 default, 24 for hour of day, 7 for weekday, 12 for month), r = value; rows with the same theta are aggregated (agg, default mean) and the line follows increasing theta, clockwise from the top; closed=True joins the last point to the first (a cyclic series)."""
    try:
        p = float(o.get("period", 360))
    except (TypeError, ValueError):
        raise ValueError("polar_line: period must be a number")
    if p <= 0:
        raise ValueError("polar_line: period must be > 0")
    d = agg(clean(df, [r["theta"], r["r"]]), [r["theta"]], r["r"], o, "mean")
    th, rv = d[r["theta"]].cast(_pl().Float64).to_numpy(), d["v"].to_numpy()
    if len(th) < 2:
        raise ValueError("polar_line: needs at least 2 distinct theta values")
    if th.min() < 0 or th.max() > p:
        raise ValueError(f"polar_line: theta must lie in [0, period = {p:g}], found {th.min():g}..{th.max():g}")
    ang = th * 360 / p
    if o.get("closed") and ang[-1] < 360:
        ang, rv = np.r_[ang, ang[0] + 360], np.r_[rv, rv[0]]
    tv, tt = polar_ticks(p)
    return {"data": [{"type": "scatterpolar", "mode": "lines+markers", "name": r["r"], "theta": ang, "r": rv, "marker": {"size": 5}, "line": {"width": 2},
                      "customdata": np.r_[th, th[:1]] if len(ang) > len(th) else th, "hovertemplate": f"{r['theta']} %{{customdata:g}}<br>%{{r:.5g}}<extra></extra>"}],
            "layout": {"polar": {"angularaxis": {"direction": "clockwise", "rotation": 90, "tickmode": "array", "tickvals": tv, "ticktext": tt, "thetaunit": "degrees"}}, "showlegend": False}}

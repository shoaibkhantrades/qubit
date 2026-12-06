"""Results demo: every Output kind with synthetic data (numpy seed 7). Run it, then play with the table and chart menus."""
import time

import numpy as np
import polars as pl

import qb

rng = np.random.default_rng(7)
days = np.arange("2019-01-01", "2024-01-01", dtype="datetime64[D]")
ret = rng.normal(0.0006, 0.012, days.size)
equity = 10_000 * np.cumprod(1 + ret)
dd = equity / np.maximum.accumulate(equity) - 1

qb.text("Synthetic results demo. Nothing here is real market data.", title="About", tab="Summary")
qb.metrics({
    "Total return": {"value": round(float(equity[-1] / equity[0] - 1), 4), "delta": 0.021},
    "Sharpe": round(float(ret.mean() / ret.std() * 252**0.5), 2),
    "Max drawdown": {"value": round(float(dd.min()), 4), "color": "loss"},
    "Days": int(days.size),
}, title="Key metrics", tab="Summary")

qb.plot({"data": [{"type": "scatter", "mode": "lines", "x": days, "y": equity, "name": "Equity"},
                  {"type": "scatter", "mode": "lines", "x": days, "y": np.maximum.accumulate(equity),
                   "name": "Peak", "line": {"dash": "dot"}}],
         "layout": {"title": {"text": "Equity curve"}, "yaxis": {"title": {"text": "Equity"}}, "hovermode": "x unified"}},
        title="Equity curve", tab="Summary", height=380)

month = days.astype("datetime64[M]")
ms = np.unique(month)
mret = np.array([np.prod(1 + ret[month == m]) - 1 for m in ms])
years = ms.astype("datetime64[Y]").astype(int) + 1970
grid = np.full((years.max() - years.min() + 1, 12), np.nan)
for y, m, r in zip(years, ms.astype("datetime64[M]").astype(int) % 12, mret):
    grid[y - years.min(), m] = r
qb.plot({"data": [{"type": "heatmap", "z": np.round(grid * 100, 2), "x": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
                   "y": [str(y) for y in range(years.min(), years.max() + 1)], "zmid": 0, "xgap": 2, "ygap": 2, "colorbar": {"title": {"text": "%"}}}],
         "layout": {"title": {"text": "Monthly returns (%)"}}}, title="Monthly returns", tab="Summary", height=320)

qb.plot({"data": [{"type": "histogram", "x": ret * 100, "nbinsx": 60, "name": "Daily %"}], "layout": {"title": {"text": "Daily return distribution"}, "bargap": 0.03}},
        title="Return histogram", tab="Distribution")
x, y = rng.normal(size=200_000), rng.normal(size=200_000)
qb.plot({"data": [{"type": "scattergl", "mode": "markers", "x": x, "y": 0.4 * x + y, "marker": {"size": 2, "opacity": 0.35}}],
         "layout": {"title": {"text": "200,000 points (scattergl)"}}}, title="Scatter 200k", tab="Distribution")

n = 100_000
qb.table(pl.DataFrame({"id": np.arange(n), "symbol": rng.choice(["BTC", "ETH", "SOL", "BNB"], n), "side": rng.choice(["long", "short"], n),
                       "pnl": np.round(rng.normal(5, 120, n), 2), "ret": rng.normal(0.001, 0.02, n),
                       "entry": np.datetime64("2023-01-01T00:00", "ms") + (rng.integers(0, 525_600, n) * 60_000).astype("timedelta64[ms]")}),
         title="100k synthetic trades", tab="Trades", height=520, span="full", freeze=True, sort="-pnl",
         formats={"pnl": {"decimals": 2, "prefix": "$"}, "ret": {"percent": 2}, "entry": {"datetime": "%Y-%m-%d %H:%M"}},
         colors={"pnl": "diverging", "ret": "bar"})  # formats/colors/sort/freeze/span: viewer options, data stays full precision

qb.html("""<body style="margin:0;font:14px sans-serif;background:#111;color:#eee;display:grid;place-items:center;height:100vh">
<div><b id=t>Sandboxed HTML</b><br><button onclick="t.textContent='Script ran inside the sandbox'">Run script</button></div></body>""", title="HTML item", tab="Summary", height=140)

for i in range(1, 11):  # live update: same id replaces the card
    qb.plot({"data": [{"type": "bar", "x": ["done", "left"], "y": [i * 10, 100 - i * 10]}], "layout": {"title": {"text": f"Progress {i * 10}%"}, "yaxis": {"range": [0, 100]}}},
            title="Progress", tab="Live", id="progress", height=260)
    qb.progress(i, 10, id="steps", title="Steps", tab="Live")
    print(f"step {i}/10", flush=True)
    time.sleep(0.4)

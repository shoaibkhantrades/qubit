"""Data layer demo: pull one month of BTCUSDT 1m (falls back to synthetic data offline), then candles, LOD line, catalog, gaps, resample."""
import polars as pl

import qb
from qb.data.binance import DataError

real = True
try:
    qb.pull("BTCUSDT", start="2024-01", end="2024-01")  # resumable: a second run downloads nothing
    m1 = qb.load("BTCUSDT", "1m", start="2024-01-01", end="2024-02-01")
except (DataError, OSError) as e:
    real = False
    print(f"No real data ({str(e)[:200]})\nRun `uv run qubit data doctor`; using SYNTHETIC data instead (not market data).")
    m1 = qb.data.synthetic(44_640, seed=1, freq="1m", start="2024-01-01", price=42_000)
name = "BTCUSDT" if real else "SYNTHETIC"

h1 = qb.data.resample(m1, "1h")  # same as qb.load("BTCUSDT", "1h", ...) on stored data
qb.text(f"{name}: {m1.height:,} x 1m bars -> {h1.height:,} x 1h bars, {m1['ts'].min()} .. {m1['ts'].max()} (UTC)", title="Source", tab="Charts")
x = h1["ts"].to_numpy()
qb.plot({"data": [{"type": "candlestick", "x": x, "open": h1["open"], "high": h1["high"], "low": h1["low"], "close": h1["close"], "name": name},
                  {"type": "bar", "x": x, "y": h1["volume"], "yaxis": "y2", "name": "Volume"}],
         "layout": {"title": {"text": f"{name} 1h"}, "xaxis": {"rangeslider": {"visible": False}},
                    "yaxis": {"domain": [0.28, 1]}, "yaxis2": {"domain": [0, 0.22]}}}, title="Candles + volume", tab="Charts", height=480)
qb.plot({"data": [{"type": "scattergl", "mode": "lines", "x": m1["ts"].to_numpy(), "y": m1["close"], "name": "close 1m"}]},
        title="1m close (zoom in: LOD re-samples the visible range)", tab="Charts", max_points=20_000)
qb.table(qb.data.catalog(), title="Stored datasets", tab="Data")
qb.table(qb.data.gaps("BTCUSDT", "1m", start="2024-01-01", end="2024-02-01") if real else pl.DataFrame(), title="Gaps (missing 1m bars)", tab="Data")
qb.table(qb.data.resample(m1, "1d"), title="Daily bars derived from 1m", tab="Data")

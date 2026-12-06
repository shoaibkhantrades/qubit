"""Q: does a high perpetual funding rate predict the next 8h return (crowded longs get squeezed)?
Tools: funding (market="um", kind="funding") joined to 1h futures bars, qb.study.relation (Pearson/Spearman, OLS with Newey-West)
and qb.study.by on funding quintiles. Real data needs qb.pull("BTCUSDT", market="um", kinds=("klines", "funding"), ...)."""
import numpy as np
import polars as pl

import qb
from qb.data.binance import DataError

START, END = "2022-01-01", "2025-01-01"
h1, src = qb.study.data("BTCUSDT", "1h", market="um", start=START, end=END)
try:
    f = qb.load("BTCUSDT", market="um", kind="funding", start=START, end=END)
except (DataError, OSError):
    print("No stored funding: using SYNTHETIC random funding (NOT market data)")
    ts = h1.filter(pl.col("ts").dt.hour() % 8 == 0)["ts"]
    f, src = pl.DataFrame({"ts": ts, "funding_rate": np.random.default_rng(1).normal(1e-4, 1e-4, len(ts))}), src + " + SYNTHETIC funding"
qb.text(f"Source: {src}; {h1.height:,} 1h bars, {f.height:,} funding events", title="Data", id="src")

# Funding stamps carry ms jitter (08:00:00.001): round to the hour. Price at funding time = OPEN of that hour's bar; outcome = next 8h.
h1 = h1.with_columns((pl.col("open").shift(-8) / pl.col("open") - 1).alias("fwd_8h"))
j = f.with_columns(pl.col("ts").dt.round("1h")).join(h1.select("ts", "fwd_8h"), on="ts").drop_nulls()

rel = qb.study.relation(j, "funding_rate", "fwd_8h", nw_lags="auto")
qb.show(rel, title="Funding rate vs next 8h return")
print(rel)
qb.show(qb.study.by(j, qb.study.bucket("funding_rate", 5).alias("funding_q5"), value="fwd_8h"), title="Next 8h return by funding quintile", id="q5")

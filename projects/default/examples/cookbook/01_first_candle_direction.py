"""Q: if the first 5-minute candle of the day is up, does the REST of the day go up too?
Tools: qb.study.daily (one row per local day + opening range) -> qb.study.crosstab (chi2, per-cell binomial, per-year stability)
-> the rule as trades -> qb.perf. Real BTCUSDT 1m if stored (qb.pull), else SYNTHETIC data (results then mean nothing)."""
import polars as pl

import qb

TZ, FEE = "UTC", 0.0008  # day boundary (try "Asia/Dhaka") + round-trip cost as a return fraction
m1, src = qb.study.data("BTCUSDT", "1m", start="2022-01-01", end="2025-01-01")
qb.text(f"Source: {src}; {m1.height:,} bars; day = local day in {TZ}", title="Data", id="src")

d = qb.study.daily(m1, tz=TZ, open_range="00:00-00:05")  # opening range = first 5 minutes of the local day
d = d.filter((pl.col("bars") >= 1380) & (pl.col("or_bars") == 5) & (pl.col("or_dir") != 0))  # full days only; a doji has no direction
# Outcome = the rest of the day AFTER the first candle. The day's own `ret` contains the candle: that would be a mechanical correlation.
x = qb.study.crosstab(d, "or_dir", "rest_dir", period="year")
qb.show(x, title="First 5m vs rest of day")
print(x)

# Same idea as a magnitude: signed rest-of-day return (side x return) is > 0 when the rule works
edge = qb.stats.t_test(d["or_dir"] * d["rest_ret"])
qb.show(edge, title="Mean signed rest-of-day return (t-test vs 0)", id="edge")

# The rule as trades: enter at the first candle's close in its direction, exit at the day's last close
trades = d.select((pl.col("or_end") + pl.duration(minutes=1)).alias("entry_ts"),  # or_end = open time of the last 1m bar of the range
                  (pl.col("last_ts") + pl.duration(minutes=1)).alias("exit_ts"), pl.col("or_dir").alias("side"), pl.col("or_close").alias("entry_px"),
                  pl.col("close").alias("exit_px"), pl.lit(FEE).alias("fee"))
res = qb.perf(trades, tz=TZ, sizing="fixed", freq="1d")
qb.show(res, title="Rule: follow the first 5m candle", id="rule")
print(res)

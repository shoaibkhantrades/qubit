"""Q: what happens after RSI(14) crosses below 30 on 1h bars? Compared with an ordinary bar at the same hour?
Tools: qb.ta.rsi (polars expr, no look-ahead) + qb.study.event (forward returns vs matched baseline, overlap caution, min_gap)."""
import polars as pl

import qb

TZ = "UTC"
h1, src = qb.study.data("BTCUSDT", "1h", start="2021-01-01", end="2025-01-01")
qb.text(f"Source: {src}; {h1.height:,} hourly bars", title="Data", id="src")

h1 = h1.with_columns(qb.ta.rsi("close", 14))
rsi = pl.col("rsi_14")
cross = (rsi < 30) & (rsi.shift(1) >= 30)  # known at the close of the crossing bar; entry = that close

e = qb.study.event(h1, cross, horizons=[1, 4, 12, 24, 48], baseline="matched", tz=TZ)
qb.show(e, title="RSI < 30 cross")
print(e)

# Non-overlapping version: an event only counts if >= 48 bars after the previous one (independent 48h windows, honest t-stats)
e2 = qb.study.event(h1, cross, horizons=[1, 4, 12, 24, 48], baseline="matched", tz=TZ, min_gap=48)
qb.show(e2, title="RSI < 30 cross, min_gap=48", id="gap")
print(e2)

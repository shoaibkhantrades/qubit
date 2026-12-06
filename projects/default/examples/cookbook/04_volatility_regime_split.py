"""Q: does the next day behave differently in low / mid / high volatility regimes?
Tools: qb.ta.vol (20-day close-to-close) + qb.study.bucket(expanding=True: regime from PAST data only) + qb.study.by."""
import polars as pl

import qb

d1, src = qb.study.data("BTCUSDT", "1d", start="2019-01-01", end="2025-01-01")
qb.text(f"Source: {src}; {d1.height:,} daily bars", title="Data", id="src")

d1 = d1.with_columns(qb.ta.vol(20, "cc", ann=365)).with_columns(
    qb.study.bucket("vol_cc_20", q=3, expanding=True, min_periods=250).alias("regime"),  # 1 = calm .. 3 = wild, no look-ahead
    (pl.col("close").shift(-1) / pl.col("close") - 1).alias("next_ret"),  # OUTCOME: the next day (future on purpose)
).with_columns(pl.col("next_ret").abs().alias("next_abs"))

r = qb.study.by(d1, "regime", value="next_ret")
qb.show(r, title="Next-day return by vol regime")
print(r)

# Volatility clustering check: next-day absolute move by regime (expect 1 < 2 < 3 on real data)
qb.show(qb.study.by(d1, "regime", value="next_abs", vs="rest"), title="Next-day |return| by vol regime", id="abs")

# As a rule: hold today only if YESTERDAY's regime was calm (flat otherwise, no costs), vs buy & hold as benchmark
rule = d1.select("ts", pl.when(pl.col("regime").shift(1) == 1).then(qb.ta.returns()).otherwise(0.0).alias("ret")).drop_nulls()
qb.show(qb.perf(rule, benchmark=d1.select("ts", "close")), title="Long only after a calm day", id="calm")

"""Research demo (Phase 4a): "does the day close in the direction of its first 5-minute candle?"
Uses real BTCUSDT 1m data if stored (qb.pull), else SYNTHETIC data (NOT market data). Then a second demo: SMA cross with qb.backtest.
Change TZ to "Asia/Dhaka" to see day / month / hour boundaries in local time (a session starts at local midnight)."""
import polars as pl

import qb
from qb.data.binance import DataError

TZ, FEE = "UTC", 0.0008  # day boundary of the research + round-trip fee as a return fraction (8 bp)
try:
    m1 = qb.load("BTCUSDT", "1m", start="2024-01-01", end="2025-01-01")
    src = "BTCUSDT 1m (real, Binance Vision)"
except (DataError, OSError) as e:
    print(f"No stored BTCUSDT data ({str(e)[:160]}).\nRun `uv run qubit data doctor`, then qb.pull('BTCUSDT', start='2024-01', end='2024-12').")
    m1 = qb.data.synthetic(60 * 24 * 365, seed=7, freq="1m", start="2024-01-01", price=42_000)
    src = "SYNTHETIC GBM 1m: NOT market data, results mean nothing"
qb.text(f"Source: {src}; {m1.height:,} bars; day = local day in {TZ}; fee {FEE * 1e4:.0f} bp round trip", title="Data", tab="Overview", id="src")

# 1m -> 5m (UTC-aligned), then local-day grouping
c5 = qb.data.resample(m1, "5m").with_columns(pl.col("ts").dt.convert_time_zone(TZ).alias("lt")).with_columns(pl.col("lt").dt.date().alias("day"))
first = c5.group_by("day", maintain_order=True).agg(pl.all().first())  # first 5m candle of each local day
second = c5.group_by("day", maintain_order=True).agg(pl.all().slice(1, 1).first(), pl.col("close").last().alias("day_close"), pl.col("ts").last().alias("day_last_ts"))
trades = (first.select("day", pl.col("open").alias("o1"), pl.col("close").alias("c1")).join(second.select("day", pl.col("ts").alias("entry_ts"), pl.col("open").alias("entry_px"),
          "day_close", pl.col("day_last_ts")), on="day")
          .filter(pl.col("o1") != pl.col("c1"))  # a doji has no direction
          .select("entry_ts", pl.col("day_last_ts").alias("exit_ts"), pl.when(pl.col("c1") > pl.col("o1")).then(1).otherwise(-1).alias("side"), "entry_px", pl.col("day_close").alias("exit_px"), pl.lit(FEE).alias("fee")))
res = qb.perf(trades, tz=TZ, sizing="fixed", freq="1d")  # fixed: every day risks the same capital, returns add up
print(res)
print(f"first-candle rule: {res.trade_stats['n_trades']} trades, hit rate {res.trade_stats['hit_rate']:.1%}, mean {res.trade_stats['expectancy']:.3%}/trade, t-stat {res.trade_stats['t_stat']:.2f}")
qb.show(res, title="First 5m candle")  # every applicable view, grouped in tabs: Overview, Calendar, Risk, Time, Trades

# second demo: SMA cross on 1h bars with a vectorised backtest (indicators inline until qb.ta arrives in P4b)
h1 = qb.data.resample(m1, "1h")
sma = lambda n: pl.col("close").rolling_mean(n)
bt = qb.backtest(h1, position=(sma(24) > sma(96)).cast(pl.Float64) * 2 - 1, price="open", delay=1, fee_bps=4, slippage_bps=1)  # long/short, fills at the next bar's open
qb.show(qb.perf(bt, benchmark=h1.select("ts", "close"), tz=TZ), title="SMA 24/96 long-short", id="sma")  # benchmark = buy & hold (a price frame works)
bt.show(only=["backtest_summary", "position"], prefix="sma:", label="SMA 24/96")  # backtest-only views (costs, turnover, position); the perf views are above
print(bt)

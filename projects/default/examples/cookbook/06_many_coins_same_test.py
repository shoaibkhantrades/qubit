"""Q: is "buy 24h after RSI(14) < 25" an effect across many coins, or one lucky coin?
Tools: qb.across (same function on every symbol, errors isolated, progress card) + BH-FDR across the symbols."""
import polars as pl

import qb

SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT", "DOGEUSDT", "ADAUSDT", "LTCUSDT", "NOPEUSDT"]  # NOPE: shows error isolation
START, END = "2023-01-01", "2025-01-01"


def test(df):
    df = df.with_columns(qb.ta.rsi("close", 14))
    return qb.study.event(df, pl.col("rsi_14") < 25, horizons=[24], min_gap=24)  # .summary() -> events, excess_24, p_24


def load(sym):  # stored data if present, else SYNTHETIC (one seed per symbol); NOPEUSDT has no data on purpose
    if sym == "NOPEUSDT":
        raise ValueError("no such symbol")
    return qb.study.data(sym, "1h", start=START, end=END, seed=sum(map(ord, sym)))[0]


res = qb.across(SYMBOLS, test, interval="1h", start=START, end=END, metric="excess_24", loader=load)
t = res.table.with_columns(q_24=pl.Series(qb.stats.bh_fdr(res.table["p_24"].fill_null(float("nan")).to_numpy())))
qb.show(res, title="RSI<25 -> next 24h, per symbol")
qb.table(t.select("symbol", "events", "excess_24", "p_24", "q_24", "error"), title="With BH q across symbols", id="q",
         formats={"excess_24": {"percent": 2}, "p_24": {"decimals": 4}, "q_24": {"decimals": 4}}, colors={"excess_24": "diverging"})
ok = t.filter(pl.col("error").is_null())
print(f"{(ok['excess_24'] > 0).sum()} of {ok.height} symbols positive; {(ok['q_24'] < 0.05).sum()} with q<0.05")

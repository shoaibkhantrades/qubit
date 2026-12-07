import numpy as np
import polars as pl
import qb

df = qb.data.synthetic(n=20000, seed=1, freq="1h")  # demo data, real edge noy


def make_sig(d):
    c = d["close"]
    return pl.Series(np.where((c > c.rolling_mean(50)).fill_null(False).to_numpy(), 1.0, -1.0))


sig = make_sig(df)
s = qb.size.vol_target(df, sig, target_vol=0.2, max_leverage=3)
print("capped_frac:", s.capped_frac, "| warmup bars:", s.n_warmup)

bt = qb.backtest(df, position=s.position, leverage=s.leverage, price="open")
qb.show(bt)

r = bt.returns
r = r["ret"] if isinstance(r, pl.DataFrame) else r
print("kelly:", qb.size.kelly_fraction(r))

chk = qb.check_lookahead(lambda d: qb.size.vol_target(d, make_sig(d)).position, df)
print("lookahead ok:", chk.ok)

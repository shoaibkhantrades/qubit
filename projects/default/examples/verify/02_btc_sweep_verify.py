"""Real data: SMA-cross sweep on BTCUSDT 1h -> qb.verify (DSR, PBO, walk-forward, Monte Carlo, ...) -> replay the chosen variant in full.
Needs stored data (qb.pull("BTCUSDT")); without it SYNTHETIC bars are used and the verdict only shows that the pipeline runs."""
import qb
from qb import nb
import numpy as np

df, src = qb.study.data("BTCUSDT", "1h", start="2021-01-01")
print(src)


@qb.kernel
def sma_cross(o, h, l, c, v, ts, fast, slow):
    f, s = nb.sma(c, fast), nb.sma(c, slow)
    out = np.zeros(len(c))
    for i in range(len(c)):
        if f[i] == f[i] and s[i] == s[i]:
            out[i] = 1.0 if f[i] > s[i] else -1.0
    return out


sw = qb.sweep(sma_cross, df, grid={"fast": range(2, 102), "slow": range(20, 420, 4)}, name="BTC SMA verify")  # 100 x 100 = 10,000 variants
v = qb.verify(sw, n_random=5000, n_mc=5000)  # best variant by Sharpe, judged against ALL 10,000 trials
print(f"{v.verdict}\n" + "\n".join(v.reasons))
qb.show(v, title="BTCUSDT SMA cross")
bt = sw.replay(0)  # the chosen variant in full: equity, trades, every performance view
qb.show(bt, title="best variant")

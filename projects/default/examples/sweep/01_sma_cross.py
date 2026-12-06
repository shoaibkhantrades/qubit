"""SMA cross sweep, BTCUSDT 1h, ~45k variants -> live progress card, then the sweep views (Overview / Landscape / Top). Real data if stored (qb.pull), else SYNTHETIC (clear message)."""
import numpy as np

import qb
from qb import nb

df, src = qb.study.data("BTCUSDT", "1h", start="2021-01-01")
print(src)


@qb.kernel
def sma_cross(o, h, l, c, v, ts, fast, slow):
    """Long when SMA(fast) > SMA(slow), short when below. The value at bar i uses bars <= i only (the engine executes it at the next open)."""
    f, s = nb.sma(c, fast), nb.sma(c, slow)
    out = np.zeros(len(c))
    for i in range(len(c)):
        if f[i] == f[i] and s[i] == s[i]:
            out[i] = 1.0 if f[i] > s[i] else -1.0
    return out


sw = qb.sweep(sma_cross, df, grid={"fast": range(2, 102), "slow": range(10, 510)}, where=lambda p: p["fast"] < p["slow"], name="BTC 1h SMA cross")
print(sw)
sw.show()
print(sw.top(5))  # next: v = qb.verify(sw)  (examples/verify/02_btc_sweep_verify.py)

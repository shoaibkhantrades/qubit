"""RSI mean reversion with the exits swept too: stop-loss / take-profit / trailing stop / max hold are engine risk parameters (None = off), not kernel code."""
import numpy as np

import qb
from qb import nb

df, src = qb.study.data("BTCUSDT", "1h", start="2021-01-01")
print(src)


@qb.kernel
def rsi_revert(o, h, l, c, v, ts, n, lo):
    """Long when RSI(n) < lo, short when RSI(n) > 100 - lo, otherwise flat (the engine's stops and max_hold close trades earlier)."""
    r = nb.rsi(c, n)
    out = np.zeros(len(c))
    for i in range(len(c)):
        if r[i] < lo:
            out[i] = 1.0
        elif r[i] > 100.0 - lo:
            out[i] = -1.0
    return out


sw = qb.sweep(rsi_revert, df, grid={"n": range(4, 31, 2), "lo": range(15, 41, 5)},
              risk={"sl_pct": [None, 0.01, 0.02, 0.04], "tp_pct": [None, 0.01, 0.02, 0.04], "trail_pct": [None, 0.02], "max_hold": [None, 12, 48]}, name="RSI mean reversion + exits")
print(sw)
sw.show()
print(sw.top(5))

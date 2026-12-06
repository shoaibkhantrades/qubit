"""Random search over a continuous/integer space (seeded, no duplicate integer combinations): 200k variants out of a space far too large for a grid."""
import numpy as np

import qb
from qb import nb

df, src = qb.study.data("BTCUSDT", "1h", start="2022-01-01")
print(src)


@qb.kernel
def zrev(o, h, l, c, v, ts, fast, slow, thr, mode):
    """z-score of the fast SMA against the slow SMA/std; mode 0 = mean reversion, 1 = momentum."""
    f, s, sd = nb.sma(c, fast), nb.sma(c, slow), nb.rolling_std(c, slow)
    out = np.zeros(len(c))
    for i in range(len(c)):
        if sd[i] == sd[i] and sd[i] > 0 and f[i] == f[i]:
            z = (f[i] - s[i]) / sd[i]
            if z > thr:
                out[i] = 1.0 if mode > 0.5 else -1.0
            elif z < -thr:
                out[i] = -1.0 if mode > 0.5 else 1.0
    return out


sw = qb.sweep(zrev, df, space={"fast": (3, 60, "int"), "slow": (20, 400, "int"), "thr": (0.1, 3.0, "float"), "mode": [0, 1]}, n=200_000, where=lambda p: p["fast"] < p["slow"],
              risk={"sl_pct": [None, 0.01, 0.03]}, seed=1, name="z-score random search")
print(sw)
sw.show()

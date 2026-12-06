"""Your idea as a sweep: trade the direction of the first 5m candle of each UTC day, with the hold length, an entry delay (extra bars waited after that candle closes),
stop-loss and take-profit swept. The day boundary comes from the timestamp (ts // 86400000): the kernel needs no calendar. The candle is known at its CLOSE; the engine
fills at the next open (delay=1), so there is no look-ahead."""
import numpy as np

import qb

df, src = qb.study.data("BTCUSDT", "5m", start="2024-01-01")
print(src)


@qb.kernel
def first_candle(o, h, l, c, v, ts, hold, lag):
    pos = np.zeros(len(c))
    day, d, start = -1, 0.0, 0
    for i in range(len(c)):
        if ts[i] // 86400000 != day:  # first bar of a new UTC day: its direction is known at ITS close (bar i)
            day, start = ts[i] // 86400000, i
            d = 1.0 if c[i] > o[i] else (-1.0 if c[i] < o[i] else 0.0)
        if d != 0.0 and i >= start + int(lag) and i < start + int(lag) + int(hold):
            pos[i] = d  # hold `hold` bars, starting `lag` bars after the first candle
    return pos


sw = qb.sweep(first_candle, df, grid={"hold": range(6, 289, 6), "lag": [0, 1, 2, 3, 6, 12]}, risk={"sl_pct": [None, 0.005, 0.01, 0.02], "tp_pct": [None, 0.01, 0.02]}, name="first 5m candle")
print(sw)
sw.show()
b = sw.best()
print({k: round(x, 4) if isinstance(x, float) else x for k, x in b.items() if k not in ("row", "stored")})
qb.text("Many variants were tried: the best Sharpe is selection-biased. Run `qb.verify(sw)` before believing it.", title="Caution", id="caution")

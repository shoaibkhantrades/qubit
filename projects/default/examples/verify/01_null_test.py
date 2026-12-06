"""Edge verification null test (Phase 6b): the most important validation of qb.verify.
1. Random walk (NO edge exists): sweep ~100k SMA-cross variants -> the "best" one still shows a high in-sample Sharpe,
   but DSR / PBO / walk-forward must say FAIL.
2. Planted edge (synthetic trend regimes): the same pipeline must say PASS.
3. False positive rate: how often the verdict says PASS on no-edge data (should be ~0).
All data here is SYNTHETIC: it proves the statistics, never a market edge."""
import time

import qb
from qb import jit
from qb.verify import false_positive_rate, null_test

BIG = jit.HAVE  # numba: full size; pure-Python mode: tiny sizes (slow)
N, BARS = (100_000, 17_520) if BIG else (200, 3000)

t = time.time()
v, pk = null_test(N, BARS, seed=0)
print(f"[{time.time() - t:.1f}s] numba={jit.HAVE}\n")
qb.show(v, title="NO edge (random walk)", id="null")

t = time.time()
ve, _ = null_test(N // 10, BARS, seed=0, edge=0.08)
print(f"[{time.time() - t:.1f}s]\n")
qb.show(ve, title="PLANTED edge", id="edge")

t = time.time()
tbl, rate = false_positive_rate(20 if BIG else 3, 2000 if BIG else 60, 8760 if BIG else 2500, n_random=300, n_mc=300)
qb.table(tbl, title=f"Verdict on {tbl.height} independent random walks (no edge)", tab="False positives")
print(f"[{time.time() - t:.1f}s] false positive rate (PASS on no-edge data): {rate:.0%} of {tbl.height} runs; FAIL {int((tbl['verdict'] == 'FAIL').sum())}, WARN {int((tbl['verdict'] == 'WARN').sum())}")

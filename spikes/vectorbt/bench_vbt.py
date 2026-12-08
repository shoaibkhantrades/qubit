"""M0a spike (THROWAWAY): vectorbt 1.0.0 sweep benchmark of G1 on the 3-year 1h data -> spikes/bench_vectorbt.json.
Grids: fast in [2..101] x slow in [20..20+k), k = 100 (10,000 variants) and k = 1,000 (100,000 variants), in batches of 1,000 columns.
Run: cd spikes/vectorbt && uv run python bench_vbt.py [--full] [--sample-batches N] [--batch 1000]
By default the 100,000 grid runs its first 10 batches and extrapolates (--full runs every batch); the 10,000 grid always runs in full."""
import argparse
import json
import platform
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from common import DATA_FILE, FEE_BPS, INIT_CASH, SPIKES, fail, grid_sizes, peak_rss_mb  # noqa: E402



def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--full", action="store_true", help="run every batch of the 100,000 grid (no extrapolation)")
    ap.add_argument("--sample-batches", type=int, default=10, help="batches of the 100,000 grid to time before extrapolating (default 10)")
    ap.add_argument("--batch", type=int, default=1_000, help="columns per batch (default 1000; lower it if RAM is short: ~4.5 GB peak at 1000 x 26k rows)")
    a = ap.parse_args()
    BATCH = a.batch
    if not DATA_FILE.exists():
        fail(f"{DATA_FILE} not found: run `uv run python spikes/export_data.py` from the repo root (Qubit env) first")
    import numpy as np
    import pandas as pd
    import vectorbt as vbt
    from vectorbt._engine import resolve_engine
    raw = pd.read_parquet(DATA_FILE)
    idx = pd.to_datetime(raw["ts"], unit="ms", utc=True)
    close, open_ = pd.Series(raw["close"].to_numpy(), idx), raw["open"].to_numpy()
    n = len(close)

    def mas(windows):  # plain pandas rolling means, one column per window
        return np.column_stack([close.rolling(w).mean().to_numpy() for w in windows])

    def run(fast_ma, slow_ma):
        """One batch: columns = (fast, slow) pairs. target known at close t, executed at open t+1, orders only on change."""
        tgt = np.sign(fast_ma - slow_ma)
        tgt[np.isnan(tgt)] = 0.0
        ex = np.vstack([np.zeros((1, tgt.shape[1])), tgt[:-1]])
        prev = np.vstack([np.zeros((1, tgt.shape[1])), ex[:-1]])
        size = np.where(ex != prev, ex, np.nan)
        pf = vbt.Portfolio.from_orders(close, size, size_type="targetpercent", direction="both", price=open_[:, None], fees=FEE_BPS / 1e4,
                                       init_cash=float(INIT_CASH), size_granularity=np.nan, freq="1h")
        return np.asarray(pf.total_return())

    t0 = time.perf_counter()
    run(mas([20, 21]), mas([50, 50]))  # numba compilation / warm-up, timed separately
    compile_s = time.perf_counter() - t0
    out = {"engine": "vectorbt", "engine_version": f"vectorbt {vbt.__version__}", "engine_resolved": resolve_engine(None), "python": platform.python_version(),
           "rows": n, "batch_cols": BATCH, "warmup_compile_s": round(compile_s, 3), "sizes": {},
           "notes": ["grid includes fast >= slow pairs (same grid as bench_native); per batch: signal matrix + Portfolio.from_orders + total_return()",
                     "peak_rss_mb: psutil (Windows peak working set; Linux ru_maxrss), cumulative over the process; null if psutil is missing",
                     "extrapolated_total_s = mean seconds per timed batch x number of batches (equals measured_s when every batch ran)"]}
    print(f"vectorbt {vbt.__version__} ({out['engine_resolved']}), {n:,} rows, warm-up/compile {compile_s:.2f} s")
    for total, (fast, slow) in grid_sizes().items():
        res = {"n_variants": total, "fast": [fast[0], fast[-1]], "slow": [slow[0], slow[-1]], "status": "ok"}
        try:
            pairs = np.array([(f, s) for f in fast for s in slow])
            fw, sw = np.unique(pairs[:, 0]), np.unique(pairs[:, 1])
            F, S = mas(fw), mas(sw)                                   # n x 100 and n x k, computed once
            fi, si = np.searchsorted(fw, pairs[:, 0]), np.searchsorted(sw, pairs[:, 1])
            nb = -(-total // BATCH)
            todo = nb if (total <= 10_000 or a.full) else min(nb, a.sample_batches)
            times, best = [], (-np.inf, None)
            for b in range(todo):
                sl = slice(b * BATCH, min((b + 1) * BATCH, total))
                t1 = time.perf_counter()
                tr = run(F[:, fi[sl]], S[:, si[sl]])
                times.append(time.perf_counter() - t1)
                j = int(np.nanargmax(tr))
                if tr[j] > best[0]:
                    best = (float(tr[j]), [int(x) for x in pairs[sl][j]])
                print(f"  {total:,}: batch {b + 1}/{todo} ({nb} total) {times[-1]:.2f} s")
            mean = float(np.mean(times))
            res.update(n_batches=nb, batches_run=todo, sec_per_batch_mean=round(mean, 3), sec_per_batch_min=round(min(times), 3), sec_per_batch_max=round(max(times), 3),
                       measured_s=round(sum(times), 2), extrapolated_total_s=round(mean * nb, 2), variants_per_s=round(BATCH / mean, 1),
                       extrapolated=todo < nb, best_total_return_in_run=best[0], best_fast_slow=best[1], peak_rss_mb=peak_rss_mb())
        except MemoryError as e:
            res.update(status="MemoryError", error=str(e), peak_rss_mb=peak_rss_mb())
        except Exception as e:
            res.update(status="error", error=f"{type(e).__name__}: {e}", peak_rss_mb=peak_rss_mb())
        out["sizes"][str(total)] = res
        print(f"{total:,} variants: {res['status']}" + (f", {res['extrapolated_total_s']} s total ({'extrapolated' if res['extrapolated'] else 'measured'}), "
                                                         f"{res['variants_per_s']:,} variants/s, peak RSS {res['peak_rss_mb']} MB" if res["status"] == "ok" else f" {res.get('error')}"))
    path = SPIKES / "bench_vectorbt.json"
    path.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(f"wrote {path}")
    if any(r["status"] != "ok" for r in out["sizes"].values()):
        sys.exit(2)


if __name__ == "__main__":
    main()

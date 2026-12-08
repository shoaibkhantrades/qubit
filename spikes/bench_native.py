"""M0a spike (THROWAWAY): Qubit native qb.sweep benchmark of G1 grids -> spikes/bench_native.json.
Runs: 10,000 and 100,000 variants with bench=True (engine timing only, nothing stored), then 10,000 with returns="top" (a REAL sweep: stored in
the sweep store + one trial-ledger record; a re-run may load it from the store instead of recomputing, flagged `maybe_cached`).
Run in the Qubit env from the repo root: uv run python spikes/bench_native.py
qb.sweep(strat, data, grid=..., cost=..., delay=1, returns=..., bench=...): strat = @qb.kernel f(o,h,l,c,v,ts,p0,...) -> target position array."""
import inspect
import json
import platform
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import DATA_FILE, FEE_BPS, LEVERAGE, SLIPPAGE_BPS, SPIKES, fail, grid_sizes, peak_rss_mb  # noqa: E402

import numpy as np  # noqa: E402
import qb  # noqa: E402


@qb.kernel
def g1_kernel(o, h, l, c, v, ts, fast, slow):
    """G1 target known at the close of bar t: sign(SMA_fast - SMA_slow) on close, 0 until both windows are full.
    Running sums (O(n) per variant); the engine fills it at the open of t+delay."""
    n, f, s = len(c), int(fast), int(slow)
    out = np.zeros(n)
    sf = 0.0
    ss = 0.0
    for i in range(n):
        sf += c[i]
        ss += c[i]
        if i >= f:
            sf -= c[i - f]
        if i >= s:
            ss -= c[i - s]
        if i >= f - 1 and i >= s - 1:
            d = sf / f - ss / s
            out[i] = 1.0 if d > 0 else (-1.0 if d < 0 else 0.0)
    return out


def main():
    if not DATA_FILE.exists():
        fail(f"{DATA_FILE} not found: run `uv run python spikes/export_data.py` first")
    import polars as pl
    fn = getattr(sys.modules.get("qb.sweep"), "sweep", None) or qb.sweep   # qb.sweep is a callable module: inspect the real function
    sig = inspect.signature(fn)
    print(f"qb.sweep{sig}")
    out = {"engine": "native", "python": platform.python_version(), "sweep_signature": f"qb.sweep{sig}", "kernel": "spikes/bench_native.py:g1_kernel (@qb.kernel)",
           "cost": {"fee_bps": FEE_BPS, "slippage_bps": SLIPPAGE_BPS}, "runs": {},
           "notes": ["same grids as bench_vbt (fast 2..101 x slow 20..20+k, fast >= slow pairs included, no where=)",
                     "kernel: running-sum SMAs (O(n) per variant); vectorbt side uses pandas rolling means computed once per batch",
                     "first run includes numba compilation of g1_kernel and the engine (warm-up not separated)",
                     "variants_per_s = n_variants / wall-clock seconds of the whole qb.sweep call"]}
    try:
        import importlib.metadata as md
        out["engine_version"] = f"qubit {md.version('qubit')}"
    except Exception:
        out["engine_version"] = "qubit unknown"
    df = pl.read_parquet(DATA_FILE).with_columns(pl.from_epoch("ts", time_unit="ms").dt.replace_time_zone("UTC").alias("ts"))
    out["rows"] = df.height
    plan = [(f"{n}_bench", n, {"bench": True}) for n in grid_sizes()] + [("10000_returns_top", 10_000, {"returns": "top"})]
    ok = True
    for label, n, kw in plan:
        fast, slow = grid_sizes()[n]
        rec = {"n_variants": n, "kwargs": dict(kw), "status": "ok"}
        t0 = time.perf_counter()
        try:
            res = qb.sweep(g1_kernel, df, grid={"fast": fast, "slow": slow}, cost={"fee_bps": FEE_BPS, "slippage_bps": SLIPPAGE_BPS},
                           delay=1, sizing="compound", leverage=LEVERAGE, name=f"m0a_spike_{label}", **kw)
            s = time.perf_counter() - t0
            rec.update(seconds=round(s, 3), variants_per_s=round(n / s, 1), result_type=type(res).__name__, peak_rss_mb=peak_rss_mb())
            if label.endswith("returns_top") and s < 1.0:
                rec["maybe_cached"] = "finished in < 1 s: probably loaded from the sweep store (re-run); delete that sweep to time a fresh run"
        except MemoryError as e:
            ok = False
            rec.update(status="MemoryError", error=str(e), seconds=round(time.perf_counter() - t0, 3), peak_rss_mb=peak_rss_mb())
        except Exception as e:
            ok = False
            rec.update(status="error", error=f"{type(e).__name__}: {e}", traceback=traceback.format_exc(limit=8).splitlines()[-14:])
            print("\n".join(rec["traceback"]), file=sys.stderr)
        out["runs"][label] = rec
        print(f"{label}: {rec['status']}" + (f", {rec['seconds']} s, {rec['variants_per_s']:,} variants/s, peak RSS {rec['peak_rss_mb']} MB"
                                              if rec["status"] == "ok" else f": {rec.get('error')}"))
    path = SPIKES / "bench_native.json"
    path.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(f"wrote {path}")
    if not ok:
        print("ERROR: at least one native sweep failed; paste the lines above", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()

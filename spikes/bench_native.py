"""M0a spike (THROWAWAY): Qubit native qb.sweep benchmark of G1 grids -> spikes/bench_native.json.
Runs: 10,000 and 100,000 variants with bench=True (timing only), then 10,000 with returns="top" (a REAL sweep: it is stored in the
sweep store and adds one trial-ledger record; a re-run may load it from the store instead of recomputing, see `maybe_cached`).
Run in the Qubit env from the repo root: uv run python spikes/bench_native.py [--kernel NAME] [--fast-key fast] [--slow-key slow]
qb/sweep.py was not available when this was written: the call is built from inspect.signature(qb.sweep) at run time, the signature and
docstring head are saved in the JSON, and any failure is reported (exit code 2) instead of guessed around."""
import argparse
import inspect
import json
import platform
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import DATA_FILE, FEE_BPS, SLIPPAGE_BPS, SPIKES, fail, grid_sizes, peak_rss_mb  # noqa: E402


def find_kernels(qb):
    """Names of built-in sweep kernels, from whatever registry the installed qb exposes (best effort)."""
    import importlib
    names = set()
    for modname in ("qb.kernels", "qb.sweep", "qb.engine"):
        try:
            m = importlib.import_module(modname)
        except Exception:
            continue
        for attr in ("KERNELS", "kernels", "REGISTRY", "registry", "_KERNELS"):
            reg = getattr(m, attr, None)
            if isinstance(reg, dict):
                names |= {str(k) for k in reg}
            elif callable(reg) and attr == "kernels":
                try:
                    r = reg()
                    names |= {str(k) for k in (r if not hasattr(r, "columns") else r[r.columns[0]])}
                except Exception:
                    pass
    return sorted(names)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--kernel", help="built-in kernel name for an SMA(fast)/SMA(slow) cross, long AND short (auto-detected if omitted)")
    ap.add_argument("--fast-key", default="fast", help="grid key of the kernel's fast window (default fast)")
    ap.add_argument("--slow-key", default="slow", help="grid key of the kernel's slow window (default slow)")
    a = ap.parse_args()
    if not DATA_FILE.exists():
        fail(f"{DATA_FILE} not found: run `uv run python spikes/export_data.py` first")
    import polars as pl
    import qb
    sig = inspect.signature(qb.sweep)
    params = sig.parameters
    doc = (inspect.getdoc(qb.sweep) or "").splitlines()[:12]
    print(f"qb.sweep{sig}")
    kernels = find_kernels(qb)
    kernel = a.kernel or next((k for k in kernels if "sma" in k.lower() and "cross" in k.lower()), None) \
        or next((k for k in kernels if "cross" in k.lower()), None)
    out = {"engine": "native", "python": platform.python_version(), "sweep_signature": f"qb.sweep{sig}", "sweep_doc_head": doc,
           "kernels_found": kernels, "kernel": kernel, "runs": {},
           "notes": ["same grids as bench_vbt (fast 2..101 x slow 20..20+k, fast >= slow pairs included)",
                     "CHECK: the kernel must be the same G1 (SMA cross on close, long AND short, fill at the next open); this script cannot verify it",
                     "variants_per_s = n_variants / seconds (wall clock of the whole qb.sweep call)"]}
    try:
        import importlib.metadata as md
        out["engine_version"] = f"qubit {md.version('qubit')}"
    except Exception:
        out["engine_version"] = "qubit unknown"
    if kernel is None:
        out["error"] = f"no SMA-cross kernel found (registry: {kernels or 'none found'}); pass --kernel NAME"
        (SPIKES / "bench_native.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
        fail(out["error"] + f"\nsignature: qb.sweep{sig}\n" + "\n".join(doc), 2)
    df = pl.read_parquet(DATA_FILE).with_columns(pl.from_epoch("ts", time_unit="ms").dt.replace_time_zone("UTC").alias("ts"))
    out["rows"] = df.height
    names = list(params)
    kname = next((p for p in ("kernel", "strategy", "fn", "signal") if p in params), None)

    def call(grid, **kw):
        args, kwargs = [df], {"grid": grid, **kw}
        if kname:
            kwargs[kname] = kernel
        else:
            args.append(kernel)              # second positional parameter
        if "cost" in params:
            kwargs["cost"] = {"fee_bps": FEE_BPS, "slippage_bps": SLIPPAGE_BPS}
        unknown = [k for k in kwargs if k not in params and not any(p.kind == p.VAR_KEYWORD for p in params.values())]
        if unknown:
            raise TypeError(f"qb.sweep has no parameter(s) {unknown}; parameters are {names}")
        return qb.sweep(*args, **kwargs)

    plan = [(f"{n}_bench", n, {"bench": True}) for n in grid_sizes()] + [("10000_returns_top", 10_000, {"returns": "top"})]
    ok = True
    for label, n, kw in plan:
        fast, slow = grid_sizes()[n]
        rec = {"n_variants": n, "kwargs": {k: v for k, v in kw.items()}, "status": "ok"}
        t0 = time.perf_counter()
        try:
            res = call({a.fast_key: fast, a.slow_key: slow}, **kw)
            s = time.perf_counter() - t0
            rec.update(seconds=round(s, 3), variants_per_s=round(n / s, 1), result_type=type(res).__name__, peak_rss_mb=peak_rss_mb())
            if label.endswith("returns_top") and s < 1.0:
                rec["maybe_cached"] = "finished in < 1 s: probably loaded from the sweep store (re-run); delete that sweep to time a fresh run"
        except MemoryError as e:
            ok = False
            rec.update(status="MemoryError", error=str(e), seconds=round(time.perf_counter() - t0, 3), peak_rss_mb=peak_rss_mb())
        except Exception as e:
            ok = False
            rec.update(status="error", error=f"{type(e).__name__}: {e}", traceback=traceback.format_exc(limit=6).splitlines()[-12:])
        out["runs"][label] = rec
        print(f"{label}: {rec['status']}" + (f", {rec['seconds']} s, {rec['variants_per_s']:,} variants/s, peak RSS {rec['peak_rss_mb']} MB"
                                              if rec["status"] == "ok" else f": {rec.get('error')}"))
    path = SPIKES / "bench_native.json"
    path.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(f"wrote {path}")
    if not ok:
        print("ERROR: at least one native sweep failed; paste the lines above (incl. the qb.sweep signature)", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()

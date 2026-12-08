"""M0b spike (THROWAWAY): NautilusTrader timings for G1 -> spikes/bench_nautilus.json. Run: uv run python bench_nautilus.py
All backtests use the next_open variant of run_nautilus.py (bars + open quotes). Sweep timings exclude report / trade-list extraction."""
import json
import multiprocessing as mp
import shutil
import sys
import time
import traceback
from concurrent.futures import ProcessPoolExecutor

import run_nautilus as rn          # also puts spikes/ on sys.path
import common

PARAMS = [(10 + 2 * i, 30 + 4 * i) for i in range(20)]      # (fast, slow); index 5 is G1 (20, 50)
PROCS = 4
OUT = common.SPIKES / "bench_nautilus.json"
BENCH_CATALOG = rn.HERE / "_catalog_bench"
_W = {}


def setup():
    """Load bars from the catalog written by this script and build the open quotes."""
    instrument = rn.make_instrument()
    bars = rn.read_bars(instrument, BENCH_CATALOG)
    ticks = rn.open_ticks(bars, instrument)
    return instrument, bars, ticks


def one(engine, instrument, fast, slow, reset):
    """One backtest -> (final balance, orders). reset=True: reuse the engine (data stays loaded)."""
    if reset:
        engine.reset()
        engine.trader.clear_strategies()
    strategy, _ = rn.run_once(engine, instrument, "next_open", fast, slow)
    return engine.cache.account_for_venue(rn.VENUE).balance_total(rn.USDT).as_double(), len(strategy.signal_of)


def worker_init(barrier):
    try:
        instrument, bars, ticks = setup()
        _W.update(instrument=instrument, engine=rn.make_engine(instrument, [bars, ticks], "next_open"), used=False)
    except Exception:
        _W["error"] = traceback.format_exc()
    barrier.wait(900)


def worker_run(p):
    if "error" in _W:
        raise RuntimeError(_W["error"])
    out = one(_W["engine"], _W["instrument"], *p, reset=_W["used"])
    _W["used"] = True
    return out, common.peak_rss_mb()


def noop():
    return None


def entry(n, seconds, extrapolated=False, **more):
    return {"status": "ok", "n_variants": n, "seconds": round(seconds, 4), "extrapolated": extrapolated,
            **({"extrapolated_total_s": round(seconds, 2)} if extrapolated else {}), "variants_per_s": n / seconds, "peak_rss_mb": common.peak_rss_mb(), **more}


def main():
    d = rn.load_data()
    res = {"engine": "nautilus", "engine_version": rn.VERSION, "rows": len(d["ts"]), "cpu_count": mp.cpu_count(), "runs": {}}
    state = {}

    def step(label, n, fn):
        print(f"[{label}] ...", flush=True)
        try:
            fn()
        except Exception as e:
            traceback.print_exc()
            res["runs"][label] = {"status": "error", "n_variants": n, "error": repr(e)}
        OUT.write_text(json.dumps(res, indent=1), encoding="utf-8")

    def convert():
        t0 = time.perf_counter()
        _, stats = rn.build_catalog(d, rn.make_instrument(), BENCH_CATALOG)
        res["conversion"] = stats
        res["runs"]["convert + catalog write"] = {"status": "ok", "n_variants": 0, "seconds": round(stats["wrangle_s"] + stats["catalog_write_s"], 4),
                                                  "peak_rss_mb": common.peak_rss_mb(), "total_with_read_back_s": round(time.perf_counter() - t0, 4)}

    def single():
        t0 = time.perf_counter()
        instrument, bars, ticks = setup()
        res["load_catalog_and_ticks_s"] = round(time.perf_counter() - t0, 4)
        state.update(instrument=instrument, bars=bars, ticks=ticks)
        build, run, report = [], [], []
        for _ in range(3):
            t0 = time.perf_counter()
            engine = rn.make_engine(instrument, [bars, ticks], "next_open")
            t1 = time.perf_counter()
            strategy, seconds = rn.run_once(engine, instrument, "next_open")
            t2 = time.perf_counter()
            rn.extract(engine, strategy, d, "next_open")
            t3 = time.perf_counter()
            engine.dispose()
            build.append(t1 - t0), run.append(seconds), report.append(t3 - t2)
        res.update(engine_build_s=round(min(build), 4), single_run_s=round(min(run), 4), report_extract_s=round(min(report), 4))
        res["runs"]["single run (best of 3)"] = entry(1, min(run))

    def serial():
        instrument = state["instrument"]
        engine = rn.make_engine(instrument, [state["bars"], state["ticks"]], "next_open")
        first = one(engine, instrument, *PARAMS[0], reset=False)
        again = one(engine, instrument, *PARAMS[0], reset=True)
        reuse = first == again
        res["reuse"] = "engine.reset + clear_strategies" if reuse else f"fresh engine per run (reset changed the result: {first} vs {again})"
        t0, outs = time.perf_counter(), []
        for p in PARAMS:
            if reuse:
                outs.append(one(engine, instrument, *p, reset=True))
            else:
                fresh = rn.make_engine(instrument, [state["bars"], state["ticks"]], "next_open")
                outs.append(one(fresh, instrument, *p, reset=False))
                fresh.dispose()
        total = time.perf_counter() - t0
        engine.dispose()
        state["serial"] = outs
        orders = [o[1] for o in outs]      # run time grows with the number of orders, so per_run_s is the mean over PARAMS, not the G1 time
        res.update(per_run_s=round(total / len(PARAMS), 4), orders_per_run=f"{min(orders)}..{max(orders)}")
        res["runs"]["20 runs, 1 process"] = entry(len(PARAMS), total)
        for n in (1_000, 10_000):
            res["runs"][f"{n:,} runs, 1 process"] = entry(n, total / len(PARAMS) * n, True)

    def parallel():
        ctx = mp.get_context("spawn")
        barrier = ctx.Barrier(PROCS + 1)
        t0 = time.perf_counter()
        with ProcessPoolExecutor(PROCS, mp_context=ctx, initializer=worker_init, initargs=(barrier,)) as pool:
            warm = [pool.submit(noop) for _ in range(PROCS)]
            barrier.wait(900)
            t1 = time.perf_counter()
            outs = list(pool.map(worker_run, PARAMS))
            t2 = time.perf_counter()
            [f.result() for f in warm]
        startup, compute = t1 - t0, t2 - t1
        rss = max(r for _, r in outs if r is not None) if any(r for _, r in outs) else None
        same = [o for o, _ in outs] == state.get("serial")
        res.update(parallel_startup_s=round(startup, 3), parallel_same_results_as_serial=same)
        res["runs"][f"20 runs, {PROCS} processes (compute only)"] = entry(len(PARAMS), compute) | {"peak_rss_mb": rss}
        res["runs"][f"20 runs, {PROCS} processes (incl. startup)"] = entry(len(PARAMS), startup + compute) | {"peak_rss_mb": rss}
        if "per_run_s" in res:
            serial_s = res["runs"]["20 runs, 1 process"]["seconds"]
            res["speedup_4_procs"] = f"{serial_s / compute:.2f}x compute only, {serial_s / (startup + compute):.2f}x incl. startup"
            for n in (1_000, 10_000):
                res["runs"][f"{n:,} runs, {PROCS} processes"] = entry(n, startup + compute / len(PARAMS) * n, True) | {"peak_rss_mb": rss}
        if not same:
            raise RuntimeError("parallel results differ from the serial results (or the serial step failed)")

    step("convert + catalog write", 0, convert)
    step("single run (best of 3)", 1, single)
    step("20 runs, 1 process", len(PARAMS), serial)
    step(f"20 runs, {PROCS} processes", len(PARAMS), parallel)
    shutil.rmtree(BENCH_CATALOG, ignore_errors=True)
    print(json.dumps(res, indent=1))
    bad = [k for k, r in res["runs"].items() if r["status"] != "ok"]
    if bad:
        common.fail(f"failed steps: {bad} (details above and in {OUT.name})")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except BaseException as e:                       # BaseException: Rust panics surface outside Exception
        traceback.print_exc()
        common.fail(f"bench_nautilus failed: {e!r}")

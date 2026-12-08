"""M0a spike (THROWAWAY): compare result_*.json / bench_*.json in spikes/. Standard library only (any Python 3.8+).
Run from the repo root: uv run python spikes/compare.py"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOUR = 3_600_000


def iso(ms):
    return "-" if ms is None else datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M")


def fmt(v, spec="+.6f"):
    return "-" if v is None else format(v, spec) if isinstance(v, (int, float)) else str(v)


def table(rows, head):
    w = [max(len(str(r[i])) for r in [head] + rows) for i in range(len(head))]
    line = lambda r: "  ".join(str(c).rjust(w[i]) if i else str(c).ljust(w[i]) for i, c in enumerate(r))
    print(line(head))
    print("  ".join("-" * x for x in w))
    for r in rows:
        print(line(r))


def match(a, b, tol):
    """Greedy one-to-one match of trades a -> b on side and |entry_ts diff| <= tol. Returns (#matched, unmatched a, unmatched b)."""
    pool = {}
    for i, t in enumerate(b):
        pool.setdefault(t["side"], []).append((t["entry_ts_ms"], i))
    used, m = set(), 0
    for t in a:
        best = min(((abs(ts - t["entry_ts_ms"]), i) for ts, i in pool.get(t["side"], []) if i not in used and abs(ts - t["entry_ts_ms"]) <= tol), default=None)
        if best is not None:
            used.add(best[1])
            m += 1
    return m, len(a) - m, len(b) - m


def main():
    res = {p.stem[7:]: json.loads(p.read_text(encoding="utf-8")) for p in sorted(HERE.glob("result_*.json"))}
    bench = {p.stem[6:]: json.loads(p.read_text(encoding="utf-8")) for p in sorted(HERE.glob("bench_*.json"))}
    if not res and not bench:
        print(f"ERROR: no result_*.json / bench_*.json in {HERE}: run the steps in spikes/README.md first", file=sys.stderr)
        sys.exit(1)
    nat, vb = res.get("native"), res.get("vectorbt")
    print("== G1 single run (SMA20/50, fill at open t+1, 4 bps/side, BTCUSDT um 1h) ==")
    for name, r in res.items():
        print(f"{name}: {r['engine_version']} | python {r['python']} | rows {r['rows']:,} | {iso(r['first_ts_ms'])} .. {iso(r['last_ts_ms'])} UTC")
    if nat and vb and (nat["rows"], nat["first_ts_ms"], nat["last_ts_ms"]) != (vb["rows"], vb["first_ts_ms"], vb["last_ts_ms"]):
        print("WARNING: the engines did not see the same data (rows / first / last differ)")
    keys = list(res)
    close_mark = lambda r: r.get("total_return_close_marked", r["total_return"] if r.get("marked_at") == "close" else None)
    open_mark = lambda r: r.get("total_return_open_marked", r["total_return"] if r.get("marked_at") == "open" else None)
    rows = [["total_return (as reported)"] + [fmt(res[k]["total_return"]) for k in keys],
            ["  marked at", *[res[k].get("marked_at", "?") for k in keys]],
            ["total_return marked at last close", *[fmt(close_mark(res[k])) for k in keys]],
            ["total_return marked at last open", *[fmt(open_mark(res[k])) for k in keys]],
            ["final_equity_ratio", *[fmt(res[k]["final_equity_ratio"], ".6f") for k in keys]],
            ["n_trades", *[res[k]["n_trades"] for k in keys]],
            ["runtime_s (single run)", *[fmt(res[k]["runtime_s"], ".4f") for k in keys]],
            ["first trade entry (UTC)", *[iso(res[k]["first3_trades"][0]["entry_ts_ms"]) if res[k]["first3_trades"] else "-" for k in keys]],
            ["first trade side / entry_px", *[f"{t['side']:+d} / {t['entry_px']:.2f}" if (t := (res[k]["first3_trades"] or [None])[0]) else "-" for k in keys]]]
    ref = (nat or vb or {}).get("reference", {})
    for k in ("rebalanced_open", "rebalanced_close", "hold_units_open", "hold_units_close"):
        if k in ref:
            rows.append([f"reference {k}", *[fmt(res[x].get("reference", {}).get(k)) for x in keys]])
    table(rows, ["metric", *keys])
    if nat and vb:
        print("\n== native vs vectorbt ==")
        d = lambda a, b: "-" if a is None or b is None else f"{abs(a - b):.3e}"
        m0, na0, nb0 = match(nat["trades"], vb["trades"], 0)
        m1, na1, nb1 = match(nat["trades"], vb["trades"], HOUR)
        same = [(a, b) for a, b in zip(nat["trades"], vb["trades"]) if a["entry_ts_ms"] == b["entry_ts_ms"] and a["side"] == b["side"]]
        px = max((abs(a["entry_px"] / b["entry_px"] - 1) for a, b in same), default=None)
        table([["|diff| total_return as reported (different marks!)", d(nat["total_return"], vb["total_return"])],
               ["|diff| total_return, both marked at last close", d(close_mark(nat), close_mark(vb))],
               ["|diff| total_return, both marked at last open", d(open_mark(nat), open_mark(vb))],
               ["|diff| final_equity_ratio", d(nat["final_equity_ratio"], vb["final_equity_ratio"])],
               ["|diff| n_trades", abs(nat["n_trades"] - vb["n_trades"])],
               ["trades matched exactly (entry_ts + side)", f"{m0} of {nat['n_trades']} / {vb['n_trades']}"],
               ["  unmatched native / vectorbt (exact)", f"{na0} / {nb0}"],
               ["trades matched with 1-bar tolerance", f"{m1} (extra {m1 - m0} only within 1 bar)"],
               ["  unmatched native / vectorbt (1 bar)", f"{na1} / {nb1}"],
               ["max rel entry_px diff (index-aligned exact matches)", fmt(px, ".2e")],
               ["last trade exit_px native / vectorbt", f"{nat['trades'][-1]['exit_px']:.2f} / {vb['trades'][-1]['exit_px']:.2f}" if nat["trades"] and vb["trades"] else "-"]],
              ["check", "value"])
    print("\n== bar timestamp convention (ts = bar OPEN time) ==")
    for k, r in res.items():
        t = r["first3_trades"][0] if r["first3_trades"] else None
        exp, sb = r.get("expected_first_entry_ts_ms"), r.get("first_signal_bar_ts_ms")
        if t is None or exp is None:
            print(f"{k}: no trade / no signal info")
            continue
        off = (t["entry_ts_ms"] - sb) / HOUR
        verdict = "YES: entry stamped with the open time of bar t+1" if t["entry_ts_ms"] == exp else f"NO: entry is {off:+g} bars from the signal bar"
        print(f"{k}: signal bar t {iso(sb)}, first entry {iso(t['entry_ts_ms'])}, open of t+1 {iso(exp)} -> {verdict}")
    if bench:
        print("\n== sweep benchmarks (G1 grid fast 2..101 x slow 20..20+k) ==")
        rows = []
        for name, b in bench.items():
            for label, r in (b.get("sizes") or b.get("runs") or {}).items():
                sec = r.get("extrapolated_total_s", r.get("seconds"))
                how = "extrapolated" if r.get("extrapolated") else "measured" if r.get("status") == "ok" else r.get("status")
                rows.append([name, label, f"{r.get('n_variants', 0):,}", r.get("status"), fmt(sec, ",.2f"), how, fmt(r.get("variants_per_s"), ",.1f"), fmt(r.get("peak_rss_mb"), ",.0f")])
            if b.get("error"):
                rows.append([name, "-", "-", "error", "-", "see below", "-", "-"])
        table(rows, ["engine", "run", "variants", "status", "seconds", "how", "variants/s", "peak RSS MB"])
        for name, b in bench.items():
            extra = [f"{k}={b[k]}" for k in ("engine_version", "engine_resolved", "warmup_compile_s", "kernel", "sweep_signature") if b.get(k) is not None]
            print(f"{name}: " + ", ".join(extra))
            if b.get("error"):
                print(f"  error: {b['error']}")
            for label, r in (b.get("sizes") or b.get("runs") or {}).items():
                if r.get("status") != "ok" or r.get("maybe_cached"):
                    print(f"  {label}: {r.get('error') or r.get('maybe_cached')}")
    print("\n== notes ==")
    for k, r in res.items():
        for n in r.get("notes", []):
            print(f"[{k}] {n}")


if __name__ == "__main__":
    main()

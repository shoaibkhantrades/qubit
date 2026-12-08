"""M0a / M0b spike (THROWAWAY): compare result_*.json / bench_*.json in spikes/. Standard library only (any Python 3.8+).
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


ENGINES = ["native", "vectorbt", "nautilus"]
MISSING = "missing"


def load(pattern, skip):
    out = {}
    for p in sorted(HERE.glob(pattern)):
        try:
            out[p.stem[skip:]] = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            print(f"ERROR: cannot read {p}: {e}", file=sys.stderr)
            sys.exit(1)
    return out


def close_mark(r):
    return r.get("total_return_close_marked", r["total_return"] if r.get("marked_at") == "close" else None)


def open_mark(r):
    return r.get("total_return_open_marked", r["total_return"] if r.get("marked_at") == "open" else None)


def first_trade(r):
    return (r["first3_trades"] or [None])[0]


def versus(nat, other):
    """One column of the 'vs native' table."""
    if not nat or not other:
        return [MISSING] * 12
    d = lambda a, b: "-" if a is None or b is None else f"{abs(a - b):.3e}"
    m0, na0, nb0 = match(nat["trades"], other["trades"], 0)
    m1, na1, nb1 = match(nat["trades"], other["trades"], HOUR)
    by_key = {(t["entry_ts_ms"], t["side"]): t for t in other["trades"]}
    same = [(a, by_key[k]) for a in nat["trades"] if (k := (a["entry_ts_ms"], a["side"])) in by_key]
    px = max((abs(a["entry_px"] / b["entry_px"] - 1) for a, b in same), default=None)
    return [d(nat["total_return"], other["total_return"]), d(close_mark(nat), close_mark(other)), d(open_mark(nat), open_mark(other)),
            d(nat["final_equity_ratio"], other["final_equity_ratio"]), abs(nat["n_trades"] - other["n_trades"]),
            f"{m0} of {nat['n_trades']} / {other['n_trades']}", f"{na0} / {nb0}", na0 + nb0, f"{m1} (extra {m1 - m0} only within 1 bar)", f"{na1} / {nb1}",
            fmt(px, ".2e"), f"{nat['trades'][-1]['exit_px']:.2f} / {other['trades'][-1]['exit_px']:.2f}" if nat["trades"] and other["trades"] else "-"]


def main():
    res, bench = load("result_*.json", 7), load("bench_*.json", 6)
    if not res and not bench:
        print(f"ERROR: no result_*.json / bench_*.json in {HERE}: run the steps in spikes/README.md first", file=sys.stderr)
        sys.exit(1)
    keys = ENGINES + [k for k in res if k not in ENGINES]
    nat = res.get("native")
    print("== G1 single run (SMA20/50, fill at open t+1, 4 bps/side, BTCUSDT um 1h) ==")
    for name in keys:
        r = res.get(name)
        print(f"{name}: {r['engine_version']} | python {r['python']} | rows {r['rows']:,} | {iso(r['first_ts_ms'])} .. {iso(r['last_ts_ms'])} UTC" if r else f"{name}: {MISSING}")
    if len({(r["rows"], r["first_ts_ms"], r["last_ts_ms"]) for r in res.values()}) > 1:
        print("WARNING: the engines did not see the same data (rows / first / last differ)")
    row = lambda label, f: [label, *[f(res[k]) if k in res else MISSING for k in keys]]
    rows = [row("total_return (as reported)", lambda r: fmt(r["total_return"])),
            row("  marked at", lambda r: r.get("marked_at", "?")),
            row("total_return marked at last close", lambda r: fmt(close_mark(r))),
            row("total_return marked at last open", lambda r: fmt(open_mark(r))),
            row("final_equity_ratio", lambda r: fmt(r["final_equity_ratio"], ".6f")),
            row("n_trades", lambda r: r["n_trades"]),
            row("runtime_s (single run)", lambda r: fmt(r["runtime_s"], ".4f")),
            row("first trade entry (UTC)", lambda r: iso(t["entry_ts_ms"]) if (t := first_trade(r)) else "-"),
            row("first trade side / entry_px", lambda r: f"{t['side']:+d} / {t['entry_px']:.2f}" if (t := first_trade(r)) else "-")]
    for k in ("rebalanced_open", "rebalanced_close", "hold_units_open", "hold_units_close"):
        if any(k in r.get("reference", {}) for r in res.values()):
            rows.append(row(f"reference {k}", lambda r: fmt(r.get("reference", {}).get(k))))
    table(rows, ["metric", *keys])
    print("\n== vs native ==")
    others = [k for k in keys if k != "native"]
    labels = ["|diff| total_return as reported (marks may differ!)", "|diff| total_return, both marked at last close", "|diff| total_return, both marked at last open",
              "|diff| final_equity_ratio", "|diff| n_trades", "trades matched exactly (entry_ts + side)", "  unmatched native / other (exact)",
              "trade mismatch count vs native (exact, both sides)", "trades matched with 1-bar tolerance", "  unmatched native / other (1 bar)",
              "max rel entry_px diff (exact matches)", "last trade exit_px native / other"]
    cols = [versus(nat, res.get(k)) for k in others]
    table([[label, *[c[i] for c in cols]] for i, label in enumerate(labels)], ["check", *others])
    print("\n== fill-price convention ==")
    for k in keys:
        r = res.get(k)
        print(f"{k}: " + (MISSING if not r else r.get("fill_convention", "not recorded in the result json (intended: open of t+1; see entry_px diff above)")))
        for name, v in (r or {}).get("variants", {}).items():
            print(f"  variant {name}: " + (f"error {v['error']}" if "error" in v else
                  f"total_return(close) {fmt(v['total_return_close_marked'])}, trades {v['n_trades']}, rejected orders {v['rejected_orders']}, {v['runtime_s']:.3f} s"
                  + (f", |diff| vs native {abs(v['total_return_close_marked'] - close_mark(nat)):.3e}" if nat and close_mark(nat) is not None else "")))
    print("\n== bar timestamp convention (ts = bar OPEN time) ==")
    for k in keys:
        if k not in res:
            print(f"{k}: {MISSING}")
            continue
        r = res[k]
        t = first_trade(r)
        exp, sb = r.get("expected_first_entry_ts_ms"), r.get("first_signal_bar_ts_ms")
        if t is None or exp is None:
            print(f"{k}: no trade / no signal info")
            continue
        off = (t["entry_ts_ms"] - sb) / HOUR
        verdict = "YES: entry stamped with the open time of bar t+1" if t["entry_ts_ms"] == exp else f"NO: entry is {off:+g} bars from the signal bar"
        print(f"{k}: signal bar t {iso(sb)}, first entry {iso(t['entry_ts_ms'])}, open of t+1 {iso(exp)} -> {verdict}")
    if bench:
        print("\n== sweep benchmarks (native / vectorbt: grid fast 2..101 x slow 20..20+k; nautilus: 20 (fast, slow) pairs, then extrapolated) ==")
        rows = []
        for name, b in bench.items():
            for label, r in (b.get("sizes") or b.get("runs") or {}).items():
                sec = r.get("extrapolated_total_s", r.get("seconds"))
                how = "extrapolated" if r.get("extrapolated") else "measured" if r.get("status") == "ok" else r.get("status")
                rows.append([name, label, f"{r.get('n_variants', 0):,}", r.get("status"), fmt(sec, ",.2f"), how, fmt(r.get("variants_per_s"), ",.1f"), fmt(r.get("peak_rss_mb"), ",.0f")])
            if b.get("error"):
                rows.append([name, "-", "-", "error", "-", "see below", "-", "-"])
        rows += [[name, "-", "-", MISSING, "-", "-", "-", "-"] for name in ENGINES if name not in bench]
        table(rows, ["engine", "run", "variants", "status", "seconds", "how", "variants/s", "peak RSS MB"])
        for name, b in bench.items():
            extra = [f"{k}={b[k]}" for k in ("engine_version", "engine_resolved", "warmup_compile_s", "kernel", "sweep_signature", "per_run_s", "orders_per_run",
                                                     "single_run_s", "engine_build_s", "report_extract_s", "load_catalog_and_ticks_s", "reuse", "speedup_4_procs",
                                                     "parallel_startup_s", "cpu_count", "conversion") if b.get(k) is not None]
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

"""qb.sweep: parameter sweeps on the P6a engine (docs/CLAUDE.md "Sweep engine"). A sweep = kernel + parameter grid/space + risk grid + data ->
chunked parallel replay (engine.make_chunk) -> a resumable STORE folder <sweeps>/<id>/ (meta.json, variants.parquet, returns.npy) that qb.verify reads
as it is. Result views live in qb/sweepviews.py."""
import hashlib
import inspect
import json
import math
import os
import sys
import tempfile
import time
import types
from datetime import datetime, timezone
from functools import cached_property
from pathlib import Path

import numpy as np

from . import engine, jit, ledger
from .engine import DAY, METRICS
from .result import Result

RISK = ("sl_pct", "tp_pct", "trail_pct", "max_hold")  # engine risk columns (fractions; max_hold in bars); None / 0 = off
LOWER = ("vol", "turnover")  # metrics where smaller is better (everything else: larger)
BUDGET = 2_000_000_000  # bytes of daily returns (float32) below which returns="auto" stores every variant
FORMAT = 1


def sweep_dir() -> Path:
    """Store root: $QB_SWEEP_DIR, else `sweeps/` next to the data root ($QB_DATA_DIR > $QUBIT_DATA > <repo>/data)."""
    if os.environ.get("QB_SWEEP_DIR"):
        return Path(os.environ["QB_SWEEP_DIR"])
    return Path(os.environ.get("QB_DATA_DIR") or os.environ.get("QUBIT_DATA") or Path(__file__).resolve().parent.parent / "data").parent / "sweeps"


def _atomic(path: Path, write):
    """tmp file + os.replace (retried: Windows refuses while a reader holds the target)."""
    tmp = path.with_name(path.name + ".tmp")
    write(tmp)
    for i in range(30):
        try:
            return os.replace(tmp, path)
        except PermissionError:
            time.sleep(0.05 * (i + 1))
    os.replace(tmp, path)


def _jwrite(path: Path, obj):
    _atomic(path, lambda t: t.write_text(json.dumps(obj, default=lambda o: o.item() if hasattr(o, "item") else str(o)), "utf-8"))


def _close(m):
    try:
        m.flush()
        m._mmap.close()
    except Exception:
        pass


def _mm(path: Path, dtype, shape):
    """Create or reopen (resume) a preallocated .npy memmap."""
    if path.exists():
        m = np.lib.format.open_memmap(path, mode="r+")
        if m.shape == tuple(shape) and m.dtype == dtype:
            return m
        _close(m)
    return np.lib.format.open_memmap(path, mode="w+", dtype=dtype, shape=tuple(shape))


# ---------------- parameter space ----------------

def _dim(name, spec, risk=False) -> dict:
    """One axis. list/range/array = discrete values (None = off, risk only); (lo, hi, "int") = every integer lo..hi; (lo, hi, "float") = continuous."""
    if isinstance(spec, tuple) and len(spec) == 3 and spec[2] in ("int", "float"):
        lo, hi, kind = spec
        if not lo <= hi:
            raise ValueError(f"{name}: need lo <= hi, got {spec}")
        if kind == "int":
            if hi - lo > 5e6:
                raise ValueError(f"{name}: integer range too wide ({hi - lo:,.0f} values); use a float range or a list")
            return {"name": name, "vals": np.arange(int(lo), int(hi) + 1, dtype=float), "spec": [lo, hi, kind]}
        return {"name": name, "vals": None, "lo": float(lo), "hi": float(hi), "spec": [lo, hi, kind]}
    vals = spec.tolist() if isinstance(spec, np.ndarray) else list(spec)
    if not vals or (not risk and any(x is None for x in vals)):
        raise ValueError(f"{name}: needs at least one value" + ("" if risk else " (None is only allowed in risk)"))
    v = np.array([0.0 if x is None else x for x in vals], float)
    if not np.isfinite(v).all():
        raise ValueError(f"{name}: values must be finite")
    return {"name": name, "vals": v[np.sort(np.unique(v, return_index=True)[1])], "spec": [None if x is None else float(x) for x in vals]}


def _where(where, names, P):
    ok = np.asarray(where({nm: P[:, j] for j, nm in enumerate(names)}))
    if ok.shape != (len(P),) or ok.dtype != bool:
        raise ValueError("where must return a boolean array with one entry per variant, e.g. lambda p: p['fast'] < p['slow']")
    return ok


def _plan(dims, n, where, seed, cap) -> np.ndarray:
    """All variants as a float64 matrix (nv, len(dims)), columns in `dims` order (kernel params, then swept risk)."""
    names = [d["name"] for d in dims]
    if not dims:
        return np.zeros((1, 0))
    keep = (lambda P: np.ones(len(P), bool)) if where is None else (lambda P: _where(where, names, P))
    disc = all(d["vals"] is not None for d in dims)
    sizes = [len(d["vals"]) for d in dims] if disc else []
    total = math.prod(sizes) if disc else None
    strides = [math.prod(sizes[j + 1:]) for j in range(len(sizes))]
    cols = lambda f: np.column_stack([d["vals"][(f // s) % z] for d, s, z in zip(dims, strides, sizes)])
    rng = np.random.default_rng(seed)
    if n is None or (disc and where is None and n >= total):  # full cartesian product (C order: last parameter fastest)
        if not disc:
            raise ValueError("a grid needs lists/ranges; (lo, hi, 'float') ranges need n=")
        if total > cap * (10 if where else 1):
            raise ValueError(f"{total:,} variants exceed max_variants={cap:,}: shrink the grid, or sample with n= (and raise max_variants only if you mean it)")
        out = []
        for i in range(0, total, 1 << 21):
            P = cols(np.arange(i, min(total, i + (1 << 21))))
            out.append(P[keep(P)])
        P = np.concatenate(out)
    else:
        if n > cap:
            raise ValueError(f"n={n:,} exceeds max_variants={cap:,}")
        if disc and total <= 4_000_000:  # small discrete space: exact sample without replacement
            P = cols(np.arange(total))
            P = P[keep(P)]
            P = P[np.sort(rng.choice(len(P), min(n, len(P)), replace=False))] if len(P) else P
        else:  # rejection sampling: draw, filter by `where`, (discrete spaces: drop duplicates) until n are kept
            got, tries = np.empty((0, len(dims))), 0
            while len(got) < n and tries < 60:
                tries += 1
                m = max(2 * (n - len(got)), 4096)
                P = np.column_stack([d["vals"][rng.integers(0, len(d["vals"]), m)] if d["vals"] is not None else d["lo"] + (d["hi"] - d["lo"]) * rng.random(m) for d in dims])
                got = np.concatenate([got, P[keep(P)]])
                if disc:
                    got = got[np.sort(np.unique(got, axis=0, return_index=True)[1])]
            P = got[:n]
    if len(P) == 0:
        raise ValueError("no variant satisfies `where`")
    if len(P) > cap:
        raise ValueError(f"{len(P):,} variants exceed max_variants={cap:,}")
    return np.ascontiguousarray(P, dtype=np.float64)


# ---------------- identity ----------------

def _src(f, seen=None) -> str:
    """Source of a kernel plus the user helpers/constants it references (one global lookup level deep, recursive for functions)."""
    seen = set() if seen is None else seen
    f = getattr(f, "py_func", f)
    if f in seen:
        return ""
    seen.add(f)
    try:
        s = inspect.getsource(f)
    except (OSError, TypeError):
        s = repr(f.__code__.co_code) + repr(f.__code__.co_consts)
    for nm in f.__code__.co_names:
        g = f.__globals__.get(nm)
        gf = getattr(g, "py_func", g)
        if callable(gf) and hasattr(gf, "__code__") and not str(getattr(gf, "__module__", "")).startswith(("qb", "numpy", "math")):
            s += _src(gf, seen)
        elif isinstance(g, (int, float, str, bool)):
            s += f"{nm}={g!r};"
        elif isinstance(g, np.ndarray):
            s += f"{nm}={hashlib.blake2s(np.ascontiguousarray(g).tobytes()).hexdigest()};"
    return s


def _mf(sid, name, f, fp):
    try:
        from . import manifest
        manifest.note("sweep", id=sid, name=name, kernel=f.__name__, rows=fp["rows"], data_hash=fp["hash"])
    except Exception:
        pass  # the manifest must never fail a sweep


def _h(obj) -> str:
    return hashlib.blake2s(json.dumps(obj, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def _data(data):
    """polars klines frame (or 6 arrays o,h,l,c,v,ts) -> (arrays, fingerprint)."""
    if isinstance(data, (tuple, list)) and len(data) == 6:
        arr, df = (*(np.ascontiguousarray(a, dtype=np.float64) for a in data[:5]), np.ascontiguousarray(data[5], dtype=np.int64)), None
    else:
        import polars as pl
        df = data.collect() if isinstance(data, pl.LazyFrame) else data
        arr = engine.arrays(df)
    ts = arr[5]
    hx = hashlib.blake2s()
    for a in (*arr[:4], ts):
        hx.update(a.tobytes())
    fp = {"rows": len(ts), "first_ts": int(ts[0]), "last_ts": int(ts[-1]), "step_ms": int(np.median(np.diff(ts))), "hash": hx.hexdigest()[:16]}
    if df is not None and "symbol" in df.columns:
        fp["symbol"] = str(df["symbol"][0])
    return arr, fp


def _funding(funding, ts):
    """funding frame (`ts` datetime + `funding_rate`, sorted, finite; LazyFrame ok) -> (fr per bar, fingerprint {rows, first_ts, last_ts, hash}, events ignored).
    fr = engine.funding_array: the convention is documented in docs/CLAUDE.md \"Sweep engine\"."""
    import polars as pl
    f = funding.collect() if isinstance(funding, pl.LazyFrame) else funding
    if not isinstance(f, pl.DataFrame) or not {"ts", "funding_rate"} <= set(f.columns) or f.height < 1:
        raise ValueError("funding needs a polars frame with columns ts, funding_rate and at least one row (qb.load(sym, kind=\"funding\"))")
    if f.schema["ts"] != pl.Datetime:
        raise ValueError("funding.ts must be a Datetime column")
    fts = f["ts"].dt.epoch("ms").to_numpy().astype(np.int64)
    rate = np.ascontiguousarray(f["funding_rate"].to_numpy(), dtype=np.float64)
    if f["funding_rate"].null_count() or not np.isfinite(rate).all():
        raise ValueError("funding_rate must be finite (no null / NaN / inf): drop or fix those rows first")
    if (np.diff(fts) < 0).any():
        raise ValueError("funding must be sorted by ts (funding.sort(\"ts\"))")
    hx = hashlib.blake2s()
    hx.update(fts.tobytes())
    hx.update(rate.tobytes())
    fr, ign = engine.funding_array(ts, fts, rate, count=True)
    return fr, {"rows": len(fts), "first_ts": int(fts[0]), "last_ts": int(fts[-1]), "hash": hx.hexdigest()[:16]}, ign


def _slip(slippage, data, n):
    """slippage = pl.Series / np.ndarray / list (one value per bar) or a pl.Expr evaluated on the sweep's frame -> (float64 array in bps, fingerprint {mean_bps, max_bps, hash}).
    len == bars, finite (no null / NaN / inf), >= 0, else ValueError. Convention (docs/CLAUDE.md \"Sweep engine\"): charged at the execution bar k like qb.backtest(slippage_bps=array)."""
    import polars as pl
    if isinstance(slippage, pl.Expr):
        if isinstance(data, (tuple, list)):
            raise ValueError("a slippage Expr needs a polars frame as data (with arrays pass a Series / ndarray / list)")
        df = data.collect() if isinstance(data, pl.LazyFrame) else data
        slippage = df.select(slippage.alias("slippage_bps")).to_series()
    if isinstance(slippage, pl.Series):
        if slippage.null_count():
            raise ValueError("slippage must be finite (no null): fill or fix those bars first (qb.costs.range_slippage / impact_slippage return finite arrays)")
        slippage = slippage.to_numpy()
    if isinstance(slippage, (int, float, bool, np.number)) or isinstance(slippage, (str, bytes, dict)):
        raise ValueError("slippage= takes one value per bar (Series / ndarray / list / Expr); a constant belongs in cost={'slippage_bps': ...}")
    try:
        a = np.ascontiguousarray(np.asarray(slippage, dtype=np.float64))
    except (TypeError, ValueError):
        raise ValueError("slippage must be numeric: a Series / ndarray / list of floats (bps) or a pl.Expr") from None
    if a.ndim != 1 or len(a) != n:
        raise ValueError(f"slippage needs one value per bar: got shape {a.shape} for {n:,} bars")
    if not np.isfinite(a).all() or (a < 0).any():
        raise ValueError("slippage must be finite and >= 0 (bps)")
    return a, {"mean_bps": float(a.mean()), "max_bps": float(a.max()), "hash": hashlib.blake2s(a.tobytes()).hexdigest()[:16]}


def _liq(liquidation):
    """liquidation = None | True | {"mmr": 0.005, "fee_bps": 0} (keys optional) -> None or {"mmr": float, "fee_bps": float} (the form that enters the id and meta.json)."""
    if liquidation is None:
        return None
    d = {"mmr": 0.005, "fee_bps": 0.0}
    if liquidation is not True:
        if not isinstance(liquidation, dict):
            raise ValueError('liquidation must be None, True or a dict {"mmr": 0.005, "fee_bps": 0}')
        if set(liquidation) - set(d):
            raise ValueError(f"liquidation keys: mmr, fee_bps (got {sorted(liquidation, key=str)})")
        d.update({k: float(v) for k, v in liquidation.items()})
    if not (0 <= d["mmr"] < 0.5) or not (d["fee_bps"] >= 0 and math.isfinite(d["fee_bps"])):  # NaN fails both
        raise ValueError(f"liquidation: need 0 <= mmr < 0.5 and fee_bps >= 0 (finite), got mmr={d['mmr']}, fee_bps={d['fee_bps']}")
    return d


def _lkw(lq) -> dict:
    """engine keywords (make_chunk run / simulate) of a validated liquidation dict; nothing when off, so the old call is unchanged."""
    return {} if lq is None else {"liq": True, "mmr": lq["mmr"], "liq_fee_bps": lq["fee_bps"]}


def _t(s):
    s = int(max(s, 0))
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def _iso(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M")


def _finite(frame):
    """inf (profit factor without a losing trade) and NaN -> null in the metric columns: the Output viewer's JSON cannot carry them."""
    import polars as pl
    return frame.with_columns([pl.when(pl.col(m).is_finite()).then(pl.col(m)).otherwise(None).alias(m) for m in METRICS])


# ---------------- the driver ----------------

def sweep(strat, data, grid=None, space=None, n=None, where=None, risk=None, cost=None, delay=1, sizing="compound", leverage=1.0, name=None, returns="auto", metric="sharpe",
          max_variants=5_000_000, seed=0, bench=False, funding=None, liquidation=None, slippage=None):
    """Run (or resume) a parameter sweep and return a SweepResult. strat = @qb.kernel f(o,h,l,c,v,ts,p0,...) -> target position array (see docs "Sweep engine");
    data = polars klines frame (qb.load) or arrays (o,h,l,c,v,ts); grid = {param: values} cartesian, or space = {param: (lo, hi, "int"|"float") | [values]} + n random variants
    (seeded; n= also samples a grid); where = vectorised constraint lambda p: p["fast"] < p["slow"]; risk = {"sl_pct": [None, 0.01], "tp_pct", "trail_pct", "max_hold"}
    (None = off; a scalar = fixed). returns = "auto" | "all" | "top" | "none" (which variants keep daily returns). bench=True: time the engine only, nothing is stored.
    funding = frame ts + funding_rate (qb.load(sym, kind="funding"), sorted, finite) -> perpetual funding is paid by the position (longs pay a positive rate; convention in docs
    "Sweep engine"), part of the sweep id and of the replay (sweep_load needs the same frame); None = no funding (ids and numbers exactly as before).
    liquidation = None | True | {"mmr": 0.005, "fee_bps": 0}: engine isolated-margin liquidation (True = defaults; docs "Sweep engine" > Liquidation); part of the sweep id and of meta.json ONLY when
    given (None = ids and numbers exactly as before; leverage > 1 then only gets a note: losses are not capped at the margin).
    slippage = None | pl.Series / np.ndarray / list (one value in bps per bar, len == len(data), finite, >= 0) | pl.Expr evaluated on the data (e.g. qb.costs.range_slippage(df) / impact_slippage(df, 50_000)):
    EXTRA cost charged at the execution bar k on |executed position change| like qb.backtest(slippage_bps=array), ON TOP of cost={\"fee_bps\", \"slippage_bps\"}; computed once, part of the sweep id and of meta.json
    (fingerprint {mean_bps, max_bps, hash}) ONLY when given; sweep_load needs the same array for a replay."""
    import qb
    cost = {"fee_bps": 4, "slippage_bps": 1, **(cost or {})}
    if set(cost) - {"fee_bps", "slippage_bps"}:
        raise ValueError("cost keys: fee_bps, slippage_bps")
    if int(delay) != delay or delay < 1 or sizing not in ("compound", "fixed") or leverage <= 0 or returns not in ("auto", "all", "top", "none") or metric not in METRICS:
        raise ValueError(f'delay must be an int >= 1 (delay 0 fills on the signal bar: look-ahead), sizing "compound"|"fixed", leverage > 0, returns auto|all|top|none, metric one of {METRICS}')
    f = getattr(strat, "py_func", strat)
    if not callable(f) or not hasattr(f, "__code__") or len(inspect.signature(f).parameters) < 6:
        raise TypeError("strat must be a function f(o, h, l, c, v, ts, p0, ...) -> position array, decorated with @qb.kernel")
    if jit.HAVE and not hasattr(strat, "py_func"):
        raise TypeError(f"kernel `{f.__name__}` must be decorated with @qb.kernel (numba njit); a plain Python function cannot run inside the parallel engine")
    kparams = list(inspect.signature(f).parameters)[6:]
    spec = space if space is not None else grid
    if (grid is not None and space is not None) or (spec is None and kparams) or (space is not None and n is None):
        raise ValueError("give exactly one of grid= (cartesian) or space= (needs n=); n= alone samples n variants of a grid")
    spec = dict(spec or {})
    if set(spec) != set(kparams):
        raise ValueError(f"kernel `{f.__name__}` takes parameters {kparams} but the grid/space has {sorted(spec)}")
    risk = dict(risk or {})
    if set(risk) - set(RISK):
        raise ValueError(f"risk keys: {RISK}")
    rdims = [_dim(k, risk[k], True) for k in RISK if k in risk and isinstance(risk[k], (list, tuple, range, np.ndarray))]
    rconst = {k: float(risk[k] or 0.0) for k in RISK if k in risk and not isinstance(risk[k], (list, tuple, range, np.ndarray))}
    dims = [_dim(k, spec[k]) for k in kparams] + rdims
    names = [d["name"] for d in dims]
    if len(set(names)) != len(names):
        raise ValueError(f"kernel parameter names must not be risk names {RISK}")
    lq = _liq(liquidation)
    arr, fp = _data(data)
    o, h, l, c, v, ts = arr
    fr, ffp, fign = (None, None, 0) if funding is None else _funding(funding, ts)
    slip, sfp = (None, None) if slippage is None else _slip(slippage, data, len(ts))
    day0, nd = int(ts[0] // DAY), int(ts[-1] // DAY - ts[0] // DAY + 1)
    P = _plan(dims, n, where, seed, max_variants)
    nv, bps, lev, fixed, mi = len(P), (cost["fee_bps"] + cost["slippage_bps"]) / 1e4, float(leverage), sizing == "fixed", METRICS.index(metric)
    Rk = np.zeros((nv, 4))
    for j, k in enumerate(RISK):
        if k in names:
            Rk[:, j] = P[:, names.index(k)]
        elif k in rconst:
            Rk[:, j] = rconst[k]
    sid = _h({"k": _src(f), "p": [d["spec"] for d in dims], "n": n, "w": _src(where) if where is not None else None, "r": rconst, "c": cost, "d": int(delay), "s": sizing, "l": lev, "data": fp,
              "v": engine.VERSION, "seed": seed, "ret": returns, "m": metric, **({} if ffp is None else {"f": ffp}), **({} if lq is None else {"q": lq}), **({} if sfp is None else {"slip": sfp})})[:12]  # no funding / liquidation / per-bar slippage: the id is what it was before they existed
    path = Path(tempfile.mkdtemp(prefix="qb-bench-")) if bench else sweep_dir() / sid
    ctx = {"f": strat, "k": len(kparams), "arr": arr, "fr": fr, "liq": lq, "slip": slip}
    if (path / "meta.json").exists() and json.loads((path / "meta.json").read_text("utf-8")).get("finished"):
        print(f"sweep {sid}: already complete, loaded from {path}")
        _mf(sid, name, f, fp)
        return SweepResult(path, json.loads((path / "meta.json").read_text("utf-8")), ctx)
    path.mkdir(parents=True, exist_ok=True)
    shown = bool(os.environ.get("QB_RUN_DIR"))
    label, last = name or f.__name__, [0.0]

    def card(rows, frac, force=True):
        if force or time.perf_counter() - last[0] > (0.3 if shown else 3.0):
            last[0] = time.perf_counter()
            qb.show(rows, f"Sweep {label}", None, "sweep", "metrics", progress=round(frac, 6))

    run = engine.make_chunk(strat, len(kparams))
    one = np.zeros((1, 1), np.float32)
    frx = np.zeros(1) if fr is None else fr  # length != bars = no funding (engine._sim)
    ftxt = None if ffp is None else f"{ffp['rows']:,} events ({fign:,} outside the bars ignored)"
    stxt = None if sfp is None else f"per-bar, mean {sfp['mean_bps']:.4g} bps, max {sfp['max_bps']:.4g} bps"
    lkw = {**_lkw(lq), **({} if slip is None else {"slip": slip / 1e4})}  # engine run keywords; the per-bar array is in bps here, a fraction for the engine
    call = lambda ix, M, R=None: run(o, h, l, c, v, ts, day0, nd, P[ix], Rk[ix], int(delay), bps, lev, fixed, R is not None, M, one if R is None else R, frx, **lkw)
    lnote = f"leverage {lev:g} without liquidation model: losses are not capped at the margin" if lev > 1 and lq is None else None
    xrow = {**({} if ftxt is None else {"Funding": ftxt}), **({} if stxt is None else {"Slippage": stxt}), **({} if lq is None else {"Liquidation": f"isolated margin, mmr {lq['mmr']:g}, fee {lq['fee_bps']:g} bps"}), **({} if lnote is None else {"Note": lnote})}
    card({"Status": "compiling kernels (first run only, cached afterwards)", "Variants": f"{nv:,}", **xrow}, 0.0)
    probe = np.linspace(0, nv - 1, min(200, nv)).astype(np.int64)
    call(probe, np.zeros((len(probe), 13)))  # compile
    t0 = time.perf_counter()
    call(probe, np.zeros((len(probe), 13)))
    vps = len(probe) / max(time.perf_counter() - t0, 1e-4)
    est = f"{nv:,} variants x {len(o):,} bars, est. {_t(nv / vps)} at {vps:,.0f} variants/s ({jit.threads()} thread(s))"
    print(est)
    card({"Status": "starting", "Estimate": est}, 0.0)
    sgn = -1.0 if metric in LOWER else 1.0
    score = lambda M: np.nan_to_num(sgn * M[:, mi], nan=-np.inf, posinf=-np.inf)  # inf (all-win profit factor) never wins
    if bench:
        M, t0 = np.zeros((nv, 13)), time.perf_counter()
        for i in range(0, nv, 5000):
            call(np.arange(i, min(nv, i + 5000)), M[i:i + 5000])
        sec = time.perf_counter() - t0
        out = {"variants": nv, "bars": len(o), "seconds": round(sec, 3), "variants_per_s": round(nv / sec, 1), "threads": jit.threads(), "numba": jit.HAVE}
        print(f"bench: {nv:,} variants x {len(o):,} bars in {sec:.2f}s = {nv / sec:,.0f} variants/s on {out['threads']} thread(s)" + ("" if jit.HAVE else " (QB_NOJIT / no numba: pure Python, not representative)"))
        __import__("shutil").rmtree(path, ignore_errors=True)
        return out
    _mf(sid, name, f, fp)  # reproducibility manifest: the run says which sweep it used (idempotent by id)
    ledger.record_sweep(sid, name, f.__name__, fp, nv, engine.VERSION)  # trial ledger: once per sweep id (not for bench, not for a loaded finished sweep, not again on resume)
    # resumable state: chunks.json (atomic) says which chunks / returns rows are final; memmaps are flushed BEFORE it is rewritten
    cj = path / "chunks.json"
    st = json.loads(cj.read_text("utf-8")) if cj.exists() else {"cs": int(os.environ.get("QB_SWEEP_CHUNK") or np.clip(vps * 1.5, 1000, 20000)), "done": [], "ret_done": 0, "elapsed": 0.0, "started": time.time()}
    cs = st["cs"]
    nch, done = math.ceil(nv / cs), set(st["done"])
    per_day = nd * 4
    if returns == "all" and nv * per_day > 8 * BUDGET:
        raise ValueError(f'returns="all" would need {nv * per_day / 1e9:.0f} GB; use "auto" or "top"')
    pol = {"all": "all", "none": "none", "top": "top", "auto": "all" if nv * per_day <= BUDGET else "top+random"}[returns]
    nstore = nv if pol == "all" else (0 if pol == "none" else int(min(nv, 10_000, BUDGET // per_day)))
    M = _mm(path / "_metrics.npy", np.float64, (nv, 13))
    R = _mm(path / "returns.npy", np.float32, (nstore if pol != "all" else nv, nd)) if pol != "none" else None
    if not (path / "meta.json").exists():
        _jwrite(path / "meta.json", {"id": sid, "finished": None})
    save = lambda: _jwrite(cj, st)
    best = (-np.inf, -1)
    for ci in done:
        s = score(M[ci * cs:(ci + 1) * cs])
        if s.max() > best[0]:
            best = (s.max(), ci * cs + int(s.argmax()))
    if done:
        print(f"resuming: {len(done)}/{nch} chunks already done")
    ndone, t_run, v0 = sum(min(cs, nv - ci * cs) for ci in done), time.perf_counter(), sum(min(cs, nv - ci * cs) for ci in done)

    def best_str():
        t = ", ".join(f"{k}={P[best[1], j]:g}" for j, k in enumerate(names)) if best[1] >= 0 else "-"
        return t if len(t) <= 48 else t[:47] + "..."

    def progress(stage, final=False):
        el = time.perf_counter() - t_run
        sp = (ndone - v0) / el if el > 0 and ndone > v0 else vps
        card({"Stage": stage, **xrow, "Variants": f"{ndone:,} / {nv:,}", "Speed": f"{sp:,.0f} variants/s", "ETA": _t((nv - ndone) / max(sp, 1e-9)),
              f"Best {metric}": f"{sgn * best[0]:.3f}" if best[1] >= 0 else "-", "Best params": best_str()}, ndone / nv, final)

    try:
        for ci in range(nch):
            if ci in done:
                continue
            i0, i1 = ci * cs, min(nv, (ci + 1) * cs)
            tc = time.perf_counter()
            call(np.arange(i0, i1), np.asarray(M[i0:i1]), np.asarray(R[i0:i1]) if pol == "all" else None)
            M.flush()
            if R is not None and pol == "all":
                R.flush()
            s = score(M[i0:i1])
            if s.max() > best[0]:
                best = (s.max(), i0 + int(s.argmax()))
            done.add(ci)
            ndone += i1 - i0
            st["done"], st["elapsed"] = sorted(done), st["elapsed"] + time.perf_counter() - tc
            save()
            progress("sweeping", False)
        rows = np.full(nv, -1, np.int64)
        if pol in ("top", "top+random"):  # second pass: daily returns of the top-K (+ a uniform random sample) re-run with store=True
            sc = score(M)
            ntop = nstore if pol == "top" else nstore * 2 // 3
            top = np.argsort(-sc, kind="stable")[:ntop]
            mask = np.ones(nv, bool)
            mask[top] = False
            pool = np.flatnonzero(mask)
            sel = np.r_[top, np.random.default_rng(seed).choice(pool, min(nstore - len(top), len(pool)), replace=False)] if pol == "top+random" else top
            for j0 in range(st["ret_done"], len(sel), cs):
                j1 = min(len(sel), j0 + cs)
                call(sel[j0:j1], np.zeros((j1 - j0, 13)), np.asarray(R[j0:j1]))
                R.flush()
                st["ret_done"] = j1
                save()
                progress("storing daily returns")
            rows[sel] = np.arange(len(sel))
        elif pol == "all":
            rows[:] = np.arange(nv)
    except KeyboardInterrupt:
        _close(M)
        raise KeyboardInterrupt(f"sweep stopped: {len(done)}/{nch} chunks saved in {path}; run the same script again to resume") from None
    import polars as pl
    tab = {"id": np.arange(nv, dtype=np.int64)}
    for j, nm in enumerate(names):
        col = P[:, j]
        tab[nm] = col.astype(np.int64) if np.all(col == np.round(col)) and np.abs(col).max() < 2 ** 53 else col
    tab.update({m: np.asarray(M[:, i]) for i, m in enumerate(METRICS)})
    tab["row"], tab["stored"] = rows, rows >= 0
    V = _finite(pl.DataFrame(tab))
    _atomic(path / "variants.parquet", lambda t: V.write_parquet(t))
    if R is None:  # returns="none": an empty (0, days) file keeps the store layout complete
        np.save(path / "returns.npy", np.zeros((0, nd), np.float32))
    _close(M)
    if R is not None:
        _close(R)
    try:
        (path / "_metrics.npy").unlink()
    except OSError:
        pass  # Windows may still hold the mapping; harmless, removed with the folder
    meta = {"format": FORMAT, "id": sid, "name": name, "kernel": f.__name__, "source_hash": _h(_src(f))[:16], "params": names, "kparams": kparams, "grid": {d["name"]: d["spec"] for d in dims}, "n": n,
            "where": _src(where) if where is not None else None, "risk_const": rconst, "cost": cost, "bps": bps * 1e4, "lev": lev, "delay": int(delay), "sizing": sizing, "data": fp, **({} if ffp is None else {"funding": ffp, "funding_ignored": fign}), **({} if sfp is None else {"slippage": sfp}), **({} if lq is None else {"liquidation": lq}), **({} if lnote is None else {"notes": [lnote]}), "engine_version": engine.VERSION,
            "seed": seed, "day0": day0, "days": nd, "variants": nv, "metric": metric, "returns_policy": pol, "returns_stored": int((rows >= 0).sum()), "returns_requested": returns,
            "returns_note": {"all": "every variant stores daily returns (float32)", "none": "no daily returns stored", "top": f"top {nstore:,} by {metric} only (selection-biased: no random sample)",
                             "top+random": f"variants x days x 4 B = {nv * per_day / 1e9:.1f} GB > {BUDGET / 1e9:.0f} GB budget: top {nstore * 2 // 3:,} by {metric} + {nstore - nstore * 2 // 3:,} uniform random"}[pol],
            "started": datetime.fromtimestamp(st["started"], timezone.utc).isoformat(timespec="seconds"), "finished": datetime.now(timezone.utc).isoformat(timespec="seconds"), "runtime_s": round(st["elapsed"], 2),
            "variants_per_s": round(nv / max(st["elapsed"], 1e-9), 1), "threads": jit.threads(), "numba": jit.HAVE}
    _jwrite(path / "meta.json", meta)
    progress("done", True)
    return SweepResult(path, meta, ctx)


# ---------------- result ----------------

class SweepResult(Result):
    """A finished sweep (store folder). `.table` LazyFrame of ALL variants, `.top(n, metric)`, `.best()`, `.params`, `.returns` (memmap: stored variants x calendar days),
    `.meta`, `.path`, `.replay(rank=0 | id=, mult=1.0, d=None)` -> qb.Backtest, `.verify(**kw)` -> qb.verify; `qb.show(sw)` shows the views of qb/sweepviews.py."""
    rtype = "sweep"

    def __init__(self, path, meta, ctx=None):
        self.path, self.meta, self._ctx = Path(path), meta, ctx

    @cached_property
    def table(self):
        import polars as pl
        return _finite(pl.scan_parquet(self.path / "variants.parquet"))  # also cleans stores written before inf became null

    @property
    def params(self) -> list:
        return list(self.meta["params"])

    @cached_property
    def returns(self):
        return np.load(self.path / "returns.npy", mmap_mode="r")

    def facts(self) -> dict:
        m = self.meta
        return {"variants": m["variants"], "params": len(m["params"]), "returns_stored": m["returns_stored"]}

    @property
    def data(self) -> dict:
        return {"table": self.table, "meta": self.meta}

    def __qb_pack__(self):
        """Hook for qb.verify: the store folder read as it is (variants.parquet + returns.npy + meta.json) plus, when a kernel is attached, the bar arrays and replay its cost/delay/random tests need."""
        from .verify import _from_obj
        pk, m = _from_obj(self.path), self.meta
        if self._ctx:
            pk.meta.update(o=self._ctx["arr"][0], ts=self._ctx["arr"][5], bps=m["bps"], lev=m["lev"], delay=m["delay"], fr=self._ctx.get("fr"), slip=self._ctx.get("slip"))
            pk.replay = self.replay_fn
        return pk

    def top(self, n=20, metric=None, min_trades=0):
        """Best n variants by `metric` (default: the sweep metric; vol/turnover ascending). min_trades drops variants with fewer trades (a Sharpe from 12 trades is noise)."""
        import polars as pl
        m = metric or self.meta["metric"]
        if m not in METRICS:
            raise ValueError(f"metric must be one of {METRICS}")
        return self.table.filter(pl.col(m).is_not_null() & pl.col(m).is_finite() & (pl.col("n_trades") >= min_trades)).sort(m, descending=m not in LOWER).head(n).collect()

    def best(self, min_trades=0) -> dict:
        t = self.top(1, min_trades=min_trades)
        if not t.height:
            raise ValueError("no variant has a finite " + self.meta["metric"])
        return t.row(0, named=True)

    def _row(self, i):
        return self.table.slice(int(i), 1).collect().row(0, named=True)

    def replay_fn(self, i, mult=1.0, d=None):
        """engine.simulate dict of variant row `i` (the contract qb.verify uses); mult scales the cost (fee + slippage + the per-bar slippage), d overrides the delay."""
        if not self._ctx:
            raise RuntimeError("no kernel attached: use qb.sweep_load(id, strat=kernel, data=df) to replay a stored sweep")
        r, m, x = self._row(i), self.meta, self._ctx
        risk = tuple(float(r.get(k, m["risk_const"].get(k, 0.0)) or 0.0) for k in RISK)
        return engine.simulate(x["f"], x["k"], x["arr"], [float(r[k]) for k in m["kparams"]], risk, delay=d or m["delay"], bps=m["bps"] * mult, lev=m["lev"], fixed=m["sizing"] == "fixed", fr=x.get("fr"), slip=None if x.get("slip") is None else x["slip"] * mult, **_lkw(x.get("liq")))

    def replay(self, rank=0, id=None, mult=1.0, d=None, min_trades=0):
        """Full replay of one variant (rank 0 = best by the sweep metric, or id=) -> qb.Backtest with every performance view; its metrics equal the variant's table row."""
        import polars as pl

        from .backtest import Backtest
        r = self._row(id) if id is not None else self.top(rank + 1, min_trades=min_trades).row(rank, named=True)
        res = self.replay_fn(r["id"], mult, d)
        o, h, l, c, v, ts = self._ctx["arr"]
        m, tsx = self.meta, pl.Series(ts).cast(pl.Datetime("ms", "UTC"))
        ret, x, tr = res["ret"], res["x"], res["trades"]
        eq = 10_000 * (np.cumsum(ret) + 1 if m["sizing"] == "fixed" else np.cumprod(1 + ret))
        trades = pl.DataFrame({"entry_ts": tsx.gather(tr[:, 0].astype(int)), "exit_ts": tsx.gather(tr[:, 1].astype(int)), "side": tr[:, 2].astype("int8"), "entry_px": tr[:, 3], "exit_px": tr[:, 4], "fee": tr[:, 5], "ret": tr[:, 6]})
        q = dict(position=True, side="both", max_hold=None, fee_bps=m["cost"]["fee_bps"] * mult, slippage_bps=m["cost"]["slippage_bps"] * mult, leverage=m["lev"], delay=d or m["delay"], init_cash=10_000, sizing=m["sizing"], price="open",
                 variant={k: r[k] for k in m["params"]}, engine_metrics=res["metrics"])
        bt = Backtest(tsx, o, res["pos"], x, ret, eq, trades, {"turnover": float(np.abs(np.diff(np.r_[0.0, x])).sum() * m["lev"]), "costs": res["costs"], "funding": res["funding"], "gross": res["gross"], **({} if not self._ctx.get("liq") else {"liquidations": res["nliq"]})}, q,
                      ["replay of sweep " + m["id"] + f" variant {r['id']}: fills at the open (price=\"open\"); " + (f"funding included ({res['funding'] * 100:+.2f}% of capital, sum of bars); " if self._ctx.get("fr") is not None else "no funding; ") + (f"per-bar slippage included (mean {m['slippage']['mean_bps']:.4g} bps, max {m['slippage']['max_bps']:.4g} bps, x{mult:g}); " if self._ctx.get("slip") is not None else "") + f"perf views are bar-level like every qb.backtest, the sweep table uses daily returns (see params['engine_metrics'])"]
                      + ([f"{res['nliq']} liquidation{'s' * (res['nliq'] != 1)}"] if res["nliq"] > 0 else []), np.r_[0.0, x[:-1]])
        return bt

    def verify(self, **kw):
        from .verify import verify
        return verify(self, **kw)

    def __repr__(self):
        m = self.meta
        return f"SweepResult({m['id']} {m['kernel']}: {m['variants']:,} variants, {m['returns_stored']:,} with returns, {m['variants_per_s']:,.0f} variants/s, {self.path})"


def sweeps():
    """Table of stored sweeps: id, name, kernel, variants, data, date, size_mb."""
    import polars as pl
    rows = []
    for mf in sorted(sweep_dir().glob("*/meta.json")):
        try:
            m = json.loads(mf.read_text("utf-8"))
        except (OSError, ValueError):
            continue
        d, size = m.get("data", {}), sum(p.stat().st_size for p in mf.parent.iterdir() if p.is_file())
        rows.append({"id": m["id"], "name": m.get("name") or "", "kernel": m.get("kernel", ""), "variants": m.get("variants", 0),
                     "data": f"{d.get('symbol', '')} {_iso(d['first_ts'])[:10]}..{_iso(d['last_ts'])[:10]} {d['rows']:,} bars".strip() if d else "", "date": m.get("finished") or "incomplete", "size_mb": round(size / 1e6, 1)})
    return pl.DataFrame(rows, schema={"id": pl.Utf8, "name": pl.Utf8, "kernel": pl.Utf8, "variants": pl.Int64, "data": pl.Utf8, "date": pl.Utf8, "size_mb": pl.Float64}).sort("date", descending=True)


def sweep_load(name_or_id, strat=None, data=None, funding=None, slippage=None):
    """Open a stored sweep by id (prefix) or name (newest). Pass strat= and data= (the same kernel and frame) to enable replay / cost-delay stress; the kernel source and the data fingerprint are checked.
    A sweep run with funding= also needs funding= (the same frame, fingerprint checked) there; one run without it must not get one.
    A sweep run with slippage= (per-bar) also needs slippage= (the same array / Series / Expr, fingerprint checked); one run without it must not get one.
    A sweep run with liquidation= replays with the same model (read from meta.json; nothing to pass)."""
    t = sweeps().filter((sweeps()["id"].str.starts_with(str(name_or_id))) | (sweeps()["name"] == name_or_id))
    if not t.height:
        raise FileNotFoundError(f"no sweep {name_or_id!r} in {sweep_dir()} (qb.sweeps() lists them)")
    path = sweep_dir() / t["id"][0]
    meta, ctx = json.loads((path / "meta.json").read_text("utf-8")), None
    if (strat is None) != (data is None):
        raise ValueError("pass both strat= and data= (or neither)")
    if strat is None and funding is not None:
        raise ValueError("funding= is only used together with strat= and data= (replay)")
    if strat is None and slippage is not None:
        raise ValueError("slippage= is only used together with strat= and data= (replay)")
    if strat is not None:
        arr, fp = _data(data)
        f = getattr(strat, "py_func", strat)
        if fp != meta["data"] or _h(_src(f))[:16] != meta["source_hash"] or len(inspect.signature(f).parameters) - 6 != len(meta["kparams"]):
            raise ValueError("kernel source or data differ from the ones this sweep was run with; replay would not match its table")
        fr, ffp = (None, None) if funding is None else _funding(funding, arr[5])[:2]
        if ffp != meta.get("funding"):
            raise ValueError(("this sweep was run with funding= (" + f"{meta['funding']['rows']:,} events): pass the same funding frame to sweep_load(..., funding=)" if funding is None else
                              "the funding frame differs from the one this sweep was run with (rows / first / last ts / hash): replay would not match its table") if meta.get("funding") else
                             "this sweep was run without funding: replaying it with funding= would not match its table")
        slip, sfp = (None, None) if slippage is None else _slip(slippage, data, len(arr[5]))
        if sfp != meta.get("slippage"):
            raise ValueError(("this sweep was run with per-bar slippage= (" + f"mean {meta['slippage']['mean_bps']:.4g} bps, max {meta['slippage']['max_bps']:.4g} bps): pass the same slippage to sweep_load(..., slippage=)" if slippage is None else
                              "the slippage differs from the one this sweep was run with (mean / max / hash): replay would not match its table") if meta.get("slippage") else
                             "this sweep was run without per-bar slippage: replaying it with slippage= would not match its table")
        ctx = {"f": strat, "k": len(meta["kparams"]), "arr": arr, "fr": fr, "liq": meta.get("liquidation"), "slip": slip}  # the liquidation model comes from meta.json
    _mf(meta["id"], meta.get("name"), types.SimpleNamespace(__name__=meta.get("kernel", "")), meta["data"])
    return SweepResult(path, meta, ctx)


from . import sweepviews  # noqa: E402,F401  (registers the sweep views)


class _Callable(types.ModuleType):  # `qb.sweep(...)` works whether or not the submodule was imported first
    def __call__(self, *a, **k):
        return sweep(*a, **k)


sys.modules[__name__].__class__ = _Callable

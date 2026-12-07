"""qb.runs: list past runs and COMPARE two of them (docs/CLAUDE.md "Run store"). Read-only over the run folders `<root>/<run_id>/` (meta.json, manifest.json, items.jsonl):
`table()` one row per run, `load(id)` meta + manifest + flat metrics, `compare(a, b)` what changed in the INPUTS (script, data, packages, seed, sweeps, your `qb.manifest.add` notes)
and in the RESULTS (the numbers of the metrics cards). Tolerant: a missing / half-written / corrupt file is skipped (and noted in `Comparison.notes`), never a crash. Inside a run root = the
parent of QB_RUN_DIR; elsewhere (Terminal tab, plain python) pass `root=`. It only sees what the manifest recorded: an unrecorded seed or edited data cannot be detected."""
import json
import math
import os
import re
import warnings
from dataclasses import dataclass, field
from pathlib import Path

RUN_ID = re.compile(r"[0-9]{1,9}")  # same rule as the run store (qubit/results.py)
PREFER = ("sharpe", "total return", "max drawdown", "trades")  # headline preference (case-insensitive prefix of the label); then the card's own order
HEAD, GIT_SHORT = 4, 7
BASE = {"id": "Utf8", "script": "Utf8", "started": "Utf8", "seconds": "Float64", "status": "Utf8", "engine_version": "Utf8", "git_commit": "Utf8", "dirty": "Boolean",
        "n_data": "Int64", "n_sweeps": "Int64", "seed": "Int64"}
_MISSING = object()


def _root(root) -> Path:
    if root is None:
        rd = os.environ.get("QB_RUN_DIR")
        if not rd:
            raise RuntimeError("qb.runs: no run store found. Inside a Qubit run the store is the parent of QB_RUN_DIR; in the Terminal tab or plain python there is none, "
                               "so pass root=<folder that contains the run folders 1, 2, 3, ...>, e.g. qb.runs.table(root=...)")
        root = Path(rd).parent
    root = Path(root)
    if not root.is_dir():
        raise ValueError(f"qb.runs: root {str(root)!r} is not a folder")
    return root


def _rid(x) -> str:
    s = str(x) if isinstance(x, int) and not isinstance(x, bool) else x
    if not isinstance(s, str) or not RUN_ID.fullmatch(s):
        raise ValueError(f"invalid run id {x!r}: a run id is digits only, e.g. \"3\"")
    return str(int(s))


def _json(p: Path):
    """The parsed object of a JSON file or None (missing, unreadable, corrupt, half-written)."""
    try:
        return json.loads(p.read_text("utf-8"))
    except (OSError, ValueError):
        return None


def _dict(x) -> dict:
    return x if isinstance(x, dict) else {}


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _cards(d: Path) -> list:
    """[(title, {label: value})] of the metrics items of a run, in order. Only complete (newline-terminated) lines; a corrupt line is skipped."""
    try:
        buf = (d / "items.jsonl").read_bytes()
    except OSError:
        return []
    out = []
    for ln in buf.split(b"\n")[:-1]:  # the last piece has no newline yet: still being written
        if b'"metrics"' not in ln:
            continue
        try:
            it = json.loads(ln.decode("utf-8"))
        except ValueError:
            continue
        if not isinstance(it, dict) or it.get("kind") != "metrics" or not isinstance(it.get("metrics"), list):
            continue
        card = {}
        for r in it["metrics"]:
            if isinstance(r, dict) and "label" in r and "value" in r and isinstance(r["label"], str):
                card[r["label"]] = r["value"]
        if card:
            out.append((str(it.get("title") or f"#{it.get('n', '?')}"), card))
    return out


def _flat(cards) -> dict:
    """One {label: value} over all cards; a label that occurs in more than one card is prefixed with its card title ("Title: label")."""
    cnt = {}
    for _, c in cards:
        for k in c:
            cnt[k] = cnt.get(k, 0) + 1
    out = {}
    for t, c in cards:
        for k, v in c.items():
            key = f"{t}: {k}" if cnt[k] > 1 else k
            while key in out:  # two cards with the same title and label
                key += " (2)"
            out[key] = v
    return out


def _read(root: Path, rid: str):
    """(dir, meta, manifest, cards, notes) of one run; meta / manifest None when absent or unreadable."""
    d = root / rid
    if not d.is_dir():
        raise ValueError(f"run {rid} not found in {str(root)!r}")
    notes = []
    meta = _json(d / "meta.json")
    man = _json(d / "manifest.json")
    if not isinstance(meta, dict):
        meta = None
        notes.append(f"run {rid}: meta.json is missing or unreadable")
    if not isinstance(man, dict):
        man = None
        notes.append(f"run {rid} has no manifest (started before Step Q6a, or the file is missing / unreadable): its inputs cannot be compared")
    return d, meta, man, _cards(d), notes


def load(run_id, root=None) -> dict:
    """One run: {"meta": meta.json or None, "manifest": manifest.json or None, "metrics": {label: value}} (all metrics cards merged; a label used by two cards is prefixed with the card title).
    A missing / corrupt file gives None (empty dict for metrics). Unknown run: ValueError."""
    _, meta, man, cards, _ = _read(_root(root), _rid(run_id))
    return {"meta": meta, "manifest": man, "metrics": _flat(cards)}


def _status(m) -> str:
    m = _dict(m)
    if m.get("stopped"):
        return "stopped"
    if m.get("code") is None and m.get("seconds") is None:
        return "running"
    return "ok" if m.get("code") == 0 else "error"


def _s(v):
    return None if v is None or isinstance(v, (dict, list)) else str(v)


def _int(v):
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _heads(cards) -> dict:
    """Up to HEAD scalar numbers of the FIRST metrics card: the preferred labels first, then the card's own order."""
    if not cards:
        return {}
    nums = {k: float(v) for k, v in cards[0][1].items() if _num(v)}
    pref = [k for p in PREFER for k in nums if k.lower().startswith(p)]
    return {k: nums[k] for k in list(dict.fromkeys(pref + list(nums)))[:HEAD]}


def table(root=None, limit=50):
    """One row per run, newest first (at most `limit`; None = all): id, script, started, seconds, status (ok | error | stopped | running), engine_version, git_commit (7 chars), dirty, n_data, n_sweeps,
    seed, then up to 4 headline numbers of the run's first metrics card (Sharpe / Total return / Max drawdown / Trades first, if it has them), one column per label. Columns the run
    has no value for are null; a run whose meta.json is unreadable is skipped with a warning."""
    import polars as pl
    if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or limit < 1):
        raise ValueError("limit must be an integer >= 1 (or None for all runs)")
    root = _root(root)
    ids = sorted((int(p.name) for p in root.iterdir() if p.is_dir() and RUN_ID.fullmatch(p.name)), reverse=True)
    rows, bad = [], []
    for i in ids:
        if limit is not None and len(rows) >= limit:
            break
        d = root / str(i)
        meta = _json(d / "meta.json")
        if not isinstance(meta, dict):
            bad.append(str(i))
            continue
        man = _dict(_json(d / "manifest.json"))
        git = _dict(man.get("git"))
        data, sw = man.get("data"), man.get("sweeps")
        c = git.get("commit")
        rows.append({"id": str(i), "script": _s(meta.get("path") or man.get("script")), "started": _s(meta.get("started")), "seconds": float(meta["seconds"]) if _num(meta.get("seconds")) else None,
                     "status": _status(meta), "engine_version": _s(man.get("engine_version")), "git_commit": c[:GIT_SHORT] if isinstance(c, str) else None,
                     "dirty": git.get("dirty") if isinstance(git.get("dirty"), bool) else None, "n_data": len(data) if isinstance(data, list) else None,
                     "n_sweeps": len(sw) if isinstance(sw, list) else None, "seed": _int(man.get("seed")), "_h": _heads(_cards(d))})
    if bad:
        warnings.warn(f"qb.runs.table: skipped run(s) {', '.join(bad)}: meta.json is missing or unreadable", stacklevel=2)
    extra = list(dict.fromkeys(k for r in rows for k in r["_h"]))
    names = {k: (k if k not in BASE else f"{k} (metric)") for k in extra}
    cols = {k: pl.Series(k, [r[k] for r in rows], dtype=getattr(pl, t)) for k, t in BASE.items()}
    for k in extra:
        cols[names[k]] = pl.Series(names[k], [r["_h"].get(k) for r in rows], dtype=pl.Float64)
    return pl.DataFrame(cols)


# ---- compare ----
def _fl(d, prefix=""):
    """Nested dicts -> {"a.b": value} (lists and scalars stay values)."""
    out = {}
    for k, v in d.items():
        if isinstance(v, dict) and v:
            out.update(_fl(v, f"{prefix}{k}."))
        else:
            out[f"{prefix}{k}"] = v
    return out


def _entries(lst, keyf):
    """{key: entry} of a manifest list; two entries with the same key get an occurrence number (#2, #3...)."""
    out = {}
    for e in lst if isinstance(lst, list) else []:
        if not isinstance(e, dict):
            continue
        k = keyf(e)
        n = 1
        while (k, n) in out:
            n += 1
        out[(k, n)] = e
    return {(k if n == 1 else f"{k} #{n}"): e for (k, n), e in out.items()}


def _dkey(e):
    return f"{e.get('symbol')} {e.get('kind')} {e.get('interval') if e.get('interval') is not None else e.get('step_ms')}"


def _desc(e):
    return None if e is None else f"{e.get('rows')} rows, {e.get('first_ts')}..{e.get('last_ts')}, hash {e.get('hash')}"


def _inputs(ma: dict, mb: dict) -> list:
    out = []

    def cmp(field_, x, y):
        if x != y:
            out.append({"field": field_, "a": x, "b": y})
    for k in ("script", "script_sha256", "engine_version", "python"):
        cmp(k, ma.get(k), mb.get(k))
    pa, pb = _dict(ma.get("packages")), _dict(mb.get("packages"))
    for k in dict.fromkeys([*pa, *pb]):
        cmp(f"packages.{k}", pa.get(k), pb.get(k))
    ga, gb = _dict(ma.get("git")), _dict(mb.get("git"))
    cmp("git.commit", ga.get("commit"), gb.get("commit"))
    cmp("git.dirty", ga.get("dirty"), gb.get("dirty"))
    cmp("seed", ma.get("seed"), mb.get("seed"))
    da, db = _entries(ma.get("data"), _dkey), _entries(mb.get("data"), _dkey)
    for k in dict.fromkeys([*da, *db]):
        ea, eb = da.get(k), db.get(k)
        if ea is None or eb is None:
            out.append({"field": f"data[{k}]", "a": _desc(ea), "b": _desc(eb)})
            continue
        for f in ("market", "rows", "first_ts", "last_ts", "hash"):
            cmp(f"data[{k}].{f}", ea.get(f), eb.get(f))
    sa, sb = _entries(ma.get("sweeps"), lambda e: str(e.get("name"))), _entries(mb.get("sweeps"), lambda e: str(e.get("name")))
    for k in dict.fromkeys([*sa, *sb]):
        cmp(f"sweep[{k}].id", _dict(sa.get(k)).get("id"), _dict(sb.get(k)).get("id"))
    xa, xb = _fl(_dict(ma.get("extra"))), _fl(_dict(mb.get("extra")))
    for k in dict.fromkeys([*xa, *xb]):
        va, vb = xa.get(k, _MISSING), xb.get(k, _MISSING)
        if va != vb:
            out.append({"field": f"extra.{k}", "a": None if va is _MISSING else va, "b": None if vb is _MISSING else vb})
    return out


def _fmt(v):
    return "(none)" if v is None else (f"{v:.6g}" if isinstance(v, float) else str(v))


def _metrics(a: dict, b: dict):
    import polars as pl
    rows = []
    for k in dict.fromkeys([*a, *b]):
        x, y = a.get(k), b.get(k)
        d = p = None
        if _num(x) and _num(y):
            d = float(y) - float(x)
            p = (d / abs(x) * 100.0 if x != 0 else (0.0 if d == 0 else None))  # from 0 to something: no percentage
        rows.append({"metric": k, "a": x, "b": y, "delta": d, "pct": p})
    cols = {"metric": pl.Series("metric", [r["metric"] for r in rows], dtype=pl.Utf8)}
    for c in ("a", "b"):  # Float64 when every value is a number, else text (numbers as %.6g)
        v = [r[c] for r in rows]
        cols[c] = pl.Series(c, [None if x is None else float(x) for x in v], dtype=pl.Float64) if all(x is None or _num(x) for x in v) else \
            pl.Series(c, [None if x is None else _fmt(float(x) if _num(x) else x) for x in v], dtype=pl.Utf8)
    for c in ("delta", "pct"):
        cols[c] = pl.Series(c, [r[c] for r in rows], dtype=pl.Float64)
    return pl.DataFrame(cols)


def _more(items, n=3):
    return "; ".join(items[:n]) + (f"; and {len(items) - n} more" if len(items) > n else "")


@dataclass(repr=False)
class Comparison:
    """Result of `qb.runs.compare`. a, b: run ids. inputs: list of {field, a, b}, only the DIFFERENCES (None = absent in that run). metrics: DataFrame (metric, a, b, delta = b - a, pct = delta / |a| * 100;
    null where a side is missing or not a number; a / b are Float64 when all numbers, else text). same_script / same_data / same_engine / same_packages / same_seed: bool, None when a run has
    no manifest (unknown). notes: plain-English lines. `qb.show(c)` shows it in the Compare tab."""
    a: str
    b: str
    inputs: list
    metrics: object
    same_script: object = None
    same_data: object = None
    same_engine: object = None
    same_packages: object = None
    same_seed: object = None
    notes: list = field(default_factory=list)

    def __repr__(self):
        return (f"Comparison(a={self.a!r}, b={self.b!r}, input_differences={len(self.inputs)}, metrics={self.metrics.height}, same_script={self.same_script}, same_data={self.same_data}, "
                f"same_engine={self.same_engine}, same_packages={self.same_packages}, same_seed={self.same_seed})")

    def __qb_show__(self, title=None, tab=None, id=None, **opts):
        return _show(self, tab or "Compare")


def _show(c: Comparison, tab: str):
    import polars as pl
    from .show import show
    t = f"run {c.a} vs run {c.b}"
    if c.inputs:
        show(pl.DataFrame({"field": [r["field"] for r in c.inputs], "a": [_fmt(r["a"]) for r in c.inputs], "b": [_fmt(r["b"]) for r in c.inputs]}), title=f"Input differences: {t}", tab=tab)
    else:
        unk = c.same_script is None
        show("Inputs cannot be compared (a run has no manifest).\n" + "\n".join(c.notes) if unk else "Identical inputs.\n" + "\n".join(c.notes), title=f"Inputs: {t}", tab=tab)
    if c.metrics.height:
        show(c.metrics, title=f"Metrics: {t}", tab=tab)
    else:
        show("No metrics cards in either run.", title=f"Metrics: {t}", tab=tab)


def compare(a, b, root=None, show=True) -> Comparison:
    """Compare run `a` (before) with run `b` (after): which recorded INPUTS differ (script, data, engine, packages, git, seed, sweep ids, `qb.manifest.add` notes; only differences are listed)
    and how the metrics changed (delta = b - a). Read-only. With show=True (default) it also shows an input-difference table and the metrics table in the Compare tab. It cannot see what was
    not recorded: seeds a script creates itself, data edited in place with the same fingerprint inputs, code of other modules."""
    root = _root(root)
    ia, ib = _rid(a), _rid(b)
    _, mta, ma, ca, na = _read(root, ia)
    _, mtb, mb, cb, nb = _read(root, ib)
    notes = []
    for rid, m in ((ia, mta), (ib, mtb)):
        if m is not None and _status(m) not in ("ok",):
            notes.append(f"run {rid} ended with status {_status(m)}: its metrics may be incomplete")
    notes += [n for n in na + nb if "no manifest" in n or "meta.json" in n]
    fa, fb = _flat(ca), _flat(cb)
    for rid, f in ((ia, fa), (ib, fb)):
        if not f:
            notes.append(f"run {rid} has no metrics card (qb.metrics / qb.show of a dict)")
    met = _metrics(fa, fb)
    inputs, same = [], {}
    if ma is not None and mb is not None:
        inputs = _inputs(ma, mb)
        top = lambda f: f.split(".")[0].split("[")[0]
        diff = {k: [r for r in inputs if top(r["field"]) == k] for k in ("script", "script_sha256", "engine_version", "packages", "git", "seed", "data", "sweep", "extra")}
        same = {"same_script": not (diff["script"] or diff["script_sha256"]), "same_data": not diff["data"], "same_engine": not diff["engine_version"], "same_packages": not diff["packages"],
                "same_seed": not diff["seed"]}
        if diff["script"] or diff["script_sha256"]:
            notes.append("script changed (" + ("path differs" if diff["script"] else "content hash differs") + ")")
        if diff["data"]:
            what = {}
            for r in diff["data"]:
                k = r["field"][len("data["):].split("]")[0]
                f = r["field"].split("].")[1] if "]." in r["field"] else ("only in run A" if r["b"] is None else "only in run B")
                what.setdefault(k, []).append(f)
            notes.append("data differs (" + _more([f"{k}: {', '.join(v)}" + (" changed" if not v[0].startswith("only") else "") for k, v in what.items()]) + "): results are not comparable")
        if diff["engine_version"]:
            notes.append(f"engine version differs ({_fmt(ma.get('engine_version'))} -> {_fmt(mb.get('engine_version'))}): sweep ids and numbers can differ")
        if diff["packages"]:
            notes.append("packages differ: " + _more([f"{r['field'][9:]} {_fmt(r['a'])} -> {_fmt(r['b'])}" for r in diff["packages"]]))
        if any(r["field"] == "python" for r in inputs):
            notes.append(f"python version differs ({_fmt(ma.get('python'))} -> {_fmt(mb.get('python'))})")
        if diff["seed"]:
            notes.append(f"seed differs ({_fmt(ma.get('seed'))} -> {_fmt(mb.get('seed'))})")
        if any(r["field"] == "git.commit" for r in diff["git"]):
            notes.append("git commit differs")
        for rid, m in (("A", ma), ("B", mb)):
            if _dict(m.get("git")).get("dirty"):
                notes.append(f"git dirty in run {rid}: uncommitted changes are not recorded")
        if diff["sweep"]:
            notes.append("sweep id differs (parameters, data or engine changed): " + _more([r["field"][6:-4] for r in diff["sweep"]]))
        if diff["extra"]:
            notes.append("your manifest notes differ: " + _more([f"{r['field'][6:]} {_fmt(r['a'])} -> {_fmt(r['b'])}" for r in diff["extra"]]))
        if same["same_script"] and same["same_data"]:
            why = [n for n, k in (("packages", "packages"), ("engine", "engine_version"), ("seed", "seed"), ("git", "git"), ("sweeps", "sweep"), ("params", "extra")) if diff[k]]
            if why:
                notes.insert(0, f"same script and same data: differences come from {'/'.join(why)} only")
        if not inputs:
            notes.insert(0, "identical recorded inputs" + (": a different result comes from something not recorded (an unseeded random draw, a seed you set yourself, edited data, another module)"
                                                            if met.height and (met["delta"].drop_nulls().abs() > 0).any() else " and identical results" if met.height else ""))
    c = Comparison(ia, ib, inputs, met, same.get("same_script"), same.get("same_data"), same.get("same_engine"), same.get("same_packages"), same.get("same_seed"), notes)
    if show:
        _show(c, "Compare")
    return c

"""Results (server side): per-run folders, items.jsonl tail, table paging over Parquet (polars, lazy import)."""
import asyncio, json, os, re, shutil
from datetime import datetime
from pathlib import Path

KEEP = 30
MAX_LIMIT = 2000
RUN_ID = re.compile(r"[0-9]{1,9}")
DATA_FILE = re.compile(r"[0-9]{1,9}\.(parquet|json|html|png|jpg|gif|webp|svg)")
LOD_FILE = re.compile(r"[0-9]{1,9}\.t[0-9]{1,3}[xy]\.npy")  # full-resolution line data written by qb.show (never user-named)
LOD_MIN, LOD_MAX = 200, 50_000
DERIVED = re.compile(r"d[0-9]{1,4}\.parquet")  # tables derived by the server (summary); item numbers n < 0 map to these files
AGGS = {"count", "sum", "mean", "min", "max", "median", "std"}
NEEDS_NUM = {"sum", "mean", "median", "std"}
CHARTS = {"histogram", "line", "scatter", "box"}
SRC_FILE = re.compile(r"[0-9]{1,9}\.src\.parquet")  # editable-plot source columns written by qb.chart (never user-named)
CHART_ROWS, CHART_OPT_LEN = 2_000_000, 64
MAX_GROUPS, MAX_DERIVED, LINE_PTS, SCATTER_PTS, BOX_CATS = 100_000, 50, 2000, 5000, 30
OPS = {"contains", "=", "!=", ">", ">=", "<", "<=", "between", "isnull"}
MIME = {"json": "application/json", "html": "text/plain; charset=utf-8", "png": "image/png", "jpg": "image/jpeg",
        "gif": "image/gif", "webp": "image/webp", "svg": "image/svg+xml", "parquet": "application/octet-stream"}


class ResultError(ValueError):
    """Bad client input (run id, item, filter): the server maps it to HTTP 400/404."""


class ChartError(ResultError):
    """Invalid chart request (always HTTP 400, even when the message says 'missing role')."""


def atomic_json(p: Path, obj) -> None:
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(obj), "utf-8")
    os.replace(tmp, p)


def parse_lines(buf: bytes):
    """Split buf into (complete decoded items, remainder). A line without a trailing newline is still being written."""
    *lines, rest = buf.split(b"\n")
    items = []
    for ln in lines:
        try:
            it = json.loads(ln.decode("utf-8"))
            if isinstance(it, dict):
                items.append(it)
        except ValueError:
            pass  # corrupt line: skip, never crash the run
    return items, rest


class Tail:
    """Incremental reader of items.jsonl. Opens/closes per poll (default Windows share mode lets the child append meanwhile)."""

    def __init__(self, run_dir: Path):
        self.path, self.pos, self.rest = Path(run_dir) / "items.jsonl", 0, b""

    def read_new(self) -> list:
        try:
            with open(self.path, "rb") as f:
                f.seek(self.pos)
                chunk = f.read()
        except OSError:
            return []
        self.pos += len(chunk)
        items, self.rest = parse_lines(self.rest + chunk)
        return items


class RunStore:
    def __init__(self, root: Path, keep: int = KEEP):
        self.root, self.keep, self.live = Path(root), keep, set()  # live = run ids never pruned (the session run)
        self.root.mkdir(parents=True, exist_ok=True)

    def ids(self) -> list:
        return sorted((int(d.name) for d in self.root.iterdir() if d.is_dir() and RUN_ID.fullmatch(d.name)), reverse=True)

    def new(self, script: str) -> tuple:
        rid = str((self.ids() or [0])[0] + 1)
        d = self.root / rid
        (d / "data").mkdir(parents=True)
        (d / "items.jsonl").touch()
        atomic_json(d / "meta.json", {"id": rid, "path": script, "started": datetime.now().isoformat(timespec="seconds"),
                                       "seconds": None, "code": None, "stopped": False})
        return rid, d

    def finish(self, rid: str, seconds: float, code, stopped: bool) -> None:
        d = self.dir(rid)
        meta = self.meta(rid) or {"id": rid}
        atomic_json(d / "meta.json", {**meta, "seconds": seconds, "code": code, "stopped": stopped})
        for old in self.ids()[self.keep:]:
            if str(old) not in self.live:
                shutil.rmtree(self.root / str(old), ignore_errors=True)

    def delete(self, rid: str) -> None:
        shutil.rmtree(self.dir(rid), ignore_errors=True)

    def clear(self, keep=None) -> int:
        keep = {keep} if isinstance(keep, str) else set(keep or ())
        gone = [i for i in self.ids() if str(i) not in keep]
        for i in gone:
            shutil.rmtree(self.root / str(i), ignore_errors=True)
        return len(gone)

    def dir(self, rid: str) -> Path:
        if not isinstance(rid, str) or not RUN_ID.fullmatch(rid):
            raise ResultError("invalid run id")
        d = self.root / str(int(rid))
        if not d.is_dir():
            raise ResultError("run not found")
        return d

    def meta(self, rid: str):
        try:
            return json.loads((self.dir(rid) / "meta.json").read_text("utf-8"))
        except (OSError, ValueError, ResultError):
            return None

    def runs(self) -> list:
        return [m for m in (self.meta(str(i)) for i in self.ids()) if m]

    def items(self, rid: str) -> list:
        try:
            data = (self.dir(rid) / "items.jsonl").read_bytes()
        except OSError:
            return []
        return parse_lines(data)[0]

    def item(self, rid: str, n) -> dict:
        if not isinstance(n, int) or isinstance(n, bool):
            raise ResultError("invalid item number")
        for it in self.items(rid):
            if it.get("n") == n:
                return it
        raise ResultError("item not found")

    def file(self, rid: str, n: int) -> Path:
        if isinstance(n, int) and not isinstance(n, bool) and n < 0:  # derived table (summary): data/d<k>.parquet
            p = self.dir(rid) / "data" / f"d{-n}.parquet"
            if not DERIVED.fullmatch(p.name) or not p.is_file():
                raise ResultError("data file missing")
            return p
        name = self.item(rid, n).get("file", "")
        if not isinstance(name, str) or not DATA_FILE.fullmatch(name):
            raise ResultError("item has no data file")
        p = self.dir(rid) / "data" / name
        if not p.is_file():
            raise ResultError("data file missing")
        return p


    def chart_source(self, rid: str, n) -> Path:
        """Data behind a chart request: a table's Parquet (also derived tables, n < 0) or an editable plot's <n>.src.parquet."""
        if isinstance(n, int) and not isinstance(n, bool) and n >= 0 and self.item(rid, n).get("kind") in ("plot", "echarts", "d3"):
            p = self.dir(rid) / "data" / f"{n}.src.parquet"
            if not SRC_FILE.fullmatch(p.name) or not p.is_file():
                raise ResultError("this plot has no editable source (draw it with qb.chart(..., editable=True))")
            return p
        return self.file(rid, n)


ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
ERR_N = 900_000_000  # reserved item number of the synthetic error card (user items count from 1)


def error_item(run_dir: Path, tail: str, code) -> None:
    """Append the error card of a failed run (non-zero exit) to items.jsonl; it is restored with the run like any item."""
    text = ANSI.sub("", tail).strip()[-4000:] or "(no stderr output)"
    it = {"n": ERR_N, "kind": "text", "title": f"Run failed (exit {code})", "tab": "Error", "id": "__error", "text": text, "opts": {"error": True}}
    with open(Path(run_dir) / "items.jsonl", "ab") as f:
        f.write((json.dumps(it, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8"))


async def follow(run_dir: Path, send, done: asyncio.Event) -> None:
    """Poll items.jsonl (~100 ms) and forward every complete item over the WebSocket; drains once more after `done`."""
    tail = Tail(run_dir)
    while True:
        finished = done.is_set()
        for it in tail.read_new():
            await send({"type": "clear"} if it.get("kind") == "clear" else {"type": "result", "item": it})
        if finished:
            return
        await asyncio.sleep(0.1)


# ---- tables: structured filters only (no eval, no SQL strings) ----
def _pl():
    try:
        import polars as pl
    except ImportError:
        raise ResultError("polars is not installed (run: uv sync)")
    return pl


def _lazy(p: Path):
    pl = _pl()
    try:
        return pl.scan_parquet(p), pl
    except Exception as e:
        raise ResultError(f"cannot read table: {e}")


def _expr(pl, schema, f):
    if not isinstance(f, dict) or f.get("op") not in OPS or f.get("col") not in schema:
        raise ResultError("invalid filter")
    col, op, v, dt = pl.col(f["col"]), f["op"], f.get("value"), schema[f["col"]]
    if op == "isnull":
        return col.is_null()
    num = dt.is_numeric()
    if op == "=" and dt.is_temporal() and v is not None:  # "2023-05-01" matches every timestamp of that day
        return col.cast(pl.Utf8).str.starts_with(str(v)).fill_null(False)
    try:
        if op == "between":
            lo, hi = v
            lo, hi = (float(lo), float(hi)) if num else (str(lo), str(hi))
            return (col if num else col.cast(pl.Utf8)).is_between(pl.lit(lo), pl.lit(hi)).fill_null(False)  # lit: bare strings would be read as column names
        if op == "contains":
            return col.cast(pl.Utf8).str.to_lowercase().str.contains(str(v).lower(), literal=True).fill_null(False)
        c, v = (col, float(v)) if num else (col, v == "true" or v is True) if dt == pl.Boolean else (col.cast(pl.Utf8), str(v))
    except (TypeError, ValueError):
        raise ResultError("invalid filter value")
    out = {"=": c == v, "!=": c != v, ">": c > v, ">=": c >= v, "<": c < v, "<=": c <= v}[op]
    return out.fill_null(False)


def _query(p: Path, sort, filters, search):
    lf, pl = _lazy(p)
    schema = lf.collect_schema()
    for f in filters or []:
        lf = lf.filter(_expr(pl, schema, f))
    if search:
        lf = lf.filter(pl.any_horizontal(*[pl.col(c).cast(pl.Utf8).str.to_lowercase().str.contains(str(search).lower(), literal=True).fill_null(False)
                                          for c in schema])) if schema else lf
    sort = sort or []
    if sort:
        if not all(isinstance(s, dict) and s.get("col") in schema for s in sort):
            raise ResultError("invalid sort")
        lf = lf.sort([s["col"] for s in sort], descending=[bool(s.get("desc")) for s in sort], nulls_last=True)
    return lf, pl, schema


def _safe_cols(pl, schema):
    keep = lambda dt: dt.is_numeric() or dt in (pl.Boolean, pl.Utf8)
    return [pl.col(c) if keep(t) else pl.col(c).cast(pl.Utf8) for c, t in schema.items()]


def rows(p: Path, offset=0, limit=500, sort=None, filters=None, search=""):
    lf, pl, schema = _query(p, sort, filters, search)
    offset, limit = max(0, int(offset)), min(max(1, int(limit)), MAX_LIMIT)
    total = lf.select(pl.len()).collect().item()
    df = lf.slice(offset, limit).select(_safe_cols(pl, schema)).collect()
    clean = lambda v: None if isinstance(v, float) and v != v else v
    return {"total": total, "offset": offset, "rows": [[clean(v) for v in r] for r in df.rows()]}


def csv_chunks(p: Path, sort=None, filters=None, search="", step=50_000):
    lf, pl, schema = _query(p, sort, filters, search)
    off = 0
    while True:
        df = lf.slice(off, step).collect()
        if df.height == 0 and off:
            return
        yield df.write_csv(include_header=off == 0)
        off += step
        if df.height < step:
            return


def stats(p: Path, col: str, filters=None, search=""):
    lf, pl, schema = _query(p, None, filters, search)
    if col not in schema:
        raise ResultError("unknown column")
    c, num = pl.col(col), schema[col].is_numeric()
    r = lf.select(n=pl.len(), nulls=c.null_count(), uniq=c.n_unique(),
                  **({"min": c.min(), "max": c.max(), "mean": c.mean()} if num else {})).collect().row(0, named=True)
    out = {k: (None if isinstance(v, float) and v != v else v) for k, v in r.items()}
    if num and out.get("min") is not None and out.get("max") is not None:  # sparkline data for the header popover
        out["hist"] = _hist(lf, pl, col, 24, float(out["min"]), float(out["max"]))
    elif not num and out["n"]:
        out["top"] = [[None if v is None else str(v), int(k)] for v, k in lf.select(c.cast(pl.Utf8)).group_by(col).agg(pl.len().alias("k")).sort("k", descending=True).head(5).collect().iter_rows()]
    return out


# ---- zoom LOD: re-sample the visible x-range of a downsampled line trace from its full-resolution .npy (numpy only) ----
def lod(run_dir: Path, item: dict, trace, x0, x1, points=4000) -> dict:
    """Structured params only: trace index, x0/x1 (epoch ms for time axes), points (clamped to LOD_MIN..LOD_MAX).
    Returns {x, y, n (raw points in range), lod (True when re-sampled)}; raw points are returned when the range is small enough."""
    import numpy as np
    from qb.show import lttb
    try:
        trace, x0, x1, points = int(trace), float(x0), float(x1), int(points)
    except (TypeError, ValueError):
        raise ResultError("invalid lod parameters")
    meta = ((item.get("opts") or {}).get("lod") or {}).get(str(trace))
    if not isinstance(meta, dict) or not 0 <= trace < 1000:
        raise ResultError("trace has no lod data")
    if not (np.isfinite(x0) and np.isfinite(x1)) or x0 >= x1:
        raise ResultError("invalid lod range")
    points, n = min(max(points, LOD_MIN), LOD_MAX), item.get("n")
    names = [f"{int(n)}.t{trace}{a}.npy" for a in "xy"]
    if not all(LOD_FILE.fullmatch(nm) and (Path(run_dir) / "data" / nm).is_file() for nm in names):
        raise ResultError("lod data missing")
    x, y = (np.load(Path(run_dir) / "data" / nm, mmap_mode="r", allow_pickle=False) for nm in names)
    i0, i1 = max(0, int(np.searchsorted(x, x0, "left")) - 1), min(len(x), int(np.searchsorted(x, x1, "right")) + 1)  # +-1 sample: the line reaches the edges
    xs, ys = np.asarray(x[i0:i1]), np.asarray(y[i0:i1])
    sampled = len(xs) > points
    if sampled:
        k = lttb(xs.astype("float64"), ys, points)
        xs, ys = xs[k], ys[k]
    xo = xs.astype("datetime64[ms]").astype(str).tolist() if meta.get("time") else xs.tolist()
    return {"x": xo, "y": ys.tolist(), "n": i1 - i0, "lod": sampled}


# ---- column stats extras, table -> chart, summary (all structured requests, polars lazy; no eval / SQL strings) ----
def _need(v, msg):
    if v is None or v == "":
        raise ResultError(msg)
    return v


def _num(pl, col):
    return pl.col(col).cast(pl.Float64)


def _hist(lf, pl, col, bins, lo, hi) -> list:
    """Equal-width bin counts of a numeric column (polars group_by, no full collect). lo == hi -> one bin."""
    bins = min(max(int(bins), 1), 200)
    if lo is None or hi is None or lo == hi:
        return [lf.select(_num(pl, col).is_finite().sum()).collect().item() or 0]
    idx = ((_num(pl, col) - lo) / (hi - lo) * bins).floor().clip(0, bins - 1).cast(pl.Int32).alias("b")
    got = dict(lf.filter(_num(pl, col).is_finite()).select(idx).group_by("b").agg(pl.len().alias("n")).collect().iter_rows())
    return [int(got.get(i, 0)) for i in range(bins)]


def _derived(p: Path, df) -> tuple:
    """Write a server-derived table next to the run data (tmp + os.replace) and return (n, file); oldest derived files are pruned."""
    d = p.parent
    ks = sorted(int(f.name[1:-8]) for f in d.glob("d*.parquet") if DERIVED.fullmatch(f.name))
    for k in ks[: max(0, len(ks) - MAX_DERIVED + 1)]:
        (d / f"d{k}.parquet").unlink(missing_ok=True)
    k = (ks[-1] if ks else 0) + 1
    tmp = d / f"d{k}.parquet.tmp"
    df.write_parquet(tmp)
    os.replace(tmp, d / f"d{k}.parquet")
    return -k, f"d{k}.parquet"


def summary(p: Path, req: dict, filters=None, search="") -> dict:
    """req = {group_by:[cols], aggs:[{col, fn}]}; col '*' is allowed for count. Result is stored as a derived Parquet table (n < 0)."""
    if not isinstance(req, dict):
        raise ResultError("invalid summary request")
    lf, pl, schema = _query(p, None, filters, search)
    by, aggs = req.get("group_by") or [], req.get("aggs") or []
    if not isinstance(by, list) or not isinstance(aggs, list) or len(by) > 4 or not 1 <= len(aggs) <= 16 or any(c not in schema for c in by) or len(set(by)) != len(by):
        raise ResultError("invalid summary: group_by columns or aggs")
    exprs, names = [], set(by)
    for a in aggs:
        if not isinstance(a, dict) or a.get("fn") not in AGGS or not (a.get("col") in schema or (a.get("col") == "*" and a.get("fn") == "count")):
            raise ResultError("invalid agg")
        col, fn = a["col"], a["fn"]
        if fn in NEEDS_NUM and not schema[col].is_numeric():
            raise ResultError(f"invalid agg: {fn} needs a numeric column")
        name = "count" if col == "*" else f"{fn}({col})"
        if name in names:
            raise ResultError("duplicate agg")
        names.add(name)
        e = pl.len() if col == "*" else {"count": lambda c: c.count(), "sum": lambda c: c.sum(), "mean": lambda c: c.mean(), "min": lambda c: c.min(),
                                         "max": lambda c: c.max(), "median": lambda c: c.median(), "std": lambda c: c.std()}[fn](pl.col(col))
        exprs.append(e.alias(name))
    out = lf.group_by(by).agg(exprs).sort(by, nulls_last=True) if by else lf.select(exprs)
    df = out.head(MAX_GROUPS).collect()
    n, file = _derived(p, df)
    return {"n": n, "file": file, "rows": df.height, "truncated": df.height >= MAX_GROUPS, "columns": [{"name": c, "dtype": str(t)} for c, t in df.schema.items()]}


def columns(p: Path) -> list:
    """[{name, dtype}] of a table / plot source (for the chart dialog's column pickers)."""
    return [{"name": c, "dtype": str(t)} for c, t in _lazy(p)[0].collect_schema().items()]


def catalog() -> list:
    """Chart registry for the viewer's chart dialog: ready + planned types, roles parsed ({name, dtypes, optional, multi})."""
    from qb import charts as qc
    ready = [(c.name, c.family, c.lib, c.tier, "ready", c.rolespec, c.opts, c.desc) for c in qc.CHARTS.values()]
    planned = [(n, f, lib, t, "planned", r, (), d) for n, f, t, lib, r, d in qc._planned()]
    return [{"type": n, "family": f, "lib": lib, "tier": t, "status": st, "desc": d, "opts": sorted(set(o) | qc.COMMON if st == "ready" else ()), "uses": qc.uses(n) if st == "ready" else [],
             "roles": [{"name": k, "dtypes": list(v[0]), "optional": v[1], "multi": v[2]} for k, v in qc.parse_roles(r).items()]} for n, f, lib, t, st, r, o, d in ready + planned]


def _opt(v):
    if v is None or isinstance(v, (bool, str)) and len(str(v)) <= CHART_OPT_LEN:
        return v
    if isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) < 1e12 and v == v:
        return v
    if isinstance(v, list) and len(v) <= 16 and all(isinstance(i, (int, float, str)) and not isinstance(i, bool) and len(str(i)) <= CHART_OPT_LEN for i in v):
        return v
    raise ChartError("invalid chart option value")


def chart_registry(p: Path, req: dict, sort=None, filters=None, search="") -> dict:
    """req = {type, roles:{role: column | [columns]}, opts:{..}} (option keys may also sit at the top level). Runs on the CURRENT filter + sort view.
    Everything is validated against the registry (type incl. aliases, roles, dtype classes, option whitelist + clamps) on an EMPTY frame first; only the used columns are collected."""
    from qb import charts as qc
    t = req.get("type")
    if not isinstance(t, str) or len(t) > 40:
        raise ChartError("invalid chart request")
    roles, extra = req.get("roles"), req.get("opts", {})
    if not isinstance(roles, dict) or not isinstance(extra, dict) or len(roles) > 16 or len(extra) > 32:
        raise ChartError("invalid chart request")
    lf, pl, schema = _query(p, sort, filters, search)
    try:
        t, pre = qc.resolve(t, {})
        c = qc.get(t)
        kw = {**pre}
        for k, v in roles.items():
            if k not in c.roles or not (isinstance(v, str) and len(v) <= 200 or isinstance(v, list) and len(v) <= 64 and all(isinstance(i, str) and len(i) <= 200 for i in v)):
                raise ChartError(f"chart {c.name!r}: invalid role {str(k)[:40]!r}")
            kw[k] = v
        for k, v in {**{k: v for k, v in req.items() if k not in ("type", "roles", "opts")}, **extra}.items():
            if k in c.roles:
                continue  # a role named at the top level is ignored: roles only come from `roles`
            if k not in qc.COMMON and k not in c.opts:
                raise ChartError(f"chart {c.name!r}: unknown option {str(k)[:40]!r}")
            kw[k] = _opt(v)
        _, broles, bopts = qc.bind(c, pl.DataFrame(schema=schema), kw)  # validation only: no rows are read
        used = list(dict.fromkeys(n for v in broles.values() for n in ([v] if isinstance(v, str) else v)))
        if any(opt and multi and r not in broles for r, (_, opt, multi) in c.roles.items()):  # optional column lists default to "all columns" (corr_matrix cols=...)
            used = list(schema)[:200]
        total = lf.select(pl.len()).collect().item()
        df = lf.select(used).collect() if total <= CHART_ROWS else lf.select(used).collect().gather_every(-(-total // CHART_ROWS))
        d2, r2, o2 = qc.bind(c, df, kw)
        sp = qc._build(c, d2, r2, o2, None)
    except ResultError:
        raise
    except ValueError as e:
        raise ChartError(str(e))
    except Exception as e:  # a builder tripped over odd data: a clear 400, never a stack trace
        raise ChartError(f"cannot draw {t!r} from these columns ({type(e).__name__})")
    if c.lib == "echarts":  # an ECharts type answers {kind, option}: the viewer opens it as an echarts card (the builder's own node cap travels as `sampled`)
        from qb.show import _ec, check_option
        opt = _ec(sp)
        samp = opt.pop("sampled", None)
        out = {"kind": "echarts", "option": check_option(opt)}
        if samp:
            out["sampled"] = samp
        if total > CHART_ROWS:
            out["sampled"] = [total, df.height]
        return out
    if c.lib == "d3":  # a D3 recipe answers {kind: "d3", payload}: the viewer opens it as a d3 card
        from qb.show import _ec, check_d3
        pay = check_d3(_ec(sp))
        if total > CHART_ROWS:
            pay["sampled"] = [total, df.height]
        return {"kind": "d3", "payload": pay}
    sp = _plain(sp)
    if total > CHART_ROWS:
        sp["sampled"] = [total, df.height]
    return sp


def _plain(o):
    """numpy / datetime64 / polars values -> JSON-able Python (same conversion qb.show uses for plots)."""
    from qb.show import _json
    return _json(o)


def chart(p: Path, req: dict, sort=None, filters=None, search="") -> dict:
    """Table/plot-source -> Plotly spec. A request with `roles` is registry driven (chart_registry); the original {type: histogram|line|scatter|box, x, y, by, bins} form keeps working."""
    if isinstance(req, dict) and "roles" in req:
        return chart_registry(p, req, sort, filters, search)
    return chart_legacy(p, req, sort, filters, search)


def chart_legacy(p: Path, req: dict, sort=None, filters=None, search="") -> dict:
    """Server-side aggregate/bin of the (filtered, sorted) table into a small Plotly spec: histogram | line (y vs row/x) | scatter | box by category."""
    import numpy as np
    from qb.show import lttb
    if not isinstance(req, dict) or req.get("type") not in CHARTS:
        raise ResultError("invalid chart request")
    lf, pl, schema = _query(p, sort, filters, search)
    t, col = req["type"], lambda k, num=True: (req.get(k) if req.get(k) in schema and (not num or schema[req.get(k)].is_numeric()) else None)
    if t == "histogram":
        x = _need(col("x"), "histogram needs a numeric column")
        mm = lf.select(lo=_num(pl, x).filter(_num(pl, x).is_finite()).min(), hi=_num(pl, x).filter(_num(pl, x).is_finite()).max()).collect().row(0)
        bins = min(max(int(req.get("bins") or 30), 5), 200)
        cnt = _hist(lf, pl, x, bins, mm[0], mm[1])
        lo, hi = mm
        w = (hi - lo) / bins if lo is not None and hi != lo else 1
        mid = [round(lo + (i + 0.5) * w, 10) for i in range(len(cnt))] if lo is not None else []
        return {"data": [{"type": "bar", "x": mid, "y": cnt, "name": x}], "layout": {"title": {"text": f"Histogram: {x}"}, "xaxis": {"title": {"text": x}}, "yaxis": {"title": {"text": "count"}}, "bargap": 0.02}}
    if t == "box":
        y, by = col("y"), col("by", False)
        if not y or not by:
            raise ResultError("box needs a numeric y and a category column")
        g = lf.group_by(by).agg(_n=pl.len(), _lo=pl.col(y).min(), _q1=pl.col(y).quantile(0.25), _med=pl.col(y).median(), _q3=pl.col(y).quantile(0.75), _hi=pl.col(y).max(), _mean=pl.col(y).mean()).sort("_n", descending=True).head(BOX_CATS).collect()
        c = {k: g[k].to_list() for k in g.columns}
        return {"data": [{"type": "box", "x": [str(v) for v in c[by]], "lowerfence": c["_lo"], "q1": c["_q1"], "median": c["_med"], "q3": c["_q3"], "upperfence": c["_hi"], "mean": c["_mean"], "name": y}],
                "layout": {"title": {"text": f"{y} by {by}"}, "xaxis": {"title": {"text": by}, "type": "category"}, "yaxis": {"title": {"text": y}}, "showlegend": False}}
    y = _need(col("y"), f"{t} needs a numeric y column")
    if t == "scatter":
        x = _need(col("x"), "scatter needs a numeric x column")
        n = lf.select(pl.len()).collect().item()
        d = lf.select([x, y] if x != y else [x]).drop_nulls().collect().gather_every(max(1, -(-n // SCATTER_PTS)))  # stride sample: never more than ~SCATTER_PTS raw points
        xs, ys = d[x].to_list(), d[y].to_list()
        return {"data": [{"type": "scattergl", "mode": "markers", "x": xs, "y": ys, "name": f"{y} vs {x}"}], "layout": {"title": {"text": f"{y} vs {x}"}, "xaxis": {"title": {"text": x}}, "yaxis": {"title": {"text": y}}}}
    xc = req.get("x")  # line: y vs row index, or vs a numeric/temporal x column
    if xc is not None and (xc not in schema or not (schema[xc].is_numeric() or schema[xc].is_temporal())):
        raise ResultError("invalid x column")
    d = lf.select([xc, y] if xc else [y]).drop_nulls().collect()
    yv = d[y].cast(pl.Float64).to_numpy()
    xv = d[xc].to_numpy() if xc else np.arange(len(yv))
    if xc:
        o = np.argsort(xv, kind="stable")
        xv, yv = xv[o], yv[o]
    xn = xv.astype("datetime64[ms]").astype("int64") if xv.dtype.kind == "M" else xv.astype("float64")
    ok = np.flatnonzero(np.isfinite(yv) & np.isfinite(xn.astype("float64")))
    k = ok[lttb(xn[ok].astype("float64"), yv[ok], LINE_PTS)] if len(ok) > LINE_PTS else ok
    xo = xv[k].astype("datetime64[ms]").astype(str).tolist() if xv.dtype.kind == "M" else xv[k].tolist()
    return {"data": [{"type": "scatter", "mode": "lines", "x": xo, "y": yv[k].tolist(), "name": y}], "layout": {"title": {"text": f"{y} vs {xc or 'row'}"}, "xaxis": {"title": {"text": xc or "row"}}, "yaxis": {"title": {"text": y}}}}

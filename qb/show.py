"""qb.show: result protocol, child side. Heavy payloads go to $QB_RUN_DIR/data/<n>.<ext> (tmp + os.replace, atomic),
then ONE complete JSON line is appended to items.jsonl. Without QB_RUN_DIR everything falls back to stdout."""
import base64, datetime as dt, io, itertools, json, math, os, re
from pathlib import Path

import numpy as np

KINDS = ("text", "metrics", "table", "plot", "html", "image", "echarts", "d3")
_n = itertools.count(1)
_TYPED = {"int8": "i1", "uint8": "u1", "int16": "i2", "uint16": "u2", "int32": "i4", "uint32": "u4", "float32": "f4", "float64": "f8"}
_IMG = {b"\x89PNG": "png", b"\xff\xd8\xff": "jpg", b"GIF8": "gif", b"RIFF": "webp", b"<svg": "svg", b"<?xm": "svg"}


def _dir():
    d = os.environ.get("QB_RUN_DIR")
    return Path(d) if d else None


def _np(a: np.ndarray):
    """Plotly typed-array encoding for big numeric arrays (compact for 100k+ points), plain lists otherwise."""
    if a.dtype.kind == "M":
        return a.astype("datetime64[ms]").astype(str).tolist()
    if a.size < 500 or a.dtype.kind not in "iuf":
        return _json(a.tolist()) if a.dtype.kind == "f" else a.tolist()  # NaN -> null (json allow_nan=False)
    if a.dtype.kind == "i" and a.dtype.itemsize == 8:  # Plotly has no int64
        a = a.astype("int32") if a.min() >= -2**31 and a.max() < 2**31 else a.astype("float64")
    elif a.dtype.kind == "u" and a.dtype.itemsize == 8:
        a = a.astype("float64")
    t = _TYPED[a.dtype.name]
    out = {"dtype": t, "bdata": base64.b64encode(np.ascontiguousarray(a).tobytes()).decode("ascii")}
    if a.ndim > 1:
        out["shape"] = ", ".join(map(str, a.shape))
    return out


def _poly(o):
    """Polars Series anywhere inside a plot spec -> numpy (tz-aware datetimes become UTC datetime64), so specs can use df["col"] directly."""
    if isinstance(o, dict):
        return {k: _poly(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_poly(v) for v in o]
    if type(o).__module__.startswith("polars") and hasattr(o, "to_numpy") and hasattr(o, "dtype"):
        tz = getattr(o.dtype, "time_zone", None)
        return (o.dt.replace_time_zone(None) if tz else o).to_numpy()
    return o


def _json(o):
    """Recursively make a Plotly spec JSON-safe (numpy, datetime, to_plotly_json objects)."""
    if isinstance(o, np.ndarray):
        return _np(o)
    if isinstance(o, np.generic):
        return o.item()
    if isinstance(o, dict):
        return {str(k): _json(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_json(v) for v in o]
    if hasattr(o, "to_plotly_json"):
        return _json(o.to_plotly_json())
    if isinstance(o, (dt.datetime, dt.date)):
        return o.isoformat()
    if isinstance(o, float) and o != o:
        return None
    return o


# ---- kind "echarts": the option is DATA (pure JSON). No functions, no custom drawing: validated here, scrubbed again in the viewer ----
EC_TOP = {"title", "tooltip", "legend", "grid", "xAxis", "yAxis", "polar", "radiusAxis", "angleAxis", "radar", "calendar", "parallel", "parallelAxis", "series", "color", "backgroundColor",
          "textStyle", "visualMap", "dataset", "dataZoom", "aria", "animation", "animationDuration", "animationDurationUpdate", "animationEasing", "progressive", "progressiveThreshold", "useUTC"}
EC_TYPES = {"graph", "tree", "treemap", "sankey", "line", "bar", "scatter", "effectScatter", "pie", "heatmap", "pictorialBar", "themeRiver", "sunburst", "funnel", "gauge", "radar", "boxplot", "candlestick", "parallel"}  # no "lines": its default tooltip is an XSS sink in ECharts < 6.1 (CVE-2026-45249)
EC_BAD_KEYS = {"renderItem", "graphic", "toolbox", "brush"}  # custom drawing / remote images / UI that writes files: named renderers live in the frontend instead
EC_SYM = {"symbol", "edgeSymbol", "icon"}  # keys whose strings may be image://<url> (a network request)
EC_MAX_BYTES = 64_000_000


def _ec(o):
    """numpy / polars / datetime -> plain JSON values for an ECharts option (no Plotly typed arrays; NaN and inf become null)."""
    o = _poly(o)
    if isinstance(o, np.ndarray):
        return _ec(o.astype("datetime64[ms]").astype(str).tolist() if o.dtype.kind == "M" else o.tolist())
    if isinstance(o, np.generic):
        o = o.item()
    if isinstance(o, dict):
        return {str(k): _ec(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_ec(v) for v in o]
    if isinstance(o, (dt.datetime, dt.date)):
        return o.isoformat()
    return None if isinstance(o, float) and not math.isfinite(o) else o


def check_option(opt, _key="", _d=0):
    """Reject anything that is not plain chart data: unknown top-level fields, series types that need code (custom), renderItem/graphic/toolbox,
    image:// symbols, non-template formatters. Returns the option; raises ValueError with the offending path."""
    if _d == 0:
        if not isinstance(opt, dict) or not isinstance(opt.get("series"), (list, dict)):
            raise ValueError("echarts option must be a dict with a 'series' list")
        bad = sorted(set(opt) - EC_TOP)
        if bad:
            raise ValueError(f"echarts option: unsupported field(s) {bad}; allowed: {sorted(EC_TOP)}")
        for s in [opt["series"]] if isinstance(opt.get("series"), dict) else opt.get("series", []):
            if not isinstance(s, dict) or s.get("type") not in EC_TYPES:
                raise ValueError(f"echarts option: series type {s.get('type') if isinstance(s, dict) else s!r} is not supported (custom needs code); allowed: {sorted(EC_TYPES)}")
    if _d > 40:
        raise ValueError("echarts option is nested too deeply")
    if isinstance(opt, str):
        if _key in EC_SYM and re.match(r"\s*image://", opt, re.I):
            raise ValueError(f"echarts option: {_key}={opt[:30]!r} would load a remote image; use a built-in symbol or path://")
        if _key == "formatter" and (re.search(r"function\s*\(|=>", opt) or len(opt) > 500):
            raise ValueError("echarts option: formatter must be a short template string like '{b}: {c}', not a function")
    elif isinstance(opt, (list, tuple)):
        for v in opt:
            check_option(v, _key, _d + 1)
    elif isinstance(opt, dict):
        for k, v in opt.items():
            if k in EC_BAD_KEYS:
                raise ValueError(f"echarts option: field {k!r} is not allowed (no custom drawing, remote images or file-writing UI)")
            check_option(v, k, _d + 1)
    return opt


# ---- kind "d3": {recipe, data, opts}. The recipe NAME selects a fixed renderer in frontend/d3charts.js; data is pure JSON, opts a small whitelist. No code, no functions ----
D3_RECIPES = {"chord", "arc_diagram", "edge_bundling", "circle_packing", "voronoi", "word_cloud", "chernoff", "choropleth", "proportional_symbol", "dot_density", "flow_map", "cartogram", "isopleth", "geo_scatter"}
D3_OPTS = {"projection", "scheme", "rotate", "beta", "directed", "order", "levels", "power", "per", "labels", "max_words", "spin", "ncols", "seed", "relax", "unit"}
D3_TOP = {"recipe", "data", "opts", "title", "sampled", "unmatched", "note"}
D3_PROJ = {"naturalEarth1", "equalEarth", "mercator", "orthographic"}
D3_MAX_BYTES = 32_000_000


def check_d3(p, _d=0):
    """Validate a d3 payload {recipe, data, opts, title?, sampled?, unmatched?, note?}: whitelisted recipe + option names, scalar option values, JSON-only data. Returns p."""
    if _d == 0:
        if not isinstance(p, dict) or p.get("recipe") not in D3_RECIPES:
            raise ValueError(f"d3 recipe must be one of {sorted(D3_RECIPES)}, got {p.get('recipe') if isinstance(p, dict) else p!r}")
        if set(p) - D3_TOP:
            raise ValueError(f"d3 item: unsupported field(s) {sorted(set(p) - D3_TOP)}; allowed: {sorted(D3_TOP)}")
        if not isinstance(p.get("data"), (dict, list)):
            raise ValueError("d3 item needs data (a dict or list of plain JSON values)")
        o = p.get("opts") or {}
        if not isinstance(o, dict) or set(o) - D3_OPTS:
            raise ValueError(f"d3 opts: unsupported field(s) {sorted(set(o) - D3_OPTS) if isinstance(o, dict) else o!r}; allowed: {sorted(D3_OPTS)}")
        for k, v in o.items():
            ok = v is None or isinstance(v, (bool, int, float)) or (isinstance(v, str) and len(v) <= 64) or (isinstance(v, list) and len(v) <= 4 and all(isinstance(i, (int, float)) and not isinstance(i, bool) for i in v))
            if not ok:
                raise ValueError(f"d3 opts.{k}: must be a number, bool, short string or a list of numbers")
        if o.get("projection") is not None and o["projection"] not in D3_PROJ:
            raise ValueError(f"d3 opts.projection must be one of {sorted(D3_PROJ)}")
    if _d > 12:
        raise ValueError("d3 data is nested too deeply")
    if isinstance(p, str):
        if len(p) > 2000:
            raise ValueError("d3 data: a string is longer than 2000 characters")
    elif isinstance(p, list):
        for v in p:
            check_d3(v, _d + 1)
    elif isinstance(p, dict):
        for k, v in p.items():
            if k in ("__proto__", "constructor", "prototype"):
                raise ValueError(f"d3 data: key {k!r} is not allowed")
            check_d3(v, _d + 1)
    elif not (p is None or isinstance(p, (bool, int, float))):
        raise ValueError(f"d3 data must be plain JSON, got {type(p).__name__}")
    return p


def _write(n: int, ext: str, data: bytes) -> str:
    d = _dir() / "data"
    d.mkdir(exist_ok=True)
    name = f"{n}.{ext}"
    tmp = d / (name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, d / name)  # readers never see a half-written payload
    return name


def _emit(item: dict) -> int:
    n = item["n"]
    line = (json.dumps(item, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")
    with open(_dir() / "items.jsonl", "ab") as f:  # one write = one complete line; the server only reads newline-terminated lines
        f.write(line)
        f.flush()
    return n


_STUDIO = {"title": 200, "subtitle": 300, "note": 300}  # Studio mode presets (opts.studio): text keys and their max length


def studio_opts(s) -> dict:
    """Validate `studio=dict(title=, subtitle=, note=, seq=)`: unknown keys raise, text is length-capped, seq (int >= 0) orders the card in Studio navigation."""
    if not isinstance(s, dict):
        raise ValueError("studio must be a dict, e.g. studio=dict(title='...', subtitle='...', note='...')")
    bad = set(s) - set(_STUDIO) - {"seq"}
    if bad:
        raise ValueError(f"studio: unknown key(s) {sorted(bad)}; allowed: {sorted(set(_STUDIO) | {'seq'})}")
    out = {k: str(s[k])[:n] for k, n in _STUDIO.items() if s.get(k) is not None}
    if s.get("seq") is not None:
        if isinstance(s["seq"], bool) or not isinstance(s["seq"], int) or not 0 <= s["seq"] <= 10_000:
            raise ValueError("studio.seq must be an int between 0 and 10000")
        out["seq"] = s["seq"]
    return out


def _item(kind, title, tab, id, opts, **extra) -> dict:
    it = {"n": next(_n), "kind": kind, **extra}
    for k, v in (("title", title), ("tab", tab), ("id", id)):
        if v is not None:
            it[k] = str(v)
    if opts:
        it["opts"] = _json(opts)
    return it


def lttb(x: np.ndarray, y: np.ndarray, n: int) -> np.ndarray:
    """Largest-Triangle-Three-Buckets: indices of n points that keep the visual shape of a line (numpy only)."""
    m = len(x)
    if n >= m or n < 3:
        return np.arange(m)
    size, a, idx = (m - 2) / (n - 2), 0, [0]
    for i in range(n - 2):
        s, e, ne = int(i * size) + 1, int((i + 1) * size) + 1, min(int((i + 2) * size) + 1, m)
        ax, ay = x[a], y[a]
        area = np.abs((ax - x[e:ne].mean()) * (y[s:e] - ay) - (ax - x[s:e]) * (y[e:ne].mean() - ay))
        a = s + int(area.argmax())
        idx.append(a)
    idx.append(m - 1)
    return np.asarray(idx)


def downsample(obj, limit: int = 200_000, keep: dict | None = None):
    """Plot spec -> (spec, [orig, kept] or None). Line traces (scatter/scattergl with lines, numeric/datetime x,y) above `limit`
    points are reduced with LTTB to limit//4 points (min 2000). Only x/y are thinned; limit=0 disables.
    `keep` (optional dict) receives {trace_index: (x, y, is_time)} with the full finite data of every thinned trace whose x is
    sorted (x as int64 ms for datetime, else float64) so show() can store it for server-side zoom LOD."""
    if hasattr(obj, "to_plotly_json"):
        obj = obj.to_plotly_json()
    if not limit or not isinstance(obj, dict) or not isinstance(obj.get("data"), (list, tuple)):
        return obj, None
    out, info = [], None
    for t in obj["data"]:
        try:
            ok = isinstance(t, dict) and t.get("type", "scatter") in ("scatter", "scattergl") and "lines" in (t.get("mode") or "lines")
            y = np.asarray(t["y"]) if ok else None
            tgt = max(2000, limit // 4)
            if y is None or y.ndim != 1 or y.dtype.kind not in "iuf" or len(y) <= limit or len(y) <= tgt:
                raise ValueError
            x = np.asarray(t["x"]) if t.get("x") is not None else np.arange(len(y))
            xn = x.astype("datetime64[ms]").astype("int64") if x.dtype.kind == "M" else x
            if x.shape != y.shape or xn.dtype.kind not in "iuf":
                raise ValueError
            fin = np.flatnonzero(np.isfinite(y) & np.isfinite(xn.astype("float64")))
            keep_i = fin[lttb(xn[fin].astype("float64"), y[fin].astype("float64"), tgt)]
            out.append({**t, "x": x[keep_i], "y": y[keep_i]})
            if keep is not None and bool(np.all(np.diff(xn[fin]) >= 0)):
                keep[len(out) - 1] = (xn[fin].astype("int64" if x.dtype.kind == "M" else "float64"), y[fin].astype("float64"), x.dtype.kind == "M")
            info = [(info or [0, 0])[0] + len(y), (info or [0, 0])[1] + len(keep_i)]
        except (ValueError, KeyError, TypeError):
            out.append(t)
    return ({**obj, "data": out} if info else obj), info


def _frame(obj):
    import polars as pl
    if isinstance(obj, pl.LazyFrame):
        obj = obj.collect()
    if isinstance(obj, pl.DataFrame):
        return obj
    if isinstance(obj, pl.Series):
        return obj.to_frame(obj.name or "value")
    if isinstance(obj, np.ndarray):
        if obj.ndim == 1:
            return pl.DataFrame({"value": obj})
        return pl.DataFrame({f"c{i}": obj[:, i] for i in range(obj.shape[1])})
    if isinstance(obj, dict):
        return pl.DataFrame({str(k): (v if len(v) else []) for k, v in obj.items()})
    if isinstance(obj, (list, tuple)) and obj and isinstance(obj[0], dict):
        return pl.DataFrame(list(obj))
    raise TypeError(f"cannot make a table from {type(obj).__name__}")


def _ascii(df, rows=20) -> str:
    cols = df.columns
    body = [[str(v) for v in r] for r in df.head(rows).rows()]
    w = [max(len(c), *(len(r[i]) for r in body), 1) for i, c in enumerate(cols)] if body else [len(c) for c in cols]
    fmt = lambda r: "  ".join(x.rjust(w[i]) for i, x in enumerate(r))
    more = f"\n... {df.height - rows} more rows" if df.height > rows else ""
    return "\n".join([fmt(cols), fmt(["-" * x for x in w]), *map(fmt, body)]) + more + f"\n[{df.height} rows x {len(cols)} cols]"


def _is_scalar(v):
    return v is None or isinstance(v, (str, bool, int, float, np.generic))


def detect(obj) -> str:
    mod = type(obj).__module__
    if isinstance(obj, str):
        return "text"
    if isinstance(obj, (bytes, bytearray)):
        return "image"
    if isinstance(obj, dict):
        if "series" in obj and isinstance(obj["series"], (list, dict)):
            return "echarts"
        if obj.get("recipe") in D3_RECIPES and "data" in obj:
            return "d3"
        if "data" in obj and isinstance(obj["data"], (list, tuple)):
            return "plot"
        if obj and all(_is_scalar(v) or (isinstance(v, dict) and "value" in v) for v in obj.values()):
            return "metrics"
        return "table"
    if hasattr(obj, "to_plotly_json"):
        return "plot"
    if mod.startswith("polars") or isinstance(obj, (np.ndarray, list, tuple)):
        return "table"
    raise TypeError(f"qb.show cannot display {type(obj).__name__}; pass kind= explicitly")


def show(obj, title=None, tab=None, id=None, kind=None, **opts):
    """Display obj in the Output panel (stdout when run outside Qubit). Same `id` replaces the earlier item."""
    if kind is None and hasattr(obj, "__qb_show__"):  # Result objects (qb.perf, qb.backtest, ...) show their own views
        return obj.__qb_show__(title, tab, id, **opts)
    if opts.get("studio") is not None:
        opts["studio"] = studio_opts(opts["studio"])
    else:
        opts.pop("studio", None)
    src = opts.pop("_src", None)  # qb.chart(editable=True): source columns stored next to the plot for "Edit chart"
    kind = kind or detect(obj)
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {KINDS}")
    standalone = _dir() is None
    if kind == "text":
        s = str(obj)
        if standalone:
            return print(f"== {title} ==\n{s}" if title else s)
        return _emit(_item(kind, title, tab, id, opts, text=s))
    if kind == "metrics":
        rows = [{"label": str(k), **(v if isinstance(v, dict) else {"value": v})} for k, v in dict(obj).items()]
        if standalone:
            return print((f"== {title} ==\n" if title else "") + "\n".join(f"{r['label']}: {r['value']}" for r in rows))
        return _emit(_item(kind, title, tab, id, opts, metrics=_json(rows)))
    if kind == "table":
        df = _frame(obj)
        for key in ("formats", "colors"):  # fail early in the script, not silently in the viewer
            bad = [c for c in (opts.get(key) or {}) if c not in df.columns]
            if bad:
                raise ValueError(f"{key}: unknown column(s) {bad}; table has {df.columns}")
        if standalone:
            return print((f"== {title} ==\n" if title else "") + _ascii(df))
        it = _item(kind, title, tab, id, opts, file="")
        n = it["n"]
        it["file"] = _write(n, "parquet", _parquet(df))
        it["rows"], it["columns"] = df.height, [{"name": c, "dtype": str(t)} for c, t in df.schema.items()]
        return _emit(it)
    if kind == "plot":
        full = {}
        obj = _poly(obj)
        obj, ds = downsample(obj, int(opts.get("max_points", 200_000)), full)
        if ds:
            opts["downsampled"] = ds
        spec = _json(obj)
        if standalone:
            return print(f"[plot: {title or 'untitled'}, {len(spec.get('data', []))} traces]")
        it = _item(kind, title, tab, id, opts, file="")
        n = it["n"]
        if src is not None:
            _write(n, "src.parquet", _parquet(src))
        if full:  # full-resolution line data (.npy, memory-mapped by the server) so zooming can re-sample the visible range
            for i, (x, y, tm) in full.items():
                for ax, a in (("x", x), ("y", y)):
                    b = io.BytesIO()
                    np.save(b, a, allow_pickle=False)
                    _write(n, f"t{i}{ax}.npy", b.getvalue())
            it.setdefault("opts", {})["lod"] = {str(i): {"n": len(x), "time": tm} for i, (x, y, tm) in full.items()}
        it["file"] = _write(n, "json", json.dumps(spec, ensure_ascii=False, allow_nan=False).encode("utf-8"))
        return _emit(it)
    if kind == "echarts":
        opt = check_option(_ec(obj))
        data = json.dumps(opt, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
        if len(data) > EC_MAX_BYTES:
            raise ValueError(f"echarts option is {len(data) // 10**6} MB (limit {EC_MAX_BYTES // 10**6} MB); aggregate or sample first")
        if standalone:
            return print(f"[echarts: {title or 'untitled'}, {len(opt['series']) if isinstance(opt['series'], list) else 1} series]")
        it = _item(kind, title, tab, id, opts, file="")
        n = it["n"]
        if src is not None:
            _write(n, "src.parquet", _parquet(src))
        it["file"] = _write(n, "json", data)
        return _emit(it)
    if kind == "d3":
        pay = check_d3(_ec(obj))
        data = json.dumps(pay, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
        if len(data) > D3_MAX_BYTES:
            raise ValueError(f"d3 payload is {len(data) // 10**6} MB (limit {D3_MAX_BYTES // 10**6} MB); aggregate or sample first")
        if standalone:
            return print(f"[d3 {pay['recipe']}: {title or 'untitled'}, {len(data)} bytes]")
        it = _item(kind, title, tab, id, opts, file="", recipe=pay["recipe"])
        n = it["n"]
        if src is not None:
            _write(n, "src.parquet", _parquet(src))
        it["file"] = _write(n, "json", data)
        return _emit(it)
    if kind == "image":
        data = Path(obj).read_bytes() if isinstance(obj, (str, os.PathLike)) else bytes(obj)
        ext = next((e for sig, e in _IMG.items() if data[:4].startswith(sig) or data.lstrip()[:4] == sig), "png")
        if standalone:
            return print(f"[image: {title or 'untitled'}, {len(data)} bytes]")
        it = _item(kind, title, tab, id, opts, file="")
        n = it["n"]
        it["file"] = _write(n, ext, data)
        return _emit(it)
    s = str(obj)  # html
    if standalone:
        return print(f"[html: {title or 'untitled'}, {len(s)} chars]")
    it = _item(kind, title, tab, id, opts, file="")
    n = it["n"]
    it["file"] = _write(n, "html", s.encode("utf-8"))
    return _emit(it)


def _parquet(df) -> bytes:
    b = io.BytesIO()
    df.write_parquet(b)
    return b.getvalue()


def progress(value, total=None, id="progress", title="Progress", tab=None, label=None, **o):
    """Live progress card (same `id` replaces it). `total` given: value/total; else value is a 0..1 fraction."""
    v, t = float(value), (float(total) if total else None)
    if not 0 <= v <= (t or 1) + 1e-9:
        raise ValueError("progress: value must be within 0..total (0..1 when total is omitted)")
    f = v / t if t else v
    rows = {label or "Progress": f"{f * 100:.0f}%", **({"Done": f"{v:g} / {t:g}"} if t else {})}
    if _dir() is None:
        return print(f"[{title}] {f * 100:.0f}%" + (f" ({v:g}/{t:g})" if t else ""))
    return show(rows, title, tab, id, "metrics", progress=round(f, 6), **o)


def clear():
    """Remove all items from the Output panel (new `clear` line in items.jsonl)."""
    if _dir() is not None:
        _emit({"n": next(_n), "kind": "clear"})


def table(df, title=None, tab=None, id=None, **o):
    """Show a DataFrame / array / list of dicts as a paged table card."""
    return show(df, title, tab, id, "table", **o)
def plot(fig, title=None, tab=None, id=None, **o):
    """Show a Plotly figure dict (`{"data": [...], "layout": {...}}`) as a plot card."""
    return show(fig, title, tab, id, "plot", **o)
def metrics(d, title=None, tab=None, id=None, **o):
    """Show a dict of scalars as a metrics card (`{"value", "delta", "color"}` per entry allowed)."""
    return show(d, title, tab, id, "metrics", **o)
def text(s, title=None, tab=None, id=None, **o):
    """Show a string as a monospace text card."""
    return show(s, title, tab, id, "text", **o)
def html(s, title=None, tab=None, id=None, **o):
    """Show untrusted HTML in a sandboxed iframe card (no network, no token access)."""
    return show(s, title, tab, id, "html", **o)
def image(b, title=None, tab=None, id=None, **o):
    """Show PNG/JPEG bytes (or a file path) as an image card."""
    return show(b, title, tab, id, "image", **o)
def echarts(option, title=None, tab=None, id=None, **o):
    """Show an ECharts option (plain JSON dict, `"@token"` colours) as a chart card."""
    return show(option, title, tab, id, "echarts", **o)
def d3(recipe, data, title=None, tab=None, id=None, opts=None, **o):
    """Show a fixed D3 recipe (chord, choropleth, word_cloud, ...) with plain JSON data; `opts` = recipe options (projection, scheme, ...), no code."""
    return show({"recipe": recipe, "data": data, **({"opts": opts} if opts else {})}, title, tab, id, "d3", **o)

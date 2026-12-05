"""Plotly spec builders (plain dicts, no plotly package). One consistent signature: chart(x, y, *, name, title, xtitle, ytitle, fmt, **layout).
No colours or fonts here: the viewer applies the brand template. `fmt` = d3 tick format of the y axis (".1%", ",.0f"); extra kwargs are
merged into the layout. `y` may be an array or {series name: array}. NaN becomes null. P5a: the chart REGISTRY (bottom of this file + family modules dist/comp/rel/time) builds on these: qb.chart(type, df, **roles_and_opts)."""
import numpy as np

GL = 20_000  # above this many points use WebGL traces


def arr(v):
    """list / numpy / polars Series -> numpy (tz-aware datetimes become naive wall-clock time in that zone, like qb.plot)."""
    if hasattr(v, "dtype") and hasattr(v, "to_numpy") and type(v).__module__.startswith("polars"):
        tz = getattr(v.dtype, "time_zone", None)
        v = (v.dt.replace_time_zone(None) if tz else v).to_numpy()
    return np.asarray(v)


def _layout(title, xtitle, ytitle, fmt, layout):
    lay = {"xaxis": {}, "yaxis": {}}
    if title:
        lay["title"] = {"text": title}
    if xtitle:
        lay["xaxis"]["title"] = {"text": xtitle}
    if ytitle:
        lay["yaxis"]["title"] = {"text": ytitle}
    if fmt:
        lay["yaxis"]["tickformat"] = fmt
    for k, v in layout.items():
        lay[k] = {**lay.get(k, {}), **v} if isinstance(v, dict) and isinstance(lay.get(k), dict) else v
    return lay


def _cat(ax, v):
    """String labels (even "2024") must be a category axis, else Plotly reads them as numbers."""
    if arr(v).dtype.kind in "US" or arr(v).dtype == object:
        ax["type"] = "category"


def _series(y, name):
    return y if isinstance(y, dict) else {name: y}


def _hover(fmt):
    return f"%{{x}}<br>%{{y:{fmt or ''}}}<extra>%{{fullData.name}}</extra>"


def line(x, y, *, name="", title=None, xtitle=None, ytitle=None, fmt=None, mode="lines", shape=None, fill=None, **layout):
    x = arr(x)
    xy = {n: v if isinstance(v, tuple) else (x, v) for n, v in _series(y, name).items()}  # a series may bring its own (x, y)
    tr = [{"type": "scattergl" if len(arr(a)) > GL else "scatter", "mode": mode, "name": n, "x": arr(a), "y": arr(b), "hovertemplate": _hover(fmt),
           **({"line": {"shape": shape}} if shape else {}), **({"fill": fill} if fill else {})} for n, (a, b) in xy.items()]
    return {"data": tr, "layout": _layout(title, xtitle, ytitle, fmt, {"showlegend": len(tr) > 1, **layout})}


def area(x, y, **kw):
    return line(x, y, fill="tozeroy", **kw)


def scatter(x, y, **kw):
    return line(x, y, mode="markers", **kw)


def bar(x, y, *, name="", title=None, xtitle=None, ytitle=None, fmt=None, text=None, **layout):
    """Bars; `text` = per-bar labels (list of str). Several series -> grouped."""
    x = arr(x)
    tr = [{"type": "bar", "name": n, "x": x, "y": arr(v), "hovertemplate": _hover(fmt), **({"text": text, "textposition": "auto"} if text is not None else {})}
          for n, v in _series(y, name).items()]
    lay = _layout(title, xtitle, ytitle, fmt, {"showlegend": len(tr) > 1, "barmode": "group", **layout})
    _cat(lay["xaxis"], x)
    return {"data": tr, "layout": lay}


def heatmap(z, x, y, *, name="", title=None, xtitle=None, ytitle=None, fmt=None, text=None, zmid=0, **layout):
    """z[row=y][col=x]; `text` = matrix of cell labels. zmid=0 centres the diverging scale (use None for a sequential one)."""
    tr = {"type": "heatmap", "name": name, "z": arr(z).astype(float), "x": arr(x), "y": arr(y), "hoverongaps": False,
          "hovertemplate": f"%{{y}} %{{x}}<br>%{{z:{fmt or ''}}}<extra></extra>", **({"zmid": zmid} if zmid is not None else {}),
          **({"text": text, "texttemplate": "%{text}"} if text is not None else {})}
    lay = _layout(title, xtitle, ytitle, None, {"yaxis": {"autorange": "reversed"}, **layout})
    _cat(lay["xaxis"], x)
    _cat(lay["yaxis"], y)
    return {"data": [tr], "layout": lay}


def histogram(values, *, bins=40, normal=False, name="", title=None, xtitle=None, ytitle="count", fmt=None, **layout):
    """Histogram computed in numpy (so 1M values stay small); normal=True overlays the normal pdf with the same mean/std, scaled to counts."""
    v = arr(values).astype(float)
    v = v[np.isfinite(v)]
    cnt, edges = np.histogram(v, bins=bins)
    mid = (edges[:-1] + edges[1:]) / 2
    tr = [{"type": "bar", "name": name or "count", "x": mid, "y": cnt, "hovertemplate": f"%{{x:{fmt or ''}}}<br>%{{y}}<extra></extra>"}]
    if normal and len(v) > 2 and v.std() > 0:
        mu, sd = v.mean(), v.std()
        tr.append({"type": "scatter", "mode": "lines", "name": "normal", "x": mid, "y": len(v) * (edges[1] - edges[0]) * np.exp(-0.5 * ((mid - mu) / sd) ** 2) / (sd * np.sqrt(2 * np.pi))})
    lay = _layout(title, xtitle, ytitle, None, {"showlegend": normal, "bargap": 0.02, **layout})
    if fmt:
        lay["xaxis"]["tickformat"] = fmt
    return {"data": tr, "layout": lay}


# ======================= P5a chart registry: @chart(...) + qb.chart(...) =======================
import difflib, sys  # noqa: E402

FAMILIES = ("comparison", "distribution", "composition", "relationship", "time", "flow", "geo")
CHARTS: dict = {}  # type name -> Chart (ready entries; planned ones live in PLANNED below)
AGGS = ("mean", "sum", "count", "median", "min", "max", "first", "last")
COMMON = {"agg", "top", "sort", "bins", "window", "fmt", "log", "normalize", "stacked", "grouped", "max_points"}
EDIT_MAX, EDIT_CELLS, SCATTER_MAX = 500_000, 3_000_000, 200_000  # rows kept for an editable chart / raw scatter points sent to the browser
PRIO = "line bar histogram box violin heatmap corr_matrix scatter ecdf density qq candlestick waterfall control_chart correlogram".split()


def parse_roles(spec):
    """\"x:time|num|cat y:num color:cat? by:cat*\" -> {role: (dtype classes, optional, multiple)}."""
    out = {}
    for tok in spec.split():
        name, t = tok.split(":")
        out[name] = (tuple(t.strip("?*").split("|")), "?" in t, "*" in t)
    return out


class Chart:
    def __init__(s, fn, name, family, roles, lib, title, sample, opts, tier, desc):
        s.fn, s.name, s.family, s.rolespec, s.lib, s.title, s.sample, s.opts, s.tier = fn, name, family, roles, lib, title, sample, tuple(opts), tier
        s.roles, s.status, s.desc = parse_roles(roles), "ready", desc or (fn.__doc__ or "").strip().split("\n")[0]


def chart(name, family, roles, lib="plotly", title=None, sample=None, opts=(), tier="A", desc=None):
    """Register a builder `fn(df, roles, opts) -> plotly spec dict` (df = polars DataFrame, roles = {role: column | [columns]}, opts = validated
    options). `sample()` -> (df, kwargs) synthetic demo used by the gallery, tests and docs. Builders may normalise `roles` in place."""
    clash = {x.split(":")[0].rstrip("?*") for x in roles.split()} & {"id", "title", "tab", "height", "editable", "type", "data"}
    if clash:
        raise ValueError(f"chart {name!r}: role name(s) {sorted(clash)} collide with qb.chart() parameters, rename them")
    def deco(fn):
        CHARTS[name] = Chart(fn, name, family, roles, lib, title, sample, opts, tier, desc)
        return fn
    return deco


# planned types (P5b Plotly exotic, P5c ECharts, D3/map later): listed so that qb.charts.catalog() tells the truth about what exists
PLANNED = """parallel_coordinates|relationship|B|cols:num* color:num?|Parallel axes, one line per row
parallel_categories|flow|B|dims:cat* value:num?|Categorical parallel sets
scatter_matrix|relationship|B|cols:num* color:cat?|Pairwise scatter grid (SPLOM)
ternary|relationship|B|a:num b:num c:num|Three-part composition scatter
polar_bar|comparison|B|theta:cat r:num|Bars on a polar axis (e.g. by hour)
polar_line|time|B|theta:num r:num|Line on a polar axis
hexbin|relationship|B|x:num y:num|Hexagonal density bins
strip|distribution|B|y:num x:cat?|Jittered raw points per group
beeswarm|distribution|B|y:num x:cat?|Non-overlapping points per group
raincloud|distribution|B|y:num x:cat?|Half violin + box + raw points
rug|distribution|B|x:num|Tick marks of raw values under a density
split_violin|distribution|B|y:num x:cat color:cat|Two-sided violin per group
letter_value|distribution|B|y:num x:cat?|Boxen: more quantile boxes for big samples
pp|distribution|B|y:num|Probability-probability plot
joint|relationship|B|x:num y:num|Scatter with marginal histograms
lag_plot|relationship|B|y:num|y(t) vs y(t-k)
bland_altman|relationship|B|a:num b:num|Agreement plot: difference vs mean
residuals|relationship|B|x:num y:num|OLS residuals vs fitted
roc_curve|relationship|B|score:num label:cat|ROC curve + AUC
pr_curve|relationship|B|score:num label:cat|Precision-recall curve
lift_curve|relationship|B|score:num label:cat|Cumulative gains / lift
calibration|relationship|B|score:num label:cat|Reliability diagram
confusion_matrix|relationship|B|actual:cat pred:cat|Counts of actual vs predicted
mosaic|composition|B|a:cat b:cat|Marimekko / mosaic of two categories
waffle|composition|B|label:cat value:num?|Unit squares share chart
icicle|composition|B|path:cat* value:num?|Rectangular hierarchy
funnel_area|composition|B|stage:cat value:num|Funnel as stacked areas
bullet|comparison|B|y:cat value:num target:num?|Value vs target bands
error_bar|comparison|B|x:cat y:num|Mean with CI whiskers
forest|comparison|B|y:cat est:num lo:num hi:num|Estimates with intervals
tornado|comparison|B|y:cat lo:num hi:num|Sensitivity bars around a base
population_pyramid|comparison|B|y:cat x:num color:cat|Back-to-back bars
calendar_heatmap|time|B|x:time y:num|Day x week grid
seasonal_subseries|time|B|x:time y:num|Series split by month/weekday
streamgraph|time|B|x:time y:num color:cat|Centered stacked area
horizon|time|B|x:time y:num color:cat?|Folded bands for many series
sparkline_grid|time|B|x:time y:num color:cat|Small multiples of lines
range_area|time|B|x:time lo:num hi:num|Band between two series
fan_chart|time|B|x:time lo:num mid:num hi:num|Forecast / bootstrap fan
spaghetti|time|B|x:time y:num color:cat|Many paths with a highlighted median
drawdown|time|B|x:time y:num|Underwater curve
rolling_stat|time|B|x:time y:num|Rolling mean/std/Sharpe with band
monthly_returns|time|B|x:time y:num|Year x month return table
heikin_ashi|time|B|x:time open:num high:num low:num close:num|Smoothed candles
renko|time|B|x:time close:num|Fixed-size brick chart
point_figure|time|B|x:time close:num|X/O chart
volume_profile|time|B|y:num volume:num|Volume by price level
depth_chart|time|B|price:num size:num side:cat|Order-book depth
gantt|time|B|task:cat start:time end:time|Task / trade timeline
event_fan|time|B|t:num y:num|Event-study paths + mean
themeriver|time|C|x:time y:num color:cat|Flowing stacked river
calendar|time|C|x:time y:num|Calendar heatmap
candlestick_large|time|C|x:time open:num high:num low:num close:num|Millions of candles with zoom
line_large|time|C|x:time y:num|Large line with data zoom
scatter_large|relationship|C|x:num y:num|Million-point scatter
heatmap_large|relationship|C|x:num y:num z:num?|Large grid heatmap
graph|flow|C|source:cat target:cat value:num?|Force-layout network
tree|composition|C|path:cat*|Collapsible tree
pictorial_bar|comparison|C|x:cat y:num|Bars made of symbols
multi_gauge|flow|C|value:num*|Several gauges
liquid|composition|C|value:num|Liquid fill gauge
hex_tile_map|geo|D|region:cat value:num|Needs a reviewed tile-grid layout table (region, col, row); none is bundled and a made-up layout would mislead, so it is not drawn yet""".split("\n")
_LIB = {"B": "plotly", "C": "echarts", "D": "d3"}


# charts added in P8c (the P5b gallery skips them, chart_gallery_q.py shows them with their own checklist)
P8C = tuple("drawdown monthly_returns event_fan roc_curve pr_curve calibration confusion_matrix lift_curve residuals forest error_bar tornado depth_chart volume_profile heikin_ashi horizon rolling_stat seasonal_subseries spaghetti range_area split_violin funnel_area icicle lag_plot joint letter_value bland_altman rug polar_line pictorial_bar calendar multi_gauge".split())


# alias -> (canonical type, preset options): one implementation, several names people search for
ALIASES = {"coxcomb": ("nightingale_rose", {}), "polar_area": ("nightingale_rose", {}), "polar_bar": ("nightingale_rose", {"scale": "radius"}), "mosaic": ("marimekko", {}),
           "scatter_matrix": ("splom", {}), "parallel_categories": ("alluvial", {}), "timeline": ("gantt", {}), "euler": ("venn", {}), "stem_and_leaf": ("stem_leaf", {}),
           "force_graph": ("graph", {"layout": "force"}), "network_force": ("graph", {"layout": "force"}), "decision_tree": ("tree", {})}


def resolve(t, kw):
    t, pre = ALIASES.get(t, (t, {}))
    return t, {**pre, **kw}


def _planned():
    return [(n, f, t, _LIB[t], r, d) for n, f, t, r, d in (ln.split("|") for ln in PLANNED) if n not in CHARTS and n not in ALIASES]


def get(t):
    if t in CHARTS:
        return CHARTS[t]
    pl = {p[0]: p for p in _planned()}
    if t in pl:
        raise ValueError(f"chart {t!r} is planned (tier {pl[t][2]}, {pl[t][3]}) and not available yet ({pl[t][5]}); ready types: {', '.join(CHARTS)}")
    near = difflib.get_close_matches(str(t), [*CHARTS, *pl], 3)
    raise ValueError(f"unknown chart type {t!r}" + (f"; did you mean {near}?" if near else "") + "; see qb.chart('?') or qb.charts.catalog()")


def _pl():
    import polars as pl
    return pl


def kinds(dt, pl):
    """dtype -> set of role classes it can fill: num, time, cat (integers are valid categories, e.g. hour of day)."""
    if dt.is_numeric():
        return {"num", "cat"} if dt.is_integer() else {"num"}
    if dt.is_temporal():
        return {"time"}
    return {"cat"} if dt in (pl.Utf8, pl.Categorical, pl.Enum, pl.Boolean) else set()


def _usage(c, df=None):
    return f"roles: {c.rolespec}" + (f"; columns: {', '.join(f'{k}:{v}' for k, v in df.schema.items())}" if df is not None else "")


def bind(c, data, kw):
    """Validate data + role/option kwargs against chart `c` -> (polars df, {role: column|[columns]}, opts). Clear ValueErrors."""
    pl = _pl()
    kw = dict(kw)
    if isinstance(data, pl.LazyFrame):
        data = data.collect()
    df = data if isinstance(data, pl.DataFrame) else pl.DataFrame({str(k): v for k, v in data.items()}) if isinstance(data, dict) else pl.DataFrame()
    if data is not None and not isinstance(data, (pl.DataFrame, dict)):  # a bare array / Series fills the first role
        kw.setdefault(next(iter(c.roles)), data)
    new = []
    for k, v in list(kw.items()):  # arrays given directly as a role value become columns named like the role
        if k in c.roles and v is not None and not isinstance(v, str) and not (isinstance(v, (list, tuple)) and all(isinstance(i, str) for i in v)):
            new.append((v.alias(k) if isinstance(v, pl.Series) else pl.Series(k, arr(v))))
            kw[k] = k
    if new:
        df = df.with_columns(new) if df.width else pl.DataFrame(new)
    roles, opts = {}, {}
    for k, v in kw.items():
        if k in c.roles:
            roles[k] = v
        elif k in COMMON or k in c.opts:
            opts[k] = v
        else:
            raise ValueError(f"chart {c.name!r}: unknown argument {k!r}. {_usage(c)}; options: {', '.join(sorted(COMMON | set(c.opts)))}")
    if opts.get("agg", "mean") not in AGGS or opts.get("normalize", "none") not in ("none", "percent", "zscore") or opts.get("sort") not in (None, "x", "-x", "value", "-value"):
        raise ValueError(f"chart {c.name!r}: agg must be one of {AGGS}, normalize none|percent|zscore, sort x|-x|value|-value. {_usage(c)}")
    for k, lo, hi in (("top", 1, 1000), ("bins", 2, 500), ("window", 1, 10_000), ("max_points", 100, 5_000_000)):
        if k in opts:
            try:
                opts[k] = int(min(max(opts[k], lo), hi))
            except (TypeError, ValueError):
                raise ValueError(f"chart {c.name!r}: option {k!r} must be a number")
    for r, (types, opt, multi) in c.roles.items():
        v = roles.get(r)
        if v is None:
            if opt:
                continue
            raise ValueError(f"chart {c.name!r}: missing role {r!r} (a {'|'.join(types)} column). {_usage(c, df)}")
        names = [v] if isinstance(v, str) else list(v)
        if len(names) != 1 and not multi:
            raise ValueError(f"chart {c.name!r}: role {r!r} takes one column, got {names}")
        for n in names:
            if n not in df.columns:
                raise ValueError(f"chart {c.name!r}: role {r!r}: no column {n!r}. {_usage(c, df)}")
            if "any" not in types and not kinds(df.schema[n], pl) & set(types):
                raise ValueError(f"chart {c.name!r}: role {r!r} needs a {'|'.join(types)} column but {n!r} is {df.schema[n]}. {_usage(c, df)}")
        roles[r] = names if multi else names[0]
    return df, roles, opts



class _Rec(dict):
    """opts dict that remembers which keys a builder read."""
    seen: set

    def __init__(s, d):
        super().__init__(d)
        s.seen = set()

    def get(s, k, d=None):
        s.seen.add(k)
        return super().get(k, d)

    def __getitem__(s, k):
        s.seen.add(k)
        return super().__getitem__(k)

    def __contains__(s, k):
        s.seen.add(k)
        return super().__contains__(k)


_USES: dict = {}


def uses(name):
    """Options (own + COMMON) a builder actually reads, found by running its sample() with a recording opts dict (cached); the chart dialog shows only these."""
    if name not in _USES:
        c, rec = CHARTS[name], None
        try:
            df, kw = c.sample()
            df, roles, opts = bind(c, df, kw)
            rec = _Rec(opts)
            c.fn(df, roles, rec)
        except Exception:  # a sample that cannot run just falls back to the declared options
            pass
        _USES[name] = sorted((rec.seen if rec is not None else set()) & (COMMON | set(c.opts)) | set(c.opts))
    return _USES[name]


def _build(c, df, roles, opts, title):
    sp = c.fn(df, roles, opts)
    lay = sp if c.lib in ("echarts", "d3") else sp.setdefault("layout", {})  # ECharts options and D3 payloads carry their title at the top level
    if title or "title" not in lay:
        used = [n for v in roles.values() for n in ([v] if isinstance(v, str) else v)]
        lay["title"] = {"text": title or (c.title or f"{c.name.replace('_', ' ')}: " + ", ".join(dict.fromkeys(used))).format_map({k: ", ".join([v] if isinstance(v, str) else v) for k, v in roles.items()})}
    return sp


def spec(type, data=None, *, title=None, **kw):
    """Spec (plain dict, semantic colour tokens only) for a registry chart: a Plotly figure, or an ECharts option for lib=\"echarts\" types; qb.chart shows it, views use it directly."""
    type, kw = resolve(type, kw)
    c = get(type)
    df, roles, opts = bind(c, data, kw)
    return _build(c, df, roles, opts, title)


def draw(type, data=None, *, title=None, tab=None, id=None, height=None, editable=True, **kw):
    """qb.chart(type, data, *, title, tab, id, height, editable=True, **roles_and_opts). `qb.chart("?")` prints the catalog.
    editable=True stores the source next to the plot (<=500k rows; all columns of a small frame, else only the used ones) so the viewer's "Edit chart" can change type/axes/aggregation."""
    if type == "?":
        return print(catalog_text())
    studio = kw.pop("studio", None)  # Studio mode preset (title/subtitle/note), validated by qb.show
    type, kw = resolve(type, kw)
    c = get(type)
    df, roles, opts = bind(c, data, kw)
    sp = _build(c, df, roles, opts, title)
    o = {"height": height} if height else {}
    if studio is not None:
        o["studio"] = studio
    if sp.get("sampled"):
        o["sampled"] = sp.pop("sampled")
    src = None
    if editable:
        if df.height > EDIT_MAX:
            print(f"qb.chart({type!r}): Edit chart is off for {df.height:,} rows (limit {EDIT_MAX:,}); aggregate first or pass editable=False")
        else:
            used = list(dict.fromkeys(n for v in roles.values() for n in ([v] if isinstance(v, str) else v)))
            src, o["chart"] = (df if df.width <= 40 and df.height * df.width <= EDIT_CELLS else df.select(used)), {"type": c.name, "roles": roles, "opts": opts}
    from ..show import show
    ec = c.lib in ("echarts", "d3")
    return show(sp, (sp if ec else sp["layout"])["title"]["text"], tab, id, c.lib if ec else "plot", _src=src, **o)


def catalog():
    """polars table of every chart type: ready ones and planned (P5b/P5c/D3) ones."""
    pl = _pl()
    rows = [(c.name, c.family, c.lib, c.rolespec, c.tier, "ready", c.desc) for c in CHARTS.values()] + [(n, f, lib, r, t, "planned", d) for n, f, t, lib, r, d in _planned()]
    rows.sort(key=lambda r: (r[5] != "ready", r[4], FAMILIES.index(r[1]), r[0]))
    return pl.DataFrame(rows, schema=["type", "family", "lib", "roles", "tier", "status", "description"], orient="row")


def catalog_text():
    d = catalog().filter(_pl().col("status") == "ready")
    return "qb.chart(type, df, **roles_and_opts); ready types (roles: name:class, ? optional, * several):\n" + "\n".join(f"  {t:<17}{ro:<44}{de}" for t, ro, de in d.select("type", "roles", "description").rows()) + "\nplanned: see qb.charts.catalog()"


def catalog_md():
    """Markdown block for docs/CLAUDE.md (python -m qb.charts --write-docs); a test checks it is in sync."""
    d = catalog()
    ready, plan = d.filter(d["status"] == "ready"), d.filter(d["status"] == "planned")
    lines = ["| type | family | roles | what |", "|---|---|---|---|"] + [f"| `{t}` | {f} | `{r}` | {x} |" for t, f, r, x in ready.select("type", "family", "roles", "description").rows()]
    for tier, lib in (("B", "Plotly exotic"), ("C", "ECharts"), ("D", "D3/map")):
        lines.append(f"\nPlanned, tier {tier} ({lib}): " + ", ".join(plan.filter(plan["tier"] == tier)["type"].to_list()))
    return "\n".join(lines)


def suggest(df, x=None, y=None, color=None, top=8):
    """Ranked chart types that fit the given columns (dtype based; unspecified roles are filled with free columns)."""
    pl, given, out = _pl(), {k: v for k, v in (("x", x), ("y", y), ("color", color)) if v}, []
    for c in CHARTS.values():
        use, free, ok = {}, [n for n in df.columns if n not in given.values()], True
        for r, (types, opt, multi) in c.roles.items():
            n = given.get(r)
            if n is None and not opt:
                n = next((f for f in free if "any" in types or kinds(df.schema[f], pl) & set(types)), None)
                free.remove(n) if n else None
            if n is None:
                ok = ok and opt
                continue
            ok = ok and ("any" in types or bool(kinds(df.schema[n], pl) & set(types)))
            use[r] = n
        if ok and set(given.values()) <= set(use.values()):
            out.append((PRIO.index(c.name) if c.name in PRIO else 99, c.name, c.family, " ".join(f"{k}={v}" for k, v in use.items())))
    return pl.DataFrame(sorted(out)[:top], schema=["rank", "type", "family", "roles"], orient="row").drop("rank")


# ---- helpers shared by the family modules ----
def L(r, o, x=None, y=None, **kw):
    """Layout with axis titles from the role names, `fmt` tick format and `log` y axis; kw merged in."""
    nm = lambda k: ", ".join(r[k]) if isinstance(r.get(k), list) else r.get(k)
    if o.get("log") and "yaxis" not in kw:
        kw["yaxis"] = {"type": "log"}
    return _layout(None, nm("x") if x is None else x, nm("y") if y is None else y, o.get("fmt"), kw)


def fin(v):
    v = np.asarray(arr(v), float)
    return v[np.isfinite(v)]


def lab(s):
    return s.cast(_pl().Utf8).fill_null("(null)").to_list()


def clean(df, cols):
    """Only the used columns, rows with null/NaN/inf removed."""
    pl = _pl()
    d = df.select(list(dict.fromkeys(cols))).drop_nulls()
    fl = [c for c in d.columns if d.schema[c].is_float()]
    return d.filter(pl.all_horizontal(pl.col(c).is_finite() for c in fl)) if fl else d


def agg(df, keys, y, o, default="mean"):
    """group_by(keys) -> keys + 'v' = agg of y (row count when y is None or agg='count'); top=N keeps the N largest first-key groups, the rest become 'Other'."""
    pl = _pl()
    a = o.get("agg") or (default if y else "count")
    e = (pl.len() if a == "count" or not y else getattr(pl.col(y).cast(pl.Float64), a)()).alias("v")
    if o.get("top"):
        k0 = keys[0]
        keep = df.group_by(k0).agg(e).sort("v", descending=True, nulls_last=True).head(o["top"])[k0].to_list()
        df = df.with_columns(pl.when(pl.col(k0).is_in(keep)).then(pl.col(k0).cast(pl.Utf8)).otherwise(pl.lit("Other")).alias(k0))
    return df.group_by(keys).agg(e).sort(keys, nulls_last=True)


def norm(v, o, tot=None):
    v = np.asarray(v, float)
    n = o.get("normalize", "none")
    if n == "percent":
        return 100 * v / (np.nansum(v) if tot is None else tot)
    return (v - np.nanmean(v)) / (np.nanstd(v) or 1) if n == "zscore" else v


def cats(df, cat, val, color, o, sort=None, stack=False, default="mean"):
    """-> (labels, {series: [value per label]}): agg + top + sort + normalize for one category column and an optional colour split."""
    pl = _pl()
    g = agg(df, [cat] + ([color] if color else []), val, o, default)
    tot = g.group_by(cat, maintain_order=True).agg(pl.col("v").sum())
    s = o.get("sort", sort)
    tot = {"value": tot.sort("v", descending=True, nulls_last=True), "-value": tot.sort("v", nulls_last=True), "-x": tot.reverse()}.get(s, tot)
    keys = tot[cat].to_list()
    den, grand = dict(zip(keys, tot["v"].to_list())), float(g["v"].sum())
    series = {}
    for cv, d in (g.partition_by(color, as_dict=True, maintain_order=True).items() if color else [((None,), g)]):
        m = dict(zip(d[cat].to_list(), d["v"].to_list()))
        v = np.array([m.get(k, np.nan) for k in keys], float)
        if o.get("normalize") == "percent":
            v = 100 * v / np.array([den[k] for k in keys], float) if stack else 100 * v / grand
        else:
            v = norm(v, o)
        series["" if cv[0] is None else str(cv[0])] = v
    return [str(k) for k in keys], series


def split(df, c, top=12):
    """[(label, sub-frame)] per value of column c (one ('', df) when c is None), sorted by value, at most `top` largest groups."""
    if not c:
        return [("", df)]
    items = list(df.drop_nulls(c).partition_by(c, as_dict=True).items())
    if len(items) > top:
        items = sorted(items, key=lambda kv: -kv[1].height)[:top]
    return [(str(k[0]), d) for k, d in sorted(items, key=lambda kv: kv[0][0])]


def alpha_note():  # documentation anchor: "@token/NN" = the token's colour at NN% opacity (resolved in results.js)
    return "@accent/15"


# ---- synthetic demo data (deterministic): sample() of every registry entry, the gallery, tests and docs use these ----
def _d_ts():
    pl, rng, n = _pl(), np.random.default_rng(0), 240
    ts = np.datetime64("2024-01-01T00:00:00", "ms") + np.arange(n) * np.timedelta64(86_400_000, "ms")
    ret = rng.standard_t(4, 3 * n) * 0.01
    px = np.concatenate([100 * np.exp(np.cumsum(ret[i * n:(i + 1) * n])) for i in range(3)])
    return pl.DataFrame({"ts": np.tile(ts, 3), "sym": np.repeat(["BTC", "ETH", "SOL"], n), "hour": rng.integers(0, 24, 3 * n), "ret": ret, "price": px, "volume": rng.gamma(2.0, 1e3, 3 * n)})


def _d_cat():
    pl, rng = _pl(), np.random.default_rng(1)
    items = ["Trend", "Carry", "Value", "Momentum", "Basis", "Vol", "Macro", "Other"]
    return pl.DataFrame({"item": items * 2, "period": ["2023"] * 8 + ["2024"] * 8, "value": rng.normal(0.5, 4, 16).round(2), "score": rng.uniform(2, 10, 16).round(1), "loss": (rng.pareto(1.5, 16) * 10 + 1).round(1)})


def _d_ohlc():
    pl, rng, n = _pl(), np.random.default_rng(2), 120
    c = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, n)))
    o = np.r_[100, c[:-1]]
    hi, lo = np.maximum(o, c) * (1 + rng.uniform(0, 0.006, n)), np.minimum(o, c) * (1 - rng.uniform(0, 0.006, n))
    return pl.DataFrame({"ts": np.datetime64("2024-01-01", "ms") + np.arange(n) * np.timedelta64(3_600_000, "ms"), "open": o, "high": hi, "low": lo, "close": c, "volume": rng.gamma(2.0, 500, n)})


def _d_corr():
    pl, rng, n = _pl(), np.random.default_rng(3), 400
    a = rng.normal(size=n)
    b, c = 0.7 * a + rng.normal(size=n) * 0.7, -0.5 * a + rng.normal(size=n)
    return pl.DataFrame({"a": a, "b": b, "c": c, "d": rng.normal(size=n), "e": (a + b) ** 2, "grp": rng.choice(["x", "y", "z"], n)})


def _d_flow():
    pl = _pl()
    rows = [("Spot", "Binance", 50), ("Spot", "Coinbase", 20), ("Futures", "Binance", 80), ("Futures", "Bybit", 40), ("Options", "Deribit", 30),
            ("Binance", "BTC", 90), ("Binance", "ETH", 40), ("Coinbase", "BTC", 20), ("Bybit", "ETH", 25), ("Bybit", "BTC", 15), ("Deribit", "BTC", 30)]
    return pl.DataFrame(rows, schema=["source", "target", "value"], orient="row")


def _d_hier():
    pl, rng = _pl(), np.random.default_rng(4)
    rows = [(r, s, f"{s[:3]}{i}", float(rng.integers(5, 60))) for r, ss in (("Crypto", ("L1", "DeFi", "Meme")), ("FX", ("G10", "EM"))) for s in ss for i in range(3)]
    return pl.DataFrame(rows, schema=["region", "sector", "asset", "value"], orient="row")


_DEMO = {"btc": lambda: _d_ts().filter(_pl().col("sym") == "BTC"), "ts": _d_ts, "cat": _d_cat, "ohlc": _d_ohlc, "corr": _d_corr, "flow": _d_flow, "hier": _d_hier}


def demo(kind, **kw):
    """sample= helper: () -> (synthetic frame, kwargs for qb.chart)."""
    return lambda: (_DEMO[kind](), kw)


from . import comp, dist, rel, time  # noqa: E402,F401  (register the Tier A families)
from . import finance, sets  # noqa: E402,F401  (P5b Tier B; the B charts of comp/dist/rel/time live in those modules)
from . import quant  # noqa: E402,F401  (P8c Tier B: quant / classifier / estimate charts)
from . import net  # noqa: E402,F401  (P5c Tier C, ECharts: graph, tree)
from . import d3, geo  # noqa: E402,F401  (P8b Tier D, D3 recipes: chord, arc_diagram, ... and the map types)

"""Network & hierarchy charts (P5c, tier C, ECharts): graph (force / circular) and tree (orthogonal / radial). Builders return an ECharts OPTION
(plain JSON data, "@token" colours, no functions); the pure helpers (agg_edges cap_nodes graph_option tree_from_paths tree_from_parents cap_tree
tree_option) work on plain Python lists/dicts and are what tests/test_echarts.py checks by hand. P8c part 2 adds the other ECharts types (pictorial_bar calendar multi_gauge liquid
and the large-data heatmap_large scatter_large line_large candlestick_large), checked by tests/test_charts_p8c2.py."""
import math
from collections import deque

import numpy as np

from . import AGGS, _pl, agg, cats, chart, clean, demo, fin, lab

MAX_NODES, FORCE_MAX, LABEL_ALL, LABEL_TOP = 5000, 1500, 60, 30  # force layout is O(n^2) in the browser: above FORCE_MAX nodes it falls back to circular
LAYOUTS, ORIENTS = ("force", "circular"), ("LR", "RL", "TB", "BT")


def _cap(o, name, default=MAX_NODES):
    try:
        return int(min(max(o.get("max_nodes", default), 10), 50_000))
    except (TypeError, ValueError):
        raise ValueError(f"{name}: max_nodes must be a number")


def _pick(o, key, allowed, default, name):
    v = o.get(key, default)
    if v not in allowed:
        raise ValueError(f"{name}: {key} must be one of {allowed}, got {v!r}")
    return v


# ------------------------------- graph -------------------------------
def agg_edges(rows):
    """[(source, target, weight | None)] -> {(source, target): summed weight}; None counts 1, self loops are dropped."""
    out = {}
    for s, t, w in rows:
        if s != t:
            out[(s, t)] = out.get((s, t), 0.0) + (1.0 if w is None else float(w))
    return out


def cap_nodes(edges, max_nodes):
    """Keep the max_nodes strongest nodes (sum of |weight|), drop edges touching others -> (edges, {node: strength}, total node count)."""
    st = {}
    for (s, t), w in edges.items():
        st[s] = st.get(s, 0.0) + abs(w)
        st[t] = st.get(t, 0.0) + abs(w)
    total = len(st)
    if total > max_nodes:
        keep = set(sorted(st, key=lambda k: (-st[k], k))[:max_nodes])
        edges, st = {k: w for k, w in edges.items() if k[0] in keep and k[1] in keep}, {k: v for k, v in st.items() if k in keep}
    return edges, st, total


def graph_option(edges, *, layout="force", directed=False, max_nodes=MAX_NODES, name="graph"):
    """Aggregated edges -> ECharts graph option. Above FORCE_MAX nodes `force` becomes `circular` (a message is printed)."""
    edges, st, total = cap_nodes(edges, max_nodes)
    if not st:
        raise ValueError(f"{name}: no edges to draw (rows with a missing source/target/value or source == target are dropped)")
    n, smax = len(st), max(st.values()) or 1.0
    if layout == "force" and n > FORCE_MAX:
        print(f"{name}: {n:,} nodes is too many for the browser force layout (limit {FORCE_MAX:,}); using layout='circular'. Pass max_nodes={FORCE_MAX} to keep force.")
        layout = "circular"
    top = set(sorted(st, key=lambda k: (-st[k], k))[:LABEL_TOP])
    data = [{"name": k, "value": round(v, 6), "symbolSize": round(4 + 20 * math.sqrt(abs(v) / smax), 1), **({"label": {"show": True}} if n > LABEL_ALL and k in top else {})} for k, v in sorted(st.items())]
    wmax = max((abs(w) for w in edges.values()), default=1.0) or 1.0
    links = [{"source": s, "target": t, "value": round(w, 6), **({"lineStyle": {"width": round(0.5 + 3.5 * math.sqrt(abs(w) / wmax), 2)}} if len(edges) <= 3000 else {})} for (s, t), w in edges.items()]
    ser = {"type": "graph", "layout": layout, "roam": True, "draggable": layout == "force", "data": data, "links": links, "itemStyle": {"color": "@accent", "borderColor": "@bg", "borderWidth": 1},
           "label": {"show": n <= LABEL_ALL, "position": "right", "color": "@text"}, "lineStyle": {"color": "@dim/45", "curveness": 0.08, "width": 1},
           "emphasis": {"focus": "adjacency", "lineStyle": {"width": 3}} if n <= FORCE_MAX else {"focus": "none"}}
    if directed:
        ser.update(edgeSymbol=["none", "arrow"], edgeSymbolSize=[0, 7])
    if layout == "force":
        ser["force"] = {"repulsion": 80, "edgeLength": [30, 110], "gravity": 0.1, "friction": 0.6, "layoutAnimation": n <= 600}
    else:
        ser["circular"] = {"rotateLabel": n <= 100}
    opt = {"tooltip": {"trigger": "item", "formatter": "{b}: {c}"}, "series": [ser], "animation": n <= 600}
    if total > len(st):
        opt["sampled"] = [total, len(st)]
    return opt


@chart("graph", "flow", "source:cat target:cat value:num?", lib="echarts", tier="C", opts=("layout", "directed", "max_nodes"), sample=demo("flow", source="source", target="target", value="value"))
def graph(df, r, o):
    """Node-link graph from an edge list (duplicate source/target rows are summed; no value = row count): node size = total weight; layout=force (computed in the browser, dragging works) | circular; directed=True adds arrows; max_nodes (default 5000) keeps the strongest nodes (badge `sampled`); force falls back to circular above 1500 nodes."""
    lay = _pick(o, "layout", LAYOUTS, "force", "graph")
    d = clean(df, [r["source"], r["target"]] + ([r["value"]] if r.get("value") else []))
    ws = d[r["value"]].cast(float).to_list() if r.get("value") else [None] * d.height
    return graph_option(agg_edges(zip(lab(d[r["source"]]), lab(d[r["target"]]), ws)), layout=lay, directed=bool(o.get("directed")), max_nodes=_cap(o, "graph"))


# ------------------------------- tree -------------------------------
def tree_from_paths(rows, values=None, root_name="all"):
    """Path tuples (root -> leaf) with optional values -> nested {name, value, children}; a node's value is the sum of its rows and descendants
    (rows counted without values). One top-level node becomes the root, several get a synthetic root."""
    top = {}
    for i, p in enumerate(rows):
        v, level = 1.0 if values is None else float(values[i]), top
        for k in p:
            node = level.setdefault(k, {"name": k, "own": 0.0, "kids": {}})
            level = node["kids"]
        node["own"] += v
    order, stack = [], [{"name": root_name, "own": 0.0, "kids": top}]
    while stack:  # iterative: no recursion limit on deep paths
        n = stack.pop()
        order.append(n)
        stack.extend(n["kids"].values())
    made = {}
    for n in reversed(order):  # a node always comes after its parent in `order`, so reversed = children first
        n["value"] = n["own"] + sum(c["value"] for c in n["kids"].values())
        d = {"name": n["name"], "value": round(n["value"], 6)}
        if n["kids"]:
            d["children"] = [made[id(c)] for c in sorted(n["kids"].values(), key=lambda c: (-c["value"], c["name"]))]
        made[id(n)] = d
    root = made[id(order[0])]
    return root["children"][0] if len(root.get("children", ())) == 1 else root


def tree_from_parents(pairs, values=None, root_name="all"):
    """(parent, child) pairs (+ optional value of the child, shown as given) -> nested tree. Several roots get a synthetic root; a node with
    two parents or a cycle is a ValueError naming the node."""
    parent, val, seen, order = {}, {}, set(), []
    for i, (p, c) in enumerate(pairs):
        if p == c:
            raise ValueError(f"node {c!r} is its own parent")
        if parent.setdefault(c, p) != p:
            raise ValueError(f"node {c!r} has two parents ({parent[c]!r} and {p!r}); a tree needs exactly one")
        for k in (p, c):
            if k not in seen:
                seen.add(k)
                order.append(k)
        if values is not None:
            val[c] = round(float(values[i]), 6)
    nodes = {k: {"name": k, **({"value": val[k]} if k in val else {})} for k in order}
    for c, p in parent.items():
        nodes[p].setdefault("children", []).append(nodes[c])
    roots = [nodes[k] for k in order if k not in parent]
    if not roots:
        raise ValueError("no root node: every node has a parent (the edge list is a cycle)")
    reach, q = set(), deque(roots)
    while q:
        n = q.popleft()
        reach.add(n["name"])
        q.extend(n.get("children", ()))
    if len(reach) < len(nodes):
        raise ValueError(f"cycle in the parent/child columns near node {next(k for k in order if k not in reach)!r}")
    return roots[0] if len(roots) == 1 else {"name": root_name, "children": roots}


def cap_tree(root, cap):
    """Breadth-first copy that keeps the first `cap` nodes (the top levels survive) -> (root, total nodes, kept nodes)."""
    total, q = 0, deque([root])
    while q:
        n = q.popleft()
        total += 1
        q.extend(n.get("children", ()))
    if total <= cap:
        return root, total, total
    new = {k: v for k, v in root.items() if k != "children"}
    q, kept = deque([(root, new)]), 1
    while q:
        src, dst = q.popleft()
        for ch in src.get("children", ()):
            if kept >= cap:
                return new, total, kept
            c = {k: v for k, v in ch.items() if k != "children"}
            dst.setdefault("children", []).append(c)
            q.append((ch, c))
            kept += 1
    return new, total, kept


_SIDE = {"LR": ("left", "right", "middle", 0), "RL": ("right", "left", "middle", 0), "TB": ("top", "bottom", "middle", -90), "BT": ("bottom", "top", "middle", -90)}  # root label side, leaf label side, valign, rotate


def tree_option(root, *, layout="orthogonal", orient="LR", depth=None, max_nodes=MAX_NODES, name="tree"):
    """Nested {name, value?, children?} dict -> ECharts tree option (collapsible nodes; depth = levels open at start, default all up to 120 nodes else 2)."""
    if not isinstance(root, dict) or "name" not in root:
        raise ValueError(f"{name}: the root must be a dict with a 'name' (and optional 'value' / 'children')")
    root, total, kept = cap_tree(root, max_nodes)
    ser = {"type": "tree", "data": [root], "roam": True, "symbol": "circle", "symbolSize": 7, "expandAndCollapse": True, "initialTreeDepth": depth if depth is not None else (-1 if kept <= 120 else 2),
           "itemStyle": {"color": "@accent", "borderColor": "@accent"}, "lineStyle": {"color": "@dim/50", "width": 1.2, "curveness": 0.5}, "label": {"color": "@text", "fontSize": 12},
           "emphasis": {"focus": "descendant"}, "animationDurationUpdate": 400}
    if layout == "radial":
        ser["layout"] = "radial"
    else:
        a, b, va, rot = _SIDE[orient]
        pad = {"LR": dict(left="7%", right="22%", top="3%", bottom="3%"), "RL": dict(left="22%", right="7%", top="3%", bottom="3%"), "TB": dict(left="3%", right="3%", top="12%", bottom="22%"), "BT": dict(left="3%", right="3%", top="22%", bottom="12%")}[orient]
        ser.update(layout="orthogonal", orient=orient, **pad)
        ser["label"].update(position=a, verticalAlign=va, align="right" if a in ("left", "top") else "left", rotate=rot)
        ser["leaves"] = {"label": {"position": b, "verticalAlign": va, "align": "left" if a in ("left", "top") else "right", "rotate": rot}}
    opt = {"tooltip": {"trigger": "item", "triggerOn": "mousemove", "formatter": "{b}: {c}" if "value" in root else "{b}"}, "series": [ser]}
    if total > kept:
        opt["sampled"] = [total, kept]
    return opt


def _s_paths():
    return demo("hier", path=["region", "sector", "asset"], value="value")()


def _s_parents():
    import polars as pl
    return pl.DataFrame({"parent": ["Trend", "Trend", "Carry", "Carry", "Mean-rev"], "child": ["Breakout", "MA cross", "Funding", "Basis", "Pairs"], "n": [12, 30, 8, 5, 9]}), {"parent": "parent", "child": "child", "value": "n"}


@chart("tree", "composition", "path:cat*? parent:cat? child:cat? value:num?", lib="echarts", tier="C", opts=("layout", "orient", "depth", "max_nodes"), sample=_s_paths)
def tree(df, r, o):
    """Collapsible tree from path columns root -> leaf (value summed up the tree, rows counted without value) OR a parent + child edge list (value = the child's own value, as given); layout=orthogonal (orient=LR|RL|TB|BT) | radial; depth = levels open at start; max_nodes (default 5000) keeps the top levels (badge `sampled`). A nested dict goes through qb.charts.net.tree_option."""
    path, par, chi, val = r.get("path"), r.get("parent"), r.get("child"), r.get("value")
    if bool(path) == bool(par or chi) or bool(par) != bool(chi):
        raise ValueError("tree needs either path=[column, ...] (root to leaf) or parent=<column> and child=<column>, not both")
    kw = dict(layout=_pick(o, "layout", ("orthogonal", "radial"), "orthogonal", "tree"), orient=_pick(o, "orient", ORIENTS, "LR", "tree"), max_nodes=_cap(o, "tree"))
    if o.get("depth") is not None:
        kw["depth"] = int(min(max(o["depth"], -1), 50))
    cols = (list(path) if path else [par, chi]) + ([val] if val else [])
    d = clean(df, cols)
    vs = d[val].cast(float).to_list() if val else None
    if path:
        root = tree_from_paths(list(zip(*[lab(d[c]) for c in path])), vs)
    else:
        root = tree_from_parents(list(zip(lab(d[par]), lab(d[chi]))), vs)
    return tree_option(root, **kw)


# ======================= P8c part 2 (Tier C, ECharts) =======================
def pick(v, how="last"):
    """One number out of a column in row order (non-finite values skipped): last first mean sum median min max count (the `agg` names)."""
    if how not in AGGS:
        raise ValueError(f"agg must be one of {AGGS}, got {how!r}")
    v = fin(v)
    if not len(v):
        raise ValueError("no finite values")
    return float({"last": v[-1], "first": v[0], "mean": v.mean(), "sum": v.sum(), "median": np.median(v), "min": v.min(), "max": v.max(), "count": len(v)}[how])


def sig(x, n=6):
    """A number rounded to n significant digits (labels and payloads stay short)."""
    return float(f"{x:.{n}g}")


# ------------------------------- pictorial_bar -------------------------------
SYMBOLS = ("circle", "rect", "roundRect", "triangle", "diamond", "pin", "arrow")


@chart("pictorial_bar", "comparison", "x:cat y:num?", lib="echarts", tier="C", opts=("symbol",), sample=demo("cat", x="item", y="score", agg="sum", top=8))
def pictorial_bar(df, r, o):
    """Horizontal bars drawn as a row of repeated symbols (symbol=roundRect default | circle rect triangle diamond pin arrow), value = sum of y per category (row count without y), largest first, top=40 categories. The bar LENGTH is exact (the last symbol is clipped); the number of symbols depends on the card size, so read values from the labels."""
    sym = o.get("symbol", "roundRect")
    if sym not in SYMBOLS:
        raise ValueError(f"pictorial_bar: symbol must be one of {SYMBOLS}, got {sym!r}")
    d = clean(df, [r["x"]] + ([r["y"]] if r.get("y") else []))
    lb, ser = cats(d, r["x"], r.get("y"), None, {**o, "top": o.get("top", 40)}, sort="value", default="sum")
    v = ser[""]
    if np.nanmin(v) < 0:
        raise ValueError("pictorial_bar needs non-negative values (use diverging_bar for values around zero)")
    return {"grid": {"left": 10, "right": 56, "top": 44, "bottom": 10, "containLabel": True}, "tooltip": {"formatter": "{b}: {c}"},
            "xAxis": {"type": "value"}, "yAxis": {"type": "category", "data": lb, "inverse": True},
            "series": [{"type": "pictorialBar", "data": [sig(x) for x in v], "symbol": sym, "symbolRepeat": True, "symbolClip": True, "symbolMargin": "20%", "itemStyle": {"color": "@accent"}, "label": {"show": True, "position": "right", "formatter": "{c}", "color": "@dim"}}]}


# ------------------------------- calendar -------------------------------
def cal_years(days, years=3):
    """Newest `years` calendar years found in ISO date strings -> ascending list of year strings."""
    return sorted({s[:4] for s in days})[-years:]


def _s_cal():
    rg = np.random.default_rng(40)
    n = 420
    return _pl().DataFrame({"ts": np.datetime64("2023-06-01", "ms") + np.arange(n) * np.timedelta64(86_400_000, "ms"), "pnl": rg.normal(0.0, 1.0, n).round(3)}), dict(x="ts", y="pnl")


@chart("calendar", "time", "x:time y:num", lib="echarts", tier="C", opts=("years",), sample=_s_cal)
def calendar(df, r, o):
    """Calendar heatmap in ECharts: one cell per day (weeks across, Mon..Sun down), one calendar per year (years=3 newest, max 8; ~140 px each, so give qb.chart a height), agg (default sum) of y per day. Diverging (loss / gain) scale centred on 0 when values cross 0, else one-sided. Same idea as calendar_heatmap (Plotly) but zoomable tooltips and the ECharts look; older years are dropped with the badge `sampled` (days)."""
    pl = _pl()
    try:
        ny = int(min(max(int(o.get("years", 3)), 1), 8))
    except (TypeError, ValueError):
        raise ValueError("calendar: years must be a number")
    d = clean(df, [r["x"], r["y"]]).with_columns(pl.col(r["x"]).cast(pl.Date).alias("_day"))
    g = agg(d, ["_day"], r["y"], o, "sum")
    days, vals = g["_day"].cast(pl.Utf8).to_list(), g["v"].to_list()
    if not days:
        raise ValueError("calendar: no rows with a finite date and value")
    ys = cal_years(days, ny)
    keep = [(a, b) for a, b in zip(days, vals) if a[:4] in ys]
    lo, hi = min(b for _, b in keep), max(b for _, b in keep)
    div = lo < 0 < hi
    m = max(abs(lo), abs(hi)) or 1.0
    vm = {"type": "continuous", "min": sig(-m if div else min(lo, 0.0)), "max": sig(m if div else max(hi, 0.0) or 1.0), "orient": "horizontal", "right": 20, "top": 6, "itemWidth": 10, "itemHeight": 120, "calculable": False,
          "inRange": {"color": ["@loss", "@grid/60", "@gain"] if div else ["@grid/60", "@accent"]}}
    tx = {"color": "@dim"}
    cals = [{"top": 64 + i * 140, "left": 48, "right": 20, "cellSize": ["auto", 14], "range": y, "itemStyle": {"color": "@grid/30", "borderWidth": 2, "borderColor": "@bg"}, "splitLine": {"lineStyle": {"color": "@grid"}},
             "yearLabel": {"show": True, **tx}, "dayLabel": {"firstDay": 1, "nameMap": "en", **tx}, "monthLabel": {"nameMap": "en", **tx}} for i, y in enumerate(ys)]
    sp = {"tooltip": {"formatter": "{c}"}, "visualMap": vm, "calendar": cals,
          "series": [{"type": "heatmap", "coordinateSystem": "calendar", "calendarIndex": i, "data": [[a, sig(b)] for a, b in keep if a[:4] == y]} for i, y in enumerate(ys)]}
    if len(keep) < len(days):
        sp["sampled"] = [len(days), len(keep)]
    return sp


# ------------------------------- multi_gauge -------------------------------
@chart("multi_gauge", "flow", "value:num*", lib="echarts", tier="C", opts=("agg", "min", "max"), sample=demo("btc", value=["price", "volume", "ret"]))
def multi_gauge(df, r, o):
    """One gauge per numeric column (<= 12) showing a single number of that column: agg = last (default) | first mean sum median min max count, in row order. Each dial spans the column's own min..max over the data (so it shows where the latest value sits in its history) unless min= / max= are given for all."""
    cols = r["value"] if isinstance(r["value"], list) else [r["value"]]
    if len(cols) > 12:
        raise ValueError(f"multi_gauge: {len(cols)} columns is too many (limit 12)")
    how = o.get("agg", "last")
    n = len(cols)
    nc = min(n, 4)
    nr = -(-n // nc)
    rad = min(85, 90 * min(1.6 / nc, 1 / nr))  # card assumed ~16:10; resize the card height if the dials look small
    out = []
    for k, c in enumerate(cols):
        s = df[c].cast(_pl().Float64).to_numpy()
        v = pick(s, how)
        lo, hi = o.get("min", float(fin(s).min())), o.get("max", float(fin(s).max()))
        if lo >= hi:
            raise ValueError(f"multi_gauge: column {c!r} is constant; pass min= and max=")
        out.append({"type": "gauge", "min": sig(lo), "max": sig(hi), "center": [f"{100 * ((k % nc) + 0.5) / nc:.1f}%", f"{100 * ((k // nc) + 0.5) / nr + (4 if nr == 1 else 0):.1f}%"], "radius": f"{rad:.0f}%",
                    "progress": {"show": True, "width": 10, "itemStyle": {"color": "@accent"}}, "axisLine": {"lineStyle": {"width": 10, "color": [[1, "@grid"]]}}, "pointer": {"show": False},
                    "axisTick": {"show": False}, "splitLine": {"show": False}, "anchor": {"show": False}, "axisLabel": {"show": n <= 2, "distance": 16, "color": "@dim"},
                    "title": {"offsetCenter": [0, "74%"], "fontSize": 12, "color": "@dim"}, "detail": {"offsetCenter": [0, "28%"], "fontSize": 20, "formatter": "{value}", "color": "@text"},
                    "data": [{"value": sig(v, 5), "name": f"{c} ({how})"}]})
    return {"tooltip": {"formatter": "{b}: {c}"}, "series": out}

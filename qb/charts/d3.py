"""D3 recipes (P8b, tier D): chord, arc_diagram, edge_bundling, circle_packing, voronoi, word_cloud, chernoff. Builders return a d3 PAYLOAD {recipe, data, opts, sampled?}
(plain JSON, validated by qb.show.check_d3); the drawing is a fixed, named recipe in frontend/d3charts.js. Pure helpers (edge_matrix, link_table, bundle_tree, pack_tree,
word_table, face_rows) are what tests/test_d3.py checks by hand."""
import numpy as np

from . import chart, clean, demo, lab
from .net import cap_tree, tree_from_parents, tree_from_paths


def _n(o, key, default, lo, hi):
    try:
        return int(min(max(o.get(key, default), lo), hi))
    except (TypeError, ValueError):
        raise ValueError(f"{key} must be a number")


def _pay(recipe, data, o, keys=(), **extra):
    opts = {k: o[k] for k in keys if o.get(k) is not None}
    return {"recipe": recipe, "data": data, **({"opts": opts} if opts else {}), **{k: v for k, v in extra.items() if v}}


def sum_edges(rows):
    """[(source, target, weight | None)] -> {(source, target): summed weight} (self loops kept: a chord can return to its own node; None counts 1)."""
    out = {}
    for s, t, w in rows:
        out[(s, t)] = out.get((s, t), 0.0) + (1.0 if w is None else float(w))
    return out


def _strength(edges):
    st = {}
    for (s, t), w in edges.items():
        st[s] = st.get(s, 0.0) + abs(w)
        if t != s:
            st[t] = st.get(t, 0.0) + abs(w)
    return st


def edge_matrix(edges, max_nodes=30, directed=False):
    """edge dict -> (names, square matrix, total nodes, kept nodes). The strongest max_nodes nodes survive (ties by name). Undirected: matrix[i][j] = matrix[j][i] = w(i,j) + w(j,i)."""
    st = _strength(edges)
    names = sorted(st, key=lambda k: (-st[k], k))[:max_nodes]
    ix = {k: i for i, k in enumerate(names)}
    m = [[0.0] * len(names) for _ in names]
    for (s, t), w in edges.items():
        if s in ix and t in ix:
            i, j = ix[s], ix[t]
            m[i][j] += w
            if not directed and i != j:
                m[j][i] += w
    if any(w < 0 for (_, _), w in edges.items()):
        raise ValueError("a chord / arc diagram needs weights >= 0")
    return names, [[round(x, 6) for x in r] for r in m], len(st), len(names)


def link_table(edges, max_nodes, max_links, order="data"):
    """edge dict -> (nodes [{id, v}], links [{s, t, v}] by node index, total nodes, kept nodes, total links, kept links); strongest nodes then strongest links are kept."""
    st = _strength(edges)
    first = list(dict.fromkeys(k for e in edges for k in e))
    keep = set(sorted(st, key=lambda k: (-st[k], k))[:max_nodes])
    names = [k for k in first if k in keep]
    if order == "name":
        names.sort()
    elif order == "strength":
        names.sort(key=lambda k: (-st[k], k))
    ix = {k: i for i, k in enumerate(names)}
    ls = sorted(((w, s, t) for (s, t), w in edges.items() if s in ix and t in ix and s != t), key=lambda x: (-x[0], x[1], x[2]))
    top = ls[:max_links]
    return ([{"id": k, "v": round(st[k], 6)} for k in names], [{"s": ix[s], "t": ix[t], "v": round(w, 6)} for w, s, t in top], len(st), len(names), len(ls), len(top))


def _edge_frame(df, r):
    """Edge columns with null source/target/value rows and non-finite values removed (a missing group is kept: lab() names it '(null)')."""
    pl = __import__("polars")
    cols = [r["source"], r["target"]] + ([r["value"]] if r.get("value") else [])
    d = df.select(list(dict.fromkeys(cols + ([r["group"]] if r.get("group") else [])))).drop_nulls(subset=cols)
    return d.filter(pl.col(r["value"]).cast(pl.Float64).is_finite()) if r.get("value") else d


def _edges(df, r, o):
    d = _edge_frame(df, r)
    return sum_edges(zip(lab(d[r["source"]]), lab(d[r["target"]]), d[r["value"]].cast(float).to_list() if r.get("value") else [None] * d.height))


@chart("chord", "flow", "source:cat target:cat value:num", lib="d3", tier="D", opts=("directed", "max_nodes"), sample=demo("flow", source="source", target="target", value="value"))
def chord(df, r, o):
    """Chord diagram (d3.chord): arcs = nodes (size = total flow), ribbons = flow between two nodes (duplicate rows summed); directed=True draws arrows (d3.chordDirected, arc = out + in); the strongest max_nodes (default 30) nodes are kept (badge `sampled`)."""
    names, m, tot, kept = edge_matrix(_edges(df, r, o), _n(o, "max_nodes", 30, 2, 100), bool(o.get("directed")))
    return _pay("chord", {"names": names, "matrix": m}, o, ("directed",), sampled=[tot, kept] if kept < tot else None)


@chart("arc_diagram", "flow", "source:cat target:cat value:num?", lib="d3", tier="D", opts=("order", "max_nodes"), sample=demo("flow", source="source", target="target", value="value"))
def arc_diagram(df, r, o):
    """Arc diagram: nodes on one line, an arc per link above it (width = weight, duplicates summed, self loops dropped); order=data (first seen) | strength | name; max_nodes (default 120) and the 2000 strongest links are kept (badge `sampled`)."""
    od = o.get("order", "data")
    if od not in ("data", "strength", "name"):
        raise ValueError("arc_diagram: order must be data|strength|name")
    nodes, links, tn, kn, tl, kl = link_table(_edges(df, r, o), _n(o, "max_nodes", 120, 5, 400), 2000, od)
    return _pay("arc_diagram", {"nodes": nodes, "links": links}, o, sampled=[tn + tl, kn + kl] if (kn < tn or kl < tl) else None)


def bundle_tree(nodes, group):
    """node names + {node: group} -> two-level hierarchy root > group > node (a node without a group goes to '(none)')."""
    gs = {}
    for k in nodes:
        gs.setdefault(group.get(k, "(none)"), []).append({"name": k})
    return {"name": "root", "children": [{"name": g, "children": v} for g, v in sorted(gs.items())]}


@chart("edge_bundling", "flow", "source:cat target:cat value:num? group:cat?", lib="d3", tier="D", opts=("beta", "max_nodes"), sample=lambda: (_bund(), {"source": "source", "target": "target", "value": "value", "group": "group"}))
def edge_bundling(df, r, o):
    """Hierarchical edge bundling on a radial layout: nodes sit on a circle grouped by `group` (the group of the SOURCE of each row; nodes never seen as a source go to '(none)'), links are bundled through the group hierarchy; beta = bundling strength 0..1 (default 0.85); max_nodes (default 300) and the 3000 strongest links are kept (badge `sampled`)."""
    d = _edge_frame(df, r)
    s, t = lab(d[r["source"]]), lab(d[r["target"]])
    grp = {}
    for i, g in enumerate(lab(d[r["group"]]) if r.get("group") else []):
        grp.setdefault(s[i], g)
    edges = sum_edges(zip(s, t, d[r["value"]].cast(float).to_list() if r.get("value") else [None] * d.height))
    nodes, links, tn, kn, tl, kl = link_table(edges, _n(o, "max_nodes", 300, 5, 1000), 3000)
    names = [n["id"] for n in nodes]
    return _pay("edge_bundling", {"tree": bundle_tree(names, grp), "links": [{"s": names[k["s"]], "t": names[k["t"]], "v": k["v"]} for k in links]}, o, ("beta",), sampled=[tn + tl, kn + kl] if (kn < tn or kl < tl) else None)


def pack_tree(df, r, o):
    """Hierarchy for circle packing from path columns OR parent + child columns -> (tree, total nodes, kept nodes). Leaves carry the value (rows counted without one); internal values are ignored by the viewer."""
    path, par, chi, val = r.get("path"), r.get("parent"), r.get("child"), r.get("value")
    if bool(path) == bool(par or chi) or bool(par) != bool(chi):
        raise ValueError("circle_packing needs either path=[column, ...] (root to leaf) or parent=<column> and child=<column>, not both")
    d = clean(df, (list(path) if path else [par, chi]) + ([val] if val else []))
    vs = d[val].cast(float).to_list() if val else None
    if vs and min(vs, default=0) < 0:
        raise ValueError("circle_packing needs values >= 0 (circle area = value)")
    root = tree_from_paths(list(zip(*[lab(d[c]) for c in path])), vs) if path else tree_from_parents(list(zip(lab(d[par]), lab(d[chi]))), vs)
    return cap_tree(root, _n(o, "max_nodes", 3000, 10, 50_000))


@chart("circle_packing", "composition", "path:cat*? parent:cat? child:cat? value:num?", lib="d3", tier="D", opts=("max_nodes", "labels"), sample=demo("hier", path=["region", "sector", "asset"], value="value"))
def circle_packing(df, r, o):
    """Circle packing (d3.pack): nested circles from path columns root -> leaf OR a parent + child edge list; leaf area = value (rows counted without one); max_nodes (default 3000) keeps the top levels (badge `sampled`); labels=False hides names."""
    root, tot, kept = pack_tree(df, r, o)
    return _pay("circle_packing", root, o, ("labels",), sampled=[tot, kept] if kept < tot else None)


@chart("voronoi", "relationship", "x:num y:num value:num?", lib="d3", tier="D", opts=("scheme",), sample=lambda: (_pts(), {"x": "x", "y": "y", "value": "v"}))
def voronoi(df, r, o):
    """Voronoi cells of 2-D points (d3-delaunay): each cell = the area nearer to its point than to any other; optional value colours the cells; at most max_points (default 5000, stride sample, badge `sampled`)."""
    d = clean(df, [r["x"], r["y"]] + ([r["value"]] if r.get("value") else []))
    k, n = _n(o, "max_points", 5000, 100, 50_000), d.height
    if n > k:
        d = d.gather_every(-(-n // k))
    cols = {"x": d[r["x"]].cast(float).to_list(), "y": d[r["y"]].cast(float).to_list()}
    if r.get("value"):
        cols["v"] = d[r["value"]].cast(float).to_list()
    return _pay("voronoi", cols, o, ("scheme",), sampled=[n, d.height] if d.height < n else None)


def word_table(words, values, max_words):
    """words + values -> ([{t, v}] summed per word, largest first, at most max_words), total distinct words."""
    acc = {}
    for w, v in zip(words, values):
        acc[w] = acc.get(w, 0.0) + float(v)
    if any(v < 0 for v in acc.values()):
        raise ValueError("word_cloud needs values >= 0 (font area = value)")
    top = sorted(acc.items(), key=lambda kv: (-kv[1], kv[0]))
    return [{"t": w, "v": round(v, 6)} for w, v in top[:max_words] if v > 0], len(top)


@chart("word_cloud", "composition", "text:cat value:num", lib="d3", tier="D", opts=("max_words", "spin", "seed"), sample=lambda: (_words(), {"text": "word", "value": "n"}))
def word_cloud(df, r, o):
    """Word cloud (d3-cloud): font size grows with the summed value of each word; the max_words (default 150) largest words are placed, rotation spin=mixed (default, some words vertical) | none; seed fixes the layout. Word sizes are not exact measures: read values in the tooltip."""
    d = clean(df, [r["text"], r["value"]])
    sp = o.get("spin", "mixed")
    if sp not in ("mixed", "none"):
        raise ValueError("word_cloud: spin must be mixed|none")
    ws, tot = word_table(lab(d[r["text"]]), d[r["value"]].cast(float).to_list(), _n(o, "max_words", 150, 10, 500))
    return _pay("word_cloud", {"words": ws}, o, ("spin", "seed"), sampled=[tot, len(ws)] if len(ws) < tot else None)


def face_rows(ids, rows, max_faces):
    """ids + numeric rows -> (ids, rows) of the first max_faces rows, total rows."""
    return ids[:max_faces], [[round(float(x), 6) for x in r] for r in rows[:max_faces]], len(ids)


FACE_FEATURES = ("face width", "face height", "eye size", "eye spacing", "pupil size", "brow slant", "nose length", "mouth width", "smile", "mouth height")


@chart("chernoff", "comparison", "label:cat cols:num*", lib="d3", tier="D", opts=("ncols",), sample=lambda: (_faces(), {"label": "id", "cols": ["a", "b", "c", "d", "e", "f"]}))
def chernoff(df, r, o):
    """Chernoff faces: one face per row, 2-10 numeric columns drive face width, face height, eye size, eye spacing, pupil size, brow slant, nose length, mouth width, smile, mouth height (in that order; each column min-max scaled over the faces shown). A caricature for spotting similar / odd rows, not a precise chart; the key is printed under the faces. At most `top` (default 48) rows (badge `sampled`)."""
    cols = list(r["cols"])
    if not 2 <= len(cols) <= len(FACE_FEATURES):
        raise ValueError(f"chernoff needs 2 to {len(FACE_FEATURES)} numeric columns (cols=[...]), got {len(cols)}")
    d = clean(df, [r["label"]] + cols)
    ids, rows, tot = face_rows(lab(d[r["label"]]), d.select(cols).rows(), _n(o, "top", 48, 1, 200))
    return _pay("chernoff", {"ids": ids, "features": cols, "face": list(FACE_FEATURES[:len(cols)]), "v": rows}, o, ("ncols",), sampled=[tot, len(ids)] if len(ids) < tot else None)


# ---- synthetic samples (gallery, docs, tests): seeded, NOT real data ----
def _bund():
    import polars as pl
    g = {"BTC": "Layer1", "ETH": "Layer1", "SOL": "Layer1", "ADA": "Layer1", "UNI": "DeFi", "AAVE": "DeFi", "MKR": "DeFi", "LINK": "Infra", "GRT": "Infra", "DOGE": "Meme", "SHIB": "Meme"}
    rng, ks = np.random.default_rng(3), list(g)
    rows = [(a, b, round(float(rng.uniform(0.2, 0.9)), 2), g[a]) for a in ks for b in ks if a != b and rng.random() < 0.22]
    return pl.DataFrame(rows, schema=["source", "target", "value", "group"], orient="row")


def _pts():
    import polars as pl
    rng = np.random.default_rng(5)
    x, y = rng.normal(0, 1, 160), rng.normal(0, 1, 160)
    return pl.DataFrame({"x": x, "y": y, "v": np.hypot(x, y)})


def _words():
    import polars as pl
    ws = "trend momentum carry basis funding liquidity spread volatility breakout reversal drawdown sharpe alpha beta skew kurtosis slippage fees leverage regime hedge arbitrage latency orderbook volume premium".split()
    rng = np.random.default_rng(2)
    return pl.DataFrame({"word": ws, "n": rng.integers(3, 60, len(ws)).astype(float)})


def _faces():
    import polars as pl
    rng = np.random.default_rng(8)
    return pl.DataFrame({"id": [f"S{i}" for i in range(12)], **{c: rng.normal(0, 1, 12) for c in "abcdef"}})

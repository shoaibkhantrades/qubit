"""P5c: ECharts kind (validation, files, qb.echarts), graph/tree builders (hand-computed), registry integration (lib="echarts"), server endpoints,
asset pin, frontend helpers (Node) and the no-CDN rule."""
import json, re, shutil, subprocess, sys
from pathlib import Path

import numpy as np
import pytest

pl = pytest.importorskip("polars")
import qb  # noqa: E402
import qb.charts as ch  # noqa: E402
from qb.charts import net  # noqa: E402
from qb.show import check_option, _ec  # noqa: E402
from test_chart_api import G, seed  # noqa: E402
from test_results import client_for  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OK = {"title": {"text": "t"}, "series": [{"type": "graph", "data": [{"name": "a"}], "tooltip": {"formatter": "{b}: {c}"}}]}
lines = lambda d: [json.loads(x) for x in (Path(d) / "items.jsonl").read_text("utf-8").splitlines()]


@pytest.fixture()
def rd(tmp_path, monkeypatch):
    monkeypatch.setenv("QB_RUN_DIR", str(tmp_path))
    monkeypatch.setattr(sys.modules["qb.show"], "_n", iter(range(1, 10**6)))
    return tmp_path


# ---------------- kind "echarts": validation + files ----------------
@pytest.mark.parametrize("bad, needle", [
    ({"series": [{"type": "custom"}]}, "not supported"), ({"series": [{"type": "graph"}], "graphic": []}, "unsupported field"), ({"series": [{"type": "graph"}], "toolbox": {}}, "unsupported field"),
    ({"series": [{"type": "graph", "renderItem": "x"}]}, "renderItem"), ({"series": [{"type": "graph", "symbol": "image://http://evil/x.png"}]}, "remote image"),
    ({"series": [{"type": "graph", "edgeSymbol": ["none", "image://x"]}]}, "remote image"), ({"series": [{"type": "graph", "label": {"formatter": "function(p){return 1}"}}]}, "template string"),
    ({"series": [{"type": "graph", "label": {"formatter": "(p) => p.name"}}]}, "template string"), ({"data": []}, "'series' list"), ("x", "dict")])
def test_unsafe_options_are_rejected(bad, needle):
    with pytest.raises(ValueError, match=needle):
        check_option(bad)


def test_safe_option_and_path_symbol_pass():
    assert check_option({**OK, "series": [{"type": "tree", "symbol": "path://M0 0L1 1", "data": [{"name": "r", "children": []}]}]})


def test_show_writes_json_item_and_detects_kind(rd):
    opt = {"series": [{"type": "scatter", "data": np.array([[1.0, np.nan], [2.0, np.inf]]), "name": pl.Series(["a"])[0]}], "xAxis": {"type": "value"}, "yAxis": {"type": "value"}}
    qb.show(opt, title="auto", tab="T", id="e", height=300)  # a dict with "series" is detected as echarts
    qb.echarts(OK, "explicit", span=2)
    a, b = lines(rd)
    assert (a["kind"], a["tab"], a["id"], a["opts"]["height"], b["kind"], b["opts"]["span"]) == ("echarts", "T", "e", 300, "echarts", 2) and a["file"].endswith(".json")
    got = json.loads((rd / "data" / a["file"]).read_text("utf-8"))
    assert got["series"][0]["data"] == [[1.0, None], [2.0, None]]  # NaN / inf -> null, plain lists (no Plotly bdata)
    assert not list((rd / "data").glob("*.tmp"))
    with pytest.raises(ValueError, match="not supported"):
        qb.echarts({"series": [{"type": "custom"}]})
    assert len(lines(rd)) == 2  # a rejected option writes nothing


def test_stdout_fallback(monkeypatch, capsys):
    monkeypatch.delenv("QB_RUN_DIR", raising=False)
    qb.echarts(OK, "g")
    assert "[echarts: g, 1 series]" in capsys.readouterr().out


# ---------------- graph helpers (hand computed) ----------------
def test_agg_and_cap_nodes():
    e = net.agg_edges([("a", "b", 2), ("a", "b", 3), ("b", "c", None), ("c", "c", 5), ("d", "a", 1)])
    assert e == {("a", "b"): 5.0, ("b", "c"): 1.0, ("d", "a"): 1.0}  # duplicates summed, None counts 1, self loop dropped
    assert net.cap_nodes(e, 2) == ({("a", "b"): 5.0}, {"a": 6.0, "b": 6.0}, 4)  # the two strongest nodes (strength a=6, b=6, c=1, d=1)
    s = net.graph_option(e, directed=True)["series"][0]
    assert s["layout"] == "force" and [d["value"] for d in s["data"]] == [6.0, 6.0, 1.0, 1.0] and len(s["links"]) == 3 and s["edgeSymbol"] == ["none", "arrow"]
    assert net.graph_option(e, max_nodes=10)["series"][0]["data"][0]["symbolSize"] == 24.0 and "sampled" not in net.graph_option(e)
    assert net.graph_option(e, max_nodes=10, layout="circular")["series"][0]["circular"] == {"rotateLabel": True}
    with pytest.raises(ValueError, match="no edges"):
        net.graph_option({})


def test_graph_node_cap_and_force_fallback(capsys):
    chain = {(f"n{i}", f"n{i + 1}"): 1.0 for i in range(2000)}
    s = net.graph_option(chain)["series"][0]  # 2001 nodes > 1500: force -> circular + a clear message
    assert s["layout"] == "circular" and "force" not in s and "circular" in capsys.readouterr().out
    opt = net.graph_option(chain, max_nodes=100, layout="force")
    assert opt["sampled"] == [2001, 100] and opt["series"][0]["layout"] == "force" and len(opt["series"][0]["data"]) == 100
    assert sum("label" in d for d in net.graph_option(chain, max_nodes=100)["series"][0]["data"]) == net.LABEL_TOP  # > 60 nodes: labels only on the strongest 30


# ---------------- tree helpers ----------------
PATHS = [("Crypto", "L1", "BTC"), ("Crypto", "L1", "ETH"), ("Crypto", "DeFi", "UNI"), ("FX", "G10", "EUR")]


def test_tree_from_paths_sums_up_and_sorts():
    t = net.tree_from_paths(PATHS, [10, 20, 5, 7])
    assert t["name"] == "all" and t["value"] == 42 and [c["name"] for c in t["children"]] == ["Crypto", "FX"]
    crypto = t["children"][0]
    assert crypto["value"] == 35 and [(c["name"], c["value"]) for c in crypto["children"]] == [("L1", 30), ("DeFi", 5)] and [c["name"] for c in crypto["children"][0]["children"]] == ["ETH", "BTC"]
    one = net.tree_from_paths([("x", "y")])
    assert one == {"name": "x", "value": 1.0, "children": [{"name": "y", "value": 1.0}]}  # one top node is the root; rows are counted without values


def test_tree_from_parents_and_errors():
    t = net.tree_from_parents([("A", "B"), ("A", "C"), ("B", "D"), ("Z", "Q")], [1, 2, 3, 4])
    assert t == {"name": "all", "children": [{"name": "A", "children": [{"name": "B", "value": 1.0, "children": [{"name": "D", "value": 3.0}]}, {"name": "C", "value": 2.0}]}, {"name": "Z", "children": [{"name": "Q", "value": 4.0}]}]}
    for bad, needle in (([("A", "B"), ("C", "B")], "two parents"), ([("A", "A")], "own parent"), ([("A", "B"), ("B", "A")], "no root"), ([("R", "A"), ("X", "Y"), ("Y", "X")], "two parents|cycle")):
        with pytest.raises(ValueError, match=needle):
            net.tree_from_parents(bad)
    with pytest.raises(ValueError, match="cycle"):
        net.tree_from_parents([("R", "A"), ("X", "Y"), ("Y", "Z"), ("Z", "X")])
    assert net.tree_from_parents([(str(i), str(i + 1)) for i in range(20_000)])["name"] == "0"  # a 20k-deep chain: no recursion limit


def test_cap_tree_keeps_top_levels_and_tree_option():
    t = net.tree_from_paths(PATHS, [10, 20, 5, 7])
    r, total, kept = net.cap_tree(t, 4)
    assert (total, kept) == (10, 4) and [c["name"] for c in r["children"]] == ["Crypto", "FX"] and [c["name"] for c in r["children"][0]["children"]] == ["L1"] and "children" not in r["children"][1]
    assert net.cap_tree(t, 10)[0] is t
    o = net.tree_option(t, orient="TB", max_nodes=4)
    s = o["series"][0]
    assert o["sampled"] == [10, 4] and (s["orient"], s["label"]["position"], s["leaves"]["label"]["position"], s["label"]["rotate"]) == ("TB", "top", "bottom", -90) and o["tooltip"]["formatter"] == "{b}: {c}"
    assert "orient" not in net.tree_option(t, layout="radial")["series"][0] and net.tree_option(t)["series"][0]["initialTreeDepth"] == -1
    big = {"name": "r", "children": [{"name": f"c{i}"} for i in range(300)]}
    assert net.tree_option(big)["series"][0]["initialTreeDepth"] == 2 and net.tree_option(big)["tooltip"]["formatter"] == "{b}" and net.tree_option(big, depth=1)["series"][0]["initialTreeDepth"] == 1
    with pytest.raises(ValueError, match="'name'"):
        net.tree_option({"children": []})


# ---------------- registry ----------------
def test_registered_as_echarts_tier_c_with_alias():
    for t, fam in (("graph", "flow"), ("tree", "composition")):
        c = ch.CHARTS[t]
        assert (c.lib, c.tier, c.family) == ("echarts", "C", fam) and c.sample and c.desc
    cat = ch.catalog()
    assert {"graph", "tree"} <= set(cat.filter((pl.col("status") == "ready") & (pl.col("lib") == "echarts"))["type"]) and "graph" not in cat.filter(pl.col("status") == "planned")["type"].to_list()
    df, kw = ch.CHARTS["graph"].sample()
    assert ch.spec("force_graph", df, **kw)["series"][0]["layout"] == "force" and ch.spec("decision_tree", *ch.CHARTS["tree"].sample()[:1], **ch.CHARTS["tree"].sample()[1])["series"][0]["type"] == "tree"


@pytest.mark.parametrize("name", ["graph", "tree"])
def test_samples_build_valid_options_with_semantic_colours_only(name):
    df, kw = ch.CHARTS[name].sample()
    opt = ch.spec(name, df, **kw)
    check_option(_ec({k: v for k, v in opt.items() if k != "sampled"}))
    assert isinstance(opt["title"]["text"], str) and opt["series"][0]["type"] == name
    text = json.dumps(opt)
    assert not re.search(r"#[0-9a-fA-F]{3,8}\"|rgba?\(", text) and set(re.findall(r"@[a-z]+", text)) <= {"@accent", "@bg", "@text", "@dim"}


def test_graph_and_tree_from_frames_and_errors():
    df, kw = ch.CHARTS["graph"].sample()
    s = ch.spec("graph", df, **kw, directed=True)["series"][0]
    assert len(s["data"]) == len({*df["source"], *df["target"]}) and len(s["links"]) == df.height and s["links"][0]["value"] == 50.0
    assert ch.spec("graph", df.rename({"value": "w"}), source="source", target="target")["series"][0]["links"][0]["value"] == 1.0  # no value role: rows are counted
    with pytest.raises(ValueError, match="layout must be one of"):
        ch.spec("graph", df, **kw, layout="spiral")
    par, pk = net._s_parents()
    t = ch.spec("tree", par, **pk)["series"][0]["data"][0]
    assert t["name"] == "all" and {c["name"] for c in t["children"]} == {"Trend", "Carry", "Mean-rev"}
    ph, hk = ch.CHARTS["tree"].sample()
    assert ch.spec("tree", ph, **hk)["series"][0]["data"][0]["value"] == pytest.approx(ph["value"].sum())
    for kwargs in ({}, {"path": ["region"], "parent": "region", "child": "sector"}, {"parent": "region"}):
        with pytest.raises(ValueError, match="path=|parent="):
            ch.spec("tree", ph, **kwargs)
    with pytest.raises(ValueError, match="needs a cat column"):  # integers are valid categories, floats are not
        ch.spec("graph", df.with_columns(pl.col("value").cast(pl.Float64)), source="value", target="target")


def test_qb_chart_shows_echarts_kind(rd):
    df, kw = ch.CHARTS["graph"].sample()
    qb.chart("graph", df, tab="Net", id="g", **kw)
    qb.chart("graph", pl.DataFrame({"s": [f"n{i}" for i in range(300)], "t": [f"n{i + 1}" for i in range(300)]}), source="s", target="t", max_nodes=50, editable=False, title="chain")
    a, b = lines(rd)
    assert a["kind"] == "echarts" and a["tab"] == "Net" and a["id"] == "g" and a["opts"]["chart"] == {"type": "graph", "roles": {"source": "source", "target": "target", "value": "value"}, "opts": {}}
    assert pl.read_parquet(rd / "data" / f"{a['n']}.src.parquet").height == df.height and b["title"] == "chain" and b["opts"]["sampled"] == [301, 50]
    opt = json.loads((rd / "data" / a["file"]).read_text("utf-8"))
    assert opt["series"][0]["type"] == "graph" and "sampled" not in opt


# ---------------- server ----------------
def test_server_serves_echarts_data_and_builds_charts_from_tables_and_plot_sources(tmp_path, monkeypatch):
    c, ws, H = client_for(tmp_path)
    rid, u = seed(c, monkeypatch)
    df, kw = ch.CHARTS["graph"].sample()
    qb.chart("graph", df, **kw)  # item 1: editable echarts item (its source parquet sits next to it)
    qb.table(df, title="edges")  # item 2
    qb.table(df.with_columns(pl.col("value").cast(pl.Float64)), title="float value")  # item 3
    d = c.get(f"{u}/1/data", headers=H)
    assert d.status_code == 200 and d.json()["series"][0]["type"] == "graph" and "sandbox" in d.headers["content-security-policy"]
    roles = {"source": "source", "target": "target", "value": "value"}
    for n in (1, 2):  # echarts item with a source, and a plain table
        r = G(c, H, f"{u}/{n}/chart", {"type": "graph", "roles": roles, "opts": {"layout": "circular", "directed": True}})
        j = r.json()
        assert r.status_code == 200 and j["kind"] == "echarts" and j["option"]["series"][0]["layout"] == "circular" and j["option"]["series"][0]["edgeSymbol"] and "sampled" not in j["option"]
    assert G(c, H, f"{u}/2/chart", {"type": "force_graph", "roles": roles}).json()["option"]["series"][0]["layout"] == "force"
    h = G(c, H, f"{u}/2/chart", {"type": "histogram", "roles": {"x": "value"}})
    assert h.status_code == 200 and "kind" not in h.json() and h.json()["data"]  # Plotly answers keep the old shape
    for n, req in ((2, {"type": "graph", "roles": roles, "opts": {"bogus": 1}}), (3, {"type": "graph", "roles": {"source": "value", "target": "target"}}), (2, {"type": "tree", "roles": {"parent": "source", "child": "target"}})):
        assert G(c, H, f"{u}/{n}/chart", req).status_code == 400  # unknown option / wrong dtype / a node with two parents
    cat = {e["type"]: e for e in c.get("/api/charts/catalog", headers=H).json()}
    assert cat["graph"]["lib"] == "echarts" and cat["graph"]["status"] == "ready" and {"layout", "directed", "max_nodes"} <= set(cat["graph"]["opts"]) and cat["themeriver"]["status"] == "planned"


# ---------------- assets, docs, frontend ----------------
def test_asset_is_pinned_exactly_and_docs_describe_the_kind():
    cfg = json.loads((ROOT / "config" / "assets.json").read_text("utf-8"))["echarts"]
    assert re.fullmatch(r"\d+\.\d+\.\d+", cfg["version"]) and cfg["extract"] == ["dist/echarts.min.js"]
    docs = (ROOT / "docs" / "CLAUDE.md").read_text("utf-8")
    for needle in ("qb.echarts(", "frontend/echarts.js", 'lib="echarts"', f"echarts {cfg['version']}", "Network & hierarchy"):
        assert needle in docs, needle
    assert (ROOT / "frontend" / "echarts.js").is_file() and "echarts" not in (ROOT / "frontend" / "index.html").read_text("utf-8")  # lazy: never a page-load <script>


def test_frontend_never_uses_cdn_or_eval():
    js = (ROOT / "frontend" / "echarts.js").read_text("utf-8")
    assert not re.search(r"https?://|\beval\(|new Function|innerHTML", js)
    assert "/vendor/echarts/dist/echarts.min.js" in js and "define" in js  # loaded from the vendor folder with AMD `define` hidden from the UMD


JS = r"""
import { paint, scrub } from './echarts.mjs';
const rd = (n) => ({ gain: '#16C784', accent: '#00C2FF', dim: '#8A97AD', text: '#EEEEEE' }[n] || '#123456'), warns = [];
const o = { color: ['@accent', '@gain/50'], xAxis: { data: ['@a', 'b'] }, series: [{ type: 'graph', data: [{ name: '@mention', itemStyle: { color: '@gain' }, value: ['@loss'] }], label: { color: '@text', formatter: '@x' },
  symbol: 'image://http://evil/x.png', edgeSymbol: ['none', 'image://x'], graphic: [1], renderItem: 'x' }] };
console.log(JSON.stringify(scrub(paint(structuredClone(o), rd))));
"""


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed (the helpers are tested only where Node exists; see the manual checklist in the gallery)")
def test_js_paint_only_colour_keys_and_scrub(tmp_path):
    (tmp_path / "tokens.mjs").write_text((ROOT / "frontend" / "tokens.js").read_text("utf-8"), "utf-8")
    (tmp_path / "echarts.mjs").write_text((ROOT / "frontend" / "echarts.js").read_text("utf-8").replace("'/static/tokens.js'", "'./tokens.mjs'"), "utf-8")
    (tmp_path / "t.mjs").write_text(JS, "utf-8")
    r = subprocess.run(["node", "t.mjs"], cwd=tmp_path, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    got = json.loads(r.stdout)
    s = got["series"][0]
    assert got["color"] == ["#00C2FF", "rgba(22,199,132,0.5)"] and got["xAxis"]["data"] == ["@a", "b"]  # colours resolved, category data untouched
    assert s["data"][0] == {"name": "@mention", "itemStyle": {"color": "#16C784"}, "value": ["@loss"]} and s["label"] == {"color": "#EEEEEE", "formatter": "@x"}
    assert s["symbol"] == "none" and s["edgeSymbol"] == ["none", "none"] and "graphic" not in s and "renderItem" not in s


def test_lines_series_refused_cve_2026_45249(tmp_path):
    """P9b: ECharts < 6.1 renders `lines` data names as HTML in the default tooltip; the type is refused in Python and dropped in the viewer."""
    with pytest.raises(ValueError, match="not supported"):
        check_option({"series": [{"type": "lines", "data": [{"name": "<img src=x onerror=alert(1)>", "coords": [[0, 0], [1, 1]]}]}]})
    if not shutil.which("node"):
        pytest.skip("node not installed")
    (tmp_path / "tokens.mjs").write_text((ROOT / "frontend" / "tokens.js").read_text("utf-8"), "utf-8")
    (tmp_path / "echarts.mjs").write_text((ROOT / "frontend" / "echarts.js").read_text("utf-8").replace("'/static/tokens.js'", "'./tokens.mjs'"), "utf-8")
    (tmp_path / "t.mjs").write_text("import { scrub } from './echarts.mjs';\n"
                                    "const a = scrub({series: [{type: 'lines'}, {type: 'bar'}]}), b = scrub({series: {type: 'lines'}});\n"
                                    "console.log(JSON.stringify([a.series, b.series]));", "utf-8")
    r = subprocess.run(["node", "t.mjs"], cwd=tmp_path, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == [[{"type": "bar"}], None]

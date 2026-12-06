"""P8b: d3 item kind (validation, passthrough), D3 / map builders (pure helpers by hand; polars builders when polars is importable), match table, frontend wiring."""
import importlib, json, re
from pathlib import Path

import pytest

import qb
import qb.charts as ch
from qb.charts import d3 as D, geo as G

S = importlib.import_module("qb.show")
try:
    import polars as pl
except ImportError:  # the pure-helper tests still run
    pl = None
needs_pl = pytest.mark.skipif(pl is None, reason="polars not installed")
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def run(tmp_path, monkeypatch):
    monkeypatch.setenv("QB_RUN_DIR", str(tmp_path))
    return tmp_path


def items(d):
    return [json.loads(x) for x in (Path(d) / "items.jsonl").read_text("utf-8").splitlines()]


def test_kind_accepts_known_recipe_and_stores_payload(run):
    qb.d3("chord", {"names": ["a", "b"], "matrix": [[0, 1], [1, 0]]}, title="c", id="x", opts={"directed": True}, height=300)
    it = items(run)[0]
    assert it["kind"] == "d3" and it["recipe"] == "chord" and it["opts"] == {"height": 300} and re.fullmatch(r"\d+\.json", it["file"])
    assert json.loads((run / "data" / it["file"]).read_text("utf-8"))["opts"] == {"directed": True}
    qb.show({"recipe": "voronoi", "data": {"x": [1], "y": [2]}})  # auto-detected
    assert items(run)[1]["kind"] == "d3"


@pytest.mark.parametrize("bad", [
    {"recipe": "evil", "data": {}}, {"recipe": "chord", "data": {}, "script": "x"}, {"recipe": "chord", "data": "str"},
    {"recipe": "chord", "data": {}, "opts": {"onclick": "alert(1)"}}, {"recipe": "chord", "data": {}, "opts": {"scheme": {"a": 1}}},
    {"recipe": "choropleth", "data": {}, "opts": {"projection": "weird"}}, {"recipe": "chord", "data": {"__proto__": 1}},
    {"recipe": "chord", "data": {"f": lambda: 1}}, {"recipe": "chord", "data": {"s": "x" * 2001}}])
def test_kind_rejects_unsafe(bad, run):
    with pytest.raises((ValueError, TypeError)):
        qb.show(bad, kind="d3")


def test_edge_matrix_and_tables():
    e = D.sum_edges([("a", "b", 3), ("b", "a", 1), ("a", "c", None), ("c", "c", 2)])
    assert e == {("a", "b"): 3.0, ("b", "a"): 1.0, ("a", "c"): 1.0, ("c", "c"): 2.0}
    assert D.edge_matrix(e, 2) == (["a", "b"], [[0.0, 4.0], [4.0, 0.0]], 3, 2)  # strongest two nodes, undirected = w(i,j) + w(j,i)
    assert D.edge_matrix(e, 5, True)[1] == [[0.0, 3.0, 1.0], [1.0, 0.0, 0.0], [0.0, 0.0, 2.0]]
    nodes, links, tn, kn, tl, kl = D.link_table(e, 10, 2)
    assert [n["id"] for n in nodes] == ["a", "b", "c"] and links == [{"s": 0, "t": 1, "v": 3.0}, {"s": 0, "t": 2, "v": 1.0}] and (tl, kl) == (3, 2)
    assert D.bundle_tree(["a", "b", "c"], {"a": "X", "b": "X"})["children"][1] == {"name": "X", "children": [{"name": "a"}, {"name": "b"}]}
    assert D.word_table(["a", "b", "a"], [1, 5, 2], 1) == ([{"t": "b", "v": 5.0}], 2)
    with pytest.raises(ValueError):
        D.word_table(["a"], [-1], 5)


def test_region_match_table_and_unmatched_report():
    assert len(G.ROWS) == 250 and len({r[0] for r in G.ROWS}) == 250 and len({r[2] for r in G.ROWS}) == 250  # 249 ISO + Kosovo
    for v, i in (("USA", "840"), ("us", "840"), ("840", "840"), (840, "840"), ("United States of America", "840"), ("Korea, Republic of", "410"), ("Dem. Rep. Congo", "180"), ("Cote d'Ivoire", "384"),
                 ("Bosnia and Herz.", "070"), ("BD", "050"), ("bangladesh", "050"), ("Kosovo", "XK"), ("The Gambia", "270"), ("Czech Republic", "203")):
        assert G.region_id(v) == i, v
    ids, bad = G.match_regions(["USA", "Narnia", "narnia", "IN"])
    assert ids == ["840", None, None, "356"] and bad == {"n": 2, "names": ["Narnia", "narnia"]}
    assert G.match_regions(["DE"])[1] is None


@needs_pl
def test_choropleth_builder_reports_unmatched():
    df = pl.DataFrame({"region": ["USA", "United States", "CHN", "Narnia"], "v": [1.0, 2.0, 5.0, 9.0]})
    sp = ch.spec("choropleth", df, region="region", value="v")
    assert sp["recipe"] == "choropleth" and sp["unmatched"] == {"n": 1, "names": ["Narnia"]}
    assert {r["id"]: r["v"] for r in sp["data"]["rows"]} == {"840": 3.0, "156": 5.0}  # same country summed
    with pytest.raises(ValueError):
        ch.spec("cartogram", pl.DataFrame({"region": ["USA"], "v": [-1.0]}), region="region", value="v")


@needs_pl
def test_geo_builders_report_bad_coordinates_and_cap():
    df = pl.DataFrame({"lat": [10.0, 95.0, 20.0, 30.0], "lon": [10.0, 0.0, 400.0, 20.0]})
    sp = ch.spec("geo_scatter", df, lat="lat", lon="lon", max_points=100)
    assert sp["data"]["lat"] == [10.0, 30.0] and sp["unmatched"]["n"] == 2
    big = pl.DataFrame({"lat": [1.0] * 500, "lon": [2.0] * 500})
    assert ch.spec("geo_scatter", big, lat="lat", lon="lon", max_points=100)["sampled"] == [500, 100]
    with pytest.raises(ValueError):
        ch.spec("proportional_symbol", df, size="lat")  # needs lat+lon or region


@needs_pl
def test_circle_packing_hierarchy_from_path_and_parents():
    df = pl.DataFrame({"a": ["x", "x", "y"], "b": ["p", "q", "r"], "v": [1.0, 2.0, 4.0]})
    t = ch.spec("circle_packing", df, path=["a", "b"], value="v")["data"]
    assert t["name"] == "all" and {c["name"]: c["value"] for c in t["children"]} == {"x": 3.0, "y": 4.0}
    t2 = ch.spec("circle_packing", pl.DataFrame({"p": ["r", "r"], "c": ["a", "b"]}), parent="p", child="c")["data"]
    assert t2["name"] == "r" and [c["name"] for c in t2["children"]] == ["a", "b"]
    with pytest.raises(ValueError):
        ch.spec("circle_packing", df, path=["a"], parent="a", child="b")


@needs_pl
def test_every_d3_type_has_sample_and_valid_payload():
    for c in [c for c in ch.CHARTS.values() if c.lib == "d3"]:
        df, kw = c.sample()
        sp = ch.spec(c.name, df, **kw)
        S.check_d3(S._ec(sp))
        assert sp["recipe"] in S.D3_RECIPES and c.family in ch.FAMILIES and c.desc
    assert S.D3_RECIPES == {c.name for c in ch.CHARTS.values() if c.lib == "d3"}


@needs_pl
def test_chernoff_limits():
    df = pl.DataFrame({"id": list("abc"), "x": [1.0, 2, 3]})
    with pytest.raises(ValueError):
        ch.spec("chernoff", df, label="id", cols=["x"])  # needs 2..10 columns


def test_catalog_status_and_aliases():
    cat = ch.catalog()
    st = dict(zip(cat["type"], cat["status"]))
    assert st["chord"] == st["choropleth"] == st["voronoi"] == "ready" and st["hex_tile_map"] == "planned"
    assert ch.resolve("network_force", {})[0] == "graph"
    with pytest.raises(ValueError, match="tile-grid"):
        ch.get("hex_tile_map")


def test_frontend_wiring_and_security():
    js = (ROOT / "frontend" / "d3charts.js").read_text("utf-8")
    assert not re.search(r"innerHTML|eval\(|new Function|#[0-9a-fA-F]{6}\b", js), "d3charts.js: no innerHTML / eval / hard-coded colours"
    for r in S.D3_RECIPES:
        assert f"'{r}'" in js or re.search(rf"\b{r}\(X\)", js), r
    assert "d3Renderer" in (ROOT / "frontend" / "results.js").read_text("utf-8")
    a = json.loads((ROOT / "config" / "assets.json").read_text("utf-8"))
    assert all(re.fullmatch(r"\d+\.\d+\.\d+", a[k]["version"]) for k in ("d3", "d3-cloud", "topojson-client", "world-atlas"))
    doc = (ROOT / "docs" / "CLAUDE.md").read_text("utf-8")
    from qb.charts.__main__ import sync
    assert sync(ROOT / "docs" / "CLAUDE.md"), "docs/CLAUDE.md chart table is stale: python -m qb.charts --write-docs"
    assert "Phase 8b" in doc

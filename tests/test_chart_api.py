"""P5u server side: GET /api/charts/catalog and the registry-driven .../item/<n>/chart on table items (filtered + sorted view) and editable plot items (<n>.src.parquet)."""
import json, sys

import pytest

pl = pytest.importorskip("polars")
import qb  # noqa: E402
import qb.charts as ch  # noqa: E402
from qubit import results  # noqa: E402
from test_results import client_for  # noqa: E402


def seed(c, monkeypatch):
    rid, d = c.app.state.runner.runs.new("t.py")
    monkeypatch.setenv("QB_RUN_DIR", str(d))
    monkeypatch.setattr(sys.modules["qb.show"], "_n", iter(range(1, 10**6)))
    return rid, f"/api/run/{rid}/item"


def G(c, H, u, req, **p):
    return c.get(u, headers=H, params={"req": json.dumps(req), **p})


def test_catalog_endpoint_lists_ready_and_planned_with_parsed_roles(tmp_path):
    c, ws, H = client_for(tmp_path)
    cat = c.get("/api/charts/catalog", headers=H).json()
    assert c.get("/api/charts/catalog").status_code == 401
    by = {e["type"]: e for e in cat}
    assert sum(e["status"] == "ready" for e in cat) == len(ch.CHARTS) and by["hex_tile_map"]["status"] == "planned" and by["hex_tile_map"]["tier"] == "D" and by["roc_curve"]["status"] == "ready"
    assert by["themeriver"]["lib"] == "echarts" and {"alluvial", "hexbin"} <= {t for t, e in by.items() if e["status"] == "ready"}
    cand = by["candlestick"]
    assert [r["name"] for r in cand["roles"]] == ["x", "open", "high", "low", "close", "volume"] and cand["roles"][0]["dtypes"] == ["time", "num", "cat"]
    assert cand["roles"][5]["optional"] and not cand["roles"][1]["optional"] and by["line"]["roles"][1]["multi"] and "agg" in by["bar"]["opts"] and "reversal" in by["renko"]["opts"] + by["kagi"]["opts"]
    assert all({"type", "family", "lib", "roles", "opts", "tier", "status", "desc"} <= set(e) for e in cat)


def test_registry_chart_on_filtered_sorted_table_view(tmp_path, monkeypatch):
    c, ws, H = client_for(tmp_path)
    rid, u = seed(c, monkeypatch)
    qb.table(pl.DataFrame({"g": ["a", "b", "a", "c", "b", "a"], "v": [1.0, 2.0, 3.0, 4.0, 5.0, 6.0], "i": [1, 2, 3, 4, 5, 6]}), title="t")
    sp = G(c, H, f"{u}/1/chart", {"type": "bar", "roles": {"x": "g", "y": "v"}, "agg": "sum", "sort": "-value"}).json()
    assert sorted(sp["data"][0]["x"]) == [4.0, 7.0, 10.0]  # `bar` is horizontal: values on x and sp["layout"]["title"]["text"]
    flt = json.dumps([{"col": "i", "op": "<=", "value": 3}])  # the chart sees the CURRENT filter view: rows 1..3 only
    sp = G(c, H, f"{u}/1/chart", {"type": "bar", "roles": {"x": "g", "y": "v"}, "opts": {"agg": "sum"}}, filter=flt).json()
    assert sorted(sp["data"][0]["x"]) == [2.0, 4.0] and sorted(sp["data"][0]["y"]) == ["a", "b"]
    sp = G(c, H, f"{u}/1/chart", {"type": "histogram", "roles": {"x": "v"}, "bins": 3}, sort=json.dumps([{"col": "v", "desc": True}])).json()
    assert sum(sp["data"][0]["y"]) == 6 and "sampled" not in sp
    assert G(c, H, f"{u}/1/chart", {"type": "coxcomb", "roles": {"theta": "g", "r": "v"}}).status_code == 200  # alias resolves
    assert any(isinstance(v, str) and v.startswith("@") for v in json.dumps(G(c, H, f"{u}/1/chart", {"type": "diverging_bar", "roles": {"x": "g", "y": "v"}}).json()).split('"'))  # tokens stay in the spec; the viewer resolves them


def test_old_request_form_is_unchanged(tmp_path, monkeypatch):
    c, ws, H = client_for(tmp_path)
    rid, u = seed(c, monkeypatch)
    qb.table(pl.DataFrame({"g": ["a", "b", "a"], "v": [1.0, 2.0, 3.0]}), title="t")
    p = c.app.state.runner.runs.dir(rid) / "data" / "1.parquet"
    for old in ({"type": "histogram", "x": "v", "bins": 5}, {"type": "line", "y": "v"}, {"type": "scatter", "x": "v", "y": "v"}, {"type": "box", "y": "v", "by": "g"}):
        assert G(c, H, f"{u}/1/chart", old).json() == results.chart_legacy(p, old)
    assert G(c, H, f"{u}/1/chart", {"type": "histogram", "x": "v", "bins": 5}).json()["data"][0]["name"] == "v"  # legacy shape (no roles): the original builder


def test_plot_item_with_source_parquet(tmp_path, monkeypatch):
    c, ws, H = client_for(tmp_path)
    rid, u = seed(c, monkeypatch)
    df = pl.DataFrame({"g": ["a", "b", "a", "b"], "v": [1.0, 2.0, 3.0, 5.0], "w": [9.0, 8.0, 7.0, 6.0]})
    qb.chart("bar", df, x="g", y="v", agg="sum")  # item 1: editable plot (opts.chart + 1.src.parquet with all columns of a small frame)
    qb.plot({"data": [{"y": [1, 2]}]}, title="plain")  # item 2: no source
    qb.text("t")
    (it,) = [i for i in c.get(f"/api/run/{rid}/items", headers=H).json()["items"] if i["n"] == 1]
    assert it["opts"]["chart"] == {"type": "bar", "roles": {"x": "g", "y": "v"}, "opts": {"agg": "sum"}}
    sp = G(c, H, f"{u}/1/chart", {"type": "column", "roles": {"x": "g", "y": "v"}, "opts": {"agg": "mean"}}).json()
    assert sp["data"][0]["y"] == [2.0, 3.5]
    sp = G(c, H, f"{u}/1/chart", {"type": "bar", "roles": {"x": "g", "y": "w"}, "opts": {"agg": "sum"}}).json()  # unused column `w` was kept: Edit chart can re-map axes
    assert sorted(sp["data"][0]["x"]) == [14.0, 16.0]
    assert c.get(f"{u}/1/columns", headers=H).json() == [{"name": "g", "dtype": "String"}, {"name": "v", "dtype": "Float64"}, {"name": "w", "dtype": "Float64"}]
    r = G(c, H, f"{u}/1/chart", {"type": "bar", "roles": {"x": "g", "y": "nope"}})
    assert r.status_code == 400 and "no column 'nope'" in r.json()["detail"]
    assert G(c, H, f"{u}/2/chart", {"type": "bar", "roles": {"x": "g"}}).status_code == 400  # plot without source
    assert G(c, H, f"{u}/3/chart", {"type": "bar", "roles": {"x": "g"}}).status_code == 400  # text item


def test_registry_chart_rejects_bad_requests(tmp_path, monkeypatch):
    c, ws, H = client_for(tmp_path)
    rid, u = seed(c, monkeypatch)
    qb.table(pl.DataFrame({"g": ["a", "b"], "v": [1.0, 2.0]}), title="t")
    R = lambda **q: G(c, H, f"{u}/1/chart", {"type": "bar", "roles": {"x": "g", "y": "v"}, **q})
    bad = [R(type="nope"), R(type="hex_tile_map"), R(type="__import__"), R(type=5), R(roles={"x": "g", "y": "zzz"}), R(roles={"x": "g"}, **{"opts": {"agg": "avg"}}), R(roles={"x": "v", "y": "g"}),
           R(roles={"x": "g", "y": "v", "evil": "g"}), R(roles={"x": ["g", "g"], "y": "v"}), R(roles={"x": {"a": 1}, "y": "v"}), R(opts={"bogus": 1}), R(opts={"agg": ["x"]}), R(opts={"fmt": {"a": 1}}), R(roles=[]), R(opts=[]),
           R(roles={"x": "../../etc/passwd", "y": "v"}), R(roles={"x": "g", "y": "v;DROP TABLE"}), G(c, H, f"{u}/1/chart", {"type": "bar", "roles": {}}), G(c, H, f"{u}/1/chart", {"type": "bar", "roles": "x"})]
    for r in bad:
        assert r.status_code == 400 and isinstance(r.json().get("detail"), str), (r.status_code, r.text, r.request.url)
    ok = R(opts={"top": 10**9, "sort": "value"})  # numbers are clamped by the registry, not rejected
    assert ok.status_code == 200
    m = R(type="column", roles={"y": "v"})
    assert m.status_code == 400 and "missing role" in m.json()["detail"]  # "missing" is a 400 here, not a 404
    assert c.get(f"{u}/1/chart", headers=H, params={"req": json.dumps({"type": "bar", "roles": {"x": "g"}}), "filter": "{bad"}).status_code == 400
    assert c.get(f"/api/run/..%2f/item/1/chart", headers=H, params={"req": "{}"}).status_code in (400, 404, 422)
    assert c.get(f"{u}/1/chart", params={"req": "{}"}).status_code == 401


def test_every_ready_chart_builds_through_the_endpoint(tmp_path, monkeypatch):
    """The sample frame of every ready chart, posted as a table: the server builds the same figure qb.chart would (token strings included)."""
    c, ws, H = client_for(tmp_path)
    rid, u = seed(c, monkeypatch)
    n = 0
    for name, cht in ch.CHARTS.items():
        df, kw = cht.sample()
        roles = {k: v for k, v in kw.items() if k in cht.roles}
        opts = {k: v for k, v in kw.items() if k not in cht.roles and isinstance(v, (str, int, float, bool, list)) and not isinstance(v, (dict, tuple))}
        qb.table(df, title=name)
        n += 1
        r = G(c, H, f"{u}/{n}/chart", {"type": name, "roles": roles, "opts": opts})
        assert r.status_code == 200, (name, r.text[:200])
        j = r.json()
        assert (j["option"] if j.get("kind") == "echarts" else j["payload"] if j.get("kind") == "d3" else j["data"]) is not None

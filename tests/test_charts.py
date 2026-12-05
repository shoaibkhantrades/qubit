"""P5a chart registry: validation, every ready chart's sample(), semantic colours, known-answer maths, big-data size, docs sync, qb.show integration."""
import json, re, sys
from pathlib import Path
from statistics import NormalDist

import numpy as np
import pytest

pl = pytest.importorskip("polars")
import qb  # noqa: E402
import qb.charts as ch  # noqa: E402
from qb.show import _json  # noqa: E402,F401

ROOT = Path(__file__).resolve().parent.parent
TOKEN = re.compile(r"@(gain|loss|accent|amber|violet|dim|text|grid|bg)(/(?:\d{1,2}|100))?")
BAD = re.compile(r"^(#[0-9a-fA-F]{3,8}|rgba?\(|hsla?\()")
dump = lambda sp: json.dumps(_json(sp), allow_nan=False)
strings = lambda o: [s for v in (o.values() if isinstance(o, dict) else o) for s in (strings(v) if isinstance(v, (dict, list, tuple)) else [v] if isinstance(v, str) else [])] if isinstance(o, (dict, list, tuple)) else []


def S(t, **kw):  # spec of the chart's own sample, with overrides
    df, k = ch.CHARTS[t].sample()
    return ch.spec(t, df, **{**k, **kw})


def test_registry_is_complete_and_catalog_lists_planned():
    assert len(ch.CHARTS) >= 44 and all(c.sample and c.family in ch.FAMILIES and c.desc for c in ch.CHARTS.values())
    cat = ch.catalog()
    assert cat.columns == ["type", "family", "lib", "roles", "tier", "status", "description"] and cat["type"].is_unique().all()
    assert set(cat.filter(pl.col("status") == "ready")["type"]) == set(ch.CHARTS) and {"echarts", "d3"} <= set(cat.filter(pl.col("status") == "planned")["lib"])
    assert "violin" in ch.catalog_text() and ch.suggest(pl.DataFrame({"t": [1], "p": [1.0]}))["type"].to_list()[0]


def test_validation_messages_are_actionable():
    df = pl.DataFrame({"a": [1.0, 2.0], "s": ["x", "y"], "t": [1, 2]})
    for call, needle in ((lambda: ch.spec("violin", df, x="s"), "missing role 'y'"), (lambda: ch.spec("violin", df, y="s"), "needs a num column but 's' is String"),
                         (lambda: ch.spec("violin", df, y="nope"), "no column 'nope'"), (lambda: ch.spec("nope", df), "unknown chart type"), (lambda: ch.spec("violin", df, y="a", bogus=1), "unknown argument 'bogus'"),
                         (lambda: ch.spec("violin", df, y="a", agg="avg"), "agg must be"), (lambda: ch.spec("sankey", df), "missing role 'source'"), (lambda: ch.spec("ridgeline", df, x="a", by="a"), "needs a cat column")):
        with pytest.raises(ValueError, match=re.escape(needle)) as e:
            call()
        assert "roles:" in str(e.value) or needle.startswith("unknown chart")
    with pytest.raises(ValueError, match="planned"):
        ch.spec("hex_tile_map", df)
    assert ch.spec("box", df, y="a", x="t")["data"][0]["x"] == ["1", "2"]  # integer columns are valid categories


def test_data_forms_dict_arrays_and_lazy():
    assert ch.spec("histogram", {"v": [1.0, 2, 3, 4]}, x="v")["data"]
    assert ch.spec("scatter", None, x=[1.0, 2, 3], y=np.array([2.0, 1, 3]))["data"][0]["x"].tolist() == [1, 2, 3]
    assert ch.spec("histogram", np.arange(10.0))["data"] and ch.spec("histogram", pl.DataFrame({"a": [1.0, 2.0]}).lazy(), x="a")["data"]


@pytest.mark.parametrize("name", sorted(n for n, c in ch.CHARTS.items() if c.lib == "plotly"))  # ECharts types: tests/test_echarts.py
def test_every_ready_chart_sample_builds_clean_spec(name):
    sp = S(name)
    assert sp["data"] and isinstance(sp["layout"]["title"]["text"], str)
    json.loads(dump(sp))
    for s in strings(sp):  # semantic colours only: "@token" (optionally "/NN" opacity), never hex/rgb
        assert not BAD.match(s), (name, s)
        assert not s.startswith("@") or TOKEN.fullmatch(s), (name, s)


def test_no_colour_literals_in_builder_sources():
    for f in (ROOT / "qb" / "charts").glob("*.py"):
        assert not re.search(r"""["']#[0-9a-fA-F]{3,8}["']|rgba?\(""", f.read_text("utf-8")), f.name


def test_known_answers_distribution():
    rng = np.random.default_rng(0)
    v = rng.normal(2, 3, 1500)
    df = pl.DataFrame({"x": v, "g": rng.integers(0, 3, 1500)})
    d = ch.spec("density", df, x="x")["data"][0]
    assert abs(np.trapezoid(d["y"], d["x"]) - 1) < 0.01
    big = ch.spec("density", pl.DataFrame({"x": rng.normal(size=200_000)}), x="x")["data"][0]  # binned path
    assert abs(np.trapezoid(big["y"], big["x"]) - 1) < 0.01
    b = ch.spec("box", df, y="x", x="g")["data"][0]
    for i, k in enumerate(b["x"]):
        assert np.allclose([b["q1"][i], b["median"][i], b["q3"][i]], np.percentile(df.filter(pl.col("g") == int(k))["x"].to_numpy(), [25, 50, 75]))
    e = ch.spec("ecdf", df, x="x")["data"][0]["y"]
    assert e[-1] == 1 and np.all(np.diff(e) > 0) and 0 < e[0] <= 1
    assert np.all(np.diff(ch.spec("ecdf", pl.DataFrame({"x": rng.normal(size=50_000)}), x="x")["data"][0]["y"]) >= 0)
    q = ch.spec("qq", df, y="x")["data"][0]
    assert np.allclose(q["x"], [NormalDist().inv_cdf((i + 0.5) / 1500) for i in range(1500)]) and np.allclose(q["y"], np.sort(v))
    h = ch.spec("histogram", df, x="x", bins=20)["data"][0]
    assert sum(h["y"]) == 1500 and len(h["x"]) == 20 and abs(sum(ch.spec("histogram", df, x="x", normalize="percent")["data"][0]["y"]) - 100) < 1e-9


def test_known_answers_time_and_relationship():
    from qb.stats import autocorr
    rng = np.random.default_rng(1)
    y = np.cumsum(rng.normal(size=400)) * 0.1 + rng.normal(size=400)
    df = pl.DataFrame({"y": y})
    ac = ch.spec("correlogram", df, y="y", lags=12)["data"][2]["y"]
    assert np.allclose(ac, autocorr(y, 12)["acf"].to_numpy())
    ar = np.zeros(3000)
    for i in range(1, 3000):
        ar[i] = 0.6 * ar[i - 1] + rng.normal()
    pc = ch.spec("correlogram", pl.DataFrame({"y": ar}), y="y", lags=5, kind="pacf")["data"][2]["y"]
    assert abs(pc[0] - 0.6) < 0.05 and np.all(np.abs(pc[1:]) < 0.08)  # AR(1): PACF cuts off after lag 1
    t = {d["name"]: d for d in ch.spec("control_chart", df, y="y")["data"][1:4]}
    cl, sig = y.mean(), np.abs(np.diff(y)).mean() / 1.128
    assert np.allclose([t["CL"]["y"][0], t["UCL"]["y"][0], t["LCL"]["y"][0]], [cl, cl + 3 * sig, cl - 3 * sig])
    spike = rng.normal(size=400); spike[50] = 40
    assert 50 in ch.spec("control_chart", pl.DataFrame({"y": spike}), y="y")["data"][-1]["x"].tolist()  # the spike is flagged
    p = ch.spec("pareto", pl.DataFrame({"k": list("abcdef"), "v": [5.0, 30, 10, 3, 40, 12]}), x="k", y="v", agg="sum")["data"]
    assert p[0]["x"][0] == "e" and abs(p[1]["y"][-1] - 100) < 1e-9 and np.all(np.diff(p[1]["y"]) >= 0)
    w = ch.spec("waterfall", pl.DataFrame({"s": ["a", "b", "c"], "d": [5.0, -2, 4]}), x="s", y="d")["data"][0]
    assert w["customdata"].tolist() == [5, 3, 7, 7] and w["y"].tolist() == [5, -2, 4, 7] and w["measure"][-1] == "total"
    rk = pl.DataFrame({"t": [1, 1, 1, 2, 2, 2], "k": list("abcabc"), "v": [3.0, 1, 2, 1, 2, 3]})
    bp = ch.spec("bump", rk, x="t", y="v", color="k")["data"]
    assert sorted(bp[0]["y"].tolist() + bp[1]["y"].tolist() + bp[2]["y"].tolist()) == [1, 1, 2, 2, 3, 3] and {d["name"]: d["y"].tolist() for d in bp}["a"] == [1, 3]
    c = ch.spec("corr_matrix", pl.DataFrame({"a": y, "b": y * 2 + 1, "c": rng.normal(size=400)}))["data"][0]
    assert np.allclose(np.diag(c["z"]), 1) and abs(c["z"][0][1] - 1) < 1e-9 and c["zmid"] == 0
    sp = ch.spec("corr_matrix", pl.DataFrame({"a": [1.0, 2, 3, 4], "b": [1.0, 8, 27, 64]}), method="spearman")["data"][0]
    assert abs(sp["z"][0][1] - 1) < 1e-12  # monotone relation: Spearman 1, Pearson < 1
    sc = ch.spec("scatter", pl.DataFrame({"x": np.arange(50.0), "y": 2 * np.arange(50.0) + 1}), x="x", y="y", trend=True)["data"]
    assert "y=2x+1" in sc[-1]["name"] and "R2=1.00" in sc[-1]["name"]
    ca = ch.spec("candlestick", pl.DataFrame({"t": np.arange(12000), "o": 1.0, "h": 3.0, "l": 0.5, "c": 2.0}), x="t", open="o", high="h", low="l", close="c")
    assert len(ca["data"][0]["x"]) <= 5000 and ca["sampled"][0] == 12000 and max(ca["data"][0]["high"]) == 3


def test_big_data_summaries_stay_small():
    rng = np.random.default_rng(2)
    n = 1_000_000
    df = pl.DataFrame({"x": rng.normal(size=n), "y": rng.normal(size=n), "g": rng.integers(0, 24, n), "t": np.arange(n)})
    for t, kw in (("histogram", {"x": "x"}), ("box", {"y": "x", "x": "g"}), ("violin", {"y": "x", "x": "g"}), ("density", {"x": "x"}), ("ecdf", {"x": "x"}), ("qq", {"y": "x"}), ("density_2d", {"x": "x", "y": "y"}),
                  ("heatmap", {"x": "x", "y": "y"}), ("ridgeline", {"x": "x", "by": "g"}), ("correlogram", {"y": "x", "lags": 20})):
        assert len(dump(ch.spec(t, df, **kw))) < 1_000_000, t
    sp = ch.spec("scatter", df, x="x", y="y")
    assert sp["sampled"] == [n, 200_000] and len(dump(sp)) < 2_600_000
    ln = ch.spec("line", df, x="t", y="x")  # lines are thinned (LTTB + zoom LOD) by qb.show / the server, not by the builder
    from qb.show import downsample
    assert len(dump(downsample(ln)[0])) < 1_000_000


def test_docs_table_in_sync():
    from qb.charts.__main__ import sync
    assert sync(ROOT / "docs" / "CLAUDE.md"), "run: uv run python -m qb.charts --write-docs"


def test_qb_chart_through_show(tmp_path, monkeypatch):
    monkeypatch.setenv("QB_RUN_DIR", str(tmp_path))
    monkeypatch.setattr(sys.modules["qb.show"], "_n", iter(range(1, 10**6)))
    df, kw = ch.CHARTS["violin"].sample()
    qb.chart("violin", df, tab="T", id="v", **kw)
    qb.chart("scatter", pl.DataFrame({"x": [1.0, 2.0], "y": [1.0, 3.0]}), x="x", y="y", editable=False)
    big = pl.DataFrame({"x": np.arange(600_000.0), "y": np.arange(600_000.0)})
    qb.chart("scatter", big, x="x", y="y", max_points=1000)
    a, b, c = (json.loads(x) for x in (tmp_path / "items.jsonl").read_text("utf-8").splitlines())
    assert a["kind"] == "plot" and a["tab"] == "T" and a["id"] == "v" and a["opts"]["chart"] == {"type": "violin", "roles": {"y": "ret", "x": "sym"}, "opts": {}}
    src = pl.read_parquet(tmp_path / "data" / f"{a['n']}.src.parquet")
    assert src.columns == df.columns and src.height == df.height  # small frame: ALL columns are kept for Edit chart
    assert "chart" not in b.get("opts", {}) and not (tmp_path / "data" / f"{b['n']}.src.parquet").exists()
    assert "chart" not in c["opts"] and c["opts"]["sampled"] == [600_000, 1000]  # > 500k rows: Edit chart off
    json.loads((tmp_path / "data" / a["file"]).read_text("utf-8"))
    qb.chart("?")
    with pytest.raises(ValueError, match="missing role"):
        qb.chart("violin", df)


def test_old_builders_unchanged():
    assert ch.line([1, 2, 3], [1.0, 2.0, 3.0])["data"][0]["mode"] == "lines" and ch.bar(["a"], [1.0])["layout"]["barmode"] == "group"

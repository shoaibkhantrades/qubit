"""P8c part 2 (Tier B Plotly + Tier C ECharts): hand-computed known answers (expected values derived on paper, not by running the code)."""
import json
import numpy as np
import pytest

pl = pytest.importorskip("polars")
import qb.charts as ch  # noqa: E402
from qb.charts import quant as q  # noqa: E402
from qb.show import _json, check_option  # noqa: E402

dump = lambda sp: json.dumps(_json(sp), allow_nan=False)
S = lambda t, **kw: ch.spec(t, (s := ch.CHARTS[t].sample())[0], **{**s[1], **kw})
BP = "split_violin funnel_area icicle lag_plot joint letter_value".split()  # batch 1 (Plotly)


@pytest.mark.parametrize("t", BP)
def test_part2_plotly_samples_build_and_are_registered(t):
    c = ch.CHARTS[t]
    assert c.tier == "B" and c.lib == "plotly" and t in ch.P8C and t not in ch.catalog().filter(pl.col("status") == "planned")["type"].to_list()
    assert len(dump(S(t))) < 400_000


def test_split_violin_halves_share_one_scale():
    d = pl.DataFrame({"x": ["a"] * 10, "c": ["p"] * 5 + ["q"] * 5, "y": [1.0, 2, 3, 4, 5, 2, 3, 4, 5, 6]})
    gs, lv = q.half_groups(d, "x", "y", "c")
    assert lv == ["p", "q"] and gs[0][0] == "a" and gs[0][1][0].tolist() == [1, 2, 3, 4, 5] and gs[0][1][1].tolist() == [2, 3, 4, 5, 6]
    sp = ch.spec("split_violin", d, y="y", x="x", color="c")
    tp, mp, tq, mq = sp["data"]
    fx = lambda t: np.asarray(t["x"], float)[np.isfinite(np.asarray(t["x"], float))]
    assert fx(tp).max() <= 0 and fx(tq).min() >= 0 and max(abs(fx(tp)).max(), abs(fx(tq)).max()) == pytest.approx(0.45)  # left half = first level
    assert np.nanmedian(mp["y"]) == 3 and np.nanmedian(mq["y"]) == 4  # medians of 1..5 and 2..6
    with pytest.raises(ValueError, match="exactly 2 levels"):
        ch.spec("split_violin", d.with_columns(c=pl.Series(["p", "q", "r", "p", "q"] * 2)), y="y", x="x", color="c")


def test_funnel_area_stage_order_and_text():
    assert q.stage_sums(["A", "B", "A"], [10, 5, 5])[0] == ["A", "B"] and q.stage_sums(["A", "B", "A"], [10, 5, 5])[1].tolist() == [15, 5]
    sp = ch.spec("funnel_area", {"s": ["A", "B", "A"], "v": [10.0, 5, 5]}, stage="s", value="v")
    t = sp["data"][0]
    assert t["type"] == "funnelarea" and t["labels"] == ["A", "B"] and t["values"].tolist() == [15, 5] and t["text"] == ["100.0% of first", "33.3% of first"]
    with pytest.raises(ValueError, match="non-negative"):
        ch.spec("funnel_area", {"s": ["A", "B"], "v": [1.0, -2]}, stage="s", value="v")
    with pytest.raises(ValueError, match="limit 30"):
        ch.spec("funnel_area", {"s": [str(i) for i in range(31)], "v": [1.0] * 31}, stage="s", value="v")


def test_icicle_tree_sums_up():
    d = pl.DataFrame({"r": ["A", "A", "B"], "a": ["x", "y", "z"], "v": [1.0, 2, 3]})
    t = ch.spec("icicle", d, path=["r", "a"], value="v")["data"][0]
    assert t["type"] == "icicle" and t["ids"] == ["A", "B", "A / x", "A / y", "B / z"] and t["values"] == [3, 3, 1, 2, 3] and t["parents"] == ["", "", "A", "A", "B"]


def test_lag_plot_pairs_and_sampling():
    a, b = q.lag_pairs([1, 2, 3, 4, 5], 2)
    assert a.tolist() == [1, 2, 3] and b.tolist() == [3, 4, 5]
    a, b = q.lag_pairs([1, np.nan, 3, 4, 5], 1)  # pairs (1,nan) and (nan,3) are dropped, the lag is not closed over the gap
    assert a.tolist() == [3, 4] and b.tolist() == [4, 5]
    sp = ch.spec("lag_plot", {"y": [1.0, 2, 3, 4, 5]}, y="y", lag=2)
    assert sp["data"][0]["x"].tolist() == [1, 2, 3] and "r = 1.000" in sp["data"][0]["name"] and sp["layout"]["xaxis"]["title"]["text"] == "y(t-2)"
    with pytest.raises(ValueError, match="lag must be"):
        ch.spec("lag_plot", {"y": [1.0, 2, 3, 4]}, y="y", lag=2)
    assert ch.spec("lag_plot", {"y": np.arange(300.0)}, y="y", max_points=100)["sampled"] == [299, 100]


def test_joint_marginals_count_all_rows():
    sp = ch.spec("joint", {"x": [0.0, 1, 2, 3], "y": [0.0, 0, 1, 1]}, x="x", y="y", bins=2)
    sc, hx, hy = sp["data"]
    assert hx["x"].tolist() == [0.75, 2.25] and hx["y"].tolist() == [2, 2] and hy["x"].tolist() == [2, 2] and hy["y"].tolist() == [0.25, 0.75] and hy["orientation"] == "h"
    rg = np.random.default_rng(0)
    sp = ch.spec("joint", {"x": rg.normal(size=300), "y": rg.normal(size=300)}, x="x", y="y", max_points=100)
    assert sp["sampled"] == [300, 100] and len(sp["data"][0]["x"]) == 100 and sp["data"][1]["y"].sum() == 300  # histogram = every row


def test_letter_values_known_answer():
    m, lv, out = q.letter_values(np.arange(1, 17), 4)  # depths 8.5, 4.5, 2.5, 1.5, 1 -> order statistics averaged at half depths
    assert m == 8.5 and lv == [(4.5, 12.5), (2.5, 14.5), (1.5, 15.5), (1.0, 16.0)] and len(out) == 0
    m, lv, out = q.letter_values(np.arange(1, 17))  # default k = floor(log2 16) - 3 = 1: fourths only
    assert lv == [(4.5, 12.5)] and out.tolist() == [1, 2, 3, 4, 13, 14, 15, 16]
    with pytest.raises(ValueError, match="at least 8"):
        q.letter_values([1, 2, 3])
    sp = S("letter_value")
    assert sp["data"][-2]["name"] == "median" and len(sp["data"]) >= 4


# ------------------------------- batch 2: bland_altman rug polar_line (Plotly), pictorial_bar calendar multi_gauge (ECharts) -------------------------------
EC = "pictorial_bar calendar multi_gauge".split()


def _ec(t, **kw):
    sp = S(t, **kw)
    check_option({k: v for k, v in sp.items() if k != "sampled"})  # the same validation qb.show applies
    return sp


@pytest.mark.parametrize("t", "bland_altman rug polar_line".split())
def test_part2b_plotly_samples(t):
    c = ch.CHARTS[t]
    assert c.tier == "B" and c.lib == "plotly" and t in ch.P8C and len(dump(S(t))) < 400_000


@pytest.mark.parametrize("t", EC)
def test_part2b_echarts_samples_are_valid_options(t):
    c = ch.CHARTS[t]
    assert c.tier == "C" and c.lib == "echarts" and t in ch.P8C and t not in ch.catalog().filter(pl.col("status") == "planned")["type"].to_list()
    assert len(json.dumps(_json(_ec(t)), allow_nan=False)) < 400_000


def test_bland_altman_limits_of_agreement():
    m, d, bias, sd, lo, hi = q.ba_stats([10, 12, 14, 16], [9, 12, 13, 18])  # differences 1, 0, 1, -2: mean 0, variance 6/3 = 2
    assert m.tolist() == [9.5, 12, 13.5, 17] and d.tolist() == [1, 0, 1, -2] and bias == 0 and sd == pytest.approx(2 ** 0.5) and hi == pytest.approx(1.96 * 2 ** 0.5) and lo == -hi
    sp = ch.spec("bland_altman", {"a": [10.0, 12, 14, 16], "b": [9.0, 12, 13, 18]}, a="a", b="b")
    assert sp["data"][0]["y"].tolist() == [1, 0, 1, -2] and [t["name"] for t in sp["data"][1:]] == ["bias 0", "+1.96 sd 2.772", "-1.96 sd -2.772"]
    with pytest.raises(ValueError, match="at least 3"):
        q.ba_stats([1, 2], [1, 3])
    rg = np.random.default_rng(1)
    sp = ch.spec("bland_altman", {"a": rg.normal(size=300), "b": rg.normal(size=300)}, a="a", b="b", max_points=100)
    assert sp["sampled"] == [300, 100] and len(sp["data"][0]["x"]) == 100


def test_rug_density_and_ticks():
    rg = np.random.default_rng(2)
    sp = ch.spec("rug", {"x": rg.normal(size=800)}, x="x")
    gx, gy = sp["data"][0]["x"], sp["data"][0]["y"]
    assert float(np.sum((gy[1:] + gy[:-1]) / 2 * np.diff(gx))) == pytest.approx(1.0, abs=0.01) and "sampled" not in sp  # a density integrates to 1
    sp = ch.spec("rug", {"x": [1.0, 2, 3, 4]}, x="x")
    assert sp["data"][1]["x"].tolist() == [1, 2, 3, 4] and not sp["data"][1]["y"].any() and sp["data"][1]["yaxis"] == "y2"
    sp = ch.spec("rug", {"x": rg.normal(size=6000)}, x="x")
    assert sp["sampled"] == [6000, 5000] and len(sp["data"][1]["x"]) == 5000
    with pytest.raises(ValueError, match="at least 2"):
        ch.spec("rug", {"x": [1.0]}, x="x")


def test_polar_line_degrees_ticks_and_close():
    assert q.polar_ticks(24)[1][:3] == ["0", "1", "2"] and q.polar_ticks(360)[0][:3] == [0, 30, 60] and q.polar_ticks(7)[1] == ["0", "1", "2", "3", "4", "5", "6"]
    d = {"h": [0, 6, 12, 18], "v": [1.0, 2, 3, 4]}
    t = ch.spec("polar_line", d, theta="h", r="v", period=24)["data"][0]
    assert t["theta"].tolist() == [0, 90, 180, 270] and t["r"].tolist() == [1, 2, 3, 4]
    t = ch.spec("polar_line", d, theta="h", r="v", period=24, closed=True)["data"][0]
    assert t["theta"].tolist() == [0, 90, 180, 270, 360] and t["r"].tolist() == [1, 2, 3, 4, 1] and t["customdata"].tolist() == [0, 6, 12, 18, 0]
    t = ch.spec("polar_line", {"h": [0, 0, 6], "v": [1.0, 3, 2]}, theta="h", r="v", period=24)["data"][0]  # equal theta: mean
    assert t["r"].tolist() == [2, 2]
    with pytest.raises(ValueError, match="theta must lie"):
        ch.spec("polar_line", d, theta="h", r="v", period=12)


def test_pictorial_bar_values_order_and_validation():
    o = ch.spec("pictorial_bar", {"x": ["a", "b", "c"], "y": [3.0, 1, 2]}, x="x", y="y")
    check_option(o)
    assert o["yAxis"]["data"] == ["a", "c", "b"] and o["series"][0]["data"] == [3, 2, 1] and o["series"][0]["type"] == "pictorialBar" and o["series"][0]["symbolClip"] is True
    assert ch.spec("pictorial_bar", {"x": ["a", "a", "b"]}, x="x")["series"][0]["data"] == [2, 1]  # no y: row counts
    with pytest.raises(ValueError, match="symbol must be one of"):
        ch.spec("pictorial_bar", {"x": ["a"], "y": [1.0]}, x="x", y="y", symbol="image://x")
    with pytest.raises(ValueError, match="non-negative"):
        ch.spec("pictorial_bar", {"x": ["a", "b"], "y": [1.0, -1]}, x="x", y="y")


def test_calendar_days_years_and_scale():
    from qb.charts import net
    assert net.cal_years(["2022-01-01", "2024-02-02", "2023-05-05", "2025-01-01"], 3) == ["2023", "2024", "2025"]
    d = pl.DataFrame({"ts": ["2022-12-31", "2023-01-01", "2023-01-01"], "v": [1.0, 2.0, 3.0]}).with_columns(pl.col("ts").str.to_date())
    o = ch.spec("calendar", d, x="ts", y="v")
    check_option(o)
    assert [c["range"] for c in o["calendar"]] == ["2022", "2023"] and o["series"][0]["data"] == [["2022-12-31", 1]] and o["series"][1]["data"] == [["2023-01-01", 5]]  # 2 + 3 summed per day
    assert (o["visualMap"]["min"], o["visualMap"]["max"]) == (0, 5) and o["visualMap"]["inRange"]["color"] == ["@grid/60", "@accent"]  # one-sided
    o = ch.spec("calendar", d.with_columns(v=pl.Series([-4.0, 2.0, 3.0])), x="ts", y="v")
    assert (o["visualMap"]["min"], o["visualMap"]["max"]) == (-5, 5) and o["visualMap"]["inRange"]["color"][0] == "@loss"  # crosses 0: symmetric, diverging
    o = ch.spec("calendar", d, x="ts", y="v", years=1)
    assert [c["range"] for c in o["calendar"]] == ["2023"] and o["sampled"] == [2, 1]


def test_multi_gauge_values_ranges_and_layout():
    from qb.charts import net
    assert net.pick([1, np.nan, 3], "last") == 3 and net.pick([1, 2, 6], "mean") == 3 and net.pick([4, 1, 9], "max") == 9
    d = {"a": [1.0, 2, 3, 4], "b": [10.0, 20, 30, 40]}
    o = ch.spec("multi_gauge", d, value=["a", "b"])
    check_option(o)
    g = o["series"]
    assert [s["data"][0]["value"] for s in g] == [4, 40] and [(s["min"], s["max"]) for s in g] == [(1, 4), (10, 40)] and [s["center"][0] for s in g] == ["25.0%", "75.0%"]
    assert [s["data"][0]["value"] for s in ch.spec("multi_gauge", d, value=["a", "b"], agg="mean")["series"]] == [2.5, 25]
    assert (ch.spec("multi_gauge", d, value=["a"], min=0, max=10)["series"][0]["max"]) == 10
    with pytest.raises(ValueError, match="constant"):
        ch.spec("multi_gauge", {"a": [1.0, 1.0]}, value=["a"])
    with pytest.raises(ValueError, match="limit 12"):
        ch.spec("multi_gauge", {f"c{i}": [1.0, 2.0] for i in range(13)}, value=[f"c{i}" for i in range(13)])

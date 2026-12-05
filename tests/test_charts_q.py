"""P8c Tier B quant charts: hand-computed known answers (every expected value below was derived on paper, not by running the code)."""
import json
import numpy as np
import pytest

pl = pytest.importorskip("polars")
import qb.charts as ch  # noqa: E402
from qb.charts import quant as q  # noqa: E402
from qb.show import _json  # noqa: E402

dump = lambda sp: json.dumps(_json(sp), allow_nan=False)
S = lambda t, **kw: ch.spec(t, (s := ch.CHARTS[t].sample())[0], **{**s[1], **kw})
B2 = "error_bar tornado depth_chart volume_profile heikin_ashi horizon rolling_stat seasonal_subseries spaghetti range_area".split()
B1 = "drawdown monthly_returns event_fan roc_curve pr_curve calibration confusion_matrix lift_curve residuals forest".split()
SC, LB = [0.1, 0.4, 0.35, 0.8], [0, 0, 1, 1]  # the classic 4-point example: positives 0.35 and 0.8, negatives 0.1 and 0.4


@pytest.mark.parametrize("t", B1 + B2)
def test_b1_samples_build_json_safe_and_are_registered(t):
    c = ch.CHARTS[t]
    assert c.tier == "B" and c.lib == "plotly" and t not in ch.catalog().filter(pl.col("status") == "planned")["type"].to_list()
    assert len(dump(S(t))) < 300_000


def test_no_hex_colours_in_quant_module():
    import re, pathlib
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", pathlib.Path(q.__file__).read_text("utf-8"))


def test_drawdown_series():
    dd = q.dd_curve([100, 110, 99, 121, 108.9, 130])  # peaks 100 110 110 121 121 130
    assert np.allclose(dd, [0, 0, -0.1, 0, -0.1, 0])
    assert np.allclose(q.dd_curve([0.1, -0.1, 0.0], "returns"), [0, -0.1, -0.1])  # equity 1.1, 0.99, 0.99 against the peak 1.1
    with pytest.raises(ValueError, match="> 0"):
        q.dd_curve([1, 0, 2])
    sp = ch.spec("drawdown", {"t": [1, 2, 3, 4], "e": [100, 80, 90, 120]}, x="t", y="e")
    assert sp["layout"]["annotations"][0]["text"] == "max -20.0%" and sp["data"][0]["y"].min() == pytest.approx(-0.2)


def test_monthly_returns_table():
    ts = np.array(["2023-12-15", "2024-01-02", "2024-01-03", "2024-02-10"], "datetime64[ms]")
    yrs, M, tot = q.month_table(ts, [0.05, 0.10, -0.05, 0.02])
    assert yrs.tolist() == [2023, 2024] and M[0, 11] == pytest.approx(0.05) and M[1, 0] == pytest.approx(1.1 * 0.95 - 1) and M[1, 1] == pytest.approx(0.02)
    assert np.isnan(M[0, 0]) and tot[1] == pytest.approx(1.045 * 1.02 - 1)  # 4.5% in January, 2% in February
    sp = ch.spec("monthly_returns", {"t": ts, "e": [100.0, 105, 115.5, 109.725]}, x="t", y="e", kind="equity")  # equity -> returns 5%, 10%, -5% (the first row has no return)
    z = sp["data"][0]["z"]
    assert z[0][0] == pytest.approx(1.05 * 1.1 - 1) and z[0][1] == pytest.approx(-0.05) and sp["data"][0]["x"][-1] == "Year" and sp["data"][0]["text"][0][0] == "+15.5"


def test_event_fan_quantiles_and_mean():
    ts, mean, qq, n = q.fan_stats([0, 0, 0, 1, 1, 1], [1, 2, 3, 10, 20, 30])
    assert ts.tolist() == [0, 1] and mean.tolist() == [2, 20] and qq[0.5].tolist() == [2, 20] and qq[0.25].tolist() == [1.5, 15] and n.tolist() == [3, 3]
    sp = S("event_fan", paths=5)
    assert sum(t.get("hoverinfo") == "skip" and t["line"].get("color") == "@dim/25" for t in sp["data"]) == 5 and sp["data"][-1]["name"].startswith("mean (n=60")


def test_roc_auc_and_points():
    f, t, th, auc = q.roc_points(SC, LB)
    assert auc == pytest.approx(0.75) and f.tolist() == [0, 0, 0.5, 0.5, 1] and t.tolist() == [0, 0.5, 0.5, 1, 1] and th[1:].tolist() == [0.8, 0.4, 0.35, 0.1]
    assert q.roc_points([1, 2, 3, 4], [0, 0, 1, 1])[3] == 1.0 and q.roc_points([1, 1, 1, 1], [0, 1, 0, 1])[3] == 0.5  # perfect; all ties = chance
    assert q.roc_points([4, 3, 2, 1], [0, 0, 1, 1])[3] == 0.0
    sp = ch.spec("roc_curve", {"s": SC, "y": ["n", "n", "p", "p"]}, score="s", label="y")  # default positive = the larger label "p"
    assert sp["data"][0]["name"] == "ROC (AUC 0.750)"
    with pytest.raises(ValueError, match="both classes"):
        ch.spec("roc_curve", {"s": [0.1, 0.2], "y": [1, 1]}, score="s", label="y")
    with pytest.raises(ValueError, match="pass pos"):
        ch.spec("roc_curve", {"s": [0.1, 0.2, 0.3], "y": ["a", "b", "c"]}, score="s", label="y")


def test_pr_average_precision():
    rec, prec, th, ap = q.pr_points(SC, LB)  # thresholds 0.8 / 0.4 / 0.35 / 0.1
    assert rec.tolist() == [0.5, 0.5, 1, 1] and np.allclose(prec, [1, 0.5, 2 / 3, 0.5]) and ap == pytest.approx(0.5 * 1 + 0.5 * 2 / 3)
    assert ch.spec("pr_curve", {"s": SC, "y": LB}, score="s", label="y")["data"][1]["name"] == "base rate 0.500"


def test_calibration_bins_brier_ece():
    s, y = [0.1, 0.2, 0.3, 0.4, 0.6, 0.7, 0.8, 0.9], [0, 0, 1, 0, 1, 1, 1, 1]
    p, f, n = q.calib_bins(s, y, 2)
    assert np.allclose(p, [0.25, 0.75]) and np.allclose(f, [0.25, 1.0]) and n.tolist() == [4, 4]
    nm = ch.spec("calibration", {"s": s, "y": y}, score="s", label="y", bins=2)["data"][2]["name"]
    assert nm == "observed (Brier 0.125, ECE 0.125)"  # Brier = (0.01+0.04+0.49+0.16+0.16+0.09+0.04+0.01)/8; ECE = 0.5*0 + 0.5*0.25
    with pytest.raises(ValueError, match="probabilities"):
        ch.spec("calibration", {"s": [0.5, 1.5], "y": [0, 1]}, score="s", label="y")


def test_confusion_counts_and_accuracy():
    lab, M = q.confusion(list("aaabbc"), list("aabbcc"))
    assert lab == ["a", "b", "c"] and M.tolist() == [[2, 1, 0], [0, 1, 1], [0, 0, 1]]
    assert q.confusion([10, 2, 2], [2, 2, 10])[0] == ["2", "10"]  # numeric labels sort as numbers
    sp = ch.spec("confusion_matrix", {"a": list("aaabbc"), "p": list("aabbcc")}, actual="a", pred="p")
    assert sp["data"][0]["z"].sum() == 6 and "accuracy 66.7%" in sp["layout"]["xaxis"]["title"]["text"]
    assert ch.spec("confusion_matrix", {"a": list("aab"), "p": list("abb")}, actual="a", pred="p", normalize="percent")["data"][0]["z"][0].tolist() == [50.0, 50.0]


def test_lift_gains():
    x, g = q.gains([0.9, 0.8, 0.7, 0.6], [1, 0, 1, 0])
    assert x.tolist() == [0, 0.25, 0.5, 0.75, 1] and g.tolist() == [0, 0.5, 0.5, 1, 1]
    sp = ch.spec("lift_curve", {"s": [0.9, 0.8, 0.7, 0.6], "y": [1, 0, 1, 0]}, score="s", label="y", kind="lift")
    assert sp["data"][1]["y"].tolist() == [2, 1, 4 / 3, 1]  # gains / share taken = 0.5/0.25, 0.5/0.5, 1/0.75, 1/1
    assert q.gains([1, 1, 1, 1], [1, 0, 1, 0])[1].tolist() == [0, 1]  # one tie group: all rows taken at once


def test_residuals_ols():
    b, a, f, e = q.ols_resid([1, 2, 3, 4], [2, 4, 5, 9])
    assert b == pytest.approx(2.2) and a == pytest.approx(-0.5) and np.allclose(f, [1.7, 3.9, 6.1, 8.3]) and np.allclose(e, [0.3, 0.1, -1.1, 0.7]) and e.sum() == pytest.approx(0)
    with pytest.raises(ValueError, match="constant"):
        q.ols_resid([2, 2, 2], [1, 2, 3])


def test_forest_error_arrays_and_ref():
    df = pl.DataFrame({"s": ["a", "b", "c"], "e": [0.1, -0.2, 0.0], "lo": [0.05, -0.5, -0.1], "hi": [0.2, 0.1, 0.1]})
    sp = ch.spec("forest", df, y="s", est="e", lo="lo", hi="hi")
    tr = sp["data"][0]
    assert np.allclose(tr["error_x"]["array"], [0.1, 0.3, 0.1]) and np.allclose(tr["error_x"]["arrayminus"], [0.05, 0.3, 0.1]) and tr["marker"]["color"] == ["@accent", "@accent", "@accent"][:0] + ["@amber", "@accent", "@accent"]
    assert ch.spec("forest", df, y="s", est="e", lo="lo", hi="hi", sort="value")["data"][0]["y"] == ["b", "c", "a"]
    with pytest.raises(ValueError, match="lo <= est <= hi"):
        ch.spec("forest", df.with_columns(pl.lit(9.0).alias("lo")), y="s", est="e", lo="lo", hi="hi")


# ---------------- batch 2 ----------------
def test_error_bar_intervals():
    m, lo, hi = q.mean_ci([1, 2, 3, 4, 5], "se")  # s = sqrt(2.5), se = s / sqrt(5) = 0.70711
    assert (m, lo, hi) == pytest.approx((3, 3 - 0.70710678, 3 + 0.70710678))
    assert q.mean_ci([1, 2, 3, 4, 5], "sd")[2] == pytest.approx(3 + 1.58113883)
    assert q.mean_ci([1, 2, 3, 4, 5], "ci")[2] == pytest.approx(3 + 2.776445 * 0.70710678, abs=1e-4)  # t(0.975, df 4) = 2.776445
    tr = ch.spec("error_bar", {"g": ["a"] * 5 + ["b"] * 5, "v": [1, 2, 3, 4, 5, -2, -1, 0, 1, 2]}, x="g", y="v", kind="se")["data"][0]
    assert tr["x"] == ["a", "b"] and tr["y"] == pytest.approx([3, 0]) and tr["marker"]["color"] == ["@amber", "@accent"] and tr["customdata"][:, 2].tolist() == [5, 5]  # a: 2.29..3.71 misses 0
    with pytest.raises(ValueError, match="ci, se or sd"):
        q.mean_ci([1, 2], "x")


def test_tornado_order_and_bars():
    assert q.tornado_order([8, 5, 9], [12, 16, 10.5]).tolist() == [1, 0, 2]  # spans 4, 11, 1.5
    sp = ch.spec("tornado", {"p": ["a", "b", "c"], "lo": [8.0, 5, 9], "hi": [12.0, 16, 10.5]}, y="p", lo="lo", hi="hi", base=10)
    lo, hi = sp["data"]
    assert lo["y"] == ["b", "a", "c"] and lo["x"].tolist() == [-5, -2, -1] and hi["x"].tolist() == [6, 2, 0.5] and lo["base"] == hi["base"] == 10
    with pytest.raises(ValueError, match="base="):
        ch.spec("tornado", {"p": ["a"], "lo": [1], "hi": [2]}, y="p", lo="lo", hi="hi")


def test_depth_cumulative_and_stairs():
    bp, bc, ap, ac = q.depth([100, 99, 98, 101, 102, 101], [2, 3, 5, 1, 4, 1], [1, 1, 1, 0, 0, 0])  # the two asks at 101 are summed
    assert bp.tolist() == [100, 99, 98] and bc.tolist() == [2, 5, 10] and ap.tolist() == [101, 102] and ac.tolist() == [2, 6]
    x, y = q.stair(bp, bc)
    assert x.tolist() == [100, 100, 99, 99, 98, 98] and y.tolist() == [0, 2, 2, 5, 5, 10]
    df = {"p": [100.0, 99, 101, 102], "s": [2.0, 3, 1, 4], "d": ["bid", "bid", "ask", "ask"]}
    assert ch.spec("depth_chart", df, price="p", size="s", side="d")["layout"]["xaxis"]["title"]["text"] == "price (mid 100.5, spread 1)"
    with pytest.raises(ValueError, match="crossed"):
        ch.spec("depth_chart", {**df, "p": [101.0, 100, 100.5, 102]}, price="p", size="s", side="d")
    with pytest.raises(ValueError, match="exactly two labels"):
        ch.spec("depth_chart", {**df, "d": ["a", "b", "c", "d"]}, price="p", size="s", side="d")


def test_volume_profile_bins_poc_value_area():
    e, s, poc, va = q.vol_profile([0, 1, 2, 3, 4, 5, 6], [1, 2, 3, 4, 5, 6, 7], 3)  # edges 0,2,4,6: [0,2) = 1+2, [2,4) = 3+4, [4,6] = 5+6+7
    assert e.tolist() == [0, 2, 4, 6] and s.tolist() == [3, 7, 18] and s.sum() == 28 and poc == 2 and va == (1, 2)  # 18 < 0.7 * 28 = 19.6: add the neighbour (7)
    assert q.vol_profile([0, 1, 2, 3, 4, 5, 6], [1, 2, 3, 4, 5, 6, 7], 3, va=0.5)[3] == (2, 2)  # 18 >= 14: the POC alone
    sp = ch.spec("volume_profile", {"p": [0, 1, 2, 3, 4, 5, 6], "v": [1, 2, 3, 4, 5, 6, 7]}, y="p", volume="v", bins=3)
    assert sp["data"][0]["x"].tolist() == [3, 7, 18] and sp["data"][0]["marker"]["color"] == ["@dim/40", "@accent", "@amber"]


def test_heikin_ashi_formula():
    ho, hh, hl, hc = q.heikin_ashi([10, 11, 12], [12, 13, 14], [9, 10, 11], [11, 12, 13])
    assert hc.tolist() == [10.5, 11.5, 12.5] and ho.tolist() == [10.5, 10.5, 11.0] and hh.tolist() == [12, 13, 14] and hl.tolist() == [9, 10, 11]
    sp = ch.spec("heikin_ashi", {"t": [1, 2, 3], "o": [10, 11, 12], "h": [12, 13, 14], "l": [9, 10, 11], "c": [11, 12, 13]}, x="t", open="o", high="h", low="l", close="c", max_points=100)
    assert sp["data"][0]["close"].tolist() == [10.5, 11.5, 12.5] and "sampled" not in sp
    big = {"t": np.arange(30), "o": np.arange(30.0) + 10, "h": np.arange(30.0) + 12, "l": np.arange(30.0) + 9, "c": np.arange(30.0) + 11}
    assert ch.spec("heikin_ashi", big, x="t", open="o", high="h", low="l", close="c", max_points=100)["data"][0]["x"].tolist() == list(range(30))


def test_horizon_fold_layers():
    pos, neg = q.fold([0, 1, 2.5, -0.5, -3], 1, 3)
    assert [p.tolist() for p in pos] == [[0, 1, 1, 0, 0], [0, 0, 1, 0, 0], [0, 0, 0.5, 0, 0]] and [n.tolist() for n in neg] == [[0, 0, 0, 0.5, 1], [0, 0, 0, 0, 1], [0, 0, 0, 0, 1]]
    sp = S("horizon")
    assert len(sp["data"]) == 4 * 6 and sp["layout"]["yaxis"]["range"] == sp["layout"]["yaxis4"]["range"]  # 4 series x (3 positive + 3 negative layers), one shared scale


def test_rolling_mean_std_sharpe():
    m, sd = q.rolling([1, 2, 3, 4, 6], 3)
    assert np.isnan(m[:2]).all() and m[2:].tolist() == pytest.approx([2, 3, 13 / 3]) and sd[2:].tolist() == pytest.approx([1, 1, np.sqrt(7 / 3)])  # (3,4,6): deviations -4/3, -1/3, 5/3
    d = {"t": np.arange(5), "y": [1.0, 2, 3, 4, 6]}
    sp = ch.spec("rolling_stat", d, x="t", y="y", window=3, stat="sharpe", ppy=1)
    assert sp["data"][-1]["y"][2:].tolist() == pytest.approx([2, 3, (13 / 3) / np.sqrt(7 / 3)])
    assert len(sp["data"]) == 3 and len(ch.spec("rolling_stat", d, x="t", y="y", window=3, stat="std")["data"]) == 1
    with pytest.raises(ValueError, match="window >= 3"):
        ch.spec("rolling_stat", d, x="t", y="y", window=2)


def test_seasonal_subseries_groups():
    ts = np.array(["2023-01-10", "2023-01-20", "2023-02-05", "2024-01-15"], "datetime64[ms]")
    ss = q.subseries(ts, [1, 3, 5, 7], "month")
    assert ss[0][0].tolist() == [2023, 2024] and ss[0][1].tolist() == [2, 7] and ss[1][1].tolist() == [5] and sorted(ss) == [0, 1]  # January 2023 = mean(1, 3)
    assert q.subseries(ts, [1, 3, 5, 7], "month", "sum")[0][1].tolist() == [4, 7]
    wd = q.subseries(np.array(["2024-01-01", "2024-01-06"], "datetime64[ms]"), [1, 2], "weekday")  # Monday, Saturday
    assert sorted(wd) == [0, 5] and sorted(q.subseries(ts, [1, 3, 5, 7], "quarter")) == [0]
    sp = S("seasonal_subseries")
    assert sp["layout"]["xaxis"]["ticktext"][:2] == ["Jan", "Feb"] and len(sp["layout"]["xaxis"]["tickvals"]) == 12


def test_spaghetti_median_and_sampling():
    d = pl.DataFrame({"x": [0, 1] * 3, "s": ["a", "a", "b", "b", "c", "c"], "y": [1.0, 2, 3, 4, 5, 9]})
    sp = ch.spec("spaghetti", d, x="x", y="y", color="s")
    assert sp["data"][1]["y"].tolist() == [3, 4] and sp["data"][1]["name"] == "median of 3 paths" and "sampled" not in sp
    sp = ch.spec("spaghetti", d, x="x", y="y", color="s", top=2)
    assert sp["sampled"] == [3, 2] and sp["data"][1]["y"].tolist() == [3, 4]  # the median always uses every path


def test_range_area_band_and_validation():
    d = {"t": [1, 2, 3], "lo": [1.0, 2, 3], "hi": [2.0, 4, 6], "m": [1.5, 3, 4.5]}
    sp = ch.spec("range_area", d, x="t", lo="lo", hi="hi", mid="m")
    assert [t["name"] for t in sp["data"]] == ["lo", "hi", "m"] and sp["data"][1]["fill"] == "tonexty" and len(ch.spec("range_area", d, x="t", lo="lo", hi="hi")["data"]) == 2
    with pytest.raises(ValueError, match="lo > hi in 1 rows"):
        ch.spec("range_area", {**d, "lo": [1.0, 5, 3]}, x="t", lo="lo", hi="hi")

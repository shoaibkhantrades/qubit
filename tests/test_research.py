"""Phase 4a: result/view registry, qb.perf, trades, qb.backtest. Known answers are computed by hand; no network."""
import datetime as dt
import json
import math
import sys
import time
import warnings

import numpy as np
import polars as pl
import pytest

import qb
from qb import charts
from qb.result import VIEWS, Result, view

D = lambda y, m, d, h=0, mi=0: dt.datetime(y, m, d, h, mi)
days = lambda start, n, every="1d": pl.datetime_range(start, start + dt.timedelta(days=n - 1) if every == "1d" else start + n * dt.timedelta(minutes=1), every, eager=True)
approx = pytest.approx
pytestmark = pytest.mark.filterwarnings("ignore:delay=0")  # tests that use delay=0 on purpose


def rets(vals, start=D(2024, 1, 1), every="1d"):
    ts = pl.datetime_range(start, start + (len(vals) - 1) * {"1d": dt.timedelta(days=1), "1h": dt.timedelta(hours=1), "1m": dt.timedelta(minutes=1)}[every], every, eager=True)
    return pl.DataFrame({"ts": ts, "ret": np.asarray(vals, float)})


@pytest.fixture()
def rd(tmp_path, monkeypatch):
    monkeypatch.setenv("QB_RUN_DIR", str(tmp_path))
    monkeypatch.setattr(sys.modules["qb.show"], "_n", iter(range(1, 10**6)))
    return tmp_path


items = lambda d: [json.loads(x) for x in (d / "items.jsonl").read_text("utf-8").splitlines()]


def test_lazy_exports_callable_modules():
    assert callable(qb.perf) and callable(qb.backtest) and qb.Perf.__name__ == "Perf" and qb.view is view
    import qb.perf as m  # importing the submodule first must not break qb.perf(...)
    assert qb.perf is m and callable(m)


# ---- known-answer metrics ----
def test_monthly_yearly_compound_and_fixed():
    # Jan +10% (one day), Feb -5% (one day), other days flat
    d = rets([0.10] + [0.0] * 30 + [-0.05] + [0.0] * 28)  # 2024-01-01 .. 2024-02-29
    p = qb.perf(d)
    m = p.monthly
    assert m["Jan"][0] == approx(0.10) and m["Feb"][0] == approx(-0.05) and m["Mar"][0] is None
    assert m["Year"][0] == approx(1.1 * 0.95 - 1) and p.yearly["ret"][0] == approx(0.045)
    assert p.metrics["total_return"] == approx(0.045)
    f = qb.perf(d, sizing="fixed")
    assert f.yearly["ret"][0] == approx(0.05) and f.metrics["total_return"] == approx(0.05)
    assert f.equity["equity"][-1] == approx(1.05)


def test_sharpe_constant_and_cagr():
    r = [0.01, 0.03] * 50  # mean 2%, sample sd = 0.01*sqrt(100/99)
    p = qb.perf(rets(r))
    sd = 0.01 * math.sqrt(100 / 99)
    assert p.ppy == 365 and p.metrics["sharpe"] == approx(0.02 / sd * math.sqrt(365))
    se = math.sqrt(365) * math.sqrt((1 + 0.5 * (0.02 / sd) ** 2) / 100)
    assert p.metrics["sharpe_se"] == approx(se) and p.metrics["sharpe_hi"] - p.metrics["sharpe"] == approx(1.96 * se)
    c = qb.perf(rets([0.001] * 365))  # constant return: zero vol -> Sharpe undefined, CAGR from calendar time (365 days)
    assert math.isnan(c.metrics["sharpe"]) and c.metrics["cagr"] == approx((1.001**365) ** (365.25 / 365) - 1)
    assert c.metrics["max_dd"] == 0 and c.drawdowns.height == 0


def test_drawdown_and_recovery():
    e = pl.DataFrame({"ts": days(D(2024, 1, 1), 7), "equity": [100.0, 110, 99, 88, 105, 110, 121]})
    p = qb.perf(e)  # first equity row = baseline: 6 returns
    assert p.returns.height == 6 and p.metrics["total_return"] == approx(0.21)
    d = p.drawdowns
    assert d.height == 1 and d["depth"][0] == approx(88 / 110 - 1) and p.metrics["max_dd"] == approx(88 / 110 - 1)
    assert d["start"][0].day == 2 and d["trough"][0].day == 4 and d["recovery"][0].day == 6 and d["days"][0] == 4
    # not recovered: recovery null, days run to the end
    q = qb.perf(rets([0.1, -0.2, 0.0]))
    assert q.drawdowns["recovery"][0] is None and q.drawdowns["days"][0] == 2 and q.metrics["max_dd_days"] == 2


def test_tail_metrics():
    r = np.array([0.02, -0.01, 0.03, -0.02, 0.01, 0.0, -0.03, 0.02, 0.01, -0.01])
    m = qb.perf(rets(r)).metrics
    assert m["hit_rate"] == approx(5 / 9) and m["profit_factor"] == approx(0.09 / 0.07) and m["best_period"] == 0.03 and m["worst_period"] == -0.03
    assert m["var95"] == approx(np.quantile(r, 0.05)) and m["cvar95"] == approx(r[r <= np.quantile(r, 0.05)].mean())
    assert m["exposure"] == approx(0.9)  # proxy: share of non-zero periods
    z = (r - r.mean()) / r.std()
    assert m["skew"] == approx((z**3).mean()) and m["kurtosis"] == approx((z**4).mean() - 3)


@pytest.mark.parametrize("every,n,cal,ppy", [("1m", 3000, "crypto", 365 * 1440), ("1h", 500, "crypto", 365 * 24), ("1d", 100, "crypto", 365), ("1d", 100, "equities", 252), ("1h", 500, "equities", 252 * 24)])
def test_annualisation_detection(every, n, cal, ppy):
    assert qb.perf(rets(np.random.default_rng(0).normal(0, 0.001, n), every=every), calendar=cal).ppy == approx(ppy)


def test_equities_intraday_uses_bars_per_active_day():
    ts = pl.concat([pl.datetime_range(D(2024, 1, d, 14, 30), D(2024, 1, d, 20, 55), "5m", eager=True) for d in (2, 3, 4, 5, 8, 9)])  # 78 bars per session
    p = qb.perf(pl.DataFrame({"ts": ts, "ret": np.random.default_rng(1).normal(0, 1e-3, len(ts))}), calendar="equities")
    assert p.ppy == 252 * 78


def test_timezone_month_boundary():
    # one return at 2024-01-31 20:00 UTC = 2024-02-01 02:00 in Dhaka (UTC+6)
    ts = [D(2024, 1, 30, 20), D(2024, 1, 31, 20), D(2024, 2, 1, 20), D(2024, 2, 2, 20)]
    d = pl.DataFrame({"ts": ts, "ret": [0.0, 0.10, 0.0, -0.05]})
    u, k = qb.perf(d).monthly, qb.perf(d, tz="Asia/Dhaka").monthly
    assert u["Jan"][0] == approx(0.10) and u["Feb"][0] == approx(-0.05)
    assert k["Jan"][0] == approx(0.0) and k["Feb"][0] == approx(1.1 * 0.95 - 1)
    with pytest.raises(ValueError, match="time zone"):
        qb.perf(d, tz="Mars/Base")


def test_calendar_time_tables():
    ts = pl.datetime_range(D(2024, 1, 1), D(2024, 1, 14, 23), "1h", eager=True)  # Mon 2024-01-01 .. Sun 01-14, 14 days
    r = np.where(ts.dt.hour() == 9, 0.001, 0.0)
    p = qb.perf(pl.DataFrame({"ts": ts, "ret": r}))
    assert p.intraday and p.hour.filter(pl.col("hour") == 9)["mean"][0] == approx(0.001) and p.hour.filter(pl.col("hour") == 10)["mean"][0] == 0
    assert p.weekday["mean"][0] == approx(0.001) and p.weekday.height == 7  # daily return = +0.1% every day
    assert p.hour_weekday.height == 7 * 24
    k = qb.perf(pl.DataFrame({"ts": ts, "ret": r}), tz="Asia/Dhaka")
    assert k.hour.filter(pl.col("hour") == 15)["mean"][0] == approx(0.001)  # 09:00 UTC = 15:00 Dhaka
    assert qb.perf(rets(np.ones(40) * 0.001)).hour is None


def test_benchmark_stats():
    b = np.array([0.01, -0.02, 0.03, -0.01, 0.02, 0.01, -0.03, 0.02])
    p = qb.perf(rets(2 * b), benchmark=rets(b))
    s = p.bench
    assert s["beta"] == approx(2) and s["correlation"] == approx(1) and s["alpha"] == approx(0, abs=1e-9)
    assert s["up_capture"] == approx(2) and s["down_capture"] == approx(2) and p.bench_equity.height == 8
    px = pl.DataFrame({"ts": rets(b)["ts"], "close": 100 * np.cumprod(1 + b)})  # a price frame (qb.load) works as benchmark
    assert qb.perf(rets(2 * b)[1:], benchmark=px).bench["beta"] == approx(2)
    with pytest.raises(ValueError, match="shares"):
        qb.perf(rets(b), benchmark=rets(b, start=D(2030, 1, 1)))


def test_input_forms_and_errors():
    d = rets([0.01, -0.02, 0.03])
    assert qb.perf(d["ret"], ts=d["ts"]).metrics["total_return"] == approx(qb.perf(d).metrics["total_return"])
    assert qb.perf(d.to_dicts()).metrics["n_periods"] == 3
    with pytest.raises(ValueError, match="ts="):
        qb.perf(d["ret"])
    with pytest.raises(ValueError, match="columns"):
        qb.perf(pl.DataFrame({"a": [1.0, 2.0]}))
    with pytest.raises(ValueError, match="duplicate"):
        qb.perf(pl.concat([d, d]))
    assert qb.perf(d, drop_last=True).returns.height == 2


# ---- trades -> perf ----
def trades_frame():
    return pl.DataFrame({"entry_ts": [D(2024, 1, 1, 10), D(2024, 1, 1, 12), D(2024, 1, 3, 10), D(2024, 2, 1, 9)], "exit_ts": [D(2024, 1, 1, 11), D(2024, 1, 1, 15), D(2024, 1, 3, 20), D(2024, 2, 1, 18)],
                         "side": [1, -1, 1, -1], "entry_px": [100.0, 100, 100, 100], "exit_px": [110.0, 105, 90, 98], "fee": [0.001] * 4})


def test_trades_to_perf_fixed_vs_compound():
    t = trades_frame()  # rets: 0.1-0.001, -0.05-0.001, -0.1-0.001, 0.02-0.001
    a = qb.perf(t, sizing="fixed")
    assert a.trades["ret"].to_list() == approx([0.099, -0.051, -0.101, 0.019])
    assert a.returns.height == 32 and a.returns["ret"][0] == approx(0.099 - 0.051)  # Jan 1: two trades summed; empty days filled with 0
    assert a.metrics["total_return"] == approx(0.099 - 0.051 - 0.101 + 0.019) and a.equity["equity"][-1] == approx(1 - 0.034)
    c = qb.perf(t)
    assert c.returns["ret"][0] == approx(1.099 * 0.949 - 1) and c.metrics["total_return"] == approx(1.099 * 0.949 * 0.899 * 1.019 - 1)
    s = a.trade_stats
    assert s["n_trades"] == 4 and s["hit_rate"] == 0.5 and s["payoff"] == approx(0.059 / 0.076) and s["profit_factor"] == approx(0.118 / 0.152)
    assert s["max_consec_wins"] == 1 and s["avg_hold_h"] == approx((1 + 3 + 10 + 9) / 4) and s["n_long"] == 2
    assert a.exposure == approx(23 / (32 * 24))  # 23 trade-hours (no overlaps) over 32 days
    ts = a.trade_streaks  # W L L W -> runs W, LL, W
    assert a.facts()["trades"] == 4 and ts.filter(kind="win")["streaks"][0] == 2 and ts.filter(kind="loss")["longest"][0] == 2


def test_trades_ret_column_and_tz_bucket():
    t = trades_frame().with_columns(pl.Series("ret", [0.01, 0.02, 0.03, 0.04]))
    assert qb.perf(t, sizing="fixed").trades["ret"].to_list() == [0.01, 0.02, 0.03, 0.04]  # given ret wins over px/fee
    x = pl.DataFrame({"entry_ts": [D(2024, 1, 31, 18)], "exit_ts": [D(2024, 1, 31, 19)], "side": ["long"], "entry_px": [1.0], "exit_px": [1.1]})
    x2 = pl.concat([x, x.with_columns(pl.lit(D(2024, 2, 5, 3)).alias("exit_ts"), pl.lit(D(2024, 2, 5, 2)).alias("entry_ts"))])
    assert qb.perf(x2, tz="Asia/Dhaka", sizing="fixed").monthly["Feb"][0] == approx(0.2)  # 19:00 UTC Jan 31 = Feb 1 01:00 Dhaka
    assert qb.perf(x2, sizing="fixed").monthly["Jan"][0] == approx(0.1)
    with pytest.raises(ValueError, match="misses"):
        qb.perf(trades_frame().drop("side").with_columns(pl.lit(1).alias("ret")), kind="trades")


def test_small_sample_notes_and_streaks():
    p = qb.perf(trades_frame())
    note = VIEWS[("perf", "notes")].fn(p)[0]
    assert "CAUTION small sample: only 4 trades" in note and "sizing: compound" in note.lower() and "365" in note
    k, ln, *_ = __import__("qb.trades", fromlist=["x"]).runs(np.array([1, 1, -1, 0, -1, 1.0]), np.array([1, 1, -1, 0, -1, 1.0]), "fixed")
    assert k.tolist() == [1, -1, 1] and ln.tolist() == [2, 2, 1]  # zeros are skipped, so -1, 0, -1 is one run


# ---- registry / views ----
def test_view_gating_and_reasons():
    p = qb.perf(rets(np.random.default_rng(0).normal(0.001, 0.01, 45)))  # 45 days: 2 months, 1 year, daily
    v = {x["name"]: x for x in p.views()}
    assert v["monthly_table"]["shown"] and not v["yearly"]["shown"] and v["yearly"]["reason"] == "needs >= 2 years, have 1"
    assert not v["hour"]["shown"] and v["hour"]["reason"] == "needs intraday" and not v["benchmark"]["shown"] and v["benchmark"]["reason"] == "needs benchmark"
    assert v["weekday"]["shown"] and v["histogram"]["shown"] and v["rolling"]["reason"] == "needs >= 60 periods, have 45"
    short = {x["name"]: x for x in qb.perf(rets(np.random.default_rng(0).normal(0, 0.01, 10))).views()}
    assert short["weekday"]["reason"] == "needs >= 14 days, have 10" and not short["monthly_table"]["shown"]
    assert [x["tab"] for x in p.views()][:3] == ["Overview"] * 3  # canonical tab order


def test_show_integration(rd):
    t = pl.DataFrame({"ts": pl.datetime_range(D(2023, 1, 1), D(2024, 6, 30), "1d", eager=True)})
    t = t.with_columns(pl.Series("ret", np.random.default_rng(2).normal(0.001, 0.02, t.height)))
    shown = qb.show(qb.perf(t), id="a")
    its = items(rd)
    tabs = [i["tab"] for i in its]
    assert tabs.index("Overview") < tabs.index("Calendar") < tabs.index("Risk") < tabs.index("Time")
    by = {i["id"]: i for i in its}
    assert by["a:perf.metrics"]["kind"] == "metrics" and by["a:perf.monthly_table"]["kind"] == "table" and by["a:perf.monthly_heatmap"]["kind"] == "plot" and by["a:perf.notes"]["kind"] == "text"
    mt = by["a:perf.monthly_table"]
    assert mt["opts"]["formats"]["Jan"] == {"percent": 1} and mt["opts"]["colors"]["Year"] == "diverging" and mt["rows"] == 2 and mt["title"] == "Monthly returns"
    hm = json.loads((rd / "data" / by["a:perf.monthly_heatmap"]["file"]).read_text("utf-8"))["data"][0]
    assert hm["type"] == "heatmap" and hm["zmid"] == 0 and hm["z"][0][0] is not None and hm["text"][1][11] == ""  # 2024 has no Jul-Dec
    assert "Not shown" in [i.get("title") for i in its] and "not shown: hour" in by["a:perf.omitted"]["text"] and "not shown: benchmark (needs benchmark)" in by["a:perf.omitted"]["text"]
    assert "theme" not in json.dumps(hm) and "color" not in json.dumps(hm["hovertemplate"])


def test_show_only_exclude_and_custom_view(rd):
    p = qb.perf(rets(np.random.default_rng(0).normal(0.001, 0.01, 120)))
    assert p.show(only=["metrics", "equity"], prefix="x:") == ["metrics", "equity"]
    assert [i["id"] for i in items(rd)][:2] == ["x:perf.metrics", "x:perf.equity"]
    assert "equity" not in p.show(exclude=["equity"])
    with pytest.raises(ValueError, match="unknown view"):
        p.show(only=["nope"])

    @qb.view("my_view", tab="Mine", needs={"periods": 100}, title="Mine")
    def _(res):
        return {"periods": res.metrics["n_periods"]}, {"span": 2}

    try:
        names = [v["name"] for v in p.views()]
        assert "my_view" in names and names.index("my_view") > names.index("benchmark")  # unknown tabs go last
        p.show(only=["my_view"])
        last = items(rd)[-1]
        assert last["tab"] == "Mine" and last["metrics"][0]["value"] == 120 and last["opts"]["span"] == 2
        assert not [v for v in qb.perf(rets([0.01] * 50)).views() if v["name"] == "my_view"][0]["shown"]
    finally:
        VIEWS.pop(("perf", "my_view"))


def test_charts_builders():
    s = charts.line(pl.Series([1, 2, 3]), {"a": [1.0, float("nan"), 3.0], "b": ([5, 6], [1.0, 2.0])}, fmt=".1%", title="t")
    assert s["data"][0]["type"] == "scatter" and len(s["data"]) == 2 and s["layout"]["yaxis"]["tickformat"] == ".1%" and s["layout"]["title"]["text"] == "t"
    assert charts.line(np.arange(30_000), np.zeros(30_000))["data"][0]["type"] == "scattergl"
    h = charts.histogram(np.random.default_rng(0).normal(0, 1, 5000), bins=20, normal=True)
    assert sum(h["data"][0]["y"]) == 5000 and h["data"][1]["name"] == "normal"
    assert charts.heatmap([[1, -1]], ["a", "b"], ["r"])["data"][0]["zmid"] == 0
    json.dumps(charts.bar(["a"], [np.nan]), default=str)  # specs hold numpy; the NaN->null conversion is qb.show's job (next test)


def test_show_nan_in_small_plot(rd):
    qb.plot(charts.bar(["a", "b"], np.array([1.0, np.nan])), title="n")
    assert json.loads((rd / "data" / items(rd)[0]["file"]).read_text("utf-8"))["data"][0]["y"] == [1.0, None]


# ---- backtest ----
def bars(n=300, seed=0):
    return qb.data.synthetic(n, seed=seed, freq="1h", start="2024-01-01", price=100)


def test_constant_position_is_buy_and_hold():
    d = bars()
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        b0 = qb.backtest(d, position=1, fee_bps=0, slippage_bps=0, delay=0)
    assert any("delay=0" in str(x.message) for x in w) and "WARNING" in b0.notes[0]
    assert b0.equity["equity"][-1] == approx(10_000 * d["close"][-1] / d["close"][0])
    b1 = qb.backtest(d, position=1, fee_bps=0, slippage_bps=0)  # delay=1: fills at the NEXT bar's close
    assert b1.equity["equity"][-1] == approx(10_000 * d["close"][-1] / d["close"][1]) and b1.trades.height == 1
    s = qb.backtest(d, position=-1, fee_bps=0, slippage_bps=0, delay=1, sizing="fixed")
    r = d["close"].to_numpy()
    assert s.equity["equity"][-1] == approx(10_000 * (1 - ((r[1:] / r[:-1] - 1)[1:]).sum()))  # fixed sizing: additive


def test_lookahead_guard():
    d = bars(2000, seed=5)
    r = d["close"].pct_change().to_numpy()
    foresight = pl.Series(np.sign(np.r_[r[1:], 0.0]))  # peeks one bar into the future: sign of the NEXT bar's return
    kw = dict(position=foresight, fee_bps=0, slippage_bps=0)
    with pytest.warns(UserWarning, match="delay=0"):
        cheat = qb.backtest(d, delay=0, **kw)
    honest = qb.backtest(d, delay=1, **kw)
    assert cheat.perf.metrics["total_return"] > 5 and honest.perf.metrics["total_return"] < 1  # perfect foresight pays only without the delay
    m = honest.perf.metrics
    assert m["sharpe_lo"] < 0 < m["sharpe_hi"]  # honest run: the Sharpe CI contains 0


def test_cost_is_turnover_times_bps():
    flat = pl.DataFrame({"ts": days(D(2024, 1, 1), 10), "close": [100.0] * 10})
    pos = [0, 1, 1, 0, 0, -1, -1, 0, 0, 0]
    b = qb.backtest(flat, position=pos, fee_bps=4, slippage_bps=1, leverage=2.0, delay=1, init_cash=1000)
    # executed x = 0,0,1,1,0,0,-1,-1,0,0 -> |dx| = 1,1,1,1 -> 4 fills, cost each = 2.0 * 5bp
    assert b.costs["turnover"] == approx(4 * 2.0) and b.costs["costs"] == approx(4 * 2.0 * 5e-4)
    assert b.returns["ret"].to_numpy().sum() == approx(-4 * 2.0 * 5e-4) and b.trades.height == 2
    assert b.trades["ret"].to_list() == approx([(1 - 1e-3) ** 2 - 1] * 2) and b.trades["side"].to_list() == [1, -1]
    assert b.equity["equity"][-1] == approx(1000 * (1 - 1e-3) ** 4)


def test_flip_splits_cost_between_trades():
    flat = pl.DataFrame({"ts": days(D(2024, 1, 1), 8), "close": [100.0] * 8})
    b = qb.backtest(flat, position=[1, 1, -1, -1, 0, 0, 0, 0], fee_bps=10, slippage_bps=0, delay=0)
    assert b.trades["side"].to_list() == [1, -1] and b.trades["fee"].to_list() == approx([2e-3, 2e-3])  # long: entry 1x + exit 1x; short: entry 1x + exit 1x
    assert b.costs["turnover"] == approx(1 + 2 + 1)


def test_entries_exits_and_max_hold():
    flat = pl.DataFrame({"ts": days(D(2024, 1, 1), 12), "close": np.arange(100.0, 112)})
    e = [1, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0]
    # entries only + max_hold=3: trade A signal bars 0..2, entry bar 2 ignored (in trade); bar 3 is flat; next entry bar 7 -> state 7..9
    b = qb.backtest(flat, entries=pl.Series(e).cast(pl.Boolean), max_hold=3, fee_bps=0, slippage_bps=0, delay=0)
    assert b.position["signal"].to_list() == [1, 1, 1, 0, 0, 0, 0, 1, 1, 1, 0, 0] and b.trades.height == 2
    x = [0, 0, 0, 1, 0, 0, 1, 0, 0, 0, 0, 0]  # entry+exit lists: exit wins on the same bar, redundant events ignored
    c = qb.backtest(flat, entries=pl.Series([1, 1, 0, 1, 0, 0, 0, 1, 0, 0, 1, 0]).cast(pl.Boolean), exits=pl.Series(x).cast(pl.Boolean), fee_bps=0, slippage_bps=0, delay=0)
    assert c.position["signal"].to_list() == [1, 1, 1, 0, 0, 0, 0, 1, 1, 1, 1, 1]  # bar 3: entry AND exit -> exit wins; bar 6: exit while flat ignored; bar 10: entry while long ignored
    h = qb.backtest(flat, entries=pl.Series([1] + [0] * 11).cast(pl.Boolean), exits=pl.Series([0] * 11 + [1]).cast(pl.Boolean), max_hold=4, side="short", fee_bps=0, slippage_bps=0, delay=0)
    assert h.position["signal"].to_list() == [-1] * 4 + [0] * 8  # exits given: the run is truncated to max_hold and stays flat until the state resets
    with pytest.raises(ValueError, match="EITHER"):
        qb.backtest(flat, position=1, entries=pl.Series([True] * 12))
    with pytest.raises(ValueError, match="-1..\\+1"):
        qb.backtest(flat, position=2)


def test_trades_derive_and_perf_link():
    d = bars(500, seed=2)
    sig = (pl.col("close").rolling_mean(5) > pl.col("close").rolling_mean(20)).cast(pl.Float64) * 2 - 1
    b = qb.backtest(d, position=sig, price="open")
    t = b.trades
    assert t.height > 5 and (t["exit_ts"] >= t["entry_ts"]).all() and t["side"].abs().unique().to_list() == [1]
    # compounded trade returns reproduce the equity curve (flips split costs, so allow a small tolerance only through compounding order)
    assert np.prod(1 + t["ret"].to_numpy()) == approx(b.equity["equity"][-1] / 10_000, rel=1e-6)
    p = qb.perf(b)
    assert p.trades.height == t.height and p.metrics["total_return"] == approx(b.equity["equity"][-1] / 10_000 - 1) and p.exposure == approx((b.returns["exposure"] != 0).mean())
    assert qb.perf(b, tz="Asia/Dhaka").tz == "Asia/Dhaka" and b.perf is b.perf
    assert [v["name"] for v in b.views() if v["name"] == "backtest_summary"] and "[backtest]" not in repr(b)


def test_funding_sign_and_jitter():
    ts = pl.datetime_range(D(2024, 1, 1), D(2024, 1, 2, 23), "1h", eager=True)
    d = pl.DataFrame({"ts": ts, "close": [100.0] * ts.len()})
    f = pl.DataFrame({"ts": [D(2024, 1, 1, 8) + dt.timedelta(milliseconds=1), D(2024, 1, 1, 16) + dt.timedelta(milliseconds=1), D(2024, 1, 2, 0) + dt.timedelta(milliseconds=1)], "funding_rate": [0.001, 0.002, -0.001]})
    kw = dict(fee_bps=0, slippage_bps=0, delay=0, funding=f)
    lg = qb.backtest(d, position=1, **kw)
    assert lg.costs["funding"] == approx(-(0.001 + 0.002 - 0.001))  # long pays positive rates, receives negative ones
    assert qb.backtest(d, position=-1, leverage=3, **kw).costs["funding"] == approx(3 * (0.001 + 0.002 - 0.001))
    r = lg.returns["ret"].to_numpy()
    assert r[8] == approx(-0.001) and r[16] == approx(-0.002) and r[24] == approx(0.001)  # charged on the bar that opens at the funding time (jitter rounded away)
    assert qb.backtest(d, position=0, **kw).costs["funding"] == 0


def test_backtest_input_errors():
    d = bars(50)
    with pytest.raises(ValueError, match="entries="):
        qb.backtest(d)
    with pytest.raises(ValueError, match="columns"):
        qb.backtest(d.rename({"close": "c"}), position=1)
    with pytest.raises(ValueError, match="side"):
        qb.backtest(d, entries=pl.col("close") > 0, max_hold=2, side="both")


def test_liquidation_floor():
    d = pl.DataFrame({"ts": days(D(2024, 1, 1), 5), "close": [100.0, 100, 40, 40, 40]})
    b = qb.backtest(d, position=1, leverage=3, fee_bps=0, slippage_bps=0, delay=0)
    assert b.returns["ret"].min() == -1.0 and b.equity["equity"][-1] == 0



# Q1b: price="close" + delay>=1 fills one bar after qb.sweep (open of t+delay); the backtest says so in .notes, numbers unchanged
def _fill_notes(b):
    return [n for n in b.notes if "qb.sweep" in n]


def test_fill_timing_note_for_default_close_with_open_column():
    d = bars()
    assert "open" in d.columns
    b = qb.backtest(d, position=1)
    assert _fill_notes(b) == ["price='close', delay=1 fills at the close of bar t+1, one bar later than qb.sweep (opens of bar t+1). Use price='open' to match qb.sweep."]
    assert "delay=2" in _fill_notes(qb.backtest(d, position=1, delay=2))[0]
    setup = VIEWS[("backtest", "backtest_summary")].fn(b)["Setup"]
    assert "fills=close of t+1" in setup and "fills=open of t+1" in VIEWS[("backtest", "backtest_summary")].fn(qb.backtest(d, position=1, price="open"))["Setup"]


def test_fill_timing_note_absent_for_open_price():
    b = qb.backtest(bars(), position=1, price="open")
    assert _fill_notes(b) == []


def test_fill_timing_note_absent_without_open_column():
    d = bars().select("ts", "close")
    assert _fill_notes(qb.backtest(d, position=1)) == []


def test_fill_timing_note_leaves_numbers_unchanged():
    d = bars(500, seed=3)
    sig = (pl.col("close").rolling_mean(5) > pl.col("close").rolling_mean(20)).cast(pl.Float64) * 2 - 1
    kw = dict(position=sig, fee_bps=4, slippage_bps=1, delay=1)
    with_open = qb.backtest(d, **kw)  # default price="close", gets the note
    no_open = qb.backtest(d.drop("open"), **kw)  # same prices, no note
    assert _fill_notes(with_open) and not _fill_notes(no_open)
    assert with_open.equity["equity"].to_list() == no_open.equity["equity"].to_list()
    assert with_open.trades.equals(no_open.trades) and with_open.costs == no_open.costs
    # independent check, zero costs: position (signal shifted by delay) earns close-to-close returns of the NEXT bar
    b = qb.backtest(d, position=sig, fee_bps=0, slippage_bps=0, delay=1)
    c, s = d["close"].to_numpy(), d.select(sig).to_series().fill_null(0).to_numpy()
    x = np.r_[0.0, s[:-1]]
    g = np.r_[0.0, c[1:] / c[:-1] - 1]
    assert b.equity["equity"].to_numpy() == approx(10_000 * np.cumprod(1 + np.r_[0.0, x[:-1]] * g), rel=1e-12)


# Q3b-2b: leverage > 1 adds ONE display note (qb.backtest has no liquidation model); numbers unchanged; best_params shows the sweep's liquidation setting
def _lev_notes(b):
    return [n for n in b.notes if "does not model liquidation" in n]


def test_leverage_note_only_above_one_and_numbers_unchanged():
    d = bars(500, seed=3)
    sig = (pl.col("close").rolling_mean(5) > pl.col("close").rolling_mean(20)).cast(pl.Float64) * 2 - 1
    kw = dict(position=sig, fee_bps=4, slippage_bps=1, delay=1, price="open")
    assert _lev_notes(qb.backtest(d, **kw)) == [] and _lev_notes(qb.backtest(d, leverage=1, **kw)) == [] and _lev_notes(qb.backtest(d, leverage=0.5, **kw)) == []
    b = qb.backtest(d, leverage=3, **kw)
    assert _lev_notes(b) == ["leverage 3: qb.backtest does not model liquidation (no intrabar margin check). Use qb.sweep(..., liquidation=True) and replay for a liquidation-aware run."]
    assert _lev_notes(qb.backtest(d, leverage=2.5, **kw))[0].startswith("leverage 2.5:")
    # manual run, zero costs: equity = cumprod(1 + x_prev * lev * open-to-open return), no note logic involved
    z = qb.backtest(d, leverage=3, **{**kw, "fee_bps": 0, "slippage_bps": 0})
    o, s_ = d["open"].to_numpy(), d.select(sig).to_series().fill_null(0).to_numpy()
    x = np.r_[0.0, s_[:-1]]
    g = np.r_[0.0, o[1:] / o[:-1] - 1]
    assert z.equity["equity"].to_numpy() == approx(10_000 * np.cumprod(1 + np.r_[0.0, x[:-1]] * 3 * g), rel=1e-12)
    # the note changes nothing: same run with the note stripped is the same object state (notes are the only difference to leverage<=1 logic)
    assert [n for n in b.notes if n not in _lev_notes(b)] == qb.backtest(d, leverage=1, **kw).notes


def test_best_params_liquidation_line_three_cases():
    class Sw:
        params = ["w"]

        def __init__(self, **meta):
            self.meta = meta

        def best(self):
            return {"w": 5.0, "id": "x", "n_trades": 40.0, "sharpe": 1.0}

    f = VIEWS[("sweep", "best_params")].fn
    on = f(Sw(lev=3, liquidation={"mmr": 0.005, "fee_bps": 0}))
    assert on["Liquidation"] == "isolated margin, mmr 0.5%, fee 0 bps"
    assert f(Sw(lev=1, liquidation={"mmr": 0.01, "fee_bps": 2.5}))["Liquidation"] == "isolated margin, mmr 1%, fee 2.5 bps"
    amber = f(Sw(lev=3))["Liquidation"]
    assert amber == {"value": "leverage 3, no liquidation model", "color": "amber"}
    assert "Liquidation" not in f(Sw(lev=1)) and "Warning" not in on


# ---- performance ----
def test_perf_speed_1m_rows(capsys):
    d = qb.data.synthetic(1_000_000, seed=1, freq="1m", start="2020-01-01", price=100)
    t0 = time.perf_counter()
    r = pl.DataFrame({"ts": d["ts"], "ret": d["close"].pct_change().fill_null(0.0)})
    p = qb.perf(r, tz="Asia/Dhaka")
    _ = p.data
    t1 = time.perf_counter()
    spec = {k: v for k, v in p.metrics.items() if k in ("sharpe", "max_dd")}
    t2 = time.perf_counter()
    sig = (pl.col("close").rolling_mean(50) > pl.col("close").rolling_mean(200)).cast(pl.Float64)
    bt = qb.backtest(d, position=sig, funding=None)
    _ = bt.perf.data
    t3 = time.perf_counter()
    with capsys.disabled():
        print(f"\n[1M x 1m rows] perf + all tables {t1 - t0:.2f}s | backtest + perf {t3 - t2:.2f}s | {p.ppy:,.0f} periods/yr, {p._dd_all.height} drawdown episodes, {bt.trades.height} trades")
    assert t1 - t0 < 5 and t3 - t2 < 8 and spec["max_dd"] < 0


def test_research_demo_runs_like_the_runner(tmp_path):
    """Run workspace/examples/research_demo.py exactly like Qubit does (child process, cwd=workspace, QB_RUN_DIR): synthetic data offline."""
    import os
    import subprocess
    root = __import__("pathlib").Path(__file__).resolve().parent.parent
    env = {**os.environ, "QB_RUN_DIR": str(tmp_path), "QB_DATA_DIR": str(tmp_path / "nodata"), "PYTHONPATH": str(root), "PYTHONUTF8": "1"}
    p = subprocess.run([sys.executable, "examples/research_demo.py"], cwd=root / "workspace", env=env, capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stderr[-2000:]
    its = items(tmp_path)
    assert {"Overview", "Calendar", "Risk", "Time", "Trades", "Benchmark"} <= {i.get("tab") for i in its} and "SYNTHETIC" in its[0]["text"]
    assert {"metrics", "table", "plot", "text"} <= {i["kind"] for i in its} and len({i["n"] for i in its}) == len(its)
    ids = [i["id"] for i in its if i.get("id")]
    assert "perf.monthly_table" in ids and "sma:perf.monthly_table" in ids and "sma:backtest.backtest_summary" in ids and len(ids) == len(set(ids))

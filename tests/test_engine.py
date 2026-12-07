"""qb.engine: equivalence with qb.backtest (no stops), hand-computed SL/TP/trail/latch/max_hold bars, costs, streaming metrics == qb.perf.
Runs in whatever mode is active (QB_NOJIT=1 = pure Python; otherwise numba when installed)."""
import numpy as np
import pytest
from bars import make, ohlc

pl = pytest.importorskip("polars")
import qb  # noqa: E402
from qb import engine, jit, nb  # noqa: E402


def sim(df, pos, **kw):
    pos = np.asarray(pos, float)
    kw.setdefault("bps", 0.0)
    risk = (kw.pop("sl", 0), kw.pop("tp", 0), kw.pop("trail", 0), kw.pop("mh", 0))
    return engine.simulate(lambda o, h, l, c, v, ts: pos, 0, engine.arrays(df), (), risk, **kw)


def rand_pos(n, seed=0):
    r = np.random.default_rng(seed)
    return np.repeat(r.choice([-1, -0.5, 0, 0, 0.5, 1.0], n // 7 + 1), 7)[:n]


@pytest.mark.parametrize("sizing", ["compound", "fixed"])
@pytest.mark.parametrize("delay", [1, 2])
def test_equals_backtest_without_stops(sizing, delay):
    df, pos = make(1500, 3), rand_pos(1500, 5)
    bt = qb.backtest(df, position=pos, price="open", delay=delay, fee_bps=4, slippage_bps=1, sizing=sizing)
    r = engine.simulate(lambda o, h, l, c, v, ts: pos, 0, engine.arrays(df), (), delay=delay, bps=5.0, fixed=sizing == "fixed")
    assert np.allclose(r["ret"], bt.returns["ret"].to_numpy(), atol=1e-12)
    assert np.allclose(r["x"], bt.position["position"].to_numpy())
    t = bt.trades
    assert len(r["trades"]) == t.height
    assert np.allclose(r["trades"][:, 6], t["ret"].to_numpy(), atol=1e-10) and np.allclose(r["trades"][:, 5], t["fee"].to_numpy(), atol=1e-12)
    assert np.allclose(r["trades"][:, 3], t["entry_px"].to_numpy()) and np.allclose(r["trades"][:, 4], t["exit_px"].to_numpy())
    assert r["costs"] == pytest.approx(bt.costs["costs"], abs=1e-12) and r["gross"] == pytest.approx(bt.costs["gross"], abs=1e-12)


def test_cost_equals_turnover_times_bps():
    df, pos = make(800, 2), rand_pos(800, 1)
    r = sim(df, pos, bps=7.0, lev=2.0)
    x = r["x"]
    assert r["costs"] == pytest.approx(7e-4 * 2.0 * np.abs(np.diff(np.r_[0.0, x])).sum(), rel=1e-12)


def test_daily_metrics_equal_qb_perf_on_daily_returns():
    df, pos = make(2400, 4), rand_pos(2400, 2)
    r = engine.simulate(lambda o, h, l, c, v, ts: pos, 0, engine.arrays(df), (), (0.03, 0.05, 0.0, 0), bps=5.0)
    d = pl.DataFrame({"ts": df["ts"], "ret": r["ret"]}).group_by(pl.col("ts").dt.truncate("1d"), maintain_order=True).agg(((pl.col("ret") + 1).product() - 1)).sort("ts")
    assert d.height == len(r["daily"]) and np.allclose(d["ret"].to_numpy(), r["daily"], atol=1e-12)
    m, p = r["metrics"], qb.perf(d).metrics
    for k in ("total_return", "cagr", "vol", "sharpe", "sortino", "max_dd", "calmar"):
        assert m[k] == pytest.approx(p[k], rel=1e-9, abs=1e-12), k
    tr = r["trades"][:, 6]
    assert m["n_trades"] == len(tr) and m["win_rate"] == pytest.approx((tr > 0).mean()) and m["avg_trade"] == pytest.approx(tr.mean())
    assert m["profit_factor"] == pytest.approx(tr[tr > 0].sum() / -tr[tr < 0].sum()) and m["exposure"] == pytest.approx((np.abs(r["x"][:-1]) > 0).sum() / 2400)
    assert m["turnover"] == pytest.approx(np.abs(np.diff(np.r_[0.0, r["x"]])).sum() / (len(d) / 365), rel=0.2)  # stops add exits, so only roughly


FLAT = [100.0] * 8


def bars_with(**kv):  # o/h/l of 8 flat bars with overrides {bar: (o, h, l)}
    o, h, l = list(FLAT), list(FLAT), list(FLAT)
    for k, (a, b, c) in kv.items():
        o[int(k[1:])], h[int(k[1:])], l[int(k[1:])] = a, b, c
    return ohlc(o, h, l)


def test_stop_loss_fills_at_the_level_and_latches():
    r = sim(bars_with(b1=(100, 101, 97)), np.ones(8), sl=0.02)
    assert r["ret"][2] == pytest.approx(-0.02) and abs(r["ret"][3:]).sum() == 0 and abs(r["ret"][:2]).sum() == 0
    assert r["x"].tolist() == [0, 1, 0, 0, 0, 0, 0, 0]  # stopped during candle 1 (flat from open 2); target stays +1 but the latch keeps it flat
    t = r["trades"]
    assert len(t) == 1 and t[0, 4] == pytest.approx(98) and t[0, 6] == pytest.approx(-0.02) and t[0, 0] == 1 and t[0, 1] == 1


def test_take_profit_and_sl_first_when_both_hit_same_bar():
    assert sim(bars_with(b1=(100, 104, 99.5)), np.ones(8), tp=0.03)["ret"][2] == pytest.approx(0.03)
    assert sim(bars_with(b1=(100, 104, 97)), np.ones(8), sl=0.02, tp=0.03)["ret"][2] == pytest.approx(-0.02)  # conservative: SL first


def test_short_stop_and_target():
    assert sim(bars_with(b1=(100, 103, 99)), -np.ones(8), sl=0.02)["ret"][2] == pytest.approx(-0.02)
    assert sim(bars_with(b1=(100, 100.5, 96)), -np.ones(8), tp=0.03)["ret"][2] == pytest.approx(0.03)


def test_gap_through_stop_fills_at_the_open():
    o = [100, 100, 97, 97, 97, 97, 97, 97]
    df = ohlc(o, [100, 100.5, 97, 97, 97, 97, 97, 97], [100, 99.5, 97, 97, 97, 97, 97, 97])
    r = engine.simulate(lambda *a: np.ones(8), 0, engine.arrays(df), (), (0.02, 0, 0, 0), bps=0.0)
    assert r["ret"][2] == pytest.approx(-0.03) and r["ret"][3] == 0  # the gap loss is booked on the way in, the stop adds nothing
    assert r["trades"][0, 4] == 97 and r["trades"][0, 6] == pytest.approx(-0.03)


def test_trailing_stop_worst_case_path():
    o, h, l = [100, 100, 101, 108, 100, 100, 100, 100], [100, 102, 110, 108.5, 100, 100, 100, 100], [100, 99.9, 105.5, 103, 100, 100, 100, 100]
    r = engine.simulate(lambda *a: np.ones(8), 0, engine.arrays(ohlc(o, h, l)), (), (0, 0, 0.05, 0), bps=0.0)
    assert r["trades"][0, 4] == pytest.approx(104.5) and r["trades"][0, 6] == pytest.approx(0.045)
    assert r["ret"][4] == pytest.approx(104.5 / 108 - 1)
    # the trail is raised by the candle's own high first (worst case): +10% high then 100.0 low stops out at 104.5
    r2 = sim(bars_with(b1=(100, 110, 100)), np.ones(8), trail=0.05)
    assert r2["ret"][2] == pytest.approx(0.045)


def test_latch_clears_on_flat_or_flip():
    pos = [1, 1, 1, 0, 1, 1, 1, 1]
    r = sim(bars_with(b1=(100, 101, 97)), pos, sl=0.02)
    assert r["x"].tolist() == [0, 1, 0, 0, 0, 1, 1, 1]  # stopped, flat while the target is +1, target 0 clears the latch, +1 again enters
    r = sim(bars_with(b1=(100, 101, 97)), [1, 1, 1, -1, -1, -1, -1, -1], sl=0.02)
    assert r["x"].tolist() == [0, 1, 0, 0, -1, -1, -1, -1]  # the opposite sign is not latched: it enters at once


def test_max_hold():
    r = sim(bars_with(), np.ones(8), mh=2)
    assert r["x"].tolist() == [0, 1, 1, 0, 0, 0, 0, 0]  # entered at open 1, held candles 1 and 2, left at open 3, latched
    r = sim(bars_with(), [1, 1, 1, 1, 0, 1, 1, 1], mh=2)
    assert r["x"].tolist() == [0, 1, 1, 0, 0, 0, 1, 1]  # target 0 at bar 4 clears the latch, +1 again -> re-enter at open 6
    assert r["trades"].shape[0] == 2


def test_nan_and_out_of_range_positions_are_sanitised():
    r = sim(bars_with(), [np.nan, 3.0, 3.0, -9.0, 0, 0, 0, 0])
    assert r["x"].tolist() == [0, 0, 1, 1, -1, 0, 0, 0]


def test_jit_equals_python_mode_when_numba_present():
    if not jit.HAVE:
        pytest.skip("numba not active (QB_NOJIT or not installed): JIT == Python equivalence not testable here")
    df = make(1200, 9)

    def k(o, h, l, c, v, ts, a, b):
        f, s = nb.sma(c, a), nb.sma(c, b)
        return np.where(f > s, 1.0, -1.0)
    kj = jit.njit(k)
    arr = engine.arrays(df)
    a = engine.simulate(kj, 2, arr, (8, 30), (0.02, 0.04, 0.03, 40), bps=5.0)
    b = engine.simulate(k, 2, arr, (8, 30), (0.02, 0.04, 0.03, 40), bps=5.0)  # plain python kernel, jitted _sim
    assert all(a["metrics"][m] == pytest.approx(b["metrics"][m], nan_ok=True) for m in engine.METRICS)


# ---------------- Q3a: funding in the engine ----------------

def _sma_k(o, h, l, c, v, ts, a, b):  # plain Python kernel (simulate calls it directly)
    f, s = nb.sma(c, a), nb.sma(c, b)
    return np.where(f > s, 1.0, -1.0)


def _fund(ts, ks, rate, jitter=1):
    """funding frame with an event 1 ms after the open of each bar in ks (real stamps carry ms jitter)"""
    return pl.DataFrame({"ts": pl.Series(np.asarray(ts)[ks] + jitter).cast(pl.Datetime("ms", "UTC")), "funding_rate": rate})


@pytest.mark.parametrize("fixed", [False, True])
def test_funding_zeros_is_bit_identical_to_no_funding(fixed):
    """fr = zeros (and no fr at all) run the old arithmetic: bar returns, positions, trades, daily returns and metrics are the same numbers."""
    df = make(1500, 11)
    arr = engine.arrays(df)
    risk = (0.02, 0.04, 0.03, 40)
    a = engine.simulate(_sma_k, 2, arr, (8, 30), risk, bps=5.0, lev=3.0, fixed=fixed)
    b = engine.simulate(_sma_k, 2, arr, (8, 30), risk, bps=5.0, lev=3.0, fixed=fixed, fr=np.zeros(len(arr[0])))
    for k in ("pos", "x", "ret", "trades", "daily"):
        assert np.array_equal(a[k], b[k]), k
    assert np.array_equal(list(a["metrics"].values()), list(b["metrics"].values()), equal_nan=True)
    assert a["gross"] == b["gross"] and a["costs"] == b["costs"] and a["funding"] == b["funding"] == 0.0
    P, R = np.array([[8.0, 30.0], [5.0, 20.0]]), np.tile(np.array(risk, float), (2, 1))  # the chunk runner: no fr == zeros(n)
    o, h, l, c, v, ts = arr
    nd = int(ts[-1] // engine.DAY - ts[0] // engine.DAY + 1)
    run, M0, M1 = engine.make_chunk(jit.njit(_sma_k) if jit.HAVE else _sma_k, 2), np.zeros((2, 13)), np.zeros((2, 13))
    run(o, h, l, c, v, ts, ts[0] // engine.DAY, nd, P, R, 1, 5e-4, 3.0, fixed, False, M0, np.zeros((1, 1), np.float32))
    run(o, h, l, c, v, ts, ts[0] // engine.DAY, nd, P, R, 1, 5e-4, 3.0, fixed, False, M1, np.zeros((1, 1), np.float32), np.zeros(len(o)))
    assert np.array_equal(M0, M1, equal_nan=True)


@pytest.mark.parametrize("sizing", ["compound", "fixed"])
@pytest.mark.parametrize("side", [1.0, -1.0])
def test_funding_equals_backtest_on_bar_boundaries(side, sizing):
    """Constant position, leverage 3, funding events on bar boundaries (+1 ms jitter): engine == qb.backtest(price="open") in bar returns, equity, costs and funding total.
    (Events strictly INSIDE a bar are assigned to the next bar by the engine, to the previous bar by qb.backtest: documented, not compared.)"""
    df = make(1500, 3)
    n, arr = df.height, engine.arrays(df)
    ts = arr[5]
    ks = np.arange(8, n, 8)
    rate = 3e-4 * np.sin(np.arange(len(ks)) * 1.3) + 1e-4
    F = _fund(ts, ks, rate)
    bt = qb.backtest(df, position=np.full(n, side), price="open", delay=1, fee_bps=4, slippage_bps=1, leverage=3, sizing=sizing, funding=F)
    fr = engine.funding_array(ts, F["ts"].dt.epoch("ms").to_numpy(), F["funding_rate"].to_numpy())
    r = engine.simulate(lambda *a: np.full(n, side), 0, arr, (), bps=5.0, lev=3.0, fixed=sizing == "fixed", fr=fr)
    assert abs(bt.costs["funding"]) > 1e-4 and r["funding"] == pytest.approx(bt.costs["funding"], abs=1e-12)
    assert np.allclose(r["ret"], bt.returns["ret"].to_numpy(), atol=1e-12, rtol=0)
    eq = 10_000 * (np.cumsum(r["ret"]) + 1 if sizing == "fixed" else np.cumprod(1 + r["ret"]))
    assert eq[-1] == pytest.approx(bt.equity["equity"][-1], rel=1e-12) and r["costs"] == pytest.approx(bt.costs["costs"], abs=1e-12) and r["gross"] == pytest.approx(bt.costs["gross"], abs=1e-12)
    flat = engine.simulate(lambda *a: np.full(n, side), 0, arr, (), bps=5.0, lev=3.0, fixed=sizing == "fixed")
    assert not np.allclose(flat["ret"], r["ret"], atol=1e-9) and flat["funding"] == 0.0  # funding really moved the returns
    assert r["funding"] == pytest.approx(-side * 3.0 * rate.sum(), abs=1e-12)  # longs pay a positive rate, shorts receive it (-pos x lev x rate)


def test_funding_assignment_rule_and_ignored_events():
    df = make(400, 6)
    ts = engine.arrays(df)[5]
    step = int(np.median(np.diff(ts)))
    ev = np.array([ts[0] - step, ts[0], ts[3] + 1, ts[5] - 1000, ts[5] + 400, ts[7] + step // 2, ts[-1], ts[-1] + 1000, ts[-1] + step], float)
    rate = np.arange(1, len(ev) + 1) * 1e-4
    fr, ign = engine.funding_array(ts, ev, rate, count=True)
    # rounded to the second: ts[3]+1 ms -> bar 3; ts[5]-1 s -> bar 5; ts[5]+0.4 s -> bar 5; half a step after bar 7 -> bar 8 (first bar with ts >= e); the last bar's own event counts
    assert np.flatnonzero(fr).tolist() == [3, 5, 8, len(ts) - 1] and fr[5] == pytest.approx(4e-4 + 5e-4) and ign == 4  # ignored: before ts[0], at ts[0], after the last bar (+1 s) and at last + step
    assert np.array_equal(engine.funding_array(ts, ev, rate), fr)
    pos = np.ones(len(ts))
    base = engine.simulate(lambda *a: pos, 0, engine.arrays(df), ())
    out = engine.simulate(lambda *a: pos, 0, engine.arrays(df), (), fr=engine.funding_array(ts, ev[[0, 1, 7, 8]], rate[[0, 1, 7, 8]]))
    assert out["funding"] == 0.0 and np.array_equal(out["ret"], base["ret"])  # only ignored events: nothing changes
    inside = engine.simulate(lambda *a: pos, 0, engine.arrays(df), (), fr=engine.funding_array(ts, ev[[2, 3]], rate[[2, 3]]))
    assert inside["funding"] == pytest.approx(-(rate[2] + rate[3]))  # long, lev 1: paid by the position held at the event
    with pytest.raises(ValueError, match="bars"):
        engine.simulate(lambda *a: pos, 0, engine.arrays(df), (), fr=np.zeros(5))


# ---------------- Q3b-1a: liquidation in the engine ----------------

def _liq(df, pos, **kw):
    kw.setdefault("lev", 10.0)
    kw.setdefault("mmr", 0.002)
    return sim(df, pos, liq=True, **kw)


@pytest.mark.parametrize("fixed", [False, True])
def test_liquidation_off_is_bit_identical(fixed):
    """liq=False (whatever mmr / fee) runs the old arithmetic: same bar returns, positions, trades, daily returns and metrics as a run without the new args."""
    df = make(1500, 11)
    arr, risk = engine.arrays(df), (0.02, 0.04, 0.03, 40)
    a = engine.simulate(_sma_k, 2, arr, (8, 30), risk, bps=5.0, lev=3.0, fixed=fixed)
    b = engine.simulate(_sma_k, 2, arr, (8, 30), risk, bps=5.0, lev=3.0, fixed=fixed, liq=False, mmr=0.05, liq_fee_bps=50)
    for k in ("pos", "x", "ret", "trades", "daily", "reasons"):
        assert np.array_equal(a[k], b[k]), k
    assert np.array_equal(list(a["metrics"].values()), list(b["metrics"].values()), equal_nan=True)
    assert a["gross"] == b["gross"] and a["costs"] == b["costs"] and a["nliq"] == b["nliq"] == 0 and a["trades"].shape[1] == 7
    assert set(a["reasons"].tolist()) <= {0, 1, 2, 4} and len(a["reasons"]) == len(a["trades"])
    P, R = np.array([[8.0, 30.0], [5.0, 20.0]]), np.tile(np.array(risk, float), (2, 1))
    o, h, l, c, v, ts = arr
    nd = int(ts[-1] // engine.DAY - ts[0] // engine.DAY + 1)
    run, M0, M1 = engine.make_chunk(jit.njit(_sma_k) if jit.HAVE else _sma_k, 2), np.zeros((2, 13)), np.zeros((2, 13))
    run(o, h, l, c, v, ts, ts[0] // engine.DAY, nd, P, R, 1, 5e-4, 3.0, fixed, False, M0, np.zeros((1, 1), np.float32))
    run(o, h, l, c, v, ts, ts[0] // engine.DAY, nd, P, R, 1, 5e-4, 3.0, fixed, False, M1, np.zeros((1, 1), np.float32), liq=False, mmr=0.05, liq_fee_bps=50)
    assert np.array_equal(M0, M1, equal_nan=True)


@pytest.mark.parametrize("side", [1.0, -1.0])
def test_liquidation_level_long_and_short(side):
    """lev 10, mmr 0.002: E = 10, level = 100 x (1 -+ 1/E +- mmr) = 90.2 (long) / 109.8 (short). A 9.6% adverse wick survives, 10.4% liquidates at the level."""
    lq, w = 100 * (1 - side * (0.1 - 0.002)), lambda pct: (100, 100 + (side < 0) * pct, 100 - (side > 0) * pct)
    ok = _liq(bars_with(b1=w(9.6)), side * np.ones(8))
    assert ok["nliq"] == 0 and ok["x"].tolist() == [0] + [side] * 7 and ok["reasons"].tolist() == [4]
    r = _liq(bars_with(b1=w(10.4)), side * np.ones(8), bps=5.0, liq_fee_bps=10)
    t, c = r["trades"], 10 * 5e-4
    assert r["nliq"] == 1 and r["reasons"].tolist() == [3] and r["x"].tolist() == [0, side, 0, 0, 0, 0, 0, 0]
    assert t[0, 4] == pytest.approx(lq) and t[0, 0] == 1 and t[0, 1] == 1
    assert r["ret"][2] == pytest.approx(-(1 - 0.002 * 10) - c - 10 * 10e-4)  # -(1 - mmr x E) - cost - liq fee x E
    assert t[0, 6] == pytest.approx((1 - c) * (1 - (1 - 0.002 * 10) - c - 0.01) - 1) and t[0, 5] == pytest.approx(2 * c + 0.01)
    d = sim(bars_with(b1=w(9.6)), side * np.ones(8), lev=10.0, liq=True)  # default mmr 0.005: level at 9.5% -> 9.6% liquidates
    assert d["nliq"] == 1 and d["trades"][0, 4] == pytest.approx(100 * (1 - side * 0.095))
    if side > 0:  # long with E x (1 + mmr) <= 1: level <= 0 = no liquidation, even a 99.5% wick
        assert _liq(bars_with(b1=(100, 100, 0.5)), np.ones(8), lev=1.0, mmr=0.0)["nliq"] == 0


@pytest.mark.parametrize("fixed", [False, True])
def test_liquidation_gap_fills_at_the_open_and_loss_is_floored(fixed):
    o = [100, 100, 85, 85, 85, 85, 85, 85]
    df = ohlc(o, [100, 100, 85, 85, 85, 85, 85, 85], [100, 95, 85, 85, 85, 85, 85, 85])
    r = _liq(df, np.ones(8), fixed=fixed)
    assert r["ret"][2] == -1.0 and abs(r["ret"][3:]).sum() == 0  # gap leg 10 x -15% = -150% floored at -100%; the liquidation at the open adds nothing
    assert r["nliq"] == 1 and r["reasons"].tolist() == [3] and r["trades"][0, 4] == 85 and r["trades"][0, 1] == 2
    assert r["trades"][0, 6] == pytest.approx(-1.0) and r["metrics"]["total_return"] == pytest.approx(-1.0)
    assert sim(df, np.ones(8), lev=10.0, fixed=fixed)["ret"][2] == (pytest.approx(-1.0) if not fixed else pytest.approx(-1.5))  # liq off: old numbers


def test_stop_vs_liquidation_closer_to_entry_wins():
    b = bars_with(b1=(100, 100, 89))  # level 90.2
    r = _liq(b, np.ones(8), sl=0.05)
    assert r["nliq"] == 0 and r["reasons"].tolist() == [1] and r["trades"][0, 4] == pytest.approx(95)
    r = _liq(b, np.ones(8), sl=0.12)
    assert r["nliq"] == 1 and r["reasons"].tolist() == [3] and r["trades"][0, 4] == pytest.approx(90.2)
    r = _liq(bars_with(b1=(100, 112, 100)), -np.ones(8), trail=0.03, tp=0.5)  # short: trail level 103 beats liquidation 109.8
    assert r["nliq"] == 0 and r["reasons"].tolist() == [1] and r["trades"][0, 4] == pytest.approx(103)
    r = _liq(bars_with(b1=(100, 100, 89), b2=(85, 85, 85)), np.ones(8), sl=0.05)  # held candle 2 opens below both: the stop (closer) wins, fills at the open
    assert r["nliq"] == 0 and r["reasons"].tolist() == [1] and r["trades"][0, 4] == pytest.approx(95)
    assert _liq(bars_with(b1=(100, 115, 89)), np.ones(8), tp=0.1)["reasons"].tolist() == [3]  # take-profit only after both


def test_latch_after_liquidation_and_exit_reasons():
    r = _liq(bars_with(b1=(100, 100, 89)), [1, 1, 1, 1, 0, 1, 1, 1])
    assert r["x"].tolist() == [0, 1, 0, 0, 0, 0, 1, 1] and r["reasons"].tolist() == [3, 4]
    r = _liq(bars_with(b1=(100, 100, 89)), [1, 1, 1, -1, -1, -1, 0, 0])  # flip clears the latch
    assert r["x"].tolist() == [0, 1, 0, 0, -1, -1, -1, 0] and r["reasons"].tolist() == [3, 0]
    assert sim(bars_with(), [1, 1, 1, 1, 0, 1, -1, -1], mh=2)["reasons"].tolist() == [2, 0, 4]  # max_hold, flip, end of data


def test_liquidation_nojit_equals_numba(tmp_path):
    """QB_NOJIT=1 (pure Python, fresh process) gives the same liquidation run as the numba path."""
    if not jit.HAVE:
        pytest.skip("numba not active: compared from the numba side only")
    import os
    import subprocess
    import sys
    code = ("import sys, numpy as np; from bars import make; from qb import engine, nb\n"
            "k = lambda o, h, l, c, v, ts, a, b: np.where(nb.sma(c, a) > nb.sma(c, b), 1.0, -1.0)\n"
            "r = engine.simulate(k, 2, engine.arrays(make(1500, 11)), (8, 30), (0, 0, 0.06, 0), bps=5.0, lev=25.0, liq=True, mmr=0.005, liq_fee_bps=10)\n"
            "np.savez(sys.argv[1], ret=r['ret'], trades=r['trades'], daily=r['daily'], reasons=r['reasons'], nliq=r['nliq'], m=list(r['metrics'].values()))\n")
    env = dict(os.environ, QB_NOJIT="1", PYTHONPATH=os.pathsep.join(p for p in sys.path if p))
    subprocess.run([sys.executable, "-c", code, str(tmp_path / "py.npz")], check=True, env=env, cwd=os.path.dirname(__file__))
    py = np.load(tmp_path / "py.npz")
    r = engine.simulate(_sma_k, 2, engine.arrays(make(1500, 11)), (8, 30), (0, 0, 0.06, 0), bps=5.0, lev=25.0, liq=True, mmr=0.005, liq_fee_bps=10)
    assert r["nliq"] > 0 and int(py["nliq"]) == r["nliq"] and np.array_equal(py["reasons"], r["reasons"])
    for k in ("ret", "trades", "daily"):
        np.testing.assert_allclose(py[k], r[k], rtol=1e-12, atol=1e-15, err_msg=k)
    np.testing.assert_allclose(py["m"], list(r["metrics"].values()), rtol=1e-12, atol=1e-15)


# ---------------- Q4b: per-bar slippage ----------------

def _slip_arr(n, seed=7, hi=8.0):
    return np.random.default_rng(seed).uniform(0.0, hi, n)


@pytest.mark.parametrize("fixed", [False, True])
def test_slip_zeros_is_bit_identical_to_no_slip(fixed):
    """slip = zeros (and no slip at all) run the old arithmetic: bar returns, positions, trades, daily returns, metrics, costs are the same numbers (SMA kernel, stops, leverage 3, funding)."""
    df = make(1500, 11)
    arr = engine.arrays(df)
    n, risk, fr = len(arr[0]), (0.02, 0.04, 0.03, 40), np.random.default_rng(2).normal(0, 1e-4, 1500)
    a = engine.simulate(_sma_k, 2, arr, (8, 30), risk, bps=5.0, lev=3.0, fixed=fixed, fr=fr)
    b = engine.simulate(_sma_k, 2, arr, (8, 30), risk, bps=5.0, lev=3.0, fixed=fixed, fr=fr, slip=np.zeros(n))
    for k in ("pos", "x", "ret", "trades", "daily", "reasons"):
        assert np.array_equal(a[k], b[k]), k
    assert np.array_equal(list(a["metrics"].values()), list(b["metrics"].values()), equal_nan=True)
    assert a["gross"] == b["gross"] and a["costs"] == b["costs"] and a["funding"] == b["funding"]
    o, h, l, c, v, ts = arr  # the chunk runner: slip=None == zeros(n) (fraction)
    P, R, nd = np.array([[8.0, 30.0], [5.0, 20.0]]), np.tile(np.array(risk, float), (2, 1)), int(ts[-1] // engine.DAY - ts[0] // engine.DAY + 1)
    run, M0, M1 = engine.make_chunk(jit.njit(_sma_k) if jit.HAVE else _sma_k, 2), np.zeros((2, 13)), np.zeros((2, 13))
    run(o, h, l, c, v, ts, ts[0] // engine.DAY, nd, P, R, 1, 5e-4, 3.0, fixed, False, M0, np.zeros((1, 1), np.float32))
    run(o, h, l, c, v, ts, ts[0] // engine.DAY, nd, P, R, 1, 5e-4, 3.0, fixed, False, M1, np.zeros((1, 1), np.float32), slip=np.zeros(n))
    assert np.array_equal(M0, M1, equal_nan=True)
    with pytest.raises(ValueError, match="slip"):
        engine.simulate(_sma_k, 2, arr, (8, 30), slip=np.zeros(n - 1))


@pytest.mark.parametrize("risk", [(0, 0, 0, 0), (0.01, 0.02, 0.015, 30)])
def test_constant_slip_array_equals_scalar_slippage(risk):
    """bps = fee + 1 with no array == bps = fee with slip = 1.0 on every bar (stops, leverage 2: the exit cost is booked at the same bar either way)."""
    arr = engine.arrays(make(1500, 5))
    a = engine.simulate(_sma_k, 2, arr, (8, 30), risk, bps=5.0, lev=2.0)
    b = engine.simulate(_sma_k, 2, arr, (8, 30), risk, bps=4.0, lev=2.0, slip=np.full(len(arr[0]), 1.0))
    assert np.allclose(a["ret"], b["ret"], atol=1e-12, rtol=0) and np.allclose(a["trades"], b["trades"], atol=1e-12, rtol=0, equal_nan=True)
    assert a["costs"] == pytest.approx(b["costs"], abs=1e-12) and np.allclose(a["daily"], b["daily"], atol=1e-12, rtol=0)
    for k in engine.METRICS:
        assert a["metrics"][k] == pytest.approx(b["metrics"][k], abs=1e-9, nan_ok=True), k


@pytest.mark.parametrize("sizing", ["compound", "fixed"])
@pytest.mark.parametrize("kind", ["constant", "sma"])
def test_slip_array_equals_backtest_open_delay1(kind, sizing):
    """Per-bar slippage: engine == qb.backtest(price="open", delay=1, slippage_bps=array) in bar returns, total return and costs (constant position and SMA cross)."""
    df = make(1500, 3)
    arr, n = engine.arrays(df), df.height
    slip = _slip_arr(n, 3)
    pos = np.ones(n) if kind == "constant" else _sma_k(*arr, 8, 30)
    bt = qb.backtest(df, position=pos, price="open", delay=1, fee_bps=4, slippage_bps=slip, sizing=sizing)
    r = engine.simulate(lambda o, h, l, c, v, ts: pos, 0, arr, (), delay=1, bps=4.0, fixed=sizing == "fixed", slip=slip)
    assert np.allclose(r["ret"], bt.returns["ret"].to_numpy(), atol=1e-12, rtol=0)
    tot = lambda x: float(np.sum(x) if sizing == "fixed" else np.prod(1 + x) - 1)
    assert tot(r["ret"]) == pytest.approx(tot(bt.returns["ret"].to_numpy()), abs=1e-12) and r["costs"] == pytest.approx(bt.costs["costs"], abs=1e-12)
    assert r["costs"] > engine.simulate(lambda o, h, l, c, v, ts: pos, 0, arr, (), delay=1, bps=4.0, fixed=sizing == "fixed")["costs"]  # the array really charged something
    assert len(r["trades"]) == bt.trades.height


def test_slip_is_charged_at_the_execution_bar():
    """Flat price, 12 bars. Long from the open of bar 1 (delay 1), signal exit executed at bar 4 (lev 2): only slip[1] and slip[4] are charged. A stop-out in candle 5 fills inside
    candle 5 and is booked at bar 6, so it pays slip[6] (the bar where the engine books the exit cost)."""
    n = 12
    o = np.full(n, 100.0)
    h, l = o + 0.5, o - 0.5
    l[5] = 90.0
    arr = (o, h, l, o.copy(), np.ones(n), 1_600_000_000_000 + np.arange(n, dtype=np.int64) * 3_600_000)
    pos = np.r_[np.ones(3), np.zeros(n - 3)]  # target 1 at bars 0..2 -> entry at the open of bar 1, target 0 at bar 3 -> executed (exit) at bar 4
    sim_ = lambda p, slip, risk=(0, 0, 0, 0): engine.simulate(lambda *a: p, 0, arr, (), risk, bps=0.0, lev=2.0, slip=slip)
    slip = np.zeros(n)
    slip[[1, 4]] = [10.0, 30.0]
    a = sim_(pos, slip)
    assert a["x"][:6].tolist() == [0, 1, 1, 1, 0, 0]
    assert a["costs"] == pytest.approx(2.0 * 1e-4 * (10.0 + 30.0), abs=1e-15)
    other = np.full(n, 99.0)  # slippage at bars without an execution costs nothing
    other[[1, 4]] = [10.0, 30.0]
    assert sim_(pos, other)["costs"] == a["costs"]
    sl = np.arange(n, dtype=float)
    b = sim_(np.ones(n), sl, (0.01, 0, 0, 0))  # candle 5 breaks the 1% stop: exit booked at bar 6
    assert b["reasons"].tolist() == [1] and b["trades"][0, :2].tolist() == [1, 5]
    assert b["costs"] == pytest.approx(2.0 * 1e-4 * (sl[1] + sl[6]), abs=1e-15)


def test_slip_nojit_equals_numba(tmp_path):
    """QB_NOJIT=1 (pure Python, fresh process) gives the same per-bar-slippage grid as the numba path (small SMA grid, stops, leverage 2)."""
    if not jit.HAVE:
        pytest.skip("numba not active: compared from the numba side only")
    import os
    import subprocess
    import sys
    code = ("import sys, numpy as np; from bars import make; from qb import engine, nb\n"
            "k = lambda o, h, l, c, v, ts, a, b: np.where(nb.sma(c, a) > nb.sma(c, b), 1.0, -1.0)\n"
            "arr = engine.arrays(make(1500, 11)); s = np.random.default_rng(7).uniform(0, 8, 1500)\n"
            "out = [list(engine.simulate(k, 2, arr, (f, w), (0.02, 0, 0.03, 0), bps=4.0, lev=2.0, slip=s)['metrics'].values()) for f in (4, 8) for w in (20, 30)]\n"
            "np.save(sys.argv[1], np.array(out))\n")
    env = dict(os.environ, QB_NOJIT="1", PYTHONPATH=os.pathsep.join(p for p in sys.path if p))
    subprocess.run([sys.executable, "-c", code, str(tmp_path / "py.npy")], check=True, env=env, cwd=os.path.dirname(__file__))
    arr, s = engine.arrays(make(1500, 11)), _slip_arr(1500, 7)
    ref = np.array([list(engine.simulate(_sma_k, 2, arr, (f, w), (0.02, 0, 0.03, 0), bps=4.0, lev=2.0, slip=s)["metrics"].values()) for f in (4, 8) for w in (20, 30)])
    np.testing.assert_allclose(np.load(tmp_path / "py.npy"), ref, rtol=1e-12, atol=1e-15)

"""Q7a: qb.signal diagnostics (IC, decay, quantiles, turnover, report). Synthetic data only: proves the code, never an edge."""
import os
import re
import time
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import polars as pl
import pytest

import qb

sg = qb.signal


def _frame(c, o=None):
    n = len(c)
    ts = pl.datetime_range(datetime(2024, 1, 1), datetime(2024, 1, 1) + timedelta(hours=n - 1), "1h", eager=True)
    o = np.r_[c[0], c[:-1]] if o is None else o
    return pl.DataFrame({"ts": ts, "open": o, "high": np.maximum(o, c) * 1.001, "low": np.minimum(o, c) * 0.999, "close": c, "volume": np.full(n, 10.0)})


def _walk(n=3000, seed=0, sd=0.01):
    rng = np.random.default_rng(seed)
    c = 100 * np.exp(np.cumsum(rng.normal(0, sd, n)))
    return _frame(c), c, rng


def _ret(c):
    return np.r_[np.nan, c[1:] / c[:-1] - 1]


def _planted(n=3000, seed=0, noise=0.01):
    df, c, rng = _walk(n, seed)
    return df, np.r_[_ret(c)[1:], np.nan] + rng.normal(0, noise, n)  # signal[t] = return of bar t+1 + noise


def _ar1(n, phi, rng):
    e, x = rng.normal(size=n), np.zeros(n)
    for i in range(1, n):  # test data only
        x[i] = phi * x[i - 1] + e[i]
    return x


def _from_signal(x, beta, seed=1, sd=0.01):
    """return of bar t+1 = beta * x[t] + noise, so x predicts the next bar (use lag=0)."""
    rng = np.random.default_rng(seed)
    r = np.r_[0.0, beta * x[:-1]] + rng.normal(0, sd, len(x))
    return _frame(100 * np.exp(np.cumsum(r)))


# ---------------------------------------------------------------- ic
def test_planted_signal_lag0_vs_default_lag1():
    df, sig = _planted()
    r0, r1 = sg.ic(sig, df, lag=0), sg.ic(sig, df)
    assert r0.ic > 0.5 and r0.p < 1e-10 and r0.t > 10 and r0.n == len(df) - 1
    assert abs(r1.ic) < 0.1 and r1.p > 1e-3  # the default lag=1 trades one bar later: the planted edge is gone
    assert r1.lag == 1 and r0.lag == 0 and any("lag=0" in n for n in r0.notes) and not any("lag=0" in n for n in r1.notes)


def test_pure_noise_ic_is_small_and_not_significant():
    for seed in (1, 2, 3, 4, 5):
        df, c, rng = _walk(2000, seed)
        r = sg.ic(rng.normal(size=2000), df)
        assert abs(r.ic) < 0.1 and r.p > 1e-3, (seed, r)


def test_ic_input_types_agree_and_pearson():
    df, sig = _planted()
    base = sg.ic(sig, df, lag=0)
    for v in (pl.Series("s", sig), list(sig), sg._sig(sig), df.lazy()):
        got = sg.ic(v, df.lazy() if v is not sig else df, lag=0) if not isinstance(v, pl.LazyFrame) else sg.ic(sig, v, lag=0)
        assert got.ic == pytest.approx(base.ic)
    e = sg.ic(pl.col("close").pct_change().shift(-1), df, lag=0)  # Expr evaluated on df
    assert e.ic > 0.99
    assert sg.ic(sig, df, lag=0, method="pearson").ic > 0.5


def test_hac_matches_ols_and_is_smaller_than_naive_for_overlap():
    rng = np.random.default_rng(3)
    x = _ar1(6000, 0.95, rng)
    df = _from_signal(x, 0.0004)
    h = 8
    r = sg.ic(x, df, horizon=h, lag=0)
    assert r.nw_lags == 7 and abs(r.t) < abs(r.t_naive) and any("HAC" in n and "lag 7" in n for n in r.notes)
    c = df["close"].to_numpy()  # same number from the existing stats.ols (no dropped rows inside the sample)
    f = c[h:] / c[:-h] - 1
    o = qb.stats.ols(qb.stats.rankdata(x[:len(f)]), qb.stats.rankdata(f), nw_lags=h - 1)
    assert r.t == pytest.approx(o.t, rel=1e-9) and r.p == pytest.approx(o.p, rel=1e-6)
    r1 = sg.ic(x, df, horizon=1, lag=0)  # no overlap: HAC ~ naive
    assert abs(r1.t - r1.t_naive) / abs(r1.t_naive) < 0.2 and r1.nw_lags == 0


def test_nonfinite_signal_dropped_and_counted():
    df, sig = _planted()
    s2 = sig.copy()
    s2[[5, 50, 500]], s2[[7, 70]] = np.nan, np.inf
    r = sg.ic(s2, df, lag=0)
    assert r.n == len(df) - 1 - 5 and any("5 NaN/inf" in n for n in r.notes) and r.ic > 0.5
    assert np.isnan(s2[5]) and np.isinf(s2[7])  # input untouched


# ---------------------------------------------------------------- decay
def test_decay_of_ar1_signal_declines_and_half_life():
    x = _ar1(20000, 0.5, np.random.default_rng(4))
    d = sg.decay(x, _from_signal(x, 0.002), lag=0)
    assert isinstance(d, pl.DataFrame) and d.columns == ["horizon", "ic", "t", "p", "n"] and d["horizon"].to_list() == list(sg.HORIZONS)
    ic = d["ic"].to_numpy()
    assert ic[3] > ic[5] > ic[6] and ic[0] > ic[6] and d["p"][0] < 1e-10
    assert d.half_life in (16, 32) and any("half_life" in n for n in d.notes)


def test_half_life_hand_example_and_edges():
    assert sg._half_life([1, 2, 4], [0.1, 0.06, 0.04]) == 4
    assert sg._half_life([1, 2, 4], [0.1, 0.06, 0.055]) is None
    assert sg._half_life([1, 2, 4], [0.02, 0.1, 0.04]) == 4  # only AFTER the peak
    assert sg._half_life([1, 2], [np.nan, np.nan]) is None
    assert sg._half_life([1, 2, 4], [-0.1, -0.06, -0.04]) == 4  # |ic|


def test_decay_skips_horizons_without_rows():
    df, sig = _planted(100)
    d = sg.decay(sig, df, horizons=(1, 8, 90), lag=0)
    assert d["horizon"].to_list() == [1, 8] and any("skipped" in n for n in d.notes)


# ---------------------------------------------------------------- quantiles
def test_quantile_buckets_sizes_and_monotone_planted_relation():
    df, sig = _planted(5000, noise=0.003)
    q = sg.quantiles(sig, df, q=5, lag=0)
    t = q.table
    assert t.columns == ["bucket", "n", "mean_ret_bps", "std_bps", "hit_rate"] and t["bucket"].to_list() == [1, 2, 3, 4, 5]
    assert t["n"].sum() == q.n == len(df) - 1 and t["n"].max() - t["n"].min() <= 1
    assert (np.diff(t["mean_ret_bps"].to_numpy()) > 0).all() and q.monotonic and q.monotonic_rho > 0.99
    assert q.spread_bps == pytest.approx(t["mean_ret_bps"][-1] - t["mean_ret_bps"][0]) and q.spread_t > 10
    assert t["hit_rate"][-1] > 0.8 > 0.2 > t["hit_rate"][0] and any("FULL-sample" in n for n in q.notes)
    assert abs(q.spread_t - q.spread_t_naive) / q.spread_t_naive < 0.2  # h=1: HAC ~ Welch


def test_quantile_spread_hac_smaller_than_naive_for_overlap():
    x = _ar1(6000, 0.95, np.random.default_rng(3))
    q = sg.quantiles(x, _from_signal(x, 0.0004), q=5, horizon=8, lag=0)
    assert q.nw_lags == 7 and abs(q.spread_t) < abs(q.spread_t_naive)


def test_quantiles_reduce_q_for_few_distinct_values_and_ties():
    df, sig = _planted(500)
    q = sg.quantiles(np.sign(sig), df, q=5, lag=0)  # 3 distinct values -> at most 3 buckets
    assert q.q <= 3 and q.table.height == q.q and any("reduced" in n or "empty" in n for n in q.notes)
    with pytest.raises(ValueError, match="fewer than 2 distinct"):
        sg.quantiles(np.ones(500), df)


def test_negative_relation_flagged_as_inverted():
    df, sig = _planted(3000, noise=0.003)
    q = sg.quantiles(-sig, df, lag=0)
    assert not q.monotonic and q.monotonic_rho < -0.99 and any("inverted" in n for n in q.notes)


def test_lookback_ranks_are_causal():
    df, c, rng = _walk(1500, 7)

    def fn(d, lb):
        s = d["close"].pct_change().rolling_mean(5).to_numpy()  # causal feature
        b = sg._bucket_idx(s, 5, lb).astype(float)
        b[b < 0] = np.nan
        return b

    assert qb.check_lookahead(lambda d: fn(d, 100), df).ok  # previous 100 bars only
    assert not qb.check_lookahead(lambda d: fn(d, None), df).ok  # full-sample ranks leak (the note says so)
    q = sg.quantiles(rng.normal(size=1500), df, q=4, lookback=100)
    assert q.lookback == 100 and q.n < 1499 and any("previous 100 bars" in n for n in q.notes)
    with pytest.raises(ValueError, match="lookback"):
        sg.quantiles(rng.normal(size=1500), df, q=5, lookback=9)


def test_rolling_percentile_matches_brute_force():
    s = np.random.default_rng(0).normal(size=300).round(1)  # ties on purpose
    s[[10, 11, 200]] = np.nan
    p, W = sg._roll_pct(s, 20, 10), 20
    for t in (5, 40, 150, 201, 299):
        w = s[max(t - W, 0):t]
        w = w[np.isfinite(w)]
        exp = (np.sum(w < s[t]) + 0.5 * np.sum(w == s[t])) / len(w) if len(w) >= 10 and np.isfinite(s[t]) else np.nan
        assert (np.isnan(p[t]) and np.isnan(exp)) or p[t] == pytest.approx(exp)


# ---------------------------------------------------------------- turnover
def test_turnover_constant_vs_alternating():
    df, c, rng = _walk(400, 2)
    k = sg.turnover(np.ones(400), df)
    assert np.isnan(k.autocorr1) and k.half_life == float("inf") and k.mean_abs_rank_change == 0 and k.flips_per_1000 == 0
    assert k.unit_turnover == 0 and k.breakeven_bps is None and any("never changes" in n for n in k.notes)
    a = sg.turnover(np.tile([1.0, -1.0], 200), df)
    assert a.autocorr1 == pytest.approx(-1) and a.half_life == 0 and a.mean_abs_rank_change == pytest.approx(0.5)
    assert a.flips_per_1000 == pytest.approx(1000) and a.unit_turnover == pytest.approx(2)
    p = sg.turnover(_ar1(5000, 0.9, rng), None)  # persistent signal: half-life ~ ln .5 / ln .9 = 6.6 bars
    assert p.autocorr1 == pytest.approx(0.9, abs=0.03) and 5 < p.half_life < 9 and p.breakeven_bps is None and p.edge_bps is None


def test_breakeven_hand_example():
    s = np.r_[np.ones(20), -np.ones(20)]
    c = np.empty(40)
    c[0] = 100.0
    for t in range(39):  # forward return of bar t (lag 0, h 1) = 0.001 * sign(t)
        c[t + 1] = c[t] * (1 + 0.001 * s[t])
    tv = sg.turnover(s, _frame(c), lag=0)
    assert tv.edge_bps == pytest.approx(10.0)  # mean(sign x fwd) = 0.001
    assert tv.unit_turnover == pytest.approx(2 / 39)  # one reversal (|change| 2) in 39 steps
    assert tv.breakeven_bps == pytest.approx(10.0 / (2 / 39))  # 195 bps
    assert tv.flips_per_1000 == pytest.approx(1000 / 39)
    tv2 = sg.turnover(-s, _frame(c), lag=0)  # inverted: the edge is negative, break-even is for the inverted position
    assert tv2.edge_bps == pytest.approx(-10.0) and tv2.breakeven_bps == pytest.approx(195) and any("loses before costs" in n for n in tv2.notes)


# ---------------------------------------------------------------- validation
def test_validation_errors():
    df, sig = _planted(200)
    with pytest.raises(ValueError, match="values but df has"):
        sg.ic(sig[:-1], df)
    with pytest.raises(ValueError, match="numeric"):
        sg.ic(["a"] * 200, df)
    with pytest.raises(ValueError, match="numeric"):
        sg.ic(pl.Series(["a"] * 200), df)
    with pytest.raises(ValueError, match="no finite"):
        sg.ic(np.full(200, np.nan), df)
    with pytest.raises(ValueError, match="no finite"):
        sg.ic(np.full(200, np.inf), df)
    for bad in (0, -1, 1.5, True):
        with pytest.raises(ValueError, match="horizon"):
            sg.ic(sig, df, horizon=bad)
    with pytest.raises(ValueError, match="lag"):
        sg.ic(sig, df, lag=-1)
    with pytest.raises(ValueError, match="q must"):
        sg.quantiles(sig, df, q=1)
    with pytest.raises(ValueError, match="method"):
        sg.ic(sig, df, method="kendall")
    with pytest.raises(ValueError, match="fewer than 30"):
        sg.ic(sig[:31], df.head(31))  # 31 bars - lag 1 - horizon 1 = 29
    with pytest.raises(ValueError, match="fewer than 30"):
        sg.ic(np.r_[np.full(175, np.nan), sig[175:]], df)  # only 25 finite values left
    with pytest.raises(ValueError, match="close"):
        sg.ic(sig, df.drop("close"))
    with pytest.raises(ValueError, match="sorted"):
        sg.ic(sig, df.reverse())
    with pytest.raises(ValueError, match="DataFrame"):
        sg.ic(sig, df.to_dict())
    with pytest.raises(ValueError, match="needs df"):
        sg.turnover(pl.col("close"))
    with pytest.raises(ValueError, match="horizons is empty"):
        sg.decay(sig, df, horizons=())


def test_inputs_not_mutated_and_lazyframe_collected():
    df, sig = _planted(500)
    d0, s0, ps = df.clone(), sig.copy(), pl.Series("s", sig)
    for fn in (sg.ic, sg.decay, sg.quantiles, sg.turnover):
        fn(sig, df)
        fn(ps, df.lazy())
    sg.report(sig, df, show=False)
    assert df.equals(d0) and np.array_equal(sig, s0, equal_nan=True) and ps.equals(pl.Series("s", s0))


# ---------------------------------------------------------------- report
def test_report_keys_card_and_show(monkeypatch):
    df, sig = _planted(800)
    r = sg.report(sig, df, horizon=4, lag=0, show=False)
    assert set(r) == {"ic", "decay", "quantiles", "turnover", "text"}
    assert 4 in r["decay"]["horizon"].to_list() and r["ic"].horizon == 4 and r["quantiles"].q == 5
    t = r["text"]
    assert t.endswith(sg.END) and "HAC t" in t and "half-life" in t and "break-even" in t and "full-sample ranks, not tradable" in t
    assert not re.search(r"\b(PASS|FAIL|WARN)\b", t) and "verdict" not in t.lower()  # the verdict stays qb.verify's job
    calls = []
    monkeypatch.setattr(qb, "show", lambda obj, **kw: calls.append((obj, kw)))
    out = sg.report(sig, df, lookback=100)  # show=True is the default
    assert [c[1]["tab"] for c in calls] == ["Signal"] * 4 and calls[0][0] == out["text"] and isinstance(calls[1][0], pl.DataFrame)
    assert "causal ranks, lookback 100" in out["text"]


def test_stdlib_signal_still_resolves():  # qb/signal.py must never shadow the stdlib module (nothing in qb/ or qubit/ imports it by bare name)
    import signal
    assert "qb" not in Path(signal.__file__).parts and hasattr(signal, "SIGINT")


@pytest.mark.skipif(bool(os.environ.get("QB_NOJIT")), reason="timing smoke test, skipped with QB_NOJIT")
def test_report_1m_rows_is_fast():
    rng = np.random.default_rng(0)
    n = 1_000_000
    df = _frame(100 * np.exp(np.cumsum(rng.normal(0, 0.001, n))))
    sig = rng.normal(size=n)
    t0 = time.perf_counter()
    r = sg.report(sig, df, horizon=4, show=False)
    assert time.perf_counter() - t0 < 30 and r["ic"].n > 990_000  # loose: a few seconds on a normal machine

"""qb.signal (Q7a): IC, decay, quantiles, turnover, report. Planted relations, HAC, causal lookback, validation, no mutation, timing."""
import math
import os

import numpy as np
import polars as pl
import pytest

import qb
from qb import signal as S
from qb import stats


def frame(r, start=100.0):
    """Price frame whose close[t+1]/close[t]-1 == r[t] (r has len n-1)."""
    c = start * np.cumprod(np.r_[1.0, 1.0 + np.asarray(r)])
    return pl.DataFrame({"ts": np.arange(len(c), dtype="int64"), "close": c})


def planted(n=6000, seed=0, noise=1.0):
    """signal[t] = (return of bar t -> t+1) + noise: perfectly aligned with the lag=0 forward return."""
    rng = np.random.default_rng(seed)
    r = rng.normal(0, 0.01, n - 1)
    return np.r_[r, 0.0] + rng.normal(0, 0.01 * noise, n), frame(r)


def ar1(n, phi, seed):
    e = np.random.default_rng(seed).normal(size=n)
    x = np.empty(n)
    x[0] = e[0]
    for i in range(1, n):  # test data only
        x[i] = phi * x[i - 1] + e[i]
    return x


# ---- IC ----
def test_planted_signal_lag0_vs_default_lag1():
    sig, df = planted()
    a = S.ic(sig, df, lag=0)
    assert a.ic > 0.5 and a.p < 1e-12 and a.t > 20 and a.horizon == 1 and a.lag == 0 and a.n == len(df) - 1
    b = S.ic(sig, df)  # default lag=1: the signal is a bar late -> the edge is gone
    assert b.lag == 1 and abs(b.ic) < 0.08 and b.p > 1e-3
    assert any("lag=0" in n for n in a.notes) and not any("lag=0" in n for n in b.notes)


def test_pearson_and_spearman_agree_on_planted():
    sig, df = planted()
    assert S.ic(sig, df, lag=0, method="pearson").ic > 0.5
    assert abs(S.ic(sig, df, lag=0).ic - S.ic(sig, df, lag=0, method="pearson").ic) < 0.05


@pytest.mark.parametrize("seed", range(8))
def test_noise_signal_has_no_ic(seed):
    rng = np.random.default_rng(100 + seed)
    df = frame(rng.normal(0, 0.01, 4999))
    t = S.ic(rng.normal(size=5000), df, horizon=4)
    assert abs(t.ic) < 0.08 and t.p > 1e-3


def test_rank_matches_stats_rankdata():
    a = np.random.default_rng(3).integers(0, 20, 500).astype(float)
    assert np.array_equal(S._rank(a), stats.rankdata(a))


def test_hac_equals_ols_nw_and_is_smaller_than_naive_for_overlap():
    n, h = 6000, 8
    x = ar1(n, 0.9, 5)  # persistent signal + overlapping 8-bar returns: the naive t is too big
    rng = np.random.default_rng(6)
    df = frame(0.0005 * x[:-1] + rng.normal(0, 0.01, n - 1))
    t = S.ic(x, df, horizon=h, lag=0)
    assert t.nw_lags == h - 1 and abs(t.t) < abs(t.t_naive) and any("HAC" in s and "overlap" in s for s in t.notes)
    c = df["close"].to_numpy()
    y = c[h:] / c[:n - h] - 1
    o = stats.ols(stats.rankdata(x[:n - h]), stats.rankdata(y), nw_lags=h - 1)  # same HAC when no row is dropped
    assert t.t == pytest.approx(o.t, rel=1e-9) and t.p == pytest.approx(o.p, rel=1e-6)
    assert t.t_naive == pytest.approx(stats.correlation(x[:n - h], y, "spearman").t, rel=1e-9)


def test_h1_note_and_nan_dropped_pairwise():
    sig, df = planted(2000)
    sig[[5, 50, 500]] = [np.nan, np.inf, -np.inf]
    t = S.ic(sig, df, lag=0)
    assert t.n == len(df) - 1 - 3 and any("3 signal value" in s for s in t.notes) and any("lag 0" in s for s in t.notes)


def test_decay_of_ar1_signal_declines():
    n = 30000
    x = ar1(n, 0.9, 11)
    rng = np.random.default_rng(12)
    df = frame(0.004 * x[:-1] + rng.normal(0, 0.01, n - 1))  # return after bar t depends on x[t]
    d = S.decay(x, df, lag=0)
    assert isinstance(d, pl.DataFrame) and d.columns == ["horizon", "ic", "t", "p", "n"] and d["horizon"].to_list() == [1, 2, 4, 8, 16, 32, 64]
    ics = d["ic"].to_numpy()
    pk = int(np.argmax(ics))  # the IC of a sum of returns first builds up, then must decay with the AR(1) memory of the signal
    assert ics[0] > 0.2 and ics[pk] >= ics[0] and ics[-1] < ics[pk] / 2 and ics[-1] < ics[-2] < ics[pk]
    assert d.half_life is not None and d.half_life > d["horizon"][pk] and any("half-life" in s for s in d.notes)
    assert d["n"].to_list() == [n - 1 - h + 1 - 0 for h in d["horizon"].to_list()]


def test_decay_half_life_none_and_skipped_horizons():
    sig, df = planted(200)
    d = S.decay(sig, df, horizons=(1, 2, 150, 190), lag=0)  # 190: only 10 usable rows -> skipped; 150: 50 rows kept
    assert d["horizon"].to_list() == [1, 2, 150] and any("skipped" in s for s in d.notes)
    flat = S.decay(np.arange(300.0), frame(np.full(299, 0.001)), horizons=(1, 2), lag=0)
    assert flat.half_life is None or flat.half_life in (1, 2)


# ---- quantiles ----
def test_quantile_buckets_and_planted_monotone():
    sig, df = planted(5000, seed=2)
    q = S.quantiles(sig, df, q=5, lag=0)
    t = q.table
    assert t.columns == ["bucket", "n", "mean_ret_bps", "std_bps", "hit_rate"] and t["bucket"].to_list() == [1, 2, 3, 4, 5]
    assert t["n"].sum() == q.n == 4999 and t["n"].max() - t["n"].min() <= 1
    m = t["mean_ret_bps"].to_numpy()
    assert np.all(np.diff(m) > 0) and q.monotonic and q.monotonic_rho == pytest.approx(1.0)
    assert q.spread_bps == pytest.approx(m[-1] - m[0]) and q.spread_bps > 100 and q.spread_t > 10
    assert any("FULL-sample" in s and "NOT a tradable" in s for s in q.notes)
    assert t["hit_rate"].to_list()[0] < 0.5 < t["hit_rate"].to_list()[-1]


def test_quantile_falling_pattern_not_monotonic_flag():
    sig, df = planted(3000, seed=4)
    q = S.quantiles(-sig, df, lag=0)
    assert q.spread_bps < 0 and q.monotonic is False and q.monotonic_rho <= -0.8 and any("falling" in s for s in q.notes)


def test_quantile_ties_reduce_q():
    rng = np.random.default_rng(8)
    df = frame(rng.normal(0, 0.01, 999))
    q = S.quantiles(rng.integers(0, 3, 1000).astype(float), df, q=5)
    assert q.q == 3 and q.q_requested == 5 and len(q.table) == 3 and any("q reduced" in s for s in q.notes)
    with pytest.raises(ValueError, match="constant"):
        S.quantiles(np.ones(1000), df)


def test_quantile_spread_hac_lag_for_horizon():
    sig, df = planted(4000, seed=9)
    q = S.quantiles(sig, df, horizon=8, lag=0)
    assert q.nw_lags == 7 and abs(q.spread_t) < abs(q.spread_t_naive) * 1.5 and any("HAC" in s for s in q.notes)


def test_lookback_buckets_are_causal():
    rng = np.random.default_rng(10)
    df = pl.DataFrame({"ts": np.arange(600, dtype="int64"), "open": 100 + rng.normal(size=600), "high": 101 + rng.normal(size=600),
                       "low": 99 + rng.normal(size=600), "close": 100 + np.cumsum(rng.normal(size=600)) * 0.1, "volume": rng.uniform(1, 2, 600)})

    def causal(d):  # bucket index of the signal = close, ranked on the previous 50 bars only
        return np.floor(S._causal_pct(d["close"].to_numpy(), 50, 25) * 5)

    def full(d):  # full-sample ranks: look-ahead
        x = d["close"].to_numpy()
        return np.floor((S._rank(x) - 0.5) / len(x) * 5)

    assert qb.check_lookahead(causal, df).ok
    assert not qb.check_lookahead(full, df).ok
    sig, d2 = planted(3000, seed=11)
    q = S.quantiles(sig, d2, lag=0, lookback=100)
    assert q.lookback == 100 and q.monotonic and q.n < 2999 and any("causal" in s for s in q.notes)
    with pytest.raises(ValueError, match="lookback"):
        S.quantiles(sig, d2, q=5, lookback=9)


def test_causal_pct_hand_values():
    p = S._causal_pct(np.array([1.0, 2.0, 3.0, 2.0, np.nan, 5.0]), 3, 2)
    assert np.isnan(p[:2]).all() and p[2] == 1.0 and p[3] == pytest.approx(0.5 * 1 / 3 + 1 / 3) and np.isnan(p[4])
    assert p[5] == 1.0


# ---- turnover ----
def test_turnover_constant_vs_alternating():
    n = 400
    df = frame(np.full(n - 1, 0.001))
    c = S.turnover(np.ones(n), df, lag=0)
    assert c.autocorr1 == 1.0 and c.half_life == math.inf and c.flips_per_1000 == 0 and c.unit_turnover == 0 and c.mean_abs_rank_change == 0
    assert c.breakeven_bps == math.inf and c.edge_bps == pytest.approx(10.0) and any("never changes sign" in s for s in c.notes)
    a = S.turnover(np.where(np.arange(n) % 2 == 0, 1.0, -1.0), None)
    assert a.autocorr1 == pytest.approx(-1.0) and a.half_life == 0.0 and a.flips_per_1000 == pytest.approx(1000.0)
    assert a.unit_turnover == pytest.approx(2.0) and a.mean_abs_rank_change == pytest.approx(0.5) and "breakeven_bps" not in a


def test_breakeven_hand_example():
    s = np.repeat([1.0, -1.0], 4).tolist() * 5  # 40 bars, a reversal every 4 bars: 9 reversals in 39 transitions
    s = np.array(s)
    df = frame(0.001 * s[:-1])  # forward return of bar t (lag 0, h 1) = 0.001 * sign(s[t]) -> edge 10 bps per bar
    t = S.turnover(s, df, lag=0)
    assert t.edge_bps == pytest.approx(10.0) and t.unit_turnover == pytest.approx(18 / 39) and t.flips_per_1000 == pytest.approx(1000 * 9 / 39)
    assert t.breakeven_bps == pytest.approx(10.0 / (18 / 39)) and t.breakeven_bps == pytest.approx(21.6667, rel=1e-4)
    h2 = S.turnover(s, df, horizon=2, lag=0)  # the 2-bar edge is spread over its 2 bars
    assert h2.edge_bps == pytest.approx(np.mean(s[:-2] * ((1 + 0.001 * s[:-2]) * (1 + 0.001 * s[1:-1]) - 1)) / 2 * 1e4)


def test_turnover_ar1_persistence():
    x = ar1(20000, 0.95, 3)
    t = S.turnover(x, None)
    assert t.autocorr1 == pytest.approx(0.95, abs=0.02) and t.half_life == pytest.approx(math.log(0.5) / math.log(t.autocorr1))
    assert t.flips_per_1000 < 200 and t.mean_abs_rank_change < 0.1


# ---- report ----
def test_report_keys_text_and_no_show(monkeypatch):
    sig, df = planted(3000)
    seen = []
    for k in ("text", "table", "show"):
        monkeypatch.setattr(qb, k, lambda *a, **kw: seen.append(kw))
    r = S.report(sig, df, horizon=4, lag=0, show=False)
    assert set(r) == {"ic", "decay", "quantiles", "turnover", "text"} and not seen
    assert r["ic"].horizon == 4 and 4 in r["decay"]["horizon"].to_list() and r["quantiles"].q == 5 and "breakeven_bps" in r["turnover"]
    assert r["text"].endswith(S.CLOSING) and r["text"].startswith("IC ") and "HAC" in r["text"] and "break-even" in r["text"]
    low = r["text"].lower()
    assert "verdict" not in low and "significant" not in low
    S.report(sig, df, horizon=4, lag=0, lookback=200)
    assert len(seen) == 4 and all(k.get("tab") == "Signal" for k in seen)


# ---- validation / inputs ----
def test_validation_errors():
    sig, df = planted(500)
    bad = [(sig[:-1], df, {}, "500"), (["a"] * 500, df, {}, "numeric"), (pl.Series(["a"] * 500), df, {}, "numeric"), (np.full(500, np.nan), df, {}, "all NaN"),
           (sig, df, {"horizon": 0}, "horizon"), (sig, df, {"horizon": -1}, "horizon"), (sig, df, {"lag": -1}, "lag"), (sig, df, {"horizon": 1.5}, "integer"),
           (sig[:20], df.head(20), {}, "30"), (sig, df.drop("close"), {}, "close"), (sig, df, {"method": "kendall"}, "method"), (sig.reshape(-1, 1), df, {}, "one-dimensional"),
           (sig, df.reverse(), {}, "sorted")]
    for s, d, kw, msg in bad:
        with pytest.raises(ValueError, match=msg):
            S.ic(s, d, **kw)
    with pytest.raises(ValueError, match="q must"):
        S.quantiles(sig, df, q=1)
    with pytest.raises(ValueError, match="horizon"):
        S.decay(sig, df, horizons=(0, 2))
    with pytest.raises(ValueError, match="empty"):
        S.decay(sig, df, horizons=())
    with pytest.raises(ValueError, match="horizon"):
        S.report(sig, df, horizon=0, show=False)
    with pytest.raises(ValueError, match="30"):
        S.ic(sig, df, horizon=480)
    with pytest.raises(ValueError, match="needs df"):
        S.turnover(pl.col("close"), None)


def test_inputs_never_mutated_and_lazy_expr_list_forms():
    sig, df = planted(1000, seed=5)
    sig_s, df0, sig0 = pl.Series(sig), df.clone(), sig.copy()
    sig_l = list(sig)
    ref = S.ic(sig, df, lag=0)
    for form in (sig_s, sig_l, sig.astype("float32").astype("float64") * 0 + sig):
        assert S.ic(form, df, lag=0).ic == pytest.approx(ref.ic)
    assert S.ic(sig, df.lazy(), lag=0).ic == pytest.approx(ref.ic)
    S.report(sig, df, lag=0, lookback=100, show=False)
    S.turnover(sig, df)
    assert df.equals(df0) and np.array_equal(sig, sig0) and sig_s.equals(pl.Series(sig0)) and sig_l == list(sig0)
    e = S.ic(pl.col("close").pct_change().shift(-1).fill_null(0.0), df, lag=0)  # an Expr is evaluated on df
    assert e.ic > 0.99


# ---- registration / name clash ----
def test_registered_and_stdlib_signal_untouched():
    import signal as stdlib

    assert qb.signal is S and hasattr(stdlib, "SIGINT") and os.path.dirname(stdlib.__file__) != os.path.dirname(S.__file__)
    root = os.path.dirname(os.path.dirname(S.__file__))
    for sub in ("qb", "qubit"):
        for dp, _, fs in os.walk(os.path.join(root, sub)):
            for f in fs:
                if f.endswith(".py"):
                    with open(os.path.join(dp, f), encoding="utf-8") as fh:
                        src = fh.read()
                    assert "\nimport signal" not in "\n" + src or f == "signal.py", f"bare `import signal` in {f}"


# ---- timing ----
@pytest.mark.skipif(bool(os.environ.get("QB_NOJIT")), reason="QB_NOJIT: timing not meaningful")
def test_report_1m_rows_is_fast():
    import time

    rng = np.random.default_rng(0)
    n = 1_000_000
    df = pl.DataFrame({"ts": np.arange(n, dtype="int64"), "close": 100 * np.exp(np.cumsum(rng.normal(0, 0.001, n)))})
    t0 = time.perf_counter()
    r = S.report(rng.normal(size=n), df, horizon=4, show=False)
    assert time.perf_counter() - t0 < 30 and r["ic"].n > 999_000

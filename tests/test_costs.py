"""Q4a: qb.costs (range / impact slippage) and array `slippage_bps` in qb.backtest."""
import numpy as np
import polars as pl
import pytest

import qb


def _df(n=300, seed=1, quote=False):
    r = np.random.default_rng(seed)
    c = 100 * np.exp(np.cumsum(r.normal(0, 0.003, n)))
    o = np.r_[c[0], c[:-1]]
    h, lo = np.maximum(o, c) * (1 + r.uniform(0, 0.002, n)), np.minimum(o, c) * (1 - r.uniform(0, 0.002, n))
    d = pl.DataFrame({"ts": pl.datetime_range(pl.datetime(2024, 1, 1), pl.datetime(2024, 1, 1) + pl.duration(hours=n - 1), "1h", eager=True),
                      "open": o, "high": h, "low": lo, "close": c, "volume": r.uniform(50, 150, n)})
    return d.with_columns((pl.col("volume") * pl.col("close")).alias("quote_volume")) if quote else d


def _sig(n):
    return np.sign(np.sin(np.arange(n) / 7.0)) * (np.arange(n) % 5 != 0)


# ---- range_slippage ----
def test_range_slippage_values_floor_cap_and_purity():
    df = pl.DataFrame({"high": [101.0, 102.0, 100.0, None], "low": [99.0, 100.0, 100.0, 99.0], "close": [100.0, 50.0, 100.0, 100.0]})
    ref = df.clone()
    s = qb.costs.range_slippage(df)
    assert s.name == "slippage_bps" and len(s) == 4
    assert s.to_list() == pytest.approx([20.0, 40.0, 0.0, 0.0])  # 0.1 x 2/100 x 1e4 ; 0.1 x 2/50 x 1e4 ; flat bar ; null bar -> floor
    assert qb.costs.range_slippage(df, frac=0.1, floor_bps=5, cap_bps=30).to_list() == pytest.approx([20.0, 30.0, 5.0, 5.0])
    assert qb.costs.range_slippage(df.lazy(), frac=0.5).to_list()[0] == pytest.approx(100.0)  # LazyFrame is collected
    assert df.equals(ref)  # not mutated


def test_range_slippage_validation():
    df = _df(10)
    for kw in ({"frac": -1}, {"floor_bps": -1}, {"floor_bps": 5, "cap_bps": 1}, {"frac": float("nan")}):
        with pytest.raises(ValueError):
            qb.costs.range_slippage(df, **kw)
    with pytest.raises(ValueError, match="needs columns"):
        qb.costs.range_slippage(df.drop("high"))


# ---- impact_slippage ----
def test_impact_scales_with_sqrt_notional_and_follows_formula():
    df = _df(100, quote=True)
    a = qb.costs.impact_slippage(df, 1e3, cap_bps=1e9).to_numpy()
    b = qb.costs.impact_slippage(df, 4e3, cap_bps=1e9).to_numpy()
    assert (b[30:] == pytest.approx(2 * a[30:])) and (a[30:] > 0).all()
    k = 60  # sigma from returns up to bar k-1 only
    ret = np.diff(np.log(df["close"].to_numpy())) * 1e4  # ret[i] = return of bar i+1
    sigma = np.std(ret[k - 25:k - 1], ddof=1)  # returns of bars k-24..k-1 (ret[i] = return of bar i+1)
    assert a[k] == pytest.approx(0.1 * sigma * np.sqrt(1e3 / df["quote_volume"][k]))
    assert qb.costs.impact_slippage(df, 1e3, coef=0, cap_bps=1e9)[40] == 0.0


def test_impact_no_lookahead_truncation_and_bar_k_returns():
    df = _df(200)
    full = qb.costs.impact_slippage(df, 5e4).to_numpy()
    m = 120
    assert qb.costs.impact_slippage(df.head(m), 5e4).to_numpy() == pytest.approx(full[:m])  # truncation: head(m) equals full[:m]
    noisy = df.with_columns([pl.when(pl.int_range(pl.len()) >= m).then(pl.col(c) * 3.7).otherwise(pl.col(c)).alias(c) for c in ("open", "high", "low", "close", "volume")])
    assert qb.costs.impact_slippage(noisy, 5e4).to_numpy()[:m] == pytest.approx(full[:m])  # bars >= m changed: rows < m unchanged
    q, k = _df(200, quote=True), 100  # with a quote_volume column, changing bar k's close does not change slip[k] (sigma is shifted by one bar)
    q2 = q.with_columns(pl.when(pl.int_range(pl.len()) == k).then(pl.col("close") * 1.05).otherwise(pl.col("close")).alias("close"))
    assert qb.costs.impact_slippage(q2, 5e4).to_numpy()[k] == qb.costs.impact_slippage(q, 5e4).to_numpy()[k]


def test_impact_warmup_and_bad_volume_get_cap():
    df = _df(100, quote=True)
    df = df.with_columns(pl.when(pl.int_range(pl.len()) == 50).then(0.0).when(pl.int_range(pl.len()) == 60).then(None).otherwise(pl.col("quote_volume")).alias("quote_volume"))
    s = qb.costs.impact_slippage(df, 1e3, window=10, cap_bps=77.0).to_numpy()
    assert (s[:11] == 77.0).all() and s[11] < 77.0  # returns start at row 1, sigma needs 10 of them, then the one-bar shift
    assert s[50] == 77.0 and s[60] == 77.0 and s[51] < 77.0
    assert (s >= 0).all() and (s <= 77.0).all()
    v = qb.costs.impact_slippage(df.drop("quote_volume"), 1e3, window=10)  # volume x close
    assert len(v) == 100 and v[11] < 100.0
    w = qb.costs.impact_slippage(df.with_columns(pl.col("volume").alias("qv")).drop("quote_volume"), 1e3, window=10, volume_col="qv")  # explicit quote-volume column
    assert len(w) == 100
    f = qb.costs.impact_slippage(df, 1e3, window=10, floor_bps=3.0, cap_bps=50.0).to_numpy()
    assert f.min() >= 3.0 and f.max() <= 50.0


def test_impact_validation():
    df = _df(50)
    for kw in ({"notional": 0}, {"notional": -5}, {"notional": 1e3, "window": 1}, {"notional": 1e3, "window": 2.5}, {"notional": 1e3, "coef": -0.1}, {"notional": 1e3, "floor_bps": 10, "cap_bps": 5}):
        with pytest.raises(ValueError):
            qb.costs.impact_slippage(df, **kw)
    with pytest.raises(ValueError, match="needs"):
        qb.costs.impact_slippage(df.drop("volume"), 1e3)
    with pytest.raises(ValueError, match="needs columns"):
        qb.costs.impact_slippage(df, 1e3, volume_col="nope")


def test_describe():
    d = qb.costs.describe(pl.Series([1.0, 2.0, 3.0, 4.0, 100.0]))
    assert d["mean"] == pytest.approx(22.0) and d["median"] == 3.0 and d["max"] == 100.0 and d["p95"] == pytest.approx(80.8)
    assert set(qb.costs.describe([1, 2])) == {"mean", "median", "p95", "max"}
    assert qb.costs.range_slippage(_df(30)).describe().height > 0  # polars Series.describe works for display


# ---- array slippage in qb.backtest ----
def _same(a, b):
    assert a.returns["ret"].to_list() == b.returns["ret"].to_list() and a.equity["equity"].to_list() == b.equity["equity"].to_list()
    assert a.costs == b.costs and a.trades.equals(b.trades)


@pytest.mark.parametrize("kw", [dict(price="open"), dict(price="close", sizing="fixed", leverage=2.0)])
def test_scalar_and_constant_array_are_bit_identical(kw):
    df, n = _df(), 300
    sig = _sig(n)
    s = qb.backtest(df, position=sig, slippage_bps=2.5, **kw)
    for arr in (np.full(n, 2.5), pl.Series([2.5] * n), [2.5] * n, pl.col("close") * 0 + 2.5):
        a = qb.backtest(df, position=sig, slippage_bps=arr, **kw)
        _same(s, a)
        assert any(x.startswith("per-bar slippage: mean 2.50 bps, p95 2.50 bps, max 2.50 bps") for x in a.notes)
    assert not any("per-bar slippage" in x for x in s.notes)  # scalar path: no note
    assert qb.backtest(df, position=sig, slippage_bps=np.full(n, 2.5), **kw).params["slippage_per_bar"] is True and s.params["slippage_bps"] == 2.5


def test_array_cost_equals_manual_sum_on_10_bars():
    n = 10
    df = _df(n)
    pos = np.array([0, 1, 1, 0, 0, -1, -1, 0, 0, 0], float)
    x = np.r_[0.0, pos[:-1]]  # delay=1: held after executing at bar k
    slip = np.array([1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0])
    bt = qb.backtest(df, position=pos, fee_bps=4, slippage_bps=slip, delay=1)
    manual = sum((4 + slip[k]) / 1e4 * abs(x[k] - (x[k - 1] if k else 0.0)) for k in range(n))  # executions at bars 2 (+1), 4 (-1), 6 (-1), 8 (+1)
    assert [k for k in range(n) if x[k] != (x[k - 1] if k else 0)] == [2, 4, 6, 8]
    assert bt.costs["costs"] == pytest.approx(manual, rel=1e-12) and manual == pytest.approx((7 + 9 + 11 + 13) / 1e4)
    assert bt.trades["fee"].sum() == pytest.approx(manual, rel=1e-12)
    assert any("per-bar slippage: mean 5.50 bps, p95 9.55 bps, max 10.00 bps" in x for x in bt.notes)


def test_array_slippage_errors():
    df = _df(50)
    sig = _sig(50)
    bad = {"length": np.ones(49), "NaN": np.r_[np.nan, np.ones(49)], "null": pl.Series([None] + [1.0] * 49), "negative": np.r_[-0.5, np.ones(49)], "inf": np.r_[np.inf, np.ones(49)]}
    for name, v in bad.items():
        with pytest.raises(ValueError, match="slippage_bps"):
            qb.backtest(df, position=sig, slippage_bps=v)
    with pytest.raises(ValueError, match="slippage_bps"):
        qb.backtest(df, position=sig, slippage_bps="1")
    with pytest.raises(ValueError, match="slippage_bps"):
        qb.backtest(df, position=sig, slippage_bps=pl.col("close") * 0 - 1)


def test_bigger_slippage_never_increases_return_and_costs_models_plug_in():
    df, sig = _df(), _sig(300)
    eq = [qb.backtest(df, position=sig, price="open", slippage_bps=s).equity["equity"][-1] for s in (0, 1, 5, 20)]
    assert all(a >= b for a, b in zip(eq, eq[1:])) and eq[0] > eq[-1]
    lo, hi = qb.costs.range_slippage(df, 0.1), qb.costs.range_slippage(df, 0.5)
    assert qb.backtest(df, position=sig, price="open", slippage_bps=hi).equity["equity"][-1] < qb.backtest(df, position=sig, price="open", slippage_bps=lo).equity["equity"][-1]
    bt = qb.backtest(df, position=sig, price="open", slippage_bps=qb.costs.impact_slippage(df, 50_000))
    assert any("per-bar slippage" in x for x in bt.notes)

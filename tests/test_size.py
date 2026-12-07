"""Q5: qb.size sizing helpers (vol_target, fixed_fractional, kelly_fraction)."""
import numpy as np
import polars as pl
import pytest

import qb

PPY = 365 * 24  # hourly bars


def _frame(rets, start="2024-01-01"):
    close = 100.0 * np.cumprod(1.0 + np.asarray(rets, dtype=float))
    ts = pl.datetime_range(pl.datetime(2024, 1, 1), pl.datetime(2024, 1, 1) + pl.duration(hours=len(close) - 1), "1h", eager=True)
    return pl.DataFrame({"ts": ts, "open": close, "high": close, "low": close, "close": close, "volume": np.ones(len(close))})


def _alt(n, r):
    return np.where(np.arange(n) % 2 == 0, r, -r)  # +r, -r, ... : constant rolling std over an even window


def test_constant_vol_gives_constant_scale_and_warmup_zero():
    df = _frame(_alt(200, 0.001))
    s = qb.size.vol_target(df, np.ones(200), target_vol=0.2, window=10, max_leverage=3.0, periods_per_year=PPY)
    sc, pos = s.scale.to_numpy(), s.position.to_numpy()
    assert len(pos) == 200 and s.leverage == 3.0
    k = s.n_warmup
    assert k >= 10 and np.all(pos[:k] == 0) and np.all(np.isnan(sc[:k]))
    assert np.allclose(sc[k + 2:], sc[k + 2], rtol=1e-6)  # past the first pct_change null the window is full of +-r
    assert np.all(np.abs(pos) <= 1) and pos[-1] > 0


def test_doubling_vol_halves_position():
    r = np.concatenate([_alt(100, 0.001), _alt(100, 0.002)])
    df = _frame(r)
    s = qb.size.vol_target(df, np.ones(200), target_vol=0.2, window=10, max_leverage=3.0, periods_per_year=PPY)
    pos = s.position.to_numpy()
    assert 0 < pos[-1] < 1 and 0 < pos[90] < 1  # no clipping, so the ratio is exact
    assert pos[-1] == pytest.approx(pos[90] / 2, rel=1e-6)


def test_position_clipped_and_sign_follows_signal():
    df = _frame(_alt(120, 0.0001))  # tiny vol -> huge scale -> capped
    sig = np.where(np.arange(120) % 2 == 0, 1.0, -1.0)
    s = qb.size.vol_target(df, sig, target_vol=0.2, window=10, max_leverage=3.0, periods_per_year=PPY)
    pos = s.position.to_numpy()
    assert pos.min() >= -1 and pos.max() <= 1 and s.capped_frac > 0.9
    assert np.all(np.sign(pos[20:]) == sig[20:])


def test_signal_forms_and_expr_agree_and_df_unchanged():
    df = _frame(_alt(60, 0.001))
    before = df.clone()
    sig = [1.0] * 60
    a = qb.size.vol_target(df, sig, window=10, periods_per_year=PPY).position
    b = qb.size.vol_target(df, np.array(sig), window=10, periods_per_year=PPY).position
    c = qb.size.vol_target(df, pl.Series(sig), window=10, periods_per_year=PPY).position
    d = qb.size.vol_target(df, pl.lit(1.0), window=10, periods_per_year=PPY).position
    e = qb.size.vol_target(df.lazy(), sig, window=10, periods_per_year=PPY).position
    for x in (b, c, d, e):
        assert a.equals(x)
    assert df.equals(before)


def test_ppy_inferred_from_ts_matches_explicit():
    df = _frame(_alt(80, 0.001))
    a = qb.size.vol_target(df, np.ones(80), window=10).position
    b = qb.size.vol_target(df, np.ones(80), window=10, periods_per_year=PPY).position
    assert np.allclose(a.to_numpy(), b.to_numpy(), rtol=1e-9)


def _sig_fn(d):
    c = d["close"]
    return pl.Series(np.where((c > c.rolling_mean(20)).fill_null(False).to_numpy(), 1.0, -1.0))


def test_no_lookahead():
    df = qb.data.synthetic(n=1500, seed=3, freq="1h")
    r = qb.check_lookahead(lambda d: qb.size.vol_target(d, _sig_fn(d), window=48).position, df)
    assert r.ok, r.message


def test_backtest_realised_vol_close_to_target():
    """Long synthetic GBM, constant signal, no costs: the realised annualised vol of the backtest returns must be near target_vol.
    Tolerance 15% relative: rolling-window vol is a noisy estimate (window 96 -> ~7% error per bar, partly averaged out), the position
    is clipped at +-1 only if vol < target/max_leverage (not the case here), and open-to-open fills differ slightly from close-to-close vol."""
    df = qb.data.synthetic(n=20000, seed=1, freq="1h")
    s = qb.size.vol_target(df, np.ones(df.height), target_vol=0.2, max_leverage=3.0)
    bt = qb.backtest(df, position=s.position, leverage=s.leverage, price="open", fee_bps=0, slippage_bps=0)
    r = bt.returns
    r = (r["ret"] if isinstance(r, pl.DataFrame) else r).to_numpy().astype(float)
    r = r[s.n_warmup + 5:]
    vol = np.std(r[np.isfinite(r)], ddof=1) * np.sqrt(PPY)
    assert vol == pytest.approx(0.2, rel=0.15)


def test_fixed_fractional_hand_values():
    s = qb.size.fixed_fractional([1, -1, 0, 1], stop_pct=0.02, risk_pct=0.01, max_leverage=3.0)
    # 0.01 / 0.02 = 0.5 exposure -> 0.5 / 3 of equity at leverage 3
    assert s.position.to_list() == pytest.approx([0.5 / 3, -0.5 / 3, 0.0, 0.5 / 3])
    assert s.leverage == 3.0 and s.exposure.to_list() == pytest.approx([0.5, 0.5, 0.0, 0.5])
    assert s.capped_frac == 0.0
    t = qb.size.fixed_fractional([1, -1], stop_pct=0.001, risk_pct=0.01, max_leverage=3.0)  # 10 / 3 > 1 -> capped at 1
    assert t.position.to_list() == [1.0, -1.0] and t.capped_frac == 1.0
    u = qb.size.fixed_fractional(pl.Series([1, 1, -1]), stop_pct=pl.Series([0.01, 0.02, 0.04]), risk_pct=0.01, max_leverage=1.0)
    assert u.position.to_list() == pytest.approx([1.0, 0.5, -0.25])


def test_kelly_known_values():
    r = np.array([0.01 + 0.2, 0.01 - 0.2] * 50)  # mean 0.01, sample var 0.04 * 100/99
    v = r.var(ddof=1)
    assert qb.size.kelly_fraction(r, cap=10, shrink=1.0) == pytest.approx(0.01 / v)
    assert qb.size.kelly_fraction(r, cap=10, shrink=1.0) == pytest.approx(0.25, rel=0.02)
    assert qb.size.kelly_fraction(r, cap=10, shrink=0.5) == pytest.approx(0.125, rel=0.02)
    assert qb.size.kelly_fraction(r, cap=0.1, shrink=1.0) == 0.1  # cap binds
    assert qb.size.kelly_fraction(-r, cap=10, shrink=1.0) == 0.0  # negative mean
    assert qb.size.kelly_fraction(pl.Series(r)) == qb.size.kelly_fraction(list(r))


def test_wrong_inputs_raise():
    df = _frame(_alt(50, 0.001))
    for kw in ({"target_vol": 0}, {"target_vol": -1}, {"max_leverage": 0}, {"window": 1}, {"window": 2.5}, {"floor_vol": 0}, {"periods_per_year": -5}):
        with pytest.raises(ValueError):
            qb.size.vol_target(df, np.ones(50), **kw)
    with pytest.raises(ValueError, match="50"):
        qb.size.vol_target(df, np.ones(49))
    with pytest.raises(ValueError, match="close"):
        qb.size.vol_target(df.drop("close"), np.ones(50))
    with pytest.raises(ValueError):
        qb.size.vol_target(df, ["a"] * 50)
    with pytest.raises(ValueError):
        qb.size.fixed_fractional([1, 1], stop_pct=0.0)
    with pytest.raises(ValueError):
        qb.size.fixed_fractional([1, 1], stop_pct=[0.01, -0.01])
    with pytest.raises(ValueError):
        qb.size.fixed_fractional([1, 1, 1], stop_pct=[0.01, 0.02])
    with pytest.raises(ValueError):
        qb.size.fixed_fractional([1, 1], stop_pct=0.02, risk_pct=0)
    with pytest.raises(ValueError):
        qb.size.fixed_fractional(pl.col("close"), stop_pct=0.02)
    for bad in ({"cap": 0}, {"shrink": 0}, {"shrink": 1.5}):
        with pytest.raises(ValueError):
            qb.size.kelly_fraction([0.01, -0.02, 0.03], **bad)
    with pytest.raises(ValueError):
        qb.size.kelly_fraction([0.01])
    with pytest.raises(ValueError):
        qb.size.kelly_fraction(["a", "b"])

"""Step Q1a: qb.check_lookahead flags signals that use future bars (truncation + future-noise probes) and passes clean ones. No network."""
from datetime import datetime, timedelta

import numpy as np
import polars as pl
import pytest

import qb
from qb import ta
from qb.lookahead import _arrays, check_lookahead


def bars(n=600, seed=1):
    r = np.random.default_rng(seed)
    c = 100 * np.exp(np.cumsum(r.normal(0, 0.01, n)))
    o = np.r_[c[0], c[:-1]]
    h, l = np.maximum(o, c) * (1 + r.uniform(0, 0.005, n)), np.minimum(o, c) * (1 - r.uniform(0, 0.005, n))
    ts = pl.datetime_range(datetime(2024, 1, 1), datetime(2024, 1, 1) + timedelta(hours=n - 1), "1h", time_zone="UTC", eager=True)
    return pl.DataFrame({"ts": ts, "open": o, "high": h, "low": l, "close": c, "volume": r.uniform(10, 100, n)})


DF = bars()


def sma_cross_k(o, h, l, c, v, ts, n):  # clean kernel: rolling mean of the last n closes (plain Python = QB_NOJIT path)
    out = np.full(len(c), np.nan)
    s = 0.0
    for i in range(len(c)):
        s += c[i]
        if i >= n:
            s -= c[i - n]
        if i >= n - 1:
            out[i] = c[i] - s / n
    return out


def peek_k(o, h, l, c, v, ts):  # leaking kernel: next bar's return, last bar padded with 0
    out = np.zeros(len(c))
    for i in range(len(c) - 1):
        out[i] = c[i + 1] / c[i] - 1
    return out


@pytest.mark.parametrize("fn", [ta.sma("close", 20), ta.rsi("close", 14), [ta.ema(), ta.atr()], lambda d: d.with_columns(*ta.macd())["macd_hist"],
                                lambda d: (d["close"] > d["close"].rolling_mean(30)).to_list(), lambda d: d["close"].pct_change().fill_null(0).to_numpy()])
def test_clean_signals_pass(fn):
    r = qb.check_lookahead(fn, DF, cuts=8)
    assert r.ok and r.n_bad == 0 and r.first_bad_row is None and r.max_abs_diff == 0 and r.n_cuts >= 3 and "no look-ahead" in r.message


def test_shift_minus_one_fails():
    r = check_lookahead(pl.col("close").shift(-1), DF)
    assert not r.ok and r.n_bad == r.n_cuts and r.first_bad_row is not None and r.first_bad_ts is not None and "uses future data" in r.message and "shift(-k)" in r.message
    r0 = check_lookahead(pl.col("close").shift(-1).fill_null(0.0), DF, cuts=4)  # padded: still caught
    assert not r0.ok and r0.first_bad_row == r.first_bad_row
    p = check_lookahead(lambda d: (d["close"].shift(-1) > d["close"]).fill_null(False), DF, cuts=4)  # bool padded with False: noise probe
    assert not p.ok


def test_whole_sample_zscore_and_centered_window_fail():
    z = check_lookahead((pl.col("close") - pl.col("close").mean()) / pl.col("close").std(), DF)
    assert not z.ok and z.first_bad_row == 0 and z.n_bad == z.n_cuts and np.isfinite(z.max_abs_diff) and z.max_abs_diff > 0
    c = check_lookahead(pl.col("close").rolling_mean(21, center=True), DF)
    assert not c.ok and c.first_bad_row is not None and c.first_bad_row >= 10  # first 10 rows are null either way
    b = check_lookahead(pl.when(pl.int_range(pl.len()) % 50 == 0).then(pl.col("close")).backward_fill(), DF, cuts=6)
    assert not b.ok


def test_kernels_plain_and_jit():
    assert check_lookahead(sma_cross_k, DF, params=(20,), cuts=6).ok
    bad = check_lookahead(peek_k, DF, cuts=6)
    assert not bad.ok and bad.first_bad_row is not None and "row" in bad.message
    hours = lambda o, h, l, c, v, ts: np.r_[np.nan, np.diff(ts) / 3_600_000.0]  # kernel contract: ts = int64 epoch ms
    assert check_lookahead(hours, DF, cuts=3).ok and np.nanmax(hours(*_arrays(DF))) == 1.0
    k_ok, k_bad = qb.kernel(sma_cross_k), qb.kernel(peek_k)  # real numba dispatcher when installed: called through .py_func
    assert check_lookahead(k_ok, DF, params=(20,), cuts=4).ok and not check_lookahead(k_bad, DF, cuts=4).ok


def test_df_unchanged_lazyframe_and_symbols():
    before = DF.clone()
    check_lookahead(pl.col("close").shift(-1), DF, cuts=4)
    check_lookahead(lambda d: d["close"].rolling_mean(5), DF, cuts=4)
    assert DF.equals(before)
    assert check_lookahead(ta.sma(), DF.lazy(), cuts=4).ok and not check_lookahead(pl.col("close").shift(-1), DF.lazy(), cuts=4).ok
    two = pl.concat([DF.with_columns(sym=pl.lit("A")), bars(seed=2).with_columns(sym=pl.lit("B"))]).sort("ts", "sym")
    assert check_lookahead(ta.rsi().over("sym"), two, symbol_col="sym", cuts=5).ok
    assert not check_lookahead(pl.col("close").shift(-1).over("sym"), two, symbol_col="sym", cuts=5).ok


def test_deterministic_and_cuts():
    a, b = check_lookahead(pl.col("close").shift(-2), DF, seed=3), check_lookahead(pl.col("close").shift(-2), DF, seed=3)
    assert a == b and a.n_cuts == 12
    assert check_lookahead(ta.sma(), DF, cuts=2, warmup=100).n_cuts == 2


def test_errors():
    with pytest.raises(ValueError, match="values for 600 rows"):
        check_lookahead(lambda d: d["close"].head(10), DF)
    with pytest.raises(ValueError, match="values for"):
        check_lookahead(pl.col("close").mean(), DF)
    with pytest.raises(TypeError, match="not numeric"):
        check_lookahead(lambda d: d["ts"].dt.to_string("%Y"), DF)
    with pytest.raises(ValueError, match="no 'ts' column"):
        check_lookahead(ta.sma(), DF.drop("ts"))
    with pytest.raises(TypeError, match="fn must be"):
        check_lookahead(42, DF)

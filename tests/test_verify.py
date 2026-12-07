"""qb.verify (Phase 6b): hand-computed PSR/DSR/MinTRL, E[max] vs Monte Carlo, PBO on noise vs planted edge, random-test p uniform under
the null, BH-FDR textbook example, reproducible bootstrap, walk-forward bookkeeping, neighbourhood plateau vs spike, monotone cost stress,
SPA, clusters, adapters, views, and the null test itself (random walk -> FAIL, planted edge -> PASS). Runs in pure-Python mode too (QB_NOJIT=1)."""
import json
import math
import sys

import numpy as np
import pytest
from bars import make

pl = pytest.importorskip("polars")
import qb  # noqa: E402
from qb import jit  # noqa: E402
from qb import verify as V  # noqa: E402

rng = np.random.default_rng


def test_psr_dsr_mintrl_hand_computed():
    # SR = 0.1 per period, n = 101, normal: den = 1 + (3-1)/4 * 0.01 = 1.005, z = 0.1 * 10 / sqrt(1.005) = 0.997509
    p = V.psr(sr=0.1, n=101, skew=0.0, kurt=3.0)
    assert p.z == pytest.approx(0.997509, abs=1e-6) and p.psr == pytest.approx(0.840741, abs=1e-5)
    # skew -1, kurt 6: den = 1 + 0.1 + 5/4 * 0.01 = 1.1125 -> z = 1 / sqrt(1.1125) = 0.948091
    assert V.psr(sr=0.1, n=101, skew=-1.0, kurt=6.0).z == pytest.approx(0.948091, abs=1e-6)
    # benchmark 0.05/period given annualised (x sqrt(365)): z = 0.05 * 10 / sqrt(1.005)
    assert V.psr(sr=0.1, n=101, sr_bench=0.05 * math.sqrt(365)).z == pytest.approx(0.498755, abs=1e-6)
    # MinTRL = 1 + 1.005 * (1.644854 / 0.1)^2 = 272.906
    assert V.min_trl(sr=0.1) == pytest.approx(1 + 1.005 * (1.6448536 / 0.1) ** 2, rel=1e-6) and V.min_trl(sr=-0.1) == math.inf
    # E[max] with N = 100, V = 1: 0.42278 * 2.326348 + 0.57722 * Phi^-1(1 - 1/(100 e)) = 2.5304
    assert V.expected_max_sharpe(100, 1.0) == pytest.approx(0.4227843 * 2.3263479 + 0.5772157 * 2.6798, rel=1e-3)
    assert V.expected_max_sharpe(1, 1.0) == 0.0
    r = rng(3).normal(0.001, 0.01, 1000)
    d1, p0 = V.dsr(r, 1, var_sr=0.01), V.psr(r)
    assert d1.dsr == pytest.approx(p0.psr) and d1.sr0_ann == 0
    d = V.dsr(r, 1000, var_sr=0.001)  # deflation: more trials -> higher SR0 -> lower DSR, DSR = PSR(SR0)
    assert d.dsr < p0.psr and d.dsr == pytest.approx(V.psr(r, d.sr0_ann).psr)


def test_expected_max_matches_monte_carlo():
    for n in (10, 100, 1000):
        mc = rng(n).standard_normal((4000, n)).max(1).mean()
        assert V.expected_max_sharpe(n, 1.0) == pytest.approx(mc, rel=0.04), n


def test_pbo_noise_about_half_and_planted_edge_near_zero():
    R = rng(1).normal(0, 0.01, (40, 960))
    vals = [V.pbo(rng(s).normal(0, 0.01, (40, 960)), S=8).pbo for s in range(6)]
    assert 0.3 < np.mean(vals) < 0.7
    R[7] += 0.004  # one variant with a real drift: always IS-best, top OOS
    t = V.pbo(R, S=8)
    assert t.pbo < 0.05 and t.p_oos_loss < 0.05 and t.n_splits == math.comb(8, 4)
    assert V.pbo(R, S=16, n_comb=200).n_splits == 200


def test_random_test_p_is_uniform_on_a_null_strategy():
    ps = []
    for s in range(30):
        r = rng(100 + s)
        g = r.normal(0, 0.01, 300)
        x = np.zeros(300)
        for a in r.choice(280, 6, replace=False):
            x[a:a + 8] = r.choice([-1.0, 1.0])
        out = V.random_tests(g, x, 0.0, n=99, seed=s, ppy=8760)
        ps.append(out["timing"].p)
    ps = np.array(ps)
    assert 0.35 < ps.mean() < 0.65 and (ps <= 0.1).mean() < 0.3


def test_random_tests_detect_a_timing_edge_and_reconstruct_trades():
    g = rng(5).normal(0, 0.01, 2000)
    x = np.zeros(2000)
    st = np.arange(10, 1900, 40)
    for a in st:
        x[a:a + 5] = 1.0
        g[a + 1:a + 6] = np.abs(g[a + 1:a + 6])  # the strategy is long exactly when returns are positive
    s, ln, sz = V.trades_of(x)
    assert (s == st).all() and (ln == 5).all() and (sz == 1).all()
    out = V.random_tests(g, x, 5e-4, n=300, seed=1)
    assert out["timing"].p < 0.01 and out["coin"].p < 0.01 and out["timing"].n_trades == len(st)


def test_rand_kernel_jit_equals_python():
    if not jit.HAVE:
        pytest.skip("numba not active: JIT == Python equivalence not testable here")
    g, out1, out2 = rng(2).normal(0, 0.01, 500), np.zeros((3, 2)), np.zeros((3, 2))
    st, ln, sg = np.array([[0, 50], [10, 300], [400, 450]]), np.full((3, 2), 20), np.array([[1.0, -1.0], [0.5, 1.0], [-1.0, -1.0]])
    V._rand_kernel(g, st, ln, sg, 1e-4, 8760.0, out1)
    V._rand_kernel.py_func(g, st, ln, sg, 1e-4, 8760.0, out2)
    assert np.allclose(out1, out2)


def test_sign_flip_and_bh_fdr_textbook():
    assert V.sign_flip(rng(1).normal(0.003, 0.01, 500), 500).p < 0.01 and V.sign_flip(rng(2).normal(0, 0.01, 500), 500).p > 0.05
    p = [0.0001, 0.0004, 0.0019, 0.0095, 0.0201, 0.0278, 0.0298, 0.0344, 0.0459, 0.3240, 0.4262, 0.5719, 0.6528, 0.7590, 1.0]  # Benjamini & Hochberg 1995
    assert (qb.stats.bh_fdr(p) <= 0.05).sum() == 4
    f = V.fdr(np.r_[np.full(5, 3.0), np.zeros(95)], 1000, target=0, alpha=0.1)  # Sharpe 3 over 1000 days: t = 3/sqrt(365)*sqrt(1000) = 4.97
    assert f.survivors == 5 and f.q_target < 1e-4 and f.p_target == pytest.approx(0.5 * math.erfc(3 / math.sqrt(365) * math.sqrt(1000) / math.sqrt(2)))


def test_monte_carlo_reproducible_and_sane():
    d = rng(4).normal(0.0005, 0.01, 400)
    a, b, c = V.monte_carlo(d, rng(1).normal(0.01, 0.03, 50), n=300, seed=7), V.monte_carlo(d, rng(1).normal(0.01, 0.03, 50), n=300, seed=7), V.monte_carlo(d, None, n=300, seed=8)
    assert np.array_equal(a.finals, b.finals) and np.array_equal(a.trade_mdds, b.trade_mdds) and not np.array_equal(a.finals, c.finals)
    assert a.cone.shape == (5, 400) and (np.diff(a.cone, axis=0) >= 0).all() and a.sharpe_lo < a.sharpe < a.sharpe_hi and a.block == 7
    assert (a.mdds <= 0).all() and a.final_p5 <= a.final_p50 <= a.final_p95


def test_walk_forward_bookkeeping_and_purged_kfold():
    R = rng(6).normal(0, 0.01, (20, 1000))
    R[3, :500] += 0.004  # variant 3 is best early, variant 11 late
    R[11, 500:] += 0.004
    w = V.walk_forward(R, is_days=200, oos_days=100)
    assert len(w.stitched) == 800 and w.table.height == 8 and w.oos_days == 800
    assert w.table["variant"].to_list()[:3] == [3, 3, 3] and w.table["variant"][-1] == 11
    a = V.walk_forward(R, 200, 100, anchored=True)
    assert (a.table["is_start"] == 0).all() and len(a.stitched) == 800
    assert V.purged_kfold(R, k=5, embargo=5).oos_sharpe > 1


def test_neighbourhood_plateau_vs_spike():
    P = np.array([(a, b) for a in range(10) for b in range(10)], float)
    plateau = 1.0 - 0.01 * ((P[:, 0] - 5) ** 2 + (P[:, 1] - 5) ** 2)
    spike = np.where((P[:, 0] == 5) & (P[:, 1] == 5), 2.0, rng(1).normal(0, 0.1, 100))
    t = 55
    a, b = V.neighbourhood(P, plateau, t), V.neighbourhood(P, spike, t)
    assert a.method == "grid" and a.n == 8 and a.plateau > 0.95 and b.plateau < 0.1
    assert V.neighbourhood(rng(2).random((50, 3)), rng(3).random(50), 0, knn=6).n == 6


def test_spa_clusters_regimes_subperiods():
    R = rng(7).normal(0, 0.01, (30, 600))
    assert V.spa(R, n=200).p_spa > 0.1
    R[4] += 0.003
    s = V.spa(R, n=200)
    assert s.p_spa < 0.05 and s.p_rc < 0.05
    base = rng(8).normal(0, 0.01, (3, 600))
    c = V.clusters(np.repeat(base, 5, axis=0) + rng(9).normal(0, 1e-4, (15, 600)))
    assert c.n_clusters == 3 and 2.5 < c.n_eff < 3.5
    dates = np.datetime64("2021-01-01") + np.arange(730)
    sp = V.subperiods(np.r_[np.full(365, 0.001), np.full(365, -0.001)], dates)
    assert sp.n_years == 2 and sp.years_positive == 0.5 and sp.worst_year == pytest.approx(0.999 ** 365 - 1)
    rg = V.regimes(rng(1).normal(0, 0.01, 600), rng(2).normal(0, 0.02, 600))
    assert rg.table.height == 4 and set(rg.table["regime"]) == {"high", "low", "trend", "range"}


def test_verdict_rules():
    good = {"dsr": 0.99, "p_oos_loss": 0.01, "wfa_sharpe": 1.2, "pbo": 0.7, "n_trades": 300, "_n_trials": 500}
    v, why, rows = V.edge_verdict(good)
    assert v == "PASS" and why[0].startswith("Consistent with an edge") and "Not a guarantee" in why[0]
    assert any("plateau" in m for *_, m in rows)  # high PBO with rare OOS losses is downgraded to WARN, explained
    assert V.edge_verdict({**good, "dsr": 0.5})[0] == "FAIL" and V.edge_verdict({**good, "p_oos_loss": 0.6})[0] == "FAIL"
    assert V.edge_verdict({**good, "plateau": 0.0})[0] == "WARN"
    assert V.edge_verdict(good, thresholds={"dsr": (0.999, 0.995)})[0] == "FAIL"
    single = V.edge_verdict({"psr": 0.99, "p_timing": 0.001}, sweep=False)
    assert single[0] == "WARN" and "need a sweep" in single[1][1]
    assert 3 <= len(V.edge_verdict({**good, "dsr": 0.1, "pbo": 0.9, "p_oos_loss": 0.9, "wfa_sharpe": -1, "plateau": 0, "q_fdr": 0.9})[1]) <= 6


@pytest.fixture(scope="module")
def runs():
    noise = V.null_test(60, data=V.synthetic(2500, 1, 0.0, step_ms=14_400_000, regime=150), seed=1, keep=40, n_random=200, n_mc=200, verbose=False)
    edge = V.null_test(60, data=V.synthetic(2500, 1, 0.25, step_ms=14_400_000, regime=150), seed=1, keep=40, n_random=200, n_mc=200, verbose=False)
    return noise, edge


def test_null_test_fails_on_noise_and_passes_planted_edge(runs):
    (vn, pn), (ve, pe) = runs
    assert vn.verdict == "FAIL" and ve.verdict == "PASS", (vn.reasons, ve.reasons)
    assert pn.meta["n_trials"] == 60 and pn.R.shape == (60, pn.R.shape[1]) and vn.tests["dsr"].n_trials == 60
    assert vn.tests["dsr"].dsr < 0.8 < 0.99 < ve.tests["dsr"].dsr and ve.tests["walk_forward"].oos_sharpe > 0.5
    c = ve.tests["cost_stress"].sharpe
    assert all(a > b for a, b in zip(c, c[1:])), c  # replay-based cost stress is monotone
    assert hasattr(ve, "heat") and ve.heat[2].shape == (len(ve.heat[1]), len(ve.heat[0]))


def test_views_render_and_gate(runs, tmp_path, monkeypatch):
    monkeypatch.setenv("QB_RUN_DIR", str(tmp_path))
    monkeypatch.setattr(sys.modules["qb.show"], "_n", iter(range(1, 10**6)))
    (vn, _), _ = runs
    shown = qb.show(vn, title="null")
    assert {"verdict", "dsr_gauge", "pbo_gauge", "random_timing", "coin_flip", "fan", "heatmap", "cost_stress", "wfa_table", "tier2"} <= set(shown)
    items = [json.loads(x) for x in (tmp_path / "items.jsonl").read_text("utf-8").splitlines()]
    assert {"Verdict", "Robustness", "Monte Carlo", "Walk-forward"} <= {i.get("tab") for i in items}
    df = make(2400, 4)
    bt = qb.backtest(df, position=np.repeat(rng(1).choice([-1.0, 0.0, 1.0], 2400 // 24 + 1), 24)[:2400], price="open")
    vb = qb.verify(bt, data=df, n_random=100, n_mc=100)
    assert vb.verdict in ("WARN", "FAIL") and not vb.sweep and "random_timing" in vb.tests and "cost_stress" in vb.tests
    shown = vb.show(prefix="bt:")
    assert "dsr_gauge" not in shown and "verdict" in shown
    assert "needs sweep" in (tmp_path / "items.jsonl").read_text("utf-8")


def test_store_adapter_and_selection(tmp_path):
    R = rng(3).normal(0, 0.01, (6, 400)).astype(np.float32)
    R[2] += 0.004
    np.save(tmp_path / "returns.npy", R)
    sh = V._sr(R) * math.sqrt(365)
    pl.DataFrame({"id": np.arange(10), "a": np.r_[np.arange(6), [9] * 4], "row": [0, 1, 2, 3, 4, 5, -1, -1, -1, -1], "sharpe": np.r_[sh, [0.1] * 4]}).write_parquet(tmp_path / "variants.parquet")
    v = qb.verify(str(tmp_path), tests=["dsr", "fdr", "wfa", "robust"])
    assert v.target == 2 and v.tests["dsr"].n_trials == 10 and v.info["params"] == {"a": 2.0}
    assert qb.verify({"returns": R}, rank=2, tests=["dsr"]).target == int(np.argsort(-sh)[1])
    with pytest.raises(ValueError, match="no stored daily returns"):
        qb.verify(str(tmp_path), id=7)
    with pytest.raises(ValueError, match="unknown tests"):
        qb.verify({"returns": R}, tests=["nope"])


def test_false_positive_rate_small():
    t, rate = V.false_positive_rate(2, n_variants=40, bars=1500, keep=30, n_random=100, n_mc=100, tests=["dsr", "pbo", "wfa", "fdr"])
    assert t.height == 2 and rate == 0.0 and set(t["verdict"]) <= {"FAIL", "WARN"}


def test_fan_chart_registry_entry():
    from qb import charts as ch
    df, kw = ch.CHARTS["fan_chart"].sample()
    sp = ch.spec("fan_chart", df, **kw)
    assert len(sp["data"]) == 2 * 2 + 2 and sp["data"][1]["fill"] == "tonexty" and sp["data"][4]["name"] == "p50"
    with pytest.raises(ValueError, match="odd number"):
        ch.spec("fan_chart", df, x="day", y=["p5", "p95"])


def test_memory_bound_subset_keeps_integer_rows():
    R = rng(1).normal(0, 0.01, (60, 200))
    rows = V._subset(R, 20, [], 0)
    assert rows.dtype.kind == "i" and len(rows) == 20 and V.pbo(R, S=8, max_variants=20).n_variants == 20


def _liq_pack(nliq, lev, liquidation=None, rep=True):
    R = rng(5).normal(0, 0.01, (6, 400))
    R[2] += 0.004
    tb = pl.DataFrame({"id": np.arange(6), "a": np.arange(6.0), "sharpe": V._sr(R) * math.sqrt(365)})
    ts = np.arange(400) * 86_400_000
    full = {"daily": R[2], "metrics": {"n_trades": 120, "sharpe": 1.0, "total_return": 0.1}, "x": np.zeros(400), "trades": np.zeros((0, 7)), **({} if nliq is None else {"nliq": nliq})}
    meta = {"n_trials": 6, "lev": lev, "bps": 5.0, "o": np.ones(400), "ts": ts, **({"liquidation": liquidation} if liquidation else {})}
    return V.Pack(R, np.arange(6), tb, ["a"], np.arange(400).astype("datetime64[D]"), (lambda i, mult=1.0, d=None: full) if rep else None, meta=meta)


def _liq_verify(pk):
    return V.verify(pk, "best", tests=["dsr"], trials=None)


def test_liquidations_check_status_mapping_and_reasons_line():
    for nliq, st in ((0, "PASS"), (2, "WARN"), (5, "FAIL")):
        v = _liq_verify(_liq_pack(nliq, 3.0, {"mmr": 0.005}))
        row = v.checks.filter(pl.col("check") == "liquidations")
        assert row.height == 1 and row["status"][0] == st and row["value"][0] == nliq and row["pass_at"][0] == 0
        line = f"{st}: the chosen variant is liquidated {nliq} times at leverage 3"
        assert (line in v.reasons) == (nliq > 0) and len(v.reasons) <= 6 and sum("is liquidated" in m for m in v.reasons) == 1 and (nliq == 0 or "(non-core check)" not in "".join(v.reasons))
        assert not any("not modelled" in m for m in v.reasons)  # the model is on
    assert V.THRESHOLDS["liquidations"] == (0, 2) and V.edge_verdict({"liquidations": 5.0, "dsr": 0.99, "p_oos_loss": 0.01, "wfa_sharpe": 1.2})[0] == "WARN"  # non-core FAIL = WARN only


def test_liquidations_leverage_note_and_unchanged_without_leverage():
    v = _liq_verify(_liq_pack(0, 3.0))  # leverage > 1, no model
    assert "WARN: leverage 3, liquidation not modelled" in v.reasons
    base = _liq_verify(_liq_pack(0, 1.0))
    assert "liquidations" not in base.checks["check"].to_list() and not any("liquidat" in m for m in base.reasons)
    w = _liq_verify(_liq_pack(None, 1.0))  # leverage 1, replay without nliq: identical to the old output
    assert w.reasons == base.reasons and w.verdict == base.verdict and w.checks.equals(base.checks)
    w = _liq_verify(_liq_pack(None, 1.0, rep=False))  # no replay at all
    assert "liquidations" not in w.checks["check"].to_list() and not any("liquidat" in m for m in w.reasons)
    # the note / row change nothing else: same statuses and values for every other check
    a, b = v.checks.filter(pl.col("check") != "liquidations"), base.checks
    assert a.equals(b) and v.verdict == base.verdict

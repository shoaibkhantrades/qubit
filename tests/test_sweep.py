"""qb.sweep: sampler, store layout, resume, sweep id, returns policy, replay == table row, qb.verify wiring, views, CLI. Runs in whatever mode is active
(QB_NOJIT=1 = pure Python; numba when installed: sweeps then compile for a few seconds each)."""
import json

import numpy as np
import pytest
from bars import make

pl = pytest.importorskip("polars")
import qb  # noqa: E402
from qb import engine, jit, nb, sweep as sw_mod  # noqa: E402
from qb.sweep import _dim, _plan  # noqa: E402

DF = make(1500, 3, step_ms=6 * 3_600_000)  # 375 days
GRID = {"fast": range(2, 8), "slow": range(10, 30, 4)}


@jit.njit
def sma_x(o, h, l, c, v, ts, fast, slow):
    f, s = nb.sma(c, fast), nb.sma(c, slow)
    out = np.zeros(len(c))
    for i in range(len(c)):
        if f[i] == f[i] and s[i] == s[i]:
            out[i] = 1.0 if f[i] > s[i] else -1.0
    return out


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("QB_SWEEP_DIR", str(tmp_path / "sweeps"))
    monkeypatch.setenv("QB_SWEEP_CHUNK", "10")
    return tmp_path / "sweeps"


@pytest.fixture(scope="module")
def done(tmp_path_factory):
    mp = pytest.MonkeyPatch()
    mp.setenv("QB_SWEEP_DIR", str(tmp_path_factory.mktemp("sw")))
    mp.setenv("QB_SWEEP_CHUNK", "10")
    yield qb.sweep(sma_x, DF, GRID, risk={"sl_pct": [None, 0.03]}, name="base")
    mp.undo()


# ---------------- sampler ----------------

def test_grid_count_order_and_where():
    d = [_dim("a", range(3)), _dim("b", [10, 20]), _dim("sl_pct", [None, 0.05], True)]
    P = _plan(d, None, None, 0, 100)
    assert P.shape == (12, 3) and P[:4].tolist() == [[0, 10, 0], [0, 10, 0.05], [0, 20, 0], [0, 20, 0.05]]  # C order, None -> 0
    W = _plan(d, None, lambda p: p["a"] < p["b"] / 10, 0, 100)
    assert (W[:, 0] < W[:, 1] / 10).all() and len(W) == int(((P[:, 0] < P[:, 1] / 10)).sum())


def test_where_must_be_boolean_vector_and_never_empty():
    d = [_dim("a", range(5))]
    with pytest.raises(ValueError, match="boolean"):
        _plan(d, None, lambda p: p["a"] * 1.0, 0, 100)
    with pytest.raises(ValueError, match="no variant"):
        _plan(d, None, lambda p: p["a"] > 99, 0, 100)


def test_max_variants_guard():
    with pytest.raises(ValueError, match="max_variants"):
        _plan([_dim("a", range(1000)), _dim("b", range(1000))], None, None, 0, 100_000)
    with pytest.raises(ValueError, match="max_variants"):
        _plan([_dim("a", (0, 10, "float"))], 500, None, 0, 100)


def test_space_sampling_seeded_unique_in_range():
    d = [_dim("a", (5, 60, "int")), _dim("b", [0.5, 1.5, 2.5]), _dim("c", (0.1, 3.0, "float"))]
    P = _plan(d, 400, lambda p: p["a"] % 2 == 0, 7, 10_000)
    assert len(P) == 400 and (P[:, 0] % 2 == 0).all() and P[:, 0].min() >= 5 and P[:, 0].max() <= 60 and P[:, 2].min() >= 0.1 and P[:, 2].max() <= 3.0
    assert (P[:, 0] == np.round(P[:, 0])).all() and set(np.unique(P[:, 1])) <= {0.5, 1.5, 2.5}
    assert np.array_equal(P, _plan(d, 400, lambda p: p["a"] % 2 == 0, 7, 10_000)) and not np.array_equal(P, _plan(d, 400, lambda p: p["a"] % 2 == 0, 8, 10_000))
    D = [_dim("a", (1, 30, "int")), _dim("b", (1, 30, "int"))]  # discrete: no duplicates, exact n; n >= size = the whole grid
    Q = _plan(D, 500, None, 1, 10_000)
    assert len(Q) == 500 and len(np.unique(Q, axis=0)) == 500 and len(_plan(D, 5000, None, 1, 10_000)) == 900
    big = [_dim("a", (1, 5_000_000, "int")), _dim("b", (1, 5_000_000, "int"))]  # huge discrete space: rejection path, still unique
    B = _plan(big, 2000, None, 3, 10_000)
    assert len(B) == 2000 and len(np.unique(B, axis=0)) == 2000


# ---------------- store, identity, resume ----------------

def test_store_layout_and_verify_contract(done):
    p = done.path
    assert {f.name for f in p.iterdir()} >= {"meta.json", "variants.parquet", "returns.npy", "chunks.json"} and not (p / "meta.json.tmp").exists()
    V, m = pl.read_parquet(p / "variants.parquet"), json.loads((p / "meta.json").read_text("utf-8"))
    assert V.height == 6 * 5 * 2 == m["variants"] and V.columns == ["id", "fast", "slow", "sl_pct", *engine.METRICS, "row", "stored"]
    assert V["id"].to_list() == list(range(V.height)) and V["stored"].all() and V["row"].to_list() == list(range(V.height))
    R = np.load(p / "returns.npy")
    assert R.dtype == np.float32 and R.shape == (V.height, m["days"]) and m["day0"] == int(DF["ts"].dt.epoch("ms")[0] // engine.DAY)
    for k in ("source_hash", "grid", "risk_const", "cost", "data", "engine_version", "seed", "started", "finished", "variants_per_s", "returns_policy", "returns_note"):
        assert k in m, k
    assert m["data"]["rows"] == 1500 and m["engine_version"] == engine.VERSION and m["returns_policy"] == "all"
    from qb.verify import _from_obj
    pk = _from_obj(done)
    assert pk.params == ["fast", "slow", "sl_pct"] and pk.R.shape == R.shape and pk.replay is not None and pk.meta["n_trials"] == V.height and np.allclose(pk.R, R)
    assert np.allclose(pk.table["sharpe"].to_numpy(), V["sharpe"].to_numpy(), equal_nan=True)


def test_replay_equals_table_row_and_daily_perf(done):
    for rank in (0, 5):
        row = done.top(rank + 1).row(rank, named=True)
        r = done.replay_fn(row["id"])
        for k in engine.METRICS:
            assert row[k] is None and not np.isfinite(r["metrics"][k]) or r["metrics"][k] == pytest.approx(row[k], nan_ok=True, rel=1e-9), k  # inf / NaN are null in the table
        assert np.allclose(r["daily"], np.load(done.path / "returns.npy", mmap_mode="r")[row["row"]], atol=1e-6)  # stored float32 daily returns
    bt = done.replay(0)
    row = done.best()
    assert isinstance(bt, qb.Backtest) and bt.trades.height == row["n_trades"] and bt.params["engine_metrics"]["sharpe"] == pytest.approx(row["sharpe"])
    d = pl.DataFrame({"ts": DF["ts"], "ret": bt.returns["ret"]}).group_by(pl.col("ts").dt.truncate("1d"), maintain_order=True).agg(((pl.col("ret") + 1).product() - 1)).sort("ts")
    assert qb.perf(d).metrics["sharpe"] == pytest.approx(row["sharpe"], rel=1e-9)
    assert bt.perf.metrics["total_return"] == pytest.approx(row["total_return"], rel=1e-9) and done.replay(id=row["id"]).trades.height == bt.trades.height
    assert done.replay(0, mult=3.0).params["fee_bps"] == 12.0 and done.replay(0, d=2).params["delay"] == 2


def test_sweep_id_stable_and_sensitive(store, tmp_path):
    a = qb.sweep(sma_x, DF, {"fast": [3, 4], "slow": [12, 16]}).meta["id"]
    assert qb.sweep(sma_x, DF, {"fast": [3, 4], "slow": [12, 16]}).meta["id"] == a  # same everything: loaded, not re-run
    assert qb.sweep(sma_x, DF, {"fast": [3, 4], "slow": [12, 18]}).meta["id"] != a  # param
    assert qb.sweep(sma_x, DF, {"fast": [3, 4], "slow": [12, 16]}, cost={"fee_bps": 9}).meta["id"] != a  # cost
    assert qb.sweep(sma_x, DF.head(1400), {"fast": [3, 4], "slow": [12, 16]}).meta["id"] != a  # data
    f = tmp_path / "kmod.py"
    ids = []
    for c in (1.0, -1.0):  # same function name, different source
        f.write_text(f"import numpy as np\nfrom qb import jit\n\n@jit.njit\ndef kk(o, h, l, c, v, ts, a):\n    return np.full(len(c), {c})\n", "utf-8")
        ns = {}
        exec(compile(f.read_text(), str(f), "exec"), ns)
        import linecache
        linecache.cache.pop(str(f), None)
        ids.append(qb.sweep(ns["kk"], DF, {"a": [1, 2]}).meta["id"])
    assert ids[0] != ids[1]


def test_resume_after_stop_gives_the_same_table(store, monkeypatch):
    kw = dict(grid=GRID, risk={"sl_pct": [None, 0.03]})
    ref = qb.sweep(sma_x, DF, **kw, name="ref")
    clean = pl.read_parquet(ref.path / "variants.parquet")
    import shutil
    shutil.rmtree(ref.path)
    real, calls = engine.make_chunk, [0]

    def flaky(f, k):
        run = real(f, k)

        def go(*a):
            calls[0] += 1
            if calls[0] == 2 + 3:  # 2 timing probes + chunks 0 and 1 are saved, the 5th call is "Stop"
                raise KeyboardInterrupt
            return run(*a)
        return go
    monkeypatch.setattr(sw_mod.engine, "make_chunk", flaky)
    with pytest.raises(KeyboardInterrupt, match="chunks saved"):
        qb.sweep(sma_x, DF, **kw, name="ref")
    cj = json.loads((ref.path / "chunks.json").read_text("utf-8"))
    assert cj["done"] == [0, 1] and not json.loads((ref.path / "meta.json").read_text("utf-8")).get("finished")
    monkeypatch.setattr(sw_mod.engine, "make_chunk", real)
    again = qb.sweep(sma_x, DF, **kw, name="ref")
    assert again.path == ref.path
    assert pl.read_parquet(again.path / "variants.parquet").equals(clean) and not (again.path / "chunks.json.tmp").exists()
    R = np.load(again.path / "returns.npy")
    assert all(np.allclose(R[i], again.replay_fn(i)["daily"], atol=1e-6) for i in (0, 25, 59))  # rows written before AND after the stop are right


def test_returns_policy_auto_top_none(store, monkeypatch):
    nd = int(DF["ts"].dt.epoch("ms")[-1] // engine.DAY - DF["ts"].dt.epoch("ms")[0] // engine.DAY + 1)
    monkeypatch.setattr(sw_mod, "BUDGET", nd * 4 * 45)  # room for 45 of the 60 variants: auto = top 30 + 15 uniform random
    s = qb.sweep(sma_x, DF, GRID, risk={"sl_pct": [None, 0.03]}, name="auto")
    V, m = s.table.collect(), s.meta
    assert m["returns_policy"] == "top+random" and m["returns_stored"] == 45 and V["stored"].sum() == 45 and s.returns.shape == (45, nd) and "uniform random" in m["returns_note"]
    top30 = V.sort("sharpe", descending=True, nulls_last=True).head(30)
    assert top30["stored"].all()  # the top 30 by Sharpe are always among the stored rows
    for row in V.filter(pl.col("stored")).iter_rows(named=True):  # every stored row = that variant's own replay
        assert np.allclose(s.returns[row["row"]], s.replay_fn(row["id"])["daily"], atol=1e-6)
    t = qb.sweep(sma_x, DF, GRID, name="top", returns="top")
    assert t.meta["returns_policy"] == "top" and t.meta["returns_stored"] == t.meta["variants"]  # 30 variants <= budget
    n = qb.sweep(sma_x, DF, GRID, name="none", returns="none")
    assert n.returns.shape == (0, nd) and n.meta["returns_stored"] == 0 and not n.table.collect()["stored"].any()


def test_sweeps_table_and_load(done, store):
    t = qb.sweeps()
    assert t.columns == ["id", "name", "kernel", "variants", "data", "date", "size_mb"]
    s = qb.sweep(sma_x, DF, {"fast": [3, 4], "slow": [12, 16]}, name="mine")
    assert qb.sweeps().filter(pl.col("name") == "mine").height == 1
    l = qb.sweep_load("mine")
    assert l.meta["id"] == s.meta["id"] and qb.sweep_load(s.meta["id"][:6]).path == s.path
    with pytest.raises(RuntimeError, match="kernel"):
        l.replay(0)
    assert qb.sweep_load("mine", sma_x, DF).replay(0).trades.height >= 0
    with pytest.raises(ValueError, match="differ"):
        qb.sweep_load("mine", sma_x, DF.head(1000))
    with pytest.raises(FileNotFoundError):
        qb.sweep_load("nope")


# ---------------- verify, views, guards, cli ----------------

def test_sweep_to_verify(done):
    kw = dict(tests=["dsr", "pbo", "fdr", "wfa", "robust", "random", "mc"], n_random=50, n_mc=50)
    v = qb.verify(done, **kw)
    assert v.verdict in ("PASS", "WARN", "FAIL") and {"dsr", "pbo", "cost_stress", "delay", "random_timing"} <= set(v.tests) and v.info["n_trials"] == 60
    assert done.verify(**kw).verdict == v.verdict  # sw.verify(...) is the same call
    assert qb.verify(done.path, tests=["dsr", "pbo", "fdr"], n_random=50, n_mc=50).tests["dsr"].dsr == pytest.approx(v.tests["dsr"].dsr)  # the bare folder reads too


def test_views_gating_and_render(done, store):
    names = {v["name"]: v for v in done.views()}
    assert {"overview", "best_params", "landscape", "importance", "heatmap_1", "heatmap_2", "parallel", "top50", "variants", "equity_fan", "best_vs_median"} <= set(names) and all(v["shown"] for v in names.values())
    for v in done.views():
        o = v["_v"].fn(done)
        assert o is not None
    n = qb.sweep(sma_x, DF, GRID, returns="none", name="nr")
    g = {v["name"]: v for v in n.views()}
    assert not g["equity_fan"]["shown"] and "returns stored" in g["equity_fan"]["reason"] and g["landscape"]["shown"] and g["overview"]["shown"]
    from qb.sweepviews import importance
    imp = importance(done)
    assert list(imp) and all(0 <= x <= 1 for x in imp.values()) and set(imp) == set(done.params)


def test_guards_and_bench(store):
    with pytest.raises(ValueError, match="takes parameters"):
        qb.sweep(sma_x, DF, {"fast": [3]})
    with pytest.raises(ValueError, match="delay"):
        qb.sweep(sma_x, DF, GRID, delay=0)
    with pytest.raises(ValueError, match="risk keys"):
        qb.sweep(sma_x, DF, GRID, risk={"stop": [1]})
    with pytest.raises(ValueError, match="max_variants"):
        qb.sweep(sma_x, DF, GRID, max_variants=10)
    with pytest.raises(ValueError, match="exactly one"):
        qb.sweep(sma_x, DF, grid=GRID, space={"fast": (2, 9, "int"), "slow": (10, 30, "int")}, n=5)
    if jit.HAVE:
        with pytest.raises(TypeError, match="qb.kernel"):
            qb.sweep(sma_x.py_func, DF, GRID)
    r = qb.sweep(sma_x, DF, GRID, bench=True)
    assert r["variants"] == 30 and r["variants_per_s"] > 0 and not list(store.glob("*/meta.json"))  # bench stores nothing
    s = qb.sweep(sma_x, DF, space={"fast": (2, 9, "int"), "slow": (10, 30, "int")}, n=25, seed=4, name="sp")
    assert s.meta["variants"] == 25 and s.meta["n"] == 25


def test_cli_sweep_bench(capsys, monkeypatch):
    monkeypatch.setenv("NUMBA_NUM_THREADS", __import__("os").environ.get("NUMBA_NUM_THREADS", str(__import__("os").cpu_count() or 1)))  # restored afterwards: never leak env into later numba tests
    from qubit.cli import main
    with pytest.raises(SystemExit) as e:
        main(["sweep-bench", "--variants", "200", "--bars", "600"])
    assert e.value.code == 0 and "variants/s" in capsys.readouterr().out


def test_chunk_equals_python_mode_simulate():
    """The parallel chunk runner (numba when present) == one-by-one engine.simulate with the plain Python kernel."""
    arr = engine.arrays(make(900, 5))
    o, h, l, c, v, ts = arr
    P = np.array([[3, 12], [5, 20], [8, 30], [2, 9]], float)
    R = np.array([[0, 0, 0, 0], [0.02, 0.04, 0, 0], [0, 0, 0.03, 40], [0.01, 0, 0.02, 10]], float)
    M, nd = np.zeros((4, 13)), int(ts[-1] // engine.DAY - ts[0] // engine.DAY + 1)
    D = np.zeros((4, nd), np.float32)
    engine.make_chunk(sma_x, 2)(o, h, l, c, v, ts, ts[0] // engine.DAY, nd, P, R, 1, 5e-4, 1.0, False, True, M, D)
    for i in range(4):
        r = engine.simulate(sma_x.py_func if jit.HAVE else sma_x, 2, arr, P[i], R[i], bps=5.0)
        assert np.allclose(M[i], [r["metrics"][k] for k in engine.METRICS], equal_nan=True, rtol=1e-9) and np.allclose(D[i], r["daily"], atol=1e-6)


@jit.njit
def long_always(o, h, l, c, v, ts, a):
    return np.ones(len(c))


def test_no_inf_in_store_or_table(store):
    """A winning-only variant has profit_factor inf in the engine; the table/parquet hold null (the Output viewer's JSON cannot carry inf)."""
    n = 400
    c = 100 * 1.001 ** np.arange(n)
    df = pl.DataFrame({"ts": make(n, 1)["ts"], "open": c, "high": c * 1.0005, "low": c * 0.9995, "close": c, "volume": np.ones(n)})
    s = qb.sweep(long_always, df, {"a": [1, 2]})
    for t in (pl.read_parquet(s.path / "variants.parquet"), s.table.collect()):
        assert not any(t[m].is_infinite().any() or t[m].is_nan().any() for m in engine.METRICS) and t["profit_factor"].null_count() == 2
    import json as j
    j.dumps(s.table.collect().to_dicts(), allow_nan=False)  # what the viewer's REST rows must survive


def test_min_trades_ranking_and_warning(done):
    n = done.top(5, "n_trades")["n_trades"].to_list()
    assert n == sorted(n, reverse=True) and done.best(min_trades=0)["id"] == done.top(1)["id"][0]
    k = int(done.table.collect()["n_trades"].median())
    t = done.top(100, min_trades=k)
    assert t.height and (t["n_trades"] >= k).all() and done.best(min_trades=k)["id"] == t["id"][0] and done.replay(0, min_trades=k).trades.height == t["n_trades"][0]
    assert done.top(5, min_trades=10 ** 9).height == 0
    with pytest.raises(ValueError, match="finite"):
        done.best(min_trades=10 ** 9)
    card = next(v for v in done.views() if v["name"] == "best_params")["_v"].fn(done)
    assert ("Warning" in card) == (done.best()["n_trades"] < 30)


# ---------------- Q3a: funding in the sweep ----------------

def _fund_frame(df, step=4, off=5, jitter=1):
    """events 1 ms after every `step`-th bar open + one before the first bar and one after the last bar + a step (both ignored)"""
    t = df["ts"].dt.epoch("ms").to_numpy().astype(np.int64)
    ks = np.arange(off, len(t), step)
    ts = np.r_[t[0] - 3_600_000, t[ks] + jitter, t[-1] + 6 * 3_600_000]
    rate = np.r_[1e-4, 1e-4 * ((ks % 5) - 2.0) + 3e-5, 1e-4]
    return pl.DataFrame({"ts": pl.Series(ts).cast(pl.Datetime("ms", "UTC")), "funding_rate": rate})


def _int_arrays(n=400):  # integer-exact bars: the same on every platform, so the golden ids below are stable
    i = np.arange(n, dtype=np.float64)
    c = 100.0 + (i * 7919.0) % 13.0
    o = np.r_[c[0], c[:-1]]
    return o, np.maximum(o, c) + 1.0, np.minimum(o, c) - 1.0, c, np.ones(n), 1_600_000_000_000 + np.arange(n, dtype=np.int64) * 3_600_000


def test_sweep_ids_without_funding_unchanged(store):
    """Golden ids computed with the sweep code BEFORE funding existed (they depend on the source text of `sma_x` above: do not edit that kernel)."""
    a = qb.sweep(sma_x, _int_arrays(), {"fast": [3, 4], "slow": [12, 16]}, name="gold1")
    assert a.meta["id"] == "7ec9bae011d9" and "funding" not in a.meta and "funding_ignored" not in a.meta
    b = qb.sweep(sma_x, _int_arrays(), {"fast": [3, 4], "slow": [12, 16]}, risk={"sl_pct": [None, 0.02]}, leverage=2.0, sizing="fixed", name="gold2")
    assert b.meta["id"] == "6b2fd7f4d9dc"


def test_sweep_with_funding_id_store_and_replay(store, monkeypatch):
    shown = []
    real_show = qb.show
    monkeypatch.setattr(qb, "show", lambda rows, *a, **k: (shown.append(rows) if isinstance(rows, dict) else None, real_show(rows, *a, **k))[1])
    g = {"fast": [3, 4, 6], "slow": [12, 16]}
    F = _fund_frame(DF)
    a = qb.sweep(sma_x, DF, g, name="nofund")
    assert not any("Funding" in r for r in shown)
    shown.clear()
    b = qb.sweep(sma_x, DF, g, name="fund", funding=F)
    assert any("Funding" in r for r in shown)  # the progress card says so
    assert a.meta["id"] != b.meta["id"] and "funding" not in a.meta
    fp = b.meta["funding"]
    assert set(fp) == {"rows", "first_ts", "last_ts", "hash"} and fp["rows"] == F.height and b.meta["funding_ignored"] == 2
    assert qb.sweep(sma_x, DF, g, name="fund", funding=F.lazy()).path == b.path  # same call (LazyFrame too) = same id, loaded
    assert qb.sweep(sma_x, DF, g, name="fund2", funding=F.with_columns(funding_rate=pl.col("funding_rate") * 2)).meta["id"] != b.meta["id"]
    ta, tb = a.table.collect(), b.table.collect()
    assert not np.allclose(ta["total_return"].to_numpy(), tb["total_return"].to_numpy())  # funding changed the numbers
    for i in (0, 3, 5):  # replay == table row == stored returns, with funding
        r = b.replay_fn(i)
        assert r["metrics"]["sharpe"] == pytest.approx(tb["sharpe"][i], rel=1e-9, nan_ok=True) and np.allclose(b.returns[i], r["daily"], atol=1e-6)
    bt = b.replay(id=0)
    assert bt.costs["funding"] == pytest.approx(b.replay_fn(0)["funding"]) and abs(bt.costs["funding"]) > 1e-6 and any("funding included" in n for n in bt.notes)
    assert a.replay(id=0).costs["funding"] == 0.0 and any("no funding" in n for n in a.replay(id=0).notes)
    # sweep_load: the funding frame is part of the replay contract
    with pytest.raises(ValueError, match="funding"):
        qb.sweep_load("fund", sma_x, DF)
    with pytest.raises(ValueError, match="differs"):
        qb.sweep_load("fund", sma_x, DF, funding=F.head(F.height - 1))
    with pytest.raises(ValueError, match="without funding"):
        qb.sweep_load("nofund", sma_x, DF, funding=F)
    with pytest.raises(ValueError, match="strat"):
        qb.sweep_load("fund", funding=F)
    l = qb.sweep_load("fund", sma_x, DF, funding=F)
    assert l.replay(id=0).costs["funding"] == pytest.approx(bt.costs["funding"]) and qb.sweep_load("nofund", sma_x, DF).replay(id=0).costs["funding"] == 0.0
    # validation
    for bad, msg in ((F.drop("funding_rate"), "columns"), (F.reverse(), "sorted"), (F.with_columns(funding_rate=pl.lit(float("nan"))), "finite"), (F.head(0), "row")):
        with pytest.raises(ValueError, match=msg):
            qb.sweep(sma_x, DF, g, funding=bad, bench=True)


def test_sweep_with_funding_resume(store, monkeypatch):
    kw = dict(grid=GRID, risk={"sl_pct": [None, 0.03]}, funding=_fund_frame(DF), name="fres")
    ref = qb.sweep(sma_x, DF, **kw)
    clean = pl.read_parquet(ref.path / "variants.parquet")
    import shutil
    shutil.rmtree(ref.path)
    real, calls = engine.make_chunk, [0]

    def flaky(f, k):
        run = real(f, k)

        def go(*a):
            calls[0] += 1
            if calls[0] == 2 + 3:  # 2 timing probes + chunks 0 and 1 are saved, the 5th call is "Stop"
                raise KeyboardInterrupt
            return run(*a)
        return go
    monkeypatch.setattr(sw_mod.engine, "make_chunk", flaky)
    with pytest.raises(KeyboardInterrupt, match="chunks saved"):
        qb.sweep(sma_x, DF, **kw)
    assert json.loads((ref.path / "chunks.json").read_text("utf-8"))["done"] == [0, 1]
    monkeypatch.setattr(sw_mod.engine, "make_chunk", real)
    again = qb.sweep(sma_x, DF, **kw)
    assert again.path == ref.path and pl.read_parquet(again.path / "variants.parquet").equals(clean)
    R = np.load(again.path / "returns.npy")
    assert all(np.allclose(R[i], again.replay_fn(i)["daily"], atol=1e-6) for i in (0, 25, 59)) and again.replay_fn(0)["funding"] != 0.0


def test_replay_fn_funding_reaches_verify_cost_and_delay_stress(store):
    g = {"fast": [3, 4, 6], "slow": [12, 16]}
    F = _fund_frame(DF)
    a, b = qb.sweep(sma_x, DF, g, name="nf"), qb.sweep(sma_x, DF, g, name="wf", funding=F)
    r1, r2 = b.replay_fn(0), b.replay_fn(0, mult=2.0)
    assert r1["funding"] != 0.0 and r2["costs"] == pytest.approx(2 * r1["costs"]) and r2["funding"] == pytest.approx(r1["funding"])  # cost x2 changes costs, funding stays
    assert np.isfinite(b.replay_fn(0, d=2)["funding"])  # the delay stress keeps applying funding to the (later) position
    kw = dict(tests=["robust", "random"], n_random=50, n_mc=50)
    vb, va = qb.verify(b, **kw), qb.verify(a, **kw)
    assert vb.info["funding"] is True and vb.tests["cost_stress"].funding is True and vb.tests["delay"].funding is True
    assert va.info["funding"] is False and va.tests["cost_stress"].funding is False
    # stress x1 is the replay with funding: it equals the sweep's own (funding) Sharpe of the target variant, and differs from the no-funding sweep's
    assert vb.tests["cost_stress"].sharpe[0] == pytest.approx(vb.info["sharpe"], rel=1e-9) and va.tests["cost_stress"].sharpe[0] == pytest.approx(va.info["sharpe"], rel=1e-9)
    assert vb.tests["cost_stress"].sharpe[1] != vb.tests["cost_stress"].sharpe[0]  # the stress itself still moves
    assert qb.verify(b.path, tests=["robust"], n_random=50, n_mc=50).info["funding"] is True  # a bare store folder knows from meta.json (no replay there)


# ---------------- Q3b-1b: liquidation in the sweep ----------------

def test_sweep_ids_with_liquidation_none_unchanged_and_sensitive(store):
    """liquidation=None = the golden ids of test_sweep_ids_without_funding_unchanged (same kernel text); True / a dict change the id; same call = same id (loaded)."""
    g = {"fast": [3, 4], "slow": [12, 16]}
    a = qb.sweep(sma_x, _int_arrays(), g, liquidation=None, name="g1")
    assert a.meta["id"] == "7ec9bae011d9" and "liquidation" not in a.meta and "notes" not in a.meta
    b = qb.sweep(sma_x, _int_arrays(), g, risk={"sl_pct": [None, 0.02]}, leverage=2.0, sizing="fixed", liquidation=None, name="g2")
    assert b.meta["id"] == "6b2fd7f4d9dc" and "liquidation" not in b.meta
    c = qb.sweep(sma_x, _int_arrays(), g, liquidation=True, name="liq")
    assert c.meta["id"] != a.meta["id"] and c.meta["liquidation"] == {"mmr": 0.005, "fee_bps": 0.0} and "notes" not in c.meta
    for same in (True, {"mmr": 0.005, "fee_bps": 0}, {}):  # True = the defaults; keys are optional
        assert qb.sweep(sma_x, _int_arrays(), g, liquidation=same, name="liq-again").path == c.path
    ids = {qb.sweep(sma_x, _int_arrays(), g, liquidation={"mmr": 0.01}, name="m").meta["id"], qb.sweep(sma_x, _int_arrays(), g, liquidation={"fee_bps": 5}, name="f").meta["id"], c.meta["id"], a.meta["id"]}
    assert len(ids) == 4


@pytest.mark.parametrize("bad", [{"mmr": -0.001}, {"mmr": 0.5}, {"mmr": float("nan")}, {"fee_bps": -1}, {"fee_bps": float("inf")}, {"foo": 1}, {"mmr": 0.005, "fee": 0}, "yes", False, 1])
def test_liquidation_invalid_raises(store, bad):
    with pytest.raises(ValueError, match="liquidation"):
        qb.sweep(sma_x, DF, {"fast": [3], "slow": [12]}, liquidation=bad, bench=True)


def test_liquidation_valid_edges_accepted(store):
    for ok in ({"mmr": 0}, {"mmr": 0.499}, {"fee_bps": 0}, {"mmr": 0.01, "fee_bps": 7.5}):
        assert qb.sweep(sma_x, DF, {"fast": [3], "slow": [12]}, liquidation=ok, bench=True)["variants"] == 1


def test_sweep_with_liquidation_resume(store, monkeypatch):
    kw = dict(grid=GRID, risk={"sl_pct": [None, 0.03]}, leverage=20.0, liquidation={"mmr": 0.01, "fee_bps": 2}, name="lres")
    ref = qb.sweep(sma_x, DF, **kw)
    clean = pl.read_parquet(ref.path / "variants.parquet")
    plain = qb.sweep(sma_x, DF, grid=GRID, risk={"sl_pct": [None, 0.03]}, leverage=20.0, name="lres-off")  # same grid without the model
    # at leverage 20 total_return is identical with/without the model (bankrupt variants sit at -1.0), but sharpe differs, so compare that
    assert not np.allclose(clean["sharpe"].to_numpy(), pl.read_parquet(plain.path / "variants.parquet")["sharpe"].to_numpy(), equal_nan=True)  # the model changed the numbers
    import shutil
    shutil.rmtree(ref.path)
    real, calls, seen = engine.make_chunk, [0], []

    def flaky(f, k):
        run = real(f, k)

        def go(*a, **kk):
            calls[0] += 1
            seen.append(kk)
            if calls[0] == 2 + 3:  # 2 timing probes + chunks 0 and 1 are saved, the 5th call is "Stop"
                raise KeyboardInterrupt
            return run(*a, **kk)
        return go
    monkeypatch.setattr(sw_mod.engine, "make_chunk", flaky)
    with pytest.raises(KeyboardInterrupt, match="chunks saved"):
        qb.sweep(sma_x, DF, **kw)
    assert json.loads((ref.path / "chunks.json").read_text("utf-8"))["done"] == [0, 1]
    assert all(kk == {"liq": True, "mmr": 0.01, "liq_fee_bps": 2.0} for kk in seen)  # every chunk call carries the model
    monkeypatch.setattr(sw_mod.engine, "make_chunk", real)
    again = qb.sweep(sma_x, DF, **kw)
    assert again.path == ref.path and pl.read_parquet(again.path / "variants.parquet").equals(clean) and again.meta["liquidation"] == {"mmr": 0.01, "fee_bps": 2.0}
    R = np.load(again.path / "returns.npy")
    assert all(np.allclose(R[i], again.replay_fn(i)["daily"], atol=1e-6) for i in (0, 25, 59))  # stored returns == replay with the model


def test_liquidation_off_passes_no_engine_keywords(store, monkeypatch):
    """liquidation=None calls the chunk runner exactly as before (no extra keywords)."""
    real, seen = engine.make_chunk, []
    monkeypatch.setattr(sw_mod.engine, "make_chunk", lambda f, k: (lambda run: (lambda *a, **kk: (seen.append(kk), run(*a, **kk))[1]))(real(f, k)))
    qb.sweep(sma_x, DF, {"fast": [3, 4], "slow": [12, 16]}, name="off")
    assert seen and all(kk == {} for kk in seen)


def test_replay_with_liquidation_reports_nliq_and_matches_engine(store):
    sw = qb.sweep(sma_x, DF, GRID, leverage=40.0, liquidation=True, name="rl")
    nl = [sw.replay_fn(i)["nliq"] for i in range(sw.meta["variants"])]
    assert max(nl) > 0, "leverage 40 on a 375-day series should liquidate somewhere"
    i = int(np.argmax(nl))
    row, bt = sw._row(i), sw.replay(id=i)
    r = engine.simulate(sma_x.py_func if jit.HAVE else sma_x, 2, engine.arrays(DF), [float(row["fast"]), float(row["slow"])], (0, 0, 0, 0), delay=1, bps=5.0, lev=40.0, liq=True, mmr=0.005, liq_fee_bps=0.0)
    assert r["nliq"] == nl[i] > 0 and bt.costs["liquidations"] == r["nliq"]
    assert any(n.startswith(f"{r['nliq']} liquidation") for n in bt.notes)
    assert np.allclose(bt.returns["ret"].to_numpy(), r["ret"], atol=1e-12, rtol=0) and bt.trades.height == len(r["trades"])
    assert row["total_return"] == pytest.approx(r["metrics"]["total_return"], rel=1e-9) and bt.params["engine_metrics"]["total_return"] == pytest.approx(row["total_return"], rel=1e-9)
    if 0 in nl:  # a variant without a liquidation: no note, count 0
        b0 = sw.replay(id=nl.index(0))
        assert b0.costs["liquidations"] == 0 and not any("liquidation" in n for n in b0.notes)
    # sweep_load reproduces the model from meta.json (nothing to pass)
    ld = qb.sweep_load("rl", sma_x, DF)
    assert ld.replay_fn(i)["nliq"] == nl[i] and ld.replay(id=i).costs["liquidations"] == nl[i]
    # a sweep without the model has no such key / note, and its replay is the old one
    off = qb.sweep(sma_x, DF, GRID, name="rl-off")
    assert "liquidations" not in off.replay(id=0).costs and off.replay_fn(0)["nliq"] == 0 and not any("liquidation" in n for n in off.replay(id=0).notes)


def test_leverage_without_liquidation_note(store, monkeypatch):
    shown = []
    real_show = qb.show
    monkeypatch.setattr(qb, "show", lambda rows, *a, **k: (shown.append(rows) if isinstance(rows, dict) else None, real_show(rows, *a, **k))[1])
    g, msg = {"fast": [3, 4], "slow": [12, 16]}, "leverage 3 without liquidation model: losses are not capped at the margin"
    a = qb.sweep(sma_x, DF, g, leverage=3.0, name="lev3")  # no raise
    assert a.meta["notes"] == [msg] and any(r.get("Note") == msg for r in shown)
    assert qb.sweep_load("lev3").meta["notes"] == [msg]
    shown.clear()
    b = qb.sweep(sma_x, DF, g, leverage=3.0, liquidation=True, name="lev3-liq")
    assert "notes" not in b.meta and not any("Note" in r for r in shown) and any("Liquidation" in r for r in shown)
    shown.clear()
    c = qb.sweep(sma_x, DF, g, name="lev1")  # leverage 1: nothing to warn about
    assert "notes" not in c.meta and not any("Note" in r or "Liquidation" in r for r in shown)


def test_liquidation_nojit_equals_numba(store, tmp_path):
    """QB_NOJIT=1 (plain Python engine, in a subprocess) == this process (numba when installed) on a small grid with liquidations."""
    import os
    import subprocess
    import sys
    from pathlib import Path
    kernel = ("@jit.njit\ndef sma_x(o, h, l, c, v, ts, fast, slow):\n    f, s = nb.sma(c, fast), nb.sma(c, slow)\n    out = np.zeros(len(c))\n    for i in range(len(c)):\n"
              "        if f[i] == f[i] and s[i] == s[i]:\n            out[i] = 1.0 if f[i] > s[i] else -1.0\n    return out\n")
    call = ("sw = qb.sweep(sma_x, make(600, 3, step_ms=6 * 3_600_000), {'fast': [3, 5], 'slow': [12, 20]}, risk={'sl_pct': [None, 0.03]}, leverage=30.0, liquidation={'mmr': 0.01, 'fee_bps': 2}, returns='none')\n")
    script = f"import json, sys\nimport numpy as np\nsys.path.insert(0, {str(Path(__file__).parent)!r})\nfrom bars import make\nimport qb\nfrom qb import jit, nb\n\n{kernel}\n{call}sys.stdout.write('\\n@@' + json.dumps(sw.table.collect().to_dicts()) + '\\n')\n"
    env = {**os.environ, "QB_NOJIT": "1", "QB_SWEEP_DIR": str(tmp_path / "nojit"), "QB_SWEEP_CHUNK": "10"}
    out = subprocess.run([sys.executable, "-c", script], env=env, cwd=str(Path(__file__).parent.parent), capture_output=True, text=True, timeout=600)
    assert out.returncode == 0, out.stderr[-2000:]
    py = json.loads(out.stdout.rsplit("@@", 1)[1])
    here = qb.sweep(sma_x, make(600, 3, step_ms=6 * 3_600_000), {"fast": [3, 5], "slow": [12, 20]}, risk={"sl_pct": [None, 0.03]}, leverage=30.0, liquidation={"mmr": 0.01, "fee_bps": 2}, returns="none").table.collect().to_dicts()
    assert len(py) == len(here) == 8
    for a, b in zip(py, here):
        assert a.keys() == b.keys()
        for k in a:
            assert a[k] == b[k] if a[k] is None or isinstance(a[k], bool) else a[k] == pytest.approx(b[k], rel=1e-9, abs=1e-12), k


# ---------------- Q4b: per-bar slippage in the sweep ----------------

def _slip_bars(n, seed=5, hi=6.0):
    return np.random.default_rng(seed).uniform(0.0, hi, n)


def test_sweep_slippage_id_meta_card_and_inputs(store, monkeypatch):
    """No slippage= -> the golden ids / no meta key (unchanged); given -> different id, fingerprint in meta, stable across calls and input types, card line, validation errors."""
    g, arrs = {"fast": [3, 4], "slow": [12, 16]}, _int_arrays()
    S = _slip_bars(400)
    a = qb.sweep(sma_x, arrs, g, name="gold1")
    assert a.meta["id"] == "7ec9bae011d9" and "slippage" not in a.meta  # the golden id of the funding step: untouched
    seen = []
    monkeypatch.setattr(qb, "show", lambda *x, **k: seen.append(x[0]))
    b = qb.sweep(sma_x, arrs, g, name="slip", slippage=S)
    assert b.meta["id"] != a.meta["id"] and set(b.meta["slippage"]) == {"mean_bps", "max_bps", "hash"}
    assert b.meta["slippage"]["mean_bps"] == pytest.approx(S.mean()) and b.meta["slippage"]["max_bps"] == pytest.approx(S.max())
    assert any(r.get("Slippage") == f"per-bar, mean {S.mean():.4g} bps, max {S.max():.4g} bps" for r in seen if isinstance(r, dict))
    assert qb.sweep(sma_x, arrs, g, name="slip", slippage=S).path == b.path  # same call = same id (loaded)
    assert qb.sweep(sma_x, arrs, g, name="slip", slippage=list(S)).path == b.path and qb.sweep(sma_x, arrs, g, name="slip", slippage=pl.Series(S)).path == b.path
    assert qb.sweep(sma_x, arrs, g, name="slip2", slippage=S * 1.01).meta["id"] != b.meta["id"]
    # the numbers: zeros == no slippage (different id though), constant 1 bps == cost slippage_bps 1
    z = qb.sweep(sma_x, arrs, g, name="z", slippage=np.zeros(400))
    assert z.meta["id"] != a.meta["id"] and np.array_equal(z.table.collect()["total_return"].to_numpy(), a.table.collect()["total_return"].to_numpy())
    c1 = qb.sweep(sma_x, arrs, g, name="c1", cost={"fee_bps": 4, "slippage_bps": 0}, slippage=np.ones(400))
    c2 = qb.sweep(sma_x, arrs, g, name="c2", cost={"fee_bps": 4, "slippage_bps": 1})
    assert np.allclose(c1.table.collect()["total_return"].to_numpy(), c2.table.collect()["total_return"].to_numpy(), atol=1e-12) and c1.meta["id"] != c2.meta["id"]
    assert not np.allclose(b.table.collect()["total_return"].to_numpy(), a.table.collect()["total_return"].to_numpy())  # the array changed the numbers
    # a pl.Expr is evaluated on the sweep frame (same array -> same id as the ndarray)
    e1 = qb.sweep(sma_x, DF, GRID, name="e1", slippage=pl.col("close") * 0 + 2.0)
    e2 = qb.sweep(sma_x, DF, GRID, name="e2", slippage=np.full(DF.height, 2.0))
    assert e1.meta["id"] == e2.meta["id"]
    for bad, msg in ((S[:-1], "one value per bar"), (np.r_[S[:-1], -1.0], ">= 0"), (np.r_[S[:-1], np.nan], "finite"), (np.r_[S[:-1], np.inf], "finite"), (2.0, "one value per bar"),
                     (pl.Series(np.r_[S[:-1], np.nan]).fill_nan(None), "null"), (pl.col("close") * 0 + 1.0, "polars frame"), (["a"] * 400, "numeric")):
        with pytest.raises(ValueError, match=msg):
            qb.sweep(sma_x, arrs, g, slippage=bad, bench=True)


def test_sweep_slippage_replay_equals_table_and_resume(store, monkeypatch):
    kw = dict(grid=GRID, risk={"sl_pct": [None, 0.03]}, slippage=_slip_bars(DF.height, 9), name="sres")
    ref = qb.sweep(sma_x, DF, **kw)
    clean = pl.read_parquet(ref.path / "variants.parquet")
    for i in (0, 3, 25):  # replay == table row, with stops
        row, res = ref.table.collect().row(i, named=True), ref.replay_fn(i)
        for k in ("total_return", "max_dd", "n_trades", "sharpe"):
            assert res["metrics"][k] == pytest.approx(row[k], rel=1e-9, abs=1e-12), k
    bt = ref.replay(id=0)  # id= (row 0), not rank 0 (= the best variant)
    assert bt.costs["costs"] == pytest.approx(ref.replay_fn(0)["costs"]) and any("per-bar slippage included" in n for n in bt.notes)
    import shutil
    shutil.rmtree(ref.path)
    real, calls = engine.make_chunk, [0]

    def flaky(f, k):
        run = real(f, k)

        def go(*a, **kk):
            calls[0] += 1
            if calls[0] == 2 + 3:  # 2 timing probes + chunks 0 and 1 are saved, the 5th call is "Stop"
                raise KeyboardInterrupt
            return run(*a, **kk)
        return go
    monkeypatch.setattr(sw_mod.engine, "make_chunk", flaky)
    with pytest.raises(KeyboardInterrupt, match="chunks saved"):
        qb.sweep(sma_x, DF, **kw)
    assert json.loads((ref.path / "chunks.json").read_text("utf-8"))["done"] == [0, 1]
    monkeypatch.setattr(sw_mod.engine, "make_chunk", real)
    again = qb.sweep(sma_x, DF, **kw)
    assert again.path == ref.path and pl.read_parquet(again.path / "variants.parquet").equals(clean)
    R = np.load(again.path / "returns.npy")
    assert all(np.allclose(R[i], again.replay_fn(i)["daily"], atol=1e-6) for i in (0, 25, 59))


def test_sweep_load_slippage_contract(store):
    S, g = _slip_bars(DF.height, 4), {"fast": [3, 4], "slow": [12, 16]}
    qb.sweep(sma_x, DF, g, name="withs", slippage=S)
    qb.sweep(sma_x, DF, g, name="nos")
    with pytest.raises(ValueError, match="slippage"):
        qb.sweep_load("withs", sma_x, DF)  # the replay would not match the table: refused up front
    with pytest.raises(ValueError, match="differs"):
        qb.sweep_load("withs", sma_x, DF, slippage=S * 1.5)
    with pytest.raises(ValueError, match="without per-bar slippage"):
        qb.sweep_load("nos", sma_x, DF, slippage=S)
    with pytest.raises(ValueError, match="strat= and data="):
        qb.sweep_load("withs", slippage=S)
    with pytest.raises(RuntimeError, match="no kernel"):
        qb.sweep_load("withs").replay_fn(0)  # no kernel / slippage attached = no replay
    l = qb.sweep_load("withs", sma_x, DF, slippage=pl.Series(S))
    assert l.replay_fn(0)["costs"] == qb.sweep_load("withs", sma_x, DF, slippage=S).replay_fn(0)["costs"] and l.replay_fn(0)["costs"] > qb.sweep_load("nos", sma_x, DF).replay_fn(0)["costs"]
    assert l.verify(tests=["robust"], n_random=50, n_mc=50).info["slippage"] is True


def test_verify_cost_stress_scales_the_per_bar_slippage(store):
    g, S = {"fast": [3, 4, 6], "slow": [12, 16]}, _slip_bars(DF.height, 6)
    z = {"fee_bps": 0, "slippage_bps": 0}
    p = qb.sweep(sma_x, DF, g, name="pure", cost=z, slippage=S)  # only the per-bar part costs anything
    r1, r2, r3 = p.replay_fn(0), p.replay_fn(0, mult=2.0), p.replay_fn(0, mult=3.0)
    assert r1["costs"] > 0 and r2["costs"] == pytest.approx(2 * r1["costs"], rel=1e-12) and r3["costs"] == pytest.approx(3 * r1["costs"], rel=1e-12)
    a, b = qb.sweep(sma_x, DF, g, name="nf"), qb.sweep(sma_x, DF, g, name="ws", slippage=S)
    per_bar = lambda m: b.replay_fn(0, mult=m)["costs"] - a.replay_fn(0, mult=m)["costs"]  # same trades (no stops): the difference is exactly the per-bar part
    assert per_bar(1.0) > 0 and per_bar(2.0) == pytest.approx(2 * per_bar(1.0), rel=1e-9)
    kw = dict(tests=["robust", "random"], n_random=50, n_mc=50)
    vb, va = qb.verify(b, **kw), qb.verify(a, **kw)
    assert vb.info["slippage"] is True and vb.tests["cost_stress"].slippage is True and vb.tests["delay"].slippage is True
    assert va.info["slippage"] is False and va.tests["cost_stress"].slippage is False
    assert vb.tests["cost_stress"].sharpe[0] == pytest.approx(vb.info["sharpe"], rel=1e-9) and va.tests["cost_stress"].sharpe[0] == pytest.approx(va.info["sharpe"], rel=1e-9)
    tid = int(vb.target)
    assert vb.tests["cost_stress"].sharpe[1] == pytest.approx(b.replay_fn(tid, mult=2.0)["metrics"]["sharpe"], rel=1e-9)  # the stress = the replay with the slip array x2
    assert qb.verify(b.path, tests=["robust"], n_random=50, n_mc=50).info["slippage"] is True  # a bare store folder knows from meta.json


def test_sweep_slippage_nojit_equals_numba(store, tmp_path):
    """QB_NOJIT=1 (fresh process, pure Python) gives the same per-bar-slippage grid as the active mode."""
    if not jit.HAVE:
        pytest.skip("numba not active: compared from the numba side only")
    import os
    import subprocess
    import sys
    code = ("import sys, numpy as np; from bars import make; from qb import engine, nb\n"
            "def k(o, h, l, c, v, ts, a, b):\n"
            "    f, s = nb.sma(c, a), nb.sma(c, b)\n"
            "    return np.where((f == f) & (s == s), np.where(f > s, 1.0, -1.0), 0.0)\n"  # = sma_x of this file (0 in the warm-up)
            "arr = engine.arrays(make(1500, 3, step_ms=6 * 3_600_000)); s = np.random.default_rng(11).uniform(0, 6, 1500)\n"
            "out = [list(engine.simulate(k, 2, arr, (f, w), (0, 0.03, 0, 0), bps=5.0, slip=s)['metrics'].values()) for f in range(2, 8, 2) for w in (10, 18, 26)]\n"
            "np.save(sys.argv[1], np.array(out))\n")
    env = dict(os.environ, QB_NOJIT="1", PYTHONPATH=os.pathsep.join(p for p in sys.path if p))
    subprocess.run([sys.executable, "-c", code, str(tmp_path / "py.npy")], check=True, env=env, cwd=os.path.dirname(__file__))
    s = qb.sweep(sma_x, DF, {"fast": [2, 4, 6], "slow": [10, 18, 26]}, risk={"tp_pct": 0.03}, cost={"fee_bps": 5, "slippage_bps": 0}, slippage=np.random.default_rng(11).uniform(0, 6, DF.height), name="nj")
    cols = [m for m in engine.METRICS if m != "profit_factor"]  # inf is stored as null in the table
    py, tb = np.load(tmp_path / "py.npy"), s.table.collect().sort("id")
    np.testing.assert_allclose(py[:, [engine.METRICS.index(m) for m in cols]], tb.select(cols).to_numpy().astype(float), rtol=1e-9, atol=1e-12, equal_nan=True)

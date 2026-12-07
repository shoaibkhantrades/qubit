"""qb.ledger (Step Q2): append-only trial ledger in the sweep store root, one record per new sweep (idempotent by sweep id, none for bench / loaded / resumed
sweeps), manual trials, data vs all scope, torn last line, and the ledger-aware N of the Deflated Sharpe Ratio in qb.verify (trials=, ledger_scope=)."""
import json

import numpy as np
import pytest
from bars import make

pl = pytest.importorskip("polars")
import qb  # noqa: E402
from qb import engine, jit, ledger, nb, sweep as sw_mod  # noqa: E402

DF = make(1500, 3, step_ms=6 * 3_600_000)
GRID = {"fast": range(2, 8), "slow": range(10, 30, 4)}  # 30 variants
GRID_B = {"fast": range(2, 6), "slow": [12, 16, 20]}  # 12 variants
FP = dict(symbol="BTCUSDT", step_ms=3_600_000, first_ts=0, last_ts=1000, hash="h1")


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
    for k in ("QB_RUN_DIR", "QB_PROJECT"):
        monkeypatch.delenv(k, raising=False)
    return tmp_path / "sweeps"


def test_registered_and_isolated(store, tmp_path, monkeypatch):
    assert qb.ledger is ledger and ledger.path() == store / "trials.jsonl"
    t = ledger.table()
    assert t.height == 0 and t.columns == ["t", "kind", "sweep_id", "name", "kernel", "symbol", "step_ms", "first_ts", "last_ts", "data_hash", "n", "engine_version", "project", "script", "note"]
    ledger.add(5, "here")
    monkeypatch.setenv("QB_SWEEP_DIR", str(tmp_path / "other"))  # another store = another, empty ledger
    assert ledger.table().height == 0 and ledger.n_trials(scope="all") == 0
    monkeypatch.setenv("QB_SWEEP_DIR", str(store))
    assert ledger.n_trials(scope="all") == 5


def test_sweep_is_recorded_once_and_loading_does_not_count(store):
    a = qb.sweep(sma_x, DF, GRID, name="a")
    t = ledger.table()
    assert t.height == 1 and t["kind"][0] == "sweep" and t["sweep_id"][0] == a.meta["id"] and t["n"][0] == a.meta["variants"] == 30
    assert t["kernel"][0] == "sma_x" and t["name"][0] == "a" and t["step_ms"][0] == a.meta["data"]["step_ms"] and t["data_hash"][0] == a.meta["data"]["hash"]
    assert (t["first_ts"][0], t["last_ts"][0]) == (a.meta["data"]["first_ts"], a.meta["data"]["last_ts"]) and t["engine_version"][0] == str(engine.VERSION)
    assert t["project"][0] is None and t["script"][0] is None and t["t"][0]
    qb.sweep(sma_x, DF, GRID, name="a")  # finished sweep: loaded from disk, not a new trial
    qb.sweep_load(a.meta["id"])
    assert ledger.table().height == 1
    assert ledger.record_sweep(a.meta["id"], "a", "sma_x", a.meta["data"], 30, engine.VERSION) is False  # idempotent by sweep id
    qb.sweep(sma_x, DF, GRID_B, name="b")
    assert ledger.table().height == 2 and ledger.n_trials(scope="all") == 42


def test_resume_does_not_double_count(store, monkeypatch):
    real, calls = engine.make_chunk, [0]

    def flaky(f, k):
        run = real(f, k)

        def go(*a):
            calls[0] += 1
            if calls[0] == 5:  # 2 timing probes, chunks 0 and 1 saved, then "Stop"
                raise KeyboardInterrupt
            return run(*a)
        return go
    monkeypatch.setattr(sw_mod.engine, "make_chunk", flaky)
    with pytest.raises(KeyboardInterrupt):
        qb.sweep(sma_x, DF, GRID)
    assert ledger.table().height == 1  # recorded when the sweep started running
    monkeypatch.setattr(sw_mod.engine, "make_chunk", real)
    qb.sweep(sma_x, DF, GRID)  # resume of the already recorded id
    assert ledger.table().height == 1 and ledger.n_trials(scope="all") == 30


def test_bench_is_not_recorded(store):
    qb.sweep(sma_x, DF, GRID, bench=True)
    assert ledger.table().height == 0 and not (store / "trials.jsonl").exists()


def test_manual_add_and_validation(store, monkeypatch):
    r = ledger.add(30, "looked at 30 coins by hand")
    assert r["kind"] == "manual" and r["n"] == 30 and r["sweep_id"] is None
    t = ledger.table()
    assert t.height == 1 and t["note"][0] == "looked at 30 coins by hand" and t["n"][0] == 30 and t["symbol"][0] is None
    for bad in ((0, "x"), (2.5, "x"), (True, "x"), (3, ""), (3, "  "), (3, None)):
        with pytest.raises(ValueError, match="ledger.add"):
            ledger.add(*bad)
    monkeypatch.setenv("QB_RUN_DIR", str(store.parent / "run"))
    (store.parent / "run").mkdir()
    (store.parent / "run" / "meta.json").write_text(json.dumps({"id": 1, "path": "examples/x.py"}), "utf-8")
    monkeypatch.setenv("QB_PROJECT", "proj")
    ledger.add(1, "with run")
    assert ledger.table()["script"][1] == "examples/x.py" and ledger.table()["project"][1] == "proj"


def test_scope_data_vs_all(store):
    ledger.record_sweep("a", None, "k", FP, 100, 1)
    ledger.record_sweep("b", None, "k", {**FP, "first_ts": 2000, "last_ts": 3000}, 50, 1)  # same data, later period: no overlap
    ledger.record_sweep("c", None, "k", {**FP, "symbol": "ETHUSDT", "hash": "h2"}, 7, 1)  # other symbol
    ledger.record_sweep("d", None, "k", {**FP, "step_ms": 60_000}, 9, 1)  # other step
    ledger.record_sweep("e", None, "k", {**FP, "symbol": None, "hash": "h3"}, 11, 1)  # no symbol: matched by data hash only
    q = dict(symbol="BTCUSDT", step_ms=3_600_000, first_ts=500, last_ts=1500)
    assert ledger.n_trials(**q) == 100 and ledger.n_trials(**q, exclude_sweep_id="a") == 0
    assert ledger.n_trials(**{**q, "first_ts": 0, "last_ts": 9999}) == 150  # range overlaps both periods
    assert ledger.n_trials(None, 3_600_000, 0, 1000, data_hash="h3") == 11 and ledger.n_trials(None, 3_600_000, 0, 1000, data_hash="h1") == 100
    assert ledger.n_trials(scope="all") == 177 and ledger.n_trials(**q, scope="all") == 177
    ledger.add(30, "any data")
    ledger.add(4, "eth only", symbol="ETHUSDT")
    assert ledger.n_trials(**q) == 130 and ledger.n_trials("ETHUSDT", 3_600_000, 0, 1000) == 7 + 30 + 4 and ledger.n_trials(scope="all") == 211
    s = ledger.summary(**q)
    assert s["n_trials"] == 130 and s["sweeps"] == 1 and s["manual_trials"] == 30 and s["sweep_trials"] == 100 and s["records"] == 2 and s["label"] == "BTCUSDT 1h"
    with pytest.raises(ValueError, match="scope"):
        ledger.n_trials(scope="nope")


def test_torn_last_line_is_ignored_and_does_not_corrupt_the_next_record(store):
    ledger.add(3, "one")
    with open(ledger.path(), "ab") as f:
        f.write(b'{"t": "x", "kind": "sw')  # crash in the middle of a write
    assert ledger.table().height == 1 and ledger.n_trials(scope="all") == 3
    ledger.add(4, "two")
    assert ledger.table().height == 2 and ledger.n_trials(scope="all") == 7
    assert ledger.path().read_bytes().endswith(b"\n") and ledger.path().read_bytes().count(b"\n") == 3


@pytest.fixture
def two(store):
    a = qb.sweep(sma_x, DF, GRID, name="a")
    v1 = qb.verify(a, tests=["dsr"])  # only sweep a exists in the ledger: nothing extra
    b = qb.sweep(sma_x, DF, GRID_B, name="b")
    return a, b, v1


def test_verify_counts_the_other_sweep(two):
    a, b, v1 = two
    assert v1.tests["dsr"].n_trials == 30 and v1.info["n_trials_ledger_extra"] == 0 and not any("DSR counts" in r for r in v1.reasons)
    v2 = qb.verify(a, tests=["dsr"])
    d = v2.tests["dsr"]
    assert d.n_trials == 42 and v2.info["n_trials_sweep"] == 30 and v2.info["n_trials_ledger_extra"] == 12 and v2.info["n_trials_total"] == 42 and v2.info["n_trials"] == 30
    assert d.dsr <= v1.tests["dsr"].dsr and d.sr0_ann >= v1.tests["dsr"].sr0_ann and d.var_sr == pytest.approx(v1.tests["dsr"].var_sr)  # same dispersion, bigger N
    line = next(r for r in v2.reasons if r.startswith("DSR counts"))
    assert "N=42" in line and "this sweep 30" in line and "12 other trials" in line and v2.reasons.index(line) == 1 and len(v2.reasons) <= 6
    assert v2.facts()["n_trials_total"] == 42 and v2.facts()["n_trials_ledger_extra"] == 12


def test_trials_none_reproduces_the_old_dsr_exactly(two):
    a, b, v1 = two
    v0 = qb.verify(a, tests=["dsr"], trials=None)
    assert v0.tests["dsr"].dsr == v1.tests["dsr"].dsr and v0.tests["dsr"].n_trials == 30 and v0.tests["dsr"].sr0_ann == v1.tests["dsr"].sr0_ann
    assert v0.info["n_trials_ledger_extra"] == 0 and v0.info["n_trials_total"] == 30 and not any("DSR counts" in r for r in v0.reasons)
    assert v0.reasons == v1.reasons


def test_trials_int_and_scope(two):
    a, b, _ = two
    assert qb.verify(a, tests=["dsr"], trials=100).tests["dsr"].n_trials == 100  # max(rows, int)
    assert qb.verify(a, tests=["dsr"], trials=10).tests["dsr"].n_trials == 30
    ledger.add(20, "other coins", symbol="ETHUSDT")
    assert qb.verify(a, tests=["dsr"]).tests["dsr"].n_trials == 42  # scope "data": another symbol does not count
    v = qb.verify(a, tests=["dsr"], ledger_scope="all")
    assert v.tests["dsr"].n_trials == 62 and "any data" in next(r for r in v.reasons if r.startswith("DSR counts"))
    ledger.add(8, "any coin by hand")  # no symbol = counts for every dataset
    assert qb.verify(a, tests=["dsr"]).tests["dsr"].n_trials == 50
    for bad in (dict(trials="x"), dict(trials=0), dict(trials=True), dict(trials=1.5), dict(ledger_scope="nope")):
        with pytest.raises(ValueError, match="trials must be"):
            qb.verify(a, tests=["dsr"], **bad)


def test_other_data_does_not_count(store):
    a = qb.sweep(sma_x, DF, GRID, name="a")
    qb.sweep(sma_x, make(1500, 5, step_ms=6 * 3_600_000), GRID_B, name="other data")  # other content hash and no symbol: not the same data
    assert qb.verify(a, tests=["dsr"]).tests["dsr"].n_trials == 30
    assert qb.verify(a, tests=["dsr"], ledger_scope="all").tests["dsr"].n_trials == 42


def test_single_backtest_reads_the_ledger_but_stays_capped_at_warn(store):
    df = make(2400, 4).with_columns(symbol=pl.lit("BTCUSDT"))
    ts = df["ts"].dt.epoch("ms").to_numpy()
    ledger.record_sweep("z", None, "k", dict(symbol="BTCUSDT", step_ms=int(np.median(np.diff(ts))), first_ts=int(ts[0]), last_ts=int(ts[-1]), hash="zz"), 500, 1)
    bt = qb.backtest(df, position=np.repeat(np.random.default_rng(1).choice([-1.0, 0.0, 1.0], 2400 // 24 + 1), 24)[:2400], price="open")
    v = qb.verify(bt, data=df, tests=["robust"])
    assert v.verdict in ("WARN", "FAIL") and not v.sweep and v.info["n_trials_ledger_extra"] == 500 and v.info["n_trials_total"] == 501 and "dsr" not in v.tests
    assert "500 other trials on BTCUSDT" in v.reasons[1] and "one pick out of 501" in v.reasons[1]
    assert qb.verify(bt, data=df, tests=["robust"], trials=None).info["n_trials_ledger_extra"] == 0

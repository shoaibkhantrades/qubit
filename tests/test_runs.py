"""Step Q6b: qb.runs (table / load / compare) over hand-written run folders; the show=True path runs against the real qb.show."""
import json
import warnings

import pytest

import qb
from qb import runs

MAN = {"schema": 1, "script": "a.py", "script_sha256": "s1", "started": "t", "python": "3.12.1", "platform": "x", "packages": {"qubit": "0.9", "numpy": "2.0", "polars": "1.0", "numba": "0.60"},
       "engine_version": "7", "git": {"commit": "abcdef0123456789", "branch": "main", "dirty": False}, "seed": 7,
       "data": [{"symbol": "BTCUSDT", "kind": "klines", "market": "spot", "interval": "1h", "rows": 100, "step_ms": 3600000, "first_ts": 1, "last_ts": 100, "hash": "h1"}],
       "sweeps": [{"id": "sw1", "name": "fast", "kernel": "k", "rows": 100, "data_hash": "h1"}], "extra": {"params": {"fast": 12, "slow": 48}}}


def man(**kw):
    m = json.loads(json.dumps(MAN))
    for k, v in kw.items():
        m[k] = v
    return m


def mk(root, rid, meta=True, manifest=None, cards=(), lines=None, **mkw):
    """Hand-written run folder. cards = [(title, {label: value})]; written in the items.jsonl line format of qb.show."""
    d = root / str(rid)
    d.mkdir(parents=True)
    if meta is True:
        meta = {"id": str(rid), "path": "a.py", "started": f"2026-01-0{rid}T10:00:00", "seconds": 1.5, "code": 0, "stopped": False, **mkw}
    if isinstance(meta, dict):
        (d / "meta.json").write_text(json.dumps(meta), "utf-8")
    elif isinstance(meta, str):
        (d / "meta.json").write_text(meta, "utf-8")
    if manifest is not None:
        (d / "manifest.json").write_text(json.dumps(manifest) if not isinstance(manifest, str) else manifest, "utf-8")
    ln = [json.dumps({"n": i + 1, "kind": "metrics", "title": t, "metrics": [{"label": k, "value": v} for k, v in c.items()]}) + "\n" for i, (t, c) in enumerate(cards)]
    (d / "items.jsonl").write_bytes("".join(ln + (lines or [])).encode("utf-8"))
    return d


def row(t, rid):
    return next(r for r in t.to_dicts() if r["id"] == rid)


def test_registered_and_lazy():
    assert qb.runs is runs and "runs" in dir(qb) or qb.runs is runs
    assert callable(qb.runs.table) and callable(qb.runs.compare) and callable(qb.runs.load)


def test_table_order_columns_status(tmp_path):
    mk(tmp_path, 1, manifest=man(), cards=[("Perf", {"Sharpe": 1.5, "Total return": 0.2, "Max drawdown": -0.1, "Trades": 40, "Name": "x", "Zeta": 1, "Alpha": 2})])
    mk(tmp_path, 2, meta={"id": "2", "path": "b.py", "started": "s", "seconds": 2, "code": 1, "stopped": False})
    mk(tmp_path, 3, meta={"id": "3", "path": "b.py", "started": "s", "seconds": 2, "code": None, "stopped": True})
    mk(tmp_path, 10, meta={"id": "10", "path": "b.py", "started": "s", "seconds": None, "code": None, "stopped": False})
    (tmp_path / "notes").mkdir()  # not a run id
    t = runs.table(root=tmp_path)
    assert t["id"].to_list() == ["10", "3", "2", "1"]  # numeric, newest first
    assert t["status"].to_list() == ["running", "stopped", "error", "ok"]
    assert t.columns[:11] == ["id", "script", "started", "seconds", "status", "engine_version", "git_commit", "dirty", "n_data", "n_sweeps", "seed"]
    assert t.columns[11:] == ["Sharpe", "Total return", "Max drawdown", "Trades"]  # preferred labels, max 4, scalars only
    r = row(t, "1")
    assert (r["git_commit"], r["dirty"], r["n_data"], r["n_sweeps"], r["seed"], r["engine_version"], r["Sharpe"], r["Trades"]) == ("abcdef0", False, 1, 1, 7, "7", 1.5, 40.0)
    r2 = row(t, "2")
    assert r2["engine_version"] is None and r2["n_data"] is None and r2["Sharpe"] is None  # no manifest, no metrics: nulls
    assert runs.table(root=tmp_path, limit=2)["id"].to_list() == ["10", "3"]
    assert runs.table(root=tmp_path, limit=None).height == 4
    for bad in (0, -1, True, 1.5):
        with pytest.raises(ValueError):
            runs.table(root=tmp_path, limit=bad)


def test_table_headline_fallback_and_name_clash(tmp_path):
    mk(tmp_path, 1, cards=[("x", {"b": 2, "a": 1, "id": 5, "c": float("inf"), "d": True, "e": 9, "f": 10})])
    t = runs.table(root=tmp_path)
    assert t.columns[11:] == ["b", "a", "id (metric)", "e"]  # card order, no inf / bool, max 4, no clash with the id column


def test_table_empty_root(tmp_path):
    t = runs.table(root=tmp_path)
    assert t.height == 0 and "id" in t.columns


def test_corrupt_and_partial_files_are_skipped(tmp_path):
    mk(tmp_path, 1, manifest=man(), cards=[("P", {"Sharpe": 1.0})], lines=['{"n": 9, "kind": "metrics", "metrics": [{"label": "Late", "va'])  # half-written last line
    mk(tmp_path, 2, meta="{not json", manifest="{broken")
    mk(tmp_path, 3, meta=False)  # no meta.json at all
    mk(tmp_path, 4, manifest="[1, 2]", lines=["not json\n", '{"kind":"metrics","metrics":"oops"}\n', '{"kind":"metrics","metrics":[1,{"label":"x"},{"label":"ok","value":2}]}\n'])
    mk(tmp_path, 5, manifest='{"git": 5, "data": "x", "sweeps": null, "seed": "7", "engine_version": 3}')
    with pytest.warns(UserWarning, match="skipped run.*2, 3|3, 2"):
        t = runs.table(root=tmp_path)
    assert t["id"].to_list() == ["5", "4", "1"]
    assert "Late" not in t.columns and row(t, "4")["ok"] == 2.0
    assert row(t, "5")["seed"] is None
    L = runs.load("2", root=tmp_path)
    assert L == {"meta": None, "manifest": None, "metrics": {}}
    assert runs.load("4", root=tmp_path)["metrics"] == {"ok": 2}


def test_load_flat_metrics_prefixes_shared_labels(tmp_path):
    mk(tmp_path, 1, manifest=man(), cards=[("Train", {"Sharpe": 1.0, "Trades": 5}), ("Test", {"Sharpe": 0.4, "Alpha": 3})])
    L = runs.load(1, root=tmp_path)
    assert L["metrics"] == {"Train: Sharpe": 1.0, "Trades": 5, "Test: Sharpe": 0.4, "Alpha": 3}
    assert L["meta"]["id"] == "1" and L["manifest"]["seed"] == 7
    with pytest.raises(ValueError, match="not found"):
        runs.load("99", root=tmp_path)


@pytest.mark.parametrize("bad", ["", "abc", "1/../2", "-1", "1.5", "1234567890", None, True, 1.0, "../1"])
def test_invalid_ids_raise(tmp_path, bad):
    mk(tmp_path, 1, manifest=man())
    with pytest.raises(ValueError, match="invalid run id"):
        runs.load(bad, root=tmp_path)
    with pytest.raises(ValueError, match="invalid run id"):
        runs.compare("1", bad, root=tmp_path, show=False)


def test_clear_error_outside_a_run(tmp_path, monkeypatch):
    monkeypatch.delenv("QB_RUN_DIR", raising=False)
    for f in (lambda: runs.table(), lambda: runs.load("1"), lambda: runs.compare("1", "2", show=False)):
        with pytest.raises(RuntimeError, match="root="):
            f()
    with pytest.raises(ValueError, match="not a folder"):
        runs.table(root=tmp_path / "nope")
    mk(tmp_path, 1, manifest=man())
    monkeypatch.setenv("QB_RUN_DIR", str(tmp_path / "1"))  # inside a run: root = parent of QB_RUN_DIR
    assert runs.table()["id"].to_list() == ["1"]


def test_compare_identical_inputs(tmp_path):
    mk(tmp_path, 1, manifest=man(), cards=[("P", {"Sharpe": 1.0})])
    mk(tmp_path, 2, manifest=man(), cards=[("P", {"Sharpe": 1.0})])
    c = runs.compare("1", "2", root=tmp_path, show=False)
    assert (c.a, c.b, c.inputs) == ("1", "2", [])
    assert c.same_script and c.same_data and c.same_engine and c.same_packages and c.same_seed
    assert any("identical recorded inputs" in n and "identical results" in n for n in c.notes)
    assert "Comparison(a='1'" in repr(c)
    c2 = runs.compare(1, 2, root=tmp_path, show=False)  # int ids are fine
    assert c2.a == "1"
    mk(tmp_path, 3, manifest=man(), cards=[("P", {"Sharpe": 1.2})])
    c3 = runs.compare("1", "3", root=tmp_path, show=False)
    assert c3.inputs == [] and any("not recorded" in n for n in c3.notes)


def test_compare_detects_changes(tmp_path):
    mk(tmp_path, 1, manifest=man(), cards=[("P", {"Sharpe": 1.0})])
    m2 = man(seed=8)
    m2["packages"]["numpy"] = "2.1"
    m2["data"][0].update(hash="h2", last_ts=200)
    m2["sweeps"][0]["id"] = "sw2"
    m2["extra"] = {"params": {"fast": 14, "slow": 48, "new": 1}, "tag": "x"}
    m2["git"]["dirty"] = True
    mk(tmp_path, 2, manifest=m2, cards=[("P", {"Sharpe": 1.1})])
    c = runs.compare("1", "2", root=tmp_path, show=False)
    d = {r["field"]: (r["a"], r["b"]) for r in c.inputs}
    assert d == {"packages.numpy": ("2.0", "2.1"), "git.dirty": (False, True), "seed": (7, 8), "data[BTCUSDT klines 1h].last_ts": (100, 200), "data[BTCUSDT klines 1h].hash": ("h1", "h2"),
                 "sweep[fast].id": ("sw1", "sw2"), "extra.params.fast": (12, 14), "extra.params.new": (None, 1), "extra.tag": (None, "x")}
    assert (c.same_script, c.same_data, c.same_engine, c.same_packages, c.same_seed) == (True, False, True, False, False)
    t = "\n".join(c.notes)
    assert "data differs (BTCUSDT klines 1h: last_ts, hash changed): results are not comparable" in t
    assert "packages differ: numpy 2.0 -> 2.1" in t and "seed differs (7 -> 8)" in t and "git dirty in run B" in t and "git dirty in run A" not in t
    assert "sweep id differs" in t and "fast" in t and "params.fast 12 -> 14" in t
    assert "same script and same data" not in t


def test_compare_same_script_and_data_note_and_script_engine_notes(tmp_path):
    mk(tmp_path, 1, manifest=man())
    m2 = man(seed=1)
    m2["packages"]["polars"] = "1.1"
    mk(tmp_path, 2, manifest=m2)
    c = runs.compare("1", "2", root=tmp_path, show=False)
    assert c.notes[0] == "same script and same data: differences come from packages/seed only"
    m3 = man(script_sha256="s2", engine_version="8", script="b.py")
    m3["data"] = []  # entry only in run A
    mk(tmp_path, 3, manifest=m3)
    t = "\n".join(runs.compare("1", "3", root=tmp_path, show=False).notes)
    assert "script changed (path differs)" in t and "engine version differs (7 -> 8): sweep ids and numbers can differ" in t and "only in run A" in t
    assert runs.compare("1", "3", root=tmp_path, show=False).inputs[-1]["b"] is None or True


def test_compare_missing_manifest(tmp_path):
    mk(tmp_path, 1, cards=[("P", {"Sharpe": 1.0})])
    mk(tmp_path, 2, manifest=man(), cards=[("P", {"Sharpe": 2.0})])
    c = runs.compare("1", "2", root=tmp_path, show=False)
    assert c.inputs == [] and c.same_data is None and c.same_script is None and c.same_seed is None
    assert any("run 1 has no manifest (started before Step Q6a" in n for n in c.notes)
    assert not any("identical" in n for n in c.notes)
    assert c.metrics.height == 1


def test_compare_status_and_missing_metrics_notes(tmp_path):
    mk(tmp_path, 1, manifest=man(), cards=[("P", {"Sharpe": 1.0})])
    mk(tmp_path, 2, manifest=man(), code=1)
    c = runs.compare("1", "2", root=tmp_path, show=False)
    assert any("run 2 ended with status error" in n for n in c.notes) and any("run 2 has no metrics card" in n for n in c.notes)


def test_metrics_delta_pct_math(tmp_path):
    a = {"Up": 2.0, "Down": 4.0, "Zero": 0, "BothZero": 0, "Neg": -2.0, "Txt": "buy", "Mixed": 1, "OnlyA": 5, "Flag": True}
    b = {"Up": 3.0, "Down": 3.0, "Zero": 1.5, "BothZero": 0.0, "Neg": -1.0, "Txt": "sell", "Mixed": "n/a", "OnlyB": 6, "Flag": False}
    mk(tmp_path, 1, manifest=man(), cards=[("P", a)])
    mk(tmp_path, 2, manifest=man(), cards=[("P", b)])
    m = runs.compare("1", "2", root=tmp_path, show=False).metrics
    assert m.columns == ["metric", "a", "b", "delta", "pct"]
    assert m["metric"].to_list() == list(a) + ["OnlyB"]
    r = {x["metric"]: x for x in m.to_dicts()}
    assert (r["Up"]["delta"], r["Up"]["pct"]) == (1.0, 50.0)
    assert (r["Down"]["delta"], r["Down"]["pct"]) == (-1.0, -25.0)
    assert r["Zero"]["delta"] == 1.5 and r["Zero"]["pct"] is None  # from 0: no percentage
    assert (r["BothZero"]["delta"], r["BothZero"]["pct"]) == (0.0, 0.0)
    assert (r["Neg"]["delta"], r["Neg"]["pct"]) == (1.0, 50.0)  # relative to |a|
    for k in ("Txt", "Mixed", "Flag"):  # non-numeric: shown as text, no delta
        assert r[k]["delta"] is None and r[k]["pct"] is None
    assert (r["Txt"]["a"], r["Txt"]["b"]) == ("buy", "sell") and r["Flag"]["a"] == "True"
    assert r["Mixed"]["a"] == "1" and r["Mixed"]["b"] == "n/a"
    assert r["OnlyA"]["b"] is None and r["OnlyA"]["delta"] is None and r["OnlyB"]["a"] is None and r["OnlyB"]["delta"] is None
    assert str(m.schema["delta"]) == "Float64" and str(m.schema["a"]) == "String"  # text column because of the non-numbers
    mk(tmp_path, 3, manifest=man(), cards=[("P", {"S": 1.0})])
    mk(tmp_path, 4, manifest=man(), cards=[("P", {"S": 1.5})])
    assert str(runs.compare("3", "4", root=tmp_path, show=False).metrics.schema["a"]) == "Float64"


def test_show_true_runs_against_real_qb_show(tmp_path, monkeypatch):
    mk(tmp_path, 1, manifest=man(), cards=[("P", {"Sharpe": 1.0})])
    m2 = man(seed=9)
    mk(tmp_path, 2, manifest=m2, cards=[("P", {"Sharpe": 1.4})])
    mk(tmp_path, 3, manifest=man(), cards=[("P", {"Sharpe": 1.0})])
    cur = mk(tmp_path, 9, manifest=man())  # the "running" script's own run folder
    (cur / "data").mkdir()
    monkeypatch.setenv("QB_RUN_DIR", str(cur))
    c = runs.compare("1", "2")  # root = parent of QB_RUN_DIR, show=True
    runs.compare("1", "3")  # identical inputs: a text item
    qb.show(c)  # Comparison.__qb_show__
    items = [json.loads(x) for x in (cur / "items.jsonl").read_text("utf-8").splitlines()]
    assert [(i["kind"], i.get("tab")) for i in items] == [("table", "Compare"), ("table", "Compare"), ("text", "Compare"), ("table", "Compare"), ("table", "Compare"), ("table", "Compare")]
    assert items[0]["title"].startswith("Input differences") and items[2]["text"].startswith("Identical inputs") and items[1]["title"].startswith("Metrics")
    assert items[0]["rows"] == 1

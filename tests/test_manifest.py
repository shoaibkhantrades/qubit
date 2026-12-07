"""Q6a: per-run reproducibility manifest (qb/manifest.py), qb.seed, and the qb.load / qb.sweep hooks."""
import getpass, json, os, platform, random, shutil, subprocess, sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pytest

import qb
from qb import manifest as mf

ROOT = Path(__file__).resolve().parents[1]
KEYS = {"schema", "run", "script", "script_sha256", "started", "python", "platform", "packages", "engine_version", "git", "seed", "data", "sweeps", "extra"}


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.delenv("QB_RUN_DIR", raising=False)
    monkeypatch.delenv("QB_RUN_ID", raising=False)
    old = {k: (v.copy() if isinstance(v, (list, dict)) else v) for k, v in mf._S.items()}
    mf._S.update(seed=None, data=[], sweeps=[], extra={})
    yield
    mf._S.update(old)


def test_manifest_keys_and_schema():
    m = qb.manifest()  # the module is callable
    assert set(m) == KEYS and m["schema"] == 1 and set(mf.manifest()) == KEYS
    assert set(m["packages"]) == {"qubit", "numpy", "polars", "numba"} and m["packages"]["numpy"] == np.__version__
    assert m["python"] == platform.python_version() and m["engine_version"] is not None
    datetime.fromisoformat(m["started"])
    assert m["run"] is None and m["seed"] is None and m["data"] == [] and m["sweeps"] == [] and m["extra"] == {}
    assert m["git"] is None or set(m["git"]) == {"commit", "branch", "dirty"}
    assert m["script"] is None or not os.path.isabs(m["script"])
    assert m["script_sha256"] is None or len(m["script_sha256"]) == 64
    json.dumps(m)


def test_run_id_from_env(monkeypatch, tmp_path):
    monkeypatch.setenv("QB_RUN_DIR", str(tmp_path / "20260101-abc"))
    assert mf.manifest()["run"] == "20260101-abc"
    monkeypatch.setenv("QB_RUN_ID", "r42")
    assert mf.manifest()["run"] == "r42"


def test_seed_reproducible_and_recorded():
    g1 = qb.seed(7)
    a = (random.random(), float(np.random.rand()), float(g1.random()))
    g2 = qb.seed(7)
    b = (random.random(), float(np.random.rand()), float(g2.random()))
    assert a == b and isinstance(g2, np.random.Generator) and qb.manifest()["seed"] == 7
    qb.seed(8)
    assert qb.manifest()["seed"] == 8


def test_note_writes_atomically_and_rewrites(monkeypatch, tmp_path):
    monkeypatch.setenv("QB_RUN_DIR", str(tmp_path))
    mf.note("data", symbol="BTCUSDT", kind="klines", rows=3)
    p = tmp_path / "manifest.json"
    j1 = json.loads(p.read_text("utf-8"))
    assert set(j1) == KEYS and j1["data"] == [{"symbol": "BTCUSDT", "kind": "klines", "rows": 3}]
    mf.note("seed", seed=5)
    j2 = json.loads(p.read_text("utf-8"))
    assert j2["seed"] == 5 and j2["data"] == j1["data"]
    assert [f.name for f in tmp_path.iterdir()] == ["manifest.json"], "no temp file left behind"


def test_failed_replace_leaves_old_file_and_no_tmp(monkeypatch, tmp_path):
    monkeypatch.setenv("QB_RUN_DIR", str(tmp_path))
    mf.note("seed", seed=1)
    before = (tmp_path / "manifest.json").read_text("utf-8")

    def boom(*a, **k):
        raise OSError("disk")
    monkeypatch.setattr(os, "replace", boom)
    mf.note("seed", seed=2)  # must not raise
    monkeypatch.undo()
    assert (tmp_path / "manifest.json").read_text("utf-8") == before and [f.name for f in tmp_path.iterdir()] == ["manifest.json"]


def test_duplicates_and_cap():
    for _ in range(3):
        mf.note("data", symbol="X", rows=1)
    assert len(mf.manifest()["data"]) == 1
    for i in range(300):
        mf.note("data", symbol=f"S{i}")
    assert len(mf.manifest()["data"]) == mf.CAP == 200
    for i in range(300):
        mf.note("sweep", id=f"id{i}", name=None)
    assert len(mf.manifest()["sweeps"]) == 200
    mf.note("bogus", a=1)  # unknown kind: ignored, no error
    mf.note("sweep", id="id0", name="renamed")  # same id: replaced, not appended
    sw = mf.manifest()["sweeps"]
    assert len(sw) == 200 and sw[0]["name"] == "renamed"


def test_reentrancy_guard(monkeypatch):
    calls = []
    real = mf._write
    monkeypatch.setenv("QB_RUN_DIR", "unused")
    monkeypatch.setattr(mf, "_write", lambda rd: (calls.append(rd), mf.note("seed", seed=99), real(rd)))
    mf.note("seed", seed=1)
    assert len(calls) == 1 and mf.manifest()["seed"] == 1  # the nested note was dropped


def test_add_validation():
    mf.add(params={"fast": 12, "slow": (48, 96)})
    assert mf.manifest()["extra"] == {"params": {"fast": 12, "slow": [48, 96]}}
    mf.add(note="x")
    assert set(mf.manifest()["extra"]) == {"params", "note"}
    before = mf.manifest()["extra"]
    for bad in ({"s": {1, 2}}, {"o": object()}, {"n": float("nan")}, {"big": "x" * 10_001}):
        with pytest.raises(ValueError):
            mf.add(**bad)
    with pytest.raises(ValueError):
        mf.add()
    assert mf.manifest()["extra"] == before, "a rejected add stores nothing"
    qb.manifest.add(ok=1)


def test_unwritable_run_dir_never_raises(monkeypatch, tmp_path):
    f = tmp_path / "afile"
    f.write_text("x")
    for d in (tmp_path / "missing" / "dir", f):  # missing folder; a file where the folder should be
        monkeypatch.setenv("QB_RUN_DIR", str(d))
        mf.note("seed", seed=3)
        mf.note("data", symbol="Y")
    assert mf.manifest()["seed"] == 3  # still recorded in memory
    assert not (tmp_path / "missing").exists()


def _git(*a, cwd):
    return subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *a], cwd=cwd, capture_output=True, text=True, check=True)


def test_git_none_outside_repo_and_shape_inside(tmp_path):
    if shutil.which("git") is None:
        pytest.skip("git not installed")
    plain = tmp_path / "plain"
    plain.mkdir()
    assert mf._git_root(plain) is None and mf._git(plain) is None  # a plain tmp folder is not in a repo
    repo = tmp_path / "repo"
    (repo / "sub").mkdir(parents=True)
    _git("init", "-q", cwd=repo)
    assert mf._git_root(repo / "sub" / "x.py") == repo
    _git("commit", "--allow-empty", "-q", "-m", "x", cwd=repo)
    g = mf._git(repo)
    assert set(g) == {"commit", "branch", "dirty"} and len(g["commit"]) in (40, 64) and g["dirty"] is False and g["branch"]
    (repo / "new.txt").write_text("x")
    assert mf._git(repo)["dirty"] is True


def test_no_environment_or_personal_paths_in_json(monkeypatch, tmp_path):
    monkeypatch.setenv("QB_SECRET_SENTINEL", "s3cr3t-value-123")
    monkeypatch.setenv("QB_RUN_DIR", str(tmp_path))
    mf.note("data", symbol="BTCUSDT", kind="klines")
    mf.note("seed", seed=1)
    text = (tmp_path / "manifest.json").read_text("utf-8") + json.dumps(mf.manifest())
    assert "s3cr3t-value-123" not in text and "QB_SECRET_SENTINEL" not in text and "QB_RUN_DIR" not in text
    home = str(Path.home())
    for h in (home, home.replace("\\", "/"), json.dumps(home)[1:-1]):
        assert h not in text
    assert str(tmp_path) not in text and str(ROOT) not in text
    try:
        user = getpass.getuser()
    except Exception:
        user = ""
    if len(user) >= 5:
        assert user not in text
    assert not os.path.isabs(mf.manifest()["script"] or "x")


def test_load_hook_records_one_entry(monkeypatch, tmp_path):
    monkeypatch.setenv("QB_RUN_DIR", str(tmp_path))  # a Qubit run: the klines hash is computed
    from qb.data import store
    import polars as pl
    df = qb.data.synthetic(500).with_columns(symbol=pl.lit("SYNUSDT"))
    monkeypatch.setattr(store, "load", lambda *a, **k: df)
    r1, r2 = qb.load("SYNUSDT", "1m"), qb.load("SYNUSDT", "1m")
    assert r1 is df and r2 is df
    d = qb.manifest()["data"]
    assert len(d) == 1 and d[0]["symbol"] == "SYNUSDT" and d[0]["kind"] == "klines" and d[0]["interval"] == "1m"
    from qb.sweep import _data
    fp = _data(df)[1]  # the same fingerprint code the sweep uses
    assert {k: d[0][k] for k in ("rows", "step_ms", "first_ts", "last_ts", "hash")} == {k: fp[k] for k in ("rows", "step_ms", "first_ts", "last_ts", "hash")}
    monkeypatch.setattr(store, "load", lambda *a, **k: df.head(10))
    qb.load("SYNUSDT", "1m", start="2020-01-01")  # a different slice is a different entry
    assert len(qb.manifest()["data"]) == 2


def test_load_hook_failure_never_breaks_load(monkeypatch):
    from qb.data import store
    df = qb.data.synthetic(50)
    monkeypatch.setattr(store, "load", lambda *a, **k: df)
    monkeypatch.setattr(mf, "note", lambda *a, **k: 1 / 0)
    assert qb.load("X") is df  # frame() swallows the error


@qb.kernel
def _mk(o, h, l, c, v, ts, w):
    n = len(c)
    pos = np.zeros(n)
    w = int(w)
    for i in range(w + 1, n):
        pos[i] = 1.0 if c[i - 1] > c[i - 1 - w] else -1.0
    return pos


def test_sweep_hook_one_entry_and_idempotent(monkeypatch, tmp_path):
    monkeypatch.setenv("QB_SWEEP_DIR", str(tmp_path / "sweeps"))
    df = qb.data.synthetic(400)
    sw = qb.sweep(_mk, df, grid={"w": [2, 3]}, name="mfsweep")
    s = qb.manifest()["sweeps"]
    assert len(s) == 1 and s[0]["id"] == sw.meta["id"] and s[0]["name"] == "mfsweep" and s[0]["kernel"] == "_mk"
    assert s[0]["rows"] == sw.meta["data"]["rows"] and s[0]["data_hash"] == sw.meta["data"]["hash"]
    qb.sweep(_mk, df, grid={"w": [2, 3]}, name="mfsweep")  # finished sweep: loaded, same id
    qb.sweep_load("mfsweep")
    assert len(qb.manifest()["sweeps"]) == 1
    assert sw.meta["id"] == qb.sweep(_mk, df, grid={"w": [2, 3]}, name="other").meta["id"], "ids do not depend on the manifest or the name"


def test_import_qb_stays_light():
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    for code in ("import sys, qb", "import sys, qb; qb.seed(1); qb.manifest.add(a=1); qb.manifest()"):  # git is only run on the first manifest build, never at import
        r = subprocess.run([sys.executable, "-c", code + "; sys.exit(sum(m in sys.modules for m in ('numba', 'polars')))"], cwd=ROOT, capture_output=True, text=True, env=env)
        assert r.returncode == 0, (code, r.stderr)

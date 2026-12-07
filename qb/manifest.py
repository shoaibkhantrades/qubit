"""qb.manifest: per-run reproducibility manifest (docs/CLAUDE.md "Run protocol" > manifest.json). Records what a run used (script hash, data fingerprints, sweep ids,
seed, package versions, git state) in memory and, inside Qubit, in `<QB_RUN_DIR>/manifest.json` (atomic rewrite, never raises). `qb.manifest()` returns the dict,
`qb.manifest.add(**fields)` attaches your own JSON notes, `qb.seed(n)` seeds random + numpy and is recorded. Everything is lazy: nothing heavy at `import qb`."""
import hashlib
import json
import os
import platform
import random
import subprocess
import sys
import threading
import types
from datetime import datetime, timezone
from pathlib import Path

SCHEMA, CAP, EXTRA_MAX = 1, 200, 10_000  # manifest schema; max entries per list; max bytes of serialized `extra`
_STARTED = datetime.now(timezone.utc).isoformat(timespec="seconds")
_LK, _TL = threading.RLock(), threading.local()
_S = {"seed": None, "data": [], "sweeps": [], "extra": {}}
_EV = []  # engine version, once
_STATIC = {}  # script / git / packages: computed once (git is run once, on first use)


def _script():
    """(abs path or None) of the running script: __main__.__file__, else sys.argv[0]."""
    for c in (getattr(sys.modules.get("__main__"), "__file__", None), sys.argv[0] if sys.argv else None):
        try:
            if c and Path(c).is_file():
                return Path(c).resolve()
        except (OSError, ValueError):
            pass
    return None


def _git_root(p):
    d = p if p.is_dir() else p.parent
    for _ in range(7):  # the script's folder + up to 6 parents
        if (d / ".git").exists():
            return d
        if d.parent == d:
            break
        d = d.parent
    return None


def _git(root):
    """{"commit", "branch", "dirty"} or None. Local read-only git calls (3 s each, stdout only); any failure -> None."""
    def run(*a):
        r = subprocess.run(["git", "--no-optional-locks", "-C", str(root), *a], capture_output=True, text=True, timeout=3, stdin=subprocess.DEVNULL,
                           env={**os.environ, "GIT_TERMINAL_PROMPT": "0"}, **({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}))
        if r.returncode:
            raise OSError(a)
        return r.stdout.strip()
    try:
        return {"commit": run("rev-parse", "HEAD"), "branch": run("rev-parse", "--abbrev-ref", "HEAD"), "dirty": bool(run("status", "--porcelain"))}
    except Exception:
        return None


def _rel(p, root):
    """Path relative to cwd (the workspace in Qubit), else to the git root, else just the file name (never an absolute path)."""
    for base in (Path.cwd(), root):
        try:
            if base is not None:
                return p.relative_to(base.resolve()).as_posix()
        except (ValueError, OSError):
            pass
    return p.name


def _static():
    if _STATIC:
        return _STATIC
    from importlib import metadata
    sc = _script()
    root = _git_root(sc) if sc else None
    pk = {}
    for n in ("numpy", "polars", "numba"):
        try:
            pk[n] = metadata.version(n)
        except Exception:
            pk[n] = None
    try:
        import qb
        pk = {"qubit": qb.__version__, **pk}
    except Exception:
        pk = {"qubit": None, **pk}
    try:
        h = hashlib.sha256(sc.read_bytes()).hexdigest() if sc else None
    except OSError:
        h = None
    _STATIC.update(script=_rel(sc, root) if sc else None, script_sha256=h, packages=pk, git=_git(root) if root else None)
    return _STATIC


def _engine_version():
    """qb.engine.VERSION without importing the engine (numba): the loaded module if there is one, else the `VERSION = "..."` line of qb/engine.py."""
    if not _EV:
        m = sys.modules.get(f"{__package__}.engine")
        v = getattr(m, "VERSION", None)
        if v is None:
            try:
                import re
                v = re.search(r"^VERSION\b[^=\n]*=\s*[\"']?([^\"'\n#]+?)[\"']?\s*(?:#.*)?$", (Path(__file__).parent / "engine.py").read_text("utf-8"), re.M)
                v = v.group(1) if v else None
            except Exception:
                v = None
        _EV.append(None if v is None else str(v))
    return _EV[0]


def manifest() -> dict:
    """The reproducibility manifest of this process so far (a copy; works outside Qubit too): schema, run, script, script_sha256, started, python, platform,
    packages, engine_version, git, seed, data, sweeps, extra. Also `qb.manifest()`. Inside Qubit the same dict is in `<QB_RUN_DIR>/manifest.json`."""
    st = _static()
    rd = os.environ.get("QB_RUN_DIR")
    with _LK:
        return json.loads(json.dumps({
            "schema": SCHEMA, "run": os.environ.get("QB_RUN_ID") or (Path(rd).name if rd else None) or None, "script": st["script"], "script_sha256": st["script_sha256"],
            "started": _STARTED, "python": platform.python_version(), "platform": f"{platform.system()} {platform.release()} {platform.machine()}".strip(),
            "packages": st["packages"], "engine_version": _engine_version(), "git": st["git"], "seed": _S["seed"], "data": _S["data"], "sweeps": _S["sweeps"], "extra": _S["extra"]}))


def _write(rd):
    p = Path(rd)
    tmp = p / f"manifest.json.{os.getpid()}.tmp"
    try:
        tmp.write_text(json.dumps(manifest(), indent=1, ensure_ascii=True) + "\n", "utf-8")
        os.replace(tmp, p / "manifest.json")
    except Exception:
        try:
            tmp.unlink()
        except Exception:
            pass


def note(kind, /, **fields):  # positional-only: a field may itself be called "kind"
    """Internal: record an input ("data" | "sweep" | "seed" | "extra") and rewrite manifest.json when QB_RUN_DIR is set. Never raises."""
    if getattr(_TL, "busy", False):
        return
    _TL.busy = True
    try:
        with _LK:
            if kind == "data":
                if fields not in _S["data"] and len(_S["data"]) < CAP:
                    _S["data"].append(fields)
            elif kind == "sweep":
                ls = _S["sweeps"]
                i = next((k for k, e in enumerate(ls) if e.get("id") == fields.get("id")), None)
                if i is None and len(ls) < CAP:
                    ls.append(fields)
                elif i is not None and ls[i] == fields:
                    return  # idempotent by id: nothing changed, no rewrite
                elif i is not None:
                    ls[i] = fields
            elif kind == "seed":
                _S["seed"] = fields.get("seed")
            elif kind == "extra":
                _S["extra"].update(fields)
            else:
                return
        rd = os.environ.get("QB_RUN_DIR")
        if rd:
            _write(rd)
    except Exception:
        pass
    finally:
        _TL.busy = False


def frame(df, symbol, interval, market, kind):
    """Internal hook of qb.load: fingerprint a loaded frame with the sweep's own `_data` (rows, first/last ts, step_ms, hash) and record it. LazyFrames are
    recorded without rows / hash (nothing is collected); frames without OHLCV (funding, metrics, `columns=`) get rows / first / last ts and `hash` null. Never raises."""
    try:
        e = {"symbol": symbol, "kind": kind, "market": market, "interval": interval}
        if not hasattr(df, "collect") and hasattr(df, "columns") and df.height and "ts" in df.columns:  # a LazyFrame (has .collect) is never inspected
            fp = None
            if kind == "klines" and {"open", "high", "low", "close", "volume"} <= set(df.columns) and (os.environ.get("QB_RUN_DIR") or "qb.sweep" in sys.modules):
                try:  # (outside a Qubit run the sweep module is not imported just for a fingerprint)
                    from .sweep import _data  # the sweep fingerprint: one hash scheme (inside a Qubit run this imports the sweep module, hence numba, on the first klines load)
                    fp = _data(df)[1]
                except Exception:
                    fp = None
            if fp:
                e.update({k: fp[k] for k in ("rows", "step_ms", "first_ts", "last_ts", "hash")})
            else:
                import polars as pl
                ts = df["ts"].dt.epoch("ms") if df["ts"].dtype == pl.Datetime else df["ts"].cast(pl.Int64)
                e.update({"rows": int(df.height), "first_ts": int(ts[0]), "last_ts": int(ts[-1]), "hash": None})
        note("data", **e)
    except Exception:
        pass


def add(**fields):
    """Attach your own notes (e.g. `qb.manifest.add(params={"fast": 12, "slow": 48})`) to the manifest's `extra`. Values must be JSON-serializable and the whole
    `extra` at most 10 KB (else ValueError; nothing is stored then). Later calls with the same key replace the value."""
    if not fields:
        raise ValueError("pass at least one field: qb.manifest.add(params={...})")
    with _LK:
        new = {**_S["extra"], **fields}
        try:
            n = len(json.dumps(new, allow_nan=False).encode("utf-8"))
        except (TypeError, ValueError) as e:
            raise ValueError(f"qb.manifest.add: values must be JSON-serializable ({e})") from None
        if n > EXTRA_MAX:
            raise ValueError(f"qb.manifest.add: extra would be {n:,} bytes (max {EXTRA_MAX:,})")
        note("extra", **json.loads(json.dumps(fields)))  # stored as plain JSON types (tuples become lists)


def seed(n):
    """Seed Python's `random` and `numpy.random` with n, record it in the manifest and return `np.random.default_rng(n)` (use that Generator for new code).
    Qubit cannot see seeds a script creates itself (`np.random.default_rng(5)`, `seed=` arguments): only `qb.seed` is recorded (`qb.sweep(seed=)` is in the sweep's meta)."""
    import numpy as np
    n = int(n)
    random.seed(n)
    np.random.seed(n)
    note("seed", seed=n)
    return np.random.default_rng(n)


class _Callable(types.ModuleType):  # `qb.manifest()` works like `qb.manifest.manifest()`
    def __call__(self):
        return manifest()


sys.modules[__name__].__class__ = _Callable

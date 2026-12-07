"""qb.ledger: the persistent TRIAL LEDGER (docs/CLAUDE.md "Sweep engine" > Store). One append-only JSONL file `trials.jsonl` in the sweep store root
(`qb.sweep.sweep_dir()`); every new sweep adds one record (kind "sweep", written by qb.sweep) and `add()` logs trials made outside a sweep (kind "manual").
`qb.verify` reads it to count N for the Deflated Sharpe Ratio over EVERYTHING tried on the same data. An honest log: there is no delete / reset;
archive it by moving the file away."""
import json
import os
from datetime import datetime, timezone
from pathlib import Path

COLS = {"t": "Utf8", "kind": "Utf8", "sweep_id": "Utf8", "name": "Utf8", "kernel": "Utf8", "symbol": "Utf8", "step_ms": "Int64", "first_ts": "Int64", "last_ts": "Int64", "data_hash": "Utf8",
        "n": "Int64", "engine_version": "Utf8", "project": "Utf8", "script": "Utf8", "note": "Utf8"}


def path() -> Path:
    from .sweep import sweep_dir
    return sweep_dir() / "trials.jsonl"


def _read() -> list:
    """All records; a line that does not parse (a torn last line after a crash) is skipped."""
    p = path()
    if not p.exists():
        return []
    out = []
    for ln in p.read_bytes().decode("utf-8", "replace").split("\n"):
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if isinstance(r, dict) and isinstance(r.get("n"), int):
            out.append(r)
    return out


def _append(rec: dict) -> dict:
    """Single write in append mode (+ flush); a torn last line without newline is terminated first so the new record starts on its own line."""
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    rec = {**{k: None for k in COLS}, **rec, "t": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    with open(p, "ab+") as f:
        pre = b""
        if f.seek(0, 2) and (f.seek(-1, 2), f.read(1))[1] != b"\n":
            pre = b"\n"
        f.write(pre + (json.dumps(rec, default=str) + "\n").encode("utf-8"))
        f.flush()
    return rec


def _script():
    """Path of the script of the current Qubit run (from <QB_RUN_DIR>/meta.json), else None."""
    try:
        return json.loads((Path(os.environ["QB_RUN_DIR"]) / "meta.json").read_text("utf-8")).get("path")
    except (KeyError, OSError, ValueError):
        return None


def record_sweep(sweep_id, name, kernel, fp, n, engine_version) -> bool:
    """Called by qb.sweep when a NEW sweep starts running: one "sweep" record per sweep_id (idempotent). fp = the data fingerprint of the sweep meta."""
    if any(r.get("sweep_id") == sweep_id for r in _read() if r.get("kind") == "sweep"):
        return False
    _append({"kind": "sweep", "sweep_id": sweep_id, "name": name, "kernel": kernel, "symbol": fp.get("symbol"), "step_ms": fp["step_ms"], "first_ts": fp["first_ts"], "last_ts": fp["last_ts"],
             "data_hash": fp["hash"], "n": int(n), "engine_version": str(engine_version), "project": os.environ.get("QB_PROJECT"), "script": _script(), "note": None})
    return True


def add(n, note, symbol=None, step_ms=None) -> dict:
    """Log `n` trials that never went through a sweep (e.g. add(30, "looked at 30 coins by hand")). symbol / step_ms None = counts for every dataset."""
    if isinstance(n, bool) or int(n) != n or n < 1 or not isinstance(note, str) or not note.strip():
        raise ValueError("ledger.add(n, note): n must be an integer >= 1 and note a non-empty text saying what you tried")
    return _append({"kind": "manual", "n": int(n), "note": note, "symbol": symbol, "step_ms": None if step_ms is None else int(step_ms), "project": os.environ.get("QB_PROJECT"), "script": _script()})


def table():
    """Every record of the ledger as a polars DataFrame (columns: t kind sweep_id name kernel symbol step_ms first_ts last_ts data_hash n engine_version project script note)."""
    import polars as pl
    rows = [{k: (None if r.get(k) is None else (r[k] if COLS[k] == "Int64" else str(r[k]))) for k in COLS} for r in _read()]
    return pl.DataFrame(rows, schema={k: getattr(pl, v) for k, v in COLS.items()})


def _match(r, symbol, step_ms, first_ts, last_ts, data_hash) -> bool:
    """Same data: same symbol (or the same data hash when a symbol is missing on either side), same step, overlapping time range. A manual record with no
    symbol counts for every dataset; a field that is None on the record (manual: step / range) or in the query is not compared."""
    if r.get("symbol") is not None or r.get("kind") != "manual":
        if r.get("symbol") is not None and symbol is not None:
            if r["symbol"] != symbol:
                return False
        elif not (r.get("data_hash") and data_hash and r["data_hash"] == data_hash):
            return False
    if None not in (r.get("step_ms"), step_ms) and r["step_ms"] != step_ms:
        return False
    return None in (r.get("first_ts"), r.get("last_ts"), first_ts, last_ts) or (r["first_ts"] <= last_ts and first_ts <= r["last_ts"])


def _pick(symbol, step_ms, first_ts, last_ts, scope, exclude_sweep_id, data_hash) -> list:
    if scope not in ("data", "all"):
        raise ValueError('scope must be "data" or "all"')
    return [r for r in _read() if not (exclude_sweep_id and r.get("sweep_id") == exclude_sweep_id) and (scope == "all" or _match(r, symbol, step_ms, first_ts, last_ts, data_hash))]


def n_trials(symbol=None, step_ms=None, first_ts=None, last_ts=None, scope="data", exclude_sweep_id=None, data_hash=None) -> int:
    """Number of trials in the ledger. scope="data": records on the same data (symbol, or data_hash when the symbol is missing; same step_ms; time range overlapping
    [first_ts, last_ts] in epoch ms); a query field left None is not compared. scope="all": every record (most conservative). exclude_sweep_id skips one sweep."""
    return int(sum(r["n"] for r in _pick(symbol, step_ms, first_ts, last_ts, scope, exclude_sweep_id, data_hash)))


def summary(symbol=None, step_ms=None, first_ts=None, last_ts=None, scope="data", exclude_sweep_id=None, data_hash=None) -> dict:
    """Display dict of the trials n_trials() counts: {scope, n_trials, sweeps, sweep_trials, manual_trials, records, first, last, label}."""
    rs = _pick(symbol, step_ms, first_ts, last_ts, scope, exclude_sweep_id, data_hash)
    sw = [r for r in rs if r.get("kind") == "sweep"]
    return {"scope": scope, "n_trials": int(sum(r["n"] for r in rs)), "sweeps": len(sw), "sweep_trials": int(sum(r["n"] for r in sw)), "manual_trials": int(sum(r["n"] for r in rs if r.get("kind") == "manual")),
            "records": len(rs), "first": min((r["t"] for r in rs), default=None), "last": max((r["t"] for r in rs), default=None), "label": label(symbol, step_ms) if scope == "data" else "all data"}


def label(symbol=None, step_ms=None) -> str:
    """'BTCUSDT 1h' style text for reasons and views."""
    s = None if step_ms is None else next((f"{step_ms // u}{c}" for c, u in (("d", 86_400_000), ("h", 3_600_000), ("m", 60_000)) if step_ms % u == 0), f"{step_ms}ms")
    return " ".join(x for x in (symbol, s) if x) or "this data"

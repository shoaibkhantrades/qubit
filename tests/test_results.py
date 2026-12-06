import json, os, shutil, sys
from pathlib import Path

import numpy as np
import pytest

import qb
from qubit.results import ResultError, RunStore, Tail

ROOT = Path(__file__).resolve().parent.parent
lines = lambda d: [json.loads(x) for x in (Path(d) / "items.jsonl").read_text("utf-8").splitlines()]


@pytest.fixture()
def rd(tmp_path, monkeypatch):
    monkeypatch.setenv("QB_RUN_DIR", str(tmp_path))
    monkeypatch.setattr(sys.modules["qb.show"], "_n", iter(range(1, 10**6)))  # qb.show the attribute is the function
    return tmp_path


def test_text_metrics_inline_and_ids(rd):
    qb.show("hello", title="T", tab="A", id="x")
    qb.show({"a": 1, "b": {"value": 2.5, "delta": 0.1}})
    qb.show("again", id="x")
    a, m, b = lines(rd)
    assert (a["n"], a["kind"], a["text"], a["tab"], a["id"]) == (1, "text", "hello", "A", "x")
    assert m["kind"] == "metrics" and m["metrics"][1] == {"label": "b", "value": 2.5, "delta": 0.1}
    assert b["id"] == "x" and b["n"] == 3  # same id, new n: the viewer replaces the card


def test_plot_typed_array_and_atomic_files(rd):
    y = np.linspace(0, 1, 5000)
    qb.plot({"data": [{"y": y, "x": np.arange(5000), "z": np.full((30, 30), np.nan)}]}, title="P")
    (it,) = lines(rd)
    spec = json.loads((rd / "data" / it["file"]).read_text("utf-8"))["data"][0]
    assert spec["y"]["dtype"] == "f8" and len(spec["y"]["bdata"]) > 1000
    assert np.frombuffer(__import__("base64").b64decode(spec["y"]["bdata"]), "f8")[-1] == 1.0
    assert spec["x"]["dtype"] == "i4" and spec["z"]["shape"] == "30, 30"
    assert not list((rd / "data").glob("*.tmp"))


def test_html_image_clear_and_bad_kind(rd):
    qb.html("<b>x</b>"), qb.image(b"\x89PNG\r\n\x1a\n.."), qb.clear()
    h, i, c = lines(rd)
    assert (rd / "data" / h["file"]).read_text("utf-8") == "<b>x</b>" and i["file"].endswith(".png") and c["kind"] == "clear"
    with pytest.raises(ValueError):
        qb.show("x", kind="nope")


def test_removed_studio_argument_fails_loudly():
    for fn in (qb.show, qb.plot, qb.metrics, qb.text):
        with pytest.raises(TypeError, match="studio"):
            fn({"a": 1}, studio={"title": "x"})
    with pytest.raises(ValueError, match="studio"):
        qb.chart("bar", {"x": ["a", "b"], "y": [1, 2]}, x="x", y="y", studio={"title": "x"})


def test_stdout_fallback(monkeypatch, capsys):
    monkeypatch.delenv("QB_RUN_DIR", raising=False)
    qb.show("plain", title="T"), qb.show({"k": 1}), qb.plot({"data": []}, title="p")
    out = capsys.readouterr().out
    assert "== T ==" in out and "plain" in out and "k: 1" in out and "[plot: p" in out


def test_tail_waits_for_complete_lines(tmp_path):
    t, f = Tail(tmp_path), tmp_path / "items.jsonl"
    assert t.read_new() == []  # file does not exist yet
    f.write_bytes(b'{"n":1}\n{"n":2')
    assert [i["n"] for i in t.read_new()] == [1]
    with open(f, "ab") as w:  # appended while the reader is idle: no sharing errors
        w.write(b'}\nnot json\n{"n":3}\n')
    assert [i["n"] for i in t.read_new()] == [2, 3] and t.read_new() == []


def test_run_store_ids_prune_and_traversal(tmp_path):
    s = RunStore(tmp_path / "runs", keep=3)
    ids = [s.new("a.py")[0] for _ in range(5)]
    assert ids == ["1", "2", "3", "4", "5"]
    s.finish("5", 1.5, 0, False)
    assert s.ids() == [5, 4, 3] and s.meta("5")["code"] == 0 and s.runs()[0]["id"] == "5"
    for bad in ("../x", "1/../2", "abc", "", "-1", "1.5", "\u0663", "5\n"):
        with pytest.raises(ResultError):
            s.dir(bad)
    for bad in ("x", 1.5, True, None):
        with pytest.raises(ResultError):
            s.item("5", bad)


def test_table_rows_sort_filter_csv(tmp_path):
    pl = pytest.importorskip("polars")
    from qubit import results as r
    p = tmp_path / "t.parquet"
    pl.DataFrame({"a": list(range(100)), "s": ["x", "y"] * 50, "v": [None if i % 10 == 0 else i / 2 for i in range(100)]}).write_parquet(p)
    out = r.rows(p, 0, 10)
    assert out["total"] == 100 and len(out["rows"]) == 10 and r.rows(p, 95, 50)["rows"][-1][0] == 99
    assert r.rows(p, 0, 5, sort=[{"col": "a", "desc": True}])["rows"][0][0] == 99
    assert r.rows(p, 0, 5, sort=[{"col": "s"}, {"col": "a", "desc": True}])["rows"][0][:2] == [98, "x"]
    assert r.rows(p, filters=[{"col": "a", "op": "between", "value": [10, 19]}])["total"] == 10
    assert r.rows(p, filters=[{"col": "v", "op": "isnull"}])["total"] == 10
    assert r.rows(p, filters=[{"col": "s", "op": "=", "value": "x"}, {"col": "a", "op": ">=", "value": 90}])["total"] == 5
    assert r.rows(p, search="Y")["total"] == 50 and r.rows(p, limit=10**6)["rows"].__len__() == 100
    for bad in ([{"col": "zz", "op": "="}], [{"col": "a", "op": "eval", "value": 1}], [{"col": "a", "op": ">", "value": "abc"}], ["a>1"]):
        with pytest.raises(ResultError):
            r.rows(p, filters=bad)
    csv = "".join(r.csv_chunks(p, sort=[{"col": "a", "desc": True}], filters=[{"col": "a", "op": "<", "value": 3}], step=2))
    assert csv.splitlines() == ["a,s,v", "2,x,1.0", "1,y,0.5", "0,x,"]
    assert r.stats(p, "a")["max"] == 99 and r.stats(p, "v")["nulls"] == 10


def client_for(tmp_path):
    pytest.importorskip("fastapi"), pytest.importorskip("httpx")
    from fastapi.testclient import TestClient
    from qubit.server import create_app
    ws, fe = tmp_path / "ws", tmp_path / "fe"
    (ws / "examples").mkdir(parents=True), fe.mkdir()
    (fe / "index.html").write_text("x", encoding="utf-8")
    c = TestClient(create_app(ws, "tok", 8765, vendor=tmp_path / "v", frontend=fe, runs=tmp_path / "runs"), base_url="http://127.0.0.1:8765")
    return c, ws, {"X-Qubit-Token": "tok"}


def test_result_endpoints_reject_bad_ids(tmp_path):
    c, ws, H = client_for(tmp_path)
    for url in ("/api/run/..%2f..%2fetc/items", "/api/run/abc/items", "/api/run/99/items", "/api/run/1/item/x/data", "/api/run/1/item/1/rows"):
        assert c.get(url, headers=H).status_code in (400, 404, 422), url
    assert c.get("/api/run/1/items").status_code == 401 and c.get("/api/runs", headers=H).json() == []


def test_table_api_invalid_filter_and_csv(tmp_path):
    pl = pytest.importorskip("polars")
    c, ws, H = client_for(tmp_path)
    rid, d = c.app.state.runner.runs.new("t.py")
    pl.DataFrame({"a": [3, 1, 2]}).write_parquet(d / "data" / "1.parquet")
    (d / "items.jsonl").write_text(json.dumps({"n": 1, "kind": "table", "file": "1.parquet", "rows": 3, "columns": []}) + "\n")
    u = f"/api/run/{rid}/item/1"
    assert c.get(u + "/rows", headers=H, params={"sort": json.dumps([{"col": "a"}])}).json()["rows"] == [[1], [2], [3]]
    assert c.get(u + "/rows", headers=H, params={"filter": json.dumps([{"col": "a", "op": "drop table", "value": 1}])}).status_code == 400
    assert c.get(u + "/rows", headers=H, params={"filter": "{not json"}).status_code == 400
    assert c.get(u + "/csv", headers=H, params={"filter": json.dumps([{"col": "a", "op": ">", "value": 1}])}).text.split() == ["a", "3", "2"]
    assert c.get(u + "/csv", headers=H, params={"filter": json.dumps([{"col": "q", "op": "="}])}).status_code == 400


def test_integration_demo_over_websocket(tmp_path):
    pytest.importorskip("polars")
    c, ws, H = client_for(tmp_path)
    shutil.copy(ROOT / "workspace" / "examples" / "results_demo.py", ws / "examples" / "results_demo.py")
    msgs = []
    with c.websocket_connect("ws://127.0.0.1:8765/ws?token=tok") as s:
        s.send_json({"type": "run", "path": "examples/results_demo.py"})
        while not msgs or msgs[-1]["type"] != "exit":
            msgs.append(s.receive_json())
    msgs = [m for m in msgs if m["type"] != "session"]  # P7b: every connect first gets the session status
    res = [m["item"] for m in msgs if m["type"] == "result"]
    assert msgs[0]["type"] == "started" and msgs[-1]["code"] == 0, [m for m in msgs if m["type"] in ("output", "error")]
    assert {"text", "metrics", "plot", "table", "html"} <= {i["kind"] for i in res} and sum(i.get("id") == "progress" for i in res) == 10
    assert any(m["type"] == "clear" for m in msgs[:3])
    rid = msgs[0]["run"]
    assert len(c.get(f"/api/run/{rid}/items", headers=H).json()["items"]) == len(res)
    tbl = next(i for i in res if i["kind"] == "table")
    assert c.get(f"/api/run/{rid}/item/{tbl['n']}/rows", headers=H, params={"limit": 5}).json()["total"] == 100_000


def test_runner_streams_items_in_order_and_keeps_run_dir(tmp_path):
    import asyncio
    from qubit.runner import Runner
    script = tmp_path / "s.py"
    script.write_text("import qb\nqb.text('one', id='a')\nqb.metrics({'x': 1})\nqb.text('two', id='a')\nqb.clear()\nqb.text('last')\n", encoding="utf-8")
    msgs = []

    async def send(m):
        msgs.append(m)

    runs = RunStore(tmp_path / "runs")
    asyncio.run(asyncio.wait_for(Runner(tmp_path, runs=runs).run(script, send), 60))
    kinds = [m["type"] for m in msgs]
    assert kinds[:2] == ["started", "clear"] and kinds[-1] == "exit" and msgs[0]["run"] == "1" == msgs[-1]["run"]
    got = [m["item"]["text"] if m["type"] == "result" and "text" in m["item"] else m["type"] for m in msgs[2:-1] if m["type"] in ("result", "clear")]
    assert got == ["one", "result", "two", "clear", "last"]  # nothing lost before `exit`, order kept
    meta = runs.meta("1")
    assert meta["code"] == 0 and meta["seconds"] is not None and (runs.dir("1") / "items.jsonl").is_file()  # run folder survives the run


# ---- Phase 2.5 ----
def test_table_opts_validated_and_lazyframe(rd):
    pl = pytest.importorskip("polars")
    df = pl.DataFrame({"pnl": [1.5, -2.0], "t": ["a", "b"]})
    qb.table(df.lazy(), formats={"pnl": {"decimals": 2}}, colors={"pnl": "diverging"}, sort="-pnl", freeze=True, span="full", title="T")
    it = lines(rd)[0]
    assert it["rows"] == 2 and it["opts"]["formats"]["pnl"] == {"decimals": 2} and it["opts"]["span"] == "full" and it["opts"]["sort"] == "-pnl"
    with pytest.raises(ValueError, match="unknown column"):
        qb.table(df, formats={"nope": {"decimals": 1}})
    assert len(lines(rd)) == 1  # the rejected call wrote nothing


def test_lttb_downsample_keeps_shape_and_extremes():
    from qb.show import downsample, lttb
    n = 300_000
    x, y = np.arange(n), np.sin(np.arange(n) / 5000.0)
    y[123_456] = 5.0  # a spike must survive
    spec, info = downsample({"data": [{"type": "scatter", "mode": "lines", "x": x, "y": y}, {"type": "bar", "x": [1], "y": [1]}]}, 200_000)
    t = spec["data"][0]
    assert info == [n, 50_000] and len(t["x"]) == len(t["y"]) == 50_000 and t["x"][0] == 0 and t["x"][-1] == n - 1 and t["y"].max() == 5.0
    assert (np.diff(t["x"]) > 0).all() and spec["data"][1]["y"] == [1]  # still ordered, other traces untouched
    assert downsample({"data": [{"type": "scatter", "x": x, "y": y}]}, 0)[1] is None  # disabled
    assert downsample({"data": [{"type": "scatter", "mode": "markers", "x": x, "y": y}]}, 1000)[1] is None  # markers are not thinned
    assert len(lttb(np.arange(10.0), np.arange(10.0), 50)) == 10  # n >= len: identity


def test_plot_downsample_flag_and_datetime_x(rd):
    x = np.arange("2000-01-01", "2000-01-01T05:00", dtype="datetime64[s]")  # 18000 points
    qb.plot({"data": [{"type": "scatter", "x": x, "y": np.cos(np.arange(x.size) / 7.0)}]}, max_points=8000, title="p")
    qb.plot({"data": [{"type": "scatter", "x": x[:600], "y": np.arange(600.0)}]}, max_points=100, title="small")  # target (2000) >= len: untouched
    a, b = lines(rd)
    assert a["opts"]["downsampled"] == [18000, 2000] and "downsampled" not in b["opts"]
    spec = json.loads((rd / "data" / a["file"]).read_text("utf-8"))
    assert spec["data"][0]["x"][0].startswith("2000-01-01T00:00:00") and len(spec["data"][0]["x"]) == 2000


def test_progress_item_and_validation(rd, capsys):
    qb.progress(3, 10, title="Sweep")
    qb.progress(0.5)
    it = lines(rd)
    assert it[0]["kind"] == "metrics" and it[0]["id"] == "progress" and it[0]["opts"]["progress"] == 0.3 and it[0]["metrics"][1]["value"] == "3 / 10"
    assert it[1]["opts"]["progress"] == 0.5 and it[1]["id"] == "progress"
    with pytest.raises(ValueError):
        qb.progress(11, 10)


def test_error_card_and_delete_runs(tmp_path):
    import asyncio
    from qubit.runner import Runner
    from qubit.results import ERR_N
    (tmp_path / "bad.py").write_text("import qb\nqb.text('before')\nraise RuntimeError('boom 42')\n", encoding="utf-8")
    (tmp_path / "ok.py").write_text("print('fine')\n", encoding="utf-8")
    runs, msgs = RunStore(tmp_path / "runs"), []

    async def send(m):
        msgs.append(m)

    r = Runner(tmp_path, runs=runs)
    asyncio.run(asyncio.wait_for(r.run(tmp_path / "bad.py", send), 60))
    err = [m["item"] for m in msgs if m["type"] == "result" and m["item"].get("id") == "__error"]
    assert len(err) == 1 and err[0]["n"] == ERR_N and err[0]["opts"] == {"error": True} and "RuntimeError: boom 42" in err[0]["text"] and "\x1b" not in err[0]["text"]
    assert msgs[-1]["code"] == 1 and runs.item("1", ERR_N)["title"] == "Run failed (exit 1)"  # persisted: restored with the run
    msgs.clear()
    asyncio.run(asyncio.wait_for(r.run(tmp_path / "ok.py", send), 60))
    assert not any(m["type"] == "result" for m in msgs)  # success: no error card
    assert runs.clear() == 2 and runs.ids() == []


def test_delete_run_endpoints(tmp_path):
    c, ws, H = client_for(tmp_path)
    store = c.app.state.runner.runs
    a, _ = store.new("a.py")
    b, _ = store.new("b.py")
    assert c.delete(f"/api/run/{a}").status_code == 401
    assert c.delete(f"/api/run/{a}", headers=H).json() == {"ok": True} and [m["id"] for m in c.get("/api/runs", headers=H).json()] == [b]
    assert c.delete("/api/run/..%2fx", headers=H).status_code in (400, 404) and c.delete("/api/run/99", headers=H).status_code == 404
    assert c.delete("/api/runs", headers=H).json()["deleted"] == 1 and c.get("/api/runs", headers=H).json() == []


def test_running_run_cannot_be_deleted(tmp_path):
    c, ws, H = client_for(tmp_path)
    (ws / "slow.py").write_text("import time\nprint('go', flush=True)\ntime.sleep(20)\n", encoding="utf-8")
    with c.websocket_connect("ws://127.0.0.1:8765/ws?token=tok") as s:
        assert s.receive_json()["type"] == "session"  # P7b status on connect
        s.send_json({"type": "run", "path": "slow.py"})
        rid = s.receive_json()["run"]
        assert c.delete(f"/api/run/{rid}", headers=H).status_code == 409
        assert c.delete("/api/runs", headers=H).json()["deleted"] == 0  # the live run is kept
        s.send_json({"type": "stop"})
        while s.receive_json()["type"] != "exit":
            pass


def test_restore_over_rest_and_temporal_filter(tmp_path):
    pl = pytest.importorskip("polars")
    import datetime as dt
    c, ws, H = client_for(tmp_path)
    rid, d = c.app.state.runner.runs.new("t.py")
    pl.DataFrame({"t": [dt.datetime(2024, 5, 1, 9), dt.datetime(2024, 5, 1, 17), dt.datetime(2024, 5, 2, 9)]}).write_parquet(d / "data" / "1.parquet")
    (d / "items.jsonl").write_text(json.dumps({"n": 1, "kind": "table", "file": "1.parquet", "rows": 3, "columns": [{"name": "t", "dtype": "Datetime(time_unit='us', time_zone=None)"}]}) + "\n")
    got = c.get(f"/api/run/{rid}/items", headers=H).json()  # what the viewer calls after a reload / reconnect
    assert got["meta"]["path"] == "t.py" and got["items"][0]["rows"] == 3 and c.get("/api/runs", headers=H).json()[0]["id"] == rid
    f = lambda op, v: c.get(f"/api/run/{rid}/item/1/rows", headers=H, params={"filter": json.dumps([{"col": "t", "op": op, "value": v}])}).json()["total"]
    assert f("=", "2024-05-01") == 2 and f(">=", "2024-05-02") == 1 and f("between", ["2024-05-01", "2024-05-01 23:59"]) == 2


# ---- Phase 2.6: zoom LOD, derived tables (summary), table -> chart ----
def _seed(monkeypatch, d):  # qb.show writes into d exactly like a child process would
    monkeypatch.setenv("QB_RUN_DIR", str(d))
    monkeypatch.setattr(sys.modules["qb.show"], "_n", iter(range(1, 10**6)))
    (Path(d) / "data").mkdir(exist_ok=True)


def _big_line(n=300_000, time=False):
    x = np.datetime64("2020-01-01T00:00:00") + np.arange(n).astype("timedelta64[s]") if time else np.arange(float(n))
    return {"data": [{"type": "scattergl", "mode": "lines", "x": x, "y": np.sin(np.arange(n) / 777.0)}]}


def test_lod_resamples_visible_range_and_clamps(rd):
    from qubit import results
    qb.plot(_big_line(), title="big")
    (it,) = lines(rd)
    assert it["opts"]["downsampled"] == [300_000, 50_000] and it["opts"]["lod"] == {"0": {"n": 300_000, "time": False}}  # kept count is the real one
    assert (rd / "data" / "1.t0x.npy").is_file() and (rd / "data" / "1.t0y.npy").is_file() and not list((rd / "data").glob("*.tmp"))
    r = results.lod(rd, it, 0, 1000, 2000, 4000)  # 1001 raw samples (+-1 edge sample) < 4000: raw points, no resampling
    assert r["lod"] is False and r["n"] == 1003 and r["x"][0] == 999.0 and r["x"][-1] == 2001.0
    r = results.lod(rd, it, 0, 0, 299_999, 1000)  # whole range, 1000 points: LTTB keeps both ends
    assert r["lod"] is True and len(r["x"]) == 1000 and r["x"][0] == 0.0 and r["x"][-1] == 299_999.0
    assert len(results.lod(rd, it, 0, 0, 299_999, 10**9)["x"]) == results.LOD_MAX  # points clamped
    assert len(results.lod(rd, it, 0, 0, 299_999, 1)["x"]) == results.LOD_MIN


def test_lod_datetime_axis_returns_iso_strings(rd):
    from qubit import results
    qb.plot(_big_line(time=True), title="t")
    (it,) = lines(rd)
    assert it["opts"]["lod"]["0"]["time"] is True
    ms = lambda s: int(np.datetime64(s, "ms").astype("int64"))
    r = results.lod(rd, it, 0, ms("2020-01-01T00:10:00"), ms("2020-01-01T00:20:00"), 4000)
    assert r["x"][0].startswith("2020-01-01T00:09:59") and r["lod"] is False and len(r["x"]) == len(r["y"]) == r["n"]


def test_lod_unsorted_x_keeps_old_behaviour_and_bad_input_is_rejected(rd):
    from qubit import results
    qb.plot({"data": [{"type": "scatter", "mode": "lines", "x": np.arange(300_000.0)[::-1], "y": np.arange(300_000.0)}]}, title="u")
    qb.plot(_big_line(), title="ok")
    a, b = lines(rd)
    assert "lod" not in a["opts"] and a["opts"]["downsampled"] == [300_000, 50_000]  # descending x: no lod, plain LTTB as in Phase 2.5
    for bad in (dict(trace=0, x0="a", x1=1), dict(trace=0, x0=5, x1=1), dict(trace=0, x0=float("nan"), x1=1), dict(trace=7, x0=0, x1=1), dict(trace="../x", x0=0, x1=1), dict(trace=-1, x0=0, x1=1)):
        with pytest.raises(ResultError):
            results.lod(rd, b, **bad)
    with pytest.raises(ResultError, match="no lod"):
        results.lod(rd, a, 0, 0, 1)
    b2 = {**b, "n": 99}  # item number is part of the file name: a made-up item cannot reach another file
    with pytest.raises(ResultError, match="missing"):
        results.lod(rd, b2, 0, 0, 10)


def test_max_points_zero_keeps_everything_and_writes_no_lod(rd):
    qb.plot(_big_line(), max_points=0)
    (it,) = lines(rd)
    assert "lod" not in it["opts"] and not list((rd / "data").glob("*.npy"))


def test_derived_file_resolution(tmp_path):
    s = RunStore(tmp_path)
    rid, d = s.new("t.py")
    (d / "data" / "d3.parquet").write_bytes(b"x")
    assert s.file(rid, -3).name == "d3.parquet"
    for bad in (-4, -3.0, True):  # missing, not an int, bool
        with pytest.raises(ResultError):
            s.file(rid, bad)


def test_summary_chart_and_stats_extras(rd):
    pl = pytest.importorskip("polars")
    from qubit import results
    qb.table(pl.DataFrame({"g": ["a", "b", "a", "b", "a"], "v": [1.0, 2.0, 3.0, 4.0, 5.0], "i": [1, 2, 3, 4, 5]}), title="t")
    (it,) = lines(rd)
    p = rd / "data" / it["file"]
    r = results.summary(p, {"group_by": ["g"], "aggs": [{"col": "v", "fn": "sum"}, {"col": "*", "fn": "count"}, {"col": "i", "fn": "max"}]})
    assert (r["n"], r["rows"], r["file"]) == (-1, 2, "d1.parquet") and [c["name"] for c in r["columns"]] == ["g", "sum(v)", "count", "max(i)"]
    assert results.rows(rd / "data" / r["file"])["rows"] == [["a", 9.0, 3, 5], ["b", 6.0, 2, 4]]
    assert results.summary(p, {"aggs": [{"col": "v", "fn": "mean"}]})["rows"] == 1  # no group_by = whole table
    assert results.summary(p, {"group_by": ["g"], "aggs": [{"col": "*", "fn": "count"}]}, [{"col": "v", "op": ">", "value": 2}])["rows"] == 2  # same structured filter as the grid
    assert results.rows(rd / "data" / "d1.parquet")["total"] == 2 and (rd / "data" / "d3.parquet").is_file()
    for bad in ({"group_by": ["nope"], "aggs": [{"col": "v", "fn": "sum"}]}, {"aggs": [{"col": "v", "fn": "drop"}]}, {"aggs": [{"col": "g", "fn": "mean"}]},
                {"aggs": [{"col": "nope", "fn": "sum"}]}, {"aggs": [{"col": "*", "fn": "sum"}]}, {"aggs": [{"col": "v", "fn": "sum"}, {"col": "v", "fn": "sum"}]}, {"aggs": []},
                {"group_by": ["g", "g"], "aggs": [{"col": "v", "fn": "sum"}]}, {"group_by": "g", "aggs": [{"col": "v", "fn": "sum"}]}, [], None):
        with pytest.raises(ResultError):
            results.summary(p, bad)
    h = results.chart(p, {"type": "histogram", "x": "v", "bins": 5})["data"][0]
    assert sum(h["y"]) == 5 and len(h["x"]) == 5 and h["type"] == "bar"
    assert results.chart(p, {"type": "histogram", "x": "v", "bins": 10**6})["data"][0]["x"].__len__() == 200  # bins clamped
    b = results.chart(p, {"type": "box", "y": "v", "by": "g"})["data"][0]
    assert b["x"] == ["a", "b"] and b["median"] == [3.0, 3.0] and b["lowerfence"] == [1.0, 2.0]
    assert results.chart(p, {"type": "line", "y": "v"})["data"][0]["y"] == [1.0, 2.0, 3.0, 4.0, 5.0]
    assert results.chart(p, {"type": "line", "y": "v", "x": "i"}, [{"col": "v", "desc": True}])["data"][0]["x"] == [1, 2, 3, 4, 5]  # line with an x column is re-sorted by x
    sc = results.chart(p, {"type": "scatter", "x": "i", "y": "v"}, None, [{"col": "g", "op": "=", "value": "a"}])["data"][0]
    assert sc["x"] == [1, 3, 5] and sc["y"] == [1.0, 3.0, 5.0]
    for bad in ({"type": "pie"}, {"type": "histogram", "x": "g"}, {"type": "scatter", "x": "i"}, {"type": "box", "y": "v"}, {"type": "line", "y": "v", "x": "g"}, {"type": "line", "y": "nope"}, "x"):
        with pytest.raises(ResultError):
            results.chart(p, bad)
    s = results.stats(p, "v")
    assert sum(s["hist"]) == 5 and len(s["hist"]) == 24 and "top" not in s
    assert results.stats(p, "g")["top"] == [["a", 3], ["b", 2]]


def test_chart_downsamples_big_tables(rd):
    pl = pytest.importorskip("polars")
    from qubit import results
    n = 50_000
    qb.table(pl.DataFrame({"i": np.arange(n), "v": np.sin(np.arange(n) / 100.0)}), title="big")
    p = rd / "data" / lines(rd)[0]["file"]
    assert len(results.chart(p, {"type": "line", "y": "v"})["data"][0]["x"]) == results.LINE_PTS  # never the raw 50k points
    assert len(results.chart(p, {"type": "scatter", "x": "i", "y": "v"})["data"][0]["x"]) <= results.SCATTER_PTS


def test_summary_chart_lod_endpoints(tmp_path, monkeypatch):
    pytest.importorskip("polars")
    c, ws, H = client_for(tmp_path)
    rid, d = c.app.state.runner.runs.new("t.py")
    _seed(monkeypatch, d)
    import polars as pl
    qb.table(pl.DataFrame({"g": ["a", "b", "a"], "v": [1.0, 2.0, 3.0]}), title="t")
    qb.plot(_big_line(), title="p")
    u = f"/api/run/{rid}/item"
    body = {"group_by": ["g"], "aggs": [{"col": "v", "fn": "sum"}]}
    r = c.post(f"{u}/1/summary", headers=H, json=body).json()
    assert r["n"] == -1 and r["rows"] == 2
    assert c.get(f"{u}/-1/rows", headers=H).json()["rows"] == [["a", 4.0], ["b", 2.0]]  # derived table served by the same grid endpoints
    assert c.get(f"{u}/-1/stats", headers=H, params={"col": "sum(v)"}).status_code == 200
    for b in ({**body, "aggs": [{"col": "v", "fn": "eval"}]}, {**body, "group_by": ["nope"]}, {"aggs": [{"col": "g", "fn": "sum"}]}):
        assert c.post(f"{u}/1/summary", headers=H, json=b).status_code == 400
    assert c.post(f"{u}/1/summary", json=body).status_code == 401
    ch = c.get(f"{u}/1/chart", headers=H, params={"req": json.dumps({"type": "histogram", "x": "v", "bins": 5})})
    assert ch.status_code == 200 and sum(ch.json()["data"][0]["y"]) == 3
    for q in ("{bad", "[]", json.dumps({"type": "sql", "x": "v"}), "x" * 5000):
        assert c.get(f"{u}/1/chart", headers=H, params={"req": q}).status_code == 400
    ok = c.get(f"{u}/2/lod", headers=H, params={"trace": 0, "x0": 100, "x1": 5000, "points": 500})
    assert ok.status_code == 200 and len(ok.json()["x"]) == 500 and ok.json()["lod"] is True
    for q in ({"trace": 0, "x0": 5, "x1": 1}, {"trace": 5, "x0": 0, "x1": 1}, {"trace": 0, "x0": "a", "x1": 1}, {"trace": 0, "x0": 0}):
        assert c.get(f"{u}/2/lod", headers=H, params=q).status_code in (400, 404, 422), q
    assert c.get(f"{u}/1/lod", headers=H, params={"trace": 0, "x0": 0, "x1": 1}).status_code == 400  # a table has no lod data
    assert c.get(f"{u}/2/lod", params={"trace": 0, "x0": 0, "x1": 1}).status_code == 401

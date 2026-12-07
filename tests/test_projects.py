import json
import os

import pytest

from qubit.projects import ID_RE, META, ProjectError, ProjectManager, slugify



def _link_or_skip(target, link):
    try:
        os.symlink(target, link, target_is_directory=target.is_dir())
    except (OSError, NotImplementedError):
        pytest.skip("cannot create symlinks here (Windows without developer mode)")


def _tree(root):
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*"))


@pytest.fixture()
def pm(tmp_path):
    m = ProjectManager(tmp_path / "projects", state_file=tmp_path / "state" / "desktop_state.json")
    m.ensure_default()
    return m


# ---- slugify / ids ---------------------------------------------------------------------------------------------------

def test_slugify_cleans_names():
    assert slugify("My Cool Project!") == "my-cool-project"
    assert slugify("  a__b  --  c ") == "a__b-c"
    assert slugify("Café Ñandú") == "cafe-nandu"
    assert slugify("../../etc/passwd") == "etc-passwd"
    for junk in ("", "   ", "***", "日本語", "-_-", None):
        assert slugify(junk) == "project"


def test_slugify_dedupes_and_limits():
    assert slugify("Alpha", {"alpha"}) == "alpha-2"
    assert slugify("Alpha", {"alpha", "alpha-2"}) == "alpha-3"
    assert slugify("Alpha", {"ALPHA"}) == "alpha-2"  # case-insensitive file systems
    long = slugify("x" * 200, {"x" * 48})
    assert len(long) <= 48 and long.endswith("-2") and ID_RE.fullmatch(long)
    assert slugify("CON") == "con-project" and slugify("lpt1") == "lpt1-project"  # Windows device names
    for name in ("Hello World", "a" * 100, "-x-", "_y_", "9 lives", "Ünï çödé"):
        assert ID_RE.fullmatch(slugify(name))


# ---- ensure_default --------------------------------------------------------------------------------------------------

def test_default_created_with_starter(tmp_path):
    m = ProjectManager(tmp_path / "projects")
    m.ensure_default()
    d = tmp_path / "projects" / "default"
    assert (d / "main.py").read_text("utf-8") == "import qb\n"
    meta = json.loads((d / META).read_text("utf-8"))
    assert set(meta) == {"id", "name", "created_at", "updated_at"} and meta["id"] == "default" and meta["name"] == "Default"
    assert meta["created_at"].endswith("Z") and meta["created_at"] == meta["updated_at"]
    assert [p["id"] for p in m.list()] == ["default"]
    before = _tree(tmp_path / "projects")
    m.ensure_default()  # idempotent
    assert _tree(tmp_path / "projects") == before
    assert not [n for n in before if n.endswith(".qubit-tmp")]  # no temp leftovers (atomic writes)


def test_default_state_file_lives_beside_projects(tmp_path):
    m = ProjectManager(tmp_path / "projects")
    m.ensure_default()
    m.save_state(["default"], "default")
    assert (tmp_path / ".qubit" / "desktop_state.json").is_file()


def test_seed_from_legacy_workspace_is_non_destructive(tmp_path):
    ws = tmp_path / "workspace"
    (ws / "sub").mkdir(parents=True)
    (ws / "__pycache__").mkdir()
    (ws / "a.py").write_text("print('a')\n", "utf-8")
    (ws / "sub" / "b.txt").write_text("b", "utf-8")
    (ws / ".gitkeep").write_text("", "utf-8")
    (ws / "__pycache__" / "a.pyc").write_bytes(b"\0")
    (ws / "stale.py.qubit-tmp").write_text("x", "utf-8")
    m = ProjectManager(tmp_path / "projects", legacy_workspace=ws)
    m.ensure_default()
    d = tmp_path / "projects" / "default"
    assert (d / "a.py").read_text("utf-8") == "print('a')\n" and (d / "sub" / "b.txt").read_text("utf-8") == "b"
    assert not (d / ".gitkeep").exists() and not (d / "__pycache__").exists() and not (d / "stale.py.qubit-tmp").exists()
    assert not (d / "main.py").exists()  # seeded content wins: no starter file
    assert (ws / "a.py").is_file() and (ws / ".gitkeep").is_file() and (ws / "__pycache__" / "a.pyc").is_file()  # legacy untouched
    # copied once: later edits/deletes in the project are never overwritten from the legacy folder
    (d / "a.py").write_text("changed", "utf-8")
    (d / "sub" / "b.txt").unlink()
    ProjectManager(tmp_path / "projects", legacy_workspace=ws).ensure_default()
    assert (d / "a.py").read_text("utf-8") == "changed" and not (d / "sub" / "b.txt").exists()


def test_seed_skips_symlinks(tmp_path):
    ws = tmp_path / "workspace"
    ws.mkdir()
    (ws / "a.py").write_text("x = 1\n", "utf-8")
    secret = tmp_path / "secret.txt"
    secret.write_text("outside", "utf-8")
    _link_or_skip(secret, ws / "link.txt")
    ProjectManager(tmp_path / "projects", legacy_workspace=ws).ensure_default()
    d = tmp_path / "projects" / "default"
    assert (d / "a.py").is_file() and not os.path.lexists(d / "link.txt")


@pytest.mark.parametrize("setup", ["missing", "empty", "gitkeep_only", "cache_only"])
def test_starter_when_legacy_has_no_files(tmp_path, setup):
    ws = tmp_path / "workspace"
    if setup != "missing":
        ws.mkdir()
    if setup == "gitkeep_only":
        (ws / ".gitkeep").write_text("", "utf-8")
    if setup == "cache_only":
        (ws / "__pycache__").mkdir()
        (ws / "__pycache__" / "x.pyc").write_bytes(b"\0")
    ProjectManager(tmp_path / "projects", legacy_workspace=ws).ensure_default()
    assert (tmp_path / "projects" / "default" / "main.py").read_text("utf-8") == "import qb\n"


def test_no_default_or_seed_when_projects_exist(tmp_path):
    ws = tmp_path / "workspace"
    ws.mkdir()
    (ws / "a.py").write_text("x", "utf-8")
    (tmp_path / "projects" / "mine").mkdir(parents=True)
    m = ProjectManager(tmp_path / "projects", legacy_workspace=ws)
    m.ensure_default()
    assert not (tmp_path / "projects" / "default").exists()
    assert [p["id"] for p in m.list()] == ["mine"]  # a bare folder is adopted, metadata written
    assert (tmp_path / "projects" / "mine" / META).is_file()


def test_ensure_default_sweeps_interrupted_leftovers(tmp_path):
    root = tmp_path / "projects"
    (root / ".default.qubit-tmp").mkdir(parents=True)
    (root / ".default.qubit-tmp" / "junk.py").write_text("x", "utf-8")
    (root / ".deleted-old-1234abcd").mkdir()
    ProjectManager(root).ensure_default()
    assert sorted(p.name for p in root.iterdir()) == ["default"]


def test_legacy_workspace_containing_projects_is_not_copied_into_itself(tmp_path):
    ws = tmp_path / "workspace"
    ws.mkdir()
    (ws / "a.py").write_text("x", "utf-8")
    ProjectManager(ws / "projects", legacy_workspace=ws).ensure_default()
    d = ws / "projects" / "default"
    assert (d / "a.py").is_file() and not (d / "projects").exists()


# ---- create / list / get ---------------------------------------------------------------------------------------------

def test_create_and_slug_dedup(pm):
    a, b, c = pm.create("My Project"), pm.create("My Project"), pm.create("my project")
    assert (a["id"], b["id"], c["id"]) == ("my-project", "my-project-2", "my-project-3")
    assert a["name"] == "My Project" and a["created_at"] == a["updated_at"]
    assert pm.create("日本語")["id"] == "project" and pm.create("???")["id"] == "project-2"
    meta, d = pm.get("my-project")
    assert meta == a and (d / "main.py").read_text("utf-8") == "import qb\n" and (d / META).is_file()
    assert [p["id"] for p in pm.list()][0] == "default"


def test_create_name_validation(pm):
    for bad in ("", "   ", "x" * 81, "a\nb", "a\x00b", 5):  # None now means "auto-name" (Step 1.4d-1)
        with pytest.raises(ProjectError) as e:
            pm.create(bad)
        assert e.value.status == 400
    assert pm.create("n" * 80)["name"] == "n" * 80
    assert pm.create("  padded  ")["name"] == "padded"


def test_create_never_reuses_an_existing_folder_name(pm):
    (pm.root / "taken").write_text("a file, not a project", "utf-8")
    assert pm.create("Taken")["id"] == "taken-2"


def test_list_order_default_first_then_created(pm):
    for n in ("zeta", "alpha", "mid"):
        pm.create(n)
    assert [p["id"] for p in pm.list()] == ["default", "zeta", "alpha", "mid"]
    assert set(pm.list()[0]) == {"id", "name", "created_at", "updated_at"}


def test_order_and_timestamps_survive_a_stuck_clock(pm, monkeypatch):
    """Windows can return the same time twice: creation order and updated_at must still be strictly increasing."""
    import qubit.projects as mod
    from datetime import datetime, timezone

    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2000, 1, 1, tzinfo=timezone.utc)

    monkeypatch.setattr(mod, "datetime", Frozen)
    for n in ("zeta", "alpha", "mid"):
        pm.create(n)
    assert [p["id"] for p in pm.list()] == ["default", "zeta", "alpha", "mid"]
    stamps = [p["created_at"] for p in pm.list()]
    assert stamps == sorted(set(stamps))
    r1 = pm.rename("zeta", "Z1")
    r2 = pm.rename("zeta", "Z2")
    assert r1["updated_at"] < r2["updated_at"]


def test_list_repairs_corrupt_metadata(pm):
    pm.create("Fix Me")
    (pm.root / "fix-me" / META).write_text("{not json", "utf-8")
    p = next(x for x in pm.list() if x["id"] == "fix-me")
    assert p["name"] == "fix-me" and p["created_at"]
    assert json.loads((pm.root / "fix-me" / META).read_text("utf-8"))["id"] == "fix-me"
    (pm.root / "fix-me" / META).write_text(json.dumps({"id": "other", "name": "Ok"}), "utf-8")
    p = next(x for x in pm.list() if x["id"] == "fix-me")
    assert p["id"] == "fix-me" and p["name"] == "Ok"  # the folder name wins over a hand-edited id


# ---- rename / delete -------------------------------------------------------------------------------------------------

def test_rename_keeps_id_and_folder(pm):
    a = pm.create("Old Name")
    r = pm.rename("old-name", "  New Name ")
    assert r["id"] == "old-name" and r["name"] == "New Name"
    assert r["created_at"] == a["created_at"] and r["updated_at"] > a["updated_at"]
    assert (pm.root / "old-name").is_dir() and not (pm.root / "new-name").exists()
    assert json.loads((pm.root / "old-name" / META).read_text("utf-8")) == r
    assert pm.get("old-name")[0] == r
    for bad in ("", "  ", "x" * 81):
        with pytest.raises(ProjectError) as e:
            pm.rename("old-name", bad)
        assert e.value.status == 400
    with pytest.raises(ProjectError) as e:
        pm.rename("ghost", "x")
    assert e.value.status == 404


def test_delete_refuses_last_project_then_deletes(pm):
    with pytest.raises(ProjectError) as e:
        pm.delete("default")
    assert e.value.status == 400 and (pm.root / "default").is_dir()
    pm.create("Second")
    (pm.root / "second" / "sub").mkdir()
    (pm.root / "second" / "sub" / "f.py").write_text("x", "utf-8")
    assert pm.delete("second") is None
    assert [p["id"] for p in pm.list()] == ["default"] and not (pm.root / "second").exists()
    assert [p.name for p in pm.root.iterdir()] == ["default"]  # no tombstone left behind
    with pytest.raises(ProjectError) as e:
        pm.delete("second")
    assert e.value.status == 404
    with pytest.raises(ProjectError):  # default can go once another project exists
        pm.delete("default")
    pm.create("Third")
    pm.delete("default")
    assert [p["id"] for p in pm.list()] == ["third"]


def test_delete_removes_read_only_files(pm):
    pm.create("Locked")
    f = pm.root / "locked" / "ro.txt"
    f.write_text("x", "utf-8")
    os.chmod(f, 0o444)
    pm.delete("locked")
    assert not (pm.root / "locked").exists()


# ---- bad ids / traversal / links -------------------------------------------------------------------------------------

BAD_IDS = ["", "..", ".", "../x", "../../etc", "a/b", "a\\b", "A", "Upper", "-lead", "_lead", ".hidden", "sp ace", "a" * 49,
           "x\x00y", "c:", "default/..", "default\n", "%2e%2e", "ünï"]


@pytest.mark.parametrize("bad", BAD_IDS)
def test_bad_ids_rejected_everywhere(pm, bad):
    outside = pm.root.parent / "outside"
    outside.mkdir(exist_ok=True)
    for call in (lambda: pm.get(bad), lambda: pm.rename(bad, "x"), lambda: pm.delete(bad)):
        with pytest.raises(ProjectError) as e:
            call()
        assert e.value.status == 400
    assert outside.is_dir() and (pm.root / "default").is_dir()


def test_non_string_ids_rejected(pm):
    for bad in (None, 5, ["default"], b"default"):
        with pytest.raises(ProjectError) as e:
            pm.get(bad)
        assert e.value.status == 400


def test_valid_but_missing_is_404(pm):
    for pid in ("ghost", "a" * 48, "0", "a_b-c"):
        with pytest.raises(ProjectError) as e:
            pm.get(pid)
        assert e.value.status == 404


def test_symlinked_project_is_refused_and_unlisted(pm, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.py").write_text("x", "utf-8")
    _link_or_skip(outside, pm.root / "evil")
    for call in (lambda: pm.get("evil"), lambda: pm.rename("evil", "x"), lambda: pm.delete("evil")):
        with pytest.raises(ProjectError) as e:
            call()
        assert e.value.status == 400
    assert [p["id"] for p in pm.list()] == ["default"]
    assert (outside / "secret.py").is_file()  # never followed, never deleted
    assert pm.create("Evil")["id"] == "evil-2"  # and the name stays reserved


def test_get_returns_resolved_dir_inside_root(pm):
    _, d = pm.get("default")
    assert d == pm.root / "default" and d.parent == pm.root


# ---- state -----------------------------------------------------------------------------------------------------------

def test_state_defaults_to_first_project(pm):
    assert pm.get_state() == {"open": ["default"], "active": "default"}


def test_state_roundtrip_persists_across_instances(pm):
    pm.create("P Two")
    pm.create("P Three")
    s = pm.save_state(["p-three", "default"], "default")
    assert s == {"open": ["p-three", "default"], "active": "default"}
    assert pm.get_state() == s
    again = ProjectManager(pm.root, state_file=pm.state_file)
    assert again.get_state() == s
    assert json.loads(pm.state_file.read_text("utf-8")) == s


def test_state_filters_unknown_and_duplicate_ids(pm):
    pm.create("Two")
    s = pm.save_state(["ghost", "two", "two", "../x", "default", 5, None], "ghost")
    assert s == {"open": ["two", "default"], "active": "two"}  # bad active -> first open


def test_state_empty_or_missing_falls_back_to_first_project(pm):
    pm.create("Two")
    assert pm.save_state([], None) == {"open": ["default"], "active": "default"}
    assert pm.save_state(["ghost"], "ghost") == {"open": ["default"], "active": "default"}
    assert pm.save_state(["two"], None) == {"open": ["two"], "active": "two"}
    assert pm.save_state([], "two") == {"open": ["default", "two"], "active": "two"}
    assert pm.save_state(["default"], "two") == {"open": ["default", "two"], "active": "two"}  # active is always open


def test_state_forgets_deleted_projects(pm):
    pm.create("Two")
    pm.save_state(["two", "default"], "two")
    pm.delete("two")
    assert pm.get_state() == {"open": ["default"], "active": "default"}


def test_state_survives_corrupt_file_and_validates_types(pm):
    pm.state_file.parent.mkdir(parents=True, exist_ok=True)
    for junk in ("{nope", "[]", '{"open": "default", "active": 7}'):
        pm.state_file.write_text(junk, "utf-8")
        assert pm.get_state() == {"open": ["default"], "active": "default"}
    for bad in ("default", None, 5):
        with pytest.raises(ProjectError) as e:
            pm.save_state(bad, None)
        assert e.value.status == 400
    with pytest.raises(ProjectError):
        pm.save_state(["default"], 5)


# ---- HTTP API --------------------------------------------------------------------------------------------------------

PORT, TOKEN = 8765, "test-token"
H = {"X-Qubit-Token": TOKEN}


@pytest.fixture()
def client(tmp_path):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient
    from qubit.server import create_app

    ws, fe = tmp_path / "ws", tmp_path / "fe"
    ws.mkdir(), fe.mkdir()
    (fe / "index.html").write_text('<meta name="qubit-token" content="__TOKEN__">', "utf-8")
    (ws / "ok.py").write_text("print('from ws')\n", "utf-8")
    app = create_app(ws, TOKEN, PORT, vendor=tmp_path / "vendor", frontend=fe, runs=tmp_path / "runs")
    c = TestClient(app, base_url=f"http://127.0.0.1:{PORT}")
    c.tmp = tmp_path
    return c


def test_api_isolated_and_seeded_from_workspace(client):
    pm = client.app.state.projects
    assert isinstance(pm, ProjectManager)
    assert pm.root == (client.tmp / "projects").resolve() and pm.state_file == client.tmp / "desktop_state.json"
    assert (client.tmp / "projects" / "default" / "ok.py").read_text("utf-8") == "print('from ws')\n"
    assert (client.tmp / "ws" / "ok.py").is_file()  # legacy workspace untouched


def test_api_explicit_projects_dir(tmp_path):
    pytest.importorskip("fastapi")
    from qubit.server import create_app
    ws, fe = tmp_path / "ws", tmp_path / "fe"
    fe.mkdir()
    app = create_app(ws, TOKEN, PORT, vendor=tmp_path / "v", frontend=fe, runs=tmp_path / "runs", projects_dir=tmp_path / "elsewhere")
    assert (tmp_path / "elsewhere" / "default" / "main.py").is_file() and not (tmp_path / "projects").exists()
    assert app.state.projects.root == (tmp_path / "elsewhere").resolve()


def test_api_requires_token_and_trusted_origin(client):
    calls = [("get", "/api/projects", None), ("post", "/api/projects", {"name": "x"}), ("patch", "/api/projects/default", {"name": "x"}),
             ("delete", "/api/projects/default", None), ("post", "/api/projects/state", {"open": [], "active": None})]
    for method, url, body in calls:
        kw = {"json": body} if body is not None else {}
        assert getattr(client, method)(url, **kw).status_code == 401
        assert getattr(client, method)(url, headers={"X-Qubit-Token": "nope"}, **kw).status_code == 401
        assert getattr(client, method)(url, headers={**H, "Origin": "http://evil.example"}, **kw).status_code == 403
        assert getattr(client, method)(url, headers={**H, "Host": "evil.example"}, **kw).status_code == 403
    assert [p["id"] for p in client.get("/api/projects", headers=H).json()["projects"]] == ["default"]  # nothing above changed it


def test_api_list_shape(client):
    r = client.get("/api/projects", headers=H)
    assert r.status_code == 200
    j = r.json()
    assert set(j) == {"projects", "state"} and j["state"] == {"open": ["default"], "active": "default"}
    assert j["projects"][0]["id"] == "default" and j["projects"][0]["name"] == "Default"
    assert set(j["projects"][0]) == {"id", "name", "created_at", "updated_at", "color", "file_count", "size_bytes", "last_modified"}


def test_api_crud(client):
    r = client.post("/api/projects", headers=H, json={"name": "Spin Chain"})
    assert r.status_code == 201 and r.json()["id"] == "spin-chain" and r.json()["name"] == "Spin Chain"
    assert client.post("/api/projects", headers=H, json={"name": "Spin Chain"}).json()["id"] == "spin-chain-2"
    assert (client.tmp / "projects" / "spin-chain" / "main.py").read_text("utf-8") == "import qb\n"
    ids = [p["id"] for p in client.get("/api/projects", headers=H).json()["projects"]]
    assert ids == ["default", "spin-chain", "spin-chain-2"]

    r = client.patch("/api/projects/spin-chain", headers=H, json={"name": "Renamed"})
    assert r.status_code == 200 and r.json()["id"] == "spin-chain" and r.json()["name"] == "Renamed"
    assert [p["name"] for p in client.get("/api/projects", headers=H).json()["projects"]][1] == "Renamed"

    assert client.delete("/api/projects/spin-chain-2", headers=H).json() == {"ok": True}
    assert not (client.tmp / "projects" / "spin-chain-2").exists()
    assert client.delete("/api/projects/spin-chain-2", headers=H).status_code == 404
    assert client.patch("/api/projects/ghost", headers=H, json={"name": "x"}).status_code == 404


def test_api_errors_map_to_status(client):
    assert client.post("/api/projects", headers=H, json={"name": ""}).status_code == 400
    assert client.post("/api/projects", headers=H, json={"name": "x" * 81}).status_code == 400
    assert client.post("/api/projects", headers=H, json={}).status_code == 422  # pydantic: missing field
    assert client.patch("/api/projects/default", headers=H, json={"name": "  "}).status_code == 400
    r = client.delete("/api/projects/default", headers=H)  # the last project
    assert r.status_code == 400 and "last project" in r.json()["detail"]
    for bad in ("UPPER", "-x", "a%20b", "x" * 49, "a%5Cb"):
        assert client.patch(f"/api/projects/{bad}", headers=H, json={"name": "x"}).status_code == 400, bad
        assert client.delete(f"/api/projects/{bad}", headers=H).status_code == 400, bad
    assert (client.tmp / "projects" / "default").is_dir()


def test_api_state_roundtrip(client):
    client.post("/api/projects", headers=H, json={"name": "Two"})
    r = client.post("/api/projects/state", headers=H, json={"open": ["two", "ghost", "default"], "active": "two"})
    assert r.status_code == 200 and r.json() == {"ok": True, "state": {"open": ["two", "default"], "active": "two"}}
    assert client.get("/api/projects", headers=H).json()["state"] == {"open": ["two", "default"], "active": "two"}
    assert json.loads((client.tmp / "desktop_state.json").read_text("utf-8")) == {"open": ["two", "default"], "active": "two"}
    r = client.post("/api/projects/state", headers=H, json={"open": [], "active": None})
    assert r.json()["state"] == {"open": ["default"], "active": "default"}
    assert client.post("/api/projects/state", headers=H, json={"open": "default"}).status_code == 422
    client.delete("/api/projects/default", headers=H)
    assert client.get("/api/projects", headers=H).json()["state"] == {"open": ["two"], "active": "two"}


def test_api_project_named_state_does_not_collide_with_state_route(client):
    assert client.post("/api/projects", headers=H, json={"name": "State"}).json()["id"] == "state"
    assert client.post("/api/projects/state", headers=H, json={"open": ["state"], "active": "state"}).json()["state"]["active"] == "state"
    assert client.patch("/api/projects/state", headers=H, json={"name": "S2"}).json()["name"] == "S2"


# ---- per-project backend isolation (Step 1.3) ------------------------------------------------------------------------

WSH = {"host": f"127.0.0.1:{PORT}"}


def HP(pid):
    return {**H, "X-Qubit-Project": pid}


def _mk(client, *names):
    for n in names:
        assert client.post("/api/projects", headers=H, json={"name": n}).status_code == 201


def _names(client, **kw):
    return [n["name"] for n in client.get("/api/tree", **kw).json()]


def test_project_files_are_isolated(client):
    _mk(client, "p1", "p2")
    assert client.put("/api/file", headers=HP("p1"), json={"path": "only_p1.py", "content": "x = 1\r\n"}).status_code == 200
    assert (client.tmp / "projects" / "p1" / "only_p1.py").read_text("utf-8") == "x = 1\n"
    assert client.get("/api/file", headers=HP("p1"), params={"path": "only_p1.py"}).json()["content"] == "x = 1\n"
    assert client.get("/api/file", headers=HP("p2"), params={"path": "only_p1.py"}).status_code == 404
    assert "only_p1.py" in _names(client, headers=HP("p1"))
    assert "only_p1.py" not in _names(client, headers=HP("p2"))
    assert "only_p1.py" not in _names(client, headers=H)  # default (legacy) workspace
    assert not (client.tmp / "ws" / "only_p1.py").exists() and not (client.tmp / "projects" / "default" / "only_p1.py").exists()
    assert "ok.py" in _names(client, headers=H) and "ok.py" not in _names(client, headers=HP("p1"))  # a new project is not the legacy ws
    # the query parameter works like the header, and wins when both are present
    assert "only_p1.py" in _names(client, headers=H, params={"project": "p1"})
    assert "only_p1.py" in _names(client, headers=HP("p2"), params={"project": "p1"})
    assert client.get("/api/tree", headers=HP("")).status_code == 200  # empty = no project = legacy


def test_project_file_operations_stay_inside_the_project(client):
    _mk(client, "p1", "p2")
    h = HP("p1")
    assert client.post("/api/create", headers=h, json={"path": "d/a.py"}).status_code == 200
    assert client.post("/api/create", headers=h, json={"path": "d/a.py"}).status_code == 409
    assert client.post("/api/copy", headers=h, json={"src": "d/a.py", "dst": "d/b.py"}).status_code == 200
    assert client.post("/api/rename", headers=h, json={"src": "d/b.py", "dst": "c.py"}).status_code == 200
    assert (client.tmp / "projects" / "p1" / "c.py").is_file()
    assert client.post("/api/rename", headers=HP("p2"), json={"src": "c.py", "dst": "z.py"}).status_code == 404  # not p2's file
    for bad in ("../x.py", "..\\x.py", "../p2/x.py", "C:/x.py"):
        assert client.put("/api/file", headers=h, json={"path": bad, "content": "x"}).status_code == 400, bad
        assert client.post("/api/copy", headers=h, json={"src": "c.py", "dst": bad}).status_code == 400, bad
    assert not (client.tmp / "projects" / "x.py").exists() and not (client.tmp / "projects" / "p2" / "x.py").exists()
    assert client.delete("/api/file", headers=HP("p2"), params={"path": "c.py"}).status_code == 404
    assert client.delete("/api/file", headers=h, params={"path": "c.py"}).status_code == 200
    assert client.delete("/api/file", headers=h, params={"path": ""}).status_code in (400, 404)  # the project root itself


def test_project_contexts_are_separate_objects(client):
    _mk(client, "p1", "p2")
    for p in ("p1", "p2"):
        client.get("/api/tree", headers=HP(p))
    ctxs, app = client.app.state.project_contexts, client.app
    assert set(ctxs) == {"p1", "p2"}
    a, b = ctxs["p1"], ctxs["p2"]
    assert a.workspace == (client.tmp / "projects" / "p1").resolve() and b.workspace == (client.tmp / "projects" / "p2").resolve()
    assert a.runner is not b.runner and a.session is not b.session and a.store is not b.store
    assert a.runner is not app.state.runner and a.session is not app.state.session
    assert a.store.root == client.tmp / "runs" / "p1" and b.store.root == client.tmp / "runs" / "p2"
    assert a.runner.workspace == a.workspace and a.session.workspace == a.workspace
    client.get("/api/tree", headers=HP("p1"))
    assert client.app.state.project_contexts["p1"] is a  # cached, not rebuilt


def test_project_runs_are_isolated(client):
    _mk(client, "p1", "p2")
    assert client.get("/api/runs", headers=HP("p1")).json() == []
    rid, _ = client.app.state.project_contexts["p1"].store.new("seeded.py")  # seeded straight into p1's store
    assert [r["id"] for r in client.get("/api/runs", headers=HP("p1")).json()] == [rid]
    assert client.get("/api/runs", headers=HP("p2")).json() == []
    assert client.get("/api/runs", headers=H).json() == []  # legacy store untouched
    assert client.get(f"/api/run/{rid}/items", headers=HP("p1")).status_code == 200
    assert client.get(f"/api/run/{rid}/items", headers=HP("p2")).status_code == 404
    assert client.get(f"/api/run/{rid}/items", headers=H).status_code == 404
    assert client.delete(f"/api/run/{rid}", headers=HP("p2")).status_code in (400, 404)  # p2 cannot delete p1's run
    assert len(client.get("/api/runs", headers=HP("p1")).json()) == 1
    assert client.delete("/api/runs", headers=HP("p2")).json()["deleted"] == 0
    assert client.delete("/api/runs", headers=HP("p1")).json()["deleted"] == 1
    assert client.get("/api/runs", headers=HP("p1")).json() == []


def test_ws_run_in_project_uses_its_workspace_and_store(client):
    _mk(client, "p1", "p2")
    client.put("/api/file", headers=HP("p1"), json={"path": "hello.py", "content": "import os\nprint('hi from', os.path.basename(os.getcwd()))\n"})
    with client.websocket_connect(f"/ws?token={TOKEN}&project=p1", headers=WSH) as w:
        assert w.receive_json()["type"] == "session"
        w.send_json({"type": "run", "path": "hello.py"})
        msgs = []
        while not msgs or msgs[-1]["type"] != "exit":
            msgs.append(w.receive_json())
    assert msgs[-1]["code"] == 0 and "hi from p1" in "".join(m.get("data", "") for m in msgs)
    runs = client.get("/api/runs", headers=HP("p1")).json()
    assert [r["path"] for r in runs] == ["hello.py"]
    assert client.get("/api/runs", headers=HP("p2")).json() == [] and client.get("/api/runs", headers=H).json() == []
    assert (client.tmp / "runs" / "p1" / runs[0]["id"]).is_dir() and not (client.tmp / "runs" / runs[0]["id"]).exists()
    with client.websocket_connect(f"/ws?token={TOKEN}&project=p2", headers=WSH) as w:  # the legacy ws file is not p2's
        w.receive_json()
        w.send_json({"type": "run", "path": "hello.py"})
        assert "Not a Python file" in w.receive_json()["message"]


def test_ws_rejects_bad_project_before_accept(client):
    _mk(client, "p1")
    for path in ("/ws", "/ws/term"):
        for bad in ("ghost", "UPPER", "../x", "a%20b"):
            with pytest.raises(Exception) as e:
                with client.websocket_connect(f"{path}?token={TOKEN}&project={bad}", headers=WSH) as w:
                    w.receive_json()
            assert getattr(e.value, "code", 1008) == 1008, (path, bad)
    assert client.app.state.project_contexts == {}  # nothing was created for a rejected project
    with client.websocket_connect(f"/ws?token={TOKEN}", headers=WSH) as w:  # no project: legacy, as before
        assert w.receive_json()["type"] == "session"


def test_terminal_starts_in_the_project_folder(client, monkeypatch):
    import qubit.term as term_mod
    from qubit import ROOT
    _mk(client, "p1")
    seen = []

    class FakePty:
        def __init__(self, cwd, cols=100, rows=30, argv=None):
            seen.append(cwd)
            raise OSError("no terminal in tests")

    monkeypatch.setattr(term_mod, "Pty", FakePty)
    for q, want in (("&project=p1", (client.tmp / "projects" / "p1").resolve()), ("", ROOT)):
        with client.websocket_connect(f"/ws/term?token={TOKEN}{q}", headers=WSH) as w:
            assert w.receive_json()["type"] == "error"
        assert seen[-1] == want


def test_health_scoped_to_project(client):
    _mk(client, "p1")
    pub = client.get("/api/health")
    assert pub.status_code == 200 and pub.json()["ok"] is True  # still public without a project
    assert client.get("/api/health", params={"project": "p1"}).status_code == 401  # naming a project needs the token
    h1 = client.get("/api/health", headers=HP("p1")).json()
    assert h1["ok"] is True and h1["running"] is False and h1["ws"] != pub.json()["ws"]
    assert client.get("/api/health", headers={**H}, params={"project": "p1"}).json()["ws"] == h1["ws"]
    assert client.get("/api/health", headers=HP("ghost")).status_code == 404
    assert client.get("/api/health", headers=HP("BAD ID")).status_code == 400
    ctx = client.app.state.project_contexts["p1"]
    ctx.runner.proc = object()  # busy
    try:
        assert client.get("/api/health", headers=HP("p1")).json()["running"] is True
        assert client.get("/api/health").json()["running"] is False  # the legacy runner is a different one
    finally:
        ctx.runner.proc = None


def test_unknown_or_invalid_project_header_is_rejected_everywhere(client):
    calls = [("get", "/api/tree", None), ("get", "/api/runs", None), ("get", "/api/file?path=ok.py", None), ("delete", "/api/runs", None),
             ("put", "/api/file", {"path": "a.py", "content": ""}), ("post", "/api/create", {"path": "a.py"}),
             ("get", "/api/run/1/items", None), ("post", "/api/lang/lint", {"code": "x=1"})]
    for method, url, body in calls:
        kw = {"json": body} if body is not None else {}
        assert getattr(client, method)(url, headers=HP("ghost"), **kw).status_code == 404, url
        for bad in ("UPPER", "../x", "a%b", "x" * 49):
            assert getattr(client, method)(url, headers=HP(bad), **kw).status_code == 400, (url, bad)
        assert getattr(client, method)(url, headers={"X-Qubit-Project": "p1"}, **kw).status_code == 401, url  # token still required
    assert not (client.tmp / "projects" / "ghost").exists() and not (client.tmp / "runs" / "ghost").exists()


def test_delete_project_cleans_its_context_and_runs(client):
    _mk(client, "p1", "p2")
    client.get("/api/runs", headers=HP("p1"))
    client.get("/api/runs", headers=HP("p2"))
    client.app.state.project_contexts["p1"].store.new("a.py")
    assert set(client.app.state.project_contexts) == {"p1", "p2"} and (client.tmp / "runs" / "p1" / "1").is_dir()
    assert client.delete("/api/projects/p1", headers=H).json() == {"ok": True}
    assert set(client.app.state.project_contexts) == {"p2"}
    assert not (client.tmp / "projects" / "p1").exists() and not (client.tmp / "runs" / "p1").exists()
    assert client.get("/api/tree", headers=HP("p1")).status_code == 404  # the id is gone for good
    assert client.get("/api/runs", headers=HP("p1")).status_code == 404
    assert client.get("/api/tree", headers=HP("p2")).status_code == 200 and (client.tmp / "runs" / "p2").is_dir()  # others untouched
    assert client.delete("/api/projects/p1", headers=H).status_code == 404
    _mk(client, "p1")  # the same id can be created again, with a fresh context and an empty history
    assert client.get("/api/runs", headers=HP("p1")).json() == []


def test_delete_project_that_was_never_used_has_no_context(client):
    _mk(client, "idle")
    assert "idle" not in client.app.state.project_contexts
    assert client.delete("/api/projects/idle", headers=H).json() == {"ok": True}
    assert not (client.tmp / "projects" / "idle").exists()


def test_delete_project_with_active_run_is_refused(client):
    from types import SimpleNamespace
    _mk(client, "p1")
    client.get("/api/tree", headers=HP("p1"))
    ctx = client.app.state.project_contexts["p1"]
    ctx.runner.proc = SimpleNamespace(poll=lambda: 0)  # a Run in progress
    try:
        r = client.delete("/api/projects/p1", headers=H)
        assert r.status_code == 409 and "active run" in r.json()["detail"]
        assert client.app.state.project_contexts["p1"] is ctx and (client.tmp / "projects" / "p1").is_dir()
    finally:
        ctx.runner.proc = None
    ctx.session.p, ctx.session.cell = SimpleNamespace(poll=lambda: None), "c1"  # a session cell in progress
    try:
        assert client.delete("/api/projects/p1", headers=H).status_code == 409
        assert (client.tmp / "projects" / "p1").is_dir()
    finally:
        ctx.session.p = ctx.session.cell = None
    assert client.delete("/api/projects/p1", headers=H).json() == {"ok": True}


def test_failed_delete_keeps_the_context(client):
    client.get("/api/tree", headers=HP("default"))
    ctx = client.app.state.project_contexts["default"]
    r = client.delete("/api/projects/default", headers=H)  # the last project cannot be deleted
    assert r.status_code == 400 and "last project" in r.json()["detail"]
    assert client.app.state.project_contexts["default"] is ctx
    assert client.get("/api/tree", headers=HP("default")).status_code == 200


def test_stop_all_stops_every_project_runner_and_session(client):
    _mk(client, "p1", "p2")
    for p in ("p1", "p2"):
        client.get("/api/tree", headers=HP(p))
    stopped = []
    app = client.app
    for pid, c in [("legacy", None), *app.state.project_contexts.items()]:
        r, s = (app.state.runner, app.state.session) if c is None else (c.runner, c.session)
        r.stop = (lambda pid=pid: stopped.append(("runner", pid)))
        s.kill = (lambda pid=pid: stopped.append(("session", pid)))
    app.state.stop_all()
    assert sorted(stopped) == sorted([(k, p) for p in ("legacy", "p1", "p2") for k in ("runner", "session")])


# ---- Step 1.4d-1: clean "New Project" + Import Folder ----------------------------------------------------------------

def _src(tmp_path, name="MyCode"):
    s = tmp_path / "src" / name
    (s / "sub").mkdir(parents=True)
    (s / "a.py").write_text("print('a')\n", "utf-8")
    (s / "sub" / "b.txt").write_text("b", "utf-8")
    for d in (".git", ".venv", "venv", "__pycache__", "node_modules", ".qubit", "sub/__pycache__"):
        (s / d).mkdir(parents=True, exist_ok=True)
        (s / d / "junk.txt").write_text("x", "utf-8")
    for f in ("c.pyc", "d.parquet", "e.npy", "sub/f.pyc"):
        (s / f).write_bytes(b"\0" * 10)
    return s


def test_new_project_unique_names_and_seed(pm):
    metas = [pm.create() for _ in range(3)]
    assert [m["name"] for m in metas] == ["New Project", "New Project 2", "New Project 3"]
    assert [m["id"] for m in metas] == ["new-project", "new-project-2", "new-project-3"]
    d = pm.root / "new-project"
    assert sorted(p.name for p in d.iterdir()) == [META, "main.py"]  # exactly one seeded file besides the metadata
    text = (d / "main.py").read_text("utf-8")
    assert text.startswith("#") and "import qb" in text
    compile(text, "main.py", "exec")
    assert pm.create("New Project")["name"] == "New Project"  # an explicit name is taken as given


def test_new_project_skips_a_name_used_by_a_rename(pm):
    pm.create()
    pm.rename("new-project", "Other")
    pm.create("Taken")
    pm.rename("taken", "New Project")
    assert pm.create()["name"] == "New Project 2"


def test_import_copies_files_and_skips_ignored(pm, tmp_path):
    s = _src(tmp_path)
    before = _tree(s)
    m = pm.import_folder(str(s))
    assert m["name"] == "MyCode" and m["id"] == "mycode"
    got = _tree(pm.root / "mycode")
    assert got == sorted([META, "a.py", "sub", "sub/b.txt"])
    assert (pm.root / "mycode" / "a.py").read_text("utf-8") == "print('a')\n"
    assert _tree(s) == before and (s / ".git" / "junk.txt").is_file()  # source untouched
    assert pm.get("mycode")[0] == m
    assert not [p for p in pm.root.iterdir() if p.name.endswith(".qubit-tmp")]
    assert pm.import_folder(str(s))["name"] == "MyCode 2"  # unique like New Project
    assert pm.import_folder(str(s), "Mine")["name"] == "Mine"


def test_import_replaces_existing_project_metadata(pm, tmp_path):
    s = _src(tmp_path)
    old = json.dumps({"id": "zzz", "name": "Evil", "created_at": "2000-01-01T00:00:00Z", "updated_at": "2000-01-01T00:00:00Z"})
    (s / META).write_text(old, "utf-8")
    m = pm.import_folder(str(s))
    assert m["id"] == "mycode" and m["name"] == "MyCode" and m["created_at"] > "2001"
    assert json.loads((pm.root / "mycode" / META).read_text("utf-8")) == m
    assert (s / META).read_text("utf-8") == old


def test_import_size_and_file_count_caps(pm, tmp_path, monkeypatch):
    import qubit.projects as mod
    s = _src(tmp_path)
    (s / "big.bin").write_bytes(b"\0" * 2_000_000)
    monkeypatch.setenv("QUBIT_IMPORT_MAX_MB", "1")
    with pytest.raises(ProjectError) as e:
        pm.import_folder(str(s))
    assert e.value.status == 400 and "limit" in e.value.message
    assert [p["id"] for p in pm.list()] == ["default"] and [p.name for p in pm.root.iterdir()] == ["default"]  # nothing created
    monkeypatch.setenv("QUBIT_IMPORT_MAX_MB", "5")
    assert pm.import_folder(str(s))["id"] == "mycode"
    monkeypatch.setattr(mod, "IMPORT_MAX_FILES", 2)
    with pytest.raises(ProjectError) as e:
        pm.import_folder(str(s))
    assert e.value.status == 400 and "files" in e.value.message
    assert "mycode-2" not in os.listdir(pm.root)


def test_import_ignored_data_does_not_count_toward_cap(pm, tmp_path, monkeypatch):
    s = _src(tmp_path)
    (s / "huge.parquet").write_bytes(b"\0" * 2_000_000)
    monkeypatch.setenv("QUBIT_IMPORT_MAX_MB", "1")
    assert pm.import_folder(str(s))["id"] == "mycode"
    assert not (pm.root / "mycode" / "huge.parquet").exists()


def test_import_rejects_bad_sources(pm, tmp_path):
    from qubit import ROOT
    f = tmp_path / "file.txt"
    f.write_text("x", "utf-8")
    inside = pm.root / "default"
    nested = inside / "sub"
    nested.mkdir()
    for bad in ("", "   ", None, 5, str(tmp_path / "nope"), str(f), "relative/dir", str(pm.root), str(inside), str(nested),
                str(pm.root.parent), str(ROOT), str(ROOT.parent)):
        with pytest.raises(ProjectError) as e:
            pm.import_folder(bad)
        assert e.value.status == 400 and e.value.message, bad
    assert [p["id"] for p in pm.list()] == ["default"] and _tree(inside) == sorted([META, "main.py", "sub"])


def test_import_failure_cleans_up(pm, tmp_path, monkeypatch):
    import qubit.projects as mod
    s = _src(tmp_path)
    real = mod.shutil.copytree

    def boom(src, dst, *a, **kw):
        real(src, dst, *a, **kw)  # a complete copy exists on disk, then the failure happens
        raise OSError(13, "Permission denied")

    monkeypatch.setattr(mod.shutil, "copytree", boom)
    with pytest.raises(ProjectError) as e:
        pm.import_folder(str(s))
    assert e.value.status == 400 and "Permission denied" in e.value.message
    assert [p.name for p in pm.root.iterdir()] == ["default"]
    assert (s / "a.py").is_file()


def test_import_skips_symlinks(pm, tmp_path):
    s = _src(tmp_path)
    secret = tmp_path / "secret.txt"
    secret.write_text("outside", "utf-8")
    _link_or_skip(secret, s / "link.txt")
    pm.import_folder(str(s))
    assert not os.path.lexists(pm.root / "mycode" / "link.txt")


def test_api_new_project_and_import(client, tmp_path):
    r = client.post("/api/projects", headers=H, json={"name": None})
    assert r.status_code == 201 and r.json()["name"] == "New Project"
    assert client.post("/api/projects", headers=H, json={"name": None}).json()["name"] == "New Project 2"
    assert (client.tmp / "projects" / "new-project" / "main.py").read_text("utf-8").startswith("#")
    assert client.post("/api/projects", headers=H, json={"name": ""}).status_code == 400  # explicit empty stays an error

    s = _src(tmp_path)
    r = client.post("/api/projects/import", headers=H, json={"path": str(s)})
    assert r.status_code == 201 and r.json()["name"] == "MyCode" and (client.tmp / "projects" / "mycode" / "a.py").is_file()
    r = client.post("/api/projects/import", headers=H, json={"path": str(s), "name": "Named"})
    assert r.json()["name"] == "Named"
    for body in ({"path": str(client.tmp / "projects" / "default")}, {"path": str(client.tmp / "nope")}, {"path": ""},
                 {"path": str(s), "name": "x" * 81}):
        r = client.post("/api/projects/import", headers=H, json=body)
        assert r.status_code == 400 and isinstance(r.json()["detail"], str) and r.json()["detail"], body
    assert client.post("/api/projects/import", headers=H, json={}).status_code == 422
    assert client.post("/api/projects/import", json={"path": str(s)}).status_code == 401


def test_window_api_pick_folder(monkeypatch):
    import sys
    import types
    from qubit.server import WindowApi
    wv = types.ModuleType("webview")
    wv.FOLDER_DIALOG = 20
    monkeypatch.setitem(sys.modules, "webview", wv)
    api = WindowApi()
    assert api.pick_folder() is None  # no window yet
    seen = []

    class Win:
        def __init__(self, res):
            self.res = res

        def create_file_dialog(self, kind, *a, **kw):
            seen.append(kind)
            return self.res

    api._bind(Win(("C:/x",)))
    assert api.pick_folder() == "C:/x" and seen == [20]  # old enum
    wv.FileDialog = types.SimpleNamespace(FOLDER=7)
    api._bind(Win(None))
    assert api.pick_folder() is None and seen[-1] == 7  # new enum, cancelled
    api._bind(Win("D:/y"))
    assert api.pick_folder() == "D:/y"


# ---- Step 1.4e-1: color / patch, duplicate, export, extended desktop state, stats ------------------------------------

def _zip_names(data):
    import io
    import zipfile
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        assert z.testzip() is None
        return sorted(z.namelist())


def test_update_color_and_name_validation(pm):
    pm.create("Alpha")
    pm.create("Beta")
    r = pm.update("alpha", color="teal")
    assert r["color"] == "teal" and json.loads((pm.root / "alpha" / META).read_text("utf-8"))["color"] == "teal"
    assert pm.get("alpha")[0]["color"] == "teal"
    r = pm.update("alpha", name="Gamma")  # name only: color untouched, id / folder stable
    assert r["id"] == "alpha" and r["name"] == "Gamma" and r["color"] == "teal" and (pm.root / "alpha").is_dir()
    r = pm.update("alpha", color=None, set_color=True)
    assert "color" not in r and "color" not in json.loads((pm.root / "alpha" / META).read_text("utf-8"))
    for bad in ("magenta", "", "TEAL", 5):
        with pytest.raises(ProjectError) as e:
            pm.update("alpha", color=bad, set_color=True)
        assert e.value.status == 400 and "color" in e.value.message
    for bad in ("", "  ", "x" * 81, "beta", " BETA "):  # empty, too long, duplicate (case-insensitive)
        with pytest.raises(ProjectError) as e:
            pm.update("alpha", name=bad)
        assert e.value.status == 400 and e.value.message
    assert pm.update("alpha", name="gamma")["name"] == "gamma"  # its own name is not a duplicate
    with pytest.raises(ProjectError) as e:
        pm.update("alpha")
    assert e.value.status == 400
    with pytest.raises(ProjectError) as e:
        pm.update("ghost", color="red", set_color=True)
    assert e.value.status == 404


def test_unknown_color_in_file_is_repaired_and_old_files_load(pm):
    pm.create("Old")
    meta_file = pm.root / "old" / META
    raw = json.loads(meta_file.read_text("utf-8"))
    raw["color"] = "chartreuse"
    meta_file.write_text(json.dumps(raw), "utf-8")
    assert "color" not in pm.get("old")[0] and "color" not in json.loads(meta_file.read_text("utf-8"))
    raw.pop("color")
    meta_file.write_text(json.dumps(raw), "utf-8")  # a file without the key (all files before this step)
    assert pm.get("old")[0]["name"] == "Old"


def test_duplicate_names_ignores_and_source_untouched(pm, tmp_path):
    src = pm.import_folder(str(_src(tmp_path)), "Orig")
    pm.update(src["id"], color="pink")
    before = _tree(pm.root / "orig")
    meta_before = (pm.root / "orig" / META).read_text("utf-8")
    (pm.root / "orig" / ".git").mkdir(exist_ok=True)  # ignored in the source -> must not be copied
    (pm.root / "orig" / ".git" / "x").write_text("x", "utf-8")
    c1 = pm.duplicate("orig")
    assert c1["name"] == "Orig copy" and c1["id"] == "orig-copy" and c1["color"] == "pink"
    assert c1["created_at"] != src["created_at"] and c1["id"] != src["id"]
    assert pm.duplicate("orig")["name"] == "Orig copy 2"
    assert pm.duplicate("orig-copy")["name"] == "Orig copy copy"
    dst = pm.root / "orig-copy"
    got = _tree(dst)
    assert {"a.py", "sub", "sub/b.txt", META} <= set(got)
    for junk in (".git", ".venv", "venv", "node_modules", ".qubit", "sub/__pycache__", "c.pyc", "d.parquet", "e.npy", "sub/f.pyc"):
        assert junk not in got, junk
    assert json.loads((dst / META).read_text("utf-8"))["id"] == "orig-copy"
    assert _tree(pm.root / "orig") == sorted(before + [".git", ".git/x"])  # source only has what the test added
    assert (pm.root / "orig" / META).read_text("utf-8") == meta_before
    assert pm.duplicate("orig", "Mine")["name"] == "Mine"
    for bad in ("", "x" * 81, "mine", "ORIG"):
        with pytest.raises(ProjectError) as e:
            pm.duplicate("orig", bad)
        assert e.value.status == 400
    with pytest.raises(ProjectError) as e:
        pm.duplicate("ghost")
    assert e.value.status == 404


def test_duplicate_uses_import_caps_and_cleans_up(pm, tmp_path, monkeypatch):
    pm.import_folder(str(_src(tmp_path)), "Orig")
    monkeypatch.setenv("QUBIT_IMPORT_MAX_MB", "0.000001")
    with pytest.raises(ProjectError) as e:
        pm.duplicate("orig")
    assert e.value.status == 400 and "limit" in e.value.message
    assert [p["id"] for p in pm.list()] == ["default", "orig"]
    assert not [n for n in os.listdir(pm.root) if n.endswith(".qubit-tmp")]


def test_write_zip_contents_and_exclusions(pm, tmp_path):
    import io
    pm.import_folder(str(_src(tmp_path)), "Orig")
    (pm.root / "orig" / "empty").mkdir()
    for d in (".git", ".qubit", "node_modules"):
        (pm.root / "orig" / d).mkdir(exist_ok=True)
        (pm.root / "orig" / d / "z.txt").write_text("z", "utf-8")
    buf = io.BytesIO()
    assert pm.write_zip("orig", buf) == "Orig"
    names = _zip_names(buf.getvalue())
    assert names == ["a.py", "empty/", "sub/b.txt"]  # no metadata file, no ignored dirs / patterns
    import zipfile
    assert zipfile.ZipFile(io.BytesIO(buf.getvalue())).read("a.py") == (pm.root / "orig" / "a.py").read_bytes()  # CRLF on Windows
    with pytest.raises(ProjectError) as e:
        pm.write_zip("ghost", io.BytesIO())
    assert e.value.status == 404


def test_zip_filename():
    from qubit.projects import zip_filename
    assert zip_filename("My Proj") == ("My Proj.zip", "My Proj.zip")
    assert zip_filename('a/b:c*"d') == ("a_b_c_d.zip", "a_b_c_d.zip")
    assert zip_filename("Café") == ("Cafe.zip", "Café.zip")
    assert zip_filename("日本語", "jp") == ("jp.zip", "日本語.zip")
    assert zip_filename("  ..  ", "x") == ("x.zip", "x.zip")


def test_state_backward_compatible_and_new_keys(pm):
    pm.create("Two")
    pm.create("Three")
    pm.state_file.parent.mkdir(parents=True, exist_ok=True)
    pm.state_file.write_text('{"open": ["two"], "active": "two"}', "utf-8")  # file written before this step
    assert pm.get_state() == {"open": ["two"], "active": "two"}
    # old-style save (no pinned / closed_stack) keeps what is stored
    s = pm.save_state(["two", "default"], "two", ["three", "ghost", "three", 5], ["default", "three", "three"])
    assert s == {"open": ["two", "default"], "active": "two", "pinned": ["three"], "closed_stack": ["three"]}  # open ids are not "closed"
    assert pm.save_state(["two"], "two") == {"open": ["two"], "active": "two", "pinned": ["three"], "closed_stack": ["three"]}
    assert json.loads(pm.state_file.read_text("utf-8")) == pm.get_state()
    assert ProjectManager(pm.root, state_file=pm.state_file).get_state() == pm.get_state()
    assert pm.save_state(["two"], "two", [], [])  == {"open": ["two"], "active": "two"}  # [] clears
    for junk in ('{"open": ["two"], "active": "two", "pinned": "three", "closed_stack": {"a": 1}}',):
        pm.state_file.write_text(junk, "utf-8")
        assert pm.get_state() == {"open": ["two"], "active": "two"}
    for bad in ("x", 5, ["a"] * 1001):
        with pytest.raises(ProjectError) as e:
            pm.save_state(["two"], "two", bad)
        assert e.value.status == 400
        with pytest.raises(ProjectError):
            pm.save_state(["two"], "two", None, bad)


def test_state_closed_stack_limit_and_deleted_ids_dropped(pm):
    ids = [pm.create(f"P{i}")["id"] for i in range(14)]
    s = pm.save_state(["default"], "default", ids[:2], ids)
    assert s["closed_stack"] == ids[-10:] and s["pinned"] == ids[:2]  # most recent 10, newest last
    pm.delete(ids[0])
    pm.delete(ids[-1])
    s = pm.get_state()
    assert ids[0] not in s["pinned"] and ids[-1] not in s["closed_stack"] and ids[0] not in s["closed_stack"]
    assert s["pinned"] == [ids[1]] and s["closed_stack"] == ids[-10:-1]


def test_list_with_stats_scan_and_cache(pm, tmp_path, monkeypatch):
    import time as _t
    from qubit import projects as P
    pm.import_folder(str(_src(tmp_path)), "Orig")
    (pm.root / "orig" / ".qubit").mkdir(exist_ok=True)
    row = next(p for p in pm.list_with_stats() if p["id"] == "orig")
    assert row["file_count"] == 2 and row["size_bytes"] == sum((pm.root / "orig" / f).stat().st_size for f in ("a.py", "sub/b.txt"))  # a.py + sub/b.txt; ignored + metadata not counted
    assert row["color"] is None and row["last_modified"].endswith("Z")
    (pm.root / "orig" / "new.py").write_text("12345", "utf-8")
    assert next(p for p in pm.list_with_stats() if p["id"] == "orig")["file_count"] == 2  # cached
    clock = [_t.monotonic()]
    monkeypatch.setattr(P.time, "monotonic", lambda: clock[0] + P.STATS_TTL + 1)
    assert next(p for p in pm.list_with_stats() if p["id"] == "orig")["file_count"] == 3  # expired -> rescanned
    assert "file_count" not in pm.list()[0]  # plain list() stays cheap


def test_api_patch_duplicate_export(client, tmp_path):
    client.post("/api/projects", headers=H, json={"name": "Alpha"})
    client.post("/api/projects", headers=H, json={"name": "Beta"})
    r = client.patch("/api/projects/alpha", headers=H, json={"color": "green"})
    assert r.status_code == 200 and r.json()["color"] == "green" and r.json()["name"] == "Alpha"
    r = client.patch("/api/projects/alpha", headers=H, json={"color": "green", "name": "Renamed"})
    assert r.json()["id"] == "alpha" and r.json()["name"] == "Renamed" and r.json()["color"] == "green"
    assert "color" not in client.patch("/api/projects/alpha", headers=H, json={"color": None}).json()
    for body, frag in (({"color": "magenta"}, "color"), ({"name": "beta"}, "already exists"), ({"name": ""}, "empty"),
                       ({"name": None}, "text"), ({}, "nothing")):
        r = client.patch("/api/projects/alpha", headers=H, json=body)
        assert r.status_code == 400 and frag in r.json()["detail"], body
    assert client.patch("/api/projects/ghost", headers=H, json={"color": "red"}).status_code == 404

    items = {p["id"]: p for p in client.get("/api/projects", headers=H).json()["projects"]}
    assert items["alpha"]["file_count"] == 1 and items["alpha"]["size_bytes"] == len("import qb\n") and items["alpha"]["color"] is None

    client.patch("/api/projects/alpha", headers=H, json={"color": "blue"})
    (client.tmp / "projects" / "alpha" / ".git").mkdir()
    (client.tmp / "projects" / "alpha" / ".git" / "x").write_text("x", "utf-8")
    r = client.post("/api/projects/alpha/duplicate", headers=H, json={})
    assert r.status_code == 201 and r.json()["name"] == "Renamed copy" and r.json()["color"] == "blue"
    assert (client.tmp / "projects" / "renamed-copy" / "main.py").is_file() and not (client.tmp / "projects" / "renamed-copy" / ".git").exists()
    assert client.post("/api/projects/alpha/duplicate", headers=H, json={"name": "Beta"}).status_code == 400
    assert client.post("/api/projects/ghost/duplicate", headers=H, json={}).status_code == 404

    r = client.get("/api/projects/alpha/export", headers=H)
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    assert 'filename="Renamed.zip"' in r.headers["content-disposition"]
    assert _zip_names(r.content) == ["main.py"]
    assert client.get("/api/projects/ghost/export", headers=H).status_code == 404
    assert client.get("/api/projects/alpha/export").status_code == 401

    r = client.post("/api/projects/state", headers=H, json={"open": ["alpha"], "active": "alpha", "pinned": ["beta"], "closed_stack": ["default"]})
    assert r.json()["state"] == {"open": ["alpha"], "active": "alpha", "pinned": ["beta"], "closed_stack": ["default"]}
    r = client.post("/api/projects/state", headers=H, json={"open": ["alpha"], "active": "alpha"})  # old client: keeps both
    assert r.json()["state"]["pinned"] == ["beta"]
    assert client.get("/api/projects", headers=H).json()["state"]["closed_stack"] == ["default"]
    assert client.post("/api/projects/state", headers=H, json={"open": [], "pinned": "beta"}).status_code == 422


def test_window_api_project_methods(monkeypatch, tmp_path):
    import sys
    import types
    from qubit import server
    from qubit.server import WindowApi
    m = ProjectManager(tmp_path / "projects", state_file=tmp_path / "s.json")
    m.ensure_default()
    m.create("A/B: Name")
    api = WindowApi(m)
    assert api.get_project_path("default") == str((tmp_path / "projects" / "default").resolve())
    assert api.get_project_path("ghost") is None and api.get_project_path("../x") is None and WindowApi().get_project_path("default") is None
    opened = []
    monkeypatch.setattr(server, "reveal", lambda p: opened.append(p))
    assert api.reveal_project("default") is True and opened == [(tmp_path / "projects" / "default").resolve()]
    assert api.reveal_project("ghost") is False

    wv = types.ModuleType("webview")
    wv.SAVE_DIALOG = 30
    monkeypatch.setitem(sys.modules, "webview", wv)
    seen = []

    class Win:
        def __init__(self, res):
            self.res = res

        def create_file_dialog(self, kind, *a, **kw):
            seen.append((kind, kw))
            return self.res

    assert api.save_project_zip("default") is None  # no window yet
    out = tmp_path / "out" / "x"
    out.parent.mkdir()
    api._bind(Win((str(out),)))  # old enum, tuple result, missing .zip suffix gets added
    assert api.save_project_zip("a-b-name") == str(out) + ".zip" and seen[0][0] == 30
    assert seen[0][1]["save_filename"] == "A_B_ Name.zip"
    assert _zip_names((tmp_path / "out" / "x.zip").read_bytes()) == ["main.py"]
    wv.FileDialog = types.SimpleNamespace(SAVE=9)
    api._bind(Win(str(tmp_path / "out" / "y.zip")))  # new enum, str result
    assert api.save_project_zip("default") == str(tmp_path / "out" / "y.zip") and seen[-1][0] == 9
    api._bind(Win(None))
    assert api.save_project_zip("default") is None  # cancelled
    api._bind(Win(str(tmp_path / "missing-dir" / "z.zip")))
    with pytest.raises(RuntimeError):
        api.save_project_zip("default")
    assert api.save_project_zip("ghost") is None


# ---- Step 1.4h-1: soft delete / trash / bulk ---------------------------------------------------------------------------

def _backdate(pm, tid, days):
    from datetime import datetime, timedelta, timezone
    f = pm.root / ".trash" / tid / ".qubit_trash.json"
    info = json.loads(f.read_text("utf-8"))
    info["deleted_at"] = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    f.write_text(json.dumps(info), "utf-8")


def test_trash_soft_delete_restore_and_30_day_purge(pm):
    pm.create("Two")
    (pm.root / "two" / "a.py").write_text("print(1)", "utf-8")
    pm.save_state(["default", "two"], "two", pinned=["two"])
    t = pm.trash("two")
    assert not (pm.root / "two").exists() and (pm.root / ".trash" / t["id"] / "a.py").is_file()
    assert t["id"].startswith("two__")
    assert pm.get_state() == {"open": ["default"], "active": "default"}  # open / active / pinned forgotten
    assert "two" not in json.dumps(json.loads(pm.state_file.read_text("utf-8")))  # and scrubbed from the file
    items = pm.list_trash()
    assert [(i["id"], i["name"]) for i in items] == [(t["id"], "Two")]
    assert items[0]["size"] >= 8 and items[0]["days_left"] == 30 and items[0]["deleted_at"].endswith("Z")
    pm.create("Two")  # the id and the name are taken meanwhile: the restore gets a unique one
    r = pm.restore_trash(t["id"])
    assert r["id"] == "two-2" and r["name"] == "Two 2" and (pm.root / "two-2" / "a.py").is_file()
    assert not (pm.root / "two-2" / ".qubit_trash.json").exists() and pm.list_trash() == []
    assert json.loads((pm.root / "two-2" / META).read_text("utf-8"))["id"] == "two-2"
    # 30-day purge: old items go, fresh ones stay
    old, new = pm.trash("two-2"), pm.trash("two")
    _backdate(pm, old["id"], 31)
    _backdate(pm, new["id"], 29)
    assert [i["days_left"] for i in pm.list_trash() if i["id"] == new["id"]] == [1]
    assert pm.purge_old_trash() == 1
    assert [i["id"] for i in pm.list_trash()] == [new["id"]] and not (pm.root / ".trash" / old["id"]).exists()
    pm.purge_trash_item(new["id"])
    assert pm.list_trash() == []
    for bad in ("../x", "default", "nope__1"):
        with pytest.raises(ProjectError) as e:
            pm.restore_trash(bad)
        assert e.value.status == 400
    with pytest.raises(ProjectError) as e:
        pm.restore_trash("two__20200101T000000000000Z")
    assert e.value.status == 404


def test_trash_never_listed_and_last_project_protected(pm):
    pm.create("Two")
    pm.trash("two")
    assert [p["id"] for p in pm.list()] == ["default"] and [p["id"] for p in pm.list_with_stats()] == ["default"]
    assert pm.get_state()["open"] == ["default"] and (pm.root / ".trash").is_dir()
    with pytest.raises(ProjectError) as e:
        pm.trash("default")
    assert e.value.status == 400 and "last project" in e.value.message and (pm.root / "default").is_dir()
    assert pm.empty_trash() == 1 and pm.list_trash() == [] and not any(pm.root.glob(".trash/*"))


def test_last_opened_set_on_activation(pm):
    pm.create("Two")
    assert all("last_opened" not in p for p in pm.list_with_stats())  # key appears once a project was opened (old list shape unchanged)
    assert all("created_at" in p for p in pm.list_with_stats())
    pm.save_state(["default", "two"], "two")
    got = {p["id"]: p.get("last_opened") for p in pm.list_with_stats()}
    assert got["default"] is None and got["two"].endswith("Z")
    first = got["two"]
    pm.save_state(["default", "two"], "two")  # same active project: not a new activation
    assert pm.get("two")[0]["last_opened"] == first
    pm.save_state(["default", "two"], "default")
    assert pm.get("default")[0]["last_opened"].endswith("Z")


def test_bulk_pin_and_combined_zip(pm):
    pm.create("Two")
    (pm.root / "two" / "x.py").write_text("x", "utf-8")
    (pm.root / "two" / "__pycache__").mkdir()
    (pm.root / "two" / "__pycache__" / "x.pyc").write_bytes(b"0")
    (pm.root / "two" / ".qubit").mkdir()
    (pm.root / "two" / ".qubit" / "cache").write_text("c", "utf-8")
    res = pm.set_pinned(["two", "ghost", "default"], True)
    assert res == [{"id": "two", "ok": True}, {"id": "ghost", "ok": False, "error": "project not found"}, {"id": "default", "ok": True}]
    assert pm.get_state()["pinned"] == ["two", "default"]
    pm.set_pinned(["two"], False)
    assert pm.get_state()["pinned"] == ["default"]
    import io
    buf = io.BytesIO()
    done, skipped = pm.write_bulk_zip(["default", "two", "ghost", "default"], buf)
    assert done == ["default", "two"] and [s["id"] for s in skipped] == ["ghost"]
    assert _zip_names(buf.getvalue()) == ["default/", "default/main.py", "two/", "two/main.py", "two/x.py"]  # one zip, top-level folders, same ignores
    with pytest.raises(ProjectError) as e:
        pm.write_bulk_zip(["ghost"], io.BytesIO())
    assert e.value.status == 400


def test_api_soft_delete_trash_routes_and_listing(client):
    pm = client.app.state.projects
    client.post("/api/projects", headers=H, json={"name": "Two"})
    assert client.delete("/api/projects/two", headers=H).json() == {"ok": True}
    assert [p["id"] for p in client.get("/api/projects", headers=H).json()["projects"]] == ["default"]
    items = client.get("/api/projects/trash", headers=H).json()["items"]  # "trash" is not parsed as a project id
    assert len(items) == 1 and set(items[0]) >= {"id", "name", "deleted_at", "size", "days_left"} and items[0]["name"] == "Two"
    tid = items[0]["id"]
    r = client.post(f"/api/projects/trash/{tid}/restore", headers=H)
    assert r.status_code == 200 and r.json()["id"] == "two"
    assert client.post(f"/api/projects/trash/{tid}/restore", headers=H).status_code == 404
    client.delete("/api/projects/two", headers=H)
    tid = client.get("/api/projects/trash", headers=H).json()["items"][0]["id"]
    assert client.delete(f"/api/projects/trash/{tid}", headers=H).json() == {"ok": True}
    client.post("/api/projects", headers=H, json={"name": "Three"})
    client.delete("/api/projects/three", headers=H)
    assert client.post("/api/projects/trash/empty", headers=H).json() == {"ok": True, "removed": 1}
    assert client.get("/api/projects/trash", headers=H).json()["items"] == [] and not any(pm.root.glob(".trash/*"))
    r = client.delete("/api/projects/default", headers=H)
    assert r.status_code == 400 and "last project" in r.json()["detail"]


def test_api_startup_purges_old_trash(client):
    from qubit.server import create_app
    pm = client.app.state.projects
    client.post("/api/projects", headers=H, json={"name": "Two"})
    client.delete("/api/projects/two", headers=H)
    tid = pm.list_trash()[0]["id"]
    _backdate(pm, tid, 40)
    fe = client.tmp / "fe"
    app2 = create_app(client.tmp / "ws", TOKEN, PORT, vendor=client.tmp / "vendor", frontend=fe, runs=client.tmp / "runs")
    assert app2.state.projects.list_trash() == []


def test_api_bulk_partial_failure_and_actions(client):
    for n in ("A", "B"):
        client.post("/api/projects", headers=H, json={"name": n})
    r = client.post("/api/projects/bulk", headers=H, json={"action": "color", "ids": ["a", "ghost", "../x", "b"], "value": "teal"})
    res = r.json()["results"]
    assert [(x["id"], x["ok"]) for x in res] == [("a", True), ("ghost", False), ("../x", False), ("b", True)]
    assert all(x["error"] for x in res if not x["ok"])
    colors = {p["id"]: p["color"] for p in client.get("/api/projects", headers=H).json()["projects"]}
    assert colors["a"] == colors["b"] == "teal" and colors["default"] is None
    assert client.post("/api/projects/bulk", headers=H, json={"action": "color", "ids": ["a"], "value": "nope"}).status_code == 400
    r = client.post("/api/projects/bulk", headers=H, json={"action": "pin", "ids": ["a", "ghost"]}).json()["results"]
    assert [x["ok"] for x in r] == [True, False]
    assert client.get("/api/projects", headers=H).json()["state"]["pinned"] == ["a"]
    client.post("/api/projects/bulk", headers=H, json={"action": "unpin", "ids": ["a"]})
    r = client.post("/api/projects/bulk", headers=H, json={"action": "duplicate", "ids": ["a", "ghost"]}).json()["results"]
    assert r[0]["ok"] and r[0]["new_id"] and not r[1]["ok"]
    r = client.post("/api/projects/bulk", headers=H, json={"action": "delete", "ids": ["a", "ghost", "b"]}).json()["results"]
    assert [x["ok"] for x in r] == [True, False, True]
    assert sorted(i["name"] for i in client.get("/api/projects/trash", headers=H).json()["items"]) == ["A", "B"]


def test_api_bulk_limits_and_last_project(client):
    def bulk(**b):
        return client.post("/api/projects/bulk", headers=H, json=b)
    assert bulk(action="delete", ids=["default"]).status_code == 400  # would remove every project
    assert (pm := client.app.state.projects) and [p["id"] for p in pm.list()] == ["default"]
    assert bulk(action="delete", ids=[]).status_code == 400
    assert bulk(action="explode", ids=["default"]).status_code == 400
    assert bulk(action="pin", ids=[f"p{i}" for i in range(201)]).status_code == 400
    assert bulk(action="pin", ids=[f"p{i}" for i in range(200)]).status_code == 200  # the cap itself is fine (all unknown -> per-id errors)
    assert bulk(action="export", ids=["ghost"]).status_code == 400


def test_api_bulk_export_one_zip(client):
    client.post("/api/projects", headers=H, json={"name": "Two"})
    (client.app.state.projects.root / "two" / "t.py").write_text("t", "utf-8")
    r = client.post("/api/projects/bulk", headers=H, json={"action": "export", "ids": ["default", "two", "ghost"]})
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip" and r.headers["x-qubit-skipped"] == "ghost"
    names = _zip_names(r.content)
    assert "two/t.py" in names and "default/ok.py" in names and not any(n.startswith("ghost") for n in names)
    one = client.get("/api/projects/two/export", headers=H)  # the single export is unchanged (no folder prefix)
    assert "t.py" in _zip_names(one.content)


def test_window_api_save_bulk_zip(tmp_path, monkeypatch):
    import sys
    import types
    from qubit.server import WindowApi
    m = ProjectManager(tmp_path / "projects", state_file=tmp_path / "s.json")
    m.ensure_default()
    m.create("Two")
    api = WindowApi(m)
    wv = types.ModuleType("webview")
    wv.FileDialog = types.SimpleNamespace(SAVE=9)
    monkeypatch.setitem(sys.modules, "webview", wv)
    seen = []

    class Win:
        def __init__(self, res):
            self.res = res

        def create_file_dialog(self, kind, *a, **kw):
            seen.append(kw)
            return self.res

    assert api.save_bulk_zip(["default"]) is None  # no window yet
    out = tmp_path / "all"
    out.mkdir()
    api._bind(Win(str(out / "x")))
    assert api.save_bulk_zip(["default", "two"]) == str(out / "x.zip") and seen[0]["save_filename"] == "qubit-projects.zip"
    assert _zip_names((out / "x.zip").read_bytes()) == ["default/", "default/main.py", "two/", "two/main.py"]
    assert api.save_bulk_zip([]) is None and api.save_bulk_zip(["ghost"]) is None and api.save_bulk_zip("default") is None
    api._bind(Win(None))
    assert api.save_bulk_zip(["default"]) is None  # cancelled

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
    for bad in ("", "   ", "x" * 81, "a\nb", "a\x00b", None, 5):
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
    assert set(j["projects"][0]) == {"id", "name", "created_at", "updated_at"}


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

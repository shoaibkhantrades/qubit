import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
from fastapi.testclient import TestClient  # noqa: E402

from qubit.server import create_app  # noqa: E402
from starlette.websockets import WebSocketDisconnect  # noqa: E402

PORT, TOKEN = 8765, "test-token"
H = {"X-Qubit-Token": TOKEN}


@pytest.fixture()
def client(tmp_path):
    ws, fe = tmp_path / "ws", tmp_path / "fe"
    ws.mkdir(), fe.mkdir()
    (fe / "index.html").write_text('<meta name="qubit-token" content="__TOKEN__">', encoding="utf-8")
    (ws / "ok.py").write_text("print('from ws')\n", encoding="utf-8")
    app = create_app(ws, TOKEN, PORT, vendor=tmp_path / "vendor", frontend=fe)
    c = TestClient(app, base_url=f"http://127.0.0.1:{PORT}")
    c.ws = ws  # tests may seed files directly
    return c


def test_health_is_public(client):
    r = client.get("/api/health")
    assert r.status_code == 200 and r.json()["ok"] is True


def test_api_requires_token(client):
    assert client.get("/api/tree").status_code == 401
    assert client.get("/api/tree", headers={"X-Qubit-Token": "nope"}).status_code == 401
    assert client.get("/api/tree", headers=H).status_code == 200


def test_host_and_origin_checked(client):
    assert client.get("/api/health", headers={"Host": "evil.example"}).status_code == 403
    assert client.get("/api/health", headers={"Origin": "http://evil.example"}).status_code == 403


def test_index_needs_token_and_embeds_it(client):
    assert client.get("/").status_code == 403
    assert TOKEN in client.get(f"/?t={TOKEN}").text


def test_file_roundtrip_and_traversal(client):
    assert client.put("/api/file", headers=H, json={"path": "d/new.py", "content": "a\r\nb"}).status_code == 200
    assert client.get("/api/file", headers=H, params={"path": "d/new.py"}).json()["content"] == "a\nb"
    for bad in ("../x.py", "..\\x.py", "C:/x.py"):
        assert client.put("/api/file", headers=H, json={"path": bad, "content": "x"}).status_code == 400
        assert client.get("/api/file", headers=H, params={"path": bad}).status_code == 400


def test_create_rename_delete(client):
    assert client.post("/api/create", headers=H, json={"path": "n.py"}).status_code == 200
    assert client.post("/api/create", headers=H, json={"path": "n.py"}).status_code == 409
    assert client.post("/api/rename", headers=H, json={"src": "n.py", "dst": "m.py"}).status_code == 200
    assert client.delete("/api/file", headers=H, params={"path": "m.py"}).status_code == 200
    assert client.delete("/api/file", headers=H, params={"path": ""}).status_code in (400, 404)


def test_rename_move_and_into_itself(client):
    assert client.post("/api/create", headers=H, json={"path": "a/b", "dir": True}).status_code == 200
    assert client.post("/api/rename", headers=H, json={"src": "ok.py", "dst": "a/b/ok.py"}).status_code == 200
    assert client.post("/api/rename", headers=H, json={"src": "a", "dst": "a/b/a"}).status_code == 400
    assert client.get("/api/file", headers=H, params={"path": "a/b/ok.py"}).status_code == 200


def test_move_nested_folder_out_and_os_errors(client):
    client.put("/api/file", headers=H, json={"path": "a/b/x.py", "content": "1"})
    assert client.post("/api/rename", headers=H, json={"src": "a/b", "dst": "b"}).status_code == 200  # nested folder -> workspace root
    assert client.get("/api/file", headers=H, params={"path": "b/x.py"}).status_code == 200
    assert client.get("/api/file", headers=H, params={"path": "a/b/x.py"}).status_code == 404
    client.post("/api/create", headers=H, json={"path": "n.py"})
    r = client.post("/api/rename", headers=H, json={"src": "n.py", "dst": "ok.py/x.py"})  # parent is a file: readable 400, not a 500
    assert r.status_code == 400 and "Cannot move" in r.json()["detail"]
    assert client.post("/api/create", headers=H, json={"path": "ok.py/y.py"}).status_code == 400


def test_tree_hides_temp_files(client):
    (client.ws / "stale.py.qubit-tmp").write_text("x")
    names = [n["name"] for n in client.get("/api/tree", headers=H).json()]
    assert "ok.py" in names and not any(n.endswith(".qubit-tmp") for n in names)


def test_copy_file_and_folder(client):
    assert client.post("/api/copy", headers=H, json={"src": "ok.py", "dst": "ok copy.py"}).status_code == 200
    assert client.get("/api/file", headers=H, params={"path": "ok copy.py"}).json()["content"] == "print('from ws')\n"
    assert client.post("/api/copy", headers=H, json={"src": "ok.py", "dst": "ok copy.py"}).status_code == 409
    client.put("/api/file", headers=H, json={"path": "d/x.py", "content": "1"})
    assert client.post("/api/copy", headers=H, json={"src": "d", "dst": "e/d2"}).status_code == 200
    assert client.get("/api/file", headers=H, params={"path": "e/d2/x.py"}).json()["content"] == "1"
    assert client.get("/api/file", headers=H, params={"path": "d/x.py"}).status_code == 200  # source untouched
    assert client.post("/api/copy", headers=H, json={"src": "d", "dst": "d/inner"}).status_code == 400
    assert client.post("/api/copy", headers=H, json={"src": "nope", "dst": "z"}).status_code == 404
    assert client.post("/api/copy", headers=H, json={"src": "ok.py", "dst": "../x.py"}).status_code == 400


def test_reveal(client, monkeypatch):
    import qubit.server as srv
    seen = []
    monkeypatch.setattr(srv, "reveal", lambda p: seen.append(p))
    assert client.post("/api/reveal", headers=H, json={"path": "ok.py"}).status_code == 200
    assert seen and seen[0].name == "ok.py"
    assert client.post("/api/reveal", headers=H, json={"path": "missing"}).status_code == 404
    assert client.post("/api/reveal", headers=H, json={"path": "../x"}).status_code == 400
    assert client.post("/api/reveal", json={"path": "ok.py"}).status_code == 401


def test_body_too_large(client):
    r = client.put("/api/file", headers=H, json={"path": "big.txt", "content": "x" * 2_100_000})
    assert r.status_code == 413


def test_ws_rejects_bad_token_and_runs_script(client):
    with pytest.raises(Exception):
        with client.websocket_connect("/ws?token=bad", headers={"host": f"127.0.0.1:{PORT}"}):
            pass
    with client.websocket_connect(f"/ws?token={TOKEN}", headers={"host": f"127.0.0.1:{PORT}"}) as ws:
        ws.send_json({"type": "run", "path": "ok.py"})
        msgs = []
        while not msgs or msgs[-1]["type"] != "exit":
            msgs.append(ws.receive_json())
    assert msgs[-1]["code"] == 0
    assert "from ws" in "".join(m.get("data", "") for m in msgs)


def test_copy_folder_skips_symlinks(client, tmp_path):
    """P9b security: a symlink inside a copied folder must not pull a file from outside the workspace into it."""
    import os
    secret = tmp_path / "secret.txt"
    secret.write_text("outside", encoding="utf-8")
    (client.ws / "f").mkdir()
    (client.ws / "f" / "a.py").write_text("x = 1\n", encoding="utf-8")
    try:
        os.symlink(secret, client.ws / "f" / "link.txt")
    except (OSError, NotImplementedError):
        pytest.skip("cannot create symlinks here (Windows without developer mode)")
    assert client.post("/api/copy", json={"src": "f", "dst": "g"}, headers=H).status_code == 200
    assert (client.ws / "g" / "a.py").is_file() and not os.path.lexists(client.ws / "g" / "link.txt")
    assert client.get("/api/file", params={"path": "f/link.txt"}, headers=H).status_code == 400


def test_security_headers_and_ws_origin(client):
    r = client.get("/api/tree", headers=H)
    assert r.headers["referrer-policy"] == "no-referrer" and r.headers["x-content-type-options"] == "nosniff"
    assert client.get("/", params={"t": TOKEN}, headers={"Host": f"rebind.example:{PORT}"}).status_code == 403  # DNS rebinding
    host = {"host": f"127.0.0.1:{PORT}"}
    with client.websocket_connect(f"/ws?token={TOKEN}", headers={**host, "origin": f"http://127.0.0.1:{PORT}"}) as w:
        assert w.receive_json()["type"] == "session"  # own origin + token: accepted
    for path in ("/ws", "/ws/term"):  # cross-site WebSocket hijacking: a foreign Origin is refused even with the token
        with pytest.raises(WebSocketDisconnect) as e:
            with client.websocket_connect(f"{path}?token={TOKEN}", headers={**host, "origin": "http://evil.example"}) as w:
                w.receive_json()
        assert e.value.code == 1008

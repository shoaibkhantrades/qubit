import base64
import hashlib
import io
import json
import tarfile

import pytest

from qubit import assets

CFG = {"pkg": {"version": "1.0.0", "extract": ["lib"]}}
META = "https://registry.npmjs.org/pkg/1.0.0"
TGZ = "https://registry.example/pkg-1.0.0.tgz"


def make_tgz(files):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, data in files.items():
            ti = tarfile.TarInfo(name)
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


def integ(b):
    return "sha512-" + base64.b64encode(hashlib.sha512(b).digest()).decode()


def fake(tgz, calls=None):
    meta = json.dumps({"dist": {"tarball": TGZ, "integrity": integ(tgz)}}).encode()

    def get(url):
        if calls is not None:
            calls.append(url)
        return {META: meta, TGZ: tgz}[url]
    return get


def test_sync_extracts_locks_and_skips(tmp_path):
    tgz = make_tgz({"package/lib/a.js": b"A", "package/other.txt": b"no"})
    lock, vendor, calls = tmp_path / "l.json", tmp_path / "v", []
    assets.sync(CFG, lock, vendor, get=fake(tgz, calls), log=lambda *_: None)
    assert (vendor / "pkg" / "lib" / "a.js").read_bytes() == b"A"
    assert not (vendor / "pkg" / "other.txt").exists()
    assert json.loads(lock.read_text())["pkg@1.0.0"]["integrity"] == integ(tgz)
    assert assets.status(CFG, lock, vendor) == {"pkg@1.0.0": True}
    calls.clear()
    assets.sync(CFG, lock, vendor, get=fake(tgz, calls), log=lambda *_: None)
    assert calls == []  # up to date: no network


def test_lock_rejects_tampered_tarball(tmp_path):
    good = make_tgz({"package/lib/a.js": b"A"})
    lock = tmp_path / "l.json"
    assets.sync(CFG, lock, tmp_path / "v1", get=fake(good), log=lambda *_: None)
    evil = make_tgz({"package/lib/a.js": b"EVIL"})
    with pytest.raises(assets.AssetError, match="Integrity mismatch"):
        assets.sync(CFG, lock, tmp_path / "v2", get=lambda url: evil, log=lambda *_: None)
    assert not (tmp_path / "v2" / "pkg").exists()


def test_registry_integrity_mismatch(tmp_path):
    tgz = make_tgz({"package/lib/a.js": b"A"})
    meta = json.dumps({"dist": {"tarball": TGZ, "integrity": integ(b"other")}}).encode()
    with pytest.raises(assets.AssetError, match="Integrity mismatch"):
        assets.sync(CFG, tmp_path / "l.json", tmp_path / "v", get=lambda u: meta if u == META else tgz, log=lambda *_: None)


def test_traversal_in_tarball(tmp_path):
    tgz = make_tgz({"package/lib/../../evil.txt": b"x"})
    with pytest.raises(assets.AssetError, match="Unsafe path"):
        assets.extract(tgz, tmp_path / "v" / "pkg", ["lib"])
    assert not (tmp_path / "v" / "evil.txt").exists()


def test_wrong_extract_path(tmp_path):
    with pytest.raises(assets.AssetError, match="Nothing extracted"):
        assets.extract(make_tgz({"package/x.js": b"1"}), tmp_path / "pkg", ["lib"])


def test_unsupported_integrity():
    with pytest.raises(assets.AssetError):
        assets.verify(b"x", "sha1-abc")


def test_every_asset_is_locked():
    """P9b: every pinned frontend library has a committed sha512, so a fresh install never trusts npm metadata on first use."""
    import json
    from qubit import CONFIG
    cfg, lock = (json.loads((CONFIG / f).read_text("utf-8")) for f in ("assets.json", "assets.lock.json"))
    missing = [f"{n}@{s['version']}" for n, s in cfg.items() if f"{n}@{s['version']}" not in lock]
    assert not missing, f"run `uv run qubit assets` and commit config/assets.lock.json: {missing}"
    assert all(v["integrity"].startswith("sha512-") and v["tarball"].startswith("https://registry.npmjs.org/") for v in lock.values())

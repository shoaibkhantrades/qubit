"""Q4 release flow, all offline: get-qubit.sh/.ps1 against a local fake release server (assets built from THIS working tree by
tools/release.py), `qubit update`/`version --check`, release notes, tag/version checks, README latest URLs."""
import contextlib, functools, hashlib, http.server, io, os, re, shutil, socket, subprocess, sys, tarfile, threading, tomllib, types, zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import release, release_notes  # noqa: E402
from qubit import cli  # noqa: E402

CUR = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"]
NEW = "9.9.9"
SH, PS = ROOT / "scripts" / "get-qubit.sh", ROOT / "scripts" / "get-qubit.ps1"
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]


def _gnu_bash():
    b = shutil.which("bash")
    try:
        return b if b and "GNU bash" in subprocess.run([b, "--version"], capture_output=True, text=True, timeout=20).stdout else None
    except (OSError, subprocess.TimeoutExpired):
        return None


BASH, PWSH = _gnu_bash(), shutil.which("pwsh")
needs_bash = pytest.mark.skipif(not BASH, reason="GNU bash not found")
needs_pwsh = pytest.mark.skipif(not PWSH, reason="pwsh (PowerShell 7) not installed here; CI runs it")


class _H(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):  # /latest imitates github.com/<repo>/releases/latest (302 to .../releases/tag/vX)
        if self.path == "/latest":
            self.send_response(302), self.send_header("Location", f"https://github.com/x/y/releases/tag/v{NEW}"), self.end_headers()
        else:
            super().do_GET()


@contextlib.contextmanager
def serve(root):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_H, directory=str(root)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{srv.server_address[1]}"
    finally:
        srv.shutdown(), srv.server_close()


def _repo(dst: Path, version=None) -> Path:
    """Copy of the working tree as a git repo (the files `git add -A` would track), optionally with another version."""
    skip = lambda d, names: [n for n in names if n in (".git", "__pycache__", ".pytest_cache", ".ruff_cache", "shots")
                             or (Path(d) == ROOT and n in (".venv", ".qubit", "data", "sweeps"))]
    shutil.copytree(ROOT, dst, ignore=skip)
    if version:
        p = dst / "pyproject.toml"
        p.write_text(re.sub(r'(?m)^version = ".*"', f'version = "{version}"', p.read_text("utf-8"), 1), "utf-8", newline="\n")
    for c in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "x"]):
        subprocess.run([*GIT, "-C", str(dst), *c], check=True, capture_output=True)
    return dst


def _fake(root: Path, ver: str, members: dict, links=()):
    d = root / f"v{ver}"
    d.mkdir(parents=True)
    with tarfile.open(d / f"qubit-{ver}.tar.gz", "w:gz") as t, zipfile.ZipFile(d / f"qubit-{ver}.zip", "w") as z:
        for n, data in members.items():
            ti = tarfile.TarInfo(n); ti.size = len(data)
            t.addfile(ti, io.BytesIO(data)); z.writestr(n, data)
        for n in links:
            ti = tarfile.TarInfo(n); ti.type, ti.linkname = tarfile.SYMTYPE, "/etc/passwd"
            t.addfile(ti)
    fs = [d / f"qubit-{ver}.tar.gz", d / f"qubit-{ver}.zip"]
    (d / "SHA256SUMS").write_text("".join(f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.name}\n" for f in fs), "utf-8")
    return d


@pytest.fixture(scope="module")
def rel(tmp_path_factory):
    t = tmp_path_factory.mktemp("rel")
    for v in (CUR, NEW):
        release.build(_repo(t / f"src{v}", None if v == CUR else v), f"v{v}", t / "srv" / f"v{v}")
    with serve(t / "srv") as url:
        yield types.SimpleNamespace(url=url, dir=t / "srv")


def _env(url, **kw):
    return {**os.environ, "NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost", "QUBIT_SKIP_SETUP": "1", "QUBIT_BASE_URL": url, **kw}


def sh(rel_or_url, cwd, *args, script, **env):
    url = getattr(rel_or_url, "url", rel_or_url)
    return subprocess.run([BASH, Path(script).as_posix(), *args], cwd=cwd, env=_env(url, **env), capture_output=True, text=True, timeout=120)


def baked(r, v=NEW, n="get-qubit.sh"):
    return r.dir / f"v{v}" / n


GOOD = lambda v: {"pyproject.toml": f'[project]\nname = "qubit"\nversion = "{v}"\n'.encode(), "install.sh": b"#!/bin/sh\n"}


def test_build_assets_baked_checksummed_and_prefixed(rel):
    d = rel.dir / f"v{NEW}"
    sb, pb = (d / "get-qubit.sh").read_bytes(), (d / "get-qubit.ps1").read_bytes()
    assert b"__VERSION__" not in sb + pb and b'V="9.9.9"' in sb and b'$Baked = "9.9.9"' in pb
    assert b"\r\n" not in sb and pb.count(b"\r\n") == pb.count(b"\n") and pb.isascii() and sb.isascii()
    sums = dict(reversed(l.split("  ")) for l in (d / "SHA256SUMS").read_text().splitlines())
    assert {n.strip() for n in sums} == {f"qubit-{NEW}.tar.gz", f"qubit-{NEW}.zip", "get-qubit.sh", "get-qubit.ps1"}
    assert all(hashlib.sha256((d / n.strip()).read_bytes()).hexdigest() == h for n, h in sums.items())
    assert f"qubit-{NEW}/pyproject.toml" in tarfile.open(d / f"qubit-{NEW}.tar.gz").getnames()
    assert f"qubit-{NEW}/pyproject.toml" in zipfile.ZipFile(d / f"qubit-{NEW}.zip").namelist()


@needs_bash
def test_empty_or_hidden_only_folder_installs_here(rel, tmp_path):
    (tmp_path / ".hidden").write_text("x")
    r = sh(rel, tmp_path, script=baked(rel))
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "pyproject.toml").is_file() and (tmp_path / "install.sh").is_file() and not (tmp_path / f"qubit-{NEW}").exists()
    assert "Start:  bash start.sh" in r.stdout


@needs_bash
def test_non_empty_folder_gets_subfolder_and_nothing_is_overwritten(rel, tmp_path):
    (tmp_path / "notes.txt").write_text("mine")
    r = sh(rel, tmp_path, script=baked(rel))
    assert r.returncode == 0, r.stderr
    assert (tmp_path / f"qubit-{NEW}" / "pyproject.toml").is_file() and not (tmp_path / "pyproject.toml").exists()
    assert (tmp_path / "notes.txt").read_text() == "mine" and f'cd "qubit-{NEW}"' in r.stdout


@needs_bash
def test_here_works_in_non_empty_folder_but_aborts_on_clash_without_writing(rel, tmp_path):
    (tmp_path / "a").mkdir(), (tmp_path / "a" / "notes.txt").write_text("mine")
    assert sh(rel, tmp_path / "a", "--here", script=baked(rel)).returncode == 0 and (tmp_path / "a" / "pyproject.toml").is_file()
    (tmp_path / "b").mkdir(), (tmp_path / "b" / "README.md").write_text("mine")
    r = sh(rel, tmp_path / "b", "--here", script=baked(rel))
    assert r.returncode != 0 and "overwritten" in r.stderr
    assert sorted(p.name for p in (tmp_path / "b").iterdir()) == ["README.md"] and (tmp_path / "b" / "README.md").read_text() == "mine"


@needs_bash
def test_piped_into_bash_with_dir_flag(rel, tmp_path):
    cmd = f'curl -fsSL "{rel.url}/v{NEW}/get-qubit.sh" | bash -s -- --dir lab'
    r = subprocess.run([BASH, "-c", cmd], cwd=tmp_path, env=_env(rel.url), capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "lab" / "pyproject.toml").is_file() and not (tmp_path / "pyproject.toml").exists()


@needs_bash
def test_checksum_mismatch_aborts_with_no_files(rel, tmp_path):
    bad = tmp_path / "srv"; shutil.copytree(rel.dir / f"v{NEW}", bad / f"v{NEW}")
    s = bad / f"v{NEW}" / "SHA256SUMS"
    s.write_text(re.sub(r"^.", lambda m: "0" if m.group(0) != "0" else "1", s.read_text(), count=1), "utf-8")  # first hex digit of the tar.gz line
    work = tmp_path / "w"; work.mkdir()
    with serve(bad) as url:
        r = sh(url, work, script=baked(rel))
    assert r.returncode != 0 and "mismatch" in r.stderr and list(work.iterdir()) == []


@needs_bash
@pytest.mark.parametrize("member,links,msg", [("../evil.txt", (), "Unsafe path"), ("/abs.txt", (), "Unsafe path"), ("C:/evil.txt", (), "Unsafe path"), ("ok.txt", ("lnk",), "links")])
def test_unsafe_archives_are_rejected_before_extracting(tmp_path, member, links, msg):
    _fake(tmp_path / "srv", "9.9.6", {**GOOD("9.9.6"), member: b"x"}, links)
    work = tmp_path / "w" / "inner"; work.mkdir(parents=True)
    with serve(tmp_path / "srv") as url:
        r = sh(url, work, script=SH, QUBIT_VERSION="9.9.6")
    assert r.returncode != 0 and msg in r.stderr
    assert list(work.iterdir()) == [] and not (tmp_path / "w" / "evil.txt").exists() and not (tmp_path / "evil.txt").exists()


@needs_bash
def test_unbaked_script_needs_a_version(tmp_path):
    r = sh("https://example.invalid", tmp_path, script=SH)
    assert r.returncode != 0 and "No valid version" in r.stderr
    assert sh("http://example.com", tmp_path, script=SH, QUBIT_VERSION="1.2.3").returncode != 0  # plain http is refused


@needs_bash
def test_update_mode_keeps_user_data_backs_up_replaced_files_and_is_idempotent(rel, tmp_path):
    assert sh(rel, tmp_path, script=baked(rel, CUR)).returncode == 0
    keep = {"workspace/mine.py": "m", "data/x.parquet": "d", "sweeps/s/meta.json": "s", ".qubit/runs/1/meta.json": "r", ".venv/marker": "v"}
    for f, t in keep.items():
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True), (tmp_path / f).write_text(t)
    for f in ("frontend/app.css", "workspace/examples/hello.py"):
        (tmp_path / f).write_text("USER EDIT " + f)
    (tmp_path / "workspace" / "extra.txt").write_text("x")
    r = sh(rel, tmp_path, script=baked(rel))
    assert r.returncode == 0 and f"{CUR} -> {NEW}" in r.stdout, r.stderr + r.stdout
    assert f'version = "{NEW}"' in (tmp_path / "pyproject.toml").read_text()
    assert all((tmp_path / f).read_text() == t for f, t in keep.items()) and (tmp_path / "workspace" / "extra.txt").exists()
    (b,) = (tmp_path / ".qubit").glob("backup-*")
    assert (b / "frontend/app.css").read_text() == "USER EDIT frontend/app.css" and (b / "workspace/examples/hello.py").is_file()
    assert (tmp_path / "frontend/app.css").read_text() == (ROOT / "frontend/app.css").read_text()  # restored to the release file
    assert sh(rel, tmp_path, script=baked(rel)).returncode == 0 and len(list((tmp_path / ".qubit").glob("backup-*"))) == 1


def test_release_mode_update_detects_latest_through_the_redirect(rel, tmp_path):
    assert cli._latest(5) is None or os.environ.get("QUBIT_LATEST_URL")  # default URL is never contacted by tests below
    os.environ["QUBIT_LATEST_URL"] = rel.url + "/latest"
    try:
        assert cli._latest(5) == NEW
        os.environ["QUBIT_LATEST_URL"] = "http://example.com/latest"  # not https/loopback: refused, nothing is requested
        assert cli._latest(1) is None
    finally:
        del os.environ["QUBIT_LATEST_URL"]
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0)); dead = s.getsockname()[1]
    env = {**os.environ, "QUBIT_LATEST_URL": f"http://127.0.0.1:{dead}/latest"}
    out = subprocess.run([sys.executable, "-m", "qubit", "version", "--check"], cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0 and "Could not check" in out.stdout
    env["QUBIT_LATEST_URL"] = rel.url + "/latest"
    out = subprocess.run([sys.executable, "-m", "qubit", "version", "--check"], cwd=ROOT, env={**env, "NO_PROXY": "127.0.0.1"}, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0 and f"Update available: {NEW}" in out.stdout


def test_release_update_runs_the_new_scripts_in_this_folder_only_when_newer(tmp_path):
    calls, urls = [], []
    fetch = lambda u, dest: (urls.append(u), dest.write_text("#"))
    run = lambda cmd, cwd: calls.append((cmd, cwd)) or 0
    assert cli.release_update(tmp_path, "1.0.0", latest=lambda: "1.0.1", fetch=fetch, run=run) == 0
    assert urls == [f"{cli.RELEASES}/download/v1.0.1/get-qubit" + (".ps1" if os.name == "nt" else ".sh")] and calls[0][1] == tmp_path
    assert cli.release_update(tmp_path, "1.0.1", latest=lambda: "1.0.1", fetch=fetch, run=run) == 0 and len(calls) == 1  # already latest
    assert cli.release_update(tmp_path, "1.9.0", latest=lambda: "1.10.0", fetch=fetch, run=run) == 0 and len(calls) == 2  # 1.10 > 1.9 numerically
    assert cli.release_update(tmp_path, "1.0.0", latest=lambda: None, fetch=fetch, run=run) == 1 and len(calls) == 2  # offline
    assert cli.release_update(tmp_path, "1.0.0", latest=lambda: "1.0.1", fetch=fetch, run=lambda c, cwd: 3) == 1  # script failed


CL = "# Changelog\n\n## [Unreleased]\n\n- later\n\n## [1.2.3] - 2026-01-01\n\n### Added\n\n- **Thing**: does a thing. More words after the first sentence.\n  Second line of the same bullet.\n- " + "word " * 80 + "\n\n### Fixed\n\n- A fix.\n\n## [1.2.2] - 2025-12-01\n\n- old\n"


def test_release_notes_stable_and_prerelease():
    n = release_notes.render("v1.2.3", CL, "abc  qubit-1.2.3.zip\n", prev="v1.2.2")
    for s in ("# Qubit 1.2.3\n", "## What's new", "**Added**", "- **Thing**: does a thing.", "**Fixed**", "- A fix.", "releases/download/v1.2.3/get-qubit.sh",
              "releases/download/v1.2.3/get-qubit.ps1", "releases/latest/download/get-qubit.sh", "releases/latest/download/get-qubit.ps1", "## Upgrade",
              "## Requirements", "## Checksums", "abc  qubit-1.2.3.zip", "compare/v1.2.2...v1.2.3", "Research tool, not financial advice"):
        assert s in n, s
    assert "More words" not in n and "- later" not in n and "- old" not in n and "..." in n and "Pre-release" not in n
    assert all(len(l) < 260 for l in n.splitlines() if l.startswith("- "))
    p = release_notes.render("v1.2.3-rc1", CL)
    assert "# Qubit 1.2.3-rc1 (pre-release)" in p and "releases/download/v1.2.3-rc1/get-qubit.sh" in p and "releases/latest" not in p and "Pre-release" in p
    assert "commits/v1.2.3-rc1" in p  # no previous tag: link to the history
    with pytest.raises(ValueError, match="no \\(non-empty\\) section"):
        release_notes.render("v1.2.4", CL)
    with pytest.raises(ValueError, match="bad tag"):
        release_notes.parse_tag("1.2.3")
    assert release_notes.render(f"v{CUR}", (ROOT / "CHANGELOG.md").read_text("utf-8")).startswith(f"# Qubit {CUR}")  # the real CHANGELOG renders


def test_tag_must_match_pyproject_lock_and_changelog(tmp_path):
    assert release.check(ROOT, f"v{CUR}") == (CUR, CUR, False) and release.check(ROOT, f"v{CUR}-rc2") == (f"{CUR}-rc2", CUR, True)
    with pytest.raises(ValueError, match="version mismatch"):
        release.check(ROOT, "v0.0.1")
    p = tmp_path / "p"; shutil.copytree(ROOT, p, ignore=lambda d, n: [x for x in n if x in (".git", ".venv", ".qubit", "frontend", "workspace", "tests", "qb", "qubit")])
    (p / "uv.lock").write_text(re.sub(r'(name = "qubit"\nversion = )"[^"]*"', r'\1"0.0.9"', (p / "uv.lock").read_text("utf-8"), 1), "utf-8")
    with pytest.raises(ValueError, match="uv.lock 0.0.9"):
        release.check(p, f"v{CUR}")
    (p / "uv.lock").write_text((ROOT / "uv.lock").read_text("utf-8"), "utf-8")
    (p / "CHANGELOG.md").write_text("# C\n\n## [Unreleased]\n", "utf-8")
    with pytest.raises(ValueError, match="CHANGELOG"):
        release.check(p, f"v{CUR}")


def test_bump_dates_changelog_commits_tags_and_rc_then_final(tmp_path):
    os.environ.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")  # CI runners have no git identity
    r = _repo(tmp_path / "r")
    cl = r / "CHANGELOG.md"  # BUMP_FIXTURE: own changelog, independent of the real one
    cl.write_text("# Changelog\n\n## [Unreleased]\n\n- test entry\n\n## [1.0.0] - 2026-01-01\n\n- old\n", "utf-8", newline="\n")
    subprocess.run([*GIT, "-C", str(r), "commit", "-qam", "cl"], check=True)
    lk = r / "uv.lock"; lk.write_text(re.sub(r'(name = "qubit"\nversion = )"[^"]*"', r'\1"9.9.8"', lk.read_text("utf-8"), 1), "utf-8", newline="\n")
    subprocess.run([*GIT, "-C", str(r), "commit", "-qam", "lock"], check=True)  # what `uv lock` would have changed (uv is not run here)
    assert release.bump(r, "9.9.8", rc=1, lock=False) == "v9.9.8-rc1"
    assert f'version = "9.9.8"' in (r / "pyproject.toml").read_text() and re.search(r"## \[9\.9\.8\] - \d{4}-\d\d-\d\d", (r / "CHANGELOG.md").read_text())
    n = release.git(r, "rev-list", "--count", "HEAD")
    assert release.bump(r, "9.9.8", lock=False) == "v9.9.8" and release.git(r, "rev-list", "--count", "HEAD") == n  # final: tag only, no new commit
    assert set(release.git(r, "tag", "-l").split()) == {"v9.9.8-rc1", "v9.9.8"}
    with pytest.raises(ValueError, match="already exists"):
        release.bump(r, "9.9.8", lock=False)
    (r / "x.txt").write_text("dirty")
    with pytest.raises(ValueError, match="not clean"):
        release.bump(r, "9.9.7", lock=False)


def test_readme_has_the_latest_commands_and_they_match_the_release_page():
    readme, repo = (ROOT / "README.md").read_text("utf-8"), release_notes.REPO
    sh_cmd = f"curl -fsSL https://github.com/{repo}/releases/latest/download/get-qubit.sh | bash"
    ps_cmd = f"irm https://github.com/{repo}/releases/latest/download/get-qubit.ps1 | iex"
    assert sh_cmd in readme and ps_cmd in readme and "img.shields.io/github/v/release/" + repo in readme
    assert not re.search(r"releases/download/v\d", readme), "README must not hardcode a version"
    page = release_notes.render(f"v{CUR}", (ROOT / "CHANGELOG.md").read_text("utf-8"))
    assert sh_cmd in page and ps_cmd in page
    assert repo in cli.RELEASES and tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["urls"]["Homepage"] == f"https://github.com/{repo}"
    assert "uv run python -m qubit update" in readme and "current folder" in readme


def test_scripts_and_workflows_follow_the_security_rules():
    code = lambda p: "\n".join(l for l in p.read_text("utf-8").splitlines() if not l.lstrip().startswith("#"))
    s, p = code(SH), code(PS)
    assert "set -euo pipefail" in s and "trap cleanup EXIT" in s and not re.search(r"\beval\b|\|\s*(ba)?sh\b", s) and s.rstrip().endswith('main "$@"')
    assert not re.search(r"\biex\b|Invoke-Expression", p) and PS.read_bytes().isascii() and "UseBasicParsing" in p and "-bor [Net.SecurityProtocolType]::Tls12" in p
    assert "git " not in (ROOT / "install.sh").read_text("utf-8").replace("# ", "") and "--locked" in (ROOT / "install.sh").read_text("utf-8")
    rw, ci = (ROOT / ".github/workflows/release.yml").read_text("utf-8"), (ROOT / ".github/workflows/ci.yml").read_text("utf-8")
    assert "workflow_call" in ci and "uses: ./.github/workflows/ci.yml" in rw and "workflow_dispatch" in rw and "dry_run" in rw
    assert "gh release create" in rw and "--prerelease" in rw and "tools/release.py check" in rw and "tools/release_notes.py" in rw and "latest/download" in rw


@needs_pwsh
def test_powershell_installs_refuses_bad_checksum_and_zip_slip(rel, tmp_path):
    def ps(url, cwd, script, **env):
        return subprocess.run([PWSH, "-NoProfile", "-File", str(script)], cwd=cwd, env=_env(url, **env), capture_output=True, text=True, timeout=180)
    a = tmp_path / "a"; a.mkdir()
    r = ps(rel.url, a, baked(rel, NEW, "get-qubit.ps1"))
    assert r.returncode == 0 and (a / "pyproject.toml").is_file() and (a / "install.sh").is_file(), r.stdout + r.stderr
    (a / "workspace" / "mine.py").write_text("m")
    (a / "frontend" / "app.css").write_text("EDIT")
    assert ps(rel.url, a, baked(rel, NEW, "get-qubit.ps1")).returncode == 0 and (a / "workspace" / "mine.py").read_text() == "m"
    assert (a / "frontend" / "app.css").read_text() == (ROOT / "frontend" / "app.css").read_text() and len(list((a / ".qubit").glob("backup-*"))) == 1
    b = tmp_path / "b"; b.mkdir(); (b / "notes.txt").write_text("mine")
    assert ps(rel.url, b, baked(rel, NEW, "get-qubit.ps1")).returncode == 0 and (b / f"qubit-{NEW}" / "pyproject.toml").is_file() and not (b / "pyproject.toml").exists()
    c = tmp_path / "c"; c.mkdir()
    r = ps(rel.url, c, baked(rel, NEW, "get-qubit.ps1"), QUBIT_DIR="lab")
    assert r.returncode == 0 and (c / "lab" / "pyproject.toml").is_file()
    _fake(tmp_path / "srv", "9.9.6", {**GOOD("9.9.6"), "../evil.txt": b"x"})
    d = tmp_path / "w" / "d"; d.mkdir(parents=True)
    with serve(tmp_path / "srv") as url:
        r = ps(url, d, PS, QUBIT_VERSION="9.9.6")
    assert r.returncode != 0 and "Unsafe path" in r.stdout + r.stderr and list(d.iterdir()) == [] and not (tmp_path / "w" / "evil.txt").exists()
    s = tmp_path / "srv" / "v9.9.6" / "SHA256SUMS"
    s.write_text("0" * 64 + s.read_text()[64:], "utf-8")
    with serve(tmp_path / "srv") as url:
        r = ps(url, d, PS, QUBIT_VERSION="9.9.6")
    assert r.returncode != 0 and "mismatch" in r.stdout + r.stderr and list(d.iterdir()) == []

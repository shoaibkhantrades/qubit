"""Release helper (stdlib only; run from anywhere).

    uv run python tools/release.py X.Y.Z [--rc N]   bump pyproject + uv.lock + CHANGELOG date, commit, tag vX.Y.Z[-rcN] (never pushes)
    python tools/release.py check vX.Y.Z[-rcN]      tag == pyproject == uv.lock version and a CHANGELOG section exists (CI)
    python tools/release.py build vX.Y.Z[-rcN] OUT  qubit-<v>.tar.gz/.zip (git archive of HEAD), baked get-qubit.sh/.ps1, SHA256SUMS
"""
import datetime, hashlib, os, re, subprocess, sys, tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from release_notes import ROOT, parse_tag, section  # noqa: E402


def git(root: Path, *a: str, text=True) -> str | bytes:
    return subprocess.run(["git", "-C", str(root), *a], check=True, capture_output=True, text=text).stdout


def check(root: Path, tag: str) -> tuple[str, str, bool]:
    """Raise ValueError unless the tag, pyproject.toml, uv.lock and CHANGELOG.md agree. Returns (asset version, base, prerelease)."""
    ver, base, pre = parse_tag(tag)
    pv = tomllib.loads((root / "pyproject.toml").read_text("utf-8"))["project"]["version"]
    lock = tomllib.loads((root / "uv.lock").read_text("utf-8"))["package"]
    lv = next(p["version"] for p in lock if p["name"] == "qubit")
    if not pv == lv == base:
        raise ValueError(f"version mismatch: tag {tag} (needs {base}), pyproject.toml {pv}, uv.lock {lv}. Fix with: uv run python tools/release.py {base}")
    section((root / "CHANGELOG.md").read_text("utf-8"), base)
    return ver, base, pre


def bump(root: Path, base: str, rc: int = 0, lock: bool = True) -> str:
    tag = f"v{base}" + (f"-rc{rc}" if rc else "")
    parse_tag(tag)
    if git(root, "status", "--porcelain").strip():
        raise ValueError("working tree is not clean: commit or stash first")
    if git(root, "tag", "-l", tag).strip():
        raise ValueError(f"tag {tag} already exists (delete it first: git tag -d {tag})")
    py, cl = root / "pyproject.toml", root / "CHANGELOG.md"
    py.write_text(re.sub(r'(?m)^version = "[^"]*"', f'version = "{base}"', py.read_text("utf-8"), 1), "utf-8", newline="\n")
    text = cl.read_text("utf-8")
    if f"## [{base}]" not in text:
        if "## [Unreleased]" not in text:
            raise ValueError(f"CHANGELOG.md has neither '## [Unreleased]' nor '## [{base}]'")
        text = text.replace("## [Unreleased]\n", f"## [Unreleased]\n\n## [{base}] - {datetime.date.today().isoformat()}\n", 1)
        cl.write_text(text, "utf-8", newline="\n")
    if lock:
        subprocess.run(["uv", "lock"], cwd=root, check=True)
    git(root, "add", "pyproject.toml", "uv.lock", "CHANGELOG.md")
    if subprocess.run(["git", "-C", str(root), "diff", "--cached", "--quiet"]).returncode:  # nothing staged = this version is already committed
        git(root, "commit", "-m", f"Release {base}")
    check(root, tag)
    git(root, "tag", "-a", tag, "-m", f"Qubit {tag[1:]}")
    return tag


def build(root: Path, tag: str, out: Path) -> list[Path]:
    ver, _, _ = parse_tag(tag)
    out.mkdir(parents=True, exist_ok=True)
    made = []
    for ext in ("tar.gz", "zip"):
        f = out / f"qubit-{ver}.{ext}"
        git(root, "archive", f"--format={ext}", f"--prefix=qubit-{ver}/", "-o", str(f.resolve()), "HEAD")
        made.append(f)
    for n in ("get-qubit.sh", "get-qubit.ps1"):  # bake the version in: the URL .../download/vX/get-qubit.sh then installs exactly X
        b = git(root, "show", f"HEAD:scripts/{n}", text=False).replace(b"\r\n", b"\n")
        assert b.count(b"__VERSION__") == 1, f"{n}: expected exactly one version placeholder"
        b = b.replace(b"__VERSION__", ver.encode())
        (out / n).write_bytes(b.replace(b"\n", b"\r\n") if n.endswith(".ps1") else b)
        made.append(out / n)
    (out / "SHA256SUMS").write_text("".join(f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.name}\n" for f in made), "utf-8", newline="\n")
    return made + [out / "SHA256SUMS"]


def main(argv=None) -> int:
    a = list(sys.argv[1:] if argv is None else argv)
    try:
        if a[:1] == ["check"] and len(a) == 2:
            ver, base, pre = check(ROOT, a[1])
            print(f"ok: {a[1]} (version {base}, {'pre-release' if pre else 'stable'})")
            if os.environ.get("GITHUB_OUTPUT"):
                Path(os.environ["GITHUB_OUTPUT"]).open("a").write(f"version={ver}\nbase={base}\nprerelease={str(pre).lower()}\n")
        elif a[:1] == ["build"] and len(a) == 3:
            for f in build(ROOT, a[1], Path(a[2])):
                print(f)
        elif a and re.fullmatch(r"\d+\.\d+\.\d+", a[0]) and (len(a) == 1 or (len(a) == 3 and a[1] == "--rc" and a[2].isdigit())):
            tag = bump(ROOT, a[0], int(a[2]) if len(a) == 3 else 0)
            print(f"Committed and tagged {tag}. Not pushed. Next: git push origin HEAD {tag}")
        else:
            print(__doc__)
            return 2
    except (ValueError, OSError, subprocess.CalledProcessError, KeyError, StopIteration) as e:
        print(f"ERROR: {getattr(e, 'stderr', None) or e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

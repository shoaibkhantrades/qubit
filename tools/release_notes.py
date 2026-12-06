"""Render the GitHub release page text from CHANGELOG.md (+ the SHA256SUMS of the built assets). Stdlib only.

    python tools/release_notes.py v1.0.1 [--dist dist] [--prev v1.0.0] > RELEASE_NOTES.md
"""
import argparse, re, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = "shoaibkhantrades/qubit"
TAG = re.compile(r"^v(\d+\.\d+\.\d+)(-(?:rc|beta|alpha)\.?\d+)?$")


def parse_tag(tag: str) -> tuple[str, str, bool]:
    """'v1.0.1-rc1' -> ('1.0.1-rc1', '1.0.1', True): asset version, pyproject version, is pre-release."""
    m = TAG.match(tag)
    if not m:
        raise ValueError(f"bad tag {tag!r}: expected vX.Y.Z or vX.Y.Z-rcN / -betaN / -alphaN")
    return tag[1:], m.group(1), bool(m.group(2))


def section(changelog: str, base: str) -> str:
    """Body of `## [base]` up to the next `## [` heading."""
    m = re.search(rf"^## \[{re.escape(base)}\][^\n]*\n(.*?)(?=^## \[|\Z)", changelog, re.S | re.M)
    if not m or not m.group(1).strip():
        raise ValueError(f"CHANGELOG.md has no (non-empty) section '## [{base}]'")
    return m.group(1).strip()


def whats_new(body: str, limit: int = 10) -> str:
    """First sentence of each top-level bullet, grouped under its ### heading; at most `limit` bullets."""
    groups, cur, bullet = {}, "Changes", None
    for line in body.splitlines() + ["- "]:
        if line.startswith("### "):
            cur = line[4:].strip()
        if line.startswith("- ") or line.startswith("### "):
            if bullet:
                groups.setdefault(cur_b, []).append(bullet)
            bullet, cur_b = (line[2:].strip() if line.startswith("- ") else None), cur
        elif bullet is not None and line.startswith("  "):
            bullet += " " + line.strip()
    out, n, total = [], 0, sum(map(len, groups.values()))
    for head, items in groups.items():
        lines = []
        for t in items:
            if n >= limit:
                break
            s = re.split(r"(?<=[a-z)`]\.) (?=[A-Z])", t, 1)[0]
            if len(s) > 220:
                s = s[:217].rsplit(" ", 1)[0] + "..."
                s += "`" * (s.count("`") % 2) + "*" * (2 * (s.count("**") % 2))  # keep code spans and bold closed
            lines.append("- " + s); n += 1
        if lines:
            out.append(f"**{head}**\n\n" + "\n".join(lines))
    if total > n:
        out.append(f"...and {total - n} more.")
    return "\n\n".join(out)


def render(tag: str, changelog: str, sums: str = "", prev: str = "", repo: str = REPO) -> str:
    ver, base, pre = parse_tag(tag)
    gh, rel = f"https://github.com/{repo}", f"https://github.com/{repo}/releases"
    sh = lambda u: f"curl -fsSL {u}/get-qubit.sh | bash"
    ps = lambda u: f"irm {u}/get-qubit.ps1 | iex"
    cmds = lambda u: f"**macOS / Linux / Git Bash**\n\n```bash\n{sh(u)}\n```\n\n**Windows PowerShell**\n\n```powershell\n{ps(u)}\n```"
    pinned, latest = f"{rel}/download/{tag}", f"{rel}/latest/download"
    compare = f"{gh}/compare/{prev}...{tag}" if prev else f"{gh}/commits/{tag}"
    parts = [f"# Qubit {ver}" + (" (pre-release)" if pre else ""),
             "A local, free, open-source quant research environment for Windows, macOS and Linux. Research tool, not financial advice.",
             *(["> **Pre-release.** The \"latest\" commands install the newest stable release, not this one. Use the pinned commands below."] if pre else []),
             "## What's new", whats_new(section(changelog, base)), f"Full details: [CHANGELOG.md]({gh}/blob/{tag}/CHANGELOG.md) · [{'changes since ' + prev if prev else 'commit history'}]({compare})",
             f"## Install Qubit {ver}",
             "Run the command in an empty folder. Qubit is installed into that folder (a non-empty folder gets a `qubit-" + ver + "` subfolder instead; "
             "nothing is overwritten). No git, no admin rights. Add `--dir NAME` / `--here` after `bash -s --` (PowerShell: set `$env:QUBIT_DIR` / `$env:QUBIT_HERE` first).",
             cmds(pinned),
             *([] if pre else ["### Always the newest stable release", cmds(latest)]),
             "## Upgrade",
             "From an existing install: `uv run python -m qubit update`. Or run the install command again inside the Qubit folder: your `workspace/` (except `examples/`), "
             "`data/`, `sweeps/` and run history are never touched, and every replaced file is saved first in `.qubit/backup-<time>/`.",
             "## Requirements",
             "Windows 10+, macOS or Linux; internet for the install and for downloading data; about 600 MB of disk; a modern browser. "
             "Python 3.12 and the packages are installed for you by uv.",
             "## Checksums (SHA-256)",
             (f"```\n{sums.strip()}\n```\n" if sums.strip() else "") + "The install commands verify the download against `SHA256SUMS` before extracting anything. "
             "By hand: `sha256sum -c SHA256SUMS` (Linux) or `shasum -a 256 -c SHA256SUMS` (macOS); PowerShell: `Get-FileHash <file>`.",
             f"---\nResearch tool, not financial advice. Report problems: [{repo}/issues]({gh}/issues)."]
    return "\n\n".join(parts) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("tag"), ap.add_argument("--dist", type=Path), ap.add_argument("--prev", default=""), ap.add_argument("--root", type=Path, default=ROOT)
    a = ap.parse_args(argv)
    try:
        sums = (a.dist / "SHA256SUMS").read_text("utf-8") if a.dist else ""
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stdout.write(render(a.tag, (a.root / "CHANGELOG.md").read_text("utf-8"), sums, a.prev))
    except (ValueError, OSError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

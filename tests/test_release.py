"""P9b release hygiene: one version, licence file in sync, docs files present, `qubit uninstall` is safe."""
import re, struct, subprocess, sys, tomllib
from pathlib import Path

import pytest

import qb, qubit
from qubit.cli import uninstall

ROOT = Path(__file__).resolve().parents[1]


def test_single_version_source():
    v = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"]
    assert qubit.__version__ == qb.__version__ == v and re.fullmatch(r"\d+\.\d+\.\d+", v)
    lock = tomllib.loads((ROOT / "uv.lock").read_text("utf-8"))
    assert next(p for p in lock["package"] if p["name"] == "qubit")["version"] == v, "run `uv lock`"
    assert f"## [{v}]" in (ROOT / "CHANGELOG.md").read_text("utf-8")


def test_third_party_licenses_in_sync():
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "third_party.py"), "--check"], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_release_docs_exist_and_readme_is_current():
    for f in ("README.md", "CHANGELOG.md", "SECURITY.md", "THIRD_PARTY_LICENSES.md", "LICENSE", "docs/PROMPTS.md", "docs/RELEASING.md",
              "docs/img/README.md", "workspace/examples/README.md"):
        assert (ROOT / f).is_file(), f
    readme = (ROOT / "README.md").read_text("utf-8")
    assert "https://github.com/shoaibkhantrades/qubit.git" in readme
    assert not re.search(r"walking skeleton|arrive later|placeholder|guarantee", readme, re.I)
    examples = (ROOT / "workspace" / "examples" / "README.md").read_text("utf-8")
    listed = re.findall(r"`((?:\w+/)?\w+\.py)`", examples)  # every example the index names must exist (your own scratch files are fine)
    assert listed and all((ROOT / "workspace" / "examples" / f).is_file() for f in listed)


def _tree(tmp_path):
    root = tmp_path / "proj"
    for d in (".venv", ".qubit", "data", "sweeps", "workspace"):
        (root / d).mkdir(parents=True)
        (root / d / "f.txt").write_text("x", encoding="utf-8")
    return root


def test_uninstall_asks_and_keeps_data_and_workspace(tmp_path):
    root = _tree(tmp_path)
    answers = iter(["no"])
    assert uninstall(root, root / "data", root / "sweeps", ask=lambda _: next(answers), win=False) == 1
    assert all((root / d).exists() for d in (".venv", ".qubit", "data", "sweeps", "workspace"))
    answers = iter(["yes", "n", "n"])  # remove tool, keep data, keep sweeps
    assert uninstall(root, root / "data", root / "sweeps", ask=lambda _: next(answers), win=False) == 0
    assert not (root / ".venv").exists() and not (root / ".qubit").exists()
    assert (root / "data" / "f.txt").exists() and (root / "sweeps").exists() and (root / "workspace" / "f.txt").exists()


def test_uninstall_yes_data_only_with_flag_and_never_outside_project(tmp_path):
    root = _tree(tmp_path)
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "keep.txt").write_text("x", encoding="utf-8")
    assert uninstall(root, root / "data", outside, yes=True, ask=lambda _: pytest.fail("must not ask"), win=False) == 0
    assert (root / "data").exists() and (outside / "keep.txt").exists()  # --yes alone keeps data
    root = _tree(tmp_path / "b")
    assert uninstall(root, root / "data", root / "sweeps", yes=True, with_data=True, win=False) == 0
    assert not (root / "data").exists() and not (root / "sweeps").exists() and (root / "workspace").exists()


# --- Q5: GitHub polish (README links, images, banner, badges, community files) ---------------------------------------------------------
REPO = "shoaibkhantrades/qubit"
SHOTS = {"social.png": (1280, 640), **{n + ".png": (1600, 1000) for n in ("editor-console", "output-perf", "sweep-landscape", "verify-verdict", "chart-gallery", "table-plot-dialog")}}


def _readme():
    return (ROOT / "README.md").read_text("utf-8")


def test_readme_links_point_to_this_repo_and_have_no_hardcoded_version():
    r = _readme()
    owners = set(re.findall(r"https://github\.com/([\w.-]+/[\w.-]+?)(?:\.git)?(?=[/)\"\s`]|$)", r))
    assert owners == {REPO}, f"README links to another repo: {owners}"
    assert not re.search(r"(?<![\d.])v?\d+\.\d+\.\d+(-(rc|beta|alpha)\d*)?(?![\d.])", r), "README must not hardcode a version (the release badge is dynamic)"
    for needle in ("img.shields.io/github/v/release/" + REPO, f"actions/workflows/ci.yml/badge.svg", "Research tool, not financial advice", "## Limitations", "## Install"):
        assert needle in r, needle
    assert not re.search(r"production[- ]ready|AI[- ]powered|guaranteed?\b|risk[- ]free", r, re.I), "unbacked claim in README"


def test_ci_badge_target_exists_and_workflow_name_is_stable():
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text("utf-8")
    assert re.search(r"^name: ci$", ci, re.M), "workflow name changed: update the README badge and docs"
    assert f"https://github.com/{REPO}/actions/workflows/ci.yml" in _readme()


def test_readme_local_links_and_images_exist():
    r = _readme()
    local = [m for m in re.findall(r'(?:src|href)="([^"#:]+)"|\]\(([^)#:\s]+)\)', r) for m in m if m]
    assert local, "no relative links found"
    missing = [p for p in sorted(set(local)) if not (ROOT / p).exists()]
    imgs = [p for p in missing if p.startswith("docs/img/")]
    assert not imgs, f"missing images {imgs}: run `uv run python tools/screenshots.py` (needs `uv sync --group e2e` + `uv run playwright install chromium`)"
    assert not missing, f"README links to missing files: {missing}"


def test_readme_images_are_produced_by_the_screenshot_tool_and_sized_right():
    src = (ROOT / "tools" / "screenshots.py").read_text("utf-8")
    compile(src, "screenshots.py", "exec")
    used = set(re.findall(r"docs/img/([\w-]+\.png)", _readme()))
    assert used <= set(SHOTS), f"README uses images the tool does not make: {used - set(SHOTS)}"
    for name, (w, h) in SHOTS.items():
        f = ROOT / "docs" / "img" / name
        if not f.is_file():
            continue  # a missing file fails test_readme_local_links_and_images_exist with the fix
        head = f.read_bytes()[:24]
        assert head[:8] == b"\x89PNG\r\n\x1a\n" and struct.unpack(">II", head[16:24]) == (w, h), f"{name} must be a {w}x{h} PNG"
        assert f.stat().st_size <= 300 * 1024, f"{name} is {f.stat().st_size // 1024} KB (> 300 KB): see tools/screenshots.py"


def test_banner_svg_is_well_formed_self_contained_and_brand_coloured():
    import xml.etree.ElementTree as ET
    raw = (ROOT / "docs" / "img" / "banner.svg").read_text("utf-8")
    root = ET.fromstring(raw)
    assert root.tag.endswith("svg") and root.get("viewBox") == "0 0 1280 320"
    assert "Qubit" in "".join(root.itertext()) and root.find("{http://www.w3.org/2000/svg}title") is not None
    assert not re.search(r"<(script|image|foreignObject)\b|@import|url\(\s*['\"]?https?:|href=\"https?:", raw), "banner must not load anything external"
    assert not re.findall(r"https?://(?!www\.w3\.org/2000/svg)", raw)
    tokens = (ROOT / "frontend" / "app.css").read_text("utf-8").upper()
    for c in set(re.findall(r"#[0-9A-F]{6}\b", raw.upper())):
        assert c in tokens, f"banner colour {c} is not a brand token in app.css"


def test_community_files():
    gh = ROOT / ".github"
    for f in ("ISSUE_TEMPLATE/bug_report.yml", "ISSUE_TEMPLATE/feature_request.yml", "ISSUE_TEMPLATE/config.yml", "PULL_REQUEST_TEMPLATE.md", "dependabot.yml"):
        assert (gh / f).is_file(), f
    assert "qubit doctor" in (gh / "ISSUE_TEMPLATE" / "bug_report.yml").read_text("utf-8")
    assert f"https://github.com/{REPO}/discussions" in (gh / "ISSUE_TEMPLATE" / "config.yml").read_text("utf-8")
    dep = (gh / "dependabot.yml").read_text("utf-8")
    assert "github-actions" in dep and "package-ecosystem: uv" in dep and "weekly" in dep
    assert f"https://github.com/{REPO}" in (ROOT / "CITATION.cff").read_text("utf-8") and "cff-version" in (ROOT / "CITATION.cff").read_text("utf-8")
    c = (ROOT / "CONTRIBUTING.md").read_text("utf-8")
    assert all(k in c for k in ("uv run pytest", "-m e2e", "docs/CLAUDE.md", "screenshots.py", "No new dependency"))
    assert (ROOT / "docs" / "README.md").is_file() and "docs/README.md" in _readme()

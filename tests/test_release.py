"""P9b release hygiene: one version, licence file in sync, docs files present, `qubit uninstall` is safe."""
import re, subprocess, sys, tomllib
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

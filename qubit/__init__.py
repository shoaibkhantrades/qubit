import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent  # project root (qubit is installed editable)


def _version() -> str:
    """Single source of truth: [project].version in pyproject.toml (the installed metadata can lag an editable install)."""
    try:
        import tomllib
        return tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"]
    except (OSError, KeyError, ValueError):
        from importlib.metadata import PackageNotFoundError, version
        try:
            return version("qubit")
        except PackageNotFoundError:
            return "0+unknown"


__version__ = _version()
WORKSPACE, FRONTEND, CONFIG = ROOT / "workspace", ROOT / "frontend", ROOT / "config"
PROJECTS = ROOT / "projects"  # one sub-folder per project (Step 1.2); each is a self-contained workspace
VENDOR = ROOT / ".qubit" / "vendor"
RUNS = ROOT / ".qubit" / "runs"
DATA = Path(os.environ.get("QUBIT_DATA") or ROOT / "data")  # Parquet data root (gitignored; outside workspace/ and never touched by the file API)

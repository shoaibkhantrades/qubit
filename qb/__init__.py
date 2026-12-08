"""qb: user-facing research library (data, research functions, charts, backtest, sweep, verify) and the qb.show result protocol."""
import os
from typing import TYPE_CHECKING

try:
    from qubit import __version__  # one version for the whole project: pyproject.toml
except ImportError:  # qb copied without the qubit package
    __version__ = "0+unknown"
RUN_DIR = os.environ.get("QB_RUN_DIR")  # per-run folder set by the Qubit runner (result protocol, see qb/show.py)
from .show import clear, d3, echarts, html, image, metrics, plot, progress, show, table, text  # noqa: E402,F401


_RESEARCH = {"perf": ("perf", None), "backtest": ("backtest", None), "charts": ("charts", None), "chart": ("charts", "draw"), "trades": ("trades", None), "ta": ("ta", None), "stats": ("stats", None), "study": ("study", None), "across": ("study", "across"),
             "view": ("result", "view"), "verify": ("verify", None), "check_lookahead": ("lookahead", "check_lookahead"), "sweep": ("sweep", None), "sweeps": ("sweep", "sweeps"), "sweep_load": ("sweep", "sweep_load"), "ledger": ("ledger", None), "signal": ("signal", None), "runs": ("runs", None), "manifest": ("manifest", None), "seed": ("manifest", "seed"), "costs": ("costs", None), "size": ("size", None),
             "kernel": ("jit", "njit"), "nb": ("nb", None), "engine": ("engine", None),
             "Result": ("result", "Result"), "Perf": ("perf", "Perf"), "Backtest": ("backtest", "Backtest")}


if TYPE_CHECKING:  # static analysis only (Jedi in the editor, pyright, mypy): mirrors the lazy table above; tests/test_lang.py keeps the two in sync
    from . import charts, costs, data, engine, ledger, manifest, nb, runs, signal, size, stats, study, ta, trades  # noqa: F401
    from .backtest import Backtest, backtest  # noqa: F401
    from .charts import draw as chart  # noqa: F401
    from .data import load, pull, sql, update  # noqa: F401
    from .jit import njit as kernel  # noqa: F401
    from .lookahead import check_lookahead  # noqa: F401
    from .manifest import seed  # noqa: F401
    from .perf import Perf, perf  # noqa: F401
    from .result import Result, view  # noqa: F401
    from .study import across  # noqa: F401
    from .sweep import sweep, sweep_load, sweeps  # noqa: F401
    from .verify import verify  # noqa: F401


def __getattr__(name):  # lazy: `import qb` stays fast (polars + data layer load on first use)
    if name in ("load", "pull", "update", "sql", "data"):
        import importlib
        data = importlib.import_module(".data", __name__)  # not `from . import data`: that re-enters __getattr__
        return data if name == "data" else globals().setdefault(name, getattr(data, name))
    if name in _RESEARCH:  # Phase 4a/4b research library; qb.perf / qb.backtest are callable modules (see the end of perf.py / backtest.py)
        import importlib
        mod, attr = _RESEARCH[name]
        m = importlib.import_module(f".{mod}", __name__)
        return globals().setdefault(name, getattr(m, attr) if attr else m)
    raise AttributeError(f"module 'qb' has no attribute {name!r}")

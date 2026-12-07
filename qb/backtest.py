"""qb.backtest: fully vectorised bar-level backtest (numpy, no per-bar Python loop). Returns a Backtest (Result) with `.perf`.
Timing: a signal is computed on the CLOSE of bar t; with delay=d it executes at bar t+d at `price` (price="open": the open of t+d,
"close": the close of t+d). Position x[k] = position held after executing at bar k; bar k earns x[k-1] * (p[k]/p[k-1] - 1).
Limits: bar level only, no intrabar stop-loss / take-profit / trailing (needs a tick/numba kernel, Phase 6), no order book, no margin model."""
import sys
import types
import warnings
from functools import cached_property

import numpy as np
import polars as pl

from . import charts as ch
from .result import Result, view


def _vec(v, df, name, dtype=float):
    """Expr | column name | Series | array | scalar -> numpy array of len(df) (null -> 0/False)."""
    n = df.height
    if isinstance(v, (int, float, np.number)) and not isinstance(v, bool):
        a = np.full(n, float(v))
    else:
        s = df.select(v).to_series() if isinstance(v, pl.Expr) else df[v] if isinstance(v, str) else pl.Series(v) if not isinstance(v, pl.Series) else v
        if len(s) != n:
            raise ValueError(f"{name}: length {len(s)} != {n} rows of df")
        a = s.fill_null(0).to_numpy()
    return a.astype(dtype)


def _slip(v, df):
    """slippage_bps -> (scalar | per-bar float64 array, is_array). Array-likes (Series | ndarray | list | Expr) need len(df) finite values >= 0; a scalar is used as given."""
    if isinstance(v, (int, float, np.number)) and not isinstance(v, bool):
        return v, False
    s = df.select(v).to_series() if isinstance(v, pl.Expr) else v if isinstance(v, pl.Series) else pl.Series(v) if isinstance(v, (list, tuple, np.ndarray)) else None
    if s is None:
        raise ValueError(f"slippage_bps must be a number, Series, array, list or Expr (got {type(v).__name__})")
    if len(s) != df.height:
        raise ValueError(f"slippage_bps: length {len(s)} != {df.height} rows of df")
    try:
        a = s.cast(pl.Float64).to_numpy().astype("float64")  # nulls -> NaN
    except Exception as e:
        raise ValueError(f"slippage_bps must be numeric ({e})") from None
    if not np.isfinite(a).all() or (a < 0).any():
        raise ValueError("slippage_bps must be finite (no NaN / null / inf) and >= 0 on every bar")
    return a, True


def _windows(E, H):
    """entries only + max_hold: greedy non-overlapping trades. A trade opened by entry e holds H bars (state 1 on e..e+H-1);
    the next entry must come strictly after e+H. The chain of accepted entries is found by pointer doubling (no loop over bars)."""
    n, e = len(E), np.flatnonzero(E)
    m = len(e)
    if not m:
        return np.zeros(n, bool)
    nxt = np.minimum(np.searchsorted(e, e + H, side="right"), m)  # m = end sentinel
    nxt = np.r_[nxt, m]
    take = np.zeros(m + 1, bool)
    take[0] = True
    jump = nxt.copy()
    for _ in range(int(np.ceil(np.log2(m + 1))) + 1):
        take[jump[take]] = True
        jump = jump[jump]
    e = e[take[:m]]
    d = np.zeros(n + 1)
    np.add.at(d, e, 1)
    np.add.at(d, np.minimum(e + H, n), -1)
    return np.cumsum(d[:n]) > 0


def _signal(df, position, entries, exits, side, max_hold):
    n = df.height
    if position is not None:
        if entries is not None or exits is not None or max_hold is not None:
            raise ValueError("use EITHER position= OR entries=/exits=/max_hold=")
        pos = _vec(position, df, "position")
        if np.isnan(pos).any() or np.abs(pos).max() > 1 + 1e-9:
            raise ValueError("position must be within -1..+1 (use leverage= to scale), no NaN")
        return pos
    if entries is None or (exits is None and not max_hold):
        raise ValueError("give position=, or entries= with exits= and/or max_hold=")
    sgn = {"long": 1.0, "short": -1.0}.get(side)
    if sgn is None:
        raise ValueError('side must be "long" or "short" (position= carries its own sign)')
    E = _vec(entries, df, "entries", bool)
    if exits is None:
        return sgn * _windows(E, int(max_hold))
    X = _vec(exits, df, "exits", bool)
    ev = np.where(X, 0, np.where(E, 1, -1))  # exit wins on the same bar; entry while long / exit while flat = redundant, ignored
    last = np.maximum.accumulate(np.where(ev >= 0, np.arange(n), -1))
    st = np.where(last >= 0, ev[np.maximum(last, 0)], 0).astype(bool)
    if max_hold:  # truncate each run of the (unforced) state to its first max_hold bars; flat until the state resets
        start = st & ~np.r_[False, st[:-1]]
        age = np.arange(n) - np.maximum.accumulate(np.where(start, np.arange(n), -1)) + 1
        st &= age <= int(max_hold)
    return sgn * st


def backtest(df, position=None, entries=None, exits=None, side="long", max_hold=None, fee_bps=4, slippage_bps=1, leverage=1.0, delay=1, init_cash=10_000, sizing="compound",
             funding=None, price="close"):
    """df: klines-like frame (`ts` + `price` column). position: target exposure -1..+1 per bar (Expr | column | Series | array | scalar) OR
    entries=/exits= booleans (+ max_hold bars, side) . Cost = (fee_bps + slippage_bps)/1e4 x |change of position| x leverage per execution.
    slippage_bps: a number, or one value per bar (pl.Series | np.ndarray | list | pl.Expr, len(df), finite, >= 0; see qb.costs): bar k's value is charged on the position change executed at bar k.
    funding: frame ts + funding_rate (qb.load(kind="funding")); longs pay positive rates: -position x leverage x rate per event.
    sizing "compound" (returns on current equity) | "fixed" (every bar's P&L is a fraction of init_cash)."""
    if isinstance(df, pl.LazyFrame):
        df = df.collect()
    if "ts" not in df.columns or price not in df.columns:
        raise ValueError(f"df needs columns `ts` and `{price}` (got {df.columns})")
    if delay < 0 or int(delay) != delay or sizing not in ("compound", "fixed") or leverage <= 0:
        raise ValueError('delay must be an int >= 0, leverage > 0, sizing "compound"|"fixed"')
    delay, n, notes = int(delay), df.height, []
    p = df[price].to_numpy().astype("float64")
    if n < delay + 3 or not np.isfinite(p).all() or (p <= 0).any():
        raise ValueError(f"need >= {delay + 3} rows and finite positive `{price}` prices")
    if delay == 0:
        msg = ("delay=0 executes on the same bar that produced the signal: " + ("at an OPEN that precedes the signal's close (look-ahead!)" if price == "open" else "at the signal bar's own price (optimistic fill)")
               + ". Use delay=1 for a realistic fill.")
        warnings.warn(msg, stacklevel=3)
        notes.append("WARNING " + msg)
    if price == "close" and delay >= 1 and "open" in df.columns:  # qb.sweep / qb.engine fill at the OPEN of bar t+delay
        notes.append(f"price='close', delay={delay} fills at the close of bar t+{delay}, one bar later than qb.sweep (opens of bar t+{delay}). Use price='open' to match qb.sweep.")
    if leverage > 1:  # display only: numbers are unchanged
        notes.append(f"leverage {leverage:g}: qb.backtest does not model liquidation (no intrabar margin check). Use qb.sweep(..., liquidation=True) and replay for a liquidation-aware run.")
    pos = _signal(df, position, entries, exits, side, max_hold)
    x = np.r_[np.zeros(delay), pos[: n - delay]]  # position held after executing at bar k
    xp = np.r_[0.0, x[:-1]]
    g = np.r_[0.0, p[1:] / p[:-1] - 1]
    slip, slip_arr = _slip(slippage_bps, df)
    bps, lev = (fee_bps + slip) / 1e4, float(leverage)  # array: bps[k] = cost rate of an execution at bar k
    if slip_arr:
        from .costs import describe
        d = describe(slip)
        notes.append(f"per-bar slippage: mean {d['mean']:.2f} bps, p95 {d['p95']:.2f} bps, max {d['max']:.2f} bps")
    sg, sp = np.sign(x), np.sign(xp)
    start = (sg != 0) & (sg != sp)
    c_old = lev * bps * np.where(sg == sp, np.abs(x - xp), np.abs(xp))  # a flip splits the cost between the closing and the opening trade
    c_new = lev * bps * np.where(start, np.abs(x), 0.0)
    fr = np.zeros(n)
    if funding is not None:
        f = funding.collect() if isinstance(funding, pl.LazyFrame) else funding
        fts = np.rint(f["ts"].dt.epoch("ms").to_numpy() / 1000) * 1000  # real funding stamps carry ms jitter (08:00:00.001): round to the second
        ix = np.searchsorted(df["ts"].dt.epoch("ms").to_numpy(), fts, side="right") - 1
        ok = (ix >= 0) & (fts < df["ts"].dt.epoch("ms").to_numpy()[-1] + np.median(np.diff(df["ts"].dt.epoch("ms").to_numpy())))
        fr = np.bincount(ix[ok], weights=f["funding_rate"].to_numpy()[ok], minlength=n)
        if not ok.all():
            notes.append(f"{int((~ok).sum())} funding events outside the data range ignored")
    gross, fund = xp * lev * g, -xp * lev * fr
    p_old, p_new = gross + fund - c_old, -c_new
    ret = np.maximum(p_old + p_new if sizing == "fixed" else (1 + p_old) * (1 + p_new) - 1, -1.0)  # closing leg settles first, then the opening leg's cost; floor: no equity below 0
    eq = init_cash * (np.cumsum(ret) + 1 if sizing == "fixed" else np.cumprod(1 + ret))
    # trades from position changes (same-sign run = one trade; scaling in/out stays inside it); an open trade is closed at the last bar
    tid = np.where(sg != 0, np.cumsum(start), 0)
    tb, k = np.r_[0, tid[:-1]], int(start.sum())
    lg = lambda a: np.log1p(np.maximum(a, -1 + 1e-12))
    agg = (lambda a, i: np.bincount(i, a, k + 1)[1:]) if sizing == "fixed" else (lambda a, i: np.bincount(i, lg(a), k + 1)[1:])
    tr_ret = agg(p_old, tb) + agg(p_new, np.where(start, tid, 0))
    tr_ret = tr_ret if sizing == "fixed" else np.expm1(tr_ret)
    ends = (sp != 0) & (sg != sp)
    kx = np.full(k + 1, n - 1)
    kx[tb[ends]] = np.flatnonzero(ends)
    ke = np.flatnonzero(start)
    kx = kx[1:]
    trades = pl.DataFrame({"entry_ts": df["ts"][ke], "exit_ts": df["ts"][kx], "side": sg[ke].astype("int8"), "entry_px": p[ke], "exit_px": p[kx], "fee": np.bincount(tb, c_old, k + 1)[1:] + np.bincount(np.where(start, tid, 0), c_new, k + 1)[1:], "ret": tr_ret})
    if k and tid[-1] > 0:
        notes.append("the last trade is still open: closed at the last bar's price")
    return Backtest(df["ts"], p, pos, x, ret, eq, trades, {"turnover": float(np.abs(x - xp).sum() * lev), "costs": float((c_old + c_new).sum()), "funding": float(fund.sum()), "gross": float(gross.sum())},
                    dict(position=position is not None, side=side, max_hold=max_hold, fee_bps=fee_bps, slippage_bps=float(slip.mean()) if slip_arr else slippage_bps, slippage_per_bar=slip_arr, leverage=leverage, delay=delay, init_cash=init_cash, sizing=sizing, price=price),
                    notes, xp)


class Backtest(Result):
    """Result of qb.backtest. `.equity` (ts, equity in cash), `.returns` (ts, ret, exposure), `.position` (ts, signal, position held after execution),
    `.trades` (entry_ts, exit_ts, side, entry_px, exit_px, fee, ret), `.costs` (turnover, costs, funding, gross: sums of per-bar return contributions),
    `.params`, `.perf` (qb.perf defaults: crypto calendar, UTC; for other options call qb.perf(bt, tz=..., calendar=...))."""
    rtype = "backtest"

    def __init__(self, ts, price, signal, x, ret, eq, trades, costs, params, notes, xp):
        self.params, self.costs, self.notes, self.trades = params, costs, notes, trades
        self.equity = pl.DataFrame({"ts": ts, "equity": eq})
        self.returns = pl.DataFrame({"ts": ts, "ret": ret, "exposure": np.abs(xp)})
        self.position = pl.DataFrame({"ts": ts, "signal": signal, "position": x})

    def _perf_inputs(self):
        return self.returns, self.trades

    @cached_property
    def perf(self):
        from .perf import perf
        return perf(self)

    def facts(self) -> dict:
        return {"periods": self.equity.height}

    @property
    def data(self) -> dict:
        return {"equity": self.equity, "returns": self.returns, "position": self.position, "trades": self.trades, "costs": self.costs, "params": self.params}

    def parts(self):
        return [self, self.perf]

    def __repr__(self):
        return f"Backtest({self.equity.height} bars, {self.trades.height} trades, final equity {self.equity['equity'][-1]:,.2f}, {self.perf!r})"


@view("backtest_summary", tab="Overview", result="backtest", title="Backtest summary")
def _(b):
    q, c, e = b.params, b.costs, b.equity["equity"]
    yrs = max((b.equity["ts"][-1] - b.equity["ts"][0]).total_seconds() / 86400 / 365.25, 1e-9)
    return {"Final equity": f"{e[-1]:,.2f}", "Net P&L": {"value": f"{e[-1] - q['init_cash']:+,.2f}", "color": "gain" if e[-1] >= q["init_cash"] else "loss"},
            "Gross return (sum of bars)": f"{c['gross'] * 100:+.1f}%", "Costs (sum of bars)": {"value": f"{-c['costs'] * 100:.2f}%", "color": "loss"}, "Funding (sum of bars)": f"{c['funding'] * 100:+.2f}%",
            "Turnover / year": f"{c['turnover'] / yrs:,.1f}x", "Trades": f"{b.trades.height:,}",
            "Setup": f"delay={q['delay']} price={q['price']} fills={q['price']} of t+{q['delay']} fee={q['fee_bps']}bp slip={f"mean {q['slippage_bps']:.4g}" if q.get('slippage_per_bar') else q['slippage_bps']}bp lev={q['leverage']:g} sizing={q['sizing']}"}


@view("position", tab="Trades", result="backtest", needs={"periods": 3}, title="Position held (after execution)")
def _(b):
    return ch.line(b.position["ts"], b.position["position"], name="position", fmt=".1f", shape="hv"), {"max_points": 20000, "height": 220}


class _Callable(types.ModuleType):  # `qb.backtest(...)` works whether or not the submodule was imported first
    def __call__(self, *a, **k):
        return backtest(*a, **k)


sys.modules[__name__].__class__ = _Callable

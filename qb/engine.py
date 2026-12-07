"""qb.engine: the sweep engine core (numba). One strategy variant = signal kernel -> target position per bar -> `_sim` -> daily returns + streaming
metrics. Semantics are documented in docs/CLAUDE.md "Sweep engine". Position x[k] is executed at the OPEN of bar k from the target the kernel
computed at the CLOSE of bar k-delay; the candle k-1 return (open[k-1] -> open[k], booked at bar k exactly like qb.backtest price="open") is earned
by the position executed at open[k-1]. Intrabar SL/TP/trailing act on that candle's high/low. Perpetual FUNDING (optional `fr` array, see `funding_array`) is paid
by the same position `xp` and booked in the same closing-leg return as gross. Optional PER-BAR SLIPPAGE (`slp`, fraction per bar) adds lev x slp[k] to the cost rate of bar k, the bar where
every execution / exit cost of this engine is booked (same convention as qb.backtest(slippage_bps=array)). Everything here is plain loops over float64 arrays."""
import math

import numpy as np

from .jit import HAVE, njit, prange

DAY = 86_400_000
VERSION = "1"  # bump when engine semantics change: it is part of the sweep id
METRICS = ("total_return", "cagr", "vol", "sharpe", "sortino", "max_dd", "calmar", "n_trades", "win_rate", "profit_factor", "avg_trade", "exposure", "turnover")
MAX_PARAMS = 8
_NOFR = np.zeros(1)  # "no funding" / "no per-bar slippage" marker for _sim (length != n)


def funding_array(ts_ms, f_ts_ms, f_rate, count=False):
    """Funding events -> rate per bar `fr` (float64, len n). Convention (docs/CLAUDE.md "Sweep engine"): event times are rounded to the second (real stamps carry ms
    jitter); an event belongs to the FIRST bar k with ts[k] >= e (searchsorted "left") and is paid by the position held at that instant = `xp` at bar k (held through candle k-1,
    before the execution at the open of k), so bar k books -xp x lev x fr[k] (longs pay a positive rate). Events at or before ts[0] (no position yet), after the last bar and
    from the last bar + one median step on (no bar to book them on) are ignored; count=True also returns how many."""
    ts, n = np.asarray(ts_ms, np.int64), len(ts_ms)
    fts, rate = np.rint(np.asarray(f_ts_ms, np.float64) / 1000.0) * 1000.0, np.asarray(f_rate, np.float64)
    ix = np.searchsorted(ts, fts, side="left")
    ok = (fts > ts[0]) & (fts < ts[-1] + np.median(np.diff(ts))) & (ix < n)
    fr = np.bincount(ix[ok], weights=rate[ok], minlength=n)
    return (fr, int((~ok).sum())) if count else fr


@njit
def _sign(x):
    return 1.0 if x > 0 else (-1.0 if x < 0 else 0.0)


@njit
def _stop(s, ep, ext, o, h, l, sl, tp, tr):
    """One candle (o, h, l) held by a trade entered at `ep` (side s) whose best price so far is `ext`. sl/tp/tr are fractions, 0 = off.
    Returns (hit, exit_price, new_ext). Order inside the candle is unknown, so it is worst-case: the trail is raised by this candle's own
    extreme first; a stop beats the take-profit; a gap open beyond the stop fills at the open (worse), a take-profit fills at its level."""
    if s > 0:
        lv = ep * (1.0 - sl) if sl > 0 else -np.inf
        lp = max(lv, ext * (1.0 - tr)) if tr > 0 else lv
        if o <= lp:
            return True, o, ext
        ext = max(ext, h)
        ln = max(lv, ext * (1.0 - tr)) if tr > 0 else lv
        if l <= ln:
            return True, ln, ext
        if tp > 0 and h >= ep * (1.0 + tp):
            return True, ep * (1.0 + tp), ext
    else:
        lv = ep * (1.0 + sl) if sl > 0 else np.inf
        lp = min(lv, ext * (1.0 + tr)) if tr > 0 else lv
        if o >= lp:
            return True, o, ext
        ext = min(ext, l)
        ln = min(lv, ext * (1.0 + tr)) if tr > 0 else lv
        if h >= ln:
            return True, ln, ext
        if tp > 0 and l <= ep * (1.0 - tp):
            return True, ep * (1.0 - tp), ext
    return False, o, ext


@njit
def _stopl(s, ep, ext, o, h, l, sl, tp, tr, lq):
    """_stop with a LIQUIDATION level lq (long: -inf = none). Returns (hit, exit_price, new_ext, liquidated). Same worst-case order: of the stop/trail
    level and lq the one closer to the entry on the adverse side wins (the stop at a tie), a gap open beyond it fills at the open, take-profit after both."""
    if s > 0:
        lv = ep * (1.0 - sl) if sl > 0 else -np.inf
        lp = max(lv, ext * (1.0 - tr)) if tr > 0 else lv
        if o <= max(lp, lq):
            return True, o, ext, lq > lp
        ext = max(ext, h)
        ln = max(lv, ext * (1.0 - tr)) if tr > 0 else lv
        if l <= max(ln, lq):
            return True, max(ln, lq), ext, lq > ln
        if tp > 0 and h >= ep * (1.0 + tp):
            return True, ep * (1.0 + tp), ext, False
    else:
        lv = ep * (1.0 + sl) if sl > 0 else np.inf
        lp = min(lv, ext * (1.0 + tr)) if tr > 0 else lv
        if o >= min(lp, lq):
            return True, o, ext, lq < lp
        ext = min(ext, l)
        ln = min(lv, ext * (1.0 + tr)) if tr > 0 else lv
        if h >= min(ln, lq):
            return True, min(ln, lq), ext, lq < ln
        if tp > 0 and l <= ep * (1.0 - tp):
            return True, ep * (1.0 - tp), ext, False
    return False, o, ext, False


@njit
def _summary(daily, fixed, ntr, nwin, gp, gl, tsum, expo, nbars, turn, m):
    """Daily returns (calendar grid, 0 on days without bars) -> the 13 METRICS, same conventions as qb.perf on the daily frame (365 d/yr, ddof=1)."""
    nd = len(daily)
    s, eq, peak, mdd = 0.0, 1.0, 1.0, 0.0
    for t in range(nd):
        s += daily[t]
        eq = eq + daily[t] if fixed else eq * (1.0 + daily[t])
        peak = max(peak, eq)
        mdd = min(mdd, eq / peak - 1.0) if peak > 0 else mdd
    mu = s / nd
    v, dn = 0.0, 0.0
    for t in range(nd):
        v += (daily[t] - mu) ** 2
        dn += min(daily[t], 0.0) ** 2
    sd = math.sqrt(v / (nd - 1)) if nd > 1 else np.nan
    dsd = math.sqrt(dn / nd)
    cagr = eq ** (365.25 / nd) - 1.0 if eq > 0 else np.nan
    m[0] = eq - 1.0
    m[1] = cagr
    m[2] = sd * math.sqrt(365.0)
    m[3] = mu / sd * math.sqrt(365.0) if sd > 1e-12 else np.nan
    m[4] = mu / dsd * math.sqrt(365.0) if dsd > 0 else np.nan
    m[5] = mdd
    m[6] = cagr / abs(mdd) if mdd < 0 else np.nan
    m[7] = ntr
    m[8] = nwin / ntr if ntr > 0 else np.nan
    m[9] = gp / gl if gl > 0 else (np.inf if gp > 0 else np.nan)
    m[10] = tsum / ntr if ntr > 0 else np.nan
    m[11] = expo / nbars
    m[12] = turn / (nd / 365.0)


@njit
def _sim(pos, o, h, l, ts, day0, delay, bps, lev, fixed, sl, tp, tr, mh, daily, m, full, rb, xb, trs, acc, fr, slp, liq=False, mmr=0.005, lfee=0.0):
    """Simulate ONE variant. `daily` (nd, zeros) receives the daily returns, `m` (13) the metrics. full=True also fills rb (bar returns),
    xb (position after execution), trs (one row per trade: entry bar, exit bar, side, entry px, exit px, fee, ret) and acc = [gross, costs, funding].
    `fr` = funding rate per bar (funding_array) or any array of length != n (e.g. zeros(1)) = no funding: that path runs the old arithmetic unchanged.
    `slp` = per-bar extra slippage as a FRACTION (bps / 1e4) of length n, or any array of length != n (zeros(1)) = none: the cost rate of bar k is lev x (bps + slp[k]) for every cost booked at k
    (entry, resize, flip, signal exit, and stop / liquidation exits, which fill inside candle k-1 but are booked at k); none runs the old arithmetic unchanged (adding 0.0 is exact).
    liq=True adds the isolated-margin LIQUIDATION (mmr = maintenance margin rate, lfee = liquidation fee as a fraction of the exposure); liq=False runs the old
    arithmetic. Optional outputs (full=True only, by shape): trs with >= 8 columns gets the exit reason in column 7 (0 signal/flip, 1 stop/tp/trail, 2 max_hold,
    3 liquidation, 4 end of data), acc with >= 4 entries gets the number of liquidations in acc[3]."""
    n = len(o)
    hasf, hass = len(fr) == n, len(slp) == n
    cost = lev * bps
    xp, ep, ext, tl, tf, dr, latch, turn, gp, gl, tsum = 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0
    held, ntr, nwin, expo, ent, nliq, lq = 0, 0, 0, 0, 0, 0, 0.0
    rsn = full and trs.shape[1] > 7
    day = ts[0] // DAY - day0
    for k in range(n):
        d = ts[k] // DAY - day0
        if d != day:
            daily[day] = dr
            dr, day = 0.0, d
        ck = cost + lev * slp[k] if hass else cost  # cost rate of the executions booked at bar k
        hit, px, xq, cs, gross, lqd, mhx = False, o[k], xp, 0.0, 0.0, False, False
        if k > 0 and xp != 0.0:  # candle k-1 was held by xp
            s = _sign(xp)
            if liq:
                hit, spx, ext, lqd = _stopl(s, ep, ext, o[k - 1], h[k - 1], l[k - 1], sl, tp, tr, lq)
            else:
                hit, spx, ext = _stop(s, ep, ext, o[k - 1], h[k - 1], l[k - 1], sl, tp, tr)
            px = spx if hit else o[k]
            gross = xp * lev * (px / o[k - 1] - 1.0)
            held += 1
            expo += 1
            if hit:
                cs, xq, latch = ck * abs(xp), 0.0, s
                if lqd:  # liquidated: closed like a stop + liquidation fee on the exposure
                    cs += lfee * lev * abs(xp)
                    nliq += 1
        if (not hit) and xq != 0.0 and mh > 0 and held >= mh:  # max_hold reached: leave at this open, latched like a stop
            latch, mhx = _sign(xq), True
        tg = pos[k - delay] if k >= delay else 0.0
        tg = 0.0 if tg != tg else min(1.0, max(-1.0, tg))
        if latch != 0.0:  # stopped-out latch: stay flat until the signal goes flat or flips
            if _sign(tg) == latch:
                tg = 0.0
            else:
                latch = 0.0
        sg, sq = _sign(tg), _sign(xq)
        start = sg != 0.0 and sg != sq
        c_old = cs + (ck * abs(tg - xq) if sg == sq else ck * abs(xq))
        c_new = ck * abs(tg) if start else 0.0
        fund = -xp * lev * fr[k] if hasf else 0.0  # funding of the events assigned to bar k, paid by the position held at that instant (xp)
        p_old, p_new = (gross + fund - c_old) if hasf else (gross - c_old), -c_new
        if liq and xp != 0.0:  # no insurance fund: a held candle (the liquidation candle, the gap leg before it) loses at most the whole equity
            p_old = max(p_old, -1.0)
        r = p_old + p_new if fixed else max((1.0 + p_old) * (1.0 + p_new) - 1.0, -1.0)
        if xp != 0.0:
            tl += p_old if fixed else math.log1p(max(p_old, -1.0 + 1e-12))
            tf += c_old
            if hit or sg != sq:  # trade closed
                tret = tl if fixed else math.expm1(tl)
                if full:
                    trs[ntr, 0], trs[ntr, 1], trs[ntr, 2], trs[ntr, 3], trs[ntr, 4], trs[ntr, 5], trs[ntr, 6] = ent, k - 1 if hit else k, _sign(xp), ep, px, tf, tret
                    if rsn:
                        trs[ntr, 7] = 3 if lqd else (1 if hit else (2 if mhx and latch != 0.0 else 0))
                ntr += 1
                nwin += 1 if tret > 0 else 0
                gp += max(tret, 0.0)
                gl += max(-tret, 0.0)
                tsum += tret
                tl, tf = 0.0, 0.0
        if start:
            tl, tf = (p_new if fixed else math.log1p(p_new)), c_new
            ep, ext, held, ent = o[k], o[k], 0, k
            if liq:  # isolated-margin liquidation level of this trade, from the entry exposure E = lev x |target|
                e = lev * abs(tg)
                lq = o[k] * (1.0 - 1.0 / e + mmr) if tg > 0 else o[k] * (1.0 + 1.0 / e - mmr)
                lq = -np.inf if lq <= 0.0 else lq  # long with E x (1 + mmr) <= 1: no liquidation level
        if tg == 0.0:
            held = 0
        turn += abs(xq - xp) + abs(tg - xq)
        dr = dr + r if fixed else (1.0 + dr) * (1.0 + r) - 1.0
        if full:
            rb[k], xb[k] = r, tg
            acc[0] += gross
            acc[1] += c_old + c_new
            acc[2] += fund
        xp = tg
    daily[day] = dr
    if xp != 0.0:  # an open trade is closed at the last open
        tret = tl if fixed else math.expm1(tl)
        if full:
            trs[ntr, 0], trs[ntr, 1], trs[ntr, 2], trs[ntr, 3], trs[ntr, 4], trs[ntr, 5], trs[ntr, 6] = ent, n - 1, _sign(xp), ep, o[n - 1], tf, tret
            if rsn:
                trs[ntr, 7] = 4
        ntr += 1
        nwin += 1 if tret > 0 else 0
        gp += max(tret, 0.0)
        gl += max(-tret, 0.0)
        tsum += tret
    _summary(daily, fixed, ntr, nwin, gp, gl, tsum, expo, n, turn, m)
    if full and len(acc) > 3:
        acc[3] = nliq
    return ntr


def _adapt(f, k):
    """Strategy kernel f(o,h,l,c,v,ts,p0..pk-1) -> call(o,h,l,c,v,ts,p) taking the params as one float64 row (numba cannot splat an array)."""
    if k > MAX_PARAMS:
        raise ValueError(f"a kernel takes at most {MAX_PARAMS} parameters (got {k})")
    return (njit(lambda o, h, l, c, v, t, p: f(o, h, l, c, v, t)),
            njit(lambda o, h, l, c, v, t, p: f(o, h, l, c, v, t, p[0])),
            njit(lambda o, h, l, c, v, t, p: f(o, h, l, c, v, t, p[0], p[1])),
            njit(lambda o, h, l, c, v, t, p: f(o, h, l, c, v, t, p[0], p[1], p[2])),
            njit(lambda o, h, l, c, v, t, p: f(o, h, l, c, v, t, p[0], p[1], p[2], p[3])),
            njit(lambda o, h, l, c, v, t, p: f(o, h, l, c, v, t, p[0], p[1], p[2], p[3], p[4])),
            njit(lambda o, h, l, c, v, t, p: f(o, h, l, c, v, t, p[0], p[1], p[2], p[3], p[4], p[5])),
            njit(lambda o, h, l, c, v, t, p: f(o, h, l, c, v, t, p[0], p[1], p[2], p[3], p[4], p[5], p[6])),
            njit(lambda o, h, l, c, v, t, p: f(o, h, l, c, v, t, p[0], p[1], p[2], p[3], p[4], p[5], p[6], p[7])))[k]


def make_chunk(f, k):
    """Compile (first run: slow, then cached) the parallel chunk runner for kernel f with k parameters:
    run(o,h,l,c,v,ts, day0, nd, P(nv,k), R(nv,4: sl,tp,trail,max_hold), delay, bps, lev, fixed, store, metrics(nv,13), daily(nv,nd|1) f32 [, fr(n) funding rates per bar]
    [, liq=False, mmr=0.005, liq_fee_bps=0.0, slip=None]); the trailing `fr` (funding_array) is optional: left out = no funding; liq=True = liquidation model (see _sim);
    slip = per-bar slippage as a FRACTION per bar (bps / 1e4 like `bps` here; float64, len n) or None = none (old arithmetic)."""
    call = _adapt(f, k)

    @njit(parallel=True)
    def _run(o, h, l, c, v, ts, day0, nd, P, R, delay, bps, lev, fixed, store, metrics, daily, fr, slp, liq, mmr, lfee):
        e1, e2, e3, e4 = np.empty(1), np.empty(1), np.empty((1, 7)), np.empty(3)
        for i in prange(P.shape[0]):
            pos = call(o, h, l, c, v, ts, P[i])
            dd = np.zeros(nd)
            _sim(pos, o, h, l, ts, day0, delay, bps, lev, fixed, R[i, 0], R[i, 1], R[i, 2], R[i, 3], dd, metrics[i], False, e1, e2, e3, e4, fr, slp, liq, mmr, lfee)
            if store:
                for t in range(nd):
                    daily[i, t] = dd[t]

    def run(*a, liq=False, mmr=0.005, liq_fee_bps=0.0, slip=None):  # 17 positional args (no funding) or 18 (+ fr); plain Python so the old call signature keeps working
        if slip is not None and len(slip) != len(a[0]):
            raise ValueError(f"slip has {len(slip)} entries but the data has {len(a[0])} bars")
        return _run(*(a if len(a) == 18 else a + (_NOFR,)), _NOFR if slip is None else np.ascontiguousarray(slip, dtype=np.float64), bool(liq), float(mmr), liq_fee_bps / 1e4)
    return run


def arrays(df):
    """polars klines frame -> contiguous (o, h, l, c, v, ts[int64 ms]) float64 arrays, validated."""
    if df.height < 4 or not {"ts", "open", "high", "low", "close"} <= set(df.columns):
        raise ValueError("data needs >= 4 rows and columns ts, open, high, low, close (+ volume)")
    ts = df["ts"].dt.epoch("ms").to_numpy().astype(np.int64)
    a = [np.ascontiguousarray(df[c].to_numpy(), dtype=np.float64) for c in ("open", "high", "low", "close")] + [np.ascontiguousarray(df["volume"].to_numpy() if "volume" in df.columns else np.zeros(df.height), dtype=np.float64)]
    if (np.diff(ts) <= 0).any() or not all(np.isfinite(x).all() for x in a) or (a[0] <= 0).any() or (a[2] <= 0).any() or (a[1] < a[2]).any():
        raise ValueError("data must be sorted by unique ts with finite positive prices and high >= low (qb.load(fill=...) / drop bad rows first)")
    return (*a, ts)


def simulate(f, k, arr, params, risk=(0, 0, 0, 0), delay=1, bps=5.0, lev=1.0, fixed=False, fr=None, liq=False, mmr=0.005, liq_fee_bps=0.0, slip=None):
    """ONE variant, full output (replay): returns dict pos, x (position after execution), ret (bar returns), trades (n,7), daily, metrics, gross, costs,
    funding (sum of the per-bar funding contributions, 0.0 without `fr`), nliq (number of liquidations), reasons (int64 per trade: 0 signal/flip,
    1 stop/tp/trail, 2 max_hold, 3 liquidation, 4 end of data). fr = funding_array(...) of these bars or None. liq=True = liquidation model (mmr, liq_fee_bps).
    slip = per-bar extra slippage in BPS (like `bps`; len(bars), finite, >= 0) or None: bar k is charged (bps + slip[k]) x lev on the position change executed there (see _sim)."""
    o, h, l, c, v, ts = arr
    if fr is None:
        fr = _NOFR
    elif len(fr) != len(o):
        raise ValueError(f"fr has {len(fr)} entries but the data has {len(o)} bars (engine.funding_array(ts, f_ts, f_rate))")
    fr = np.ascontiguousarray(fr, dtype=np.float64)
    if slip is None:
        slp = _NOFR
    elif len(slip) != len(o):
        raise ValueError(f"slip has {len(slip)} entries but the data has {len(o)} bars (one per-bar slippage value in bps per bar)")
    else:
        slp = np.ascontiguousarray(np.asarray(slip, dtype=np.float64) / 1e4)
    pos = np.asarray(f(o, h, l, c, v, ts, *params), dtype=np.float64)
    day0, n = ts[0] // DAY, len(o)
    nd = int(ts[-1] // DAY - day0 + 1)
    daily, m, rb, xb, trs, acc = np.zeros(nd), np.zeros(len(METRICS)), np.zeros(n), np.zeros(n), np.zeros((n + 1, 8)), np.zeros(4)
    nt = _sim(pos, o, h, l, ts, day0, int(delay), bps / 1e4, float(lev), bool(fixed), *map(float, risk), daily, m, True, rb, xb, trs, acc, fr, slp, bool(liq), float(mmr), liq_fee_bps / 1e4)
    return {"pos": pos, "x": xb, "ret": rb, "trades": np.ascontiguousarray(trs[:nt, :7]), "daily": daily, "metrics": dict(zip(METRICS, map(float, m))), "gross": float(acc[0]),
            "costs": float(acc[1]), "funding": float(acc[2]), "nliq": int(acc[3]), "reasons": trs[:nt, 7].astype(np.int64)}

"""qb.verify: multiple-testing safe edge verification (Phase 6b). `qb.verify(sweep_or_backtest, ...)` -> VerifyResult with an honest
PASS | WARN | FAIL verdict. Inputs are a variants x days matrix of DAILY returns R (rows = stored variants), the variants table (params +
metrics of ALL trials) and, when available, a replay function (re-simulate one variant with other costs / delay). Statistics are
per-period (daily, 365 per year) unless a name says annualised. Heavy loops (random-entry kernel) are numba-conservative (qb/jit.py shim).
Everything is deterministic for a given seed. See docs/CLAUDE.md "Edge verification" for what each test answers and its limitations."""
import math
from dataclasses import dataclass, field
from itertools import combinations, product
from statistics import NormalDist

import numpy as np

from . import engine
from .jit import njit, prange
from .nb import sma as _nbsma
from .result import Result, view
from .stats import Test, _idx, bh_fdr, t_cdf

_N, EULER, PPY = NormalDist(), 0.5772156649015329, 365
TESTS = ("dsr", "pbo", "random", "mc", "robust", "wfa", "fdr", "spa", "cpcv", "regime", "clusters")
THRESHOLDS = {  # (pass, warn): higher-is-better unless listed in LOWER; documented in docs/CLAUDE.md
    "dsr": (0.95, 0.80), "psr": (0.95, 0.80), "pbo": (0.25, 0.50), "p_timing": (0.05, 0.10), "p_coin": (0.05, 0.10), "p_signflip": (0.05, 0.10),
    "q_fdr": (0.10, 0.25), "plateau": (0.5, 0.25), "cost_x2_sharpe": (0.0, -0.25), "delay2_sharpe": (0.0, -0.25), "years_positive": (0.6, 0.5),
    "wfa_sharpe": (0.5, 0.0), "n_trades": (100, 30), "p_spa": (0.05, 0.10), "p_oos_loss": (0.10, 0.25), "liquidations": (0, 2)}
LOWER = {"pbo", "p_oos_loss", "p_timing", "p_coin", "p_signflip", "q_fdr", "p_spa", "liquidations"}
CORE = {"dsr", "p_oos_loss", "wfa_sharpe"}  # a FAIL here = FAIL verdict (sweeps); single backtests use psr + p_timing and are capped at WARN
# PBO is rank based: with a real edge shared by many near-equal variants (a plateau) the IS-best is often below the OOS median (PBO ~ 0.5+)
# while still profitable OOS. So a high PBO is a FAIL only when the IS-best also tends to LOSE out of sample (p_oos_loss), else a WARN.


def _sr(R, axis=-1):
    """Per-period Sharpe mean/std(ddof=1) along axis (NaN when std == 0)."""
    R = np.asarray(R, float)
    m, s = R.mean(axis), R.std(axis, ddof=1)
    with np.errstate(all="ignore"):
        return np.where(s > 1e-15, m / np.where(s > 0, s, 1), np.nan)


def _moments(r):
    r = np.asarray(r, float)
    r = r[np.isfinite(r)]
    d = r - r.mean()
    m2 = (d * d).mean()
    return float(_sr(r)), (float((d ** 3).mean() / m2 ** 1.5) if m2 > 0 else 0.0), (float((d ** 4).mean() / m2 ** 2) if m2 > 0 else 3.0), len(r)


# ---------------- Sharpe-based tests ----------------
def psr(r=None, sr_bench=0.0, *, sr=None, n=None, skew=0.0, kurt=3.0, ppy=PPY) -> Test:
    """Probabilistic Sharpe Ratio PSR(SR*) = Phi((SR - SR*) sqrt(n-1) / sqrt(1 - g3 SR + (g4-1)/4 SR^2)); SR per period, g4 = raw kurtosis
    (Bailey & Lopez de Prado 2012 "The Sharpe ratio efficient frontier"). r = per-period returns, or pass sr/n/skew/kurt. sr_bench is ANNUALISED."""
    if r is not None:
        sr, skew, kurt, n = _moments(r)
    b = sr_bench / math.sqrt(ppy)
    den = 1 - skew * sr + (kurt - 1) / 4 * sr * sr
    z = (sr - b) * math.sqrt(n - 1) / math.sqrt(den) if n > 1 and den > 0 and np.isfinite(sr) else np.nan
    return Test(test="psr", psr=float(_N.cdf(z)) if np.isfinite(z) else np.nan, z=float(z), sharpe=float(sr * math.sqrt(ppy)), sr_bench=float(sr_bench), skew=float(skew), kurt=float(kurt), n=int(n))


def expected_max_sharpe(n_trials, var_sr) -> float:
    """E[max of N trial Sharpes | true SR = 0] ~ sqrt(V) ((1-g) Phi^-1(1-1/N) + g Phi^-1(1-1/(N e))), g = Euler-Mascheroni
    (Bailey & Lopez de Prado 2014 "The Deflated Sharpe Ratio", eq. 2). Units of var_sr (per period)."""
    if n_trials <= 1 or not var_sr > 0:
        return 0.0
    return float(math.sqrt(var_sr) * ((1 - EULER) * _N.inv_cdf(1 - 1 / n_trials) + EULER * _N.inv_cdf(1 - 1 / (n_trials * math.e))))


def dsr(r, n_trials, var_sr=None, sr_trials=None, ppy=PPY) -> Test:
    """Deflated Sharpe Ratio = PSR(SR0) with SR0 = expected_max_sharpe(N, V[SR_trials]) (Bailey & Lopez de Prado 2014). var_sr per period,
    or sr_trials = per-period Sharpes of the trials. DSR < 0.95: the best Sharpe is explainable by the number of trials."""
    if var_sr is None:
        s = np.asarray(sr_trials, float)
        var_sr = float(np.var(s[np.isfinite(s)], ddof=1)) if np.isfinite(s).sum() > 1 else 0.0
    sr0 = expected_max_sharpe(n_trials, var_sr)
    p = psr(r, sr0 * math.sqrt(ppy), ppy=ppy)
    return Test(test="dsr", dsr=p.psr, sharpe=p.sharpe, sr0_ann=sr0 * math.sqrt(ppy), n_trials=int(n_trials), var_sr=float(var_sr), z=p.z, skew=p.skew, kurt=p.kurt, n=p.n)


def min_trl(r=None, sr_bench=0.0, conf=0.95, *, sr=None, skew=0.0, kurt=3.0, ppy=PPY) -> float:
    """Minimum Track Record Length (periods) = 1 + (1 - g3 SR + (g4-1)/4 SR^2) (z_conf / (SR - SR*))^2 (Bailey & Lopez de Prado 2012); inf if SR <= SR*."""
    if r is not None:
        sr, skew, kurt, _ = _moments(r)
    d = sr - sr_bench / math.sqrt(ppy)
    return float(1 + (1 - skew * sr + (kurt - 1) / 4 * sr * sr) * (_N.inv_cdf(conf) / d) ** 2) if d > 0 else math.inf


# ---------------- PBO (CSCV) ----------------
def _subset(R, max_variants, keep, seed):
    """Memory bound: rows `keep` (always) + top half by Sharpe + random rest, at most max_variants rows. Returns row indices."""
    nv = R.shape[0]
    if nv <= max_variants:
        return np.arange(nv)
    s = np.nan_to_num(_sr(R), nan=-np.inf)
    top = np.argsort(-s)[: max_variants // 2]
    rest = np.setdiff1d(np.arange(nv), top)
    pick = np.random.default_rng(seed).choice(rest, max_variants - len(top), replace=False)
    return np.unique(np.r_[top, pick, np.asarray(keep, np.int64)]).astype(np.int64)


def pbo(R, S=16, n_comb=1000, max_variants=2000, seed=0) -> Test:
    """Probability of Backtest Overfitting by CSCV (Bailey, Borwein, Lopez de Prado & Zhu 2015): split T days into S blocks; for each split of
    S/2 IS blocks: n* = argmax IS Sharpe, w = OOS rank of n* / (N+1), logit = ln(w/(1-w)); PBO = share of logit <= 0. R = variants x days.
    All C(S, S/2) splits when <= n_comb, else n_comb random ones. Also: degradation slope (OOS on IS Sharpe of n*) and P(OOS Sharpe < 0)."""
    R = np.asarray(R, float)
    rows = _subset(R, max_variants, [], seed)
    R = R[rows]
    nv, nd = R.shape
    if nv < 2 or S % 2 or nd < 2 * S:
        raise ValueError(f"pbo needs >= 2 variants, an even S and >= 2*S days (got {nv} variants, S={S}, {nd} days)")
    blocks = np.array_split(np.arange(nd), S)
    B1 = np.stack([R[:, b].sum(1) for b in blocks], 1)
    B2 = np.stack([(R[:, b] ** 2).sum(1) for b in blocks], 1)
    cnt = np.array([len(b) for b in blocks], float)
    total = math.comb(S, S // 2)
    rng = np.random.default_rng(seed)
    if total <= n_comb:
        M = np.array([[i in c for i in range(S)] for c in combinations(range(S), S // 2)], float)
    else:
        M = np.unique(np.array([np.isin(np.arange(S), rng.choice(S, S // 2, replace=False)) for _ in range(n_comb * 2)], float), axis=0)
        M = M[rng.permutation(len(M))[:n_comb]]

    def sr(mask):  # (nv, n_comb) Sharpe of the concatenated blocks
        n, s1, s2 = mask @ cnt, B1 @ mask.T, B2 @ mask.T
        v = (s2 - s1 * s1 / n) / (n - 1)
        with np.errstate(all="ignore"):
            return np.where(v > 1e-30, s1 / n / np.sqrt(np.maximum(v, 1e-300)), np.nan)
    IS, OOS = np.nan_to_num(sr(M), nan=-np.inf), np.nan_to_num(sr(1 - M), nan=-np.inf)
    best = IS.argmax(0)
    j = np.arange(M.shape[0])
    ob = OOS[best, j]
    rank = (OOS < ob).sum(0) + ((OOS == ob).sum(0) + 1) / 2  # average rank of n* among N (1 = worst)
    w = rank / (nv + 1)
    lg = np.log(w / (1 - w))
    isb, oos = IS[best, j], np.where(np.isfinite(ob), ob, np.nan)
    ok = np.isfinite(isb) & np.isfinite(oos)
    slope = float(np.polyfit(isb[ok], oos[ok], 1)[0]) if ok.sum() > 2 and np.ptp(isb[ok]) > 0 else np.nan
    return Test(test="pbo", pbo=float((lg <= 0).mean()), logit_median=float(np.median(lg)), degradation_slope=slope, p_oos_loss=float((oos[ok] < 0).mean()) if ok.any() else np.nan,
                n_splits=int(M.shape[0]), n_variants=int(nv), S=S, logits=lg, is_sr=isb * math.sqrt(PPY), oos_sr=oos * math.sqrt(PPY))


# ---------------- random-entry / permutation tests ----------------
@njit
def _stat(x, g, bps, ppy):
    """Net bar returns r_k = x[k-1] g[k] - bps |x[k] - x[k-1]| -> (annualised Sharpe, total log return)."""
    n, s1, s2, lt, xp = len(x), 0.0, 0.0, 0.0, 0.0
    for k in range(n):
        r = xp * g[k] - bps * abs(x[k] - xp)
        s1 += r
        s2 += r * r
        lt += math.log(max(1.0 + r, 1e-12))
        xp = x[k]
    v = (s2 - s1 * s1 / n) / (n - 1)
    return (s1 / n / math.sqrt(v) * math.sqrt(ppy) if v > 1e-30 else 0.0), lt


@njit(parallel=True)
def _rand_kernel(g, starts, lens, signs, bps, ppy, out):
    """out[s] = (_stat of the position made of trades (starts[s, j], lens[s, j], signs[s, j]))."""
    S, K = starts.shape
    n = len(g)
    for s in prange(S):
        x = np.zeros(n)
        for j in range(K):
            st = starts[s, j]
            for k in range(st, min(st + lens[s, j], n)):
                x[k] = signs[s, j]
        sr, lt = _stat(x, g, bps, ppy)
        out[s, 0] = sr
        out[s, 1] = lt


def trades_of(x):
    """Executed position (bars) -> (starts, lengths, signed sizes) of same-sign runs (size = mean |x| of the run)."""
    x = np.asarray(x, float)
    sg = np.sign(x)
    ch = np.flatnonzero(np.r_[True, sg[1:] != sg[:-1]])
    ln = np.diff(np.r_[ch, len(x)])
    keep = sg[ch] != 0
    st, ln = ch[keep], ln[keep]
    sz = np.array([x[a:a + b].mean() for a, b in zip(st, ln)])
    return st.astype(np.int64), ln.astype(np.int64), sz


def _pval(null, obs):
    return float((1 + (null >= obs).sum()) / (1 + len(null)))


def random_tests(g, x, bps=0.0, n=5000, seed=0, ppy=8760, batch=512, progress=None) -> dict:
    """(a) timing shuffle: the strategy's trades (lengths, sides, count kept) at uniformly random non-overlapping times; (b) coin-flip: same
    timing, direction +-1 with p=0.5. Metric = annualised Sharpe of net bar returns (same accounting for strategy and null). One-sided
    p = (1 + #null >= obs) / (1 + n). g[k] = bar return earned by x[k-1]; bps = cost fraction per unit of position change."""
    g, x = np.ascontiguousarray(g, float), np.asarray(x, float)
    st, ln, sz = trades_of(x)
    K, nbar = len(st), len(g)
    if K == 0:
        return {}
    xr = np.zeros(nbar)
    for a, b, s in zip(st, ln, sz):
        xr[a:a + b] = s
    obs = _stat(xr, g, bps, float(ppy))[0]
    rng, F = np.random.default_rng(seed), max(nbar - int(ln.sum()) - 1, 0)
    res = {"timing": np.empty((n, 2)), "coin": np.empty((n, 2))}
    for i in range(0, n, batch):
        b = min(batch, n - i)
        perm = np.argsort(rng.random((b, K)), 1)
        L = ln[perm]
        starts = np.sort(rng.integers(0, F + 1, (b, K)), 1) + np.cumsum(L, 1) - L
        _rand_kernel(g, np.ascontiguousarray(starts, np.int64), np.ascontiguousarray(L, np.int64), np.ascontiguousarray(sz[perm]), bps, float(ppy), res["timing"][i:i + b])
        flip = np.where(rng.random((b, K)) < 0.5, -1.0, 1.0) * np.abs(sz)
        _rand_kernel(g, np.ascontiguousarray(np.tile(st, (b, 1))), np.ascontiguousarray(np.tile(ln, (b, 1))), np.ascontiguousarray(flip), bps, float(ppy), res["coin"][i:i + b])
        if progress:
            progress(i + b, n)
    return {k: Test(test=f"random_{k}", stat=float(obs), p=_pval(v[:, 0], obs), pct=float((v[:, 0] < obs).mean()), null_mean=float(v[:, 0].mean()), n=n, n_trades=K, null=v[:, 0])
            for k, v in res.items()}


def sign_flip(daily, n=5000, seed=0, ppy=PPY) -> Test:
    """Sign-flip permutation of daily returns (H0: symmetric around 0, mean 0): null Sharpe of r * eps, eps = +-1; one-sided p."""
    d = np.asarray(daily, float)
    rng, obs = np.random.default_rng(seed), float(_sr(d) * math.sqrt(ppy))
    null = np.concatenate([_sr(d * np.where(rng.random((min(500, n - i), len(d))) < 0.5, -1.0, 1.0)) for i in range(0, n, 500)]) * math.sqrt(ppy)
    null = np.nan_to_num(null)
    return Test(test="sign_flip", stat=obs, p=_pval(null, obs), pct=float((null < obs).mean()), n=n, null=null)


# ---------------- Monte Carlo ----------------
def _mdd(eq):
    return float((eq / np.maximum.accumulate(eq) - 1).min())


def monte_carlo(daily, trade_rets=None, n=5000, block=None, seed=0, conf=0.95, ppy=PPY, keep_paths=2000) -> Test:
    """Stationary block bootstrap of daily returns (Politis & Romano 1994; mean block = `block`, default round(T^(1/3))): final-equity and
    max-drawdown distributions, percentile cone 5/25/50/75/95, Sharpe CI. trade_rets: trade-order shuffle (max-DD distribution, final is
    order-invariant) + iid trade bootstrap (final equity)."""
    d = np.asarray(daily, float)
    T, rng = len(d), np.random.default_rng(seed)
    block = block or max(1, round(T ** (1 / 3)))
    fin, mdd, srs = np.empty(n), np.empty(n), np.empty(n)
    paths = np.empty((min(n, keep_paths), T), np.float32)
    for i in range(n):
        r = d[_idx(rng, T, block)]
        eq = np.cumprod(1 + r)
        fin[i], mdd[i], srs[i] = eq[-1], _mdd(np.r_[1.0, eq]), _sr(r) * math.sqrt(ppy)
        if i < len(paths):
            paths[i] = eq
    a = (1 - conf) / 2
    out = Test(test="monte_carlo", final_p5=float(np.quantile(fin, 0.05)), final_p50=float(np.median(fin)), final_p95=float(np.quantile(fin, 0.95)), p_loss=float((fin < 1).mean()),
               mdd_p50=float(np.median(mdd)), mdd_p5=float(np.quantile(mdd, 0.05)), sharpe=float(_sr(d) * math.sqrt(ppy)), sharpe_lo=float(np.nanquantile(srs, a)), sharpe_hi=float(np.nanquantile(srs, 1 - a)),
               n=n, block=int(block), cone=np.quantile(paths, [0.05, 0.25, 0.5, 0.75, 0.95], axis=0), finals=fin, mdds=mdd, actual=np.cumprod(1 + d))
    if trade_rets is not None and len(trade_rets) > 1:
        t = np.asarray(trade_rets, float)
        out.update(trade_mdds=np.array([_mdd(np.r_[1.0, np.cumprod(1 + rng.permutation(t))]) for _ in range(n)]),
                   trade_finals=np.prod(1 + t[rng.integers(0, len(t), (n, len(t)))], 1), trade_mdd_actual=_mdd(np.r_[1.0, np.cumprod(1 + t)]))
    return out


# ---------------- robustness ----------------
def neighbourhood(params, metric, target, k=1, knn=None) -> Test:
    """Parameter-neighbourhood stability of `target` (row index): grid = variants whose every param is within +-k steps of the sorted unique values
    (not the target itself); otherwise (or knn=K) the K nearest in rank-normalised param space. plateau = mean(neighbours) / target metric
    (1 = plateau, <= 0 = isolated spike)."""
    P = np.asarray(params, float).reshape(len(metric), -1)
    m = np.asarray(metric, float)
    ix = np.stack([np.searchsorted(np.unique(c), c) for c in P.T], 1)
    nb = (np.abs(ix - ix[target]) <= k).all(1) & (ix != ix[target]).any(1)
    method = "grid"
    if knn or nb.sum() < 2:
        z = np.stack([np.argsort(np.argsort(c)) / max(len(c) - 1, 1) for c in P.T], 1)
        dist = ((z - z[target]) ** 2).sum(1)
        dist[target] = np.inf
        nb, method = np.isin(np.arange(len(m)), np.argsort(dist)[: knn or max(4, 2 * P.shape[1])]), "knn"
    v, t = m[nb], m[target]
    v = v[np.isfinite(v)]
    score = float(np.clip(v.mean() / t, -1, 1)) if len(v) and t > 0 else 0.0
    return Test(test="neighbourhood", plateau=score, mean=float(v.mean()) if len(v) else np.nan, min=float(v.min()) if len(v) else np.nan, std=float(v.std()) if len(v) > 1 else np.nan,
                share_positive=float((v > 0).mean()) if len(v) else np.nan, n=int(len(v)), target=float(t), method=method, values=v)


def subperiods(daily, dates, ppy=PPY) -> Test:
    """Calendar-year consistency: per year Sharpe and compounded return; share of positive years, worst year."""
    import polars as pl
    yr = np.asarray(dates).astype("datetime64[Y]").astype(int) + 1970
    d = np.asarray(daily, float)
    t = pl.DataFrame({"year": yr, "r": d}).group_by("year", maintain_order=True).agg(ret=(pl.col("r") + 1).product() - 1, sharpe=pl.col("r").mean() / pl.col("r").std() * math.sqrt(ppy), days=pl.len())
    return Test(test="subperiods", years_positive=float((t["ret"] > 0).mean()), worst_year=float(t["ret"].min()), n_years=t.height, table=t)


# ---------------- walk-forward, purged k-fold ----------------
def walk_forward(R, is_days=None, oos_days=None, anchored=False, ids=None, ppy=PPY) -> Test:
    """Walk-forward selection from the returns matrix (no re-run): per window pick the best IS Sharpe variant, append its OOS days. Reports
    stitched OOS Sharpe + one-sided t p, per-window table and the OOS percentile rank of the IS-best (0.5 = no skill in selection)."""
    import polars as pl
    R = np.asarray(R, float)
    nv, nd = R.shape
    oos = oos_days or max(20, nd // 10)
    isd = is_days or max(2 * oos, nd // 4)
    if isd + oos > nd:
        raise ValueError(f"walk_forward needs is_days + oos_days <= {nd} days")
    ids = np.arange(nv) if ids is None else np.asarray(ids)
    rows, out = [], []
    for s in range(0, nd - isd - oos + 1, oos):
        a, b = (0 if anchored else s), s + isd
        e = min(b + oos, nd) if s + isd + 2 * oos <= nd else nd  # the last window absorbs the tail
        sis, so = np.nan_to_num(_sr(R[:, a:b]), nan=-np.inf), np.nan_to_num(_sr(R[:, b:e]), nan=-np.inf)
        w = int(sis.argmax())
        out.append(R[w, b:e])
        rows.append((a, b, e, int(ids[w]), float(sis[w] * math.sqrt(ppy)), float(so[w] * math.sqrt(ppy)), float((so < so[w]).mean())))
        if e == nd:
            break
    st = np.concatenate(out)
    tbl = pl.DataFrame(rows, schema=["is_start", "oos_start", "oos_end", "variant", "is_sharpe", "oos_sharpe", "oos_rank_pct"], orient="row")
    sr = _sr(st)
    tstat = sr * math.sqrt(len(st)) if np.isfinite(sr) else np.nan
    return Test(test="walk_forward", oos_sharpe=float(sr * math.sqrt(ppy)), p=float(1 - t_cdf(tstat, len(st) - 1)) if np.isfinite(tstat) else np.nan,
                rank_pct=float(tbl["oos_rank_pct"].mean()), n_windows=tbl.height, oos_days=len(st), is_days=isd, start=int(rows[0][1]), table=tbl, stitched=st)


def purged_kfold(R, k=6, embargo=5, ppy=PPY) -> Test:
    """Purged k-fold selection (Lopez de Prado 2018 ch. 7): for each contiguous test fold pick the best Sharpe on the other folds minus an
    `embargo`-day gap on both sides, take its test-fold returns; stitched Sharpe over all folds."""
    R = np.asarray(R, float)
    nd, out = R.shape[1], []
    for f in np.array_split(np.arange(nd), k):
        tr = np.ones(nd, bool)
        tr[max(f[0] - embargo, 0): f[-1] + 1 + embargo] = False
        out.append(R[int(np.nan_to_num(_sr(R[:, tr]), nan=-np.inf).argmax()), f])
    st = np.concatenate(out)
    return Test(test="purged_kfold", oos_sharpe=float(_sr(st) * math.sqrt(ppy)), k=k, embargo=embargo)


# ---------------- multiple testing (Tier 1 FDR, Tier 2 SPA / clusters / regimes) ----------------
def fdr(sharpe_ann, n_days, target=None, alpha=0.10, ppy=PPY) -> Test:
    """t-test of mean daily return per variant from its Sharpe: t = SR_ann/sqrt(ppy) sqrt(n); one-sided p (t dist, normal for n > 300);
    Benjamini-Hochberg q across ALL trials (qb.stats.bh_fdr). survivors = #q <= alpha."""
    s = np.asarray(sharpe_ann, float)
    t = s / math.sqrt(ppy) * math.sqrt(n_days)
    with np.errstate(invalid="ignore"):
        p = 0.5 * np.vectorize(math.erfc)(np.nan_to_num(t) / math.sqrt(2)) if n_days > 300 else np.array([1 - t_cdf(v, n_days - 1) for v in np.nan_to_num(t)])
    p = np.where(np.isfinite(t), p, np.nan)
    q = bh_fdr(p)
    return Test(test="fdr", survivors=int((q <= alpha).sum()), n=int(np.isfinite(p).sum()), alpha=alpha, q_target=float(q[target]) if target is not None else np.nan,
                p_target=float(p[target]) if target is not None else np.nan, min_q=float(np.nanmin(q)) if np.isfinite(q).any() else np.nan, p=p, q=q)


def _boot_means(R, n, block, seed):
    """(nv, n) bootstrap means of every row under the SAME stationary-bootstrap index draws (counts matrix: R @ C.T / T)."""
    T = R.shape[1]
    rng = np.random.default_rng(seed)
    C = np.stack([np.bincount(_idx(rng, T, block), minlength=T) for _ in range(n)]).astype(float)
    return R @ C.T / T


def spa(R, bench=None, n=1000, block=None, seed=0, max_variants=2000) -> Test:
    """White (2000) Reality Check and Hansen (2005) SPA (consistent, studentised) p-values for H0: no variant beats the benchmark
    (bench = 0 or a daily return series, e.g. buy & hold), stationary bootstrap. Over the stored rows (top + random subsample)."""
    R = np.asarray(R, float)
    R = R[_subset(R, max_variants, [], seed)]
    D = R - (0.0 if bench is None else np.asarray(bench, float)[None, :])
    T = D.shape[1]
    block = block or max(1, round(T ** (1 / 3)))
    m = D.mean(1)
    Bm = _boot_means(D, n, block, seed)
    om = np.maximum(np.sqrt(T) * Bm.std(1), 1e-12)
    rc = float(np.mean((np.sqrt(T) * (Bm - m[:, None])).max(0) >= np.sqrt(T) * m.max()))
    mu = np.where(np.sqrt(T) * m / om >= -math.sqrt(2 * math.log(math.log(T))), m, 0.0)
    t_obs = max(float((np.sqrt(T) * m / om).max()), 0.0)
    t_b = np.maximum((np.sqrt(T) * (Bm - mu[:, None]) / om[:, None]).max(0), 0)
    return Test(test="spa", p_spa=float((t_b >= t_obs).mean()), p_rc=rc, n_variants=int(R.shape[0]), n_boot=n, block=int(block))


def clusters(R, max_rows=500, threshold=0.9) -> Test:
    """How many independent bets: effective number N_eff = (sum l)^2 / sum l^2 of the correlation eigenvalues of the top `max_rows` variants,
    and greedy clusters at |rho| >= threshold."""
    R = np.asarray(R, float)
    R = R[np.argsort(-np.nan_to_num(_sr(R), nan=-np.inf))[:max_rows]]
    R = R[R.std(1) > 0]
    if len(R) < 2:
        return Test(test="clusters", n_eff=float(len(R)), n_clusters=len(R), n=len(R))
    C = np.corrcoef(R)
    lam = np.clip(np.linalg.eigvalsh(C), 0, None)
    left, k = set(range(len(R))), 0
    while left:
        i = min(left)
        left -= {j for j in left if abs(C[i, j]) >= threshold}
        k += 1
    return Test(test="clusters", n_eff=float(lam.sum() ** 2 / (lam ** 2).sum()), n_clusters=k, n=len(R), threshold=threshold)


def regimes(daily, market, window=30, ppy=PPY) -> Test:
    """Regime consistency: Sharpe of the strategy's daily returns in high/low trailing-volatility and trend/range regimes of the market
    (trailing `window` days, PAST only; split at the full-sample median, a descriptive split)."""
    import polars as pl
    d, m = np.asarray(daily, float), np.asarray(market, float)
    vol = pl.Series(m).rolling_std(window).shift(1).to_numpy()
    tr = np.abs(pl.Series(m).rolling_sum(window).shift(1).to_numpy())
    rows = []
    for name, x in (("volatility", vol), ("trend", tr)):
        ok = np.isfinite(x)
        md = np.median(x[ok]) if ok.any() else np.nan
        for lab, mk in (("high" if name == "volatility" else "trend", ok & (x > md)), ("low" if name == "volatility" else "range", ok & (x <= md))):
            rows.append((name, lab, int(mk.sum()), float(_sr(d[mk]) * math.sqrt(ppy)) if mk.sum() > 2 else np.nan))
    t = pl.DataFrame(rows, schema=["split", "regime", "days", "sharpe"], orient="row")
    return Test(test="regimes", all_positive=bool((t["sharpe"].fill_nan(-1) > 0).all()), worst=float(t["sharpe"].min()), table=t)


# ---------------- inputs ----------------
@dataclass
class Pack:
    """What verify needs. R: stored rows x days daily returns; rows: index of each R row in `table`; table: polars frame of ALL trials
    (param columns + metrics, `sharpe` annualised); dates: datetime64[D] per day; replay(i, mult=1.0, delay=None) -> engine.simulate dict."""
    R: np.ndarray
    rows: np.ndarray
    table: object
    params: list
    dates: np.ndarray
    replay: object = None
    market: np.ndarray = None
    bars: object = None  # (g, x, bps, ppy) of a single backtest
    meta: dict = field(default_factory=dict)


def _sma_cross(o, h, l, c, v, ts, fast, slow):
    """Demo kernel: +1 when SMA(fast) > SMA(slow), -1 when below, 0 during warm-up."""
    f, s = _nbsma(c, fast), _nbsma(c, slow)
    out = np.zeros(len(c))
    for i in range(len(c)):
        if f[i] == f[i] and s[i] == s[i]:
            out[i] = 1.0 if f[i] > s[i] else -1.0
    return out


_SMA = njit(_sma_cross)


def grid(df, kernel, params, risk=(0, 0, 0, 0), delay=1, bps=5.0, lev=1.0, keep=2000, n_random_keep=1000, seed=0, progress=True) -> Pack:
    """Minimal in-memory sweep on the P6a engine (used by null_test; for real research use qb.sweep + its store). Runs the full grid
    {param: values} with metrics only, then re-runs the top `keep` by Sharpe + `n_random_keep` random variants storing daily returns."""
    import polars as pl
    arr = engine.arrays(df)
    o, h, l, c, v, ts = arr
    names = list(params)
    P = np.array(list(product(*[np.asarray(params[k], float) for k in names])), float).reshape(-1, len(names))
    nv, day0 = len(P), ts[0] // engine.DAY
    nd = int(ts[-1] // engine.DAY - day0 + 1)
    Rk = np.tile(np.asarray(risk, float), (nv, 1))
    run = engine.make_chunk(kernel, len(names))
    M = np.zeros((nv, len(engine.METRICS)))
    step = max(256, nv // 50)
    for i in range(0, nv, step):
        run(o, h, l, c, v, ts, day0, nd, P[i:i + step], Rk[i:i + step], int(delay), bps / 1e4, float(lev), False, False, M[i:i + step], np.zeros((1, 1), np.float32))
        _prog(progress, i + step, nv, "sweep")
    sr = np.nan_to_num(M[:, 3], nan=-np.inf)
    top = np.argsort(-sr, kind="stable")[:keep]
    rest = np.setdiff1d(np.arange(nv), top)
    rows = np.sort(np.r_[top, np.random.default_rng(seed).choice(rest, min(n_random_keep, len(rest)), replace=False)]).astype(np.int64)
    R = np.zeros((len(rows), nd), np.float32)
    run(o, h, l, c, v, ts, day0, nd, P[rows], Rk[rows], int(delay), bps / 1e4, float(lev), False, True, np.zeros((len(rows), len(engine.METRICS))), R)
    tbl = pl.DataFrame({"id": np.arange(nv), **{k: P[:, j] for j, k in enumerate(names)}, **{m: M[:, j] for j, m in enumerate(engine.METRICS)}})
    dates = (np.arange(nd) + day0).astype("datetime64[D]")
    mk = np.zeros(nd)
    np.add.at(mk, ts // engine.DAY - day0, np.r_[0.0, np.log(c[1:] / c[:-1])])
    rp = lambda i, mult=1.0, d=None: engine.simulate(kernel, len(names), arr, P[i], risk, delay=d or delay, bps=bps * mult, lev=lev)
    return Pack(R.astype(float), rows, tbl, names, dates, rp, np.expm1(mk), meta={"n_trials": nv, "bps": bps, "lev": lev, "delay": delay, "o": o, "ts": ts})


def _prog(on, v, total, label):
    import os

    import qb
    if on and os.environ.get("QB_RUN_DIR"):
        qb.progress(min(v, total), total, id=f"verify.{label}", title=f"verify: {label}", label=f"{min(v, total):,}/{total:,}")


def _from_obj(sw):
    """Duck-typed sweep adapter: a Pack; a store folder (variants.parquet + returns.npy [+ meta.json day0]); an object with `.path` to such a
    folder or attributes `variants`/`table` + `returns`/`R`; a dict {"returns", "variants"[, "dates"]}. Rows of returns.npy map to variants
    through a `row`/`ret_row` column (-1/null = not stored), a boolean `stored` column, or 1:1 when the counts match."""
    import json
    import os

    import polars as pl
    if isinstance(sw, Pack):
        return sw
    if hasattr(sw, "__qb_pack__"):  # qb.sweep results build their own Pack (store + bar arrays + replay): a JSON meta cannot carry the arrays
        return sw.__qb_pack__()
    d = sw if isinstance(sw, dict) else (dict(sw.data) if isinstance(getattr(sw, "data", None), dict) and ("returns" in sw.data or "variants" in sw.data) else {})
    folder = sw if isinstance(sw, (str, os.PathLike)) else next((getattr(sw, a) for a in ("path", "dir", "folder") if isinstance(getattr(sw, a, None), (str, os.PathLike))), None)
    meta = {}
    if folder is not None and os.path.isfile(os.path.join(folder, "variants.parquet")):
        V, R = pl.read_parquet(os.path.join(folder, "variants.parquet")), np.load(os.path.join(folder, "returns.npy"), mmap_mode="r")
        mf = os.path.join(folder, "meta.json")
        meta = json.load(open(mf, encoding="utf-8")) if os.path.isfile(mf) else {}
    else:
        V = d.get("variants", d.get("table")) if d else next((getattr(sw, a) for a in ("variants", "table") if hasattr(sw, a)), None)
        R = d.get("returns", d.get("R")) if d else next((getattr(sw, a) for a in ("returns", "R", "daily") if hasattr(sw, a)), None)
        meta = dict(getattr(sw, "meta", None) or {}) if not d else dict(d.get("meta") or {})
    if R is None:
        raise TypeError("qb.verify needs a sweep (store folder / object with variants + returns), a qb.verify.Pack, a dict {'returns', 'variants'} or a qb.backtest result")
    R = np.asarray(R, float)
    V = pl.DataFrame({"id": np.arange(len(R))}) if V is None else (V if isinstance(V, pl.DataFrame) else pl.DataFrame(V))
    col = next((c for c in ("row", "ret_row", "returns_row") if c in V.columns), None)
    if col:
        rr = V[col].fill_null(-1).to_numpy()
        rows = np.flatnonzero(rr >= 0)[np.argsort(rr[rr >= 0])]
    elif "stored" in V.columns:
        rows = np.flatnonzero(V["stored"].to_numpy())
    elif V.height == len(R):
        rows = np.arange(len(R))
    else:
        raise ValueError(f"returns has {len(R)} rows but variants {V.height}; add a `row` or boolean `stored` column mapping variants to returns rows")
    if "sharpe" not in V.columns:
        s = np.full(V.height, np.nan)
        s[rows] = _sr(R) * math.sqrt(PPY)
        V = V.with_columns(sharpe=s)
    skip = set(engine.METRICS) | {"id", "row", "ret_row", "returns_row", "stored", "rank", "score", "sweep", "variant"}
    prm = [c for c in V.columns if c not in skip and V.schema[c].is_numeric()]
    dates = d.get("dates") if d else getattr(sw, "dates", None)
    day0 = meta.get("day0")
    if dates is None:
        dates = (np.arange(R.shape[1]) + (int(day0) if day0 is not None else 0)).astype("datetime64[D]")
    rp = d.get("replay") if d else getattr(sw, "replay_fn", None)
    return Pack(R, rows, V, prm, np.asarray(dates).astype("datetime64[D]"), rp, meta={"n_trials": V.height, **meta})


def _from_backtest(bt, data):
    import polars as pl
    d = bt.returns.group_by(pl.col("ts").dt.truncate("1d").alias("day"), maintain_order=True).agg(((pl.col("ret") + 1).product() - 1).alias("r")).sort("day")
    dates = d["day"].dt.date().to_numpy().astype("datetime64[D]")
    days = np.arange(dates[0], dates[-1] + np.timedelta64(1, "D"))
    daily = np.zeros(len(days))
    daily[(dates - dates[0]).astype(int)] = d["r"].to_numpy()
    q = bt.params
    bars = None
    if data is not None:
        p = data[q["price"]].to_numpy().astype(float)
        g = np.r_[0.0, p[1:] / p[:-1] - 1] * q["leverage"]
        ms = np.median(np.diff(bt.returns["ts"].dt.epoch("ms").to_numpy()))
        bars = (g, bt.position["position"].to_numpy(), (q["fee_bps"] + q["slippage_bps"]) / 1e4 * q["leverage"], 365 * 86_400_000 / ms)
    tbl = pl.DataFrame({"id": [0], "sharpe": [float(_sr(daily) * math.sqrt(PPY))], "n_trades": [bt.trades.height]})
    return Pack(daily[None, :], np.array([0]), tbl, [], days, None, None, bars, {"n_trials": 1, "trade_rets": bt.trades["ret"].to_numpy()})


# ---------------- verdict ----------------
def _status(key, v, th):
    if v is None or not np.isfinite(v):
        return "n/a"
    a, b = th[key]
    if key in LOWER:
        return "PASS" if v <= a else "WARN" if v <= b else "FAIL"
    return "PASS" if v >= a else "WARN" if v >= b else "FAIL"


MSG = {"dsr": "Deflated Sharpe {v:.2f} (P[true SR > 0] after {n} trials)", "psr": "Probabilistic Sharpe {v:.2f} (single test, no trial correction)",
       "pbo": "PBO {v:.0%} (chance the IS-best is below the OOS median)", "p_timing": "random-timing p = {v:.3f}", "p_coin": "coin-flip direction p = {v:.3f}",
       "p_signflip": "sign-flip p = {v:.3f}", "q_fdr": "BH-FDR q = {v:.3f} for this variant", "plateau": "neighbourhood plateau score {v:.2f} (1 = plateau, 0 = spike)",
       "cost_x2_sharpe": "Sharpe at 2x costs {v:.2f}", "delay2_sharpe": "Sharpe with delay 2 {v:.2f}", "years_positive": "positive years {v:.0%}",
       "wfa_sharpe": "walk-forward OOS Sharpe {v:.2f}", "p_oos_loss": "IS-best loses out of sample in {v:.0%} of CSCV splits", "n_trades": "{v:.0f} trades", "p_spa": "Hansen SPA p = {v:.3f}",
       "liquidations": "the chosen variant is liquidated {v:.0f} times (non-core check)"}


def edge_verdict(values, thresholds=None, sweep=True):
    """values {check: number} -> (verdict PASS|WARN|FAIL, reasons [3-6 lines], checks table rows). FAIL if a CORE check fails (sweep) or PSR /
    random timing fail (single backtest); WARN if any other check fails, a core check warns or >= 3 warn; single backtests are capped at WARN."""
    th = {**THRESHOLDS, **(thresholds or {})}
    n = values.get("_n_trials", 1)
    rows = [(k, float(v), _status(k, v, th), th[k][0], MSG[k].format(v=v, n=f"{n:,}")) for k, v in values.items() if k in th and v is not None and np.isfinite(v)]
    st = {k: s for k, _, s, *_ in rows}
    if st.get("pbo") == "FAIL" and st.get("p_oos_loss") == "PASS":
        st["pbo"] = "WARN"
        rows = [(k, v, "WARN", a, m + ": the exact parameters are overfit among near-equal variants, but OOS losses are rare (pick from the plateau)") if k == "pbo" else (k, v, s, a, m) for k, v, s, a, m in rows]
    core = CORE if sweep else {"psr", "p_timing"}
    fails, warns = [k for k in st if st[k] == "FAIL"], [k for k in st if st[k] == "WARN"]
    if any(k in core for k in fails):
        v = "FAIL"
    elif fails or (warns and (any(k in core for k in warns) or len(warns) >= 3)) or not sweep:
        v = "WARN"
    else:
        v = "PASS"
    head = {"FAIL": "No evidence of edge: the result is explainable by multiple testing / luck.", "WARN": "Inconclusive: some checks failed, warned or could not run; treat the edge as unproven.",
            "PASS": "Consistent with an edge: it survives trial correction, overfitting and out-of-sample checks. Not a guarantee of future profit."}[v]
    order = {"FAIL": 0, "WARN": 1, "PASS": 2}
    lines = [f"{s}: {m}" for k, _, s, _, m in sorted(rows, key=lambda r: (order[r[2]], r[0] not in core))]
    if not sweep:
        lines.insert(0, "WARN: single backtest: DSR / PBO / FDR / neighbourhood / walk-forward need a sweep (the number of trials is unknown)")
    return v, [head] + lines[:5], rows


# ---------------- the Result ----------------
class VerifyResult(Result):
    """Result of qb.verify: `.verdict`, `.reasons`, `.checks` (polars), `.tests` {name: Test}, `.target` (variant id), `.summary()`."""
    rtype = "verify"

    def __init__(self, tests, verdict, reasons, checks, target, sweep, info):
        self.tests, self.verdict, self.reasons, self.target, self.sweep, self.info = tests, verdict, reasons, target, sweep, info
        import polars as pl
        self.checks = pl.DataFrame(checks, schema=["check", "value", "status", "pass_at", "detail"], orient="row")

    def facts(self):
        t = self.tests
        return {"sweep": self.sweep, "heat": hasattr(self, "heat"), **{k: True for k in t}, "years": t["subperiods"].n_years if "subperiods" in t else 0,
                **{k: self.info.get(k, 0) for k in ("n_trials_sweep", "n_trials_ledger_extra", "n_trials_total")}}

    @property
    def data(self):
        return {"verdict": self.verdict, "reasons": self.reasons, "checks": self.checks, **self.tests}

    def summary(self):
        return {"verdict": self.verdict, "target": self.target, **{r[0]: r[1] for r in self.checks.iter_rows()}}

    def __repr__(self):
        return f"VerifyResult({self.verdict}, variant {self.target}: " + "; ".join(self.reasons[1:4]) + ")"


def _ledger_extra(pk, n_own, trials, scope, data):
    """Trials beyond this sweep's own rows -> (extra, text for the reason line). trials: "ledger" = the trial ledger (qb.ledger: every other sweep / manual entry on the same
    data; this sweep's own record is excluded, so N_total = own rows + extra = max(rows, ledger N incl. this sweep)); int = max(rows, int); None = off. Data without a
    fingerprint (qb.verify.grid, dicts, a backtest without data=) matches nothing under scope "data"."""
    from . import ledger
    if trials is None:
        return 0, ""
    if trials != "ledger":
        return max(int(trials) - n_own, 0), f"extra trials from trials={int(trials):,}"
    fp = dict(pk.meta.get("data") or {})
    if not fp and data is not None and "ts" in getattr(data, "columns", ()):
        try:
            ts = data["ts"].dt.epoch("ms").to_numpy()
            fp = {"first_ts": int(ts[0]), "last_ts": int(ts[-1]), "step_ms": int(np.median(np.diff(ts))), **({"symbol": str(data["symbol"][0])} if "symbol" in data.columns else {})}
        except Exception:
            fp = {}
    if scope == "data" and not (fp.get("symbol") or fp.get("hash")):
        return 0, ""
    k = dict(symbol=fp.get("symbol"), step_ms=fp.get("step_ms"), first_ts=fp.get("first_ts"), last_ts=fp.get("last_ts"), scope=scope, exclude_sweep_id=pk.meta.get("id"), data_hash=fp.get("hash"))
    return ledger.n_trials(**k), f"other trials on {ledger.label(fp.get('symbol'), fp.get('step_ms')) if scope == 'data' else 'any data'} from the ledger"


def verify(obj, variant="best", rank=None, id=None, tests="all", n_random=5000, n_mc=5000, seed=0, thresholds=None, data=None, alpha=0.10, wfa=None, pbo_S=16, trials="ledger", ledger_scope="data"):
    """Verify the edge of one variant of a sweep (variant= row index | "best", rank=k (1 = best Sharpe), id=variant id) or of a single
    qb.backtest (pass data=df for the random tests). tests="all" or a list of TESTS. trials="ledger" (default) | None | int: N for the DSR = this sweep's rows + the trials of
    other sweeps / manual entries on the same data from qb.ledger (ledger_scope="data" | "all"); an int = max(rows, int); None = rows only. Returns VerifyResult (qb.show(v) shows the views)."""
    from .backtest import Backtest
    if not (trials is None or trials == "ledger" or (isinstance(trials, int) and not isinstance(trials, bool) and trials >= 1)) or ledger_scope not in ("data", "all"):
        raise ValueError('trials must be "ledger", None or an int >= 1; ledger_scope "data" or "all"')
    pk = _from_backtest(obj, data) if isinstance(obj, Backtest) else _from_obj(obj)
    want = set(TESTS) if tests == "all" else set(tests)
    if bad := want - set(TESTS):
        raise ValueError(f"unknown tests {sorted(bad)}; available: {TESTS}")
    tb, sweep = pk.table, pk.meta.get("n_trials", 1) > 1
    s = np.nan_to_num(tb["sharpe"].to_numpy().astype(float), nan=-np.inf)
    if id is not None:
        tgt = int(np.flatnonzero(tb["id"].to_numpy() == id)[0])
    elif rank is not None or variant == "best":
        tgt = int(np.argsort(-s, kind="stable")[(rank or 1) - 1])
    else:
        tgt = int(variant)
    if tgt not in set(pk.rows.tolist()):
        if pk.replay is None:
            raise ValueError(f"variant {tgt} has no stored daily returns and no replay is available")
        pk.R, pk.rows = np.vstack([pk.R, pk.replay(tgt)["daily"]]), np.r_[pk.rows, tgt]
    r_i = int(np.flatnonzero(pk.rows == tgt)[0])
    n_sw = pk.meta.get("n_trials", 1)
    extra, why_extra = _ledger_extra(pk, n_sw, trials, ledger_scope, data)
    n_tot = n_sw + extra
    daily, T, vals, out = pk.R[r_i], {}, {"_n_trials": n_tot}, {}
    full = pk.replay(tgt) if pk.replay else None
    lev = float(pk.meta.get("lev", pk.meta.get("leverage", 1.0)) or 1.0)
    nliq = full.get("nliq") if full is not None else None
    if nliq is not None and (lev > 1 or nliq > 0):  # leverage 1 without liquidations: no row (verdicts / reasons unchanged)
        vals["liquidations"] = float(nliq)
    vals["psr"] = psr(daily).psr
    T["psr"] = psr(daily)
    T["min_trl"] = Test(test="min_trl", days=min_trl(daily), have=len(daily))
    n_tr = full["metrics"]["n_trades"] if full else (len(pk.meta["trade_rets"]) if "trade_rets" in pk.meta else tb["n_trades"][tgt] if "n_trades" in tb.columns else np.nan)
    vals["n_trades"] = float(n_tr)
    if sweep and "dsr" in want:
        T["dsr"] = dsr(daily, n_tot, sr_trials=s[np.isfinite(s)] / math.sqrt(PPY))
        vals["dsr"] = T["dsr"].dsr
    if sweep and "pbo" in want and len(pk.R) > 1:
        T["pbo"] = pbo(pk.R, S=pbo_S, seed=seed)
        vals["pbo"], vals["p_oos_loss"] = T["pbo"].pbo, T["pbo"].p_oos_loss
    if sweep and "fdr" in want:
        T["fdr"] = fdr(tb["sharpe"].to_numpy().astype(float), len(daily), tgt, alpha)
        vals["q_fdr"] = T["fdr"].q_target
    if sweep and "wfa" in want and len(pk.R) > 1:
        T["walk_forward"] = walk_forward(pk.R, ids=tb["id"].to_numpy()[pk.rows], **(wfa or {}))
        vals["wfa_sharpe"] = T["walk_forward"].oos_sharpe
    if sweep and "cpcv" in want and len(pk.R) > 1:
        T["purged_kfold"] = purged_kfold(pk.R)
    if sweep and "spa" in want and len(pk.R) > 1:
        T["spa"] = spa(pk.R, n=min(n_mc, 1000), seed=seed)
        vals["p_spa"] = T["spa"].p_spa
    if sweep and "clusters" in want and len(pk.R) > 2:
        T["clusters"] = clusters(pk.R)
        T["dsr_neff"] = dsr(daily, max(2, round(T["clusters"].n_eff)), sr_trials=s[np.isfinite(s)] / math.sqrt(PPY))
    bars = pk.bars
    if full is not None:
        o = pk.meta["o"]
        lev, bps = pk.meta.get("lev", 1.0), pk.meta.get("bps", 0.0) / 1e4 * pk.meta.get("lev", 1.0)
        ts = pk.meta["ts"]
        fr = pk.meta.get("fr")  # funding per bar (qb.sweep with funding=): bar k books -x[k-1] x lev x fr[k], linear in the held position like the price move, so it folds into g
        bars = ((np.r_[0.0, o[1:] / o[:-1] - 1] - (0.0 if fr is None else fr)) * lev, full["x"], bps, 365 * 86_400_000 / float(np.median(np.diff(ts))))
    if "random" in want:
        if bars is not None:
            g, x, bps, ppy = bars
            out = random_tests(g, x, bps, n_random, seed, ppy, progress=lambda v, t: _prog(True, v, t, "random tests"))
            T.update({f"random_{k}": v for k, v in out.items()})
            vals["p_timing"], vals["p_coin"] = (out["timing"].p, out["coin"].p) if out else (None, None)
        T["sign_flip"] = sign_flip(daily, n_random, seed)
        vals["p_signflip"] = T["sign_flip"].p
    if "mc" in want:
        tr = full["trades"][:, 6] if full is not None else pk.meta.get("trade_rets")
        T["monte_carlo"] = monte_carlo(daily, tr, n_mc, seed=seed)
    if "robust" in want:
        T["subperiods"] = subperiods(daily, pk.dates)
        if T["subperiods"].n_years >= 2:
            vals["years_positive"] = T["subperiods"].years_positive
        if sweep and pk.params:
            T["neighbourhood"] = neighbourhood(tb.select(pk.params).to_numpy(), s, tgt)
            vals["plateau"] = T["neighbourhood"].plateau
        if pk.replay is not None:
            cs = [(m, pk.replay(tgt, mult=m)["metrics"]) for m in (1, 2, 3, 5)]
            dl = [(d, pk.replay(tgt, d=d)["metrics"]) for d in (1, 2, 3)]
            fund = pk.meta.get("fr") is not None  # the replay re-applies the sweep's funding at every cost multiple / delay
            slp = pk.meta.get("slip") is not None  # ... and the sweep's per-bar slippage (replay_fn scales it with the cost multiple, so "costs x2" doubles it too)
            T["cost_stress"] = Test(test="cost_stress", mult=[m for m, _ in cs], sharpe=[x["sharpe"] for _, x in cs], total_return=[x["total_return"] for _, x in cs], funding=fund, slippage=slp)
            T["delay"] = Test(test="delay", delay=[d for d, _ in dl], sharpe=[x["sharpe"] for _, x in dl], total_return=[x["total_return"] for _, x in dl], funding=fund, slippage=slp)
            vals["cost_x2_sharpe"], vals["delay2_sharpe"] = T["cost_stress"].sharpe[1], T["delay"].sharpe[1]
        elif bars is not None:  # single backtest: bar-level replay (cost is linear in position change; delay shifts the executed position)
            g, x, bps, ppy = bars
            T["cost_stress"] = Test(test="cost_stress", mult=[1, 2, 3, 5], sharpe=[_stat(x, g, bps * m, ppy)[0] for m in (1, 2, 3, 5)], total_return=[math.expm1(_stat(x, g, bps * m, ppy)[1]) for m in (1, 2, 3, 5)])
            T["delay"] = Test(test="delay", delay=[1, 2, 3], sharpe=[_stat(np.r_[np.zeros(d - 1), x[:len(x) - d + 1]], g, bps, ppy)[0] for d in (1, 2, 3)], total_return=[math.expm1(_stat(np.r_[np.zeros(d - 1), x[:len(x) - d + 1]], g, bps, ppy)[1]) for d in (1, 2, 3)])
            vals["cost_x2_sharpe"], vals["delay2_sharpe"] = T["cost_stress"].sharpe[1], T["delay"].sharpe[1]
        if pk.market is not None and "regime" in want:
            T["regimes"] = regimes(daily, pk.market)
    v, reasons, rows = edge_verdict(vals, thresholds, sweep)
    if extra:  # at most 6 lines: verdict head, the trial line, 4 checks
        reasons = reasons[:1] + [(f"DSR counts N={n_tot:,} trials: this sweep {n_sw:,} + {extra:,} {why_extra}" if sweep and "dsr" in want else f"{extra:,} {why_extra}: this backtest is one pick out of {n_tot:,}, and a single backtest cannot be deflated")] + reasons[1:5]
    pre = []  # leverage / liquidation lines go right after the head (still at most 6 lines)
    if vals.get("liquidations", 0) > 0:
        pre.append(f"{next(s for k, _, s, *_ in rows if k == 'liquidations')}: the chosen variant is liquidated {vals['liquidations']:.0f} times at leverage {lev:g}")
    if lev > 1 and not pk.meta.get("liquidation"):
        pre.append(f"WARN: leverage {lev:g}, liquidation not modelled")
    if pre:
        reasons = (reasons[:1] + pre + [m for m in reasons[1:] if "is liquidated" not in m or not vals.get("liquidations")])[:6]
    tid = int(tb["id"][tgt]) if "id" in tb.columns else tgt
    info = {"params": {k: tb[k][tgt] for k in pk.params}, "sharpe": float(s[tgt]), "n_trials": n_sw, "n_trials_sweep": n_sw, "n_trials_ledger_extra": extra, "n_trials_total": n_tot, "days": len(daily), "dates": pk.dates, "funding": bool(pk.meta.get("funding")) or pk.meta.get("fr") is not None, "slippage": bool(pk.meta.get("slippage")) or pk.meta.get("slip") is not None}  # funding / per-bar slippage included in the sweep's returns / replay
    res = VerifyResult(T, v, reasons, rows, tid, sweep, info)
    _heat(res, pk)
    return res


# ---------------- views ----------------
def _ch():
    from . import charts
    return charts


def _hist_marker(t, title):
    c = _ch()
    sp = c.histogram(t.null, bins=50, xtitle="Sharpe (null)", title=f"{title}: strategy {t.stat:.2f}, p = {t.p:.3f}")
    top = float(np.histogram(t.null, 50)[0].max())
    sp["data"].append({"type": "scatter", "mode": "lines", "name": "strategy", "x": [t.stat, t.stat], "y": [0, top]})
    sp["layout"]["showlegend"] = True
    return sp


@view("verdict", tab="Verdict", result="verify", title="Verdict")
def _(v):
    t = v.tests
    col = {"PASS": "gain", "WARN": "amber", "FAIL": "loss"}[v.verdict]
    m = {"Verdict": {"value": v.verdict, "color": col}, "Variant": str(v.target), "Sharpe": f"{v.info['sharpe']:.2f}", "Trials": f"{v.info['n_trials']:,}" + (f" + {v.info['n_trials_ledger_extra']:,} ledger = {v.info['n_trials_total']:,}" if v.info["n_trials_ledger_extra"] else ""), "PSR": f"{t['psr'].psr:.2f}"}
    if "dsr" in t:
        m["DSR"] = f"{t['dsr'].dsr:.2f}"
    if "pbo" in t:
        m["PBO"] = f"{t['pbo'].pbo:.0%}"
    if "fdr" in t:
        m["FDR survivors"] = f"{t['fdr'].survivors:,} / {t['fdr'].n:,}"
    return m, {"span": "full"}


@view("reasons", tab="Verdict", result="verify", title="Why")
def _(v):
    return "\n".join(v.reasons + [f"params: {v.info['params']}" if v.info["params"] else ""])


@view("checks", tab="Verdict", result="verify", title="All checks")
def _(v):
    return v.checks, {"height": 320}


@view("dsr_gauge", tab="Verdict", result="verify", needs={"sweep": True, "dsr": True}, title="Deflated Sharpe")
def _(v):
    return _ch().spec("gauge", {"value": [v.tests["dsr"].dsr]}, value="value", min=0, max=1, target=0.95, title=f"DSR (E[max SR] under null = {v.tests['dsr'].sr0_ann:.2f})"), {"height": 260}


@view("pbo_gauge", tab="Verdict", result="verify", needs={"sweep": True, "pbo": True}, title="PBO")
def _(v):
    return _ch().spec("gauge", {"value": [v.tests["pbo"].pbo]}, value="value", min=0, max=1, target=0.5, title="Probability of backtest overfitting"), {"height": 260}


@view("random_timing", tab="Verdict", result="verify", needs={"random_timing": True}, title="Random-timing test")
def _(v):
    return _hist_marker(v.tests["random_timing"], "same trades, random times")


@view("coin_flip", tab="Verdict", result="verify", needs={"random_coin": True}, title="Coin-flip direction test")
def _(v):
    return _hist_marker(v.tests["random_coin"], "same timing, random direction")


@view("sign_flip", tab="Verdict", result="verify", needs={"sign_flip": True}, title="Sign-flip test")
def _(v):
    return _hist_marker(v.tests["sign_flip"], "daily returns x random sign")


@view("fdr", tab="Verdict", result="verify", needs={"sweep": True, "fdr": True}, title="FDR survivors")
def _(v):
    import polars as pl
    f = v.tests["fdr"]
    return pl.DataFrame({"row": np.arange(len(f.q)), "p": f.p, "q": f.q}).filter(pl.col("q") <= f.alpha).sort("q").head(500), {"height": 260}


@view("tier2", tab="Verdict", result="verify", needs={"sweep": True, "spa": True}, title="Reality check / SPA, purged k-fold, independent bets")
def _(v):
    t, m = v.tests, {}
    m.update({"Hansen SPA p": f"{t['spa'].p_spa:.3f}", "White RC p": f"{t['spa'].p_rc:.3f}"})
    if "purged_kfold" in t:
        m["Purged k-fold OOS Sharpe"] = f"{t['purged_kfold'].oos_sharpe:.2f}"
    if "clusters" in t:
        m.update({"Effective bets (N_eff)": f"{t['clusters'].n_eff:.1f}", "DSR with N_eff": f"{t['dsr_neff'].dsr:.2f}"})
    return m


@view("fan", tab="Monte Carlo", result="verify", needs={"monte_carlo": True}, title="Bootstrap equity cone")
def _(v):
    mc = v.tests["monte_carlo"]
    d = {"day": v.info["dates"].astype("datetime64[ms]"), **{f"p{p}": mc.cone[i] for i, p in enumerate((5, 25, 50, 75, 95))}, "actual": mc.actual}
    return _ch().spec("fan_chart", d, x="day", y=["p5", "p25", "p50", "p75", "p95"], actual="actual", title=f"Stationary bootstrap (block {mc.block}), {mc.n:,} paths"), {"span": "full"}


@view("mc_stats", tab="Monte Carlo", result="verify", needs={"monte_carlo": True}, title="Monte Carlo summary")
def _(v):
    mc = v.tests["monte_carlo"]
    return {"Final equity p5 / p50 / p95": f"{mc.final_p5:.2f} / {mc.final_p50:.2f} / {mc.final_p95:.2f}", "P(loss)": f"{mc.p_loss:.0%}", "Max DD median / p5": f"{mc.mdd_p50:.0%} / {mc.mdd_p5:.0%}",
            "Sharpe (95% bootstrap CI)": f"{mc.sharpe:.2f} ({mc.sharpe_lo:.2f} .. {mc.sharpe_hi:.2f})"}


@view("mc_final", tab="Monte Carlo", result="verify", needs={"monte_carlo": True}, title="Final equity distribution")
def _(v):
    return _ch().histogram(v.tests["monte_carlo"].finals, bins=60, xtitle="final equity (x start)")


@view("mc_dd", tab="Monte Carlo", result="verify", needs={"monte_carlo": True}, title="Max drawdown distribution")
def _(v):
    mc = v.tests["monte_carlo"]
    return _ch().histogram(mc.mdds, bins=60, xtitle="max drawdown (daily bootstrap)", fmt=".0%") if "trade_mdds" not in mc else \
        {"data": [{"type": "histogram", "x": mc.mdds, "name": "daily bootstrap", "opacity": 0.6}, {"type": "histogram", "x": mc.trade_mdds, "name": "trade shuffle", "opacity": 0.6}],
         "layout": {"barmode": "overlay", "xaxis": {"tickformat": ".0%", "title": {"text": "max drawdown"}}, "showlegend": True}}


@view("neighbourhood", tab="Robustness", result="verify", needs={"sweep": True, "neighbourhood": True}, title="Parameter neighbourhood")
def _(v):
    n = v.tests["neighbourhood"]
    return {"Plateau score": f"{n.plateau:.2f}", "Target Sharpe": f"{n.target:.2f}", "Neighbours mean / min / std": f"{n.mean:.2f} / {n.min:.2f} / {n.std:.2f}", "Neighbours > 0": f"{n.share_positive:.0%} of {n.n}", "Method": n.method}


@view("heatmap", tab="Robustness", result="verify", needs={"sweep": True, "heat": True}, title="Sharpe over the two main parameters")
def _(v):
    x, y, z = v.heat
    return _ch().heatmap(z, x, y, fmt=".2f", xtitle=v.heat_names[0], ytitle=v.heat_names[1], zmid=0), {"height": 420}


@view("cost_stress", tab="Robustness", result="verify", needs={"cost_stress": True}, title="Cost stress")
def _(v):
    c = v.tests["cost_stress"]
    return _ch().line([f"x{m}" for m in c.mult], {"Sharpe": c.sharpe}, mode="lines+markers", xtitle="cost multiplier", ytitle="Sharpe (funding " + ("included" if getattr(c, "funding", False) else "not included") + "; per-bar slippage included: " + ("yes" if getattr(c, "slippage", False) else "no") + ")")


@view("delay", tab="Robustness", result="verify", needs={"delay": True}, title="Execution delay")
def _(v):
    d = v.tests["delay"]
    return _ch().bar([f"delay {k}" for k in d.delay], {"Sharpe": d.sharpe}, ytitle="Sharpe (funding " + ("included" if getattr(d, "funding", False) else "not included") + "; per-bar slippage included: " + ("yes" if getattr(d, "slippage", False) else "no") + ")")


@view("years", tab="Robustness", result="verify", needs={"years": 1}, title="Year by year")
def _(v):
    t = v.tests["subperiods"].table
    return _ch().bar([str(y) for y in t["year"]], {"return": t["ret"].to_numpy()}, fmt=".0%", ytitle="compounded return")


@view("regimes", tab="Robustness", result="verify", needs={"regimes": True}, title="Regime split (market volatility / trend)")
def _(v):
    return v.tests["regimes"].table


@view("wfa_equity", tab="Walk-forward", result="verify", needs={"sweep": True, "walk_forward": True}, title="Stitched out-of-sample equity")
def _(v):
    w = v.tests["walk_forward"]
    d = v.info["dates"][w.start: w.start + len(w.stitched)].astype("datetime64[ms]")
    return _ch().line(d, {"OOS equity": np.cumprod(1 + w.stitched)}, title=f"OOS Sharpe {w.oos_sharpe:.2f} (p = {w.p:.3f}), IS-best OOS rank {w.rank_pct:.0%}"), {"span": "full"}


@view("wfa_table", tab="Walk-forward", result="verify", needs={"sweep": True, "walk_forward": True}, title="Walk-forward windows")
def _(v):
    return v.tests["walk_forward"].table, {"height": 300}


def _heat(v, pk):
    """Attach (x, y, z) Sharpe grid for the 2 params with most distinct values, others fixed at the target's values."""
    import polars as pl
    if len(pk.params) < 2:
        return
    tb = pk.table
    a, b = sorted(pk.params, key=lambda c: -tb[c].n_unique())[:2]
    row = tb.filter(pl.col("id") == v.target) if "id" in tb.columns else tb[v.target]
    f = tb.filter(pl.all_horizontal([pl.col(c) == row[c][0] for c in pk.params if c not in (a, b)] or [pl.lit(True)]))
    xs, ys = np.unique(f[a].to_numpy()), np.unique(f[b].to_numpy())
    if len(xs) * len(ys) > 40_000 or len(xs) < 2 or len(ys) < 2:
        return
    z = np.full((len(ys), len(xs)), np.nan)
    z[np.searchsorted(ys, f[b].to_numpy()), np.searchsorted(xs, f[a].to_numpy())] = f["sharpe"].to_numpy()
    v.heat, v.heat_names = (xs, ys, z), (a, b)


# ---------------- null test ----------------
def synthetic(bars=17_520, seed=0, edge=0.0, step_ms=3_600_000, vol=0.6, regime=500):
    """GBM bars (annual vol `vol`), NO edge when edge=0. edge > 0 plants a trend: a hidden +-1 regime (switches with prob 1/`regime` per bar)
    adds a drift of edge * bar sd, which trend-following (SMA cross) can learn. SYNTHETIC: proves the pipeline, never a market edge."""
    import polars as pl
    rng = np.random.default_rng(seed)
    sd = vol / math.sqrt(365 * 86_400_000 / step_ms)
    st = np.where(np.cumsum(rng.random(bars) < 1 / regime) % 2 == 0, 1.0, -1.0)
    r = rng.normal(0, sd, bars) + edge * sd * st
    c = 100 * np.exp(np.cumsum(r))
    o = np.r_[100.0, c[:-1]]
    w = np.abs(rng.normal(0, sd / 2, bars))
    ts = 1_577_836_800_000 + np.arange(bars) * step_ms
    return pl.DataFrame({"ts": pl.Series(ts).cast(pl.Datetime("ms", "UTC")), "open": o, "high": np.maximum(o, c) * (1 + w), "low": np.minimum(o, c) * (1 - w), "close": c, "volume": np.ones(bars)})


def null_test(n_variants=100_000, bars=17_520, seed=0, edge=0.0, data=None, keep=2000, n_random=1000, n_mc=1000, tests="all", verbose=True):
    """The honesty demo: SMA-cross sweep (fast x slow grid of ~n_variants) on a random walk (edge=0, no edge exists) -> the best variant
    still shows a high Sharpe, but verify() should say FAIL; with a planted edge (edge > 0) it should PASS. Returns (VerifyResult, Pack)."""
    df = data if data is not None else synthetic(bars, seed, edge)
    a = max(2, int(math.sqrt(n_variants / 2.5)))
    fast, slow = np.arange(2, 2 + a), np.unique(np.linspace(a + 3, a + 3 + 4 * a, max(2, n_variants // a)).astype(int))
    pk = grid(df, _SMA, {"fast": fast, "slow": slow}, keep=keep, n_random_keep=keep // 2, seed=seed)
    v = verify(pk, "best", tests=tests, n_random=n_random, n_mc=n_mc, seed=seed)
    if verbose:
        print(f"null_test: {pk.meta['n_trials']:,} variants on {'random-walk' if edge == 0 and data is None else 'given/planted-edge'} data ({df.height:,} bars, SYNTHETIC)")
        print(f"best variant {v.info['params']}: in-sample Sharpe {v.info['sharpe']:.2f}  ->  verdict {v.verdict}")
        print("\n".join("  " + r for r in v.reasons))
    return v, pk


def false_positive_rate(n_runs=20, n_variants=2000, bars=8760, seed=0, **kw):
    """Run null_test on n_runs independent random walks (no edge): share of PASS verdicts = false positive rate of the verdict (should be low)."""
    import polars as pl
    rows = []
    for i in range(n_runs):
        v, _ = null_test(n_variants, bars, seed + 1000 + i, verbose=False, **kw)
        rows.append((i, v.verdict, v.info["sharpe"], v.tests.get("dsr", {}).get("dsr", np.nan), v.tests.get("pbo", {}).get("pbo", np.nan)))
    t = pl.DataFrame(rows, schema=["run", "verdict", "best_sharpe", "dsr", "pbo"], orient="row")
    return t, float((t["verdict"] == "PASS").mean())


def _attach():
    """`sw.verify(...)` shortcut on qb.sweep's Result classes (when that module exists)."""
    try:
        from . import sweep as _sw
    except Exception:
        return
    for c in vars(_sw).values():
        if isinstance(c, type) and issubclass(c, Result) and c.__module__ == _sw.__name__ and not hasattr(c, "verify"):
            c.verify = lambda self, *a, **k: verify(self, *a, **k)


_attach()


class _Callable(__import__("types").ModuleType):  # `qb.verify(...)` works whether or not the submodule was imported first
    def __call__(self, *a, **k):
        return verify(*a, **k)


__import__("sys").modules[__name__].__class__ = _Callable

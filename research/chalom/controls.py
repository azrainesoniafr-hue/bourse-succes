"""Statistics and controls shared by stage 1 and stage 2 (PLAN.md). Research only."""
import numpy as np
import pandas as pd

import rules_chalom  # noqa: F401  puts prop_strategies on the path
from engine import _simulate, run
from analysis import PERIODS, ftmo_day, metrics

ALPHA = 0.05 / 11
IS, VAL, TEST = PERIODS["IS"], PERIODS["VAL"], PERIODS["TEST"]


def clustered(tr, r="r"):
    """Date-clustered expectancy: mean R per trade and one-sided p from daily sums."""
    n = len(tr)
    if n < 3:
        return {"n": n, "mean": float("nan"), "p": 1.0, "t": 0.0, "days": 0}
    d = tr.groupby(ftmo_day(tr["entry_time"]))[r].sum()
    cnt = tr.groupby(ftmo_day(tr["entry_time"]))[r].size()
    per_trade = float(tr[r].mean())
    k = len(d)
    if k < 3 or d.std(ddof=1) == 0:
        return {"n": n, "mean": per_trade, "p": 1.0, "t": 0.0, "days": k}
    t = float(d.mean() / (d.std(ddof=1) / np.sqrt(k)))
    from scipy import stats
    return {"n": n, "mean": per_trade, "p": float(stats.t.sf(t, k - 1)), "t": t, "days": k, "per_day": float(cnt.mean())}


def window(tr, a, b):
    return tr[(tr["entry_time"] >= a) & (tr["entry_time"] < b)]


def both(tr):
    """IS + VAL trades only (TEST is never handed to anything that reads results)."""
    return window(tr, IS[0], VAL[1])


def fast_r(m, sig):
    """(entry bar, R without commission or swap) of a sig: the placebo's statistic, same engine fills."""
    n = m.n
    get = lambda k, d: sig.get(k, d)  # noqa: E731
    e, x, d, ep, xp, risk, mae, why = _simulate(
        m.o, m.h, m.l, m.spread, m.slip, sig["entry"].astype(np.int8), get("entry_px", np.full(n, np.nan)), sig["sl"],
        get("tp", np.full(n, np.nan)), get("exit_at", np.full(n, n, np.int64)).astype(np.int64),
        get("exit_long", np.zeros(n, np.bool_)), get("exit_short", np.zeros(n, np.bool_)), m.day_id,
        int(get("max_per_day", 1)), sig["block"] if "block" in sig else m.news_block())
    return e, d * (xp - ep) / risk


def placebo(m, sig, obs_mean, mask, draws=1000, seed=7, key=None):
    """Share of draws (entries moved to random weeks, same weekday and clock time) whose mean R beats the observed one.

    `mask`: entries used (stage 1 reads IS + VAL only). Relative distances of stop, target and order price are kept,
    the exits are the rule's real ones at the new dates."""
    rng = np.random.default_rng(seed)
    ent = np.flatnonzero((sig["entry"] != 0) & mask)
    tod = m.hour * 60 + m.minute
    if len(ent) < 10:
        return float("nan"), []
    day0 = int(m.day_id[0])
    span = int(m.day_id[-1]) - day0
    weeks = span // 7
    table = {}                              # (day, tod) -> bar; on the first matching bar only
    for i in range(m.n):
        table.setdefault((int(m.day_id[i]), int(tod[i])), i)
    rel = {}
    for k in ("sl", "tp"):
        v = sig.get(k, np.full(m.n, np.nan))
        rel[k] = v[ent] / m.o[ent]
    has_px = ~np.isnan(sig.get("entry_px", np.full(m.n, np.nan))[ent])
    rel_px = sig.get("entry_px", np.full(m.n, np.nan))[ent] / m.o[ent]
    ex = sig.get("exit_at", np.full(m.n, m.n, np.int64))[ent].astype(np.int64)
    off = np.minimum(ex - ent, 10 ** 6)
    means = []
    for _ in range(draws):
        w = int(rng.integers(4, weeks - 4)) * 7
        e2 = np.zeros(m.n, np.int8)
        sl2 = np.full(m.n, np.nan)
        tp2 = np.full(m.n, np.nan)
        px2 = np.full(m.n, np.nan)
        x2 = np.full(m.n, m.n, np.int64)
        for q, i in enumerate(ent):
            nd = (int(m.day_id[i]) - day0 + w) % (span + 1) + day0
            j = table.get((nd, int(tod[i])))
            if j is None or j + 1 >= m.n:
                continue
            d = sig["entry"][i]
            e2[j] = d
            sl2[j] = m.o[j] * rel["sl"][q]
            tp2[j] = m.o[j] * rel["tp"][q] if np.isfinite(rel["tp"][q]) else np.nan
            if has_px[q]:
                px2[j] = m.o[j] * rel_px[q]
            x2[j] = min(j + off[q], m.n) if np.isfinite(off[q]) else m.n
        s2 = dict(sig, entry=e2, sl=sl2, tp=tp2, entry_px=px2, exit_at=x2)
        e, r = fast_r(m, s2)
        if len(r):
            means.append(float(np.mean(r)))
    means = np.array(means)
    p = float((np.sum(means >= obs_mean) + 1) / (len(means) + 1))
    return p, means


def yearly(tr):
    g = tr.groupby(tr["entry_time"].dt.year)["r"].agg(["size", "mean", "sum"])
    return g[g["size"] >= 10]


def summary(tr):
    """Expectancy figures of a trade table over IS and VAL apart."""
    out = {}
    for nm, (a, b) in (("IS", IS), ("VAL", VAL)):
        c = clustered(window(tr, a, b))
        out[nm] = c
    out["IS+VAL"] = clustered(both(tr))
    return out

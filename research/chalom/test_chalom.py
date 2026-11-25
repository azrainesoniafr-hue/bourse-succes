"""Checks run before any result is read (PLAN.md): python test_chalom.py. Reads IS years only."""
import sys
import time

import numpy as np
import pandas as pd

import rules_chalom as RC
import sim
from controls import clustered, placebo, fast_r
from engine import run

CUT_A, CUT_B = "2015-01-01", "2018-07-01"
CUT = "2017-10-02"


def same(a, b, upto):
    x, y = np.asarray(a)[:upto], np.asarray(b)[:upto]
    if x.dtype.kind in "biu":
        return np.array_equal(x, y)
    return np.allclose(x, y, equal_nan=True, rtol=1e-9, atol=1e-9)


def sig_equal(full, part, upto, name, keys=("entry", "sl", "tp", "entry_px", "exit_long", "exit_short")):
    for k in keys:
        if k in full and k in part:
            assert same(full[k], part[k], upto), (name, k)


def lookahead():
    """Signals on data cut at CUT must equal those on full data before the cut (minus a margin for next sessions)."""
    for name, (fn, p, syms, _) in RC.RULES_M15.items():
        sym = syms[0] if syms[0] != "US100" else "US100"
        for s in (sym, "EURUSD" if "EURUSD" in syms else syms[-1]):
            full = RC.market(s, start=CUT_A, end=CUT_B)
            part = RC.market(s, start=CUT_A, end=CUT)
            a, b = fn(full, p), fn(part, p)
            upto = int(np.searchsorted(full.t.values, np.datetime64(pd.Timestamp(CUT) - pd.Timedelta(days=12))))
            assert upto > 5000
            sig_equal(a, b, upto, f"{name} {s}")
        print("look-ahead ok:", name, flush=True)
    for nm, (fn, params, syms, p) in {"R4": (RC.amt_orb, RC.ORB[1], RC.ORB[2], None)}.items():
        full = RC.m1_session("US100", start=CUT_A, end="2016-07-01")
        part = RC.m1_session("US100", start=CUT_A, end="2016-01-08")
        a, b = RC.amt_orb(full, params), RC.amt_orb(part, params)
        upto = int(np.searchsorted(full.t.values, np.datetime64("2016-01-04")))
        assert upto > 5000
        sig_equal(a, b, upto, "R4")
        assert (a["entry"][:upto] != 0).sum() > 100
        print("look-ahead ok: R4")
    # R6 (M15 entries)
    full = RC.market("XAUUSD", start=CUT_A, end=CUT_B)
    part = RC.market("XAUUSD", start=CUT_A, end=CUT)
    ua, da, _ = RC.pullback_or_entries(full, RC.PULLBACK[1])
    ub, db, _ = RC.pullback_or_entries(part, RC.PULLBACK[1])
    upto = int(np.searchsorted(full.t.values, np.datetime64(pd.Timestamp(CUT) - pd.Timedelta(days=12))))
    assert np.array_equal(ua[:upto], ub[:upto]) and np.array_equal(da[:upto], db[:upto])
    print("look-ahead ok: R6")
    # R10
    syms = RC.S9
    fa = {s: RC.market(s, start=CUT_A, end=CUT_B) for s in syms}
    fb = {s: RC.market(s, start=CUT_A, end=CUT) for s in syms}
    sa, sb = RC.rotation_signals(fa, RC.ROTATION[1]), RC.rotation_signals(fb, RC.ROTATION[1])
    for s in syms:
        upto = int(np.searchsorted(fa[s].t.values, np.datetime64(pd.Timestamp(CUT) - pd.Timedelta(days=12))))
        sig_equal(sa[s], sb[s], upto, f"R10 {s}", keys=("entry", "sl", "exit_long"))
    print("look-ahead ok: R10")


def engine_consistency():
    """Managed simulator without management = the engine, on the same entries, stops and time exits."""
    m = RC.market("XAUUSD", start="2014-01-01", end="2016-01-01")
    rng = np.random.default_rng(1)
    idx = np.sort(rng.choice(np.arange(500, m.n - 2000), 400, replace=False))
    idx = np.r_[idx[0], idx[1:][np.diff(idx) > 120]]
    dirs = np.where(rng.random(len(idx)) > 0.5, 1, -1).astype(np.int8)
    a = RC.atr(m.h, m.l, m.c, 14)
    fill = np.where(dirs > 0, m.o[idx] + m.spread[idx] + m.slip / 2, m.o[idx] - m.slip / 2)
    stops = fill - dirs * 2.0 * a[idx]
    hold = np.full(len(idx), 96, np.int64)
    # `hold[t]` after entry bar i means: exit at the open of bar i + 96 (engine: exit_at = i + 96)
    res = sim._managed(m.o, m.h, m.l, m.c, m.spread, m.slip / 2, idx.astype(np.int64), dirs, stops, 0.0,
                       np.full(len(idx), 1e9), hold, len(idx))
    sig = RC.blank(m)
    for t, i in enumerate(idx):
        RC._place(sig, i, int(dirs[t]), stops[t], np.nan, i + 96)
    sig["max_per_day"] = 100
    sig["block"] = np.zeros(m.n, bool)
    ref = run(m, sig, swap=False)
    ref = ref.set_index("e")
    got = pd.Series(res[3], index=res[0])
    both = ref.index.intersection(got.index)
    assert len(both) > 100
    assert np.allclose(ref.loc[both, "gross_r"], got.loc[both], atol=1e-9), "managed vs engine"
    print(f"managed simulator = engine on {len(both)} trades without management")


def managed_hand_cases():
    """Partial at +1R then break-even, hand built."""
    n = 10
    o = np.array([100, 100, 101, 103, 104, 103, 100, 99, 99, 99], float)
    h, l, c = o + 0.5, o - 0.5, o.copy()
    sp = np.zeros(n)
    # long at bar 1 (open 100), stop 98 -> risk 2; +1R = 102: bar 2 high 101.5 < 102; bar 3 high 103.5 -> partial at 102
    h[3] = 103.5
    ent, d, st = np.array([1]), np.array([1], np.int8), np.array([98.0])
    e, x, dd, r, risk, why = sim._managed(o, h, l, c, sp, 0.0, ent, d, st, 0.5, np.array([1e9]), np.array([9]), 1)
    # rest of half: stop at entry 100 (break-even) reached at bar 6 (low 99.5): remaining half out near 100 -> total 0.5*1R + 0.5*0R
    assert abs(r[0] - 0.5) < 0.2, r
    # soft stop: a wick through the stop that closes above it leaves the position open, a close beyond it exits next open
    o2 = np.array([100, 100, 100, 100, 100, 100.0])
    h2 = np.array([101, 101, 101, 101, 101, 101.0])
    l2 = np.array([100, 100, 97.5, 100, 97.1, 100.0])
    c2 = np.array([100.5, 100.5, 100, 100, 97.2, 97.2])
    sig = {"entry": np.array([0, 1, 0, 0, 0, 0], np.int8), "sl": np.array([np.nan, 98.5, np.nan, np.nan, np.nan, np.nan])}
    sig = {k: v for k, v in sig.items()}
    e, x, d, r, why = sim._soft(o2, h2, l2, c2, np.zeros(6), 0.0, sig["entry"], np.full(6, np.nan), np.where(np.isnan(sig["sl"]), 0.0, sig["sl"]),
                                np.full(6, np.nan), np.full(6, 6, np.int64), np.zeros(6, np.bool_), np.zeros(6, np.bool_),
                                np.zeros(6, np.int64), 5, np.zeros(6, np.bool_), 2.0)
    # bar 2 wicks to 97.5 (below 98.5) but closes 100: still open; bar 4 low 97.2 and closes 97.2 (< 98.5): exit at bar 5 open 100
    assert len(e) == 1 and e[0] == 1 and x[0] == 5 and why[0] == 6, (e, x, why)
    print("managed and soft-stop hand cases ok")


def placebo_sane():
    m = RC.market("US100", start="2014-01-01", end="2016-06-01")
    sig, p = RC.nuit(m, RC.RULES_M15["R1 CHALOM_NUIT"][1]), None
    e, r = fast_r(m, sig)
    assert len(e) > 100
    mask = np.ones(m.n, bool)
    pv, means = placebo(m, sig, float(np.mean(r)), mask, draws=20)
    assert 0 < pv <= 1 and len(means) == 20 and np.isfinite(means).all()
    # a placebo of random entries on a driftless rule has a mean close to minus the cost, never a runaway number
    assert abs(np.mean(means)) < 0.6
    print("placebo sane:", round(pv, 2), "mean of draws", round(float(np.mean(means)), 3))


def tables_ok():
    m = RC.market("US100", start="2013-01-01", end="2015-01-01")
    for name, (fn, p, syms, _) in RC.RULES_M15.items():
        sig = fn(m if "US100" in syms or "US500" in syms or True else m, p) if "US100" in syms else None
        if sig is None:
            continue
        tr = run(m, sig)
        if len(tr):
            assert (tr["risk"] > 0).all() and (tr["exit_time"] >= tr["entry_time"]).all(), name
    print("trade tables ok")


if __name__ == "__main__":
    t = time.time()
    engine_consistency()
    managed_hand_cases()
    tables_ok()
    placebo_sane()
    lookahead()
    print("all checks ok, %.0f s" % (time.time() - t))

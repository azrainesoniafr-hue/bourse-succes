"""Exits replayed on fixed entries: stop, target, break-even, trailing, time. Same fills and costs as engine.py.

Entries: fill bar (market order at its open), side, stop distance of the strategy, its own target price.
One position at a time: an entry whose fill bar comes before the previous exit is dropped.
Management, decided on a closed bar and active from the next one (as the bot's validator does):
  1 stop to the entry price once the best price reached 1 R
  2 stop trailing 1 R behind the best price once the best price reached 1 R
"""
import itertools

import numpy as np
import pandas as pd
from numba import njit

STOP_MULT = [0.5, 0.75, 1.0, 1.5, 2.0]
TARGET = [1.0, 1.5, 2.0, 3.0, -1.0, np.nan]          # -1 = the strategy's own target price, NaN = none
MGMT = [0, 1, 2]
TIME = [0, 16, 96]                                     # bars, 0 = none
GRID = [dict(stop=s, target=t, mgmt=g, time=h) for s, t, g, h in itertools.product(STOP_MULT, TARGET, MGMT, TIME)]
BASE = next(i for i, p in enumerate(GRID) if p["stop"] == 1.0 and p["target"] == -1.0 and p["mgmt"] == 0 and p["time"] == 0)
AXES = {"stop": STOP_MULT, "target": TARGET, "mgmt": MGMT, "time": TIME}


@njit(cache=True)
def replay(o, h, l, spread, slip, fill, side, dist, own_tp, hard_end, stop_mult, target, mgmt, tlimit):
    n, m = len(o), len(fill)
    out_e = np.empty(m, np.int64); out_x = np.empty(m, np.int64); out_d = np.empty(m, np.int8)
    out_ep = np.empty(m); out_xp = np.empty(m); out_risk = np.empty(m); out_mae = np.empty(m); out_why = np.empty(m, np.int8)
    out_src = np.empty(m, np.int64)
    half = slip / 2.0
    k = 0
    free_from = 0
    for j in range(m):
        i0 = fill[j]
        if i0 < free_from or i0 >= n:
            continue
        d = side[j]
        ep = o[i0] + spread[i0] + half if d > 0 else o[i0] - half
        risk = stop_mult * dist[j]
        sl = ep - d * risk
        if target == -1.0:
            tp = own_tp[j]
            if not np.isnan(tp) and not ((tp > ep) if d > 0 else (tp < ep)):
                tp = np.nan
        elif np.isnan(target):
            tp = np.nan
        else:
            tp = ep + d * target * risk
        last = i0 + tlimit if tlimit > 0 else n
        if hard_end[j] < last:   # out at the end of its period: no price of the next period counts
            last = hard_end[j]
        best = ep
        mae = 0.0
        xi, xp, why = n - 1, 0.0, 5
        done = False
        for i in range(i0, n):
            if i >= last:           # time exit at the open
                xi = i
                xp = o[i] - half if d > 0 else o[i] + spread[i] + half
                why = 3
                done = True
                break
            if d > 0:
                adverse = ep - l[i]
                hit_sl = l[i] <= sl
                hit_tp = (not np.isnan(tp)) and h[i] >= tp
            else:
                adverse = (h[i] + spread[i]) - ep
                hit_sl = h[i] + spread[i] >= sl
                hit_tp = (not np.isnan(tp)) and l[i] + spread[i] <= tp
            mae_prev = mae
            if adverse > mae:
                mae = adverse
            if hit_sl:
                xi = i
                if d > 0:
                    xp = (min(o[i], sl) if i > i0 else sl) - half
                else:
                    xp = (max(o[i] + spread[i], sl) if i > i0 else sl) + half
                why = 1
                mae = max(mae_prev, d * (ep - xp))   # out at the stop fill, not at the bar's extreme
                done = True
                break
            if hit_tp:
                xi = i
                if d > 0:
                    xp = (max(o[i], tp) if i > i0 else tp) - half
                else:
                    xp = (min(o[i] + spread[i], tp) if i > i0 else tp) + half
                why = 2
                done = True
                break
            # end of bar: management for the next bar
            if d > 0:
                if h[i] > best:
                    best = h[i]
            else:
                if l[i] + spread[i] < best:
                    best = l[i] + spread[i]
            if mgmt > 0 and d * (best - ep) >= risk:
                new = ep if mgmt == 1 else best - d * risk
                if (d > 0 and new > sl) or (d < 0 and new < sl):
                    sl = new
        if not done:
            xi = n - 1
            xp = o[xi] - half if d > 0 else o[xi] + spread[xi] + half
            why = 5
        out_e[k] = i0; out_x[k] = xi; out_d[k] = d; out_ep[k] = ep; out_xp[k] = xp
        out_risk[k] = risk; out_mae[k] = mae; out_why[k] = why; out_src[k] = j
        k += 1
        free_from = xi + 1 if why != 3 else xi
    return out_e[:k], out_x[:k], out_d[:k], out_ep[:k], out_xp[:k], out_risk[:k], out_mae[:k], out_why[:k], out_src[:k]


class Replayer:
    """Fixed entries on one market; run(params) gives the trades in R net of every cost."""

    def __init__(self, m, swap, fill, side, dist, own_tp, cut=None):
        self.m, self.sw = m, swap
        order = np.argsort(fill, kind="stable")
        self.fill = np.asarray(fill, np.int64)[order]
        self.side = np.asarray(side, np.int8)[order]
        self.dist = np.asarray(dist, np.float64)[order]
        self.own_tp = np.asarray(own_tp, np.float64)[order]
        price = m.o[np.minimum(self.fill, m.n - 1)]
        # entries before bar cut are closed at its open at the latest (in-sample trades never see out-of-sample prices)
        self.hard_end = np.where(self.fill < cut, cut, m.n).astype(np.int64) if cut is not None else np.full(len(self.fill), m.n, np.int64)
        self.swap_per_lot = swap.per_lot(np.minimum(self.fill, m.n - 1), self.side, price)

    def run(self, p, spread_mult=1.0, slip_mult=1.0):
        m = self.m
        e, x, d, ep, xp, risk, mae, why, src = replay(
            m.o, m.h, m.l, m.spread * spread_mult, m.slip * slip_mult, self.fill, self.side, self.dist, self.own_tp, self.hard_end,
            float(p["stop"]), float(p["target"]), int(p["mgmt"]), int(p["time"]))
        df = pd.DataFrame({"e": e, "x": x, "dir": d, "entry": ep, "exit": xp, "risk": risk, "mae": mae, "why": why})
        df["gross_r"] = df["dir"] * (df["exit"] - df["entry"]) / df["risk"]
        df["comm_r"] = m.comm_px / df["risk"]
        df["swap_r"] = self.swap_per_lot[src] * self.sw.nights(e, x) * m.usd_to_px / df["risk"]
        df["r"] = df["gross_r"] - df["comm_r"] + df["swap_r"]
        df["mae_r"] = df["mae"] / df["risk"]
        df["entry_time"] = m.t[e]
        df["exit_time"] = m.t[x]
        return df


def neighbours():
    idx = {tuple(p[a] if not (isinstance(p[a], float) and np.isnan(p[a])) else "none" for a in AXES): i for i, p in enumerate(GRID)}
    out = []
    for p in GRID:
        key = [p[a] if not (isinstance(p[a], float) and np.isnan(p[a])) else "none" for a in AXES]
        nb = []
        for ai, (a, vals) in enumerate(AXES.items()):
            vv = ["none" if isinstance(v, float) and np.isnan(v) else v for v in vals]
            pos = vv.index(key[ai])
            for q in (pos - 1, pos + 1):
                if 0 <= q < len(vv):
                    k2 = list(key)
                    k2[ai] = vv[q]
                    nb.append(idx[tuple(k2)])
        out.append(nb)
    return out


def self_check():
    import engine
    t = pd.date_range("2024-01-02 10:00", periods=10, freq="15min")
    m = engine.Market.__new__(engine.Market)
    m.name, m.t, m.n = "EURUSD", t, 10
    m.o = np.ones(10); m.h = np.ones(10); m.l = np.ones(10); m.c = np.ones(10)
    m.h[2] = 1.012
    m.o[3] = m.h[3] = m.l[3] = m.c[3] = 1.005   # bar 3 stays above 1.002
    m.o[4] = m.h[4] = 1.005; m.l[4] = 0.995
    m.spread = np.zeros(10); m.slip = 0.0; m.comm_px = 0.0; m.usd_to_px = 1e-5
    m.day_id = np.zeros(10, dtype=np.int64)

    class NoSwap:
        def per_lot(self, e, d, p):
            return np.zeros(len(e))

        def nights(self, e, x):
            return np.zeros(len(e))

    rp = Replayer(m, NoSwap(), [1], [1], [0.01], [1.02])
    base = dict(stop=1.0, target=-1.0, mgmt=0, time=0)
    # own target 1.02 never reached, low 0.995 above the stop 0.99: out at the end
    assert rp.run(base)["why"].iloc[0] == 5
    # 1 R target 1.01 reached in bar 2 (high 1.012)
    r = rp.run(dict(base, target=1.0))
    assert r["why"].iloc[0] == 2 and abs(r["r"].iloc[0] - 1.0) < 1e-12, r
    # break-even after bar 2 (best 1.012 >= 1 R): bar 4 low 0.995 < 1.0 -> out at the entry price, 0 R
    r = rp.run(dict(base, mgmt=1))
    assert r["why"].iloc[0] == 1 and abs(r["r"].iloc[0]) < 1e-12 and r["x"].iloc[0] == 4, r
    # trailing 1 R behind 1.012 = 1.002: bar 4 low 0.995 hits it at 1.002, +0.2 R
    r = rp.run(dict(base, mgmt=2))
    assert r["why"].iloc[0] == 1 and abs(r["r"].iloc[0] - 0.2) < 1e-9, r
    # half stop 0.995: bar 4 low touches it, -1 R
    r = rp.run(dict(base, stop=0.5))
    assert r["why"].iloc[0] == 1 and abs(r["r"].iloc[0] + 1.0) < 1e-12, r
    # time exit after 2 bars: out at the open of bar 3
    r = rp.run(dict(base, time=2))
    assert r["why"].iloc[0] == 3 and r["x"].iloc[0] == 3, r
    # same trade as engine.run with stop, own target, no time exit
    m.o = np.ones(10); m.h = np.ones(10); m.l = np.ones(10); m.h[2] = 1.012; m.l[4] = 0.995
    sig = {"entry": np.zeros(10, dtype=np.int8), "sl": np.full(10, 0.99), "tp": np.full(10, 1.011),
           "block": np.zeros(10, dtype=bool)}
    sig["entry"][1] = 1
    m.spread = np.full(10, 0.0002); m.slip = 0.0001
    ref = engine.run(m, sig, swap=False)
    ep = 1.0 + 0.0002 + 0.00005
    rp = Replayer(m, NoSwap(), [1], [1], [ep - 0.99], [1.011])
    got = rp.run(base)
    assert abs(got["r"].iloc[0] - ref["r"].iloc[0]) < 1e-9 and got["why"].iloc[0] == ref["why"].iloc[0], (got, ref)
    rp = Replayer(m, NoSwap(), [1], [1], [ep - 0.99], [np.nan], cut=3)
    got = rp.run(dict(base, target=np.nan))
    assert got["why"].iloc[0] == 3 and got["x"].iloc[0] == 3, got
    assert len(GRID) == 270 and GRID[BASE]["target"] == -1.0
    nb = neighbours()
    assert all(len(v) >= 4 for v in nb)
    print("exits checks ok")


if __name__ == "__main__":
    import sys
    sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
    import common  # noqa: F401  (puts the 2026-11-08 study on the path)
    self_check()

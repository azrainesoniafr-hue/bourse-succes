"""Order-flow proxies per M15 bar and the five pre-registered rule families (OF1-OF5). Research only.

Every feature of bar i uses ticks up to the close of bar i; a signal on bar i enters at the open of bar i+1,
its target set from that fill. One position at a time, at most 4 entries a server day, no entry in the
news minutes, in the validator's excluded period (HistData misses half the minutes) or in a bar with fewer
than 5 minutes of quotes. Time exit 16 bars, 32 for the breakout family (fixed while coding, not tuned).
"""
import itertools

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view

import common
import engine
from rules import atr, prev_max, prev_min

START, END = pd.Timestamp("2020-01-02"), pd.Timestamp("2026-02-28")
IS_END = pd.Timestamp("2023-02-20")
VAL_START, VAL_END = pd.Timestamp("2023-07-29"), pd.Timestamp("2024-10-01")
TEST_END = END
EXCLUDED = (pd.Timestamp("2023-02-20"), pd.Timestamp("2023-07-29"))
SYMBOLS = ["EURUSD", "GBPUSD", "USDJPY", "GBPJPY", "XAUUSD", "US100", "US500"]
MAX_PER_DAY = 4


def features(m, name):
    """Order-flow proxies aligned on the bars of market m (NaN / 0 where no quote)."""
    z = np.load(common.HERE / "data" / f"of_m1_{name}.npz")
    t = z["t"]
    keep = (t >= m.t[0].value) & (t < (m.t[-1] + pd.Timedelta(minutes=15)).value)
    t = t[keep]
    g = {k: z[k][keep] for k in ("n", "up", "dn", "ofi", "path", "mc")}
    bucket = t - t % (15 * engine.NS_MIN)
    df = pd.DataFrame({"b": bucket, "n": g["n"], "up": g["up"], "dn": g["dn"], "ofi": g["ofi"], "path": g["path"],
                       "pv": g["mc"] * g["n"], "mins": 1})
    a = df.groupby("b").sum()
    idx = pd.Index(m.t.values.astype("datetime64[ns]").astype(np.int64))
    a = a.reindex(idx)
    q = a["n"].fillna(0).to_numpy()
    up, dn, ofi = (a[k].fillna(0).to_numpy() for k in ("up", "dn", "ofi"))
    path = a["path"].to_numpy()
    with np.errstate(invalid="ignore", divide="ignore"):
        tick_ratio = (up - dn) / (up + dn)
        ofi_ratio = ofi / (2.0 * q)
        eff = np.abs(m.c - m.o) / path
    # rvol: quotes of the bar over the median at the same time of day over the previous 20 days
    day = m.t.normalize()
    slot = m.hour * 4 + m.minute // 15
    piv = pd.DataFrame({"day": day, "slot": slot, "q": q}).pivot_table(index="day", columns="slot", values="q", aggfunc="sum")
    med = piv.rolling(20, min_periods=10).median().shift(1)
    ref = med.stack().reindex(pd.MultiIndex.from_arrays([day, slot])).to_numpy()
    with np.errstate(invalid="ignore", divide="ignore"):
        rvol = q / ref
    # session CVD and tick-volume VWAP, reset at 00:00 server, values at the close of each bar
    did = m.day_id
    cvd_ofi = pd.Series(ofi).groupby(did).cumsum().to_numpy()
    cvd_tick = pd.Series(up - dn).groupby(did).cumsum().to_numpy()
    pv = pd.Series(a["pv"].fillna(0).to_numpy()).groupby(did).cumsum().to_numpy()
    qq = pd.Series(q).groupby(did).cumsum().to_numpy()
    with np.errstate(invalid="ignore", divide="ignore"):
        vwap = np.where(qq > 0, pv / qq, np.nan)
    mins = a["mins"].fillna(0).to_numpy()
    return {"q": q, "up": up, "dn": dn, "ofi": ofi, "tick_ratio": tick_ratio, "ofi_ratio": ofi_ratio, "eff": eff,
            "rvol": rvol, "cvd_ofi": cvd_ofi, "cvd_tick": cvd_tick, "vwap": vwap, "mins": mins,
            "delta_tick": up - dn, "atr": atr(m.h, m.l, m.c, 14)}


def flow_of(F, kind):
    return (F["ofi_ratio"], F["cvd_ofi"], F["ofi"]) if kind == "ofi" else (F["tick_ratio"], F["cvd_tick"], F["delta_tick"])


def base_block(m, F):
    ex = (m.t >= EXCLUDED[0]) & (m.t < EXCLUDED[1])
    return m.news_block() | np.asarray(ex)


def _build(m, F, long_, short_, sl_long, sl_short, rr, hold):
    """Signals decided on bar i -> entries at i+1, stop from bar i, target rr times the risk from the fill."""
    n = m.n
    ok = (F["mins"] >= 5) & np.isfinite(F["atr"])
    long_ = np.nan_to_num(long_, nan=0).astype(bool) & ok & np.isfinite(sl_long)
    short_ = np.nan_to_num(short_, nan=0).astype(bool) & ok & np.isfinite(sl_short)
    both = long_ & short_
    long_, short_ = long_ & ~both, short_ & ~both
    sig = {"entry": np.zeros(n, np.int8), "entry_px": np.full(n, np.nan), "sl": np.full(n, np.nan),
           "tp": np.full(n, np.nan), "exit_at": np.full(n, n, np.int64), "max_per_day": MAX_PER_DAY}
    for mask, d, sl in ((long_, 1, sl_long), (short_, -1, sl_short)):
        i = np.flatnonzero(mask[:-1])
        j = i + 1
        sig["entry"][j] = d
        sig["sl"][j] = sl[i]
        est = m.o[j] + (m.spread[j] if d > 0 else 0.0)
        risk = np.abs(est - sl[i])
        sig["tp"][j] = est + d * rr * risk
        sig["exit_at"][j] = j + hold
    sig["block"] = base_block(m, F)
    return sig


def of1(m, F, p):
    """Delta divergence at an N-bar extreme."""
    fr, _, _ = flow_of(F, p["flow"])
    hi, lo = prev_max(m.h, p["N"]), prev_min(m.l, p["N"])
    short_ = (m.h > hi) & (fr < -p["theta"])
    long_ = (m.l < lo) & (fr > p["theta"])
    if p["inside"]:
        short_ &= m.c < hi
        long_ &= m.c > lo
    a = F["atr"]
    return _build(m, F, long_, short_, m.l - 0.1 * a, m.h + 0.1 * a, p["rr"], 16)


def of2(m, F, p):
    """Absorption: heavy activity, little progress, flow into the extreme, close back in the other half."""
    fr, _, _ = flow_of(F, p["flow"])
    rng = m.h - m.l
    with np.errstate(invalid="ignore", divide="ignore"):
        pos = np.where(rng > 0, (m.c - m.l) / rng, 0.5)
    hot = (F["rvol"] >= p["q"]) & (F["eff"] <= p["e"])
    long_ = hot & (m.l <= prev_min(m.l, p["N"])) & (fr < 0) & (pos > 0.5)
    short_ = hot & (m.h >= prev_max(m.h, p["N"])) & (fr > 0) & (pos < 0.5)
    a = F["atr"]
    return _build(m, F, long_, short_, m.l - 0.1 * a, m.h + 0.1 * a, p["rr"], 16)


def of3(m, F, p):
    """Initiative breakout: activity and one-sided flow closing beyond the N-bar range, in the bar's outer quarter."""
    fr, _, _ = flow_of(F, p["flow"])
    rng = m.h - m.l
    with np.errstate(invalid="ignore", divide="ignore"):
        pos = np.where(rng > 0, (m.c - m.l) / rng, 0.5)
    hot = F["rvol"] >= p["q"]
    long_ = hot & (fr >= p["theta"]) & (m.c > prev_max(m.h, p["N"])) & (pos >= 0.75)
    short_ = hot & (fr <= -p["theta"]) & (m.c < prev_min(m.l, p["N"])) & (pos <= 0.25)
    return _build(m, F, long_, short_, m.l.copy(), m.h.copy(), p["rr"], 32)


def of4(m, F, p):
    """Session CVD + tick VWAP pullback."""
    fr, cvd, _ = flow_of(F, p["flow"])
    vw = F["vwap"]
    above = pd.Series(m.c > vw).shift(1).rolling(p["m"]).sum().to_numpy() == p["m"]
    below = pd.Series(m.c < vw).shift(1).rolling(p["m"]).sum().to_numpy() == p["m"]
    nh = np.r_[m.hour[1:], -1]   # hour of the entry bar
    hours = (nh >= 9) & (nh < 20)
    long_ = above & (m.l <= vw) & (m.c > vw) & (fr > 0) & hours
    short_ = below & (m.h >= vw) & (m.c < vw) & (fr < 0) & hours
    if p["cvd"]:
        long_ &= cvd > 0
        short_ &= cvd < 0
    a = F["atr"]
    return _build(m, F, long_, short_, m.l - p["k"] * a, m.h + p["k"] * a, p["rr"], 16)


def of5(m, F, p):
    """CVD divergence over W bars: a new W-bar high on a smaller rolling flow sum than at the previous high."""
    _, _, raw = flow_of(F, p["flow"])
    W = p["W"]
    n = m.n
    s = pd.Series(raw).rolling(W).sum().to_numpy()
    long_, short_ = np.zeros(n, bool), np.zeros(n, bool)
    if n > W + 1:
        hw = sliding_window_view(m.h, W)[:-1]      # row k = bars k..k+W-1, used for bar i = k+W
        lw = sliding_window_view(m.l, W)[:-1]
        i = np.arange(W, n)
        jh = i - W + np.argmax(hw, axis=1)
        jl = i - W + np.argmin(lw, axis=1)
        short_[i] = (m.h[i] > hw.max(axis=1)) & (s[i] < s[jh])
        long_[i] = (m.l[i] < lw.min(axis=1)) & (s[i] > s[jl])
    a = F["atr"]
    # stop from the fill estimate (next open) at stop_atr ATR: placed at i from the close, the engine measures R from the fill
    return _build(m, F, long_, short_, m.c - p["stop_atr"] * a, m.c + p["stop_atr"] * a, p["rr"], 16)


def _grid(**axes):
    return [dict(zip(axes, v)) for v in itertools.product(*axes.values())]


FAMILIES = {
    "OF1": (of1, _grid(flow=["ofi", "tick"], N=[8, 24, 96], theta=[0.0, 0.05, 0.10], inside=[True, False], rr=[1.0, 2.0])),
    "OF2": (of2, _grid(flow=["ofi", "tick"], q=[1.5, 2.5], e=[0.2, 0.4], N=[8, 24, 96], rr=[1.0, 2.0])),
    "OF3": (of3, _grid(flow=["ofi", "tick"], q=[1.5, 2.5], theta=[0.05, 0.15], N=[8, 24, 96], rr=[1.5, 3.0])),
    "OF4": (of4, _grid(flow=["ofi", "tick"], m=[2, 4], k=[0.5, 1.0], rr=[1.0, 2.0], cvd=[True, False])),
    "OF5": (of5, _grid(flow=["ofi", "tick"], W=[8, 16, 32], rr=[1.0, 2.0], stop_atr=[1.0, 2.0])),
}
N_RULE_SETTINGS = sum(len(g) for _, g in FAMILIES.values())   # 224, plus 3 for OF6


def slice_market(m, k):
    s = engine.Market.__new__(engine.Market)
    s.__dict__.update(m.__dict__)
    for a in ("t", "o", "h", "l", "c", "spread", "hour", "minute", "day_id", "ny_min", "ny_date", "weekday"):
        setattr(s, a, getattr(m, a)[:k])
    s.n = k
    return s


def lookahead_check(name, n_cuts=4):
    """Signals of bars before k must not change when the data stops at k."""
    m = common.market(name, START, END)
    F = features(m, name)
    rng = np.random.default_rng(3)
    cuts = rng.integers(m.n // 4, m.n - 10, n_cuts)
    bad = 0
    for fam, (fn, grid) in FAMILIES.items():
        for p in grid[:: max(1, len(grid) // 6)]:
            full = fn(m, F, p)
            for k in cuts:
                ms = slice_market(m, int(k))
                part = fn(ms, features(ms, name), p)
                # the last entry bar k-1 needs bar k-2 only; compare everything before k-1
                a, b = full["entry"][: k - 1], part["entry"][: k - 1]
                sa, sb = full["sl"][: k - 1], part["sl"][: k - 1]
                if not (np.array_equal(a, b) and np.allclose(np.nan_to_num(sa), np.nan_to_num(sb))):
                    bad += 1
                    print("look-ahead?", fam, p, k, int((a != b).sum()))
    return bad


def self_check():
    t = pd.date_range("2024-01-02 00:00", periods=6, freq="15min")
    m = engine.Market.__new__(engine.Market)
    m.t, m.n = t, 6
    m.o = np.array([1.0, 1.0, 1.0, 1.0, 1.0, 1.0]); m.h = m.o + 0.01; m.l = m.o - 0.01; m.c = m.o.copy()
    m.spread = np.zeros(6); m.hour = t.hour.to_numpy(); m.minute = t.minute.to_numpy()
    m.day_id = np.zeros(6, np.int64); m.ny_min = np.full(6, 300); m.ny_date = (t - pd.Timedelta(hours=7)).normalize()
    F = {"mins": np.full(6, 15.0), "atr": np.full(6, 0.01)}
    long_ = np.array([False, False, True, False, False, False])
    sig = _build(m, F, long_, np.zeros(6, bool), m.l.copy(), m.h.copy(), 2.0, 16)
    # signal on bar 2 -> entry at bar 3, stop = low of bar 2, target 2 R from the open of bar 3
    assert sig["entry"][3] == 1 and sig["entry"].sum() == 1 and sig["sl"][3] == 0.99 and abs(sig["tp"][3] - 1.02) < 1e-12
    assert sig["exit_at"][3] == 19
    assert N_RULE_SETTINGS == 224, N_RULE_SETTINGS
    print("orderflow checks ok")


if __name__ == "__main__":
    import sys
    self_check()
    for s in sys.argv[1:]:
        print(s, "look-ahead mismatches:", lookahead_check(s))

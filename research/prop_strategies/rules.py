"""The 15 preselected strategies as unambiguous rules, with their parameter grids. Research only.

Every strategy reads only bars closed before the entry bar; stop and limit orders fill inside a bar from
levels known before it. `lookahead_check` replays each one on cut data and compares.
Times: server clock (New York + 7 h). London 08:00 = server 10:00, New York 09:30 = server 16:30.
"""
import itertools

import numpy as np
import pandas as pd
from numba import njit

from engine import Market, resample, to_m15

# ── indicators ────────────────────────────────────────────────────────────


def ema(x, n):
    return pd.Series(x).ewm(span=n, adjust=False).mean().to_numpy()


def sma(x, n):
    return pd.Series(x).rolling(n).mean().to_numpy()


def rma(x, n):
    return pd.Series(x).ewm(alpha=1.0 / n, adjust=False).mean().to_numpy()


def atr(h, l, c, n=14):
    pc = np.concatenate([[c[0]], c[:-1]])
    tr = np.maximum(h - l, np.maximum(np.abs(h - pc), np.abs(l - pc)))
    return rma(tr, n)


def rsi(c, n):
    d = np.diff(c, prepend=c[0])
    up, dn = rma(np.maximum(d, 0), n), rma(np.maximum(-d, 0), n)
    return 100 - 100 / (1 + up / np.where(dn == 0, 1e-12, dn))


def adx(h, l, c, n=14):
    ph, pl = np.concatenate([[h[0]], h[:-1]]), np.concatenate([[l[0]], l[:-1]])
    upm, dnm = h - ph, pl - l
    plus = np.where((upm > dnm) & (upm > 0), upm, 0.0)
    minus = np.where((dnm > upm) & (dnm > 0), dnm, 0.0)
    a = atr(h, l, c, n)
    pdi, mdi = 100 * rma(plus, n) / a, 100 * rma(minus, n) / a
    dx = 100 * np.abs(pdi - mdi) / np.where(pdi + mdi == 0, 1e-12, pdi + mdi)
    return rma(dx, n), pdi, mdi


@njit(cache=True)
def _supertrend(h, l, c, a, mult):
    n = len(c)
    trend = np.ones(n, np.int8)
    line = np.empty(n)
    up = (h[0] + l[0]) / 2 - mult * a[0]
    dn = (h[0] + l[0]) / 2 + mult * a[0]
    line[0] = up
    for i in range(1, n):
        mid = (h[i] + l[i]) / 2
        nu, nd = mid - mult * a[i], mid + mult * a[i]
        up = max(nu, up) if c[i - 1] > up else nu
        dn = min(nd, dn) if c[i - 1] < dn else nd
        if trend[i - 1] == 1:
            trend[i] = -1 if c[i] < up else 1
        else:
            trend[i] = 1 if c[i] > dn else -1
        line[i] = up if trend[i] == 1 else dn
    return trend, line


def prev_max(x, n):
    return pd.Series(x).shift(1).rolling(n).max().to_numpy()


def prev_min(x, n):
    return pd.Series(x).shift(1).rolling(n).min().to_numpy()


# ── calendar helpers ──────────────────────────────────────────────────────

def tod(m: Market):
    return m.hour * 60 + m.minute


def index_at(m: Market, minutes: int, ny=False):
    """For each bar, index of the first bar of its own day at or after `minutes` (server or New York clock)."""
    if ny:
        day = ((m.ny_date - pd.Timestamp("2000-01-01")).days).to_numpy().astype(np.int64)
        key = day * 1440 + m.ny_min
    else:
        day = m.day_id
        key = day * 1440 + tod(m)
    return np.searchsorted(key, day * 1440 + minutes, side="left").astype(np.int64)


def daily(m: Market):
    """Server-day bars, and for each M15 bar the row of the previous completed day."""
    b, _ = resample(m, "1D")
    day_of_bar = m.t.normalize()
    row = np.searchsorted(b.index.values, day_of_bar.values, side="left")   # today's row
    return b, row - 1


def blank(m: Market):
    n = m.n
    return {"entry": np.zeros(n, np.int8), "entry_px": np.full(n, np.nan), "sl": np.full(n, np.nan),
            "tp": np.full(n, np.nan), "exit_at": np.full(n, n, np.int64),
            "exit_long": np.zeros(n, np.bool_), "exit_short": np.zeros(n, np.bool_), "max_per_day": 1}


def _place(sig, i, d, sl, tp, exit_at, px=np.nan):
    sig["entry"][i] = d
    sig["sl"][i] = sl
    sig["tp"][i] = tp
    sig["exit_at"][i] = exit_at
    sig["entry_px"][i] = px


def _rr_tp(entry_est, sl, d, rr):
    return np.nan if rr is None else entry_est + d * rr * abs(entry_est - sl)


def _first_touch(m: Market, start, stop, level, d):
    """First bar in [start, stop) whose range reaches `level` (stop order: up for d>0), and its fill price."""
    hi, lo = m.h[start:stop], m.l[start:stop]
    hit = np.flatnonzero(hi >= level) if d > 0 else np.flatnonzero(lo <= level)
    if len(hit) == 0:
        return -1, np.nan
    j = start + hit[0]
    return j, (max(m.o[j], level) if d > 0 else min(m.o[j], level))


# ── strategies ────────────────────────────────────────────────────────────

def silver_bullet(m: Market, p):
    """3-bar FVG completed inside a New York window; limit at the near edge of the gap, stop beyond bar 1."""
    sig = blank(m)
    sig["max_per_day"] = len(p["windows"])
    c_ny = m.ny_min
    win = np.zeros(m.n, bool)
    for w in p["windows"]:
        win |= (c_ny >= w * 60) & (c_ny < w * 60 + 60)
    h, l = m.h, m.l
    for i in np.flatnonzero(win[2:]) + 2:
        end = min(i + 1 + p["wait"], m.n)
        end = min(end, i + 1 + int(np.argmin(win[i + 1:end])) if not win[i + 1:end].all() else end)
        if l[i] > h[i - 2]:          # bullish gap between bar i-2 high and bar i low
            d, level, sl = 1, l[i], l[i - 2]
        elif h[i] < l[i - 2]:        # bearish gap
            d, level, sl = -1, h[i], h[i - 2]
        else:
            continue
        j, fill = _first_touch(m, i + 1, end, level, -d)   # a buy limit fills on the way down
        if j < 0 or sig["entry"][j] != 0:
            continue
        _place(sig, j, d, sl, _rr_tp(fill, sl, d, p["rr"]), min(j + p["hold"], m.n), fill)
    return sig


def turtle_soup(m: Market, p):
    """Break of the previous day's high (low) in a session, then a close back inside: fade it."""
    sig = blank(m)
    b, prev = daily(m)
    ok = prev >= 0
    pdh = np.where(ok, b["h"].to_numpy()[np.maximum(prev, 0)], np.nan)
    pdl = np.where(ok, b["l"].to_numpy()[np.maximum(prev, 0)], np.nan)
    pdr = pdh - pdl
    s0, s1 = p["session"]
    t = m.ny_min
    ses = (t >= s0 * 60) & (t < s1 * 60)
    day = m.day_id
    key = pd.Series(np.where(ses, day, -1))
    run_hi = pd.Series(np.where(ses, m.h, -np.inf)).groupby(key).cummax().to_numpy()
    run_lo = pd.Series(np.where(ses, m.l, np.inf)).groupby(key).cummin().to_numpy()
    pen = p["min_pen"] * pdr
    short = ses & (run_hi > pdh + pen) & (m.c < pdh)
    long_ = ses & (run_lo < pdl - pen) & (m.c > pdl)
    end_of_day = index_at(m, 22 * 60 + 45)
    used = set()
    for i in np.flatnonzero(short | long_):
        if day[i] in used or i + 1 >= m.n or day[i + 1] != day[i]:
            continue
        used.add(day[i])
        d = -1 if short[i] else 1
        sl = run_hi[i] if d < 0 else run_lo[i]
        _place(sig, i + 1, d, sl, _rr_tp(m.c[i], sl, d, p["rr"]), end_of_day[i])
    return sig


def asian_breakout(m: Market, p):
    """Range of [rs, re) server hours, first close beyond it before the cut-off, stop at the far side or mid."""
    sig = blank(m)
    rs, re, cut = p["range"][0] * 60, p["range"][1] * 60, 15 * 60
    t = tod(m)
    day = m.day_id
    in_r = (t >= rs) & (t < re)
    g = pd.DataFrame({"d": day[in_r], "h": m.h[in_r], "l": m.l[in_r]}).groupby("d")
    rh, rl = g["h"].max(), g["l"].min()
    hi = pd.Series(day).map(rh).to_numpy()
    lo = pd.Series(day).map(rl).to_numpy()
    width = hi - lo
    win = (t >= re) & (t < cut)
    buf = p["buffer"] * width
    up = win & (m.c > hi + buf)
    dn = win & (m.c < lo - buf)
    end_of_day = index_at(m, 22 * 60 + 45)
    used = set()
    for i in np.flatnonzero(up | dn):
        if day[i] in used or i + 1 >= m.n or day[i + 1] != day[i] or not width[i] > 0:
            continue
        used.add(day[i])
        d = 1 if up[i] else -1
        sl = (lo[i] if d > 0 else hi[i]) if p["sl"] == "far" else (hi[i] + lo[i]) / 2
        _place(sig, i + 1, d, sl, _rr_tp(m.c[i], sl, d, p["rr"]), end_of_day[i])
    return sig


def ny_orb(m: Market, p):
    """Opening range of the first `or_min` minutes after 09:30 New York; close beyond it until 12:00; out 15:45."""
    sig = blank(m)
    t = m.ny_min
    o0, o1 = 9 * 60 + 30, 9 * 60 + 30 + p["or_min"]
    nyday = ((m.ny_date - pd.Timestamp("2000-01-01")).days).to_numpy()
    in_r = (t >= o0) & (t < o1)
    g = pd.DataFrame({"d": nyday[in_r], "h": m.h[in_r], "l": m.l[in_r]}).groupby("d")
    hi = pd.Series(nyday).map(g["h"].max()).to_numpy()
    lo = pd.Series(nyday).map(g["l"].min()).to_numpy()
    win = (t >= o1) & (t < 12 * 60)
    up, dn = win & (m.c > hi), win & (m.c < lo)
    out = index_at(m, 15 * 60 + 45, ny=True)
    used = set()
    for i in np.flatnonzero(up | dn):
        if nyday[i] in used or i + 1 >= m.n or nyday[i + 1] != nyday[i]:
            continue
        used.add(nyday[i])
        d = 1 if up[i] else -1
        sl = (lo[i] if d > 0 else hi[i]) if p["sl"] == "far" else (hi[i] + lo[i]) / 2
        _place(sig, i + 1, d, sl, _rr_tp(m.c[i], sl, d, p["rr"]), out[i])
    return sig


def _daily_stop_breakout(m: Market, p, levels_fn):
    """Shared by NR7 and Williams: stop orders at two levels of the day, first one filled wins."""
    sig = blank(m)
    b, prev = daily(m)
    start_idx = index_at(m, p["start"] * 60)
    end_of_day = index_at(m, 22 * 60 + 45)
    first_of_day = np.flatnonzero(np.r_[True, m.day_id[1:] != m.day_id[:-1]])
    for i0 in first_of_day:
        k = prev[i0]
        if k < 1:
            continue
        lv = levels_fn(b, k, m.o[i0])
        if lv is None:
            continue
        up, dn, sl_up, sl_dn = lv
        s, e = start_idx[i0], end_of_day[i0]
        if s >= e:
            continue
        ju, fu = _first_touch(m, s, e, up, 1)
        jd, fd = _first_touch(m, s, e, dn, -1)
        if ju < 0 and jd < 0:
            continue
        if jd < 0 or (0 <= ju < jd):
            j, d, fill, sl = ju, 1, fu, sl_up
        elif ju < 0 or jd < ju:
            j, d, fill, sl = jd, -1, fd, sl_dn
        else:
            continue  # both in the same bar: order unknown, skip
        _place(sig, j, d, sl, _rr_tp(fill, sl, d, p["rr"]), e, fill)
    return sig


def nr7(m: Market, p):
    def levels(b, k, day_open):
        h, l = b["h"].to_numpy(), b["l"].to_numpy()
        rng = h - l
        if p["setup"] == "inside":
            ok = h[k] < h[k - 1] and l[k] > l[k - 1]
        else:
            w = 7 if p["setup"] == "nr7" else 4
            ok = k >= w - 1 and rng[k] <= rng[k - w + 1:k + 1].min()
        if not ok:
            return None
        mid = (h[k] + l[k]) / 2
        return (h[k], l[k], l[k] if p["sl"] == "far" else mid, h[k] if p["sl"] == "far" else mid)
    return _daily_stop_breakout(m, p, levels)


def williams_vb(m: Market, p):
    def levels(b, k, day_open):
        rng = b["h"].iloc[k] - b["l"].iloc[k]
        up, dn = day_open + p["k"] * rng, day_open - p["k"] * rng
        if p["sl"] == "open":
            return up, dn, day_open, day_open
        return up, dn, up - 0.5 * rng, dn + 0.5 * rng
    return _daily_stop_breakout(m, p, levels)


def _htf(m, tf):
    b, nxt = resample(m, tf)
    return b, nxt, b["o"].to_numpy(), b["h"].to_numpy(), b["l"].to_numpy(), b["c"].to_numpy()


def _htf_entries(m, sig, nxt, k_idx, dirs, sls, tps, hold_bars=None, max_per_day=2):
    sig["max_per_day"] = max_per_day
    for k, d, sl, tp in zip(k_idx, dirs, sls, tps):
        i = nxt[k]
        if i >= m.n or sig["entry"][i] != 0 or not np.isfinite(sl):
            continue
        _place(sig, i, d, sl, tp, m.n if hold_bars is None else min(i + hold_bars, m.n))
    return sig


def ema_cross_adx(m: Market, p):
    sig = blank(m)
    b, nxt, o, h, l, c = _htf(m, "1h")
    f, s = ema(c, p["fast"]), ema(c, p["slow"])
    a = atr(h, l, c, 14)
    ax, _, _ = adx(h, l, c, 14)
    cross_up = (f > s) & (np.roll(f, 1) <= np.roll(s, 1))
    cross_dn = (f < s) & (np.roll(f, 1) >= np.roll(s, 1))
    cross_up[: p["slow"]] = cross_dn[: p["slow"]] = False
    ok = ax >= p["adx"]
    ks = np.flatnonzero((cross_up | cross_dn) & ok)
    d = np.where(cross_up[ks], 1, -1)
    sl = c[ks] - d * p["sl_atr"] * a[ks]
    tp = np.array([_rr_tp(c[k], s_, dd, p["rr"]) for k, s_, dd in zip(ks, sl, d)])
    _htf_entries(m, sig, nxt, ks, d, sl, tp)
    if p["rr"] is None:   # exit on the opposite cross
        sig["exit_long"] = to_m15(m.n, nxt, cross_dn).astype(bool)
        sig["exit_short"] = to_m15(m.n, nxt, cross_up).astype(bool)
    return sig


def holy_grail(m: Market, p):
    """ADX(14) above a level, first touch of the EMA 20 in the trend; stop order beyond the touch bar."""
    sig = blank(m)
    sig["max_per_day"] = 2
    b, nxt, o, h, l, c = _htf(m, p["tf"])
    e20 = ema(c, 20)
    ax, pdi, mdi = adx(h, l, c, 14)
    up_trend = (ax > p["adx"]) & (pdi > mdi) & (l <= e20) & (c > e20 * 0.0 + l)  # bar touched the EMA
    dn_trend = (ax > p["adx"]) & (mdi > pdi) & (h >= e20)
    swing_hi, swing_lo = prev_max(h, 20), prev_min(l, 20)
    for k in np.flatnonzero(up_trend | dn_trend):
        if k + 1 >= len(nxt) or k < 30:
            continue
        s, e = nxt[k], nxt[k + 1] if k + 1 < len(nxt) else m.n
        e = min(e, m.n)
        if s >= m.n:
            continue
        d = 1 if up_trend[k] else -1
        level = h[k] if d > 0 else l[k]
        sl = l[k] if d > 0 else h[k]
        j, fill = _first_touch(m, s, e, level, d)
        if j < 0 or sig["entry"][j] != 0:
            continue
        tp = (swing_hi[k] if d > 0 else swing_lo[k]) if p["rr"] == "swing" else _rr_tp(fill, sl, d, p["rr"])
        if not np.isfinite(tp) or (tp - fill) * d <= 0:
            continue
        _place(sig, j, d, sl, tp, m.n, fill)
    return sig


def donchian(m: Market, p):
    sig = blank(m)
    b, nxt, o, h, l, c = _htf(m, p["tf"])
    n = p["n"]
    up, dn = c > prev_max(h, n), c < prev_min(l, n)
    a = atr(h, l, c, 20)
    ks = np.flatnonzero(up | dn)
    d = np.where(up[ks], 1, -1)
    sl = c[ks] - d * p["sl_atr"] * a[ks]
    _htf_entries(m, sig, nxt, ks, d, sl, np.full(len(ks), np.nan))
    x = n // 2
    sig["exit_long"] = to_m15(m.n, nxt, c < prev_min(l, x)).astype(bool)
    sig["exit_short"] = to_m15(m.n, nxt, c > prev_max(h, x)).astype(bool)
    return sig


def supertrend(m: Market, p):
    sig = blank(m)
    b, nxt, o, h, l, c = _htf(m, p["tf"])
    tr, line = _supertrend(h, l, c, atr(h, l, c, p["atr"]), float(p["mult"]))
    flip = np.r_[False, tr[1:] != tr[:-1]]
    ks = np.flatnonzero(flip)
    _htf_entries(m, sig, nxt, ks, tr[ks].astype(int), line[ks], np.full(len(ks), np.nan))
    sig["exit_long"] = to_m15(m.n, nxt, flip & (tr == -1)).astype(bool)
    sig["exit_short"] = to_m15(m.n, nxt, flip & (tr == 1)).astype(bool)
    return sig


def rsi2(m: Market, p):
    sig = blank(m)
    b, nxt, o, h, l, c = _htf(m, p["tf"])
    r = rsi(c, 2)
    s200, s5 = sma(c, 200), sma(c, 5)
    a = atr(h, l, c, 14)
    lo = (r < p["thr"]) & (c > s200)
    sh = (r > 100 - p["thr"]) & (c < s200) & (p["sides"] == "both")
    ks = np.flatnonzero(lo | sh)
    d = np.where(lo[ks], 1, -1)
    sl = c[ks] - d * p["sl_atr"] * a[ks]
    hold = 10 * (96 if p["tf"] == "1D" else 4)   # 10 bars of the timeframe, in M15 bars
    _htf_entries(m, sig, nxt, ks, d, sl, np.full(len(ks), np.nan), hold_bars=hold)
    sig["exit_long"] = to_m15(m.n, nxt, c > s5).astype(bool)
    sig["exit_short"] = to_m15(m.n, nxt, c < s5).astype(bool)
    return sig


def bollinger_mr(m: Market, p):
    sig = blank(m)
    if p["tf"] == "15min":
        h, l, c = m.h, m.l, m.c
        nxt = np.arange(1, m.n + 1)
        hours = m.hour
    else:
        b, nxt, o, h, l, c = _htf(m, p["tf"])
        hours = b.index.hour.to_numpy()
    mid, sd = sma(c, p["n"]), pd.Series(c).rolling(p["n"]).std().to_numpy()
    lower, upper = mid - p["k"] * sd, mid + p["k"] * sd
    a = atr(h, l, c, 14)
    pc = np.roll(c, 1)
    lo = (pc < np.roll(lower, 1)) & (c > lower)
    sh = (pc > np.roll(upper, 1)) & (c < upper)
    if p["session"] == "asia":
        keep = (hours >= 1) & (hours < 9)
        lo &= keep
        sh &= keep
    ks = np.flatnonzero(lo | sh)
    ks = ks[ks > p["n"]]
    d = np.where(lo[ks], 1, -1)
    sl = c[ks] - d * p["sl_atr"] * a[ks]
    _htf_entries(m, sig, nxt, ks, d, sl, np.full(len(ks), np.nan), hold_bars=96, max_per_day=3)
    sig["exit_long"] = to_m15(m.n, nxt, c >= mid).astype(bool)
    sig["exit_short"] = to_m15(m.n, nxt, c <= mid).astype(bool)
    return sig


def ibs(m: Market, p):
    """Daily internal bar strength (C-L)/(H-L): buy weak closes, out at the next close or IBS > 0.8."""
    sig = blank(m)
    b, nxt, o, h, l, c = _htf(m, "1D")
    x = (c - l) / np.where(h - l == 0, np.nan, h - l)
    a = atr(h, l, c, 14)
    lo = x < p["thr"]
    sh = (x > 1 - p["thr"]) & (p["sides"] == "both")
    ks = np.flatnonzero(lo | sh)
    d = np.where(lo[ks], 1, -1)
    sl = c[ks] - d * p["sl_atr"] * a[ks]
    hold = 96 if p["exit"] == "next" else 5 * 96
    _htf_entries(m, sig, nxt, ks, d, sl, np.full(len(ks), np.nan), hold_bars=hold, max_per_day=1)
    if p["exit"] == "ibs":
        sig["exit_long"] = to_m15(m.n, nxt, x > 0.8).astype(bool)
        sig["exit_short"] = to_m15(m.n, nxt, x < 0.2).astype(bool)
    return sig


def night_mr(m: Market, p):
    """Asian-session fade of M15 closes outside the Bollinger band, out at the mean or the window's end."""
    sig = blank(m)
    sig["max_per_day"] = 3
    c = m.c
    mid, sd = sma(c, p["n"]), pd.Series(c).rolling(p["n"]).std().to_numpy()
    a = atr(m.h, m.l, c, 14)
    w0, w1 = p["window"]
    win = (m.hour >= w0) & (m.hour < w1)
    lo, sh = win & (c < mid - p["k"] * sd), win & (c > mid + p["k"] * sd)
    out = index_at(m, w1 * 60)
    for i in np.flatnonzero(lo | sh):
        if i + 1 >= m.n or sig["entry"][i + 1] != 0 or out[i] <= i + 1:
            continue
        d = 1 if lo[i] else -1
        _place(sig, i + 1, d, c[i] - d * p["sl_atr"] * a[i], np.nan, out[i])
    sig["exit_long"] = np.r_[False, (c >= mid)[:-1]]
    sig["exit_short"] = np.r_[False, (c <= mid)[:-1]]
    return sig


def ttm_squeeze(m: Market, p):
    sig = blank(m)
    b, nxt, o, h, l, c = _htf(m, p["tf"])
    mid, sd = sma(c, 20), pd.Series(c).rolling(20).std().to_numpy()
    a20 = atr(h, l, c, 20)
    on = (mid + 2 * sd < ema(c, 20) + p["kc"] * a20) & (mid - 2 * sd > ema(c, 20) - p["kc"] * a20)
    fire = np.r_[False, on[:-1] & ~on[1:]]
    mom = c - (prev_max(h, 20) + prev_min(l, 20) + 2 * mid) / 4
    ks = np.flatnonzero(fire & np.isfinite(mom) & (mom != 0))
    d = np.sign(mom[ks]).astype(int)
    a = atr(h, l, c, 14)
    sl = c[ks] - d * p["sl_atr"] * a[ks]
    tp = np.array([_rr_tp(c[k], s_, dd, p["rr"]) for k, s_, dd in zip(ks, sl, d)])
    _htf_entries(m, sig, nxt, ks, d, sl, tp)
    if p["rr"] is None:
        turn = np.sign(mom)
        sig["exit_long"] = to_m15(m.n, nxt, turn < 0).astype(bool)
        sig["exit_short"] = to_m15(m.n, nxt, turn > 0).astype(bool)
    return sig


# ── registry and grids ────────────────────────────────────────────────────

def grid(**axes):
    keys = list(axes)
    return [dict(zip(keys, v)) for v in itertools.product(*axes.values())]


STRATEGIES = {
    "silver_bullet": (silver_bullet, grid(windows=[(3,), (10,), (14,), (3, 10, 14)], rr=[1.5, 2.0, 3.0], wait=[4], hold=[8, 16])),
    "turtle_soup": (turtle_soup, grid(session=[(3, 6), (8, 11)], rr=[1.5, 2.0, 3.0], min_pen=[0.0, 0.1])),
    "asian_breakout": (asian_breakout, grid(range=[(1, 8), (3, 8), (3, 10)], buffer=[0.0, 0.1], rr=[1.5, 2.0, 3.0], sl=["far", "mid"])),
    "ny_orb": (ny_orb, grid(or_min=[15, 30, 60], sl=["far", "mid"], rr=[1.0, 2.0, 3.0, None])),
    "nr7": (nr7, grid(setup=["nr7", "nr4", "inside"], sl=["far", "mid"], rr=[1.0, 2.0, None], start=[1, 9])),
    "williams_vb": (williams_vb, grid(k=[0.3, 0.5, 0.7], sl=["open", "half"], rr=[1.5, 3.0, None], start=[1, 10])),
    "ema_cross_adx": (ema_cross_adx, grid(fast=[10, 20, 34], slow=[50, 100, 200], adx=[0, 22], sl_atr=[2.0], rr=[2.0, None])),
    "holy_grail": (holy_grail, grid(adx=[25, 30, 35], rr=[1.5, 2.0, 3.0, "swing"], tf=["1h", "4h"])),
    "donchian": (donchian, grid(n=[20, 55, 100], sl_atr=[2.0, 3.0], tf=["1h", "4h"])),
    "supertrend": (supertrend, grid(atr=[10, 14], mult=[2.0, 3.0, 4.0], tf=["1h", "4h"])),
    "rsi2": (rsi2, grid(tf=["1h", "1D"], thr=[5, 10, 20], sl_atr=[2.0, 3.0], sides=["both"])),
    "bollinger_mr": (bollinger_mr, grid(tf=["15min", "1h"], n=[20, 50], k=[2.0, 2.5], sl_atr=[1.5, 2.5], session=["all", "asia"])),
    "ibs": (ibs, grid(thr=[0.1, 0.2, 0.3], exit=["next", "ibs"], sl_atr=[2.0, 3.0], sides=["long", "both"])),
    "night_mr": (night_mr, grid(n=[20, 50], k=[2.0, 2.5], sl_atr=[2.0, 3.0], window=[(1, 7), (1, 9)])),
    "ttm_squeeze": (ttm_squeeze, grid(kc=[1.0, 1.5, 2.0], sl_atr=[1.5, 2.5], rr=[2.0, 3.0, None], tf=["1h", "4h"])),
}


def lookahead_check(symbol="EURUSD", start="2021-01-01", end="2022-07-01", cut="2022-01-15"):
    """Signals on data cut at `cut` must equal those on the full data for every bar before the cut."""
    full = Market(symbol, start, end)
    part = Market(symbol, start, cut)
    k = part.n - 2
    bad = []
    for name, (fn, params) in STRATEGIES.items():
        for p in (params[0], params[-1]):
            a, b = fn(full, p), fn(part, p)
            for key in ("entry", "entry_px", "sl", "tp"):
                x, y = a[key][:k], b[key][:k]
                same = np.array_equal(x, y) if key == "entry" else np.allclose(x, y, equal_nan=True)
                if not same:
                    bad.append((name, key, p))
    assert not bad, bad
    print(f"look-ahead check ok on {len(STRATEGIES)} strategies x 2 parameter sets ({symbol} {start} to {end}, cut {cut})")


if __name__ == "__main__":
    print({k: len(v[1]) for k, v in STRATEGIES.items()}, "total", sum(len(v[1]) for v in STRATEGIES.values()))
    lookahead_check()

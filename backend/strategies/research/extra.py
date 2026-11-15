"""Copies of the 3 US100 leads (research/prop_strategies/leads.py) and the 4 published M1 scalping rules
(research/prop_strategies/scalp.py), 2026-11-15, for the bot's paper accounts.

Code unchanged except: formed_orb and vwap_trend take `src`, a longer M15 history for their daily
indicators (the bot fetches about 2 000 M1 bars, not the 200 sessions a 200-day average needs). The cash
session of M15 bars has the same open, high, low and close as that of M1 bars.
"""
import numpy as np
import pandas as pd

from .market import FOMC, Market, resample
from .rules import _place, atr, blank, ema, index_at, rsi, sma, tod

CP = np.arange(600, 931, 30)                 # checkpoints 10:00 ... 15:30 New York, in minutes
OPEN, SHUT, FLAT = 600, 1320, 1380          # server minutes: entries 10:00 to 21:59, flat at 23:00


def rth_daily(m: Market):
    """Cash-session bars (09:30-16:00 New York); per base bar, the row of the last session closed before it."""
    rth = (m.ny_min >= 570) & (m.ny_min < 960)
    g = pd.DataFrame({"o": m.o[rth], "h": m.h[rth], "l": m.l[rth], "c": m.c[rth], "m": m.ny_min[rth]},
                     index=m.ny_date[rth]).groupby(level=0)
    b = pd.DataFrame({"o": g["o"].first(), "h": g["h"].max(), "l": g["l"].min(), "c": g["c"].last(),
                      "first_min": g["m"].min()})
    ny_t = (m.t - pd.Timedelta(hours=7)).values
    last = np.searchsorted((b.index + pd.Timedelta(hours=16)).values, ny_t, side="right") - 1
    return b, last


def session_exit(m: Market, minute: int):
    """Per bar, the first bar at or after `minute` New York on its own date; on a session that ends early
    (exchange half day, no such bar), the last cash-session bar of that date. Never a later day."""
    out = np.minimum(index_at(m, minute, ny=True), m.n - 1)
    date = m.ny_date.values
    rth = (m.ny_min >= 570) & (m.ny_min < 960)
    last_rth = pd.Series(np.where(rth, np.arange(m.n), -1)).groupby(date).transform("max").to_numpy()
    return np.where(date[out] == date, out, last_rth)


def _daily_ind(b):
    h, l, c = b["h"].to_numpy(), b["l"].to_numpy(), b["c"].to_numpy()
    return atr(h, l, c, 14), sma(c, 200), c


def rth_daily_from(m: Market, src: Market):
    """rth_daily of the longer history `src`, with `last` (last session closed before each bar) for the bars of m."""
    b, _ = rth_daily(src)
    ny_t = (m.t - pd.Timedelta(hours=7)).values
    last = np.searchsorted((b.index + pd.Timedelta(hours=16)).values, ny_t, side="right") - 1
    return b, last


def noise_area(m: Market):
    """L1. Long above the upper noise band, short below the lower one, read every 30 min; flat at 16:00."""
    sig = blank(m)
    sig["max_per_day"] = len(CP) + 1
    b, last = rth_daily(m)
    a14, _, c = _daily_ind(b)
    row = b.index.get_indexer(m.ny_date)
    step = int(np.median(np.diff(m.ny_min[:200]) % 1440))          # bar length in minutes
    ends = m.ny_min + step
    price = np.full((len(b), len(CP)), np.nan)                     # price at each checkpoint = close of the bar ending there
    at_end = np.isin(ends, CP) & (row >= 0)
    price[row[at_end], (ends[at_end] - 600) // 30] = m.c[at_end]
    opn = np.where(b["first_min"].to_numpy() == 570, b["o"].to_numpy(), np.nan)   # a session without its 09:30 bar is skipped
    move = np.abs(price / opn[:, None] - 1)
    # 14 previous sessions; 10 are enough when a few checkpoint bars are missing in the file
    sigma = pd.DataFrame(move).shift(1).rolling(14, min_periods=10).mean().to_numpy()
    prevc = np.r_[np.nan, c[:-1]]
    ub = np.maximum(opn, prevc)[:, None] * (1 + sigma)
    lb = np.minimum(opn, prevc)[:, None] * (1 - sigma)
    want = np.where(price > ub, 1, np.where(price < lb, -1, 0))
    out = session_exit(m, 960)
    sig["_ub"], sig["_lb"] = np.full(m.n, np.nan), np.full(m.n, np.nan)
    for i in np.flatnonzero(np.isin(m.ny_min, CP) & (row >= 0)):
        j = (m.ny_min[i] - 600) // 30
        w = want[row[i], j]
        sig["_ub"][i], sig["_lb"][i] = ub[row[i], j], lb[row[i], j]
        sig["exit_long"][i] = w != 1
        sig["exit_short"][i] = w != -1
        k = last[i]
        if w == 0 or k < 14 or out[i] <= i:
            continue
        fill = m.o[i] + m.spread[i] + m.slip / 2 if w > 0 else m.o[i] - m.slip / 2
        _place(sig, i, w, fill - w * 0.5 * a14[k], np.nan, out[i])
    return sig


def formed_orb(m: Market, src=None):
    """L2, M1 bars. First 5 minutes close up, previous close above its 200-day average: long 09:35 to 15:55."""
    sig = blank(m)
    sig["block"] = np.zeros(m.n, dtype=bool)        # the 09:35 entry is never within 2 min of 08:30, 10:00 or 14:00
    b, last = rth_daily(m) if src is None else rth_daily_from(m, src)
    a14, s200, c = _daily_ind(b)
    out = session_exit(m, 955)
    for i in np.flatnonzero(m.ny_min == 575):
        k = last[i]
        if i < 5 or m.ny_min[i - 5] != 570 or m.day_id[i - 5] != m.day_id[i] or k < 199 or out[i] <= i:
            continue
        if not (c[k] > s200[k] and m.c[i - 1] > m.o[i - 5]):
            continue
        fill = m.o[i] + m.spread[i] + m.slip / 2
        _place(sig, i, 1, fill - 0.05 * a14[k], np.nan, out[i])
    return sig


def overnight(m: Market):
    """L3. Sunday, Tuesday, Wednesday, Thursday 18:00 New York, last close above its 200-day average: long to 09:30."""
    sig = blank(m)
    b, last = rth_daily(m)
    a14, s200, c = _daily_ind(b)
    ny_t = m.t - pd.Timedelta(hours=7)
    evening = m.ny_min >= 1080
    first = evening & np.r_[True, (m.ny_date[1:] != m.ny_date[:-1]) | ~evening[:-1]]
    wd = ny_t.dayofweek.to_numpy()
    out = np.searchsorted(ny_t.values, (m.ny_date + pd.Timedelta(days=1, hours=9, minutes=30)).values, side="left")
    for i in np.flatnonzero(first & (m.ny_min <= 1110) & np.isin(wd, (6, 1, 2, 3))):
        k = last[i]
        if k < 199 or not c[k] > s200[k] or out[i] >= m.n:
            continue
        if ny_t[out[i]] > m.ny_date[i] + pd.Timedelta(days=1, hours=16):   # no session the next day (holiday): no entry
            continue
        fill = m.o[i] + m.spread[i] + m.slip / 2
        _place(sig, i, 1, fill - 0.5 * a14[k], np.nan, out[i])
    return sig


def news_block(m: Market):
    """M1 version of the study's block: no entry within 2 min of 08:30 or 10:00 New York, or 14:00 on FOMC days."""
    near = lambda x: np.abs(m.ny_min - x) <= 2  # noqa: E731
    fomc = np.isin(m.ny_date.values.astype("datetime64[D]"), np.array(FOMC, dtype="datetime64[D]"))
    return near(510) | near(600) | (fomc & near(840))


def day_end(m: Market, minute: int):
    """Per bar, the first bar of its server day at or after `minute`; without one, that day's last bar."""
    out = np.minimum(index_at(m, minute), m.n - 1)
    return np.where(m.day_id[out] == m.day_id, out, out - 1)


def _start(m: Market):
    sig = blank(m)
    sig["max_per_day"], sig["block"] = 10_000, news_block(m)
    return sig


def _fill(m: Market, d):
    return np.where(d > 0, m.o + m.spread + m.slip / 2, m.o - m.slip / 2)


def vwap_trend(m: Market, src=None):
    """S1, cash-session M1 bars. Long above the session's average price, short below, read at every close."""
    assert ((m.ny_min >= 570) & (m.ny_min < 960)).all(), "cash-session bars only"
    sig = _start(m)
    b, last = rth_daily(m) if src is None else rth_daily_from(m, src)
    a14 = _daily_ind(b)[0]
    date = m.ny_date.values
    g = pd.Series((m.h + m.l + m.c) / 3).groupby(date)
    vwap = (g.cumsum() / (g.cumcount() + 1)).to_numpy()              # equal weights: the CFD has no volume
    side = pd.Series(np.sign(m.c - vwap)).replace(0, np.nan).groupby(date).ffill().fillna(0).to_numpy()
    prev_same = np.r_[False, date[1:] == date[:-1]]
    want = np.where(prev_same, np.r_[0, side[:-1]], 0).astype(np.int8)    # decided on the bar closed before
    out = session_exit(m, 960)
    ok = (m.ny_min >= 571) & (m.ny_min <= 958) & (want != 0) & (last >= 14) & (out > np.arange(m.n))
    sig["entry"] = np.where(ok, want, 0).astype(np.int8)
    sig["sl"] = _fill(m, want) - want * a14[np.maximum(last, 0)]
    sig["exit_at"], sig["exit_long"], sig["exit_short"] = out, want != 1, want != -1
    sig["_vwap"] = vwap
    return sig


def orb5(m: Market):
    """S2, cash-session M1 bars. Direction of the first five minutes, stop at their extreme, target 10 R."""
    sig = _start(m)
    sig["max_per_day"] = 1
    out = session_exit(m, 960)
    for i in np.flatnonzero(m.ny_min == 575):
        if i < 5 or m.ny_min[i - 5] != 570 or m.day_id[i - 5] != m.day_id[i] or out[i] <= i:
            continue
        d = int(np.sign(m.c[i - 1] - m.o[i - 5]))
        if d == 0:
            continue
        fill = m.o[i] + m.spread[i] + m.slip / 2 if d > 0 else m.o[i] - m.slip / 2
        sl = m.l[i - 5:i].min() if d > 0 else m.h[i - 5:i].max()
        risk = d * (fill - sl)
        if risk > 0:
            sig["entry"][i], sig["sl"][i], sig["tp"][i], sig["exit_at"][i] = d, sl, fill + d * 10 * risk, out[i]
    return sig


def stoch_k(m: Market):
    lo5 = pd.Series(m.l).rolling(5).min().to_numpy()
    hi5 = pd.Series(m.h).rolling(5).max().to_numpy()
    rng = hi5 - lo5
    raw = np.where(rng > 0, 100 * (m.c - lo5) / np.where(rng > 0, rng, 1.0), 50.0)
    return pd.Series(raw).rolling(3).mean().to_numpy(), lo5, hi5


def ema_stoch(m: Market):
    """S3, full-day M1 bars. Pullback to the 50 EMA in the direction of EMA50 vs EMA100, stochastic leaving 20 / 80."""
    sig = _start(m)
    e50, e100 = ema(m.c, 50), ema(m.c, 100)
    k, lo5, hi5 = stoch_k(m)
    kp = np.r_[np.nan, k[:-1]]
    back_l = pd.Series((m.l <= e50).astype(float)).rolling(5).max().to_numpy() > 0
    back_s = pd.Series((m.h >= e50).astype(float)).rolling(5).max().to_numpy() > 0
    s = np.where((e50 > e100) & back_l & (kp < 20) & (k >= 20), 1,
                 np.where((e50 < e100) & back_s & (kp > 80) & (k <= 80), -1, 0))
    prev = lambda x: np.r_[x[:1] * 0, x[:-1]]  # noqa: E731     the signal bar is the one before the entry bar
    d, i, t = prev(s), np.arange(m.n), tod(m)
    fresh = np.r_[False, np.diff(m.t.values) <= np.timedelta64(5, "m")]
    out = day_end(m, FLAT)
    ok = (d != 0) & fresh & (t >= OPEN) & (t < SHUT) & (out > i) & (i >= 200)
    ref = prev(m.c)
    buf, tgt = (3 * m.pip, 10 * m.pip) if m.name == "EURUSD" else (0.00027 * ref, 0.0009 * ref)
    sig["entry"] = np.where(ok, d, 0).astype(np.int8)
    sig["sl"] = np.where(d > 0, prev(lo5) - buf, prev(hi5) + buf)
    sig["tp"] = _fill(m, d) + d * tgt
    sig["exit_at"] = out
    sig["_k"] = k
    return sig


def ema_rsi(m: Market):
    """S4, M5 bars built from M1. EMA9 crossing EMA21 with RSI14 on the same side of 50; out on the opposite cross."""
    sig = _start(m)
    b, nxt = resample(m, "5min")
    c = b["c"].to_numpy()
    above = ema(c, 9) > ema(c, 21)
    up = np.r_[False, above[1:] & ~above[:-1]]
    dn = np.r_[False, ~above[1:] & above[:-1]]
    r = rsi(c, 14)
    d5 = np.where(up & (r > 50), 1, np.where(dn & (r < 50), -1, 0))
    lo10, hi10 = b["l"].rolling(10).min().to_numpy(), b["h"].rolling(10).max().to_numpy()
    row = np.flatnonzero((nxt < m.n) & (np.arange(len(b)) >= 50))
    i = nxt[row]
    sig["exit_long"][i[dn[row]]] = True
    sig["exit_short"][i[up[row]]] = True
    out, t = day_end(m, FLAT), tod(m)
    fresh = m.t.values[i] - (b.index.values[row] + np.timedelta64(5, "m")) <= np.timedelta64(5, "m")
    keep = (d5[row] != 0) & fresh & (t[i] >= OPEN) & (t[i] < SHUT) & (out[i] > i)
    i, row = i[keep], row[keep]
    d = d5[row]
    fill = np.where(d > 0, m.o[i] + m.spread[i] + m.slip / 2, m.o[i] - m.slip / 2)
    sl = np.where(d > 0, lo10[row], hi10[row])
    risk = d * (fill - sl)
    g = risk > 0
    sig["entry"][i[g]], sig["sl"][i[g]], sig["tp"][i[g]] = d[g], sl[g], (fill + d * 2 * risk)[g]
    sig["exit_at"] = out
    sig["_m5"] = (b, nxt, above, r)
    return sig

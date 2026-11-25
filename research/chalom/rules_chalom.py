"""Rules R1 to R10 of PLAN.md as entries, stops and exits for the research engine. Research only, nothing is wired to the bot.

Every rule returns a `sig` (see prop_strategies/engine.py) from bars closed before the entry bar. Existing
strategies are read nowhere here: these are new rules, each carrying "Chalom" in its name.
"""
import copy
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "prop_strategies"))
from engine import Market, resample, to_m15  # noqa: E402
from leads import rth_daily  # noqa: E402
from rules import adx, atr, blank, ema, index_at, prev_max, prev_min, rma, rsi, sma, _place  # noqa: E402

S9 = ["EURUSD", "GBPUSD", "USDJPY", "EURJPY", "GBPJPY", "XAUUSD", "XAGUSD", "US100", "US500"]
IDX = ["US100", "US500"]
PROP = {"US100", "US500", "US30", "XAUUSD", "XAGUSD"}      # costs scaled by price on these


REFS = json.load(open(HERE / "refs.json"))               # mean close 2025-10 to 2026-10 (refs.py), scales costs only


def scaled(m: Market, ref: float):
    """Today's cost in proportion of the price (same as leads.proportional, with a fixed reference)."""
    m2 = copy.copy(m)
    m2.spread = (m.spread + m.slip) * m.c / ref
    m2.slip = 0.0
    return m2


def market(sym, tf="M15", start=None, end=None, prop=None):
    m = Market(sym, start, end, tf)
    return scaled(m, REFS[sym]) if (sym in PROP if prop is None else prop) else m


def ny_key(m):
    d = ((m.ny_date - pd.Timestamp("2000-01-01")).days).to_numpy().astype(np.int64)
    return d * 1440 + m.ny_min, d


def last_closed(times, starts, step):
    """Row of the last bar (opening at `starts`, length `step`) already closed at each time of `times` (-1 = none)."""
    return np.searchsorted((starts + step).values, np.asarray(times).astype("datetime64[ns]"), side="right") - 1


def ramp(x, n):
    """Value n bars before, NaN-safe comparisons come from the NaN (False)."""
    return np.concatenate([np.full(n, np.nan), x[:-n]]) if n else x


# ── R1 ────────────────────────────────────────────────────────────────────

def nuit(m: Market, p):
    sig = blank(m)
    b, last = rth_daily(m)
    a14 = atr(b["h"].to_numpy(), b["l"].to_numpy(), b["c"].to_numpy(), 14)
    cc = b["c"].to_numpy()
    e = ema(cc, p["ema"])
    al = 2.0 / (p["ema"] + 1)
    s = sma(cc, p["sma"])
    key, dord = ny_key(m)
    wd = m.ny_date.weekday.to_numpy()
    dates = b.index
    sess = ((dates - pd.Timestamp("2000-01-01")).days).to_numpy()
    for i in np.flatnonzero((m.ny_min == 900) & (wd <= 3)):
        k = last[i]
        if k < p["sma"] + 2 or m.ny_min[i - 1] != 885 or dord[i - 1] != dord[i]:
            continue
        prov = m.c[i - 1]
        e_today = e[k] + al * (prov - e[k])
        s_today = (np.sum(cc[k - p["sma"] + 2:k + 1]) + prov) / p["sma"]
        if not (prov > e_today > s_today and e_today > e[k] and s_today > s[k]):
            continue
        nxt = sess[np.searchsorted(sess, dord[i], side="right")] if np.searchsorted(sess, dord[i], side="right") < len(sess) else None
        if nxt is None:
            continue
        x = np.searchsorted(key, nxt * 1440 + p["exit_min"])
        if x >= m.n or x <= i:
            continue
        fill = m.o[i] + m.spread[i] + m.slip / 2
        _place(sig, i, 1, fill - p["stop"] * a14[k], np.nan, x)
    return sig


# ── R2, R3 ────────────────────────────────────────────────────────────────

def efficiency(c, n=10):
    d = np.abs(np.diff(c, prepend=c[0]))
    num = np.abs(c - np.concatenate([np.full(n, np.nan), c[:-n]]))
    den = pd.Series(d).rolling(n).sum().to_numpy()
    return num / np.where(den == 0, np.nan, den)


def creux(m: Market, p, ker=False):
    sig = blank(m)
    b, nxt = resample(m, "1D")
    o, h, l, c = (b[k].to_numpy() for k in ("o", "h", "l", "c"))
    r2 = rsi(c, 2)
    ibs = (c - l) / np.where(h - l == 0, np.nan, h - l)
    min3 = prev_min(c, 3)
    d1 = c < ramp(c, 1)
    d2 = ramp(c, 1) < ramp(c, 2)
    d3 = ramp(c, 2) < ramp(c, 3)
    score = (r2 < p["rsi"]).astype(int) + (ibs < p["ibs"]).astype(int) + (c < min3).astype(int) + (d1 & d2 & d3).astype(int)
    s200, s5 = sma(c, 200), sma(c, 5)
    sig_long = (score >= 2) & (c > s200)
    if ker:
        er = efficiency(c, 10)
        sig_long &= (sma(c, 50) > s200) & (er >= pd.Series(er).rolling(250).median().to_numpy())
    a = atr(h, l, c, 14)
    exit_cond = (c > s5) | (c > ramp(h, 1))
    for k in np.flatnonzero(sig_long):
        i = nxt[k]
        x = nxt[min(k + p["hold"], len(nxt) - 1)]
        if i < m.n and sig["entry"][i] == 0 and np.isfinite(a[k]) and x > i:
            _place(sig, i, 1, c[k] - p["stop"] * a[k], np.nan, x)
    sig["exit_long"] = to_m15(m.n, nxt, exit_cond).astype(bool)
    return sig


def creux_ker(m, p):
    return creux(m, p, ker=True)


# ── R4 ────────────────────────────────────────────────────────────────────

def m1_session(sym, start=None, end=None, prop=None):
    """One-minute bars of the New York session (09:00 to 16:40) with the engine's fields."""
    tf = "M1" if sym in IDX else "M1F"
    m = Market(sym, start, end, tf)
    keep = (m.ny_min >= 540) & (m.ny_min < 1000)
    mm = copy.copy(m)
    for k in ("o", "h", "l", "c", "spread", "hour", "minute", "day_id", "ny_min", "weekday"):
        setattr(mm, k, getattr(m, k)[keep])
    mm.t, mm.ny_date, mm.n = m.t[keep], m.ny_date[keep], int(keep.sum())
    return scaled(mm, REFS[sym]) if (sym in PROP if prop is None else prop) else mm


def amt_orb(m: Market, p):
    """R4: break of the opening auction range on M1, with the member's candle filters (PLAN.md)."""
    sig = blank(m)
    sig["max_per_day"] = 1
    b, last = rth_daily(m)
    cc = b["c"].to_numpy()
    e15, s30 = ema(cc, 15), sma(cc, 30)
    atrm = rma(m.h - m.l, 14)
    ny, (key, dord) = m.ny_min, ny_key(m)
    o, h, l, c = m.o, m.h, m.l, m.c
    lo5, hi5 = prev_min(l, p["trail"]), prev_max(h, p["trail"])
    sig["exit_long"] = np.concatenate([[False], (c < lo5)[:-1]])
    sig["exit_short"] = np.concatenate([[False], (c > hi5)[:-1]])
    for a in np.flatnonzero(ny == 570):
        k = last[a]
        end = int(np.searchsorted(key, dord[a] * 1440 + 960))
        if end - a < 60 or k < 31:
            continue
        hi, lo = h[a:a + 5].max(), l[a:a + 5].min()
        up = c[a + 4] > o[a]
        j = a + 5
        while j < min(a + 10, end):                      # at most to 09:40: the range follows the move
            if (h[j] > hi) if up else (l[j] < lo):
                hi, lo = max(hi, h[j]), min(lo, l[j])
                j += 1
            else:
                break
        long_ban = cc[k] < e15[k] < s30[k] and e15[k] < e15[k - 1] and s30[k] < s30[k - 1]
        short_ban = cc[k] > e15[k] > s30[k] and e15[k] > e15[k - 1] and s30[k] > s30[k - 1]
        height = hi - lo
        x = int(np.searchsorted(key, dord[a] * 1440 + 955))
        x = x if x < end else end - 1
        for q in range(j, end - 1):
            if ny[q] > 749:
                break
            rng, body = h[q] - l[q], abs(c[q] - o[q])
            if rng <= 0 or body <= 0 or rng < p["atr"] * atrm[q - 1]:
                continue
            if c[q] > hi and c[q] > o[q] and not long_ban:
                ok = ((c[q] - max(o[q], hi)) / body >= p["body"] and (h[q] - c[q]) / rng <= p["wick"]
                      and c[q] > max(h[q - 1], h[q - 2]))
                d, sl = 1, min(l[q], hi - p["stop"] * height)
            elif c[q] < lo and c[q] < o[q] and not short_ban:
                ok = ((min(o[q], lo) - c[q]) / body >= p["body"] and (c[q] - l[q]) / rng <= p["wick"]
                      and c[q] < min(l[q - 1], l[q - 2]))
                d, sl = -1, max(h[q], lo + p["stop"] * height)
            else:
                continue
            if ok and x > q + 1:
                _place(sig, q + 1, d, sl, np.nan, x)
                break
    return sig


# ── R5 ────────────────────────────────────────────────────────────────────

def ma15_30(m: Market, p):
    sig = blank(m)
    sig["max_per_day"] = 2
    b, nxt = resample(m, "1h")
    o, h, l, c = (b[k].to_numpy() for k in ("o", "h", "l", "c"))
    f, s, a = ema(c, p["fast"]), sma(c, p["slow"]), atr(h, l, c, 14)
    up = (f > ramp(f, 3)) & (s > ramp(s, 3)) & (f - s >= p["gap"] * a) & (c >= s) & (c <= f)
    dn = (f < ramp(f, 3)) & (s < ramp(s, 3)) & (s - f >= p["gap"] * a) & (c <= s) & (c >= f)
    lo10 = pd.Series(l).rolling(10).min().to_numpy()
    hi10 = pd.Series(h).rolling(10).max().to_numpy()
    hi_p, lo_p = prev_max(h, 10), prev_min(l, 10)
    for k in np.flatnonzero(up | dn):
        i = nxt[k]
        if i >= m.n or not np.isfinite(a[k]) or not np.isfinite(lo10[k]):
            continue
        d = 1 if up[k] else -1
        near = abs(c[k] - s[k]) < 2 * a[k]
        if d > 0:
            sl = min(lo10[k], s[k]) if near else c[k] - 2 * a[k]
        else:
            sl = max(hi10[k], s[k]) if near else c[k] + 2 * a[k]
        x = nxt[min(k + p["hold"], len(nxt) - 1)]
        if sig["entry"][i] == 0 and x > i:
            _place(sig, i, d, sl, np.nan, x)
    sig["exit_long"] = to_m15(m.n, nxt, (c > hi_p) | (c < s)).astype(bool)
    sig["exit_short"] = to_m15(m.n, nxt, (c < lo_p) | (c > s)).astype(bool)
    return sig


# ── R7 ────────────────────────────────────────────────────────────────────

def vol_nq30(m: Market, p):
    """Long at 10:00 New York after a strong 09:30-10:00 bar; out on an M30 close under the lows of the bars before."""
    sig = blank(m)
    ny, day = m.ny_min, ((m.ny_date - pd.Timestamp("2000-01-01")).days).to_numpy()
    key, _ = ny_key(m)
    exit_flag, hist = np.zeros(m.n, bool), []
    for a in np.flatnonzero(ny == 570):
        bars, q = [], a                                                  # (low, close, index of the next M30 bar)
        while q + 1 < m.n and day[q + 1] == day[a] and ny[q] < 960:
            if ny[q] % 30 == 0 and ny[q + 1] == ny[q] + 15:
                bars.append((min(m.l[q], m.l[q + 1]), m.c[q + 1], q + 2))
                q += 2
            else:
                q += 1
        if len(bars) < 1 or a + 2 >= m.n or ny[a + 1] != 585 or day[a + 1] != day[a]:
            continue
        hh, ll = max(m.h[a], m.h[a + 1]), min(m.l[a], m.l[a + 1])
        rng = hh - ll
        j = a + 2
        up = m.c[a + 1] > m.o[a] and m.c[a + 1] >= ll + p["third"] * rng
        avg = np.mean(hist[-14:]) if len(hist) >= 14 else np.nan
        hist.append(rng)
        if not (up and np.isfinite(avg) and rng >= p["thr"] * avg and ny[j] == 600 and day[j] == day[a]):
            continue
        x = np.searchsorted(key, day[a] * 1440 + 955)
        _place(sig, j, 1, ll, np.nan, x)
        for t in range(p["bars"], len(bars)):
            if bars[t][1] < min(b[0] for b in bars[t - p["bars"]:t]) and j < bars[t][2] < m.n:
                exit_flag[bars[t][2]] = True
    sig["exit_long"] = exit_flag
    sig["block"] = np.zeros(m.n, bool)        # the rule enters at 10:00 New York, the engine's news bar
    return sig


# ── R8 ────────────────────────────────────────────────────────────────────

def trois_bougies(m: Market, p):
    sig = blank(m)
    sig["max_per_day"] = 3
    b, nxt = resample(m, "4h")
    o, h, l, c = (b[k].to_numpy() for k in ("o", "h", "l", "c"))
    green, red = c > o, c < o
    n4 = len(c)
    for k in range(2, n4 - 1):
        long_ok = green[k] and green[k - 1] and green[k - 2] and h[k] > h[k - 1] > h[k - 2] and l[k] > l[k - 1] > l[k - 2]
        short_ok = red[k] and red[k - 1] and red[k - 2] and l[k] < l[k - 1] < l[k - 2] and h[k] < h[k - 1] < h[k - 2]
        if not (long_ok or short_ok):
            continue
        d = 1 if long_ok else -1
        length = (h[k] - l[k - 2]) if d > 0 else (h[k - 2] - l[k])
        level = h[k] if d > 0 else l[k]
        w0, w1 = nxt[k], nxt[k + 1]
        for i in range(w0, min(w1, m.n)):
            if (m.h[i] >= level) if d > 0 else (m.l[i] <= level):
                gap = (m.o[i] >= level) if d > 0 else (m.o[i] <= level)
                px = np.nan if gap else level
                ref = m.o[i] if gap else level
                _place(sig, i, d, ref - d * p["sl"] * length, ref + d * p["tp"] * length, m.n, px)
                break
    return sig


# ── R9 ────────────────────────────────────────────────────────────────────

def jour_suivant(m: Market, p):
    sig = blank(m)
    b, _ = resample(m, "1D")
    prev = b.shift(1)
    day0 = m.t.normalize()
    row = b.index.get_indexer(day0)
    first = np.r_[True, m.day_id[1:] != m.day_id[:-1]]
    last_idx = pd.Series(np.arange(m.n)).groupby(m.day_id).transform("max").to_numpy()
    pc, po, ph, pl = (prev[k].to_numpy() for k in ("c", "o", "h", "l"))
    hour = m.hour
    done = -1
    for i in range(m.n):
        if m.day_id[i] == done or hour[i] < p["hour"] or m.weekday[i] >= 5:
            continue
        done = m.day_id[i]
        k = row[i]
        if k < 1 or not np.isfinite(pc[k]) or pc[k] == po[k]:
            continue
        d = 1 if pc[k] > po[k] else -1
        x = last_idx[i]
        if x > i:
            _place(sig, i, d, m.o[i] - d * p["stop"] * (ph[k] - pl[k]), np.nan, x)
    return sig


# ── R10 ───────────────────────────────────────────────────────────────────

def weekly_scores(close: pd.DataFrame, look=90, sma_n=100):
    """Per day: annualised log-regression slope on the last `look` closes times R2, NaN-safe (causal)."""
    x = np.arange(look) - (look - 1) / 2
    sxx = (x ** 2).sum()
    lc = np.log(close)
    out = pd.DataFrame(index=close.index, columns=close.columns, dtype=float)
    for s in close.columns:
        y = lc[s].to_numpy()
        n = len(y)
        sc = np.full(n, np.nan)
        for i in range(look - 1, n):
            w = y[i - look + 1:i + 1]
            if np.isnan(w).any():
                continue
            mu = w.mean()
            b1 = (x * (w - mu)).sum() / sxx
            fit = mu + b1 * x
            ss = ((w - mu) ** 2).sum()
            r2 = 1 - ((w - fit) ** 2).sum() / ss if ss > 0 else 0.0
            sc[i] = (np.exp(b1 * 252) - 1) * r2
        out[s] = sc
    above = close > close.rolling(sma_n).mean()
    return out, above


def rotation_signals(markets: dict, p):
    """One sig per symbol, from the synchronous daily closes of all of them."""
    daily = {s: resample(m, "1D")[0] for s, m in markets.items()}
    close = pd.DataFrame({s: d["c"] for s, d in daily.items()})
    scores, above = weekly_scores(close, p["look"], 100)
    out = {}
    for s, m in markets.items():
        sig = blank(m)
        sig["max_per_day"] = 1
        b = daily[s]
        a = pd.Series(atr(b["h"].to_numpy(), b["l"].to_numpy(), b["c"].to_numpy(), 14), index=b.index)
        out[s] = (sig, m, a)
    top = p["top"]
    # For each Monday (server) bar >= 01:00, the last completed day's row gives the scores
    dates = close.index
    pos = {s: None for s in markets}
    key = {s: (m.day_id, m.hour) for s, m in markets.items()}
    mondays = {}
    for s, m in markets.items():
        first = {}
        for i in np.flatnonzero((m.weekday == 0) & (m.hour >= 1)):
            d = m.day_id[i]
            if d not in first:
                first[d] = i
        mondays[s] = first
    all_days = sorted(set().union(*[set(x) for x in mondays.values()]))
    base = pd.Timestamp("2000-01-01")
    for d in all_days:
        day = base + pd.Timedelta(days=int(d))
        prev_row = dates.searchsorted(day) - 1              # last completed server day before this Monday
        if prev_row < 0:
            continue
        sc, ab = scores.iloc[prev_row], above.iloc[prev_row]
        cand = [(sc[s], s) for s in markets if np.isfinite(sc[s]) and sc[s] > 0 and bool(ab[s])]
        chosen = {s for _, s in sorted(cand, reverse=True)[:top]}
        for s, (sig, m, a) in out.items():
            i = mondays[s].get(d)
            if i is None:
                continue
            if s in chosen:
                av = a.iloc[prev_row] if prev_row < len(a) and dates[prev_row] in a.index else np.nan
                av = a.get(dates[prev_row], np.nan)
                if np.isfinite(av):
                    if sig["entry"][i] == 0:
                        _place(sig, i, 1, m.o[i] - p["stop"] * av, np.nan, m.n)
            else:
                sig["exit_long"][i] = True
    return {s: sig for s, (sig, m, a) in out.items()}


# ── R6 (managed exits: see managed.py) ─────────────────────────────────────

def pullback_or_entries(m: Market, p):
    """Entry bars (index, dir, stop) of R6 on M15 bars; exits are in managed.py."""
    o, h, l, c = m.o, m.h, m.l, m.c
    e20, e50 = ema(c, 20), ema(c, 50)
    ax = adx(h, l, c, 14)[0]
    a = atr(h, l, c, 14)
    hb, hn = resample(m, "1h")
    hc = hb["c"].to_numpy()
    h20, h50 = ema(hc, 20), ema(hc, 50)
    hrow = last_closed(m.t, hb.index, pd.Timedelta(hours=1))   # last closed H1 bar at each M15 bar's open
    row = np.r_[hrow[1:], hrow[-1]]                             # what is closed when the next bar (entry) opens
    up = (h20 > h50)[np.maximum(row, 0)] & (e20 > e50) & (e20 > ramp(e20, 5)) & (ax > p["adx"]) & (l <= e20) & (c > e20) & (c > o) & (row >= 0)
    dn = (h20 < h50)[np.maximum(row, 0)] & (e20 < e50) & (e20 < ramp(e20, 5)) & (ax > p["adx"]) & (h >= e20) & (c < e20) & (c < o) & (row >= 0)
    up[-1] = dn[-1] = False
    return up, dn, a


RULES_M15 = {
    "R1 CHALOM_NUIT": (nuit, dict(ema=10, sma=30, exit_min=510, stop=3.0), IDX,
                       [dict(ema=8), dict(ema=12), dict(sma=24), dict(sma=36), dict(exit_min=480), dict(exit_min=540),
                        dict(stop=2.4), dict(stop=3.6)]),
    "R2 CHALOM_CREUX": (creux, dict(rsi=10, ibs=0.2, hold=5, stop=3.0), IDX,
                        [dict(rsi=8), dict(rsi=12), dict(ibs=0.16), dict(ibs=0.24), dict(hold=4), dict(hold=6),
                         dict(stop=2.4), dict(stop=3.6)]),
    "R3 CHALOM_CREUX_KER": (creux_ker, dict(rsi=10, ibs=0.2, hold=5, stop=3.0), IDX,
                            [dict(rsi=8), dict(rsi=12), dict(ibs=0.16), dict(ibs=0.24), dict(hold=4), dict(hold=6),
                             dict(stop=2.4), dict(stop=3.6)]),
    "R5 CHALOM_MA15_30": (ma15_30, dict(fast=15, slow=30, gap=0.25, hold=48), S9,
                          [dict(fast=12), dict(fast=18), dict(slow=24), dict(slow=36), dict(gap=0.2), dict(gap=0.3),
                           dict(hold=38), dict(hold=58)]),
    "R7 CHALOM_VOL_NQ30": (vol_nq30, dict(thr=1.0, third=2 / 3, bars=3), ["US100"],
                           [dict(thr=0.8), dict(thr=1.2), dict(third=0.5333), dict(third=0.8), dict(bars=2), dict(bars=4)]),
    "R8 CHALOM_TROIS_BOUGIES": (trois_bougies, dict(tp=1.0, sl=1.0), S9,
                                [dict(tp=0.8), dict(tp=1.2), dict(sl=0.8), dict(sl=1.2)]),
    "R9 CHALOM_JOUR_SUIVANT": (jour_suivant, dict(stop=0.5, hour=1), S9,
                               [dict(stop=0.4), dict(stop=0.6), dict(hour=0), dict(hour=2)]),
}
ROTATION = ("R10 CHALOM_ROTATION", dict(look=90, top=3, stop=3.0), S9,
            [dict(look=72), dict(look=108), dict(top=2), dict(top=4), dict(stop=2.4), dict(stop=3.6)])
ORB = ("R4 CHALOM_AMT_ORB", dict(atr=1.5, body=0.5, wick=0.10, stop=0.25, trail=5), IDX + ["XAUUSD"],
       [dict(atr=1.2), dict(atr=1.8), dict(body=0.4), dict(body=0.6), dict(wick=0.08), dict(wick=0.12),
        dict(stop=0.2), dict(stop=0.3)])
PULLBACK = ("R6 CHALOM_PULLBACK_OR", dict(adx=25, stop=1.5, trail=2.0, frac=0.5, hold=64), ["XAUUSD"],
            [dict(adx=20), dict(adx=30), dict(stop=1.2), dict(stop=1.8), dict(trail=1.6), dict(trail=2.4),
             dict(hold=51), dict(hold=77)])

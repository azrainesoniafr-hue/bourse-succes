"""Simulators the engine lacks, with the engine's fills: managed exits (R6) and a soft, close-based stop (test S).

Both keep the engine's conventions: a long buys the ask plus half the slippage and sells the bid minus half of it;
stops of a short are checked on the ask; stop first when both a stop and a target are inside a bar; a gap through
a stop fills at the open. Research only.
"""
import numpy as np
import pandas as pd
from numba import njit

import rules_chalom as RC
from engine import ENGINE_SYMBOL, swap_amount


@njit(cache=True)
def _managed(o, h, l, c, spread, half, ent, dirs, stops, frac, tdist, hold, ne):
    """One pass over the trades in time order (no overlap): e, x, d, R gross of commission and swap, risk, why."""
    n = len(o)
    e_out = np.empty(ne, np.int64)
    x_out = np.empty(ne, np.int64)
    d_out = np.empty(ne, np.int8)
    r_out = np.empty(ne)
    risk_out = np.empty(ne)
    why_out = np.empty(ne, np.int8)
    k = 0
    free = 0
    for t in range(ne):
        i = ent[t]
        if i < free or i >= n:
            continue
        d = dirs[t]
        px = o[i] + spread[i] + half if d > 0 else o[i] - half
        stop = stops[t]
        risk = (px - stop) if d > 0 else (stop - px)
        if risk <= 0:
            continue
        part = False
        peak = px
        cash = 0.0
        size = 1.0
        why = 5
        x = n - 1
        done = False
        end = min(i + hold[t], n - 1)
        j = i
        while j <= end:
            if j > i and j == end:                                     # time exit at the open
                px_x = o[j] - half if d > 0 else o[j] + spread[j] + half
                cash += size * d * (px_x - px) / risk
                why, x, done = 3, j, True
                break
            if d > 0:
                hit = l[j] <= stop
                xp = min(o[j], stop) - half if j > i else stop - half
            else:
                hit = h[j] + spread[j] >= stop
                xp = max(o[j] + spread[j], stop) + half if j > i else stop + half
            if hit:
                cash += size * d * (xp - px) / risk
                why, x, done = 1, j, True
                break
            tgt = px + d * risk
            if (not part) and frac > 0 and ((h[j] >= tgt) if d > 0 else (l[j] + spread[j] <= tgt)):
                xp = tgt - half if d > 0 else tgt + half
                cash += frac * d * (xp - px) / risk
                size = 1.0 - frac
                part = True
                stop = px
            if part and j + 1 < n:                                     # close-based trail
                peak = max(peak, c[j]) if d > 0 else min(peak, c[j])
                if (c[j] < peak - tdist[t]) if d > 0 else (c[j] > peak + tdist[t]):
                    j2 = j + 1
                    px_x = o[j2] - half if d > 0 else o[j2] + spread[j2] + half
                    cash += size * d * (px_x - px) / risk
                    why, x, done = 4, j2, True
                    break
            j += 1
        if not done:
            px_x = o[n - 1] - half if d > 0 else o[n - 1] + spread[n - 1] + half
            cash += size * d * (px_x - px) / risk
        e_out[k], x_out[k], d_out[k], r_out[k], risk_out[k], why_out[k] = i, x, d, cash, risk, why
        k += 1
        free = x
    return e_out[:k], x_out[:k], d_out[:k], r_out[:k], risk_out[:k], why_out[:k]


def run_r6(m, p, spread_mult=1.0, slip_mult=1.0, delay=0):
    """R6 trades on one market, engine-style table (the swap of nights crossed is included)."""
    up, dn, a = RC.pullback_or_entries(m, p)
    k = np.flatnonzero(up | dn)
    k = k[k + 1 + delay < m.n]
    if len(k) == 0:
        return pd.DataFrame()
    dirs = np.where(up[k], 1, -1).astype(np.int8)
    ent = k + 1 + delay
    fill = np.where(dirs > 0, m.o[ent] + m.spread[ent] * spread_mult + m.slip * slip_mult / 2, m.o[ent] - m.slip * slip_mult / 2)
    sd = p["stop"] * a[k]
    stops = fill - dirs * sd                                   # 1.5 ATR from the fill
    hold = np.full(len(k), int(p["hold"]), np.int64)
    res = _managed(m.o, m.h, m.l, m.c, m.spread * spread_mult, m.slip * slip_mult / 2, ent.astype(np.int64), dirs, stops,
                   p["frac"], p["trail"] * a[k], hold, len(k))
    e, x, d, r, risk, why = res
    df = pd.DataFrame({"e": e, "x": x, "dir": d, "entry": np.nan, "exit": np.nan, "risk": risk, "why": why, "gross_r": r})
    df["comm_r"] = m.comm_px / df["risk"]
    df["swap_r"] = 0.0
    eng = ENGINE_SYMBOL[m.name]
    for q in np.flatnonzero(m.day_id[df["x"].to_numpy()] != m.day_id[df["e"].to_numpy()]):
        row = df.iloc[q]
        usd = swap_amount(eng, "buy" if row["dir"] > 0 else "sell", 1.0, m.t[int(row["e"])].tz_localize("UTC"),
                          m.t[int(row["x"])].tz_localize("UTC"), m.o[int(row["e"])])
        df.iat[q, df.columns.get_loc("swap_r")] = usd * m.usd_to_px / row["risk"]
    df["r"] = df["gross_r"] - df["comm_r"] + df["swap_r"]
    df["mae_r"] = 1.0
    df["entry_time"], df["exit_time"] = m.t[df["e"].to_numpy()], m.t[df["x"].to_numpy()]
    return df


@njit(cache=True)
def _soft(o, h, l, c, spread, half, entry, entry_px, sl, tp, exit_at, exit_long, exit_short, day_id, max_per_day, block, hard):
    """Engine loop with a stop on the close (out at the next open) and a hard stop at `hard` times the distance."""
    n = len(o)
    e_ = np.empty(n, np.int64)
    x_ = np.empty(n, np.int64)
    d_ = np.empty(n, np.int8)
    r_ = np.empty(n)
    why_ = np.empty(n, np.int8)
    k = 0
    pos = 0
    e_i = 0
    e_px = 0.0
    s_sl = 0.0
    h_sl = 0.0
    p_tp = np.nan
    p_exit = 0
    risk = 1.0
    pend = False
    cur_day = -1
    taken = 0
    for i in range(n):
        if pos != 0:
            if i >= p_exit or pend or (pos > 0 and exit_long[i]) or (pos < 0 and exit_short[i]):
                xp = o[i] - half if pos > 0 else o[i] + spread[i] + half
                e_[k] = e_i
                x_[k] = i
                d_[k] = pos
                r_[k] = pos * (xp - e_px) / risk
                why_[k] = 6 if pend else (3 if i >= p_exit else 4)
                k += 1
                pos = 0
                pend = False
        fresh = False
        if pos == 0 and entry[i] != 0 and not block[i]:
            if day_id[i] != cur_day:
                cur_day = day_id[i]
                taken = 0
            if taken < max_per_day and exit_at[i] > i:
                d = entry[i]
                if np.isnan(entry_px[i]):
                    px = o[i] + spread[i] + half if d > 0 else o[i] - half
                else:
                    fresh = True
                    px = entry_px[i] + spread[i] + half if d > 0 else entry_px[i] - half
                dist = (px - sl[i]) if d > 0 else (sl[i] - px)
                ok = np.isnan(tp[i]) or ((tp[i] > px) if d > 0 else (tp[i] < px))
                if dist > 0 and ok:
                    pos = d
                    e_i = i
                    e_px = px
                    s_sl = sl[i]
                    h_sl = px - d * hard * dist
                    risk = hard * dist
                    p_tp = tp[i]
                    p_exit = exit_at[i]
                    pend = False
                    taken += 1
        if pos != 0:
            if pos > 0:
                hit = l[i] <= h_sl
                hit_tp = (not fresh) and (not np.isnan(p_tp)) and h[i] >= p_tp
                xp = (min(o[i], h_sl) - half) if i > e_i else h_sl - half
                xt = (max(o[i], p_tp) if i > e_i else p_tp) - half
            else:
                hit = h[i] + spread[i] >= h_sl
                hit_tp = (not fresh) and (not np.isnan(p_tp)) and l[i] + spread[i] <= p_tp
                xp = (max(o[i] + spread[i], h_sl) + half) if i > e_i else h_sl + half
                xt = (min(o[i] + spread[i], p_tp) if i > e_i else p_tp) + half
            if hit or hit_tp:
                px = xp if hit else xt
                e_[k] = e_i
                x_[k] = i
                d_[k] = pos
                r_[k] = pos * (px - e_px) / risk
                why_[k] = 1 if hit else 2
                k += 1
                pos = 0
                pend = False
            elif (c[i] < s_sl) if pos > 0 else (c[i] > s_sl):
                pend = True
    return e_[:k], x_[:k], d_[:k], r_[:k], why_[:k]


def run_soft(m, sig, hard=2.0):
    """The rule's entries with a close-based stop. R in units of the hard stop distance, net of commission, gross of swap."""
    n = m.n

    def get(k, default):
        return sig.get(k, default)

    res = _soft(m.o, m.h, m.l, m.c, m.spread, m.slip / 2, sig["entry"].astype(np.int8), get("entry_px", np.full(n, np.nan)),
                sig["sl"], get("tp", np.full(n, np.nan)), get("exit_at", np.full(n, n, np.int64)).astype(np.int64),
                get("exit_long", np.zeros(n, np.bool_)), get("exit_short", np.zeros(n, np.bool_)), m.day_id,
                int(get("max_per_day", 1)), sig["block"] if "block" in sig else m.news_block(), hard)
    e, x, d, r, why = res
    if len(e) == 0:
        return pd.DataFrame()
    fill = np.where(d > 0, m.o[e] + m.spread[e] + m.slip / 2, m.o[e] - m.slip / 2)
    has_px = ~np.isnan(get("entry_px", np.full(n, np.nan))[e])
    fill = np.where(has_px, np.where(d > 0, get("entry_px", np.full(n, np.nan))[e] + m.spread[e] + m.slip / 2,
                                     get("entry_px", np.full(n, np.nan))[e] - m.slip / 2), fill)
    dist = np.abs(fill - sig["sl"][e]) * hard
    df = pd.DataFrame({"e": e, "x": x, "dir": d, "gross_r": r, "why": why, "comm_r": m.comm_px / dist})
    df["r"] = df["gross_r"] - df["comm_r"]
    df["entry_time"], df["exit_time"] = m.t[df["e"].to_numpy()], m.t[df["x"].to_numpy()]
    return df

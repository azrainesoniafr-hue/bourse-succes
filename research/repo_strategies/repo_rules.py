"""Every untested rule of the GitHub list (tqsdk-python demos, je-suis-tm, vn.py): 33 rules x 18 FTMO symbols.
Research only. Plan, readings and verdict criteria: PLAN_ALL.md (written before running).

Run (trading-env, from the repo root, without -I: it imports the prop_strategies engine):
    python research/repo_strategies/repo_rules.py            # checks, then every rule on every symbol, verdicts
    python research/repo_strategies/repo_rules.py --check    # simulator self-check and look-ahead checks only
Bars: M15 = research/prop_strategies/data/<SYM>_M15F.npz; M1, M5 and daily tick volume from the FTMO M1 csv.
Times: server clock = New York + 7 h. Decisions start after WARM days (rules on daily bars) or WARM bars.
Nothing here touches the bot's strategies, paper or live.
"""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
from numba import njit
from numpy.lib.stride_tricks import sliding_window_view

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE.parent / "prop_strategies"))
sys.path.insert(0, str(HERE.parent / "social_strategies"))
sys.path.insert(0, str(HERE))
from engine import Market, frame, resample  # noqa: E402
from rules import atr, rsi, sma  # noqa: E402
from social import SYMS, stats  # noqa: E402
from vnpy_cta import DATA, cci, verdicts  # noqa: E402

OUT = HERE / "results"
WARM = 100
CLOSE_MIN = 22 * 60 + 45        # "before the close" exits: open of the 22:45 server bar


# ── simulators ────────────────────────────────────────────────────────────

@njit(cache=True)
def _open(d, lv, i, spread, half, abs_l, abs_s, dist, pct, tp_abs_l, tp_abs_s, tp_pct, tp_dist):
    """Fill, stop and target of a position opened at `lv` (bid chart) in bar i; ok is False without a valid stop."""
    has = (not np.isnan(dist[i])) or pct > 0
    dd = 0.0 if np.isnan(dist[i]) else dist[i]
    if d > 0:
        px = lv + spread[i] + half
        if not np.isnan(abs_l[i]):
            s = abs_l[i]
        elif has:
            s = lv * (1.0 - pct) - dd
        else:
            return False, 0.0, 0.0, np.nan
        if not np.isnan(tp_abs_l[i]):
            t = tp_abs_l[i]
        elif tp_pct > 0:
            t = lv * (1.0 + tp_pct)
        elif not np.isnan(tp_dist[i]):
            t = lv + tp_dist[i]
        else:
            t = np.nan
        return (px - s > 0) and (np.isnan(t) or t > px), px, s, t
    px = lv - half
    if not np.isnan(abs_s[i]):
        s = abs_s[i]
    elif has:
        s = lv * (1.0 + pct) + dd
    else:
        return False, 0.0, 0.0, np.nan
    if not np.isnan(tp_abs_s[i]):
        t = tp_abs_s[i]
    elif tp_pct > 0:
        t = lv * (1.0 - tp_pct)
    elif not np.isnan(tp_dist[i]):
        t = lv - tp_dist[i]
    else:
        t = np.nan
    return (s - px > 0) and (np.isnan(t) or t < px), px, s, t


@njit(cache=True)
def _core(o, h, l, c, spread, slip, block, day_id, mk, mxl, mxs, elif_mode, bs, ss, brev, srev, lim_d, lim_px,
          abs_l, abs_s, dist, pct, tp_abs_l, tp_abs_s, tp_pct, tp_dist, upd_l, upd_s, ratchet, updt_l, updt_s,
          xl_lvl, xs_lvl, hold_x, flat, trail, once):
    """One position per rule. Per bar: (0) stop/target updates, (1) market exits at the open, (2) market entry at
    the open, (3) the position's exits inside the bar, nearest level first (stop, exit level or reversal level on
    the adverse side; target or reversal limit on the other; adverse first when both), (4) stop or limit entries
    when flat (after an exit in the bar only along the same move), (5) a position opened inside the bar can be
    stopped in it, never reach its target, (6) trailing from the close. Long levels are bid; a short's stop, exit
    levels and target are checked on the ask, its stop and limit entries on the bid (engine conventions)."""
    n = len(o)
    cap = n + 16
    oe = np.empty(cap, np.int64); ox = np.empty(cap, np.int64); od = np.empty(cap, np.int8)
    oep = np.empty(cap); oxp = np.empty(cap); orisk = np.empty(cap); omae = np.empty(cap); owhy = np.empty(cap, np.int8)
    k = 0
    pos = 0; e_i = 0; e_px = 0.0; e_lv = 0.0; p_sl = 0.0; p_tp = np.nan; p_exit = n; risk = 0.0; mae = 0.0; best = 0.0
    cur_day = -1; ent_l = False; ent_s = False
    half = slip / 2.0
    for i in range(n):
        if k >= cap - 4:
            raise ValueError("trade buffer full")
        if day_id[i] != cur_day:
            cur_day = day_id[i]; ent_l = False; ent_s = False
        # 0) updates in force from this bar
        if pos > 0:
            if not np.isnan(upd_l[i]):
                p_sl = max(p_sl, upd_l[i]) if ratchet else upd_l[i]
            if not np.isnan(updt_l[i]):
                p_tp = updt_l[i]
        elif pos < 0:
            if not np.isnan(upd_s[i]):
                p_sl = min(p_sl, upd_s[i]) if ratchet else upd_s[i]
            if not np.isnan(updt_s[i]):
                p_tp = updt_s[i]
        # 1) market exits at the open
        exited = False
        if pos != 0 and (i >= p_exit or flat[i] or (pos > 0 and mxl[i]) or (pos < 0 and mxs[i])):
            xp = o[i] - half if pos > 0 else o[i] + spread[i] + half
            oe[k] = e_i; ox[k] = i; od[k] = pos; oep[k] = e_px; oxp[k] = xp; orisk[k] = risk; omae[k] = mae
            owhy[k] = 3 if (i >= p_exit or flat[i]) else 4
            k += 1; pos = 0; exited = True
        # 2) market entry at the open
        if pos == 0 and mk[i] != 0 and not (elif_mode and exited) and not block[i] and not flat[i]:
            d = mk[i]
            if not (once and ((d > 0 and ent_l) or (d < 0 and ent_s))):
                ok, px, s, t = _open(d, o[i], i, spread, half, abs_l, abs_s, dist, pct, tp_abs_l, tp_abs_s, tp_pct, tp_dist)
                if ok:
                    pos = d; e_i = i; e_px = px; e_lv = o[i]; p_sl = s; p_tp = t; p_exit = hold_x[i]; mae = 0.0; best = o[i]
                    risk = (px - s) if d > 0 else (s - px)
                    if d > 0:
                        ent_l = True
                    else:
                        ent_s = True
        # 3) the position held at the open, inside the bar
        exit_dir = 0; exit_lv = 0.0; fresh = False
        if pos > 0:
            adv = p_sl; kind = 1
            if not np.isnan(xl_lvl[i]) and xl_lvl[i] > adv:
                adv = xl_lvl[i]; kind = 4
            if not np.isnan(srev[i]) and not (once and ent_s) and srev[i] >= adv:
                adv = srev[i]; kind = 6
            fav = p_tp; fkind = 2
            if lim_d[i] == -1 and (np.isnan(fav) or lim_px[i] < fav):
                fav = lim_px[i]; fkind = 7
            mae0 = mae
            mae = max(mae, e_px - l[i])
            if l[i] <= adv:
                lv = min(o[i], adv)
                xp = lv - half
                oe[k] = e_i; ox[k] = i; od[k] = 1; oep[k] = e_px; oxp[k] = xp; orisk[k] = risk
                omae[k] = max(mae0, e_px - xp); owhy[k] = 1 if kind == 1 else 4
                k += 1; pos = 0; exit_dir = -1; exit_lv = lv
                if kind == 6 and not block[i] and not flat[i]:
                    ok, px, s, t = _open(-1, lv, i, spread, half, abs_l, abs_s, dist, pct, tp_abs_l, tp_abs_s, tp_pct, tp_dist)
                    if ok:
                        pos = -1; e_i = i; e_px = px; e_lv = lv; p_sl = s; p_tp = t; p_exit = hold_x[i]; mae = 0.0
                        best = lv; risk = s - px; ent_s = True; fresh = True
            elif not np.isnan(fav) and h[i] >= fav:
                lv = max(o[i], fav)
                oe[k] = e_i; ox[k] = i; od[k] = 1; oep[k] = e_px; oxp[k] = lv - half; orisk[k] = risk
                omae[k] = mae; owhy[k] = 2 if fkind == 2 else 4
                k += 1; pos = 0; exit_dir = 2
                if fkind == 7 and not block[i] and not flat[i]:
                    ok, px, s, t = _open(-1, lv, i, spread, half, abs_l, abs_s, dist, pct, tp_abs_l, tp_abs_s, tp_pct, tp_dist)
                    if ok:
                        pos = -1; e_i = i; e_px = px; e_lv = lv; p_sl = s; p_tp = t; p_exit = hold_x[i]; mae = 0.0
                        best = lv; risk = s - px; ent_s = True; fresh = True
        elif pos < 0:
            adv = p_sl - spread[i]; kind = 1                     # in bid terms
            if not np.isnan(xs_lvl[i]) and xs_lvl[i] - spread[i] < adv:
                adv = xs_lvl[i] - spread[i]; kind = 4
            if not np.isnan(brev[i]) and not (once and ent_l) and brev[i] <= adv:
                adv = brev[i]; kind = 6
            fav = p_tp - spread[i] if not np.isnan(p_tp) else np.nan; fkind = 2
            if lim_d[i] == 1 and (np.isnan(fav) or lim_px[i] > fav):
                fav = lim_px[i]; fkind = 7
            mae0 = mae
            mae = max(mae, h[i] + spread[i] - e_px)
            if h[i] >= adv:
                lv = max(o[i], adv)
                xp = lv + spread[i] + half
                oe[k] = e_i; ox[k] = i; od[k] = -1; oep[k] = e_px; oxp[k] = xp; orisk[k] = risk
                omae[k] = max(mae0, xp - e_px); owhy[k] = 1 if kind == 1 else 4
                k += 1; pos = 0; exit_dir = 1; exit_lv = lv
                if kind == 6 and not block[i] and not flat[i]:
                    ok, px, s, t = _open(1, lv, i, spread, half, abs_l, abs_s, dist, pct, tp_abs_l, tp_abs_s, tp_pct, tp_dist)
                    if ok:
                        pos = 1; e_i = i; e_px = px; e_lv = lv; p_sl = s; p_tp = t; p_exit = hold_x[i]; mae = 0.0
                        best = lv; risk = px - s; ent_l = True; fresh = True
            elif not np.isnan(fav) and l[i] <= fav:
                lv = min(o[i], fav)
                oe[k] = e_i; ox[k] = i; od[k] = -1; oep[k] = e_px; oxp[k] = lv + spread[i] + half; orisk[k] = risk
                omae[k] = mae; owhy[k] = 2 if fkind == 2 else 4
                k += 1; pos = 0; exit_dir = 2
                if fkind == 7 and not block[i] and not flat[i]:
                    ok, px, s, t = _open(1, lv, i, spread, half, abs_l, abs_s, dist, pct, tp_abs_l, tp_abs_s, tp_pct, tp_dist)
                    if ok:
                        pos = 1; e_i = i; e_px = px; e_lv = lv; p_sl = s; p_tp = t; p_exit = hold_x[i]; mae = 0.0
                        best = lv; risk = px - s; ent_l = True; fresh = True
        # 4) stop and limit entries when flat
        if pos == 0 and exit_dir != 2 and not block[i] and not flat[i] and not (elif_mode and exited):
            go_l = (not np.isnan(bs[i])) and h[i] >= bs[i] and not (once and ent_l)
            go_s = (not np.isnan(ss[i])) and l[i] <= ss[i] and not (once and ent_s)
            if exit_dir == -1:
                go_l = False; go_s = go_s and ss[i] <= exit_lv
            elif exit_dir == 1:
                go_s = False; go_l = go_l and bs[i] >= exit_lv
            if go_l and go_s:
                if abs(o[i] - bs[i]) <= abs(o[i] - ss[i]):
                    go_s = False
                else:
                    go_l = False
            d = 0; lv = 0.0
            if go_l:
                d = 1; lv = max(o[i], bs[i])
            elif go_s:
                d = -1; lv = min(o[i], ss[i])
            elif exit_dir == 0 and lim_d[i] == 1 and l[i] <= lim_px[i]:
                d = 1; lv = min(o[i], lim_px[i])
            elif exit_dir == 0 and lim_d[i] == -1 and h[i] >= lim_px[i]:
                d = -1; lv = max(o[i], lim_px[i])
            if d != 0:
                ok, px, s, t = _open(d, lv, i, spread, half, abs_l, abs_s, dist, pct, tp_abs_l, tp_abs_s, tp_pct, tp_dist)
                if ok:
                    pos = d; e_i = i; e_px = px; e_lv = lv; p_sl = s; p_tp = t; p_exit = hold_x[i]; mae = 0.0; best = lv
                    risk = (px - s) if d > 0 else (s - px); fresh = True
                    if d > 0:
                        ent_l = True
                    else:
                        ent_s = True
        # 5) a position opened inside the bar: its stop only
        if fresh:
            if pos > 0 and l[i] <= p_sl:
                oe[k] = e_i; ox[k] = i; od[k] = 1; oep[k] = e_px; oxp[k] = p_sl - half; orisk[k] = risk
                omae[k] = e_px - p_sl + half; owhy[k] = 1; k += 1; pos = 0
            elif pos < 0 and h[i] + spread[i] >= p_sl:
                oe[k] = e_i; ox[k] = i; od[k] = -1; oep[k] = e_px; oxp[k] = p_sl + half; orisk[k] = risk
                omae[k] = p_sl + half - e_px; owhy[k] = 1; k += 1; pos = 0
        # 6) trailing from the closes, in force from the next bar
        if pos != 0 and not np.isnan(trail[i]):
            if pos > 0:
                best = max(best, c[i])
                if best > e_lv:
                    p_sl = max(p_sl, best * (1.0 - trail[i]))
            else:
                best = min(best, c[i])
                if best < e_lv:
                    p_sl = min(p_sl, best * (1.0 + trail[i]))
    if pos != 0:
        i = n - 1
        oe[k] = e_i; ox[k] = i; od[k] = pos; oep[k] = e_px
        oxp[k] = o[i] - half if pos > 0 else o[i] + spread[i] + half
        orisk[k] = risk; omae[k] = mae; owhy[k] = 5; k += 1
    return oe[:k], ox[:k], od[:k], oep[:k], oxp[:k], orisk[:k], omae[:k], owhy[:k]


@njit(cache=True)
def _units(o, h, l, spread, slip, block, tgt, dist, cap):
    """Target-position rules: when the target (units, sign = side) changes at a bar's open, the held units move to
    it: units of the other side close, extra units close oldest first, missing units open at the open. Each unit
    is its own trade with its own stop (open -/+ dist). A unit stopped out is reopened only at the next change."""
    n = len(o)
    MAXU = 8
    oe = np.empty(cap, np.int64); ox = np.empty(cap, np.int64); od = np.empty(cap, np.int8)
    oep = np.empty(cap); oxp = np.empty(cap); orisk = np.empty(cap); omae = np.empty(cap); owhy = np.empty(cap, np.int8)
    ud = np.zeros(MAXU, np.int8); ue = np.zeros(MAXU, np.int64); upx = np.zeros(MAXU); usl = np.zeros(MAXU)
    urisk = np.zeros(MAXU); umae = np.zeros(MAXU)
    cnt = 0; k = 0
    half = slip / 2.0
    for i in range(1, n):
        if tgt[i] != tgt[i - 1]:
            T = min(max(int(tgt[i]), -MAXU), MAXU)
            side = 1 if T > 0 else (-1 if T < 0 else 0)
            # held units are all on one side: close them all if the side changes, else the oldest extras
            while cnt > 0 and (ud[0] != side or cnt > abs(T)):
                xp = o[i] - half if ud[0] > 0 else o[i] + spread[i] + half
                oe[k] = ue[0]; ox[k] = i; od[k] = ud[0]; oep[k] = upx[0]; oxp[k] = xp; orisk[k] = urisk[0]
                omae[k] = umae[0]; owhy[k] = 4; k += 1
                for q in range(cnt - 1):
                    ud[q] = ud[q + 1]; ue[q] = ue[q + 1]; upx[q] = upx[q + 1]; usl[q] = usl[q + 1]
                    urisk[q] = urisk[q + 1]; umae[q] = umae[q + 1]
                cnt -= 1
            if not block[i] and not np.isnan(dist[i]):
                while cnt < abs(T):
                    if side > 0:
                        px = o[i] + spread[i] + half; s = o[i] - dist[i]; r = px - s
                    else:
                        px = o[i] - half; s = o[i] + dist[i]; r = s - px
                    if r <= 0:
                        break
                    ud[cnt] = side; ue[cnt] = i; upx[cnt] = px; usl[cnt] = s; urisk[cnt] = r; umae[cnt] = 0.0
                    cnt += 1
        if k >= cap - MAXU - 1:
            raise ValueError("trade buffer full")
        j = 0
        while j < cnt:
            if ud[j] > 0:
                hit = l[i] <= usl[j]
                xp = min(o[i], usl[j]) - half
                adv = upx[j] - l[i]
            else:
                hit = h[i] + spread[i] >= usl[j]
                xp = max(o[i] + spread[i], usl[j]) + half
                adv = h[i] + spread[i] - upx[j]
            if hit:
                oe[k] = ue[j]; ox[k] = i; od[k] = ud[j]; oep[k] = upx[j]; oxp[k] = xp; orisk[k] = urisk[j]
                omae[k] = max(umae[j], (upx[j] - xp) if ud[j] > 0 else (xp - upx[j])); owhy[k] = 1; k += 1
                for q in range(j, cnt - 1):
                    ud[q] = ud[q + 1]; ue[q] = ue[q + 1]; upx[q] = upx[q + 1]; usl[q] = usl[q + 1]
                    urisk[q] = urisk[q + 1]; umae[q] = umae[q + 1]
                cnt -= 1
                continue
            umae[j] = max(umae[j], adv)
            j += 1
    for j in range(cnt):
        i = n - 1
        oe[k] = ue[j]; ox[k] = i; od[k] = ud[j]; oep[k] = upx[j]
        oxp[k] = o[i] - half if ud[j] > 0 else o[i] + spread[i] + half
        orisk[k] = urisk[j]; omae[k] = umae[j]; owhy[k] = 5; k += 1
    return oe[:k], ox[:k], od[:k], oep[:k], oxp[:k], orisk[:k], omae[:k], owhy[:k]


def _consts(m):
    if getattr(m, "_k", None) is None:
        n = m.n
        m._k = SimpleNamespace(nan=np.full(n, np.nan), z8=np.zeros(n, np.int8), zb=np.zeros(n, np.bool_),
                               nx=np.full(n, n, np.int64), blk=m.news_block())
    return m._k


def core(m, **kw):
    """Signal dict for _core; fields not given are inert (shared read-only arrays)."""
    k = _consts(m)
    sig = dict(kind="core", mk=k.z8, mxl=k.zb, mxs=k.zb, elif_mode=False, bs=k.nan, ss=k.nan, brev=k.nan,
               srev=k.nan, lim_d=k.z8, lim_px=k.nan, abs_l=k.nan, abs_s=k.nan, dist=k.nan, pct=0.0,
               tp_abs_l=k.nan, tp_abs_s=k.nan, tp_pct=0.0, tp_dist=k.nan, upd_l=k.nan, upd_s=k.nan, ratchet=False,
               updt_l=k.nan, updt_s=k.nan, xl_lvl=k.nan, xs_lvl=k.nan, hold_x=k.nx, flat=k.zb, trail=k.nan,
               once=False)
    sig.update(kw)
    return sig


def units(m, tgt, dist):
    return dict(kind="units", tgt=np.asarray(tgt, np.int8), dist=np.asarray(dist, float))


def simulate(m, sig, spread_mult=1.0, slip_mult=1.0, swap=True) -> pd.DataFrame:
    sp, sl, blk = m.spread * spread_mult, m.slip * slip_mult, _consts(m).blk
    if sig["kind"] == "units":
        cap = 9 * int(np.count_nonzero(np.diff(sig["tgt"]))) + 32
        res = _units(m.o, m.h, m.l, sp, sl, blk, sig["tgt"], sig["dist"], cap)
    else:
        g = sig
        f = lambda key: np.asarray(g[key], float)  # noqa: E731
        res = _core(m.o, m.h, m.l, m.c, sp, sl, blk, m.day_id, np.asarray(g["mk"], np.int8),
                    np.asarray(g["mxl"], np.bool_), np.asarray(g["mxs"], np.bool_), bool(g["elif_mode"]),
                    f("bs"), f("ss"), f("brev"), f("srev"), np.asarray(g["lim_d"], np.int8), f("lim_px"),
                    f("abs_l"), f("abs_s"), f("dist"), float(g["pct"]), f("tp_abs_l"), f("tp_abs_s"),
                    float(g["tp_pct"]), f("tp_dist"), f("upd_l"), f("upd_s"), bool(g["ratchet"]), f("updt_l"),
                    f("updt_s"), f("xl_lvl"), f("xs_lvl"), np.asarray(g["hold_x"], np.int64),
                    np.asarray(g["flat"], np.bool_), f("trail"), bool(g["once"]))
    return frame(m, res, swap)


# ── data ──────────────────────────────────────────────────────────────────

def _market(sym, df, tag, end=None):
    tmp = DATA / f"{sym}_TMP{tag}.npz"
    np.savez(tmp, t=df.index.values.astype("datetime64[ns]").astype(np.int64),
             o=df["open"].values, h=df["high"].values, l=df["low"].values, c=df["close"].values)
    try:
        return Market(sym, tf=f"TMP{tag}", end=end)
    finally:
        tmp.unlink()


def load(sym, end=None):
    """M15 (FTMO npz), M1 and M5 (the FTMO M1 csv) and the daily tick volume by server date."""
    df = pd.read_csv(ROOT / "backtest-data" / "m1" / f"{sym}_M1.csv.gz")
    df.index = pd.to_datetime(df.pop("time"), format="%Y%m%d %H%M%S")
    if end is not None:
        df = df[df.index < pd.Timestamp(end)]
    vol = df["volume"].groupby(df.index.normalize()).sum()
    r = df.resample("5min", label="left", closed="left")
    m5 = pd.DataFrame({"open": r["open"].first(), "high": r["high"].max(), "low": r["low"].min(),
                       "close": r["close"].last()}).dropna()
    return {"M15": Market(sym, tf="M15F", end=end), "M1": _market(sym, df, "M1"), "M5": _market(sym, m5, "M5"),
            "vol": vol}


# ── helpers on server days ────────────────────────────────────────────────

def days(m):
    """First bar of each server day, the day's OHLC from the bars, each bar's day row."""
    if getattr(m, "_dd", None) is None:
        new = np.r_[True, m.day_id[1:] != m.day_id[:-1]]
        st = np.flatnonzero(new)
        end = np.r_[st[1:], m.n]
        m._dd = SimpleNamespace(st=st, row=np.cumsum(new) - 1, o=m.o[st], h=np.maximum.reduceat(m.h, st),
                                l=np.minimum.reduceat(m.l, st), c=m.c[end - 1], date=m.t[st].normalize())
    return m._dd


def lag(x, k=1):
    x = np.asarray(x, float)
    out = np.full(len(x), np.nan)
    if k > 0:
        out[k:] = x[:-k]
    else:
        out[:k] = x[-k:]
    return out


def at_starts(m, vals, dtype=float, fill=np.nan):
    """Daily values on each day's first bar."""
    out = np.full(m.n, fill, dtype=dtype)
    out[days(m).st] = vals
    return out


def by_day(m, vals):
    """Daily values on every bar of the day."""
    return np.asarray(vals, float)[days(m).row]


def entries(m, lg, sh):
    v = np.where(lg, 1, np.where(sh, -1, 0))
    v[:WARM] = 0
    return at_starts(m, v, np.int8, 0)


def flags(m, x):
    return at_starts(m, np.asarray(x, bool), np.bool_, False)


def safety(m):
    """3 x Wilder ATR(14) of the previous completed day, on every bar."""
    dd = days(m)
    return 3.0 * lag(atr(dd.h, dd.l, dd.c, 14))[dd.row]


def hold_days(m, k):
    """For an entry at a day's first bar: the first later day start at least k calendar days on."""
    dd = days(m)
    did = m.day_id[dd.st]
    j = np.searchsorted(did, did + k, side="left")
    return at_starts(m, np.where(j < len(dd.st), dd.st[np.minimum(j, len(dd.st) - 1)], m.n), np.int64, m.n)


def before(m, x, how):
    """Running high (how='max') or low of the day over the bars before each bar."""
    dd = days(m)
    g = pd.Series(x).groupby(dd.row)
    run = (g.cummax() if how == "max" else g.cummin()).to_numpy()
    out = np.r_[np.nan, run[:-1]]
    out[dd.st] = -np.inf if how == "max" else np.inf
    return out


def tod(m):
    return m.hour * 60 + m.minute


def target_from_days(m, pos_day):
    """A position decided at a day's close is the target from the next day's first bar."""
    p = np.r_[0, np.asarray(pos_day)[:-1]].astype(float)
    p[: WARM + 1] = 0
    return p[days(m).row].astype(np.int8)


def shift_bar(x, fill=0):
    """A decision on bar i's close acts on bar i+1."""
    x = np.asarray(x)
    out = np.empty_like(x)
    out[0] = fill
    out[1:] = x[:-1]
    return out


def at_open(m, fn, warm=300):
    """TqSdk's view when a day's bar appears: the completed days plus a forming row whose OHLC are the open.
    Returns, per day, fn's values on that forming row (cur) and on the row before (prev)."""
    dd = days(m)
    N = len(dd.st)
    cur, prev = {}, {}
    for d in range(WARM, N):
        a = max(0, d - warm)
        f = pd.DataFrame({"open": np.r_[dd.o[a:d], dd.o[d]], "high": np.r_[dd.h[a:d], dd.o[d]],
                          "low": np.r_[dd.l[a:d], dd.o[d]], "close": np.r_[dd.c[a:d], dd.o[d]]})
        for key, v in fn(f).items():
            v = np.asarray(v, float)
            if key not in cur:
                cur[key], prev[key] = np.full(N, np.nan), np.full(N, np.nan)
            cur[key][d], prev[key][d] = v[-1], v[-2]
    return cur, prev


# ── tqsdk indicator formulas (tqsdk/ta.py, tafunc.py) ─────────────────────

def tq_atr(f, n):
    pc = f["close"].shift(1)
    tr = np.maximum(f["high"] - f["low"], np.maximum((pc - f["high"]).abs(), (pc - f["low"]).abs()))
    return tr.rolling(n).mean()


def tq_rsi(c, n):
    d = c - c.shift(1)
    up = pd.Series(np.where(d > 0, d, 0.0)).ewm(alpha=1.0 / n, adjust=False).mean()
    return up / d.abs().ewm(alpha=1.0 / n, adjust=False).mean() * 100


def wma(x, p):
    x = np.asarray(x, float)
    out = np.full(len(x), np.nan)
    if len(x) >= p:
        w = np.arange(1, p + 1, dtype=float)
        out[p - 1:] = sliding_window_view(x, p) @ w / w.sum()
    return out


def hma(x, p):
    return wma(2 * wma(x, p // 2) - wma(x, p), int(np.sqrt(p)))


# ── tqsdk demos (T1-T21) ──────────────────────────────────────────────────

def t_aroon(m, vol=None):
    def fn(f):
        out = {}
        for key, col, arg in (("up", "high", np.argmax), ("dn", "low", np.argmin)):
            x = f[col].to_numpy()
            v = np.zeros(len(x))
            v[9:] = (arg(sliding_window_view(x, 10), axis=1) + 1) * 10.0     # (10 - days since) / 10 * 100
            out[key] = v
        return out
    cur, prev = at_open(m, fn)
    cu, cd, pu, pdn = cur["up"], cur["dn"], prev["up"], prev["dn"]
    xu, xd = (pu < pdn) & (cu > cd), (pu > pdn) & (cu < cd)
    lg = xu | ((cu > 75) & (cd < 25))
    sh = ~lg & (xd | ((cd > 75) & (cu < 25)))
    return core(m, mk=entries(m, lg, sh), mxl=flags(m, xd), mxs=flags(m, xu), elif_mode=True, pct=0.012)


def t_cci(m, vol=None):
    cur, _ = at_open(m, lambda f: {"cci": cci(f["high"].to_numpy(), f["low"].to_numpy(), f["close"].to_numpy(), 10)})
    x = cur["cci"]
    state = np.where(x > 100, 1, np.where(x < -100, -1, 0))
    last = np.r_[0, state[:-1]]                          # the state of the previous evaluation
    lg, sh = (last == -1) & (state == 0), (last == 1) & (state == 0)
    return core(m, mk=entries(m, lg, sh), mxl=flags(m, sh), mxs=flags(m, lg), elif_mode=True, pct=0.01)


def t_cmo(m, vol=None):
    def fn(f):
        c = f["close"]
        d = c.diff()
        us = pd.Series(np.where(d > 0, d, 0.0)).rolling(6).sum()
        ds = pd.Series(np.where(d < 0, -d, 0.0)).rolling(6).sum()
        cmo = 100 * (us - ds) / (us + ds)
        return {"cmo": cmo, "sig": cmo.rolling(4).mean(), "slope": cmo.diff(2), "sma": c.rolling(10).mean(),
                "atr": tq_atr(f, 14)}
    cur, prev = at_open(m, fn)
    O = days(m).o
    cm, cs, sl, sm, a, pc, ps = cur["cmo"], cur["sig"], cur["slope"], cur["sma"], cur["atr"], prev["cmo"], prev["sig"]
    lg = (((pc < -50) & (cm > -50) & (O > sm) & (sl > 0)) | ((pc < ps) & (cm > cs) & (O > sm) & (cm > -30))
          | ((pc < 0) & (cm > 0) & (O > sm) & (pc < -10)))
    sh = ~lg & (((pc > 50) & (cm < 50) & (O < sm) & (sl < 0)) | ((pc > ps) & (cm < cs) & (O < sm) & (cm < 30))
                | ((pc > 0) & (cm < 0) & (O < sm) & (pc > 10)))
    xl = (((pc > ps) & (cm < cs) & (cm > 30)) | ((pc > 50) & (cm < 50) & (sl < 0))
          | ((pc > ps) & (cm < cs) & (O < sm)) | ((pc > 0) & (cm < 0) & (pc > 10)))
    xs = (((pc < ps) & (cm > cs) & (cm < -30)) | ((pc < -50) & (cm > -50) & (sl > 0))
          | ((pc < ps) & (cm > cs) & (O > sm)) | ((pc < 0) & (cm > 0) & (pc < -10)))
    return core(m, mk=entries(m, lg, sh), mxl=flags(m, xl), mxs=flags(m, xs), elif_mode=True,
                abs_l=at_starts(m, np.maximum(O - 2 * a, O * 0.992)), abs_s=at_starts(m, np.minimum(O + 2 * a, O * 1.008)))


def t_keltner(m, vol=None):
    """Checked on every M15 close against the forming day (high and low so far, close = the M15 close)."""
    dd = days(m)
    row, c = dd.row, m.c
    pe8 = lag(pd.Series(dd.c).ewm(span=8, adjust=False).mean().to_numpy())[row]
    pe5 = lag(pd.Series(dd.c).ewm(span=5, adjust=False).mean().to_numpy())[row]
    e8, e5 = (2 / 9) * c + (7 / 9) * pe8, (2 / 6) * c + (4 / 6) * pe5
    pcd = lag(dd.c)
    trd = np.maximum(dd.h - dd.l, np.maximum(np.abs(dd.h - pcd), np.abs(dd.l - pcd)))
    s6 = lag(pd.Series(trd).rolling(6).sum().to_numpy())[row]
    hi, lo, pc = pd.Series(m.h).groupby(row).cummax().to_numpy(), pd.Series(m.l).groupby(row).cummin().to_numpy(), pcd[row]
    a = (s6 + np.maximum(hi - lo, np.maximum(np.abs(hi - pc), np.abs(lo - pc)))) / 7
    mult = np.where(np.abs(e5 - e8) / c * 100 > 0.5, 1.5 * 0.8, 1.5)
    up, dn = e8 + mult * a, e8 - mult * a
    tr = np.sign(e5 - e8)
    ok = row >= WARM
    go = np.where(ok & (c > up) & (tr > 0), 1, np.where(ok & (c < dn) & (tr < 0), -1, 0)).astype(np.int8)
    return core(m, mk=shift_bar(go), mxl=shift_bar((c <= e8) | ((c < dn) & (tr < 0)), False),
                mxs=shift_bar((c >= e8) | ((c > up) & (tr > 0)), False), elif_mode=True,
                abs_l=shift_bar(c - 0.8 * a, np.nan), abs_s=shift_bar(c + 0.8 * a, np.nan), trail=0.8 * a / c)


def t_qstick(m, vol=None):
    def fn(f):
        return {"q": (f["close"] - f["open"]).rolling(10).mean(), "sma": f["close"].rolling(8).mean(), "atr": tq_atr(f, 14)}
    cur, prev = at_open(m, fn)
    O, cq, pq, a = days(m).o, cur["q"], prev["q"], cur["atr"]
    lg = (pq < 0) & (cq > 0) & (O > cur["sma"])
    sh = (pq > 0) & (cq < 0) & (O < cur["sma"])
    return core(m, mk=entries(m, lg, sh), mxl=flags(m, (pq > 0) & (cq < 0)), mxs=flags(m, (pq < 0) & (cq > 0)),
                elif_mode=True, abs_l=at_starts(m, O - 2 * a), abs_s=at_starts(m, O + 2 * a), hold_x=hold_days(m, 5))


def t_rsi(m, vol=None):
    cur, prev = at_open(m, lambda f: {"r": tq_rsi(f["close"], 6)})
    cr, pr = cur["r"], prev["r"]
    lg, sh = (pr < 35) & (cr > 35), (pr > 65) & (cr < 65)
    return core(m, mk=entries(m, lg, sh), mxl=flags(m, cr > 65), mxs=flags(m, cr < 35), elif_mode=True, pct=0.01,
                hold_x=hold_days(m, 1))


def t_trix(m, vol=None):
    def fn(f):
        e3 = f["close"].ewm(span=12, adjust=False).mean().ewm(span=12, adjust=False).mean().ewm(span=12, adjust=False).mean()
        trix = 100 * (e3 / e3.shift(1) - 1)
        return {"t": trix, "s": trix.rolling(9).mean(), "atr": tq_atr(f, 14)}
    cur, prev = at_open(m, fn)
    O, a = days(m).o, cur["atr"]
    up, dn = (prev["t"] < prev["s"]) & (cur["t"] > cur["s"]), (prev["t"] > prev["s"]) & (cur["t"] < cur["s"])
    return core(m, mk=entries(m, up, dn), mxl=flags(m, dn), mxs=flags(m, up), elif_mode=True,
                abs_l=at_starts(m, O - 2 * a), abs_s=at_starts(m, O + 2 * a),
                tp_abs_l=at_starts(m, O + 3 * a), tp_abs_s=at_starts(m, O - 3 * a))


def t_aberration(m, vol=None):
    def fn(f):
        mid, sd = f["close"].rolling(26).mean(), f["close"].rolling(26).std()
        return {"mid": mid, "top": mid + 2 * sd, "bot": mid - 2 * sd}
    cur, _ = at_open(m, fn)
    mid = by_day(m, cur["mid"])
    return core(m, bs=by_day(m, cur["top"]), ss=by_day(m, cur["bot"]), xl_lvl=mid, xs_lvl=mid, dist=safety(m))


def t_dualthrust(m, vol=None):
    dd = days(m)
    r = lambda x, how: getattr(pd.Series(x).rolling(5), how)().shift(1).to_numpy()  # noqa: E731
    rng = np.maximum(r(dd.h, "max") - r(dd.c, "min"), r(dd.c, "max") - r(dd.l, "min"))
    rng[:WARM] = np.nan
    buy, sell = by_day(m, dd.o + 0.2 * rng), by_day(m, dd.o - 0.2 * rng)
    return core(m, bs=buy, brev=buy, ss=sell, srev=sell, dist=safety(m))


def t_escalator(m, vol=None):
    cur, _ = at_open(m, lambda f: {"s": f["close"].rolling(8).mean(), "f": f["close"].rolling(40).mean()})
    dd = days(m)
    with np.errstate(divide="ignore", invalid="ignore"):
        rng = (dd.c - dd.l) / (dd.h - dd.l)
    r1, r2, c1 = lag(rng), lag(rng, 2), lag(dd.c)
    lg = (c1 > np.maximum(cur["s"], cur["f"])) & (r2 <= 0.25) & (r1 >= 0.75)
    sh = (c1 < np.minimum(cur["s"], cur["f"])) & (r2 >= 0.75) & (r1 <= 0.25)
    tick = m.pip / 10
    sl_l = at_starts(m, np.minimum(lag(dd.l), lag(dd.l, 2)) - tick)
    sl_s = at_starts(m, np.maximum(lag(dd.h), lag(dd.h, 2)) + tick)
    return core(m, mk=entries(m, lg, sh), abs_l=sl_l, abs_s=sl_s, upd_l=sl_l, upd_s=sl_s)


def t_fairy(m, vol=None):
    dd = days(m)
    row = dd.row
    top, bot, O = lag(dd.h)[row], lag(dd.l)[row], dd.o[row]
    lo_b, hi_b = before(m, m.l, "min"), before(m, m.h, "max")
    live = (tod(m) < CLOSE_MIN) & (row >= WARM)
    bs = np.where(live & (O < top) & (lo_b >= bot), top, np.nan)
    ss = np.where(live & (O > bot) & (hi_b <= top), bot, np.nan)
    return core(m, bs=bs, ss=ss, abs_l=O.astype(float), abs_s=O.astype(float), flat=tod(m) >= CLOSE_MIN)


@njit(cache=True)
def _fractal(o, h, l, c, warm):
    """tq fractal-trend.py on H1 bars, decided when bar t appears (its OHLC = its open)."""
    N = len(o)
    ent = np.zeros(N, np.int8); stp = np.full(N, np.nan); tgt = np.full(N, np.nan)
    xl = np.zeros(N, np.bool_); xs = np.zeros(N, np.bool_)
    have_b = False; b_lo = 0.0; b_hi = 0.0; b_off = 99
    have_r = False; r_lo = 0.0; r_hi = 0.0; r_off = 99
    for t in range(max(warm, 21), N):
        for i in range(max(2, t - 19), t - 1):
            isb = True; isr = True
            for j in range(1, 3):
                lp = l[i + j] if i + j < t else o[t]
                hp = h[i + j] if i + j < t else o[t]
                if l[i] >= l[i - j] or l[i] >= lp:
                    isb = False
                if h[i] <= h[i - j] or h[i] <= hp:
                    isr = False
            if isb:
                have_b = True; b_lo = l[i]; b_hi = h[i]; b_off = t - i
            if isr:
                have_r = True; r_lo = l[i]; r_hi = h[i]; r_off = t - i
        p = o[t]
        ma6 = (c[t - 5:t].sum() + p) / 6.0
        ma12 = (c[t - 11:t].sum() + p) / 12.0
        trs = abs(p - c[t - 1])
        for q in range(t - 9, t):
            pc = c[q - 1]
            trs += max(h[q] - l[q], max(abs(h[q] - pc), abs(l[q] - pc)))
        a = trs / 10.0
        if have_b and p > b_hi and ma6 > ma12:
            ent[t] = 1; stp[t] = b_lo - 1.2 * a; tgt[t] = p + 1.8 * (p - stp[t])
        elif have_r and p < r_lo and ma6 < ma12:
            ent[t] = -1; stp[t] = r_hi + 1.2 * a; tgt[t] = p - 1.8 * (stp[t] - p)
        xl[t] = p < ma6 or (have_r and r_off < 9 and p < r_lo)
        xs[t] = p > ma6 or (have_b and b_off < 9 and p > b_hi)
    return ent, stp, tgt, xl, xs


def t_fractal(m, vol=None):
    b, _ = resample(m, "1h")
    first = np.searchsorted(m.t.values, b.index.values)            # the M15 bar where each H1 bar appears
    ent, stp, tgt, xl, xs = _fractal(b["o"].to_numpy(), b["h"].to_numpy(), b["l"].to_numpy(), b["c"].to_numpy(), WARM)
    def place(v, fill, dt):
        out = np.full(m.n, fill, dt)
        out[first] = v
        return out
    return core(m, mk=place(ent, 0, np.int8), mxl=place(xl, False, np.bool_), mxs=place(xs, False, np.bool_),
                elif_mode=True, abs_l=place(np.where(ent > 0, stp, np.nan), np.nan, float),
                abs_s=place(np.where(ent < 0, stp, np.nan), np.nan, float),
                tp_abs_l=place(np.where(ent > 0, tgt, np.nan), np.nan, float),
                tp_abs_s=place(np.where(ent < 0, tgt, np.nan), np.nan, float))


def t_hull(m, vol=None):
    def fn(f):
        c = f["close"].to_numpy()
        return {"s": hma(c, 5), "l": hma(c, 30), "atr": tq_atr(f, 14)}
    cur, prev = at_open(m, fn)
    O, cs, cl, ps, pl, a = days(m).o, cur["s"], cur["l"], prev["s"], prev["l"], cur["atr"]
    up, dn = (ps <= pl) & (cs > cl), (ps >= pl) & (cs < cl)
    return core(m, mk=entries(m, up & (O > cl), dn & (O < cl)), mxl=flags(m, dn), mxs=flags(m, up), elif_mode=True,
                abs_l=at_starts(m, cl - 2 * a), abs_s=at_starts(m, cl + 2 * a),
                tp_abs_l=at_starts(m, O * 1.03), tp_abs_s=at_starts(m, O * 0.97),
                upd_l=at_starts(m, cs - 2 * a), upd_s=at_starts(m, cs + 2 * a), ratchet=True)


def t_momentum(m, vol=None):
    dd = days(m)
    ho = pd.Series(dd.h - dd.o).rolling(14).sum().shift(1).to_numpy()
    oc = pd.Series(dd.o - dd.l).rolling(14).sum().shift(1).to_numpy()
    ar = ho / np.where(oc == 0, m.pip / 10, oc) * 100
    return core(m, mk=entries(m, (ar > 110) & (ar < 150), (ar > 50) & (ar < 90)), mxl=flags(m, ar < 90),
                mxs=flags(m, ar > 110), dist=safety(m))


def t_pivot(m, vol=None):
    dd = days(m)
    H, L, C, O = lag(dd.h), lag(dd.l), lag(dd.c), dd.o
    P = (H + L + C) / 3
    piv = at_starts(m, P)
    return core(m, mk=entries(m, O < 2 * P - H, O > 2 * P - L), elif_mode=True,
                abs_l=at_starts(m, O * (1 - 0.0015)), abs_s=at_starts(m, O * (1 + 0.0015)),
                tp_abs_l=piv, tp_abs_s=piv, updt_l=piv, updt_s=piv)


def _rbreaker(m, day_only):
    dd = days(m)
    H, L, C = lag(dd.h), lag(dd.l), lag(dd.c)
    P = (H + L + C) / 3
    lv = {k: by_day(m, v) for k, v in dict(bb=H + 2 * (P - L), ssu=P + (H - L), sen=2 * P - L, ben=2 * P - H,
                                           bsu=P - (H - L), sbr=L - 2 * (H - P)).items()}
    live = dd.row >= WARM
    if day_only:
        live &= tod(m) < CLOSE_MIN
    hi_b, lo_b = before(m, m.h, "max"), before(m, m.l, "min")
    on = lambda x: np.where(live, x, np.nan)  # noqa: E731
    return core(m, bs=on(lv["bb"]), ss=on(lv["sbr"]), srev=on(np.where(hi_b > lv["ssu"], lv["sen"], np.nan)),
                brev=on(np.where(lo_b < lv["bsu"], lv["ben"], np.nan)), pct=0.026,
                flat=(tod(m) >= CLOSE_MIN) if day_only else _consts(m).zb)


def t_rbreaker(m, vol=None):
    return _rbreaker(m, False)


def t_rbreaker_day(m, vol=None):
    return _rbreaker(m, True)


def t_vortex(m, vol=None):
    def fn(f):
        pc = f["close"].shift(1)
        tr = np.maximum(np.maximum(f["high"] - f["low"], (f["high"] - pc).abs()), (f["low"] - pc).abs()).rolling(14).sum()
        return {"p": (f["high"] - f["low"].shift(1)).abs().rolling(14).sum() / tr,
                "m": (f["low"] - f["high"].shift(1)).abs().rolling(14).sum() / tr, "atr": tq_atr(f, 14)}
    cur, prev = at_open(m, fn)
    O, a, cp, cm, pp, pm = days(m).o, cur["atr"], cur["p"], cur["m"], prev["p"], prev["m"]
    up, dn = (pp <= pm) & (cp > cm), (pm <= pp) & (cm > cp)
    return core(m, mk=entries(m, up & (cp > 1), dn & (cm > 1)), mxl=flags(m, dn), mxs=flags(m, up), elif_mode=True,
                abs_l=at_starts(m, O - 2 * a), abs_s=at_starts(m, O + 2 * a))


def t_volume_price(m, vol):
    dd = days(m)
    v = vol.reindex(dd.date).to_numpy(dtype=float)
    pc = lag(dd.c)
    vpt = np.cumsum(np.nan_to_num(v * (dd.c - pc) / pc))
    ma = pd.Series(vpt).rolling(14).mean().to_numpy()
    inc = v > 1.5 * lag(pd.Series(v).rolling(13).mean().to_numpy())
    up, dn = vpt > ma, vpt < ma
    lg, sh = up & inc & (dd.c > pc), dn & inc & (dd.c < pc)
    # decided on the day's close, traded at the next day's first bar
    return core(m, mk=entries(m, lag(lg, 1) > 0, lag(sh, 1) > 0), mxl=flags(m, lag(dn & inc) > 0),
                mxs=flags(m, lag(up & inc) > 0), elif_mode=True, dist=safety(m))


def t_zscore(m, vol=None):
    def fn(f):
        c = f["close"]
        sd = c.rolling(14).std(ddof=0)
        return {"z": np.where(sd == 0, 0.0, (c - c.rolling(14).mean()) / sd)}
    cur, _ = at_open(m, fn)
    z = cur["z"]
    return core(m, mk=entries(m, z < -1.8, z > 1.8), mxl=flags(m, (z < -2.5) | (np.abs(z) <= 0.4)),
                mxs=flags(m, (z > 2.5) | (np.abs(z) <= 0.4)), elif_mode=True, dist=safety(m), hold_x=hold_days(m, 1))


def t_doublema(m, vol=None):
    """M1, decided when a bar appears: the averages end with that bar's open."""
    c, o = m.c, m.o
    s29, s59 = lag(pd.Series(c).rolling(29).sum().to_numpy()), lag(pd.Series(c).rolling(59).sum().to_numpy())
    s_cur, l_cur = (s29 + o) / 30, (s59 + o) / 60
    s_prev, l_prev = lag(sma(c, 30)), lag(sma(c, 60))
    dn = (l_prev < s_prev) & (l_cur > s_cur)
    up = (s_prev < l_prev) & (s_cur > l_cur)
    up[:WARM] = dn[:WARM] = False
    return core(m, mk=np.where(up, 1, np.where(dn, -1, 0)).astype(np.int8), mxl=dn, mxs=up, dist=safety(m))


# ── je-suis-tm quant-trading (J1-J8) ──────────────────────────────────────

def j_awesome(m, vol=None):
    dd = days(m)
    O, C = dd.o, dd.c
    med = (dd.h + dd.l) / 2
    m1, m2 = sma(med, 5), sma(med, 34)
    ao = m1 - m2
    pos, cum = np.zeros(len(O)), 0
    for i in range(2, len(O)):
        s = 0
        if O[i] > C[i] and O[i - 1] < C[i - 1] and O[i - 2] < C[i - 2] and ao[i - 1] > ao[i - 2] and ao[i - 1] < 0 and ao[i] < 0:
            s = 1
        if O[i] < C[i] and O[i - 1] > C[i - 1] and O[i - 2] > C[i - 2] and ao[i - 1] < ao[i - 2] and ao[i - 1] > 0 and ao[i] > 0:
            s = -1
        if m1[i] > m2[i]:
            s = 1 if cum + 1 <= 1 else 0
        if m1[i] < m2[i]:
            s = -1 if cum - 1 >= 0 else 0
        cum += s
        pos[i] = cum
    return units(m, target_from_days(m, pos), safety(m))


def j_shooting_star(m, vol=None):
    dd = days(m)
    O, H, L, C = dd.o, dd.h, dd.l, dd.c
    body_mean = np.cumsum(O - C) / np.arange(1, len(O) + 1)      # expanding, not the whole sample
    star = ((O >= C) & ((C - L) < 0.2 * np.abs(C - O)) & (np.abs(O - C) < np.abs(body_mean) * 0.5)
            & ((H - O) >= 2 * (O - C)) & (C >= lag(C)) & (lag(C) >= lag(C, 2))
            & (lag(H, -1) <= H) & (lag(C, -1) <= C))
    star[:WARM] = False
    s = np.flatnonzero(star)
    s = s[s + 2 < len(O)]
    mk = np.zeros(m.n, np.int8)
    mk[dd.st[s + 2]] = -1                                         # known after the next day's close
    hx = np.full(m.n, m.n, np.int64)
    hx[dd.st[s + 2]] = np.where(s + 8 < len(O), dd.st[np.minimum(s + 8, len(O) - 1)], m.n)
    return core(m, mk=mk, pct=0.05, tp_pct=0.05, hold_x=hx)


def j_rsi(m, vol=None):
    r = rsi(days(m).c, 14)
    return units(m, target_from_days(m, np.select([r < 30, r > 70], [1, -1], 0)), safety(m))


@njit(cache=True)
def _bollinger_w(p, mid, up, lo, sd, period, start):
    n = len(p)
    pos = np.zeros(n, np.int8)
    cum = 0
    for i in range(max(period, start), n):
        a = 0.0001 * p[i] / 1.30
        moveon = False
        threshold = 0.0
        if p[i] > up[i] and cum == 0:
            j = i
            for j in range(i, i - period, -1):
                if abs(mid[j] - p[j]) < a and abs(mid[j] - up[i]) < a:
                    moveon = True
                    break
            k = j
            if moveon:
                moveon = False
                for k in range(j, i - period, -1):
                    if abs(lo[k] - p[k]) < a:
                        threshold = p[k]; moveon = True
                        break
            if moveon:
                moveon = False
                for q in range(k, i - period, -1):
                    if mid[q] < p[q]:
                        moveon = True
                        break
            if moveon:
                moveon = False
                for r in range(i, j, -1):
                    if p[r] - lo[r] < a and p[r] > lo[r] and p[r] < threshold:
                        cum = 1; moveon = True
                        break
        if cum != 0 and sd[i] < a and not moveon:
            cum = 0
        pos[i] = cum
    return pos


def j_bollinger_w(m, vol=None):
    c = pd.Series(m.c)
    sd, mid = c.rolling(20).std().to_numpy(), c.rolling(20).mean().to_numpy()
    pos = _bollinger_w(m.c, mid, mid + 2 * sd, mid - 2 * sd, sd, 75, WARM)
    return units(m, shift_bar(pos), safety(m))


def j_macd(m, vol=None):
    c = pd.Series(days(m).c)
    pos = (c.rolling(5, min_periods=1).mean() >= c.rolling(34, min_periods=1).mean()).to_numpy().astype(int)
    pos[:5] = 0
    return units(m, target_from_days(m, pos), safety(m))


def _psar(H, L, C):
    N = len(C)
    trend, sar, real, ep, af = np.zeros(N, int), np.zeros(N), np.zeros(N), np.zeros(N), np.zeros(N)
    trend[1] = 1 if C[1] > C[0] else -1
    sar[1] = H[0] if trend[1] > 0 else L[0]
    real[1] = sar[1]
    ep[1] = H[1] if trend[1] > 0 else L[1]
    af[1] = 0.02
    for i in range(2, N):
        temp = sar[i - 1] + af[i - 1] * (ep[i - 1] - sar[i - 1])
        if trend[i - 1] < 0:
            sar[i] = max(temp, H[i - 1], H[i - 2])
            temp = 1 if sar[i] < H[i] else trend[i - 1] - 1
        else:
            sar[i] = min(temp, L[i - 1], L[i - 2])
            temp = -1 if sar[i] > L[i] else trend[i - 1] + 1
        trend[i] = temp
        if trend[i] < 0:
            ep[i] = min(L[i], ep[i - 1]) if trend[i] != -1 else L[i]
        else:
            ep[i] = max(H[i], ep[i - 1]) if trend[i] != 1 else H[i]
        if abs(trend[i]) == 1:
            real[i] = ep[i - 1]
            af[i] = 0.02
        else:
            real[i] = sar[i]
            af[i] = af[i - 1] if ep[i] == ep[i - 1] else min(0.2, af[i - 1] + 0.02)
    return real


def j_psar(m, vol=None):
    dd = days(m)
    return units(m, target_from_days(m, (_psar(dd.h, dd.l, dd.c) < dd.c).astype(int)), safety(m))


def j_heikin_ashi(m, vol=None):
    dd = days(m)
    hc = (dd.o + dd.c + dd.h + dd.l) / 4
    ho = np.empty(len(hc))
    ho[0] = dd.o[0]
    for i in range(1, len(hc)):
        ho[i] = (ho[i - 1] + hc[i - 1]) / 2
    hh = np.maximum.reduce([ho, hc, dd.l, dd.h])
    hl = np.minimum.reduce([ho, hc, dd.l, dd.h])
    pos, cum = np.zeros(len(hc)), 0
    for i in range(1, len(hc)):
        s = 0
        if ho[i] > hc[i] and ho[i] == hh[i] and abs(ho[i] - hc[i]) > abs(ho[i - 1] - hc[i - 1]) and ho[i - 1] > hc[i - 1]:
            s = 0 if cum + 1 > 3 else 1
        elif ho[i] < hc[i] and ho[i] == hl[i] and ho[i - 1] < hc[i - 1]:
            s = -cum if cum - 1 > 0 else (0 if cum - 1 < 0 else -1)
        cum += s
        pos[i] = cum
    return units(m, target_from_days(m, pos), safety(m))


def j_dualthrust(m, vol=None):
    """M1, New York 03:00-12:00; levels from the 5 previous sessions (the code's own row includes today's)."""
    t = m.ny_min
    nyd = ((m.ny_date - pd.Timestamp("2000-01-01")).days).to_numpy()
    sess = (t >= 180) & (t <= 720)
    s = pd.DataFrame({"d": nyd[sess], "o": m.o[sess], "h": m.h[sess], "l": m.l[sess], "c": m.c[sess]}).groupby("d")
    S = pd.DataFrame({"o": s["o"].first(), "h": s["h"].max(), "l": s["l"].min(), "c": s["c"].last()})
    r = lambda x, how: getattr(S[x].rolling(5), how)().shift(1)  # noqa: E731
    rng = np.maximum(r("h", "max") - r("c", "min"), r("c", "max") - r("l", "min"))
    up, dn = (S["o"] + 0.5 * rng).reindex(nyd).to_numpy(), (S["o"] - 0.5 * rng).reindex(nyd).to_numpy()
    win = (t >= 180) & (t < 720)
    raw = np.where(win & (m.c > up), 1.0, np.where(win & (m.c < dn), -1.0, np.nan))
    raw[~win] = 0.0                                   # flat outside the window, out at 12:00
    state = pd.Series(raw).ffill().fillna(0).to_numpy().copy()
    state[:WARM] = 0
    return units(m, shift_bar(state.astype(np.int8)), safety(m))


# ── vn.py CTA (V4-V7) ─────────────────────────────────────────────────────

def v_multi_timeframe(m, vol=None):
    """M5 decisions; the trend of the last M15 bar closed before the M5 bar's M15 block (vn.py updates it after)."""
    r5 = rsi(m.c, 14)
    b, nxt = resample(m, "15min")
    f, s = sma(b["c"].to_numpy(), 5), sma(b["c"].to_numpy(), 20)
    tr15 = np.where(f > s, 1.0, -1.0)
    tr15[:100] = 0
    trend = np.full(m.n, np.nan)
    ok = nxt < m.n
    trend[nxt[ok]] = tr15[ok]
    trend = np.nan_to_num(pd.Series(trend).ffill().to_numpy())
    live = (np.arange(m.n) >= WARM) & (trend != 0)
    go = np.where(live & (trend > 0) & (r5 >= 70), 1, np.where(live & (trend < 0) & (r5 <= 30), -1, 0)).astype(np.int8)
    return core(m, mk=shift_bar(go), mxl=shift_bar(live & ((trend < 0) | (r5 < 50)), False),
                mxs=shift_bar(live & ((trend > 0) | (r5 > 50)), False), elif_mode=True, dist=safety(m))


@njit(cache=True)
def _cci_n(h, l, c, n):
    tp = (h + l + c) / 3.0
    out = np.full(len(tp), np.nan)
    for i in range(n - 1, len(tp)):
        w = tp[i - n + 1:i + 1]
        mu = w.mean()
        md = np.abs(w - mu).mean()
        if md > 0:
            out[i] = (tp[i] - mu) / (0.015 * md)
    return out


def v_multi_signal(m, vol=None):
    r, k = rsi(m.c, 14), _cci_n(m.h, m.l, m.c, 30)
    s_r = np.where(r >= 70, 1, np.where(r <= 30, -1, 0))
    s_c = np.where(k >= 10, 1, np.where(k <= -10, -1, 0))
    b, nxt = resample(m, "5min")
    f, s = sma(b["c"].to_numpy(), 5), sma(b["c"].to_numpy(), 20)
    sm5 = np.where(f > s, 1.0, np.where(f < s, -1.0, 0.0))
    s_m = np.full(m.n, np.nan)
    ok = (nxt - 1 < m.n) & (nxt >= 1)
    s_m[nxt[ok] - 1] = sm5[ok]                       # updated on the close of the M5 bar's last minute
    s_m = np.nan_to_num(pd.Series(s_m).ffill().to_numpy())
    tgt = (s_r + s_c + s_m).astype(np.int8)
    tgt[:600] = 0                                    # 100 M5 bars for the slowest signal
    return units(m, shift_bar(tgt), safety(m))


def v_dualthrust(m, vol=None):
    dd = days(m)
    rng = lag(dd.h - dd.l)
    rng[:WARM] = np.nan
    le, se, O = by_day(m, dd.o + 0.4 * rng), by_day(m, dd.o - 0.6 * rng), by_day(m, dd.o)
    same = np.r_[False, m.day_id[1:] == m.day_id[:-1]]           # orders from bar i act in bar i+1 of the same day
    live = same & (tod(m) < CLOSE_MIN)
    pc = shift_bar(m.c, np.nan)
    on = lambda x: np.where(live, x, np.nan)  # noqa: E731
    return core(m, bs=on(np.where(pc > O, le, np.nan)), ss=on(np.where(pc <= O, se, np.nan)), brev=on(le), srev=on(se),
                abs_l=se, abs_s=le, flat=tod(m) >= CLOSE_MIN, once=True)


def v_double_ma(m, vol=None):
    f, s = sma(m.c, 10), sma(m.c, 20)
    xo, xb = (f > s) & (lag(f) < lag(s)), (f < s) & (lag(f) > lag(s))
    xo[:WARM] = xb[:WARM] = False
    d = np.where(xo, 1, np.where(xb, -1, 0)).astype(np.int8)
    return core(m, lim_d=shift_bar(d), lim_px=shift_bar(np.where(d != 0, m.c, np.nan), np.nan), dist=safety(m))


# name: (function, bars, minimum trades)
RULES = {
    "AROON": (t_aroon, "M15", 30), "CCI_TQ": (t_cci, "M15", 30), "CMO": (t_cmo, "M15", 30),
    "KELTNER_TQ": (t_keltner, "M15", 100), "QSTICK": (t_qstick, "M15", 30), "RSI_TQ": (t_rsi, "M15", 30),
    "TRIX": (t_trix, "M15", 30), "ABERRATION": (t_aberration, "M15", 30), "DUALTHRUST_TQ": (t_dualthrust, "M15", 30),
    "ESCALATOR": (t_escalator, "M15", 30), "FAIRY_FOUR_PRICE": (t_fairy, "M15", 100),
    "FRACTAL_TREND": (t_fractal, "M15", 100), "HULL": (t_hull, "M15", 30), "MOMENTUM_AR": (t_momentum, "M15", 30),
    "PIVOT_POINT": (t_pivot, "M15", 30), "RBREAKER": (t_rbreaker, "M15", 100),
    "RBREAKER_DAY": (t_rbreaker_day, "M15", 100), "VORTEX": (t_vortex, "M15", 30),
    "VOLUME_PRICE": (t_volume_price, "M15", 30), "ZSCORE": (t_zscore, "M15", 30), "DOUBLEMA_TQ": (t_doublema, "M1", 100),
    "AWESOME": (j_awesome, "M15", 30), "SHOOTING_STAR": (j_shooting_star, "M15", 30), "RSI_30_70": (j_rsi, "M15", 30),
    "BOLLINGER_W": (j_bollinger_w, "M1", 100), "MACD_OSC": (j_macd, "M15", 30), "PSAR_JS": (j_psar, "M15", 30),
    "HEIKIN_ASHI": (j_heikin_ashi, "M15", 30), "DUALTHRUST_JS": (j_dualthrust, "M1", 100),
    "MULTI_TIMEFRAME": (v_multi_timeframe, "M5", 100), "MULTI_SIGNAL": (v_multi_signal, "M1", 100),
    "DUALTHRUST_VN": (v_dualthrust, "M1", 100), "DOUBLE_MA_VN": (v_double_ma, "M1", 100),
}
MIN_TRADES = {k: v[2] for k, v in RULES.items()}


# ── checks ────────────────────────────────────────────────────────────────

def _toy(o, h, l, c, days_=None):
    n = len(o)
    m = Market.__new__(Market)
    m.name, m.n = "EURUSD", n
    m.t = pd.date_range("2024-01-02 10:00", periods=n, freq="15min")
    m.o, m.h, m.l, m.c = (np.asarray(x, float) for x in (o, h, l, c))
    m.spread = np.zeros(n); m.slip = 0.0; m.comm_px = 0.0; m.usd_to_px = 1e-5
    m.day_id = np.zeros(n, np.int64) if days_ is None else np.asarray(days_, np.int64)
    m.news_block = lambda: np.zeros(n, dtype=bool)
    return m


def self_check():
    r = lambda df: [round(x, 9) for x in df["r"]]  # noqa: E731
    flat5 = [1.0] * 5
    # market long at bar 1, stop 1 %: bar 2 trades through 0.99 -> -1 R
    m = _toy(flat5, flat5, [1, 1, 0.985, 1, 1], flat5)
    mk = np.array([0, 1, 0, 0, 0], np.int8)
    assert r(simulate(m, core(m, mk=mk, pct=0.01), swap=False)) == [-1.0]
    # buy stop 1.01 filled in bar 1, stop 1.00, target 1.03; bar 2 gaps to 1.035 -> out at the open, +2.5 R
    m = _toy([1, 1, 1.035, 1.035, 1.035], [1, 1.02, 1.04, 1.035, 1.035], [1, 1.005, 1.035, 1.035, 1.035], flat5)
    bs = np.array([np.nan, 1.01, np.nan, np.nan, np.nan])
    df = simulate(m, core(m, bs=bs, abs_l=np.full(5, 1.0), tp_abs_l=np.full(5, 1.03)), swap=False)
    assert r(df) == [2.5] and df["why"].iloc[0] == 2, df
    # reversal: long 1.00 (dist 0.05), bar 2 falls to the sell level 0.98 -> out -0.4 R, short at 0.98 to the end
    m = _toy([1, 1, 1, 0.96, 0.96], [1, 1, 1, 0.96, 0.96], [1, 1, 0.97, 0.96, 0.96], flat5)
    srev = np.array([np.nan, np.nan, 0.98, np.nan, np.nan])
    df = simulate(m, core(m, mk=mk, dist=np.full(5, 0.05), srev=srev), swap=False)
    assert r(df) == [-0.4, 0.4] and list(df["dir"]) == [1, -1], df
    # a short stopped by a rise, then a buy stop above it fills in the same bar
    m = _toy(flat5, [1, 1, 1.05, 1.05, 1.05], [1, 1, 1, 1.05, 1.05], flat5)
    bs = np.array([np.nan, np.nan, 1.03, np.nan, np.nan])
    df = simulate(m, core(m, mk=-mk, abs_s=np.full(5, 1.02), bs=bs, dist=np.full(5, 0.1)), swap=False)
    assert list(df["dir"]) == [-1, 1] and r(df)[0] == -1.0 and abs(df["entry"].iloc[1] - 1.03) < 1e-12, df
    # elif: an exit signal at the open blocks the entry signal of the same bar; without elif the trade reverses
    m = _toy(flat5, flat5, flat5, flat5)
    mk2 = np.array([0, 1, 0, -1, 0], np.int8)
    mxl = np.array([0, 0, 0, 1, 0], bool)
    assert len(simulate(m, core(m, mk=mk2, mxl=mxl, dist=np.full(5, 0.1), elif_mode=True), swap=False)) == 1
    assert len(simulate(m, core(m, mk=mk2, mxl=mxl, dist=np.full(5, 0.1)), swap=False)) == 2
    # once a day per side: the second touch of the buy stop the same day is ignored
    m = _toy(flat5, [1, 1.02, 1.02, 1.02, 1.02], [1, 1, 0.97, 1, 1], flat5)
    bs = np.full(5, 1.01)
    df = simulate(m, core(m, bs=bs, abs_l=np.full(5, 0.98), once=True), swap=False)
    assert len(df) == 1 and df["why"].iloc[0] == 1, df
    # buy limit at 0.99 filled when the bar reaches it, at the open if it opens below
    m = _toy([1, 0.985, 1, 1, 1], [1, 1, 1, 1, 1], [1, 0.98, 1, 1, 1], flat5)
    lim = np.array([0, 1, 0, 0, 0], np.int8)
    df = simulate(m, core(m, lim_d=lim, lim_px=np.full(5, 0.99), dist=np.full(5, 0.1)), swap=False)
    assert abs(df["entry"].iloc[0] - 0.985) < 1e-12, df
    # trailing: long 1.00, closes 1.02 then 1.04, trail 1 %: stop 1.0296 in force in bar 4
    m = _toy([1, 1, 1.02, 1.04, 1.03], [1, 1, 1.02, 1.04, 1.03], [1, 1, 1.02, 1.04, 1.0], [1, 1, 1.02, 1.04, 1.03])
    df = simulate(m, core(m, mk=mk, dist=np.full(5, 0.01), trail=np.full(5, 0.01)), swap=False)
    assert abs(df["exit"].iloc[0] - 1.04 * 0.99) < 1e-12, df
    # units: target 0,1,1,2,2,0 -> two units, both closed at bar 5's open; then 0,2,2,1 closes the oldest
    m = _toy([1.0] * 6, [1.0] * 6, [1.0] * 6, [1.0] * 6)
    df = simulate(m, units(m, [0, 1, 1, 2, 2, 0], np.full(6, 0.1)), swap=False)
    assert list(df["e"]) == [1, 3] and list(df["x"]) == [5, 5], df
    df = simulate(m, units(m, [0, 2, 2, 1, 1, 1], np.full(6, 0.1)), swap=False)
    assert sorted(zip(df["e"], df["x"])) == [(1, 3), (1, 5)] and len(df) == 2, df
    # a unit stopped is not reopened while the target stays
    m = _toy([1.0] * 6, [1.0] * 6, [1, 1, 0.8, 1, 1, 1], [1.0] * 6)
    df = simulate(m, units(m, [0, 1, 1, 1, 1, 1], np.full(6, 0.1)), swap=False)
    assert len(df) == 1 and df["why"].iloc[0] == 1, df
    print("simulators ok")


def _compare(rule, a, b, k, n_cut):
    for key, x in a.items():
        if not isinstance(x, np.ndarray) or key == "kind":
            continue
        y = b[key]
        if key == "hold_x":
            x, y = x[:k], y[:k]
            inside = x < n_cut
            assert np.array_equal(x[inside], y[inside]) and np.all(y[~inside] >= n_cut), (rule, key)
            continue
        assert np.allclose(np.nan_to_num(np.asarray(x[:k], float), nan=-9, posinf=9e9, neginf=-9e9),
                           np.nan_to_num(np.asarray(y[:k], float), nan=-9, posinf=9e9, neginf=-9e9)), (rule, key)


def lookahead_check(sym="XAUUSD", cut="2024-01-15"):
    """Every signal array on data cut at `cut` (a Monday 00:00: no day is split) equals the full-data one on every
    bar before the cut; an exit planned beyond the cut must be beyond it in both."""
    full, part = load(sym), load(sym, end=cut)
    for rule, (fn, tf, _) in RULES.items():
        a, b = fn(full[tf], full["vol"]), fn(part[tf], part["vol"])
        _compare(rule, a, b, part[tf].n, part[tf].n)
        print("look-ahead ok", rule, flush=True)


# ── run ───────────────────────────────────────────────────────────────────

def evaluate(rule, sym, data):
    fn, tf, _ = RULES[rule]
    m = data[tf]
    sig = fn(m, data["vol"])
    base = simulate(m, sig)
    s = stats(base)
    if s["n"]:
        s["mean_r_cost2"] = float(simulate(m, sig, spread_mult=2.0, slip_mult=2.0)["r"].mean())
        base.to_pickle(OUT / "trades" / f"{rule}_{sym}.pkl")
    return dict(rule=rule, sym=sym, **s)


if __name__ == "__main__":
    (OUT / "trades").mkdir(parents=True, exist_ok=True)
    self_check()
    lookahead_check()
    if "--check" in sys.argv:
        sys.exit(0)
    rows = []
    for sym in SYMS:
        data = load(sym)
        for rule in RULES:
            rows.append(evaluate(rule, sym, data))
            x = rows[-1]
            print(rule, sym, x.get("n"), round(x.get("mean_r", np.nan), 3), round(x.get("t", np.nan), 2), flush=True)
        json.dump(rows, open(OUT / "all_results.json", "w"), indent=1, default=float)
    v = verdicts(rows, MIN_TRADES)
    v.to_csv(OUT / "all_verdicts.csv", index=False)
    print(v[["rule", "sym", "n", "mean_r", "t", "p", "mean_a", "mean_b", "mean_r_cost2", "verdict"]].round(3).to_string())

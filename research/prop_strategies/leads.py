"""Three published leads on US100 and the frozen IBS setting replayed on FTMO daily bars. Research only.

Rules, verdict windows and the decision rule were written in PLAN.md ("Extension of 2026-11-09 evening")
before this file ran. One published setting per lead, no grid.
    python leads.py --build     M1 bars of the New York cash session (data/US100_M1.npz), once
    python leads.py --check     look-ahead and structure checks
    python leads.py             run, print and save everything under results/
"""
import copy
import json
import sys

import numpy as np
import pandas as pd

from analysis import HERE, PERIODS, cut, deflated_sharpe, grids, load_trades, metrics, save_json
from engine import Market, run, swap_amount
from rules import _place, atr, blank, index_at, sma

CP = np.arange(600, 931, 30)                 # checkpoints 10:00 ... 15:30 New York, in minutes
END = pd.Timestamp("2026-10-31")
WINDOWS = {"noise_area": (pd.Timestamp("2024-06-01"), END), "formed_orb": (pd.Timestamp("2018-01-01"), END),
           "overnight": (pd.Timestamp("2013-01-01"), END)}
ALPHA = 0.05 / 3
N_TRIALS = 2607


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


def formed_orb(m: Market):
    """L2, M1 bars. First 5 minutes close up, previous close above its 200-day average: long 09:35 to 15:55."""
    sig = blank(m)
    sig["block"] = np.zeros(m.n, dtype=bool)        # the 09:35 entry is never within 2 min of 08:30, 10:00 or 14:00
    b, last = rth_daily(m)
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


LEADS = {"noise_area": (noise_area, "M15"), "formed_orb": (formed_orb, "M1"), "overnight": (overnight, "M15")}


def proportional(m: Market):
    """Same market with today's cost in proportion of the price: 2.7 points at the 2025-10 to 2026-10 mean price.
    shortcut: slippage folded into the spread (same round-trip cost, a short's stop sees an ask 1 point wider)."""
    ref = m.c[m.t >= pd.Timestamp("2025-10-01")].mean()
    m2 = copy.copy(m)
    m2.spread = (m.spread + m.slip) * m.c / ref
    m2.slip = 0.0
    return m2


def row_of(tr, start, end):
    mm = metrics(cut(tr, start, end), start, end)
    keys = ("trades", "expectancy_r", "gross_expectancy_r", "profit_factor", "win_rate", "avg_rr", "net_r", "max_dd_r",
            "worst_day_r", "max_losing_streak", "sharpe", "sortino", "calmar", "t_stat", "p_value")
    return {k: mm.get(k, np.nan) for k in keys}, mm


def verdict(name, tr, tr_costs):
    s, e = WINDOWS[name]
    r, mm = row_of(tr, s, e)
    if name == "overnight":
        parts = [(max(a, s), b) for a, b in PERIODS.values()]
    else:
        mid = s + (e - s) / 2
        parts = [(s, mid), (mid, e)]
    if name == "formed_orb":
        parts.append(PERIODS["TEST"])
    sub = [row_of(tr, a, b)[0]["expectancy_r"] for a, b in parts]
    costs = row_of(tr_costs, s, e)[0]["expectancy_r"]
    checks = {"a_200_trades": bool(r["trades"] >= 200),
              "b_positive_p_under_0.0167": bool(r["trades"] > 2 and r["expectancy_r"] > 0 and r["p_value"] < ALPHA),
              "c_positive_in_each_part": bool(all(x > 0 for x in sub)),
              "d_positive_with_costs_x1.5_x2": bool(costs > 0)}
    sr_std = json.load(open(HERE / "results" / "phase4_meta.json"))["sr_std_daily"]
    dsr = {}
    if r["trades"] > 2:
        args = (mm["sr_daily"], N_TRIALS)
        dsr = {"dsr_trial_dispersion": deflated_sharpe(*args, sr_std, mm["n_days"], mm["skew"], mm["kurt"]),
               "dsr_noise_only": deflated_sharpe(*args, 1 / np.sqrt(mm["n_days"]), mm["n_days"], mm["skew"], mm["kurt"])}
    return {"lead": name, "window": f"{s.date()} to {e.date()}", **r,
            "parts_expectancy": [round(float(x), 4) for x in sub], "expectancy_costs_x1.5_x2": costs, **checks, **dsr,
            "verdict": "lead for a paper forward test" if all(checks.values()) else "rejected"}


def ibs_daily(d, eng, spread, slip=1.0, thr=0.2, sl_atr=2.0, max_days=5):
    """The frozen IBS setting on daily bars (time, open, high, low, close). Stop on each day's low, a gap under it
    fills at the open."""
    t = pd.to_datetime(d["time"], unit="s").to_numpy()
    o, h, l, c = (d[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    x = (c - l) / np.where(h - l == 0, np.nan, h - l)
    a = atr(h, l, c, 14)
    half, rows, pos = slip / 2, [], None
    for j in range(15, len(d)):
        if pos is not None:                                       # exits at the open first, as the engine
            e, px, sl = pos
            if x[j - 1] > 0.8 or j >= e + max_days:
                rows.append((e, j, px, o[j] - half, sl, 4))
                pos = None
        if pos is None and x[j - 1] < thr:
            px, sl = o[j] + spread + half, c[j - 1] - sl_atr * a[j - 1]
            if px - sl > 0:
                pos = (j, px, sl)
        if pos is not None and l[j] <= pos[2]:
            e, px, sl = pos
            rows.append((e, j, px, (min(o[j], sl) if j > e else sl) - half, sl, 1))
            pos = None
    tr = pd.DataFrame(rows, columns=["e", "x", "entry", "exit", "sl", "why"])
    hour = np.timedelta64(1, "h")                              # the index opens at 01:00 server
    tr["entry_time"], tr["exit_time"] = t[tr["e"].to_numpy()] + hour, t[tr["x"].to_numpy()] + hour
    risk = tr["entry"] - tr["sl"]
    tr["gross_r"] = (tr["exit"] - tr["entry"]) / risk
    swap = [swap_amount(eng, "buy", 1.0, a_, b_, p) for a_, b_, p in zip(tr["entry_time"], tr["exit_time"], tr["entry"])]
    tr["swap_r"] = np.array(swap) / risk.to_numpy()
    tr["r"] = tr["gross_r"] + tr["swap_r"]
    return tr


def build_m1():
    from data_prep import load_m1
    df = load_m1("NSXUSD", "US100")
    ny = df.index - pd.Timedelta(hours=7)
    mins = ny.hour * 60 + ny.minute
    df = df[(mins >= 570) & (mins < 960)]
    np.savez_compressed(HERE / "data" / "US100_M1.npz", t=df.index.values.astype("datetime64[ns]").astype(np.int64),
                        **{k: df[k].to_numpy() for k in "ohlc"})
    print(f"US100 M1 cash session: {len(df):,} bars, {df.index[0]} to {df.index[-1]}")


def check():
    for name, (fn, tf) in LEADS.items():
        full = Market("US100", "2020-01-01", "2022-07-01", tf)   # 200 sessions of warm-up for the daily average
        part = Market("US100", "2020-01-01", "2022-03-15", tf)
        a, b = fn(full), fn(part)
        k = part.n - (400 if tf == "M1" else 100)             # before the cut day: its time exits point past the cut
        for key in ("entry", "sl", "exit_long", "exit_short"):
            assert np.allclose(a[key][:k].astype(float), b[key][:k].astype(float), equal_nan=True), (name, key)
        tr = run(full, a)
        ny = lambda times: pd.DatetimeIndex(times) - pd.Timedelta(hours=7)   # noqa: E731
        en, ex = ny(tr["entry_time"]), ny(tr["exit_time"])
        em = en.hour * 60 + en.minute
        assert (tr["risk"] > 0).all() and (tr["swap_r"] == 0).all() and len(tr) > 50, name
        if name == "noise_area":
            assert np.isin(em, CP).all() and (ex.hour * 60 + ex.minute <= 960).mean() > 0.97
            # one band by brute force: 2022-01-12 at 11:00, from the raw bars
            day = pd.Timestamp("2022-01-12")
            sess = [d_ for d_ in pd.unique(full.ny_date[(full.ny_min == 570)]) if d_ < day][-14:]
            mv = []
            for d_ in sess:
                o_ = full.o[(full.ny_date == d_) & (full.ny_min == 570)][0]
                p_ = full.c[(full.ny_date == d_) & (full.ny_min == 645)]
                mv.append(abs(p_[0] / o_ - 1))
            o_ = full.o[(full.ny_date == day) & (full.ny_min == 570)][0]
            pc = full.c[(full.ny_date == sess[-1]) & (full.ny_min < 960)][-1]
            p_ = full.c[(full.ny_date == day) & (full.ny_min == 645)][0]
            ub, lb = max(o_, pc) * (1 + np.mean(mv)), min(o_, pc) * (1 - np.mean(mv))
            i = np.flatnonzero((full.ny_date == day) & (full.ny_min == 660))[0]
            assert abs(a["_ub"][i] - ub) < 1e-6 and abs(a["_lb"][i] - lb) < 1e-6, (a["_ub"][i], ub, a["_lb"][i], lb)
            want = 1 if p_ > ub else (-1 if p_ < lb else 0)
            assert bool(a["exit_long"][i]) == (want != 1) and bool(a["exit_short"][i]) == (want != -1)
        elif name == "formed_orb":
            assert (em == 575).all() and (ex.hour * 60 + ex.minute <= 955).all()
        else:
            assert ((em >= 1080) & (em <= 1110)).all() and np.isin(en.dayofweek, (6, 1, 2, 3)).all()
        print(f"{name}: look-ahead and structure ok ({len(tr)} trades on the check span)")
    # daily IBS loop on a hand case: 16 flat days (range 10), a weak close, entry at the next open
    n = 20
    d = pd.DataFrame({"time": (pd.date_range("2024-01-01", periods=n, freq="D").astype("int64") // 10**9),
                      "open": 100.0, "high": 105.0, "low": 95.0, "close": 100.0})
    d.loc[16, ["close"]] = 96.0                                   # IBS 0.1 on day 16 -> buy the open of day 17
    d.loc[17, ["open", "high", "low", "close"]] = [100.0, 106.0, 99.0, 105.5]   # IBS 0.93 -> out at the open of day 18
    d.loc[18, ["open"]] = 104.0
    tr = ibs_daily(d, "US100.cash", spread=2.0, slip=1.0)
    h_, l_, c_ = (d[k].to_numpy(float) for k in ("high", "low", "close"))
    stop = 96.0 - 2.0 * atr(h_, l_, c_, 14)[16]
    assert len(tr) == 1 and tr["e"][0] == 17 and tr["x"][0] == 18 and tr["why"][0] == 4, tr
    assert abs(tr["entry"][0] - 102.5) < 1e-9 and abs(tr["exit"][0] - 103.5) < 1e-9 and abs(tr["sl"][0] - stop) < 1e-9
    assert abs(tr["gross_r"][0] - 1.0 / (102.5 - stop)) < 1e-9
    d.loc[17, ["low", "close"]] = [50.0, 100.0]                   # the stop is touched on the entry day: out at the stop
    tr = ibs_daily(d, "US100.cash", spread=2.0, slip=1.0)
    assert tr["why"][0] == 1 and tr["x"][0] == 17 and abs(tr["exit"][0] - (stop - 0.5)) < 1e-9, tr
    print("leads checks ok")


def main():
    pd.set_option("display.width", 250)
    (HERE / "data" / "trades_leads").mkdir(exist_ok=True)
    summary, years, verdicts = [], [], []
    for name, (fn, tf) in LEADS.items():
        m = Market("US100", tf=tf)
        sig = fn(m)
        tr = run(m, sig)
        tr.to_pickle(HERE / "data" / "trades_leads" / f"{name}.pkl")
        variants = {"base": tr, "costs_x1.5_x2": run(m, sig, spread_mult=1.5, slip_mult=2.0),
                    "one_bar_late": run(m, sig, delay=1)}
        mp = proportional(m)
        variants["proportional_costs"] = run(mp, fn(mp))
        if name == "noise_area":
            variants["no_news_block"] = run(m, dict(sig, block=np.zeros(m.n, dtype=bool)))
            variants["long_only"], variants["short_only"] = tr[tr["dir"] > 0], tr[tr["dir"] < 0]
        s, e = WINDOWS[name]
        for vname, v in variants.items():
            for wname, (a, b) in {"verdict_window": (s, e), "before_window": (pd.Timestamp("2013-01-01"), s),
                                  "study_test_2023-11_2026-10": PERIODS["TEST"]}.items():
                if a < b:
                    summary.append({"lead": name, "variant": vname, "window": wname, **row_of(v, a, b)[0]})
        for vname in ("base", "proportional_costs"):
            v = variants[vname]
            g = v.groupby(v["entry_time"].dt.year)["r"]
            for y in g.groups:
                years.append({"lead": name, "variant": vname, "year": y, "trades": int(g.size()[y]),
                              "expectancy_r": float(g.mean()[y]), "net_r": float(g.sum()[y])})
        late = (pd.DatetimeIndex(tr["exit_time"]) - pd.DatetimeIndex(tr["entry_time"])) > pd.Timedelta(hours=20)
        verdicts.append({**verdict(name, tr, variants["costs_x1.5_x2"]), "stops": int((tr["why"] == 1).sum()),
                         "trades_all_years": len(tr), "held_over_20h": int(late.sum())})
        print(f"{name}: {len(tr)} trades 2012-2026, verdict {verdicts[-1]['verdict']}", flush=True)
    S, Y = pd.DataFrame(summary), pd.DataFrame(years)
    S.to_csv(HERE / "results" / "leads_summary.csv", index=False)
    Y.to_csv(HERE / "results" / "leads_years.csv", index=False)
    save_json(verdicts, HERE / "results" / "leads_verdict.json")
    cols = ["lead", "variant", "window", "trades", "expectancy_r", "gross_expectancy_r", "profit_factor", "win_rate",
            "max_dd_r", "worst_day_r", "sharpe", "p_value"]
    print("\n" + S[cols].round(3).to_string(index=False))
    print("\nexpectancy (R) and trades by year, base costs | proportional costs")
    print(Y.pivot_table(index="year", columns=["lead", "variant"], values="expectancy_r").round(3).to_string())
    print(Y[Y["variant"] == "base"].pivot_table(index="year", columns="lead", values="trades").to_string())
    print("\n" + json.dumps(verdicts, indent=1, default=str))

    # IBS, frozen US100 setting, on FTMO daily bars
    final = next(i for i, p in enumerate(grids()["ibs"]) if p == dict(thr=0.2, exit="ibs", sl_atr=2.0, sides="long"))
    rows = []
    for sym, spread in (("US100.cash", 1.7), ("US30.cash", 2.5)):
        tr = ibs_daily(pd.DataFrame(json.load(open(HERE / "data" / "mt5" / f"{sym}_D1.json"))), sym, spread)
        tr.to_pickle(HERE / "data" / "trades_leads" / f"ibs_{sym}.pkl")
        a, b = tr["entry_time"].min().normalize(), END
        rows.append({"data": f"FTMO D1 {sym}", "from": a.date(), **row_of(tr, a, b)[0], "swap_r_per_trade": tr["swap_r"].mean()})
        if sym == "US100.cash":
            hd = load_trades("ibs", "US100").query("combo == @final")
            rows.append({"data": "HistData M15 US100 (study), same dates", "from": a.date(), **row_of(hd, a, b)[0],
                         "swap_r_per_trade": cut(hd, a, b)["swap_r"].mean()})
            for (x, y), lab in ((PERIODS["TEST"], "test 2023-11 to 2026-10"),):
                rows.append({"data": f"FTMO D1 {sym}, {lab}", "from": x.date(), **row_of(tr, x, y)[0]})
                rows.append({"data": f"HistData M15 US100 (study), {lab}", "from": x.date(), **row_of(hd, x, y)[0]})
    R = pd.DataFrame(rows)
    R.to_csv(HERE / "results" / "ibs_ftmo_bars.csv", index=False)
    # per-symbol configs of this extension (the study's own are written by phase6.py)
    rules_ = {"noise_area": "bandes sur 14 séances, contrôle toutes les 30 min de 10:00 à 15:30 New York, stop 0,5 ATR14, sortie 16:00",
              "formed_orb": "1re bougie de 5 min en hausse, clôture veille > moyenne 200 jours, achat 09:35, stop 0,05 ATR14, sortie 15:55",
              "overnight": "dim/mar/mer/jeu 18:00 New York si clôture > moyenne 200 jours, stop 0,5 ATR14, sortie 09:30"}
    keep = ("window", "trades", "expectancy_r", "profit_factor", "win_rate", "max_dd_r", "worst_day_r", "p_value",
            "parts_expectancy", "expectancy_costs_x1.5_x2", "dsr_noise_only", "verdict")
    cfg = {v["lead"]: {"regles": rules_[v["lead"]], **{k: v[k] for k in keep}} for v in verdicts}
    us30 = R[R["data"] == "FTMO D1 US30.cash"].iloc[0]
    ibs30 = {"ibs": {"parametres": "{'thr': 0.2, 'exit': 'ibs', 'sl_atr': 2.0, 'sides': 'long'} (réglage figé de US100, non réoptimisé)",
                     "donnees": f"barres journalières FTMO depuis {us30['from']}",
                     **{k: float(us30[k]) for k in ("trades", "expectancy_r", "profit_factor", "max_dd_r", "worst_day_r", "p_value")},
                     "verdict": "non validée : espérance positive mais non significative, et aucune optimisation possible (historique M15 trop court)"}}
    for name, obj in (("US100_pistes", cfg), ("US30", ibs30)):
        with open(HERE / "results" / "configs" / f"{name}.json", "w", encoding="utf-8") as f:
            json.dump(obj, f, indent=1, ensure_ascii=False, default=str)
    print("\nIBS, frozen setting {thr 0.2, exit ibs, stop 2 ATR, long}\n" + R[["data", "from", "trades", "expectancy_r",
          "gross_expectancy_r", "profit_factor", "win_rate", "max_dd_r", "worst_day_r", "sharpe", "p_value",
          "swap_r_per_trade"]].round(3).to_string(index=False))


def explore_overnight():
    """After the verdict, not part of it: L3 at today's relative costs, and what is left once the index's own
    daily move is taken out (residual.py: Newey-West regression of daily R on the US100 and US500 returns)."""
    from residual import SPAN, analyse, market_returns
    m = Market("US100")
    mp = proportional(m)
    sig = overnight(mp)
    tr, stress = run(mp, sig), run(mp, sig, spread_mult=(1.7 * 1.5 + 1.0 * 2) / 2.7)
    s, e = WINDOWS["overnight"]
    out = {"proportional_costs": {**{k: row_of(tr, max(a, s), b)[0]["expectancy_r"] for k, (a, b) in PERIODS.items()},
                                  "window": row_of(tr, s, e)[0], "expectancy_costs_x1.5_x2": row_of(stress, s, e)[0]["expectancy_r"],
                                  "years_positive": int((tr.groupby(tr["entry_time"].dt.year)["r"].mean() > 0).sum()),
                                  "years": int(tr["entry_time"].dt.year.nunique())}}
    days = pd.bdate_range(SPAN[0], SPAN[1] - pd.Timedelta(days=1))
    mkt = {x: market_returns(x, days) for x in ("US100", "US500")}
    for label, t in (("residual_base_costs", pd.read_pickle(HERE / "data" / "trades_leads" / "overnight.pkl")),
                     ("residual_proportional_costs", tr)):
        r = analyse(t, "US100", mkt)
        out[label] = {k: r[k] for k in ("trades", "mean_r_day", "alpha_m1", "p_m1", "r2_m1", "alpha_m2", "p_m2",
                                         "alpha_m3", "p_m3", "share_blocks_pos", "n_blocks")} | {"beta_own": r["betas_m1"][0]}
    save_json(out, HERE / "results" / "leads_overnight_explore.json")
    print(json.dumps(out, indent=1, default=float))


def chart():
    """Cumulative R of each lead, 2013 to 2026, with the study's costs and with today's relative costs."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    blue, orange, ink, muted, surface = "#2a78d6", "#eb6834", "#0b0b0b", "#52514e", "#fcfcfb"
    titles = {"noise_area": "L1 noise area (10:00-16:00 New York)", "formed_orb": "L2 ORB formé, achat seul",
              "overnight": "L3 nuit, achat 18:00 -> 09:30"}
    fig, axes = plt.subplots(1, 3, figsize=(13, 4.2), facecolor=surface)
    for ax, (name, (fn, tf)) in zip(axes, LEADS.items()):
        m = Market("US100", tf=tf)
        mp = proportional(m)
        for tr, color, label in ((run(m, fn(m)), blue, "coûts de l'étude (points fixes)"),
                                 (run(mp, fn(mp)), orange, "coûts d'aujourd'hui en proportion du prix")):
            tr = tr[tr["entry_time"] >= "2013-01-01"]
            ax.plot(tr["exit_time"], tr["r"].cumsum(), color=color, lw=2, label=label)
            ax.annotate(f"{tr['r'].sum():+.0f} R", (tr["exit_time"].iloc[-1], tr["r"].sum()), xytext=(4, 0),
                        textcoords="offset points", color=ink, fontsize=8, va="center")
        ax.axvline(WINDOWS[name][0], color=muted, ls="--", lw=1)
        ax.axhline(0, color=muted, lw=0.6)
        ax.set_title(titles[name], fontsize=10, color=ink, loc="left")
        ax.set_facecolor(surface)
        ax.grid(axis="y", color="#e4e3df", lw=0.6)
        ax.tick_params(colors=muted, labelsize=8)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        for side in ("left", "bottom"):
            ax.spines[side].set_color("#c9c8c2")
        ax.margins(x=0.12)
    axes[0].set_ylabel("R cumulé", color=muted, fontsize=9)
    fig.legend(*axes[0].get_legend_handles_labels(), fontsize=9, frameon=False, loc="lower center", ncol=2, labelcolor=ink)
    fig.suptitle("Trois pistes sur US100 : R cumulé net, 2013-2026 (pointillé = début de la fenêtre de verdict)",
                 fontsize=11, color=ink, x=0.01, ha="left")
    fig.tight_layout(rect=(0, 0.07, 1, 1))
    fig.savefig(HERE / "results" / "charts" / "leads_equity.png", dpi=110, facecolor=surface)
    print("chart saved")


if __name__ == "__main__":
    if "--chart" in sys.argv:
        chart()
    elif "--explore" in sys.argv:
        explore_overnight()
    elif "--build" in sys.argv:
        build_m1()
    elif "--check" in sys.argv:
        check()
    else:
        main()

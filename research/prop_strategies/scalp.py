"""Four published scalping rules on M1 bars with FTMO costs, 6 rule-symbol tests. Research only.

Rules, verdict windows and the decision rule were written in PLAN.md ("Extension of 2026-11-10") and
committed (c542fe5) before this file ran. One setting per rule, no grid.
    python scalp.py --build     full-day M1 bars (data/<SYMBOL>_M1F.npz), once
    python scalp.py --check     look-ahead, structure and hand checks
    python scalp.py             run, print and save everything under results/
    python scalp.py --chart     results/charts/scalp_equity.png
"""
import copy
import json
import sys

import numpy as np
import pandas as pd

from analysis import HERE, PERIODS, deflated_sharpe, save_json
from engine import FOMC, Market, resample, run
from leads import _daily_ind, proportional, row_of, rth_daily, session_exit
from rules import blank, ema, index_at, rsi, tod
from year2026 import describe

END = pd.Timestamp("2026-10-31")
Y26 = (pd.Timestamp("2026-01-01"), pd.Timestamp("2026-11-01"))
WINDOWS = {"vwap_trend": pd.Timestamp("2023-10-01"), "orb5": pd.Timestamp("2023-03-01"),
           "ema_stoch": pd.Timestamp("2013-01-01"), "ema_rsi": pd.Timestamp("2013-01-01")}
TESTS = [("vwap_trend", "US100", "M1"), ("orb5", "US100", "M1"), ("ema_stoch", "EURUSD", "M1F"),
         ("ema_stoch", "XAUUSD", "M1F"), ("ema_stoch", "US100", "M1F"), ("ema_rsi", "XAUUSD", "M1F")]
ALPHA = 0.05 / len(TESTS)
N_TRIALS = 2613
OPEN, SHUT, FLAT = 600, 1320, 1380          # server minutes: entries 10:00 to 21:59, flat at 23:00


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


def vwap_trend(m: Market):
    """S1, cash-session M1 bars. Long above the session's average price, short below, read at every close."""
    assert ((m.ny_min >= 570) & (m.ny_min < 960)).all(), "cash-session bars only"
    sig = _start(m)
    b, last = rth_daily(m)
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


RULES = {"vwap_trend": vwap_trend, "orb5": orb5, "ema_stoch": ema_stoch, "ema_rsi": ema_rsi}


def free(m: Market):
    """Same market with no spread, slippage or commission: what the rule earns before any cost."""
    m0 = copy.copy(m)
    m0.spread, m0.slip, m0.comm_px = np.zeros(m.n), 0.0, 0.0
    return m0


def parts_of(rule):
    s = WINDOWS[rule]
    if rule in ("vwap_trend", "orb5"):
        mid = s + (END - s) / 2
        return [(s, mid), (mid, END)]
    return [(max(a, s), b) for a, b in PERIODS.values()]


def verdict(rule, sym, tr, tr_costs):
    s = WINDOWS[rule]
    r, mm = row_of(tr, s, END)
    sub = [row_of(tr, a, b)[0]["expectancy_r"] for a, b in parts_of(rule)]
    costs = row_of(tr_costs, s, END)[0]["expectancy_r"]
    checks = {"a_200_trades": bool(r["trades"] >= 200),
              "b_positive_p_under_0.0083": bool(r["trades"] > 2 and r["expectancy_r"] > 0 and r["p_value"] < ALPHA),
              "c_positive_in_each_part": bool(all(x > 0 for x in sub)),
              "d_positive_with_costs_x1.5_x2": bool(costs > 0)}
    dsr = {}
    if r["trades"] > 2:
        sr_std = json.load(open(HERE / "results" / "phase4_meta.json"))["sr_std_daily"]
        args = (mm["sr_daily"], N_TRIALS)
        dsr = {"dsr_trial_dispersion": deflated_sharpe(*args, sr_std, mm["n_days"], mm["skew"], mm["kurt"]),
               "dsr_noise_only": deflated_sharpe(*args, 1 / np.sqrt(mm["n_days"]), mm["n_days"], mm["skew"], mm["kurt"])}
    days = len(pd.bdate_range(s, END))
    return {"rule": rule, "symbol": sym, "window": f"{s.date()} to {END.date()}", **r,
            "trades_per_day": r["trades"] / days, "parts_expectancy": [round(float(x), 4) for x in sub],
            "expectancy_costs_x1.5_x2": costs, **checks, **dsr,
            "verdict": "lead for a paper forward test" if all(checks.values()) else "rejected"}


def build():
    from data_prep import SYMBOLS, load_m1
    for sym in ("XAUUSD", "US100", "EURUSD"):
        df = load_m1(*SYMBOLS[sym][:2])
        np.savez_compressed(HERE / "data" / f"{sym}_M1F.npz", t=df.index.values.astype("datetime64[ns]").astype(np.int64),
                            **{k: df[k].to_numpy() for k in "ohlc"})
        print(f"{sym} M1 full day: {len(df):,} bars, {df.index[0]} to {df.index[-1]}", flush=True)


def check():
    spans = {"M1": ("2020-01-01", "2021-07-01", "2021-03-15"), "M1F": ("2021-01-01", "2021-07-01", "2021-05-15")}
    for rule, sym, tf in TESTS:
        a, b, cutoff = spans[tf]
        full, part = Market(sym, a, b, tf), Market(sym, a, cutoff, tf)
        fn = RULES[rule]
        sf, sp = fn(full), fn(part)
        k = part.n - 3000                                       # before the cut day: its time exits point past the cut
        for key in ("entry", "sl", "tp", "exit_long", "exit_short"):
            x, y = sf[key][:k].astype(float), sp[key][:k].astype(float)
            on = sf["entry"][:k] != 0 if key in ("sl", "tp") else slice(None)   # levels matter where an order exists
            assert np.allclose(x[on], y[on], equal_nan=True), (rule, sym, key)
        tr = run(full, sf)
        e, x = tr["e"].to_numpy(), tr["x"].to_numpy()
        assert len(tr) > 50 and (tr["risk"] > 0).all() and (tr["swap_r"] == 0).all(), (rule, sym, len(tr))
        assert (full.day_id[e] == full.day_id[x]).all(), "a trade was held overnight"
        if rule == "vwap_trend":
            assert ((full.ny_min[e] >= 571) & (full.ny_min[e] <= 958)).all() and (full.ny_min[x] <= 959).all()
            i = np.flatnonzero((full.ny_date == pd.Timestamp("2021-02-10")) & (full.ny_min == 660))[0]
            day = (full.ny_date == pd.Timestamp("2021-02-10")) & (full.ny_min <= 660)
            brute = ((full.h + full.l + full.c) / 3)[day].mean()
            assert abs(sf["_vwap"][i] - brute) < 1e-9, (sf["_vwap"][i], brute)
            assert sf["entry"][i + 1] == np.sign(full.c[i] - brute)          # 11:01 follows the 11:00 close
        elif rule == "orb5":
            assert (full.ny_min[e] == 575).all() and tr["entry_time"].dt.normalize().is_unique
            j = e[10]
            assert tr["dir"].iloc[10] == np.sign(full.c[j - 1] - full.o[j - 5])
            stop = full.l[j - 5:j].min() if tr["dir"].iloc[10] > 0 else full.h[j - 5:j].max()
            assert abs(sf["sl"][j] - stop) < 1e-9 and abs(abs(sf["tp"][j] - tr["entry"].iloc[10]) - 10 * tr["risk"].iloc[10]) < 1e-6
        else:
            te, tx = tod(full)[e], tod(full)[x]
            assert ((te >= OPEN) & (te < SHUT)).all() and (tx <= FLAT + 5).mean() > 0.99, (rule, sym)
        if rule == "ema_stoch":
            j = e[20] - 1                                                    # signal bar of the 21st trade
            raw = [100 * (full.c[q] - full.l[q - 4:q + 1].min()) / (full.h[q - 4:q + 1].max() - full.l[q - 4:q + 1].min())
                   for q in (j - 3, j - 2, j - 1, j)]
            k_now, k_prev, d = np.mean(raw[1:]), np.mean(raw[:3]), tr["dir"].iloc[20]
            assert abs(sf["_k"][j] - k_now) < 1e-9 and ((k_prev < 20 <= k_now) if d > 0 else (k_prev > 80 >= k_now))
            dist = np.abs(sf["tp"][e] - tr["entry"].to_numpy())             # the target is set from the engine's own fill
            want = 10 * full.pip if sym == "EURUSD" else 0.0009 * full.c[e - 1]
            assert np.allclose(dist, want, rtol=1e-9, atol=1e-9), (sym, dist[:3], want)
        if rule == "ema_rsi":
            b5, nxt, above, r = sf["_m5"]
            c5, f, s = b5["c"].to_numpy(), b5["c"].iloc[0], b5["c"].iloc[0]
            fast, slow = [], []
            for v in c5:                                                     # the two averages by a plain loop
                f, s = f + 2 / 10 * (v - f), s + 2 / 22 * (v - s)
                fast.append(f); slow.append(s)
            assert np.array_equal(np.array(fast) > np.array(slow), above)
            for q in (5, 25, 45):
                row = np.flatnonzero(nxt == e[q])[-1]
                d = tr["dir"].iloc[q]
                assert above[row] == (d > 0) and above[row - 1] != above[row] and ((r[row] > 50) == (d > 0))
                stop = b5["l"].iloc[row - 9:row + 1].min() if d > 0 else b5["h"].iloc[row - 9:row + 1].max()
                assert abs(sf["sl"][e[q]] - stop) < 1e-9
        print(f"{rule} {sym}: look-ahead, structure and hand checks ok ({len(tr)} trades on the check span)", flush=True)
    m = Market("US100", "2024-03-18", "2024-03-22", "M1")                    # FOMC statement on 2024-03-20
    blk = news_block(m)
    fomc = m.ny_date == pd.Timestamp("2024-03-20")
    assert set(m.ny_min[blk & fomc]) == set(range(598, 603)) | set(range(838, 843)) and not (blk & ~fomc & (m.ny_min > 700)).any()
    print("scalp checks ok")


def main():
    pd.set_option("display.width", 250)
    (HERE / "data" / "trades_scalp").mkdir(exist_ok=True)
    summary, years, verdicts, acct = [], [], [], []
    for rule, sym, tf in TESTS:
        m, fn = Market(sym, tf=tf), RULES[rule]
        sig = fn(m)
        tr = run(m, sig)
        m0 = free(m)
        variants = {"base": tr, "costs_x1.5_x2": run(m, sig, spread_mult=1.5, slip_mult=2.0), "no_costs": run(m0, fn(m0))}
        if sym != "EURUSD":
            mp = proportional(m)
            variants["proportional_costs"] = run(mp, fn(mp))
        for vname in ("base", "no_costs"):
            variants[vname].to_pickle(HERE / "data" / "trades_scalp" / f"{rule}_{sym}_{vname}.pkl")
        s = WINDOWS[rule]
        for vname, v in variants.items():
            for wname, (a, b) in {"verdict_window": (s, END), "study_test_2023-11_2026-10": PERIODS["TEST"],
                                  "year_2026": (Y26[0], END)}.items():
                summary.append({"rule": rule, "symbol": sym, "variant": vname, "window": wname, **row_of(v, a, b)[0]})
            g = v.groupby(v["entry_time"].dt.year)["r"]
            for y in g.groups:
                years.append({"rule": rule, "symbol": sym, "variant": vname, "year": y, "trades": int(g.size()[y]),
                              "expectancy_r": float(g.mean()[y]), "net_r": float(g.sum()[y])})
        verdicts.append({**verdict(rule, sym, tr, variants["costs_x1.5_x2"]), "stops": int((tr["why"] == 1).sum()),
                         "targets": int((tr["why"] == 2).sum()), "trades_all_years": len(tr),
                         "median_risk_over_price_pct": float((tr["risk"] / tr["entry"]).median() * 100),
                         "median_minutes_held": float(((tr["exit_time"] - tr["entry_time"]).dt.total_seconds() / 60).median())})
        y26 = tr[(tr["entry_time"] >= Y26[0]) & (tr["entry_time"] < Y26[1])].sort_values("entry_time")
        for risk in (0.25, 0.5, 1.0):
            acct.append({"rule": rule, "symbol": sym, "risk_pct": risk, **describe(y26, risk)})
        print(f"{rule} {sym}: {len(tr)} trades 2012-2026, verdict {verdicts[-1]['verdict']}", flush=True)
        del m, m0, sig, variants
    S, Y, A = pd.DataFrame(summary), pd.DataFrame(years), pd.DataFrame(acct)
    S.to_csv(HERE / "results" / "scalp_summary.csv", index=False)
    Y.to_csv(HERE / "results" / "scalp_years.csv", index=False)
    A.to_csv(HERE / "results" / "scalp_2026_account.csv", index=False)
    save_json(verdicts, HERE / "results" / "scalp_verdict.json")
    cols = ["rule", "symbol", "variant", "window", "trades", "expectancy_r", "profit_factor", "win_rate", "max_dd_r",
            "worst_day_r", "sharpe", "t_stat", "p_value"]
    print("\n" + S[cols].round(3).to_string(index=False))
    Y["test"] = Y["rule"] + " " + Y["symbol"]
    for vname in ("base", "no_costs"):
        print(f"\nexpectancy (R) by year, {vname}")
        print(Y[Y["variant"] == vname].pivot_table(index="year", columns="test", values="expectancy_r").round(3).to_string())
    print("\ntrades by year")
    print(Y[Y["variant"] == "base"].pivot_table(index="year", columns="test", values="trades").to_string())
    print("\n2026-01 to 2026-10 under FTMO limits and the kill switch, % of the account")
    print(A.round(2).to_string(index=False))
    print("\n" + json.dumps(verdicts, indent=1, default=str))


def chart():
    """Cumulative R of each test on its verdict window, after FTMO costs and with no cost at all."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt
    blue, orange, ink, muted, surface = "#2a78d6", "#eb6834", "#0b0b0b", "#52514e", "#fcfcfb"
    titles = {"vwap_trend": "S1 VWAP", "orb5": "S2 ouverture 5 min", "ema_stoch": "S3 EMA 50/100 + stochastique",
              "ema_rsi": "S4 EMA 9/21 + RSI"}
    fig, axes = plt.subplots(2, 3, figsize=(13, 7), facecolor=surface)
    for ax, (rule, sym, _) in zip(axes.ravel(), TESTS):
        for vname, color, label in (("base", blue, "après coûts FTMO"), ("no_costs", orange, "sans aucun coût")):
            tr = pd.read_pickle(HERE / "data" / "trades_scalp" / f"{rule}_{sym}_{vname}.pkl")
            tr = tr[(tr["entry_time"] >= WINDOWS[rule]) & (tr["entry_time"] < END)]
            ax.plot(tr["exit_time"], tr["r"].cumsum(), color=color, lw=2, label=label)
            ax.annotate(f"{tr['r'].sum():+,.0f} R".replace(",", " "), (tr["exit_time"].iloc[-1], tr["r"].sum()),
                        xytext=(4, 0), textcoords="offset points", color=ink, fontsize=8, va="center")
        ax.axhline(0, color=muted, lw=0.6)
        ax.set_title(f"{titles[rule]}, {sym}", fontsize=10, color=ink, loc="left")
        ax.set_facecolor(surface)
        ax.grid(axis="y", color="#e4e3df", lw=0.6)
        ax.tick_params(colors=muted, labelsize=8)
        loc = mdates.AutoDateLocator(maxticks=6)
        ax.xaxis.set_major_locator(loc)
        ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(loc))
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        for side in ("left", "bottom"):
            ax.spines[side].set_color("#c9c8c2")
        ax.margins(x=0.16)
    for ax in axes[:, 0]:
        ax.set_ylabel("R cumulé", color=muted, fontsize=9)
    fig.legend(*axes[0, 0].get_legend_handles_labels(), fontsize=9, frameon=False, loc="lower center", ncol=2, labelcolor=ink)
    fig.suptitle("Règles de scalping publiées en M1 : R cumulé sur la fenêtre de verdict, avec et sans coûts",
                 fontsize=11, color=ink, x=0.01, ha="left")
    fig.tight_layout(rect=(0, 0.05, 1, 0.97))
    fig.savefig(HERE / "results" / "charts" / "scalp_equity.png", dpi=110, facecolor=surface)
    print("chart saved")


if __name__ == "__main__":
    if "--chart" in sys.argv:
        chart()
    elif "--build" in sys.argv:
        build()
    elif "--check" in sys.argv:
        check()
    else:
        main()

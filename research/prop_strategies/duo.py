"""Dedicated backtest of ibs on US100 and williams_vb with the pattern filter. Research only.

Protocol: PLAN.md, "Third extension of 2026-11-14", committed (8c998ea) before this file ran.
    python duo.py
"""
import numpy as np
import pandas as pd

import patterns as Q
import portfolio as P
from analysis import DEFAULTS, HERE
from engine import Market
from phase5 import challenge
from rules import STRATEGIES

H2 = (pd.Timestamp("2024-11-18"), pd.Timestamp("2026-11-07"))       # FTMO bars, out of sample for both rules
LONG = (pd.Timestamp("2012-01-01"), pd.Timestamp("2022-09-01"))     # HistData before the FTMO bars start
KEPT = pd.read_csv(HERE / "results" / "context_kept.csv", index_col=[0, 1])
FTMO_JOBS = [("ibs", "US100"), ("williams_vb", "BTCUSD"), ("williams_vb", "US100"), ("williams_vb", "USDJPY")]
HD_JOBS = [("ibs", "US100"), ("williams_vb", "US100"), ("williams_vb", "USDJPY")]
NEIGHBOURS = {"williams_vb": [("k 0.3", dict(k=0.3)), ("k 0.7", dict(k=0.7)), ("stop at half the range", dict(sl="half")),
                              ("target 3 R", dict(rr=3.0)), ("start 10:00", dict(start=10))],
              "ibs": [("threshold 0.1", dict(thr=0.1)), ("threshold 0.3", dict(thr=0.3)), ("exit on IBS > 0.8", dict(exit="ibs")),
                      ("stop 3 ATR", dict(sl_atr=3.0)), ("both sides", dict(sides="both"))]}
RISKS = (0.5, 1.0, 2.0)


def table(suffix):
    """The stored trades of a universe ('' HistData, '_ftmo' FTMO bars) with their context and pattern score."""
    P.SUFFIX = suffix
    T = Q.load()
    T["score"] = Q.score_of(Q.buckets(T), KEPT)
    return T


def late(sig, n):
    """Every entry one M15 bar later, at market, same stop, target and time exit (as engine.run(delay=1))."""
    out = dict(sig)
    for k in ("entry", "sl", "tp", "exit_at"):
        if k in sig:
            v = np.roll(sig[k], 1)
            v[:1] = 0 if k == "entry" else (n if k == "exit_at" else np.nan)
            out[k] = v
    out["entry_px"] = np.full(n, np.nan)
    return out


def variant(name, sym, tf, others, params=None, cost_mult=1.0, delay=False):
    """Trades of one setting of a rule on one symbol, with their context among the other strategies' stored trades."""
    m = Market(sym, tf=tf)
    m.spread, m.slip = m.spread * cost_mult, m.slip * cost_mult
    sig = STRATEGIES[name][0](m, {**DEFAULTS[name], **(params or {})})
    sig.setdefault("block", m.news_block())
    if delay:
        sig = late(sig, m.n)
    t = P.add_paths(m, P.from_engine(m, sig, name, sym))[Q.KEEP]
    allt = pd.concat([others[Q.KEEP], t], ignore_index=True)
    out = pd.concat([allt, Q.context(m, allt)], axis=1)
    out = out[out["strategy"] == name].reset_index(drop=True)
    out["score"] = Q.score_of(Q.buckets(out), KEPT)
    return out


def cand(t):
    """A rule's candidates for the account: ibs as it is (priority), williams_vb through the filter."""
    ibs = (t["strategy"] == "ibs").to_numpy()
    t = t[ibs | (t["score"] > 0).to_numpy()]
    return t.assign(prio=np.where(t["strategy"] == "ibs", 2.0, 1.0))[Q.ACC]


def stats(c, span, label):
    """Candidates inside a span under the bot's position rule: the trades taken and the four checks (one test)."""
    a, b = span
    c = c[(c["entry_time"] >= a) & (c["entry_time"] < b)]
    P.SPLIT, P.END, P.RISK = a, b, 1.0
    tk = P.account(c, ftmo=False)[0] if len(c) else pd.DataFrame()
    v = P.verdict_of(label, tk, 1, Q.TRIALS, 1.0)
    keep = ("strategy", "trades", "expectancy_r", "profit_factor", "win_rate", "max_dd_r", "p_value", "halves",
            "expectancy_costs_up", "a_100_trades", "b_p_bonferroni", "c_both_halves", "d_costs_up")
    return c, tk, {k: v.get(k) for k in keep} | {"signals": len(c), "months": (b - a).days / 30.44,
                                                   "r_per_month": (tk["r"].sum() / ((b - a).days / 30.44)) if len(tk) else 0.0}


def main():
    pd.set_option("display.width", 250)
    pd.set_option("display.max_rows", 300)
    F, Hd = table("_ftmo"), table("")
    pick = lambda T, n, s: T[(T["strategy"] == n) & (T["symbol"] == s)]                                    # noqa: E731
    rest = lambda T, n, s: T[(T["strategy"] != n) & (T["symbol"] == s)]                                    # noqa: E731
    # check: the trades regenerated at the default settings are the stored ones
    for T, tf, jobs in ((F, "M15MT5", FTMO_JOBS), (Hd, "M15", HD_JOBS)):
        for n, s in jobs:
            got, want = variant(n, s, tf, rest(T, n, s)), pick(T, n, s)
            assert len(got) == len(want) and np.allclose(np.sort(got["r"]), np.sort(want["r"])), (n, s, tf, len(got), len(want))
            assert np.array_equal(np.sort(got["score"]), np.sort(want["score"])), (n, s, tf)
            print(f"regenerated = stored: {n} {s} {tf}, {len(got)} trades, {int((got['score'] > 0).sum())} with score > 0", flush=True)
    ftmo = {n: cand(pd.concat([pick(F, n, s) for nn, s in FTMO_JOBS if nn == n])) for n in ("ibs", "williams_vb")}
    hd = {n: cand(pd.concat([pick(Hd, n, s) for nn, s in HD_JOBS if nn == n])) for n in ("ibs", "williams_vb")}
    ftmo["both"], hd["both"] = pd.concat(ftmo.values()), pd.concat(hd.values())
    names = {"ibs": "ibs US100", "williams_vb": "williams_vb filtered", "both": "both in one account"}

    # 1) H2 on FTMO bars: each rule and both; FTMO accounts by risk; month by month at 1 %; challenges
    S, A, months, CH = [], [], {}, []
    for k, c in ftmo.items():
        c, tk, s = stats(c, H2, names[k])
        S.append(s)
        for risk in RISKS:
            P.RISK = risk
            tk_f, _, status, bal = P.account(c, ftmo=True)
            A.append({"account": names[k], "risk_pct": risk, "taken": len(tk_f), **P.monthly(tk_f, status, bal, start=H2[0])})
            if risk == 1.0:
                months[names[k]] = tk_f.groupby(pd.PeriodIndex(tk_f["exit_time"], freq="M"))["r"].sum()
            CH.append({"account": names[k], **challenge(tk.sort_values("entry_time"), pd.date_range(H2[0], H2[1], freq="MS"), risk)})
        P.RISK = 1.0
    S, A, CH = pd.DataFrame(S), pd.DataFrame(A), pd.DataFrame(CH)
    S.to_csv(HERE / "results" / "duo_h2.csv", index=False)
    A.to_csv(HERE / "results" / "duo_accounts.csv", index=False)
    CH.to_csv(HERE / "results" / "duo_challenges.csv", index=False)
    Mo = pd.DataFrame(months).reindex(pd.period_range(H2[0], H2[1], freq="M")).fillna(0.0)
    Mo.to_csv(HERE / "results" / "duo_months.csv")
    sc = ["strategy", "signals", "trades", "expectancy_r", "profit_factor", "win_rate", "max_dd_r", "p_value", "halves",
          "expectancy_costs_up", "r_per_month"]
    print(f"\nH2, FTMO bars, {H2[0].date()} to {H2[1].date()}, the bot's position rule\n" + S[sc].round(3).to_string(index=False))
    ac = ["account", "risk_pct", "taken", "ftmo_status", "end_pct", "mean_month_pct", "worst_month_pct", "best_month_pct", "months_up_pct"]
    print("\nFTMO account by risk per trade (kill switch 4 % / 8 %, open excursions added together)\n" + A[ac].round(2).to_string(index=False))
    print("\nmonth by month at 1 % risk (% of the account, FTMO account; 0 after a breach)\n" + Mo.round(2).T.to_string())
    print(f"\nFTMO 2-step challenge started on the first day of each month of H2 ({len(pd.date_range(H2[0], H2[1], freq='MS'))} starts)\n"
          + CH.round(3).to_string(index=False))

    # 2) year by year, both sources (position rule only)
    Y = []
    for src, book, span in (("HistData", hd, (pd.Timestamp("2012-01-01"), pd.Timestamp("2026-10-31"))),
                            ("FTMO bars", ftmo, (pd.Timestamp("2022-01-01"), H2[1]))):
        for k, c in book.items():
            tk = stats(c, span, names[k])[1]
            g = tk.groupby(tk["entry_time"].dt.year)["r"].agg(["size", "mean", "sum"])
            Y += [{"source": src, "account": names[k], "year": y, "trades": int(r["size"]), "expectancy_r": r["mean"], "net_r": r["sum"]}
                  for y, r in g.iterrows()]
    Y = pd.DataFrame(Y)
    Y.to_csv(HERE / "results" / "duo_years.csv", index=False)
    for what in ("expectancy_r", "net_r", "trades"):
        print(f"\nyear by year, {what}\n" + Y.pivot_table(index=["source", "account"], columns="year", values=what).round(3 if what != "trades" else 0).to_string())

    # 3) V1: williams_vb with the filter on the long history (HistData before the FTMO bars start)
    v1 = stats(hd["williams_vb"], LONG, "williams_vb filtered, US100 + USDJPY, HistData 2012-01 to 2022-08")[2]
    ok1 = bool(v1["a_100_trades"] and v1["b_p_bonferroni"] and v1["c_both_halves"] and v1["d_costs_up"])
    print("\nV1, long history\n" + pd.DataFrame([v1])[sc].round(3).to_string(index=False) + f"\nV1 holds: {ok1}")
    per = stats(hd["williams_vb"], LONG, "x")[1]
    print("by symbol on the long history:\n" + per.groupby("symbol")["r"].agg(["size", "mean", "sum"]).round(3).to_string())
    raw = pd.concat([pick(Hd, "williams_vb", s) for s in ("US100", "USDJPY")])
    raw = raw[(raw["entry_time"] >= LONG[0]) & (raw["entry_time"] < LONG[1])]
    print(f"same span without the filter: {len(raw)} trades, {raw['r'].mean():+.3f} R; with score > 0: "
          f"{int((raw['score'] > 0).sum())} trades, {raw[raw['score'] > 0]['r'].mean():+.3f} R")

    # 4) V2: robustness on H2 (FTMO bars), filter recomputed on each variant's own trades
    R = []
    for n in ("williams_vb", "ibs"):
        syms = [s for nn, s in FTMO_JOBS if nn == n]
        runs = [("as tested", {}), ("spread and slippage x 2", dict(cost_mult=2.0)), ("entry one bar late", dict(delay=True))] \
            + [(f"neighbour: {lab}", dict(params=p)) for lab, p in NEIGHBOURS[n]]
        for lab, kw in runs:
            c = cand(pd.concat([variant(n, s, "M15MT5", rest(F, n, s), **kw) for s in syms]))
            s = stats(c, H2, names[n])[2]
            R.append({"rule": names[n], "run": lab, "signals": s["signals"], "trades": s["trades"], "expectancy_r": s["expectancy_r"],
                      "p_value": s["p_value"], "r_per_month": s["r_per_month"]})
            print(f"  {names[n]}, {lab}: {s['trades']} trades, {s['expectancy_r'] if s['expectancy_r'] is not None else float('nan'):+.3f} R", flush=True)
    R = pd.DataFrame(R)
    R.to_csv(HERE / "results" / "duo_robustness.csv", index=False)
    print("\nV2, robustness on H2 (FTMO bars)\n" + R.round(3).to_string(index=False))
    w = R[R["rule"] == names["williams_vb"]].set_index("run")["expectancy_r"]
    nb = int((w[w.index.str.startswith("neighbour")] > 0).sum())
    ok2 = bool(w["spread and slippage x 2"] > 0 and w["entry one bar late"] > 0 and nb >= 4)
    print(f"V2 holds: {ok2} (costs x 2 {w['spread and slippage x 2']:+.3f} R, one bar late {w['entry one bar late']:+.3f} R, "
          f"{nb} of 5 neighbours positive)")
    print(f"\nwilliams_vb validated in backtest (V1 and V2): {ok1 and ok2}")
    pd.Series({"V1_long_history": ok1, "V2_robustness": ok2, "validated": ok1 and ok2, **{f"V1_{k}": v for k, v in v1.items()}}).to_json(
        HERE / "results" / "duo_verdict.json", indent=1, default_handler=str)


if __name__ == "__main__":
    main()

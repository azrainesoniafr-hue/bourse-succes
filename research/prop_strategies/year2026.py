"""What every tested setting did on 2026 under FTMO limits, and what a pick made with hindsight is worth.

Owner's question of 2026-11-09: "a strategy that makes 20 % a month, FTMO rules, on 2026".
Span 2026-01-01 to 2026-10-31 (10 months), risk 1 % of the initial balance per trade (the spec's maximum), no
compounding. FTMO limits as phase5.challenge: 5 % a day below the day's starting balance and 10 % static, the
open trade's worst excursion counted; kill switch: no more trade that day after -4 %, account stopped at -8 %.
Settings: the 2 604 of the grid plus the 3 leads. Choosing on 2026 and reading on 2026 is in-sample by
construction, so the control makes the same choice on 2025 and reads it on 2026.
    python year2026.py [--check]
"""
import json
import sys

import numpy as np
import pandas as pd
from scipy import stats

from analysis import HERE, SYMBOLS, ftmo_day, grids, load_trades

Y25, Y26, END = pd.Timestamp("2025-01-01"), pd.Timestamp("2026-01-01"), pd.Timestamp("2026-11-01")
MONTHS = pd.period_range("2026-01", "2026-10", freq="M")
TARGET = 20.0


def account(tr, risk=1.0, day_kill=4.0, stop=8.0):
    """Trades in time order -> % of the account won or lost by each trade (0 once stopped), and how it ended.
    day_kill, stop: the kill switch (inf = FTMO's own 5 % and 10 % limits only)."""
    r = tr["r"].to_numpy() * risk
    mae = np.where(tr["why"].to_numpy() == 1, np.maximum(-tr["gross_r"].to_numpy(), 0.0), tr["mae_r"].to_numpy())
    mae = np.maximum(mae, 0.0) * risk
    day = ftmo_day(tr["entry_time"]).values.astype("datetime64[D]").astype(np.int64)
    pnl = np.zeros(len(r))
    bal, day_start, cur, killed, status = 0.0, 0.0, None, False, "ok"
    for i in range(len(r)):
        if day[i] != cur:
            cur, day_start, killed = day[i], bal, False
        if killed:
            continue
        low = bal - mae[i]
        if low <= -10.0 or day_start - low >= 5.0:
            status = "max_loss" if low <= -10.0 else "daily_loss"
            pnl[i] = -mae[i]
            break
        bal += r[i]
        pnl[i] = r[i]
        if day_start - bal >= day_kill:
            killed = True
        if bal <= -stop:
            status = "kill_global"
            break
    return pnl, status


def monthly(tr, risk=1.0):
    pnl, status = account(tr, risk)
    m = pd.Series(pnl, index=pd.PeriodIndex(tr["entry_time"], freq="M")).groupby(level=0).sum().reindex(MONTHS, fill_value=0.0)
    return m, status


def describe(tr, risk=1.0):
    m, status = monthly(tr, risk)
    return {"trades": len(tr), "status": status, "total_pct": float(m.sum()), "mean_month_pct": float(m.mean()),
            "worst_month_pct": float(m.min()), "best_month_pct": float(m.max()), "months_up": int((m > 0).sum()),
            "months_over_20": int((m >= TARGET).sum())}


def portfolio(per, trades, by, top_k):
    """Best setting of each pair on column `by`, then the best pair of each symbol, then the top k symbols."""
    best = per.sort_values(by, ascending=False).drop_duplicates(["strategy", "symbol"]).drop_duplicates("symbol").head(top_k)
    parts = [trades[(s, y)].query("combo == @c") for s, y, c in zip(best["strategy"], best["symbol"], best["combo"])]
    tr = pd.concat(parts).sort_values("entry_time")
    return best, tr[(tr["entry_time"] >= Y26) & (tr["entry_time"] < END)]


def self_check():
    t = pd.to_datetime(["2026-01-05 10:00", "2026-01-05 12:00", "2026-01-05 14:00", "2026-01-06 10:00", "2026-02-02 10:00"])
    tr = pd.DataFrame({"entry_time": t, "r": [-2.0, -2.5, 5.0, 3.0, 1.0], "gross_r": [-2.0, -2.5, 5.0, 3.0, 1.0],
                       "mae_r": [2.0, 2.5, 0.0, 0.0, 0.0], "why": [1, 1, 3, 3, 3]})
    pnl, status = account(tr, 1.0)
    # day 1: -2 then -2.5 = -4.5 % -> kill switch, the +5 of that day is not taken; day 2 trades again
    assert status == "ok" and list(pnl) == [-2.0, -2.5, 0.0, 3.0, 1.0], (pnl, status)
    m, _ = monthly(tr)
    assert m["2026-01"] == -1.5 and m["2026-02"] == 1.0 and len(m) == 10
    tr2 = tr.assign(mae_r=[6.0, 0, 0, 0, 0], why=[3, 3, 3, 3, 3])     # 6 % against the open trade: daily limit broken
    assert account(tr2, 1.0)[1] == "daily_loss"
    assert account(tr.assign(r=-1.0, gross_r=-1.0, mae_r=1.0).iloc[[0, 3, 4, 0, 3, 4, 0, 3, 4]], 1.0)[1] in ("ok", "kill_global")
    print("year2026 checks ok")


def main():
    pd.set_option("display.width", 250)
    g = grids()
    trades, rows = {}, []
    names = [(n, s) for n in g for s in SYMBOLS] + [(n, "US100") for n in ("noise_area", "formed_orb", "overnight")]
    for name, sym in names:
        if name in g:
            tr = load_trades(name, sym)
        else:
            tr = pd.read_pickle(HERE / "data" / "trades_leads" / f"{name}.pkl").assign(combo=0)
        tr = tr[(tr["entry_time"] >= Y25) & (tr["entry_time"] < END)].sort_values("entry_time")
        trades[(name, sym)] = tr
        for combo, t in tr.groupby("combo"):
            a, b = t[t["entry_time"] < Y26], t[t["entry_time"] >= Y26]
            rows.append({"strategy": name, "symbol": sym, "combo": combo,
                         "params": str(g[name][combo]) if name in g else "published setting",
                         "r_2025": float(a["r"].sum()), "trades_2025": len(a), "r_2026": float(b["r"].sum()), **describe(b)})
    per = pd.DataFrame(rows)
    per.to_csv(HERE / "results" / "year2026_settings.csv", index=False)
    n = len(per)
    ok = per[per["status"] == "ok"]
    print(f"{n} settings, {per.groupby(['strategy', 'symbol']).ngroups} strategy-symbol pairs, 2026-01 to 2026-10, risk 1 % per trade")
    print(f"ended inside the FTMO limits: {len(ok)} ({len(ok) / n:.0%}); account stopped or lost: {dict(per['status'].value_counts())}")
    print(f"positive over 2026 inside the limits: {(ok['total_pct'] > 0).sum()} ({(ok['total_pct'] > 0).sum() / n:.0%})")
    for lvl in (20, 10, 5, 2):
        print(f"  mean month >= {lvl:>2} %: {(ok['mean_month_pct'] >= lvl).sum()} settings")
    print(f"  at least one month >= 20 %: {(ok['months_over_20'] > 0).sum()} settings; every month >= 20 %: {(ok['months_over_20'] == 10).sum()}")
    cols = ["strategy", "symbol", "params", "trades", "total_pct", "mean_month_pct", "worst_month_pct", "best_month_pct",
            "months_up", "r_2025"]
    print("\nTop 15 settings of 2026, chosen with hindsight\n" + ok.sort_values("total_pct", ascending=False).head(15)[cols].round(1).to_string(index=False))
    rho, p = stats.spearmanr(per["r_2025"], per["r_2026"])
    top = per.sort_values("r_2025", ascending=False).head(15)
    print(f"\nDoes 2025 tell 2026? rank correlation of the settings' R, 2025 vs 2026: {rho:+.3f} (p {p:.3f})")
    print(f"the 15 best settings of 2025, in 2026: mean {top['total_pct'].mean():+.1f} % over 10 months, "
          f"{(top['total_pct'] > 0).sum()} of 15 positive, {(top['status'] != 'ok').sum()} stopped")

    out = []
    for by, label in (("r_2026", "chosen on 2026 (hindsight)"), ("r_2025", "chosen on 2025 (control)")):
        for k in (1, 2, 3, 5, 7):
            best, tr = portfolio(per, trades, by, k)
            for risk in (1.0, 0.5):
                out.append({"choice": label, "symbols": k, "risk_pct": risk, **describe(tr, risk),
                            "pairs": " + ".join(f"{a} {b}" for a, b in zip(best["strategy"], best["symbol"]))})
    # the settings the study froze on 2012-2023, never fitted on 2026
    final = json.load(open(HERE / "results" / "phase4_meta.json"))["configs"]
    frozen = []
    for sym, d in final.items():
        for name, p in d.items():
            c = next(i for i, q in enumerate(g[name]) if json.loads(json.dumps(q)) == p)
            t = trades[(name, sym)].query("combo == @c")
            frozen.append(t[t["entry_time"] >= Y26].assign(pair=f"{name} {sym}"))
    fz = pd.DataFrame([{"pair": t["pair"].iloc[0] if len(t) else "?", **describe(t)} for t in frozen]).sort_values("total_pct", ascending=False)
    allf = pd.concat(frozen).sort_values("entry_time")
    for risk in (1.0, 0.5):
        out.append({"choice": "the 18 pairs frozen by the study on 2012-2023", "symbols": 7, "risk_pct": risk, **describe(allf, risk),
                    "pairs": "all 18"})
    P = pd.DataFrame(out)
    P.to_csv(HERE / "results" / "year2026_portfolios.csv", index=False)
    fz.to_csv(HERE / "results" / "year2026_frozen_pairs.csv", index=False)
    pc = ["choice", "symbols", "risk_pct", "trades", "status", "total_pct", "mean_month_pct", "worst_month_pct", "best_month_pct", "months_up"]
    print("\nPortfolios: best pair of each symbol, one pair per symbol\n" + P[pc].round(1).to_string(index=False))
    print("\npairs of the 7-symbol portfolios:")
    for label in ("chosen on 2026 (hindsight)", "chosen on 2025 (control)"):
        print(" ", label, "->", P[(P["choice"] == label) & (P["symbols"] == 7)]["pairs"].iloc[0])
    print("\nThe study's frozen settings (chosen on 2012-2023), each alone in 2026\n" +
          fz[["pair", "trades", "status", "total_pct", "mean_month_pct", "worst_month_pct", "months_up"]].round(1).to_string(index=False))


if __name__ == "__main__":
    self_check() if "--check" in sys.argv else main()

"""What a 10-100 % month takes under FTMO's own limits (5 % a day, 10 % overall), with and without an edge.

Owner's question of 2026-11-09: "FTMO traders make 10 to 100 % a month within the rules, so can we".
A: a trader with a given edge per trade, sized like FTMO's showcased scalpers (case studies of Jun-Sep 2026:
   24 to 662 trades in 9 to 32 trading days, average loss 0.24 to 0.71 % of the account). 20 000 accounts each.
   Costs ignored, which flatters every line. An account stops when it reaches the gain, or breaks a limit.
B: our two best candidates on their real trades, with the risk per trade raised. Simulation only: the bot's
   risk settings are not touched (AGENTS.md rule 3).
    python risk_profile.py
"""
import numpy as np
import pandas as pd

from analysis import HERE, PERIODS, grids, load_trades
from year2026 import account

RNG = np.random.default_rng(2026)
N = 20_000


def scalper(edge_r, risk, per_day, days, rr=2.0, goal=20.0):
    """Share of accounts that reach +goal % within `days`, and share lost to the 5 % daily or 10 % overall limit."""
    p = (1 + edge_r) / (1 + rr)
    bal = np.zeros(N)
    alive, won = np.ones(N, bool), np.zeros(N, bool)
    for _ in range(days):
        start = bal.copy()
        for _ in range(per_day):
            step = np.where(RNG.random(N) < p, rr * risk, -risk)
            bal = np.where(alive, bal + step, bal)
            won |= alive & (bal >= goal)
            lost = alive & ((start - bal >= 5.0) | (bal <= -10.0))
            alive &= ~(won | lost)
    return won.mean(), (~alive & ~won).mean(), np.median(bal[alive]) if alive.any() else np.nan


def windows(tr, risk, span_days, n=400):
    """Fresh account at n random start dates, real trades in their real order, FTMO limits only."""
    t = tr["entry_time"]
    starts = RNG.choice(pd.date_range(t.min(), t.max() - pd.Timedelta(days=span_days), freq="D"), n)
    out = []
    for s in starts:
        w = tr[(t >= s) & (t < s + pd.Timedelta(days=span_days))]
        pnl, status = account(w, risk, day_kill=np.inf, stop=np.inf)
        out.append((pnl.sum(), status != "ok"))
    return np.array(out)


def main():
    pd.set_option("display.width", 220)
    rows = []
    for edge in (0.0, 0.05, 0.10, 0.20, 0.40):
        for risk, per_day in ((0.25, 25), (0.5, 25), (0.5, 5), (1.0, 5), (1.0, 2), (2.0, 2)):
            for days in (10, 21):
                w, l, med = scalper(edge, risk, per_day, days)
                w10 = scalper(edge, risk, per_day, days, goal=10.0)[0]
                rows.append({"edge_r_per_trade": edge, "risk_pct": risk, "trades_per_day": per_day, "trading_days": days,
                             "reach_10pct": w10, "reach_20pct": w, "account_lost": l, "median_of_the_rest_pct": med})
    A = pd.DataFrame(rows)
    A.to_csv(HERE / "results" / "risk_profile_scalper.csv", index=False)
    print("A. Share of accounts, FTMO limits only, RR 2, no costs")
    for days in (10, 21):
        print(f"\n{days} trading days")
        print(A[A["trading_days"] == days].drop(columns="trading_days").round(3).to_string(index=False))

    final = next(i for i, q in enumerate(grids()["ibs"]) if q == dict(thr=0.2, exit="ibs", sl_atr=2.0, sides="long"))
    t0, t1 = PERIODS["TEST"]
    night = pd.read_pickle(HERE / "data" / "trades_leads" / "overnight.pkl")
    cands = {"overnight US100, its best window 2023-11 to 2026-10 (not validated)": night[(night["entry_time"] >= t0) & (night["entry_time"] < t1)],
             "ibs US100, 2018-02 to 2026-10": load_trades("ibs", "US100").query("combo == @final and entry_time >= '2018-02-01'")}
    rows = []
    for label, tr in cands.items():
        tr = tr.sort_values("entry_time")
        for risk in (1.0, 2.0, 3.0, 5.0):
            m, h = windows(tr, risk, 30), windows(tr, risk, 182)
            ok = m[m[:, 1] == 0, 0]
            rows.append({"candidate": label, "risk_pct": risk, "mean_month_pct": m[:, 0].mean(), "months_over_10pct": (ok >= 10).sum() / len(m),
                         "months_over_20pct": (ok >= 20).sum() / len(m), "months_lost_account": m[:, 1].mean(),
                         "lost_within_6_months": h[:, 1].mean(), "trades": len(tr)})
    B = pd.DataFrame(rows)
    B.to_csv(HERE / "results" / "risk_profile_candidates.csv", index=False)
    print("\nB. Our two best candidates, real trades, fresh account at 400 random dates, FTMO limits only")
    print(B.round(3).to_string(index=False))


if __name__ == "__main__":
    # check: no edge and no limit in reach -> nobody reaches +20 % with 2 trades of 0.25 % in one day
    assert scalper(0.0, 0.25, 2, 1)[0] == 0.0 and scalper(0.0, 0.25, 2, 1)[1] == 0.0
    # an edge so large that every trade wins (+1 R edge at RR 1 -> p = 1): 20 trades of 1 % reach +20 % for all
    assert scalper(1.0, 1.0, 20, 1, rr=1.0)[0] == 1.0
    main()

"""FTMO Monte Carlo (backend/optimization/monte_carlo.ftmo_risk_paths) on every trade list of the 2026-12-06 social study.

Each list = one rule on one FTMO symbol, simulated on FTMO M1->M15 bars with spread, slippage, commission, swap
(research/social_strategies). Trades are booked on their exit day, FTMO day taken as server clock - 1 h
(server = New York + 7 h, CE(S)T = New York + 6 h). Live sizing: 1 % of min(balance, capital), 0.5 % below it.
Challenge = +10 % before -5 % in a day or -10 % in all, no time limit. 5 000 paths, blocks of days, seed 0.
Run: python research/audit_2026_12_06/mc_ftmo.py   (trading-env python; trades in social_strategies/results/trades)
"""
import sys
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "backend"))
from optimization.monte_carlo import ftmo_risk_paths  # noqa: E402

rows = []
for f in sorted((HERE.parent / "social_strategies" / "results" / "trades").glob("*.pkl")):
    t = pd.read_pickle(f)
    if len(t) < 30:
        continue
    day = (pd.to_datetime(t["exit_time"]) - pd.Timedelta(hours=1)).dt.date
    day_r = t.assign(day=day).sort_values("exit_time").groupby("day")["r"].apply(list).tolist()
    mc = ftmo_risk_paths(day_r, n_paths=5000, target_pct=10.0)
    rows.append(dict(pair=f.stem, trades=len(t), mean_r=round(t["r"].mean(), 3), dd_p95=mc["max_dd_pct"]["p95"],
                     dd_p99=mc["max_dd_pct"]["p99"], p_breach=mc["p_breach"], p_target=mc["p_target"]))
df = pd.DataFrame(rows).sort_values("mean_r", ascending=False)
df.to_csv(HERE / "mc_ftmo.csv", index=False)
print(df.head(12).to_string(index=False))
print("...")
print(df.tail(5).to_string(index=False))
pos = df[df["mean_r"] > 0]
print(f"\n{len(df)} lists, {len(pos)} with mean R > 0; of those, p_target > p_breach: {(pos.p_target > pos.p_breach).sum()}")
print("median over all lists:", df[["dd_p95", "dd_p99", "p_breach", "p_target"]].median().to_dict())

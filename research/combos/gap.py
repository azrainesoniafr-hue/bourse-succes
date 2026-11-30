"""Distance of each validated pair to every approval condition, from the stored trades of 2026-11-30."""
import json, math, sys
import numpy as np
from statistics import NormalDist
nd = NormalDist()
docs = json.load(open(sys.argv[1], encoding="utf-8"))
N_TRIALS = 5560 + 22 * 18
g = 0.5772156649
z_emax = (1 - g) * nd.inv_cdf(1 - 1 / N_TRIALS) + g * nd.inv_cdf(1 - 1 / (N_TRIALS * math.e))
print(f"DSR 0.95 needs a per-trade t-stat >= about {z_emax + 1.645:.2f} (trials {N_TRIALS})")
rows = []
for d in docs:
    t = d.get("tests") or {}
    pt = d.get("portfolio_trades") or {}
    r = np.asarray(pt.get("ret") or [], float)
    n = len(r)
    if n < 2:
        rows.append((d["strategy_name"], d["symbol"], n, 0, 0, 0, t)); continue
    sr = r.mean() / r.std(ddof=1) if r.std(ddof=1) > 0 else 0
    tstat = sr * math.sqrt(n - 1)
    rows.append((d["strategy_name"], d["symbol"], n, r.mean(), sr, tstat, t))
rows.sort(key=lambda x: -x[5])
need = z_emax + 1.645
print(f"{'strategy':22} {'symbol':11} {'n':>5} {'mean%':>7} {'t':>6} {'need t':>6} conditions failed")
cond = lambda t: [k for k, ok in [
    ("IS Sharpe", (t.get('in_sample_sharpe') or 0) >= 0.5), ("IS p", (t.get('in_sample_p_value') or 1) < 0.05),
    ("WF windows", (t.get('walk_forward_pass_rate') or 0) >= 0.5), ("WF p", (t.get('walk_forward_p_value') or 1) < 0.05),
    ("DSR", (t.get('deflated_sharpe') or 0) >= 0.95), ("years", (t.get('years_positive_share') or 0) >= 0.6),
    ("w/o best5", (t.get('without_best5_pnl') or -1) > 0), ("random", (t.get('random_entries_p_value') or 1) < 0.05),
    ("exits20", (t.get('exits_20pct_positive_share') or 0) >= 0.75)] if not ok]
for s, y, n, m, sr, ts, t in rows[:25]:
    print(f"{s:22} {y:11} {n:5d} {m:7.3f} {ts:6.2f} {need:6.2f} {len(cond(t))}/9: {', '.join(cond(t))}")
fails = {}
for s, y, n, m, sr, ts, t in rows:
    for c in cond(t): fails[c] = fails.get(c, 0) + 1
print("pairs failing each condition (of", len(rows), "):", fails)
print("pairs with t > 0:", sum(1 for x in rows if x[5] > 0), " t > 2:", sum(1 for x in rows if x[5] > 2), " t > 3:", sum(1 for x in rows if x[5] > 3))
nmin = {f: math.ceil((need / f) ** 2) for f in (0.05, 0.1, 0.15, 0.2, 0.3)}
print("trades needed at a per-trade Sharpe of", nmin)

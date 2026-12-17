"""Same synthetic trades as power.py: the two FTMO criteria at live's risk and at lower risks. Read-only."""
import sys, json
import numpy as np, pandas as pd
sys.path.insert(0, "/p"); sys.path.insert(0, "/app")
import power
from optimization.monte_carlo import ftmo_risk_paths
from statistics import NormalDist
nd, g = NormalDist(), 0.5772156649
for n in (2, 10, 100, 1000, 10_000, 58_732):
    e = (1 - g) * nd.inv_cdf(1 - 1 / n) + g * nd.inv_cdf(1 - 1 / (n * np.e))
    print(f"DSR bar, N {n:>6}: t >= {e + 1.645:.2f}")
for m in (0.1, 0.15, 0.2, 0.3):
    for per_year in (100, 250, 1000):
        out = {}
        for risk in (1.0, 0.5, 0.25):
            ok = 0
            for s in range(20):
                day_r = {}
                for t in power.make(m, per_year, 1000 * per_year + s):
                    day_r.setdefault((t["exit_time"] - pd.Timedelta(hours=1)).date(), []).append(t["pnl"] / 100.0)
                f = ftmo_risk_paths(list(day_r.values()), n_paths=2000, target_pct=10.0, risk_pct=risk, drawdown_risk_pct=risk / 2)
                ok += f["p_breach"] < 0.05 and f["loss_from_start_pct"]["p99"] < 8.0
            out[f"risk {risk}%"] = f"{ok}/20"
        print(json.dumps({"mean_r": m, "per_year": per_year, **out}), flush=True)

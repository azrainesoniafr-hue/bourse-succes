"""Test S of PLAN.md: a stop on the close (hard stop at twice the distance) on the 15 research rules at their default
settings, IS + VAL only. The rules themselves are read, never modified. Research only.

    python soft.py      -> results/soft.csv, results/soft.json
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "prop_strategies"))
import rules_chalom as RC  # noqa: E402
from analysis import DEFAULTS, SYMBOLS, PERIODS  # noqa: E402
from engine import run  # noqa: E402
from rules import STRATEGIES  # noqa: E402
import sim  # noqa: E402
from controls import ALPHA  # noqa: E402

IS, VAL = PERIODS["IS"], PERIODS["VAL"]
VAL_END = VAL[1]


def main():
    rows = []
    for name in DEFAULTS:
        for s in SYMBOLS:
            m = RC.market(s, end=VAL_END)
            sig = STRATEGIES[name][0](m, DEFAULTS[name])
            sig = dict(sig)
            base = run(m, sig)
            if len(base) == 0:
                continue
            base["r0"] = base["r"] - base["swap_r"]                         # no swap on either side
            soft = sim.run_soft(m, sig, hard=2.0)
            for per, (a, b) in (("IS", IS), ("VAL", VAL)):
                rb = base[(base["entry_time"] >= a) & (base["entry_time"] < b)]["r0"]
                rs = soft[(soft["entry_time"] >= a) & (soft["entry_time"] < b)]["r"] if len(soft) else pd.Series([], dtype=float)
                rows.append({"rule": name, "symbol": s, "period": per, "n_base": len(rb), "n_soft": len(rs),
                             "base": float(rb.mean()) if len(rb) else np.nan, "soft": float(rs.mean()) if len(rs) else np.nan})
        print(name, flush=True)
    d = pd.DataFrame(rows)
    d["diff"] = d["soft"] - d["base"]
    d.to_csv(HERE / "results" / "soft.csv", index=False)
    out = {}
    for per in ("IS", "VAL"):
        q = d[(d["period"] == per) & (d["n_base"] >= 100) & (d["n_soft"] >= 100)]
        t, p = stats.ttest_1samp(q["diff"], 0) if len(q) > 5 else (0, 1)
        out[per] = {"pairs": int(len(q)), "mean_diff": float(q["diff"].mean()), "share_soft_better": float((q["diff"] > 0).mean()),
                    "t": float(t), "p_two_sided": float(p)}
    both = d.pivot_table(index=["rule", "symbol"], columns="period", values="diff").dropna()
    out["pairs_positive_both"] = int(((both["IS"] > 0) & (both["VAL"] > 0)).sum())
    out["pairs"] = int(len(both))
    k = int(((both["IS"] > 0) & (both["VAL"] > 0)).sum())
    # sign test on IS against chance, over pairs
    pos = int((both["IS"] > 0).sum())
    out["sign_test_IS_p"] = float(stats.binomtest(pos, len(both), 0.5, alternative="greater").pvalue)
    out["sign_test_VAL_p"] = float(stats.binomtest(int((both["VAL"] > 0).sum()), len(both), 0.5, alternative="greater").pvalue)
    out["global_yes"] = bool(out["IS"]["mean_diff"] > 0 and out["VAL"]["mean_diff"] > 0 and out["sign_test_IS_p"] < ALPHA and out["sign_test_VAL_p"] < ALPHA)
    json.dump(out, open(HERE / "results" / "soft.json", "w"), indent=1)
    print(json.dumps(out, indent=1))
    g = d.groupby("rule")["diff"].mean().sort_values()
    print(g.round(3).to_string())


if __name__ == "__main__":
    main()

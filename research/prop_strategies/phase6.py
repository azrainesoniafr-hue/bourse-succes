"""Phase 6: configs per symbol, Monte Carlo chart and the report, all read from the CSV files of phases 3-5."""
import json

import matplotlib
import numpy as np
import pandas as pd

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from analysis import HERE, PERIODS, START  # noqa: E402
from phase5 import oos_record  # noqa: E402

R = HERE / "results"


def verdict(row, ch):
    reasons = []
    if not (row.get("wf_expectancy_r") or 0) > 0:
        reasons.append("espérance walk-forward négative")
    if (row.get("wf_dsr") or 0) < 0.95:
        reasons.append(f"Deflated Sharpe {row.get('wf_dsr', 0):.3f} < 0,95 sur {N_TRIALS} essais")
    if not (row.get("test_expectancy_r") or 0) > 0:
        reasons.append("perd sur le test final")
    best = ch[ch["candidate"] == f"{row['strategy']} {row['symbol']}"] if ch is not None else None
    if best is not None and len(best) and best["p_passed"].max() < 0.5:
        reasons.append("moins d'un challenge sur deux réussi")
    return ("retenue" if not reasons else "rejetée : " + " ; ".join(reasons))


def main():
    global N_TRIALS
    meta = json.load(open(R / "phase4_meta.json"))
    N_TRIALS = meta["n_trials"]
    wf = pd.read_csv(R / "phase4_walkforward.csv")
    ch = pd.read_csv(R / "phase5_challenges.csv")
    (R / "configs").mkdir(exist_ok=True)
    cfg = {}
    for _, row in wf.iterrows():
        sub = ch[ch["candidate"] == f"{row['strategy']} {row['symbol']}"]
        cfg.setdefault(row["symbol"], {})[row["strategy"]] = {
            "parametres": row["final_params"], "verdict": verdict(row, ch),
            "walk_forward_2013_2023": {"trades": int(row["wf_trades"]), "esperance_r": row["wf_expectancy_r"],
                                       "profit_factor": row["wf_profit_factor"], "max_dd_r": row["wf_max_dd_r"],
                                       "deflated_sharpe": row.get("wf_dsr")},
            "test_2023_2026": {"trades": row["test_trades"], "esperance_r": row["test_expectancy_r"],
                               "profit_factor": row["test_profit_factor"], "p_value": row["test_p_value"]},
            "challenge_ftmo": {f"risque_{r_}": {"reussite": float(x["p_passed"]), "jours_medians": x["median_days_to_pass"]}
                               for r_, x in zip(sub["risk"], sub.to_dict("records"))},
        }
    for sym, d in cfg.items():
        json.dump(d, open(R / "configs" / f"{sym}.json", "w"), indent=1, ensure_ascii=False, default=str)
    # Monte Carlo drawdown distribution of the three best walk-forward pairs
    oos_wf = pd.read_pickle(HERE / "data" / "phase4_oos.pkl")
    top = wf.sort_values("wf_sharpe", ascending=False).head(3)
    fig, axes = plt.subplots(1, 3, figsize=(12, 3.5))
    rng = np.random.default_rng(7)
    for ax, (_, c) in zip(axes, top.iterrows()):
        rec = oos_record(c["strategy"], c["symbol"], oos_wf, int(c["final_combo"]))
        r = rec["r"].to_numpy()
        dds = []
        for _ in range(2000):
            eq = np.concatenate([[0.0], np.cumsum(rng.permutation(r))])
            dds.append(np.max(np.maximum.accumulate(eq) - eq))
        ax.hist(dds, bins=40, color="#4a7")
        ax.axvline(np.percentile(dds, 95), color="r", ls="--", label="95e percentile")
        ax.axvline(10, color="k", ls=":", label="10 % à 1 % de risque")
        ax.set_title(f"{c['strategy']} {c['symbol']}", fontsize=9)
        ax.set_xlabel("drawdown max (R), ordre des trades mélangé")
        ax.legend(fontsize=7)
    fig.tight_layout()
    fig.savefig(R / "charts" / "montecarlo_drawdown.png", dpi=90)
    plt.close(fig)
    print("configs:", sorted(cfg), "| chart: results/charts/montecarlo_drawdown.png")
    for sym, d in cfg.items():
        for name, v in d.items():
            print(f"{sym} {name}: {v['verdict']}")


if __name__ == "__main__":
    main()

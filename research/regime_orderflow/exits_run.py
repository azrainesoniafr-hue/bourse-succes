"""Part B: the 270 exit settings on the entries of every bot strategy x symbol, chosen in sample, read out of sample.
    python exits_run.py [NAME...]   -> results/exits_grid.csv (every setting), exits_pairs.csv, exits_summary.json
"""
import json

import numpy as np
import pandas as pd
from scipy import stats

import common
import exits
from analysis import max_drawdown

RES = common.HERE / "results"
MIN_TRADES = 30
MIN_IS_TRADES = 100
NB = exits.neighbours()
ONE_AXIS = {"stop x0.5": dict(stop=0.5), "stop x0.75": dict(stop=0.75), "stop x1.5": dict(stop=1.5), "stop x2": dict(stop=2.0),
            "target 1R": dict(target=1.0), "target 1.5R": dict(target=1.5), "target 2R": dict(target=2.0),
            "target 3R": dict(target=3.0), "no target": dict(target=np.nan), "break-even 1R": dict(mgmt=1),
            "trailing 1R": dict(mgmt=2), "time 16 bars": dict(time=16), "time 96 bars": dict(time=96)}


def find(p):
    for i, q in enumerate(exits.GRID):
        if all((np.isnan(q[a]) and np.isnan(p[a])) if isinstance(p[a], float) and np.isnan(p[a]) else q[a] == p[a] for a in p):
            return i
    raise KeyError(p)


def stats_of(tr):
    r = tr["r"].to_numpy()
    return len(r), float(r.sum()), float(r.mean()) if len(r) else np.nan, max_drawdown(r) if len(r) else 0.0


def main(only=()):
    rows, grid_rows = [], []
    markets = {}
    tag = "_" + "_".join(only) if only else ""
    for name, sym in common.bot_pairs():
        if only and name not in only:
            continue
        tr = common.load_bot(name, sym)
        if tr is None or len(tr) < MIN_IS_TRADES:
            continue
        rs = common.BOT_TO_RESEARCH[sym]
        if rs not in markets:
            m = common.market(rs, "2019-06-01")
            markets[rs] = (m, common.Swap(m))
        m, sw = markets[rs]
        fill = np.searchsorted(m.t.values, tr["signal_time"].values) + 1
        side = np.where(tr["side"] == "buy", 1, -1)
        dist = (tr["entry"] - tr["sl"]).abs().to_numpy()
        cut = int(np.searchsorted(m.t.values, np.datetime64(common.BOT_IS[1])))
        rp = exits.Replayer(m, sw, fill, side, dist, tr["tp"].astype(float).to_numpy(), cut=cut)
        score = np.full(len(exits.GRID), np.nan)
        per = {}
        for i, p in enumerate(exits.GRID):
            t = rp.run(p)
            a = t[(t["entry_time"] >= common.BOT_IS[0]) & (t["entry_time"] < common.BOT_IS[1])]
            b = t[(t["entry_time"] >= common.BOT_OOS[0]) & (t["entry_time"] < common.BOT_OOS[1])]
            sa, sb = stats_of(a), stats_of(b)
            per[i] = (sa, sb)
            if sa[0] >= MIN_TRADES:
                score[i] = sa[1] / max(sa[3], 3.0)
            grid_rows.append({"strategy": name, "symbol": rs, "combo": i, **exits.GRID[i], "is_n": sa[0], "is_net": sa[1],
                              "is_exp": sa[2], "is_dd": sa[3], "oos_n": sb[0], "oos_net": sb[1], "oos_exp": sb[2], "oos_dd": sb[3]})
        smooth = np.array([np.nan if np.isnan(score[i]) else np.nanmean(score[[i] + NB[i]]) for i in range(len(score))])
        if np.all(np.isnan(smooth)):
            continue
        best = int(np.nanargmax(smooth))
        (bi, bo), (ci, co) = per[exits.BASE], per[best]
        row = {"strategy": name, "symbol": rs, "base_is_n": bi[0], "base_is_exp": bi[2], "base_oos_n": bo[0],
               "base_oos_exp": bo[2], "base_oos_net": bo[1], "best": best, **{f"best_{k}": v for k, v in exits.GRID[best].items()},
               "best_is_n": ci[0], "best_is_exp": ci[2], "best_is_smooth_score": smooth[best], "best_oos_n": co[0],
               "best_oos_exp": co[2], "best_oos_net": co[1], "best_oos_dd": co[3], "bot_r_oos_exp": None}
        t = tr[(tr["signal_time"] >= common.BOT_OOS[0]) & (tr["signal_time"] < common.BOT_OOS[1])]
        row["bot_r_oos_exp"] = float(t["r"].mean()) if len(t) else np.nan
        for lab, change in ONE_AXIS.items():
            j = find(dict(exits.GRID[exits.BASE], **change))
            row[f"d_is::{lab}"] = per[j][0][2] - bi[2] if per[j][0][0] and bi[0] else np.nan
            row[f"d_oos::{lab}"] = per[j][1][2] - bo[2] if per[j][1][0] and bo[0] else np.nan
        rows.append(row)
        print(f"{name} {rs}: base IS {bi[2]:+.3f} OOS {bo[2]:+.3f} | chosen {exits.GRID[best]} IS {ci[2]:+.3f} OOS {co[2]:+.3f}", flush=True)
    df = pd.DataFrame(rows)
    df.to_csv(RES / f"exits_pairs{tag}.csv", index=False)
    pd.DataFrame(grid_rows).to_csv(RES / f"exits_grid{tag}.csv", index=False)
    d = df[(df["base_is_n"] >= MIN_IS_TRADES) & (df["base_oos_n"] > 0) & (df["best_oos_n"] > 0)]
    gain = d["best_oos_exp"] - d["base_oos_exp"]
    wins, losses = int((gain > 0).sum()), int((gain < 0).sum())
    p = stats.binomtest(wins, wins + losses, 0.5, alternative="greater").pvalue if wins + losses else 1.0
    summary = {"pairs": int(len(d)), "pairs_better_oos": wins, "pairs_worse_oos": losses, "sign_test_p": float(p),
               "median_gain_r_per_trade": float(gain.median()), "oos_net_base": float(d["base_oos_net"].sum()),
               "oos_net_chosen": float(d["best_oos_net"].sum()),
               "pairs_positive_oos_base": int((d["base_oos_exp"] > 0).sum()),
               "pairs_positive_oos_chosen": int((d["best_oos_exp"] > 0).sum()),
               "chosen_counts": {a: d[f"best_{a}"].map(str).value_counts().to_dict() for a in exits.AXES},
               "one_axis_median_change": {lab: {"is": float(df[f"d_is::{lab}"].median()), "oos": float(df[f"d_oos::{lab}"].median()),
                                                "share_oos_better": float((df[f"d_oos::{lab}"] > 0).mean())}
                                          for lab in ONE_AXIS}}
    summary["exit_optimisation_helps"] = bool(summary["median_gain_r_per_trade"] > 0 and
                                              summary["oos_net_chosen"] > summary["oos_net_base"] and p < 0.05)
    # added after the trial run, description only: a setting with no target and no time exit holds until the stop,
    # often for months, so its result is mostly the market's drift, not an exit skill
    hold = d["best_target"].isna() & (d["best_time"] == 0)
    g2 = gain[~hold]
    w2, l2 = int((g2 > 0).sum()), int((g2 < 0).sum())
    summary["hold_to_stop_chosen"] = int(hold.sum())
    summary["without_hold_to_stop"] = {
        "pairs": int(len(g2)), "better": w2, "worse": l2, "median_gain": float(g2.median()) if len(g2) else None,
        "sign_test_p": float(stats.binomtest(w2, w2 + l2, 0.5, alternative="greater").pvalue) if w2 + l2 else None,
        "pairs_positive_oos_chosen": int((d.loc[~hold, "best_oos_exp"] > 0).sum())}
    json.dump(summary, open(RES / f"exits_summary{tag}.json", "w"), indent=1, default=str)
    print(json.dumps(summary, indent=1, default=str))


if __name__ == "__main__":
    import sys
    RES.mkdir(exist_ok=True)
    main(tuple(sys.argv[1:]))   # optional strategy names: results written with their names as suffix

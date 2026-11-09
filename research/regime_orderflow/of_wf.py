"""Walk-forward of the order-flow families per symbol, inside 2020-01 to 2024-09 (in-sample + validation).

Choose on 12 months, trade the next 3, roll by 3 (phase4 of the 2026-11-08 study: score net R / max(DD, 3)
with at least 30 trades, smoothed over grid neighbours, quarter skipped when the best smoothed score is not
positive). Final setting chosen the same way on all of 2020-01 to 2024-09. The final test is NOT read here
(of_test.py, once).
    python of_wf.py   -> results/of_walkforward.csv, of_final.json, data/of_wf_oos.pkl
"""
import json

import numpy as np
import pandas as pd

import common
import orderflow as of
from analysis import daily_r, deflated_sharpe, metrics
from phase4 import neighbours, smooth, window_scores

RES = common.HERE / "results"
WF_START, WF_END = of.START, of.VAL_END
N_TRIALS = (of.N_RULE_SETTINGS + 3) * len(of.SYMBOLS)


def grids():
    g = {k: v[1] for k, v in of.FAMILIES.items()}
    g["OF6"] = [dict(threshold=x) for x in (0.55, 0.60, 0.65)]
    return g


def load(fam, sym, tag=""):
    f = common.HERE / "data" / ("of_trades" + (f"_{tag}" if tag else "")) / f"{fam}_{sym}.pkl"
    if not f.exists():
        return None
    tr = pd.read_pickle(f)
    tr["entry_time"] = pd.to_datetime(tr["entry_time"])
    tr["exit_time"] = pd.to_datetime(tr["exit_time"])
    return tr.sort_values("entry_time").reset_index(drop=True)


def walk_forward(tr, grid, first_train=WF_START):
    nbs = neighbours(grid)
    by = {c: (g["entry_time"].values.astype("datetime64[ns]").astype(np.int64), g["r"].to_numpy()) for c, g in tr.groupby("combo")}
    oos, hist = [], []
    t = first_train
    while t + pd.DateOffset(months=12) < WF_END:
        a, b = t, t + pd.DateOffset(months=12)
        c, d = b, min(b + pd.DateOffset(months=3), WF_END)
        sm = smooth(window_scores(by, len(grid), a, b), nbs)
        best = int(np.nanargmax(sm)) if np.isfinite(sm).any() else -1
        trade = best >= 0 and sm[best] > 0
        hist.append({"test_start": str(c.date()), "combo": best if trade else None})
        if trade:
            oos.append(tr[(tr["combo"] == best) & (tr["entry_time"] >= c) & (tr["entry_time"] < d)])
        t = t + pd.DateOffset(months=3)
    oos = pd.concat(oos) if oos else tr.iloc[0:0]
    fsm = smooth(window_scores(by, len(grid), first_train, WF_END), nbs)
    final = int(np.nanargmax(fsm)) if np.isfinite(fsm).any() else -1
    return oos, hist, final, fsm


def main():
    g = grids()
    srs = []
    loaded = {}
    for fam in g:
        for sym in of.SYMBOLS:
            tr = load(fam, sym)
            if tr is None:
                continue
            loaded[fam, sym] = tr
            ins = tr[tr["entry_time"] < WF_END]
            start = WF_START if fam != "OF6" else pd.Timestamp("2021-01-01")
            for _, q in ins.groupby("combo"):
                dd = daily_r(q, start, WF_END)
                if dd.std() > 0:
                    srs.append(dd.mean() / dd.std())
    sr_std = float(np.std(srs, ddof=1))
    rows, oos_all, final_cfg = [], [], {}
    for (fam, sym), tr in loaded.items():
        first = WF_START if fam != "OF6" else pd.Timestamp("2021-01-01")   # OF6 predictions start in 2021
        ins = tr[tr["entry_time"] < WF_END]
        oos, hist, final, fsm = walk_forward(ins, g[fam], first)
        span = (first + pd.DateOffset(months=12), WF_END)
        mo = metrics(oos, *span)
        row = {"family": fam, "symbol": sym, "final_combo": final, "final_params": json.dumps(g[fam][final]) if final >= 0 else None,
               "final_smooth_score": float(fsm[final]) if final >= 0 else None,
               "quarters": len(hist), "quarters_traded": sum(h["combo"] is not None for h in hist),
               "distinct_settings": len({h["combo"] for h in hist if h["combo"] is not None})}
        row.update({f"wf_{k}": v for k, v in mo.items()})
        if mo.get("trades", 0) > 2:
            row["wf_dsr"] = deflated_sharpe(mo["sr_daily"], N_TRIALS, sr_std, mo["n_days"], mo["skew"], mo["kurt"])
        fin = ins[ins["combo"] == final]
        mf = metrics(fin, WF_START, WF_END) if final >= 0 else {"trades": 0}
        row.update({f"insample_final_{k}": mf.get(k) for k in ("trades", "expectancy_r", "net_r", "profit_factor", "max_dd_r")})
        rows.append(row)
        oos_all.append(oos.assign(family=fam, symbol=sym))
        final_cfg[f"{fam} {sym}"] = {"combo": final, "params": g[fam][final] if final >= 0 else None}
        print(f"{fam} {sym}: WF {mo.get('trades', 0)} trades, exp {mo.get('expectancy_r', float('nan')):+.3f} R, "
              f"PF {mo.get('profit_factor', float('nan')):.2f}, DSR {row.get('wf_dsr', float('nan')):.3f}", flush=True)
    df = pd.DataFrame(rows).sort_values("wf_sharpe", ascending=False)
    df.to_csv(RES / "of_walkforward.csv", index=False)
    pd.concat(oos_all).to_pickle(common.HERE / "data" / "of_wf_oos.pkl")
    json.dump({"n_trials": N_TRIALS, "sr_std_daily": sr_std, "final": final_cfg}, open(RES / "of_final.json", "w"), indent=1, default=str)
    pooled = pd.concat(oos_all)
    for fam, q in pooled.groupby("family"):
        span = (WF_START + pd.DateOffset(months=12 if fam != "OF6" else 24), WF_END)
        mm = metrics(q.sort_values("entry_time"), *span)
        print(f"pooled {fam}: {mm['trades']} trades, exp {mm['expectancy_r']:+.3f} R, PF {mm['profit_factor']:.2f}, net {mm['net_r']:+.1f} R")
    print(f"N trials {N_TRIALS}, std of trial daily Sharpe {sr_std:.4f}")


if __name__ == "__main__":
    RES.mkdir(exist_ok=True)
    main()

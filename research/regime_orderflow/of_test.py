"""Order flow, run ONCE after of_wf.py: final settings on the untouched test (2024-10 to 2026-02), robustness,
FTMO challenges on the out-of-sample record (walk-forward quarters then the test), verdicts.
    python of_test.py   -> results/of_test.csv, of_robustness.csv, of_challenges.csv, of_portfolio.csv
"""
import json

import numpy as np
import pandas as pd

import common
import orderflow as of
from analysis import deflated_sharpe, metrics
from of_wf import WF_END, WF_START, grids, load
from phase4 import neighbours
from phase5 import RISKS, challenge

RES = common.HERE / "results"
TEST = (of.VAL_END, of.TEST_END)
CORRELATED = {"EURUSD": "GBPUSD", "GBPUSD": "EURUSD", "USDJPY": "GBPJPY", "GBPJPY": "USDJPY", "US100": "US500", "US500": "US100"}
RNG = np.random.default_rng(2026)
N_STARTS = 500


def exp_of(tr, combo, s, e):
    if tr is None:
        return None, 0
    q = tr[(tr["combo"] == combo) & (tr["entry_time"] >= s) & (tr["entry_time"] < e)]
    return (float(q["r"].mean()) if len(q) else None), len(q)


def main():
    meta = json.load(open(RES / "of_final.json"))
    wf = pd.read_csv(RES / "of_walkforward.csv")
    oos_wf = pd.read_pickle(common.HERE / "data" / "of_wf_oos.pkl")
    g = grids()
    rows, rob, ch_rows, records = [], [], [], {}
    for _, w in wf.iterrows():
        fam, sym, final = w["family"], w["symbol"], int(w["final_combo"])
        tr = load(fam, sym)
        test = tr[(tr["combo"] == final) & (tr["entry_time"] >= TEST[0]) & (tr["entry_time"] < TEST[1])] if final >= 0 else tr.iloc[0:0]
        mt = metrics(test, *TEST)
        row = {"family": fam, "symbol": sym, "final_params": w["final_params"], "wf_trades": w["wf_trades"],
               "wf_expectancy_r": w.get("wf_expectancy_r"), "wf_dsr": w.get("wf_dsr")}
        row.update({f"test_{k}": mt.get(k) for k in ("trades", "expectancy_r", "net_r", "profit_factor", "max_dd_r", "worst_day_r", "p_value")})
        if mt.get("trades", 0) > 2:
            row["test_dsr"] = deflated_sharpe(mt["sr_daily"], meta["n_trials"], meta["sr_std_daily"], mt["n_days"], mt["skew"], mt["kurt"])
        first = WF_START if fam != "OF6" else pd.Timestamp("2021-01-01")
        rec = pd.concat([oos_wf[(oos_wf["family"] == fam) & (oos_wf["symbol"] == sym)], test]).sort_values("entry_time")
        records[f"{fam} {sym}"] = rec
        cand = (w.get("wf_trades") or 0) >= 100 and (w.get("wf_expectancy_r") or 0) > 0
        row["robustness_checked"] = bool(cand)
        if cand:
            for tag, label in (("costs", "spread x1.5, slippage x2"), ("delay", "entry 1 bar late"), ("nocost", "no spread or slippage (commission kept)")):
                t2 = load(fam, sym, tag)
                for per, (s, e) in (("2020-2024", (WF_START, WF_END)), ("TEST", TEST)):
                    x, n = exp_of(t2, final, s, e)
                    rob.append({"pair": f"{fam} {sym}", "check": label, "period": per, "trades": n, "exp": x})
            nb = neighbours(g[fam])[final]
            for per, (s, e) in (("2020-2024", (WF_START, WF_END)), ("TEST", TEST)):
                ex = [exp_of(tr, c, s, e)[0] for c in nb]
                ex = [x for x in ex if x is not None]
                rob.append({"pair": f"{fam} {sym}", "check": f"{len(nb)} neighbours, share positive", "period": per,
                            "trades": None, "exp": float(np.mean([x > 0 for x in ex])) if ex else None})
            other = CORRELATED.get(sym)
            if other:
                t3 = load(fam, other)
                for per, (s, e) in (("2020-2024", (WF_START, WF_END)), ("TEST", TEST)):
                    x, n = exp_of(t3, final, s, e)
                    rob.append({"pair": f"{fam} {sym}", "check": f"same setting on {other}", "period": per, "trades": n, "exp": x})
            span = (first + pd.DateOffset(months=12), TEST[1])
            starts = np.sort(RNG.choice(pd.bdate_range(span[0], span[1] - pd.DateOffset(months=6)), N_STARTS, replace=True))
            for risk in RISKS:
                ch_rows.append({"candidate": f"{fam} {sym}", **challenge(rec, starts, risk), "oos_trades": len(rec),
                                "oos_expectancy_r": float(rec["r"].mean())})
        reasons = []
        if not (row["wf_expectancy_r"] or 0) > 0:
            reasons.append("walk-forward expectancy not positive")
        if (row["wf_dsr"] if pd.notna(row["wf_dsr"]) else 0) < 0.95:
            reasons.append("Deflated Sharpe < 0.95")
        if not (row["test_expectancy_r"] or 0) > 0:
            reasons.append("test not positive")
        best_ch = max([c["p_passed"] for c in ch_rows if c["candidate"] == f"{fam} {sym}"], default=0.0)
        if best_ch < 0.5:
            reasons.append("under one challenge in two passed")
        row["verdict"] = "accepted" if not reasons else "rejected: " + "; ".join(reasons)
        rows.append(row)
        print(f"{fam} {sym}: test {mt.get('trades', 0)} trades exp {mt.get('expectancy_r')} | {row['verdict']}", flush=True)
    pd.DataFrame(rows).to_csv(RES / "of_test.csv", index=False)
    pd.DataFrame(rob).to_csv(RES / "of_robustness.csv", index=False)
    pd.DataFrame(ch_rows).to_csv(RES / "of_challenges.csv", index=False)
    # portfolio of the pairs positive out of sample on both the walk-forward and the test, |corr| < 0.3
    pos = [k for k, r in zip([f"{x['family']} {x['symbol']}" for x in rows], rows)
           if (r["wf_expectancy_r"] or 0) > 0 and (r["test_expectancy_r"] or 0) > 0 and (r["wf_trades"] or 0) >= 100]
    if len(pos) >= 2:
        port = pd.concat([records[k] for k in pos]).sort_values("entry_time").reset_index(drop=True)
        span = (WF_START + pd.DateOffset(months=12), TEST[1])
        starts = np.sort(RNG.choice(pd.bdate_range(span[0], span[1] - pd.DateOffset(months=6)), N_STARTS, replace=True))
        pd.DataFrame([{"portfolio": " + ".join(pos), **challenge(port, starts, r)} for r in (0.25, 0.5, 0.75)]).to_csv(
            RES / "of_portfolio.csv", index=False)
        print("portfolio:", pos)


if __name__ == "__main__":
    main()

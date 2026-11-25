"""Stage 2 of PLAN.md: TEST opened once, for the rules that passed stage 1. Research only.

    python stage2.py --freeze     writes results/basket_frozen.json from stage 1 (before TEST is opened)
    python stage2.py              opens TEST (writes results/TEST_OPENED.json first) and reports
"""
import datetime as dt
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "prop_strategies"))
import rules_chalom as RC  # noqa: E402
from analysis import PERIODS, HERE as PHERE, daily_r, deflated_sharpe, metrics, save_json  # noqa: E402
from controls import clustered, window  # noqa: E402
from engine import run  # noqa: E402
import portfolio as P  # noqa: E402
from phase5 import challenge  # noqa: E402

IS, VAL, TEST = PERIODS["IS"], PERIODS["VAL"], PERIODS["TEST"]
DRY = "--dry" in sys.argv                                 # code check on 2016-2017: TEST is not touched
if DRY:
    TEST = (pd.Timestamp("2016-01-01"), pd.Timestamp("2018-01-01"))
OUT = HERE / "results"
LOCK = OUT / ("DRY_LOCK.json" if DRY else "TEST_OPENED.json")
N_TRIALS = 3960 + 1589 + 11
ALPHA_T = 0.05
PUB = pd.Timestamp("2017-06-01" if DRY else "2025-08-01")


def rule_table():
    d = {}
    for rule, (fn, p, syms, nb) in RC.RULES_M15.items():
        d[rule] = (fn, p, syms)
    return d


def passing():
    res = json.load(open(OUT / "stage1.json"))
    return [r["rule"] for r in res if r["pass"]]


def freeze():
    path = OUT / "basket_frozen.json"
    if path.exists():
        print("already frozen:", json.load(open(path)))
        return
    rows = []
    for f in sorted((HERE / "data" / "trades").glob("*.pkl")):
        d = pd.read_pickle(f)
        rule = f.stem
        for s, tr in d.items():
            if len(tr) == 0:
                continue
            ci, cv = clustered(window(tr, *IS)), clustered(window(tr, *VAL))
            if ci["t"] >= 1.0 and ci["mean"] > 0 and cv["mean"] > 0 and ci["n"] >= 30:
                rows.append({"rule": rule, "symbol": s, "IS_t": round(ci["t"], 2), "IS_exp": round(ci["mean"], 3),
                             "VAL_exp": round(cv["mean"], 3)})
    json.dump({"frozen_at": dt.datetime.now(dt.timezone.utc).isoformat(), "pairs": rows}, open(path, "w"), indent=1)
    print("frozen:", rows)


def acc_frame(m, sig, name, sym):
    tr = run(m, sig)
    if tr.empty:
        return pd.DataFrame()
    step = int(np.median(np.diff(m.t.values[:500]).astype("timedelta64[m]").astype(int)))
    why = tr["why"].to_numpy()
    release = tr["exit_time"] + pd.to_timedelta(np.where(np.isin(why, (1, 2)), step, 0), unit="m")
    return pd.DataFrame({"strategy": name, "symbol": sym, "entry_time": tr["entry_time"].to_numpy(),
                         "exit_time": tr["exit_time"].to_numpy(), "release": release.to_numpy(), "d": tr["dir"].to_numpy(),
                         "r": tr["r"].to_numpy(), "mae_r": tr["mae_r"].to_numpy(), "gross_r": tr["gross_r"].to_numpy(),
                         "why": why, "prio": 1.0})


def fx_sets(rule):
    """HistData symbols of the rule and the FTMO replication symbols of PLAN.md (index rules: US30)."""
    if rule in ("R1 CHALOM_NUIT", "R2 CHALOM_CREUX", "R3 CHALOM_CREUX_KER"):
        return RC.IDX, ["US30"]
    return RC.RULES_M15[rule][2], ["AUDJPY", "AUDUSD", "BTCUSD", "NZDUSD", "UKOIL", "US30", "USDCAD", "USDCHF", "USOIL"]


def stats_of(tr, name):
    c = clustered(tr)
    out = {"name": name, "n": len(tr), "exp": float(c["mean"]) if len(tr) else float("nan"), "p": c["p"], "t": c["t"],
           "win": float((tr["r"] > 0).mean()) if len(tr) else float("nan")}
    if len(tr):
        mm = metrics(tr, TEST[0], TEST[1])
        out |= {"max_dd_r": mm["max_dd_r"], "sharpe": mm["sharpe"], "pf": mm["profit_factor"], "net_r": mm["net_r"],
                "sr_daily": mm["sr_daily"], "n_days": mm["n_days"], "skew": mm["skew"], "kurt": mm["kurt"]}
    return out


def main():
    if LOCK.exists():
        print("TEST already opened:", LOCK.read_text()[:300])
        return
    if not (OUT / "basket_frozen.json").exists():
        freeze()
    rules = passing()
    json.dump({"opened_at": dt.datetime.now(dt.timezone.utc).isoformat(), "rules_passing_stage1": rules,
               "test_window": [str(TEST[0].date()), str(TEST[1].date())], "n_trials_dsr": N_TRIALS}, open(LOCK, "w"), indent=1)
    sr_std = json.load(open(HERE.parent / "prop_strategies" / "results" / "phase4_meta.json"))["sr_std_daily"]
    report = []
    trades_test = {}
    for rule in rules:
        fn, p, _ = rule_table()[rule]
        hist, repl = fx_sets(rule)
        rows = []
        for s in hist:
            m = RC.market(s)                                     # all data to the end of TEST
            tr = run(m, fn(m, p))
            tr["symbol"] = s
            rows.append(tr)
        tr_all = pd.concat(rows, ignore_index=True)
        tr_test = window(tr_all, TEST[0], TEST[1])
        st = stats_of(tr_test, rule)
        # replication on FTMO bars (other symbols than HistData's, and the same ones as a cross-check)
        rep = []
        for s in repl:
            try:
                m = RC.market(s, tf="M15MT5")
                t = run(m, fn(m, p))
                t["symbol"] = s
                rep.append(t)
            except Exception as e:                                # noqa: BLE001
                print("replication skipped", s, repr(e)[:80])
        rep_tr = pd.concat(rep, ignore_index=True) if rep else pd.DataFrame(columns=["entry_time", "r"])
        rep_tr = rep_tr[rep_tr["entry_time"] >= pd.Timestamp("2022-11-18")] if len(rep_tr) else rep_tr
        cross = []
        for s in hist:
            try:
                m = RC.market(s, tf="M15MT5")
                t = run(m, fn(m, p))
                cross.append(window(t.assign(symbol=s), pd.Timestamp("2022-11-18"), TEST[1]))
            except Exception as e:                                # noqa: BLE001
                print("cross skipped", s, repr(e)[:80])
        cross_tr = pd.concat(cross, ignore_index=True) if cross else pd.DataFrame(columns=["entry_time", "r"])
        # deflated Sharpe on TEST, and on everything
        sr_all = metrics(tr_all, IS[0], TEST[1])
        st["dsr_test"] = deflated_sharpe(st["sr_daily"], N_TRIALS, sr_std, st["n_days"], st["skew"], st["kurt"])
        st["dsr_all"] = deflated_sharpe(sr_all["sr_daily"], N_TRIALS, sr_std, sr_all["n_days"], sr_all["skew"], sr_all["kurt"])
        st["replication"] = {"symbols": sorted(set(rep_tr["symbol"])) if len(rep_tr) else [], "n": int(len(rep_tr)),
                             "exp": float(rep_tr["r"].mean()) if len(rep_tr) else None, "p": clustered(rep_tr)["p"] if len(rep_tr) > 5 else None}
        st["cross_source_same_symbols"] = {"n": int(len(cross_tr)), "exp": float(cross_tr["r"].mean()) if len(cross_tr) else None}
        post = tr_test[tr_test["entry_time"] >= PUB]
        st["after_publication"] = {"n": int(len(post)), "exp": float(post["r"].mean()) if len(post) else None}
        st["T1"] = bool(st["exp"] > 0 and st["p"] < ALPHA_T)
        st["T2"] = bool(st["replication"]["n"] < 50 or (st["replication"]["exp"] or -1) > 0)
        st["T2_applicable"] = bool(st["replication"]["n"] >= 50)
        st["T3_dsr"] = bool(st["dsr_test"] >= 0.95)
        st["by_symbol_test"] = {s: {"n": int(len(x)), "exp": float(x["r"].mean())} for s, x in tr_test.groupby("symbol")}
        st["by_year_test"] = {int(y): {"n": int(len(x)), "exp": round(float(x["r"].mean()), 3)} for y, x in tr_test.groupby(tr_test["entry_time"].dt.year)}
        st["verdict"] = ("validated" if st["T1"] and st["T2"] and st["T3_dsr"] else
                         "candidate" if st["T1"] and st["T2"] and st["T2_applicable"] else
                         "candidate (replication not applicable)" if st["T1"] and not st["T2_applicable"] else "not confirmed")
        # FTMO challenge starts over TEST, at 0.5 and 1 % risk, on the pooled trades of the rule
        if len(tr_test):
            starts = pd.date_range(TEST[0], TEST[1], freq="MS")
            st["challenge"] = []
            for risk in (0.5, 1.0):
                r = challenge(tr_test.sort_values("entry_time"), starts, risk)
                st["challenge"].append(r)
        report.append(st)
        trades_test[rule] = tr_test
        print(rule, json.dumps({k: (v if not isinstance(v, (dict, list)) else "..") for k, v in st.items() if k not in ("by_symbol_test", "by_year_test", "challenge")}, default=str)[:700], flush=True)
    # frozen basket under the bot's position rule, on TEST trades only
    frozen = json.load(open(OUT / "basket_frozen.json"))["pairs"]
    P.RISK = 1.0
    frames = []
    for pr in frozen:
        rule = next(r for r in passing() if r.split()[1] == pr["rule"])
        fn, p, _ = rule_table()[rule]
        m = RC.market(pr["symbol"])
        frames.append(acc_frame(m, fn(m, p), f"{pr['rule']}_{pr['symbol']}", pr["symbol"]))
    basket = {}
    if frames:
        c = pd.concat(frames, ignore_index=True)
        c = c[(c["entry_time"] >= TEST[0]) & (c["entry_time"] < TEST[1])]
        for risk in (0.5, 1.0):
            P.RISK = risk
            taken, why, status, bal = P.account(c, ftmo=True)
            r = taken["r"].to_numpy() if len(taken) else np.array([])
            months = taken.groupby(pd.PeriodIndex(taken["exit_time"], freq="M"))["r"].sum() if len(taken) else pd.Series(dtype=float)
            basket[str(risk)] = {"taken": int(len(taken)), "status": status, "end_pct": round(float(bal), 2),
                                 "net_r": round(float(r.sum()), 2) if len(r) else 0.0, "refused": dict(why),
                                 "months": int(len(months)), "months_up_pct": round(float((months > 0).mean() * 100), 1) if len(months) else None,
                                 "worst_month_r": round(float(months.min()), 2) if len(months) else None}
        taken1, _, _, _ = P.account(c, ftmo=False)
        st_b = clustered(taken1) if len(taken1) else None
        basket["position_rule_only_1pct"] = {"trades": int(len(taken1)), "exp": float(taken1["r"].mean()) if len(taken1) else None,
                                             "p": st_b["p"] if st_b else None}
    out = {"test_window": [str(TEST[0].date()), str(TEST[1].date())], "n_trials": N_TRIALS, "rules": report, "basket": basket,
           "frozen_pairs": frozen}
    json.dump(out, open(OUT / ("stage2_dry.json" if DRY else "stage2.json"), "w"), indent=1, default=str)
    print(json.dumps(basket, indent=1, default=str))


if __name__ == "__main__":
    if "--freeze" in sys.argv:
        freeze()
    else:
        main()

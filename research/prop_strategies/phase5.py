"""Phase 5: FTMO 2-Step challenges on out-of-sample trades, Monte Carlo, portfolio.

Out-of-sample record of a candidate = its walk-forward quarters (2013-01 to 2023-11, settings chosen before
each quarter) followed by the final setting on the untouched test (2023-11 to 2026-10).
Challenge from a random start day, real order of trades, no time limit: +10 % then +5 %, 4 trading days each,
daily limit 5 % of the initial balance below the day's starting balance, 10 % static; the open trade's worst
excursion (MAE) counts against both. Kill switch: no more trade that day once the day has lost 4 %, the
attempt stops once the account has lost 8 %. Trades are taken one after another (overlaps not modelled).
    python phase5.py [--all]
"""
import sys

import matplotlib
import numpy as np
import pandas as pd

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from analysis import HERE, PERIODS, START, cut, daily_r, ftmo_day, load_trades, metrics, save_json  # noqa: E402

RISKS = [0.5, 0.75, 1.0]
N_STARTS, N_MC = 500, 2000
RNG = np.random.default_rng(2026)


def challenge(tr, starts, risk_pct):
    r = tr["r"].to_numpy() * risk_pct / 100.0
    mae_r = tr["mae_r"].to_numpy()
    if "why" in tr and "gross_r" in tr:
        # stop exits: the worst loss taken is the stop fill, not the bar's extreme beyond it (engine fixed
        # 2026-11-09; this also corrects trades saved before the fix)
        mae_r = np.where(tr["why"].to_numpy() == 1, np.maximum(-tr["gross_r"].to_numpy(), 0.0), mae_r)
    mae = np.maximum(mae_r, 0.0) * risk_pct / 100.0
    t = tr["entry_time"].values.astype("datetime64[ns]").astype(np.int64)
    day = ftmo_day(tr["entry_time"]).values.astype("datetime64[D]").astype(np.int64)
    out = []
    for s in starts:
        i0 = np.searchsorted(t, pd.Timestamp(s).value)
        phase, bal, day_start, cur, killed, tdays = 1, 0.0, 0.0, None, False, set()
        res, passed_day = "unfinished", None
        for i in range(i0, len(r)):
            if day[i] != cur:
                cur, day_start, killed = day[i], bal, False
            if killed:
                continue
            low = bal - mae[i]
            if low <= -0.10:
                res = "max_loss"
                break
            if day_start - low >= 0.05:
                res = "daily_loss"
                break
            bal += r[i]
            tdays.add(cur)
            if day_start - bal >= 0.04:
                killed = True
            if bal <= -0.08:
                res = "kill_global"
                break
            target = 0.10 if phase == 1 else 0.05
            if bal >= target - 1e-12 and len(tdays) >= 4:
                if phase == 1:
                    phase, bal, day_start, tdays = 2, 0.0, 0.0, set()
                else:
                    res, passed_day = "passed", cur
                    break
        days = (passed_day - pd.Timestamp(s).normalize().value // 86_400_000_000_000) if passed_day is not None else None
        out.append({"result": res, "phase_reached": phase, "days": days})
    df = pd.DataFrame(out)
    p1 = ((df["phase_reached"] == 2) | (df["result"] == "passed")).mean()
    return {"risk": risk_pct, "p_phase1": float(p1), "p_passed": float((df["result"] == "passed").mean()),
            "median_days_to_pass": float(df["days"].dropna().median()) if df["days"].notna().any() else None,
            "p_daily_loss": float((df["result"] == "daily_loss").mean()), "p_max_loss": float((df["result"] == "max_loss").mean()),
            "p_kill_global": float((df["result"] == "kill_global").mean()), "p_unfinished": float((df["result"] == "unfinished").mean())}


def monte_carlo(tr, start, end):
    r = tr["r"].to_numpy()
    dds = np.empty(N_MC)
    for k in range(N_MC):
        x = RNG.permutation(r)
        eq = np.concatenate([[0.0], np.cumsum(x)])
        dds[k] = np.max(np.maximum.accumulate(eq) - eq)
    d = daily_r(tr, start, end).to_numpy()
    worst = np.array([RNG.choice(d, size=len(d), replace=True).min() for _ in range(N_MC // 4)])
    out = {"dd95_r": float(np.percentile(dds, 95)), "dd50_r": float(np.median(dds))}
    for risk in RISKS:
        out[f"p_dd_over_10pct_at_{risk}"] = float((dds * risk >= 10).mean())
        out[f"p_dd_over_8pct_at_{risk}"] = float((dds * risk >= 8).mean())
        out[f"p_day_over_5pct_at_{risk}"] = float((-worst * risk >= 5).mean())
    return out, dds


def oos_record(name, sym, oos_wf, final):
    wf = oos_wf[(oos_wf["strategy"] == name) & (oos_wf["symbol"] == sym)]
    s, e = PERIODS["TEST"]
    test = cut(load_trades(name, sym), s, e).query("combo == @final")
    return pd.concat([wf, test.assign(strategy=name, symbol=sym)]).sort_values("entry_time").reset_index(drop=True)


def main():
    tag = "_all" if "--all" in sys.argv else ""
    wf = pd.read_csv(HERE / "results" / f"phase4_walkforward{tag}.csv")
    oos_wf = pd.read_pickle(HERE / "data" / f"phase4_oos{tag}.pkl")
    span = (START + pd.DateOffset(months=12), PERIODS["TEST"][1])
    cand = wf[wf["wf_trades"].fillna(0) >= 100].sort_values("wf_sharpe", ascending=False).head(10)
    rows, mc_rows, daily = [], [], {}
    (HERE / "results" / "charts").mkdir(exist_ok=True)
    fig, ax = plt.subplots(figsize=(9, 5))
    for _, c in cand.iterrows():
        name, sym, final = c["strategy"], c["symbol"], int(c["final_combo"])
        rec = oos_record(name, sym, oos_wf, final)
        label = f"{name} {sym}"
        m = metrics(rec, *span)
        starts = RNG.choice(pd.bdate_range(span[0], span[1] - pd.DateOffset(months=6)), N_STARTS, replace=True)
        for risk in RISKS:
            rows.append({"candidate": label, **challenge(rec, np.sort(starts), risk), "oos_trades": m["trades"],
                         "oos_expectancy_r": m["expectancy_r"], "oos_pf": m["profit_factor"], "oos_max_dd_r": m["max_dd_r"],
                         "oos_worst_day_r": m["worst_day_r"]})
        mc, dds = monte_carlo(rec, *span)
        mc_rows.append({"candidate": label, **mc})
        daily[label] = daily_r(rec, *span)
        ax.plot(rec["exit_time"], rec["r"].cumsum(), label=label, lw=1)
        print(f"{label}: {m['trades']} OOS trades, exp {m['expectancy_r']:+.3f} R, MC DD95 {mc['dd95_r']:.1f} R", flush=True)
    ax.axvline(PERIODS["TEST"][0], color="k", ls="--", lw=0.8)
    ax.set_title("R cumulé hors échantillon (walk-forward puis test final après la ligne)", fontsize=9)
    ax.legend(fontsize=6)
    fig.tight_layout()
    fig.savefig(HERE / "results" / "charts" / f"equity_oos{tag}.png", dpi=90)
    plt.close(fig)
    ch = pd.DataFrame(rows)
    ch.to_csv(HERE / "results" / f"phase5_challenges{tag}.csv", index=False)
    pd.DataFrame(mc_rows).to_csv(HERE / "results" / f"phase5_montecarlo{tag}.csv", index=False)
    if len(daily) >= 2:
        corr = pd.DataFrame(daily).corr()
        corr.to_csv(HERE / "results" / f"phase5_correlation{tag}.csv")
        positive = [k for k in daily if daily[k].sum() > 0]
        if len(positive) >= 2:
            pick = []   # best walk-forward Sharpe first, then only pairs with |correlation| < 0.3 to those kept
            for label in [k for k in daily if k in positive]:
                if all(abs(corr.loc[label, q]) < 0.3 for q in pick):
                    pick.append(label)
                if len(pick) == 4:
                    break
            parts = []
            for label in pick:
                name, sym = label.split(" ", 1)
                c = cand[(cand["strategy"] == name) & (cand["symbol"] == sym)].iloc[0]
                parts.append(oos_record(name, sym, oos_wf, int(c["final_combo"])))
            port = pd.concat(parts).sort_values("entry_time").reset_index(drop=True)
            starts = RNG.choice(pd.bdate_range(span[0], span[1] - pd.DateOffset(months=6)), N_STARTS, replace=True)
            prow = [{"portfolio": " + ".join(pick), **challenge(port, np.sort(starts), risk)} for risk in (0.25, 0.5, 0.75)]
            pd.DataFrame(prow).to_csv(HERE / "results" / f"phase5_portfolio{tag}.csv", index=False)
            print("portfolio:", pick)
    pd.set_option("display.width", 250)
    print(ch.round(3).to_string(index=False))


if __name__ == "__main__":
    main()

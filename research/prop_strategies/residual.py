"""Residual edge test: regress each out-of-sample pair's daily R on plain market moves (rules in PLAN.md).

Method of tradermonty/claude-trading-skills `residual-edge-analyzer` (MIT), rewritten: OLS with intercept,
Newey-West HAC errors, alternate baselines, 2-year block stability. Run: python residual.py [--check]
"""
import sys

import numpy as np
import pandas as pd
import statsmodels.api as sm
from scipy import stats
from statsmodels.stats.multitest import multipletests

from analysis import END, HERE, START, daily_r, ftmo_day
from phase5 import oos_record

SPAN = (START + pd.DateOffset(months=12), END)
MIN_TRADES, MIN_BLOCK_SHARE, R2_EXPLAINED, ALPHA = 200, 0.70, 0.10, 0.05


def market_returns(sym, days):
    """Daily % return on the FTMO day (last M15 close), reindexed to `days`, flat days 0; plus its momentum factor."""
    z = np.load(HERE / "data" / f"{sym}_M15.npz")
    c = pd.Series(z["c"], index=ftmo_day(z["t"].astype("datetime64[ns]"))).groupby(level=0).last()
    ret = c.pct_change() * 100
    mom = np.sign(c.pct_change(20).shift(1)) * ret          # sign of the past 20 days, known at the open
    return ret.reindex(days, fill_value=0.0).fillna(0.0), mom.reindex(days, fill_value=0.0).fillna(0.0)


def hac_fit(y, X):
    """OLS with intercept and Newey-West errors. Returns alpha, its t, one-sided p (alpha > 0), betas, R²."""
    T = len(y)
    lags = int(np.floor(4 * (T / 100) ** (2 / 9)))
    f = sm.OLS(np.asarray(y, float), sm.add_constant(np.asarray(X, float), has_constant="add")).fit(
        cov_type="HAC", cov_kwds={"maxlags": lags})
    t = float(f.tvalues[0])  # robust cov -> normal reference (use_t False)
    return {"alpha": float(f.params[0]), "t": t, "p": float(stats.norm.sf(t)), "betas": [float(b) for b in f.params[1:]], "r2": float(f.rsquared), "n": T}


def block_share(y, x):
    """Share of calendar 2-year blocks where the M1 alpha is positive."""
    blocks = (y.index.year - SPAN[0].year) // 2
    alphas = [sm.OLS(y[blocks == b].to_numpy(), sm.add_constant(x[blocks == b].to_numpy())).fit().params[0]
              for b in np.unique(blocks) if (blocks == b).sum() > 100]
    return float(np.mean(np.array(alphas) > 0)), len(alphas)


def analyse(rec, sym, mkt):
    days = pd.bdate_range(SPAN[0], SPAN[1] - pd.Timedelta(days=1))
    y = daily_r(rec, *SPAN)
    own, mom = mkt[sym]
    other = mkt["US100" if sym == "US500" else "US500"][0]
    m1 = hac_fit(y, own.to_frame())
    m2 = hac_fit(y, pd.concat([own, mom], axis=1))
    m3 = hac_fit(y, pd.concat([own, other], axis=1))
    share, nb = block_share(y, own)
    return {"trades": len(rec), "days": len(days), "mean_r_day": float(y.mean()), "share_blocks_pos": share, "n_blocks": nb,
            **{f"{k}_{m}": v for m, r in (("m1", m1), ("m2", m2), ("m3", m3)) for k, v in r.items() if k != "n"}}


def verdict(r):
    if r["trades"] < MIN_TRADES:
        return "INSUFFICIENT_EVIDENCE"
    if (min(r["alpha_m1"], r["alpha_m2"], r["alpha_m3"]) > 0 and r["p_holm_m1"] < ALPHA and r["p_m2"] < ALPHA
            and r["p_m3"] < ALPHA and r["share_blocks_pos"] >= MIN_BLOCK_SHARE):
        return "RESIDUAL_EDGE"
    if r["r2_m1"] >= R2_EXPLAINED and r["p_m1"] >= ALPHA:
        return "BASELINE_EXPLAINED"
    return "RESIDUAL_FRAGILE"


def self_check():
    rng = np.random.default_rng(0)
    n = 3000
    x = pd.Series(rng.normal(0.05, 1.0, n))                 # market with a positive drift
    pure_beta = 0.5 * x + rng.normal(0, 0.5, n)             # earns only the drift
    edge = 0.05 + 0.5 * x + rng.normal(0, 0.5, n)            # drift + real alpha
    a, b = hac_fit(pure_beta, x.to_frame()), hac_fit(edge, x.to_frame())
    assert pure_beta.mean() > 0 and abs(a["alpha"]) < 0.03, a   # positive mean, alpha near 0
    # calibration: no alpha, drifting market, AR(1) noise -> about 5 % false positives at p < 0.05
    hits = 0
    for _ in range(300):
        e = np.zeros(n)
        u = rng.normal(0, 0.5, n)
        for i in range(1, n):
            e[i] = 0.3 * e[i - 1] + u[i]
        xs = rng.normal(0.05, 1.0, n)
        hits += hac_fit(0.5 * xs + e, xs[:, None])["p"] < 0.05
    assert 0.02 <= hits / 300 <= 0.09, hits
    assert b["p"] < 0.01 and abs(b["alpha"] - 0.05) < 0.03 and abs(b["betas"][0] - 0.5) < 0.05, b
    assert hac_fit(-edge, x.to_frame())["p"] > 0.99          # one-sided: negative alpha is not significant
    print("self-check ok")


def main():
    self_check()
    if "--check" in sys.argv:
        return
    oos = pd.read_pickle(HERE / "data" / "phase4_oos.pkl")
    wf = pd.read_csv(HERE / "results" / "phase4_walkforward.csv")
    days = pd.bdate_range(SPAN[0], SPAN[1] - pd.Timedelta(days=1))
    mkt = {s: market_returns(s, days) for s in sorted(set(wf["symbol"]) | {"US500", "US100"})}
    rows = []
    for _, c in wf.iterrows():
        rec = oos_record(c["strategy"], c["symbol"], oos, int(c["final_combo"]))
        rows.append({"pair": f"{c['strategy']} {c['symbol']}", **analyse(rec, c["symbol"], mkt)})
    df = pd.DataFrame(rows)
    df["p_holm_m1"] = multipletests(df["p_m1"], method="holm")[1]
    df["verdict"] = df.apply(verdict, axis=1)
    df = df.sort_values("t_m1", ascending=False)
    df.to_csv(HERE / "results" / "residual_edge.csv", index=False)
    L = ["# Residual edge test (rules fixed in PLAN.md before the run)", "",
         f"Out-of-sample daily R, {SPAN[0].date()} to {SPAN[1].date()}. Alpha in R per day, one-sided HAC p-values. "
         "M1 = own symbol, M2 = + momentum factor, M3 = + US500 (US100 for US500).", "",
         "| Pair | Trades | Mean R/day | Alpha M1 | Beta M1 (R per 1 %) | R² M1 | p M1 | p Holm M1 | p M2 | p M3 | Blocks > 0 | Verdict |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for _, r in df.iterrows():
        L.append(f"| {r['pair']} | {r['trades']} | {r['mean_r_day']:+.4f} | {r['alpha_m1']:+.4f} | {r['betas_m1'][0]:+.3f} | "
                 f"{r['r2_m1']:.3f} | {r['p_m1']:.3f} | {r['p_holm_m1']:.3f} | {r['p_m2']:.3f} | {r['p_m3']:.3f} | "
                 f"{r['share_blocks_pos'] * r['n_blocks']:.0f}/{r['n_blocks']} | {r['verdict']} |")
    (HERE / "results" / "residual_edge.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print("\n".join(L))


if __name__ == "__main__":
    main()

"""Recurring patterns in the context of the trades, and in the market's clock. Research only.

Protocol: PLAN.md, "Second extension of 2026-11-14", committed (bb0f809) before this file ran.
    python patterns.py --features [--ftmo]   context of every trade, one process per symbol
    python patterns.py --check               no look-ahead in the features, hand cases
    python patterns.py --where               cost and R per month per strategy, hindsight ceiling
    python patterns.py --census              patterns kept on D and R, read on H and H2, filtered accounts E1 / E2
    python patterns.py --model               walk-forward model, account E3
    python patterns.py --clock               hour-of-day census, the kept blocks traded on H
"""
import copy
import json
import sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd
from scipy import stats

import portfolio as P
from analysis import HERE
from engine import FOMC, Market, run

D_END = pd.Timestamp("2020-01-01")          # D before, R from here to P.SPLIT, H after (first universe)
TRIALS = 3898 + 58                          # Deflated Sharpe: trials before this study + the buckets screened here
KEEP = ["strategy", "symbol", "family", "entry_time", "exit_time", "release", "d", "r", "p0", "stop", "tgt_r", "mae_r", "stress"]
NUM = ["hour", "weekday", "side", "trend200", "mom20", "day_move", "prev_day", "vol", "prev_range", "stop_size", "cost",
       "place20", "place_day", "day_used", "after", "agree", "oppose", "event", "dom"]
ASSET = {**dict.fromkeys(["EURUSD", "GBPUSD", "USDJPY", "EURJPY", "GBPJPY", "AUDUSD", "USDCAD", "USDCHF", "NZDUSD", "AUDJPY"], "fx"),
         "XAUUSD": "metal", "XAGUSD": "metal", "US100": "index", "US500": "index", "US30": "index"}
ACC = ["strategy", "symbol", "entry_time", "exit_time", "release", "r", "mae_r", "stress", "prio"]


# ── context of a trade, from bars closed before its entry bar ────────────────

def days(m):
    """Server-day bars from the M15 bars; row k holds the indicators of the days up to k."""
    first = np.r_[0, np.flatnonzero(np.diff(m.day_id)) + 1]
    o, c = m.o[first], m.c[np.r_[first[1:], m.n] - 1]
    h, l = np.maximum.reduceat(m.h, first), np.minimum.reduceat(m.l, first)
    pc = np.r_[c[0], c[:-1]]
    S = pd.Series
    atr = S(np.maximum(h - l, np.maximum(np.abs(h - pc), np.abs(l - pc)))).rolling(14).mean().to_numpy()
    return dict(first=first, o=o, c=c, h=h, l=l, atr=atr, sma200=S(c).rolling(200).mean().to_numpy(),
                c20=np.r_[np.full(20, np.nan), c[:-20]], atr_med=S(atr).rolling(252).median().to_numpy(),
                hi20=S(h).rolling(20).max().to_numpy(), lo20=S(l).rolling(20).min().to_numpy())


def loss_runs(t):
    """Losses in a row of the same strategy on this symbol among its trades closed before each entry (NaN: none)."""
    out = np.full(len(t), np.nan)
    et, xt = (t[k].to_numpy().astype("datetime64[ns]") for k in ("entry_time", "exit_time"))
    win = (t["r"] > 0).to_numpy()
    for idx in t.groupby("strategy").indices.values():
        o = idx[np.argsort(xt[idx], kind="stable")]
        pos = np.arange(len(o))
        run_ = pos - np.maximum.accumulate(np.where(win[o], pos, -1))     # 0 right after a win
        q = np.searchsorted(xt[o], et[idx], side="left")                   # closed strictly before the entry
        out[idx] = np.where(q > 0, run_[np.maximum(q - 1, 0)], np.nan)
    return out


def crowd(t, hours=4):
    """Other strategies that entered this symbol in the hours before each entry: the same way, the other way."""
    et = t["entry_time"].to_numpy().astype("datetime64[ns]").astype(np.int64)
    w, strat, side = hours * 3600 * 10**9, t["strategy"].to_numpy(), t["d"].to_numpy()
    agree, oppose = np.zeros(len(t), np.int16), np.zeros(len(t), np.int16)
    for (s, d), idx in t.groupby(["strategy", "d"]).indices.items():
        times = np.sort(et[idx])
        there = (np.searchsorted(times, et, "left") > np.searchsorted(times, et - w, "left")) & (strat != s)
        agree += there & (side == d)
        oppose += there & (side == -d)
    return agree, oppose


def context(m, t):
    """Numeric form of the 20 features of PLAN.md for the trades t (RangeIndex) of one symbol."""
    dd = days(m)
    et = t["entry_time"].to_numpy().astype("datetime64[ns]")
    i = np.clip(np.searchsorted(m.t.values, et, side="right") - 1, 0, m.n - 1)      # the M15 bar holding the entry
    day = np.searchsorted(dd["first"], i, side="right") - 1
    y = day - 1                                                                       # yesterday
    g = lambda a: np.where(y >= 0, a[np.maximum(y, 0)], np.nan)                       # noqa: E731
    atr, side, p0 = g(dd["atr"]), t["d"].to_numpy(float), t["p0"].to_numpy(float)
    r0 = np.abs(p0 - t["stop"].to_numpy(float))
    f = dd["first"][day]
    has, j = i - 1 >= f, np.maximum(i - 1, 0)                                         # a bar of today closed before
    hs = pd.Series(m.h).groupby(m.day_id).cummax().to_numpy()
    ls = pd.Series(m.l).groupby(m.day_id).cummin().to_numpy()
    hi, lo, last = (np.where(has, a[j], np.nan) for a in (hs, ls, m.c))
    span = np.where(hi - lo >= 0.25 * atr, hi - lo, np.nan)
    ts = pd.DatetimeIndex(et)
    ny = ts - pd.Timedelta(hours=7)
    fomc = np.isin(ny.normalize().values.astype("datetime64[D]"), np.array(FOMC, dtype="datetime64[D]"))
    jobs = (ny.day_of_week == 4) & (ny.day <= 7)
    F = pd.DataFrame({
        "hour": ts.hour.to_numpy(), "weekday": ts.day_of_week.to_numpy(), "side": side,
        "trend200": side * (g(dd["c"]) - g(dd["sma200"])) / atr, "mom20": side * (g(dd["c"]) - g(dd["c20"])) / atr,
        "day_move": side * (last - m.o[f]) / atr, "prev_day": side * (g(dd["c"]) - g(dd["o"])) / atr,
        "vol": atr / g(dd["atr_med"]), "prev_range": (g(dd["h"]) - g(dd["l"])) / atr,
        "stop_size": r0 / atr, "cost": (m.spread[i] + m.slip + m.comm_px) / r0,
        "place20": np.where(side > 0, p0 - g(dd["lo20"]), g(dd["hi20"]) - p0) / (g(dd["hi20"]) - g(dd["lo20"])),
        "place_day": np.where(side > 0, p0 - lo, hi - p0) / span, "day_used": (hi - lo) / atr,
        "after": loss_runs(t), "event": np.where(fomc, 1, np.where(jobs, 2, 0)), "dom": ts.day.to_numpy()}, index=t.index)
    F["agree"], F["oppose"] = crowd(t)
    return F


def build_symbol(job):
    sym, ftmo = job
    if ftmo:
        P.use_ftmo()
    parts = [x[KEEP] for x in (pd.read_pickle(f) for f in sorted((HERE / "data" / P.OUTDIR).glob(f"*__{sym}.pkl"))) if len(x)]
    t = pd.concat(parts, ignore_index=True)
    out = pd.concat([t, context(Market(sym, tf=P.TF15), t)], axis=1)
    out.to_pickle(HERE / "data" / f"patterns{P.SUFFIX}" / f"{sym}.pkl")
    return f"{sym}: {len(out):,} trades"


def features():
    (HERE / "data" / f"patterns{P.SUFFIX}").mkdir(exist_ok=True)
    with ProcessPoolExecutor(max_workers=min(16, len(P.SYMS))) as pool:
        for line in pool.map(build_symbol, [(s, P.FTMO) for s in P.SYMS]):
            print(line, flush=True)


def load():
    T = pd.concat([pd.read_pickle(f) for f in sorted((HERE / "data" / f"patterns{P.SUFFIX}").glob("*.pkl"))], ignore_index=True)
    T["rw"] = T["r"].clip(-3.0, 10.0)
    return T


# ── buckets and the census across strategies ─────────────────────────────────

def cut(x, edges, labels):
    x = np.asarray(x, float)
    out = np.array(labels, dtype=object)[np.digitize(np.nan_to_num(x), edges)]
    out[np.isnan(x)] = None
    return out


def buckets(T):
    """The 58 buckets of PLAN.md (None where a feature is undefined)."""
    h = T["hour"].to_numpy()
    B = pd.DataFrame(index=T.index)
    B["session"] = np.select([(h >= 1) & (h <= 8), (h >= 9) & (h <= 15), (h >= 16) & (h <= 22)], ["asia", "europe", "us"], "late")
    B["weekday"] = np.array(["mon", "tue", "wed", "thu", "fri", "sat", "sun"], dtype=object)[T["weekday"].to_numpy()]
    B["side"] = np.where(T["side"] > 0, "long", "short")
    for f in ("trend200", "mom20", "day_move", "prev_day"):
        x = T[f].to_numpy()
        B[f] = np.where(x > 0, "with", np.where(x < 0, "against", None))
    B["vol"] = cut(T["vol"], [0.8, 1.25], ["low", "normal", "high"])
    B["prev_range"] = cut(T["prev_range"], [0.7, 1.3], ["narrow", "normal", "wide"])
    B["stop_size"] = cut(T["stop_size"], [0.15, 0.5], ["tight", "medium", "wide"])
    B["cost"] = cut(T["cost"], [0.03, 0.10], ["low", "medium", "high"])
    B["place20"] = cut(T["place20"], [1 / 3, 2 / 3, 1.0 + 1e-12], ["low third", "middle", "high third", "beyond"])
    B["place_day"] = cut(T["place_day"], [1 / 3, 2 / 3], ["low third", "middle", "high third"])
    B["day_used"] = cut(T["day_used"], [0.4, 0.8], ["under 0.4", "0.4-0.8", "over 0.8"])
    B["after"] = cut(T["after"], [1, 3], ["a win", "1-2 losses", "3+ losses"])
    B["agree"] = cut(T["agree"], [1, 2], ["0", "1", "2+"])
    B["oppose"] = np.where(T["oppose"] > 0, "yes", "no")
    B["event"] = np.array(["other", "fomc", "jobs"], dtype=object)[T["event"].to_numpy()]
    B["month_part"] = cut(T["dom"], [6, 25], ["days 1-5", "middle", "days 25-31"])
    B["asset"] = T["symbol"].map(ASSET).fillna("other").to_numpy(dtype=object)
    return B


def census(T, B, masks):
    """Per bucket and period: strategies measurable (>= 30 trades inside and outside), how many do better inside."""
    rows, strat, rw = [], T["strategy"].to_numpy(), T["rw"].to_numpy()
    for feat in B.columns:
        b = B[feat].to_numpy()
        for per, mask in masks.items():
            use = mask & pd.notna(b)
            g = pd.DataFrame({"s": strat[use], "b": b[use], "r": rw[use]}).groupby(["s", "b"])["r"].agg(["sum", "size"]).reset_index()
            tot = g.groupby("s")[["sum", "size"]].transform("sum")
            g["out"] = tot["size"] - g["size"]
            g["inside"] = g["sum"] / g["size"]
            g["diff"] = g["inside"] - (tot["sum"] - g["sum"]) / g["out"].where(g["out"] > 0)
            g = g[(g["size"] >= 30) & (g["out"] >= 30)]
            for bb, x in g.groupby("b"):
                n, k = len(x), int((x["diff"] > 0).sum())
                rows.append({"feature": feat, "bucket": bb, "period": per, "strategies": n, "better": k,
                             "p_two": stats.binomtest(k, n).pvalue, "p_up": stats.binomtest(k, n, alternative="greater").pvalue,
                             "p_down": stats.binomtest(k, n, alternative="less").pvalue,
                             "median_diff": x["diff"].median(), "mean_inside": x["inside"].mean(), "trades": int(x["size"].sum())})
    return pd.DataFrame(rows)


def kept_patterns(C):
    """PLAN.md: >= 10 strategies in D and R, sign test p < 0.05 two-sided in D, same direction p < 0.05 one-sided in R."""
    d, r = (C[C["period"] == p].set_index(["feature", "bucket"]) for p in ("D", "R"))
    k = d.join(r, lsuffix="_D", rsuffix="_R", how="inner")
    k = k[(k["strategies_D"] >= 10) & (k["strategies_R"] >= 10) & (k["p_two_D"] < 0.05)]
    up = k["better_D"] > k["strategies_D"] / 2
    k = k.assign(sign=np.where(up, 1, -1))
    return k[np.where(up, k["p_up_R"], k["p_down_R"]) < 0.05]


def score_of(B, kept):
    s = np.zeros(len(B), np.int16)
    for (feat, bucket), sign in kept["sign"].items():
        s += sign * (B[feat].to_numpy() == bucket)
    return s


def candidates(T, take, sel_from=None):
    """Trades taken; pairs chosen on them before the split (>= 50 trades, expectancy > 0, t >= 1); their trades after it."""
    t = T[take]
    sel = t[t["entry_time"] < P.SPLIT]
    if sel_from is not None:
        sel = sel[sel["entry_time"] >= sel_from]
    S = sel.groupby(["strategy", "symbol"])["r"].agg(trades="size", expectancy_r="mean", t=P.tstat).reset_index()
    chosen = S[(S["trades"] >= P.MIN_TRADES) & (S["expectancy_r"] > 0) & (S["t"] >= P.MIN_T)]
    oos = t[(t["entry_time"] >= P.SPLIT) & (t["entry_time"] < P.END)]
    return t, sel, chosen, oos.merge(chosen[["strategy", "symbol", "t"]].rename(columns={"t": "prio"}), on=["strategy", "symbol"])[ACC]


def accounts(T, take, tag, sel_from=None):
    """Symbols per strategy chosen on the trades taken before the split, then the bot's rule after it (portfolio.main)."""
    t, sel, chosen, cand = candidates(T, take, sel_from)
    names = sorted(chosen["strategy"].unique())
    n_tests, n_trials = len(names) + 1, TRIALS + len(names) + 1
    sr_std = json.load(open(HERE / "results" / "phase4_meta.json"))["sr_std_daily"]
    V, A = [], []
    for name in names + ["ALL CHOSEN TOGETHER"]:
        c = cand if name.startswith("ALL") else cand[cand["strategy"] == name]
        if c.empty:
            continue
        tk, why, _, _ = P.account(c, ftmo=False)
        tk_f, _, status, bal = P.account(c, ftmo=True)
        syms = "all chosen pairs" if name.startswith("ALL") else ", ".join(chosen[chosen["strategy"] == name]["symbol"])
        V.append({**P.verdict_of(name, tk, n_tests, n_trials, sr_std), "symbols": syms, "signals": len(c)})
        A.append({"strategy": name, "taken": len(tk), **P.monthly(tk_f, status, bal)})
    V, A = pd.DataFrame(V), pd.DataFrame(A)
    print(f"\n[{tag}] {len(t):,} of {len(T):,} trades taken by the filter; symbols chosen on {len(sel):,} trades before "
          f"{P.SPLIT.date()}; {len(chosen)} pairs, {len(names)} strategies; {n_tests} tests, Bonferroni p < {0.05 / n_tests:.4f}")
    if len(V):
        vc = ["strategy", "symbols", "signals", "trades", "expectancy_r", "profit_factor", "win_rate", "max_dd_r", "p_value",
              "halves", "expectancy_costs_up", "verdict"]
        print(V[[c for c in vc if c in V]].round(3).to_string(index=False))
        ac = ["strategy", "taken", "ftmo_status", "end_pct", "mean_month_pct", "worst_month_pct", "best_month_pct",
              "months_up_pct", "mean_month_2026_pct"]
        print("FTMO account at 1 % risk\n" + A[[c for c in ac if c in A]].round(2).to_string(index=False))
        V.to_json(HERE / "results" / f"context_verdict_{tag}.json", orient="records", indent=1, default_handler=str)
        A.to_csv(HERE / "results" / f"context_accounts_{tag}.csv", index=False)
    return V


def masks_of(T):
    e = T["entry_time"]
    return {"D": (e < D_END).to_numpy(), "R": ((e >= D_END) & (e < P.SPLIT)).to_numpy(),
            "H": ((e >= P.SPLIT) & (e < P.END)).to_numpy()}


def run_census():
    pd.set_option("display.width", 250)
    pd.set_option("display.max_rows", 500)
    T = load()
    B = buckets(T)
    M = masks_of(T)
    print(f"{len(T):,} trades; D {M['D'].sum():,}, R {M['R'].sum():,}, H {M['H'].sum():,}; "
          f"strategies D {T[M['D']]['strategy'].nunique()}, R {T[M['R']]['strategy'].nunique()}, H {T[M['H']]['strategy'].nunique()}")
    print("share of trades with the feature undefined (%):\n" + (100 * B.isna().mean()).round(1).to_string())
    C = census(T, B, M)
    C.to_csv(HERE / "results" / "context_census.csv", index=False)
    wide = C.pivot_table(index=["feature", "bucket"], columns="period", values=["strategies", "better", "median_diff", "p_two"])
    wide.columns = [f"{a}_{b}" for a, b in wide.columns]
    cols = [f"{a}_{p}" for p in "DRH" for a in ("better", "strategies", "median_diff", "p_two")]
    print("\nEvery bucket: strategies doing better inside / measurable, median difference (R), sign-test p\n"
          + wide.reindex(B.columns, level=0)[cols].round(3).to_string())
    K = kept_patterns(C)
    h = C[C["period"] == "H"].set_index(["feature", "bucket"])
    K = K.join(h[["strategies", "better", "median_diff", "p_up", "p_down"]].add_suffix("_H"))
    # second reading on FTMO bars (H2), then the filtered accounts
    v0 = accounts(T, np.ones(len(T), bool), "baseline")
    s1 = score_of(B, K)
    P.use_ftmo()
    T2 = load()
    B2 = buckets(T2)
    e2 = T2["entry_time"]
    h2 = (e2 >= P.SPLIT) & (e2 < P.END)
    C2 = census(T2, B2, {"H2": h2.to_numpy()}).set_index(["feature", "bucket"])
    K = K.join(C2[["strategies", "better", "median_diff"]].add_suffix("_H2"))
    K.to_csv(HERE / "results" / "context_kept.csv")
    kc = ["sign", "better_D", "strategies_D", "median_diff_D", "better_R", "strategies_R", "median_diff_R",
          "better_H", "strategies_H", "median_diff_H", "better_H2", "strategies_H2", "median_diff_H2"]
    print(f"\nRecurring patterns kept on D and R: {len(K)} of {len(wide)} buckets (sign +1 = better inside), then read on H and H2\n"
          + (K[kc].round(3).to_string() if len(K) else "none"))
    if not len(K):
        return
    s2 = score_of(B2, K)
    for name, TT, s, m in (("first universe, H", T, s1, M["H"]), ("FTMO bars, H2", T2, s2, h2.to_numpy())):
        x = pd.DataFrame({"score": s[m], "s": TT["strategy"].to_numpy()[m], "rw": TT["rw"].to_numpy()[m]})
        per = x.groupby(["score", "s"])["rw"].mean().groupby("score").agg(["mean", "size"])
        print(f"\nBy score, {name}: trades, mean r over all trades, mean of the strategies' means\n"
              + pd.concat([x.groupby("score")["rw"].agg(["size", "mean"]), per.add_prefix("strategies_")], axis=1).round(3).to_string())
    accounts(T2, s2 > 0, "E2_ftmo")
    P.SPLIT, P.END = pd.Timestamp("2023-11-12"), pd.Timestamp("2026-10-31")     # back to the first universe
    P.SUFFIX = ""
    v1 = accounts(T, s1 > 0, "E1")
    if len(v0) and len(v1):
        print("\nexpectancy after the split, without the filter and with it (strategies with a symbol in both)\n"
              + v0.set_index("strategy")[["trades", "expectancy_r", "p_value"]].join(
                  v1.set_index("strategy")[["trades", "expectancy_r", "p_value"]], lsuffix="_all", rsuffix="_filtered", how="outer").round(3).to_string())


# ── the model: upper bound of what context can filter ────────────────────────

def run_model():
    from sklearn.ensemble import HistGradientBoostingRegressor
    pd.set_option("display.width", 250)
    T = load()
    X = T[NUM + ["tgt_r"]].astype(float)
    X["strategy"], X["symbol"] = T["strategy"].astype("category"), T["symbol"].astype("category")
    pred, rw = np.full(len(T), np.nan), T["rw"].to_numpy()
    for y in range(2016, P.END.year + 1):
        a, b = pd.Timestamp(f"{y}-01-01"), pd.Timestamp(f"{y + 1}-01-01")
        tr, te = (T["exit_time"] < a).to_numpy(), ((T["entry_time"] >= a) & (T["entry_time"] < b)).to_numpy()
        assert T["exit_time"][tr].max() < a
        s = T["strategy"][tr]
        m = HistGradientBoostingRegressor(learning_rate=0.05, max_iter=300, max_leaf_nodes=31, min_samples_leaf=200,
                                          l2_regularization=1.0, early_stopping=False, random_state=0,
                                          categorical_features="from_dtype")
        m.fit(X[tr], rw[tr], sample_weight=1 / np.sqrt(s.map(s.value_counts()).to_numpy(float)))
        pred[te] = m.predict(X[te])
        print(f"{y}: fitted on {tr.sum():,} trades, {te.sum():,} predicted, {int((pred[te] > 0).sum()):,} taken, "
              f"r of the taken {rw[te][pred[te] > 0].mean() if (pred[te] > 0).any() else float('nan'):+.3f}, of all {rw[te].mean():+.3f}", flush=True)
    T["pred"] = pred
    T[["strategy", "symbol", "entry_time", "pred"]].to_pickle(HERE / "data" / "patterns_model_pred.pkl")
    x = T[T["pred"].notna()].copy()
    x["decile"] = pd.qcut(x["pred"], 10, labels=False, duplicates="drop")
    x["period"] = np.where(x["entry_time"] < P.SPLIT, "2016 to 2023-11", "H")
    dec = x.groupby(["period", "decile"]).agg(trades=("rw", "size"), predicted=("pred", "mean"), realised=("rw", "mean"),
                                              realised_raw=("r", "mean"))
    per = x.groupby(["period", "decile", "strategy"])["rw"].mean().groupby(["period", "decile"]).mean()
    dec["mean_of_strategy_means"] = per
    dec.to_csv(HERE / "results" / "model_deciles.csv")
    print("\nRealised r by decile of the out-of-sample prediction\n" + dec.round(3).to_string())
    rows = []
    for per_name, g in x.groupby("period"):
        for sname, gs in g.groupby("strategy"):
            tk = gs[gs["pred"] > 0]
            if len(tk) >= 30 and len(gs) - len(tk) >= 30:
                rows.append({"period": per_name, "strategy": sname, "all": gs["rw"].mean(), "taken": tk["rw"].mean(),
                             "trades_all": len(gs), "trades_taken": len(tk)})
    R = pd.DataFrame(rows)
    R.to_csv(HERE / "results" / "model_by_strategy.csv", index=False)
    for per_name, g in R.groupby("period"):
        k, n = int((g["taken"] > g["all"]).sum()), len(g)
        print(f"{per_name}: the trades taken do better than all the strategy's trades for {k} of {n} strategies "
              f"(sign test p {stats.binomtest(k, n).pvalue:.3f}); taken and still losing: {int((g['taken'] <= 0).sum())}")
    print(R[R["period"] == "H"].round(3).to_string(index=False))
    accounts(T, (T["pred"] > 0).to_numpy(), "E3_model", sel_from=pd.Timestamp("2016-01-01"))


# ── the clock of the market ──────────────────────────────────────────────────

def hourly(m):
    key = m.day_id * 24 + m.hour
    first = np.r_[0, np.flatnonzero(np.diff(key)) + 1]
    return m.t[first], m.hour[first], 1e4 * np.log(m.c[np.r_[first[1:], m.n] - 1] / m.o[first])


def cells_of(t, key, ret, spans):
    rows = []
    for per, (a, b) in spans.items():
        use = np.asarray((t >= a) & (t < b))
        g = pd.DataFrame({"k": key[use], "r": ret[use]}).groupby("k")["r"].agg(["mean", "std", "size"])
        rows += [{"period": per, "key": k, "mean_bp": r["mean"], "t": r["mean"] / (r["std"] / np.sqrt(r["size"])), "n": int(r["size"])}
                 for k, r in g.iterrows()]
    return pd.DataFrame(rows)


def kept_cells(c):
    w = c.pivot_table(index=["symbol", "key"], columns="period", values=["mean_bp", "t"])
    w.columns = [f"{a}_{b}" for a, b in w.columns]
    return w, w[(w["t_D"].abs() >= 3) & (np.sign(w["t_R"]) == np.sign(w["t_D"])) & (w["t_R"].abs() >= 2)]


def block_signal(m, h0, d):
    """Entry on the first tradable bar of hour h0 (one a day), stop 1 ATR of the days to yesterday, no target."""
    dd = days(m)
    day = np.searchsorted(dd["first"], np.arange(m.n), side="right") - 1
    atr = np.where(day >= 1, dd["atr"][np.maximum(day - 1, 0)], np.nan)
    return {"entry": np.where((m.hour == h0) & np.isfinite(atr), d, 0).astype(np.int8), "sl": m.o - d * atr, "max_per_day": 1}


def block_trades(m, h0, h1, d):
    sig = block_signal(m, h0, d)
    out = (m.t.normalize() + pd.Timedelta(hours=h1 + 1)).values                 # the open after the block's last hour
    sig["exit_at"] = np.minimum(np.searchsorted(m.t.values, out, side="left"), m.n).astype(np.int64)
    tr = run(m, sig)
    if tr.empty:
        return tr
    e = tr["e"].to_numpy()
    return tr.assign(stress=(0.5 * m.spread[e] + m.slip) / tr["risk"], cost_bp=1e4 * (m.spread[e] + m.slip + m.comm_px) / tr["entry"],
                     gross_bp=1e4 * tr["dir"] * (tr["exit"] - tr["entry"]) / tr["entry"])


def run_clock():
    pd.set_option("display.width", 250)
    pd.set_option("display.max_rows", 300)
    spans = {"D": (pd.Timestamp("2012-01-01"), D_END), "R": (D_END, P.SPLIT), "H": (P.SPLIT, P.END)}
    hours, wdays, markets = [], [], {}
    for sym in P.SYMS:
        m = markets[sym] = Market(sym)
        t, h, ret = hourly(m)
        hours.append(cells_of(t, h, ret, spans).assign(symbol=sym))
        dd = days(m)
        dt = m.t[dd["first"]]
        wdays.append(cells_of(dt[1:], dt.day_of_week.to_numpy()[1:], 1e4 * np.diff(np.log(dd["c"])), spans).assign(symbol=sym))
    Hc, Wc = pd.concat(hours), pd.concat(wdays)
    Hc.to_csv(HERE / "results" / "clock_hours.csv", index=False)
    Wc.to_csv(HERE / "results" / "clock_weekdays.csv", index=False)
    wide, K = kept_cells(Hc)
    print(f"hours: {len(wide)} cells, |t| >= 3 in D: {(wide['t_D'].abs() >= 3).sum()}, kept after R: {len(K)}\n"
          + K.round(2).to_string())
    ww, KW = kept_cells(Wc)
    print(f"\nweekdays (0 = Monday): {len(ww)} cells, |t| >= 3 in D: {(ww['t_D'].abs() >= 3).sum()}, kept after R: {len(KW)}\n"
          + (KW.round(2).to_string() if len(KW) else "none"))
    blocks = []
    for sym, g in K.reset_index().groupby("symbol"):
        cur = None
        for _, r in g.sort_values("key").iterrows():
            d = int(np.sign(r["t_D"]))
            if cur and r["key"] == cur[1] + 1 and d == cur[2]:
                cur[1] = int(r["key"])
            else:
                cur = [int(r["key"]), int(r["key"]), d]
                blocks.append((sym, cur))
    sr_std = json.load(open(HERE / "results" / "phase4_meta.json"))["sr_std_daily"]
    rows = []
    for sym, (h0, h1, d) in blocks:
        tr = block_trades(markets[sym], h0, h1, d)
        tk = tr[(tr["entry_time"] >= P.SPLIT) & (tr["entry_time"] < P.END)]
        v = P.verdict_of(f"{sym} {h0:02d}-{h1 + 1:02d} {'long' if d > 0 else 'short'}", tk, len(blocks), TRIALS + len(blocks), sr_std)
        before = tr[tr["entry_time"] < P.SPLIT]
        f2 = block_trades(Market(sym, tf="M15MT5"), h0, h1, d)
        f2 = f2[(f2["entry_time"] >= pd.Timestamp("2024-11-18")) & (f2["entry_time"] < pd.Timestamp("2026-11-07"))]
        rows.append({**v, "gross_bp_H": tk["gross_bp"].mean(), "cost_bp_H": tk["cost_bp"].mean(),
                     "expectancy_before": before["r"].mean(), "trades_per_month": len(tk) / ((P.END - P.SPLIT).days / 30.44),
                     "r_per_month": tk["r"].sum() / ((P.END - P.SPLIT).days / 30.44),
                     "ftmo_bars_H2_expectancy": f2["r"].mean() if len(f2) else np.nan, "ftmo_bars_H2_trades": len(f2)})
    R = pd.DataFrame(rows)
    R.to_json(HERE / "results" / "clock_blocks.json", orient="records", indent=1, default_handler=str)
    if len(R):
        rc = ["strategy", "trades", "expectancy_before", "expectancy_r", "p_value", "halves", "expectancy_costs_up", "gross_bp_H",
              "cost_bp_H", "r_per_month", "ftmo_bars_H2_expectancy", "ftmo_bars_H2_trades", "verdict"]
        print(f"\n{len(blocks)} blocks traded on H (stop 1 ATR, engine costs); Bonferroni p < {0.05 / len(blocks):.4f}\n"
              + R[rc].round(3).to_string(index=False))


# ── where the R goes, and the hindsight ceiling ──────────────────────────────

def run_where():
    pd.set_option("display.width", 250)
    pd.set_option("display.max_rows", 300)
    T = load()
    g = T.groupby("strategy").agg(family=("family", "first"), trades=("r", "size"), net_r=("r", "mean"), cost_r=("cost", "mean"),
                                  cost_median=("cost", "median"), first=("entry_time", "min"), last=("entry_time", "max"))
    months = (g["last"] - g["first"]).dt.days / 30.44
    g["before_costs_r"] = g["net_r"] + g["cost_r"]
    g["trades_per_month"], g["net_r_per_month"] = g["trades"] / months, g["trades"] * g["net_r"] / months
    g = g.drop(columns=["first", "last"]).sort_values("net_r_per_month", ascending=False)
    g.to_csv(HERE / "results" / "where_r_goes.csv")
    print("Per strategy, all its symbols together, no position rule (cost = spread + slippage + commission at the entry, in R)\n"
          + g.round(3).to_string())
    print(f"\nstrategies with net r > 0: {(g['net_r'] > 0).sum()} of {len(g)}; before costs > 0: {(g['before_costs_r'] > 0).sum()}; "
          f"median cost {g['cost_r'].median():.3f} R; best net R per month {g['net_r_per_month'].max():.2f} (20 needed at 1 % risk)")
    # hindsight ceiling on H: the best strategy-symbol, alone or inside one bucket, chosen knowing H
    h = masks_of(T)["H"]
    Th, Bh = T[h], buckets(T)[h]
    mo = (P.END - P.SPLIT).days / 30.44
    rows = [Th.groupby(["strategy", "symbol"])["r"].agg(["sum", "size", "mean"]).reset_index().assign(feature="(none)", bucket="")]
    for feat in Bh.columns:
        x = Th.assign(bucket=Bh[feat].to_numpy())
        rows.append(x[x["bucket"].notna()].groupby(["strategy", "symbol", "bucket"])["r"].agg(["sum", "size", "mean"]).reset_index().assign(feature=feat))
    Cg = pd.concat(rows)
    Cg = Cg[Cg["size"] >= 30].assign(r_per_month=lambda z: z["sum"] / mo, trades_per_month=lambda z: z["size"] / mo)
    Cg = Cg.sort_values("r_per_month", ascending=False)
    Cg.head(200).to_csv(HERE / "results" / "ceiling.csv", index=False)
    cc = ["strategy", "symbol", "feature", "bucket", "size", "mean", "trades_per_month", "r_per_month"]
    print(f"\nHindsight ceiling on H ({len(Cg):,} strategy-symbol-bucket cells with >= 30 trades): best R per month, chosen knowing H\n"
          + Cg[cc].head(15).round(3).to_string(index=False))
    print("without JUAN_SWING_FIB (point-sized stops):\n" + Cg[Cg["strategy"] != "JUAN_SWING_FIB"][cc].head(15).round(3).to_string(index=False))


# ── reading aids, added after the results (PLAN.md: description only) ────────

def run_extra():
    pd.set_option("display.width", 250)
    pd.set_option("display.max_rows", 300)
    T = load()
    B, M = buckets(T), masks_of(T)
    # 1) is "long beats short" / "with the 200-day trend" the drift of indices and metals? the same census inside each asset class
    rows = []
    for asset in ("fx", "metal", "index"):
        a = (B["asset"] == asset).to_numpy()
        c = census(T[a].reset_index(drop=True), B[a][["side", "trend200"]].reset_index(drop=True), {k: v[a] for k, v in M.items()})
        rows.append(c[c["bucket"].isin(["long", "with"])].assign(asset=asset))
    c = pd.concat(rows)
    print("long vs short, with vs against the 200-day trend, inside each asset class (strategies better inside / measurable, median difference)\n"
          + c.assign(cell=[f"{k}/{n} {d:+.3f}" for k, n, d in zip(c["better"], c["strategies"], c["median_diff"])])
          .pivot_table(index=["bucket", "asset"], columns="period", values="cell", aggfunc="first")[["D", "R", "H"]].to_string())
    # 2) do the kept buckets simply hold cheaper trades (cost in R)? strategies whose mean cost is lower inside the bucket
    out = []
    for feat, bucket in (("vol", "high"), ("day_used", "over 0.8"), ("agree", "2+"), ("place20", "low third"), ("trend200", "with"), ("side", "long")):
        x = pd.DataFrame({"s": T["strategy"], "in": (B[feat] == bucket).to_numpy(), "cost": T["cost"], "ok": B[feat].notna().to_numpy()})
        g = x[x["ok"]].groupby(["s", "in"])["cost"].agg(["mean", "size"]).unstack()
        g = g[(g[("size", True)] >= 30) & (g[("size", False)] >= 30)]
        out.append({"bucket": f"{feat} = {bucket}", "strategies": len(g), "cheaper_inside": int((g[("mean", True)] < g[("mean", False)]).sum()),
                    "median_cost_inside": g[("mean", True)].median(), "median_cost_outside": g[("mean", False)].median()})
    print("\ncost in R inside and outside the kept buckets\n" + pd.DataFrame(out).round(3).to_string(index=False))
    # 3) the bot's strategies on H without their dear trades (cost >= 0.10 R)
    h = T[M["H"] & (T["family"] == "bot").to_numpy()]
    mo = (P.END - P.SPLIT).days / 30.44
    g = h.groupby("strategy").agg(trades=("r", "size"), mean_r=("r", "mean"), r_per_month=("r", lambda x: x.sum() / mo))
    k = h[h["cost"] < 0.10].groupby("strategy").agg(trades_kept=("r", "size"), mean_r_kept=("r", "mean"), r_per_month_kept=("r", lambda x: x.sum() / mo))
    g = g.join(k).fillna({"trades_kept": 0, "r_per_month_kept": 0.0})
    g.to_csv(HERE / "results" / "context_cost_guard.csv")
    print(f"\nthe bot's strategies on H, all trades and without those costing 0.10 R or more (all symbols, no position rule)\n{g.round(3).to_string()}"
          f"\ntotal R per month: {g['r_per_month'].sum():.1f} -> {g['r_per_month_kept'].sum():.1f}; still losing with the guard: "
          f"{int((g['mean_r_kept'] <= 0).sum())} of {int(g['mean_r_kept'].notna().sum())}")
    # 4) the best account of this study (E3, all chosen pairs together) at several risks per trade, FTMO rules
    T["pred"] = pd.read_pickle(HERE / "data" / "patterns_model_pred.pkl")["pred"].to_numpy()
    cand = candidates(T, (T["pred"] > 0).to_numpy(), pd.Timestamp("2016-01-01"))[3]
    rows = []
    for risk in (0.5, 1.0, 2.0, 3.0, 5.0, 10.0):
        P.RISK = risk
        tk, _, status, bal = P.account(cand, ftmo=True)
        free = P.account(cand, ftmo=False)[0]
        last = tk["entry_time"].max() if len(tk) else cand["entry_time"].min()      # no trade taken: stopped at the first one
        rows.append({"risk_pct": risk, "ftmo_status": status, "trades_before_stop": len(tk), "last_entry": last,
                     "balance_at_stop_pct": bal, "months_run": (last - P.SPLIT).days / 30.44,
                     "needed_r_per_month_for_20pct": 20 / risk, "measured_r_per_month_no_limit": free["r"].sum() / mo})
    P.RISK = 1.0
    print("\nE3, all chosen pairs in one account, by risk per trade (kill switch 4 % / 8 %, open excursions added together)\n"
          + pd.DataFrame(rows).round(2).to_string(index=False))


# ── checks ───────────────────────────────────────────────────────────────────

def check():
    # hand cases: losses in a row use only trades closed before the entry; the crowd only earlier entries
    T0 = pd.Timestamp("2024-03-04 10:00")
    h = lambda x: T0 + pd.Timedelta(hours=x)                                          # noqa: E731
    t = pd.DataFrame({"strategy": ["a", "a", "a", "a", "b", "b"], "symbol": "X", "d": np.array([1, 1, 1, 1, 1, -1], np.int8),
                      "entry_time": [h(0), h(2), h(4), h(5), h(3), h(4.5)], "exit_time": [h(1), h(3), h(6), h(7), h(3.5), h(5)],
                      "r": [1.0, -1.0, -1.0, 1.0, 1.0, 1.0]})
    assert np.array_equal(loss_runs(t)[:4], [np.nan, 0, 1, 1], equal_nan=True), loss_runs(t)   # the 4th: 3rd still open
    ag, op = crowd(t)
    assert list(ag) == [0, 0, 1, 1, 1, 0] and list(op) == [0, 0, 0, 1, 0, 1], (ag, op)
    # no look-ahead: distort every bar from the entry bar on, the bar-based features must not move
    cols = [c for c in NUM if c not in ("after", "agree", "oppose")]
    for sym, tf, files in (("EURUSD", "M15", ("bollinger_mr", "ema_stoch", "VWAP_REVERSAL")), ("US100", "M15", ("ibs", "orb5", "ny_orb"))):
        m = Market(sym, tf=tf)
        t = pd.concat([pd.read_pickle(HERE / "data" / "portfolio" / f"{n}__{sym}.pkl")[KEEP] for n in files], ignore_index=True)
        t = t.sample(60, random_state=1).reset_index(drop=True)
        F = context(m, t)
        for k in range(len(t)):
            one = t.iloc[[k]].reset_index(drop=True)
            i = np.searchsorted(m.t.values, one["entry_time"].to_numpy().astype("datetime64[ns]"), side="right")[0] - 1
            m2 = copy.copy(m)
            for a in "ohlc":
                v = getattr(m, a).copy()
                v[i:] *= 1.37
                setattr(m2, a, v)
            G = context(m2, one)
            assert np.allclose(F.loc[k, cols].to_numpy(float), G.loc[0, cols].to_numpy(float), equal_nan=True, rtol=1e-12), (sym, k)
        print(f"no look-ahead on 60 trades of {sym}: {F[cols].notna().all(axis=1).sum()} fully defined")
    print("pattern checks ok")


if __name__ == "__main__":
    if "--ftmo" in sys.argv:
        P.use_ftmo()
    {"--features": features, "--check": check, "--where": run_where, "--census": run_census, "--model": run_model,
     "--clock": run_clock, "--extra": run_extra}[next(a for a in sys.argv[1:] if a != "--ftmo")]()

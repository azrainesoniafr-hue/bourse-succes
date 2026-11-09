"""Part A: every strategy by market regime and by year, and the pre-registered regime filter out of sample.

Bot strategies: trades of extract_bot.py, R as the validator computes it (its costs).
Research strategies: the 15 rules of the 2026-11-08 study at their published defaults, R of its engine.
    python regimes.py   -> results/regime_pairs.csv, regime_years.csv, regime_summary.json, charts
"""
import json
import sys

import matplotlib
import numpy as np
import pandas as pd
from scipy import stats

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

import common  # noqa: E402
from analysis import default_combo, load_trades  # noqa: E402

RES = common.HERE / "results"
TRENDS = ["bull", "bear", "transition"]
VOLS = ["high", "low"]
N_PERM = 1000
MIN_REGIME_TRADES = 30
MIN_IS_TRADES = 100
RNG = np.random.default_rng(20261109)
RESEARCH = ["silver_bullet", "turtle_soup", "asian_breakout", "ny_orb", "nr7", "williams_vb", "ema_cross_adx",
            "holy_grail", "donchian", "supertrend", "rsi2", "bollinger_mr", "ibs", "night_mr", "ttm_squeeze"]
RESEARCH_SYMBOLS = ["EURUSD", "GBPUSD", "USDJPY", "GBPJPY", "XAUUSD", "US100", "US500"]


def month_shuffles(days, labels, n):
    """n relabellings of the days (sorted): calendar months permuted, each day takes the label at its position
    in the month it is sent to (clipped to that month's length)."""
    mi = pd.factorize(days.to_period("M"))[0]
    starts = np.flatnonzero(np.r_[True, mi[1:] != mi[:-1]])
    lens = np.diff(np.r_[starts, len(mi)])
    pos = np.arange(len(mi)) - starts[mi]
    lab = np.asarray(labels)
    out = []
    for _ in range(n):
        src = RNG.permutation(len(starts))[mi]
        out.append(lab[starts[src] + np.minimum(pos, lens[src] - 1)])
    return out


def self_check():
    days = pd.bdate_range("2015-01-01", "2020-12-31")
    lab = np.where((days.year % 2) == 0, "bull", "bear")
    sh = month_shuffles(days, lab, 5)
    assert all(len(x) == len(days) and set(x) <= {"bull", "bear"} for x in sh)
    assert all((x[:20] == x[0]).all() for x in sh)   # a month moves as a block
    rng = np.random.default_rng(1)
    k = rng.integers(0, len(days), 600)
    g = lab[k]
    r_sig = np.where(g == "bull", 0.5, -0.5) + rng.normal(0, 1, 600)
    r_noise = rng.normal(0, 1, 600)
    def p(r):
        obs = between_ss(r, g)
        return np.mean([between_ss(r, s[k]) >= obs for s in month_shuffles(days, lab, 300)])
    assert p(r_sig) < 0.01 and p(r_noise) > 0.01, (p(r_sig), p(r_noise))
    print("regimes checks ok")


def between_ss(r, g):
    mu = r.mean()
    s = 0.0
    for k in TRENDS:
        x = r[g == k]
        if len(x):
            s += len(x) * (x.mean() - mu) ** 2
    return s


def pair_rows(strategy, family, sym, tr, reg, is_, oos):
    tr = tr.copy()
    lab = common.label(tr["signal_time"], reg)
    tr["trend"], tr["vol"] = lab["trend"].to_numpy(), lab["vol"].to_numpy()
    t = tr["signal_time"]
    isd = tr[(t >= is_[0]) & (t < is_[1])]
    ood = tr[(t >= oos[0]) & (t < oos[1])]
    row = {"strategy": strategy, "family": family, "symbol": sym, "is_trades": len(isd), "oos_trades": len(ood),
           "is_exp": isd["r"].mean() if len(isd) else np.nan, "oos_exp": ood["r"].mean() if len(ood) else np.nan,
           "is_net": isd["r"].sum(), "oos_net": ood["r"].sum(), "unlabelled": int(tr["trend"].isna().sum())}
    for per, d in (("is", isd), ("oos", ood)):
        for k in TRENDS:
            x = d.loc[d["trend"] == k, "r"]
            row[f"{per}_{k}_n"], row[f"{per}_{k}_exp"] = len(x), x.mean() if len(x) else np.nan
        for k in VOLS:
            x = d.loc[d["vol"] == k, "r"]
            row[f"{per}_vol_{k}_n"], row[f"{per}_vol_{k}_exp"] = len(x), x.mean() if len(x) else np.nan
    kept = [k for k in TRENDS if row[f"is_{k}_n"] >= MIN_REGIME_TRADES and row[f"is_{k}_exp"] > 0]
    row["kept"] = "+".join(kept) if kept else "none"
    row["filter_changes"] = len(kept) < 3
    f = ood[ood["trend"].isin(kept)]
    row["oos_filtered_trades"], row["oos_filtered_net"] = len(f), f["r"].sum()
    row["oos_filtered_exp"] = f["r"].mean() if len(f) else np.nan
    # is the in-sample gap between trend regimes more than calendar noise
    lab_is = isd.dropna(subset=["trend"])
    if len(lab_is) >= MIN_IS_TRADES:
        days = reg.index[reg["trend"].notna()]
        dmap = pd.Series(np.arange(len(days)), index=days)
        k = dmap.reindex(lab_is["signal_time"].dt.normalize()).to_numpy()
        ok = ~np.isnan(k)
        r = lab_is["r"].to_numpy()[ok]
        k = k[ok].astype(int)
        obs = between_ss(r, lab_is["trend"].to_numpy()[ok])
        null = [between_ss(r, s[k]) for s in month_shuffles(pd.DatetimeIndex(days), reg.loc[days, "trend"].to_numpy(), N_PERM)]
        row["is_regime_gap_p"] = (1 + sum(x >= obs for x in null)) / (N_PERM + 1)
    else:
        row["is_regime_gap_p"] = np.nan
    years = tr.groupby(t.dt.year)["r"].agg(["count", "mean", "sum"]).reset_index()
    years.columns = ["year", "trades", "exp", "net"]
    years.insert(0, "symbol", sym)
    years.insert(0, "strategy", strategy)
    days = reg.index[reg["trend"].notna()]
    k = pd.Series(np.arange(len(days)), index=days).reindex(t.dt.normalize()).to_numpy()
    rec = {"sym": sym, "k": np.nan_to_num(k, nan=-1).astype(int), "r": tr["r"].to_numpy(),
           "is": ((t >= is_[0]) & (t < is_[1])).to_numpy(), "oos": ((t >= oos[0]) & (t < oos[1])).to_numpy()}
    return row, years, rec


def main():
    RES.mkdir(exist_ok=True)
    (RES / "charts").mkdir(exist_ok=True)
    regs = {}
    rows, years, recs = [], [], []
    for name, sym in common.bot_pairs():
        tr = common.load_bot(name, sym)
        if tr is None or len(tr) == 0:
            continue
        rs = common.BOT_TO_RESEARCH[sym]
        if rs not in regs:
            regs[rs] = common.regimes(common.market(rs))
        tr = tr.dropna(subset=["r"])
        row, y, rec = pair_rows(name, "bot", rs, tr, regs[rs], common.BOT_IS, common.BOT_OOS)
        recs.append(("bot", rec))
        rows.append(row)
        years.append(y)
        print(f"bot {name} {rs}: {len(tr)} trades, kept {row['kept']}, p {row['is_regime_gap_p']}", flush=True)
    for name in RESEARCH:
        c = default_combo(name)
        for sym in RESEARCH_SYMBOLS:
            tr = load_trades(name, sym)
            tr = tr[tr["combo"] == c].copy()
            tr["signal_time"] = tr["entry_time"] - pd.Timedelta(minutes=15)   # decided on the bar before the fill
            if sym not in regs:
                regs[sym] = common.regimes(common.market(sym))
            row, y, rec = pair_rows(name, "research", sym, tr, regs[sym], common.RES_IS, common.RES_OOS)
            recs.append(("research", rec))
            rows.append(row)
            years.append(y)
            print(f"research {name} {sym}: {len(tr)} trades, kept {row['kept']}, p {row['is_regime_gap_p']}", flush=True)
    df = pd.DataFrame(rows)
    df.to_csv(RES / "regime_pairs.csv", index=False)
    pd.concat(years).to_csv(RES / "regime_years.csv", index=False)
    summary = {}
    for fam in ("bot", "research", "all"):
        d = df if fam == "all" else df[df["family"] == fam]
        d = d[(d["is_trades"] >= MIN_IS_TRADES) & d["filter_changes"] & (d["oos_trades"] > 0)]
        skipped = d[d["kept"] == "none"]
        d = d[(d["kept"] != "none") & (d["oos_filtered_trades"] > 0)]
        # per pair: expectancy of the trades the filter keeps minus that of all the pair's trades, out of sample.
        # Not the change of total R: when a strategy loses, dropping any trades at random raises its total.
        gain = d["oos_filtered_exp"] - d["oos_exp"]
        wins = int((gain > 0).sum())
        losses = int((gain < 0).sum())
        p = stats.binomtest(wins, wins + losses, 0.5, alternative="greater").pvalue if wins + losses else 1.0
        pp = df[df["family"] == fam]["is_regime_gap_p"].dropna() if fam != "all" else df["is_regime_gap_p"].dropna()
        summary[fam] = {"pairs_changed_by_filter": int(len(d)), "pairs_better_oos": wins, "pairs_worse_oos": losses,
                        "sign_test_p": float(p), "median_gain_r_per_trade": float(gain.median()) if len(d) else None,
                        "oos_net_unfiltered": float(d["oos_net"].sum()), "oos_net_filtered": float(d["oos_filtered_net"].sum()),
                        "oos_exp_unfiltered_pooled": float(d["oos_net"].sum() / d["oos_trades"].sum()) if len(d) else None,
                        "oos_exp_filtered_pooled": float(d["oos_filtered_net"].sum() / d["oos_filtered_trades"].sum()) if len(d) else None,
                        "pairs_not_traded": int(len(skipped)), "oos_net_of_pairs_not_traded": float(skipped["oos_net"].sum()),
                        "pairs_tested_gap": int(len(pp)), "gap_p_below_005": int((pp < 0.05).sum()),
                        "expected_by_chance": round(0.05 * len(pp), 1)}
        verdict = (summary[fam]["median_gain_r_per_trade"] or 0) > 0 and \
            summary[fam]["oos_net_filtered"] > summary[fam]["oos_net_unfiltered"] and p < 0.05
        summary[fam]["regimes_help"] = bool(verdict)
    # added after the first trial run (not pre-registered): the same filter rule with regime labels shuffled by
    # calendar month, so the dependence between pairs (same strategy, same years) is kept in the null
    null = shuffle_null(recs, regs, N_NULL)
    for fam in ("bot", "research", "all"):
        obs = summary[fam]["median_gain_r_per_trade"]
        x = np.array([v for v in null[fam] if np.isfinite(v)])
        summary[fam]["shuffle_null_median_gain_mean"] = float(x.mean()) if len(x) else None
        summary[fam]["shuffle_null_p"] = float((1 + (x >= obs).sum()) / (len(x) + 1)) if len(x) and obs is not None else None
    json.dump(summary, open(RES / "regime_summary.json", "w"), indent=1)
    print(json.dumps(summary, indent=1))
    chart(df)


CODE = {"bull": 0, "bear": 1, "transition": 2}
N_NULL = 300


def shuffle_null(recs, regs, n):
    """Median over pairs of the out-of-sample gain per trade of the filter, under n month shuffles of the labels."""
    sh = {}
    for sym, reg in regs.items():
        days = reg.index[reg["trend"].notna()]
        codes = reg.loc[days, "trend"].map(CODE).to_numpy()
        sh[sym] = np.array(month_shuffles(pd.DatetimeIndex(days), codes, n), dtype=np.int64)
    out = {"bot": [], "research": [], "all": []}
    for j in range(n):
        gains = {"bot": [], "research": []}
        for fam, rec in recs:
            if rec["is"].sum() < MIN_IS_TRADES:
                continue
            ok = rec["k"] >= 0
            lab = np.full(len(rec["k"]), -1)
            lab[ok] = sh[rec["sym"]][j][rec["k"][ok]]
            r_is, l_is = rec["r"][rec["is"] & ok], lab[rec["is"] & ok]
            cnt = np.bincount(l_is, minlength=3)
            mean = np.bincount(l_is, weights=r_is, minlength=3) / np.maximum(cnt, 1)
            kept = (cnt >= MIN_REGIME_TRADES) & (mean > 0)
            if kept.all() or not kept.any():
                continue
            r_o, l_o = rec["r"][rec["oos"]], lab[rec["oos"]]
            if len(r_o) == 0:
                continue
            sel = np.isin(l_o, np.flatnonzero(kept))
            if sel.any():
                gains[fam].append(r_o[sel].mean() - r_o.mean())
        out["bot"].append(np.median(gains["bot"]) if gains["bot"] else np.nan)
        out["research"].append(np.median(gains["research"]) if gains["research"] else np.nan)
        allg = gains["bot"] + gains["research"]
        out["all"].append(np.median(allg) if allg else np.nan)
    return out


def chart(df):
    d = df[df["is_trades"] + df["oos_trades"] >= 200].copy()
    d["label"] = d["strategy"] + " " + d["symbol"]
    cols = [f"{p}_{k}_exp" for p in ("is", "oos") for k in TRENDS]
    d = d.sort_values(["family", "strategy", "symbol"])
    show = d[cols].to_numpy(dtype=float)
    n = len(d)
    fig, ax = plt.subplots(figsize=(8, max(6, n * 0.14)))
    lim = 0.4
    im = ax.imshow(np.clip(show, -lim, lim), aspect="auto", cmap="RdBu", vmin=-lim, vmax=lim)
    ax.set_xticks(range(6))
    ax.set_xticklabels(["IS haussier", "IS baissier", "IS transition", "OOS haussier", "OOS baissier", "OOS transition"],
                       fontsize=7, rotation=30)
    ax.set_yticks(range(n))
    ax.set_yticklabels(d["label"], fontsize=4)
    ax.axvline(2.5, color="k", lw=0.8)
    fig.colorbar(im, ax=ax, label="espérance par trade (R), bornée à ±0,4")
    ax.set_title("Espérance par régime de tendance, avant (IS) et après (OOS)", fontsize=9)
    fig.tight_layout()
    fig.savefig(RES / "charts" / "regime_heatmap.png", dpi=110)
    plt.close(fig)


if __name__ == "__main__":
    self_check()
    if "--check" not in sys.argv:
        main()

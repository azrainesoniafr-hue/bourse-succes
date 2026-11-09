"""SMC_ICT_BEST alone (owner, 2026-11-09: "juste SMC ICT, c'était la meilleure"). Added after the study's
results, descriptive: how it was tuned in December 2025, then the bot's own trades 2020-2026 (validator costs:
spread, slippage, commission, swap) by half-year, trend regime, side and symbol.
    python exits_run.py SMC_ICT_BEST, then
    python smc_focus.py   -> results/SMC_ICT.md, smc_tuning_history.csv, smc_halfyears.csv, smc_regimes.csv, charts/smc_equity.png
"""
import glob
import json

import matplotlib
import numpy as np
import pandas as pd

import common

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

NAME = "SMC_ICT_BEST"
RES = common.HERE / "results"
OLD = common.HERE.parent.parent / "backtest-data"
TUNE = (pd.Timestamp("2025-07-01"), pd.Timestamp("2025-12-13"))   # period of the December 2025 runs
FORWARD = (pd.Timestamp("2026-03-15"), pd.Timestamp("2026-10-31"))  # SYMBOL_CONFIGS unchanged since the 2026-03-14 commit
RNG = np.random.default_rng(2026)
FRT = {"bull": "haussier", "bear": "baissier", "transition": "transition"}


def tuning_history():
    """The SMC_ICT_BEST result files written on 2025-12-23/24, in order: period, symbols, sum of % per symbol."""
    rows = []
    for f in sorted(glob.glob(str(OLD / "SMC_ICT_BEST_backtest_2025122*.json"))) + sorted(glob.glob(str(OLD / "ALL_SYMBOLS_backtest_2025122*.json"))):
        d = json.load(open(f))
        on = {k.split("_")[0]: v for k, v in d.items() if v.get("total_trades")}
        times = [str(t.get("entry_time") or t.get("time")) for v in on.values() for t in v["trades"]]
        rows.append({"run": f.split("_backtest_")[1][:-5], "from": min(times)[:10], "to": max(times)[:10],
                     "trades": sum(v["total_trades"] for v in on.values()),
                     "sum_pct": round(sum(v["total_profit_pct"] for v in on.values()), 1),
                     "symbols": ", ".join(f"{k} {v['total_profit_pct']:+.0f}" for k, v in on.items()),
                     "off": ", ".join(k.split("_")[0] for k, v in d.items() if not v.get("total_trades"))})
    return pd.DataFrame(rows)


def trades():
    out = []
    for sym in common.BOT_TO_RESEARCH:
        tr = common.load_bot(NAME, sym)
        if tr is None or tr.empty:
            continue
        rs = common.BOT_TO_RESEARCH[sym]
        lab = common.label(tr["signal_time"], common.regimes(common.market(rs)))
        out.append(tr.assign(symbol=rs, trend=lab["trend"].to_numpy(), vol=lab["vol"].to_numpy()))
    d = pd.concat(out).dropna(subset=["r"]).sort_values("signal_time").reset_index(drop=True)
    t = d["signal_time"]
    d["period"] = np.select([(t >= common.BOT_IS[0]) & (t < common.BOT_IS[1]), (t >= common.BOT_OOS[0]) & (t < common.BOT_OOS[1])],
                            ["IS", "OOS"], "gap")
    d["half"] = t.dt.year.astype(str) + "-S" + np.where(t.dt.month <= 6, "1", "2")
    d["win"] = d["r"] > 0
    return d


def agg(g):
    return pd.Series({"trades": len(g), "win_rate": g["win"].mean(), "exp_r": g["r"].mean(), "net_r": g["r"].sum()})


def month_boot_diff(a, b, n=2000):
    """Bootstrap by calendar month of the difference of mean R (a minus b): share of draws <= 0 and a 90 % interval."""
    ma, mb = a.groupby(a["signal_time"].dt.to_period("M"))["r"], b.groupby(b["signal_time"].dt.to_period("M"))["r"]
    sa, ca = ma.sum().to_numpy(), ma.count().to_numpy()
    sb, cb = mb.sum().to_numpy(), mb.count().to_numpy()
    ia, ib = RNG.integers(0, len(sa), (n, len(sa))), RNG.integers(0, len(sb), (n, len(sb)))
    diff = sa[ia].sum(1) / ca[ia].sum(1) - sb[ib].sum(1) / cb[ib].sum(1)
    return float((diff <= 0).mean()), float(np.quantile(diff, 0.05)), float(np.quantile(diff, 0.95))


def main():
    hist = tuning_history()
    hist.to_csv(RES / "smc_tuning_history.csv", index=False)
    d = trades()
    half = d.groupby("half").apply(agg, include_groups=False)
    half = half.join(d.pivot_table(index="half", columns="symbol", values="r", aggfunc="sum"))
    half.to_csv(RES / "smc_halfyears.csv")
    rows = []
    for per in ("IS", "OOS"):
        q = d[d["period"] == per]
        for key in ("trend", "vol"):
            for k, g in q.groupby(key):
                rows.append({"period": per, "split": key, "regime": k, "side": "all", **agg(g)})
                for side, gs in g.groupby("side"):
                    rows.append({"period": per, "split": key, "regime": k, "side": side, **agg(gs)})
    reg = pd.DataFrame(rows)
    windows = {"IS 2020-2023": d[d["period"] == "IS"], "OOS 2023-2026": d[d["period"] == "OOS"],
               "tuning window 2025-07/12": d[(d["signal_time"] >= TUNE[0]) & (d["signal_time"] < TUNE[1])],
               "forward 2026-03-15/10-31": d[(d["signal_time"] >= FORWARD[0]) & (d["signal_time"] < FORWARD[1])]}
    win = pd.DataFrame({k: agg(v) for k, v in windows.items()}).T
    tests = {}
    for per in ("IS", "OOS"):
        q = d[(d["period"] == per) & d["trend"].notna()]
        p, lo, hi = month_boot_diff(q[q["trend"] == "bear"], q[q["trend"] != "bear"])
        tests[per] = {"bear_minus_rest_p": p, "ci90": [lo, hi]}
    # self-check: the pooled half-year totals add up to the trade list
    assert abs(half["net_r"].sum() - d["r"].sum()) < 1e-6 and int(half["trades"].sum()) == len(d)
    reg.to_csv(RES / "smc_regimes.csv", index=False)
    json.dump({"windows": win.reset_index().to_dict("records"), "bear_tests": tests,
               "symbols": sorted(d["symbol"].unique()), "trades": len(d)}, open(RES / "smc_summary.json", "w"), indent=1, default=float)

    fig, ax = plt.subplots(figsize=(11, 5))
    for sym, g in d.groupby("symbol"):
        ax.plot(g["signal_time"], g["r"].cumsum(), lw=0.9, label=sym)
    ax.plot(d["signal_time"], d["r"].cumsum(), color="black", lw=2, label="total")
    ax.axvspan(TUNE[0], TUNE[1], color="gold", alpha=0.3, label="réglage déc. 2025")
    ax.axvspan(common.BOT_IS[1], common.BOT_OOS[0], color="grey", alpha=0.2, label="période exclue")
    ax.axhline(0, color="grey", lw=0.6)
    ax.set_title("SMC_ICT_BEST, trades du bot (coûts du validateur), R cumulés")
    ax.set_ylabel("R")
    ax.legend(ncol=4, fontsize=8)
    fig.tight_layout()
    (RES / "charts").mkdir(exist_ok=True)
    fig.savefig(RES / "charts" / "smc_equity.png", dpi=120)
    write_md(hist, win, half, reg, tests, d)
    print(hist.to_string(index=False))
    print(win.round(3).to_string())
    print(half[["trades", "win_rate", "exp_r", "net_r"]].round(3).to_string())
    print(reg[reg["side"] == "all"].round(3).to_string(index=False))
    print(json.dumps(tests, indent=1))


def _t(df):
    """Win rate in whole percent and trade counts as int, for tables.md."""
    df = df.copy()
    if "win_rate" in df:
        df["win_rate"] = (100 * df["win_rate"]).round().astype(int).astype(str) + " %"
    if "trades" in df:
        df["trades"] = df["trades"].astype(int)
    return df.rename(columns={"trades": "Trades", "win_rate": "Gagnants", "exp_r": "Espérance (R)", "net_r": "Total (R)"})


def write_md(hist, win, half, reg, tests, d):
    from tables import fr, md
    ex = pd.read_csv(RES / "exits_pairs_SMC_ICT_BEST.csv")
    exs = json.load(open(RES / "exits_summary_SMC_ICT_BEST.json"))
    grid = pd.read_csv(RES / "exits_grid_SMC_ICT_BEST.csv")
    real = grid[~(grid["target"].isna() & (grid["time"] == 0))]   # settings with a target or a time exit
    per_sym = d.groupby(["symbol", "period"]).apply(agg, include_groups=False)
    isq = d[d["period"] == "IS"]
    kept = {s: [k for k, g in q.groupby("trend") if len(g) >= 30 and g["r"].mean() > 0] for s, q in isq.groupby("symbol")}
    n_kept = sum(bool(v) for v in kept.values())
    oos = d[d["period"] == "OOS"]
    parts = []
    for s, ks in kept.items():
        if ks:
            a, b = isq[(isq["symbol"] == s) & isq["trend"].isin(ks)], oos[(oos["symbol"] == s) & oos["trend"].isin(ks)]
            parts.append(f"{s} en {', '.join(FRT[k] for k in ks)}, {fr(a['r'].mean())} R sur {fr(len(a))} trades en 2020-2023 puis "
                         f"{fr(b['r'].mean()) if len(b) else '–'} R sur {fr(len(b))} trades en 2023-2026")
    kept_txt = " ; ".join(parts) if parts else "aucun"
    w = win["exp_r"]
    one = exs["one_axis_median_change"]
    trend_all = reg[(reg["split"] == "trend") & (reg["side"] == "all")].set_index(["period", "regime"])["exp_r"]
    bear = {p: trend_all[(p, "bear")] for p in ("IS", "OOS")}
    L = ["# SMC_ICT_BEST re-testée, 2026-11-09", "",
         "La « meilleure » stratégie de décembre 2025, telle que le bot la trade aujourd'hui : trades produits par le "
         "simulateur de validation du bot (entrée à l'ouverture suivante, spread, glissement, commission, swap), "
         f"2020-01 à 2026-10, {len(d['symbol'].unique())} symboles, {fr(len(d))} trades.",
         "Analyse ajoutée après les résultats de l'étude régimes / sorties, descriptive. Code : `smc_focus.py`.", "",
         "## En bref", "",
         f"- **Elle perd partout.** Espérance {fr(w['IS 2020-2023'])} R par trade en 2020-2023, {fr(w['OOS 2023-2026'])} R en "
         f"2023-2026. {int((half['exp_r'] < 0).sum())} semestres négatifs sur {len(half)}, "
         f"{int((per_sym['exp_r'] < 0).sum())} paires symbole-période négatives sur {len(per_sym)}.",
         f"- **Sur sa propre période de réglage** (juillet-décembre 2025), le bot fait {fr(w['tuning window 2025-07/12'])} R par "
         f"trade. Sur mars-octobre 2026, jamais vue par les réglages actuels (inchangés depuis le 2026-03-14) : "
         f"{fr(w['forward 2026-03-15/10-31'])} R.",
         f"- **Pas de marché baissier favorable.** En baissier {fr(bear['IS'])} R "
         f"(2020-2023) et {fr(bear['OOS'])} R (2023-2026), "
         f"comme en haussier et en transition. Écart baissier moins le reste : p = {fr(tests['IS']['bear_minus_rest_p'], 2)[1:]} et "
         f"{fr(tests['OOS']['bear_minus_rest_p'], 2)[1:]} (bootstrap par mois), intervalle à 90 % qui contient 0. La règle de filtre "
         f"fixée avant les résultats (garder les régimes positifs en 2020-2023 avec au moins 30 trades) ne garde un régime que "
         f"sur {n_kept} symboles sur {len(kept)} : {kept_txt}.",
         f"- **Les sorties ne la sauvent pas.** Avec un objectif ou une sortie au temps, {fr(100 * (real['oos_exp'] > 0).mean(), 1)[1:]} % des "
         f"{fr(len(real))} réglages gagnent en 2023-2026 et {fr(100 * (real['is_exp'] > 0).mean(), 1)[1:]} % en 2020-2023. Les réglages choisis "
         f"sont presque tous « pas d'objectif, pas de sortie au temps » ({exs['hold_to_stop_chosen']} sur {exs['pairs']}) : la "
         f"position reste ouverte jusqu'au stop, souvent des mois, et le résultat suit la tendance du marché. "
         f"Stop x2 : {fr(one['stop x2']['oos'])} R par trade en médiane, mieux sur {int(round(one['stop x2']['share_oos_better'] * len(ex)))} "
         f"symboles sur {len(ex)}, mais {int((ex['base_oos_exp'] + ex['d_oos::stop x2'] > 0).sum())} symbole positif en 2023-2026.",
         "- **Le bot dit la même chose.** La validation de nuit du 2026-11-09 trouve les mêmes nombres de trades par symbole, un "
         "Sharpe négatif partout, aucun symbole approuvé.", "",
         "## D'où venait le +115 %", "",
         "Les résultats de décembre 2025 sont dans `backtest-data/` (fichiers `SMC_ICT_BEST_backtest_*` et "
         "`ALL_SYMBOLS_backtest_*`). Dans l'ordre où ils ont été écrits :", "",
         md(hist.rename(columns={"run": "Lancement", "from": "Du", "to": "Au", "trades": "Trades", "sum_pct": "Somme des %",
                                 "symbols": "Par symbole (%)", "off": "Coupés"}), 1), "",
         "- Testée d'abord sur 2024 : **-0,7 %** au total sur 5 symboles (XAUUSD -21 %).",
         "- Puis réglée et jugée sur les mêmes 5 mois de 2025 : chaque lancement change des réglages et coupe les symboles "
         "perdants (GBPUSD, puis EURUSD). La somme monte de +35 % à +82 %, puis de +20 % à +78 % sur 8 symboles. "
         "L'en-tête « +115 % sur 6 mois » sort de ce processus : un résultat lu sur les données qui ont servi à régler.",
         "- Ces tests de décembre n'entraient pas comme le bot (ordres limite en repli) et le code de l'époque n'est pas dans "
         "git (historique à partir du 2026-03-14) : je ne peux pas reproduire le +115 %. Les points hauts et bas sont "
         "confirmés avec les 5 bougies qui suivent : calculés sur tout l'historique d'un coup, ils voient le futur. Un correctif "
         "(non daté) coupe les données à la bougie courante (`autism max/LOOKAHEAD_FIX_SUMMARY.md`) ; je ne peux pas vérifier "
         "si les backtests de décembre en ont profité. Une telle fuite ne ferait que flatter le résultat, pas l'inverse.", "",
         "## Par semestre", "", md(_t(half.reset_index().rename(columns={"half": "Semestre"})), 2), "",
         "Colonnes par symbole : total en R.", "",
         "## Par régime de tendance et sens", "",
         md(_t(reg[reg["split"] == "trend"].rename(columns={"period": "Période", "regime": "Régime", "side": "Sens"})
               .drop(columns="split").replace({"bull": "haussier", "bear": "baissier", "all": "tous", "buy": "achat", "sell": "vente",
                                               "IS": "2020-2023", "OOS": "2023-2026"})), 3), "",
         "## Par symbole", "",
         md(_t(per_sym.reset_index().rename(columns={"symbol": "Symbole", "period": "Période"})
               .replace({"IS": "2020-2023", "OOS": "2023-2026", "gap": "exclue"})), 3), "",
         "## Sorties (270 réglages par symbole, choisis sur 2020-2023, lus sur 2023-2026)", "",
         md(ex[["symbol", "base_is_exp", "base_oos_exp", "best_stop", "best_target", "best_mgmt", "best_time", "best_is_exp",
                "best_oos_n", "best_oos_exp"]].assign(best_target=ex["best_target"].map(lambda x: "aucun" if pd.isna(x) else ("propre" if x < 0 else f"{x:g} R")),
                                                       best_mgmt=ex["best_mgmt"].map({0: "aucune", 1: "BE 1R", 2: "trailing 1R"}),
                                                       best_time=ex["best_time"].map(lambda x: "aucune" if x == 0 else f"{x:.0f} barres"),
                                                       best_stop=ex["best_stop"].map(lambda x: f"x{x:g}".replace(".", ",")),
                                                       best_oos_n=ex["best_oos_n"].astype(int))
            .rename(columns={"symbol": "Symbole", "base_is_exp": "Base 2020-2023", "base_oos_exp": "Base 2023-2026", "best_stop": "Stop",
                             "best_target": "Objectif", "best_mgmt": "Gestion", "best_time": "Sortie temps", "best_is_exp": "Choisi 2020-2023",
                             "best_oos_n": "Trades 2023-2026", "best_oos_exp": "Choisi 2023-2026"}), 3), "",
         "Base = la sortie de la stratégie re-simulée avec les coûts du moteur de recherche (un peu plus chers que ceux du "
         "validateur). Un réglage sans objectif ni sortie au temps garde la position jusqu'au stop : peu de trades, résultat "
         "porté par la tendance (US100 en hausse depuis 2023).", "",
         "## Paper trading", "",
         "Quatre comptes paper depuis le 2026-11-06 : SMC_ICT, SMC_ICT_LIQUIDITY, SMC_ICT_BOOST, SMC_ICT_BEST. Les quatre "
         "prennent les mêmes trades (le paramètre `min_confidence` qui les distingue n'est jamais lu). 4 trades chacun au "
         "2026-11-09, tous perdants, -2,3 %. Trop peu pour conclure seul, cohérent avec le backtest.", "",
         "## Limites", "",
         "- Entrées du bot : ouverture de la bougie suivante (le wrapper entre même une bougie en retard, voir "
         "`AUDIT_STRATEGIES.md` 2.18). Une version avec ordres limite en repli, comme en décembre 2025, n'est pas testée ici.",
         "- SMC_ICT, SMC_ICT_LIQUIDITY et SMC_ICT_BOOST ne sont pas ré-extraites : même code, même résultat attendu.",
         "- Régimes calculés sur les clôtures journalières HistData (SMA 50/200), pas sur un indice du dollar ou du marché.", ""]
    (RES / "SMC_ICT.md").write_text("\n".join(L), encoding="utf-8")


if __name__ == "__main__":
    main()

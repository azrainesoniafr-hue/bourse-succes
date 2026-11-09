"""results/REPORT.md in French, from the result files of regimes.py, exits_run.py and the order-flow scripts."""
import json

import numpy as np
import pandas as pd

import common
import orderflow as of
import tables as T
from of_wf import load

RES = common.HERE / "results"


def pct(x):
    return "–" if x is None or not np.isfinite(x) else f"{100 * x:.0f} %"


def p3(x):
    return "–" if x is None or (isinstance(x, float) and not np.isfinite(x)) else f"{x:.3f}".replace(".", ",")


def section_a():
    s = T.load_json("regime_summary.json")
    rp = pd.read_csv(RES / "regime_pairs.csv")
    n = {f: (rp.loc[rp["family"] == f, "strategy"].nunique(), rp.loc[rp["family"] == f, "symbol"].nunique()) for f in ("bot", "research")}
    rows = []
    for fam, lab in (("bot", f"{n['bot'][0]} stratégies du bot, {n['bot'][1]} symboles"),
                     ("research", f"{n['research'][0]} stratégies de l'étude du 08-11, {n['research'][1]} symboles"), ("all", "toutes")):
        x = s[fam]
        rows.append({"groupe": lab, "paires où le filtre change": x["pairs_changed_by_filter"],
                     "mieux / moins bien après": f"{x['pairs_better_oos']} / {x['pairs_worse_oos']}",
                     "gain médian par trade (R)": x["median_gain_r_per_trade"],
                     "p signe": p3(x["sign_test_p"]), "p mélange": p3(x["shuffle_null_p"]),
                     "espérance après, sans / avec filtre": f"{p3(x['oos_exp_unfiltered_pooled'])} / {p3(x['oos_exp_filtered_pooled'])}",
                     "écart IS > hasard (p<0,05)": f"{x['gap_p_below_005']} sur {x['pairs_tested_gap']} (hasard : {T.fr(x['expected_by_chance'], 1)[1:]})",
                     "verdict": "aide" if x["regimes_help"] else "n'aide pas"})
    out = ["## A. Les stratégies selon le régime de marché", "",
           "Régime d'un jour : haussier si la clôture de la veille est au-dessus de la moyenne 200 jours et la 50 au-dessus de la 200, "
           "baissier dans le cas inverse, transition sinon. Chaque stratégie garde les régimes où elle gagnait avant (bot : 2020 à "
           "février 2023 ; recherche : 2012 à novembre 2020, au moins 30 trades par régime), puis on regarde après (bot : août 2023 à "
           "octobre 2026 ; recherche : novembre 2020 à octobre 2026) si les trades gardés font mieux que tous les trades.", "",
           T.md(pd.DataFrame(rows)), "",
           "« p signe » compte les paires comme indépendantes ; « p mélange » refait la même règle 300 fois avec les régimes tirés au "
           "hasard par mois entiers, ce qui garde la dépendance entre paires (ajouté après le premier essai, voir PLAN.md).", ""]
    x = s["all"]
    out += [f"Paires qui perdaient dans les trois régimes avant (donc jamais tradées par la règle) : {x['pairs_not_traded']}, "
            f"total après {T.fr(x['oos_net_of_pairs_not_traded'], 0)} R. Les écarter aide, mais c'est « ne pas trader ce qui perd », "
            "pas un effet de régime.", ""]
    pr = T.pooled_by_regime(T.SMC + T.VWAP)
    for c in pr.columns:
        if c.startswith("n "):
            pr[c] = pr[c].map(lambda v: "–" if pd.isna(v) else T.fr(int(v)))
    cols = ["strategy"] + [c for c in pr.columns if c != "strategy"]
    out += ["### Tes exemples : la famille SMC / ICT et VWAP", "",
            "Espérance par trade en R, tous symboles réunis, coûts du validateur. n = nombre de trades. SMC_ICT_BEST en détail "
            "(historique de son réglage de décembre 2025, semestres, sens, sorties) : [SMC_ICT.md](SMC_ICT.md).", "",
            T.md(pr[cols].rename(columns={"strategy": "stratégie"})), ""]
    d = pd.read_csv(RES / "regime_pairs.csv")
    sub = d[d["strategy"].isin(T.SMC + T.VWAP)][["strategy", "symbol", "is_trades", "is_bull_exp", "is_bear_exp", "is_transition_exp",
                                                  "oos_bull_exp", "oos_bear_exp", "oos_transition_exp", "kept", "is_regime_gap_p"]]
    sub = sub.rename(columns={"strategy": "stratégie", "symbol": "symbole", "is_trades": "trades avant", "is_bull_exp": "avant haussier",
                              "is_bear_exp": "avant baissier", "is_transition_exp": "avant transition", "oos_bull_exp": "après haussier",
                              "oos_bear_exp": "après baissier", "oos_transition_exp": "après transition", "kept": "régimes gardés",
                              "is_regime_gap_p": "p écart avant"})
    sub["régimes gardés"] = sub["régimes gardés"].map(lambda k: "aucun" if k == "none" else "+".join(T.FR[x] for x in k.split("+")))
    out += ["Par symbole :", "", T.md(sub), ""]
    y = T.years_pooled("bot")
    y = y.reset_index().rename(columns={"strategy": "stratégie"})
    y.columns = [str(c) for c in y.columns]
    out += ["### Année par année (stratégies du bot, tous symboles réunis)", "",
            "Espérance par trade en R. 2023 ne compte que janvier-février et août-décembre (période exclue par le validateur).", "",
            T.md(y), "", "![régimes](charts/regime_heatmap.png)", ""]
    return out


def section_b():
    s = T.load_json("exits_summary.json")
    out = ["## B. Stop, cible, breakeven, trailing, sortie au temps", "",
           "Entrées réelles de chaque stratégie du bot, sorties rejouées avec 270 réglages : stop ×0,5 à ×2, cible 1 à 3 R, la sienne "
           "ou aucune, breakeven ou trailing à 1 R, sortie après 4 h ou 24 h. Réglage choisi sur 2020-février 2023 (zone stable, "
           "pas le meilleur point), lu sur août 2023-octobre 2026. Coûts du moteur de recherche (spread FTMO heure par heure).", "",
           f"- Paires : {s['pairs']}. Le réglage choisi fait mieux après sur {s['pairs_better_oos']}, moins bien sur "
           f"{s['pairs_worse_oos']} (p signe {p3(s['sign_test_p'])}). Gain médian {T.fr(s['median_gain_r_per_trade'])} R par trade.",
           f"- Paires positives après : {s['pairs_positive_oos_base']} avec les sorties d'origine, {s['pairs_positive_oos_chosen']} avec "
           f"les sorties optimisées. Total après : {T.fr(s['oos_net_base'], 0)} R contre {T.fr(s['oos_net_chosen'], 0)} R.",
           f"- Verdict selon la règle écrite avant : {'l’optimisation des sorties aide' if s['exit_optimisation_helps'] else 'l’optimisation des sorties n’aide pas'}.",
           f"- Dont {s['hold_to_stop_chosen']} paires où le réglage choisi n'a ni cible ni sortie au temps : il garde la position "
           "jusqu'au stop, souvent des mois, et gagne surtout la dérive du marché (hausse des indices et de l'or en 2023-2026). "
           f"Sans elles : {s['without_hold_to_stop']['better']} mieux, {s['without_hold_to_stop']['worse']} moins bien, gain médian "
           f"{T.fr(s['without_hold_to_stop']['median_gain'])} R, p signe {p3(s['without_hold_to_stop']['sign_test_p'])}, paires positives "
           f"après {s['without_hold_to_stop']['pairs_positive_oos_chosen']} (calcul ajouté après l'essai, description seulement). "
           "Une partie du gain des stops plus larges est mécanique : spread et commission sont fixes en prix, donc pèsent deux "
           "fois moins en R avec un stop deux fois plus large. Cela réduit la perte, sans créer d'avantage.", "",
           "### Effet d'un seul changement par rapport aux sorties d'origine", "",
           "Médiane sur toutes les paires de la différence d'espérance par trade (R), avant et après, et part des paires améliorées après.", ""]
    rows = [{"changement": k, "avant": v["is"], "après": v["oos"], "paires améliorées après": pct(v["share_oos_better"])}
            for k, v in s["one_axis_median_change"].items()]
    out += [T.md(pd.DataFrame(rows)), ""]
    p = pd.read_csv(RES / "exits_pairs.csv")
    g = p.groupby("strategy").apply(lambda q: pd.Series({
        "paires": len(q), "origine après": q["base_oos_net"].sum() / max(q["base_oos_n"].sum(), 1),
        "optimisé après": q["best_oos_net"].sum() / max(q["best_oos_n"].sum(), 1),
        "réglage le plus choisi": q[["best_stop", "best_target", "best_mgmt", "best_time"]].apply(lambda r: " / ".join(str(v) for v in r), axis=1).mode().iloc[0]}),
        include_groups=False).reset_index().rename(columns={"strategy": "stratégie"})
    out += ["### Par stratégie (espérance après, tous symboles réunis)", "",
            "Réglage : stop × / cible (−1 = la sienne, nan = aucune) / gestion (0 aucune, 1 breakeven, 2 trailing) / barres avant sortie (0 = sans).", "",
            T.md(g), ""]
    return out


def section_c():
    chk = pd.read_csv(RES / "of_checks.csv")
    ic = pd.read_csv(RES / "of_ic.csv")
    wf = pd.read_csv(RES / "of_walkforward.csv")
    te = pd.read_csv(RES / "of_test.csv")
    rob = pd.read_csv(RES / "of_robustness.csv")
    ch = pd.read_csv(RES / "of_challenges.csv")
    out = ["## C. La stratégie order flow", "",
           "### Ce que les données permettent", "",
           "Le forex au comptant et les CFD n'ont pas de bande centrale : ni volume échangé, ni côté agresseur, ni carnet. Avec "
           "2,1 milliards de cotations HistData (bid/ask, janvier 2020 à février 2026, 9 symboles), on mesure par minute le nombre de "
           "cotations (volume tick), les hausses et baisses du mid (règle du tick) et le déséquilibre de Cont, Kukanov et Stoikov "
           "(2014) avec des tailles toutes égales à 1. C'est un **proxy d'order flow**, pas un footprint.", "",
           "Contrôles : les M1 HistData sont exactement ces ticks agrégés (100 % identiques, aucun décalage d'horloge). Le nombre de "
           "cotations par barre M15 suit le tick_volume de ton terminal FTMO (oct. 2025-fév. 2026) :", ""]
    c = chk.dropna(subset=["broker_bars"])[["symbol", "broker_bars", "broker_spearman_raw", "broker_spearman_rel"]]
    out += [T.md(c.rename(columns={"symbol": "symbole", "broker_bars": "barres", "broker_spearman_raw": "corrélation brute",
                                   "broker_spearman_rel": "corrélation à heure égale"})), "",
            "Le fichier « ticks MT5 » de backtest-data est du HistData converti : la direction du flux n'a pas pu être comparée à celle du broker.", ""]
    piv = ic[ic["horizon_bars"] == 1].pivot_table(index="feature", columns="symbol", values="partial_ic")
    out += ["### Pouvoir prédictif (avant 2023, description seulement)", "",
            "Corrélation de rang entre l'indicateur à la clôture d'une barre M15 et le mouvement de la barre suivante, une fois retiré "
            "le mouvement de la barre elle-même. 0,01 = 1 %.", "", T.md(piv.reset_index().rename(columns={"feature": "indicateur"}), 4), ""]
    land = []
    for fam in ["OF1", "OF2", "OF3", "OF4", "OF5", "OF6"]:
        for tag in ("", "nocost"):
            for sym in of.SYMBOLS:
                tr = load(fam, sym, tag)
                tr = tr[tr["entry_time"] < of.VAL_END]
                gg = tr.groupby("combo")["r"].mean()
                land.append({"famille": fam, "coûts": "réels" if not tag else "sans spread ni glissement", "pos": (gg > 0).mean(), "med": gg.median()})
    L = pd.DataFrame(land).groupby(["famille", "coûts"]).agg(part_positive=("pos", "mean"), esperance_mediane=("med", "median")).reset_index()
    L["part_positive"] = L["part_positive"].map(pct)
    out += ["### Six familles, 1 589 réglages", "",
            "OF1 divergence de delta sur un extrême, OF2 absorption, OF3 cassure d'initiative, OF4 pullback VWAP + CVD de session, "
            "OF5 divergence de CVD, OF6 gradient boosting réentraîné chaque trimestre sur tous ces indicateurs. Part des réglages "
            "gagnants et espérance médiane par trade sur 2020-sept. 2024, 7 symboles :", "",
            T.md(L.rename(columns={"part_positive": "réglages gagnants", "esperance_mediane": "espérance médiane (R)"})), ""]
    w = wf[wf["wf_trades"].fillna(0) > 0][["family", "symbol", "wf_trades", "wf_expectancy_r", "wf_profit_factor", "wf_dsr"]]
    w = w.merge(te[["family", "symbol", "test_trades", "test_expectancy_r"]], on=["family", "symbol"], how="left")
    w = w.sort_values("wf_expectancy_r", ascending=False)
    out += ["### Walk-forward (12 mois pour choisir, 3 pour trader) puis test final (oct. 2024-fév. 2026, lu une fois)", "",
            T.md(w.rename(columns={"family": "famille", "symbol": "symbole", "wf_trades": "trades WF", "wf_expectancy_r": "espérance WF",
                                   "wf_profit_factor": "PF WF", "wf_dsr": "Deflated Sharpe", "test_trades": "trades test",
                                   "test_expectancy_r": "espérance test"})), "",
            f"Paires sans aucune ligne : jamais un trimestre où le meilleur réglage était positif sur les 12 mois d'avant. "
            f"Retenues selon la règle écrite avant : {int((te['verdict'] == 'accepted').sum())} sur {len(te)}.", ""]
    oo = []
    for c_, th in enumerate([0.55, 0.60, 0.65]):
        parts = [load("OF6", s) for s in of.SYMBOLS]
        q = pd.concat([x[(x["combo"] == c_) & (x["entry_time"] >= "2021-01-01") & (x["entry_time"] < of.VAL_END)] for x in parts])
        oo.append({"seuil": th, "trades": len(q), "espérance (R)": q["r"].mean()})
    out += ["OF6 (modèle appris), prédictions toutes hors échantillon, 7 symboles réunis, 2021-sept. 2024 :", "", T.md(pd.DataFrame(oo)), ""]
    if len(rob):
        out += ["### Robustesse et challenge des deux paires positives en walk-forward", "",
                T.md(rob.rename(columns={"pair": "paire", "check": "contrôle", "period": "période", "exp": "espérance ou part"})), "",
                T.md(ch[["candidate", "risk", "p_passed", "p_kill_global", "p_unfinished", "oos_trades", "oos_expectancy_r"]].rename(columns={
                    "candidate": "paire", "risk": "risque %", "p_passed": "réussite", "p_kill_global": "coupe-circuit -8 %",
                    "p_unfinished": "pas fini", "oos_trades": "trades hors éch.", "oos_expectancy_r": "espérance"})), ""]
    return out


def main():
    s = T.load_json("regime_summary.json")["all"]
    e = T.load_json("exits_summary.json")
    te = pd.read_csv(RES / "of_test.csv")
    n_bot = pd.read_csv(RES / "regime_pairs.csv").query("family == 'bot'")["strategy"].nunique()
    lines = ["# Régimes de marché, sorties et order flow (étude du 2026-11-09)", "",
             "Recherche seulement : aucun fichier de stratégie du bot modifié, rien de branché, aucun ordre. Règles, découpages et "
             "grilles écrits avant les résultats (`PLAN.md`, commit edba8a1) ; les corrections faites en route y sont datées.", "",
             "## En bref", "",
             f"- **Régimes** : garder seulement les régimes (haussier, baissier, transition) où une stratégie gagnait avant "
             f"{'améliore' if s['regimes_help'] else 'n’améliore pas'} ses trades après : gain médian {T.fr(s['median_gain_r_per_trade'])} R par trade, "
             f"p = {p3(s['shuffle_null_p'])} contre des régimes tirés au hasard. Les écarts entre régimes vus avant sont du niveau du hasard "
             f"({s['gap_p_below_005']} paires sur {s['pairs_tested_gap']} sous p 0,05, {T.fr(s['expected_by_chance'], 1)[1:]} attendues).",
             "- **SMC ICT** (demandé ensuite) : SMC_ICT_BEST perd environ 0,2 R par trade dans chacun des 14 semestres de 2020 à "
             "2026, sur les 8 symboles, en marché baissier comme haussier. Son « +115 % » de décembre 2025 venait de réglages faits "
             "et jugés sur les mêmes 5 mois. Détail : [SMC_ICT.md](SMC_ICT.md).",
             f"- **Sorties** : {'optimiser stop, cible et gestion aide' if e['exit_optimisation_helps'] else 'optimiser stop, cible et gestion n’aide pas'} "
             f"hors échantillon selon la règle écrite avant ({e['pairs_better_oos']} paires mieux, {e['pairs_worse_oos']} moins bien, "
             f"gain médian {T.fr(e['median_gain_r_per_trade'])} R par trade) ; paires positives après : {e['pairs_positive_oos_base']} → "
             f"{e['pairs_positive_oos_chosen']}.",
             f"- **Order flow** : {int((te['verdict'] == 'accepted').sum())} réglage retenu sur 1 589. Les indicateurs prédisent "
             "environ 1 % du mouvement suivant ; même sans spread ni glissement, la plupart des réglages perdent.",
             "- **Correction du moteur de recherche** (commit b879ebe) : la perte maximale d'un trade stoppé comptait l'extrême de la "
             "barre au-delà du stop. Étude du 08-11 : taux des deux phases réussies inchangés ; seule williams_vb USDJPY bouge "
             "(phase 1 à 1 % de risque : 46 % → 52 %, perte max dépassée → 0 %).",
             f"- **Étendue** : l'extraction des trades du bot a été arrêtée à la demande du propriétaire une fois SMC ICT choisie : "
             f"{n_bot} stratégies du bot sur 28 ont des trades ici. Manquent TRADING_SASHA (3 symboles sur 8), TREND_BREAKOUT_D1, JUAN_SWING_FIB, "
             "PAUL_COT_FUNDAMENTAL, LONDON_BREAKOUT_XAU et les 5 lentes (BB_SQUEEZE_SCALPING, CHOON_SCALP, PEPIJN_PYRAMID, "
             "STATISTICAL_ARBITRAGE, TRIPLE_RSI_MEAN_REVERSION). MACRO_NEWS_SNIPER ne fait aucun trade dans ce simulateur ; "
             "SMC_ICT_LIQUIDITY n'est pas ré-extraite (même code que SMC_ICT_BEST).", ""]
    lines += section_a() + section_b() + section_c()
    lines += ["## Limites", "",
              "- Données HistData (bid, une seule source) ; spreads FTMO mesurés sur 2025-2026 appliqués à toutes les années.",
              "- Régime défini par une seule règle (moyennes 50/200 jours), choisie avant ; d'autres définitions n'ont pas été essayées "
              "exprès (chaque essai de plus serait un test de plus).",
              "- Sorties : les entrées restent celles produites avec les sorties d'origine. Une sortie plus courte ne crée pas de trade "
              "de plus, ce qui la désavantage un peu. Pas de délai de 16 barres après une sortie, contrairement au validateur.",
              "- Order flow : proxy à partir des cotations, pas de vrai volume. Seul un flux de futures (CME, avec côté agresseur) "
              "donnerait un order flow réel ; il est payant et n'a pas été testé.",
              "- Les stratégies du bot ont été rejouées par leur propre simulateur (`StrategyValidator._simulate`), coûts fixes du bot ; "
              "la partie B utilise le moteur de recherche (coûts horaires), d'où des chiffres de base différents.", "",
              "## Fichiers", "",
              "`research/regime_orderflow/` : `PLAN.md`, scripts (`extract_bot.py`, `ticks.py`, `regimes.py`, `exits.py`, `exits_run.py`, "
              "`orderflow.py`, `of_*.py`), `results/` (CSV, JSON, graphiques). Données dans `data/` (ignoré par git)."]
    (RES / "REPORT.md").write_text("\n".join(lines), encoding="utf-8")
    print("results/REPORT.md written,", len(lines), "lines")


if __name__ == "__main__":
    main()

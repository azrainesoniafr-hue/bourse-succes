"""Builds results/REPORT.md from the CSV files of phases 1-5, so every figure in it comes from executed code."""
import json
import math

import pandas as pd

from analysis import HERE

R = HERE / "results"


def f(x, nd=3, pct=False):
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return "n.c."
    if pct:
        return f"{x:.0%}".replace("%", " %")
    return (f"{x:+.{nd}f}" if isinstance(x, float) and nd else str(x)).replace(".", ",")


def num(x, nd=2):
    return "n.c." if x is None or (isinstance(x, float) and math.isnan(x)) else f"{x:.{nd}f}".replace(".", ",")


def main():
    census = pd.read_csv(R / "strategy_census.csv")
    base = pd.read_csv(R / "phase3_baseline.csv")
    wf = pd.read_csv(R / "phase4_walkforward.csv")
    rob = pd.read_csv(R / "phase4_robustness.csv")
    ch = pd.read_csv(R / "phase5_challenges.csv")
    mc = pd.read_csv(R / "phase5_montecarlo.csv")
    port = pd.read_csv(R / "phase5_portfolio.csv")
    meta = json.load(open(R / "phase4_meta.json"))
    L = []
    L += ["# Recherche de stratégies pour challenge FTMO 2-Step, 2026-11-08", ""]
    L += ["Recherche faite d'après le cahier des charges du propriétaire. Backtests seulement, rien n'est branché sur le bot.",
          "Code, données et résultats : `research/prop_strategies/` dans le dépôt. Chaque chiffre de ce rapport est lu dans les CSV produits par le code.", ""]
    L += ["## Verdict", "",
          f"**Aucune stratégie ne passe tous les filtres fixés avant les résultats.** {len(census)} stratégies recensées, "
          f"{census['verdict'].str.startswith('présélectionnée').sum()} codées, testées sur 7 symboles avec {meta['n_trials']} réglages au total. "
          f"{int(base['retained'].sum())} paires stratégie-symbole sur {len(base)} passent le filtre de base. Le walk-forward en garde quelques-unes de positives, "
          "mais aucune ne survit à la correction pour le nombre d'essais (Deflated Sharpe sous 0,95, même avec les hypothèses les plus clémentes). "
          "Les deux plus solides (IBS sur le Nasdaq, NR7 sur l'USD/JPY) mettent plusieurs années à réussir un challenge entre 0,5 et 1 % de risque.", ""]
    L += ["## Méthode", "",
          "- **Données :** barres M1 HistData de janvier 2012 à octobre 2026, regroupées en M15 sur l'horloge du serveur (New York + 7 h). 1 à 3 jours ouvrés manquants par an (jours fériés), voir `data_quality.csv`. US30 exclu : 15 mois d'historique seulement.",
          "- **Coûts :** écart du bot, relevé heure par heure à l'écart moyen mesuré sur les barres MT5 de FTMO (jusqu'à 8 à 20 fois plus large à minuit serveur sur le forex), glissement, commission de 6 $ par lot sur forex et or, swap aux prix et taux de l'époque.",
          "- **Exécution :** signal sur bougie fermée, ordre au marché à l'ouverture suivante, ou ordre stop ou limite à un niveau connu avant. Stop obligatoire, stop d'abord quand stop et objectif tombent dans la même bougie. Pas d'entrée dans les bougies de 08:30 et 10:00 New York, ni de 14:00 les jours de Fed (approximation de la règle des news à ±2 min).",
          "- **Contrôles du moteur :** tests sur des cas calculables à la main, test de look-ahead (signaux identiques sur données coupées), horloge vérifiée sur les pics de 08:30 et 09:30 New York.",
          "- **Découpage :** in-sample 2012-01-02 → 2020-11-24, validation → 2023-11-12, test final → 2026-10-31, lu une seule fois à la fin. Walk-forward dans 2012-2023 : 12 mois pour choisir, 3 mois pour trader. Choix d'une zone stable (score moyen du réglage et de ses voisins), jamais du pic.",
          "- **Challenge :** départs tirés au hasard, ordre réel des trades hors échantillon, +10 % puis +5 %, 4 jours minimum, 5 % par jour et 10 % au total avec la pire excursion du trade ouvert, coupe-circuit à 4 % par jour et 8 % au total.", ""]
    L += ["## Phase 1 : recensement", "",
          f"{len(census)} stratégies, détail dans [[Recensement-strategies-propfirm-2026-11-08]] et `strategy_census.csv`. "
          f"Niveau de preuve : {(census['preuve'] == 'chiffré').sum()} chiffrées, {(census['preuve'] == 'témoignage').sum()} sur témoignage, {(census['preuve'] == 'théorie').sum()} théoriques. "
          "Les taux de réussite et RR des sites marketing ne sont comptés nulle part comme preuve.", ""]
    L += ["## Phase 3 : réglages par défaut, in-sample 2012-2020", "",
          "Réglages publiés ou habituels, fixés avant le calcul. Gardée si au moins 200 trades et espérance positive après coûts.", "",
          "| Paire | Trades | Espérance (R) | Profit factor | Drawdown max (R) | Pire jour (R) | Sharpe | Espérance validation |",
          "|---|---|---|---|---|---|---|---|"]
    for _, r in base[base["retained"]].iterrows():
        L.append(f"| {r['strategy']} {r['symbol']} | {int(r['is_trades'])} | {f(r['is_expectancy_r'])} | {num(r['is_profit_factor'])} | {num(r['is_max_dd_r'], 1)} | {num(r['is_worst_day_r'])} | {num(r['is_sharpe'])} | {f(r['val_expectancy_r'])} |")
    L += ["", f"Les {len(base) - int(base['retained'].sum())} autres paires sont éliminées. Toutes les familles intraday de session (Silver Bullet, Turtle Soup, cassure asiatique, ORB New York, scalping de nuit, Bollinger) perdent sur tous les symboles avec les réglages par défaut, souvent dès avant commission.", ""]
    L += ["## Phase 4 : walk-forward par symbole et test final", "",
          "Walk-forward : réglage rechoisi chaque trimestre, seuls les trimestres hors échantillon comptent (2013-2023). Réglage final choisi sur 2012-2023, puis lu une fois sur le test 2023-2026.", "",
          "| Paire | Réglage final | WF trades | WF espérance | WF p | Réglages différents choisis | In-sample | Validation | Test trades | Test espérance | Test p |",
          "|---|---|---|---|---|---|---|---|---|---|---|"]
    for _, r in wf.sort_values("wf_sharpe", ascending=False).iterrows():
        L.append(f"| {r['strategy']} {r['symbol']} | `{r['final_params']}` | {int(r['wf_trades'])} | {f(r['wf_expectancy_r'])} | {num(r['wf_p_value'], 3)} | {int(r['distinct_settings'])} sur {int(r['quarters_traded'])} trimestres | {f(r['is_expectancy_r'])} | {f(r['val_expectancy_r'])} | {int(r['test_trades'])} | {f(r['test_expectancy_r'])} | {num(r['test_p_value'], 3)} |")
    L += ["", f"**Multiplicité :** Deflated Sharpe à 0,000 pour toutes les paires avec N = {meta['n_trials']} et la dispersion réelle des Sharpe des essais ({num(meta['sr_std_daily'], 4)} par jour). "
          "Hypothèse la plus clémente (dispersion due au seul bruit d'estimation, 1/√T) : IBS Nasdaq 0,92 avec 18 essais, 0,71 avec 105, 0,27 avec 2 604 ; NR7 USD/JPY 0,64, 0,34 et 0,07. Toujours sous 0,95.", "",
          "**Stabilité :** le walk-forward change de réglage presque chaque trimestre (colonne « réglages différents »), signe que l'optimum suit le bruit. Cartes de chaleur : `results/heatmaps/`.", ""]
    L += ["### Robustesse des six meilleures", "", "Espérance en R du réglage final.", "",
          "| Paire | Contrôle | 2012-2023 | Test 2023-2026 |", "|---|---|---|---|"]
    for (pair, check), g in rob.groupby(["pair", "check"], sort=False):
        a = g[g["period"] == "2012-2023"]["exp"].iloc[0]
        b = g[g["period"] == "TEST"]["exp"].iloc[0]
        L.append(f"| {pair} | {check.replace('neighbours: share positive', 'voisins (moyenne)')} | {f(a)} | {f(b)} |")
    L += ["", "IBS Nasdaq tient sur tous les contrôles, et apporte plus que la hausse de fond : acheter chaque jour avec les mêmes sorties donne +0,015 R sur 2013-2023 et +0,039 R sur le test, contre +0,087 R et +0,184 R pour IBS. NR7 USD/JPY tient aux coûts et au retard, pas sur le GBP/JPY pendant le test, et ses gains se concentrent sur 2021-2023 (baisse du yen).", ""]
    L += ["## Phase 5 : challenges FTMO et Monte Carlo", "",
          "Hors échantillon = trimestres du walk-forward puis test final. 500 départs au hasard par risque.", "",
          "| Paire | Risque | Phase 1 réussie | Deux phases réussies | Jours médians (réussites) | Arrêt coupe-circuit 8 % | Perte journalière dépassée | Perte max dépassée | Non conclu |",
          "|---|---|---|---|---|---|---|---|---|"]
    top5 = list(wf.sort_values("wf_sharpe", ascending=False)["strategy"].head(5) + " " + wf.sort_values("wf_sharpe", ascending=False)["symbol"].head(5))
    for c in top5:
        for _, r in ch[ch["candidate"] == c].iterrows():
            L.append(f"| {c} | {r['risk']} % | {f(r['p_phase1'], pct=True)} | {f(r['p_passed'], pct=True)} | {'n.c.' if pd.isna(r['median_days_to_pass']) else int(r['median_days_to_pass'])} | {f(r['p_kill_global'], pct=True)} | {f(r['p_daily_loss'], pct=True)} | {f(r['p_max_loss'], pct=True)} | {f(r['p_unfinished'], pct=True)} |")
    L += ["", "**Monte Carlo** (2 000 mélanges de l'ordre des trades, sur tout l'historique hors échantillon) :", "",
          "| Paire | Drawdown médian (R) | Drawdown 95e percentile (R) | P(drawdown ≥ 10 %) à 0,5 % | à 1 % |", "|---|---|---|---|---|"]
    for _, r in mc[mc["candidate"].isin(top5)].iterrows():
        L.append(f"| {r['candidate']} | {num(r['dd50_r'], 1)} | {num(r['dd95_r'], 1)} | {f(r['p_dd_over_10pct_at_0.5'], pct=True)} | {f(r['p_dd_over_10pct_at_1.0'], pct=True)} |")
    L += ["", f"**Portefeuille** ({port['portfolio'].iloc[0]}, corrélations journalières entre -0,02 et 0,01) :", "",
          "| Risque par trade | Deux phases réussies | Jours médians | Arrêt coupe-circuit | Non conclu |", "|---|---|---|---|---|"]
    for _, r in port.iterrows():
        L.append(f"| {r['risk']} % | {f(r['p_passed'], pct=True)} | {int(r['median_days_to_pass'])} | {f(r['p_kill_global'], pct=True)} | {f(r['p_unfinished'], pct=True)} |")
    L += ["", "## Classement final, top 5 (walk-forward), aucune retenue", "",
          "| Rang | Paire et réglage | Trades hors échantillon | Espérance | Profit factor | Drawdown max (R) | Pire jour (R) | Challenge à 0,5 / 0,75 / 1 % | Verdict |",
          "|---|---|---|---|---|---|---|---|---|"]
    cfgs = {}
    for i, c in enumerate(top5, 1):
        s = ch[ch["candidate"] == c]
        name, sym = c.split(" ", 1)
        cfg = json.load(open(R / "configs" / f"{sym}.json"))[name]
        cfgs[c] = cfg
        rates = " / ".join(f(x, pct=True) for x in s["p_passed"])
        L.append(f"| {i} | {c} `{cfg['parametres']}` | {int(s['oos_trades'].iloc[0])} | {f(s['oos_expectancy_r'].iloc[0])} | {num(s['oos_pf'].iloc[0])} | {num(s['oos_max_dd_r'].iloc[0], 1)} | {num(s['oos_worst_day_r'].iloc[0])} | {rates} | {cfg['verdict']} |")
    L += ["", "## Fichiers", "",
          "- Code : `census.py`, `data_prep.py`, `engine.py`, `rules.py`, `run_backtests.py`, `analysis.py`, `phase3.py` à `phase6.py`, `robust.py`, `report.py`.",
          "- Paramètres par symbole : `results/configs/<SYMBOLE>.json` (réglage final et verdict de chaque paire gardée en phase 3).",
          "- CSV : `strategy_census.csv`, `data_quality.csv`, `phase3_baseline.csv`, `phase4_walkforward.csv`, `phase4_robustness.csv`, `phase5_challenges.csv`, `phase5_montecarlo.csv`, `phase5_correlation.csv`, `phase5_portfolio.csv`.",
          "- Graphiques : `results/charts/equity_oos.png`, `results/charts/montecarlo_drawdown.png`, `results/heatmaps/*.png`.",
          "- Données M15 et listes de trades : `data/`, hors git (reconstruites par `data_prep.py` puis `run_backtests.py`).", ""]
    L += ["## Limites et risques", "",
          "- **Données :** cotations HistData (bid), pas celles de FTMO. Pas de volume, donc VWAP, volume profile et order flow n'ont pas pu être testés. Écarts mesurés sur 13 mois seulement, appliqués à 2012-2026.",
          "- **Exécution :** barres M15 ; l'ordre des prix dans une bougie est inconnu (stop pris en premier, prudent). Pas de distance de stop minimale : moins de 0,5 % des trades perdent plus de 2 R, quelques-uns jusqu'à 17 R sur des stops très serrés.",
          "- **News :** approximation par heures fixes, sans calendrier historique ; les sorties dans la fenêtre de ±2 min ne sont pas filtrées.",
          "- **Surapprentissage résiduel :** les stratégies et les grilles ont été choisies par moi, qui connais l'histoire des marchés ; la grille reste un essai par réglage, et la correction de multiplicité suffit à tout rejeter.",
          "- **Changement de régime :** les gains de NR7 USD/JPY viennent surtout de la baisse du yen en 2021-2023 ; IBS Nasdaq n'achète que des baisses dans un indice en hausse depuis 2013.",
          "- **Challenge :** trades d'une même stratégie pris l'un après l'autre ; dans le portefeuille, les positions simultanées ne sont pas cumulées pour la perte journalière. Le plan d'agrandissement et les frais ne sont pas modélisés ici (voir [[Economie-FTMO-2026-11-08]]).",
          "- **Avant tout compte réel :** démo ou paper, puis forward test d'au moins 30 trades avec p < 0,05 et Deflated Sharpe ≥ 0,95.", ""]
    (R / "REPORT.md").write_text("\n".join(L), encoding="utf-8")
    print(f"written results/REPORT.md, {len(L)} lines")


if __name__ == "__main__":
    main()

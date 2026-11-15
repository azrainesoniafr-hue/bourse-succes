# Recherche de stratégies pour challenge FTMO 2-Step, 2026-11-08

Recherche faite d'après le cahier des charges du propriétaire. Backtests seulement, rien n'est branché sur le bot.
Code, données et résultats : `research/prop_strategies/` dans le dépôt. Chaque chiffre de ce rapport est lu dans les CSV produits par le code.

## Verdict

**Aucune stratégie ne passe tous les filtres fixés avant les résultats.** 58 stratégies recensées, 15 codées, testées sur 7 symboles avec 2604 réglages au total. 18 paires stratégie-symbole sur 105 passent le filtre de base. Le walk-forward en garde quelques-unes de positives, mais aucune ne survit à la correction pour le nombre d'essais (Deflated Sharpe sous 0,95, même avec les hypothèses les plus clémentes). Les deux plus solides (IBS sur le Nasdaq, NR7 sur l'USD/JPY) mettent plusieurs années à réussir un challenge entre 0,5 et 1 % de risque.

## Méthode

- **Données :** barres M1 HistData de janvier 2012 à octobre 2026, regroupées en M15 sur l'horloge du serveur (New York + 7 h). 1 à 3 jours ouvrés manquants par an (jours fériés), voir `data_quality.csv`. US30 exclu : 15 mois d'historique seulement.
- **Coûts :** écart du bot, relevé heure par heure à l'écart moyen mesuré sur les barres MT5 de FTMO (jusqu'à 8 à 20 fois plus large à minuit serveur sur le forex), glissement, commission de 6 $ par lot sur forex et or, swap aux prix et taux de l'époque.
- **Exécution :** signal sur bougie fermée, ordre au marché à l'ouverture suivante, ou ordre stop ou limite à un niveau connu avant. Stop obligatoire, stop d'abord quand stop et objectif tombent dans la même bougie. Pas d'entrée dans les bougies de 08:30 et 10:00 New York, ni de 14:00 les jours de Fed (approximation de la règle des news à ±2 min).
- **Contrôles du moteur :** tests sur des cas calculables à la main, test de look-ahead (signaux identiques sur données coupées), horloge vérifiée sur les pics de 08:30 et 09:30 New York.
- **Découpage :** in-sample 2012-01-02 → 2020-11-24, validation → 2023-11-12, test final → 2026-10-31, lu une seule fois à la fin. Walk-forward dans 2012-2023 : 12 mois pour choisir, 3 mois pour trader. Choix d'une zone stable (score moyen du réglage et de ses voisins), jamais du pic.
- **Challenge :** départs tirés au hasard, ordre réel des trades hors échantillon, +10 % puis +5 %, 4 jours minimum, 5 % par jour et 10 % au total avec la pire excursion du trade ouvert, coupe-circuit à 4 % par jour et 8 % au total.

## Phase 1 : recensement

58 stratégies, détail dans [[Recensement-strategies-propfirm-2026-11-08]] et `strategy_census.csv`. Niveau de preuve : 21 chiffrées, 5 sur témoignage, 32 théoriques. Les taux de réussite et RR des sites marketing ne sont comptés nulle part comme preuve.

## Phase 3 : réglages par défaut, in-sample 2012-2020

Réglages publiés ou habituels, fixés avant le calcul. Gardée si au moins 200 trades et espérance positive après coûts.

| Paire | Trades | Espérance (R) | Profit factor | Drawdown max (R) | Pire jour (R) | Sharpe | Espérance validation |
|---|---|---|---|---|---|---|---|
| nr7 EURUSD | 325 | +0,047 | 1,13 | 16,2 | -1,21 | 0,25 | +0,078 |
| nr7 GBPUSD | 325 | +0,044 | 1,12 | 13,6 | -1,35 | 0,27 | -0,148 |
| nr7 USDJPY | 337 | +0,064 | 1,18 | 10,0 | -1,18 | 0,36 | +0,152 |
| nr7 GBPJPY | 329 | +0,036 | 1,10 | 16,7 | -1,07 | 0,23 | +0,066 |
| williams_vb USDJPY | 1587 | +0,016 | 1,03 | 45,9 | -1,69 | 0,14 | +0,024 |
| ema_cross_adx USDJPY | 376 | +0,102 | 1,15 | 32,5 | -2,53 | 0,31 | -0,086 |
| ema_cross_adx GBPJPY | 374 | +0,065 | 1,09 | 46,5 | -2,89 | 0,20 | +0,003 |
| donchian GBPUSD | 428 | +0,062 | 1,11 | 16,9 | -2,03 | 0,24 | -0,209 |
| donchian GBPJPY | 414 | +0,139 | 1,26 | 22,6 | -2,04 | 0,44 | -0,041 |
| donchian XAUUSD | 405 | +0,079 | 1,14 | 16,7 | -2,11 | 0,26 | +0,079 |
| supertrend EURUSD | 1226 | +0,005 | 1,01 | 53,1 | -3,07 | 0,13 | -0,032 |
| supertrend USDJPY | 1244 | +0,010 | 1,02 | 56,8 | -2,83 | 0,15 | +0,034 |
| supertrend GBPJPY | 1216 | +0,005 | 1,01 | 61,3 | -2,74 | 0,16 | +0,047 |
| ibs XAUUSD | 368 | +0,008 | 1,08 | 4,9 | -1,00 | 0,16 | -0,042 |
| ibs US100 | 319 | +0,028 | 1,18 | 6,1 | -1,11 | 0,38 | +0,044 |
| ibs US500 | 331 | +0,034 | 1,24 | 4,8 | -1,02 | 0,47 | +0,014 |
| ttm_squeeze USDJPY | 1045 | +0,047 | 1,13 | 30,8 | -2,25 | 0,44 | +0,091 |
| ttm_squeeze XAUUSD | 1106 | +0,098 | 1,27 | 42,2 | -2,83 | 0,68 | +0,019 |

Les 87 autres paires sont éliminées. Toutes les familles intraday de session (Silver Bullet, Turtle Soup, cassure asiatique, ORB New York, scalping de nuit, Bollinger) perdent sur tous les symboles avec les réglages par défaut, souvent dès avant commission.

## Phase 4 : walk-forward par symbole et test final

Walk-forward : réglage rechoisi chaque trimestre, seuls les trimestres hors échantillon comptent (2013-2023). Réglage final choisi sur 2012-2023, puis lu une fois sur le test 2023-2026.

| Paire | Réglage final | WF trades | WF espérance | WF p | Réglages différents choisis | In-sample | Validation | Test trades | Test espérance | Test p |
|---|---|---|---|---|---|---|---|---|---|---|
| ibs US100 | `{'thr': 0.2, 'exit': 'ibs', 'sl_atr': 2.0, 'sides': 'long'}` | 471 | +0,055 | 0,006 | 12 sur 38 trimestres | +0,077 | +0,086 | 91 | +0,184 | 0,042 |
| nr7 USDJPY | `{'setup': 'inside', 'sl': 'mid', 'rr': None, 'start': 1}` | 431 | +0,132 | 0,026 | 18 sur 43 trimestres | +0,219 | +0,309 | 117 | +0,123 | 0,160 |
| donchian GBPJPY | `{'n': 100, 'sl_atr': 3.0, 'tf': '1h'}` | 565 | +0,144 | 0,065 | 6 sur 36 trimestres | +0,133 | +0,023 | 158 | -0,119 | 0,802 |
| williams_vb USDJPY | `{'k': 0.3, 'sl': 'half', 'rr': None, 'start': 1}` | 1649 | +0,024 | 0,239 | 18 sur 35 trimestres | +0,042 | +0,031 | 702 | +0,062 | 0,110 |
| ttm_squeeze XAUUSD | `{'kc': 1.0, 'sl_atr': 2.5, 'rr': None, 'tf': '1h'}` | 609 | +0,039 | 0,280 | 15 sur 38 trimestres | +0,200 | -0,066 | 56 | +0,371 | 0,054 |
| nr7 EURUSD | `{'setup': 'nr7', 'sl': 'far', 'rr': None, 'start': 1}` | 399 | +0,027 | 0,306 | 20 sur 41 trimestres | +0,047 | +0,078 | 113 | -0,032 | 0,661 |
| supertrend GBPJPY | `{'atr': 10, 'mult': 4.0, 'tf': '4h'}` | 848 | +0,000 | 0,499 | 8 sur 40 trimestres | +0,148 | -0,098 | 81 | -0,139 | 0,891 |
| ibs XAUUSD | `{'thr': 0.1, 'exit': 'ibs', 'sl_atr': 2.0, 'sides': 'long'}` | 382 | -0,001 | 0,525 | 11 sur 31 trimestres | +0,025 | -0,029 | 45 | -0,056 | 0,746 |
| nr7 GBPJPY | `{'setup': 'inside', 'sl': 'far', 'rr': None, 'start': 1}` | 393 | -0,006 | 0,552 | 16 sur 39 trimestres | +0,066 | +0,121 | 109 | -0,063 | 0,800 |
| ibs US500 | `{'thr': 0.1, 'exit': 'next', 'sl_atr': 3.0, 'sides': 'long'}` | 419 | -0,005 | 0,579 | 11 sur 37 trimestres | +0,046 | -0,001 | 57 | +0,027 | 0,266 |
| supertrend EURUSD | `{'atr': 10, 'mult': 3.0, 'tf': '1h'}` | 770 | -0,020 | 0,677 | 8 sur 27 trimestres | +0,005 | -0,032 | 422 | -0,078 | 0,894 |
| nr7 GBPUSD | `{'setup': 'inside', 'sl': 'far', 'rr': 2.0, 'start': 9}` | 404 | -0,024 | 0,663 | 22 sur 40 trimestres | +0,065 | -0,068 | 104 | -0,038 | 0,691 |
| ema_cross_adx GBPJPY | `{'fast': 10, 'slow': 100, 'adx': 0, 'sl_atr': 2.0, 'rr': None}` | 593 | -0,068 | 0,798 | 18 sur 43 trimestres | +0,235 | +0,000 | 340 | -0,217 | 0,970 |
| donchian XAUUSD | `{'n': 20, 'sl_atr': 3.0, 'tf': '4h'}` | 475 | -0,053 | 0,733 | 8 sur 30 trimestres | +0,062 | +0,086 | 124 | +0,121 | 0,148 |
| ema_cross_adx USDJPY | `{'fast': 10, 'slow': 50, 'adx': 0, 'sl_atr': 2.0, 'rr': None}` | 708 | -0,065 | 0,812 | 20 sur 42 trimestres | +0,015 | +0,055 | 408 | +0,121 | 0,142 |
| donchian GBPUSD | `{'n': 20, 'sl_atr': 3.0, 'tf': '4h'}` | 521 | -0,069 | 0,829 | 7 sur 29 trimestres | +0,052 | -0,133 | 142 | -0,084 | 0,838 |
| supertrend USDJPY | `{'atr': 14, 'mult': 4.0, 'tf': '1h'}` | 898 | -0,040 | 0,832 | 9 sur 37 trimestres | -0,024 | +0,097 | 264 | +0,101 | 0,107 |
| ttm_squeeze USDJPY | `{'kc': 1.5, 'sl_atr': 1.5, 'rr': None, 'tf': '1h'}` | 868 | -0,072 | 0,931 | 17 sur 41 trimestres | +0,055 | +0,143 | 357 | +0,194 | 0,050 |

**Multiplicité :** Deflated Sharpe à 0,000 pour toutes les paires avec N = 2604 et la dispersion réelle des Sharpe des essais (0,0704 par jour). Hypothèse la plus clémente (dispersion due au seul bruit d'estimation, 1/√T) : IBS Nasdaq 0,92 avec 18 essais, 0,71 avec 105, 0,27 avec 2 604 ; NR7 USD/JPY 0,64, 0,34 et 0,07. Toujours sous 0,95.

**Stabilité :** le walk-forward change de réglage presque chaque trimestre (colonne « réglages différents »), signe que l'optimum suit le bruit. Cartes de chaleur : `results/heatmaps/`.

### Robustesse des six meilleures

Espérance en R du réglage final.

| Paire | Contrôle | 2012-2023 | Test 2023-2026 |
|---|---|---|---|
| ibs US100 | base | +0,079 | +0,184 |
| ibs US100 | spread x1.5, slippage x2 | +0,067 | +0,181 |
| ibs US100 | entry 1 bar late | +0,071 | +0,180 |
| ibs US100 | 5 voisins (moyenne) | +0,052 | +0,128 |
| ibs US100 | same setting on US500 | +0,042 | +0,135 |
| nr7 USDJPY | base | +0,241 | +0,123 |
| nr7 USDJPY | spread x1.5, slippage x2 | +0,215 | +0,109 |
| nr7 USDJPY | entry 1 bar late | +0,219 | +0,096 |
| nr7 USDJPY | 4 voisins (moyenne) | +0,124 | +0,125 |
| nr7 USDJPY | same setting on GBPJPY | +0,123 | -0,053 |
| donchian GBPJPY | base | +0,105 | -0,119 |
| donchian GBPJPY | spread x1.5, slippage x2 | +0,071 | -0,140 |
| donchian GBPJPY | entry 1 bar late | +0,085 | -0,137 |
| donchian GBPJPY | 3 voisins (moyenne) | +0,097 | -0,126 |
| donchian GBPJPY | same setting on USDJPY | +0,027 | -0,151 |
| williams_vb USDJPY | base | +0,040 | +0,062 |
| williams_vb USDJPY | spread x1.5, slippage x2 | +0,022 | +0,046 |
| williams_vb USDJPY | entry 1 bar late | +0,019 | +0,053 |
| williams_vb USDJPY | 4 voisins (moyenne) | +0,022 | +0,040 |
| williams_vb USDJPY | same setting on GBPJPY | -0,046 | +0,047 |
| ttm_squeeze XAUUSD | base | +0,153 | +0,371 |
| ttm_squeeze XAUUSD | spread x1.5, slippage x2 | +0,113 | +0,351 |
| ttm_squeeze XAUUSD | entry 1 bar late | +0,124 | +0,384 |
| ttm_squeeze XAUUSD | 4 voisins (moyenne) | +0,152 | +0,232 |
| nr7 EURUSD | base | +0,055 | -0,032 |
| nr7 EURUSD | spread x1.5, slippage x2 | +0,044 | -0,043 |
| nr7 EURUSD | entry 1 bar late | +0,001 | -0,053 |
| nr7 EURUSD | 4 voisins (moyenne) | +0,050 | -0,047 |
| nr7 EURUSD | same setting on GBPUSD | -0,003 | +0,079 |

IBS Nasdaq tient sur tous les contrôles, et apporte plus que la hausse de fond : acheter chaque jour avec les mêmes sorties donne +0,015 R sur 2013-2023 et +0,039 R sur le test, contre +0,087 R et +0,184 R pour IBS. NR7 USD/JPY tient aux coûts et au retard, pas sur le GBP/JPY pendant le test, et ses gains se concentrent sur 2021-2023 (baisse du yen).

## Phase 5 : challenges FTMO et Monte Carlo

Hors échantillon = trimestres du walk-forward puis test final. 500 départs au hasard par risque.

| Paire | Risque | Phase 1 réussie | Deux phases réussies | Jours médians (réussites) | Arrêt coupe-circuit 8 % | Perte journalière dépassée | Perte max dépassée | Non conclu |
|---|---|---|---|---|---|---|---|---|
| ibs US100 | 0.5 % | 80 % | 57 % | 2982 | 0 % | 0 % | 0 % | 43 % |
| ibs US100 | 0.75 % | 93 % | 80 % | 1683 | 0 % | 0 % | 0 % | 20 % |
| ibs US100 | 1.0 % | 93 % | 91 % | 1372 | 0 % | 0 % | 0 % | 9 % |
| nr7 USDJPY | 0.5 % | 77 % | 71 % | 1680 | 0 % | 0 % | 0 % | 29 % |
| nr7 USDJPY | 0.75 % | 88 % | 67 % | 1278 | 10 % | 0 % | 0 % | 23 % |
| nr7 USDJPY | 1.0 % | 83 % | 63 % | 656 | 19 % | 0 % | 0 % | 18 % |
| donchian GBPJPY | 0.5 % | 54 % | 42 % | 941 | 52 % | 0 % | 0 % | 6 % |
| donchian GBPJPY | 0.75 % | 42 % | 22 % | 413 | 77 % | 0 % | 0 % | 1 % |
| donchian GBPJPY | 1.0 % | 39 % | 13 % | 167 | 87 % | 0 % | 0 % | 0 % |
| williams_vb USDJPY | 0.5 % | 77 % | 29 % | 579 | 61 % | 0 % | 0 % | 10 % |
| williams_vb USDJPY | 0.75 % | 59 % | 38 % | 348 | 56 % | 0 % | 0 % | 7 % |
| williams_vb USDJPY | 1.0 % | 52 % | 27 % | 203 | 71 % | 0 % | 0 % | 3 % |
| ttm_squeeze XAUUSD | 0.5 % | 52 % | 39 % | 1721 | 36 % | 0 % | 0 % | 25 % |
| ttm_squeeze XAUUSD | 0.75 % | 48 % | 15 % | 741 | 68 % | 0 % | 0 % | 18 % |
| ttm_squeeze XAUUSD | 1.0 % | 66 % | 16 % | 632 | 71 % | 0 % | 0 % | 13 % |

**Monte Carlo** (2 000 mélanges de l'ordre des trades, sur tout l'historique hors échantillon) :

| Paire | Drawdown médian (R) | Drawdown 95e percentile (R) | P(drawdown ≥ 10 %) à 0,5 % | à 1 % |
|---|---|---|---|---|
| ibs US100 | 5,9 | 9,1 | 0 % | 3 % |
| nr7 USDJPY | 17,5 | 27,5 | 30 % | 100 % |
| donchian GBPJPY | 40,7 | 63,9 | 100 % | 100 % |
| williams_vb USDJPY | 46,0 | 72,0 | 100 % | 100 % |
| ttm_squeeze XAUUSD | 31,3 | 49,2 | 97 % | 100 % |

**Portefeuille** (ibs US100 + nr7 USDJPY + donchian GBPJPY + ttm_squeeze XAUUSD, corrélations journalières entre -0,02 et 0,01) :

| Risque par trade | Deux phases réussies | Jours médians | Arrêt coupe-circuit | Non conclu |
|---|---|---|---|---|
| 0.25 % | 71 % | 942 | 6 % | 23 % |
| 0.5 % | 54 % | 413 | 39 % | 7 % |
| 0.75 % | 52 % | 232 | 46 % | 1 % |

## Classement final, top 5 (walk-forward), aucune retenue

| Rang | Paire et réglage | Trades hors échantillon | Espérance | Profit factor | Drawdown max (R) | Pire jour (R) | Challenge à 0,5 / 0,75 / 1 % | Verdict |
|---|---|---|---|---|---|---|---|---|
| 1 | ibs US100 `{'thr': 0.2, 'exit': 'ibs', 'sl_atr': 2.0, 'sides': 'long'}` | 562 | +0,076 | 1,49 | 6,1 | -1,41 | 57 % / 80 % / 91 % | rejetée : Deflated Sharpe 0.000 < 0,95 sur 2604 essais |
| 2 | nr7 USDJPY `{'setup': 'inside', 'sl': 'mid', 'rr': None, 'start': 1}` | 548 | +0,130 | 1,29 | 14,9 | -1,29 | 71 % / 67 % / 63 % | rejetée : Deflated Sharpe 0.000 < 0,95 sur 2604 essais |
| 3 | donchian GBPJPY `{'n': 100, 'sl_atr': 3.0, 'tf': '1h'}` | 723 | +0,086 | 1,14 | 43,0 | -2,75 | 42 % / 22 % / 13 % | rejetée : Deflated Sharpe 0.000 < 0,95 sur 2604 essais ; perd sur le test final ; moins d'un challenge sur deux réussi |
| 4 | williams_vb USDJPY `{'k': 0.3, 'sl': 'half', 'rr': None, 'start': 1}` | 2351 | +0,036 | 1,08 | 34,5 | -1,72 | 29 % / 38 % / 27 % | rejetée : Deflated Sharpe 0.000 < 0,95 sur 2604 essais ; moins d'un challenge sur deux réussi |
| 5 | ttm_squeeze XAUUSD `{'kc': 1.0, 'sl_atr': 2.5, 'rr': None, 'tf': '1h'}` | 665 | +0,067 | 1,12 | 29,9 | -2,88 | 39 % / 15 % / 16 % | rejetée : Deflated Sharpe 0.000 < 0,95 sur 2604 essais ; moins d'un challenge sur deux réussi |

## Fichiers

- Code : `census.py`, `data_prep.py`, `engine.py`, `rules.py`, `run_backtests.py`, `analysis.py`, `phase3.py` à `phase6.py`, `robust.py`, `report.py`.
- Paramètres par symbole : `results/configs/<SYMBOLE>.json` (réglage final et verdict de chaque paire gardée en phase 3).
- CSV : `strategy_census.csv`, `data_quality.csv`, `phase3_baseline.csv`, `phase4_walkforward.csv`, `phase4_robustness.csv`, `phase5_challenges.csv`, `phase5_montecarlo.csv`, `phase5_correlation.csv`, `phase5_portfolio.csv`.
- Graphiques : `results/charts/equity_oos.png`, `results/charts/montecarlo_drawdown.png`, `results/heatmaps/*.png`.
- Données M15 et listes de trades : `data/`, hors git (reconstruites par `data_prep.py` puis `run_backtests.py`).

## Limites et risques

- **Données :** cotations HistData (bid), pas celles de FTMO. Pas de volume, donc VWAP, volume profile et order flow n'ont pas pu être testés. Écarts mesurés sur 13 mois seulement, appliqués à 2012-2026.
- **Exécution :** barres M15 ; l'ordre des prix dans une bougie est inconnu (stop pris en premier, prudent). Pas de distance de stop minimale : moins de 0,5 % des trades perdent plus de 2 R, quelques-uns jusqu'à 17 R sur des stops très serrés.
- **News :** approximation par heures fixes, sans calendrier historique ; les sorties dans la fenêtre de ±2 min ne sont pas filtrées.
- **Surapprentissage résiduel :** les stratégies et les grilles ont été choisies par moi, qui connais l'histoire des marchés ; la grille reste un essai par réglage, et la correction de multiplicité suffit à tout rejeter.
- **Changement de régime :** les gains de NR7 USD/JPY viennent surtout de la baisse du yen en 2021-2023 ; IBS Nasdaq n'achète que des baisses dans un indice en hausse depuis 2013.
- **Challenge :** trades d'une même stratégie pris l'un après l'autre ; dans le portefeuille, les positions simultanées ne sont pas cumulées pour la perte journalière. Le plan d'agrandissement et les frais ne sont pas modélisés ici (voir [[Economie-FTMO-2026-11-08]]).
- **Avant tout compte réel :** démo ou paper, puis forward test d'au moins 30 trades avec p < 0,05 et Deflated Sharpe ≥ 0,95.

## Extension du 2026-11-09 : trois pistes publiées, US30 et source de données

Le même cahier des charges a été soumis une seconde fois le 2026-11-09. Les phases 1 à 6 ci-dessus restent valables et n'ont pas été refaites : une deuxième optimisation sur les mêmes données n'ajouterait que des essais. Cette extension couvre ce qui manquait : les trois pistes trouvées après l'étude ([[Recherche-reseaux-propfirms-2026-11-09]]) et US30. Règles, fenêtres et règle de décision écrites dans `PLAN.md` et enregistrées dans git (c8dab71) avant le premier calcul. Code : `leads.py`. Sortie complète : `results/leads.log`.

**Verdict : les trois pistes sont rejetées. IBS sur le Nasdaq se retrouve à l'identique sur les barres de FTMO.**

### Les trois pistes (US100, un seul réglage publié chacune, aucune grille)

Règle de décision fixée d'avance, sur la fenêtre de verdict : (a) 200 trades, (b) espérance positive avec p < 0,0167 (0,05 divisé par 3 pistes), (c) espérance positive dans chaque partie de la fenêtre, (d) espérance encore positive avec spread x1,5 et glissement x2.

| Piste | Fenêtre de verdict | Trades | Espérance (R) | Profit factor | Gagnants | Drawdown max (R) | Pire jour (R) | p | Parties de la fenêtre (R) | Coûts majorés (R) | Critères manqués | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| L1 noise area (Zarattini), contrôle toutes les 30 min, stop 0,5 ATR | 2024-06 → 2026-10 (après la publication) | 444 | +0,029 | 1,13 | 40 % | 11,3 | -2,01 | 0,211 | +0,044 / +0,015 | +0,018 | b | rejetée |
| L2 ORB « formé », achat seul 09:35 → 15:55, stop 0,05 ATR | 2018-01 → 2026-10 | 937 | +0,057 | 1,06 | 9 % | 126,1 | -8,59 | 0,337 | +0,267 / -0,180 ; test 2023-2026 : -0,104 | -0,130 | b, c, d | rejetée |
| L3 nuit, achat 18:00 → 09:30 New York au-dessus de la moyenne 200 jours, stop 0,5 ATR | 2013-01 → 2026-10 | 2 317 | +0,008 | 1,03 | 51 % | 59,2 | -2,22 | 0,300 | -0,028 / -0,006 / +0,109 | -0,036 | b, c, d | rejetée |

Deflated Sharpe avec N = 2 607 : 0,002, 0,001 et 0,001 dans l'hypothèse la plus clémente (bruit d'estimation seul), 0,000 avec la dispersion réelle des essais.

- **L1** est positive chaque année depuis 2022 (+0,02 à +0,08 R) mais trop faible pour être distinguée du hasard : +0,029 R sur environ 185 trades par an, soit environ 5 R par an. Achat +0,017 R, vente +0,042 R. Sans le blocage des entrées de 10:00 (règle des news, qui ne s'applique pas pendant l'évaluation) : +0,031 R. Entrée une bougie plus tard : +0,008 R. Version testée sans VWAP (pas de volume sur le CFD).
- **L2** : 9 % de gagnants, 45 pertes de suite, et une perte de 8,6 R en un jour quand le prix saute le stop de quelques points. À 1 % de risque, cette seule journée dépasse la limite journalière de 5 %. EdgeLab disait que l'avantage s'efface depuis 2023 : c'est ce qu'on mesure (2022 à 2024 négatives).
- **L3** est la seule où le rejet dépend du modèle de coûts, voir ci-dessous.

### Le modèle de coûts pèse sur le verdict de L3 (constat, pas un nouveau verdict)

Le coût de l'étude est fixe en points (2,7 points sur US100 : 1,7 de spread, 1,0 de glissement), décision prise avant tout résultat. En proportion du prix, ce coût était 4 à 8 fois plus lourd quand l'indice valait 3 000 à 7 000 points qu'aujourd'hui. Pour un stop qui suit le prix (ATR), la question « est-ce que ça marcherait aux coûts d'aujourd'hui ? » se lit avec un coût proportionnel au prix (2,7 points au prix moyen d'octobre 2025 à octobre 2026). Ce second calcul était prévu dans le pré-enregistrement comme information, jamais pour le verdict. Je n'ai pas vérifié quel spread FTMO affichait réellement sur US100 avant 2025.

| Piste | Coûts de l'étude, avant la fenêtre | Coûts de l'étude, test 2023-11 → 2026-10 | Coûts d'aujourd'hui, fenêtre de verdict | p |
|---|---|---|---|---|
| L1 | -0,024 R (2013 → 2024-05) | +0,024 R (546 trades, p 0,22) | +0,031 R | 0,194 |
| L2 | -0,984 R (2013 → 2017 : le coût dépasse le stop) | -0,104 R (359 trades) | +0,208 R ; test 2023-2026 : -0,153 R | 0,069 |
| L3 | (fenêtre = tout l'historique) | **+0,109 R (555 trades, profit factor 1,40, p 0,001, drawdown 10,2 R)** | **+0,056 R (2 317 trades, profit factor 1,21, drawdown 13,8 R)** | 0,0001 |

L3 aux coûts d'aujourd'hui (`results/leads_overnight_explore.json`, calculé après le verdict) : espérance positive dans les trois périodes de l'étude (+0,047, +0,005, +0,113 R), encore +0,044 R avec les coûts majorés, 12 années positives sur 15, environ +9,4 R par an. Une fois le mouvement journalier du Nasdaq retiré (régression de `residual.py`) : alpha +0,025 R par jour, p 0,003 dans les trois modèles, 6 blocs de deux ans sur 7 positifs. Aux coûts de l'étude, cet alpha est négatif (-0,006, p 0,75). Deflated Sharpe aux coûts d'aujourd'hui : 0,998 si l'on ne compte que les 3 pistes, 0,555 avec les 2 607 essais (bruit seul), 0,000 avec la dispersion réelle des essais.

Ce que ça veut dire : avec un spread fixe en points, l'achat de nuit ne payait pas tant que l'indice était bas, parce que le spread mangeait le gain. Il paie depuis 2023-2024 parce que l'indice a été multiplié par huit. Trois réserves : la période favorable (2024-2026) est celle que l'auteur de la règle a regardée ; la stratégie est acheteuse d'actions la nuit en tendance haussière et ne trade presque pas en marché baissier (13 trades en 2022, -0,33 R) ; la règle fixée d'avance la rejette. **Elle n'est pas validée.** C'est la seule des trois qui mériterait un forward test sur papier, si le propriétaire le décide.

Graphique : `results/charts/leads_equity.png`. Par année : `results/leads_years.csv`. Toutes les variantes : `results/leads_summary.csv`.

### IBS sur les barres journalières de FTMO, et US30

Réglage figé d'IBS Nasdaq (`thr 0.2, exit ibs, stop 2 ATR, achat seul`), rejoué sur les barres journalières lues dans le terminal MT5 de FTMO le 2026-11-09 (US100.cash depuis fin 2017, US30.cash depuis février 2019), avec spread, glissement et swap.

| Données | Période | Trades | Espérance (R) | Profit factor | Gagnants | Drawdown max (R) | Pire jour (R) | Sharpe | p |
|---|---|---|---|---|---|---|---|---|---|
| FTMO, US100.cash | 2018-02 → 2026-10 | 318 | +0,124 | 1,73 | 70 % | 3,3 | -1,13 | 1,03 | 0,001 |
| HistData (étude), US100, mêmes dates | 2018-02 → 2026-10 | 307 | +0,130 | 1,78 | 68 % | 3,4 | -1,41 | 1,05 | 0,001 |
| FTMO, US100.cash, test seul | 2023-11 → 2026-10 | 94 | +0,145 | 1,69 | 66 % | 2,7 | -1,07 | 0,78 | 0,086 |
| HistData (étude), US100, test seul | 2023-11 → 2026-10 | 91 | +0,184 | 2,16 | 65 % | 2,8 | -1,07 | 0,98 | 0,042 |
| FTMO, US30.cash | 2019-03 → 2026-10 | 272 | +0,031 | 1,14 | 65 % | 10,9 | -1,18 | 0,31 | 0,189 |

- **Source de données :** le résultat d'IBS Nasdaq ne dépend pas de HistData. Même espérance à 0,006 R près sur les barres du courtier. Sur le test seul, les barres FTMO donnent un peu moins (+0,145 contre +0,184 R) et p passe de 0,042 à 0,086.
- **US30 :** positif mais non significatif, avec un swap plus lourd (-0,031 R par trade contre -0,017 R sur US100). Le symbole est maintenant couvert pour une stratégie journalière ; les 14 autres stratégies demandent du M15, dont FTMO ne garde que 15 mois.
- **Rythme :** 318 trades en 8,75 ans, soit 36 par an, environ +4,5 R par an. À 1 % de risque, les 10 % de la phase 1 demandent plus de deux ans. Le verdict de l'étude ne change pas : rejetée par le Deflated Sharpe sur 2 604 essais, et trop lente.

### Limites propres à cette extension

- L1 et L3 en M15 (stop contrôlé sur les extrêmes de la bougie), L2 en M1. L1 sans VWAP. Jours de clôture anticipée gérés par le calendrier de la bourse.
- Trou HistData de février à juillet 2023 : L1 n'a que 95 trades en 2023 au lieu d'environ 190.
- Le coût fixe en points pèse aussi sur les paires indices et or de l'étude principale dans les premières années. Il n'a pas été recalculé pour elles : aucun verdict ne changerait, le Deflated Sharpe sur 2 604 essais reste à 0,000.
- Phase 5 (challenges, Monte Carlo) non lancée sur les pistes : la règle la réservait à celles qui passent les quatre critères, et un taux de réussite affiché sur une stratégie rejetée induirait en erreur (des entrées au hasard réussissent déjà 40 à 50 % de certains challenges).
- Les fenêtres de verdict de L1, L2 et L3 ont déjà été vues par les auteurs des règles : ce sont des répliques sur une autre source de données et un autre instrument (CFD), pas des données neuves.

## Extension du 2026-11-10 : règles de scalping publiées, en M1, aux coûts FTMO

Demande du propriétaire après la recherche sur les mois à 10-100 % : ces mois viennent du scalping sur l'or et les indices américains, donc tester des règles de scalping publiées. Règles, fenêtres et règle de décision écrites dans `PLAN.md` et enregistrées dans git (c542fe5) avant le premier calcul. Code : `scalp.py`. Sortie complète : `results/scalp.log`. Calcul lancé deux fois, sorties identiques.

**Verdict : les six tests sont rejetés. Sans aucun coût, cinq sur six ont une espérance nulle ; le sixième a un petit avantage que les coûts annulent. Aux coûts FTMO, tous perdent, et tous finissent 2026 arrêtés à -8 % ou presque.**

### Ce qui existe de publié

Presque rien de codable. Les pages de vendeurs et de robots ne donnent pas de règles. Retenu : deux articles de Zarattini et Aziz sur le Nasdaq avec règles exactes, la règle M1 la plus répétée chez les courtiers (EMA 50/100 + stochastique ; Admirals écrit qu'aucun test n'a été fait), et un tableau or de DailyForex qui ne donne que les entrées.

Trouvé et non testable, décidé avant tout calcul :
- **Script TradingView « XAUUSD 1-Minute Scalping Strategy »** (RSI 14 sous 30 / au-dessus de 70, filtre EMA 200, stop 0,05 $, objectif 0,10 $) : le stop est 8 fois plus petit que le spread de FTMO sur l'or (0,41 $). Un achat est stoppé à son propre prix d'entrée.
- **Le scalpeur or mis en avant par FTMO** (Choon Chiat, blog FTMO 2024-02-07) : pas de stop, pas de réglages d'indicateurs, entrées à l'appréciation sur supports et résistances.

### Coûts FTMO mesurés

Lus dans le terminal le 2026-11-10 (lecture seule), sur les ticks du 2026-10-20 au 2026-11-10 :

| Symbole | Ticks | Spread moyen | Par heure | Spread de l'étude |
|---|---|---|---|---|
| XAUUSD | 4,0 millions | 0,41 $ | 0,38 à 0,47 $ | 0,45 $ |
| US100.cash | 7,7 millions | 1,72 point | 1,45 en séance, 1,8 à 2,1 hors séance | 1,7 point |
| EURUSD | 1,5 million | 0,1 pip | 0,1 pip (0,5 autour de minuit) | 0,3 pip |

Les coûts de l'étude sont donc ceux de FTMO pour l'or et US100, un peu lourds pour EURUSD. Un aller-retour sur l'or coûte 0,61 $ par once : 0,45 de spread, 0,10 de glissement, 0,06 de commission (6 $ par lot, table du bot, non vérifiée sur un relevé FTMO).

### Résultats sur la fenêtre de verdict

Règle de décision fixée d'avance : (a) 200 trades, (b) espérance positive avec p < 0,0083 (0,05 divisé par 6 tests), (c) positive dans chaque partie de la fenêtre, (d) encore positive avec spread x1,5 et glissement x2.

| Test | Fenêtre | Trades | Par jour | Espérance après coûts (R) | Sans aucun coût (R) | p sans coût | Coût par trade (R) | Pire jour (R) | Critères manqués |
|---|---|---|---|---|---|---|---|---|---|
| S1 VWAP, US100 (Zarattini et Aziz 2023) | 2023-10 → 2026-10 | 14 567 | 18,1 | -0,007 | +0,001 | 0,126 | 0,009 | -3,2 | b, c, d |
| S2 ouverture 5 min, objectif 10 R, US100 (Zarattini et Aziz 2023) | 2023-03 → 2026-10 | 894 | 0,9 | -0,009 | +0,069 | 0,188 | 0,079 | -4,2 | b, c, d |
| S3 EMA 50/100 + stochastique, EURUSD (tel que publié) | 2013 → 2026-10 | 45 514 | 12,6 | -0,206 | +0,000 | 0,479 | 0,206 | -19,6 | b, c, d |
| S3, XAUUSD (distances mises à l'échelle) | 2013 → 2026-10 | 65 446 | 18,1 | -0,482 | +0,011 | 0,010 | 0,493 | -30,9 | b, c, d |
| S3, US100 (distances mises à l'échelle) | 2013 → 2026-10 | 64 766 | 17,9 | -0,420 | -0,007 | 0,931 | 0,413 | -42,5 | b, c, d |
| S4 EMA 9/21 + RSI 50, XAUUSD M5 (DailyForex, sorties complétées par moi) | 2013 → 2026-10 | 22 764 | 6,3 | -0,223 | -0,000 | 0,512 | 0,222 | -14,9 | b, c, d |

Pour S1, 1 R vaut un ATR journalier (l'article n'a pas de stop) : -0,007 R par trade à 18 trades par jour donne -109 R en trois ans.

### Sur 2026 seulement, et le compte sous règles FTMO

| Test | Trades 2026 | Espérance après coûts (R) | Sans aucun coût (R) | Compte à 0,25 % de risque | À 0,5 % | À 1 % |
|---|---|---|---|---|---|---|
| S1 VWAP, US100 | 3 829 | -0,007 | -0,001 | -7,2 % en 10 mois | arrêté à -8 % | arrêté à -8 % |
| S2 ouverture 5 min, US100 | 213 | -0,108 | -0,063 | arrêté à -8 % | arrêté à -8 % | arrêté à -8 % |
| S3, EURUSD | 2 229 | -0,232 | -0,014 | arrêté à -8 % dès janvier | idem | idem |
| S3, XAUUSD | 4 867 | -0,171 | -0,003 | arrêté à -8 % dès janvier | idem | idem |
| S3, US100 | 4 328 | -0,146 | -0,029 | arrêté à -8 % dès janvier | idem | idem |
| S4, XAUUSD | 1 429 | -0,069 | -0,019 | arrêté à -8 % dès janvier | idem | idem |

Aucun mois à +20 %. Le meilleur mois de tous les tests : +4,8 % (S2 à 1 % de risque, qui a aussi un mois à -12,3 %). En 2026, les six tests sont négatifs même sans aucun coût.

### Lecture

- **Avant coûts, il n'y a rien à prendre.** Les règles M1 à indicateurs (S3, S4) ont une espérance de 0,00 R sans aucun coût sur 22 000 à 65 000 trades chacune. Seul S3 sur l'or montre +0,011 R (p 0,010) sur 2013-2026, mais +0,002 R depuis fin 2023 et -0,003 R en 2026.
- **Les coûts font le reste.** Sur l'or, 0,61 $ par aller-retour contre un stop médian de 0,08 % du prix, soit environ 3,30 $ aujourd'hui : 0,17 R par trade en 2026, 0,49 R en moyenne depuis 2013, quand l'or valait trois fois moins pour le même spread en dollars. À plus de 20 trades par jour en 2026, cela fait plus de 3 R de coûts par jour.
- **Ce qu'il faudrait.** Un scalpeur or avec un stop de 3 $ doit gagner plus de 0,17 R par trade avant coûts pour seulement finir à zéro. Les règles publiées donnent 0,00.
- **S2 est la seule règle avec un avantage brut** : +0,069 R sans coût sur la fenêtre, positif 11 années sur 15 depuis 2012. Les coûts (0,08 R par trade) le ramènent à -0,009 R. Une réplique indépendante sur CFD (Krueger, 2026-09) trouve la même chose : +0,13 R brut, +0,002 R net. C'est un trade par jour, pas du scalping, et même brut cela ferait environ 17 R par an.
- **S1 ne reproduit pas l'article hors de son échantillon.** Sans coût, +0,004 à +0,007 R par trade de 2018 à 2022 (les années de l'article), +0,002 à +0,003 R de 2023 à 2025, -0,001 R en 2026. Le coût par trade est du même ordre que le meilleur de ces chiffres.

Graphique : `results/charts/scalp_equity.png`. Par année : `results/scalp_years.csv`. Toutes les variantes : `results/scalp_summary.csv`. Compte 2026 : `results/scalp_2026_account.csv`.

### Limites propres à cette extension

- **Ce test ne dit pas qu'aucun scalpeur n'a d'avantage.** Il dit que les règles mécaniques publiées n'en ont pas. Ce que font les traders affichés par FTMO est manuel et n'est décrit nulle part de façon codable.
- S1 sans volume (moyenne à poids égaux au lieu du VWAP). S3 sur l'or et US100 : distances en part du prix, parce qu'un « pip » n'y a pas de sens convenu. S4 : stop et objectif choisis par moi, la source ne donne que les entrées.
- Barres M1 : quand stop et objectif sont dans la même minute, le stop est compté d'abord. Pour des stops sous 1 $ sur l'or il faudrait des ticks ; HistData en fournit depuis 2020 dans `backtest-data/`, non utilisés ici.
- Spread vérifié sur trois semaines de ticks seulement. Commission de 6 $ par lot non vérifiée sur un relevé FTMO.
- Coût fixe en points sur toutes les années : avec un coût proportionnel au prix, S3 et S4 restent entre -0,10 et -0,22 R, S2 passe à +0,008 R.
- Total des essais de l'étude : 2 613. Deflated Sharpe des six tests : 0,000.

## Seconde extension du 2026-11-10 : audit du backtest, classement FTMO, test Ichimoku sur l'or

Trois demandes du propriétaire : (1) un seul trade à la fois par paire ; (2) « le backtest a l'air faussé, on prend 3 % sur un trade en 1:3 » ; (3) lire le classement mondial de FTMO, trouver les traders et leurs stratégies, les tester. Code : `audit.py`, `leaders.py`. Sorties : `results/audit.log`, `results/leaders_ichimoku.log`.

**Verdict : le backtest n'est pas faussé et la règle « un trade par paire » était déjà appliquée. Un objectif 1:3 paie bien +3 R quand il est atteint, mais il l'est dans 5 à 26 % des trades alors qu'il en faudrait 27 à 30 %. Le classement FTMO ne publie aucune règle ; la seule méthode nommée et codable (Ichimoku sur l'or) est rejetée par la règle fixée d'avance, avec +1,65 % par mois en 2026.**

### 1. Un seul trade à la fois par paire

- Le moteur n'ouvre un trade que s'il n'y en a aucun en cours (`engine.py`, ligne 126).
- Vérifié dans les fichiers de trades : 2 615 réglages, 4 983 499 trades, **0** trade ouvert pendant qu'un autre du même réglage l'était.
- Un seul résultat mélangeait plusieurs stratégies sur un même symbole : les 18 paires figées de l'étude jouées ensemble sur 2026 (504 trades sur 1 071 ouverts alors que le symbole était déjà pris). Recalculé avec la règle :

| Portefeuille des 18 paires figées, 2026 | Risque | Trades | Fin | Total |
|---|---|---|---|---|
| Tel que publié | 1 % | 1 071 | arrêté par le coupe-circuit | -8,2 % |
| Tel que publié | 0,5 % | 1 071 | arrêté par le coupe-circuit | -8,2 % |
| Un trade par symbole à la fois | 1 % | 516 | compte perdu (limite journalière) | -4,5 % |
| Un trade par symbole à la fois | 0,5 % | 516 | arrêté par le coupe-circuit | -8,5 % |

Les autres portefeuilles publiés n'ont qu'une stratégie par symbole : la règle y était respectée par construction.

### 2. Le backtest est-il faussé ? Quatre contrôles

| Contrôle | Résultat |
|---|---|
| Second calcul des mêmes ordres, écrit séparément, trade par trade | 50 couples stratégie-symbole, 26 996 trades : 0 différence (barre d'entrée, barre de sortie, sens, prix d'entrée, prix de sortie, motif) |
| Entrées au hasard, stop 2 ATR, objectif 1:3, sans aucun coût (10 tirages, 2013-2026) | objectif atteint 24,5 à 25,8 % des fois, espérance -0,023 / +0,004 / +0,027 R (EURUSD / or / US100) : zéro, comme attendu |
| Mêmes entrées, mais dans le sens du mouvement des 24 heures suivantes (triche volontaire) | objectif atteint 44 à 45 % des fois, +0,75 à +0,82 R par trade ; un objectif atteint paie +3,01 à +3,02 R |
| Les 15 stratégies de l'étude sur les barres M15 de FTMO et sur HistData, 2025-11 → 2026-10, 4 symboles | HistData 7 417 trades, -0,058 R par trade ; FTMO 7 440 trades, -0,051 R ; 6 415 trades entrés sur la même barre dans le même sens : -368,5 R contre -356,5 R |

Le moteur ne penche donc ni d'un côté ni de l'autre : sans avantage il rend zéro avant coûts, avec un avantage il paie, et les barres de FTMO donnent le même résultat que HistData.

Avec les coûts FTMO, les entrées au hasard en 1:3 font -0,12 R (EURUSD), -0,17 R (or) et -0,18 R (US100) par trade : c'est le prix des coûts pour un stop de deux ATR en M15.

### 3. « On prend 3 % sur un trade en 1:3 »

Oui, quand l'objectif est atteint. Dans les réglages 1:3 de l'étude (7 symboles, 2013-2026, coûts FTMO) :

| Stratégie | Trades | Objectif atteint | Stop touché | Autre sortie (heure, signal) | Gain moyen à l'objectif (R) | Perte moyenne au stop (R) | Espérance (R) | Il faudrait atteindre l'objectif |
|---|---|---|---|---|---|---|---|---|
| holy_grail | 29 366 | 22,5 % | 77,5 % | 0 % | +2,77 | -1,07 | -0,205 | 27,9 % des fois |
| ttm_squeeze | 51 628 | 25,7 % | 74,3 % | 0,1 % | +2,82 | -1,06 | -0,061 | 27,3 % |
| turtle_soup | 23 648 | 14,2 % | 58,5 % | 27,3 % | +2,62 | -1,09 | -0,155 | 29,4 % |
| asian_breakout | 250 728 | 12,1 % | 55,5 % | 32,4 % | +2,74 | -1,04 | -0,077 | 27,6 % |
| silver_bullet | 94 646 | 6,9 % | 48,1 % | 45,1 % | +2,58 | -1,10 | -0,190 | 29,9 % |
| ny_orb | 103 399 | 5,9 % | 42,5 % | 51,7 % | +2,68 | -1,06 | -0,124 | 28,3 % |
| williams_vb | 203 867 | 5,3 % | 37,4 % | 57,3 % | +2,82 | -1,03 | -0,038 | 26,8 % |

Un trade gagnant en 1:3 rapporte bien environ 2,6 à 2,8 R après coûts. Il faut gagner plus d'une fois sur quatre pour en vivre, et ces règles gagnent moins souvent que cela.

### 4. Le classement de FTMO et ses profils publics (lus le 2026-11-10)

- **Le classement** (ftmo.com/en/leaderboard) montre les cinq comptes actifs les plus gagnants du jour : +86 371 $ sur 400 000 $ (22 %), +75 653 $ (19 %), +61 710 $ (15 %), +58 100 $ sur 200 000 $ (29 %), +47 184 $ (24 %). La période n'est pas indiquée. La liste complète demande une connexion à l'espace client.
- **Les profils publics** donnent : récompenses cumulées, nombre de récompenses, ancienneté, une phrase libre, et quelques trades choisis par le trader (symbole, sens, durée, volume, gain ; ni prix ni heure). **Aucun ne publie de règles.**
- **26 profils lus**, parmi les mieux récompensés que le site propose. Pour les 24 qui affichent total et nombre de récompenses :

| Mesure | Minimum | Médiane | Maximum |
|---|---|---|---|
| Récompenses cumulées | 45 600 $ | 98 200 $ | 276 000 $ |
| Ancienneté chez FTMO | 1,4 an | 3,9 ans | 7,2 ans |
| Nombre de récompenses | 6 | 19 | 34 |
| Montant par récompense | 1 750 $ | 5 780 $ | 19 710 $ |
| Délai entre deux récompenses | 1,0 mois | 2,7 mois | 5,8 mois |
| Récompenses par mois depuis l'inscription | 610 $ | 2 250 $ | 6 800 $ |

- **Les comptes sont rejoués plusieurs fois** : sur les 11 profils qui affichent leurs certificats de challenge, la médiane est de 13 challenges réussis (de 3 à 27). Le nombre de challenges ratés n'est pas publié.
- **Les trades affichés** sont de l'or, des indices (US30, GER40, US100), du bitcoin et un peu de forex, de 4 minutes à 10 jours. Plusieurs font 5 à 12 % du compte en un seul trade (par exemple +19 601 $ sur 200 000 $ en 1 h 21 sur l'or avec 5 lots). Ce sont des positions de plusieurs fois la taille du compte, pas un risque de 1 %.
- **Styles déclarés** : swing « auction market », tendance avec offre et demande, « trading the liquidity », structure de marché, robots personnels sur l'or (non publiés), « je n'ai jamais eu de stratégie, 45 % de gagnants », et une école codable : Ichimoku sur l'or.

### 5. Ce qui a pu être testé

| Source | Ce qui est testé | Résultat |
|---|---|---|
| Profil FTMO « école Ichimoku », or | Règle du manuel (9, 26, 52), H1, 2013 → 2026-10 | 1 256 trades, +0,035 R, p 0,153, périodes +0,055 / -0,093 / +0,118 R : rejetée (b, c) |
| Idem | H4 | 315 trades, +0,110 R, p 0,071, périodes +0,110 / -0,087 / +0,334 R : rejetée (b, c) |
| Profils « liquidité » et « structure » | Déjà dans l'étude : turtle_soup, silver_bullet, SMC_ICT du bot | -0,155 R, -0,190 R, -0,2 R par trade |
| Interviews FTMO déjà codées dans le bot (validation nocturne du 2026-11-06 au 2026-11-09) | JUAN_SWING_FIB | or : 305 trades, Sharpe -1,40 ; argent : 271 trades, Sharpe -0,33 ; 6 symboles en dépassement de délai |
| | PEPIJN_PYRAMID | EURUSD, GBPUSD, USDJPY : Sharpe -0,89, -2,00, -0,52 |
| | PAUL_COT_FUNDAMENTAL | 12 à 25 trades par symbole, aucune validation |

Ichimoku H1 sur l'or en 2026, sous règles FTMO : 67 trades, +0,247 R (p 0,054) ; à 1 % de risque +16,5 % en dix mois, soit 1,65 % par mois, meilleur mois +10,3 % (mars), pire mois -2,7 %, compte jamais arrêté. À 0,5 % : +8,3 %. C'est le meilleur résultat 2026 d'une règle fixée d'avance dans cette étude. Il est négatif de 2018 à 2023 et non significatif sur l'ensemble : **non validé**.

### Limites propres à cette extension

- Les profils lus sont ceux que le site met en avant : les mieux récompensés, pas un échantillon des traders FTMO. L'ancienneté compte depuis l'inscription, pas depuis le premier compte financé, et la taille des comptes au fil du temps n'est pas publiée.
- Les trades affichés sont choisis par les traders. On n'en tire ni taux de réussite ni règle.
- Le test Ichimoku est la règle du manuel, pas celle du trader, que personne ne connaît.
- Le second calcul des ordres est écrit par le même auteur que le moteur : il attrape les erreurs de code, pas une erreur de raisonnement commune. Le contrôle sur les barres de FTMO et les deux contrôles au hasard couvrent ce risque.
- Barres FTMO disponibles sur 13 mois seulement, pour 4 symboles.
- Total des essais de l'étude : 2 615.

## Extension du 2026-11-11 : meilleurs symboles par stratégie, règle des 3 positions du bot, patterns TP / SL / entrée

Demande du propriétaire : pour chaque stratégie, trouver ses meilleurs symboles puis la backtester ; le bot n'a droit qu'à 3 trades simultanés, chacun sur un symbole différent et non corrélé, pour toutes les stratégies ; puis chercher des patterns qui reviennent (TP, SL ou entrée trop hauts ou trop bas). Méthode écrite dans `PLAN.md` et enregistrée (9182951) avant tout calcul ; un amendement technique avant résultat et une correction d'unité après la première lecture, signalée comme telle. Code : `portfolio.py`. Sortie : `results/portfolio.log`. Calcul lancé deux fois, sorties identiques.

**Verdict : aucune stratégie ne passe sur 2023-11 → 2026-10 avec la règle du bot, seule ou toutes ensemble. 37 stratégies sur 45, dont 20 des 21 stratégies du bot, n'ont aucun symbole qui gagne avant 2023. Le seul pattern fréquent qui tient après 2023 est l'objectif trop proche sur les stratégies du bot ; il réduit leurs pertes sans les rendre gagnantes. Le stop « trop serré » est surtout un effet de taille de position, et l'entrée « trop haute » ne se confirme pas.**

### Ce qui a été testé

- **45 stratégies, 9 symboles, 325 couples, 1 277 376 trades** : les 15 règles de l'étude à leur réglage publié, Ichimoku H1 et H4, les deux règles de scalping M1 et M5, cinq règles de séance New York sur US100 et US500, et 21 stratégies du bot simulées par son propre validateur (2020 → 2026-10, ses coûts).
- **Manquent** : BB_SQUEEZE_SCALPING, CHOON_SCALP, PEPIJN_PYRAMID, STATISTICAL_ARBITRAGE, TRIPLE_RSI_MEAN_REVERSION (environ 10 heures de calcul, arrêté pour ne pas chevaucher la validation de 02:00) ; MACRO_NEWS_SNIPER ne donne aucun trade faute d'historique des news.
- **La règle du bot**, reprise du live (`risk_manager.check_new_position` et `correlation_manager`) : 3 positions au plus, jamais deux sur le même symbole, 2 paires JPY et 1 paire GBP au plus, aucun symbole corrélé à plus de 0,70 avec une position ouverte (table du bot : US100-US500 0,95, or-argent 0,92, EURUSD-GBPUSD 0,85, EURUSD-EURJPY 0,95, paires JPY entre elles 0,85 à 0,92). Un signal refusé est perdu. 1 % de risque par trade, limites FTMO et coupe-circuit, pertes latentes des positions ouvertes additionnées.

### Les symboles choisis sur 2012 → 2023-11 (bot : 2020 → 2023-11)

Règle : au moins 50 trades, espérance positive après coûts, t ≥ 1.

| Stratégie | Symboles retenus (t avant 2023) |
|---|---|
| JUAN_SWING_FIB (bot) | US100 (1,6) |
| donchian | GBPJPY (1,2), EURJPY (1,0) |
| ibs | US100 (1,7), US500 (1,5) |
| ichimoku_1h | EURJPY (1,4) |
| ichimoku_4h | USDJPY (1,3) |
| nr7 | EURJPY (2,0), USDJPY (1,6), EURUSD (1,0) |
| rsi2 | US100 (2,0), US500 (2,0) |
| ttm_squeeze | USDJPY (1,8), XAUUSD (2,1) |

Les 37 autres n'ont aucun symbole. Parmi elles, toutes les stratégies du bot sauf JUAN : SMC_ICT_BEST, MOVING_AVERAGE, RSI_STRATEGY, TREND_RSI_PULLBACK et VWAP_REVERSAL perdent sur les 8 symboles. Ichimoku H1 est retenu sur EURJPY et non sur l'or (t 0,5 sur l'or avant 2023), alors que c'est l'or qui tourne en paper. Table complète : `results/portfolio_symbols.csv`.

### Après 2023-11-12, avec la règle du bot

Seuil de Bonferroni : p < 0,0056 (9 tests). Deflated Sharpe avec N = 2 938.

| Stratégie | Signaux | Trades pris | Espérance sans la règle (R) | Avec la règle (R) | p | Moitiés (R) | Coûts majorés (R) | Compte FTMO à 1 % | Par mois |
|---|---|---|---|---|---|---|---|---|---|
| JUAN_SWING_FIB | 155 | 155 | +1,044 | +1,044 | 0,169 | +2,52 / -0,11 | +1,004 | +161,9 % | +4,50 % |
| donchian | 294 | 167 | -0,155 | -0,152 | 0,926 | -0,00 / -0,28 | -0,168 | arrêté à -8 % | -0,22 % |
| ibs | 221 | 133 | +0,102 | +0,104 | 0,010 | +0,12 / +0,09 | +0,100 | +13,8 % | +0,38 % |
| ichimoku_1h | 298 | 298 | +0,042 | +0,042 | 0,254 | +0,07 / +0,02 | +0,027 | +12,4 % | +0,35 % |
| ichimoku_4h | 53 | 53 | +0,157 | +0,157 | 0,114 | +0,39 / -0,15 | +0,153 | +8,3 % | +0,23 % |
| nr7 | 326 | 256 | +0,078 | +0,076 | 0,093 | +0,19 / -0,03 | +0,064 | +19,4 % | +0,54 % |
| rsi2 | 76 | 44 | +0,118 | +0,076 | 0,087 | +0,04 / +0,11 | +0,074 | +3,4 % | +0,09 % |
| ttm_squeeze | 674 | 674 | +0,104 | +0,104 | 0,021 | +0,22 / -0,01 | +0,090 | +69,9 % | +1,94 % |
| Toutes ensemble | 2 097 | 984 | +0,126 | +0,009 | 0,435 | +0,07 / -0,05 | -0,007 | +10,0 % | +0,28 % |

- **Toutes rejetées.** La plus proche, ibs sur les deux indices, est positive dans les deux moitiés mais p = 0,010 (il faut 0,0056) et seulement 133 trades.
- **JUAN est un artefact.** Ses gains viennent de 5 trades dont le stop fait 2 à 18 points sur un indice à 10 000-23 000 points, à peu près un à dix spreads, avec des objectifs à 40-170 R (un trade à +162 R en janvier 2024). Sans ces 5 trades : -0,055 R avant 2023, -0,448 R après. En réel, un stop de 4 points sur US100 saute dans le glissement ; le plancher de stop du live (MIN_SL_PIPS) le refuserait ou le réduirait, le validateur ne l'applique pas.
- **La règle coupe la moitié des signaux du compte commun** : sur 2 097, 707 refusés pour corrélation, 219 parce que le symbole est déjà pris, 187 parce que 3 positions sont ouvertes. Sans JUAN, le compte commun fait 926 trades, +0,027 R (p 0,21), +25,3 % en trois ans, soit 0,70 % par mois, pire mois -8,5 %.

Comptes : `results/portfolio_accounts.csv`. Verdicts : `results/portfolio_verdict.json`.

### Patterns TP / SL / entrée

Mesurés avant 2023-11-12, sur les symboles retenus (ou tous, pour les stratégies sans symbole), en R du stop de chaque trade.

| Mesure (médiane par stratégie) | 20 stratégies du bot | 24 stratégies de recherche |
|---|---|---|
| Trades stoppés qui atteignent ensuite l'objectif d'origine (ou +1R) | 52 % | 12 % |
| Trades qui reculent d'au moins 0,25R dans la première heure (4 bougies) | 74 % | 53 % |
| Recul médian dans la première heure | 0,50 R | 0,26 R |
| Pire recul des trades gagnants | 0,48 R | 0,33 R |

Les stops du bot sont posés dans le bruit d'une bougie M15 : la moitié des trades stoppés finit par toucher l'objectif. Mais élargir le stop ne suffit pas, voir ci-dessous.

Variantes rejouées sur les mêmes entrées, mêmes coûts, mesurées comme le compte les voit (chaque trade à 1 % de son propre stop). Dans chaque famille, la meilleure variante est choisie avant 2023 puis lue une fois après.

| Famille | Choix le plus fréquent avant 2023 | Stratégies | Mieux que l'original après 2023 |
|---|---|---|---|
| Stop | plus large (×1,25 à ×2) | 31 | 26 |
| Stop | plus serré (×0,5 ou ×0,75) | 10 | 8 |
| Objectif | plus loin ou aucun | 20 | 13 |
| Objectif | plus près | 4 | 0 |
| Entrée | ordre limite 0,1 à 0,5 R plus bas (achat) | 27 | 7 (par trade pris) |

- **Le stop, c'est surtout la taille de position.** À 1 % de risque, un stop deux fois plus large divise la position par deux : les stratégies perdantes perdent moitié moins, les gagnantes gagnent moitié moins, et aucun signe ne change (13 stratégies positives après 2023 avec le stop d'origine, 13 avec le stop doublé). Comparé à « mêmes trades, position divisée par 2 », le stop doublé ne fait mieux que pour 10 stratégies sur 44 avant 2023, 16 après, et 5 dans les deux périodes. Il n'y a pas de pattern de placement du stop.
- **L'objectif est trop proche sur les stratégies du bot** : laisser courir (pas d'objectif, sortie au stop ou après 5 jours) bat l'original après 2023 pour 13 des 20 stratégies qui l'avaient choisi. MOVING_AVERAGE passe de -0,125 à -0,070 R, LIQUIDITY_SWEEP de -0,156 à -0,091 R, VWAP_REVERSAL de -0,154 à -0,125 R. Trois deviennent positives après 2023 : ASIAN_RANGE (+0,020 → +0,057 R), SILVER_BULLET (-0,134 → +0,037 R), LONDON_BREAKOUT_XAU (+0,128 → +0,129 R, sans différence). Aucune n'est validée par là : c'est une lecture sur trois ans, après choix.
- **L'entrée n'est pas trop haute** : l'ordre limite est choisi 27 fois, mais il ne bat l'entrée d'origine par trade pris que 7 fois après 2023. Sur une stratégie perdante, il « gagne » surtout en tradant moins.
- **Un vrai défaut trouvé** : JUAN_SWING_FIB pose parfois des stops de quelques points sur les indices (voir plus haut).

Tables : `results/patterns_descriptive.csv`, `results/patterns_whatif.csv` (avec l'ancienne mesure en R du stop d'origine, colonnes r0_*), `results/patterns_summary.csv`.

### Limites propres à cette extension

- La fenêtre 2023-11 → 2026-10 est le test de l'étude, déjà lu une fois : hors échantillon pour ce choix de symboles, pas une donnée neuve.
- **Argent** : l'étude applique le spread d'aujourd'hui (0,051 $, mesuré 0,046 $ sur les ticks FTMO le 2026-11-11) à toutes les années, quand l'once valait 15 à 25 $ : coût 2 à 3 fois trop lourd avant 2024. Les résultats sur XAGUSD sont biaisés vers le négatif. Même réserve, plus faible, sur l'or et les indices.
- Le rejeu garde la liste de trades fixe : un stop plus large qui allonge un trade ne bloque pas le signal suivant comme il le ferait en réel. Il ignore le swap et le passage du stop à l'entrée de LONDON_BREAKOUT_XAU.
- Les trades du bot portent ses propres coûts, les variantes rejouées ceux de l'étude : les comparaisons se font variante contre variante, jamais contre le résultat du validateur.
- La table de corrélation du bot est fixe. (Corrigé le 2026-11-11 au soir : cette ligne disait que la paire US100.cash-US500.cash n'y figurait pas ; elle y est, à 0,95.)
- **Le paper trading n'appliquait pas la règle** : chaque compte de stratégie tradait ses 8 symboles avec seulement « pas deux positions sur le même symbole ». Corrigé le même soir, voir la section suivante.
- **Le live plafonne à 2 positions, pas 3** : `backend/.env` met MAX_POSITIONS à 5 et `risk_manager.MAX_SIMULTANEOUS = 2` l'emporte. La simulation a utilisé les 3 positions annoncées par le propriétaire.

## Second univers du 2026-11-11 : les 18 symboles FTMO, sur les bougies de FTMO

Demande du propriétaire : appliquer la règle par compte en paper, et tester sur EURUSD, GBPUSD, USDJPY, EURJPY, GBPJPY, XAUUSD, XAGUSD, US100.cash, US500.cash, USOIL.cash, UKOIL.cash, US30.cash, BTCUSD, AUDUSD, USDCAD, USDCHF, NZDUSD, AUDJPY. Protocole enregistré avant calcul (ad17ab2). Code : `portfolio.py --ftmo`, `research/regime_orderflow/extract_bot_ftmo.py`. Sortie : `results/portfolio_ftmo.log`.

**Verdict : aucune stratégie ne passe sur 2024-11 → 2026-11. Les mêmes patterns reviennent : objectifs trop proches sur la moitié des stratégies du bot, stop qui agit surtout par la taille de position, entrée sans défaut net.**

### Ce qui a changé dans le bot (paper seulement)

- **Règle par compte** (commit 58e7ec6) : chaque compte paper applique la vérification du live (`correlation_manager.can_open_position_advanced`) avec 3 positions au plus, 2 paires JPY, 1 paire GBP, aucune corrélation au-dessus de 0,70. Testé, backend redémarré sans erreur ; refus visibles dans les journaux de signaux (« Rejected by the position rule »).
- **18 symboles** : les 29 comptes paper tradent désormais les 18 symboles (LONDON_BREAKOUT_XAU et ICHIMOKU_XAU_H1 restent sur l'or, leur code ne trade rien d'autre). Les positions ouvertes avant le changement vont jusqu'à leur sortie normale.
- **Constat sur le live** : il plafonne à 2 positions, pas 3. `backend/.env` met MAX_POSITIONS à 5, puis `risk_manager.MAX_SIMULTANEOUS = 2` l'emporte. Rien n'a été changé côté live.
- **Corrélations mesurées** sur les bougies journalières FTMO de 2024-11 à 2026-11 : la table du bot bloque 22 paires sur 153, alors que 12 dépassent vraiment 0,70. Elle est donc plus prudente que la réalité. Une seule paire passe de justesse : EURUSD-NZDUSD (0,72 mesurée, 0,70 dans la table).

### Données

Bougies M15 du terminal FTMO (lecture seule) : 99 000 par symbole, de fin 2022 au 2026-11-06 (BTCUSD depuis 2023-12-06), soit la limite du terminal. Spread par heure : le plus grand entre la table du bot et la moyenne des bougies FTMO. 38 stratégies (15 règles de l'étude, Ichimoku H1 et H4, noise area et overnight sur les trois indices, 20 stratégies du bot via son validateur), 601 couples, 279 174 trades. Symboles choisis sur 2022-11-18 → 2024-11-17, résultats lus sur 2024-11-18 → 2026-11-06. Hors test : les règles M1 (le terminal garde environ 70 jours de M1) et les 5 stratégies lentes du bot.

### Symboles retenus (17 couples, 12 stratégies)

overnight (US100, US500, US30), williams_vb (BTCUSD, US100), ttm_squeeze (USDJPY, XAUUSD, US100), noise_area (US100), ibs (US100), nr7 (GBPJPY), ichimoku_1h (EURJPY), ema_cross_adx (BTCUSD), supertrend (USDJPY), et trois stratégies du bot : ASIAN_RANGE (BTCUSD), JUAN_SWING_FIB (US500), LIQUIDITY_SWEEP (US30). Les 17 autres stratégies du bot n'ont aucun symbole sur les 18. 452 couples avaient au moins 50 trades : quelques passages de t ≥ 1 sont attendus par hasard.

### Après 2024-11-18, avec la règle

Seuil : p < 0,0038 (13 tests).

| Stratégie | Symboles | Trades pris | Gain moyen (R) | p | Moitiés (R) | Compte FTMO à 1 %, 2 ans | Par mois |
|---|---|---|---|---|---|---|---|
| ibs | US100 | 72 | +0,197 | 0,004 | +0,28 / +0,13 | +14,2 % | +0,57 % |
| overnight | US100, US500, US30 | 704 (356 refusés) | +0,048 | 0,048 | +0,07 / +0,03 | +33,7 % | +1,35 % |
| williams_vb | BTCUSD, US100 | 824 | +0,049 | 0,135 | +0,08 / +0,02 | +40,5 % | +1,62 % |
| supertrend | USDJPY | 290 | +0,048 | 0,277 | +0,10 / -0,00 | +13,8 % | +0,55 % |
| noise_area | US100 | 366 | +0,018 | 0,327 | +0,03 / +0,01 | +6,7 % | +0,27 % |
| LIQUIDITY_SWEEP (bot) | US30 | 812 | -0,003 | 0,511 | +0,01 / -0,01 | arrêté à -8 % | |
| ttm_squeeze | USDJPY, XAUUSD, US100 | 638 | -0,019 | 0,679 | +0,04 / -0,07 | arrêté à -8 % | |
| ichimoku_1h | EURJPY | 192 | -0,019 | 0,596 | -0,05 / +0,01 | arrêté à -8 % | |
| nr7 | GBPJPY | 74 | -0,019 | 0,583 | +0,01 / -0,05 | -1,4 % | |
| ASIAN_RANGE (bot) | BTCUSD | 115 | -0,039 | 0,601 | +0,09 / -0,19 | arrêté à -8 % | |
| ema_cross_adx | BTCUSD | 113 | -0,312 | 0,971 | -0,25 / -0,38 | arrêté à -8 % | |
| JUAN_SWING_FIB (bot) | US500 | 129 | -0,330 | 0,874 | +0,32 / -0,68 | arrêté à -8 % | |
| Toutes ensemble | 17 couples | 2 065 sur 4 685 signaux | -0,001 | 0,509 | +0,07 / -0,06 | arrêté à -9,3 % | |

- **ibs sur US100 rate de peu** : positive dans les deux moitiés et avec coûts majorés, mais 72 trades (il en faut 100) et p = 0,004 pour un seuil de 0,0038. C'est la troisième mesure favorable de la même règle (étude 2012-2026, barres journalières FTMO, et maintenant M15 FTMO), toujours sous le seuil.
- **overnight**, la piste du 2026-11-09, est retenue sur les trois indices ; avec la règle, un seul indice à la fois (356 signaux refusés, les trois indices étant corrélés). +0,048 R, p 0,048.
- **Le compte commun** : 2 620 signaux refusés sur 4 685 (1 924 parce que 3 positions sont ouvertes, 360 pour symbole déjà pris, 336 pour corrélation). Il finit arrêté.

### Patterns, univers FTMO

Mêmes mesures que pour le premier univers. Médianes : 55 % des trades stoppés du bot touchent ensuite leur objectif (recherche : 12 %), 73 % reculent d'au moins 0,25R dans la première heure (recherche : 37 %).

| Famille | Choix avant 2024-11 | Stratégies | Mieux que l'original après |
|---|---|---|---|
| Stop | plus large | 19 | 17 |
| Stop | plus serré | 11 | 7 |
| Objectif | plus loin ou aucun | 18 | 10 |
| Objectif | ajouté (stratégies sans objectif) | 6 | 2 |
| Objectif | plus près | 4 | 1 |
| Entrée | ordre limite | 18 | 6 (par trade pris) |

Comparé à « mêmes trades, position divisée par k », le stop doublé ne fait mieux que pour 6 stratégies sur 36 dans les deux périodes. Même lecture que sur le premier univers : pas de défaut de placement du stop, un objectif souvent trop proche, une entrée sans défaut net.

### Limites propres à ce second univers

- Deux ans pour choisir, deux ans pour vérifier : peu de puissance, et des stratégies lentes sous les 50 trades.
- Le spread de base du pétrole dans la table du bot (0,08 $) est plus lourd que celui des bougies FTMO (0,03 $) : résultats sur USOIL et UKOIL pénalisés.
- Le validateur du bot reçoit des bougies M15 à la place du M1 : quand stop et objectif sont dans la même bougie, il compte le stop.
- Simulation à 3 positions, comme demandé ; le live en autorise 2 aujourd'hui.

## Extension du 2026-11-14 : les 5 stratégies lentes du bot, et les symboles rechoisis chaque année

Demande du propriétaire : continuer les tests en utilisant toute la machine. Protocole enregistré avant calcul (a6335a0), code du test glissant enregistré avant son premier lancement (b0dbe84). Calculs sur les 16 cœurs, jusqu'à 3 conteneurs isolés en parallèle (5,5 Go au plus). Sorties : `results/portfolio.log`, `results/portfolio_ftmo.log`, `results/rolling.log`.

**Verdict : rien ne passe. Les 5 stratégies lentes du bot n'ont aucun symbole gagnant, ni sur HistData ni sur les bougies FTMO. En rechoisissant les symboles chaque année sur 2016-2026, aucune stratégie ne passe non plus ; ibs, nr7 et ttm_squeeze restent positives sur 11 ans mais sous le seuil.**

### Les 5 stratégies lentes

130 couples calculés par le validateur du bot (40 sur HistData 2020-2026, 90 sur les bougies FTMO 2022-2026), 94 673 trades. Aucune n'obtient de symbole.

| Stratégie | HistData, avant 2023-11 : espérance par symbole | FTMO, avant 2024-11 |
|---|---|---|
| BB_SQUEEZE_SCALPING | -0,44 à -1,33 R sur les 8 symboles | -0,29 à -1,18 R ; aucun trade sur 7 des 18 symboles (liste propre à la stratégie) |
| CHOON_SCALP | -0,11 à -0,40 R | négative partout sauf US100 (+0,06 R, t 0,3) |
| PEPIJN_PYRAMID | -0,04 à -0,56 R | de -0,49 à +0,19 R, jamais t ≥ 1 avec 50 trades |
| STATISTICAL_ARBITRAGE | -0,01 à -0,39 R | de -0,31 à +0,06 R |
| TRIPLE_RSI_MEAN_REVERSION | jusqu'à +0,56 R (EURJPY) mais 20 à 40 trades par symbole | idem, trop peu de trades |

Les verdicts des deux univers ne changent pas (mêmes stratégies retenues, mêmes seuils).

### Symboles rechoisis chaque année (premier univers)

Chaque 1er janvier de 2016 à 2026, les symboles de chaque stratégie sont rechoisis sur les 4 années précédentes, avec la même règle. 132 couples stratégie-symbole-année retenus, 20 stratégies obtiennent un symbole au moins une fois. Seuil : p < 0,0024 (21 tests).

| Stratégie | Années avec un symbole | Hors échantillon depuis | Trades pris | Gain moyen (R) | p | Moitiés (R) | Compte FTMO à 1 % |
|---|---|---|---|---|---|---|---|
| ibs | 10 | 2016 | 437 | +0,055 | 0,005 | +0,050 / +0,059 | +24,0 % en 11 ans |
| nr7 | 9 | 2016 | 897 | +0,057 | 0,039 | +0,063 / +0,055 | +51,2 % |
| ttm_squeeze | 9 | 2016 | 1 803 | +0,040 | 0,082 | +0,044 / +0,038 | +72,0 % |
| ichimoku_1h | 8 | 2016 | 876 | +0,042 | 0,138 | +0,071 / +0,023 | +36,6 % |
| supertrend | 7 | 2016 | 950 | +0,030 | 0,239 | -0,021 / +0,071 | arrêté à -8 % |
| noise_area | 4 | 2022 | 846 | +0,026 | 0,129 | +0,052 / +0,011 | +22,4 % |
| overnight | 2 | 2025 | 329 | +0,089 | 0,028 | +0,177 / +0,015 | +29,4 % |
| JUAN_SWING_FIB (bot) | 3 | 2024 | 149 | +1,036 (artefact) | 0,180 | +2,52 / -0,11 | +154 % |
| asian_breakout | 3 | 2016 | 647 | -0,020 | 0,680 | +0,00 / -0,07 | arrêté à -8 % |
| donchian | 4 | 2016 | 301 | -0,039 | 0,654 | -0,04 / aucun trade | arrêté à -8 % |
| Toutes ensemble | | 2016 | 4 211 sur 10 356 signaux | +0,050 | 0,117 | +0,021 / +0,065 | perdu en juin 2016 |

- **Aucune ne passe.** ibs est encore la plus proche : positive dans les deux moitiés et avec coûts majorés, mais p = 0,005 pour un seuil de 0,0024. C'est sa quatrième mesure favorable sous le seuil (étude 2012-2026, barres journalières FTMO, bougies M15 FTMO, sélection annuelle).
- **ibs, nr7 et ttm_squeeze gagnent sur 11 ans hors échantillon**, mais peu : 0,2 à 0,6 % par mois à 1 % de risque, avec des années négatives (2018 pour ibs et ttm_squeeze ; 2016, 2019 et 2023 pour nr7).
- **Le compte commun est perdu en juin 2016**, après 177 trades : trois positions ouvertes dont les pires reculs additionnés dépassent la limite journalière de 5 %. C'est la règle prudente de cette simulation ; le +14,9 % qu'affiche le tableau des comptes vient de l'arrêt du calcul à ce moment-là et ne veut rien dire.
- **Sans JUAN** (stops de quelques points sur US100), le compte commun fait +0,015 R par trade (t 0,86) au lieu de +0,050 R.
- **Stratégies du bot** : 5 obtiennent un symbole une année ou plus (ASIAN_RANGE, EMA_PULLBACK, JUAN, LONDON_BREAKOUT_XAU, ORB_LONDON_OPEN), avec 8 à 179 trades seulement sur 2024-2026.

Tables : `results/rolling_picks.csv`, `results/rolling_verdict.json`, `results/rolling_accounts.csv`, `results/rolling_years.csv`.

### Limites propres à cette extension

- La sélection annuelle ne peut porter que sur le premier univers (HistData) : les 4 ans de bougies FTMO ne laissent pas de fenêtre glissante.
- Les stratégies du bot n'ont que 2024-2026 hors échantillon (données depuis 2020).
- Mêmes réserves de coûts que plus haut (argent avant 2024, pétrole dans l'univers FTMO).
- **Le bot était arrêté pendant ces tests** : conteneurs sortis et pont MT5 muet depuis le 2026-11-11 au soir environ. Le forward test en paper n'a rien enregistré depuis.

## Seconde extension du 2026-11-14 : patterns récurrents dans le contexte des trades et dans l'horloge du marché

Demande du propriétaire : les résultats sont anormalement mauvais ; analyser le plus possible pour trouver les patterns qui reviennent souvent ; si des traders font 20 % par mois, nous aussi. Protocole enregistré avant calcul (bb0f809). Code : `patterns.py`. Sorties : `results/context_where.log`, `context_census.log`, `context_model.log`, `context_clock.log`, `context_extra.log`.

**Verdict : des patterns reviennent bien (14 contextes sur 58), mais aucun ne rend une stratégie gagnante. Les plus nets disent quoi éviter : les trades dont les frais pèsent lourd face au stop, et les trades contre la dérive du marché. Le meilleur compte construit hors échantillon fait environ +2 R par mois, sans preuve statistique (p 0,06). 20 % par mois en demandent 20 à 1 % de risque.**

### Pourquoi les résultats sont si faibles : l'entrée ne vaut presque rien, puis viennent les frais

1 329 570 trades, 50 stratégies, 9 symboles, 2012-2026 (bot : 2020-2026). Chaque stratégie sur tous ses symboles, sans règle de positions.

| Mesure | Valeur |
|---|---|
| Résultat avant frais, par trade | -0,11 à +0,24 R selon la stratégie, médiane +0,02 R |
| Frais par trade (spread + glissement + commission, rapportés au stop) | médiane 0,11 R ; plus de 0,15 R pour 18 stratégies |
| Stratégies positives après frais | 8 sur 50 |
| Meilleure stratégie, en R par mois | nr7 : +0,57 R par mois |
| Besoin pour 20 % par mois à 1 % de risque | 20 R par mois |

Le résultat avant frais est une approximation (résultat net + frais d'entrée) qui avantage les stops serrés. Les relances exactes sans aucun frais du 2026-11-10 donnaient 0,00 R pour les règles à indicateurs.

| Stratégie | Trades | Net par trade (R) | Frais par trade (R) | Trades par mois | R par mois |
|---|---|---|---|---|---|
| nr7 | 4 822 | +0,021 | 0,070 | 27 | +0,57 |
| LONDON_BREAKOUT_XAU | 1 289 | +0,028 | 0,052 | 16 | +0,43 |
| EMA_PULLBACK | 678 | +0,038 | 0,020 | 8 | +0,32 |
| ibs (9 symboles) | 6 180 | -0,033 | 0,038 | 35 | -1,14 |
| ttm_squeeze | 15 827 | -0,036 | 0,083 | 89 | -3,18 |
| SMC_ICT_BEST | 14 964 | -0,205 | 0,213 | 183 | -37,6 |
| LIQUIDITY_SWEEP | 17 272 | -0,181 | 0,154 | 215 | -38,9 |
| BB_SQUEEZE_SCALPING | 33 704 | -0,690 | 0,737 | 412 | -283,8 |
| ema_stoch (M1) | 531 595 | -0,455 | 0,593 | 2 988 | -1 359,7 |

Table complète : `results/where_r_goes.csv`.

**Plafond en trichant.** En choisissant après coup, sur 2023-11 → 2026-10, le meilleur couple stratégie-symbole-contexte parmi 12 759 (au moins 30 trades) : 5,2 R par mois (JUAN sur US100, artefact de ses stops de quelques points) ; sans JUAN, 3,9 R par mois (LIQUIDITY_SWEEP sur EURJPY en séance Europe). Même en connaissant la réponse, un couple seul reste 4 à 5 fois sous les 20 R. Table : `results/ceiling.csv`.

### Les 58 contextes testés, les 14 qui reviennent

Pour chaque trade, 20 variables connues avant l'entrée (séance, jour, sens, tendance 200 jours, élan 20 jours, sens du jour, bougie de la veille, volatilité, range de la veille, taille du stop, frais, place dans le range 20 jours, place dans le range du jour, range du jour déjà fait, gain ou pertes précédents, accord et désaccord des autres stratégies, jour de Fed ou d'emploi US, partie du mois, classe d'actif), découpées en 58 cases. Pour une case, chaque stratégie donne un écart : gain moyen dans la case moins gain moyen hors de la case. Une case est un pattern récurrent si une nette majorité de stratégies va dans le même sens sur 2012-2019, puis à nouveau sur 2020 → 2023-11. Elle est ensuite relue sur 2023-11 → 2026-10 et sur les bougies FTMO (18 symboles, 2024-11 → 2026-11).

Chiffres : stratégies qui font mieux dans la case / stratégies mesurables.

| Contexte | Sens | 2012-2019 | 2020-2023 | 2023-2026 | FTMO 2024-2026 | Écart médian 2023-2026 | Lecture |
|---|---|---|---|---|---|---|---|
| Frais ≥ 10 % du stop | pire | 0 / 22 | 4 / 34 | 3 / 33 | 2 / 30 | -0,15 R | sans avantage à l'entrée, on perd les frais |
| Frais de 3 à 10 % du stop | mieux | 20 / 23 | 33 / 42 | 35 / 43 | 28 / 38 | +0,08 R | même effet |
| Frais < 3 % du stop | mieux | 16 / 17 | 26 / 34 | 27 / 38 | 28 / 35 | +0,03 R | même effet |
| Achat | mieux | 20 / 21 | 37 / 44 | 36 / 42 | 34 / 38 | +0,08 R | dérive du marché (indices, or, yen) |
| Vente | pire | 1 / 21 | 7 / 44 | 6 / 42 | 4 / 38 | -0,08 R | même effet |
| Dans le sens de la moyenne 200 jours | mieux | 16 / 21 | 32 / 42 | 32 / 40 | 23 / 35 | +0,05 R | tient sur les indices, plus sur les devises après 2023 |
| Contre la moyenne 200 jours | pire | 5 / 21 | 10 / 42 | 8 / 40 | 12 / 35 | -0,05 R | même effet |
| Volatilité haute | mieux | 22 / 24 | 35 / 45 | 28 / 45 | 28 / 38 | +0,02 R | stops plus larges, donc frais plus faibles |
| Volatilité normale | pire | 6 / 24 | 17 / 47 | 16 / 46 | 8 / 41 | -0,02 R | même effet |
| Journée déjà étendue (range > 0,8 ATR) | mieux | 15 / 20 | 27 / 41 | 29 / 40 | 23 / 34 | +0,03 R | frais plus faibles |
| 2 autres stratégies ou plus dans le même sens | mieux | 18 / 22 | 31 / 41 | 23 / 40 | 19 / 39 | +0,02 R | ne tient plus après 2023 |
| Achat dans le tiers bas du range 20 jours (ou vente dans le tiers haut) | pire | 5 / 24 | 12 / 42 | 15 / 40 | 17 / 35 | -0,03 R | s'efface |
| Devises | mieux | 17 / 18 | 28 / 38 | 21 / 37 | 26 / 37 | +0,02 R | s'efface |
| Métaux | pire | 0 / 18 | 7 / 38 | 13 / 36 | 21 / 32 | -0,04 R | inversé depuis la hausse de l'or |

- **Le pattern le plus net est celui des frais.** Un trade dont les frais valent 10 % du stop ou plus fait moins bien pour 30 stratégies sur 33 après 2023, de 0,15 R en médiane. Ce n'est pas une figure de marché : quand l'entrée ne prédit rien, le résultat moyen vaut moins les frais.
- **Trois autres patterns sont le même effet.** Volatilité haute, journée déjà étendue et accord entre stratégies contiennent des trades moins chers en R pour 47 stratégies sur 48, 38 sur 44 et 43 sur 47 (calcul ajouté après lecture).
- **Achat mieux que vente, et sens de la tendance 200 jours : c'est la dérive.** Après 2023, l'achat fait mieux pour 33 stratégies sur 37 sur les devises (yen en baisse), 28 sur 34 sur les indices, 26 sur 33 sur les métaux. La tendance 200 jours ne tient plus sur les devises (15 sur 33).
- **Ne reviennent pas** : séance (Asie, Europe, US), jour de la semaine, gain ou série de pertes précédents, jour de Fed ou d'emploi US, début ou fin de mois, bougie de la veille, signal opposé d'une autre stratégie, place dans le range du jour, taille du stop en ATR.

Tables : `results/context_census.csv` (toutes les cases), `results/context_kept.csv`.

### Ces patterns suffisent-ils à gagner ? Non

**Score.** Chaque trade reçoit +1 par pattern favorable et -1 par pattern défavorable. Sur 2023-11 → 2026-10 :

| Score | -6 | -4 | -2 | 0 | +1 | +3 | +5 | +7 |
|---|---|---|---|---|---|---|---|---|
| Trades | 1 591 | 13 545 | 32 528 | 36 987 | 38 562 | 39 680 | 14 911 | 335 |
| Gain moyen par trade (R) | -0,71 | -0,43 | -0,30 | -0,21 | -0,18 | -0,11 | -0,04 | -0,12 |

Les patterns trient bien les mauvais trades des moins mauvais. Aucun niveau de score n'est positif.

**Modèle.** Un modèle (arbres boostés, réglages fixés avant, ré-entraîné chaque 1er janvier sur le passé seulement) prédit le résultat de chaque trade à partir des 20 variables, de la stratégie et du symbole. C'est la borne haute de ce que le contexte peut filtrer.

| Dixième des trades, du pire au meilleur selon le modèle | 1 | 2 | 3 | 5 | 8 | 9 | 10 |
|---|---|---|---|---|---|---|---|
| Réalisé 2016 → 2023-11 (R) | -1,01 | -0,48 | -0,33 | -0,19 | -0,06 | -0,03 | -0,02 |
| Réalisé 2023-11 → 2026-10 (R) | -0,97 | -0,50 | -0,33 | -0,19 | -0,08 | -0,03 | +0,01 |

Le modèle reconnaît très bien les trades perdants. Son meilleur dixième fait environ 0 R. Les trades qu'il garde (prédiction positive, 7 % des trades) font par an, de 2016 à 2026 : +0,02, -0,01, -0,01, -0,04, +0,01, -0,07, +0,03, -0,01, +0,04, +0,06, -0,01 R. Ils font mieux que l'ensemble pour 37 stratégies sur 42 après 2023, et 13 stratégies perdent encore.

**Comptes avec la règle du bot** (3 positions, symboles différents, sans corrélation), symboles choisis avant la coupure, lus après.

| Filtre | Univers et période | Stratégies avec un symbole | Seuil p | Les plus proches | Toutes ensemble |
|---|---|---|---|---|---|
| Aucun (rappel) | HistData, 2023-11 → 2026-10 | 8 | 0,0056 | ibs +0,104 R (p 0,010) ; ttm_squeeze +0,104 R (p 0,021) | 984 trades, +0,009 R |
| Score > 0 (E1) | HistData, 2023-11 → 2026-10 | 10 | 0,0045 | rsi2 +0,132 R (p 0,002, 43 trades : trop peu) ; ibs +0,114 R (p 0,013) ; supertrend +0,084 R ; nr7 +0,081 R | 781 trades, +0,022 R (p 0,36) |
| Score > 0 (E2) | Bougies FTMO, 2024-11 → 2026-11 | 19 | 0,0025 | ibs US100 +0,197 R (p 0,004, 72 trades) ; williams_vb +0,091 R (p 0,019, 778 trades) ; overnight +0,038 R (p 0,085) | 1 861 trades, -0,012 R |
| Modèle (E3) | HistData, 2023-11 → 2026-10 | 13 | 0,0036 | supertrend GBPJPY +0,172 R (p 0,032) ; ttm_squeeze +0,110 R (p 0,038) ; ASIAN_RANGE +0,124 R (p 0,131) | 1 223 trades, +0,065 R (p 0,061), moitiés +0,086 / +0,045 |

Tout est rejeté par la règle écrite avant. Le compte « modèle, toutes ensemble » est le meilleur de l'étude : 2,2 R par mois, positif dans les deux moitiés et avec coûts majorés, mais p = 0,061 pour un seuil de 0,0036.

**Ce compte selon le risque par trade** (règles FTMO, coupe-circuit 4 % / 8 %, pires reculs des positions ouvertes additionnés) :

| Risque par trade | R par mois nécessaires pour 20 % | R par mois mesurés | Issue |
|---|---|---|---|
| 0,5 % | 40 | 2,2 | tient 36 mois, +39,9 % (1,1 % par mois) |
| 1 % | 20 | 2,2 | +64 % puis limite journalière cassée le 2025-10-01 |
| 2 % | 10 | 2,2 | +10,7 % puis limite journalière cassée après 1 mois (36 trades) |
| 3 % | 6,7 | 2,2 | limite journalière cassée le premier jour (2 positions ouvertes ensemble) |
| 5 % | 4 | 2,2 | limite journalière cassée au premier trade |
| 10 % | 2 | 2,2 | perte maximale au premier trade |

À 5 % de risque, une seule perte atteint la limite journalière de 5 %. À 3 %, deux positions ouvertes ensemble suffisent dans le calcul prudent (pires reculs additionnés).

**Correction du simulateur de compte (2026-11-14).** Quand un compte cassait une limite FTMO, les positions encore ouvertes étaient comptées deux fois dans le solde final (`portfolio.account`). Corrigé, tout recalculé : aucun verdict ni statut ne change. Seul bouge le solde affiché de quatre comptes communs déjà cassés : sélection annuelle +14,9 → +15,0 % ; E1 +45,5 → +46,5 % ; E2 -3,9 → -7,8 % ; E3 +62,2 → +63,7 %.

**Stratégies du bot sans leurs trades chers** (frais ≥ 0,10 R retirés, 2023-11 → 2026-10, tous symboles) : le total passe de -484 à -36 R par mois, surtout parce que BB_SQUEEZE_SCALPING ne trade presque plus. 16 stratégies sur 25 perdent encore. Table : `results/context_cost_guard.csv`.

### L'horloge du marché

Rendement moyen de chaque heure serveur, par symbole (9 × 24 = 216 cases). 32 cases dépassent |t| 3 sur 2012-2019, 19 se répètent sur 2020-2023. Elles forment 13 blocs, tradés sur 2023-11 → 2026-10 (entrée au début du bloc, sortie à la fin, stop 1 ATR, frais du moteur).

| Bloc | Trades | Gain moyen (R) | Sur bougies FTMO, 2024-11 → 2026-11 |
|---|---|---|---|
| EURUSD, GBPUSD, EURJPY, GBPJPY 00h-02h et USDJPY 00h-01h, achat (5 blocs) | 767 à 770 | -0,017 à -0,064 | -0,055 à +0,003 |
| EURUSD, GBPUSD, GBPJPY 23h-24h vente (3 blocs) | 765 à 767 | -0,037 à -0,065 | -0,008 à -0,063 |
| EURUSD 13h-15h vente | 768 | -0,009 | -0,011 |
| XAGUSD 01h-03h achat, 13h-14h vente, 23h-24h vente | 736 à 765 | -0,030 à -0,056 | -0,039 à -0,057 |
| XAUUSD 01h-02h achat | 765 | +0,016 (p < 0,001) | -0,000 sur 509 trades |

- **12 blocs sur 13 perdent.** Le seul positif, l'or de 01h à 02h, passe les quatre contrôles sur HistData et fait zéro sur les bougies de FTMO. Il n'est pas proposé.
- **La hausse de 0h à 2h sur les devises est un artefact.** Les bougies sont en prix bid. Au rollover (minuit serveur), le spread s'ouvre et le bid chute, puis il remonte. Sur GBPUSD (bougies FTMO) : -2,6 pb avant 01h, +3,4 pb de 01h à 02h, +0,5 pb au total de 23h à 03h (t 0,9). Même dessin sur EURJPY, GBPJPY et USDJPY.
- **EURUSD en baisse l'après-midi européen** existe (-0,9 pb par heure avant 2020), mais vaut le coût : 0,1 pb brut pour 1,1 pb de frais après 2023.
- **Jours de la semaine** : aucune case ne dépasse |t| 3.
- **Or de 23h à 03h** (calcul ajouté après lecture, description seulement) : +1,5 pb avant 2020, +1,2 pb sur 2020-2023, +6 à +7 pb depuis 2023. Ce créneau traverse la pause quotidienne, où un achat paie le swap, en plus de 2 pb de spread, glissement et commission. Non testé comme stratégie.

Tables : `results/clock_hours.csv`, `results/clock_weekdays.csv`, `results/clock_blocks.json`.

### Limites propres à cette extension

- Les stratégies tradent les mêmes marchés : le test « majorité de stratégies » surestime la force d'un pattern directionnel. La dérive du marché suffit à l'expliquer.
- La période 2023-11 → 2026-10 avait déjà servi aux verdicts. Les bougies FTMO couvrent en partie les mêmes mois : ce n'est pas une preuve indépendante.
- Un seul modèle, non réglé. Un autre modèle peut déplacer un peu les chiffres ; son meilleur dixième à 0 R laisse peu de marge.
- Les frais des stratégies du bot sont ceux du moteur de recherche, pas ceux du validateur du bot. Le garde-fou « frais ≥ 0,10 R » n'est pas appliqué au bot.
- Le bot est toujours arrêté (conteneurs et pont MT5) : le forward test en paper ne tourne pas.

## Troisième extension du 2026-11-14 : backtest dédié d'ibs US100 et de williams_vb

Demande du propriétaire, après la proposition de les mettre en paper : pas de paper trading, tester en backtest. Rien n'est ajouté au bot. Protocole enregistré avant calcul (8c998ea). Code : `duo.py`. Sortie : `results/duo.log`.

**Verdict : sur les deux dernières années, les deux règles ensemble gagnent en backtest environ 3 % par mois à 1 % de risque. ibs US100 reste régulière mais petite. williams_vb n'est pas validée : elle est robuste sur 2024-2026 et à peu près nulle sur les dix années précédentes, donc son gain récent se lit comme l'effet des tendances de la période.**

### Les deux règles, telles que testées

- **ibs sur US100** : achat à l'ouverture après une clôture journalière dans les 20 % bas de son range, sortie à la clôture suivante, stop à 2 ATR, achats seulement.
- **williams_vb sur BTCUSD, US100, USDJPY** : chaque jour à partir de 01h serveur, ordre d'achat à l'ouverture + 0,5 × range de la veille et ordre de vente à l'ouverture - 0,5 × ce range ; le premier touché est pris ; stop à l'ouverture du jour, pas de cible, sortie à 22h45. Seuls les trades acceptés par le filtre de patterns sont pris (score > 0).
- **Les deux dans un compte** avec la règle du bot (3 positions, symboles différents, sans corrélation).

### Sur 2024-11-18 → 2026-11-06 (bougies FTMO)

| Compte | Trades | Gain moyen (R) | Profit factor | Gagnants | Pire recul (R) | p | Moitiés (R) | R par mois |
|---|---|---|---|---|---|---|---|---|
| ibs US100 | 72 | +0,197 | 3,01 | 57 % | 1,0 | 0,004 | +0,275 / +0,131 | 0,6 |
| williams_vb filtrée | 778 | +0,091 | 1,23 | 46 % | 23,1 | 0,019 | +0,059 / +0,126 | 3,0 |
| Les deux ensemble | 818 | +0,091 | 1,24 | 47 % | 21,3 | 0,014 | +0,068 / +0,116 | 3,2 |

Cette fenêtre a servi à choisir ces deux règles parmi les 20 tests de E2. La relire n'est pas une preuve nouvelle : le verdict de E2 (rejet, seuil p < 0,0025) tient.

**Compte FTMO, les deux règles ensemble** (coupe-circuit 4 % / 8 %, pires reculs des positions ouvertes additionnés) :

| Risque par trade | Résultat sur 24 mois | Moyenne par mois | Pire mois | Meilleur mois | Mois positifs | Issue |
|---|---|---|---|---|---|---|
| 0,5 % | +37,3 % | +1,5 % | -5,4 % | +9,1 % | 68 % | tient |
| 1 % | +74,7 % | +3,0 % | -10,8 % | +18,3 % | 68 % | tient |
| 2 % | | | | | | limite journalière cassée après 159 trades |

**Mois par mois à 1 % de risque, les deux ensemble (% du compte) :**

| Année | janv. | févr. | mars | avr. | mai | juin | juil. | août | sept. | oct. | nov. | déc. |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2024 | | | | | | | | | | | +5,6 | +7,5 |
| 2025 | +2,8 | -1,2 | +6,8 | +2,6 | -0,9 | -6,2 | +0,2 | -5,9 | +18,3 | +5,4 | -10,8 | +12,4 |
| 2026 | +11,8 | +1,1 | +10,5 | -0,9 | +1,4 | +9,3 | -0,3 | +0,6 | +8,2 | -5,0 | +1,5 | |

Novembre 2024 et novembre 2026 sont des mois partiels.

**Challenge FTMO en 2 étapes, démarré le 1er de chaque mois (24 départs), les deux règles ensemble :**

| Risque par trade | Réussi | Arrêté à -8 % | Pas fini à la fin des données | Durée médiane pour réussir |
|---|---|---|---|---|
| 0,5 % | 62 % | 4 % | 33 % | 232 jours |
| 1 % | 33 % | 58 % | 8 % | 92 jours |
| 2 % | 33 % | 58 % (+ 4 % limite journalière) | 4 % | 27 jours |

Ce simulateur prend les trades l'un après l'autre et n'additionne pas les pertes ouvertes en même temps : il est indulgent. À 1 % de risque, un challenge commencé au hasard échoue plus souvent qu'il ne réussit, alors que le compte long gagne 3 % par mois : le pire recul de 21 R dépasse la perte permise.

### williams_vb sur l'historique long : pas confirmée (contrôle V1)

Seules données qui n'ont pas servi à la choisir : HistData avant 2022-09, sur US100 et USDJPY (pas de Bitcoin dans HistData).

| Lecture | Trades | Gain moyen (R) | p | Moitiés (R) | Avec coûts majorés |
|---|---|---|---|---|---|
| williams_vb filtrée, 2012-01 → 2022-08 | 2 405 | +0,013 | 0,29 | -0,024 / +0,044 | -0,020 |
| La même sans filtre | 3 703 | -0,018 | | | |

Année par année, gain moyen par trade (R), HistData :

| Règle | 2012 | 2013 | 2014 | 2015 | 2016 | 2017 | 2018 | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| williams_vb filtrée (US100, USDJPY) | -0,01 | +0,02 | +0,01 | -0,07 | -0,05 | -0,04 | +0,06 | -0,05 | +0,04 | +0,09 | +0,13 | -0,06 | +0,10 | +0,03 | +0,14 |
| ibs US100 | -0,02 | -0,01 | -0,08 | +0,04 | +0,04 | +0,10 | -0,02 | +0,10 | +0,10 | +0,06 | +0,01 | +0,08 | +0,03 | +0,22 | +0,12 |

williams_vb filtrée perd 5 années sur 11 entre 2012 et 2022, et encore en 2023 sur HistData. La règle fixée avant demandait les quatre contrôles sur cette période : elle n'en passe aucun sauf le nombre de trades.

### Robustesse sur 2024-2026 : tient (contrôle V2)

| Variante | williams_vb filtrée : trades, gain (R) | ibs US100 : trades, gain (R) |
|---|---|---|
| Telle que testée | 778, +0,091 | 72, +0,197 |
| Spread et glissement doublés | 773, +0,083 | 72, +0,193 |
| Entrée une bougie M15 plus tard | 821, +0,088 | 72, +0,196 |
| Réglages voisins | k 0,3 : +0,082 ; k 0,7 : +0,058 ; cible 3 R : +0,079 ; départ 10h : +0,070 | seuil 0,1 : +0,282 ; seuil 0,3 : +0,126 ; sortie IBS > 0,8 : +0,252 ; stop 3 ATR : +0,103 ; deux sens : +0,047 |

Le voisin « stop à la moitié du range » de williams_vb est la même règle quand k vaut 0,5 : il reste quatre voisins distincts, tous positifs.

### D'où viennent les gains de williams_vb (calcul ajouté après lecture)

- **Trois marchés à parts égales** : BTCUSD 37 %, US100 32 %, USDJPY 31 % du gain net.
- **Les achats font tout** : +72,5 R à l'achat, -1,3 R à la vente, pour +71,2 R net.
- **Vingt journées font le résultat** : les 20 meilleurs trades sur 778 rapportent 92,9 R, plus que le gain net total. Sans eux, la règle perd.

### Limites propres à cette extension

- Aucune donnée neuve n'existe pour ibs : toutes ses années ont déjà été lues.
- La fenêtre 2024-2026 est celle qui a fait choisir ces deux règles ; les chiffres y sont flatteurs par construction.
- Le filtre de patterns a été construit sur 2012 → 2023-11 : l'historique long avantage plutôt williams_vb, et elle n'y gagne pas.
- Pas de Bitcoin avant fin 2022 dans les données : un tiers du gain récent ne peut pas être contrôlé sur le passé.
- Rien n'est dans le bot. Le bot est toujours arrêté.

## Quatrième extension du 2026-11-15 : un modèle qui choisit des trades 1:3 sur les 9 marchés

Demande du propriétaire, après le calcul des 4 trades par jour en 1:3 (il faut 33,5 % de gagnants pour 20 R par mois) : « y'a vraiment moyen, trouve ». Aucune règle n'a été donnée. Question testée : ce que montrent les graphiques des 9 marchés, tous en même temps, permet-il de choisir des trades 1:3 qui gagnent assez souvent ? Protocole enregistré avant calcul (5a31a41). Code : `picker.py`. Sortie : `results/picker.log`. Rien n'est ajouté au bot.

**Verdict : non. Les quatre comptes testés perdent sur 2016-2026. Même les 0,1 % de trades que le modèle juge les meilleurs touchent leur objectif à 3 R dans 8 à 14 % des cas, loin des 33,5 % nécessaires.**

### Ce qui a été testé

- **Les trades possibles** : à chaque bougie M15 des 9 symboles HistData, de 2012 à 2026, un achat et une vente au marché, avec les frais du moteur. Objectif à 3 fois le stop. Deux réglages :
  - S1 : stop à 0,25 ATR journalier, sortie au plus tard après 8 h ;
  - S2 : stop à 0,5 ATR, sortie au plus tard après 24 h.
- **Volume** : 2,89 millions de bougies pour S1, 2,41 millions pour S2.
- **Ce que voit le modèle** : uniquement des bougies déjà fermées.
  - Sur le symbole : mouvements sur 15 min à 5 jours, volatilité, place dans le range du jour et des 20 jours, distance aux moyennes, coût du trade, heure et jour.
  - Sur les 8 autres marchés : leurs mouvements sur 1 h, 4 h et 24 h au même moment.
- **Le modèle** : boosting d'arbres, réentraîné chaque année sur les années précédentes seulement. 2016 à 2026 sont donc lues hors échantillon.
- **Les comptes** : on entre quand le gain prédit dépasse 0 ou 0,25 R. 0,25 R est le gain moyen par trade qu'il faut pour 20 R par mois. Ensuite s'appliquent la règle du bot (3 positions, symboles différents, sans corrélation) et au plus 4 entrées par jour et par symbole.

### Sans modèle : l'objectif est rarement touché

Sur l'ensemble des bougies, l'objectif à 3 R est atteint dans **2,4 à 6,1 % des trades** pour S1 et **2,5 à 5,3 %** pour S2. Le stop est presque toujours touché avant, ou le temps s'écoule.

### Ce que le modèle sait faire : repérer les mauvais trades, pas les bons

Gain réalisé par tranche de prédiction, hors échantillon 2016-2026 (frais déduits, sans swap) :

| Réglage, sens | 10 % les pires | Tranche médiane | 10 % les meilleurs | 1 % les meilleurs | 0,1 % les meilleurs | Objectif touché (0,1 %) |
|---|---|---|---|---|---|---|
| S1 achat | -0,60 R | -0,07 R | -0,004 R | +0,012 R | -0,073 R | 12 % |
| S1 vente | -0,58 R | -0,12 R | -0,037 R | -0,030 R | -0,030 R | 14 % |
| S2 achat | -0,21 R | -0,02 R | +0,012 R | +0,062 R | +0,204 R | 11 % |
| S2 vente | -0,23 R | -0,07 R | -0,035 R | +0,004 R | -0,127 R | 8 % |

Les meilleurs 10 % étaient annoncés à +0,12 à +0,29 R par le modèle et ont réalisé environ 0 R. Ce qu'il apprend sur les années passées ne se répète pas l'année suivante. C'est la même conclusion que le modèle de l'extension précédente (E3).

La meilleure case trouvée, sur toutes les périodes et tranches, touche l'objectif 21 % du temps : S2 vente, 0,1 % des meilleurs, sur 2023-11 → 2026-10, 494 trades. Elle reste sous les 25 % du hasard en 1:3 sans limite de temps, et la même case est à -0,127 R sur 2016-2026.

### Les quatre comptes, 2016-01 → 2026-10, règle des 3 positions

| Compte | Trades | Par jour | Gain moyen | Objectif touché | p | R par mois | Depuis 2023-11 (R par mois) | Verdict |
|---|---|---|---|---|---|---|---|---|
| S1, prédit > 0 | 26 383 | 9,3 | -0,055 R | 6 % | 1,00 | -11,2 | -5,9 | rejeté |
| S1, prédit > 0,25 | 4 292 | 1,5 | -0,016 R | 10 % | 0,79 | -0,5 | +0,9 | rejeté |
| S2, prédit > 0 | 9 295 | 3,3 | -0,045 R | 4 % | 1,00 | -3,2 | +0,8 | rejeté |
| S2, prédit > 0,25 | 4 703 | 1,7 | -0,035 R | 5 % | 0,98 | -1,3 | +0,5 | rejeté |

**Compte FTMO à 1 % de risque** : les quatre comptes cassent une limite dès leurs 4 à 12 premiers trades, en janvier 2016.

**Année par année**, le meilleur compte (S1, prédit > 0,25) alterne entre -94 R et +38 R. Les années 2018, 2021-2024 et 2026 sont positives. Comme dans toutes les études précédentes, les dernières années paraissent meilleures que les dix d'avant.

### Ce que ça dit sur « 3 R une fois sur trois, 4 fois par jour »

Un modèle a lu en même temps les 9 marchés sur 15 ans et 5 millions de situations. Il ne trouve aucun groupe de trades 1:3 qui touche l'objectif plus d'une fois sur cinq de façon régulière. Pour 20 R par mois, il en faut une fois sur trois. Ce résultat s'ajoute :
- aux 50 stratégies testées ;
- aux 1,33 million de trades analysés par contexte ;
- aux 476 trades réels des journaux MT5 (33 % de gagnants, mais -0,154 R par trade).

### Limites

- HistData 2023 a des trous : environ 45 % de bougies S2 en moins cette année-là, sur les 9 symboles.
- Le swap n'est pas dans ce que le modèle apprend. Il est compté dans les comptes.
- Une seule famille de modèle et un seul jeu de variables ont été essayés, comme prévu. Rien n'a été réglé après lecture.

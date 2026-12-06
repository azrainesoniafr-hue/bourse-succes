# Audit du bot, stratégies des réseaux et pipeline de validation (2026-12-06)

Demande du propriétaire (2026-12-06) : trois missions sur `azrainesoniafr-hue/bourse-succes`, sans supposition
non vérifiée. Méthode suivie : audit du code d'abord (3 lectures parallèles + vérification à la main des lignes
citées ci-dessous), puis recherches X/Reddit ciblées sur les faiblesses trouvées (Agent-Reach, 11 recherches et
16 fils lus le 2026-12-06, plus les 30 recherches et 37 fils de l'étude du matin `research/social_strategies/`).

**Aucun fichier de stratégie, ni le validateur, ni paper, ni live n'a été modifié.** Ajouts seulement :
`ftmo_risk_paths` dans `backend/optimization/monte_carlo.py` (fonction nouvelle, rien ne l'appelle encore), son
test `backend/tests/test_ftmo_risk_paths.py`, et les scripts de ce dossier. Les corrections du §4 sont des
propositions (diffs), à appliquer seulement sur accord.

**Mise à jour du 2026-12-06 après-midi (accord du propriétaire : « fais maintenant ») : P1, P5, P7 et P9 sont
appliqués** (bridge, `order_executor.py`, `correlation_manager.py`, `performance_calculator.py`), avec les tests
`backend/tests/test_audit_2026_12_06.py`. Ils ne sont actifs qu'au prochain redémarrage du bridge (P1) et du
backend (P5, P7, P9) : rien n'a été redémarré, la validation de nuit tournait (218/396). Tests en conteneur
isolé (`--network none`, `USE_REAL_MT5=false`, 1-1,5 Go) : 62 + 272 (1 ignoré) + 32 réussis.

**Mise à jour du 2026-12-06 soir (accord du propriétaire : « oui ajoute les toutes ») : P2, P3, P4, P6, P8 et P10
sont appliqués** (détail au §4), branche `audit/p2-p10` : validateur, `BacktestEngine`, paper, live
(`trade_executor`), contrôle quotidien, enregistrement des validations. Aucun fichier de stratégie touché. Ils changent
les trades pris (P2, P3), les coûts du backtest (P6) et les approbations (P8) : actifs seulement au redémarrage du
backend. Sur accord du propriétaire (« Oui, maintenant »), branche fusionnée (3ffb8f1) et backend redémarré à
19:10 UTC : actifs depuis. Les 123 tests restants de la validation en cours tournent avec les nouvelles règles ; celle
de 02:00 UTC refait tout. Tests en conteneur isolé : 628 réussis, 1 ignoré.
Mesure de P3 sur le paper réel (4 475 trades ouverts depuis le 7 novembre) : 52 % auraient été refusés ; ils
totalisaient −6 821 $, ceux gardés +5 487 $ (un mois, et les comptes SMC prennent les mêmes trades).

Ce qui n'a pas pu être vérifié : `secrets.env` / `backend/.env` (non ouverts : `DRY_RUN`, `USE_REAL_MT5`,
surcharges de `LIVE_DISABLED_STRATEGIES` inconnus), le mode d'exécution MT5 des symboles (market / instant), les
vrais remplissages (aucune donnée de fill stockée), et les sous-titres YouTube (limite de débit, voir §5).

---

## Résumé chiffré

1. **Le bot n'a pas d'avantage avant coûts.** Les mêmes trades placés à des semaines tirées au hasard font
   −0,006 R de moins seulement ; les −0,14 R par trade sont le coût (`research/combos/PLAN.md:23-24`). SMC_ICT :
   −0,220 R (2020-2023) et −0,191 R (2023-2026) sur 14 964 trades, 14 demi-années négatives sur 14
   (`research/regime_orderflow/results/SMC_ICT.md`).
2. **Les stops sont petits devant le coût.** Coût aller-retour médian (spread FTMO de l'heure + slippage +
   commission, 2024-2026, 07-20 h serveur) : **0,44 R** pour un stop de 0,5 ATR M15 (BB_SQUEEZE), 0,22 R pour
   1 ATR, 0,51 R pour 12 pips sur l'or (CHOON), 1,25 R pour 15 pips sur BTC (MACRO) — `cost_r.txt`.
3. **Le validateur n'a pas d'échantillon hors-échantillon** : la fenêtre d'entraînement du walk-forward n'est
   jamais utilisée (`validator.py:1240-1243`) et le test 4 rééchantillonne les mêmes trades que le test 2.
   Le seul vrai hors-échantillon est le forward depuis le 2026-11-07 (`validator.py:344`).
4. **0 stratégie publiée sur X/Reddit ne remplit les critères stricts.** Deux règles testées ce matin sur nos
   données les remplissent sur le papier (PF > 1,3, > 100 trades, coûts, deux régimes) mais ne sont pas
   significatives (t 1,33 et 1,52 parmi 165 essais) : à suivre en paper, pas à intégrer au live.
5. **Monte Carlo FTMO** (nouveau, dimensionnement du live) : sur les 160 listes de trades de l'étude du matin,
   les 24 listes positives n'atteignent +10 % que dans 16 à 69 % des chemins, **sur tout l'historique**
   (5-7 ans) ; les listes à −0,3 R cassent le compte dans 100 % des chemins (`mc_ftmo.csv`).

---

## 1. Audit du code, classé par impact sur le P&L

Impact « mesuré » = chiffre tiré d'un résultat du repo ou d'un calcul de ce dossier ; « non mesuré » = le code
est faux mais aucune donnée ne chiffre la perte. Lignes vérifiées le 2026-12-06 sur le commit `d4429ab`.

### Classement global (top 6)

| # | Problème | Catégorie | Impact |
|---|---|---|---|
| 1 | Pas d'avantage avant coûts ; coût 0,11-0,14 R/trade | Logique | mesuré : −0,14 à −0,22 R/trade |
| 2 | Stops de 0,5 ATR / 12-15 pips fixes : coût 0,15-0,51 R par trade (médianes) | Exécution | mesuré (`cost_r.txt`) |
| 3 | `best_per_symbol` choisit le meilleur t in-sample sans correction | Biais | mesuré : −2,2 %/an l'année suivante (`best_per_symbol.py:10-11`) |
| 4 | Walk-forward sans entraînement, test 4 = test 2 | Biais | non mesuré (le validateur n'a rien approuvé) |
| 5 | Bridge : erreur de lecture des positions = « aucune position » | Risque | non mesuré, risque de queue |
| 6 | Aucun filtre de spread à l'envoi de l'ordre | Exécution | non mesuré (pas de données de fill) |

### 1a. Biais de backtest

| Fichier | Ligne / fonction | Problème | Impact | Correction |
|---|---|---|---|---|
| `backend/strategy_validation/validator.py` | 117-119, `_walk_forward` 1240-1243 | « Train: 3 months (unused in validation — we just test OOS) » : les paramètres ne sont jamais réajustés ; les fenêtres « OOS » sont des tranches mensuelles des données sur lesquelles les stratégies ont été conçues | Le walk-forward mesure une stabilité mois par mois, pas une généralisation | Le renommer « stabilité mensuelle » ; l'approbation d'une stratégie à paramètres fixes doit lire le forward (§4 P8) |
| `backend/strategy_validation/validator.py` | `_wf_permutation` 1360-1364 | Le p-value WF rééchantillonne les trades OOS mis bout à bout, qui sont presque les trades in-sample du test 2 | Un même test compté deux fois | Retirer le test 4 de la règle ou le remplacer par le forward |
| `backend/strategy_validation/best_per_symbol.py` | 28-38 | Garde, par symbole, la paire de t in-sample maximal, sans correction pour le nombre de stratégies comparées | Mesuré : les paires choisies ainsi « lost 2.2 % a year on average the year after » (docstring 10-11) | Ne pas trader en live une paire que le validateur n'a pas approuvée ; à défaut, Deflated Sharpe sur le choix (essais = stratégies par symbole) |
| `backend/strategy_validation/performance_calculator.py` | `run_permutation_test` 103 | `p_value = np.mean(bootstrap_sharpes <= 0)` peut valoir 0 | Faible : un p de 0 passe tout seuil | `(k + 1) / (B + 1)`, comme `strategy_lab/param_search._p` (§4 P9) |
| `backend/strategy_validation/performance_calculator.py` | `deflated_sharpe` 132 | La dispersion des Sharpe entre essais est approchée par la variance nulle `1/(n-1)` au lieu d'être mesurée | Faible : avec 32 136 essais le seuil (t ≈ 5,8) reste très dur | Mesurer la variance des Sharpe des essais quand ils sont stockés (lab) |
| `backend/backtesting/engine.py` | `_slice_timeframe_until` 822-825 | La paire SMT est coupée avec les positions H4 du symbole principal : si les deux séries n'ont pas le même nombre de barres, des barres futures entrent | Backtests de l'API et Replay seulement ; le validateur a sa propre clé `"__smt__"` | Index propre à la série SMT, comme le validateur |
| `backend/backtesting/engine.py` | tout le module | Ni `breakeven_r` ni `exit_server_time` : les sorties gérées sont ignorées | Backtests API ≠ validateur ≠ paper pour les stratégies qui les utilisent | Reprendre la logique du validateur (1059-1068) |
| `backend/FTMO_SMC_ICT_BEST.py` | fichier de 0 octet (suivi par git) | Le vrai fichier (racine, 49 564 octets) n'est monté que par `docker-compose.yml:84`. Sans ce montage, `smc_ict_liquidity_strategy.py:47-49` affiche un avertissement et 86-87 renvoie HOLD pour tout ; `validator.py:484-487` renvoie le df sans indicateurs | Toute exécution sans le montage (tests isolés, scripts hôte) donne 0 trade SMC sans erreur | Supprimer le fichier vide ; lever une exception au lieu de HOLD (§4 P10) |
| `FTMO_SMC_ICT_BEST.py` (racine) | 359-363 `rolling(center=True)` | Swings centrés ±5 barres (non causal) | Déjà corrigé : `_smc_prefix_tail_fix` (`smc_ict_liquidity_strategy.py:252-339`) réécrit les 5 dernières barres ; audit du 2026-11-28 : 1 074 trades reconstruits sans écart | Rien |
| Données | `backtest-data/m1` | M1 FTMO 2020-01-02 → 2026-11-06, pas de ticks ; égalité stop/cible dans une barre résolue sur M1 puis stop d'abord (`validator._first_hit_on_m1` 1071-1086) | Point fort : prudent | Rien, sauf logique sensible aux ticks (voir 1b) |

### 1b. Réalisme d'exécution

| Fichier | Ligne / fonction | Problème | Impact | Correction |
|---|---|---|---|---|
| `backend/strategies/implementations/gamma_scalping_strategy.py` | 95-96, 213-221 | BB_SQUEEZE : stop 0,5 × ATR M15, cible 1,5 × ATR, sans plancher de spread | Mesuré : coût médian 0,44 R/trade (EURUSD 0,40 ; XAUUSD 0,25 ; XAGUSD 1,22 ; UKOIL 2,50) | Fichier gelé : filtre coût/stop hors stratégie (§4 P3) |
| `.../macro_news_sniper` (227, 368) et `.../choon_scalp` (174-175, 311-312) | stops fixes | MACRO 15 pips (cible 10 R), CHOON 12/12 pips | Mesuré : 12 pips sur l'or = 0,51 R ; 15 pips sur BTC = 1,25 R ; médiane 0,15-0,19 R | Même filtre (§4 P3) |
| `backend/smc_ict_liquidity_strategy.py` | 393-399, 488-495 | Stop = moyenne des 3 plus bas sur 20 barres − 0,3 ATR, sans minimum ; si le R:R du marché est trop faible la cible est repoussée à un R:R fixe | Coût en R non borné sur les petits stops ; cible au-delà du niveau qui la justifiait | Même filtre (§4 P3) |
| `backend/backtesting/engine.py` | 42-63 `SYMBOL_EXECUTION` | Spread fixe par symbole = 90e centile du spread *minimum* de chaque barre M15 (lignes 42-44) ; pas de profil horaire ; « Slippage is still an assumption: no fill data yet » | Sous-estime l'ouverture, le rollover et les annonces ; le moteur de recherche, lui, lit `spread_by_hour.json` | Profil horaire dans le validateur (§4 P6) |
| `backend/trading/trade_executor.py` | 90-98, 124-130 | Le tick (bid/ask) est lu mais le spread n'est jamais comparé à rien ; l'ordre part avec `price=signal.entry_price`, stop et cible du signal | Le live paie les pics de spread que le backtest ne voit pas | Filtre de spread à l'envoi (§4 P2) ; prix du marché |
| `backend/trading/trade_executor.py` | 138-154, 224 | Le slippage réel (prix, pas R) est bien stocké par trade (224), mais rien ne le compare à l'hypothèse du backtest (`engine.py:44` : « no fill data yet ») | Le slippage du validateur reste une supposition | Comparer chaque semaine le slippage stocké à `slippage_pips` (§4 P4) |
| `backend/mt5/order_executor.py` | 159 | `if result.retcode != 10009` : un remplissage partiel (10010), accepté par le bridge (`mt5_bridge_service.py:891`), est compté comme échec | Position ouverte mais non enregistrée | `not in (10009, 10010)` (§4 P5) |
| `backend/mt5/bridge_client.py` | 75-77 | Un timeout de l'ordre renvoie « échec » alors que MT5 a pu remplir ; pas de relecture | Position fantôme possible | Relire les positions par commentaire/magic après un timeout |
| `backend/trading/live_trading_engine.py` | 162, 603-606 | Boucle de 60 s non alignée sur la clôture ; pas de contrôle d'âge de la barre ; après redémarrage la dernière barre close est analysée quel que soit son âge | Entrée en retard possible (H4/D1 : plusieurs heures) | Refuser un signal dont la barre a fermé il y a plus d'un intervalle |

### 1c. Gestion du risque

| Fichier | Ligne / fonction | Problème | Impact | Correction |
|---|---|---|---|---|
| `mt5_bridge_service.py` (racine, tourne sur l'hôte) | 1018-1021 et 1318-1323 | `positions_get()` renvoie `None` en cas d'erreur MT5 ; le bridge répond `{"success": True, "positions": []}` | `get_open_positions(strict=True)` (`risk_manager.py:382, 587`) voit zéro exposition : max positions, corrélation et risque ouvert passent | §4 P1 |
| `backend/config/ftmo_rules.py` / `live_trading_engine.py` | 144-149 / 525-528 | Le kill-switch (0,8 de la limite journalière, 0,9 de la totale) bloque les nouveaux trades mais ne ferme pas les positions ouvertes | Une perte flottante peut dépasser 5 % dans la journée | Fermer tout à 0,9 de la limite journalière (décision du propriétaire) |
| `backend/correlation_manager.py` | 399, 204, 17-175 | `abs(corr) > 0.70` strict : EURUSD/NZDUSD, GBPUSD/AUDUSD, GBPUSD/EURGBP (0,70 dans la table) passent ; table statique ; paire absente = 0,0 | Exposition corrélée sous-estimée | `>=` (§4 P7) ; corrélation glissante mesurée |
| `backend/trading/risk_manager.py` | 569 | Compteur de trades par jour remis à zéro à minuit UTC, le jour FTMO est minuit CE(S)T | Décalage d'1-2 h sur le plafond journalier | Utiliser `config.ftmo_rules.cest_day` (ligne 73) |
| `backend/trading/risk_manager.py` / `docker-compose.yml` | 112, 142 | `MAX_POSITIONS: 5` dans compose, ramené à 3 par `MAX_SIMULTANEOUS` | Aucun (bridé), configuration trompeuse | Mettre 3 dans compose |
| `backend/d1_signal_engine.py` | `manage_open_positions` 593-636, 880-882 | Trailing sur toutes les positions ouvertes, sans filtre magic/commentaire | Latent : aucun lanceur trouvé (compose, .bat) ; s'il tourne avec le moteur M15 il déplace ses stops | Filtrer par magic avant de l'utiliser |
| `backend/config/risk_config.py` | 9, 17-22 | `DEFAULT_RISK_PER_TRADE` (0,5) « do[es] NOT size trades » ; le vrai risque est 1 % (0,5 % sous le capital initial) | Aucun, mais trompeur | Commentaire suffit |

### 1d. Logique et architecture

| Fichier | Ligne / fonction | Problème | Impact | Correction |
|---|---|---|---|---|
| (ensemble des stratégies) | `research/combos/PLAN.md:23-24`, `research/prop_strategies/PLAN.md:491` | Avantage de timing −0,006 R contre des semaines au hasard ; 8 stratégies sur 50 positives nettes, coût médian 0,11 R | **Cause n° 1 mesurée** | Ne garder en live que ce que le validateur approuve (aujourd'hui : rien) |
| `backend/smc_ict_strategy.py` | 144-165, 71-72 | SMC_ICT, _LIQUIDITY, _BOOST, _BEST = un seul `get_signal` ; la porte globale de 40 (`base_strategy.py:253`) écrase le 35 de BOOST : trois variantes filtrent à 40 | 3 comptes paper prennent les mêmes trades (déjà noté le 2026-12-05) | Retirer les alias du paper ou les compter comme une seule stratégie |
| `backend/trading/live_trading_engine.py` / `paper_monitor.py` | 724-729 / 1406-1409 | Le live refuse les sorties gérées mais TRIPLE_RSI_MEAN_REVERSION n'est pas dans `live_disabled_strategies` (`settings.py:82-83`) : live tient jusqu'au stop, paper sort sur RSI(4) > 60 | Paper ≠ live pour cette stratégie | L'ajouter à la liste désactivée en live |
| `backend/trading/live_trading_engine.py` | 606, 675-676 | La barre est marquée analysée avant `analyze()` ; une exception n'est que loguée | Signal perdu sans trace | Marquer après succès |
| (filtres de régime) | voir lecture du 2026-12-06 | 9 stratégies sans filtre de régime dur (VWAP, VolumeProfile, ORB, Asian, Silver Bullet, TRADING_SASHA, famille SMC : bonus de score seulement) | SMC_ICT perd dans tous les régimes (14/14 demi-années) : un filtre ne sauverait pas un signal sans avantage | Aucun ajout tant qu'aucun signal n'a d'avantage |

---

## 2. Stratégies trouvées sur X / Reddit / YouTube, filtrées sur les critères stricts

Critères (de la demande) : entrée/sortie/risque 100 % codables ; résultats documentés avec frais et slippage ;
PF > 1,3 ; DD maîtrisé ; > 100 trades sur plusieurs régimes. J'ajoute la règle du repo : un résultat publié
n'est pris que s'il est rejoué sur nos données FTMO.

**Résultat : 0 stratégie externe ne passe. Je ne propose pas de top 3-5, il serait inventé.**

| Source (auteur, lien retourné) | Annoncé | Critère manquant |
|---|---|---|
| u/Willing_Humor3588, r/Trading, 2026-10-08 — https://www.reddit.com/r/Trading/comments/1x0qagu/gold_intraday_system_pf_135_over_25_years/ | XAUUSD M5, ~1 700 trades, PF 1,35, +0,25 R, DD 30 R, coûts inclus, 25/34 mois verts | Règles non publiées ; 2,5 ans seulement |
| u/UniversalJS, r/algotrading — https://www.reddit.com/r/algotrading/comments/1unk44b/stairway_to_heaven_a_trendfollowing_breakout/ | Donchian + trailing fixe sur l'or, ticks réels, PF 1,74, 1 136 trades, DD 21 % | 18 mois (2025-01 → 2026-06, or haussier, l'auteur le dit) ; période Donchian et trailing non donnés |
| u/eribertito, r/algorithmictrading — https://www.reddit.com/r/algorithmictrading/comments/1w188ci/i_finally_froze_my_first_systematic_nq_futures/ | NQ « S2R », holdout 217 trades, PF 1,38, 3/3 années OOS positives, 125/125 voisins positifs | Entrée non publiée (seuls 3 paramètres de sortie) |
| u/LowerAd8767, r/algorithmictrading — https://www.reddit.com/r/algorithmictrading/comments/1tsis85/12year_realtick_backtest_on_a_multistrategy_ea/ | Breakout de session + mean-reversion indices, ticks réels 2014-2026, PF 1,22 | PF < 1,3 ; logique gardée (« may commercialize ») |
| u/person-person12, r/algotrading, 2026-10-07 — https://www.reddit.com/r/algotrading/comments/1wzruca/five_lookback_settings_on_the_same_nq_breakout/ | NQ M15, clôture > plus haut N, stop/cible 2 ATR, coûts : PF 1,03-1,10 sur 5 réglages ; DD ×1,6 à ×2,2 dans la 2e fenêtre | PF < 1,3 (déjà rejeté chez nous : « Donchian on 7 symbols ») |
| r/algorithmictrading, « Gold algo backtest 2022–2026: harsh fills + 5,000-run Monte Carlo » — https://www.reddit.com/r/algorithmictrading/comments/1wuzcst/gold_algo_backtest_20222026_harsh_fills_5000run/ | PF 1,71, M1, spread/slippage/swap, 5 000 Monte Carlo | Un seul régime ; l'auteur : « in older, choppier years, this approach breaks even » ; règles non données |

Les règles codables trouvées ce matin (9 règles, `research/social_strategies/PLAN.md`) ont été rejouées sur les
18 symboles FTMO. **Deux paires remplissent les critères chiffrés, aucune n'est prouvée :**

| Règle (source) | Symbole | Trades | PF | R/trade | 2020-06/2023 | 07/2023-2026 | Coûts ×2 | t | R/mois | DD p95 / p99 (MC) | P(+10 %) / P(casse) |
|---|---|---|---|---|---|---|---|---|---|---|---|
| RSI2_ADX2 (u/draderdim, r/algotrading, 2025-06-28, BTC D1) | BTCUSD | 165 | 1,48 | +0,061 | +0,040 | +0,069 | +0,058 | 1,33 | 0,17 | 5,6 % / 7,0 % | 49 % / 0 % |
| MONDAY_GAP (GetEdgeful, NQ) | AUDJPY | 137 | 1,36 | +0,086 | +0,157 | +0,021 | +0,025 | 1,52 | 0,14 | 6,6 % / 8,6 % | 59 % / 0 % |

Lecture : t = 1,33 et 1,52 sur 165 paires testées ; le seuil de Holm est p 0,0003 (t ≈ 3,4). La meilleure de 165
paires sans avantage aurait un t de cet ordre par hasard. 0,14-0,17 R par mois = +0,14 à +0,17 % par mois à 1 %
de risque. P(+10 %) se lit sur tout l'historique (5-7 ans), pas sur un mois. Ce sont des règles longues sur
des marchés qui ont monté (BTC, yen faible).

**Plan d'intégration (si le propriétaire veut les suivre) :** paper seulement, jamais live tant que le seuil
n'est pas franchi.
1. Ajouter les deux règles à l'adaptateur paper des règles de recherche (`research_rules_strategy.py`, comme les
   22 du 2026-11-15) et à `live_disabled_strategies` (`config/settings.py:82-83`) ; mettre à jour le manifeste gelé.
2. Compter +165 essais dans `RESEARCH_TRIALS` (`validator.py:88`) avant la validation de nuit.
3. Porte vers le live : ≥ 100 trades forward (paper, après la date d'ajout), moyenne R > 0, t > 2, dérive dans
   ±1,96 (`forward_test.DRIFT_Z`), et `ftmo_risk_paths` P(casse) < 5 % à 0,5 % de risque.

---

## 3. Pipeline de validation face aux bonnes pratiques

Sources : uniquement des fils retournés par Agent-Reach le 2026-12-06 (liens au §5).

| Pratique | Ce que disent les sources | Notre pipeline | Écart | Action |
|---|---|---|---|---|
| **Coûts, ticks contre OHLC** | u/Dismal_Amphibian_143 : même stratégie, Sharpe 1,4 sur OHLC, 0,9 sur ticks à spread variable. u/CommandantZ : un trailing instantané trouvé sur M1 OHLC n'est pas reproductible (freeze levels, spread, stop levels). u/hypertradeworx : quand stop et cible sont dans la même barre, supposer le stop d'abord | M1 FTMO 2020-2026 ; stop d'abord après lecture M1 (`validator._first_hit_on_m1`) ; spread fixe = p90 du spread minimum par barre (`engine.py:42-44`) ; commission et swap réels ; slippage supposé | Pas de ticks ni de spread horaire dans le validateur (le moteur de recherche l'a) ; slippage non calibré | P6 (spread horaire), P4 (comparer le slippage stocké). Le live refuse déjà les sorties gérées, donc pas de logique sensible aux ticks en live |
| **Walk-forward ancré ou glissant, ratio IS/OOS** | Howard Bandy (auteur, en commentaire) : les longueurs IS et OOS sont des variables à déterminer pendant le développement. u/axehind : glissant = s'adapte vite, ancré = variance plus faible, mieux si peu de données. u/noble_beggar : compter les trades, pas les années. u/BottleInevitable7278 : une coupure finale vraiment OOS après tous les WFO | Validateur : 3/1 mois, entraînement inutilisé (`validator.py:1240-1243`). Lab : glissant 24/6 mois avec ré-optimisation (`optimizer.py:27, 273-279`), holdout dès 2025-11-07 (`param_search.py:42`) lu une seule fois | La validation de nuit (paramètres fixes) n'a aucun OOS ; le lab est conforme | P8 : approbation = forward ; garder le lab en 24/6 et exiger ≥ 100 trades OOS cumulés |
| **Monte Carlo** | u/Zestyclose-Eagle1809 : 10 000 rééchantillonnages, le 95e centile du DD doit tenir dans la limite de risque. u/eribertito : bootstrap par blocs de 5, 10 et 20 trades. u/Vahe_Sahakyan : le MC ne vaut que l'échantillon (40 trades d'un régime = fausse confiance) | `MonteCarloSimulator` en information seulement (`validator.py:250-254`) ; P&L en dollars additif ; « ruine » = DD −30 % (`monte_carlo.py:79-80`), sans rapport avec FTMO ; `challenge_attempts` déterministe (« not a probability », `ftmo_simulation.py:95`) | Pas de DD 95/99 % ni de probabilité de casse FTMO | Fait : `ftmo_risk_paths` (jours tirés par blocs, risque 1 %/0,5 % du live, kill-switch 4 %, limites 5 %/10 %, cible). À brancher : P(casse) < 5 % et DD p99 < 8 % |
| **Deflated Sharpe** | u/Zestyclose-Eagle1809 : tuer si P(vrai Sharpe > 0) < 95 %. u/DanTheDan9 : c'est le PSR avec un seuil ajusté au nombre d'essais | DSR ≥ 0,95 avec 31 650 essais de recherche + paires + lab (`validator.py:83-101`) | Conforme ; dispersion entre essais approchée (`performance_calculator.py:132`) | Rien d'urgent |
| **Purged K-Fold / CPCV** | u/paulet4a : WF Sharpe 1,84 contre CPCV (45 chemins) 0,6-1,9, médiane 1,1 ; plus le Sharpe optimisé est haut, plus l'écart est grand | Absent. Le lab retire seulement les trades d'entraînement qui sortent après le début du test (`param_search.py:188`), sans embargo. PBO calculé, information seulement (`performance_calculator.py:173-214`) | Sans objet pour les stratégies à paramètres fixes ; manque dans le lab | CPCV dans le lab, embargo = durée max d'un trade ; PBO > 0,5 = refus |
| **Paper automatisé avant live** | u/Fresh-Explorer-5108 : paper avec règles gelées pour vérifier slippage, ordres manqués, latence. u/azian0713 : période de paper « adéquate » selon le nombre de points | Comptes paper, forward test et dérive (`forward_test.py`), contrôle quotidien | Le live peut trader une paire non approuvée (`best_per_symbol`) | P8 : le live ne lit que des paires approuvées par le forward |

---

## 4. Plan d'action priorisé, avec le code

Ordre = impact sur le P&L, puis risque. **Tout est appliqué** : P1, P5, P7, P9 et le Monte Carlo (commit 8a82dab,
actifs depuis les redémarrages de 18:18 UTC), puis P2, P3, P4, P6, P8, P10 sur demande du propriétaire (« oui ajoute
les toutes », 2026-12-06), commit 3ffb8f1, actifs depuis le redémarrage du backend de 19:10 UTC. P0 reste une décision.

**P0 — Décision, pas de code (impact n° 1, mesuré).** Aucune stratégie n'a d'avantage prouvé : le live ne
devrait trader que des paires approuvées par le validateur, et il n'y en a aucune. Garder le paper et le forward.

**P1 — Bridge : une erreur de lecture n'est plus « aucune position » — appliqué** (`mt5_bridge_service.py`,
sur l'hôte ; actif au redémarrage du bridge). Nouvelle fonction `_positions_or_error` utilisée par les trois routes
(`/mt5/positions`, `/mt5/positions_get`, `/get_positions`) : `positions_get()` à `None` avec une erreur MT5
(`last_error()` différent de `RES_S_OK`) renvoie `success: False` ; `None` sans erreur ou un tuple vide reste
« aucune position ». Le backend lit déjà `success: False` comme « inconnu » (`bridge_client.positions_get` renvoie
`None`, `position_manager.get_open_positions(strict=True)` lève `PositionsUnavailableError`).

**P2 — Filtre de spread à l'envoi** (`backend/trading/trade_executor.py`, après la ligne 93).
```diff
             if market <= 0:
                 return {"success": False, "error": f"Refused {symbol}: no live price"}
+            spread = float(getattr(tick, "ask", 0) or 0) - float(getattr(tick, "bid", 0) or 0)
+            if spread > MAX_SPREAD_SHARE_OF_STOP * abs(signal.entry_price - signal.stop_loss):
+                return {"success": False, "error": f"Refused {symbol}: spread {spread:.5f} over "
+                                                   f"{MAX_SPREAD_SHARE_OF_STOP:.0%} of the stop"}
```
avec `MAX_SPREAD_SHARE_OF_STOP = 0.10`. **Appliqué** : `trade_executor.execute_signal` (live) et le paper (porte
`cost`, suivie comme les autres refus), sur la distance réelle prix du moment → stop ; constante dans
`backtesting/engine.py`. Le backtest ne peut pas la reproduire (pas de ticks) : c'est voulu, elle ne vise que les pics.

**P3 — Filtre coût/stop hors des fichiers de stratégie** (même règle dans le validateur et le live, sinon le
backtest ne représente plus le live). Change les trades pris : accord du propriétaire requis.
```python
# backend/backtesting/engine.py (à côté de SYMBOL_EXECUTION)
MAX_COST_SHARE_OF_STOP = 0.15   # a trade whose round-trip cost is over 15 % of its stop is refused

def cost_share_of_stop(symbol: str, entry: float, stop: float) -> float:
    spec = SYMBOL_EXECUTION.get(symbol, DEFAULT_EXECUTION)
    cost_px = (spec["spread_pips"] + spec["slippage_pips"]) * spec["pip_size"] \
        + commission_per_lot(symbol, entry) * spec["pip_size"] / spec["pip_value_per_lot"]
    return cost_px / max(abs(entry - stop), 1e-12)
```
puis, dans `validator._simulate` avant l'entrée et dans `live_trading_engine._process_signal` :
`if cost_share_of_stop(symbol, entry, stop) > MAX_COST_SHARE_OF_STOP: skip`. **Appliqué**, avec le spread de l'heure
serveur (P6) : `cost_share_of_stop(symbol, entry, stop, hour)` dans `backtesting/engine.py`, lu par le validateur (donc
aussi le lab et le réglage CHALOM, qui passent par `_simulate`), `BacktestEngine`, le paper et le live
(`trade_executor`). Aucun fichier de stratégie touché.

**P4 — Comparer le slippage réel** : il est déjà stocké par trade en unités de prix (`trade_executor.py:151, 224`).
Reste à le ramener en R (`/ abs(entrée - stop)`) et à le comparer chaque semaine à `slippage_pips` de
`SYMBOL_EXECUTION` (par exemple dans le contrôle quotidien). **Appliqué autrement** : le `slippage` stocké compare le
remplissage au prix du *signal* (clôture ou niveau théorique), pas au prix du broker. L'ordre garde maintenant
`quote_price` (ask ou bid lu juste avant l'envoi) et `spread_at_send` ; le contrôle quotidien
(`daily_check.slippage_report`) compare chaque semaine, par symbole et en R, le slippage réel (remplissage − cotation)
et le spread réel à ce que le validateur compte ; pire que le backtest sur 10 ordres ou plus = alerte.

**P5 — Remplissage partiel — appliqué** (`backend/mt5/order_executor.py:159`).
```diff
-            if result.retcode != 10009:  # 10009 = TRADE_RETCODE_DONE
+            if result.retcode not in (10009, 10010):  # DONE, DONE_PARTIAL: a position is open
```

**P6 — Spread horaire dans le validateur** : lire `research/prop_strategies/data/spread_by_hour.json` (spread
FTMO mesuré par heure, déjà utilisé par le moteur de recherche, `engine.py:71-73`) dans `validator._simulate` à
la place de `spec["spread"]` ; garder le spread fixe en repli pour un symbole absent. **Appliqué** : table copiée dans
`backend/backtesting/spread_by_hour.json` (le conteneur ne voit pas `research/`). Elle vaut le plus grand du spread fixe
et du spread FTMO moyen de l'heure : elle ne diffère qu'au rollover (heure 0 serveur, 7 à 17 fois le fixe sur le
forex) et sur BTCUSD (~10,5 $ au lieu de 1 $). Elle part du spread minimal de chaque barre : les pics d'annonces
restent invisibles, d'où P2. Les contrôles (entrées au hasard, stops ±20 %, coûts doublés, optimiseur) facturent à
chaque trade son propre spread.

**P7 — Corrélation à 0,70 incluse — appliqué** (`backend/correlation_manager.py:399`, live et paper passent par
`can_open_position_advanced`). Bloque désormais EURUSD/NZDUSD, GBPUSD/AUDUSD et GBPUSD/EURGBP ensemble : moins de
trades, jamais plus.
```diff
-            if abs(corr) > 0.70:
+            if abs(corr) >= self.HIGH_CORRELATION_THRESHOLD:   # 0.70 itself blocks, like get_correlated_pairs
```

**P8 — Approbation sur le forward, pas sur le walk-forward sans entraînement.** Dans `validator.validate`, la
règle d'approbation lit aujourd'hui IS + WF (mêmes données). Proposition : approuver seulement si le forward
(`FORWARD_START` = 2026-11-07, `forward_test.py:26`) a ≥ 100 trades, moyenne R > 0, t > 2, ET si les tests
actuels passent ; `best_per_symbol` ne lit que des paires approuvées. Conséquence honnête : aucune paire ne sera
approuvée avant des mois, ce qui est la situation réelle. **Appliqué** : `forward_test.forward_gate`, appelé avant
chaque enregistrement de validation (`validation_engine`), garde le verdict du backtest dans `tests.backtest_approved`
et met `tests.approved` = backtest ET forward de la paire (trades paper ouverts depuis le 7 novembre, sans le compte
« meilleure stratégie par symbole », ≥ 100 trades, moyenne > 0, t > 2, stratégie non modifiée depuis le gel). Sans
base ou sur erreur : non approuvé. La règle forward par stratégie écrite avant le premier trade reste inchangée. Le mode
« meilleure stratégie par symbole » (live et paper) ne trade donc plus aucun symbole tant qu'aucune paire n'est
approuvée. Le live sur le compte démo peut toujours trader des paires non validées (`_demo_trades_unvalidated`) : c'est
la décision P0.

**P9 — p-value du bootstrap jamais nulle — appliqué** (`performance_calculator.py:103`).
```diff
-    p_value = float(np.mean(bootstrap_sharpes <= 0))
+    p_value = float((np.sum(bootstrap_sharpes <= 0) + 1) / (n_permutations + 1))
```

**P10 — Échec bruyant si le moteur SMC manque** : `git rm backend/FTMO_SMC_ICT_BEST.py` (0 octet) et, dans
`backend/smc_ict_liquidity_strategy.py:47-49`, remplacer le `print` par `raise` : une exécution sans le fichier
doit s'arrêter au lieu de produire 0 trade. **Appliqué autrement** : le fichier vide est le point de montage que Docker
crée pour `docker-compose.yml:84` ; le supprimer ne sert à rien (Docker le recrée) et pourrait gêner le conteneur en
marche, il reste. `smc_ict_liquidity_strategy.py` est le moteur des stratégies SMC : non touché. À la place, la
validation d'une stratégie SMC sans moteur renvoie une erreur (`validator._prepare`, `_ensure_smc_columns` lève), le
démarrage du backend écrit une erreur, et un test échoue si le moteur n'est pas monté.

**Fait — Monte Carlo FTMO** (`backend/optimization/monte_carlo.py`, `ftmo_risk_paths`). Utilisation :
```python
from optimization.monte_carlo import ftmo_risk_paths
day_r = trades.groupby("ftmo_day")["r"].apply(list).tolist()      # R de chaque trade, par jour FTMO, dans l'ordre
ftmo_risk_paths(day_r, n_paths=10_000, target_pct=10.0)
# -> max_dd_pct p50/p95/p99, p_daily_limit, p_total_limit, p_breach, p_target, final_return_pct
```
Limite connue (commentée dans le code) : P&L fermé seulement, pas de perte flottante. Pour le brancher au
validateur il faut un champ `r` par trade (`pnl / montant risqué`) dans `validator._close_at` / `_calc_pnl` (1021, 1204), qui ne
stocke aujourd'hui que `return_pct` en % du capital.

---

## 5. Sources (toutes retournées par Agent-Reach le 2026-12-06)

Validation et coûts :
- u/Zestyclose-Eagle1809 — https://www.reddit.com/r/algorithmictrading/comments/1tqzce8/3_tests_that_catch_an_overfit_backtest_in_the/ et https://www.reddit.com/r/algorithmictrading/comments/1tv2pj9/5_gates_i_run_before_risking_capital_on_a/ (41 stratégies, 4 en live ; Sharpe in-sample médian 2,1 des rejetées contre 1,4 des retenues)
- u/paulet4a — https://www.reddit.com/r/backtesting/comments/1tax43m/why_your_backtest_sharpe_is_lying_cpcv_vs/
- u/howardbandy, u/axehind — https://www.reddit.com/r/algotrading/comments/1qz8imc/walk_forward_vs_expanding_window_in_backtesting/
- u/noble_beggar, u/azian0713 — https://www.reddit.com/r/algotrading/comments/1vmqgww/how_much_data_do_you_usually_hold_back_for_out_of/
- u/Dismal_Amphibian_143, u/BottleInevitable7278 — https://www.reddit.com/r/cTrader_Club/comments/1u3q0dd/backtesting_on_tick_data_vs_ohlc_the_gap_is/
- u/CommandantZ — https://www.reddit.com/r/algotrading/comments/1l51t1l/crazy_profits_in_m1_ohlc_bt_but_doesnt_work_in/
- u/hypertradeworx (fil retiré par la modération, commentaire encore servi) — https://www.reddit.com/r/algotrading/comments/1w2w7mk/fourteen_studies_and_every_walkforward_fold/
- u/Vahe_Sahakyan — https://www.reddit.com/r/Trading/comments/1uofzvw/do_you_use_monte_carlo_analysis/
- u/Fresh-Explorer-5108 — dans le fil S2R ci-dessous

Stratégies : les six liens du tableau du §2, plus les sources de `research/social_strategies/PLAN.md`.

YouTube : les recherches ont renvoyé des titres (par exemple neurotrader « How I Develop Trading Strategies |
Permutation Tests… », https://www.youtube.com/watch?v=NLBXgSmRBgU ; Dr. Ernest Chan « Optimizing Trading
Strategies without Overfitting », https://www.youtube.com/watch?v=UD92QBqA8Eo), mais les sous-titres ont été
refusés pour limite de débit (RATE_LIMITED, environ 1 h) : leur contenu n'est pas lu, donc rien n'en est cité.

## Fichiers de ce dossier

- `cost_r.py`, `cost_r.txt` — coût aller-retour en part du stop, par symbole.
- `mc_ftmo.py`, `mc_ftmo.csv` — Monte Carlo FTMO sur les 160 listes de trades de l'étude du matin.

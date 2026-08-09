# Changelog — Refactoring MSI-Meta5 Trading System

Toutes les modifications structurelles majeures du refactoring sont documentées ici.
Format : une section par étape validée, plus la liste des biais/bugs trouvés et corrigés.

Contraintes respectées pendant tout le refactoring :
- `.env*`, `Dockerfile`, `docker-compose.yml` et scripts de déploiement **inchangés**.
- Stratégie **ORB_LONDON_OPEN non modifiée** (contrainte permanente).
- Intégrations Telegram / NanoGPT / MT5 bridge conservées fonctionnelles.
- Valeurs de risque effectives conservées (1% M15 / 2% D1) lors de la centralisation.

---

## Étape 0 — Filet de sécurité (2026-08-07)

- Création de ce `CHANGELOG.md`.
- Baseline de référence : backtests RSI×EURUSD, VolumeProfile_FTMO×GBPJPY,
  BB_SQUEEZE_SCALPING×EURUSD sur 2025-12-01 → 2025-12-07 (données réelles
  HistData via `CSVDataLoader`, slippage `worst_case` déterministe, seed fixe)
  + hash SHA256 des trades. **Correction (étape 2)** : le run d'étape 0 a été
  interrompu avant la fin — seul `backend/_baseline_log.txt` (partiel) existe :
  RSI×EURUSD = 4 trades, hash `ea27420e6be7`. Le JSON consolidé
  (`backtest-data/baseline_pre_refactor.json`) n'a jamais été écrit. La
  référence pour les étapes 3+ est désormais `backtest-data/baseline_post_step2.json`.
- Export du leaderboard de validation MongoDB : `backtest-data/baseline_leaderboard.json`.

---

## Étape 1 — Screenshots NanoGPT/Telegram toujours SMC (2026-08-08)

Bug B5 + B6 : les screenshots Telegram et les analyses NanoGPT affichaient toujours
les indicateurs SMC/ICT (FVG, OB, BOS, liquidité) quelle que soit la stratégie du
signal, et la clé API NanoGPT était embarquée en clair dans le bundle navigateur.

### Backend

- `backend/telegram_bot.py` (`_handle_nano_confirmed`) :
  - Le `except Exception:` silencieux retombait sur un set SMC/ICT complet →
    remplacé par un fallback **chart propre + ATR** avec warning loggé.
  - Prompt NanoGPT désormais **strategy-aware** : construit depuis
    `strategies_prompt_config.STRATEGIES_CONFIG` (description, indicateurs,
    niveaux clés, checklist propres à la stratégie du signal) au lieu du texte
    SMC/ICT hardcodé.
  - Les données BB/VWAP/VolumeProfile fournies par `/live/candles` sont copiées
    dans `indicators_data` transmis au chart generator.
  - Le rapport Gemini est stocké dans `_pending_nano_requests[id]["analysis_data"]`
    avec statut `done` / `error` (au lieu de supprimer l'entrée).
- `backend/chart_generator.py` :
  - Fallback `enabled_indicators=None` → chart propre + ATR (était : full SMC).
  - Ajout du rendu **Bollinger** (basis/upper/lower + fill), **VWAP**,
    **Volume Profile** (POC/VAH/VAL) et **panneau RSI** (subplot 30/70) —
    ces données étaient déjà fournies par l'API mais jamais dessinées.
  - Les lignes de liquidité sont désormais gatées derrière le flag `Liquidity`
    (étaient tracées inconditionnellement).
- `backend/strategies/strategy_factory.py` :
  - Alias ajoutés : `RSI_MEAN_REVERSION→RSI`, `VOLUME_PROFILE_FTMO→VolumeProfile_FTMO`,
    `GAMMA_SCALPING→BB_SQUEEZE_SCALPING`.
  - `_STRATEGY_INDICATOR_MAP` étendu : flags `Liquidity` (familles SMC/ICT),
    `BB` (BB_SQUEEZE*), `VWAP` (VWAP_INSTITUTIONAL_REVERSAL),
    `VolumeProfile` (VolumeProfile_FTMO), `RSI` (RSI/TREND_RSI_PULLBACK/TRIPLE_RSI).
  - Fallback par défaut étendu aux nouveaux flags (tous `False`).
- `backend/api/routes/live_trading_routes.py` : `GET /live/nano-status/{id}`
  retourne désormais aussi `done`/`error` avec `data` (rapport + timeframes).
- `backend/strategies_prompt_config.py` : typo `STATISTICAL_ARBITRATION` →
  `STATISTICAL_ARBITRAGE`.

### Frontend (`frontend/src/components/TradingChart.jsx`)

- **Sécurité (B6)** : suppression complète de l'appel direct navigateur → NanoGPT
  (clé API `sk-nano-…` hardcodée + double appel). Le rapport est désormais récupéré
  via le polling backend existant `GET /live/nano-status/{id}` — fonctionnalité
  identique, clé sortie du bundle. Vérifié : zéro occurrence `sk-nano` /
  `nano-gpt.com` dans `frontend/`.
- Ajout de `STRATEGY_ALIASES` (miroir backend) + `CLEAN_VISIBILITY` +
  `resolveStrategyKey()` : une stratégie inconnue retombe sur un **chart propre**
  explicite au lieu de conserver l'état SMC précédent.
- État initial des indicateurs neutre (tout `false`, était tout-SMC).
- Ordre d'application corrigé : settings DB **puis** défauts de la stratégie du
  signal affiché (les défauts stratégie ne sont plus écrasés).
- Typo `STATISTICAL_ARBITRATION` → `STATISTICAL_ARBITRAGE`.

### Vérifications

- `python -m py_compile` OK sur les 5 fichiers backend modifiés.
- `npm run build` frontend OK (JSX valide).
- Test de fumée chart generator : RSI → panneau RSI + BB, aucun FVG/OB ;
  VolumeProfile_FTMO → POC/VAH/VAL ; stratégie inconnue → chart propre.

## Étape 2 — Look-ahead bias : bougies en formation + exécution au close (2026-08-08)

Bugs B1, B2, B3, B4, B8 : plusieurs canaux laissaient des données futures
(bougie en formation) entrer dans la décision, et l'exécution backtest se
faisait à un prix inatteignable en réel (close de la barre de signal).

### Backend — moteur de backtest (`backend/backtesting/engine.py`)

- **B1** `_slice_timeframe_until` : le pointeur incluait la bougie MTF dont
  l'open ≤ `current_time`, c.-à-d. la bougie H4/H1/M5/D1 **en formation** (son
  close est une donnée future). Nouvelle table `_TF_BAR_DURATION` ; une barre
  TF n'est incluse que si `open + durée ≤ current_time`. Même règle appliquée
  au slicing du basket dans `_build_runtime_kwargs` (était `index <= current_time`).
- **B2** `_get_execution_bar` : un signal calculé au close de la barre `i`
  était exécuté au **close de cette même barre** (`execution_delay_bars=0`),
  prix théoriquement inatteignable. Désormais : délai clampé à `>= 1` et prix
  de fill = **open de la barre d'exécution**. Défaut config passé de 0 à 1.

### Backend — backtest D1 (`backend/backtest_d1_edges.py`)

- **B2** : entrée à `close[i]` → **open de la barre suivante** (`open[i+1]`),
  `entry_time` = barre i+1. Garde de géométrie ajoutée (gap overnight à
  travers SL/TP → trade invalidé). La barre d'entrée (i+1) peut désormais
  toucher SL/TP (elle était systématiquement sautée avant : premier check en
  i+2). Factorisation `_close_trade` / `_eval_sl_tp` (suppression de la
  duplication PnL ×3) ; la clôture de fin de période déduit maintenant aussi
  spread+slippage (était exemptée — incohérence).

### Backend — moteur live (`backend/trading/live_trading_engine.py`)

- **B3** : `analyze()` recevait `df_main` complet avec la bougie **en
  formation** en `iloc[-1]` (seul `index=len-2` était anti-biais, mais les
  stratégies lisent `.iloc[-1]` en interne) → divergence live/backtest.
  - `analyze(df=df_main.iloc[:-1])` → `.iloc[-1]` = dernière bougie clôturée,
    aligné avec le backtest.
  - Nouveau helper `_closed_bars_only()` appliqué aux kwargs MTF (`df_h4`…),
    basket et SMT (MT5 `copy_rates` retourne toujours la bougie en formation).
  - `_get_market_data` : scalaires `indicators` (sma/rsi/atr) lus à `iloc[-2]`
    (était `iloc[-1]` = bougie en formation). Scans internes FVG/OB plafonnés
    à `len(df)-1` (la confirmation ne regarde plus la bougie en formation).
    Zone Premium/Discount : fenêtre `iloc[-51:-1]`, prix de référence
    `iloc[-2]` (était fenêtre et prix incluant la bougie en formation).

### Backend — moteur D1 live (`backend/d1_signal_engine.py`)

- **B4** : le scan se déclenche à l'apparition de la nouvelle bougie D1
  (00:00 UTC) ; `compute_signal` passait le tableau brut dont la dernière
  barre venait de s'ouvrir (quasi vide) → RSI/EMA/BB et prix d'entrée calculés
  sur une bougie en formation. Désormais `fn(bars[:-1], cfg)` : indicateurs
  sur bougies clôturées uniquement. (Le timestamp de dédup `bar_ts` reste
  celui de la nouvelle bougie — rôle de marqueur inchangé.)

### Backend — stratégie ICT (`backend/strategies/implementations/ict_killzone_judas_strategy.py`)

- **B8** : `_utc_index` fabriquait un `pd.date_range(end=now())` quand l'index
  n'était pas datetime → kill zones ancrées sur l'horloge murale au lieu du
  temps des données. Remplacé par un `ValueError` explicite (les deux moteurs
  attrapent l'exception et sautent la barre — fail-safe pour une stratégie
  dépendante du temps).

### Impact attendu sur la baseline

Les résultats de la baseline de l'étape 0 **changent volontairement** pour
B1/B2 (suppression du biais optimiste : fill au next-open + MTF sans bougie
en formation). Les deltas sont mesurés et consignés ci-dessous après exécution
de `_baseline_refactor.py`.

### Vérifications

- `python -m py_compile` OK sur les 5 fichiers modifiés.
- Baseline post-étape 2 exécutée (run complet ~5h, le chargeur HistData
  re-parse tout l'historique tick par appel — coût identique avant/après) :

| Cas | Étape 0 (partiel) | Étape 2 | Lecture |
|-----|-------------------|---------|---------|
| RSI × EURUSD | 4 trades, hash `ea27420e6be7` | 4 trades, hash `273e707d936c` | **Signaux identiques en nombre**, hash différent = fill décalé close→next-open (B2). Signature exacte attendue : RSI n'a pas de contexte MTF, donc B1 n'y change rien. |
| VolumeProfile_FTMO × GBPJPY | (run interrompu) | 2 trades, return −1.03%, hash `afd3f7ac4f61` | Nouvelle référence (VP utilise H4 → B1+B2 actifs). |
| BB_SQUEEZE_SCALPING × EURUSD | (run interrompu) | 7 trades, return −1.35%, hash `e3a063a04849` | Nouvelle référence. |

- Résultat complet figé dans `backtest-data/baseline_post_step2.json`
  (remplace la baseline d'étape 0 jamais finalisée).
- Note : un trade BB_SQUEEZE clôturé `take_profit` avec PnL net négatif
  (−142.68) : gain brut +1.5 pip < coûts spread+slippage aller-retour en mode
  `worst_case`. Comportement du modèle de coûts, pas une régression.

**Action requise côté live** : redémarrer `trading-bot-backend` pour que les
moteurs live/D1 chargent le code corrigé (B3/B4 changent le comportement des
signaux live — alignement voulu avec le backtest).

---

## Étape 3 — B7 : `_is_pullback_entry` divisait par lui-même (2026-08-08)

`backend/strategies/implementations/liquidity_sweep_strategy.py` :

- La fonction `_is_pullback_entry` calculait `(entry − extreme) / (entry − extreme)`
  ≡ **1.0** (ou crash 0/0) — jamais appelée (code mort).
- Le check Step 5d (entrée contre-tendance en tendance H4 forte) inlinait la
  même division avec garde `max(…, 1e-10)` → toujours 1.0 → **le filtre ≥ 50 %
  n'a jamais bloqué aucune entrée**.
- Remplacé par `_sweep_pullback_pct(entry, sweep_extreme, swept_level, direction)`
  implémentant la formule du docstring : fraction de l'overshoot du sweep déjà
  retracée (0 = à l'extrême, 1 = de retour au niveau swipé). Le check 5d
  utilise désormais ce helper (supprime la duplication).
- **Impact live : nul en pratique.** La construction du sweep impose que la
  clôture soit au-delà du niveau → pct > 1.0 → le seuil 0.50 reste permissif,
  comme avant. La valeur loguée dans `reasons` est désormais une métrique
  réelle au lieu d'un 100 % constant.
- Vérifications : `py_compile` OK ; tests unitaires de la formule
  (BUY/SELL/extrême/dénominateur dégénéré) conformes.
- Pas d'impact baseline : LIQUIDITY_SWEEP ne fait pas partie des 3 cas de
  référence (`baseline_post_step2.json`).

---

## Étape 4 — Risque & exécution : B9, B10, B11 (2026-08-08)

### B9 — Kill-switch drawdown prop-firm (moteur M15)

`backend/trading/risk_manager.py` :

- Nouvelle méthode `check_drawdown_limits()` appelée **en premier** dans
  `check_new_position()` (donc depuis `_process_signal` du moteur live) :
  - **Daily DD** : `(day_start_balance − equity) / day_start_balance ≥ 5 %`
    → halt des nouvelles entrées jusqu'au jour UTC suivant. La référence
    day-start est capturée au premier check de chaque jour UTC
    (approximation documentée du reset FTMO à minuit serveur).
  - **Total DD** : `(initial_balance − equity) / initial_balance ≥ 10 %`
    → halt permanent (jusqu'au redémarrage).
  - **Equity** utilisée (pas balance) → les pertes flottantes comptent,
    comme chez FTMO.
  - **Fail-closed** : si `account_info` est indisponible ou incohérent,
    les nouveaux trades sont bloqués par précaution (même politique que
    `check_ftmo_daily_dd` du moteur D1).
- Seuils centralisés : `FTMO_MAX_DAILY_DD_PCT=5.0`, `FTMO_MAX_TOTAL_DD_PCT=10.0`
  dans `config/risk_config.py`.
- Tests unitaires (dans le conteneur) : état normal → autorisé ; equity −5.5 %
  intraday → blocage « Daily DD » ; equity −11 % vs initiale → blocage
  « Total DD » ; `account_info=None` → blocage par précaution. 4/4 OK.

### B10 — Prix de fill réel persisté + log d'exécution structuré

`backend/trading/trade_executor.py` :

- Le résultat MT5 (`result.price` = fill réel broker) était déjà retourné par
  `MT5OrderExecutor` mais **jamais persisté** → slippage incalculable.
- `execute_signal` calcule désormais `slippage = (fill − theoretical) × signe`
  (signe : +1 BUY / −1 SELL → slippage positif = défavorable), l'ajoute au
  `result` (`fill_price`, `theoretical_price`, `slippage`) et émet un
  **log JSON structuré** `EXECUTION {...}` (symbol, strategy, ticket, volume,
  prix théorique, fill, slippage, timestamp UTC).
- `_log_trade` persiste en Mongo : `theoretical_price`, `fill_price`,
  `slippage` (en plus de `price` = prix du signal, conservé pour
  compatibilité).
- `live_trading_engine._process_signal` : `_tracked_positions[ticket]` reçoit
  aussi `fill_price` / `slippage` (le PnL de clôture reste calculé comme
  avant — pas de changement de comportement).

### B11 — Centralisation des constantes de risque (valeurs inchangées)

Nouveau module `backend/config/risk_config.py` — source unique :

| Constante | Valeur | Consommateur | Unité |
|---|---|---|---|
| `SETTINGS_DEFAULT_RISK_PCT` | 0.5 | `config/settings.py` (`default_risk_per_trade`) | % |
| `M15_RISK_NORMAL_PCT` | 1.0 | `trading/risk_manager.py` | % |
| `M15_RISK_DRAWDOWN_PCT` | 0.5 | `trading/risk_manager.py` | % |
| `M15_MAX_RISK_PCT` | 1.0 | `trading/risk_manager.py` | % |
| `D1_MAX_RISK_FRACTION` | 0.02 | `d1_signal_engine.py` (`MAX_RISK_PCT`) | fraction |
| `FTMO_MAX_DAILY_DD_PCT` | 5.0 | risk_manager (B9) + D1 (`MAX_DD_DAILY_PCT = /100`) | % |
| `FTMO_MAX_TOTAL_DD_PCT` | 10.0 | risk_manager (B9) | % |

Les anciens noms locaux sont conservés comme alias → aucun autre site
d'appel modifié, **valeurs effectives strictement identiques**
(0.5 % settings / 1 % M15 / 2 % D1).

### Vérifications

- `python -m py_compile` OK sur les 6 fichiers (risk_config, settings,
  risk_manager, trade_executor, live_trading_engine, d1_signal_engine).
- Tests kill-switch : 4/4 OK dans le conteneur (voir B9).
- Pas d'impact backtest : aucun de ces fichiers n'est utilisé par
  `backtesting/engine.py` → baseline `baseline_post_step2.json` inchangée.

**Action requise côté live** : redémarrer `trading-bot-backend` pour activer
B9/B10 (le kill-switch bloque de nouvelles entrées en cas de DD — vérifier
l'état du compte avant redémarrage).

---

## Étape 5 — Audit complet des 26 stratégies (2026-08-08)

Tâche 2 de la mission « filtre sentiment FinDPO + audit ». **Aucun code de
stratégie modifié** — rapport en lecture seule : `AUDIT_STRATEGIES.md`.

Constats majeurs (détails et file:line dans le rapport) :

- **Critiques** : `_pip_size` de MACRO_NEWS_SNIPER (`"US" in "EURUSD"` → SL/TP
  absurdes) ; géométrie SL/TP inversable en backtest (PAUL_COT, PEPIJN_PYRAMID) ;
  caps journaliers morts (CHOON_SCALP, `record_trade` jamais appelé) ; caps
  journaliers sur horloge murale `date.today()` faussant les backtests
  (TREND_RSI_PULLBACK notamment) ; paper trading non tronqué (bougie en
  formation → divergence paper/live, toutes stratégies) ; live SMC_ICT qui
  bypass la factory (`mitnick-server.py`, `server.py`) ;
  `FTMO_SMC_ICT_BEST.py` non tracké par git (4 stratégies mortes sur clone
  frais) ; doublon mort `strategies/trading_sasha_strategy.py` (optimiseur
  orphelin) ; TP émis ≠ logique documentée (TRIPLE_RSI) ; STATISTICAL_ARBITRAGE
  n'est pas un arbitrage (pas de hedge ratio, un seul leg).
- **Aucun look-ahead réel** dans les 26 fichiers — l'étape 2 est respectée
  partout (seuls des look-*behind* défensifs : TJR H4, TRADING_SASHA M5).
- **Robustesse** : seuls SMC_ICT* (Sharpe 0.41-0.47, PF 1.05-1.06) et
  TRADING_SASHA (Sharpe 1.77, PF 1.31) tradent au harness 1 an ; 23/28
  stratégies à 0 trade → métriques insuffisantes ; 9 stratégies jamais
  validées (liste en dur `validation_engine.py`).
- **Implications Tâche 1** documentées (point d'insertion unique, stratégies
  contrarian à exempter, whitelist MACRO_NEWS_SNIPER, etc.).

---

## Étape 6 — Filtre de sentiment pré-trade FinDPO-lite (2026-08-08)

Tâche 1 de la mission « filtre sentiment FinDPO + audit ». Nouveau package
`backend/sentiment_filter/` (aucune modification `.env`/Docker) appliquant les
principes du papier FinDPO (arXiv:2507.18417) :

### Module (`backend/sentiment_filter/`)

- **`config.py`** — `SENTIMENT_CONFIG` : fichier de config DÉDIÉ (pas `.env`).
  Source CryptoCompare News API v2 (gratuite, sans clé), cache 30 min, 20
  articles max/symbole. Modèle `finbert` (ProsusAI/finbert) avec fallback
  lexique, température T=2.0 (calibrable). Seuils validés par l'utilisateur :
  **BLOCK si |score| > 0.5, REDUCE ×0.5 si 0.3 < |score| ≤ 0.5** (désaccord
  avec le signal uniquement), min 2 articles. Turnover : max 3 bascules de
  régime/symbole/jour + hystérésis 0.05. Exemptions (audit §5) :
  `MACRO_NEWS_SNIPER` (trade les news), contrarian (`TRIPLE_RSI_MEAN_REVERSION`,
  `LIQUIDITY_SWEEP_REVERSAL`, `VWAP_INSTITUTIONAL_REVERSAL`), basket
  (`MOMENTUM_CROSS_ASSET`, `STATISTICAL_ARBITRAGE`). Mapping 18 symboles →
  mots-clés macro.
- **`scorer.py`** — `SentimentScorer` : logit-to-score `score = P(pos) −
  P(neg) ∈ [-1,+1]`. FinBERT chargé paresseusement (`top_k=None` → probas 3
  classes, repassées en logits via log pour appliquer la température avant
  softmax). Fallback déterministe : lexique financier local (saturation douce).
  `calibrate_temperature(texts, labels)` : fit de T par minimisation NLL sur
  grille 0.5→5.0 (FinDPO §3).
- **`news_provider.py`** — fetch async CryptoCompare (aiohttp, fallback
  urllib en thread), cache TTL avec conservation de l'ancien cache en cas
  d'échec, filtrage par mots-clés du symbole. Toute erreur réseau → liste
  vide → neutre (jamais de blocage sur panne de la source).
- **`filter.py`** — `SentimentFilter.evaluate(symbol, direction, strategy)`
  → `ALLOW / REDUCE / BLOCK` + `volume_multiplier`. Agrégation = moyenne des
  scores des headlines du jour. **Contrôle de turnover** : max 3 bascules
  aligné↔conflit par symbole/jour UTC ; budget épuisé → **dernière décision
  figée** jusqu'au lendemain (robustesse aux coûts, FinDPO §5). Hystérésis :
  sortie de « conflit » seulement sous `reduce_threshold − 0.05`. Log JSON
  structuré `SENTIMENT_DECISION {...}` (stratégie, symbole, signal technique,
  score, n_articles, décision, multiplicateur, raison, ts) à chaque évaluation.
  **Fail-open** : toute exception → ALLOW.
- **`test_sentiment_filter.py`** — 18 tests (scorer/provider mockés, zéro
  réseau/FinBERT) : aligné BUY/SELL, opposé fort → BLOCK, opposé modéré →
  REDUCE ×0.5, neutre, < min_articles, 3 exemptions, fail-open, disabled,
  agrégation, **turnover figé** (séquence alternée → après 3 bascules la
  dernière décision est rejouée), bornes lexique, softmax température,
  calibration NLL. **18/18 OK** dans le conteneur.

### Intégration uniforme (point d'insertion moteur, PAS par stratégie)

- **`trading/live_trading_engine.py` `_process_signal`** : gate sentiment
  après le risk check, avant `execute_signal`. BLOCK → `_log_signal(executed=
  False, reason)` + abandon ; REDUCE → `volume_multiplier` passé à l'executor.
- **`trading/trade_executor.py` `execute_signal`** : nouveau paramètre
  `volume_multiplier=1.0` ; volume ajusté `max(0.01, round(v × mult, 2))`.
- **`paper_trading/paper_monitor.py`** : même gate avant `_calc_volume` —
  BLOCK → `_log_paper_signal(..., False, reason)` + skip ; REDUCE → volume ×0.5.
- **`d1_signal_engine.py`** (correctif post-commit) : même gate après
  `calc_lot_size`, avant envoi Telegram/exécution — BLOCK → skip + notif
  Telegram ; REDUCE → `lot_size` ×0.5 (borné `volume_min`). Sans ce point,
  les edges D1 (RSI2_MR, EMA_TREND_PULLBACK, BOLLINGER_REVERSION)
  échappaient au filtre.
- **`filter.py` `aggregate_score` rendu async** (`asyncio.to_thread`) :
  l'inférence FinBERT CPU (et le téléchargement du modèle au 1er appel)
  sont synchrones et longs → exécutés hors de l'event loop des moteurs.

Le backtest n'est PAS modifié (pas de news historiques gratuites → le filtre
reste un garde-fou live/paper ; l'audit §5 documente pourquoi un backtest du
filtre exigerait une source de news horodatées payante).

### Vérifications

- `py_compile` OK sur les 9 fichiers (6 nouveaux + 3 modifiés).
- Tests unitaires : 18/18 OK (`python -m unittest sentiment_filter.test_sentiment_filter`).
- Smoke test end-to-end (lexique) : SELL contre news haussières USD → BLOCK
  (score +0.75) ; BUY → ALLOW.
- FinBERT pré-téléchargé dans le conteneur : `backend: finbert`, score +0.39
  sur texte haussier (adouci par T=2.0, cohérent).
- Dépendances : torch 2.13.0+cpu + transformers 5.14.1 installés dans le
  conteneur (`pip install`, survit au `docker restart`, perdu à la
  recréation — Dockerfile non modifiable). Sans elles, fallback lexique
  automatique (testé).

### Correctif post-déploiement (révélé par le restart)

- **`paper_trading/paper_monitor.py`** : un edit non commité d'une session
  antérieure (embarqué par inadvertance dans `12a651b`) avait ré-indenté
  `strategy = StrategyFactory.create(...)` **dans** le bloc
  `if strategy_name == "BB_SQUEEZE_SCALPING":` → `UnboundLocalError` pour
  toutes les autres stratégies, et le handler `except` référençait
  `sig_timeframes` (également non lié à ce stade) → double exception,
  génération de signaux paper totalement cassée. Le processus conteneur
  tournait sur l'ancien code en mémoire → bug dormant jusqu'au restart.
  Corrigé : création de la stratégie sortie du bloc if ; handler `except`
  utilise `_sig_tfs` (toujours lié). Vérifié après restart : 44 scans
  stratégie×symbole sans erreur, tous services OK.

### Couverture multi-timeframes (vérification)

Le filtre est **indifférent au timeframe** (agrégation news journalière par
symbole) et tous les chemins d'exécution automatisés sont couverts :

- **Live** : chaque stratégie déclare son `strategy.timeframe` (M1=1, M5=5,
  M15=15, H1…) ; `_check_signals` fetch les données du bon TF
  (`live_trading_engine.py:521-522`) mais **tous** les signaux — quel que
  soit le TF — passent par `_process_signal` (funel unique, `:558`) où se
  trouve le gate sentiment. M1/M5/M15/H1 couverts sans distinction.
- **Paper** : `paper_monitor` est aussi un funnel unique (gate avant
  `_calc_volume`) — toutes stratégies/TF couvertes.
- **D1** : gate dans `d1_signal_engine.py`.
- **Volontairement NON filtrés** : endpoint `/live/test-trade`
  (`live_trading_routes.py:741`, trade manuel de test UI = décision
  utilisateur) et `mitnick-active_position_manager.py` (clôtures de
  positions = risk management, ne doit jamais être bloqué).
- **Dormants** (non exécutés par le conteneur, CMD = `server.py`) :
  `mitnick-server.py`, `mitnick-live_ftmo_smc_ict.py`,
  `mitnick-live_ftmo_vp.py`. Si l'un est relancé un jour, il faudra y
  ajouter le gate.

**Action requise côté live** : ~~`docker restart trading-bot-backend`~~
**FAIT** (2026-08-08 ~21:43) — le filtre est actif, FinBERT opérationnel.
Après une recréation du conteneur (`docker compose up --build`) : réinstaller
torch/transformers, ou basculer `"model": "lexicon"` dans
`backend/sentiment_filter/config.py` pour figer le mode fallback.

---

## Étape 7 — Corrections des bugs de l'audit (2026-08-09)

Session de correction des bugs identifiés dans `AUDIT_STRATEGIES.md`
(un commit par fix, tests de non-régression dans
`backend/strategies/test_audit_bugfixes.py`).

### P0 — `_pip_size` de MACRO_NEWS_SNIPER (critique)

- **Bug** : `macro_news_sniper_strategy.py:186` — `"US" in symbol` classait
  toute paire contenant « US » (EURUSD, GBPUSD, AUDUSD, NZDUSD) comme un
  indice → pip = **1.0** au lieu de 0.0001 → `sl_dist = 15 pips × 1.0 = 15.0`
  unités de prix (~10 000× trop large, SL à 15 dollars sur EURUSD).
- **Fix** : classification structurelle — suffixe broker retiré
  (`split(".")[0]`), préfixes d'indices explicites (`US30/US100/US500/
  USTEC/US2000`) → 1.0, puis JPY → 0.01, XAU → 0.1, XAG → 0.01, défaut
  Forex 0.0001.
- **Test** : `TestPipSizeP0` — 6 tests (majors USD, paires JPY, métaux,
  indices, suffixes broker `.a`/`m`/`.pro`, casse) — 6/6 OK.
- Régression filtre sentiment : 18/18 OK.

### P1 — Géométrie SL/TP inversable (PAUL_COT, PEPIJN_PYRAMID)

- **Nuance par rapport à l'audit** (vérifié avant correction) : le live était
  déjà protégé (`validate_signal` appelé dans `_process_signal`) et le moteur
  de backtest aussi (`_is_signal_geometry_valid`, `engine.py:587`, ajouté à
  l'étape 2). **Le vrai trou résiduel était `strategy_validation/validator.py`**
  (aucun check → trades simulés avec géométrie inversée → métriques faussées).
- **Fix (périmètre validé : funnel + stratégies)** :
  - `base_strategy.py` : nouveau garde-fou partagé
    `BaseStrategy.is_geometry_valid(direction, entry, sl, tp)` — fail-safe,
    n'inverse jamais silencieusement (BUY : sl<entry<tp ; SELL : tp<entry<sl).
  - `paul_cot_strategy.py` : rejet explicite (HOLD + reason) si le swing
    fractal H4 (âgé ≥5 barres) place le SL du mauvais côté de l'entrée.
  - `pepijn_pyramid_strategy.py` : idem quand `entry=zone_mid` sort du mauvais
    côté du swing M5.
  - `strategy_validation/validator.py` : même garde dans la boucle de
    simulation (miroir du funnel `engine.py`), signal skippé + log debug.
- **Tests** : `TestGeometryP1` — 8 tests (BUY/SELL valides, 4 inversions,
  égalités dégénérées, direction inconnue) — 14/14 au total, 18/18 sentiment.

### P2 — Caps journaliers morts / horloge murale (CHOON, TREND_RSI)

- **CHOON_SCALP** : `_DailyState.record_trade` était défini mais **jamais
  appelé** → `trades` restait à 0 → `MAX_DAILY_TRADES=3` jamais atteint
  (cap mort). Fix : appel à l'émission du signal (sémantique identique à
  TREND_RSI). Les caps en pips (±200/−100) restent informatifs : ils
  exigent un retour d'exécution que la stratégie ne reçoit pas (documenté
  dans l'audit comme évolution séparée).
- **TREND_RSI_PULLBACK + CHOON** : clés journalières sur `date.today()`
  (horloge murale) → en backtest, tout l'historique s'accumulait sous un
  seul jour calendaire → cap atteint après 3 signaux puis plus aucun
  signal sur tout le reste du backtest → **stats structurellement fausses**.
  Fix : `day` dérivé de `df.index[-1]` (date des données) passé à
  `_daily_count/_daily_increment` et `_DailyState.get/record_trade/
  cleanup_old` ; fallback horloge murale si l'index n'est pas temporel.
  En live, comportement identique (df.index[-1] = jour UTC courant).
- **Tests** : `TestDailyCapsP2` — 4 tests (cap effectif, reset au jour
  suivant, purge des anciennes clés) — 18/18 au total, 18/18 sentiment.

### P6 — Bougie en formation analysée en paper trading

- `paper_monitor._get_candles` retournait la bougie MT5 **en formation**
  en dernière ligne (contrairement à la description initiale de l'audit —
  « positions/historique accumulent » — le bug réel, vérifié dans le code,
  est la troncature absente des bougies). Les stratégies lisent `.iloc[-1]`
  en interne → le paper analysait une bougie incomplète, divergeant du
  live (`df_main.iloc[:-1]`, B3) et du backtest.
- Fix (point unique) : `df.iloc[:-1]` au retour de `_get_candles`, après
  `_build_df` (colonnes rolling causales → valeurs des bougies clôturées
  inchangées). Couvre les 3 chemins de génération de signaux (`:360`,
  `:462`, `:550`). Effets de bord acceptés et documentés dans le code :
  taux USDJPY et tick synthétique de repli sur dernière M5 clôturée
  (≤5 min), RSI D1 non pollué par la bougie du jour.
- **Tests** : `TestFormingBarP6` — 2 tests (troncature de la 5ᵉ bougie,
  pas de troncature si <2 bougies) — 20/20 au total, 18/18 sentiment.

### P3 — « Bypass factory SMC_ICT en live » : non reproduit (doc uniquement)

- Vérification du code actif : `server.py` ne fait que pré-charger les
  stratégies via la factory ; `smc_ict_strategy.py` est enregistré via
  `@StrategyFactory.register` ; **aucune** référence SMC en dur dans
  `live_trading_engine.py`. Le contournement décrit par l'audit n'existe
  que dans `mitnick-server.py`, script **dormant** (le conteneur exécute
  uniquement `server.py`). Aucun correctif code — entrée documentaire.

### P4 — Doublon mort `strategies/trading_sasha_strategy.py` supprimé

- 168 lignes à la racine du package, doublon de la v3 active
  (`implementations/trading_sasha_strategy.py`, importée par
  `implementations/__init__.py`). Aucun import actif. Note :
  `optimization/optimize_all_symbols.py` y **écrit** un stub généré (pas
  un import) — recréerait le fichier si relancé, sans impact.

### P5 — `backend/FTMO_SMC_ICT_BEST.py` désormais suivi par git

- Requis par l'import paresseux de `mitnick_backtest_walk_forward`
  (`backtest_routes._get_walk_forward_runner`) mais jamais commité →
  tout clone frais cassait le walk-forward. Aucun secret détecté ;
  ajout validé par l'utilisateur.

---

## Étape 8 — Réparation rubriques Validation & Backtesting (2026-08-09)

### Symptômes

- Rubrique **Validation** : leaderboard vide, seuls 5 résultats en base —
  tous `TREND_RSI_PULLBACK` en « Timeout after 600s » (run nocturne 02:30
  et run manuel 10:49). Run complet de 190 tests figé à 0 %.
- Rubrique **Backtesting** : historique vide (aucun document
  `backtest_results` en base — le moteur lui-même fonctionne, vérifié par
  `run-sync` : 8 trades en 0,32 s sur RSI×EURUSD 1 semaine).
- Effet système : conteneur à **209 % CPU** → timeouts MongoDB
  (`get_paper_signals error: mongodb:27017: timed out`) → API dégradée.

### Cause racine 1 — le loader parsait les archives TICK (des heures)

- **Diagnostic mesuré** : `_load_from_zips` ouvrait **tous** les `.zip` du
  répertoire symbole — y compris les **74 archives TICK**
  (`HISTDATA_..._T202001.zip` …, ajoutées pour ReplayTV) dont le datetime
  millisecondes échouait au format rapide `%Y%m%d %H%M%S` → repli
  **dateutil élément par élément** (~3-4 min par fichier, des millions de
  lignes) → chargement de **plusieurs heures par symbole** → chaque
  premier test d'un symbole dépassait le timeout 600 s (le chargement est
  DANS l'appel chronométré). Profil constaté : 4 warnings `Could not
  infer format` puis blocage. (L'hypothèse initiale — fallback RSI O(n²)
  de TREND_RSI_PULLBACK — était erronée : le loader fournit déjà les
  colonnes `rsi`/`sma_20`/`sma_50`/`atr` ; le pré-calcul ajouté au
  validateur est conservé comme filet de sécurité O(1).)
- Fixes (`data_loader.py`) :
  1. `_load_from_zips` ne retient que les archives **`_M1`** (8 retenues
     pour EURUSD, 74 archives tick ignorées) — supprime aussi la
     pollution potentielle des bougies M1 par des lignes tick.
  2. `_normalise_df` : chaîne de formats explicites vectorisés
     (`%Y%m%d %H%M%S`, variantes ticks/points/tirets) avant tout repli
     dateutil ; suppression de `infer_datetime_format` (déprécié).
- Mesure : chargement EURUSD M15 (150 184 barres, 2020→2026) =
  **15,9 s** (avant : plusieurs heures — jamais terminé).

### Cause racine 2 — timeout sans effet sur le thread (threads zombies)

- `asyncio.wait_for` autour de `run_in_executor` **ne tue pas le thread** :
  après chaque timeout, la simulation O(n²) continuait en arrière-plan,
  occupant un slot du pool → au bout de quelques timeouts, plus aucun slot
  libre → run figé à 0 % et CPU saturé jusqu'au restart.
- Fix : abort coopératif — `threading.Event` par appel `validate()`,
  vérifié à chaque barre de `_simulate` (lève `_ValidationAborted`) ;
  l'engine appelle `request_abort()` au timeout et avale l'exception du
  futur abandonné via `add_done_callback`.

### Vérifications

- Suites de tests : 38/38 (20 audit + 18 sentiment).
- Conteneur redémarré (zombies tués) : API 200, mémoire 3,1 Gio → 102 Mio.
- **Validation TRP×EURUSD complète : 190,2 s** (avant : timeout 600 s
  systématique) — 1 100 trades IS, verdict métier normal (non approuvé,
  Sharpe −0,73 — la stratégie est jugée, ce n'est plus une panne).
- Backtest `run-sync` RSI×EURUSD 1 semaine : 8 trades en 0,32 s, persisté
  en base ; import walk-forward OK (P5).
- Nettoyage : les 5 lignes « Timeout after 600s » obsolètes supprimées de
  `strategy_validations`.

### Étape 8 bis — Timeouts EMA_PULLBACK / VWAP_REVERSAL (16 erreurs)

- **Symptôme** : run relancé après l'étape 8 → 16 nouvelles erreurs
  « timeout after 600s » : `EMA_PULLBACK` × 8 symboles et
  `VWAP_REVERSAL` × 8 symboles. CPU conteneur stable à 113 % pendant le
  run → l'abort coopératif fonctionne (aucun thread zombie).
- **Cause racine** : recalculs O(n²) dans les deux stratégies — le
  validateur passe des tranches croissantes (`df.iloc[:i+1]`) et chaque
  appel recalculait des ewm/masques sur TOUTE la tranche :
  - `ema_pullback_strategy._adx` : 4 chaînes ewm sur la tranche H4
    complète à chaque barre ; `_h4_ema_trend` : 3 ewm (span 20/50/200)
    + `_adx` à chaque barre.
  - `vwap_reversal_strategy._h4_bias` : ewm(span=50) H4 à chaque barre ;
    `_compute_vwap_bands` : masque booléen `idx >= today` scannant tout
    l'index (O(n) par barre).
- **Fixes** (sémantique strictement identique — ewm `adjust=False` est
  causal : la valeur à la position i ne dépend que des barres ≤ i) :
  1. `validator._ensure_indicator_columns` pré-calcule désormais aussi
     `ema_20` / `ema_50` / `ema_200` / `adx` (réplique exacte de la
     formule Wilder de `_adx`, n=14) en une seule passe par timeframe.
  2. `ema_pullback_strategy` : `_adx` lit la colonne `adx` si présente
     (fast path façon `_atr`) ; `_h4_ema_trend` lit `ema_20/50/200` si
     présentes. Comportement live inchangé (recalcul si colonnes
     absentes — MT5 ne les fournit pas).
  3. `vwap_reversal_strategy` : `_h4_bias` lit `ema_50` si présente ;
     `_compute_vwap_bands` borne l'entrée à `df.iloc[-300:]` avant le
     masque (300 barres M5 = 25 h ≥ « today » → résultat identique,
     scan borné).
- **Mesures** (avant : timeout 600 s systématique sur les 16 combos) :
  - `EMA_PULLBACK × EURUSD` : **161,6 s** (60 trades IS, verdict métier
    rendu : non approuvé).
  - `VWAP_REVERSAL × EURUSD` : **267,1 s** (1 160 trades IS, non
    approuvé).
- Suites de tests : 38/38. Run complet 190 tests relancé via l'API.

---

## Biais et bugs identifiés (inventaire)

| # | Sévérité | Fichier | Description | Statut |
|---|----------|---------|-------------|--------|
| B1 | Haute | `backend/backtesting/engine.py` `_slice_timeframe_until` | Bougie MTF en formation incluse dans les slices → la stratégie voit le close futur (look-ahead) | ✅ Corrigé (étape 2) |
| B2 | Haute | `backend/backtesting/engine.py` / `backtest_d1_edges.py` | Exécution au close de la barre de signal (`execution_delay_bars=0`) → biais optimiste | ✅ Corrigé (étape 2) |
| B3 | Haute | `backend/trading/live_trading_engine.py` | df passé aux stratégies inclut la bougie en formation (`iloc[-1]`) → divergence live/backtest | ✅ Corrigé (étape 2) |
| B4 | Haute | `backend/d1_signal_engine.py` | Scan D1 à 00:00 UTC sur bougie D1 en formation (RSI/EMA/BB sur bougie quasi vide) | ✅ Corrigé (étape 2) |
| B5 | Moyenne | `backend/telegram_bot.py` + `chart_generator.py` + `TradingChart.jsx` | Screenshots NanoGPT/Telegram toujours SMC/ICT quelle que soit la stratégie (bare except → fallback SMC ; pas de résolution d'alias ; renderer sans BB/VWAP/VP/RSI) | ✅ Corrigé (étape 1) |
| B6 | Haute (sécurité) | `frontend/src/components/TradingChart.jsx` | Clé API NanoGPT en clair dans le bundle navigateur + double appel frontend/backend | ✅ Corrigé (étape 1) |
| B7 | Moyenne | `backend/strategies/implementations/liquidity_sweep_strategy.py:139-149,524-529` | `_is_pullback_entry` : division par soi-même → toujours 1.0 (code mort / check inopérant) | ✅ Corrigé (étape 3) |
| B8 | Moyenne | `backend/strategies/implementations/ict_killzone_judas_strategy.py:82` | Fallback `pd.date_range(end=datetime.now())` fabrique des timestamps fictifs | ✅ Corrigé (étape 2) |
| B9 | Moyenne | `backend/trading/risk_manager.py` / `live_trading_engine.py` | Aucun kill-switch daily DD / total DD (règles prop firm) dans le moteur M15 | ✅ Corrigé (étape 4) |
| B10 | Faible | `backend/trading/trade_executor.py` / `mt5_bridge_service.py` | Prix de fill réel jamais persisté → slippage incalculable a posteriori | ✅ Corrigé (étape 4) |
| B11 | Faible | 3 fichiers | Risque par trade incohérent : 0.5% (settings) / 1% (M15) / 2% (D1) | ✅ Centralisé sans changement de valeur (étape 4) |

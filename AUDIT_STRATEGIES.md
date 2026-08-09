# Audit complet des stratégies — 2026-08-08

Rapport produit dans le cadre de la Tâche 2 (audit) avant implémentation du
filtre de sentiment (Tâche 1). Audit en lecture seule : aucun fichier de
stratégie n'a été modifié pour ce rapport.

**Périmètre** : 26 fichiers de stratégies + `base_strategy.py` +
`strategy_factory.py` + points d'appel (backtest `engine.py`, live
`live_trading_engine.py`, paper `paper_monitor.py`, validateur `validator.py`).

**Convention de causalité (post-étape 2)** : les moteurs backtest/live/validator
passent à `analyze()` un df **déjà tronqué sans bougie en formation** →
`df.iloc[-1]` = dernière bougie clôturée (usage correct, PAS du look-ahead).
**Exception détectée : le paper trading ne tronque pas** (voir § Transversal).

---

## 1. Métriques de robustesse disponibles (sources)

| Source | Date | Contenu |
|---|---|---|
| `backtest-data/all_strategies_backtest_1y_advanced_20260419_134900_summary.json` | 2026-04-19 | 28 stratégies, 1 an : **seules SMC_ICT* (18 trades, WR 33 %, Sharpe 0.41–0.47, PF 1.05–1.06) et TRADING_SASHA (19 trades, WR 36.8 %, Sharpe 1.77, PF 1.31) produisent des trades — 23/28 stratégies à 0 trade dans ce harness** |
| `backtest-data/D1_EDGE_backtest_20260317_235014.json` | 2026-03-17 | Système D1 parallèle : RSI2_MEAN_REVERSION 174 trades PF **0.76** (−48.7 %), EMA_TREND_PULLBACK 55 trades PF **2.23** (+71.9 %, DD 6.7 %), BOLLINGER_REVERSION 49 trades PF 1.11 (+6.3 %) |
| MongoDB `strategy_validations` | 2026-07-14 | 5 documents obsolètes (timeouts 600 s) — inexploitable |
| Mémoire projet (validation 4-tests) | 2026-03 | VolumeProfile_FTMO : 1/8 approuvé (GBPJPY seul) après fix H4 ; le reste échoue sur p-value WF/IS |

**Conséquence** : pour la majorité des stratégies M15, les métriques sont
**insuffisantes pour juger la robustesse** (0 trade dans le harness 1 an —
soit les conditions sont trop strictes, soit le harness ne fournit pas les
kwargs MTF requis, soit les caps journaliers muraux bloquent la simulation).
Le statut « robustesse » ci-dessous reflète cette réalité.

---

## 2. Audit par stratégie

Légende gravité : **C** = critique, **M** = mineur, **—** = aucun.

### 2.1 `asian_range_strategy.py` — ASIAN_RANGE_BREAKOUT
- **Bugs** : (M) fallback horaire silencieux `total_min = 10*60` si timestamp
  illisible → trade en fenêtre supposée (:191) ; (M) docstring « 2 signals/day »
  vs `MAX_DAILY_SIGNALS = 4` (:46) ; (M) `_daily_signals` sur `date.today()`
  mural (:129-140) ; (M) `pd.Timestamp(ts, tz="UTC")` sur index entier → epoch
  1970 → HOLD silencieux (:187).
- **Look-ahead** : aucun (swing H4 borné, range asiatique strictement passé).
- **Robustesse** : 0 trade au harness 1 an — données insuffisantes.
- **Recommandation** : HOLD explicite au lieu du fallback 10h00 (philosophie B8) ;
  aligner docstring/constante.
- **Filtre sentiment** : compatible (direction + `metadata.h4_trend`) ;
  `signal.symbol` non renseigné → lire le symbole du contexte.

### 2.2 `choon_scalp_strategy.py` — CHOON_SCALP
- **Bugs** : (C) **caps journaliers morts** — `_DailyState.record_trade()`
  jamais appelé nulle part → MAX_DAILY_TRADES/±pips ne se déclenchent jamais,
  sur-trading possible (:48, :197-202) —
  **✅ CORRIGÉ (commit 2c1d3c0, 2026-08-09)** : `record_trade` appelé à
  l'émission du signal, clé de jour = date des données (les caps en pips
  ±200/−100 restent informatifs — pas de retour d'exécution) ; (C backtest) fallback
  `datetime.now(timezone.utc)` si index non datetime → non-déterminisme (:205) ;
  (M) entrée au close **M15** alors que BB/RSI/bounce calculés en **M5** (:226,
  :295) ; (M) Step 4 « bounce confirmation » non bloquant malgré la doc (:283-292) ;
  (M) tolérance BB proportionnelle au prix (~13 pips EURUSD vs ~2.4 $ XAUUSD)
  (:256-257) ; (M) fallback H1 silencieux → bias calculé sur M15 (:211-212).
- **Look-ahead** : aucun.
- **Robustesse** : 0 trade harness 1 an — insuffisant. Non validée (absente de
  la liste `validation_engine.py`).
- **Recommandation** : incrémenter le compteur à l'émission (ou supprimer
  l'état mort) ; HOLD explicite au lieu du fallback horaire.
- **Filtre sentiment** : compatible mais **signaux répétés chaque bougie** (pas
  de cooldown) → déduplication nécessaire côté filtre ; `symbol` absent du signal.

### 2.3 `ema_pullback_strategy.py` — EMA_PULLBACK_TREND
- **Bugs** : (C) **session étiquetée « UTC » (:285-295) vs convention projet
  UTC+1 FTMO** → fenêtre réelle décalée d'1 h, incohérente avec
  asian_range/choon ; (M) géométrie SL invalide possible en tendance très forte
  (spread EMA20-50 > 5×ATR_H4 → SL au-dessus de l'entrée BUY) — rejeté par
  `validate_signal` en live mais pas en backtest (:152-153 vs :372) ; (M)
  fallback session `hour = 12` fail-open (:292) ; (M) cap par symbole vs doc
  « across all symbols » (:235) ; (M) cap consommé avant validation aval.
- **Look-ahead** : aucun (swing H4 exclut même la dernière barre, `_adx` causal).
- **Robustesse** : 0 trade harness 1 an — insuffisant. **Équivalent D1
  (EMA_TREND_PULLBACK) : PF 2.23, +71.9 %, DD 6.7 % — le meilleur edge mesuré
  du projet** (mais c'est le moteur D1 parallèle, pas cette classe M15).
- **Recommandation** : garde de géométrie SL (recaler à `entry ∓ min_sl` ou
  HOLD) ; aligner l'étiquette horaire sur UTC+1.
- **Filtre sentiment** : très bonne compatibilité (`metadata.h4_trend`,
  `h4_adx`, `m5_candle_type`) ; `symbol` absent du signal.

### 2.4 `gamma_scalping_strategy.py` — BB_SQUEEZE_SCALPING
- **Bugs** : (M) **nom de fichier ≠ classe ≠ nom enregistré** (gamma_scalping ↔
  BB_SQUEEZE_SCALPING) — confusion de traçabilité ; (M) validation de symbole
  poreuse : `sym == ""` passe toujours (`startswith("")` vrai) (:118-119) ;
  (M) docstring « XAUUSD only » vs 11 symboles acceptés (:81-85) ; (M) couplage
  fragile au filtre de régime (seuil 1.10 dépend des valeurs discrètes
  {0.5, 1.0, 1.25}) (:127) ; (M) **aucun cooldown** → signaux empilés pendant
  l'expansion BB ; (M) viabilité : SL = 0.5×ATR M5 sur XAUUSD ≈ spread×2-3 →
  RR 3.0 brut de spread.
- **Look-ahead** : aucun (fenêtres strictement passées).
- **Robustesse** : 0 trade harness 1 an — insuffisant. Non validée.
- **Recommandation** : cooldown par épisode squeeze→expansion ; renommer le
  fichier ou le registre.
- **Filtre sentiment** : bonne (`metadata.regime`, `bb_squeeze_depth`) ;
  dédupliquer les signaux répétés.

### 2.5 `ict_killzone_judas_strategy.py` — ICT_KILLZONE_JUDAS
- **Bugs** : (C latent) **fallback DST wall-clock** dans `_ny_timezone()`
  (:112-119) : sans `tzdata` (Windows), l'offset EDT/EST est déduit de la date
  **d'aujourd'hui** et appliqué à tout l'historique → kill zones décalées d'1 h
  sur ~5 mois de l'année en backtest ; (M) PDH/PDL contaminés : fallback 96
  barres incluant le jour courant (:347-349) ; (M) asian range fallback idem
  (:383) ; (M) `eq_high/eq_low` formables il y a 1 bougie → sweep trivial
  (:395-398) ; (M) garde `min_sl` destructive (remplace le SL structurel ICT
  par un SL serré) (:571-573). Fix B8 (ValueError si pas de DatetimeIndex)
  confirmé en place.
- **Look-ahead** : aucun (scans tous bornés à la dernière bougie clôturée).
- **Robustesse** : 0 trade harness 1 an — insuffisant.
- **Recommandation** : dériver l'offset EDT/EST de la date de la barre
  analysée (jamais de `datetime.now()`) ; documenter `current_time`.
- **Filtre sentiment** : **la plus prête** — seule stratégie avec
  `signal.symbol` renseigné + `metadata.alert` (`EXECUTE_NOW`) permettant au
  filtre de ne s'activer que sur les signaux exécutables.

### 2.6 `juan_swing_fib_strategy.py` — JUAN_SWING_FIB
- **Bugs** : (M) pas de data guard initial (`df.index[-1]` sur df vide →
  IndexError) (:160) ; (M) **géométrie violable** : entry = fib 61.8 % (ordre
  limit) avec SL à fib 78.6 % − buffer — après une chute rapide le prix courant
  peut être sous le SL au moment du signal LONG (:212, :239-242) ; (M)
  `MIN_RR = 2.0` mort (:136) ; (M) dégradations silencieuses : biais « D1 »
  calculé sur H4/M15 si `df_d1` absent (:166-170) ; (M) doc « London + NY » vs
  code NY only, fuseau UTC vs UTC+1 (:31).
- **Look-ahead** : aucun (fractals confirmés dans le passé, lag 5 barres H4).
- **Robustesse** : 0 trade harness 1 an — insuffisant. Non validée.
- **Recommandation** : rejeter le signal si le prix a déjà franchi le SL ;
  exiger les vrais TF (HOLD explicite) au lieu de la dégradation silencieuse.
- **Filtre sentiment** : compatible ; noter que le biais D1 est déjà un filtre
  macro primitif (risque de redondance — à gérer en config).

### 2.7 `killzone_ob_strategy.py` — KILLZONE_ORDER_BLOCK
- **Bugs** : (M) `_daily_signals` sur `date.today()` + quota consommé à la
  génération (:212-213, :411) ; (M) **SL du mauvais côté possible** : entrée
  acceptée jusqu'à 30 % sous `ob_low` alors que SL = `ob_low − 0.2×ATR` → SL >
  entry BUY si range OB large (:152-157, :363) ; (M) **3 sources contradictoires
  pour les fenêtres killzone** (commentaires :54-56, code (9,11)/(14,16),
  message :287-288) ; (M) displacement confirmé avec body nul si ATR = 0 (:170) ;
  (M) `tz="UTC"` forcé sur index naïf (:274).
- **Look-ahead** : aucun.
- **Robustesse** : 0 trade harness 1 an — insuffisant.
- **Recommandation** : source unique pour les fenêtres killzone + fuseau
  documenté ; clé de cap dérivée du timestamp de barre.
- **Filtre sentiment** : compatible (`metadata.h4_bias`, `killzone`) ;
  particularité : fenêtres de 2 h → snapshot de sentiment à l'ouverture de la
  killzone recommandé.

### 2.8 `liquidity_sweep_strategy.py` — LIQUIDITY_SWEEP_REVERSAL
- **Bugs** : (M) cap journalier **global tous symboles** sur `date.today()`
  (:363-365) ; (M) **gate 5d structurellement inopérant** (pullback_pct > 1.0
  en pratique → le filtre counter-trend ne mord que via la pénalité de
  confidence, absorbable) (:534-550) ; (M) lundi sans PDH/PDL (veille =
  dimanche) (:178) ; (M) branche « prev bar » prend le premier niveau trié, pas
  le meilleur sweep (:304-329) ; (M) fallback session `hour = 13` permissif
  (:422). B7 (`_sweep_pullback_pct`) corrigé à l'étape 3 — non re-signalé.
- **Look-ahead** : aucun.
- **Robustesse** : 0 trade harness 1 an — insuffisant.
- **Recommandation** : rendre le gate 5d effectif (mesurer le retracement sur
  une barre post-sweep) ou le supprimer honnêtement.
- **Filtre sentiment** : **attention — stratégie de renversement, souvent
  counter-trend** (`metadata.is_counter_trend`) : un filtre aligné tendance la
  bloquerait structurellement → désactiver/inverser le filtre pour celle-ci,
  ou ne l'appliquer qu'aux trades `h4_bonus > 0`.

### 2.9 `macro_news_sniper_strategy.py` — MACRO_NEWS_SNIPER
- **Bugs** : (C) **`_pip_size` : `"US" in "EURUSD"` est vrai** → EURUSD,
  GBPUSD, AUDUSD, NZDUSD reçoivent `pip_size = 1.0` au lieu de 0.0001 → SL =
  entry − 15 (**prix négatif**), TP = entry + 150 (:181-187, :336) —
  **✅ CORRIGÉ (commit 8f8170e, 2026-08-09)** : classification structurelle
  (préfixes d'indices US30/US100/US500/USTEC/US2000, suffixe broker retiré) +
  tests `TestPipSizeP0` ;
  (C backtest) **non-backtestable** : événements lus dans
  `ff_calendar_thisweek.json` = semaine réelle courante → HOLD permanent sur
  historique (:34, :227) ; (M) race de threads de refresh news (fetch 8 s →
  burst de threads daemon) (:54-69) ; (M) échec API indistinguable de « pas de
  news » (cache `[]` 1 h → aveugle en cas de panne) (:50-51) ; (M) spike
  confirmé si `avg_range = 0` (:172) ; (M) **trailing stop fantôme** : ATR×3
  calculé mais TP fixe 10×SL émis (:337-341) ; (M) pas de plafond d'exposition
  corrélée (une news USD peut déclencher EURUSD+GBPUSD+XAUUSD simultanément).
- **Look-ahead** : aucun sur les prix.
- **Robustesse** : non évaluable (non-backtestable par construction).
- **Recommandation** : corriger `_pip_size` par table exacte (correctif le plus
  rentable de l'audit) ; HOLD explicite « backtest non supporté » si
  `current_time` ≠ horloge réelle.
- **Filtre sentiment** : **interaction directe** — cette stratégie trade les
  news : le filtre doit la **whitelister** (sinon 100 % de veto) ; mieux :
  exploiter `metadata.news_event`/`pre_bias` comme *source* de sentiment.

### 2.10 `momentum_cross_asset_strategy.py` — MOMENTUM_CROSS_ASSET
- **Bugs** : (C backtest) non-backtestable sans `current_time` (rebalance le
  1er du mois 00h UTC sur horloge réelle) (:109-122) ; (M) **chevauchement
  LONG/SHORT à 3 symboles** : le symbole médian reçoit un LONG au lieu de HOLD
  (:172-180) ; (M) dégradation silencieuse : momentum « 12-1 mois » calculé sur
  du M15 si `df_d1` absent (:138-142) ; (M) NaN non filtrés dans le ranking →
  ordre imprévisible (:167) ; (M) signal réémis 4× dans la fenêtre 1er du mois
  sans `last_rebalance_date` externe (:125) ; (M) 1er du mois un week-end =
  mois sauté ; (M) biais de conception : returns bruts non normalisés par la
  volatilité → les indices dominent structurellement le ranking.
- **Look-ahead** : aucun en interne ; **risque d'interface** si l'appelant
  passe des D1 non tronqués (troncation 100 % déléguée).
- **Robustesse** : non évaluable.
- **Recommandation** : exiger ≥ 5 symboles ou sélection disjointe longs/shorts ;
  normaliser le score par la volatilité (score/σ).
- **Filtre sentiment** : appliquer au **niveau panier** (veto risk-off global)
  plutôt que par jambe — la direction est relative au classement, pas une
  conviction absolue ; horizon mensuel mal calibré pour un sentiment ponctuel.

### 2.11 `moving_average_strategy.py` — MovingAverage
- **Bugs** : (M) SL du Mode B dimensionné en ATR **H4** pour une entrée M15 →
  comportement backtest/live non homogène (:172, :188-189) ; (M) `_daily_signals`
  sur `date.today()`, nettoyage partiel (:43-58) ; (M) cap consommé avant
  validation aval (:195, :219, :314) ; (M) fallback session `hour = 12`
  fail-open (:126) ; (M) cas dégénéré `atr_val == 0` → TP = entry (:296-304).
- **Look-ahead** : aucun (filtre session sur timestamp de donnée — correct).
- **Robustesse** : 0 trade harness 1 an — insuffisant.
- **Recommandation** : ancrer le compteur sur la date de la donnée ; unifier
  l'ATR du Mode B sur le TF d'entrée.
- **Filtre sentiment** : bonne (`metadata.mode`, `direction`) ; `symbol` via
  contexte (patché par `paper_monitor.py:639-640`).

### 2.12 `orb_strategy.py` — ORB_LONDON_OPEN (audit seul, contrainte permanente)
- **Constats (aucune recommandation de modification)** :
  - Look-ahead : aucun — le range 07:00-07:15 n'est lu qu'à partir de 07:15
    (garde :188), breakout sur clôtures uniquement.
  - (M constat) fallback session fail-open `total_min = 480` (:178-186).
  - (M constat) logique « continuation » : entrée possible plusieurs barres
    après le breakout → RR effectif souvent < 1 malgré « RR 1.5 » doc (:234-238).
  - (M constat) cap consommé avant validation aval (`_record_trade` :321).
  - (M constat) fallback M15 → 1 barre dans la fenêtre → HOLD systématique
    (connu, corrigé côté validator via `SMC_STRATEGIES`).
  - Fenêtres en UTC brut ; sur données FTMO UTC+1 en live, glissement d'1 h.
- **Robustesse** : 0 trade harness 1 an (harness sans M5) — insuffisant.
- **Filtre sentiment** : compatible (`metadata.h4_bias`, niveaux ORB) ;
  particularité : signal mono-trade journalier → le veto sentiment doit être
  appliqué **avant** `_record_trade`, sinon le trade du jour est perdu.

### 2.13 `paul_cot_strategy.py` — PAUL_COT_FUNDAMENTAL
- **Bugs** : (C) **géométrie SL inversable** : `sl = swing_lo − 0.3×ATR` — après
  une chute rapide, la clôture peut être sous le swing low → SL au-dessus de
  l'entrée BUY ; la garde :237 ne couvre que `sl_dist < 1e-9` (:231-239) —
  **✅ CORRIGÉ (commit 3cf2c90, 2026-08-09)** : garde
  `BaseStrategy.is_geometry_valid` avant émission + tests `TestGeometryP1` ;
  (M) proxy « hebdo » par stride `iloc[::6]` : phase dépendante de l'origine du
  df, ignore jusqu'à 5 barres H4 récentes, commentaire contradictoire (30
  barres vs 6) (:156-157) ; (M) SL quasi-nul possible → sizing explosif (:237) ;
  (M) entrée = close H4 (jusqu'à 4 h de retard) (:227) ; (M) `MIN_CONFIDENCE=55`
  caduc (confiance minimale réelle ≈ 82.5 → seuil jamais atteint) (:129, :250-259) ;
  (M) fallbacks TF silencieux (H1 calculé sur H4) (:151, :215).
- **Look-ahead** : aucun.
- **Robustesse** : 0 trade harness 1 an — insuffisant. Non validée. Note : la
  stratégie n'utilise **pas de vraies données COT CFTC** (proxy technique —
  docstring :5-12).
- **Recommandation** : valider le côté du SL avant émission ; proxy hebdo par
  resample aligné.
- **Filtre sentiment** : très bonne adéquation conceptuelle (déjà un proxy de
  sentiment) ; mapping LONG/SHORT → BUY/SELL fait en interne (:265).

### 2.14 `pepijn_pyramid_strategy.py` — PEPIJN_PYRAMID
- **Bugs** : (C) **TP/SL inversables car `entry = zone_mid` ≠ prix de marché** :
  TP = `bos.level + 2×ATR` peut être sous l'entrée si le prix a couru ;
  SL = swing low M5 peut être au-dessus de `zone_mid` en mode limit ;
  la garde `rr < 1.5` ne corrige pas l'inversion (:244-264) —
  **✅ CORRIGÉ (commit 3cf2c90, 2026-08-09)** : garde
  `BaseStrategy.is_geometry_valid` avant émission + même garde ajoutée au
  validateur (`strategy_validation/validator.py`) ; (C backtest)
  fallback `datetime.now(timezone.utc)` si index non datetime (:178) ;
  (M) code mort `(5 if sess == "london" else 5)` (:275) ; (M) fallbacks TF
  silencieux chaînés (:185, :196, :235).
- **Look-ahead** : aucun sur les prix.
- **Robustesse** : 0 trade harness 1 an — insuffisant. Non validée.
- **Recommandation** : validation de géométrie avant émission (BUY :
  sl < entry < tp) avec recalage ATR ; HOLD explicite au lieu du fallback horaire.
- **Filtre sentiment** : compatible ; particularités : entrée = prix **limit**
  (évaluer le sentiment à l'entrée prévue) ; les `pyramid_levels` (adds à
  +1R/+2R) ne sont pas couverts par un filtre pré-trade.

### 2.15 `qnn_regime_strategy.py` — QNN_REGIME
- **Bugs** : (C latent) **IndexError si RF mono-classe** : `classes == [0]` →
  `probas[1]` hors bornes — masqué par les try/except des moteurs (:225) ;
  (C fidélité backtest) `_MODEL_TTL` sur `time.time()` → modèle entraîné une
  seule fois puis figé pour toute la simulation (pas de fuite future, mais
  sous-entraînement massif — backtest non représentatif du live qui ré-entraîne
  toutes les 24 h) (:159, :168-171) ; (M) confirmations lues à `iloc[-2]`
  (vestige pré-étape 2, 1 barre de retard) (:261-293) ; (M) fail-open
  systématique : NaN → confirmé (`_ema_pullback_ok`, `_rsi_range_ok`,
  `_displacement_candle`) (:276-296) ; (M) `_daily_signals` sans nettoyage de
  clés (:70) ; (M) `_MODEL_CACHE` partagé inter-runs (:158) ; (M) pas de seuil
  de confiance (modèle à acc=0.40 → conf=50 → trade) (:396) ; (M) pas de filtre
  de session ; (M) docstring « Max 2 trades/day » vs `MAX_DAILY = 1` ;
  kill-switch DD 3 % annoncé non implémenté ; (M perf) `_wma` en
  `rolling.apply` O(n²) (:78).
- **Look-ahead** : aucun — `shift(-horizon)` (:153) = construction des labels
  d'entraînement, exclue des features (split chronologique 80/20, correct).
- **Robustesse** : 0 trade harness 1 an — insuffisant.
- **Recommandation** : ancrer le TTL modèle sur le temps simulé ; protéger le
  chemin mono-classe.
- **Filtre sentiment** : bonne — second classifieur en cascade du RF
  (seuil P(up) ≥ 0.52 très serré → le filtre a un vrai pouvoir discriminant) ;
  appliquer le veto **avant** l'incrément du cap journalier (:392). Seule
  stratégie avec `signal.symbol` renseigné (avec ICT_KILLZONE_JUDAS).

### 2.16 `rsi_strategy.py` — RSI (RSI_MEAN_REVERSION)
- **Bugs** : (M) RSI = 0 faux en marché plat (gain = loss = 0 → RS = 0 au lieu
  de RSI = 50) (:204) ; (M) fuseau du filtre de session non normalisé (UTC
  supposé vs UTC+1 FTMO) (:182-189) ; (M) doji compté comme bougie de
  retournement (+8 confiance) (:104-105, :288) ; (M) `_daily_signals` mural
  partagé (:47-63) ; (M) docstring « TP ATR×3.0 RR 2:1 » vs `TP_ATR = 3.5` ;
  RR < 2.3 possible sans blocage quand `min_sl` domine (:149, :306).
- **Look-ahead** : aucun (lectures iloc[-1]/[-2] sur df tronqué).
- **Robustesse** : 0 trade harness 1 an — insuffisant. **Équivalent D1
  (RSI2_MEAN_REVERSION) : PF 0.76, −48.7 %, DD 64 % — perdant** (moteur D1
  parallèle).
- **Recommandation** : RSI = 50 si gain = loss = 0 ; paramétrer le fuseau
  explicitement.
- **Filtre sentiment** : bonne — point d'insertion naturel après le gate H4
  (bloc dur :278-282).

### 2.17 `silver_bullet_strategy.py` — ICT_SILVER_BULLET
- **Bugs** : (M) fallback `datetime.now(timezone.utc)` si timestamp illisible
  (:313) ; (M) fenêtres 10-11/15-16/19-20 supposées UTC vs serveur UTC+1 (:60-64) ;
  (M) docstring « 3 signals/day, 1 per window » vs `MAX_DAILY_TOTAL = 4`
  **global tous symboles** (:68, :244-246) ; (M) fallback silencieux M5 → M15 :
  logique « M5 sweep » sur du M15 sans avertissement (:301).
- **Look-ahead** : aucun (swing à 2 barres = confirmation, pas look-ahead ;
  `_next_dol` exclut même les 2 dernières H4).
- **Robustesse** : 0 trade harness 1 an — insuffisant.
- **Recommandation** : HOLD explicite au lieu du fallback horaire ; aligner
  docstring et cap (globale vs par fenêtre).
- **Filtre sentiment** : bonne — la pénalité counter-bias H4 existante
  (:363-367) est le point d'insertion naturel.

### 2.18 `smc_ict_strategy.py` + `smc_ict_liquidity_strategy.py` (racine) — SMC_ICT*
- **Structure** : pattern **adaptateur** — le wrapper `implementations/`
  (157 l.) délègue tout au module racine (448 l.) qui importe
  `backend/FTMO_SMC_ICT_BEST.py`. 4 noms enregistrés : SMC_ICT_LIQUIDITY,
  SMC_ICT, SMC_ICT_BOOST, SMC_ICT_BEST.
- **Bugs** : (C déploiement) **`FTMO_SMC_ICT_BEST.py` non tracké par git** →
  sur clone frais, les 4 stratégies tombent en HOLD silencieux
  (`smc_ict_strategy.py:122-128`) — **✅ CORRIGÉ (commit a65d1b0,
  2026-08-09)** : fichier ajouté au dépôt (aucun secret détecté) ;
  (C divergence d'appel) **le live bypass la
  factory** : `mitnick-server.py:22` et `server.py:71` appellent le singleton
  directement → jamais le fallback SL/TP du wrapper (:74-109) —
  **➖ NON REPRODUIT dans le système actif (2026-08-09)** : le conteneur
  n'exécute que `server.py`, dont la ligne incriminée est un simple
  pré-chargement via la factory ; le bypass ne concerne que
  `mitnick-server.py`, script dormant — aucun correctif code ;
  (M) **`min_confidence` mort** : défini et surchargé (35/50) mais jamais
  comparé → les 3 variantes BOOST/BEST sont fonctionnellement identiques
  (:28, :148, :157) ; (M) wrapper : `entry_price` = `df.iloc[index]['close']`
  avec index = len−2 → **entrée d'une bougie en retard** vs les autres
  stratégies (:69) ; (M) fallback SL/TP en % fixe (1 % du prix — aberrant sur
  indices/or) (:101-109) ; (M) `entry_price` renseigné même sur HOLD (:114) ;
  (M) module racine : division par `pip_size` possible si config à 0 (:436) ;
  `replace('.cash','')` sensible à la casse (:107, :229, :430) ; singleton
  instancié à l'import + `sys.path.insert` (effets de bord) (:33-34, :448).
- **Look-ahead** : aucun (slices explicites :92-103 du module racine).
- **Robustesse** : **la seule famille qui trade au harness 1 an** : 18 trades,
  WR 33 %, Sharpe 0.41-0.47, PF 1.05-1.06 → marginalement profitable,
  statistiquement fragile (peu de trades).
- **Recommandation** : appliquer réellement `min_confidence` (ou supprimer les
  variantes leurres) ; unifier le point d'entrée live via la factory ;
  versionner `FTMO_SMC_ICT_BEST.py`.
- **Filtre sentiment** : bonne — précédent utile : le filtre inter-actifs
  XAGUSD↔XAUUSD via `htf_analysis` (:161-174) est le canal à suivre ;
  **appliquer le filtre dans le module racine** (pas le wrapper) pour être
  effectif en live.

### 2.19 `stat_arb_strategy.py` — STATISTICAL_ARBITRAGE
- **Bugs** : (C conception) **ce n'est pas un arbitrage** : pas de hedge ratio
  β/OLS, pas de test de cointégration, un seul leg tradé (le « counterpart »
  n'est que logué) → mean-reversion directionnelle sur rendements relatifs,
  doc « market-neutral » trompeuse pour le risk management (:69, :197-218) ;
  (M) paramètre `window` inutilisé (:55) ; (M) mélange TF : entrée M15, ATR
  possiblement H1 → SL 3-4× plus large (:137-141, :194-195) ; (M) pas de
  contrôle de fraîcheur des legs (dropna silencieux → z-score sur données
  périmées) (:61) ; (M) collision de clés casse (`US100.cash` vs `US100.CASH`
  compté double) (:153).
- **Look-ahead** : aucun (NaN → 0.0 → HOLD, sûr mais masquant).
- **Robustesse** : 0 trade harness 1 an ; **kill-switch en dur dans
  `paper_monitor.py:526-528`** (`_DISABLED_STRATEGIES`) — insuffisant.
- **Recommandation** : soit renommer honnêtement (relative-strength MR),
  soit en faire un vrai pairs-trading (β OLS + signal pair) ; ATR sur le TF
  d'entrée.
- **Filtre sentiment** : cas le plus délicat — signal = *fade* de
  surperformance → logique **inverse** du momentum ; tester le sentiment du
  **facteur commun** (devise de cotation) séparément des legs, sinon vetos
  injustifiés sur du relative-value légitime.

### 2.20 `tjr_strategy.py` — TJR
- **Bugs** : (M) **off-by-one H4** : `_detect_h4_sweep` exclut `iloc[-1]` en la
  croyant en formation — or le contrat moteur la donne clôturée → sweep détecté
  avec 1 bougie H4 (4 h) de retard (:484, :488) ; (M) fallback ATR pouvant
  retourner 0 (marché gelé) — rattrapé par le clamp `min_sl` (:98, :415-417).
- **Look-ahead** : aucun (swings centrés bornés au passé).
- **Robustesse** : 0 trade harness 1 an — insuffisant.
- **Recommandation** : corriger l'off-by-one H4 (utiliser `iloc[-1]` comme
  référence).
- **Filtre sentiment** : bonne — insertion propre entre Step 2 et Step 5
  (direction fixée dès Step 1, `metadata.direction` exposé).

### 2.21 `trading_sasha_strategy.py` (implementations/, v3) — TRADING_SASHA
- **Bugs** : (M) fallback `datetime.now(timezone.utc).hour` pour le filtre de
  session (:865) ; (M) off-by-one M5 (confirmation Gate 3 lag d'1 bougie)
  (:633) ; (M) commentaire Gate 2 « discount < 50 % » vs code 55 %/45 %
  (:413-414, :470-471) ; (M) lookup `SYMBOL_CONFIGS` sensible à la casse
  (« US30.cash » vs « US30.CASH » → fallback silencieux sur DEFAULT_CONFIG)
  (:837).
- **Look-ahead** : aucun (`_safe_filter_by_time` correct, sweeps excluent la
  barre courante).
- **Robustesse** : **meilleure stratégie du harness 1 an** : 19 trades,
  WR 36.8 %, Sharpe **1.77**, PF **1.31**, +1.87 % → la plus prometteuse,
  échantillon encore faible.
- **Recommandation** : normaliser le symbole (`upper()` + alias) dans
  `__init__`.
- **Filtre sentiment** : excellente — insertion entre Gate 1 et Gate 2 (:905),
  metadata riche (`h4_direction`, `h4_pd_pct`, `last_bos_direction`).

### 2.22 `strategies/trading_sasha_strategy.py` (racine du package, 168 l.) — DOUBLON

**✅ CORRIGÉ (commit 11f6408, 2026-08-09)** : fichier supprimé.

- **Verdict : fichier MORT.** Auto-généré par
  `optimization/optimize_all_symbols.py:282-285` ; jamais importé (grep
  exhaustif) ; la classe n'hérite pas de `BaseStrategy` et n'a pas
  `analyze()` ; **son schéma de config est incompatible avec la v3** → le
  pipeline d'optimisation écrit ses résultats dans un fichier que personne ne
  lit (optimiseur orphelin). Deux classes `TradingSashaStrategy` dans le même
  package = piège d'import.
- **Recommandation** : supprimer le doublon ou déplacer la sortie de
  `_gen_strategy` hors du package ; réconcilier le schéma si l'optimiseur est
  réutilisé.

### 2.23 `trend_rsi_pullback_strategy.py` — TREND_RSI_PULLBACK
- **Bugs** : (C backtest/validation) **`_daily_signals` module-level clé par
  `date.today()` réel** → en backtest toutes les barres partagent la même clé →
  cap de 3 signaux appliqué à TOUT le run (au lieu de 3/jour simulé) → stats
  IS/WF structurellement fausses ; état global partagé entre runs (:67-85,
  :314) — **✅ CORRIGÉ (commit 2c1d3c0, 2026-08-09)** : `_daily_count/
  _daily_increment` reçoivent `day` dérivé de `df.index[-1]` + tests
  `TestDailyCapsP2` ; (M) RR < 2.0 possible sans gate quand `min_sl` domine (:297-308) ;
  (M) session 07:00-20:00 UTC brut vs convention UTC+1 (:33, :166) ; (M perf)
  RSI fallback recalculé O(n) par barre → O(n²) en validation (:183-188).
- **Look-ahead** : aucun.
- **Robustesse** : 0 trade harness 1 an — insuffisant (et faussé par le cap).
- **Recommandation** : clé de cap dérivée du timestamp de la barre (corrige
  backtest ET live).
- **Filtre sentiment** : bonne (insertion avant le gate confidence :287).

### 2.24 `triple_rsi_strategy.py` — TRIPLE_RSI_MEAN_REVERSION
- **Bugs** : (C cohérence) **le TP émis (fixe 2R) ne correspond pas à la
  logique documentée** (sortie RSI4 > 60 + time-stop 10 bougies — celle du
  « ~91 % win rate » revendiqué) : la stratégie dépend entièrement du moteur
  pour appliquer ces sorties → profil backtest/live radicalement différent du
  design (:149, :181-183) ; (M) `SUPPORTED_SYMBOLS` déclaré jamais appliqué
  (:63-67) ; (M) NaN → HOLD silencieux non explicite (:109-113).
- **Look-ahead** : aucun. Travaille sur D1/H4, ignore le M15 (documenté).
- **Robustesse** : 0 trade harness 1 an — insuffisant. Non validée.
- **Recommandation** : trancher l'écart TP — implémenter la sortie RSI/time-stop
  dans le moteur, ou aligner le TP émis sur la logique réellement exécutée.
- **Filtre sentiment** : **attention — achète la panique extrême (RSI2 < 10)** :
  un filtre standard véto exactement les setups visés → exemption explicite ou
  sentiment contrariant requis.

### 2.25 `volatility_regime_filter.py` — (filtre utilitaire, pas une stratégie)
- **Constats** : pas de `@register`, pas de classe BaseStrategy — rôle
  cohérent. Consommateurs : `risk_manager.py` (sizing), `paper_monitor.py`
  (volume), `gamma_scalping_strategy.py` (gate).
- **Look-ahead interne : propre** (rolling causal).
- **Bug d'intégration** : (C parité) **le paper trading passe la bougie H4 en
  formation** (`paper_monitor.py:377-380` — `copy_rates_from_pos` brut) → ATR
  intra-bar → fausse classification LOW_VOL possible → surdimensionnement
  ×1.25 en paper, divergent du live (live tronque via `_closed_bars_only`).
- (M) la moyenne de référence inclut l'ATR courant (~1 % d'atténuation).
- **Recommandation** : appliquer l'équivalent de `_closed_bars_only` dans
  `paper_monitor._build_strategy_runtime_kwargs`.

### 2.26 `volume_profile_strategy.py` — VolumeProfile_FTMO
- **Bugs** : (M) cap journalier sur `date.today()` réel — ne fonctionne en
  backtest QUE grâce au reset externe des moteurs (:68-79) ; (M) session
  08:00-21:00 UTC vs serveur UTC+1 (:265) ; (M) `_daily_increment` compte les
  signaux émis, pas les trades exécutés (:401) ; (C parité, même racine que
  2.25) en paper le df principal inclut la bougie en formation
  (`paper_monitor.py:586-592`, index = len−1) → divergence paper/live.
- **Look-ahead** : aucun (histogramme VP vectorisé sur barres passées).
- **Robustesse** : 0 trade harness 1 an ; **validation 4-tests : 1/8 approuvé
  (GBPJPY uniquement)** — les autres symboles échouent sur p-value WF
  (0.17-0.29) ou IS (XAGUSD 0.057, 82 trades insuffisants).
- **Recommandation** : cap sur date simulée ; tronquer la bougie en formation
  côté paper.
- **Filtre sentiment** : bonne — Step 4 (bloc dur H4) est le précédent à suivre.

### 2.27 `vwap_reversal_strategy.py` — VWAP_INSTITUTIONAL_REVERSAL
- **Bugs** : (M) cap journalier **global tous symboles** (`MAX_DAILY = 3` pour
  tout le compte — docstring ambiguë, à confirmer comme intentionnel) (:203-205) ;
  (M) fallback sans bougie de rejet : entrée possible sur simple toucher de
  bande + alignement H4 si `df_m5` absent (confiance max 61 ≥ 60) (:227,
  :357-360) ; (M) `SUPPORTED_SYMBOLS` défini jamais appliqué (:226) ; (M)
  session UTC vs UTC+1 (:266) ; même divergence paper (bougie en formation).
- **Look-ahead** : aucun (VWAP par cumsum causal sur le jour en cours tronqué).
- **Robustesse** : 0 trade harness 1 an — insuffisant.
- **Recommandation** : clarifier la portée du cap (global vs par symbole) ;
  appliquer `SUPPORTED_SYMBOLS` ou le supprimer.
- **Filtre sentiment** : bonne ; **stratégie de renversement** → même
  précaution que LIQUIDITY_SWEEP/TRIPLE_RSI (risque de veto contre-setup).

---

## 3. Cohérence d'enregistrement (factory)

- **28 noms enregistrés**, 0 doublon d'enregistrement, 0 orpheline involontaire
  (seule `volatility_regime_filter` non enregistrée — intentionnel).
- **Casse mixte** : `MovingAverage` et `VolumeProfile_FTMO` sont les seuls noms
  non UPPER_SNAKE → source des alias correctifs éparpillés (26 alias dans
  `strategy_factory.py:24-55`).
- **Alias douteux** : `BOLLINGER_REVERSION_EDGE → SMC_ICT_BEST` (proxy, pas la
  même logique — le vrai BOLLINGER_REVERSION vit dans le moteur D1 parallèle) ;
  `MACD → TREND_RSI_PULLBACK` (arbitraire).
- **Listes en dur divergentes** :
  - `validation_engine.py:21-43` : 19/28 stratégies validées — **9 jamais
    validées** : CHOON_SCALP, JUAN_SWING_FIB, PEPIJN_PYRAMID,
    PAUL_COT_FUNDAMENTAL, BB_SQUEEZE_SCALPING, STATISTICAL_ARBITRAGE,
    TRIPLE_RSI_MEAN_REVERSION, SMC_ICT, SMC_ICT_BOOST.
  - `paper_monitor.py:526-528` : kill-switch en dur `_DISABLED_STRATEGIES =
    {STATISTICAL_ARBITRAGE}`.
  - `d1_signal_engine.py` / `backtest_d1_edges.py` : système D1 **parallèle**
    (RSI2_MR, EMA_TREND_PULLBACK, BOLLINGER_REVERSION) bypassant la factory.
  - `strategy_factory.py` interne : `get_strategy_timeframes` duplique
    `_RUNTIME_SPECS` avec divergences (ORB : M5 dupliqué, M15 absent ; SILVER_BULLET
    : D1 en trop) ; clé morte `BB_SQUEEZE` dans `_STRATEGY_INDICATOR_MAP` ;
    `_RUNTIME_BAR_COUNTS` dupliqué dans `live_trading_engine.py:1212-1218`.
  - `strategies_prompt_config.py` : clé `VOLUME_PROFILE_FTMO` (majuscules) vs
    nom canonique mixte — fonctionne via fallback `.upper()`, fragile.

---

## 4. Constats transversaux (par ordre d'impact)

1. **(C) Paper trading non aligné** : bougie en formation incluse dans le df
   principal et les kwargs MTF (`paper_monitor.py`) — divergence
   paper vs live/backtest pour TOUTES les stratégies. Correctif unique côté
   `paper_monitor` (équivalent de `_closed_bars_only`).
   **✅ CORRIGÉ (commit 077ca55, 2026-08-09)** : `df.iloc[:-1]` au retour de
   `_get_candles` (point unique, après `_build_df` — rolling causal) + tests
   `TestFormingBarP6`.
2. **(C) `_pip_size` de MACRO_NEWS_SNIPER** : `"US" in "EURUSD"` → SL/TP
   absurdes sur 4 symboles majeurs.
   **✅ CORRIGÉ (commit 8f8170e, 2026-08-09)** — voir §2.9.
3. **(C) Géométrie SL/TP inversable en backtest** : PAUL_COT et PEPIJN_PYRAMID
   émettent des signaux avec SL du mauvais côté ; `validate_signal()` n'est pas
   appelé en backtest → trades simulés invalides. EMA_PULLBACK et
   KILLZONE_ORDER_BLOCK ont des cas limites proches.
   **✅ CORRIGÉ (commit 3cf2c90, 2026-08-09)** : garde partagée
   `BaseStrategy.is_geometry_valid` + appels dans les 2 stratégies et dans
   `strategy_validation/validator.py` (le trou résiduel était le validateur,
   pas `engine.py` qui avait déjà `_is_signal_geometry_valid`). Les cas
   limites EMA_PULLBACK / KILLZONE_ORDER_BLOCK restent ouverts (hors périmètre).
4. **(C) Caps journaliers sur horloge murale** (`date.today()`) : ASIAN_RANGE,
   CHOON, MA, ORB, KILLZONE_OB, LIQUIDITY_SWEEP, RSI, SILVER_BULLET,
   TREND_RSI_PULLBACK, QNN, VP, VWAP — fonctionnent en backtest uniquement
   grâce au reset externe (`StrategyFactory.reset_strategy_daily_state`) ;
   en live, reset à minuit heure machine ≠ minuit serveur FTMO.
   **🔶 PARTIELLEMENT CORRIGÉ (commit 2c1d3c0, 2026-08-09)** : CHOON (cap mort
   réparé + clé = date des données) et TREND_RSI_PULLBACK (clé = date des
   données). Les 10 autres stratégies restent sur horloge murale avec reset
   externe — évolution séparée.
5. **(C) Live bypass de la factory pour SMC_ICT** (`mitnick-server.py`,
   `server.py`) → tout filtre appliqué via la factory (ex. sentiment) ne sera
   PAS effectif sur ce chemin sans unification.
   **➖ NON REPRODUIT dans le système actif (2026-08-09)** : le conteneur
   n'exécute que `server.py` (pré-chargement via factory, aucun appel direct
   au singleton dans le chemin live) ; le bypass est confiné à
   `mitnick-server.py`, dormant. Le filtre sentiment est donc bien effectif
   sur tous les chemins live actifs.
6. **(M) Fallbacks temporels silencieux** (`datetime.now()` ou heure supposée)
   dans 8 stratégies — la classe de bug B8 n'a été corrigée qu'en un point.
7. **(M) `signal.symbol` renseigné par 2 stratégies seulement** (ICT_KILLZONE_JUDAS,
   QNN_REGIME) — le filtre sentiment devra lire le symbole depuis le contexte
   d'appel.
8. **(M) Fuseaux horaires** : mélange UTC brut / UTC+1 FTMO dans les fenêtres
   de session de 10+ stratégies — une source de vérité unique s'impose.
9. **(M) 9 stratégies jamais validées** + harness 1 an où 23/28 stratégies
   produisent 0 trade → la couverture de validation est le maillon faible.
10. **(M) Aucune stratégie ne valide elle-même la géométrie SL/TP** — seule la
    base le fait, et seulement en live.

---

## 5. Implications pour la Tâche 1 (filtre sentiment)

- **Point d'insertion unique recommandé** : `live_trading_engine._process_signal`
  (après les gates existants, avant `trade_executor.execute_signal`) + équivalent
  paper — PAS dans chaque stratégie.
- **Chemin non couvert sans unification** : SMC_ICT via `mitnick-server.py` /
  `server.py` (bypass factory) — le filtre devra aussi s'y appliquer ou le
  chemin doit être unifié.
- **Stratégies à traiter différemment** :
  - MACRO_NEWS_SNIPER : whitelist (trade les news).
  - LIQUIDITY_SWEEP, VWAP_REVERSAL, TRIPLE_RSI : renversement/contrarian →
    risque de veto systématique des setups visés ; config par stratégie requise.
  - STATISTICAL_ARBITRAGE : sentiment du facteur commun (devise de cotation)
    séparé des legs.
  - MOMENTUM_CROSS_ASSET : veto au niveau panier (risk-off), pas par jambe.
  - CHOON_SCALP / BB_SQUEEZE : signaux répétés → déduplication/cooldown avant
    d'appeler le filtre (sinon rafale d'appels API).
- **Lecture du symbole** : depuis le contexte d'appel (pas `signal.symbol`,
  absent dans 24/26 cas).

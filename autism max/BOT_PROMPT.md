# PROMPT COMPLET — BOT DE TRADING AUTOMATISÉ MT5

Tu travailles sur un **bot de trading automatisé Forex/CFD** connecté à MetaTrader 5 (MT5). Voici l'architecture complète, le fonctionnement de chaque module, et les règles métier importantes.

---

## ARCHITECTURE GLOBALE

```
Frontend (React)  ←→  Backend (FastAPI Python)  ←→  MT5 Bridge Service  ←→  MetaTrader 5
     port 3000              port 8000                    port 5000              (Windows)
                                  ↓
                            MongoDB
                         (base de données)
```

- **Frontend** : React + TypeScript + Tailwind CSS
- **Backend** : Python FastAPI (asynchrone)
- **Bridge MT5** : Service Python séparé tournant sur Windows (hors Docker) qui pilote MT5
- **Base de données** : MongoDB
- **Déploiement** : Docker + docker-compose (MongoDB + Backend + Frontend)
- **Notifications** : Telegram (bot + canal privé)

---

## CONNEXION MT5

Le bot supporte 3 modes de connexion, dans cet ordre de priorité :

1. **Direct MT5** → connexion directe via la lib Python MetaTrader5
2. **Bridge MT5** (via `mt5_bridge_service.py` sur port 5000) → si MT5 est sur Windows et le backend dans Docker
3. **Mock** (`backend/mt5_mock.py`) → mode simulation sans MT5

Le fichier `mt5_bridge_service.py` est un service FastAPI Windows qui :
- Lance automatiquement MT5 (`terminal64.exe`) si non démarré
- Se connecte automatiquement avec les credentials (`secrets.env`)
- Expose les endpoints : `order_send`, `copy_rates_from_pos`, `get_positions`, `account_info`, `symbol_info`, etc.
- Le client bridge (`backend/mt5/bridge_client.py`) est un wrapper HTTP async qui imite l'interface MT5

**Credentials MT5 :** Login `<YOUR_MT5_LOGIN>`, Server `FTMO-Demo`

---

## STRATÉGIES DE TRADING

**Localisation :** `backend/strategies/implementations/`

Toutes les stratégies héritent de `BaseStrategy` et exposent :
- `analyze(data)` → retourne un `StrategySignal` (BUY/SELL/HOLD, confidence, entry, SL, TP, reasons)
- `calculate_position_size(balance, risk_pct, sl_distance)` → calcul de lots

**Liste des stratégies :**

| Stratégie | Type | Description |
|---|---|---|
| **TRADING_SASHA** | SMC/ICT | Pipeline 3 gates : H4 (direction) → M15 (confluence) → M5 (entrée ICT OTE) |
| **TJR_STRATEGY** | Price Action | Suivi de tendance multi-timeframes |
| **SMC_ICT_BEST** | Smart Money | Zones de liquidité SMC, conservateur |
| **SMC_ICT_LIQUIDITY** | Smart Money | Premium/discount zones |
| **ICT_KILLZONE_JUDAS** | ICT | Reversals en killzone (London/NY) |
| **ASIAN_RANGE** | Range | Breakout de la session asiatique |
| **EMA_PULLBACK** | Trend | Pullback sur EMA en tendance |
| **SILVER_BULLET** | ICT | Pattern institutionnel de reversal |
| **LIQUIDITY_SWEEP** | Reversal | Sweep de liquidité puis reversal |
| **VWAP_REVERSAL** | Institutionnel | Reversal sur VWAP |
| **ORB_LONDON_OPEN** | London Open | Opening Range Breakout London |
| **MACRO_NEWS_SNIPER** | News | Entrées basées sur le calendrier économique |
| **MOMENTUM_CROSS_ASSET** | Cross-Asset | Momentum multi-symboles corrélés |
| **QNN_REGIME** | Quantitatif | Réseau neuronal quantique de détection de régime |
| **RSI_STRATEGY** | Mean Reversion | RSI surachat/survente |
| **MOVING_AVERAGE** | Tendance | Croisement de moyennes mobiles |
| **VOLUME_PROFILE** | Order Flow | Volume profile + règles FTMO |

**Symboles supportés :** EURUSD, GBPUSD, AUDUSD, USDJPY, GBPJPY, EURJPY, NZDUSD, XAUUSD (or), XAGUSD (argent), US30.cash, US100.cash, BTCUSD

---

## FLUX COMPLET : GÉNÉRATION ET EXÉCUTION D'UN SIGNAL

```
1. Toutes les 60 secondes, pour chaque combinaison stratégie × symbole :
   ├─ Fetch données OHLCV (H4, M15, M5) via MT5/Bridge
   ├─ Calcul des indicateurs (ATR, RSI, MA, zones SMC, etc.)
   ├─ Appel strategy.analyze() → StrategySignal
   └─ Signal stocké dans signal_logs (MongoDB) avec déduplication

2. Validation du signal :
   ├─ Confidence > seuil minimum
   ├─ Prix cohérents
   ├─ Pas d'actualité économique forte dans ±15 min
   └─ Limites de fréquence respectées (3/heure, 8/jour)

3. Risk Management :
   ├─ Récupération balance/equity MT5
   ├─ Calcul du risque adaptatif (1.0% normal, 0.5% drawdown)
   ├─ Détection du régime de volatilité (ATR H4)
   │   ├─ HIGH_VOL (ATR > 1.5× moy) → taille × 0.5
   │   ├─ LOW_VOL (ATR < 0.7× moy) → taille × 1.25
   │   └─ NORMAL → aucun ajustement
   ├─ Calcul des lots (voir formule ci-dessous)
   └─ Vérification plafonds de sécurité

4. Exécution de l'ordre :
   ├─ Via MT5 direct, ou Bridge (localhost:5000), ou Mock
   ├─ Réception ticket + deal ID
   └─ Sauvegarde dans executed_trades (MongoDB)

5. Monitoring des positions :
   ├─ Toutes les 15 secondes : vérification SL/TP
   ├─ À la fermeture :
   │   ├─ Notification Telegram détaillée
   │   ├─ Sauvegarde JSON dans executed-trade/{symbol}_{ticket}.json
   │   ├─ Analyse AI post-trade (ai_analysis_scheduler)
   │   └─ Résumé AI envoyé via Telegram (5s après)
```

---

## CALCUL DES LOTS (RISK MANAGEMENT)

**Formule :**
```
Risque disponible = Balance × Pourcentage_risque
  (1.0% normal, 0.5% si drawdown)

Distance SL = |Prix_entrée - Stop_Loss| (en pips)

Valeur pip par lot (selon symbole) :
  EURUSD, GBPUSD, AUDUSD, NZDUSD : 10.0 $/pip/lot  (pip = 0.0001)
  USDJPY, GBPJPY, EURJPY : 1000 / taux_USDJPY      (pip = 0.01)
  XAUUSD : 1.0 $/pip/lot                             (pip = 0.01, 100 oz)
  XAGUSD : 5.0 $/pip/lot                             (pip = 0.001, 5000 oz)
  US30.cash, US100.cash : 1.0 $/pip/lot              (pip = 1.0)
  BTCUSD : 1.0 $/pip/lot                             (pip = 0.01)

Lots = Risque_disponible / (Distance_SL × Valeur_pip_par_lot)
Lots_ajustés = Lots × Multiplicateur_volatilité
```

**Règles FTMO / Plafonds de sécurité :**
- Max 2 positions simultanées
- Max 3 trades/heure, 8 trades/jour
- Max 1% risque par trade (hard cap)
- SL minimum : 15 pips (forex), 50 pips (or), 200 pips (BTC)
- Plafond lots : 2.0 (forex), 0.50 (or), 0.20 (argent), 0.10 (crypto), 10.0 global
- Filter news économiques haute importance ±15 min

---

## PAPER TRADING

**Localisation :** `backend/paper_trading/`

Le paper trading **simule** les trades avec de vrais prix MT5 mais sans ordres réels.

**Composants :**
- `PaperTradingEngine` (`paper_engine.py`) : moteur principal, création/fermeture de positions virtuelles
- `PaperPositionMonitor` (`paper_monitor.py`) : monitoring toutes les 15s (SL/TP), génération de signaux toutes les 60s

**Collections MongoDB :**
- `paper_accounts` → comptes virtuels (balance, equity, etc.)
- `paper_positions` → positions ouvertes paper
- `paper_trades` → historique des trades fermés paper
- `paper_signal_logs` → signaux générés en paper

**Fonctionnement :**
- Chaque compte paper a une balance initiale configurable
- Les positions sont suivies avec prix bid/ask réels MT5
- Commission simulée : 7$/lot aller-retour
- Tickets avec offset 900,000+ (évite collision avec MT5 réel)
- Specs symboles identiques au live (pip_size, pip_value)
- Notification Telegram + analyse AI identique au live à la fermeture

**Problème connu (à corriger) :** Le calcul de lots utilise la mauvaise formule pour plusieurs stratégies → les lots sont incorrects.

---

## LIVE TRADING

**Localisation :** `backend/trading/`

**Composants :**
- `LiveTradingEngine` (`live_trading_engine.py`, 69KB) : orchestration complète
- `TradeExecutor` (`trade_executor.py`) : exécution des ordres
- `RiskManager` (`risk_manager.py`, 22KB) : calcul de lots, règles FTMO

**Features :**
- Multi-stratégies par symbole
- Filtre calendrier économique (news haute importance)
- Détection automatique des trades fermés
- Suivi positions en mémoire (`_tracked_positions`)
- Notifications Telegram entrée/sortie

**Collections MongoDB :**
- `signal_logs` → tous les signaux générés (exécutés + non exécutés)
- `executed_trades` → trades réellement exécutés

---

## REPLAY TV

**Localisation :** `frontend/src/pages/ReplayTV.jsx`

**But :** Interface visuelle pour analyser les signaux générés sur graphique TradingView.

**Colonnes / Catégories :**
- **Executed** → signaux qui ont mené à un trade réel
- **Almost Executed** → signaux validés mais bloqués (news, fréquence, etc.)  *(bugué : ne s'affiche jamais)*
- **Not Executed** → signaux rejetés avec raison d'échec

**Features :**
- Filtres : statut, symbole, stratégie, type signal (BUY/SELL), plage horaire
- Modal avec graphique TradingView intégré (dark theme, advanced widget)
- Raison du signal et raison de non-exécution
- Stats : total exécutés, non exécutés, tous signaux

**Endpoint backend :** `GET /api/live/signal-logs` (avec filtres status, symbol, strategy, timeframe)

**Problème connu (à corriger) :** La colonne "Almost Executed" ne s'affiche jamais + quand un trade est en TP/SL il disparait de "Executed".

---

## SIGNAL LOGS (base de données)

**Collection MongoDB :** `signal_logs`

**Structure d'un signal :**
```json
{
  "timestamp": "2026-03-02T14:30:00+00:00",
  "symbol": "EURUSD",
  "signal": "BUY",
  "strategy_name": "TRADING_SASHA",
  "confidence": 85.5,
  "entry_price": 1.0950,
  "stop_loss": 1.0930,
  "take_profit": 1.0990,
  "signal_executed": true,
  "reason": "H4 bullish, M15 confluence, M5 ICT OTE",
  "error_message": null,
  "h4_direction": "BULLISH",
  "score_bullish": 75,
  "score_bearish": 25,
  "m15_confluence": 3,
  "m15_opposing": 1
}
```

**Déduplication :** par (timestamp arrondi à la minute, symbol, signal, strategy_name, timeframe)

---

## API ENDPOINTS PRINCIPAUX

**Base :** `http://localhost:8000/api`

| Route | Description |
|---|---|
| `GET /health` | Santé du serveur |
| `GET /live/status` | Statut du live trading |
| `POST /live/start` | Démarrer le live trading |
| `POST /live/stop` | Arrêter le live trading |
| `GET /live/positions` | Positions ouvertes |
| `GET /live/signal-logs` | Signaux (avec filtres status, symbol, strategy, timeframe) |
| `GET /live/trades` | Historique des trades |
| `GET /live/performance` | Stats 7 jours |
| `GET /paper/accounts` | Liste des comptes paper |
| `POST /paper/accounts` | Créer un compte paper |
| `GET /paper/accounts/{id}/positions` | Positions paper |
| `GET /paper/accounts/{id}/history` | Historique paper |
| `POST /paper/accounts/{id}/start` | Démarrer paper trading |
| `POST /paper/accounts/{id}/stop` | Arrêter paper trading |
| `POST /backtest/run` | Lancer un backtest (async) |
| `GET /backtest/result/{id}` | Résultat backtest |
| `POST /settings/mt5/connect` | Connecter MT5 |
| `GET /settings/mt5/status` | Statut connexion MT5 |

---

## FRONTEND — PAGES

| Page | Fichier | Description |
|---|---|---|
| Dashboard | `Dashboard.jsx` | Vue d'ensemble métriques |
| Live Trading | `LiveTrading.jsx` | Start/stop, stratégies actives, positions, Signal Logs |
| Paper Trading | `PaperTrading.jsx` | Comptes virtuels, positions, historique |
| Replay TV | `ReplayTV.jsx` | Analyse signaux avec TradingView |
| Backtesting | `Backtesting.jsx` | Lancer/voir backtests |
| Settings | `Settings.jsx` | Credentials MT5, risque |
| News | `News.jsx` | Calendrier économique |
| Strategies | `Strategies.jsx` | Liste des stratégies disponibles |

---

## BASE DE DONNÉES MONGODB

| Collection | Contenu |
|---|---|
| `signal_logs` | Tous les signaux générés (live) |
| `executed_trades` | Trades live exécutés |
| `paper_accounts` | Comptes virtuels paper |
| `paper_positions` | Positions ouvertes paper |
| `paper_trades` | Historique trades paper fermés |
| `paper_signal_logs` | Signaux paper |

**Repository principal :** `backend/database/repositories/`
- `signal_repository.py` → save_signal(), get_recent_signals(), get_signal_statistics()
- `trade_repository.py` → historique trades, statistiques
- `settings_repository.py` → préférences utilisateur

---

## NOTIFICATIONS TELEGRAM

- Envoi : entrées de trades, sorties (SL/TP), résumé AI post-trade
- Fichier : `backend/telegram_bot.py` / `backend/mitnick-telegram_notifier.py`
- Les notifications contiennent : symbole, direction, prix entrée, SL, TP, P&L final, analyse AI

---

## CONCEPTS TECHNIQUES IMPORTANTS

**Smart Money Concepts (SMC) :**
- Order blocks (zones institutionnelles de support/résistance)
- Fair Value Gaps (FVG) pour le biais directionnel
- Premium/discount zones pour les niveaux d'entrée
- Liquidity sweeps (manipulation avant reversal)

**ICT (Inner Circle Trader) :**
- Killzone sessions (London 7h-10h UTC, NY 13h-16h UTC)
- Optimal Trade Entry (OTE) — zone de Fibonacci 62%-79%
- Market Structure Shift (MSS)
- Order blocks mitigés

**Multi-Timeframe Analysis :**
- H4 : biais directionnel et tendance macro
- M15 : confluence et identification du setup
- M5 : confirmation d'entrée (MSS, OTE, momentum)

**Prévention du Lookahead Bias :**
- Uniquement les bougies fermées sont utilisées
- Pas de données futures dans les calculs

---

## BUGS CONNUS / TÂCHES EN COURS

1. **Paper Trading** : calcul de lots incorrect pour toutes les stratégies → formule à corriger
2. **Stratégies** : la plupart des stratégies (sauf ORB_LONDON_OPEN) ont un code qui ne correspond pas au comportement attendu → à corriger
3. **Replay TV** : colonne "Almost Executed" ne s'affiche jamais + trades TP/SL disparaissent de "Executed"
4. **Live Trading / Signal Logs** : les trades sont tous dans la même colonne, pas de classement possible + la page se rafraîchit inutilement
5. **Optimization** : rubrique à supprimer complètement

---

## FICHIERS CLÉS

| Fichier | Rôle |
|---|---|
| `backend/server.py` | Serveur FastAPI principal |
| `mt5_bridge_service.py` | Service bridge Windows pour MT5 |
| `backend/mt5/bridge_client.py` | Client HTTP async vers le bridge |
| `backend/mt5_mock.py` | Mode mock sans MT5 |
| `backend/trading/live_trading_engine.py` | Orchestrateur live trading |
| `backend/trading/risk_manager.py` | Risk management + calcul lots |
| `backend/paper_trading/paper_engine.py` | Moteur paper trading |
| `backend/paper_trading/paper_monitor.py` | Monitoring paper (SL/TP) |
| `backend/strategies/implementations/` | Toutes les stratégies |
| `backend/database/repositories/` | Couche données MongoDB |
| `frontend/src/pages/ReplayTV.jsx` | Interface Replay TV |
| `frontend/src/pages/LiveTrading.jsx` | Interface live trading |
| `docker-compose.yml` | Orchestration Docker |
| `STANDARD-LAUNCH.bat` | Lancement standard du bot |
| `STANDARD-STOP.bat` | Arrêt standard du bot |

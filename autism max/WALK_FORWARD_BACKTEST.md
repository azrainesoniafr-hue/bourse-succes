# Walk-Forward Backtest - Documentation

## 🎯 Vue d'ensemble

Le backtest **Walk-Forward** est un système de backtesting rigoureux qui simule EXACTEMENT le comportement du live trading.

### Caractéristiques principales

✅ **Analyse Multi-TimeFrame (MTF)**: H4 → M15 → M5 (identique au live)  
✅ **Pas de look-ahead bias**: Une bougie à la fois, sans regarder le futur  
✅ **Signal Logging complet**: TOUS les signaux (BUY/SELL/HOLD) sont loggés  
✅ **Debug intelligent**: Progression en temps réel avec métriques clés  
✅ **FTMO_SMC_ICT_BEST**: Utilise directement la stratégie de référence  

---

## 🚀 Utilisation

### Via CLI (Backend)

```bash
cd backend
python backtest_walk_forward.py --symbol EURUSD --start 2025-12-01 --end 2025-12-31 --capital 100000
```

**Arguments:**
- `--symbol`: Symbole à backtester (EURUSD, XAUUSD, US100, etc.)
- `--start`: Date de début (YYYY-MM-DD)
- `--end`: Date de fin (YYYY-MM-DD)
- `--capital`: Capital initial (défaut: 100000)

**Exemple de sortie:**

```
🎯 Backtest Walk-Forward initialisé
   Symbole: EURUSD
   Période: 2025-12-01 → 2025-12-31
   Capital: $100,000.00

📊 Chargement données MTF pour EURUSD...
   ✅ H4: 180 bougies
   ✅ M15: 2880 bougies
   ✅ M5: 8640 bougies

📈 Calcul des indicateurs techniques...
   ✅ Indicateurs calculés

📊 Période backtest: 2880 bougies M15
   Du: 2025-12-01 00:00:00
   Au: 2025-12-31 23:45:00

🔄 Walk-Forward Analysis en cours...
──────────────────────────────────────────────────────────────────────

[██████████████████████████████] 100% | 2025-12-31 23:45 | Trades: 15 | Capital: $115,100

══════════════════════════════════════════════════════════════════════
✅ BACKTEST TERMINÉ
══════════════════════════════════════════════════════════════════════

📊 RÉSULTATS BACKTEST
──────────────────────────────────────────────────────────────────────
Symbole:           EURUSD
Période:           2025-12-01 to 2025-12-31

💰 PERFORMANCE:
   Capital initial:    $100,000.00
   Capital final:      $115,100.00
   P&L total:          $15,100.00 (+15.10%)
   Max Drawdown:       -3.45%

📈 TRADES:
   Total trades:       15
   Gagnants:           7 (46.7%)
   Perdants:           8
   Avg Win:            $3,200.00
   Avg Loss:           -$950.00
   Profit Factor:      2.95

🔍 SIGNAUX:
   Total analysés:     2880
   BUY:                125
   SELL:               98
   HOLD:               2657
   Taux exécution:     0.52%
──────────────────────────────────────────────────────────────────────

💾 Résultats sauvegardés: backtest_results_EURUSD_2025-12-01_2025-12-31.json
```

### Via Interface Web (Frontend)

1. Aller sur **Backtesting** page
2. Sélectionner stratégie: **SMC_ICT_BEST**
3. Configurer:
   - Symbole (ex: EURUSD)
   - Période: 2025-12-01 → 2025-12-31
   - Capital initial
4. Cliquer sur **"Walk-Forward (MTF)"** (bouton orange)

---

## 📊 Analyse Multi-TimeFrame (MTF)

Le backtest Walk-Forward utilise exactement la même logique MTF que le live trading:

### H4 (Higher TimeFrame) - Tendance
- Détermine la tendance globale
- Filtre contre-tendance (pas de BUY en tendance baissière forte)
- Zones Premium/Discount
- Price Action (bougies haussières/baissières)

### M15 (Main TimeFrame) - Signal
- Timeframe principal pour les signaux
- Order Blocks (OB bullish/bearish)
- Break of Structure (BOS)
- Change of Character (CHoCH)
- Liquidity Sweeps

### M5 (Lower TimeFrame) - Confirmation
- Confirmation du timing d'entrée
- Momentum court terme
- Fine-tuning de l'exécution

---

## 🔍 Signal Logging

Tous les signaux sont loggés avec détails complets:

```json
{
  "timestamp": "2025-12-15 14:30:00",
  "strategy_name": "SMC_ICT_BEST",
  "symbol": "EURUSD",
  "timeframe": "M15",
  "signal": "BUY",
  "signal_executed": true,
  "current_price": 1.08450,
  "score_bullish": 18,
  "score_bearish": 7,
  "entry_reasons": [
    "OB Bullish @ 1.08420",
    "✅ BOS Bullish (Trend Continuation)",
    "⚡ CHoCH Bullish (Reversal Signal)",
    "Liquidity Sweep Low"
  ],
  "htf_analysis": {
    "trend": "BULLISH",
    "zone": "DISCOUNT",
    "price_position": 35.2,
    "price_action": "BULLISH_STRONG (+0.45%)"
  },
  "reason": "Position opened: BUY @ 1.08450"
}
```

---

## ⚙️ Configuration par Symbole

Le backtest utilise `FTMO_SMC_ICT_BEST.py` qui contient les configurations optimisées:

### EURUSD
- SL Type: LIQUIDITY
- RR Ratio: 1.8
- Entry Type: LIMIT_PULLBACK_0.5
- Min Score: 6 (BUY/SELL)

### XAUUSD (Gold)
- SL Type: ICT_OTE
- RR Ratio: 2.0
- Entry Type: LIMIT_PULLBACK
- Min Score: 6 (BUY/SELL)

### US100 (Nasdaq)
- SL Type: LIQUIDITY
- RR Ratio: 1.8
- Entry Type: LIMIT_PULLBACK
- Heures rentables: 4h, 7h, 10-12h, 14h, 16-18h, 20h
- Min Score: 6 (BUY/SELL)

### US500 (S&P 500)
- SL Type: LIQUIDITY
- RR Ratio: 1.8
- Entry Type: LIMIT_PULLBACK
- Heures rentables: 8-11h, 15-16h
- Min Score: 6 (BUY only, SELL désactivé)

---

## 🛡️ Protection contre Look-Ahead Bias

Le backtest Walk-Forward garantit qu'aucune information future n'est utilisée:

```python
# ⚠️ CRITIQUE: On utilise idx_m15 - 1
# Cela simule qu'on ne connaît PAS la bougie actuelle
analysis = analyze_signal(
    df_h4=df_h4,
    df_m15=df_m15,
    df_m5=df_m5,
    idx_m15=idx_m15 - 1,  # ← Bougie fermée précédente
    symbol=symbol
)
```

**Pourquoi -1 ?**
- `idx_m15` = position de la bougie actuelle
- `idx_m15 - 1` = dernière bougie **fermée**
- En live, on ne connaît pas la bougie actuelle (elle est en formation)

---

## 📈 Statistiques Calculées

Le backtest fournit des métriques complètes:

### Performance
- Capital initial/final
- P&L total ($)
- Return total (%)
- Max Drawdown (%)

### Trades
- Total trades
- Gagnants/Perdants
- Win Rate (%)
- Average Win/Loss ($)
- Profit Factor

### Signaux
- Total signaux analysés
- Distribution BUY/SELL/HOLD
- Taux d'exécution (%)
- Raisons de non-exécution

### Equity Curve
- Évolution du capital
- Drawdown en temps réel
- P&L par trade

---

## 🐛 Debug Intelligent

Le backtest affiche une barre de progression minimaliste:

```
[██████████░░░░░░░░░░░░░░░░░░░░] 35% | 2025-12-15 14:30 | Trades: 5 | Capital: $102,500
```

Informations affichées:
- **Barre de progression** visuelle
- **Pourcentage** (mise à jour tous les 5%)
- **Timestamp** actuel
- **Nombre de trades** exécutés
- **Capital** actuel

---

## 📁 Fichiers de Sortie

Les résultats sont sauvegardés en JSON:

**Nom:** `backtest_results_EURUSD_2025-12-01_2025-12-31.json`

**Contenu:**
```json
{
  "symbol": "EURUSD",
  "period": "2025-12-01 to 2025-12-31",
  "initial_capital": 100000,
  "final_capital": 115100,
  "total_pnl": 15100,
  "total_return_pct": 15.10,
  "total_trades": 15,
  "win_rate_pct": 46.7,
  "profit_factor": 2.95,
  "max_drawdown_pct": -3.45,
  "trades": [...],
  "signal_logs": [...],
  "equity_curve": [...]
}
```

---

## 🔬 Validation vs Live Trading

Le backtest Walk-Forward devrait produire des résultats **similaires** au live trading car:

1. ✅ Même code source (`FTMO_SMC_ICT_BEST.py`)
2. ✅ Même analyse MTF (H4→M15→M5)
3. ✅ Mêmes configurations par symbole
4. ✅ Même calcul SL/TP
5. ✅ Pas de look-ahead bias
6. ✅ Signal logging identique

**Attention:** Les résultats ne seront jamais 100% identiques car:
- Le live trading dépend du timing d'exécution exact
- Les spreads peuvent varier
- Les slippages existent en live
- Les ordres LIMIT peuvent ne pas être remplis

---

## 🎯 Période Recommandée

**Défaut:** 1 mois (décembre 2025)
- Assez long pour voir des patterns
- Assez court pour garder la cohérence des conditions de marché
- Équilibre entre quantité de trades et pertinence

**Maximum recommandé:** 3 mois
- Au-delà, les conditions de marché peuvent changer
- Plus difficile d'interpréter les résultats

---

## 🚨 Limitations

1. **Données historiques**: Qualité dépend de MT5 mock
2. **Spreads fixes**: Ne simule pas les variations de spread
3. **Slippage**: Non simulé (exécution au prix exact)
4. **Liquidité**: Suppose toujours assez de liquidité
5. **Événements majeurs**: Ne simule pas news releases

---

## 💡 Conseils d'Utilisation

### 1. Commencer petit
- Tester sur 1 mois avant de faire 3-6 mois
- Vérifier que les résultats sont cohérents

### 2. Comparer au live
- Analyser les signal logs
- Vérifier que les raisons d'entrée sont similaires
- Comparer Win Rate et Profit Factor

### 3. Multi-symboles
- Lancer plusieurs backtests en parallèle
- Analyser quels symboles sont les plus rentables
- Optimiser les configurations

### 4. Itérer
- Ajuster les paramètres dans `FTMO_SMC_ICT_BEST.py`
- Re-lancer le backtest
- Comparer les résultats

---

## 📞 Support

En cas de problème:
1. Vérifier les logs dans la console
2. Vérifier que `FTMO_SMC_ICT_BEST.py` est accessible
3. Vérifier que le symbole est supporté
4. Vérifier les dates (format YYYY-MM-DD)

**Logs utiles:**
```bash
# Activer DEBUG logging
export PYTHONUNBUFFERED=1
python backtest_walk_forward.py --symbol EURUSD --start 2025-12-01 --end 2025-12-31
```

---

## ✅ Tests de Validation

Pour vérifier que le backtest fonctionne correctement:

### Test 1: Smoke Test
```bash
python backtest_walk_forward.py --symbol EURUSD --start 2025-12-01 --end 2025-12-07 --capital 10000
```
Attendu: Quelques trades, pas d'erreur

### Test 2: Multi-Symboles
```bash
for symbol in EURUSD GBPUSD USDJPY XAUUSD; do
  python backtest_walk_forward.py --symbol $symbol --start 2025-12-01 --end 2025-12-31
done
```
Attendu: Résultats pour chaque symbole

### Test 3: Signal Logging
Vérifier que `signal_logs` dans le JSON contient:
- Des signaux BUY
- Des signaux SELL
- Des signaux HOLD
- Des signaux exécutés ET non-exécutés

---

## 🎉 Conclusion

Le backtest Walk-Forward est l'outil le plus rigoureux pour valider votre stratégie `FTMO_SMC_ICT_BEST` avant de la déployer en live trading.

**Prochaines étapes:**
1. Lancer un backtest sur décembre 2025
2. Analyser les signal logs
3. Comparer au live trading
4. Optimiser si nécessaire
5. Re-tester et valider

**Bonne chance! 🚀**

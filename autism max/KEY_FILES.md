# Fichiers Clés du Bot

## 🎯 Core Trading Logic

### **1. `backend/server.py`** (7650 lignes)
**Rôle**: Loop principal, orchestration, API endpoints
- Live trading loop (ligne ~3160)
- Signal processing
- Position management
- Risk management
- API routes

### **2. `backend/FTMO_SMC_ICT_BEST.py`** (1282 lignes)
**Rôle**: Calcul indicateurs SMC/ICT
- `calculate_indicators()` - MA, ATR, Swings
- Detection: BOS, CHoCH, FVG, OB, EQH, EQL
- Zones institutionnelles

### **3. `backend/smc_ict_liquidity_strategy.py`** (432 lignes)
**Rôle**: Logique de signal principale
- `get_signal()` - BUY/SELL/HOLD
- SL/TP calculation
- Liquidity zones
- RR optimization per symbol

---

## 🔍 Validation & Filtres

### **4. `backend/mtf_analysis.py`** (365 lignes)
**Rôle**: Multi-timeframe validation
- H4 bias analysis
- M15 confirmation
- `validate_m15_signal()` (permissive)

### **5. `backend/economic_calendar.py`**
**Rôle**: Filtre news
- ForexFactory API
- High impact events blocking
- 15min protection window

### **6. `backend/correlation_manager.py`**
**Rôle**: Filtre devise commune
- Bloque EURUSD + USDJPY (USD commun)
- Risk multiplier

---

## 🛡️ Protection & Monitoring

### **7. `backend/position_monitor.py`**
**Rôle**: Tracking positions
- Sync MT5 ↔ Database
- Position count
- Open symbols list

### **8. `backend/active_position_manager.py`**
**Rôle**: Gestion positions actives (désactivé)
- Trailing stop (off)
- Partial close (off)

---

## 🔌 MT5 Integration

### **9. `backend/mt5_bridge_client.py`**
**Rôle**: Interface MT5 (bridge/direct)
- `copy_rates_from_pos()`
- `get_account_info()`
- `order_send()`

### **10. `backend/mt5_mock.py`**
**Rôle**: Mock pour tests sans MT5

---

## 🧪 Look-Ahead Validation

### **11. `backend/lookahead_safe_indicators.py`**
**Rôle**: Calcul indicateurs sans biais
- Sequential calculation
- Point-in-time reconstruction

### **12. `backend/lookahead_validator.py`**
**Rôle**: Tests de validation
- Alpha decay test
- Walk-forward analysis
- MTF sync check

### **13. `backend/test_lookahead_bias.py`**
**Rôle**: Script de test
- Run validation suite
- Generate report

---

## 📊 Frontend

### **14. `frontend/src/pages/ReplayTV.jsx`**
**Rôle**: Analyse signaux + chart
- Signal logs display
- TradingView chart
- Indicators toggles

### **15. `frontend/src/components/TradingChart.jsx`**
**Rôle**: Chart Lightweight-Charts
- Candlesticks
- SL/TP zones
- FVG/OB rectangles
- Telegram share

---

## ⚙️ Config

### **16. `secrets.env`**
**Rôle**: Credentials
- MT5 login/password/server
- MongoDB URL
- Telegram tokens

### **17. `docker-compose.yml`**
**Rôle**: Orchestration services
- Backend (FastAPI)
- Frontend (React)
- MongoDB

---

## 📈 Flux Trading

```
server.py (loop)
    ↓
FTMO_SMC_ICT_BEST.py (indicators)
    ↓
smc_ict_liquidity_strategy.py (signal)
    ↓
mtf_analysis.py (validation H4)
    ↓
economic_calendar.py (filtre news)
    ↓
correlation_manager.py (filtre corrélation)
    ↓
position_monitor.py (check duplicate)
    ↓
mt5_bridge_client.py (execute)
    ↓
MongoDB (save log)
```

---

## 🔧 Pour Modifier La Stratégie

**Indicateurs**: `FTMO_SMC_ICT_BEST.py` → `calculate_indicators()`  
**Signal logic**: `smc_ict_liquidity_strategy.py` → `get_signal()`  
**SL/TP**: `smc_ict_liquidity_strategy.py` → `calculate_sltp_dynamic()`  
**Filtres**: `mtf_analysis.py`, `economic_calendar.py`, `correlation_manager.py`  
**Risk**: `server.py` ligne ~3260 (adaptive risk)

---

## 🚀 Déploiement

**Start**: `STANDARD-LAUNCH.bat`  
**Stop**: `STANDARD-STOP.bat`  
**Rebuild**: `rebuild-backend.bat`  
**Logs**: `docker-compose logs -f backend`

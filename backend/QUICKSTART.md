> **Attention (2026-11)** : document d'époque, pas à jour. Les ordres passent par `mt5_bridge_service.py` et restent bloqués par `DRY_RUN` (vrai par défaut). Les chiffres de performance ne sont pas mesurés.

# 🚀 Quick Start Guide

Get your MSI-Meta5 Trading System up and running in 5 minutes!

---

## ⚡ Express Setup (5 Minutes)

### Step 1: Clone & Navigate

```bash
cd backend
```

### Step 2: Install Dependencies

```bash
# Create virtual environment (optional but recommended)
python -m venv venv
source venv/bin/activate  # Windows: venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt
```

### Step 3: Configure Environment

```bash
# Copy example configuration
cp .env.example .env

# Edit .env with your settings (optional - works without DB)
# nano .env  # or use your favorite editor
```

**Minimum Configuration (Optional):**
```bash
# .env file
USE_REAL_MT5=false  # Use mock mode for testing
LOG_LEVEL=INFO
```

### Step 4: Verify Setup

```bash
# Run verification script
python setup.py

# Should see: ✅ All checks passed!
```

### Step 5: Start Server

```bash
# Start the trading system
python server.py

# Or with uvicorn (auto-reload)
uvicorn server:app --reload
```

### Step 6: Access API

Open your browser to:
- **API Documentation**: http://localhost:8000/docs
- **Health Check**: http://localhost:8000/health
- **Root**: http://localhost:8000

---

## 🎯 First Actions

### 1. Check System Health

```bash
curl http://localhost:8000/health
```

**Expected Response:**
```json
{
  "status": "healthy",
  "database": "disconnected",  // OK without MongoDB
  "mt5": "disconnected"        // Configure MT5 next
}
```

### 2. Run Your First Backtest

**Using API Docs (Recommended):**
1. Go to http://localhost:8000/docs
2. Find `POST /api/backtest/run-sync`
3. Click "Try it out"
4. Use this example:

```json
{
  "strategy_name": "MovingAverage",
  "symbol": "EURUSD",
  "timeframe": "H1",
  "start_date": "2024-01-01",
  "end_date": "2024-01-31",
  "initial_capital": 10000,
  "risk_per_trade": 0.5
}
```

5. Click "Execute"

**Using cURL:**
```bash
curl -X POST http://localhost:8000/api/backtest/run-sync \
  -H "Content-Type: application/json" \
  -d '{
    "strategy_name": "MovingAverage",
    "symbol": "EURUSD",
    "timeframe": "H1",
    "start_date": "2024-01-01",
    "end_date": "2024-01-31",
    "initial_capital": 10000,
    "risk_per_trade": 0.5
  }'
```

**Expected Response:**
```json
{
  "id": "...",
  "strategy_name": "MovingAverage",
  "symbol": "EURUSD",
  "win_rate": 55.5,
  "total_return": 12.5,
  "total_trades": 18,
  ...
}
```

### 3. List Available Strategies

```bash
# Using Python
python -c "from strategies.strategy_factory import StrategyFactory; print(StrategyFactory.list_strategies())"
```

**Available Strategies:**
- `MovingAverage` - Simple MA crossover
- `RSI` - RSI mean reversion
- `SMC_ICT` - Smart Money Concepts
- `SMC_ICT_BOOST` - Enhanced SMC
- `SMC_ICT_BEST` - Conservative SMC
- `VolumeProfile_FTMO` - Volume Profile

---

## 🔌 Connect to MT5 (Optional)

### Option 1: Via API (Recommended)

```bash
curl -X POST http://localhost:8000/api/settings/mt5/connect \
  -H "Content-Type: application/json" \
  -d '{
    "login": "your_login",
    "password": "your_password",
    "server": "your_server"
  }'
```

### Option 2: Via Environment Variables

Edit `.env`:
```bash
MT5_LOGIN=your_login
MT5_PASSWORD=your_password
MT5_SERVER=your_server
USE_REAL_MT5=true  # Set to true for real MT5
```

Restart server:
```bash
python server.py
```

### Check MT5 Status

```bash
curl http://localhost:8000/api/settings/mt5/status
```

---

## 🎮 Test Live Trading (Demo)

### Start Live Trading

```bash
curl -X POST http://localhost:8000/api/live/start \
  -H "Content-Type: application/json" \
  -d '{
    "strategies": ["RSI"],
    "symbols": ["EURUSD"],
    "risk_per_trade": 0.1
  }'
```

### Check Status

```bash
curl http://localhost:8000/api/live/status
```

**Response:**
```json
{
  "is_running": true,
  "active_strategies": ["RSI"],
  "active_symbols": ["EURUSD"],
  "open_positions": 0,
  "total_pnl": 0.0,
  "mt5_connected": true,
  "account_balance": 10000.0
}
```

### Stop Live Trading

```bash
curl -X POST http://localhost:8000/api/live/stop \
  -H "Content-Type: application/json" \
  -d '{"close_positions": false}'
```

---

## 🐳 Docker Quick Start

### Run with Docker Compose

```bash
# Start all services (MongoDB + Backend + Frontend)
docker-compose up --build

# Or backend only
docker-compose up backend
```

### Access Services
- **Backend API**: http://localhost:8000/docs
- **Frontend**: http://localhost:3000
- **MongoDB**: localhost:27017

---

## 📚 Next Steps

### Learn More
1. **[README.md](README.md)** - Full documentation
2. **[MIGRATION_GUIDE.md](MIGRATION_GUIDE.md)** - Migrate from old system
3. **[API Docs](http://localhost:8000/docs)** - Interactive API documentation

### Create Your Own Strategy

```python
# strategies/implementations/my_strategy.py

from ..base_strategy import BaseStrategy, StrategySignal, Signal
from ..strategy_factory import StrategyFactory

@StrategyFactory.register("MyStrategy")
class MyStrategy(BaseStrategy):
    """My custom trading strategy."""
    
    def analyze(self, df, index, indicators, **kwargs):
        # Your logic here
        if your_condition:
            return StrategySignal(
                signal=Signal.BUY,
                confidence=75,
                entry_price=df.iloc[index]['close'],
                stop_loss=calculate_sl(),
                take_profit=calculate_tp(),
                reasons=["Your reason"]
            )
        return StrategySignal(signal=Signal.HOLD, confidence=0)
```

Register in `strategies/implementations/__init__.py`:
```python
from .my_strategy import MyStrategy
```

Test immediately:
```bash
curl -X POST http://localhost:8000/api/backtest/run-sync \
  -H "Content-Type: application/json" \
  -d '{
    "strategy_name": "MyStrategy",
    "symbol": "EURUSD",
    ...
  }'
```

---

## 🆘 Troubleshooting

### Server Won't Start

**Problem:** `ModuleNotFoundError: No module named 'config'`

**Solution:**
```bash
# Make sure you're in the backend directory
cd backend
python server.py
```

### Database Connection Failed

**Problem:** `Database initialization failed: Connection refused`

**Solution:**
```bash
# System works without MongoDB - just logs warning
# To fix: Start MongoDB
docker run -d -p 27017:27017 mongo:latest

# Or ignore - database is optional
```

### MT5 Not Available

**Problem:** `MetaTrader5 module not available`

**Solution:**
```bash
# System automatically uses mock mode
# For real MT5 (Windows only):
pip install MetaTrader5

# Or use MT5 Bridge mode (runs on separate Windows machine)
```

### Import Errors

**Problem:** Import errors after installation

**Solution:**
```bash
# Verify setup
python setup.py

# Reinstall dependencies
pip install --force-reinstall -r requirements.txt
```

---

## ✅ Verification Checklist

- [ ] Dependencies installed (`pip install -r requirements.txt`)
- [ ] Setup script passes (`python setup.py`)
- [ ] Server starts (`python server.py`)
- [ ] Health check works (`curl localhost:8000/health`)
- [ ] API docs accessible (`http://localhost:8000/docs`)
- [ ] First backtest runs successfully
- [ ] Strategies list correctly

---

## 🎉 You're Ready!

Your trading system is now running. Explore the API documentation at http://localhost:8000/docs to discover all available endpoints.

**Happy Trading! 🚀**

---

*Need help? Check the full documentation in [README.md](README.md) or [MIGRATION_GUIDE.md](MIGRATION_GUIDE.md)*

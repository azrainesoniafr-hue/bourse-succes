# 🚀 Complete Launch Guide - Real MT5 Trading

## System Overview

Your system now uses:
- **secrets.env** - Your MT5 credentials (secure)
- **STANDARD-LAUNCH.bat** - Automated startup script
- **MT5 Bridge Service** - Connects Docker to your local MT5
- **Docker Compose** - Runs backend + frontend + MongoDB

---

## ✅ Prerequisites Checklist

Before running `STANDARD-LAUNCH.bat`, ensure:

### 1. MetaTrader 5 Must Be Running
```
✓ Open MetaTrader 5
✓ Login to your FTMO Demo account
✓ Account: <YOUR_MT5_LOGIN>
✓ Server: FTMO-Demo
✓ Keep MT5 window open during trading
```

### 2. Docker Desktop Must Be Running
```
✓ Start Docker Desktop
✓ Wait for "Docker is running" indicator
✓ Ensure WSL2 is enabled (for Windows)
```

### 3. Credentials Configured
Your `secrets.env` is already set:
```bash
MT5_LOGIN=<YOUR_MT5_LOGIN>
MT5_PASSWORD=<YOUR_MT5_PASSWORD>
MT5_SERVER=FTMO-Demo
```

---

## 🎯 Launch Sequence

### Step 1: Verify MT5 is Running
```bash
# The launch script will check this automatically
# But you can manually verify:
tasklist | findstr terminal64.exe
```

**Expected:** You should see `terminal64.exe` in the list

---

### Step 2: Run STANDARD-LAUNCH.bat
```bash
# Double-click or run from command prompt:
STANDARD-LAUNCH.bat
```

**What It Does:**
1. ✅ Checks if MT5 is running
2. ✅ Starts MT5 Bridge Service (port 5000)
3. ✅ Verifies bridge is responding
4. ✅ Starts Docker containers (backend, frontend, MongoDB)
5. ✅ Opens browser to http://localhost:3000

---

### Step 3: Verify System Status

#### Check All Services:
```bash
# MT5 Bridge Service (should open in separate window)
http://localhost:5000/health

# Backend API (inside Docker)
http://localhost:8000/health

# Frontend (React app)
http://localhost:3000
```

**Expected Responses:**

**MT5 Bridge Health:**
```json
{
  "status": "healthy",
  "mt5_connected": true,
  "account": <YOUR_MT5_LOGIN>,
  "server": "FTMO-Demo"
}
```

**Backend Health:**
```json
{
  "status": "healthy",
  "database": "connected",
  "mt5": "connected"
}
```

---

## 🔍 Connection Flow Diagram

```
┌─────────────────────────────────────────────┐
│           Windows Host                      │
│                                             │
│  ┌──────────────┐                          │
│  │ MetaTrader 5 │                          │
│  │ Terminal     │                          │
│  │ (Port 8822)  │                          │
│  └──────┬───────┘                          │
│         │                                   │
│         ↓                                   │
│  ┌──────────────────────────┐              │
│  │ MT5 Bridge Service       │              │
│  │ (Python FastAPI)         │              │
│  │ Port: 5000               │              │
│  │                          │              │
│  │ Loads: secrets.env       │              │
│  │ - MT5_LOGIN              │              │
│  │ - MT5_PASSWORD           │              │
│  │ - MT5_SERVER             │              │
│  └──────┬───────────────────┘              │
│         │                                   │
└─────────┼───────────────────────────────────┘
          │
          │ http://host.docker.internal:5000
          │
┌─────────┼───────────────────────────────────┐
│  Docker │Network                            │
│         │                                   │
│         ↓                                   │
│  ┌─────────────────────────────────────┐   │
│  │ Backend Container                   │   │
│  │ (FastAPI + Python)                  │   │
│  │ Port: 8000                          │   │
│  │                                     │   │
│  │ Environment:                        │   │
│  │ - MT5_LOGIN (from secrets.env)      │   │
│  │ - MT5_PASSWORD (from secrets.env)   │   │
│  │ - BRIDGE_URL=http://...5000         │   │
│  │ - USE_REAL_MT5=true                 │   │
│  └─────────────────────────────────────┘   │
│                                             │
│  ┌─────────────────────────────────────┐   │
│  │ Frontend Container                  │   │
│  │ (React)                             │   │
│  │ Port: 3000                          │   │
│  │                                     │   │
│  │ REACT_APP_BACKEND_URL=              │   │
│  │   http://localhost:8000             │   │
│  └─────────────────────────────────────┘   │
│                                             │
│  ┌─────────────────────────────────────┐   │
│  │ MongoDB Container                   │   │
│  │ Port: 27017                         │   │
│  └─────────────────────────────────────┘   │
└─────────────────────────────────────────────┘
```

---

## 🔧 Troubleshooting

### Issue 1: MT5 Bridge HTTP 404
**Symptom:**
```
Bridge API error: HTTP 404
Bridge connection failed: HTTP 404
```

**Solution:**
```bash
# Check if bridge service window is open
# If not, restart STANDARD-LAUNCH.bat

# Manual bridge start:
python mt5_bridge_service.py

# Test bridge:
curl http://localhost:5000/health
```

---

### Issue 2: MT5 Not Detected
**Symptom:**
```
MetaTrader 5 n'est pas en cours d'execution
```

**Solution:**
1. Open MetaTrader 5
2. Login to your FTMO Demo account
3. Keep it running in the background
4. Run STANDARD-LAUNCH.bat again

---

### Issue 3: Docker Not Starting
**Symptom:**
```
Error response from daemon...
```

**Solution:**
```bash
# Stop all containers
docker-compose down

# Remove old containers
docker-compose rm -f

# Rebuild and start
docker-compose up -d --build

# Check logs
docker-compose logs backend
```

---

### Issue 4: MongoDB Connection Refused
**Symptom:**
```
MongoDB connection failed: Connection refused
```

**Solution:**
This is **EXPECTED** - system works without MongoDB.

If you want to enable MongoDB:
```bash
# Option 1: Docker MongoDB (already in docker-compose)
docker-compose up -d mongodb

# Option 2: Local MongoDB
# Download and install MongoDB Community Edition

# Option 3: Ignore (system works without DB)
# Trades won't be saved to database but live trading still works
```

---

## 📊 Checking System Status

### View Backend Logs
```bash
# From Docker
docker-compose logs -f backend

# Or check log file
cat backend/logs/trading_bot.log
```

### View MT5 Bridge Logs
```
# The MT5 Bridge window shows real-time logs
# Look for:
[OK] MT5 initialized
[OK] Logged in as <YOUR_MT5_LOGIN>
```

### API Documentation
```
# Access interactive API docs:
http://localhost:8000/docs

# Test endpoints:
GET  /health
GET  /api/live/status
POST /api/live/start
```

---

## 🎮 Starting Live Trading

### Via API:
```bash
curl -X POST http://localhost:8000/api/live/start \
  -H "Content-Type: application/json" \
  -d '{
    "strategies": ["MovingAverage", "RSI"],
    "symbols": ["EURUSD", "GBPUSD"],
    "risk_per_trade": 0.5
  }'
```

### Via Frontend:
1. Open http://localhost:3000
2. Go to "Live Trading" page
3. Select strategies
4. Select symbols
5. Click "Start Trading"

---

## 🛑 Stopping the System

### Graceful Shutdown:
```bash
# 1. Stop live trading (via frontend or API)
curl -X POST http://localhost:8000/api/live/stop

# 2. Stop Docker containers
docker-compose down

# 3. Close MT5 Bridge Service window
# (Just close the cmd window)

# 4. Optionally close MetaTrader 5
# (Keep it open if you want to monitor)
```

---

## 📁 File Structure Reference

```
/
├── STANDARD-LAUNCH.bat       ✅ Main startup script
├── secrets.env              ✅ Your credentials (KEEP PRIVATE!)
├── mt5_bridge_service.py    ✅ Bridge service
├── docker-compose.yml       ✅ Docker configuration
│
├── backend/                 ✅ Refactored backend
│   ├── server.py            (120 lines - main app)
│   ├── mt5/                 (MT5 integration)
│   ├── strategies/          (7 trading strategies)
│   ├── trading/             (Live trading engine)
│   ├── backtesting/         (Backtest engine)
│   └── api/                 (REST API routes)
│
└── frontend/                ✅ React frontend
    └── src/
        └── pages/
            └── Dashboard.jsx (✅ FIXED)
```

---

## ✅ Success Indicators

### Your system is working correctly when:

1. **MT5 Bridge Service window shows:**
   ```
   [OK] MT5 initialized
   [OK] Logged in as <YOUR_MT5_LOGIN> on FTMO-Demo
   Uvicorn running on http://0.0.0.0:5000
   ```

2. **Backend logs show:**
   ```
   [OK] MT5 Bridge connected: http://host.docker.internal:5000
   [OK] MT5 connection initialized
   [OK] Strategies registered
   [OK] Application startup complete
   ```

3. **Frontend loads at:**
   ```
   http://localhost:3000
   ```

4. **Health check passes:**
   ```bash
   $ curl http://localhost:8000/health
   {"status":"healthy","database":"connected","mt5":"connected"}
   ```

---

## 🔐 Security Notes

### Keep `secrets.env` Private!
```bash
# ❌ NEVER commit to Git
# ✅ Add to .gitignore (already done)

# The file contains:
MT5_LOGIN=<YOUR_MT5_LOGIN>          # Your account number
MT5_PASSWORD=<YOUR_MT5_PASSWORD>    # Your password
TELEGRAM_BOT_TOKEN=...        # Your bot token
```

### Backup Your Configuration:
```bash
# Create a backup (store securely):
copy secrets.env secrets.env.backup

# Store in password manager or secure location
```

---

## 🚀 Quick Start Commands

```bash
# Full system launch (everything automated):
STANDARD-LAUNCH.bat

# Manual step-by-step:
1. Open MetaTrader 5
2. python mt5_bridge_service.py
3. docker-compose up -d
4. Open http://localhost:3000

# Stop system:
docker-compose down
# (Close MT5 Bridge window)

# Restart system:
docker-compose restart

# View logs:
docker-compose logs -f

# Check status:
curl http://localhost:8000/health
curl http://localhost:5000/health
```

---

## 📞 Need Help?

**Check logs in this order:**
1. MT5 Bridge Service window (if 404 errors)
2. Backend logs: `docker-compose logs backend`
3. Application logs: `backend/logs/trading_bot.log`
4. Browser console (F12) for frontend errors

**Common fixes:**
- Restart STANDARD-LAUNCH.bat
- Ensure MT5 is logged in
- Check Docker Desktop is running
- Verify ports 3000, 5000, 8000 are not in use

---

## 🎯 What's Different Now?

### Before (Old System):
❌ Manual configuration required  
❌ Hardcoded credentials  
❌ Monolithic code (6,150 lines)  
❌ No Docker integration  

### After (Refactored System):
✅ **STANDARD-LAUNCH.bat** - One-click startup  
✅ **secrets.env** - Secure credential storage  
✅ **Modular architecture** (48 files)  
✅ **Docker ready** with bridge service  
✅ **Frontend working** (no more errors)  
✅ **MT5 Mock fixed** (no more int() errors)  

---

**Status: FULLY OPERATIONAL WITH REAL MT5 SUPPORT! 🎉**

*Last Updated: February 6, 2026*

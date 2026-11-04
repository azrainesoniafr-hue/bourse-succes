# 🔧 Configuration Guide

## Configuration Files Overview

Your system uses **3 configuration files** with different purposes:

```
📁 Root/
├── secrets.env           ← 🔐 CREDENTIALS (never commit to Git)
├── backend/.env          ← ⚙️ DEFAULT SETTINGS (can commit)
└── docker-compose.yml    ← 🐳 DOCKER CONFIG
```

---

## 🔐 secrets.env (Credentials)

**Location:** Root directory  
**Purpose:** Store sensitive credentials  
**Git Status:** ❌ **NOT committed** (in .gitignore)

```bash
# Telegram Configuration
TELEGRAM_BOT_TOKEN=<TELEGRAM_BOT_TOKEN>
TELEGRAM_CHAT_ID=<TELEGRAM_CHAT_ID>

# MT5 Configuration
MT5_LOGIN=<YOUR_MT5_LOGIN>
MT5_PASSWORD=<YOUR_MT5_PASSWORD>
MT5_SERVER=FTMO-Demo

MT5_MAGIC=777001
MT5_COMMENT=AUTO
MT5_DEVIATION=30
```

**✅ KEEP THIS FILE PRIVATE!**

---

## ⚙️ backend/.env (Defaults)

**Location:** `backend/` directory  
**Purpose:** Default settings, non-sensitive configuration  
**Git Status:** ✅ **CAN be committed** (no secrets)

```bash
# Database
MONGODB_URL=mongodb://localhost:27017
MONGODB_DATABASE=msi_meta5_db

# MT5 Credentials
# LEAVE EMPTY - loaded from ../secrets.env
# MT5_LOGIN=
# MT5_PASSWORD=
# MT5_SERVER=

# Bridge
BRIDGE_URL=http://localhost:5000
BRIDGE_TIMEOUT=5

# Risk Management
DEFAULT_RISK_PER_TRADE=0.5
MAX_POSITIONS=5
MAX_CORRELATION=0.7

# Logging
LOG_LEVEL=INFO
USE_REAL_MT5=true
```

---

## 🐳 docker-compose.yml (Docker)

**Location:** Root directory  
**Purpose:** Docker container configuration  
**Git Status:** ✅ Committed

```yaml
backend:
  environment:
    # Loads from secrets.env
    MT5_LOGIN: ${MT5_LOGIN}
    MT5_PASSWORD: ${MT5_PASSWORD}
    MT5_SERVER: ${MT5_SERVER}
    
    # Docker-specific
    MONGODB_URL: mongodb://mongodb:27017
    BRIDGE_URL: http://host.docker.internal:5000
    
  env_file:
    - ./secrets.env        # Load credentials first
    - ./backend/.env       # Then defaults
```

---

## 🔄 Configuration Load Order

### When Running with Docker (STANDARD-LAUNCH.bat):

```
1. docker-compose.yml environment section
   ↓
2. secrets.env (credentials)
   ↓
3. backend/.env (defaults & overrides)
   ↓
4. Environment variables (if set)
```

### When Running Locally (python server.py):

```
1. ../secrets.env (auto-loaded by config/settings.py)
   ↓
2. backend/.env (loaded by Pydantic)
   ↓
3. Environment variables (if set)
```

---

## ✅ How It Works Now

### For Docker (Recommended):
```bash
# secrets.env provides:
MT5_LOGIN=<YOUR_MT5_LOGIN>
MT5_PASSWORD=<YOUR_MT5_PASSWORD>
MT5_SERVER=FTMO-Demo

# docker-compose.yml maps them:
environment:
  MT5_LOGIN: ${MT5_LOGIN}      ← from secrets.env
  MT5_PASSWORD: ${MT5_PASSWORD}
  MT5_SERVER: ${MT5_SERVER}

# Backend receives full credentials ✅
```

### For Local Development:
```bash
# config/settings.py auto-loads:
../secrets.env              ← credentials loaded
backend/.env                ← defaults loaded

# Backend receives full credentials ✅
```

---

## 🔍 Verifying Configuration

### Check What's Loaded:

```bash
# Start backend and check logs:
cd backend
python server.py

# Look for:
[OK] Loaded credentials from ../secrets.env
[OK] MT5 Bridge connected (if bridge running)
# OR
[WARN] MT5 credentials not provided, will use mock mode
```

### Test MT5 Connection:

```bash
# Get status:
curl http://localhost:8000/api/live/status

# Should show:
{
  "is_running": false,
  "mt5_connected": true,          ← Should be true
  "account_balance": 10000.0
}
```

---

## 🐛 Troubleshooting

### Issue: "MT5 credentials not provided, will use mock mode"

**Cause:** Backend isn't loading secrets.env

**Solution:**

#### For Docker:
```bash
# Check secrets.env exists in root:
dir secrets.env

# Check docker-compose.yml has:
env_file:
  - ./secrets.env

# Restart containers:
docker-compose down
docker-compose up -d
```

#### For Local:
```bash
# Check secrets.env exists:
cd "C:\Users\FlowUP\Documents\Dossier IT\pinktrollscripts\Trading\bot-emergeant-maine-DEC-rentable"
dir secrets.env

# Verify it has content:
type secrets.env

# Restart backend:
cd backend
python server.py
```

---

### Issue: "Bridge API error: HTTP 404"

**Cause:** MT5 Bridge Service not running

**Solution:**
```bash
# Start bridge manually:
python mt5_bridge_service.py

# OR use STANDARD-LAUNCH.bat (starts everything)
```

---

### Issue: MongoDB Connection Refused

**Cause:** MongoDB not running (expected, optional)

**Solution:**
```bash
# Option 1: Ignore it (system works without MongoDB)
# Logs and trades won't persist, but trading works

# Option 2: Start MongoDB with Docker:
docker-compose up -d mongodb

# Option 3: Update .env to disable:
# (Not needed, warnings are harmless)
```

---

## 📝 Best Practices

### ✅ DO:
- Keep `secrets.env` in root directory
- Use `secrets.env` for ALL sensitive data
- Commit `backend/.env` with defaults only
- Use `STANDARD-LAUNCH.bat` for production

### ❌ DON'T:
- Put passwords in `backend/.env`
- Commit `secrets.env` to Git
- Hardcode credentials in code
- Share `secrets.env` publicly

---

## 🔑 Security Checklist

- [ ] `secrets.env` exists in root directory
- [ ] `secrets.env` is in `.gitignore`
- [ ] `backend/.env` has NO passwords
- [ ] Docker loads `secrets.env` correctly
- [ ] Local development loads `secrets.env`
- [ ] Credentials are NOT in code

---

## 🎯 Quick Reference

### Start with Docker:
```bash
STANDARD-LAUNCH.bat
```
**Loads:** secrets.env → docker-compose → backend/.env

### Start Locally:
```bash
cd backend
python server.py
```
**Loads:** ../secrets.env → backend/.env

### Check Config:
```bash
curl http://localhost:8000/health
curl http://localhost:8000/api/live/status
```

### View Logs:
```bash
# Docker:
docker-compose logs backend

# Local:
cat backend/logs/trading_bot.log
```

---

## 📊 Current Setup Status

```
✅ secrets.env           (credentials secured)
✅ backend/.env          (defaults configured)
✅ docker-compose.yml    (loads secrets.env)
✅ config/settings.py    (auto-loads secrets.env)
✅ .gitignore            (excludes secrets.env)
```

**Status: FULLY CONFIGURED ✅**

---

*Last Updated: February 6, 2026*

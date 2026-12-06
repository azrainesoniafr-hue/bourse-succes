#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
MT5 Bridge Service - Runs locally on Windows and provides MT5 access to Docker containers
This service acts as a bridge between Docker containers and the local MT5 installation
"""
import os
import sys
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from typing import Optional, Dict, Any
import asyncio
import uvicorn
import logging
import subprocess
import time
from pathlib import Path
from dotenv import load_dotenv

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# Load environment variables from secrets.env
ROOT_DIR = Path(__file__).parent
secrets_env_path = ROOT_DIR / "secrets.env"
if secrets_env_path.exists():
    load_dotenv(secrets_env_path)
    logger.info(f"[OK] Loaded secrets.env from {secrets_env_path}")
else:
    logger.warning(f"[WARNING] secrets.env not found at {secrets_env_path}")

# Create FastAPI app
app = FastAPI(title="MT5 Bridge Service", version="1.0.0")

# Add CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://localhost:8000", "http://127.0.0.1:3000", "http://127.0.0.1:8000"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Try to import MetaTrader5
try:
    import MetaTrader5 as mt5
    MT5_AVAILABLE = True
    logger.info("[OK] MetaTrader5 module loaded successfully")
except ImportError:
    MT5_AVAILABLE = False
    logger.error("[ERROR] MetaTrader5 module not found. Install with: pip install MetaTrader5")

# Safe by default: nothing reaches MT5 unless DRY_RUN=false is set explicitly.
DRY_RUN = os.getenv("DRY_RUN", "true").strip().lower() != "false"
MAX_LOTS_PER_ORDER = 10.0  # same absolute cap as backend/trading/risk_manager.py
logger.warning(f"[SAFETY] DRY_RUN={DRY_RUN}")


# Start Trading arms orders for a limited time, renewed by the trading loop: if the backend
# dies, orders stop by themselves. Arming only ever applies to a demo account.
ARM_TTL_SECONDS = 300
_demo_armed_until = 0.0


def _orders_blocked() -> bool:
    if not DRY_RUN:
        return False
    if time.time() >= _demo_armed_until:
        return True
    # Re-checked on every order: the terminal can switch account after arming.
    info = mt5.account_info()
    return info is None or info.trade_mode != mt5.ACCOUNT_TRADE_MODE_DEMO


def _dry_run_response(what: str) -> Dict[str, Any]:
    logger.warning(f"[DRY_RUN] not sent to MT5: {what}")
    return {
        "success": False,
        "dry_run": True,
        "retcode": 10017,  # TRADE_RETCODE_TRADE_DISABLED
        "error": f"DRY_RUN=true: not sent to MT5 ({what})",
        "comment": "DRY_RUN",
    }


def _check_entry(volume: Any, sl: Any) -> None:
    """Refuse a new entry without a stop or with an abnormal size."""
    try:
        lots = float(volume)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail=f"Invalid volume: {volume}")
    if not 0 < lots <= MAX_LOTS_PER_ORDER:
        raise HTTPException(status_code=400, detail=f"Volume out of range: {volume}")
    if not sl or float(sl) <= 0:
        raise HTTPException(status_code=400, detail="New entry without stop loss refused")


# Global MT5 connection state
_mt5_connected = False
_login_retry_at = 0.0  # a refused login is not replayed on every poll: repeated failures can lock an account
LOGIN_RETRY_COOLDOWN = 300
_mt5_lock = asyncio.Lock()
_mt5_credentials = {
    "account": os.getenv("MT5_LOGIN"),
    "password": os.getenv("MT5_PASSWORD"),
    "server": os.getenv("MT5_SERVER", "FTMO-Server")
}

def find_mt5_terminal():
    """Find MetaTrader 5 terminal executable"""
    possible_paths = [
        r"C:\Program Files\MetaTrader 5\terminal64.exe",
        r"C:\Program Files (x86)\MetaTrader 5\terminal64.exe",
        r"C:\Program Files\MetaTrader\terminal64.exe",
        r"C:\Program Files (x86)\MetaTrader\terminal64.exe",
    ]
    
    # Also check Program Files environment variables
    for env_var in ["ProgramFiles", "ProgramFiles(x86)"]:
        if env_var in os.environ:
            base_path = os.environ[env_var]
            possible_paths.extend([
                os.path.join(base_path, "MetaTrader 5", "terminal64.exe"),
                os.path.join(base_path, "MetaTrader", "terminal64.exe"),
            ])
    
    for path in possible_paths:
        if os.path.exists(path):
            logger.info(f"[OK] Found MT5 terminal at: {path}")
            return path
    
    logger.warning("[WARNING] MT5 terminal not found in common locations")
    return None

def is_mt5_running():
    """Check if MetaTrader 5 is running"""
    try:
        result = subprocess.run(
            ['tasklist', '/FI', 'IMAGENAME eq terminal64.exe'],
            capture_output=True,
            text=True,
            timeout=5
        )
        return 'terminal64.exe' in result.stdout
    except Exception as e:
        logger.error(f"[ERROR] Error checking MT5 process: {e}")
        return False

def launch_mt5():
    """Launch MetaTrader 5 terminal if not running"""
    if is_mt5_running():
        logger.info("[OK] MetaTrader 5 is already running")
        return True
    
    terminal_path = find_mt5_terminal()
    if not terminal_path:
        logger.error("[ERROR] Cannot find MT5 terminal executable")
        logger.error("   Please launch MetaTrader 5 manually")
        return False
    
    try:
        logger.info("=" * 80)
        logger.info("🚀 LAUNCHING METATRADER 5...")
        logger.info(f"   Path: {terminal_path}")
        logger.info("=" * 80)
        
        # Launch MT5
        subprocess.Popen([terminal_path], shell=False)
        
        # Wait for MT5 to start
        logger.info("⏳ Waiting for MT5 to start (15 seconds)...")
        for i in range(15):
            time.sleep(1)
            if is_mt5_running():
                logger.info(f"[OK] MT5 started successfully after {i+1} seconds")
                # Give it a bit more time to fully initialize
                time.sleep(5)
                return True
        
        logger.warning("[WARNING] MT5 process detected but may not be fully ready")
        return True
    except Exception as e:
        logger.error(f"[ERROR] Failed to launch MT5: {e}")
        return False

def auto_connect_mt5():
    """Automatically connect to MT5 using credentials from secrets.env"""
    global _mt5_connected, _mt5_credentials
    
    if not MT5_AVAILABLE:
        logger.error("[ERROR] MetaTrader5 module not available")
        return False
    
    if _mt5_connected:
        logger.info("[OK] Already connected to MT5")
        return True
    
    # Check if we have credentials
    if not _mt5_credentials.get("account") or not _mt5_credentials.get("password"):
        logger.warning("[WARNING] No MT5 credentials found in secrets.env")
        logger.warning("   Set MT5_LOGIN, MT5_PASSWORD, and MT5_SERVER in secrets.env")
        return False
    
    logger.info("=" * 80)
    logger.info("🔄 AUTO-CONNECTING TO MT5...")
    logger.info(f"   Account: {_mt5_credentials['account']}")
    logger.info(f"   Server: {_mt5_credentials['server']}")
    logger.info("=" * 80)
    
    # Launch MT5 if not running
    if not launch_mt5():
        logger.error("[ERROR] Failed to launch MT5, cannot auto-connect")
        return False
    
    # Try to connect
    try:
        account_int = int(_mt5_credentials["account"])
        if not mt5.initialize(login=account_int, 
                             password=_mt5_credentials["password"], 
                             server=_mt5_credentials["server"]):
            error = mt5.last_error()
            logger.error(f"[ERROR] MT5 initialization failed: {error}")
            return False
        
        account_info = mt5.account_info()
        if not account_info:
            mt5.shutdown()
            logger.error("[ERROR] Failed to get account info after initialization")
            return False
        
        _mt5_connected = True
        logger.info("=" * 80)
        logger.info("✅✅✅ MT5 AUTO-CONNECTED SUCCESSFULLY ✅✅✅")
        logger.info(f"   Account: {account_info.login}")
        logger.info(f"   Server: {account_info.server}")
        logger.info(f"   Balance: {account_info.balance}")
        logger.info("=" * 80)
        return True
    except Exception as e:
        logger.error(f"[ERROR] Auto-connect failed: {e}")
        return False

# Pydantic models
class MT5LoginRequest(BaseModel):
    account: int
    password: str
    server: str

class MT5OrderRequest(BaseModel):
    symbol: str
    order_type: str
    volume: float = Field(..., gt=0, le=100.0)
    price: Optional[float] = None
    sl: Optional[float] = Field(None, ge=0)
    tp: Optional[float] = Field(None, ge=0)
    deviation: int = Field(10, ge=0, le=1000)
    magic: int = Field(123456, ge=0)
    comment: str = "Python MT5"

class ArmRequest(BaseModel):
    armed: bool

class SymbolRequest(BaseModel):
    symbol: str

class ClosePositionRequest(BaseModel):
    ticket: int

class ModifyPositionRequest(BaseModel):
    ticket: int
    sl: float = 0.0
    tp: float = 0.0

# Health check
def _filling_mode(symbol_info):
    """symbol_info.filling_mode is a flag set where FOK=1 and IOC=2; ORDER_FILLING_* are other numbers."""
    if symbol_info.filling_mode & 2:
        return mt5.ORDER_FILLING_IOC
    if symbol_info.filling_mode & 1:
        return mt5.ORDER_FILLING_FOK
    return mt5.ORDER_FILLING_RETURN


@app.get("/")
async def root():
    return {
        "service": "MT5 Bridge Service",
        "version": "1.0.0",
        "mt5_available": MT5_AVAILABLE,
        "mt5_connected": _mt5_connected
    }

# Health check endpoint
@app.get("/health")
async def health():
    status = {
        "status": "healthy",
        "mt5_module": "available" if MT5_AVAILABLE else "not_installed",
        "mt5_connected": _mt5_connected
    }
    if MT5_AVAILABLE and _mt5_connected:
        try:
            terminal_info = mt5.terminal_info()
            status["mt5_terminal"] = terminal_info.connected if terminal_info else False
        except Exception:
            status["mt5_terminal"] = False
    return status

# Connect to MT5
@app.post("/mt5/connect")
async def connect_mt5(request: MT5LoginRequest):
    """Connect to MT5 with credentials"""
    global _mt5_connected, _mt5_credentials

    if not MT5_AVAILABLE:
        raise HTTPException(status_code=500, detail="MetaTrader5 module not available")

    logger.info("=" * 80)
    logger.info("🔌 MT5 BRIDGE: Connection request received")
    logger.info(f"   Account: {request.account}")
    logger.info(f"   Server: {request.server}")
    logger.info("=" * 80)

    async with _mt5_lock:
        try:
            # Check if already connected to the same account
            account_info = None
            try:
                account_info = mt5.account_info()
            except Exception:
                pass

            if account_info and account_info.login == request.account and account_info.server == request.server:
                logger.info(f"[OK] Already connected to account {request.account}@{request.server}")
                logger.info(f"   Balance: {account_info.balance}")
                # This path never checks request.password: storing it could replace the good one.
                _mt5_connected = True
                return {
                    "success": True,
                    "message": "Already connected",
                    "account": account_info.login,
                    "server": account_info.server,
                    "balance": account_info.balance
                }

            # If not connected or different account, DO NOT try to reinitialize
            # MT5 doesn't allow multiple connections or reconnections on Windows
            if account_info:  # another login, or the same login on another server
                logger.error(f"[ERROR] MT5 already connected to different account: {account_info.login}")
                raise HTTPException(
                    status_code=400,
                    detail=f"MT5 already connected to account {account_info.login}@{account_info.server}. Cannot switch accounts."
                )

            # If not connected at all, actively initialize/login with the provided credentials.
            if not account_info:
                logger.warning("[WARNING] MT5 not connected yet - attempting bridge-side initialization")

                if not launch_mt5():
                    logger.error("[ERROR] Failed to launch MT5 terminal")
                    raise HTTPException(
                        status_code=503,
                        detail="MT5 terminal is not running and could not be launched automatically."
                    )

                try:
                    mt5.shutdown()
                except Exception:
                    pass

                if not mt5.initialize(
                    login=request.account,
                    password=request.password,
                    server=request.server,
                ):
                    error = mt5.last_error()
                    logger.error(f"[ERROR] MT5 initialization/login failed: {error}")
                    raise HTTPException(
                        status_code=503,
                        detail=f"MT5 initialization/login failed: {error}"
                    )

                account_info = mt5.account_info()
                if not account_info:
                    mt5.shutdown()
                    logger.error("[ERROR] MT5 initialized but account_info() returned None")
                    raise HTTPException(
                        status_code=503,
                        detail="MT5 initialized but account information could not be retrieved."
                    )

                _mt5_credentials["account"] = str(request.account)
                _mt5_credentials["password"] = request.password
                _mt5_credentials["server"] = request.server
                _mt5_connected = True

                logger.info(f"[OK] Connected to MT5 account {account_info.login}@{account_info.server}")
                logger.info(f"   Balance: {account_info.balance}")
                return {
                    "success": True,
                    "message": "Connected successfully",
                    "account": account_info.login,
                    "server": account_info.server,
                    "balance": account_info.balance,
                }

        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"❌ Error connecting to MT5: {e}")
            raise HTTPException(status_code=500, detail=str(e))

# Disconnect from MT5
@app.post("/mt5/disconnect")
async def disconnect_mt5():
    """Disconnect from MT5"""
    global _mt5_connected

    if not MT5_AVAILABLE:
        return {"success": True, "message": "MT5 module not available"}

    async with _mt5_lock:
        try:
            mt5.shutdown()
            _mt5_connected = False
            logger.info("[OK] MT5 disconnected")
            return {"success": True, "message": "Disconnected from MT5"}
        except Exception as e:
            logger.error(f"[ERROR] Error disconnecting: {e}")
            return {"success": False, "error": str(e)}

# Get account info
@app.get("/mt5/account")
async def get_account_info():
    """Get current MT5 account information.
    Auto-reconnects if MT5 is not connected — launches MT5 if needed.
    """
    global _mt5_connected, _login_retry_at

    if not MT5_AVAILABLE:
        raise HTTPException(status_code=500, detail="MetaTrader5 module not available")

    # ── Retry loop: try to connect up to 3 times with MT5 startup wait ──
    if not _mt5_connected and time.time() >= _login_retry_at and _mt5_credentials.get("account") and _mt5_credentials.get("password"):
        for attempt in range(3):
            logger.info(f"[INFO] Auto-reconnecting to MT5 (attempt {attempt + 1}/3)...")

            # Launch MT5 if not running (blocks until terminal is up)
            if not is_mt5_running():
                logger.info("[INFO] MT5 not running — launching...")
                if not launch_mt5():
                    logger.error(f"[ERROR] Attempt {attempt+1}: could not launch MT5")
                    await asyncio.sleep(2)
                    continue
            else:
                logger.info("[INFO] MT5 is running, attempting connection...")

            async with _mt5_lock:
                try:
                    if mt5.initialize(
                        login=int(_mt5_credentials["account"]),
                        password=_mt5_credentials["password"],
                        server=_mt5_credentials["server"],
                    ):
                        account_info_check = mt5.account_info()
                        if account_info_check:
                            _mt5_connected = True
                            logger.info(f"[OK] Reconnected to MT5 successfully (attempt {attempt+1})")
                            logger.info(f"    Account: {account_info_check.login} | Balance: {account_info_check.balance}")
                            break
                        else:
                            logger.error(f"[ERROR] Attempt {attempt+1}: initialize OK but account_info is None")
                    else:
                        error = mt5.last_error()
                        logger.error(f"[ERROR] Attempt {attempt+1}: {error}")
                except Exception as e:
                    logger.error(f"[ERROR] Attempt {attempt+1}: {e}")

            if not _mt5_connected:
                logger.info(f"[INFO] Waiting 3s before retry...")
                await asyncio.sleep(3)

    if not _mt5_connected:
        _login_retry_at = time.time() + LOGIN_RETRY_COOLDOWN
        raise HTTPException(status_code=400, detail="MT5 not connected — no login attempt for the next 5 minutes")

    try:
        account_info = mt5.account_info()
        if not account_info:
            _mt5_connected = False
            raise HTTPException(status_code=500, detail="account_info returned None")

        return {
            "success": True,
            "login": account_info.login,
            "server": account_info.server,
            "balance": float(account_info.balance),
            "equity": float(account_info.equity),
            "margin": float(account_info.margin),
            "margin_free": float(account_info.margin_free),
            "margin_level": float(account_info.margin_level) if account_info.margin_level else 0,
            "profit": float(account_info.profit),
            "currency": account_info.currency,
            "trade_allowed": getattr(account_info, 'trade_allowed', True)
        }
    except HTTPException:
        raise
    except Exception as e:
        _mt5_connected = False
        logger.error(f"[ERROR] Error getting account info: {e}")
        raise HTTPException(status_code=500, detail=str(e))

# POST version for compatibility with bridge_client
@app.post("/account_info")
async def post_account_info():
    """Get current MT5 account information (POST method for bridge_client compatibility).
    Same auto-reconnect logic as GET /mt5/account.
    """
    global _mt5_connected, _login_retry_at

    if not MT5_AVAILABLE:
        raise HTTPException(status_code=500, detail="MetaTrader5 module not available")

    # Retry loop
    if not _mt5_connected and time.time() >= _login_retry_at and _mt5_credentials.get("account") and _mt5_credentials.get("password"):
        for attempt in range(3):
            logger.info(f"[INFO] POST /account_info auto-reconnect attempt {attempt+1}/3...")
            if not is_mt5_running():
                if not launch_mt5():
                    logger.error(f"[ERROR] Attempt {attempt+1}: could not launch MT5")
                    await asyncio.sleep(2)
                    continue
            async with _mt5_lock:
                try:
                    if mt5.initialize(
                        login=int(_mt5_credentials["account"]),
                        password=_mt5_credentials["password"],
                        server=_mt5_credentials["server"],
                    ):
                        account_info = mt5.account_info()
                        if account_info:
                            _mt5_connected = True
                            logger.info(f"[OK] POST /account_info reconnected (attempt {attempt+1})")
                            return {
                                "success": True,
                                "account": {
                                    "login": account_info.login,
                                    "server": account_info.server,
                                    "balance": float(account_info.balance),
                                    "equity": float(account_info.equity),
                                    "margin": float(account_info.margin),
                                    "margin_free": float(account_info.margin_free),
                                    "margin_level": float(account_info.margin_level) if account_info.margin_level else 0,
                                    "profit": float(account_info.profit),
                                    "currency": account_info.currency,
                                    "trade_allowed": getattr(account_info, 'trade_allowed', True)
                                }
                            }
                except Exception as e:
                    logger.error(f"[ERROR] Attempt {attempt+1}: {e}")
            await asyncio.sleep(3)

    if not _mt5_connected:
        _login_retry_at = time.time() + LOGIN_RETRY_COOLDOWN
        raise HTTPException(status_code=503, detail="MT5 not connected")

    try:
        account_info = mt5.account_info()
        if not account_info:
            raise HTTPException(status_code=500, detail="Failed to get account info")

        return {
            "success": True,
            "account": {
                "login": account_info.login,
                "server": account_info.server,
                "balance": float(account_info.balance),
                "equity": float(account_info.equity),
                "margin": float(account_info.margin),
                "margin_free": float(account_info.margin_free),
                "margin_level": float(account_info.margin_level) if account_info.margin_level else 0,
                "profit": float(account_info.profit),
                "currency": account_info.currency,
                "trade_allowed": getattr(account_info, 'trade_allowed', True)
            }
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[ERROR] Error getting account info: {e}")
        raise HTTPException(status_code=500, detail=str(e))

# Get historical rates
@app.post("/mt5/copy_rates_from_pos")
async def copy_rates_from_pos(request: Dict[str, Any]):
    """Get historical rates data from MT5"""
    if not MT5_AVAILABLE:
        raise HTTPException(status_code=500, detail="MetaTrader5 module not available")
    
    if not _mt5_connected:
        raise HTTPException(status_code=400, detail="MT5 not connected")
    
    try:
        symbol = request.get("symbol")
        timeframe = request.get("timeframe")
        start_pos = request.get("start_pos", 0)
        count = min(max(1, int(request.get("count", 100))), 5000)

        if not symbol or timeframe is None:
            raise HTTPException(status_code=400, detail="symbol and timeframe are required")
        
        # Select symbol
        if not mt5.symbol_select(symbol, True):
            raise HTTPException(status_code=404, detail=f"Symbol {symbol} not found")
        
        # Get rates
        rates = mt5.copy_rates_from_pos(symbol, timeframe, start_pos, count)
        if rates is None:
            raise HTTPException(status_code=500, detail="Failed to get rates from MT5")
        
        # Convert to list of dicts for JSON serialization
        rates_list = []
        for rate in rates:
            rates_list.append({
                "time": int(rate[0]),
                "open": float(rate[1]),
                "high": float(rate[2]),
                "low": float(rate[3]),
                "close": float(rate[4]),
                "tick_volume": int(rate[5]),
                "spread": int(rate[6]),
                "real_volume": int(rate[7])
            })
        
        return {
            "success": True,
            "rates": rates_list
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[ERROR] Error getting rates: {e}")
        raise HTTPException(status_code=500, detail=str(e))

# Get tick data for a symbol
@app.get("/mt5/tick/{symbol}")
async def get_tick(symbol: str):
    """Get current tick (bid/ask) for a symbol"""
    if not MT5_AVAILABLE:
        raise HTTPException(status_code=500, detail="MetaTrader5 module not available")
    
    if not _mt5_connected:
        raise HTTPException(status_code=400, detail="MT5 not connected")
    
    try:
        if not mt5.symbol_select(symbol, True):
            raise HTTPException(status_code=404, detail=f"Symbol {symbol} not found")
        
        tick = mt5.symbol_info_tick(symbol)
        if not tick:
            raise HTTPException(status_code=500, detail="Failed to get tick")
        
        return {
            "success": True,
            "symbol": symbol,
            "bid": float(tick.bid),
            "ask": float(tick.ask),
            "last": float(tick.last),
            "volume": float(tick.volume),
            "time": int(tick.time)
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[ERROR] Error getting tick: {e}")
        raise HTTPException(status_code=500, detail=str(e))

# Get rates (simplified endpoint)
@app.post("/mt5/rates")
async def get_rates(request: Dict[str, Any]):
    """Get historical rates - simplified endpoint"""
    if not MT5_AVAILABLE:
        raise HTTPException(status_code=500, detail="MetaTrader5 module not available")
    
    if not _mt5_connected:
        raise HTTPException(status_code=400, detail="MT5 not connected")
    
    try:
        symbol = request.get("symbol")
        timeframe_str = request.get("timeframe", "H4")
        count = min(max(1, int(request.get("count", 100))), 5000)

        # Map timeframe string to MT5 constant
        tf_map = {
            "M1": mt5.TIMEFRAME_M1,
            "M5": mt5.TIMEFRAME_M5,
            "M15": mt5.TIMEFRAME_M15,
            "M30": mt5.TIMEFRAME_M30,
            "H1": mt5.TIMEFRAME_H1,
            "H4": mt5.TIMEFRAME_H4,
            "D1": mt5.TIMEFRAME_D1,
            "W1": mt5.TIMEFRAME_W1,
            "MN1": mt5.TIMEFRAME_MN1
        }
        timeframe = tf_map.get(timeframe_str, mt5.TIMEFRAME_H4)
        
        if not mt5.symbol_select(symbol, True):
            raise HTTPException(status_code=404, detail=f"Symbol {symbol} not found")
        
        rates = mt5.copy_rates_from_pos(symbol, timeframe, 0, count)
        if rates is None:
            raise HTTPException(status_code=500, detail="Failed to get rates")
        
        rates_list = []
        for rate in rates:
            rates_list.append({
                "time": int(rate[0]),
                "open": float(rate[1]),
                "high": float(rate[2]),
                "low": float(rate[3]),
                "close": float(rate[4]),
                "tick_volume": int(rate[5]),
                "volume": int(rate[5])
            })
        
        return {"success": True, "rates": rates_list}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[ERROR] Error getting rates: {e}")
        raise HTTPException(status_code=500, detail=str(e))

# Get symbol info
@app.post("/mt5/symbol_info")
async def get_symbol_info(request: SymbolRequest):
    """Get symbol information"""
    if not MT5_AVAILABLE:
        raise HTTPException(status_code=500, detail="MetaTrader5 module not available")
    
    if not _mt5_connected:
        raise HTTPException(status_code=400, detail="MT5 not connected")
    
    try:
        # Select symbol
        if not mt5.symbol_select(request.symbol, True):
            raise HTTPException(status_code=404, detail=f"Symbol {request.symbol} not found")
        
        symbol_info = mt5.symbol_info(request.symbol)
        if not symbol_info:
            raise HTTPException(status_code=404, detail=f"Failed to get info for {request.symbol}")
        
        tick = mt5.symbol_info_tick(request.symbol)
        
        return {
            "success": True,
            "symbol": symbol_info.name,
            "digits": symbol_info.digits,
            "point": float(symbol_info.point),
            "volume_min": symbol_info.volume_min,
            "volume_max": symbol_info.volume_max,
            "volume_step": symbol_info.volume_step,
            "trade_tick_value": float(symbol_info.trade_tick_value),
            "trade_tick_size": float(symbol_info.trade_tick_size),
            "trade_contract_size": float(symbol_info.trade_contract_size),
            "trade_mode": symbol_info.trade_mode,
            "visible": symbol_info.visible,
            "bid": float(tick.bid) if tick else 0,
            "ask": float(tick.ask) if tick else 0
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[ERROR] Error getting symbol info: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/mt5/arming")
async def set_arming(request: ArmRequest):
    """Allow orders on a demo account for ARM_TTL_SECONDS, or forbid them at once."""
    global _demo_armed_until
    if not request.armed:
        _demo_armed_until = 0.0
        return {"success": True, "armed": False}
    if not DRY_RUN:
        return {"success": True, "armed": True, "real_allowed": True}
    if not MT5_AVAILABLE or not _mt5_connected:
        return {"success": False, "armed": False, "error": "MT5 not connected"}
    info = mt5.account_info()
    if info is None or info.trade_mode != mt5.ACCOUNT_TRADE_MODE_DEMO:
        _demo_armed_until = 0.0
        logger.warning("[SAFETY] Arming refused: not a demo account")
        return {
            "success": False,
            "armed": False,
            "error": "Not a demo account: real orders need DRY_RUN=false in secrets.env",
        }
    _demo_armed_until = time.time() + ARM_TTL_SECONDS
    return {"success": True, "armed": True, "trade_mode": "demo", "ttl_seconds": ARM_TTL_SECONDS}


# Send order
@app.post("/mt5/order_send")
async def send_order(request: MT5OrderRequest):
    """Send an order to MT5"""
    _check_entry(request.volume, request.sl)
    if _orders_blocked():
        return _dry_run_response(f"{request.order_type} {request.volume} {request.symbol} SL={request.sl}")

    if not MT5_AVAILABLE:
        raise HTTPException(status_code=500, detail="MetaTrader5 module not available")
    
    if not _mt5_connected:
        raise HTTPException(status_code=400, detail="MT5 not connected")
    
    logger.info("=" * 80)
    logger.info(f"📤 MT5 BRIDGE: Order request received")
    logger.info(f"   Symbol: {request.symbol}")
    logger.info(f"   Type: {request.order_type}")
    logger.info(f"   Volume: {request.volume}")
    logger.info("=" * 80)
    
    try:
        # Enable symbol
        if not mt5.symbol_select(request.symbol, True):
            raise HTTPException(status_code=400, detail=f"Failed to enable symbol {request.symbol}")
        
        # Get symbol info
        symbol_info = mt5.symbol_info(request.symbol)
        if not symbol_info:
            raise HTTPException(status_code=404, detail=f"Symbol {request.symbol} not found")
        
        # Get current tick
        tick = mt5.symbol_info_tick(request.symbol)
        if not tick:
            raise HTTPException(status_code=500, detail=f"Failed to get tick for {request.symbol}")
        
        # Determine order type
        order_type_map = {
            'BUY': mt5.ORDER_TYPE_BUY,
            'SELL': mt5.ORDER_TYPE_SELL
        }
        
        if request.order_type not in order_type_map:
            raise HTTPException(status_code=400, detail=f"Invalid order type: {request.order_type}")
        
        # Determine price
        if request.price is None or request.price == 0:
            price = tick.ask if request.order_type == 'BUY' else tick.bid
        else:
            price = request.price
        
        # Determine filling mode
        filling_mode = _filling_mode(symbol_info)
        
        # Prepare request
        mt5_request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": request.symbol,
            "volume": request.volume,
            "type": order_type_map[request.order_type],
            "price": price,
            "deviation": request.deviation,
            "magic": request.magic,
            "comment": request.comment,
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": filling_mode,
        }
        
        if request.sl:
            mt5_request["sl"] = request.sl
        if request.tp:
            mt5_request["tp"] = request.tp
        
        logger.info(f"📦 Sending order to MT5: {mt5_request}")
        
        # Send order
        result = mt5.order_send(mt5_request)
        
        if result is None:
            error = mt5.last_error()
            logger.error(f"❌ Order send returned None: {error}")
            raise HTTPException(status_code=500, detail=f"Order failed: {error}")
        
        retcode = result.retcode if hasattr(result, 'retcode') else result.get("retcode", -1)
        
        # DONE_PARTIAL: a position is open, so it must be reported, not called a failure.
        if retcode not in (mt5.TRADE_RETCODE_DONE, mt5.TRADE_RETCODE_DONE_PARTIAL):
            error_msg = result.comment if hasattr(result, 'comment') else 'Unknown error'
            logger.error(f"[ERROR] Order failed: retcode={retcode}, error={error_msg}")
            raise HTTPException(status_code=400, detail=f"Order failed: {error_msg} (retcode: {retcode})")
        
        logger.info(f"[OK] Order executed successfully: ticket={result.order}")
        
        return {
            "success": True,
            "order": result.order if hasattr(result, 'order') else 0,
            "deal": result.deal if hasattr(result, 'deal') else 0,
            "volume": float(result.volume) if hasattr(result, 'volume') else 0.0,
            "price": float(result.price) if hasattr(result, 'price') else 0.0,
            "retcode": retcode,
            "comment": result.comment if hasattr(result, 'comment') else ""
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[ERROR] Error sending order: {e}")
        import traceback
        logger.error(traceback.format_exc())
        raise HTTPException(status_code=500, detail=str(e))

# Trade endpoint (simplified for live trading)
@app.post("/mt5/trade")
async def place_trade(request: Dict[str, Any]):
    """Simplified trade endpoint for live trading scripts"""
    _check_entry(request.get('lot_size', 0.01), request.get('sl'))
    if _orders_blocked():
        return _dry_run_response(
            f"{request.get('type', 'BUY')} {request.get('lot_size', 0.01)} {request.get('symbol')} SL={request.get('sl')}"
        )

    if not MT5_AVAILABLE:
        raise HTTPException(status_code=500, detail="MetaTrader5 module not available")
    
    if not _mt5_connected:
        raise HTTPException(status_code=400, detail="MT5 not connected")
    
    try:
        symbol = request.get('symbol')
        order_type = request.get('type', 'BUY')
        lot_size = request.get('lot_size', 0.01)
        sl = request.get('sl')
        tp = request.get('tp')
        comment = request.get('comment', 'VP_FTMO')
        
        if not symbol:
            raise HTTPException(status_code=400, detail="Symbol required")
        
        # Enable symbol
        if not mt5.symbol_select(symbol, True):
            raise HTTPException(status_code=400, detail=f"Failed to enable symbol {symbol}")
        
        # Get tick
        tick = mt5.symbol_info_tick(symbol)
        if not tick:
            raise HTTPException(status_code=500, detail="Failed to get tick")
        
        symbol_info = mt5.symbol_info(symbol)
        if not symbol_info:
            raise HTTPException(status_code=404, detail=f"Symbol {symbol} not found")
        
        # Price
        price = tick.ask if order_type == 'BUY' else tick.bid
        
        # Order type
        mt5_type = mt5.ORDER_TYPE_BUY if order_type == 'BUY' else mt5.ORDER_TYPE_SELL
        
        # Filling mode
        filling_mode = _filling_mode(symbol_info)
        
        mt5_request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": symbol,
            "volume": lot_size,
            "type": mt5_type,
            "price": price,
            "deviation": 20,
            "magic": 123456,
            "comment": comment,
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": filling_mode,
        }
        
        if sl:
            mt5_request["sl"] = sl
        if tp:
            mt5_request["tp"] = tp
        
        logger.info(f"[TRADE] {symbol} {order_type} {lot_size} lots @ {price:.5f}")
        
        result = mt5.order_send(mt5_request)
        
        if result is None:
            error = mt5.last_error()
            logger.error(f"Trade failed: {error}")
            raise HTTPException(status_code=400, detail=f"Trade rejected: {str(error)}")

        if result.retcode not in (mt5.TRADE_RETCODE_DONE, mt5.TRADE_RETCODE_DONE_PARTIAL):
            logger.error(f"Trade failed: {result.comment}")
            raise HTTPException(status_code=400, detail=f"Trade rejected: {result.comment} (retcode={result.retcode})")

        logger.info(f"[OK] Trade executed: ticket={result.order}")
        return {
            "success": True,
            "order": result.order,
            "deal": result.deal,
            "price": price
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Trade error: {e}")
        raise HTTPException(status_code=400, detail=f"Trade rejected: {str(e)}")

# Get positions
def _positions_or_error(symbol: Optional[str] = None):
    """mt5.positions_get, or an error text: MT5 returns None on error, and an error is not 'no position'
    (the backend's risk checks would see zero exposure). None with last_error() == RES_S_OK means none open."""
    positions = mt5.positions_get(symbol=symbol) if symbol else mt5.positions_get()
    if positions is None:
        error = mt5.last_error()
        if error[0] != mt5.RES_S_OK:
            logger.error(f"[ERROR] positions_get failed: {error}")
            return None, f"positions_get failed: {error}"
    return positions or (), None


@app.get("/mt5/positions")
async def get_positions():
    """Get all open positions"""
    if not MT5_AVAILABLE:
        raise HTTPException(status_code=500, detail="MetaTrader5 module not available")

    if not _mt5_connected:
        raise HTTPException(status_code=400, detail="MT5 not connected")

    try:
        positions, error = _positions_or_error()
        if error:
            return {"success": False, "error": error, "positions": []}

        positions_list = []
        for pos in positions:
            positions_list.append({
                "ticket": pos.ticket,
                "symbol": pos.symbol,
                "type": "BUY" if pos.type == mt5.ORDER_TYPE_BUY else "SELL",
                "volume": pos.volume,
                "price_open": pos.price_open,
                "price_current": pos.price_current,
                "sl": pos.sl,
                "tp": pos.tp,
                "profit": pos.profit,
                "comment": pos.comment
            })
        
        return {"success": True, "positions": positions_list}
    except Exception as e:
        logger.error(f"[ERROR] Error getting positions: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/mt5/positions_get")
async def get_positions_filtered(request: Optional[SymbolRequest] = None):
    """Get positions, optionally filtered by symbol"""
    if not MT5_AVAILABLE:
        raise HTTPException(status_code=500, detail="MetaTrader5 module not available")
    
    if not _mt5_connected:
        raise HTTPException(status_code=400, detail="MT5 not connected")
    
    try:
        symbol = request.symbol if request and hasattr(request, 'symbol') and request.symbol else None
        positions, error = _positions_or_error(symbol)
        if error:
            return {"success": False, "error": error, "positions": []}
        
        positions_list = []
        for pos in positions:
            positions_list.append({
                "ticket": pos.ticket,
                "symbol": pos.symbol,
                "type": pos.type,  # Keep as MT5 type constant
                "volume": pos.volume,
                "price_open": pos.price_open,
                "price_current": pos.price_current,
                "sl": pos.sl,
                "tp": pos.tp,
                "profit": pos.profit,
                "comment": pos.comment
            })
        
        return {"success": True, "positions": positions_list}
    except Exception as e:
        logger.error(f"[ERROR] Error getting positions: {e}")
        raise HTTPException(status_code=500, detail=str(e))

# Close position
@app.post("/mt5/close_position")
async def close_position(request: ClosePositionRequest):
    """Close an open position by ticket"""
    if _orders_blocked():
        return _dry_run_response(f"close position {request.ticket}")

    if not MT5_AVAILABLE:
        raise HTTPException(status_code=500, detail="MetaTrader5 module not available")
    
    if not _mt5_connected:
        raise HTTPException(status_code=400, detail="MT5 not connected")
    
    logger.info("=" * 80)
    logger.info(f"🔄 MT5 BRIDGE: Close position request received")
    logger.info(f"   Ticket: {request.ticket}")
    logger.info("=" * 80)
    
    try:
        # Get position information
        positions = mt5.positions_get(ticket=request.ticket)
        if not positions or len(positions) == 0:
            raise HTTPException(status_code=404, detail=f"Position {request.ticket} not found")
        
        position = positions[0]
        symbol = position.symbol
        volume = position.volume
        position_type = position.type  # 0=BUY, 1=SELL
        
        logger.info(f"[INFO] Found position: {symbol} {volume} lots")
        
        # Get current price
        tick = mt5.symbol_info_tick(symbol)
        if not tick:
            raise HTTPException(status_code=500, detail=f"Failed to get tick for {symbol}")
        
        # Determine close type and price
        if position_type == mt5.ORDER_TYPE_BUY:
            close_type = mt5.ORDER_TYPE_SELL
            close_price = tick.bid
        else:  # SELL
            close_type = mt5.ORDER_TYPE_BUY
            close_price = tick.ask
        
        # Create close request
        close_request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "position": request.ticket,
            "symbol": symbol,
            "volume": volume,
            "type": close_type,
            "price": close_price,
            "deviation": 20,
            "magic": 0,
            "comment": "Auto-close by bridge",
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": _filling_mode(mt5.symbol_info(symbol)),
        }
        
        logger.info(f"[INFO] Sending close order...")
        logger.info(f"   Symbol: {symbol}")
        logger.info(f"   Volume: {volume}")
        logger.info(f"   Type: {'SELL' if close_type == mt5.ORDER_TYPE_SELL else 'BUY'}")
        logger.info(f"   Price: {close_price}")
        
        # Send order
        result = mt5.order_send(close_request)
        
        if result is None:
            error = mt5.last_error()
            logger.error(f"[ERROR] order_send returned None, error: {error}")
            raise HTTPException(status_code=500, detail=f"MT5 error: {error}")
        
        logger.info(f"[INFO] MT5 response received:")
        logger.info(f"   Return code: {result.retcode}")
        logger.info(f"   Comment: {result.comment}")
        
        if result.retcode != mt5.TRADE_RETCODE_DONE:
            logger.error(f"[ERROR] Failed to close position: {result.comment}")
            raise HTTPException(
                status_code=400,
                detail=f"Failed to close position: {result.comment} (code: {result.retcode})"
            )
        
        logger.info("=" * 80)
        logger.info(f"✅ MT5 BRIDGE: Position {request.ticket} closed successfully")
        logger.info(f"   Order: {result.order}")
        logger.info(f"   Deal: {result.deal if hasattr(result, 'deal') else 'N/A'}")
        logger.info(f"   Close price: {close_price}")
        logger.info("=" * 80)
        
        return {
            "success": True,
            "ticket": request.ticket,
            "order": result.order,
            "deal": result.deal if hasattr(result, 'deal') else None,
            "close_price": float(close_price),
            "volume": float(volume),
            "comment": result.comment
        }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[ERROR] Error closing position: {e}")
        import traceback
        logger.error(traceback.format_exc())
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/mt5/modify_position")
async def modify_position(request: ModifyPositionRequest):
    """Modify SL/TP of an open position (used by trailing SL logic)."""
    if _orders_blocked():
        return _dry_run_response(f"modify position {request.ticket} SL={request.sl} TP={request.tp}")

    if not MT5_AVAILABLE:
        raise HTTPException(status_code=500, detail="MetaTrader5 module not available")
    if not _mt5_connected:
        raise HTTPException(status_code=400, detail="MT5 not connected")

    ticket = request.ticket
    logger.info(f"🔧 MT5 BRIDGE: modify_position #{ticket} SL={request.sl} TP={request.tp}")

    try:
        # Retrieve position to get its symbol (required by TRADE_ACTION_SLTP)
        positions = mt5.positions_get(ticket=ticket)
        if not positions:
            raise HTTPException(status_code=404, detail=f"Position {ticket} not found")

        symbol = positions[0].symbol
        modify_req = {
            "action":   mt5.TRADE_ACTION_SLTP,
            "position": ticket,
            "symbol":   symbol,
            # 0 means "remove the level" for MT5: a caller sending only SL must keep its TP.
            "sl":       request.sl or positions[0].sl,
            "tp":       request.tp or positions[0].tp,
        }
        result = mt5.order_send(modify_req)
        if result is None:
            error = mt5.last_error()
            logger.error(f"[ERROR] modify_position #{ticket}: order_send returned None — {error}")
            return {"success": False, "error": str(error)}

        if result.retcode == mt5.TRADE_RETCODE_DONE:
            logger.info(f"✅ MT5 BRIDGE: position #{ticket} SL/TP modifié — {result.comment}")
            return {"success": True, "ticket": ticket, "retcode": result.retcode}

        logger.warning(f"[WARN] modify_position #{ticket}: retcode={result.retcode} {result.comment}")
        return {"success": False, "error": result.comment, "retcode": result.retcode}

    except HTTPException:
        raise
    except Exception as exc:
        logger.error(f"[ERROR] modify_position #{ticket}: {exc}")
        return {"success": False, "error": str(exc)}


# ============== ORDER FLOW ENDPOINTS ==============

@app.post("/get_ticks")
async def get_ticks(request: dict):
    """
    Récupère les ticks pour calcul Order Flow
    """
    if not MT5_AVAILABLE:
        return {"success": False, "error": "MetaTrader5 module not available"}
    
    if not _mt5_connected:
        return {"success": False, "error": "MT5 not connected"}
    
    try:
        symbol = request.get('symbol')
        timeframe_str = request.get('timeframe', 'M15')
        bars = request.get('bars', 5)
        
        # Convertir timeframe
        tf_map = {
            'M1': mt5.TIMEFRAME_M1, 'M5': mt5.TIMEFRAME_M5,
            'M15': mt5.TIMEFRAME_M15, 'M30': mt5.TIMEFRAME_M30,
            'H1': mt5.TIMEFRAME_H1, 'H4': mt5.TIMEFRAME_H4
        }
        timeframe = tf_map.get(timeframe_str, mt5.TIMEFRAME_M15)
        
        # Récupérer bougies pour avoir time range
        rates = mt5.copy_rates_from_pos(symbol, timeframe, 0, bars)
        if rates is None or len(rates) == 0:
            return {"success": False, "error": "No rates data"}
        
        from_time = int(rates[0]['time'])
        to_time = int(rates[-1]['time']) + 3600  # +1h buffer
        
        # Récupérer ticks
        ticks = mt5.copy_ticks_range(symbol, from_time, to_time, mt5.COPY_TICKS_ALL)
        
        if ticks is None or len(ticks) == 0:
            return {"success": False, "error": "No ticks available"}
        
        # Formatter ticks
        ticks_list = []
        for tick in ticks:
            ticks_list.append({
                'time': int(tick['time']),
                'bid': float(tick['bid']),
                'ask': float(tick['ask']),
                'last': float(tick['last']),
                'volume': int(tick['volume']),
                'flags': int(tick['flags'])
            })
        
        logger.info(f"📊 Fetched {len(ticks_list)} ticks for {symbol} ({timeframe_str}, {bars} bars)")
        
        return {
            "success": True,
            "ticks": ticks_list,
            "total_ticks": len(ticks_list),
            "from_time": from_time,
            "to_time": to_time
        }
        
    except Exception as e:
        logger.error(f"[ERROR] Error getting ticks: {e}")
        return {"success": False, "error": str(e)}


@app.post("/get_positions")
async def get_positions(request: dict):
    """
    Recupere positions ouvertes MT5 pour correlation manager
    """
    if not MT5_AVAILABLE:
        return {"success": False, "error": "MetaTrader5 module not available", "positions": [], "count": 0}
    
    if not _mt5_connected:
        return {"success": False, "error": "MT5 not connected", "positions": [], "count": 0}
    
    try:
        positions, error = _positions_or_error()
        if error:
            return {"success": False, "error": error, "positions": [], "count": 0}
        
        positions_list = []
        for pos in positions:
            positions_list.append({
                'ticket': pos.ticket,
                'symbol': pos.symbol,
                'type': pos.type,  # 0=BUY, 1=SELL
                'volume': float(pos.volume),
                'price_open': float(pos.price_open),
                'price_current': float(pos.price_current),
                'sl': float(pos.sl),
                'tp': float(pos.tp),
                'profit': float(pos.profit),
                'time': int(pos.time),
                'swap': float(pos.swap),
                'commission': float(getattr(pos, 'commission', 0.0)),
                'magic': int(getattr(pos, 'magic', 0)),
                'comment': str(getattr(pos, 'comment', '')),
            })
        
        logger.info(f"[OK] Retrieved {len(positions_list)} open positions")
        
        return {
            "success": True,
            "positions": positions_list,
            "count": len(positions_list)
        }
        
    except Exception as e:
        logger.error(f"[ERROR] Error getting positions: {e}")
        return {"success": False, "error": str(e), "positions": [], "count": 0}


@app.post("/get_symbol_info")
async def get_symbol_info(request: dict):
    """
    Récupère infos symbole pour calculs (point, tick_size, etc.)
    """
    if not MT5_AVAILABLE:
        return {"success": False, "error": "MetaTrader5 module not available"}
    
    if not _mt5_connected:
        return {"success": False, "error": "MT5 not connected"}
    
    try:
        symbol = request.get('symbol')
        info = mt5.symbol_info(symbol)
        
        if info is None:
            return {"success": False, "error": "Symbol not found"}
        
        return {
            "success": True,
            "symbol": symbol,
            "point": float(info.point),
            "digits": int(info.digits),
            "trade_contract_size": float(info.trade_contract_size),
            "volume_min": float(info.volume_min),
            "volume_max": float(info.volume_max),
            "volume_step": float(info.volume_step),
            "spread": int(info.spread)
        }
        
    except Exception as e:
        logger.error(f"[ERROR] Error getting symbol info: {e}")
        return {"success": False, "error": str(e)}


# ============== DEAL HISTORY ENDPOINT ==============

@app.post("/mt5/history_deals")
async def get_history_deals(request: dict):
    """
    Retrieve deal history for a specific position ticket.
    Used to determine how a trade was closed (SL, TP, manual).
    """
    if not MT5_AVAILABLE:
        return {"success": False, "error": "MetaTrader5 module not available"}
    
    if not _mt5_connected:
        return {"success": False, "error": "MT5 not connected"}
    
    try:
        position_ticket = request.get("position_ticket")
        hours_back = request.get("hours_back", 48)
        
        from datetime import datetime, timedelta, timezone
        
        # Search in recent history
        date_from = datetime.now(timezone.utc) - timedelta(hours=hours_back)
        date_to = datetime.now(timezone.utc) + timedelta(hours=1)
        
        # Get deals for this position
        if position_ticket:
            deals = mt5.history_deals_get(position=int(position_ticket))
        else:
            deals = mt5.history_deals_get(date_from, date_to)
        
        if deals is None or len(deals) == 0:
            return {"success": True, "deals": [], "count": 0}
        
        deals_list = []
        for deal in deals:
            deal_data = {
                "ticket": int(deal.ticket),
                "order": int(deal.order),
                "time": int(deal.time),
                "type": int(deal.type),
                "entry": int(deal.entry),  # 0=IN, 1=OUT, 2=INOUT, 3=OUT_BY
                "position_id": int(deal.position_id),
                "symbol": str(deal.symbol),
                "volume": float(deal.volume),
                "price": float(deal.price),
                "profit": float(deal.profit),
                "swap": float(deal.swap),
                "commission": float(deal.commission),
                "fee": float(getattr(deal, 'fee', 0.0)),
                "comment": str(deal.comment),
                "magic": int(deal.magic),
                "reason": int(deal.reason),  # 0=CLIENT, 1=MOBILE, 2=WEB, 3=EXPERT, 4=SL, 5=TP, 6=SO
                "external_id": str(getattr(deal, 'external_id', '')),
            }
            deals_list.append(deal_data)
        
        logger.info(f"[OK] Retrieved {len(deals_list)} deals" + 
                     (f" for position {position_ticket}" if position_ticket else ""))
        
        return {
            "success": True,
            "deals": deals_list,
            "count": len(deals_list)
        }
        
    except Exception as e:
        logger.error(f"[ERROR] Error getting deal history: {e}")
        import traceback
        logger.error(traceback.format_exc())
        return {"success": False, "error": str(e), "deals": [], "count": 0}


@app.get("/mt5/history_deals/{position_ticket}")
async def get_history_deals_by_ticket(position_ticket: int):
    """
    GET version: Retrieve deal history for a specific position ticket.
    """
    return await get_history_deals({"position_ticket": position_ticket})


if __name__ == "__main__":
    print("=" * 80)
    print("  MT5 BRIDGE SERVICE")
    print("  Provides MT5 access to Docker containers")
    print("=" * 80)
    print()
    
    if not MT5_AVAILABLE:
        print("[ERROR] MetaTrader5 module not found!")
        print("   Install it with: pip install MetaTrader5")
        print()
        sys.exit(1)
    
    print("[OK] MetaTrader5 module loaded")
    
    # Try to auto-connect if credentials are available
    if _mt5_credentials.get("account") and _mt5_credentials.get("password"):
        print()
        print("=" * 80)
        print("  AUTO-CONNECTION ATTEMPT")
        print("=" * 80)
        print()
        auto_connect_mt5()
        print()
    else:
        print()
        print("[INFO] No auto-connect credentials found")
        print("   Set MT5_LOGIN, MT5_PASSWORD, and MT5_SERVER in secrets.env")
        print("   Or connect manually via /mt5/connect endpoint")
        print()
    
    print("[START] Starting bridge service on http://localhost:5000")
    print()
    print("   The Docker backend will connect to this service")
    if _mt5_connected:
        print("   [OK] MT5 is connected and ready")
    else:
        print("   [WARNING] MT5 is not connected - use /mt5/connect to connect")
    print()
    print("=" * 80)
    
    # Run the service
    uvicorn.run(app, host="127.0.0.1", port=5000, log_level="info")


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
from pydantic import BaseModel
from typing import Optional, Dict, Any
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
    allow_origins=["*"],
    allow_credentials=True,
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

# Global MT5 connection state
_mt5_connected = False
_mt5_credentials = {
    "account": os.getenv("MT5_LOGIN"),
    "password": os.getenv("MT5_PASSWORD"),
    "server": os.getenv("MT5_SERVER", "FTMO-Demo")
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
    order_type: str  # 'BUY' or 'SELL'
    volume: float
    price: Optional[float] = None
    sl: Optional[float] = None
    tp: Optional[float] = None
    deviation: int = 10
    magic: int = 1234
    comment: str = "MT5 Bridge"

class SymbolRequest(BaseModel):
    symbol: str

# Health check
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
        except:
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
    
    try:
        # Initialize MT5
        if not mt5.initialize(login=request.account, password=request.password, server=request.server):
            error = mt5.last_error()
            logger.error(f"[ERROR] MT5 initialization failed: {error}")
            raise HTTPException(status_code=500, detail=f"MT5 initialization failed: {error}")
        
        # Get account info
        account_info = mt5.account_info()
        if not account_info:
            mt5.shutdown()
            raise HTTPException(status_code=500, detail="Failed to get account info")
        
        # Store credentials
        _mt5_credentials["account"] = str(request.account)
        _mt5_credentials["password"] = request.password
        _mt5_credentials["server"] = request.server
        _mt5_connected = True
        
        logger.info("[OK] MT5 connected successfully")
        logger.info(f"   Account: {account_info.login}")
        logger.info(f"   Balance: {account_info.balance}")
        
        return {
            "success": True,
            "account": account_info.login,
            "server": account_info.server,
            "balance": float(account_info.balance),
            "equity": float(account_info.equity),
            "margin_free": float(account_info.margin_free),
            "currency": account_info.currency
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
    """Get current MT5 account information"""
    global _mt5_connected
    
    if not MT5_AVAILABLE:
        raise HTTPException(status_code=500, detail="MetaTrader5 module not available")
    
    # Auto-reconnect if not connected but credentials are available
    if not _mt5_connected and _mt5_credentials.get("account") and _mt5_credentials.get("password"):
        logger.info("[INFO] Auto-reconnecting to MT5...")
        try:
            if mt5.initialize(login=int(_mt5_credentials["account"]), 
                            password=_mt5_credentials["password"], 
                            server=_mt5_credentials["server"]):
                account_info_check = mt5.account_info()
                if account_info_check:
                    _mt5_connected = True
                    logger.info("[OK] Auto-reconnected to MT5 successfully")
                else:
                    logger.error("[ERROR] Auto-reconnect failed: account_info is None")
            else:
                error = mt5.last_error()
                logger.error(f"[ERROR] Auto-reconnect failed: {error}")
        except Exception as e:
            logger.error(f"[ERROR] Auto-reconnect exception: {e}")
    
    if not _mt5_connected:
        raise HTTPException(status_code=400, detail="MT5 not connected")
    
    try:
        account_info = mt5.account_info()
        if not account_info:
            # Try to reconnect
            _mt5_connected = False
            if _mt5_credentials.get("account") and _mt5_credentials.get("password"):
                logger.warning("[WARNING] account_info is None, attempting reconnect...")
                if mt5.initialize(login=int(_mt5_credentials["account"]), 
                                password=_mt5_credentials["password"], 
                                server=_mt5_credentials["server"]):
                    account_info = mt5.account_info()
                    if account_info:
                        _mt5_connected = True
                    else:
                        raise HTTPException(status_code=500, detail="Failed to reconnect to MT5")
                else:
                    raise HTTPException(status_code=500, detail=f"Failed to reconnect: {mt5.last_error()}")
            else:
                raise HTTPException(status_code=500, detail="Failed to get account info")
        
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
        count = request.get("count", 100)
        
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
            "volume_min": symbol_info.volume_min,
            "volume_max": symbol_info.volume_max,
            "volume_step": symbol_info.volume_step,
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

# Send order
@app.post("/mt5/order_send")
async def send_order(request: MT5OrderRequest):
    """Send an order to MT5"""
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
        filling_mode = mt5.ORDER_FILLING_IOC
        if symbol_info.filling_mode & mt5.ORDER_FILLING_IOC:
            filling_mode = mt5.ORDER_FILLING_IOC
        elif symbol_info.filling_mode & mt5.ORDER_FILLING_FOK:
            filling_mode = mt5.ORDER_FILLING_FOK
        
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
        
        if retcode != mt5.TRADE_RETCODE_DONE:
            error_msg = result.comment if hasattr(result, 'comment') else 'Unknown error'
            logger.error(f"[ERROR] Order failed: retcode={retcode}, error={error_msg}")
            raise HTTPException(status_code=400, detail=f"Order failed: {error_msg} (retcode: {retcode})")
        
        logger.info(f"[OK] Order executed successfully: ticket={result.order}")
        
        return {
            "success": True,
            "order": result.order if hasattr(result, 'order') else 0,
            "deal": result.deal if hasattr(result, 'deal') else 0,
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

# Get positions
@app.get("/mt5/positions")
async def get_positions():
    """Get all open positions"""
    if not MT5_AVAILABLE:
        raise HTTPException(status_code=500, detail="MetaTrader5 module not available")
    
    if not _mt5_connected:
        raise HTTPException(status_code=400, detail="MT5 not connected")
    
    try:
        positions = mt5.positions_get()
        if positions is None:
            return {"success": True, "positions": []}
        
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
        positions = mt5.positions_get(symbol=symbol) if symbol else mt5.positions_get()
        if positions is None:
            return {"success": True, "positions": []}
        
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
        print("   ✅ MT5 is connected and ready")
    else:
        print("   ⚠️  MT5 is not connected - use /mt5/connect to connect")
    print()
    print("=" * 80)
    
    # Run the service
    uvicorn.run(app, host="0.0.0.0", port=5000, log_level="info")


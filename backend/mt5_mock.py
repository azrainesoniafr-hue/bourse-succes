"""
Mock MetaTrader5 module for development and testing
This allows the system to run without actual MT5 connection
"""
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import Optional, Tuple, List, Dict, Any
import os

# Constants — must match real MetaTrader5 module values
TIMEFRAME_M1 = 1
TIMEFRAME_M5 = 5
TIMEFRAME_M15 = 15
TIMEFRAME_M30 = 30
TIMEFRAME_H1 = 16385
TIMEFRAME_H4 = 16388
TIMEFRAME_D1 = 16408

ORDER_TYPE_BUY = 0
ORDER_TYPE_SELL = 1

TRADE_ACTION_DEAL = 1

# Internal mapping: MT5 timeframe constant  ->  minutes per candle
_TF_TO_MINUTES = {
    TIMEFRAME_M1: 1,
    TIMEFRAME_M5: 5,
    TIMEFRAME_M15: 15,
    TIMEFRAME_M30: 30,
    TIMEFRAME_H1: 60,
    TIMEFRAME_H4: 240,
    TIMEFRAME_D1: 1440,
    # Also accept plain-minute values for backwards-compatibility
    1: 1, 5: 5, 15: 15, 30: 30, 60: 60, 240: 240, 1440: 1440,
}

class MT5MockState:
    """Global state for mock MT5"""
    connected = False
    
    # Helper function to safely get MT5_LOGIN as int
    @staticmethod
    def _get_default_login():
        login_str = os.getenv('MT5_LOGIN', '1520980948')
        # Handle empty string from .env file
        if not login_str or login_str.strip() == '':
            return 1520980948  # Default demo account
        try:
            return int(login_str)
        except ValueError:
            return 1520980948  # Fallback if invalid
    
    account_info = {
        "balance": 10000.0,  # Default balance for FTMO accounts
        "equity": 10000.0,
        "profit": 0.0,
        "margin": 0.0,
        "margin_free": 10000.0,
        "account": None,  # Will be set in __init__ or initialize()
        "server": os.getenv('MT5_SERVER', 'FTMO-Demo') or 'FTMO-Demo'
    }
    positions = []
    orders = []

# Initialize account on module load
_state = MT5MockState()
_state.account_info["account"] = _state._get_default_login()

def initialize(login: Optional[int] = None, password: Optional[str] = None, server: Optional[str] = None) -> bool:
    """Initialize MT5 connection (mock)"""
    _state.connected = True
    if login:
        _state.account_info["account"] = login
    
    # FTMO accounts typically have 50k or 100k balance
    # Set default balance based on account type
    if server and "FTMO" in server.upper():
        _state.account_info["balance"] = 10000.0
        _state.account_info["equity"] = 10000.0
        _state.account_info["margin_free"] = 10000.0
    
    if server:
        _state.account_info["server"] = server
    
    # Try to get real balance from MT5 if available
    try:
        import os
        USE_REAL_MT5 = os.getenv('USE_REAL_MT5', 'false').lower() == 'true'
        if USE_REAL_MT5 and login and password and server:
            try:
                import MetaTrader5 as mt5
                if mt5.initialize() and mt5.login(login, password=password, server=server):
                    account_info = mt5.account_info()
                    if account_info:
                        _state.account_info["balance"] = float(account_info.balance)
                        _state.account_info["equity"] = float(account_info.equity)
                        _state.account_info["margin"] = float(account_info.margin)
                        _state.account_info["margin_free"] = float(account_info.margin_free)
                        _state.account_info["profit"] = float(account_info.profit)
                        mt5.shutdown()
            except:
                pass  # Fallback to mock if real MT5 fails
    except:
        pass  # If MT5 not available, use mock
    
    return True

def shutdown():
    """Shutdown MT5 connection"""
    _state.connected = False

def login(login: int, password: str, server: str) -> bool:
    """Login to MT5 account"""
    return initialize(login, password, server)

def account_info() -> Optional[Dict[str, Any]]:
    """Get account information"""
    if not _state.connected:
        return None
    
    class AccountInfo:
        def __init__(self, info_dict):
            for key, value in info_dict.items():
                setattr(self, key, value)
        
        def _asdict(self):
            return {k: v for k, v in self.__dict__.items() if not k.startswith('_')}
    
    return AccountInfo(_state.account_info)

# Store cached data for consistency across calls
_cached_data = {}

# Reference date for consistent timestamp generation (fixed point in time)
_REFERENCE_DATE = datetime(2024, 1, 1, 0, 0, 0)

def copy_rates_from_pos(symbol: str, timeframe: int, start_pos: int, count: int) -> Optional[np.ndarray]:
    """Generate mock OHLC data with consistent seed for reproducibility
    
    IMPORTANT: Uses fixed reference date and deterministic random generation
    to ensure identical results across multiple runs.
    """
    if not _state.connected:
        return None
    
    # Resolve timeframe constant to minutes for timestamp math
    tf_minutes = _TF_TO_MINUTES.get(timeframe, 60)  # default to H1
    
    # Use a consistent seed based on symbol and timeframe for reproducibility
    cache_key = f"{symbol}_{timeframe}_{start_pos}_{count}"
    if cache_key in _cached_data:
        return _cached_data[cache_key]
    
    # Generate realistic-looking price data
    base_price = {
        "EURUSD": 1.1000,
        "GBPUSD": 1.2800,
        "USDJPY": 145.50,
        "GBPJPY": 186.24,
        "EURJPY": 160.00,
        "XAUUSD": 2050.00,
        "XAGUSD": 23.50,
        "US30": 38000.00,
        "US30.cash": 38000.00,
        "US100.cash": 15500.00,
        "US500.cash": 4750.00,
        "AUDUSD": 0.6500,
        "USDCAD": 1.3500,
        "USDCHF": 0.9000,
        "NZDUSD": 0.6000,
        "AUDJPY": 94.50,
        "EURGBP": 0.8600,
        "GBPCHF": 1.1300,
        "EURCHF": 0.9700,
    }.get(symbol, 1.0)
    
    # If symbol not found, try to get a reasonable price based on symbol pattern
    if base_price == 1.0:
        if "XAG" in symbol or "SILVER" in symbol.upper():
            base_price = 23.50
        elif "XAU" in symbol or "GOLD" in symbol.upper():
            base_price = 2050.00
        elif "US100" in symbol or "NAS100" in symbol.upper():
            base_price = 15500.00
        elif "US30" in symbol or "DOW" in symbol.upper():
            base_price = 38000.00
        elif "US500" in symbol or "SPX500" in symbol.upper():
            base_price = 4750.00
        elif "JPY" in symbol:
            base_price = 150.00
        elif "USD" in symbol:
            base_price = 1.1000
    
    # Create timestamp array using FIXED reference date for consistency
    # This ensures same timestamps every run
    timestamps = []
    for i in range(count):
        t = _REFERENCE_DATE + timedelta(minutes=tf_minutes * (i - start_pos))
        timestamps.append(int(t.timestamp()))
    
    # Use consistent seed based on symbol AND timeframe for reproducibility
    seed = hash(f"{symbol}_{timeframe}") % 2**32
    rng = np.random.RandomState(seed)
    
    # Generate MEAN-REVERTING prices (realistic market behavior)
    # Prices oscillate around base_price instead of random walk
    volatility = 0.001 if "JPY" not in symbol else 0.002
    mean_reversion = 0.05  # How fast prices return to base
    
    prices = np.zeros(count)
    prices[0] = base_price
    
    for i in range(1, count):
        # Mean-reverting process: tends to return to base_price
        deviation = prices[i-1] - base_price
        reversion = -mean_reversion * deviation / base_price
        shock = rng.randn() * volatility
        prices[i] = prices[i-1] * (1 + reversion + shock)
    
    # Keep prices within realistic range (±5% of base)
    max_price = base_price * 1.05
    min_price = base_price * 0.95
    prices = np.clip(prices, min_price, max_price)
    
    # Pre-generate all random values for OHLC (deterministic)
    high_offsets = np.abs(rng.randn(count) * 0.0005)
    low_offsets = np.abs(rng.randn(count) * 0.0005)
    volumes = rng.randint(1000, 10000, size=count)
    
    # Create OHLC data
    data = []
    for i in range(count):
        close = prices[i]
        high = close * (1 + high_offsets[i])
        low = close * (1 - low_offsets[i])
        open_price = prices[i-1] if i > 0 else close
        
        data.append((
            timestamps[i],
            open_price,
            high,
            low,
            close,
            int(volumes[i]),
            0,  # spread
            int(volumes[i])  # real_volume
        ))
    
    # Create structured array matching MT5 format
    dtype = [
        ('time', 'i8'),
        ('open', 'f8'),
        ('high', 'f8'),
        ('low', 'f8'),
        ('close', 'f8'),
        ('tick_volume', 'i8'),
        ('spread', 'i4'),
        ('real_volume', 'i8')
    ]
    
    result = np.array(data, dtype=dtype)
    
    # Cache the result for this specific request
    _cached_data[cache_key] = result
    
    # Limit cache size to prevent memory issues
    if len(_cached_data) > 100:
        keys_to_remove = list(_cached_data.keys())[:50]
        for key in keys_to_remove:
            del _cached_data[key]
    
    return result


def copy_rates_range(symbol: str, timeframe: int, date_from: datetime, date_to: datetime) -> Optional[np.ndarray]:
    """Generate mock OHLC data for a date range
    
    Args:
        symbol: Trading symbol
        timeframe: MT5 timeframe constant (TIMEFRAME_M15=15, TIMEFRAME_H1=16385, etc.)
        date_from: Start date (inclusive)
        date_to: End date (inclusive)
    
    Returns:
        Numpy structured array with OHLC data
    """
    if not _state.connected:
        return None
    
    # Resolve timeframe constant to minutes
    tf_minutes = _TF_TO_MINUTES.get(timeframe, 60)
    
    # Convert dates to datetime if they're strings
    if isinstance(date_from, str):
        date_from = datetime.strptime(date_from, '%Y-%m-%d')
    if isinstance(date_to, str):
        date_to = datetime.strptime(date_to, '%Y-%m-%d')
    
    # Calculate count: number of candles between date_from and date_to
    time_diff = date_to - date_from
    total_minutes = time_diff.total_seconds() / 60
    count = int(total_minutes / tf_minutes) + 1
    
    # Limit to reasonable size
    max_candles = 50000
    if count > max_candles:
        count = max_candles
    
    # Generate data using copy_rates_from_pos but override timestamps
    # Use a unique cache key based on actual dates
    cache_key = f"{symbol}_{timeframe}_{date_from.isoformat()}_{date_to.isoformat()}"
    
    if cache_key in _cached_data:
        return _cached_data[cache_key]
    
    # Get base price for symbol
    base_price = {
        "EURUSD": 1.1000, "GBPUSD": 1.2800, "USDJPY": 145.50,
        "GBPJPY": 186.24, "EURJPY": 160.00, "XAUUSD": 2050.00,
        "XAGUSD": 23.50, "US30": 38000.00,
        "US30.cash": 38000.00, "US100.cash": 15500.00, "US500.cash": 4750.00,
        "AUDUSD": 0.6500, "USDCAD": 1.3500, "USDCHF": 0.9000,
        "NZDUSD": 0.6000, "AUDJPY": 94.50, "EURGBP": 0.8600,
        "GBPCHF": 1.1300, "EURCHF": 0.9700,
    }.get(symbol, 1.0)
    
    # Generate timestamps starting from date_from
    timestamps = []
    for i in range(count):
        t = date_from + timedelta(minutes=tf_minutes * i)
        timestamps.append(int(t.timestamp()))
    
    # Generate realistic prices
    seed = hash(f"{symbol}_{timeframe}") % 2**32
    rng = np.random.RandomState(seed)
    
    volatility = 0.001 if "JPY" not in symbol else 0.002
    mean_reversion = 0.05
    
    prices = np.zeros(count)
    prices[0] = base_price
    
    for i in range(1, count):
        deviation = prices[i-1] - base_price
        reversion = -mean_reversion * deviation / base_price
        shock = rng.randn() * volatility
        prices[i] = prices[i-1] * (1 + reversion + shock)
    
    # Keep prices within realistic range
    prices = np.clip(prices, base_price * 0.95, base_price * 1.05)
    
    # Generate OHLCV data
    volumes = rng.randint(1000, 10000, count)
    
    data = []
    for i in range(count):
        close = prices[i]
        high = close * (1 + abs(rng.randn()) * volatility * 0.5)
        low = close * (1 - abs(rng.randn()) * volatility * 0.5)
        open_price = prices[i-1] if i > 0 else close
        
        data.append((
            timestamps[i], open_price, high, low, close,
            int(volumes[i]), 0, int(volumes[i])
        ))
    
    # Create structured array
    dtype = [
        ('time', 'i8'), ('open', 'f8'), ('high', 'f8'), ('low', 'f8'),
        ('close', 'f8'), ('tick_volume', 'i8'), ('spread', 'i4'), ('real_volume', 'i8')
    ]
    
    result = np.array(data, dtype=dtype)
    _cached_data[cache_key] = result
    
    # Limit cache size
    if len(_cached_data) > 100:
        keys_to_remove = list(_cached_data.keys())[:50]
        for key in keys_to_remove:
            del _cached_data[key]
    
    return result


def clear_cache():
    """Clear cached data - useful for fresh backtest runs"""
    global _cached_data
    _cached_data = {}

def symbol_info_tick(symbol: str) -> Optional[Dict[str, Any]]:
    """Get current tick for symbol"""
    if not _state.connected:
        return None
    
    rates = copy_rates_from_pos(symbol, TIMEFRAME_M5, 0, 1)
    if rates is None or len(rates) == 0:
        return None
    
    class Tick:
        def __init__(self, last_rate):
            self.bid = float(last_rate['close']) * 0.9999
            self.ask = float(last_rate['close']) * 1.0001
            self.last = float(last_rate['close'])
            self.time = int(datetime.now().timestamp())
    
    return Tick(rates[0])

def positions_get(symbol: Optional[str] = None) -> Tuple:
    """Get open positions"""
    if not _state.connected:
        return tuple()
    
    if symbol:
        return tuple([p for p in _state.positions if p['symbol'] == symbol])
    return tuple(_state.positions)

def orders_send(request: Dict[str, Any]) -> Dict[str, Any]:
    """Send trading order (mock)"""
    if not _state.connected:
        return {"retcode": 10004, "comment": "Not connected"}
    
    # Simulate successful order
    order_id = len(_state.orders) + 1
    
    if request.get("action") == TRADE_ACTION_DEAL:
        position = {
            "ticket": order_id,
            "symbol": request.get("symbol", "EURUSD"),
            "type": request.get("type", ORDER_TYPE_BUY),
            "volume": request.get("volume", 0.01),
            "price": request.get("price", 1.1000),
            "sl": request.get("sl", 0.0),
            "tp": request.get("tp", 0.0),
            "time": int(datetime.now().timestamp()),
            "profit": 0.0
        }
        _state.positions.append(position)
    
    return {
        "retcode": 10009,  # TRADE_RETCODE_DONE
        "deal": order_id,
        "order": order_id,
        "volume": request.get("volume", 0.01),
        "price": request.get("price", 1.1000),
        "comment": "Mock order executed"
    }

def last_error() -> Tuple[int, str]:
    """Get last error"""
    return (0, "No error")

"""Trading constants and enumerations."""
from enum import Enum
from typing import Dict


class Timeframe(Enum):
    """MT5 timeframes."""
    M1 = 1
    M5 = 5
    M15 = 15
    M30 = 30
    H1 = 16385
    H4 = 16388
    D1 = 16408
    W1 = 32769
    MN1 = 49153


class OrderType(Enum):
    """Order types."""
    BUY = "BUY"
    SELL = "SELL"


class Signal(Enum):
    """Trading signals."""
    BUY = "BUY"
    SELL = "SELL"
    HOLD = "HOLD"


# Pip values per symbol type
PIP_VALUES: Dict[str, float] = {
    "JPY": 0.01,
    "XAU": 0.01,  # Gold
    "DEFAULT": 0.0001
}

# Pip value per lot for P&L calculation
PIP_VALUE_PER_LOT: Dict[str, float] = {
    "JPY": 1.0,
    "XAU": 1.0,
    "DEFAULT": 10.0
}

# Default trading pairs
DEFAULT_TRADING_PAIRS = [
    "EURUSD", "GBPUSD", "USDJPY", "GBPJPY", "EURJPY",
    "XAUUSD", "XAGUSD", "US100.cash", "US500.cash"
]

# Strategy names
AVAILABLE_STRATEGIES = [
    "VolumeProfile_FTMO",
    "SMC_ICT",
    "SMC_ICT_BOOST",
    "SMC_ICT_BEST",
    "SMC_ICT_LIQUIDITY",
    "ICT_KILLZONE_JUDAS",
    "MovingAverage",
    "RSI",
    "MACD",
    "SupportResistance",
    "PriceAction",
    "SupplyDemand",
    "Scalping",
    "Fibonacci",
    "ORB",
    "Swing"
]

# Risk management defaults
DEFAULT_STOP_LOSS_ATR_MULTIPLIER = 1.2
DEFAULT_TAKE_PROFIT_ATR_MULTIPLIER = 3.0
MINIMUM_LOT_SIZE = 0.01
DEFAULT_RISK_REWARD_RATIO = 2.5

# Backtest configuration
BACKTEST_COOLDOWN_BARS_M15 = 16  # 4 hours
BACKTEST_COOLDOWN_BARS_H1 = 4    # 4 hours
MIN_BACKTEST_CANDLES = 50

"""
Strategy listing routes.
"""
from fastapi import APIRouter
from typing import List, Dict, Any

from config.logging_config import get_logger
from strategies.strategy_factory import StrategyFactory

logger = get_logger("strategy_routes")
router = APIRouter(tags=["Strategies"])


# Strategy metadata (descriptions, default timeframes, etc.)
STRATEGY_DETAILS = {
    "MovingAverage": {
        "description": "Classic dual moving average crossover strategy with trend confirmation",
        "fixed_timeframe": None,
        "default_timeframe": "H1",
        "category": "Trend Following"
    },
    "RSI": {
        "description": "RSI overbought/oversold strategy with divergence detection",
        "fixed_timeframe": None,
        "default_timeframe": "H1",
        "category": "Mean Reversion"
    },
    "SMC_ICT_BEST": {
        "description": "Smart Money Concepts / ICT strategy with order blocks, FVG, BOS/CHoCH - optimized for FTMO (+115.1% backtest)",
        "fixed_timeframe": "M15",
        "default_timeframe": "M15",
        "category": "Smart Money"
    },
    "SMC_ICT_Liquidity": {
        "description": "SMC/ICT Liquidity Hunt strategy targeting liquidity pools and stop hunts",
        "fixed_timeframe": "M15",
        "default_timeframe": "M15",
        "category": "Smart Money"
    },
    "VolumeProfile_FTMO": {
        "description": "Volume Profile strategy optimized for FTMO challenge with POC, VAH, VAL levels",
        "fixed_timeframe": "M15",
        "default_timeframe": "M15",
        "category": "Volume Analysis"
    },
    "ORB": {
        "description": "Opening Range Breakout strategy for session-based trading",
        "fixed_timeframe": None,
        "default_timeframe": "M15",
        "category": "Breakout"
    },
    "Swing": {
        "description": "Multi-timeframe swing trading strategy",
        "fixed_timeframe": None,
        "default_timeframe": "H4",
        "category": "Swing Trading"
    },
    "MACD": {
        "description": "MACD crossover and histogram divergence strategy",
        "fixed_timeframe": None,
        "default_timeframe": "H1",
        "category": "Momentum"
    },
    "SupportResistance": {
        "description": "Key level bounce and breakout strategy",
        "fixed_timeframe": None,
        "default_timeframe": "H1",
        "category": "Price Action"
    },
    "PriceAction": {
        "description": "Pure price action with candlestick patterns and market structure",
        "fixed_timeframe": None,
        "default_timeframe": "H1",
        "category": "Price Action"
    },
    "SupplyDemand": {
        "description": "Supply and demand zone trading strategy",
        "fixed_timeframe": None,
        "default_timeframe": "H1",
        "category": "Zone Trading"
    },
    "Scalping": {
        "description": "Short-term scalping strategy for quick entries and exits",
        "fixed_timeframe": "M5",
        "default_timeframe": "M5",
        "category": "Scalping"
    },
    "Fibonacci": {
        "description": "Fibonacci retracement and extension based trading",
        "fixed_timeframe": None,
        "default_timeframe": "H1",
        "category": "Technical"
    },
    "TRADING_SASHA": {
        "description": "Optimized SMC/ICT strategy — Grid Search + Walk-Forward + Monte Carlo validated. "
                       "Avg Sharpe 4.19, WR 50.7%, PF 2.52 across 8 symbols. Symbol-specific parameters.",
        "fixed_timeframe": "M15",
        "default_timeframe": "M15",
        "allowed_timeframes": ["M15"],
        "supported_symbols": ["EURUSD", "USDJPY", "GBPJPY", "XAUUSD", "GBPUSD", "XAGUSD", "US30.cash", "EURJPY"],
        "mtf_info": {
            "main_tf": "M15",
            "mtf_used": ["H4", "M15", "M5"],
            "description": "H4 (biais directionnel) → M15 (structure + confluence) → M5 (confirmation entrée)"
        },
        "category": "Smart Money (Optimized)"
    },
}


@router.get("/strategies")
async def list_strategies():
    """
    List all available trading strategies with metadata.
    Used by Backtesting.jsx and Strategies.jsx.
    """
    # Get registered strategies from factory
    registered = StrategyFactory.list_strategies()

    strategies = []
    # Include both registered and known strategies
    all_names = set(registered) | set(STRATEGY_DETAILS.keys())

    for name in sorted(all_names):
        details = STRATEGY_DETAILS.get(name, {})
        factory_info = StrategyFactory.get_strategy_info(name)

        strategies.append({
            "name": name,
            "description": details.get("description", factory_info.get("description", "Trading strategy") if factory_info else "Trading strategy"),
            "fixed_timeframe": details.get("fixed_timeframe"),
            "default_timeframe": details.get("default_timeframe", "H1"),
            "allowed_timeframes": details.get("allowed_timeframes"),
            "supported_symbols": details.get("supported_symbols"),
            "mtf_info": details.get("mtf_info"),
            "category": details.get("category", "General"),
            "registered": name in registered
        })

    return strategies

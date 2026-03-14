"""
Factory for creating strategy instances.
"""
from typing import Dict, Any, Optional
from .base_strategy import BaseStrategy
from config.logging_config import get_logger

logger = get_logger("strategy_factory")


class StrategyFactory:
    """
    Factory for instantiating trading strategies.
    """

    _strategy_registry: Dict[str, type] = {}

    # Aliases: maps the UI/API name → the registered factory name.
    # Needed because the frontend uses standardised names while each
    # strategy registers under its own internal name.
    _ALIASES: Dict[str, str] = {
        # Simple renames
        "RSI_STRATEGY":          "RSI",
        "MOVING_AVERAGE":        "MovingAverage",
        "VOLUME_PROFILE":        "VolumeProfile_FTMO",
        # Longer registered names
        "SILVER_BULLET":         "ICT_SILVER_BULLET",
        "TJR_STRATEGY":          "TJR",
        "ASIAN_RANGE":           "ASIAN_RANGE_BREAKOUT",
        "EMA_PULLBACK":          "EMA_PULLBACK_TREND",
        "LIQUIDITY_SWEEP":       "LIQUIDITY_SWEEP_REVERSAL",
        "VWAP_REVERSAL":         "VWAP_INSTITUTIONAL_REVERSAL",
        "KILLZONE_OB":           "KILLZONE_ORDER_BLOCK",
        "SMC_ICT_BOOST":         "SMC_ICT_BOOST",   # already matches
        "BB_SQUEEZE":            "BB_SQUEEZE_SCALPING",
        "STAT_ARB":              "STATISTICAL_ARBITRAGE",
        "TRIPLE_RSI":            "TRIPLE_RSI_MEAN_REVERSION",
    }
    
    @classmethod
    def register(cls, name: str):
        """
        Decorator to register a strategy class.
        
        Usage:
            @StrategyFactory.register("MovingAverage")
            class MovingAverageStrategy(BaseStrategy):
                ...
        """
        def decorator(strategy_class: type):
            cls._strategy_registry[name] = strategy_class
            logger.debug(f"Registered strategy: {name}")
            return strategy_class
        return decorator
    
    @classmethod
    def create(
        cls,
        strategy_name: str,
        symbol: str,
        timeframe: int,
        parameters: Optional[Dict[str, Any]] = None
    ) -> Optional[BaseStrategy]:
        """
        Create a strategy instance.
        
        Args:
            strategy_name: Name of the strategy
            symbol: Trading symbol
            timeframe: MT5 timeframe
            parameters: Strategy parameters
            
        Returns:
            Strategy instance or None if not found
        """
        # Resolve alias first (e.g. "RSI_STRATEGY" → "RSI")
        resolved_name = cls._ALIASES.get(strategy_name, strategy_name)
        strategy_class = cls._strategy_registry.get(resolved_name)

        if strategy_class is None:
            logger.error(f"Strategy not found: {strategy_name!r} (resolved: {resolved_name!r})")
            logger.info(f"Available strategies: {list(cls._strategy_registry.keys())}")
            return None
        
        try:
            strategy = strategy_class(
                symbol=symbol,
                timeframe=timeframe,
                parameters=parameters
            )
            # Store the registered name in the instance
            strategy._registered_name = strategy_name
            logger.info(f"✅ Created strategy: {strategy_name} for {symbol}")
            return strategy
            
        except Exception as e:
            logger.error(f"Failed to create strategy {strategy_name}: {e}")
            return None
    
    @classmethod
    def list_strategies(cls) -> list:
        """Get list of registered strategy names."""
        return list(cls._strategy_registry.keys())
    
    @classmethod
    def get_strategy_info(cls, strategy_name: str) -> Optional[Dict[str, Any]]:
        """
        Get information about a strategy.
        
        Returns:
            Dictionary with strategy metadata or None
        """
        strategy_class = cls._strategy_registry.get(strategy_name)
        if strategy_class is None:
            return None
        
        return {
            "name": strategy_name,
            "class": strategy_class.__name__,
            "description": strategy_class.__doc__ or "No description",
            "module": strategy_class.__module__
        }

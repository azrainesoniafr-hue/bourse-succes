"""
Signal validation logic.
Checks signal quality before execution.
"""
from typing import Dict, Any
from datetime import datetime, timezone, timedelta

from config.logging_config import get_logger

logger = get_logger("signal_validator")


class SignalValidator:
    """
    Validates trading signals before execution.
    """
    
    def __init__(self):
        self._executed_signals: Dict[str, datetime] = {}  # Only EXECUTED signals tracked
        self.duplicate_window = 900  # 15 min cooldown after SUCCESSFUL execution only
    
    async def validate(
        self,
        symbol: str,
        signal: str,
        strategy_name: str
    ) -> Dict[str, Any]:
        """
        Validate a trading signal.
        
        Args:
            symbol: Trading symbol
            signal: Signal type (BUY/SELL)
            strategy_name: Strategy name
            
        Returns:
            Dictionary with 'valid' bool and 'reason' string
        """
        # Only block duplicates of SUCCESSFULLY EXECUTED signals
        signal_key = f"{symbol}_{signal}_{strategy_name}"
        
        if signal_key in self._executed_signals:
            last_time = self._executed_signals[signal_key]
            elapsed = (datetime.now(timezone.utc) - last_time).total_seconds()
            
            if elapsed < self.duplicate_window:
                return {
                    'valid': False,
                    'reason': f"Already executed {int(elapsed)}s ago (cooldown: {self.duplicate_window}s)"
                }
        
        # Clean old entries
        self._clean_old_signals()
        
        return {
            'valid': True,
            'reason': ''
        }
    
    def mark_executed(self, symbol: str, signal: str, strategy_name: str) -> None:
        """
        Mark a signal as successfully executed.
        Only executed signals create a cooldown to prevent duplicates.
        """
        signal_key = f"{symbol}_{signal}_{strategy_name}"
        self._executed_signals[signal_key] = datetime.now(timezone.utc)
    
    def _clean_old_signals(self) -> None:
        """Remove old signal records."""
        cutoff = datetime.now(timezone.utc) - timedelta(seconds=self.duplicate_window * 2)
        
        to_remove = [
            key for key, timestamp in self._executed_signals.items()
            if timestamp < cutoff
        ]
        
        for key in to_remove:
            del self._executed_signals[key]

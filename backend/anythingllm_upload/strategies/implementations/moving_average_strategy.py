"""
Moving Average Crossover Strategy.
"""
import pandas as pd
import numpy as np
from typing import Dict, Any
from ..base_strategy import BaseStrategy, StrategySignal, Signal
from ..strategy_factory import StrategyFactory


@StrategyFactory.register("MovingAverage")
class MovingAverageStrategy(BaseStrategy):
    """
    Simple moving average crossover strategy.
    
    Parameters:
        - fast_period: Fast MA period (default: 20)
        - slow_period: Slow MA period (default: 50)
    """
    
    def __init__(self, symbol: str, timeframe: int, parameters: Dict[str, Any] = None):
        super().__init__(symbol, timeframe, parameters)
        
        # Strategy parameters
        self.fast_period = self.parameters.get('fast_period', 20)
        self.slow_period = self.parameters.get('slow_period', 50)
    
    def analyze(
        self,
        df: pd.DataFrame,
        index: int,
        indicators: Dict[str, Any],
        **kwargs
    ) -> StrategySignal:
        """
        Generate signal based on MA crossover.
        """
        if index < 1:
            return StrategySignal(signal=Signal.HOLD, confidence=0)
        
        # Get indicator values
        ma_fast = df.iloc[index].get('ma_fast', np.nan)
        ma_slow = df.iloc[index].get('ma_slow', np.nan)
        prev_ma_fast = df.iloc[index-1].get('ma_fast', np.nan)
        prev_ma_slow = df.iloc[index-1].get('ma_slow', np.nan)
        atr = df.iloc[index].get('atr', np.nan)
        
        # Validate indicators
        if pd.isna([ma_fast, ma_slow, prev_ma_fast, prev_ma_slow]).any():
            return StrategySignal(signal=Signal.HOLD, confidence=0)
        
        current_price = df.iloc[index]['close']
        reasons = []
        confidence = 50
        
        # Detect crossover
        signal = Signal.HOLD
        
        # Bullish crossover
        if prev_ma_fast <= prev_ma_slow and ma_fast > ma_slow:
            signal = Signal.BUY
            reasons.append(f"Bullish MA crossover: Fast({self.fast_period}) > Slow({self.slow_period})")
            confidence += 20
            
            # Additional confirmation: price above both MAs
            if current_price > ma_fast and current_price > ma_slow:
                reasons.append("Price above both MAs")
                confidence += 15
        
        # Bearish crossover
        elif prev_ma_fast >= prev_ma_slow and ma_fast < ma_slow:
            signal = Signal.SELL
            reasons.append(f"Bearish MA crossover: Fast({self.fast_period}) < Slow({self.slow_period})")
            confidence += 20
            
            # Additional confirmation: price below both MAs
            if current_price < ma_fast and current_price < ma_slow:
                reasons.append("Price below both MAs")
                confidence += 15
        
        # Calculate SL/TP if signal exists
        stop_loss = None
        take_profit = None
        
        if signal != Signal.HOLD:
            if not pd.isna(atr) and atr > 0:
                stop_loss, take_profit = self.calculate_stop_loss_take_profit(
                    entry_price=current_price,
                    signal=signal,
                    atr=atr,
                    risk_reward_ratio=2.5
                )
                reasons.append(f"ATR-based SL/TP (ATR: {atr:.5f})")
            else:
                # Fallback: percentage-based SL/TP when ATR unavailable
                sl_pct = 0.01
                tp_pct = 0.025
                if signal == Signal.BUY:
                    stop_loss = current_price * (1 - sl_pct)
                    take_profit = current_price * (1 + tp_pct)
                else:
                    stop_loss = current_price * (1 + sl_pct)
                    take_profit = current_price * (1 - tp_pct)
                reasons.append("Percentage-based SL/TP (fallback)")
        
        return StrategySignal(
            signal=signal,
            confidence=min(confidence, 100),
            entry_price=current_price,
            stop_loss=stop_loss,
            take_profit=take_profit,
            risk_reward_ratio=2.5,
            reasons=reasons,
            metadata={
                "ma_fast": float(ma_fast),
                "ma_slow": float(ma_slow),
                "atr": float(atr) if not pd.isna(atr) else None
            }
        )

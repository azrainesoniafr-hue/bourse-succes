"""
RSI-based Mean Reversion Strategy.
"""
import pandas as pd
import numpy as np
from typing import Dict, Any
from ..base_strategy import BaseStrategy, StrategySignal, Signal
from ..strategy_factory import StrategyFactory


@StrategyFactory.register("RSI")
class RSIStrategy(BaseStrategy):
    """
    RSI mean reversion strategy with dynamic thresholds.
    
    Parameters:
        - rsi_period: RSI period (default: 14)
        - oversold: Oversold threshold (default: 40)
        - overbought: Overbought threshold (default: 60)
    """
    
    def __init__(self, symbol: str, timeframe: int, parameters: Dict[str, Any] = None):
        super().__init__(symbol, timeframe, parameters)
        
        self.rsi_period = self.parameters.get('rsi_period', 14)
        self.oversold = self.parameters.get('oversold', 40)
        self.overbought = self.parameters.get('overbought', 60)
    
    def analyze(
        self,
        df: pd.DataFrame,
        index: int,
        indicators: Dict[str, Any],
        **kwargs
    ) -> StrategySignal:
        """
        Generate signal based on RSI levels.
        """
        if index < 1:
            return StrategySignal(signal=Signal.HOLD, confidence=0)
        
        # Get indicator values
        rsi = df.iloc[index].get('rsi', np.nan)
        prev_rsi = df.iloc[index-1].get('rsi', 50)
        ma = df.iloc[index].get('ma', np.nan)
        atr = df.iloc[index].get('atr', np.nan)
        
        current_price = df.iloc[index]['close']
        reasons = []
        confidence = 50
        signal = Signal.HOLD
        
        if pd.notna(rsi):
            # Oversold conditions (BUY)
            if rsi < self.oversold:
                signal = Signal.BUY
                reasons.append(f"RSI oversold: {rsi:.1f} < {self.oversold}")
                confidence += 25
                
                # Strong oversold
                if rsi < 30:
                    reasons.append(f"Strong oversold: RSI < 30")
                    confidence += 10
                
                # RSI turning up
                if rsi > prev_rsi:
                    reasons.append("RSI momentum turning positive")
                    confidence += 10
            
            # Overbought conditions (SELL)
            elif rsi > self.overbought:
                signal = Signal.SELL
                reasons.append(f"RSI overbought: {rsi:.1f} > {self.overbought}")
                confidence += 25
                
                # Strong overbought
                if rsi > 70:
                    reasons.append(f"Strong overbought: RSI > 70")
                    confidence += 10
                
                # RSI turning down
                if rsi < prev_rsi:
                    reasons.append("RSI momentum turning negative")
                    confidence += 10
            
            # Trend confirmation with MA
            if pd.notna(ma):
                if signal == Signal.BUY and current_price > ma:
                    reasons.append("Price above MA (trend confirmation)")
                    confidence += 5
                elif signal == Signal.SELL and current_price < ma:
                    reasons.append("Price below MA (trend confirmation)")
                    confidence += 5
        
        # Fallback: Use MA if RSI not available
        if pd.isna(rsi) and pd.notna(ma):
            if current_price > ma * 1.001:
                signal = Signal.BUY
                reasons.append("Price above MA (fallback signal)")
                confidence = 40
            elif current_price < ma * 0.999:
                signal = Signal.SELL
                reasons.append("Price below MA (fallback signal)")
                confidence = 40
        
        # Calculate SL/TP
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
            else:
                # Fallback: percentage-based SL/TP when ATR unavailable
                sl_pct = 0.01  # 1% SL
                tp_pct = 0.025  # 2.5% TP (RR = 2.5)
                if signal == Signal.BUY:
                    stop_loss = current_price * (1 - sl_pct)
                    take_profit = current_price * (1 + tp_pct)
                else:
                    stop_loss = current_price * (1 + sl_pct)
                    take_profit = current_price * (1 - tp_pct)
        
        return StrategySignal(
            signal=signal,
            confidence=min(confidence, 100),
            entry_price=current_price,
            stop_loss=stop_loss,
            take_profit=take_profit,
            risk_reward_ratio=2.5,
            reasons=reasons,
            metadata={
                "rsi": float(rsi) if not pd.isna(rsi) else None,
                "ma": float(ma) if not pd.isna(ma) else None,
                "atr": float(atr) if not pd.isna(atr) else None
            }
        )

"""
Smart Money Concepts (SMC) / Inner Circle Trader (ICT) Strategy.
"""
import pandas as pd
import numpy as np
from typing import Dict, Any, Optional
from ..base_strategy import BaseStrategy, StrategySignal, Signal
from ..strategy_factory import StrategyFactory


@StrategyFactory.register("SMC_ICT_LIQUIDITY")
class SMCICTLiquidityStrategy(BaseStrategy):
    """
    Advanced SMC/ICT strategy focusing on liquidity zones.
    
    Features:
    - Multi-timeframe analysis (H4, M15, M5)
    - Order block detection
    - Fair value gap identification
    - Liquidity sweep detection
    - Risk:Reward optimization
    """

    MAX_SIGNALS_PER_DAY = 3  # no cap of its own, inherited by the three other names
    
    def __init__(self, symbol: str, timeframe: int, parameters: Dict[str, Any] = None):
        super().__init__(symbol, timeframe, parameters)
        
        # Strategy parameters
        self.min_confidence = self.parameters.get('min_confidence', 40)
        self.risk_reward_ratio = self.parameters.get('risk_reward_ratio', 2.5)
    
    def analyze(
        self,
        df: pd.DataFrame,
        index: int,
        indicators: Dict[str, Any],
        **kwargs
    ) -> StrategySignal:
        """
        Generate signal using SMC/ICT methodology.
        
        Requires:
            - df_h4: H4 timeframe data (via kwargs)
            - df_m5: M5 timeframe data (via kwargs)
        """
        # Get multi-timeframe data
        df_h4 = kwargs.get('df_h4')
        df_m5 = kwargs.get('df_m5')
        
        # Delegate to external SMC module (existing smc_ict_liquidity module)
        try:
            from smc_ict_liquidity_strategy import smc_ict_liquidity
            
            signal_str, confidence, details = smc_ict_liquidity.get_signal(
                df_m15=df,
                index_m15=index,
                indicators_m15=indicators,
                symbol=self.symbol,
                df_h4=df_h4,
                df_m5=df_m5
            )
            
            # Convert to StrategySignal
            signal_enum = Signal.HOLD
            if signal_str == "BUY":
                signal_enum = Signal.BUY
            elif signal_str == "SELL":
                signal_enum = Signal.SELL

            # Each variant sets min_confidence, the one thing that tells them apart: it was never read.
            if signal_enum != Signal.HOLD and confidence < self.min_confidence:
                return StrategySignal(signal=Signal.HOLD, confidence=confidence, reasons=[
                    f"SMC: confidence {confidence:.0f} below {self.min_confidence}"
                ])
            
            current_price = float(df.iloc[index]['close'])
            stop_loss = details.get('stop_loss')
            take_profit = details.get('take_profit')
            rr_ratio = details.get('rr_ratio', self.risk_reward_ratio)
            
            # If SL/TP not computed by get_signal, calculate them via calculate_sl_tp
            if signal_enum != Signal.HOLD and (stop_loss is None or take_profit is None):
                atr_val = indicators.get('atr') or 0
                if atr_val <= 0 and 'atr' in df.columns and pd.notna(df['atr'].iloc[index]):
                    atr_val = float(df['atr'].iloc[index])
                
                if atr_val > 0:
                    try:
                        sl_tp_result = smc_ict_liquidity.calculate_sl_tp(
                            signal=signal_str,
                            entry_price=current_price,
                            atr=atr_val,
                            indicators=indicators,
                            symbol=self.symbol,
                            df=df,
                            index=index
                        )
                        if sl_tp_result.get('valid'):
                            stop_loss = sl_tp_result.get('sl')
                            take_profit = sl_tp_result.get('tp2')
                            rr_ratio = sl_tp_result.get('rr_ratio', rr_ratio)
                        else:
                            self.logger.debug(f"SL/TP rejected: {sl_tp_result.get('rejection_reason')}")
                    except Exception as e:
                        self.logger.warning(f"calculate_sl_tp error: {e}")
                
                # Fallback: percentage-based SL/TP if still missing
                if stop_loss is None or take_profit is None:
                    sl_pct = 0.01  # 1% SL
                    tp_pct = sl_pct * rr_ratio
                    if signal_enum == Signal.BUY:
                        stop_loss = current_price * (1 - sl_pct)
                        take_profit = current_price * (1 + tp_pct)
                    else:
                        stop_loss = current_price * (1 + sl_pct)
                        take_profit = current_price * (1 - tp_pct)
            
            return StrategySignal(
                signal=signal_enum,
                confidence=confidence,
                entry_price=current_price,
                stop_loss=stop_loss,
                take_profit=take_profit,
                risk_reward_ratio=rr_ratio,
                reasons=details.get('entry_reasons', [])[:5],
                metadata=details
            )
            
        except ImportError as e:
            self.logger.error(
                f"smc_ict_liquidity module not found — ensure smc_ict_liquidity_strategy.py "
                f"is in the backend directory and FTMO_SMC_ICT_BEST.py is importable. Error: {e}"
            )
            return StrategySignal(signal=Signal.HOLD, confidence=0,
                                  reasons=[f"ImportError: {e}"])
        except Exception as e:
            self.logger.error(f"SMC analysis error: {e}", exc_info=True)
            return StrategySignal(signal=Signal.HOLD, confidence=0,
                                  reasons=[f"Error: {type(e).__name__}: {e}"])


# Register other SMC variants
@StrategyFactory.register("SMC_ICT")
class SMCICTStrategy(SMCICTLiquidityStrategy):
    """Standard SMC/ICT strategy."""
    pass


@StrategyFactory.register("SMC_ICT_BOOST")
class SMCICTBoostStrategy(SMCICTLiquidityStrategy):
    """Enhanced SMC/ICT strategy with boosted signals."""
    
    def __init__(self, symbol: str, timeframe: int, parameters: Dict[str, Any] = None):
        super().__init__(symbol, timeframe, parameters)
        self.min_confidence = 35  # Lower threshold for more signals


@StrategyFactory.register("SMC_ICT_BEST")
class SMCICTBestStrategy(SMCICTLiquidityStrategy):
    """Conservative SMC/ICT strategy with highest quality signals."""
    
    def __init__(self, symbol: str, timeframe: int, parameters: Dict[str, Any] = None):
        super().__init__(symbol, timeframe, parameters)
        self.min_confidence = 50  # Higher threshold for quality

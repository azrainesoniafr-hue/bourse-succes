"""
Volume Profile + Order Flow Strategy (FTMO-optimized).
"""
import pandas as pd
import numpy as np
from typing import Dict, Any, Optional
from ..base_strategy import BaseStrategy, StrategySignal, Signal
from ..strategy_factory import StrategyFactory


@StrategyFactory.register("VolumeProfile_FTMO")
class VolumeProfileStrategy(BaseStrategy):
    """
    Advanced Volume Profile strategy with Order Flow analysis.
    
    Features:
    - Point of Control (POC) identification
    - Value Area High/Low (VAH/VAL)
    - Order flow delta analysis
    - Session filtering
    - Symbol-specific optimization
    """
    
    def __init__(self, symbol: str, timeframe: int, parameters: Dict[str, Any] = None):
        super().__init__(symbol, timeframe, parameters)
        
        # Load symbol profile
        self._load_symbol_profile()
        
        # Strategy parameters
        self.vp_lookback = self.parameters.get('vp_lookback', self.profile['vp_lookback'])
        self.min_confidence = self.parameters.get('min_confidence', 50)
    
    def _load_symbol_profile(self):
        """Load symbol-specific configuration."""
        try:
            from symbol_profiles import get_profile
            self.profile = get_profile(self.symbol)
        except:
            # Default profile
            self.profile = {
                'vp_lookback': 100,
                'session_hours': list(range(8, 17)),
                'near_val_threshold': 0.4,
                'near_vah_threshold': 0.4,
                'near_poc_threshold': 0.3,
                'good_body_ratio': 0.4,
                'strong_body_ratio': 0.6,
                'wick_ratio': 1.5,
                'delta_threshold': 1000
            }
    
    def analyze(
        self,
        df: pd.DataFrame,
        index: int,
        indicators: Dict[str, Any],
        **kwargs
    ) -> StrategySignal:
        """
        Generate signal using Volume Profile analysis.
        """
        # Check backtest mode
        is_backtest = kwargs.get('backtest_mode', len(df) < 200)
        
        if is_backtest:
            return self._analyze_backtest_mode(df, index, indicators)
        else:
            return self._analyze_live_mode(df, index, indicators, **kwargs)
    
    def _analyze_backtest_mode(
        self,
        df: pd.DataFrame,
        index: int,
        indicators: Dict[str, Any]
    ) -> StrategySignal:
        """
        Simplified analysis for backtesting (uses EMA + ATR).
        """
        if index < 50:
            return StrategySignal(signal=Signal.HOLD, confidence=0)
        
        # Get indicators
        ema20 = df.iloc[index].get('ema20', np.nan)
        ema50 = df.iloc[index].get('ema50', np.nan)
        atr = df.iloc[index].get('atr', np.nan)
        
        if pd.isna([ema20, ema50, atr]).any() or atr <= 0:
            return StrategySignal(signal=Signal.HOLD, confidence=0)
        
        current_price = df.iloc[index]['close']
        high = df.iloc[index]['high']
        low = df.iloc[index]['low']
        open_price = df.iloc[index]['open']
        
        # Calculate Volume Profile
        vp_result = self._calculate_volume_profile(df, index)
        if vp_result is None:
            return StrategySignal(signal=Signal.HOLD, confidence=0)
        
        poc, vah, val = vp_result
        
        # Detect signal
        reasons = []
        confidence = 50
        signal = Signal.HOLD
        
        # Trend detection
        trend_bullish = ema20 > ema50
        trend_bearish = ema20 < ema50
        
        # Position in VP
        near_val = abs(current_price - val) < atr * self.profile['near_val_threshold']
        near_vah = abs(current_price - vah) < atr * self.profile['near_vah_threshold']
        in_discount = current_price < poc
        in_premium = current_price > poc
        
        # Candle analysis
        body = abs(current_price - open_price)
        total_range = high - low if high > low else 0.0001
        wick_down = min(current_price, open_price) - low
        is_bullish = current_price > open_price
        is_bearish = current_price < open_price
        good_body = body > total_range * self.profile['good_body_ratio']
        bullish_wick = wick_down > body * self.profile['wick_ratio']
        
        # BUY signals
        if trend_bullish and near_val and is_bullish and good_body and in_discount:
            signal = Signal.BUY
            reasons.append("Bullish bounce from VAL in discount zone")
            reasons.append(f"Strong bullish candle (body ratio: {body/total_range:.1%})")
            confidence = 65
        
        # SELL signals
        elif trend_bearish and near_vah and is_bearish and good_body and in_premium:
            signal = Signal.SELL
            reasons.append("Bearish rejection at VAH in premium zone")
            reasons.append(f"Strong bearish candle (body ratio: {body/total_range:.1%})")
            confidence = 65
        
        # Calculate SL/TP
        stop_loss = None
        take_profit = None
        
        if signal != Signal.HOLD:
            stop_loss, take_profit = self.calculate_stop_loss_take_profit(
                entry_price=current_price,
                signal=signal,
                atr=atr,
                risk_reward_ratio=2.5
            )
        
        return StrategySignal(
            signal=signal,
            confidence=confidence,
            entry_price=current_price,
            stop_loss=stop_loss,
            take_profit=take_profit,
            risk_reward_ratio=2.5,
            reasons=reasons,
            metadata={
                "poc": float(poc),
                "vah": float(vah),
                "val": float(val),
                "ema20": float(ema20),
                "ema50": float(ema50),
                "mode": "backtest"
            }
        )
    
    def _analyze_live_mode(
        self,
        df: pd.DataFrame,
        index: int,
        indicators: Dict[str, Any],
        **kwargs
    ) -> StrategySignal:
        """
        Full analysis for live trading (uses external module).
        """
        try:
            from volume_profile_strategy import volume_profile_strategy
            
            df_h4 = kwargs.get('df_h4')
            df_h1 = kwargs.get('df_h1')
            df_m15 = df
            df_m5 = kwargs.get('df_m5')
            
            signal_str, confidence, details = volume_profile_strategy.get_signal(
                df_h4=df_h4,
                df_h1=df_h1,
                df_m15=df_m15,
                df_m5=df_m5,
                symbol=self.symbol,
                current_spread=kwargs.get('current_spread', 0),
                backtest_mode=False
            )
            
            # Convert to StrategySignal
            signal_enum = Signal.HOLD
            if signal_str == "BUY":
                signal_enum = Signal.BUY
            elif signal_str == "SELL":
                signal_enum = Signal.SELL
            
            current_price = df.iloc[index]['close']
            
            return StrategySignal(
                signal=signal_enum,
                confidence=confidence,
                entry_price=current_price,
                stop_loss=details.get('stop_loss'),
                take_profit=details.get('take_profit'),
                risk_reward_ratio=details.get('rr_ratio', 2.5),
                reasons=details.get('reasons', [])[:5],
                metadata={**details, "mode": "live"}
            )
            
        except ImportError:
            self.logger.warning("volume_profile_strategy module not found, using backtest mode")
            return self._analyze_backtest_mode(df, index, indicators)
        except Exception as e:
            self.logger.error(f"Live VP analysis error: {e}")
            return StrategySignal(signal=Signal.HOLD, confidence=0)
    
    def _calculate_volume_profile(
        self,
        df: pd.DataFrame,
        index: int
    ) -> Optional[tuple]:
        """
        Calculate POC, VAH, VAL from historical data.
        
        Returns:
            (poc, vah, val) or None if calculation fails
        """
        lookback = min(self.vp_lookback, index)
        if lookback < 30:
            return None
        
        vp_data = df.iloc[index-lookback:index].copy()
        vol_col = 'volume' if 'volume' in vp_data.columns else 'tick_volume'
        
        price_high = vp_data['high'].max()
        price_low = vp_data['low'].min()
        price_range = price_high - price_low
        
        if price_range <= 0:
            return None
        
        # Create volume buckets
        num_buckets = 40
        bucket_width = price_range / num_buckets
        buckets = np.zeros(num_buckets)
        bucket_prices = np.linspace(price_low, price_high, num_buckets)
        
        # Fill buckets
        for _, row in vp_data.iterrows():
            candle_vol = row.get(vol_col, 1)
            start_b = int((row['low'] - price_low) / bucket_width)
            end_b = int((row['high'] - price_low) / bucket_width)
            start_b = max(0, min(start_b, num_buckets - 1))
            end_b = max(0, min(end_b, num_buckets - 1))
            
            buckets_crossed = end_b - start_b + 1
            vol_per_bucket = candle_vol / buckets_crossed if buckets_crossed > 0 else candle_vol
            
            for b in range(start_b, end_b + 1):
                if 0 <= b < num_buckets:
                    buckets[b] += vol_per_bucket
        
        # Find POC (Point of Control)
        poc_idx = np.argmax(buckets)
        poc = bucket_prices[poc_idx]
        
        # Calculate Value Area (70% of volume)
        total_vol = buckets.sum()
        if total_vol == 0:
            return None
        
        target_vol = total_vol * 0.70
        current_vol = buckets[poc_idx]
        va_low_idx = poc_idx
        va_high_idx = poc_idx
        
        while current_vol < target_vol and (va_low_idx > 0 or va_high_idx < num_buckets - 1):
            vol_below = buckets[va_low_idx - 1] if va_low_idx > 0 else 0
            vol_above = buckets[va_high_idx + 1] if va_high_idx < num_buckets - 1 else 0
            
            if vol_below >= vol_above and va_low_idx > 0:
                va_low_idx -= 1
                current_vol += vol_below
            elif va_high_idx < num_buckets - 1:
                va_high_idx += 1
                current_vol += vol_above
            else:
                break
        
        vah = bucket_prices[min(va_high_idx, num_buckets - 1)]
        val = bucket_prices[max(va_low_idx, 0)]
        
        return poc, vah, val

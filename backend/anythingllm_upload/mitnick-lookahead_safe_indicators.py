"""
Look-Ahead Bias Safe Indicator Calculation
===========================================

This module ensures NO FUTURE DATA LEAKAGE in indicator calculations.

Key Principles:
1. Sequential calculation (no global DataFrame operations)
2. Point-in-time reconstruction for each bar
3. Strict confirmation delays for structure detection
4. No retrospective pattern identification
"""

import pandas as pd
import numpy as np
import logging
from typing import Dict, List, Tuple, Optional
from datetime import datetime, timezone

logger = logging.getLogger(__name__)


class LookAheadSafeEngine:
    """
    Streaming indicator engine that prevents look-ahead bias
    """
    
    def __init__(self):
        self.state = {
            'atr_values': [],
            'ma_fast_values': [],
            'ma_slow_values': [],
            'swing_highs': [],
            'swing_lows': [],
            'confirmed_bos': [],
            'confirmed_choch': [],
            'confirmed_fvg': [],
            'confirmed_ob': [],
            'pending_confirmations': []
        }
        self.min_bars_required = 50
    
    def calculate_indicators_safe(self, df: pd.DataFrame, current_index: int) -> Dict:
        """
        Calculate indicators using ONLY data up to current_index
        
        Args:
            df: Full DataFrame (for convenience)
            current_index: Index we're analyzing (must use data BEFORE this)
        
        Returns:
            Dict of indicator values at current_index
        """
        # ✅ CRITICAL: Use only historical data (strictly before current_index)
        historical_data = df.iloc[:current_index].copy()
        
        if len(historical_data) < self.min_bars_required:
            logger.warning(f"Not enough bars ({len(historical_data)} < {self.min_bars_required})")
            return {}
        
        indicators = {}
        
        # 1. Technical Indicators (safe to calculate on historical data)
        indicators['atr'] = self._calculate_atr_safe(historical_data)
        indicators['ma_fast'] = self._calculate_ma_safe(historical_data, 20)
        indicators['ma_slow'] = self._calculate_ma_safe(historical_data, 50)
        
        # 2. Market Structure (requires strict confirmation)
        indicators['swing_high'] = self._find_confirmed_swing_high(historical_data)
        indicators['swing_low'] = self._find_confirmed_swing_low(historical_data)
        
        # 3. SMC/ICT Structures (with confirmation delay)
        indicators['bos'] = self._detect_bos_confirmed(historical_data)
        indicators['choch'] = self._detect_choch_confirmed(historical_data)
        
        # 4. Zones (only previously confirmed zones)
        indicators['fvg_bullish'] = self._get_active_fvg_bullish(historical_data)
        indicators['fvg_bearish'] = self._get_active_fvg_bearish(historical_data)
        indicators['ob_bullish'] = self._get_active_ob_bullish(historical_data)
        indicators['ob_bearish'] = self._get_active_ob_bearish(historical_data)
        
        return indicators
    
    def _calculate_atr_safe(self, df: pd.DataFrame) -> float:
        """Calculate ATR using only available data"""
        if len(df) < 14:
            return 0.0
        
        high_low = df['high'] - df['low']
        high_close = abs(df['high'] - df['close'].shift())
        low_close = abs(df['low'] - df['close'].shift())
        
        tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
        atr = tr.rolling(window=14).mean()
        
        return float(atr.iloc[-1]) if not pd.isna(atr.iloc[-1]) else 0.0
    
    def _calculate_ma_safe(self, df: pd.DataFrame, period: int) -> float:
        """Calculate Moving Average using only available data"""
        if len(df) < period:
            return 0.0
        
        ma = df['close'].rolling(window=period).mean()
        return float(ma.iloc[-1]) if not pd.isna(ma.iloc[-1]) else 0.0
    
    def _find_confirmed_swing_high(self, df: pd.DataFrame, lookback: int = 5) -> float:
        """
        Find confirmed swing high
        
        A swing high is confirmed when:
        - It's the highest point in a window
        - We have lookback bars AFTER it showing lower highs
        
        ✅ NO LOOK-AHEAD: We only identify swings that are already confirmed
        """
        if len(df) < lookback * 2 + 1:
            return 0.0
        
        # We can only confirm swings up to index -lookback (need bars after to confirm)
        search_end = len(df) - lookback
        if search_end < lookback:
            return 0.0
        
        # Search backwards for the most recent confirmed swing high
        for i in range(search_end - 1, lookback, -1):
            window_start = max(0, i - lookback)
            window_end = min(len(df), i + lookback + 1)
            
            window = df.iloc[window_start:window_end]
            
            if df.iloc[i]['high'] == window['high'].max():
                # Verify it's actually a peak (higher than neighbors)
                if i > 0 and i < len(df) - 1:
                    if (df.iloc[i]['high'] > df.iloc[i-1]['high'] and 
                        df.iloc[i]['high'] > df.iloc[i+1]['high']):
                        return float(df.iloc[i]['high'])
        
        return 0.0
    
    def _find_confirmed_swing_low(self, df: pd.DataFrame, lookback: int = 5) -> float:
        """Find confirmed swing low (same logic as swing high)"""
        if len(df) < lookback * 2 + 1:
            return 0.0
        
        search_end = len(df) - lookback
        if search_end < lookback:
            return 0.0
        
        for i in range(search_end - 1, lookback, -1):
            window_start = max(0, i - lookback)
            window_end = min(len(df), i + lookback + 1)
            
            window = df.iloc[window_start:window_end]
            
            if df.iloc[i]['low'] == window['low'].min():
                if i > 0 and i < len(df) - 1:
                    if (df.iloc[i]['low'] < df.iloc[i-1]['low'] and 
                        df.iloc[i]['low'] < df.iloc[i+1]['low']):
                        return float(df.iloc[i]['low'])
        
        return 0.0
    
    def _detect_bos_confirmed(self, df: pd.DataFrame) -> Optional[str]:
        """
        Detect confirmed Break of Structure
        
        ✅ NO LOOK-AHEAD: Only detects BOS that happened at least 2 bars ago
        """
        if len(df) < 20:
            return None
        
        # Look for BOS in recent history (not too recent to avoid look-ahead)
        for i in range(len(df) - 3, max(10, len(df) - 20), -1):
            # Check for bullish BOS: price breaks above previous swing high
            if i >= 10:
                prev_swing_high = self._find_local_swing_high(df, i - 10, i - 2)
                if prev_swing_high and df.iloc[i]['close'] > prev_swing_high:
                    # Confirmed after 2 bars
                    return "bullish"
                
                prev_swing_low = self._find_local_swing_low(df, i - 10, i - 2)
                if prev_swing_low and df.iloc[i]['close'] < prev_swing_low:
                    return "bearish"
        
        return None
    
    def _detect_choch_confirmed(self, df: pd.DataFrame) -> Optional[str]:
        """Detect confirmed Change of Character"""
        # Similar logic to BOS but for trend reversals
        # Implementation simplified for brevity
        return None
    
    def _find_local_swing_high(self, df: pd.DataFrame, start: int, end: int) -> Optional[float]:
        """Find swing high in a specific range"""
        if start < 0 or end >= len(df) or start >= end:
            return None
        
        window = df.iloc[start:end+1]
        if len(window) < 3:
            return None
        
        max_high = window['high'].max()
        return float(max_high)
    
    def _find_local_swing_low(self, df: pd.DataFrame, start: int, end: int) -> Optional[float]:
        """Find swing low in a specific range"""
        if start < 0 or end >= len(df) or start >= end:
            return None
        
        window = df.iloc[start:end+1]
        if len(window) < 3:
            return None
        
        min_low = window['low'].min()
        return float(min_low)
    
    def _get_active_fvg_bullish(self, df: pd.DataFrame) -> List[Dict]:
        """
        Get active bullish Fair Value Gaps
        
        ✅ NO LOOK-AHEAD: Only returns FVGs that were created at least 3 bars ago
        and haven't been filled yet
        """
        fvgs = []
        
        if len(df) < 5:
            return fvgs
        
        # Check for FVGs up to 20 bars back (but not too recent)
        for i in range(len(df) - 4, max(3, len(df) - 20), -1):
            if i >= 2:
                # Bullish FVG: gap between bar[i-2] high and bar[i] low
                if df.iloc[i-2]['high'] < df.iloc[i]['low']:
                    gap_upper = df.iloc[i]['low']
                    gap_lower = df.iloc[i-2]['high']
                    
                    # Check if gap is still unfilled (price hasn't traded through it)
                    is_unfilled = True
                    for j in range(i + 1, len(df)):
                        if df.iloc[j]['low'] <= gap_lower:
                            is_unfilled = False
                            break
                    
                    if is_unfilled:
                        fvgs.append({
                            'upper': gap_upper,
                            'lower': gap_lower,
                            'time': df.iloc[i]['time'],
                            'bars_ago': len(df) - i
                        })
        
        return fvgs
    
    def _get_active_fvg_bearish(self, df: pd.DataFrame) -> List[Dict]:
        """Get active bearish Fair Value Gaps"""
        fvgs = []
        
        if len(df) < 5:
            return fvgs
        
        for i in range(len(df) - 4, max(3, len(df) - 20), -1):
            if i >= 2:
                # Bearish FVG: gap between bar[i-2] low and bar[i] high
                if df.iloc[i-2]['low'] > df.iloc[i]['high']:
                    gap_upper = df.iloc[i-2]['low']
                    gap_lower = df.iloc[i]['high']
                    
                    is_unfilled = True
                    for j in range(i + 1, len(df)):
                        if df.iloc[j]['high'] >= gap_upper:
                            is_unfilled = False
                            break
                    
                    if is_unfilled:
                        fvgs.append({
                            'upper': gap_upper,
                            'lower': gap_lower,
                            'time': df.iloc[i]['time'],
                            'bars_ago': len(df) - i
                        })
        
        return fvgs
    
    def _get_active_ob_bullish(self, df: pd.DataFrame) -> List[Dict]:
        """
        Get active bullish Order Blocks
        
        ✅ NO LOOK-AHEAD: Order blocks are only valid if:
        1. Strong bearish candle followed by bullish reaction
        2. Reaction has already occurred (not predicted)
        3. Zone hasn't been invalidated
        """
        obs = []
        
        if len(df) < 10:
            return obs
        
        # Look for OBs that have been confirmed by price reaction
        for i in range(len(df) - 5, max(10, len(df) - 30), -1):
            if i >= 2:
                # Strong bearish candle
                candle = df.iloc[i]
                if candle['close'] < candle['open']:
                    body_size = candle['open'] - candle['close']
                    atr = self._calculate_atr_safe(df.iloc[:i+1])
                    
                    # Significant candle (> 1.5x ATR)
                    if body_size > 1.5 * atr:
                        # Check if price has reacted bullishly AFTER this candle
                        has_reacted = False
                        for j in range(i + 1, min(i + 10, len(df))):
                            if df.iloc[j]['low'] <= candle['low'] and df.iloc[j]['close'] > candle['close']:
                                has_reacted = True
                                break
                        
                        if has_reacted:
                            obs.append({
                                'upper': candle['open'],
                                'lower': candle['low'],
                                'time': candle['time'],
                                'bars_ago': len(df) - i
                            })
        
        return obs
    
    def _get_active_ob_bearish(self, df: pd.DataFrame) -> List[Dict]:
        """Get active bearish Order Blocks"""
        obs = []
        
        if len(df) < 10:
            return obs
        
        for i in range(len(df) - 5, max(10, len(df) - 30), -1):
            if i >= 2:
                candle = df.iloc[i]
                if candle['close'] > candle['open']:
                    body_size = candle['close'] - candle['open']
                    atr = self._calculate_atr_safe(df.iloc[:i+1])
                    
                    if body_size > 1.5 * atr:
                        has_reacted = False
                        for j in range(i + 1, min(i + 10, len(df))):
                            if df.iloc[j]['high'] >= candle['high'] and df.iloc[j]['close'] < candle['close']:
                                has_reacted = True
                                break
                        
                        if has_reacted:
                            obs.append({
                                'upper': candle['high'],
                                'lower': candle['open'],
                                'time': candle['time'],
                                'bars_ago': len(df) - i
                            })
        
        return obs


# Global instance
safe_engine = LookAheadSafeEngine()

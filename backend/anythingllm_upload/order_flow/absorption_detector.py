"""
Absorption Detector — Détection liquidité institutionnelle
"""

import logging
import pandas as pd
import numpy as np
from typing import Optional

logger = logging.getLogger(__name__)


class AbsorptionDetector:
    """
    Détecte l'absorption: gros volume + faible range = liquidité absorbe flux
    Signal institutionnel fort
    """
    
    def __init__(self, volume_multiplier: float = 2.0, range_threshold: float = 0.5):
        """
        Args:
            volume_multiplier: Volume doit être X fois la moyenne
            range_threshold: Range bougie < X * ATR
        """
        self.volume_multiplier = volume_multiplier
        self.range_threshold = range_threshold
    
    def detect(self, df: pd.DataFrame, current_index: int = -1) -> Optional[str]:
        """
        Détecte absorption sur bougie actuelle
        
        Args:
            df: DataFrame OHLCV avec colonnes: open, high, low, close, volume
            current_index: Index bougie à analyser (-1 = dernière)
        
        Returns:
            'bullish' | 'bearish' | 'none'
        """
        if df is None or len(df) < 20:
            return 'none'
        
        try:
            current = df.iloc[current_index]
            
            volume_avg = df['volume'].rolling(20).mean().iloc[current_index]
            atr = self._calculate_atr(df, period=14).iloc[current_index]
            
            current_volume = current['volume']
            current_range = current['high'] - current['low']
            body = abs(current['close'] - current['open'])
            
            high_volume = current_volume > (volume_avg * self.volume_multiplier)
            low_range = current_range < (atr * self.range_threshold)
            
            if not (high_volume and low_range):
                return 'none'
            
            bullish_candle = current['close'] > current['open']
            strong_close = current['close'] > (current['low'] + current_range * 0.7)
            strong_open = current['open'] < (current['low'] + current_range * 0.3)
            
            if bullish_candle and strong_close:
                logger.info(f"Absorption BULLISH detected: Vol={current_volume:.0f} ({current_volume/volume_avg:.1f}x avg), Range={current_range:.5f} ({current_range/atr:.2f}x ATR)")
                return 'bullish'
            
            elif not bullish_candle and strong_open:
                logger.info(f"Absorption BEARISH detected: Vol={current_volume:.0f}, Range={current_range:.5f}")
                return 'bearish'
            
            return 'none'
            
        except Exception as e:
            logger.error(f"Error detecting absorption: {e}")
            return 'none'
    
    def _calculate_atr(self, df: pd.DataFrame, period: int = 14) -> pd.Series:
        """Calcule ATR"""
        high = df['high']
        low = df['low']
        close = df['close']
        
        tr1 = high - low
        tr2 = abs(high - close.shift())
        tr3 = abs(low - close.shift())
        
        tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
        atr = tr.rolling(period).mean()
        
        return atr

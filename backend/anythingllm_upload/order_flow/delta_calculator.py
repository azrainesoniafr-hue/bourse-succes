"""
Delta Calculator — Buy Volume vs Sell Volume
"""

import logging
from typing import Dict, List, Optional
from .tick_data_manager import TickDataManager

logger = logging.getLogger(__name__)


class DeltaCalculator:
    """
    Calcule le delta cumulatif (buy_volume - sell_volume)
    Basé sur flags des ticks MT5
    """
    
    TICK_FLAG_BUY = 2
    TICK_FLAG_SELL = 4
    
    def __init__(self, tick_manager: TickDataManager, delta_threshold: int = 300):
        self.tick_manager = tick_manager
        self.delta_threshold = delta_threshold
    
    def calculate(self, symbol: str, timeframe: str = 'M15', bars: int = 5) -> Optional[Dict]:
        """
        Calcule delta sur N bougies
        
        Returns:
            {
                'delta': int,
                'buy_volume': int,
                'sell_volume': int,
                'total_volume': int,
                'delta_positive': bool,
                'delta_negative': bool,
                'strength': str,
                'buy_pressure_ratio': float,
                'sell_pressure_ratio': float
            }
        """
        ticks = self.tick_manager.get_ticks(symbol, timeframe, bars)
        
        if not ticks or len(ticks) == 0:
            logger.warning(f"No ticks available for {symbol} - using candle approximation")
            return None  # Will use calculate_from_candles() as fallback
        
        buy_volume = 0
        sell_volume = 0
        neutral_volume = 0
        
        for tick in ticks:
            volume = tick.get('volume', 0)
            flags = tick.get('flags', 0)
            
            if flags & self.TICK_FLAG_BUY:
                buy_volume += volume
            elif flags & self.TICK_FLAG_SELL:
                sell_volume += volume
            else:
                neutral_volume += volume
        
        delta = buy_volume - sell_volume
        total_volume = buy_volume + sell_volume + neutral_volume
        
        if abs(delta) >= self.delta_threshold * 1.5:
            strength = 'strong'
        elif abs(delta) >= self.delta_threshold:
            strength = 'moderate'
        else:
            strength = 'weak'
        
        result = {
            'delta': delta,
            'buy_volume': buy_volume,
            'sell_volume': sell_volume,
            'neutral_volume': neutral_volume,
            'total_volume': total_volume,
            'delta_positive': delta > self.delta_threshold,
            'delta_negative': delta < -self.delta_threshold,
            'strength': strength,
            'buy_pressure_ratio': buy_volume / total_volume if total_volume > 0 else 0.5,
            'sell_pressure_ratio': sell_volume / total_volume if total_volume > 0 else 0.5
        }
        
        logger.info(f"{symbol} Delta: {delta} ({strength}) | Buy: {buy_volume} | Sell: {sell_volume}")
        
        return result
    
    def calculate_from_candles(self, df, bars: int = 5) -> Optional[Dict]:
        """
        Approximation delta depuis bougies (pour backtest sans ticks)
        Basé sur close vs open et volume
        
        Args:
            df: DataFrame avec colonnes open, high, low, close, volume
            bars: Nombre de bougies à analyser
        
        Returns:
            Dict avec delta approximé
        """
        if df is None or len(df) < bars:
            return None
        
        recent = df.tail(bars)
        buy_volume = 0
        sell_volume = 0
        
        for _, row in recent.iterrows():
            volume = row.get('volume', row.get('tick_volume', 1000))
            high = row['high']
            low = row['low']
            open_price = row['open']
            close = row['close']
            
            candle_range = high - low if high > low else 0.0001
            
            if close > open_price:  # Bougie haussière
                # Plus le corps est grand vs range, plus c'est acheteur
                body_ratio = (close - open_price) / candle_range
                buy_volume += volume * (0.5 + body_ratio * 0.5)
                sell_volume += volume * (0.5 - body_ratio * 0.5)
            else:  # Bougie baissière
                body_ratio = (open_price - close) / candle_range
                sell_volume += volume * (0.5 + body_ratio * 0.5)
                buy_volume += volume * (0.5 - body_ratio * 0.5)
        
        delta = buy_volume - sell_volume
        total_volume = buy_volume + sell_volume
        
        if abs(delta) >= self.delta_threshold * 1.5:
            strength = 'strong'
        elif abs(delta) >= self.delta_threshold:
            strength = 'moderate'
        else:
            strength = 'weak'
        
        result = {
            'delta': delta,
            'buy_volume': buy_volume,
            'sell_volume': sell_volume,
            'total_volume': total_volume,
            'delta_positive': delta > self.delta_threshold,
            'delta_negative': delta < -self.delta_threshold,
            'strength': strength,
            'buy_pressure_ratio': buy_volume / total_volume if total_volume > 0 else 0.5,
            'sell_pressure_ratio': sell_volume / total_volume if total_volume > 0 else 0.5,
            'approximation': True
        }
        
        return result
    
    def is_delta_sustained(self, symbol: str, timeframe: str = 'M15', min_bars: int = 3) -> bool:
        """
        Vérifie si delta positif est soutenu sur plusieurs bougies
        """
        ticks = self.tick_manager.get_ticks(symbol, timeframe, min_bars)
        
        if not ticks:
            return False
        
        result = self.calculate(symbol, timeframe, min_bars)
        
        if result and result['delta'] > self.delta_threshold * min_bars:
            return True
        
        return False

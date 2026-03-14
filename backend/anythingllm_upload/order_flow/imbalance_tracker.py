"""
Imbalance Tracker — Déséquilibre Bid/Ask
"""

import logging
from typing import Dict, Optional, List

logger = logging.getLogger(__name__)


class ImbalanceTracker:
    """
    Calcule ratio bid/ask pour détecter déséquilibres de liquidité
    """
    
    def __init__(self, bullish_threshold: float = 1.3, bearish_threshold: float = 0.77):
        self.bullish_threshold = bullish_threshold
        self.bearish_threshold = bearish_threshold
    
    def calculate(self, ticks: List[Dict]) -> Optional[Dict]:
        """
        Calcule imbalance depuis ticks
        
        Returns:
            {
                'bid_volume': int,
                'ask_volume': int,
                'ratio': float,
                'imbalance_type': str,
                'strength': float
            }
        """
        if not ticks or len(ticks) == 0:
            return None
        
        bid_volume = 0
        ask_volume = 0
        
        for tick in ticks:
            volume = tick.get('volume', 0)
            flags = tick.get('flags', 0)
            
            if flags & 2:  # BUY = ask hit
                ask_volume += volume
            elif flags & 4:  # SELL = bid hit
                bid_volume += volume
        
        total = bid_volume + ask_volume
        
        if total == 0:
            ratio = 1.0
        else:
            ratio = bid_volume / ask_volume if ask_volume > 0 else 2.0
        
        if ratio >= self.bullish_threshold:
            imbalance_type = 'bullish'
            strength = (ratio - self.bullish_threshold) / self.bullish_threshold
        elif ratio <= self.bearish_threshold:
            imbalance_type = 'bearish'
            strength = (self.bearish_threshold - ratio) / self.bearish_threshold
        else:
            imbalance_type = 'neutral'
            strength = 0.0
        
        result = {
            'bid_volume': bid_volume,
            'ask_volume': ask_volume,
            'total_volume': total,
            'ratio': ratio,
            'imbalance_type': imbalance_type,
            'strength': min(strength, 1.0)
        }
        
        logger.debug(f"Imbalance: {imbalance_type} (ratio={ratio:.2f})")
        
        return result

"""
risk_manager_dynamic.py
Risk adaptatif selon qualite setup, streak et symbole
"""

import logging
from typing import Dict, List

logger = logging.getLogger(__name__)


class DynamicRiskManager:
    """
    Ajuste risk par trade selon:
    1. Score du setup (qualite signal)
    2. Winning streak (confiance)
    3. Performance symbole
    4. Portfolio heat (exposition actuelle)
    """
    
    def __init__(self, config: dict = None):
        config = config or {}
        self.base_risk = config.get('base_risk', 0.8)
        self.max_risk = config.get('max_risk', 1.5)
        self.min_risk = config.get('min_risk', 0.5)
        self.score_high = config.get('score_threshold_high', 16)
        self.score_low = config.get('score_threshold_low', 12)
        
        # Track performance
        self.recent_trades: List[Dict] = []
        
        # Performance historique par symbole (basee sur backtests)
        self.symbol_performance = {
            'USDJPY': {'wr': 63.6, 'mult': 1.3},   # Meilleur WR
            'GBPJPY': {'wr': 56.0, 'mult': 1.2},
            'EURJPY': {'wr': 60.0, 'mult': 1.15},
            'GBPUSD': {'wr': 40.5, 'mult': 1.0},
            'EURUSD': {'wr': 31.2, 'mult': 0.7},   # A eviter
            'XAUUSD': {'wr': 50.0, 'mult': 0.8}
        }
        
    def calculate_risk(self, setup_score: int, symbol: str, 
                      current_positions: int = 0) -> float:
        """
        Calcule risk optimal pour ce trade
        
        Args:
            setup_score: Score du setup (0-20)
            symbol: Symbole a trader
            current_positions: Nombre positions ouvertes
            
        Returns:
            float: Risk en % (ex: 1.2 = 1.2%)
        """
        # === FACTEUR 1: Score Setup ===
        if setup_score >= self.score_high:
            score_multiplier = 1.5  # Setup excellent
        elif setup_score >= 14:
            score_multiplier = 1.2  # Setup bon
        elif setup_score >= self.score_low:
            score_multiplier = 1.0  # Setup acceptable
        else:
            score_multiplier = 0.7  # Setup limite
        
        # === FACTEUR 2: Winning Streak ===
        streak_multiplier = self._calculate_streak_multiplier()
        
        # === FACTEUR 3: Symbole Performance ===
        symbol_multiplier = self._get_symbol_multiplier(symbol)
        
        # === FACTEUR 4: Portfolio Heat ===
        heat_multiplier = 1.0 - (current_positions * 0.15)
        heat_multiplier = max(heat_multiplier, 0.7)
        
        # === CALCUL FINAL ===
        risk = self.base_risk * score_multiplier * streak_multiplier * symbol_multiplier * heat_multiplier
        risk = max(self.min_risk, min(risk, self.max_risk))
        
        logger.info(
            f"Dynamic Risk: base={self.base_risk}% x score={score_multiplier:.2f} "
            f"x streak={streak_multiplier:.2f} x sym={symbol_multiplier:.2f} "
            f"x heat={heat_multiplier:.2f} = {risk:.2f}%"
        )
        
        return round(risk, 2)
    
    def _calculate_streak_multiplier(self) -> float:
        """Augmente/diminue risk selon streak recent"""
        if len(self.recent_trades) < 3:
            return 1.0
        
        last_3 = self.recent_trades[-3:]
        wins = sum(1 for t in last_3 if t.get('result') == 'win')
        
        if wins == 3:
            return 1.3   # 3 wins consecutifs
        elif wins >= 2:
            return 1.15  # 2/3 wins
        elif wins == 0:
            return 0.7   # 3 losses - prudence
        return 1.0
    
    def _get_symbol_multiplier(self, symbol: str) -> float:
        """Ajuste risk selon performance symbole"""
        if symbol in self.symbol_performance:
            return self.symbol_performance[symbol]['mult']
        return 1.0
    
    def record_trade(self, symbol: str, result: str, pnl: float):
        """Enregistre resultat trade pour tracking streak"""
        self.recent_trades.append({
            'symbol': symbol,
            'result': result,
            'pnl': pnl
        })
        if len(self.recent_trades) > 10:
            self.recent_trades.pop(0)
    
    def get_stats(self) -> Dict:
        """Retourne stats du manager"""
        if not self.recent_trades:
            return {'trades': 0, 'wins': 0, 'streak_mult': 1.0}
        
        wins = sum(1 for t in self.recent_trades if t.get('result') == 'win')
        return {
            'trades': len(self.recent_trades),
            'wins': wins,
            'wr': wins / len(self.recent_trades) * 100,
            'streak_mult': self._calculate_streak_multiplier()
        }


# Instance globale
dynamic_risk_manager = DynamicRiskManager()

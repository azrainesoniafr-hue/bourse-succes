"""
Système de Corrélation Multi-Actifs
Permet de trader des actifs corrélés (ex: SELL GBPUSD -> BUY EURJPY)
"""
import logging
from typing import Dict, List, Tuple, Optional

logger = logging.getLogger(__name__)


class MultiAssetCorrelation:
    """
    Gère les corrélations entre actifs pour des trades simultanés
    
    Principe: Si GBPUSD baisse, EURJPY monte souvent (corrélation inverse)
    Le bot peut donc entrer 2 positions complémentaires
    """
    
    def __init__(self):
        # Matrice de corrélation des paires Forex
        # Format: {paire1: {paire2: (type_correlation, force)}}
        # type_correlation: 'positive' (même direction) ou 'negative' (inverse)
        # force: 0.0 à 1.0 (0.7+ = corrélation forte)
        
        self.CORRELATIONS = self._build_correlation_matrix()
    
    def _build_correlation_matrix(self) -> Dict:
        """
        Construit la matrice de corrélation entre paires
        
        Basé sur les corrélations historiques réelles:
        - USD pairs vs EUR pairs (inverse généralement)
        - Paires avec devise commune (corrélation positive)
        - Cross pairs (corrélations complexes)
        """
        correlations = {}
        
        # ===== CORRELATIONS FOREX MAJEURES =====
        
        # EURUSD vs autres
        correlations['EURUSD'] = {
            'GBPUSD': ('positive', 0.85),      # Forte corrélation positive
            'AUDUSD': ('positive', 0.75),      # Corrélation positive moyenne
            'NZDUSD': ('positive', 0.70),      # Corrélation positive
            'USDCHF': ('negative', 0.90),      # Très forte corrélation inverse
            'USDJPY': ('negative', 0.65),      # Corrélation inverse moyenne
            'USDCAD': ('negative', 0.70),      # Corrélation inverse
            'EURJPY': ('positive', 0.80),      # Positive (EUR commun)
            'EURGBP': ('positive', 0.60),      # Positive modérée
            'EURCAD': ('positive', 0.75),      # Positive
        }
        
        # GBPUSD vs autres
        correlations['GBPUSD'] = {
            'EURUSD': ('positive', 0.85),
            'AUDUSD': ('positive', 0.70),
            'USDCHF': ('negative', 0.85),
            'USDJPY': ('negative', 0.60),
            'GBPJPY': ('positive', 0.75),
            'EURGBP': ('negative', 0.50),      # Complexe
            'EURJPY': ('positive', 0.70),      # Via EUR
        }
        
        # USDJPY vs autres
        correlations['USDJPY'] = {
            'EURUSD': ('negative', 0.65),
            'GBPUSD': ('negative', 0.60),
            'USDCHF': ('positive', 0.55),
            'USDCAD': ('positive', 0.50),
            'EURJPY': ('negative', 0.40),      # Complexe
            'GBPJPY': ('negative', 0.35),
        }
        
        # AUDUSD vs autres
        correlations['AUDUSD'] = {
            'EURUSD': ('positive', 0.75),
            'GBPUSD': ('positive', 0.70),
            'NZDUSD': ('positive', 0.95),      # Très forte (proximité géo)
            'USDCHF': ('negative', 0.75),
            'USDJPY': ('negative', 0.50),
            'USDCAD': ('negative', 0.60),
        }
        
        # USDCHF vs autres
        correlations['USDCHF'] = {
            'EURUSD': ('negative', 0.90),
            'GBPUSD': ('negative', 0.85),
            'AUDUSD': ('negative', 0.75),
            'USDJPY': ('positive', 0.55),
            'USDCAD': ('positive', 0.60),
        }
        
        # USDCAD vs autres
        correlations['USDCAD'] = {
            'EURUSD': ('negative', 0.70),
            'GBPUSD': ('negative', 0.65),
            'AUDUSD': ('negative', 0.60),
            'USDCHF': ('positive', 0.60),
            'USDJPY': ('positive', 0.50),
        }
        
        # NZDUSD vs autres
        correlations['NZDUSD'] = {
            'EURUSD': ('positive', 0.70),
            'AUDUSD': ('positive', 0.95),      # Très forte
            'GBPUSD': ('positive', 0.65),
            'USDCHF': ('negative', 0.70),
        }
        
        # Cross pairs EUR
        correlations['EURJPY'] = {
            'EURUSD': ('positive', 0.80),
            'GBPUSD': ('positive', 0.70),
            'USDJPY': ('negative', 0.40),
            'GBPJPY': ('positive', 0.85),
            'AUDJPY': ('positive', 0.75),
        }
        
        correlations['EURGBP'] = {
            'EURUSD': ('positive', 0.60),
            'GBPUSD': ('negative', 0.50),
            'EURJPY': ('positive', 0.55),
        }
        
        correlations['EURCAD'] = {
            'EURUSD': ('positive', 0.75),
            'USDCAD': ('negative', 0.70),
        }
        
        # Cross pairs GBP
        correlations['GBPJPY'] = {
            'GBPUSD': ('positive', 0.75),
            'EURJPY': ('positive', 0.85),
            'USDJPY': ('negative', 0.35),
        }
        
        # Cross pairs AUD
        correlations['AUDJPY'] = {
            'AUDUSD': ('positive', 0.80),
            'EURJPY': ('positive', 0.75),
            'NZDJPY': ('positive', 0.90),
        }
        
        correlations['AUDCAD'] = {
            'AUDUSD': ('positive', 0.75),
            'USDCAD': ('negative', 0.70),
        }
        
        # Cross pairs NZD
        correlations['NZDJPY'] = {
            'NZDUSD': ('positive', 0.80),
            'AUDJPY': ('positive', 0.90),
        }
        
        # ===== CORRELATIONS GOLD (XAUUSD) =====
        correlations['XAUUSD'] = {
            'EURUSD': ('positive', 0.70),      # Or monte quand USD faible
            'USDCHF': ('negative', 0.65),      # CHF = valeur refuge
            'USDJPY': ('negative', 0.50),
            'AUDUSD': ('positive', 0.60),      # AUD lié aux commodités
        }
        
        # ===== CORRELATIONS CRYPTO (BTCUSD, ETHUSD) =====
        correlations['BTCUSD'] = {
            'ETHUSD': ('positive', 0.85),      # Forte corrélation crypto
            'EURUSD': ('positive', 0.30),      # Faible corrélation
            'XAUUSD': ('positive', 0.40),      # Risk-on asset
        }
        
        correlations['ETHUSD'] = {
            'BTCUSD': ('positive', 0.85),
            'EURUSD': ('positive', 0.25),
        }
        
        return correlations
    
    def get_correlated_pairs(self, symbol: str, signal: str, 
                             min_correlation: float = 0.70) -> List[Tuple[str, str, float]]:
        """
        Retourne les paires corrélées pour un trade donné
        
        Args:
            symbol: Paire tradée (ex: 'GBPUSD')
            signal: Signal du trade ('BUY' ou 'SELL')
            min_correlation: Corrélation minimum requise (0.70 = forte)
        
        Returns:
            Liste de tuples (paire_correlée, signal_corrélé, force_correlation)
            
        Example:
            >>> get_correlated_pairs('GBPUSD', 'SELL', 0.70)
            [('USDCHF', 'BUY', 0.85), ('EURJPY', 'SELL', 0.70)]
        """
        if symbol not in self.CORRELATIONS:
            logger.debug(f"Pas de corrélations définies pour {symbol}")
            return []
        
        correlated = []
        
        for corr_symbol, (corr_type, strength) in self.CORRELATIONS[symbol].items():
            # Filtrer par force de corrélation
            if strength < min_correlation:
                continue
            
            # Déterminer le signal corrélé
            if corr_type == 'positive':
                # Corrélation positive: même direction
                corr_signal = signal
            else:  # negative
                # Corrélation négative: direction inverse
                corr_signal = 'SELL' if signal == 'BUY' else 'BUY'
            
            correlated.append((corr_symbol, corr_signal, strength))
        
        # Trier par force de corrélation (plus forte en premier)
        correlated.sort(key=lambda x: x[2], reverse=True)
        
        logger.info(f"📊 Corrélations pour {signal} {symbol} (min {min_correlation}):")
        for pair, sig, str in correlated[:3]:  # Top 3
            logger.info(f"   -> {sig} {pair} (corrélation: {str:.2f})")
        
        return correlated
    
    def get_correlation_strength(self, symbol1: str, symbol2: str) -> Optional[Tuple[str, float]]:
        """
        Retourne la force et le type de corrélation entre 2 symboles
        
        Returns:
            (type_correlation, strength) ou None si pas de corrélation
        """
        if symbol1 in self.CORRELATIONS and symbol2 in self.CORRELATIONS[symbol1]:
            return self.CORRELATIONS[symbol1][symbol2]
        
        # Essayer l'inverse
        if symbol2 in self.CORRELATIONS and symbol1 in self.CORRELATIONS[symbol2]:
            return self.CORRELATIONS[symbol2][symbol1]
        
        return None
    
    def should_trade_correlated(self, primary_symbol: str, primary_signal: str,
                                correlation_min: float = 0.75,
                                max_correlated_trades: int = 2) -> List[Dict]:
        """
        Détermine si on doit trader des paires corrélées en complément
        
        Args:
            primary_symbol: Paire principale
            primary_signal: Signal principal (BUY/SELL)
            correlation_min: Corrélation minimum (0.75 = très forte)
            max_correlated_trades: Nombre max de trades corrélés
        
        Returns:
            Liste de trades corrélés recommandés
            [{'symbol': 'USDCHF', 'signal': 'BUY', 'correlation': 0.85, 'reason': '...'}]
        """
        correlated_pairs = self.get_correlated_pairs(
            primary_symbol, primary_signal, correlation_min
        )
        
        if not correlated_pairs:
            return []
        
        recommendations = []
        
        for pair, signal, strength in correlated_pairs[:max_correlated_trades]:
            recommendations.append({
                'symbol': pair,
                'signal': signal,
                'correlation': strength,
                'reason': f"Corrélation {strength:.0%} avec {primary_signal} {primary_symbol}",
                'priority': 'high' if strength >= 0.85 else 'medium'
            })
        
        return recommendations


# Instance globale
multi_asset_correlation = MultiAssetCorrelation()




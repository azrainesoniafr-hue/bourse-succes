"""
Correlation Manager - Détecte les corrélations entre paires forex
pour éviter la surexposition au risque
"""
from typing import Dict, List, Tuple
import logging

logger = logging.getLogger(__name__)


class CorrelationManager:
    """Gère les corrélations entre paires forex pour éviter la surexposition"""
    
    # Matrice de corrélation approximative des paires majeures
    # 1.0 = corrélation parfaite, -1.0 = corrélation inverse parfaite
    # ⚠️ RÈGLE : Seuil à 0.70 pour éviter toute surexposition
    CORRELATION_MATRIX = {
        # ========== EUR PAIRS ==========
        ("EURUSD", "GBPUSD"): 0.85,  # Très corrélées (même direction USD)
        ("EURUSD", "AUDUSD"): 0.75,
        ("EURUSD", "NZDUSD"): 0.70,
        ("EURUSD", "USDCHF"): -0.90,  # Inverse (CHF suit EUR)
        ("EURUSD", "USDJPY"): -0.60,
        ("EURUSD", "EURJPY"): 0.95,  # Très corrélées
        ("EURUSD", "EURGBP"): 0.60,
        ("EURUSD", "EURCAD"): 0.78,
        ("EURUSD", "EURAUD"): 0.72,
        
        # ========== GBP PAIRS ==========
        # ⚠️ CRITIQUE : GBPUSD et GBPJPY = 0.93 (BLOQUER SI L'UN EST OUVERT)
        ("GBPUSD", "GBPJPY"): 0.93,  # Très corrélées - NE PAS TRADER ENSEMBLE
        ("GBPUSD", "AUDUSD"): 0.70,
        ("GBPUSD", "NZDUSD"): 0.65,
        ("GBPUSD", "USDCHF"): -0.80,
        ("GBPUSD", "USDJPY"): -0.55,
        ("GBPUSD", "EURGBP"): -0.70,  # Inverse
        ("GBPUSD", "GBPAUD"): 0.85,
        ("GBPUSD", "GBPCAD"): 0.88,
        ("GBPUSD", "GBPCHF"): 0.91,
        ("GBPUSD", "GBPNZD"): 0.82,
        
        # GBPJPY avec autres paires
        ("GBPJPY", "EURJPY"): 0.92,  # Très corrélées
        ("GBPJPY", "USDJPY"): 0.85,
        ("GBPJPY", "AUDJPY"): 0.83,
        ("GBPJPY", "GBPAUD"): 0.87,
        ("GBPJPY", "GBPCAD"): 0.86,
        ("GBPJPY", "GBPCHF"): 0.89,
        ("GBPJPY", "GBPNZD"): 0.84,
        
        # Autres GBP cross
        ("GBPAUD", "GBPCAD"): 0.92,
        ("GBPAUD", "GBPCHF"): 0.88,
        ("GBPAUD", "GBPNZD"): 0.95,  # Très corrélées
        ("GBPCAD", "GBPCHF"): 0.90,
        ("GBPCAD", "GBPNZD"): 0.87,
        ("GBPCHF", "GBPNZD"): 0.86,
        
        # ========== JPY PAIRS (TOUTES TRÈS CORRÉLÉES) ==========
        ("USDJPY", "EURJPY"): 0.88,
        ("USDJPY", "AUDJPY"): 0.82,
        ("USDJPY", "NZDJPY"): 0.80,
        ("USDJPY", "CADJPY"): 0.79,
        ("USDJPY", "CHFJPY"): 0.83,
        ("EURJPY", "AUDJPY"): 0.85,
        ("EURJPY", "NZDJPY"): 0.82,
        ("EURJPY", "CADJPY"): 0.81,
        ("EURJPY", "CHFJPY"): 0.86,
        ("AUDJPY", "NZDJPY"): 0.93,  # Très corrélées (commodités)
        ("AUDJPY", "CADJPY"): 0.84,
        ("AUDJPY", "CHFJPY"): 0.81,
        ("NZDJPY", "CADJPY"): 0.82,
        ("NZDJPY", "CHFJPY"): 0.79,
        ("CADJPY", "CHFJPY"): 0.77,
        
        # ========== AUD/NZD PAIRS (COMMODITÉS) ==========
        ("AUDUSD", "NZDUSD"): 0.95,  # Très corrélées (commodités)
        ("AUDUSD", "AUDJPY"): 0.90,
        ("AUDUSD", "AUDCAD"): 0.88,
        ("AUDUSD", "AUDCHF"): 0.86,
        ("AUDUSD", "AUDNZD"): 0.92,
        ("NZDUSD", "AUDJPY"): 0.85,
        ("NZDUSD", "NZDJPY"): 0.89,
        ("NZDUSD", "AUDNZD"): -0.91,  # Inverse
        ("NZDUSD", "NZDCAD"): 0.87,
        ("NZDUSD", "NZDCHF"): 0.84,
        ("AUDCAD", "NZDCAD"): 0.93,
        ("AUDNZD", "AUDJPY"): 0.75,
        ("AUDNZD", "NZDJPY"): -0.73,
        
        # ========== CHF PAIRS ==========
        ("USDCHF", "USDJPY"): 0.75,
        ("USDCHF", "AUDCHF"): -0.82,
        ("USDCHF", "NZDCHF"): -0.79,
        ("USDCHF", "CADCHF"): -0.77,
        ("USDCHF", "CHFJPY"): 0.80,
        ("AUDCHF", "NZDCHF"): 0.93,
        ("AUDCHF", "CADCHF"): 0.85,
        ("NZDCHF", "CADCHF"): 0.84,
        
        # ========== CAD PAIRS ==========
        ("USDCAD", "EURCAD"): -0.85,
        ("USDCAD", "AUDCAD"): -0.80,
        ("USDCAD", "NZDCAD"): -0.78,
        ("USDCAD", "CADCHF"): -0.82,
        ("USDCAD", "CADJPY"): 0.73,
        ("EURCAD", "AUDCAD"): 0.86,
        ("EURCAD", "NZDCAD"): 0.83,
        
        # ========== XAU (OR) - 9 ACTIFS ==========
        ("XAUUSD", "EURUSD"): 0.50,
        ("XAUUSD", "GBPUSD"): 0.45,
        ("XAUUSD", "USDJPY"): -0.40,
        ("XAUUSD", "GBPJPY"): 0.35,
        ("XAUUSD", "EURJPY"): 0.40,
        ("XAUUSD", "USDCHF"): -0.55,
        ("XAUUSD", "AUDUSD"): 0.52,
        
        # ========== XAG (ARGENT) - 9 ACTIFS ==========
        ("XAGUSD", "XAUUSD"): 0.92,  # Or et Argent très corrélés
        ("XAGUSD", "EURUSD"): 0.48,
        ("XAGUSD", "GBPUSD"): 0.42,
        ("XAGUSD", "USDJPY"): -0.38,
        ("XAGUSD", "GBPJPY"): 0.32,
        ("XAGUSD", "EURJPY"): 0.38,
        
        # ========== INDICES US - 9 ACTIFS ==========
        # US100 (Nasdaq) et US500 (S&P500)
        ("US100", "US500"): 0.95,  # Très corrélés - NE PAS TRADER ENSEMBLE
        ("US100.cash", "US500.cash"): 0.95,  # Alias avec .cash
        # Measured 2026-11-05 on 500 daily bars of the FTMO terminal: these were read as 0.
        ("US30.cash", "US100.cash"): 0.77,
        ("US30.cash", "US500.cash"): 0.90,
        ("USOIL.cash", "UKOIL.cash"): 0.97,
        ("GBPUSD", "NZDUSD"): 0.75,
        
        # US100 avec forex
        ("US100", "EURUSD"): 0.35,
        ("US100", "GBPUSD"): 0.30,
        ("US100", "USDJPY"): 0.55,
        ("US100", "GBPJPY"): 0.50,
        ("US100", "EURJPY"): 0.45,
        ("US100", "XAUUSD"): 0.25,
        ("US100", "XAGUSD"): 0.20,
        ("US100.cash", "EURUSD"): 0.35,
        ("US100.cash", "GBPUSD"): 0.30,
        ("US100.cash", "USDJPY"): 0.55,
        ("US100.cash", "GBPJPY"): 0.50,
        ("US100.cash", "EURJPY"): 0.45,
        ("US100.cash", "XAUUSD"): 0.25,
        ("US100.cash", "XAGUSD"): 0.20,
        
        # US500 avec forex
        ("US500", "EURUSD"): 0.32,
        ("US500", "GBPUSD"): 0.28,
        ("US500", "USDJPY"): 0.52,
        ("US500", "GBPJPY"): 0.48,
        ("US500", "EURJPY"): 0.42,
        ("US500", "XAUUSD"): 0.22,
        ("US500", "XAGUSD"): 0.18,
        ("US500.cash", "EURUSD"): 0.32,
        ("US500.cash", "GBPUSD"): 0.28,
        ("US500.cash", "USDJPY"): 0.52,
        ("US500.cash", "GBPJPY"): 0.48,
        ("US500.cash", "EURJPY"): 0.42,
        ("US500.cash", "XAUUSD"): 0.22,
        ("US500.cash", "XAGUSD"): 0.18,
        
        # ========== AUTRES INDICES ==========
        ("US30", "USDJPY"): 0.65,
        ("US30", "XAUUSD"): 0.30,
        ("US30", "SPX500"): 0.98,
        ("US30", "NAS100"): 0.92,
        ("SPX500", "NAS100"): 0.95,
    }
    
    # ⚠️ SEUIL RÉDUIT À 0.70 (au lieu de 0.80) pour être plus strict
    # Toute corrélation > 0.70 (en valeur absolue) bloquera le trade
    HIGH_CORRELATION_THRESHOLD = 0.70
    
    def __init__(self):
        """Initialise le gestionnaire de corrélation"""
        self.correlation_cache = self._build_symmetric_matrix()
    
    def _build_symmetric_matrix(self) -> Dict[Tuple[str, str], float]:
        """Construit une matrice symétrique (A-B = B-A)"""
        matrix = {}
        for (pair1, pair2), corr in self.CORRELATION_MATRIX.items():
            matrix[(pair1, pair2)] = corr
            matrix[(pair2, pair1)] = corr  # Symétrique
        return matrix
    
    def get_correlation(self, pair1: str, pair2: str) -> float:
        """
        Obtient la corrélation entre deux paires
        
        Returns:
            float: Corrélation entre -1.0 et 1.0 (0 si inconnue)
        """
        if pair1 == pair2:
            return 1.0
        
        key = (pair1, pair2)
        return self.correlation_cache.get(key, 0.0)
    
    def are_highly_correlated(self, pair1: str, pair2: str) -> bool:
        """
        Vérifie si deux paires sont fortement corrélées
        
        Returns:
            bool: True si corrélation > seuil (en valeur absolue)
        """
        corr = abs(self.get_correlation(pair1, pair2))
        return corr >= self.HIGH_CORRELATION_THRESHOLD
    
    def get_correlated_pairs(self, symbol: str, open_positions: List[str]) -> List[Tuple[str, float]]:
        """
        Trouve toutes les paires ouvertes fortement corrélées avec le symbole
        
        Args:
            symbol: Paire à vérifier
            open_positions: Liste des symboles avec positions ouvertes
            
        Returns:
            List de (symbol, correlation) pour les paires fortement corrélées
        """
        correlated = []
        for open_symbol in open_positions:
            if open_symbol != symbol:
                corr = self.get_correlation(symbol, open_symbol)
                if abs(corr) >= self.HIGH_CORRELATION_THRESHOLD:
                    correlated.append((open_symbol, corr))
        
        return correlated
    
    def get_currencies(self, symbol: str) -> Tuple[str, str]:
        """
        Extrait les deux devises d'une paire forex
        Ex: EURUSD -> ('EUR', 'USD'), XAUUSD -> ('XAU', 'USD')
        """
        symbol = symbol.replace('.cash', '').upper()
        
        # Indices - pas de devise à extraire
        if symbol in ['US100', 'US500', 'US30', 'SPX500', 'NAS100']:
            return (symbol, '')
        
        # Paires forex standard (6 caractères)
        if len(symbol) == 6:
            return (symbol[:3], symbol[3:])
        
        # XAUUSD, XAGUSD (métaux)
        if symbol.startswith('XAU') or symbol.startswith('XAG'):
            return (symbol[:3], symbol[3:])
        
        return (symbol, '')
    
    def has_currency_overlap(self, symbol: str, open_positions: List[str]) -> Tuple[bool, str]:
        """
        Vérifie si le symbole partage une devise avec une position ouverte
        Ex: EURUSD ne peut pas trader si USDJPY est ouvert (même USD)
        
        Args:
            symbol: Symbole à trader
            open_positions: Liste des symboles avec positions ouvertes
            
        Returns:
            (has_overlap, blocking_symbol): True si overlap + symbole bloquant
        """
        new_base, new_quote = self.get_currencies(symbol)
        
        for open_symbol in open_positions:
            if open_symbol == symbol:
                continue
                
            open_base, open_quote = self.get_currencies(open_symbol)
            
            # Vérifier si une devise est commune
            new_currencies = {new_base, new_quote} - {''}
            open_currencies = {open_base, open_quote} - {''}
            
            common = new_currencies & open_currencies
            if common:
                common_currency = list(common)[0]
                logger.warning(f"⛔ Devise commune {common_currency}: {symbol} bloqué par {open_symbol}")
                return True, f"{open_symbol} (devise {common_currency})"
        
        return False, ""
    
    def can_open_trade(self, symbol: str, open_positions: List[str], 
                       max_correlated_trades: int = 0) -> Tuple[bool, str]:
        """
        Vérifie si on peut ouvrir un trade sur ce symbole sans surexposition
        
        ⚠️ RÈGLE PRINCIPALE: Pas de paire corrélée (>70%) ouverte
        Ex: Si EURUSD ouvert, GBPUSD bloqué (corrélation 0.85)
        
        Args:
            symbol: Symbole à trader
            open_positions: Liste des symboles avec positions ouvertes
            max_correlated_trades: Nombre max de trades corrélés autorisés (0 = aucun)
            
        Returns:
            (can_open, reason): True si autorisé, False sinon + raison
        """
        # ⚠️ CHECK: Corrélation forte (>0.70)
        correlated = self.get_correlated_pairs(symbol, open_positions)
        
        if len(correlated) > max_correlated_trades:
            corr_str = ", ".join([f"{s} ({c:.2f})" for s, c in correlated])
            reason = f"⛔ Corrélation trop forte avec: {corr_str}"
            logger.warning(f"Trade bloqué sur {symbol}: {reason}")
            return False, reason
        
        return True, "OK"
    
    def get_risk_multiplier(self, open_positions: List[str]) -> float:
        """
        Calcule un multiplicateur de risque basé sur les corrélations
        Plus il y a de paires corrélées ouvertes, plus le risque est réduit
        
        Returns:
            float: Multiplicateur entre 0.5 et 1.0
        """
        if len(open_positions) <= 1:
            return 1.0
        
        # Calculer la corrélation moyenne entre toutes les paires ouvertes
        total_corr = 0.0
        count = 0
        
        for i, pair1 in enumerate(open_positions):
            for pair2 in open_positions[i+1:]:
                corr = abs(self.get_correlation(pair1, pair2))
                total_corr += corr
                count += 1
        
        if count == 0:
            return 1.0
        
        avg_corr = total_corr / count
        
        # Si corrélation moyenne > 0.7, réduire le risque
        if avg_corr > 0.7:
            multiplier = 1.0 - (avg_corr - 0.7) * 1.5  # Réduit jusqu'à 50%
            return max(0.5, min(1.0, multiplier))
        
        return 1.0
    
    def can_open_position_advanced(self, new_symbol: str, new_direction: str,
                                   open_positions: List[Dict],
                                   max_total: int = 2,
                                   max_jpy: int = 2,
                                   max_gbp: int = 1) -> Dict:
        """
        Vérifie si nouvelle position respecte règles avancées
        Optimisé pour USDJPY/GBPJPY/EURJPY/GBPUSD
        
        Args:
            new_symbol: Symbole à ouvrir
            new_direction: 'BUY' ou 'SELL'
            open_positions: Liste de {'symbol': str, 'direction': str, 'profit': float}
            max_total: Max positions simultanées
            max_jpy: Max paires JPY simultanées
            max_gbp: Max paires GBP simultanées
        
        Returns:
            {'allowed': bool, 'reason': str, 'risk_level': str}
        """
        # CHECK 1: Max Total
        if len(open_positions) >= max_total:
            return {
                'allowed': False,
                'reason': f'Max total positions ({max_total})',
                'risk_level': 'blocked'
            }
        
        # CHECK 2: JPY Exposure (CRITIQUE)
        jpy_count = sum(1 for p in open_positions if 'JPY' in p.get('symbol', ''))
        if 'JPY' in new_symbol and jpy_count >= max_jpy:
            return {
                'allowed': False,
                'reason': f'Max JPY positions ({max_jpy}) - Risk intervention BoJ',
                'risk_level': 'high'
            }
        
        # CHECK 3: GBP Exposure
        gbp_count = sum(1 for p in open_positions if 'GBP' in p.get('symbol', ''))
        if 'GBP' in new_symbol and gbp_count >= max_gbp:
            return {
                'allowed': False,
                'reason': f'Max GBP positions ({max_gbp})',
                'risk_level': 'medium'
            }
        
        # CHECK 4: strong correlation, whatever the direction. Same exposure stacks the risk of one
        # trade idea; opposite exposure is a hedge on correlated instruments. FTMO names both.
        for pos in open_positions:
            corr = self.get_correlation(new_symbol, pos.get('symbol', ''))
            if abs(corr) >= self.HIGH_CORRELATION_THRESHOLD:   # 0.70 itself blocks, like get_correlated_pairs
                return {
                    'allowed': False,
                    'reason': f"High correlation with {pos['symbol']} ({corr:.2f})",
                    'risk_level': 'high'
                }
        
        # CHECK 5: Même Paire Direction Inverse
        for pos in open_positions:
            if pos.get('symbol') == new_symbol and pos.get('direction') != new_direction:
                return {
                    'allowed': False,
                    'reason': f'Inverse position exists: {new_symbol} {pos["direction"]}',
                    'risk_level': 'blocked'
                }
        
        # Évaluation Risque Global
        risk_level = self._calculate_portfolio_risk_level(new_symbol, new_direction, open_positions)
        
        return {
            'allowed': True,
            'reason': 'All checks passed',
            'risk_level': risk_level
        }
    
    def _calculate_portfolio_risk_level(self, new_symbol: str, new_direction: str,
                                        open_positions: List[Dict]) -> str:
        """Évalue niveau risque global du portfolio"""
        if not open_positions:
            return 'low'
        
        correlations = []
        for pos in open_positions:
            corr = self.get_correlation(new_symbol, pos.get('symbol', ''))
            if pos.get('direction') == new_direction and corr > 0:
                correlations.append(corr)
            elif pos.get('direction') != new_direction and corr < 0:
                correlations.append(abs(corr))
        
        if not correlations:
            return 'low'
        
        avg_corr = sum(correlations) / len(correlations)
        
        if avg_corr > 0.50:
            return 'high'
        elif avg_corr > 0.30:
            return 'medium'
        return 'low'
    
    def get_portfolio_risk(self, open_positions: List[Dict]) -> Dict:
        """
        Analyse risque portfolio actuel
        
        Args:
            open_positions: Liste de {'symbol': str, 'direction': str, 'profit': float}
        
        Returns:
            Dict avec total_positions, jpy_exposure, gbp_exposure, avg_correlation, risk_level
        """
        if not open_positions:
            return {
                'total_positions': 0,
                'jpy_exposure': 0,
                'gbp_exposure': 0,
                'avg_correlation': 0.0,
                'risk_level': 'none'
            }
        
        jpy_count = sum(1 for p in open_positions if 'JPY' in p.get('symbol', ''))
        gbp_count = sum(1 for p in open_positions if 'GBP' in p.get('symbol', ''))
        
        # Calcul corrélation moyenne entre positions
        correlations = []
        for i, pos1 in enumerate(open_positions):
            for pos2 in open_positions[i+1:]:
                corr = self.get_correlation(pos1.get('symbol', ''), pos2.get('symbol', ''))
                if pos1.get('direction') == pos2.get('direction') and corr > 0:
                    correlations.append(corr)
        
        avg_corr = sum(correlations) / len(correlations) if correlations else 0.0
        
        # Niveau risque
        if jpy_count >= 2 or gbp_count >= 2 or avg_corr > 0.50:
            risk_level = 'high'
        elif jpy_count >= 1 or avg_corr > 0.30:
            risk_level = 'medium'
        else:
            risk_level = 'low'
        
        return {
            'total_positions': len(open_positions),
            'jpy_exposure': jpy_count,
            'gbp_exposure': gbp_count,
            'avg_correlation': round(avg_corr, 2),
            'risk_level': risk_level,
            'positions': [
                {
                    'symbol': p.get('symbol'),
                    'direction': p.get('direction'),
                    'profit': p.get('profit', 0)
                }
                for p in open_positions
            ]
        }
    
    def suggest_close_priority(self, open_positions: List[Dict]) -> List[Dict]:
        """
        Suggère ordre fermeture si besoin réduire exposition
        
        Returns:
            Liste triée par priorité de fermeture (plus haut = fermer en premier)
        """
        if not open_positions:
            return []
        
        scored_positions = []
        
        for pos in open_positions:
            score = 0
            symbol = pos.get('symbol', '')
            
            # Pénalité JPY (haute corrélation avec autres)
            if 'JPY' in symbol:
                score += 3
            
            # Pénalité GBP
            if 'GBP' in symbol:
                score += 2
            
            # Pénalité si perte
            if pos.get('profit', 0) < 0:
                score += 1
            
            scored_positions.append({
                'position': pos,
                'close_priority': score
            })
        
        # Trier par priorité décroissante
        scored_positions.sort(key=lambda x: x['close_priority'], reverse=True)
        
        return scored_positions


# Instance globale
correlation_manager = CorrelationManager()



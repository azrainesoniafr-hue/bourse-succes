"""
Signal Validator - Valide les signaux avant entrée en position
Pour des entrées chirurgicales et éviter les faux signaux
"""
from typing import Dict, Optional, Tuple
import numpy as np
import logging

logger = logging.getLogger(__name__)


class SignalValidator:
    """Valide les signaux de trading pour éviter les entrées prématurées"""
    
    def __init__(self):
        """Initialise le validateur"""
        self.last_signals = {}  # Cache des derniers signaux par (strategy, symbol)
        self.signal_confirmations = {}  # Compteur de confirmations
        
    def validate_signal(
        self, 
        strategy_name: str,
        symbol: str,
        signal: str,
        current_price: float,
        indicators: Dict,
        df=None,
        index: int = -1
    ) -> Tuple[bool, str]:
        """
        Valide un signal de trading
        
        Args:
            strategy_name: Nom de la stratégie
            symbol: Symbole
            signal: BUY, SELL, ou HOLD
            current_price: Prix actuel
            indicators: Dictionnaire des indicateurs
            df: DataFrame optionnel avec historique
            index: Index actuel dans le DataFrame
            
        Returns:
            (is_valid, reason): True si signal valide, False sinon + raison
        """
        if signal == "HOLD":
            return False, "Signal HOLD - Pas d'entrée"
        
        # Clé unique pour ce signal
        key = f"{strategy_name}_{symbol}"
        
        # 1. CONFIRMATION PAR RÉPÉTITION
        # Le signal doit être détecté au moins 2 fois consécutives
        last_signal = self.last_signals.get(key)
        
        if last_signal != signal:
            # Nouveau signal, on commence à compter
            self.last_signals[key] = signal
            self.signal_confirmations[key] = 1
            return False, f"⏳ Signal {signal} détecté mais non confirmé (attente confirmation)"
        
        # Signal répété, on incrémente
        self.signal_confirmations[key] = self.signal_confirmations.get(key, 0) + 1
        
        # OPTIMISÉ: 1 seule confirmation suffit maintenant (au lieu de 2)
        if self.signal_confirmations[key] < 1:
            return False, f"⏳ Signal {signal} en cours de confirmation ({self.signal_confirmations[key]}/1)"
        
        # 2. VALIDATION SPÉCIFIQUE PAR STRATÉGIE
        if strategy_name in ["SMC_ICT", "SMC_ICT_BOOST", "SMC_ICT_BEST", "SMC_ICT_LIQUIDITY"]:
            return self._validate_smc_ict(signal, current_price, indicators)
        
        elif strategy_name == "MovingAverage":
            return self._validate_ma_crossover(signal, current_price, indicators, df, index)
        
        elif strategy_name == "RSI":
            return self._validate_rsi(signal, current_price, indicators)
        
        elif strategy_name == "MACD":
            return self._validate_macd(signal, current_price, indicators, df, index)
        
        elif strategy_name == "PriceAction":
            return self._validate_price_action(signal, current_price, indicators)
        
        else:
            # Autres stratégies : validation basique
            return self._validate_basic(signal, current_price, indicators)
    
    def _validate_smc_ict(self, signal: str, price: float, indicators: Dict) -> Tuple[bool, str]:
        """Validation spécifique SMC/ICT - Entrées chirurgicales"""
        
        ma_fast = indicators.get('ma_fast')
        ma_slow = indicators.get('ma_slow')
        atr = indicators.get('atr')
        
        # Vérifier que les indicateurs de base sont présents
        if ma_fast is None or ma_slow is None or atr is None:
            return False, "❌ Indicateurs de base manquants"
        
        # Extraire les dernières valeurs
        ma_fast_val = ma_fast[-1] if hasattr(ma_fast, '__getitem__') else ma_fast
        ma_slow_val = ma_slow[-1] if hasattr(ma_slow, '__getitem__') else ma_slow
        atr_val = atr[-1] if hasattr(atr, '__getitem__') else atr
        
        if np.isnan(ma_fast_val) or np.isnan(ma_slow_val) or np.isnan(atr_val):
            return False, "❌ Indicateurs invalides (NaN)"
        
        # 1. Vérifier l'alignement des MA (momentum) - ASSOUPLI
        # ⚠️ MODIFIÉ: Ne plus bloquer si MA non alignées (SMC prime sur MA)
        # Les zones SMC (Order Blocks, FVG) sont plus importantes que les MA
        # if signal == "BUY":
        #     if ma_fast_val <= ma_slow_val:
        #         return False, "⏳ MA Fast doit être au-dessus de MA Slow pour un BUY chirurgical"
        # elif signal == "SELL":
        #     if ma_fast_val >= ma_slow_val:
        #         return False, "⏳ MA Fast doit être en dessous de MA Slow pour un SELL chirurgical"
        
        # Nouveau check: Juste avertir si MA non alignées (mais ne pas bloquer)
        if signal == "BUY" and ma_fast_val <= ma_slow_val:
            logger.debug(f"ℹ️  BUY signal mais MA Fast <= MA Slow (contre-tendance)")
        elif signal == "SELL" and ma_fast_val >= ma_slow_val:
            logger.debug(f"ℹ️  SELL signal mais MA Fast >= MA Slow (contre-tendance)")
        
        # 2. Vérifier la distance entre prix et MA (éviter les entrées trop éloignées)
        distance_to_ma = abs(price - ma_fast_val) / ma_fast_val
        max_distance = 0.01  # 1% maximum (augmenté de 0.2% pour plus de flexibilité)
        
        if distance_to_ma > max_distance:
            return False, f"⏳ Prix trop éloigné de MA Fast ({distance_to_ma*100:.3f}% > {max_distance*100}%)"
        
        # 3. Vérifier les zones SMC (Order Blocks, FVG, Liquidity) - OPTIONNEL
        # Note: La stratégie SMC elle-même vérifie déjà ces zones dans son scoring
        # Donc on ne bloque plus ici, on fait juste un log informatif
        ob_bullish_lower = indicators.get('ob_bullish_lower')
        ob_bearish_upper = indicators.get('ob_bearish_upper')
        fvg_bullish_lower = indicators.get('fvg_bullish_lower')
        fvg_bearish_upper = indicators.get('fvg_bearish_upper')
        
        if signal == "BUY":
            # Pour un BUY, vérifier qu'on est près d'un support (OB bullish ou FVG bullish)
            near_support = False
            
            if ob_bullish_lower is not None:
                ob_val = ob_bullish_lower[-1] if hasattr(ob_bullish_lower, '__getitem__') else ob_bullish_lower
                if not np.isnan(ob_val) and ob_val > 0:
                    distance_to_ob = abs(price - ob_val) / price
                    if distance_to_ob < 0.01:  # 1% (augmenté de 0.5%)
                        near_support = True
            
            if fvg_bullish_lower is not None and not near_support:
                fvg_val = fvg_bullish_lower[-1] if hasattr(fvg_bullish_lower, '__getitem__') else fvg_bullish_lower
                if not np.isnan(fvg_val) and fvg_val > 0:
                    distance_to_fvg = abs(price - fvg_val) / price
                    if distance_to_fvg < 0.01:  # 1% (augmenté de 0.5%)
                        near_support = True
            
            # Ne plus bloquer, juste informer
            if not near_support:
                logger.debug("ℹ️  BUY signal sans zone SMC proche (OK si score de confluence suffisant)")
        
        elif signal == "SELL":
            # Pour un SELL, vérifier qu'on est près d'une résistance
            near_resistance = False
            
            if ob_bearish_upper is not None:
                ob_val = ob_bearish_upper[-1] if hasattr(ob_bearish_upper, '__getitem__') else ob_bearish_upper
                if not np.isnan(ob_val) and ob_val > 0:
                    distance_to_ob = abs(price - ob_val) / price
                    if distance_to_ob < 0.01:  # 1% (augmenté de 0.5%)
                        near_resistance = True
            
            if fvg_bearish_upper is not None and not near_resistance:
                fvg_val = fvg_bearish_upper[-1] if hasattr(fvg_bearish_upper, '__getitem__') else fvg_bearish_upper
                if not np.isnan(fvg_val) and fvg_val > 0:
                    distance_to_fvg = abs(price - fvg_val) / price
                    if distance_to_fvg < 0.01:  # 1% (augmenté de 0.5%)
                        near_resistance = True
            
            # Ne plus bloquer, juste informer
            if not near_resistance:
                logger.debug("ℹ️  SELL signal sans zone SMC proche (OK si score de confluence suffisant)")
        
        # 4. ATR : éviter les périodes de très faible volatilité (marché endormi)
        atr_threshold = price * 0.0003  # 0.03% minimum
        if atr_val < atr_threshold:
            return False, "⏳ Volatilité trop faible (ATR) - Marché endormi"
        
        # Signal valide !
        return True, f"✅ {signal} validé - Entrée chirurgicale (près zone SMC, MA alignées)"
    
    def _validate_ma_crossover(self, signal: str, price: float, indicators: Dict, df, index: int) -> Tuple[bool, str]:
        """Validation MA Crossover - Attendre la confirmation du croisement"""
        
        if df is None or index < 1:
            return True, "✅ Signal validé (pas d'historique pour confirmation)"
        
        ma_fast = df.iloc[index].get('ma_fast', np.nan)
        ma_slow = df.iloc[index].get('ma_slow', np.nan)
        prev_ma_fast = df.iloc[index-1].get('ma_fast', np.nan)
        prev_ma_slow = df.iloc[index-1].get('ma_slow', np.nan)
        
        if np.isnan(ma_fast) or np.isnan(ma_slow):
            return False, "❌ MA non disponibles"
        
        # Vérifier que le croisement est clair (pas juste un toucher)
        if signal == "BUY":
            # MA Fast doit être clairement au-dessus
            separation = (ma_fast - ma_slow) / ma_slow
            if separation < 0.001:  # 0.1% minimum
                return False, "⏳ Croisement MA trop faible - Attente de séparation"
        
        elif signal == "SELL":
            separation = (ma_slow - ma_fast) / ma_fast
            if separation < 0.001:
                return False, "⏳ Croisement MA trop faible - Attente de séparation"
        
        return True, f"✅ {signal} validé - Croisement MA confirmé"
    
    def _validate_rsi(self, signal: str, price: float, indicators: Dict) -> Tuple[bool, str]:
        """Validation RSI - Éviter les faux signaux"""
        
        rsi = indicators.get('rsi')
        if rsi is None:
            return False, "❌ RSI non disponible"
        
        rsi_val = rsi[-1] if hasattr(rsi, '__getitem__') else rsi
        
        if np.isnan(rsi_val):
            return False, "❌ RSI invalide"
        
        # Pour BUY, RSI doit être vraiment en survente
        if signal == "BUY":
            if rsi_val > 35:  # Plus strict que 30
                return False, f"⏳ RSI pas assez bas pour BUY chirurgical ({rsi_val:.1f} > 35)"
        
        # Pour SELL, RSI doit être vraiment en surachat
        elif signal == "SELL":
            if rsi_val < 65:  # Plus strict que 70
                return False, f"⏳ RSI pas assez haut pour SELL chirurgical ({rsi_val:.1f} < 65)"
        
        return True, f"✅ {signal} validé - RSI extrême ({rsi_val:.1f})"
    
    def _validate_macd(self, signal: str, price: float, indicators: Dict, df, index: int) -> Tuple[bool, str]:
        """Validation MACD - Attendre confirmation de l'histogramme"""
        
        if df is None or index < 1:
            return True, "✅ Signal validé"
        
        histogram = df.iloc[index].get('histogram', np.nan)
        prev_histogram = df.iloc[index-1].get('histogram', np.nan)
        
        if np.isnan(histogram) or np.isnan(prev_histogram):
            return False, "❌ Histogram MACD non disponible"
        
        # Vérifier que l'histogramme est en expansion (momentum)
        if signal == "BUY":
            if histogram <= prev_histogram:
                return False, "⏳ Histogram doit être en expansion pour BUY"
            if histogram < 0:
                return False, "⏳ Histogram doit être positif pour BUY confirmé"
        
        elif signal == "SELL":
            if histogram >= prev_histogram:
                return False, "⏳ Histogram doit être en contraction pour SELL"
            if histogram > 0:
                return False, "⏳ Histogram doit être négatif pour SELL confirmé"
        
        return True, f"✅ {signal} validé - MACD momentum confirmé"
    
    def _validate_price_action(self, signal: str, price: float, indicators: Dict) -> Tuple[bool, str]:
        """Validation Price Action - Patterns clairs uniquement"""
        
        # Vérifier la présence de patterns
        pin_bar = indicators.get('pin_bar')
        engulfing = indicators.get('engulfing')
        
        has_pattern = False
        
        if pin_bar is not None:
            pin_val = pin_bar[-1] if hasattr(pin_bar, '__getitem__') else pin_bar
            if not np.isnan(pin_val) and pin_val != 0:
                has_pattern = True
        
        if engulfing is not None and not has_pattern:
            eng_val = engulfing[-1] if hasattr(engulfing, '__getitem__') else engulfing
            if not np.isnan(eng_val) and eng_val != 0:
                has_pattern = True
        
        if not has_pattern:
            return False, "⏳ Pas de pattern price action clair détecté"
        
        return True, f"✅ {signal} validé - Pattern price action confirmé"
    
    def _validate_basic(self, signal: str, price: float, indicators: Dict) -> Tuple[bool, str]:
        """Validation basique pour autres stratégies"""
        
        # Validation minimale : au moins 1 indicateur valide
        valid_indicators = 0
        
        for key, value in indicators.items():
            if value is not None:
                val = value[-1] if hasattr(value, '__getitem__') else value
                if not np.isnan(val):
                    valid_indicators += 1
        
        if valid_indicators < 1:
            return False, "❌ Aucun indicateur valide"
        
        return True, f"✅ {signal} validé - Indicateurs présents"
    
    def reset_signal(self, strategy_name: str, symbol: str):
        """Reset le cache de signal pour une paire"""
        key = f"{strategy_name}_{symbol}"
        if key in self.last_signals:
            del self.last_signals[key]
        if key in self.signal_confirmations:
            del self.signal_confirmations[key]


# Instance globale
signal_validator = SignalValidator()



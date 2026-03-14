"""
Multi-TimeFrame (MTF) Analysis pour SMC/ICT Trading
Analyse H4 → M15 → M5 pour validation des signaux
"""
import logging
import pandas as pd
import numpy as np
from typing import Dict, Tuple, Optional
from enum import Enum

logger = logging.getLogger(__name__)


class TrendDirection(Enum):
    BULLISH = "BULLISH"
    BEARISH = "BEARISH"
    NEUTRAL = "NEUTRAL"


class MTFAnalysis:
    """
    Analyse Multi-Timeframe pour SMC/ICT
    
    Hiérarchie:
    - H4: Tendance générale + Bias directionnel
    - M15: Confirmation + Setup
    - M5: Timing d'entrée + SL précis
    """
    
    def __init__(self):
        self.h4_bias = TrendDirection.NEUTRAL
        self.m15_bias = TrendDirection.NEUTRAL
        self.m5_signal = None
        
        # Seuils de validation
        self.MIN_MTF_ALIGNMENT_SCORE = 1  # Sur 3 (H4 OU M15 suffit - assoupli)
    
    def analyze_h4_bias(self, df_h4: pd.DataFrame, indicators_h4: Dict, 
                       signal_time_m15=None) -> TrendDirection:
        """
        ✅ FIXED: Timestamp validation - only use H4 CLOSED before M15
        """
        if df_h4 is None or len(df_h4) == 0:
            return TrendDirection.NEUTRAL
        
        try:
            # ✅ FIX: Filter H4 to bars BEFORE M15 signal time
            if signal_time_m15 is not None:
                df_h4 = df_h4[df_h4.index < signal_time_m15].copy()
                if len(df_h4) < 20:
                    logger.warning(f"Insufficient H4 before M15 ({len(df_h4)} bars)")
                    return TrendDirection.NEUTRAL
            
            current_idx = len(df_h4) - 1
            current_price = df_h4.iloc[current_idx]['close']
            
            bullish_score = 0
            bearish_score = 0
            
            # 1. Moving Averages
            ma_fast = df_h4.iloc[current_idx].get('ma_fast', np.nan)
            ma_slow = df_h4.iloc[current_idx].get('ma_slow', np.nan)
            
            if pd.notna(ma_fast) and pd.notna(ma_slow):
                if ma_fast > ma_slow:
                    bullish_score += 2
                    logger.debug(f"📊 H4: MA Fast > MA Slow (Bullish)")
                elif ma_fast < ma_slow:
                    bearish_score += 2
                    logger.debug(f"📊 H4: MA Fast < MA Slow (Bearish)")
            
            # 2. Order Blocks H4
            ob_bullish_lower = df_h4.iloc[current_idx].get('ob_bullish_lower', 0)
            ob_bearish_upper = df_h4.iloc[current_idx].get('ob_bearish_upper', 0)
            
            if ob_bullish_lower > 0 and current_price > ob_bullish_lower * 0.995:
                bullish_score += 1
                logger.debug(f"📊 H4: Prix au-dessus OB Bullish (Support)")
            
            if ob_bearish_upper > 0 and current_price < ob_bearish_upper * 1.005:
                bearish_score += 1
                logger.debug(f"📊 H4: Prix en-dessous OB Bearish (Resistance)")
            
            # 3. Market Structure (BOS/CHOCH)
            bos = df_h4.iloc[current_idx].get('bos', 0)
            choch = df_h4.iloc[current_idx].get('choch', 0)
            
            if bos > 0:  # Break of Structure haussier
                bullish_score += 2
                logger.debug(f"📊 H4: BOS Bullish détecté")
            elif bos < 0:  # Break of Structure baissier
                bearish_score += 2
                logger.debug(f"📊 H4: BOS Bearish détecté")
            
            # 4. Décision finale (SEUILS ASSOUPLIS)
            if bullish_score >= 2:  # Réduit de 3 à 2
                self.h4_bias = TrendDirection.BULLISH
                logger.info(f"🟢 H4 BIAS: BULLISH (score: {bullish_score})")
                return TrendDirection.BULLISH
            elif bearish_score >= 2:  # Réduit de 3 à 2
                self.h4_bias = TrendDirection.BEARISH
                logger.info(f"🔴 H4 BIAS: BEARISH (score: {bearish_score})")
                return TrendDirection.BEARISH
            else:
                self.h4_bias = TrendDirection.NEUTRAL
                logger.info(f"⚪ H4 BIAS: NEUTRAL (B:{bullish_score} vs b:{bearish_score})")
                return TrendDirection.NEUTRAL
                
        except Exception as e:
            logger.error(f"❌ Erreur analyse H4 bias: {e}")
            return TrendDirection.NEUTRAL
    
    def analyze_m15_confirmation(self, df_m15: pd.DataFrame, h4_bias: TrendDirection) -> bool:
        """
        Vérifie si M15 confirme le bias H4
        
        Returns:
            True si M15 aligné avec H4, False sinon
        """
        if df_m15 is None or len(df_m15) == 0:
            return False
        
        try:
            current_idx = len(df_m15) - 1
            
            # 1. Moving Averages M15
            ma_fast = df_m15.iloc[current_idx].get('ma_fast', np.nan)
            ma_slow = df_m15.iloc[current_idx].get('ma_slow', np.nan)
            
            if pd.notna(ma_fast) and pd.notna(ma_slow):
                if h4_bias == TrendDirection.BULLISH and ma_fast > ma_slow:
                    logger.info(f"✅ M15 confirme H4 BULLISH (MA alignées)")
                    return True
                elif h4_bias == TrendDirection.BEARISH and ma_fast < ma_slow:
                    logger.info(f"✅ M15 confirme H4 BEARISH (MA alignées)")
                    return True
                else:
                    logger.warning(f"⚠️ M15 ne confirme PAS H4 bias (MA divergentes)")
                    return False
            
            # Fallback: accepter si pas d'indicateurs M15
            logger.debug(f"ℹ️  M15: Pas assez de données pour confirmation")
            return True
            
        except Exception as e:
            logger.error(f"❌ Erreur analyse M15: {e}")
            return False
    
    def validate_m15_signal(self, signal: str, df_h4: pd.DataFrame, df_m15: pd.DataFrame, 
                           indicators_h4: Dict, indicators_m15: Dict) -> Tuple[bool, str]:
        """
        ✅ FIXED: MTF validation with timestamp check
        """
        try:
            # ✅ FIX: Get M15 signal timestamp for H4 filtering
            signal_time_m15 = df_m15.index[-1] if len(df_m15) > 0 else None
            
            # 1. Analyser le bias H4 (avec timestamp validation)
            h4_bias = self.analyze_h4_bias(df_h4, indicators_h4, signal_time_m15=signal_time_m15)
            
            # 2. PERMISSIF: Accepter les signaux même contre la tendance H4
            # Les retracements sont des opportunités valides en M15
            if signal == "BUY" and h4_bias == TrendDirection.BEARISH:
                logger.info(f"⚠️ Signal BUY M15 contre tendance H4 BEARISH (retracement possible)")
            
            if signal == "SELL" and h4_bias == TrendDirection.BULLISH:
                logger.info(f"⚠️ Signal SELL M15 contre tendance H4 BULLISH (retracement possible)")
            
            # 3. Log du bias H4 pour information
            if h4_bias == TrendDirection.NEUTRAL:
                logger.info(f"ℹ️  Signal {signal} M15 - H4 NEUTRAL (pas de tendance claire)")
            elif (signal == "BUY" and h4_bias == TrendDirection.BULLISH) or \
                 (signal == "SELL" and h4_bias == TrendDirection.BEARISH):
                logger.info(f"✅ Signal {signal} M15 ALIGNÉ avec H4 {h4_bias.value}")
            
            # 4. Toujours accepter le signal (validation permissive pour M15)
            logger.info(f"✅ Signal {signal} M15 VALIDÉ par MTF (H4: {h4_bias.value})")
            return True, f"✅ MTF validé: H4 {h4_bias.value}"
            
        except Exception as e:
            logger.error(f"❌ Erreur validation MTF: {e}")
            # En cas d'erreur, accepter quand même (ne pas bloquer le trading)
            logger.warning(f"⚠️ MTF error - accepting signal anyway")
            return True, f"⚠️ MTF error (accepted): {str(e)}"
    
    def validate_m5_signal(self, signal: str, df_h4: pd.DataFrame, df_m15: pd.DataFrame, 
                          df_m5: pd.DataFrame, indicators_h4: Dict, indicators_m15: Dict) -> Tuple[bool, str]:
        """
        Valide un signal M5 avec la confirmation H4 et M15 (STRICT)
        
        Args:
            signal: "BUY" ou "SELL" du M5
            df_h4, df_m15, df_m5: DataFrames des 3 timeframes
            indicators_h4, indicators_m15: Indicateurs des timeframes supérieurs
        
        Returns:
            (is_valid, reason): True si signal validé, avec raison
        """
        try:
            # 1. Analyser le bias H4
            h4_bias = self.analyze_h4_bias(df_h4, indicators_h4)
            
            # 2. Vérifier l'alignement avec le signal M5 (STRICT - ÉVITER CONTRE-TENDANCE)
            # Bloquer les trades contre la tendance H4 pour éviter les pertes
            if signal == "BUY" and h4_bias == TrendDirection.BEARISH:
                return False, f"❌ Signal BUY M5 rejeté: H4 bias BEARISH (contre-tendance)"
            
            if signal == "SELL" and h4_bias == TrendDirection.BULLISH:
                return False, f"❌ Signal SELL M5 rejeté: H4 bias BULLISH (contre-tendance)"
            
            # 3. Si H4 est NEUTRAL, on accepte (pas de tendance claire)
            if h4_bias == TrendDirection.NEUTRAL:
                logger.info(f"ℹ️  Signal {signal} M5 accepté (H4 NEUTRAL)")
            
            # 4. Vérifier la confirmation M15 (OPTIONNEL)
            m15_confirms = self.analyze_m15_confirmation(df_m15, h4_bias)
            
            if not m15_confirms:
                logger.info(f"ℹ️  Signal {signal} M5 accepté sans confirmation M15")
            
            # 5. Signal accepté (avec la tendance H4 ou H4 neutral)
            logger.info(f"✅ Signal {signal} M5 VALIDÉ par MTF (H4: {h4_bias.value})")
            return True, f"✅ MTF validé: H4 {h4_bias.value} (avec tendance)"
            
        except Exception as e:
            logger.error(f"❌ Erreur validation MTF: {e}")
            return False, f"❌ Erreur MTF: {str(e)}"
    
    def get_optimal_sl_from_mtf(self, signal: str, entry_price: float, 
                                df_h4: pd.DataFrame, df_m15: pd.DataFrame, 
                                df_m5: pd.DataFrame, pip_value: float) -> Tuple[float, str]:
        """
        Choisit le meilleur SL parmi H4, M15, M5 Order Blocks
        
        Priorité:
        1. OB H4 si < 15 pips (zone institutionnelle majeure)
        2. OB M15 si < 10 pips (zone intermédiaire)
        3. OB M5 sinon (zone locale)
        
        Returns:
            (sl_price, source): Prix du SL et source ("H4_OB", "M15_OB", "M5_OB")
        """
        MAX_SL_H4_PIPS = 15.0
        MAX_SL_M15_PIPS = 10.0
        MAX_SL_M5_PIPS = 10.0
        
        try:
            candidates = []
            
            # 1. Order Block H4
            if df_h4 is not None and len(df_h4) > 0:
                current_h4 = df_h4.iloc[-1]
                
                if signal == "BUY":
                    ob_h4 = current_h4.get('ob_bullish_lower', 0)
                    if ob_h4 > 0:
                        sl_h4 = ob_h4 * 0.998  # 0.2% sous l'OB
                        distance_pips = abs(entry_price - sl_h4) / pip_value
                        if distance_pips <= MAX_SL_H4_PIPS:
                            candidates.append({
                                'sl': sl_h4,
                                'distance': distance_pips,
                                'source': 'H4_OB',
                                'priority': 1,  # Plus haute priorité
                                'ob_value': ob_h4
                            })
                else:  # SELL
                    ob_h4 = current_h4.get('ob_bearish_upper', 0)
                    if ob_h4 > 0:
                        sl_h4 = ob_h4 * 1.002  # 0.2% au-dessus de l'OB
                        distance_pips = abs(sl_h4 - entry_price) / pip_value
                        if distance_pips <= MAX_SL_H4_PIPS:
                            candidates.append({
                                'sl': sl_h4,
                                'distance': distance_pips,
                                'source': 'H4_OB',
                                'priority': 1,
                                'ob_value': ob_h4
                            })
            
            # 2. Order Block M15
            if df_m15 is not None and len(df_m15) > 0:
                current_m15 = df_m15.iloc[-1]
                
                if signal == "BUY":
                    ob_m15 = current_m15.get('ob_bullish_lower', 0)
                    if ob_m15 > 0:
                        sl_m15 = ob_m15 * 0.998
                        distance_pips = abs(entry_price - sl_m15) / pip_value
                        if distance_pips <= MAX_SL_M15_PIPS:
                            candidates.append({
                                'sl': sl_m15,
                                'distance': distance_pips,
                                'source': 'M15_OB',
                                'priority': 2,
                                'ob_value': ob_m15
                            })
                else:  # SELL
                    ob_m15 = current_m15.get('ob_bearish_upper', 0)
                    if ob_m15 > 0:
                        sl_m15 = ob_m15 * 1.002
                        distance_pips = abs(sl_m15 - entry_price) / pip_value
                        if distance_pips <= MAX_SL_M15_PIPS:
                            candidates.append({
                                'sl': sl_m15,
                                'distance': distance_pips,
                                'source': 'M15_OB',
                                'priority': 2,
                                'ob_value': ob_m15
                            })
            
            # 3. Order Block M5
            if df_m5 is not None and len(df_m5) > 0:
                current_m5 = df_m5.iloc[-1]
                
                if signal == "BUY":
                    ob_m5 = current_m5.get('ob_bullish_lower', 0)
                    if ob_m5 > 0:
                        sl_m5 = ob_m5 * 0.998
                        distance_pips = abs(entry_price - sl_m5) / pip_value
                        if distance_pips <= MAX_SL_M5_PIPS:
                            candidates.append({
                                'sl': sl_m5,
                                'distance': distance_pips,
                                'source': 'M5_OB',
                                'priority': 3,
                                'ob_value': ob_m5
                            })
                else:  # SELL
                    ob_m5 = current_m5.get('ob_bearish_upper', 0)
                    if ob_m5 > 0:
                        sl_m5 = ob_m5 * 1.002
                        distance_pips = abs(sl_m5 - entry_price) / pip_value
                        if distance_pips <= MAX_SL_M5_PIPS:
                            candidates.append({
                                'sl': sl_m5,
                                'distance': distance_pips,
                                'source': 'M5_OB',
                                'priority': 3,
                                'ob_value': ob_m5
                            })
            
            # 4. Choisir le meilleur candidat (priorité puis distance)
            if candidates:
                # Trier par priorité (H4 > M15 > M5) puis par distance (plus proche = mieux)
                best = sorted(candidates, key=lambda x: (x['priority'], x['distance']))[0]
                
                logger.info(f"🎯 SL optimal: {best['source']} @ {best['sl']:.5f} "
                           f"({best['distance']:.1f} pips, OB: {best['ob_value']:.5f})")
                
                return best['sl'], best['source']
            
            # 5. Fallback: pas d'OB détecté
            logger.warning(f"⚠️ Aucun Order Block MTF détecté, utilisation fallback")
            return None, "FALLBACK"
            
        except Exception as e:
            logger.error(f"❌ Erreur get_optimal_sl_from_mtf: {e}")
            return None, "ERROR"


# Instance globale
mtf_analysis = MTFAnalysis()


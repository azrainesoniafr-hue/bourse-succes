"""
SMC/ICT LIQUIDITY Strategy - SL OPTIMISÉ SUR ZONES DE LIQUIDITÉ
Backtest: +461% sur 6 mois, +224% Avril-Mai 2025

CONCEPT:
- SL placé sous/sur zones de liquidité (cluster des 3 lows/highs les plus extrêmes)
- Buffer ATR × 0.3 pour éviter les faux breakouts
- RR optimisé par symbole (2.5 à 4.0)

SYMBOLES OPTIMISÉS:
- XAUUSD: RR=2.5 (BUY+SELL)
- EURUSD: RR=2.5 (BUY+SELL)
- GBPUSD: RR=2.5 (BUY+SELL)
- USDJPY: RR=3.0 (BUY+SELL)
- GBPJPY: RR=2.5 (BUY+SELL)
- EURJPY: RR=3.0 (BUY+SELL)
- US100: RR=4.0 (BUY+SELL)
- US500: RR=2.5 (BUY+SELL)

DATE: 26/12/2025
"""

import os
import sys
import bisect
import numpy as np
import pandas as pd
from typing import Dict, Tuple, Optional
from datetime import datetime
import logging

# Import de la stratégie optimisée
# Ensure current directory (backend/) is in path for FTMO_SMC_ICT_BEST import
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
try:
    from FTMO_SMC_ICT_BEST import (
        calculate_indicators,
        analyze_signal,
        calculate_sl_tp,
        calculate_adaptive_entry,
        check_m5_confirmation,
        SYMBOL_CONFIGS,
        BLOCKED_DAYS
    )
    STRATEGY_AVAILABLE = True
except ImportError as e:
    STRATEGY_AVAILABLE = False
    print(f"[WARNING] FTMO_SMC_ICT_BEST import failed: {e}")

logger = logging.getLogger(__name__)


class SMC_ICT_LiquidityStrategy:
    """
    Stratégie SMC/ICT avec SL LIQUIDITY optimisé
    
    Résultats backtest:
    - 6 mois: +461% ($460,656)
    - Avril-Mai 2025: +224% ($224,029)
    """
    
    def __init__(self):
        self.name = "SMC_ICT_LIQUIDITY"
        self.description = "SL sur zones de liquidité (+461% backtest)"
        
        # Configs par symbole
        self.symbol_configs = SYMBOL_CONFIGS if STRATEGY_AVAILABLE else {}
        
        # Cache des DataFrames avec indicateurs
        self.df_cache = {}
        
        # Paramètres FTMO
        self.MAX_RISK_PERCENT = 0.01  # 1% max
        self.MIN_RR = 2.5
        
        logger.info(f"✅ {self.name} initialized - LIQUIDITY SL enabled")
        if STRATEGY_AVAILABLE:
            logger.info(f"   Symbols: {list(self.symbol_configs.keys())}")
    
    def get_signal(self, df_m15: pd.DataFrame, index_m15: int, 
                   indicators_m15: Dict, symbol: str = "EURUSD",
                   df_h4: Optional[pd.DataFrame] = None,
                   df_m5: Optional[pd.DataFrame] = None,
                   htf_analysis: Optional[Dict] = None) -> Tuple[str, float, Dict]:
        """
        ✅ FIXED: Anti Look-Ahead Bias + MTF Timestamp Validation
        """
        if not STRATEGY_AVAILABLE:
            return 'HOLD', 0, {'error': 'Strategy not available'}

        symbol_key = symbol.replace('.cash', '')

        # Branche "pré-calculée" (validation) : les colonnes SMC existent déjà
        # (calculate_indicators appliqué UNE fois sur le DF complet par le
        # validator). analyze_signal ne lit que les 51 dernières barres M15,
        # les 21 dernières H4 et les 21 dernières M5 → on fenêtre pour éviter
        # la copie O(n) du préfixe à chaque barre (sinon O(n²) → timeout).
        precomputed = 'ob_bullish' in df_m15.columns
        swings = None
        if precomputed:
            swings = self.df_cache.get(f'_smc_swings_{symbol_key}')
            # Garde de cohérence : le cache doit correspondre au DF reçu
            # (posé par le validator juste avant la simulation).
            if swings is not None and (
                    len(df_m15) == 0
                    or df_m15.index[0] != swings.get('first_ts')
                    or index_m15 >= swings.get('full_len', 0)):
                swings = None

        # ✅ FIX: Slice M15 jusqu'à index seulement
        if precomputed:
            _win = 80  # ≥ 51 barres lues par analyze_signal + marge
            _start = max(0, index_m15 - _win + 1)
            # Vue CoW (pandas 3) : pas de copie sauf si le tail fix écrit
            df_m15_safe = df_m15.iloc[_start:index_m15+1]
            index_m15 = index_m15 - _start  # index local dans la fenêtre
        else:
            df_m15_safe = df_m15.iloc[:index_m15+1].copy()
        signal_time_m15 = df_m15_safe.index[-1] if len(df_m15_safe) > 0 else datetime.now()

        # ✅ FIX: Filter H4 - only CLOSED bars BEFORE M15 signal
        if df_h4 is not None and len(df_h4) > 0:
            if precomputed and isinstance(df_h4.index, pd.DatetimeIndex) \
                    and df_h4.index.is_monotonic_increasing \
                    and isinstance(signal_time_m15, pd.Timestamp):
                # analyze_signal ne lit que les 21 dernières H4 closes
                pos = df_h4.index.searchsorted(signal_time_m15, side='left')
                df_h4 = df_h4.iloc[max(0, pos - 30):pos]  # vue (lecture seule)
            else:
                df_h4 = df_h4[df_h4.index < signal_time_m15].copy()
            if len(df_h4) < 20:
                return 'HOLD', 0, {'reason': 'Insufficient H4 before M15'}

        # ✅ FIX: Filter M5 - only bars BEFORE M15 signal
        if df_m5 is not None and len(df_m5) > 0:
            if precomputed and isinstance(df_m5.index, pd.DatetimeIndex) \
                    and df_m5.index.is_monotonic_increasing \
                    and isinstance(signal_time_m15, pd.Timestamp):
                # analyze_signal/check_m5_confirmation ne lisent que les 21 dernières M5
                pos = df_m5.index.searchsorted(signal_time_m15, side='left')
                df_m5 = df_m5.iloc[max(0, pos - 30):pos]  # vue (lecture seule)
            else:
                df_m5 = df_m5[df_m5.index < signal_time_m15].copy()

        df_m15 = df_m15_safe
        if swings is not None and len(df_m15_safe) > 0:
            # Anti look-ahead : figer bos/choch des 5 dernières barres à
            # l'état confirmé t-5 (voir _smc_prefix_tail_fix).
            df_m15 = self._smc_prefix_tail_fix(df_m15, index_m15, _start, swings)

        config = self.symbol_configs.get(symbol_key)
        if not config or not config.get('enabled', False):
            return 'HOLD', 0, {'reason': f'{symbol} not configured'}
        
        current_time = datetime.now()
        if df_m15 is not None and len(df_m15) > 0:
            idx_time = df_m15.index[index_m15] if index_m15 < len(df_m15) else df_m15.index[-1]
            if hasattr(idx_time, 'weekday'):
                current_time = idx_time
            if hasattr(current_time, 'weekday') and current_time.weekday() in BLOCKED_DAYS:
                return 'HOLD', 0, {'reason': 'Blocked day'}
        
        # ✅ FILTRAGE HORAIRE PAR SYMBOLE (comme backtest)
        current_hour = current_time.hour if hasattr(current_time, 'hour') else datetime.now().hour
        buy_config = config.get('buy', {})
        sell_config = config.get('sell', {})
        allowed_hours_buy = buy_config.get('hours', list(range(24)))
        allowed_hours_sell = sell_config.get('hours', list(range(24)))
        
        try:
            # Calculer indicateurs si pas déjà fait
            if 'ob_bullish' not in df_m15.columns:
                df_m15 = calculate_indicators(df_m15)
            
            if df_h4 is not None and 'ob_bullish' not in df_h4.columns:
                df_h4 = calculate_indicators(df_h4)
            
            if df_m5 is not None and 'ob_bullish' not in df_m5.columns:
                df_m5 = calculate_indicators(df_m5)
            
            # H4 is required for SMC/ICT analysis
            if df_h4 is None or len(df_h4) < 20:
                return 'HOLD', 0, {'reason': 'Insufficient H4 data for SMC analysis'}
            
            # Analyser le signal
            result = analyze_signal(df_h4, df_m15, df_m5, index_m15, symbol_key)
            
            signal = result.get('signal', 'HOLD')
            score_bull = result.get('score_bullish', 0)
            score_bear = result.get('score_bearish', 0)
            
            # ✅ FILTRAGE DIRECTION PAR SYMBOLE (comme backtest)
            if signal == 'BUY':
                if not buy_config.get('enabled', True):
                    return 'HOLD', 0, {'reason': f'BUY disabled for {symbol_key}'}
                if current_hour not in allowed_hours_buy:
                    return 'HOLD', 0, {'reason': f'BUY hour {current_hour} not in allowed hours'}
            elif signal == 'SELL':
                if not sell_config.get('enabled', True):
                    return 'HOLD', 0, {'reason': f'SELL disabled for {symbol_key}'}
                if current_hour not in allowed_hours_sell:
                    return 'HOLD', 0, {'reason': f'SELL hour {current_hour} not in allowed hours'}
            
            # 🔗 CORRÉLATION MÉTAUX: XAGUSD suit XAUUSD
            if symbol_key == 'XAGUSD' and signal == 'BUY':
                # Si l'or est baissier, on ne BUY PAS l'argent
                gold_trend = htf_analysis.get('price_action', '') if htf_analysis else ''
                if 'BEARISH' in gold_trend.upper():
                    logger.warning(f"🚫 XAGUSD BUY bloqué - Or (XAUUSD) est baissier")
                    return 'HOLD', 0, {'reason': 'XAGUSD BUY blocked - Gold bearish'}
            
            if symbol_key == 'XAGUSD' and signal == 'SELL':
                # Si l'or est haussier, on ne SELL PAS l'argent
                gold_trend = htf_analysis.get('price_action', '') if htf_analysis else ''
                if 'BULLISH' in gold_trend.upper():
                    logger.warning(f"🚫 XAGUSD SELL bloqué - Or (XAUUSD) est haussier")
                    return 'HOLD', 0, {'reason': 'XAGUSD SELL blocked - Gold bullish'}
            
            # ✅ CONFIRMATION M5 (comme backtest)
            if signal != 'HOLD' and df_m5 is not None and len(df_m5) > 5:
                m5_confirmed = check_m5_confirmation(signal, df_m5, current_time)
                if not m5_confirmed:
                    logger.info(f"⏳ {symbol_key}: {signal} en attente confirmation M5")
                    return 'HOLD', 0, {'reason': 'Waiting M5 confirmation'}
            
            # Calculer confidence
            max_score = max(score_bull, score_bear)
            confidence = min(100, max_score * 5)
            
            # ✅ RR PAR SYMBOLE (comme backtest)
            symbol_rr = config.get('rr_ratio', 2.5)
            
            details = {
                'score_bullish': score_bull,
                'score_bearish': score_bear,
                'entry_reasons': result.get('entry_reasons', []),
                'htf_analysis': result.get('htf_analysis', {}),
                'sl_type': 'LIQUIDITY',
                'rr_ratio': symbol_rr,
                'entry_type': config.get('entry_type', 'LIMIT_PULLBACK')
            }
            
            if signal != 'HOLD':
                logger.info(f"🎯 {self.name} {symbol}: {signal} (conf={confidence:.0f}%)")
                logger.info(f"   Scores: BULL={score_bull} BEAR={score_bear}")
                logger.info(f"   RR={symbol_rr} SL=LIQUIDITY Hour={current_hour}")
            
            return signal, confidence, details
            
        except Exception as e:
            logger.error(f"❌ {self.name} get_signal error: {e}")
            return 'HOLD', 0, {'error': str(e)}

    def _smc_prefix_tail_fix(self, df_win: pd.DataFrame, local_idx: int,
                             window_start: int, swings: Dict) -> pd.DataFrame:
        """
        Anti look-ahead pour la branche pré-calculée (validation).

        calculate_indicators() pré-calculé sur le DF complet donne des valeurs
        IDENTIQUES au mode préfixe partout SAUF pour swing_*/bos_*/choch_* sur
        les 5 dernières barres : la détection de swing est centrée ±5, donc un
        swing aux positions t-4..t n'est pas confirmable sans le futur.

        Ce fix réécrit bos_bullish/bos_bearish/choch_bullish/choch_bearish sur
        les 5 dernières barres (seules colonnes non causales lues par
        analyze_signal — via .iloc[-5:]) avec l'état des swings figé à t-5, en
        répliquant EXACTEMENT la sémantique des boucles originales :
        - BOS : ffill inclusif du dernier swing confirmé (position ≤ t-5),
          déclenchement seulement si j ≥ 5 (range(5, n) original).
        - CHoCH : slice POSITIONNELLE [max(0, j-30):j] sur la liste des swings
          confirmés du préfixe (quirk historique — indexée par position BARRE,
          pas par position dans la liste), déclenchement si j ≥ 15.

        swings = arrays complets posés par le validator. Pour p ≤ t-5, le
        swing centré du DF complet est identique à celui du préfixe (fenêtre
        entièrement ≤ t) → la liste tronquée est exacte.
        """
        i = local_idx
        if i < 5:
            return df_win
        gi = i + window_start  # position globale dans le DF complet

        # Swings confirmés dans le préfixe : positions globales ≤ gi-5
        k = bisect.bisect_right(swings['sh_pos'], gi - 5)
        m = bisect.bisect_right(swings['sl_pos'], gi - 5)
        shp = swings['sh_px'][:k]
        slp = swings['sl_px'][:m]

        c = df_win['close'].to_numpy()
        j0 = max(0, gi - 4)
        l0 = j0 - window_start          # position locale de j0
        n_tail = gi - j0 + 1            # 1 à 5 barres à réécrire
        jj = np.arange(j0, gi + 1)      # positions globales
        lj = jj - window_start          # positions locales
        c_j = c[lj]
        c_jm1 = c[lj - 1]

        # BOS — ffill inclusif : lsh/lsl constants sur la fenêtre (tous les
        # swings confirmés ont une position ≤ gi-5 ≤ j). Garde j ≥ 5.
        lsh = shp[-1] if k else np.nan
        lsl = slp[-1] if m else np.nan
        bos_bull = np.where((jj >= 5) & (c_j > lsh) & (c_jm1 <= lsh), 1.0, 0.0)
        bos_bear = np.where((jj >= 5) & (c_j < lsl) & (c_jm1 >= lsl), 1.0, 0.0)

        # CHoCH — quirk positionnel : slice [max(0, j-30):j] sur la LISTE des
        # swings confirmés du préfixe, indexée par position BARRE j.
        choch_bull = np.zeros(n_tail)
        choch_bear = np.zeros(n_tail)
        for u in range(n_tail):
            j = gi - n_tail + 1 + u
            if j < 15:
                continue
            rh = shp[max(0, j - 30):j]
            rl = slp[max(0, j - 30):j]
            if len(rh) >= 3 and len(rl) >= 3:
                rh1, rh3 = rh[-1], rh[-3]
                rl1, rl3 = rl[-1], rl[-3]
                if (rh1 < rh3 or rl1 < rl3) and c_j[u] > rh1 and c_jm1[u] <= rh1:
                    choch_bull[u] = 1.0
                if (rh1 > rh3 or rl1 > rl3) and c_j[u] < rl1 and c_jm1[u] >= rl1:
                    choch_bear[u] = 1.0

        cols = df_win.columns
        loc_bb = cols.get_loc('bos_bullish')
        loc_bs = cols.get_loc('bos_bearish')
        loc_cb = cols.get_loc('choch_bullish')
        loc_cs = cols.get_loc('choch_bearish')
        sl_ = slice(l0, l0 + n_tail)
        # N'écrire que si les valeurs changent (CoW : l'écriture sur la vue
        # déclenche la copie — inutile quand tout est déjà correct, cas
        # majoritaire). Le parent n'est jamais muté (pandas 3 CoW).
        if (np.array_equal(df_win.iloc[sl_, loc_bb].to_numpy(), bos_bull)
                and np.array_equal(df_win.iloc[sl_, loc_bs].to_numpy(), bos_bear)
                and np.array_equal(df_win.iloc[sl_, loc_cb].to_numpy(), choch_bull)
                and np.array_equal(df_win.iloc[sl_, loc_cs].to_numpy(), choch_bear)):
            return df_win
        df_win.iloc[sl_, loc_bb] = bos_bull
        df_win.iloc[sl_, loc_bs] = bos_bear
        df_win.iloc[sl_, loc_cb] = choch_bull
        df_win.iloc[sl_, loc_cs] = choch_bear
        return df_win
    
    def calculate_sl_tp(self, signal: str, entry_price: float, atr: float,
                        indicators: Dict, symbol: str = "EURUSD", 
                        df: Optional[pd.DataFrame] = None,
                        index: int = -1, htf_analysis: Optional[Dict] = None) -> Dict:
        """
        Calcule SL/TP avec RR DYNAMIQUE basé sur les vraies zones SMC
        
        SL = Zone de liquidité (cluster des lows/highs) + buffer ATR
        TP = Prochaine zone cible (Order Block opposé, FVG, ou liquidité opposée)
        RR = Calculé dynamiquement (TP distance / SL distance)
        
        Returns:
            Dict avec: sl, tp2, rr_ratio, valid, sl_source, rejection_reason
        """
        if not STRATEGY_AVAILABLE:
            return {'valid': False, 'rejection_reason': 'Strategy not available'}
        
        # Normaliser le symbole (US100.cash -> US100)
        symbol_key = symbol.replace('.cash', '')
        config = self.symbol_configs.get(symbol_key, {})
        sl_buffer = config.get('sl_buffer', 0.3)
        
        # ✅ RR PAR SYMBOLE (comme backtest)
        target_rr = config.get('rr_ratio', 2.5)
        # RR min basé sur le target (permet USDJPY avec RR=1.5)
        min_rr = max(1.5, target_rr * 0.8)  # 80% du target minimum
        max_rr = 6.0  # RR maximum
        
        result = {
            'valid': False,
            'sl': None,
            'tp2': None,
            'rr_ratio': 0.0,
            'sl_source': 'LIQUIDITY',
            'tp2_source': 'DYNAMIC_ZONE',
            'rejection_reason': None
        }
        
        try:
            # Vérifier données
            if df is None or index < 50:
                result['rejection_reason'] = "Données insuffisantes"
                return result
            
            # Récupérer données récentes et étendues pour trouver les zones
            m15_recent = df.iloc[max(0, index-20):index+1]  # 20 dernières pour SL
            m15_extended = df.iloc[max(0, index-100):index+1]  # 100 dernières pour TP
            
            current_row = df.iloc[index]
            
            if signal == 'BUY':
                # === SL: Zone de liquidité basse ===
                liq_zone_low = m15_recent['low'].nsmallest(3).mean()
                stop_loss = liq_zone_low - atr * sl_buffer
                
                sl_distance = entry_price - stop_loss
                if sl_distance <= 0:
                    result['rejection_reason'] = "SL invalide (price <= liq_zone)"
                    return result
                
                # === TP: Chercher la prochaine résistance (zone cible) ===
                tp_candidates = []
                tp_source = "ATR_FALLBACK"
                
                # 1. Order Block Bearish (résistance)
                if 'ob_bearish_upper' in current_row and pd.notna(current_row['ob_bearish_upper']):
                    ob_upper = current_row['ob_bearish_upper']
                    if ob_upper > entry_price:
                        tp_candidates.append(('OB_BEARISH', ob_upper))
                
                # 2. Zone de liquidité haute (highs récents)
                liq_zone_high = m15_extended['high'].nlargest(5).mean()
                if liq_zone_high > entry_price:
                    tp_candidates.append(('LIQ_HIGH', liq_zone_high))
                
                # 3. Swing High récent
                recent_highs = m15_extended['high'].rolling(5).max()
                swing_high = recent_highs.iloc[-20:].max() if len(recent_highs) > 20 else m15_extended['high'].max()
                if swing_high > entry_price:
                    tp_candidates.append(('SWING_HIGH', swing_high))
                
                # 4. FVG Bearish (gap à combler)
                if 'fvg_bearish_upper' in current_row and pd.notna(current_row['fvg_bearish_upper']):
                    fvg = current_row['fvg_bearish_upper']
                    if fvg > entry_price:
                        tp_candidates.append(('FVG_BEARISH', fvg))
                
                # Choisir le TP le plus proche au-dessus du prix
                if tp_candidates:
                    tp_candidates.sort(key=lambda x: x[1])  # Trier par prix croissant
                    tp_source, take_profit = tp_candidates[0]  # Premier (le plus proche)
                else:
                    # Fallback: utiliser ATR × 3
                    take_profit = entry_price + atr * 3
                    tp_source = "ATR_FALLBACK"
                
            else:  # SELL
                # === SL: Zone de liquidité haute ===
                liq_zone_high = m15_recent['high'].nlargest(3).mean()
                stop_loss = liq_zone_high + atr * sl_buffer
                
                sl_distance = stop_loss - entry_price
                if sl_distance <= 0:
                    result['rejection_reason'] = "SL invalide (price >= liq_zone)"
                    return result
                
                # === TP: Chercher le prochain support (zone cible) ===
                tp_candidates = []
                tp_source = "ATR_FALLBACK"
                
                # 1. Order Block Bullish (support)
                if 'ob_bullish_lower' in current_row and pd.notna(current_row['ob_bullish_lower']):
                    ob_lower = current_row['ob_bullish_lower']
                    if ob_lower < entry_price:
                        tp_candidates.append(('OB_BULLISH', ob_lower))
                
                # 2. Zone de liquidité basse (lows récents)
                liq_zone_low = m15_extended['low'].nsmallest(5).mean()
                if liq_zone_low < entry_price:
                    tp_candidates.append(('LIQ_LOW', liq_zone_low))
                
                # 3. Swing Low récent
                recent_lows = m15_extended['low'].rolling(5).min()
                swing_low = recent_lows.iloc[-20:].min() if len(recent_lows) > 20 else m15_extended['low'].min()
                if swing_low < entry_price:
                    tp_candidates.append(('SWING_LOW', swing_low))
                
                # 4. FVG Bullish (gap à combler)
                if 'fvg_bullish_lower' in current_row and pd.notna(current_row['fvg_bullish_lower']):
                    fvg = current_row['fvg_bullish_lower']
                    if fvg < entry_price:
                        tp_candidates.append(('FVG_BULLISH', fvg))
                
                # Choisir le TP le plus proche en-dessous du prix
                if tp_candidates:
                    tp_candidates.sort(key=lambda x: x[1], reverse=True)  # Trier par prix décroissant
                    tp_source, take_profit = tp_candidates[0]  # Premier (le plus proche)
                else:
                    # Fallback: utiliser ATR × 3
                    take_profit = entry_price - atr * 3
                    tp_source = "ATR_FALLBACK"
            
            # === Calculer RR dynamique ===
            tp_distance = abs(take_profit - entry_price)
            actual_rr = tp_distance / sl_distance if sl_distance > 0 else 0
            
            # === Validation du RR ===
            if actual_rr < min_rr:
                # ✅ UTILISER LE RR TARGET (comme backtest) si le dynamique est trop faible
                if signal == 'BUY':
                    take_profit = entry_price + sl_distance * target_rr
                else:
                    take_profit = entry_price - sl_distance * target_rr
                actual_rr = target_rr
                tp_source = f"FIXED_RR_{target_rr}"
                logger.info(f"📊 RR dynamique trop faible, utilisation RR fixe={target_rr}")
            
            if actual_rr > max_rr:
                # Limiter le RR à max_rr (TP trop lointain = irréaliste)
                if signal == 'BUY':
                    take_profit = entry_price + sl_distance * max_rr
                else:
                    take_profit = entry_price - sl_distance * max_rr
                actual_rr = max_rr
                tp_source = f"{tp_source}_CAPPED"
            
            result['sl'] = stop_loss
            result['tp2'] = take_profit
            result['rr_ratio'] = round(actual_rr, 2)
            result['sl_source'] = f'LIQUIDITY (buffer ATR×{sl_buffer})'
            result['tp2_source'] = tp_source
            result['valid'] = True
            
            logger.info(f"✅ {self.name} {signal} DYNAMIC SL/TP:")
            logger.info(f"   Entry={entry_price:.5f} SL={stop_loss:.5f} TP={take_profit:.5f}")
            logger.info(f"   RR={actual_rr:.2f} (TP source: {tp_source})")
            
            return result
            
        except Exception as e:
            logger.error(f"❌ {self.name} calculate_sl_tp error: {e}")
            result['rejection_reason'] = f"Error: {e}"
            return result
    
    def calculate_limit_entry(self, signal: str, current_price: float, 
                               df_m15: pd.DataFrame, df_m5: pd.DataFrame,
                               index: int, symbol: str) -> Tuple[float, str]:
        """
        ✅ CALCULE LE PRIX D'ENTRÉE LIMIT (comme backtest)
        
        Cherche un niveau de pullback optimal pour améliorer l'entrée
        
        Returns:
            Tuple[entry_price, order_type] - LIMIT ou MARKET
        """
        symbol_key = symbol.replace('.cash', '')
        config = self.symbol_configs.get(symbol_key, {})
        
        try:
            # Utiliser la fonction du backtest
            entry_price, order_type = calculate_adaptive_entry(
                signal, current_price, df_m15, df_m5, index, symbol_key
            )
            
            if order_type == 'LIMIT':
                improvement = abs(current_price - entry_price)
                logger.info(f"📍 LIMIT entry: {entry_price:.5f} (amélioration: {improvement:.5f})")
            
            return entry_price, order_type
            
        except Exception as e:
            logger.warning(f"⚠️ calculate_limit_entry error: {e}, using MARKET")
            return current_price, 'MARKET'
    
    def calculate_lot_size(self, account_balance: float, entry_price: float,
                           stop_loss: float, symbol: str) -> float:
        """
        Calcule la taille de lot avec risque max 1%
        """
        symbol_key = symbol.replace('.cash', '')
        config = self.symbol_configs.get(symbol_key, {})
        pip_size = config.get('pip_size', 0.0001)
        pip_value = config.get('pip_value', 10.0)
        
        max_risk_usd = account_balance * self.MAX_RISK_PERCENT
        sl_pips = abs(entry_price - stop_loss) / pip_size
        
        if sl_pips <= 0:
            return 0.01
        
        lot_size = max_risk_usd / (sl_pips * pip_value)
        lot_size = max(0.01, min(lot_size, 0.10))  # Min 0.01, Max 0.10 pour FTMO
        
        return round(lot_size, 2)


# Instance globale
smc_ict_liquidity = SMC_ICT_LiquidityStrategy()

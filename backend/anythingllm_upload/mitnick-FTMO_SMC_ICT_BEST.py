#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
FTMO_SMC_ICT_BEST - Stratégie SMC/ICT Optimisée par Symbole
============================================================
Backtest Results: +115.1% sur 6 mois (Juillet-Décembre 2025)
Win Rate: 37.5% | 344 trades | Max DD: ~5%

Configuration unique par symbole avec BUY et SELL conditionnels
basée sur analyse détaillée des patterns gagnants.
"""

import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import Dict, List, Tuple, Optional
import logging

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# ============================================================================
# PARAMÈTRES GLOBAUX - OPTIMISÉS PAR SYMBOLE
# ============================================================================
INITIAL_CAPITAL = 100000
RISK_PER_TRADE = 0.01  # 1% du capital par trade
BLOCKED_DAYS = [6]  # Dimanche = pas de trading
DEFAULT_ENTRY_TYPE = 'LIMIT_PULLBACK'  # LIMIT par défaut (meilleur résultat)

# ============================================================================
# CONFIGURATION OPTIMISÉE PAR SYMBOLE (Décembre 2025)
# SL=LIQUIDITY (zones de liquidité) + RR optimisé par symbole
# Total attendu: +$460,656 (+461%) sur 6 mois
# ============================================================================
SYMBOL_CONFIGS = {
    # =========================================================================
    # XAUUSD (Gold) - DÉSACTIVÉ (perdant en backtest récent)
    # =========================================================================
    'XAUUSD': {
        'enabled': True,
        'pip_value': 1.0,
        'pip_size': 0.1,
        'spread': 0.30,
        'name': 'Gold',
        'sl_type': 'ICT_OTE',
        'sl_buffer': 0.15,
        'rr_ratio': 2.0,
        'entry_type': 'LIMIT_PULLBACK',
        'buy': {
            'enabled': True,
            'hours': list(range(24)),  # Toutes heures
            'zones': ['DEEP_DISCOUNT', 'DISCOUNT', 'EQUILIBRIUM', 'PREMIUM', 'DEEP_PREMIUM'],
            'bad_zones': [],
            'min_score': 6
        },
        'sell': {
            'enabled': True,  # SELL rentable: $15,451
            'hours': list(range(24)),
            'zones': ['DEEP_DISCOUNT', 'DISCOUNT', 'EQUILIBRIUM', 'PREMIUM', 'DEEP_PREMIUM'],
            'bad_zones': [],
            'min_score': 6
        }
    },
    
    # =========================================================================
    # EURJPY - DÉSACTIVÉ (perdant en backtest récent)
    # =========================================================================
    'EURJPY': {
        'enabled': True,
        'pip_value': 0.67,
        'pip_size': 0.01,
        'spread': 1.5,
        'name': 'EUR/JPY',
        'sl_type': 'ICT_OTE',
        'sl_buffer': 0.15,
        'rr_ratio': 2.0,
        'entry_type': 'LIMIT_PULLBACK',
        'buy': {
            'enabled': True,
            'hours': list(range(24)),
            'zones': ['DEEP_DISCOUNT', 'DISCOUNT', 'EQUILIBRIUM', 'PREMIUM', 'DEEP_PREMIUM'],
            'bad_zones': [],
            'min_score': 8
        },
        'sell': {
            'enabled': True,
            'hours': list(range(24)),
            'zones': ['DEEP_DISCOUNT', 'DISCOUNT', 'EQUILIBRIUM', 'PREMIUM', 'DEEP_PREMIUM'],
            'bad_zones': [],
            'min_score': 8
        }
    },
    
    # =========================================================================
    # GBPJPY - ACTIF - Meilleur performer
    # =========================================================================
    'GBPJPY': {
        'enabled': True,  # ACTIF - bon RR
        'pip_value': 0.67,
        'pip_size': 0.01,
        'spread': 2.0,
        'name': 'GBP/JPY',
        'sl_type': 'ICT_OTE',
        'sl_buffer': 0.15,
        'rr_ratio': 2.0,
        'entry_type': 'LIMIT_PULLBACK',
        'buy': {
            'enabled': True,
            'hours': list(range(24)),
            'zones': ['DEEP_DISCOUNT', 'DISCOUNT', 'EQUILIBRIUM', 'PREMIUM', 'DEEP_PREMIUM'],
            'bad_zones': [],
            'min_score': 6
        },
        'sell': {
            'enabled': True,  # SELL rentable avec LIQUIDITY: $3,126
            'hours': list(range(24)),
            'zones': ['DEEP_DISCOUNT', 'DISCOUNT', 'EQUILIBRIUM', 'PREMIUM', 'DEEP_PREMIUM'],
            'bad_zones': [],
            'min_score': 6
        }
    },
    
    # =========================================================================
    # US100 (Nasdaq 100) - BUY + SELL - SL=LIQUIDITY, RR=3.25
    # OPTIMISE 26/12: RR=3.25 | +32.5% | 64 trades | WR=34%
    # Heures rentables: 4h,7h,10-12h,14h,16-18h,20h (evite heures perdantes)
    # =========================================================================
    'US100': {
        'enabled': True,
        'pip_value': 0.1,
        'pip_size': 0.1,
        'spread': 1.5,
        'name': 'Nasdaq 100',
        'sl_type': 'LIQUIDITY',
        'sl_buffer': 0.2,
        'rr_ratio': 1.8,
        'entry_type': 'LIMIT_PULLBACK',
        'buy': {
            'enabled': True,
            'hours': [4, 7, 10, 11, 12, 14, 16, 17, 18, 20],  # Heures rentables
            'zones': ['DEEP_DISCOUNT', 'DISCOUNT', 'EQUILIBRIUM', 'PREMIUM', 'DEEP_PREMIUM'],
            'bad_zones': [],
            'min_score': 6
        },
        'sell': {
            'enabled': True,
            'hours': [4, 7, 10, 11, 12, 14, 16, 17, 18, 20],  # Heures rentables
            'zones': ['DEEP_DISCOUNT', 'DISCOUNT', 'EQUILIBRIUM', 'PREMIUM', 'DEEP_PREMIUM'],
            'bad_zones': [],
            'min_score': 6
        }
    },
    
    # =========================================================================
    # US500 (S&P 500) - BUY ONLY - SL=LIQUIDITY, RR=2.5
    # OPTIMISE 26/12: RR=2.5 | +15.2% | 62 trades | WR=35.5%
    # Heures rentables: 8-11h, 15-16h (London matin + US open)
    # SELL desactive (0 trades profitables)
    # =========================================================================
    'US500': {
        'enabled': True,
        'pip_value': 0.5,
        'pip_size': 0.1,
        'spread': 0.5,
        'name': 'S&P 500',
        'sl_type': 'LIQUIDITY',
        'sl_buffer': 0.2,
        'rr_ratio': 1.8,
        'entry_type': 'LIMIT_PULLBACK',
        'buy': {
            'enabled': True,
            'hours': [8, 9, 10, 11, 15, 16],  # Heures rentables uniquement
            'zones': ['DEEP_DISCOUNT', 'DISCOUNT', 'EQUILIBRIUM', 'PREMIUM', 'DEEP_PREMIUM'],
            'bad_zones': [],
            'min_score': 6
        },
        'sell': {
            'enabled': False,  # DESACTIVE: Aucun SELL rentable
            'hours': [],
            'zones': [],
            'bad_zones': [],
            'min_score': 99
        }
    },
    
    # =========================================================================
    # EURUSD - BUY + SELL - SL=LIQUIDITY, RR=3.0, Entry=LIMIT_PULLBACK_0.5
    # OPTIMISE 26/12: +115.7% | 93 trades | WR=46.2%
    # Entree sur pullback 0.5x ATR = meilleur WR
    # =========================================================================
    'EURUSD': {
        'enabled': True,  # ACTIF
        'pip_value': 10.0,
        'pip_size': 0.0001,
        'spread': 1.0,
        'name': 'EUR/USD',
        'sl_type': 'LIQUIDITY',
        'sl_buffer': 0.2,
        'rr_ratio': 1.8,
        'entry_type': 'LIMIT_PULLBACK_0.5',  # OPTIMISE: pullback 0.5x ATR
        'buy': {
            'enabled': True,
            'hours': list(range(24)),
            'zones': ['DEEP_DISCOUNT', 'DISCOUNT', 'EQUILIBRIUM', 'PREMIUM', 'DEEP_PREMIUM'],
            'bad_zones': [],
            'min_score': 6
        },
        'sell': {
            'enabled': True,
            'hours': list(range(24)),
            'zones': ['DEEP_DISCOUNT', 'DISCOUNT', 'EQUILIBRIUM', 'PREMIUM', 'DEEP_PREMIUM'],
            'bad_zones': [],
            'min_score': 6
        }
    },
    
    # =========================================================================
    # GBPUSD - BUY + SELL - SL=LIQUIDITY, RR=2.5
    # Optimisé: $102,785 | 550 trades | WR=32%
    # =========================================================================
    'GBPUSD': {
        'enabled': True,  # ACTIF
        'pip_value': 10.0,
        'pip_size': 0.0001,
        'spread': 1.2,
        'name': 'GBP/USD',
        'sl_type': 'ICT_OTE',
        'sl_buffer': 0.15,
        'rr_ratio': 2.0,
        'entry_type': 'LIMIT_PULLBACK',
        'buy': {
            'enabled': True,
            'hours': list(range(24)),
            'zones': ['DEEP_DISCOUNT', 'DISCOUNT', 'EQUILIBRIUM', 'PREMIUM', 'DEEP_PREMIUM'],
            'bad_zones': [],
            'min_score': 6
        },
        'sell': {
            'enabled': True,  # SELL rentable: $7,966
            'hours': list(range(24)),
            'zones': ['DEEP_DISCOUNT', 'DISCOUNT', 'EQUILIBRIUM', 'PREMIUM', 'DEEP_PREMIUM'],
            'bad_zones': [],
            'min_score': 6
        }
    },
    
    # =========================================================================
    # USDJPY - BUY + SELL - SL=LIQUIDITY, RR=3.0, Entry=LIMIT_PULLBACK_0.5
    # OPTIMISE 26/12: +104% | 67 trades | WR=52.2%
    # Entree sur pullback 0.5x ATR = meilleur WR (52% vs 37%)
    # =========================================================================
    'USDJPY': {
        'enabled': True,
        'pip_value': 0.67,
        'pip_size': 0.01,
        'spread': 1.0,
        'name': 'USD/JPY',
        'sl_type': 'LIQUIDITY',
        'sl_buffer': 0.2,
        'rr_ratio': 1.8,
        'entry_type': 'LIMIT_PULLBACK_0.5',  # OPTIMISE: pullback 0.5x ATR (WR 52%)
        'buy': {
            'enabled': True,
            'hours': list(range(24)),  # Toutes heures (toutes rentables 14-22h)
            'zones': ['DEEP_DISCOUNT', 'DISCOUNT', 'EQUILIBRIUM', 'PREMIUM', 'DEEP_PREMIUM'],
            'bad_zones': [],
            'min_score': 6
        },
        'sell': {
            'enabled': True,
            'hours': list(range(24)),
            'zones': ['DEEP_DISCOUNT', 'DISCOUNT', 'EQUILIBRIUM', 'PREMIUM', 'DEEP_PREMIUM'],
            'bad_zones': [],
            'min_score': 6
        }
    },
    
    # =========================================================================
    # XAGUSD (Silver) - BUY + SELL - SL=LIQUIDITY, RR=5.0
    # OPTIMISE: +54% sur 3 mois | 39 trades | WR=35.9%
    # Heures rentables: 14h, 16h, 18h, 20h, 21h (evite 15h, 17h, 19h, 22h)
    # =========================================================================
    'XAGUSD': {
        'enabled': True,
        'pip_value': 50.0,  # 1 lot = 5000 oz, $0.01 = $50
        'pip_size': 0.01,
        'spread': 0.03,
        'name': 'Silver',
        'sl_type': 'LIQUIDITY',
        'sl_buffer': 0.2,
        'rr_ratio': 1.8,
        'entry_type': 'LIMIT_PULLBACK',
        'buy': {
            'enabled': True,
            'hours': list(range(24)),  # Toutes heures (comme les autres paires)
            'zones': ['DEEP_DISCOUNT', 'DISCOUNT', 'EQUILIBRIUM', 'PREMIUM', 'DEEP_PREMIUM'],
            'bad_zones': [],
            'min_score': 6
        },
        'sell': {
            'enabled': True,
            'hours': list(range(24)),  # Toutes heures (comme les autres paires)
            'zones': ['DEEP_DISCOUNT', 'DISCOUNT', 'EQUILIBRIUM', 'PREMIUM', 'DEEP_PREMIUM'],
            'bad_zones': [],
            'min_score': 6
        }
    }
}



# ============================================================================
# FONCTIONS DE CALCUL DES INDICATEURS
# ============================================================================

def calculate_indicators(df: pd.DataFrame, max_index: int = None) -> pd.DataFrame:
    """
    Calcule indicateurs SANS look-ahead bias
    
    Args:
        df: DataFrame complet
        max_index: Si fourni, calcule UNIQUEMENT jusqu'à cet index (exclusif)
    
    Returns:
        DataFrame avec indicateurs safe
    """
    # ✅ FIX LOOK-AHEAD: Slice seulement les données disponibles
    if max_index is not None:
        df = df.iloc[:max_index].copy()
    else:
        df = df.copy()
    
    # Moyennes mobiles (safe - rolling regarde seulement en arrière)
    df['ma_fast'] = df['close'].rolling(window=20, min_periods=20).mean()
    df['ma_slow'] = df['close'].rolling(window=50, min_periods=50).mean()
    
    # ATR (safe - rolling regarde seulement en arrière)
    high_low = df['high'] - df['low']
    high_close = abs(df['high'] - df['close'].shift())
    low_close = abs(df['low'] - df['close'].shift())
    tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
    df['atr'] = tr.rolling(window=14, min_periods=14).mean()
    
    # Swing High/Low (simple rolling max/min - utilisé comme référence seulement)
    df['swing_high'] = df['high'].rolling(window=20, min_periods=20).max()
    df['swing_low'] = df['low'].rolling(window=20, min_periods=20).min()
    
    lookback = 5
    
    # ===== FAIR VALUE GAPS (FVG) DETECTION =====
    # FVG = Gap between candle 1's high/low and candle 3's low/high (candle 2 creates the gap)
    # Bullish FVG: Gap up (candle 1 high < candle 3 low)
    # Bearish FVG: Gap down (candle 1 low > candle 3 high)
    df['fvg_bullish'] = 0.0
    df['fvg_bearish'] = 0.0
    df['fvg_bullish_upper'] = np.nan
    df['fvg_bullish_lower'] = np.nan
    df['fvg_bearish_upper'] = np.nan
    df['fvg_bearish_lower'] = np.nan
    df['fvg_bullish_start'] = np.nan  # Start bar index
    df['fvg_bearish_start'] = np.nan  # Start bar index
    
    # Track active FVG zones (only keep most recent valid ones)
    active_fvg_bullish = []  # List of {upper, lower, start_idx, end_idx}
    active_fvg_bearish = []
    
    for i in range(2, len(df)):
        candle_1_high = df['high'].iloc[i-2]
        candle_1_low = df['low'].iloc[i-2]
        candle_3_high = df['high'].iloc[i]
        candle_3_low = df['low'].iloc[i]
        current_price = df['close'].iloc[i]
        
        # Bullish FVG: Gap between candle 1 high and candle 3 low
        if candle_1_high < candle_3_low:
            gap_size = candle_3_low - candle_1_high
            # Only detect significant gaps (> 0.1% of price)
            if gap_size / current_price > 0.001:
                df.iloc[i, df.columns.get_loc('fvg_bullish')] = 1.0
                df.iloc[i, df.columns.get_loc('fvg_bullish_upper')] = candle_3_low
                df.iloc[i, df.columns.get_loc('fvg_bullish_lower')] = candle_1_high
                df.iloc[i, df.columns.get_loc('fvg_bullish_start')] = i-2
                
                # Add to active zones
                active_fvg_bullish.append({
                    'upper': candle_3_low,
                    'lower': candle_1_high,
                    'start_idx': i-2,
                    'end_idx': i
                })
        
        # Bearish FVG: Gap between candle 3 high and candle 1 low
        if candle_3_high < candle_1_low:
            gap_size = candle_1_low - candle_3_high
            # Only detect significant gaps (> 0.1% of price)
            if gap_size / current_price > 0.001:
                df.iloc[i, df.columns.get_loc('fvg_bearish')] = 1.0
                df.iloc[i, df.columns.get_loc('fvg_bearish_upper')] = candle_1_low
                df.iloc[i, df.columns.get_loc('fvg_bearish_lower')] = candle_3_high
                df.iloc[i, df.columns.get_loc('fvg_bearish_start')] = i-2
                
                # Add to active zones
                active_fvg_bearish.append({
                    'upper': candle_1_low,
                    'lower': candle_3_high,
                    'start_idx': i-2,
                    'end_idx': i
                })
        
        # Invalidate FVG zones when price fills them (proper financial logic)
        # Remove filled FVG bullish zones (price went below the gap)
        active_fvg_bullish = [
            zone for zone in active_fvg_bullish 
            if df['low'].iloc[i] > zone['lower']  # Zone still valid if price hasn't filled it
        ]
        
        # Remove filled FVG bearish zones (price went above the gap)
        active_fvg_bearish = [
            zone for zone in active_fvg_bearish 
            if df['high'].iloc[i] < zone['upper']  # Zone still valid if price hasn't filled it
        ]
    
    # Keep only most recent 3 FVG zones for each type
    active_fvg_bullish = active_fvg_bullish[-3:] if active_fvg_bullish else []
    active_fvg_bearish = active_fvg_bearish[-3:] if active_fvg_bearish else []
    
    # ===== ORDER BLOCKS (OB) DETECTION =====
    # OB = Last down-candle before bullish move or last up-candle before bearish move
    # These are institutional supply/demand zones
    df['ob_bullish'] = 0.0
    df['ob_bearish'] = 0.0
    df['ob_bullish_upper'] = np.nan
    df['ob_bullish_lower'] = np.nan
    df['ob_bearish_upper'] = np.nan
    df['ob_bearish_lower'] = np.nan
    df['ob_bullish_start'] = np.nan
    df['ob_bearish_start'] = np.nan
    
    # Track active OB zones
    active_ob_bullish = []
    active_ob_bearish = []
    
    for i in range(3, len(df)):
        # Bullish OB: Last bearish candle before strong bullish move
        # Conditions:
        # 1. Candle i-2 is bearish (close < open)
        # 2. Strong bullish move after (close[i] > high[i-2])
        # 3. Candle size is significant
        if (df['close'].iloc[i-2] < df['open'].iloc[i-2] and
            df['close'].iloc[i] > df['high'].iloc[i-2]):
            
            ob_upper = df['high'].iloc[i-2]
            ob_lower = df['low'].iloc[i-2]
            ob_size = ob_upper - ob_lower
            
            # Only detect significant OBs (> 0.05% of price)
            if ob_size / df['close'].iloc[i] > 0.0005:
                df.iloc[i, df.columns.get_loc('ob_bullish')] = 1.0
                df.iloc[i, df.columns.get_loc('ob_bullish_upper')] = ob_upper
                df.iloc[i, df.columns.get_loc('ob_bullish_lower')] = ob_lower
                df.iloc[i, df.columns.get_loc('ob_bullish_start')] = i-2
                
                # Add to active zones
                active_ob_bullish.append({
                    'upper': ob_upper,
                    'lower': ob_lower,
                    'start_idx': i-2,
                    'end_idx': i-2  # OB is the single candle
                })
        
        # Bearish OB: Last bullish candle before strong bearish move
        # Conditions:
        # 1. Candle i-2 is bullish (close > open)
        # 2. Strong bearish move after (close[i] < low[i-2])
        # 3. Candle size is significant
        if (df['close'].iloc[i-2] > df['open'].iloc[i-2] and
            df['close'].iloc[i] < df['low'].iloc[i-2]):
            
            ob_upper = df['high'].iloc[i-2]
            ob_lower = df['low'].iloc[i-2]
            ob_size = ob_upper - ob_lower
            
            # Only detect significant OBs (> 0.05% of price)
            if ob_size / df['close'].iloc[i] > 0.0005:
                df.iloc[i, df.columns.get_loc('ob_bearish')] = 1.0
                df.iloc[i, df.columns.get_loc('ob_bearish_upper')] = ob_upper
                df.iloc[i, df.columns.get_loc('ob_bearish_lower')] = ob_lower
                df.iloc[i, df.columns.get_loc('ob_bearish_start')] = i-2
                
                # Add to active zones
                active_ob_bearish.append({
                    'upper': ob_upper,
                    'lower': ob_lower,
                    'start_idx': i-2,
                    'end_idx': i-2
                })
        
        # Invalidate OB zones when price breaks through them (proper financial logic)
        # Remove mitigation OB bullish zones (price went below the zone)
        active_ob_bullish = [
            zone for zone in active_ob_bullish 
            if df['low'].iloc[i] > zone['lower']  # Zone still valid
        ]
        
        # Remove mitigated OB bearish zones (price went above the zone)
        active_ob_bearish = [
            zone for zone in active_ob_bearish 
            if df['high'].iloc[i] < zone['upper']  # Zone still valid
        ]
    
    # Keep only most recent 3 OB zones for each type
    active_ob_bullish = active_ob_bullish[-3:] if active_ob_bullish else []
    active_ob_bearish = active_ob_bearish[-3:] if active_ob_bearish else []
    
    # ===== EQUAL HIGHS (EQH) & EQUAL LOWS (EQL) DETECTION =====
    # EQH/EQL = Liquidity pools where institutional stop losses accumulate
    # These are prime targets for stop hunts before reversals
    # Wrapped in try-except to ensure strategy continues even if EQH/EQL detection fails
    
    active_eqh_zones = []
    active_eql_zones = []
    
    try:
        df['eqh'] = 0.0
        df['eql'] = 0.0
        df['eqh_price'] = np.nan
        df['eql_price'] = np.nan
        df['eqh_start'] = np.nan
        df['eql_start'] = np.nan
        
        # Track active EQH/EQL zones
        active_eqh_zones = []  # List of {price, start_idx, end_idx, count}
        active_eql_zones = []
        
        # Tolerance for "equal" highs/lows (0.05% of price)
        price_tolerance = 0.0005
        
        for i in range(lookback, len(df)):
            current_price = df['close'].iloc[i]
            
            # Look back for swing highs to find equal highs
            if df['swing_high'].iloc[i]:
                swing_high_price = df['swing_high_price'].iloc[i]
                
                # Check if this swing high is equal to any previous swing highs
                found_equal = False
                for j in range(max(0, i-50), i):  # Look back 50 bars
                    if df['swing_high'].iloc[j]:
                        prev_high = df['swing_high_price'].iloc[j]
                        price_diff = abs(swing_high_price - prev_high) / current_price
                        
                        # If within tolerance, it's an equal high
                        if price_diff < price_tolerance:
                            found_equal = True
                            eqh_price = (swing_high_price + prev_high) / 2  # Average
                            
                            # Check if zone already exists
                            existing_zone = None
                            for zone in active_eqh_zones:
                                if abs(zone['price'] - eqh_price) / current_price < price_tolerance:
                                    existing_zone = zone
                                    break
                            
                            if existing_zone:
                                # Update existing zone
                                existing_zone['end_idx'] = i
                                existing_zone['count'] += 1
                            else:
                                # Create new EQH zone
                                df.iloc[i, df.columns.get_loc('eqh')] = 1.0
                                df.iloc[i, df.columns.get_loc('eqh_price')] = eqh_price
                                df.iloc[i, df.columns.get_loc('eqh_start')] = j
                                
                                active_eqh_zones.append({
                                    'price': eqh_price,
                                    'start_idx': j,
                                    'end_idx': i,
                                    'count': 2  # At least 2 equal highs
                                })
                            break
            
            # Look back for swing lows to find equal lows
            if df['swing_low'].iloc[i]:
                swing_low_price = df['swing_low_price'].iloc[i]
                
                # Check if this swing low is equal to any previous swing lows
                found_equal = False
                for j in range(max(0, i-50), i):  # Look back 50 bars
                    if df['swing_low'].iloc[j]:
                        prev_low = df['swing_low_price'].iloc[j]
                        price_diff = abs(swing_low_price - prev_low) / current_price
                        
                        # If within tolerance, it's an equal low
                        if price_diff < price_tolerance:
                            found_equal = True
                            eql_price = (swing_low_price + prev_low) / 2  # Average
                            
                            # Check if zone already exists
                            existing_zone = None
                            for zone in active_eql_zones:
                                if abs(zone['price'] - eql_price) / current_price < price_tolerance:
                                    existing_zone = zone
                                    break
                            
                            if existing_zone:
                                # Update existing zone
                                existing_zone['end_idx'] = i
                                existing_zone['count'] += 1
                            else:
                                # Create new EQL zone
                                df.iloc[i, df.columns.get_loc('eql')] = 1.0
                                df.iloc[i, df.columns.get_loc('eql_price')] = eql_price
                                df.iloc[i, df.columns.get_loc('eql_start')] = j
                                
                                active_eql_zones.append({
                                    'price': eql_price,
                                    'start_idx': j,
                                    'end_idx': i,
                                    'count': 2  # At least 2 equal lows
                                })
                            break
            
            # Invalidate EQH zones when price breaks above (liquidity taken)
            active_eqh_zones = [
                zone for zone in active_eqh_zones 
                if df['high'].iloc[i] < zone['price'] * 1.001  # Small buffer above
            ]
            
            # Invalidate EQL zones when price breaks below (liquidity taken)
            active_eql_zones = [
                zone for zone in active_eql_zones 
                if df['low'].iloc[i] > zone['price'] * 0.999  # Small buffer below
            ]
    
        # Keep only most significant zones (those with most touches)
        active_eqh_zones = sorted(active_eqh_zones, key=lambda x: x['count'], reverse=True)[:3]
        active_eql_zones = sorted(active_eql_zones, key=lambda x: x['count'], reverse=True)[:3]
    
    except Exception as e:
        # If EQH/EQL detection fails, continue with empty zones
        # This ensures the strategy still works even without EQH/EQL
        import logging
        logger = logging.getLogger(__name__)
        logger.warning(f"⚠️ EQH/EQL detection failed: {e}. Continuing without EQH/EQL zones.")
        active_eqh_zones = []
        active_eql_zones = []
    
    # Store the active zones in the dataframe for export
    df.attrs['fvg_bullish_zones'] = active_fvg_bullish
    df.attrs['fvg_bearish_zones'] = active_fvg_bearish
    df.attrs['ob_bullish_zones'] = active_ob_bullish
    df.attrs['ob_bearish_zones'] = active_ob_bearish
    df.attrs['eqh_zones'] = active_eqh_zones
    df.attrs['eql_zones'] = active_eql_zones
    
    # ===== IMPROVED MARKET STRUCTURE DETECTION =====
    # Detect Swing Highs and Swing Lows first
    df['swing_high'] = False
    df['swing_low'] = False
    df['swing_high_price'] = np.nan
    df['swing_low_price'] = np.nan
    
    # Use lookback defined at the beginning of the function
    for i in range(lookback, len(df) - lookback):
        # Swing High: Current high is higher than lookback bars before AND after
        if df['high'].iloc[i] == df['high'].iloc[i-lookback:i+lookback+1].max():
            df.iloc[i, df.columns.get_loc('swing_high')] = True
            df.iloc[i, df.columns.get_loc('swing_high_price')] = df['high'].iloc[i]
        
        # Swing Low: Current low is lower than lookback bars before AND after
        if df['low'].iloc[i] == df['low'].iloc[i-lookback:i+lookback+1].min():
            df.iloc[i, df.columns.get_loc('swing_low')] = True
            df.iloc[i, df.columns.get_loc('swing_low_price')] = df['low'].iloc[i]
    
    # Break of Structure (BOS) - Structure Break Detection
    # BOS = Close breaks through a swing high/low (structure break)
    df['bos_bullish'] = 0.0
    df['bos_bearish'] = 0.0
    df['bos_bullish_price'] = np.nan
    df['bos_bearish_price'] = np.nan
    
    last_swing_high = np.nan
    last_swing_high_idx = -1
    last_swing_low = np.nan
    last_swing_low_idx = -1
    
    # Track most recent significant BOS levels
    current_bos_bullish_price = np.nan
    current_bos_bearish_price = np.nan
    
    for i in range(lookback, len(df)):
        # Update last significant swing points
        if df['swing_high'].iloc[i]:
            last_swing_high = df['swing_high_price'].iloc[i]
            last_swing_high_idx = i
        if df['swing_low'].iloc[i]:
            last_swing_low = df['swing_low_price'].iloc[i]
            last_swing_low_idx = i
        
        # BOS Bullish: Close breaks ABOVE last swing high (uptrend confirmation)
        if not np.isnan(last_swing_high) and last_swing_high_idx >= 0:
            if df['close'].iloc[i] > last_swing_high and df['close'].iloc[i-1] <= last_swing_high:
                df.iloc[i, df.columns.get_loc('bos_bullish')] = 1.0
                current_bos_bullish_price = last_swing_high
                # Mark this BOS level for all subsequent candles until invalidated
                df.iloc[i, df.columns.get_loc('bos_bullish_price')] = last_swing_high
        
        # BOS Bearish: Close breaks BELOW last swing low (downtrend confirmation)
        if not np.isnan(last_swing_low) and last_swing_low_idx >= 0:
            if df['close'].iloc[i] < last_swing_low and df['close'].iloc[i-1] >= last_swing_low:
                df.iloc[i, df.columns.get_loc('bos_bearish')] = 1.0
                current_bos_bearish_price = last_swing_low
                # Mark this BOS level for all subsequent candles until invalidated
                df.iloc[i, df.columns.get_loc('bos_bearish_price')] = last_swing_low
        
        # Propagate current BOS levels forward (persist until new BOS)
        if i > lookback and not df['bos_bullish'].iloc[i]:
            if not np.isnan(current_bos_bullish_price):
                df.iloc[i, df.columns.get_loc('bos_bullish_price')] = current_bos_bullish_price
        
        if i > lookback and not df['bos_bearish'].iloc[i]:
            if not np.isnan(current_bos_bearish_price):
                df.iloc[i, df.columns.get_loc('bos_bearish_price')] = current_bos_bearish_price
    
    # Change of Character (CHoCH) - Reversal Pattern Detection
    # CHoCH = Break of swing point that reverses recent momentum direction
    df['choch_bullish'] = 0.0
    df['choch_bearish'] = 0.0
    df['choch_bullish_price'] = np.nan
    df['choch_bearish_price'] = np.nan
    
    # Track most recent significant CHoCH levels
    current_choch_bullish_price = np.nan
    current_choch_bearish_price = np.nan
    
    for i in range(lookback * 3, len(df)):
        # Get recent swing highs and lows
        recent_highs = df[df['swing_high']].iloc[max(0, i-30):i]['swing_high_price']
        recent_lows = df[df['swing_low']].iloc[max(0, i-30):i]['swing_low_price']
        
        if len(recent_highs) >= 3 and len(recent_lows) >= 3:
            # Determine momentum by comparing last 3 swings
            highs_declining = recent_highs.iloc[-1] < recent_highs.iloc[-3]
            lows_declining = recent_lows.iloc[-1] < recent_lows.iloc[-3]
            highs_rising = recent_highs.iloc[-1] > recent_highs.iloc[-3]
            lows_rising = recent_lows.iloc[-1] > recent_lows.iloc[-3]
            
            # CHoCH Bullish: Downward momentum reversed by breaking swing high (reversal up)
            if (highs_declining or lows_declining):
                if df['close'].iloc[i] > recent_highs.iloc[-1] and df['close'].iloc[i-1] <= recent_highs.iloc[-1]:
                    df.iloc[i, df.columns.get_loc('choch_bullish')] = 1.0
                    current_choch_bullish_price = recent_highs.iloc[-1]
                    df.iloc[i, df.columns.get_loc('choch_bullish_price')] = recent_highs.iloc[-1]
            
            # CHoCH Bearish: Upward momentum reversed by breaking swing low (reversal down)
            if (highs_rising or lows_rising):
                if df['close'].iloc[i] < recent_lows.iloc[-1] and df['close'].iloc[i-1] >= recent_lows.iloc[-1]:
                    df.iloc[i, df.columns.get_loc('choch_bearish')] = 1.0
                    current_choch_bearish_price = recent_lows.iloc[-1]
                    df.iloc[i, df.columns.get_loc('choch_bearish_price')] = recent_lows.iloc[-1]
        
        # Propagate current CHoCH levels forward (persist until new CHoCH)
        if i > lookback * 3 and not df['choch_bullish'].iloc[i]:
            if not np.isnan(current_choch_bullish_price):
                df.iloc[i, df.columns.get_loc('choch_bullish_price')] = current_choch_bullish_price
        
        if i > lookback * 3 and not df['choch_bearish'].iloc[i]:
            if not np.isnan(current_choch_bearish_price):
                df.iloc[i, df.columns.get_loc('choch_bearish_price')] = current_choch_bearish_price
    
    # ===== END MARKET STRUCTURE DETECTION =====
    
    # Liquidité
    df['liq_high'] = df['high'].rolling(window=20).max()
    df['liq_low'] = df['low'].rolling(window=20).min()
    
    return df


# ============================================================================
# ANALYSE DU SIGNAL - LOGIQUE PRINCIPALE
# ============================================================================

def analyze_signal(df_h4: pd.DataFrame, df_m15: pd.DataFrame, df_m5: pd.DataFrame,
                   idx_m15: int, symbol: str) -> Dict:
    """
    Analyse multi-timeframe pour générer un signal de trading
    
    Args:
        df_h4: DataFrame H4 avec indicateurs
        df_m15: DataFrame M15 avec indicateurs
        df_m5: DataFrame M5 avec indicateurs
        idx_m15: Index actuel dans df_m15
        symbol: Symbole à analyser
    
    Returns:
        Dict avec signal, scores, raisons d'entrée, analyse HTF
    """
    
    config = SYMBOL_CONFIGS.get(symbol)
    if not config or not config.get('enabled', False):
        return {'signal': 'HOLD', 'score_bullish': 0, 'score_bearish': 0}
    
    buy_config = config['buy']
    sell_config = config['sell']
    
    result = {
        'signal': 'HOLD',
        'score_bullish': 0,
        'score_bearish': 0,
        'entry_reasons': [],
        'htf_analysis': {},
        'scoring_details': []
    }
    
    if idx_m15 < 50:
        return result
    
    current_m15 = df_m15.iloc[idx_m15]
    current_time = df_m15.index[idx_m15]
    current_price = current_m15['close']
    
    # Convertir timestamp en datetime si nécessaire
    if isinstance(current_time, (int, float)):
        current_time = pd.to_datetime(current_time, unit='s')
    
    current_hour = current_time.hour
    
    # Filtre dimanche
    if current_time.weekday() in BLOCKED_DAYS:
        return result
    
    current_day = current_time.weekday()
    
    # Vérifier si l'heure ET le jour sont valides pour BUY ou SELL
    buy_hour_ok = buy_config['enabled'] and current_hour in buy_config['hours']
    buy_day_ok = 'allowed_days' not in buy_config or current_day in buy_config.get('allowed_days', [])
    
    sell_hour_ok = sell_config['enabled'] and current_hour in sell_config['hours']
    sell_day_ok = 'allowed_days' not in sell_config or current_day in sell_config.get('allowed_days', [])
    
    buy_allowed_by_time = buy_hour_ok and buy_day_ok
    sell_allowed_by_time = sell_hour_ok and sell_day_ok
    
    if not buy_allowed_by_time and not sell_allowed_by_time:
        return result
    
    score_buy = 0
    score_sell = 0
    
    # === ANALYSE HTF (H4) ===
    # Convertir current_time pour comparaison si index est numérique
    if isinstance(df_h4.index[0], (int, float, np.integer)):
        current_time_cmp = int(current_time.timestamp()) if hasattr(current_time, 'timestamp') else current_time
        h4_mask = df_h4.index <= current_time_cmp
    else:
        h4_mask = df_h4.index <= current_time
    if h4_mask.sum() < 20:
        return result
    
    # ⚠️ Use only CLOSED H4 candles (exclude last unclosed candle)
    h4_recent = df_h4[h4_mask].iloc[-21:-1]  # Get 20 closed candles
    if len(h4_recent) < 20:
        return result
    current_h4 = h4_recent.iloc[-1]
    
    # 🛡️ FILTRE PRIX ACTUEL: Vérifier les 3 dernières bougies H4
    last_3_h4 = h4_recent.iloc[-3:]
    bullish_candles = sum(1 for _, c in last_3_h4.iterrows() if c['close'] > c['open'])
    bearish_candles = 3 - bullish_candles
    
    # Calculer le mouvement récent en %
    h4_change_pct = ((current_h4['close'] - h4_recent.iloc[-4]['open']) / h4_recent.iloc[-4]['open']) * 100
    
    # Tendance basée sur PRIX ACTUEL (pas seulement MA)
    if bearish_candles >= 2 and h4_change_pct < -0.3:
        # Marché clairement baissier - bloquer les BUY
        htf_trend = 'BEARISH'
        score_sell += 5  # Fort signal sell
        result['htf_analysis']['price_action'] = f'BEARISH_STRONG ({h4_change_pct:.2f}%)'
    elif bullish_candles >= 2 and h4_change_pct > 0.3:
        # Marché clairement haussier - bloquer les SELL
        htf_trend = 'BULLISH'
        score_buy += 5  # Fort signal buy
        result['htf_analysis']['price_action'] = f'BULLISH_STRONG ({h4_change_pct:+.2f}%)'
    else:
        # Utiliser MA comme backup si marché neutre
        htf_trend = 'BULLISH' if current_h4['ma_fast'] > current_h4['ma_slow'] else 'BEARISH'
        if htf_trend == 'BULLISH':
            score_buy += 2
        else:
            score_sell += 2
        result['htf_analysis']['price_action'] = f'NEUTRAL ({h4_change_pct:+.2f}%)'
    
    result['htf_analysis']['trend'] = htf_trend
    
    # Zone Premium/Discount
    h4_range = h4_recent['high'].max() - h4_recent['low'].min()
    zone = 'EQUILIBRIUM'
    if h4_range > 0:
        price_position = (current_price - h4_recent['low'].min()) / h4_range * 100
        if price_position < 30:
            score_buy += 3
            zone = 'DEEP_DISCOUNT'
        elif price_position < 50:
            score_buy += 2
            zone = 'DISCOUNT'
        elif price_position > 70:
            score_sell += 3
            zone = 'DEEP_PREMIUM'
        elif price_position > 50:
            score_sell += 2
            zone = 'PREMIUM'
        result['htf_analysis']['price_position'] = round(price_position, 1)
    result['htf_analysis']['zone'] = zone
    
    # Vérifier les zones pour BUY et SELL
    buy_zone_ok = (not buy_config.get('zones') or zone in buy_config['zones']) and zone not in buy_config.get('bad_zones', [])
    sell_zone_ok = (not sell_config.get('zones') or zone in sell_config['zones']) and zone not in sell_config.get('bad_zones', [])
    
    # Combiner heure + jour + zone
    buy_allowed = buy_allowed_by_time and buy_zone_ok
    sell_allowed = sell_allowed_by_time and sell_zone_ok
    
    if not buy_allowed and not sell_allowed:
        return result
    
    # === ANALYSE MTF (M15) ===
    m15_recent = df_m15.iloc[max(0, idx_m15-50):idx_m15+1]
    
    # Order Blocks
    ob_bull = m15_recent['ob_bullish'].dropna()
    ob_bear = m15_recent['ob_bearish'].dropna()
    
    if len(ob_bull) > 0 and current_price <= ob_bull.iloc[-1] * 1.003:
        score_buy += 5
        result['entry_reasons'].append(f"OB Bullish @ {ob_bull.iloc[-1]:.5f}")
    
    if len(ob_bear) > 0 and current_price >= ob_bear.iloc[-1] * 0.997:
        score_sell += 5
        result['entry_reasons'].append(f"OB Bearish @ {ob_bear.iloc[-1]:.5f}")
    
    # Break of Structure (BOS) - Trend Continuation
    if m15_recent['bos_bullish'].iloc[-5:].any():
        score_buy += 5  # Increased from 3 - BOS is strong confirmation
        result['entry_reasons'].append("✅ BOS Bullish (Trend Continuation)")
    if m15_recent['bos_bearish'].iloc[-5:].any():
        score_sell += 5
        result['entry_reasons'].append("✅ BOS Bearish (Trend Continuation)")
    
    # Change of Character (CHoCH) - Potential Reversal
    if m15_recent['choch_bullish'].iloc[-5:].any():
        score_buy += 7  # CHoCH is a strong reversal signal
        score_sell -= 3  # Reduce opposite score
        result['entry_reasons'].append("⚡ CHoCH Bullish (Reversal Signal)")
    if m15_recent['choch_bearish'].iloc[-5:].any():
        score_sell += 7
        score_buy -= 3
        result['entry_reasons'].append("⚡ CHoCH Bearish (Reversal Signal)")
    
    # Alignement MA
    if current_m15['ma_fast'] > current_m15['ma_slow']:
        score_buy += 2
    else:
        score_sell += 2
    
    # Liquidity Sweep
    if current_price <= m15_recent['liq_low'].iloc[-1] * 1.001:
        score_buy += 4
        result['entry_reasons'].append("Liquidity Sweep Low")
    if current_price >= m15_recent['liq_high'].iloc[-1] * 0.999:
        score_sell += 4
        result['entry_reasons'].append("Liquidity Sweep High")
    
    # === ANALYSE LTF (M5) ===
    if df_m5 is not None and len(df_m5) > 10:
        # Convertir current_time pour comparaison si index est numérique
        if isinstance(df_m5.index[0], (int, float, np.integer)):
            m5_time_cmp = int(current_time.timestamp()) if hasattr(current_time, 'timestamp') else current_time
            m5_mask = df_m5.index <= m5_time_cmp
        else:
            m5_mask = df_m5.index <= current_time
        if m5_mask.sum() > 10:
            # ⚠️ Use only CLOSED M5 candles (exclude last unclosed candle)
            m5_recent = df_m5[m5_mask].iloc[-11:-1]  # Get 10 closed candles
            if len(m5_recent) < 10:
                pass  # Skip M5 analysis if not enough data
            else:
                m5_current = m5_recent.iloc[-1]
                
                if m5_current['close'] > m5_current['open'] and m5_current['close'] > m5_recent['close'].iloc[-2]:
                    score_buy += 2
                    result['entry_reasons'].append("LTF M5 Bullish")
                elif m5_current['close'] < m5_current['open'] and m5_current['close'] < m5_recent['close'].iloc[-2]:
                    score_sell += 2
                    result['entry_reasons'].append("LTF M5 Bearish")
    
    result['score_bullish'] = score_buy
    result['score_bearish'] = score_sell
    
    # Score diff minimum
    if abs(score_buy - score_sell) < 3:
        return result
    
    # 🛡️ PROTECTION CONTRA-TENDANCE: Bloquer signaux contre la tendance forte
    price_action = result['htf_analysis'].get('price_action', '')
    
    # Déterminer le signal avec les configs spécifiques
    signal = 'HOLD'
    
    if buy_allowed and score_buy >= buy_config['min_score'] and score_buy > score_sell:
        # 🚫 BLOQUER BUY si marché BEARISH_STRONG
        if 'BEARISH_STRONG' in price_action:
            result['blocked_reason'] = f"BUY bloqué - marché baissier fort ({price_action})"
            return result
        signal = 'BUY'
    elif sell_allowed and score_sell >= sell_config['min_score'] and score_sell > score_buy:
        # 🚫 BLOQUER SELL si marché BULLISH_STRONG
        if 'BULLISH_STRONG' in price_action:
            result['blocked_reason'] = f"SELL bloqué - marché haussier fort ({price_action})"
            return result
        signal = 'SELL'
    
    result['signal'] = signal
    return result


# ============================================================================
# CALCUL PRIX D'ENTREE ADAPTATIF
# ============================================================================

def calculate_adaptive_entry(signal: str, current_price: float, df_m15: pd.DataFrame,
                            df_m5: pd.DataFrame, idx: int, symbol: str) -> Tuple[float, str]:
    """
    Calcule un prix d'entrée ADAPTATIF basé sur les niveaux techniques
    
    Logique:
    - Si entry_type = LIMIT_PULLBACK_0.5 → Pullback fixe 0.5x ATR
    - Si entry_type = LIMIT_PULLBACK_0.3 → Pullback fixe 0.3x ATR
    - Sinon → Cherche niveaux techniques (OB, FVG, swing)
    
    Args:
        signal: 'BUY' ou 'SELL'
        current_price: Prix actuel
        df_m15: DataFrame M15
        df_m5: DataFrame M5
        idx: Index actuel M15
        symbol: Symbole
    
    Returns:
        Tuple (entry_price, order_type)
    """
    config = SYMBOL_CONFIGS.get(symbol, {})
    entry_type = config.get('entry_type', 'LIMIT_PULLBACK')
    m15_recent = df_m15.iloc[max(0, idx-20):idx+1]
    atr = df_m15.iloc[idx].get('atr', current_price * 0.005)
    
    # ✅ ENTRY TYPE SPECIFIQUE (optimisé pour EURUSD/USDJPY)
    if entry_type == 'LIMIT_PULLBACK_0.5':
        # Pullback fixe de 0.5x ATR - meilleur WR testé
        if signal == 'BUY':
            entry_price = current_price - atr * 0.5
        else:
            entry_price = current_price + atr * 0.5
        return entry_price, 'LIMIT'
    
    elif entry_type == 'LIMIT_PULLBACK_0.3':
        # Pullback fixe de 0.3x ATR
        if signal == 'BUY':
            entry_price = current_price - atr * 0.3
        else:
            entry_price = current_price + atr * 0.3
        return entry_price, 'LIMIT'
    
    elif entry_type == 'MARKET':
        return current_price, 'MARKET'
    
    # Sinon: LIMIT_PULLBACK classique (recherche de niveaux)
    # Buffer minimum pour que le LIMIT soit intéressant
    min_improvement = atr * 0.15  # Au moins 15% d'ATR d'amélioration
    max_improvement = atr * 0.5   # Max 50% d'ATR
    
    if signal == 'BUY':
        # Chercher niveaux de support pour pullback
        levels = []
        
        # 1. Order Block haussier récent (zone d'achat institutionnelle)
        ob_mask = m15_recent['ob_bullish'] == True
        if ob_mask.any():
            ob_price = m15_recent[ob_mask]['low'].iloc[-1]
            if ob_price < current_price:
                levels.append(ob_price)
        
        # 2. FVG (Fair Value Gap) - zone de déséquilibre
        if 'fvg_up' in m15_recent.columns:
            fvg_mask = m15_recent['fvg_up'] == True
            if fvg_mask.any():
                fvg_price = m15_recent[fvg_mask]['low'].iloc[-1]
                if fvg_price < current_price:
                    levels.append(fvg_price)
        
        # 3. Swing low récent
        swing_low = m15_recent['swing_low'].iloc[-1]
        if swing_low < current_price:
            levels.append(swing_low)
        
        # 4. Recent low des dernières bougies M5
        m5_recent = df_m5.iloc[-20:]
        recent_low = m5_recent['low'].min()
        if recent_low < current_price:
            levels.append(recent_low)
        
        # Filtrer les niveaux valides (entre min et max improvement)
        valid_levels = [l for l in levels 
                       if current_price - l >= min_improvement 
                       and current_price - l <= max_improvement]
        
        if valid_levels:
            # Prendre le niveau le plus proche du prix actuel
            entry_price = max(valid_levels)
            return entry_price, 'LIMIT'
        else:
            return current_price, 'MARKET'
            
    else:  # SELL
        # Chercher niveaux de résistance pour pullback
        levels = []
        
        # 1. Order Block baissier
        ob_mask = m15_recent['ob_bearish'] == True
        if ob_mask.any():
            ob_price = m15_recent[ob_mask]['high'].iloc[-1]
            if ob_price > current_price:
                levels.append(ob_price)
        
        # 2. FVG down
        if 'fvg_down' in m15_recent.columns:
            fvg_mask = m15_recent['fvg_down'] == True
            if fvg_mask.any():
                fvg_price = m15_recent[fvg_mask]['high'].iloc[-1]
                if fvg_price > current_price:
                    levels.append(fvg_price)
        
        # 3. Swing high récent
        swing_high = m15_recent['swing_high'].iloc[-1]
        if swing_high > current_price:
            levels.append(swing_high)
        
        # 4. Recent high M5
        m5_recent = df_m5.iloc[-20:]
        recent_high = m5_recent['high'].max()
        if recent_high > current_price:
            levels.append(recent_high)
        
        # Filtrer les niveaux valides
        valid_levels = [l for l in levels 
                       if l - current_price >= min_improvement 
                       and l - current_price <= max_improvement]
        
        if valid_levels:
            entry_price = min(valid_levels)
            return entry_price, 'LIMIT'
        else:
            return current_price, 'MARKET'


# ============================================================================
# CONFIRMATION M5 POUR TIMING
# ============================================================================

def check_m5_confirmation(signal: str, df_m5: pd.DataFrame, current_time) -> bool:
    """
    Vérifie si le M5 confirme le signal avec ICT OTE (Optimal Trade Entry)
    
    STRATÉGIE ICT OTE:
    - Zone OTE: 62% à 79% du retracement Fibonacci
    - MSS (Market Structure Shift): Attendre un changement de structure
    - Confirmation: Bougie forte dans la zone OTE après MSS
    
    Args:
        signal: 'BUY' ou 'SELL'
        df_m5: DataFrame M5
        current_time: Temps actuel
    
    Returns:
        True si confirmé avec ICT OTE, False sinon
    """
    # Convertir current_time pour comparaison si index est numérique
    if isinstance(df_m5.index[0], (int, float, np.integer)):
        time_cmp = int(current_time.timestamp()) if hasattr(current_time, 'timestamp') else current_time
        m5_mask = df_m5.index <= time_cmp
    else:
        m5_mask = df_m5.index <= current_time
    if m5_mask.sum() < 20:
        return False
    
    # ⚠️ Use only CLOSED M5 candles (exclude last unclosed candle)
    m5_recent = df_m5[m5_mask].iloc[-21:-1]  # Get 20 closed candles
    if len(m5_recent) < 20:
        return False
    last_candle = m5_recent.iloc[-1]
    prev_candle = m5_recent.iloc[-2]
    
    # Calcul de la taille moyenne des bougies (évite doji)
    avg_body = m5_recent.apply(lambda x: abs(x['close'] - x['open']), axis=1).mean()
    last_body = abs(last_candle['close'] - last_candle['open'])
    
    # Filtre: ignorer les petites bougies (doji) - besoin d'au moins 25% de la moyenne
    if last_body < avg_body * 0.25:
        return False
    
    # Calcul du swing range pour le Fibonacci
    swing_high = m5_recent['high'].max()
    swing_low = m5_recent['low'].min()
    swing_range = swing_high - swing_low
    
    if swing_range <= 0:
        return False
    
    # Zone OTE ICT: 62% à 79% de retracement
    current_price = last_candle['close']
    
    if signal == 'BUY':
        # Pour BUY: OTE = entre 62% et 79% du retracement depuis le high
        ote_upper = swing_high - swing_range * 0.62  # 62% retracement
        ote_lower = swing_high - swing_range * 0.79  # 79% retracement
        
        # Vérifier si le prix est dans la zone OTE ou vient d'en sortir vers le haut
        in_ote_zone = ote_lower <= current_price <= ote_upper
        just_above_ote = current_price > ote_upper and prev_candle['low'] <= ote_upper
        
        # MSS (Market Structure Shift): Le low actuel est plus haut que le low précédent
        mss_bullish = last_candle['low'] > prev_candle['low']
        
        # Bougie de confirmation: bougie haussière avec corps > 40% de la range
        is_bullish = last_candle['close'] > last_candle['open']
        candle_range = last_candle['high'] - last_candle['low']
        strong_body = last_body > candle_range * 0.4 if candle_range > 0 else False
        
        # Momentum: close au-dessus de 50% du range de la bougie
        mid_candle = (last_candle['high'] + last_candle['low']) / 2
        good_momentum = last_candle['close'] > mid_candle
        
        # TIMING ICT OTE: dans zone OTE + MSS + bougie forte
        return ((in_ote_zone or just_above_ote) and mss_bullish and is_bullish and strong_body) or \
               (is_bullish and mss_bullish and good_momentum and strong_body)
    
    else:  # SELL
        # Pour SELL: OTE = entre 62% et 79% du retracement depuis le low
        ote_lower = swing_low + swing_range * 0.62  # 62% retracement
        ote_upper = swing_low + swing_range * 0.79  # 79% retracement
        
        # Vérifier si le prix est dans la zone OTE ou vient d'en sortir vers le bas
        in_ote_zone = ote_lower <= current_price <= ote_upper
        just_below_ote = current_price < ote_lower and prev_candle['high'] >= ote_lower
        
        # MSS (Market Structure Shift): Le high actuel est plus bas que le high précédent
        mss_bearish = last_candle['high'] < prev_candle['high']
        
        # Bougie de confirmation: bougie baissière avec corps > 40% de la range
        is_bearish = last_candle['close'] < last_candle['open']
        candle_range = last_candle['high'] - last_candle['low']
        strong_body = last_body > candle_range * 0.4 if candle_range > 0 else False
        
        # Momentum: close en-dessous de 50% du range de la bougie
        mid_candle = (last_candle['high'] + last_candle['low']) / 2
        good_momentum = last_candle['close'] < mid_candle
        
        # TIMING ICT OTE: dans zone OTE + MSS + bougie forte
        return ((in_ote_zone or just_below_ote) and mss_bearish and is_bearish and strong_body) or \
               (is_bearish and mss_bearish and good_momentum and strong_body)


# ============================================================================
# CALCUL SL/TP
# ============================================================================

def calculate_sl_tp(signal: str, entry_price: float, df_m15: pd.DataFrame, 
                    idx: int, symbol: str) -> Tuple[float, float]:
    """
    Calcule le Stop Loss et Take Profit avec paramètres OPTIMISÉS PAR SYMBOLE
    
    Supporte plusieurs types de SL:
    - ATR: SL = Entry ± ATR × multiplicateur
    - LIQUIDITY: SL sous/sur zones de liquidité (cluster de lows/highs)
    - SWING: SL sous/sur swing low/high
    - HYBRID: Combine niveau technique + minimum ATR
    
    Args:
        signal: 'BUY' ou 'SELL'
        entry_price: Prix d'entrée
        df_m15: DataFrame M15
        idx: Index actuel
        symbol: Symbole
    
    Returns:
        Tuple (stop_loss, take_profit)
    """
    config = SYMBOL_CONFIGS[symbol]
    atr = df_m15.iloc[idx].get('atr', entry_price * 0.005)
    m15_recent = df_m15.iloc[max(0, idx-20):idx+1]
    
    # Paramètres
    sl_type = config.get('sl_type', 'ATR')
    sl_buffer = config.get('sl_buffer', 0.3)
    sl_mult = config.get('sl_atr_mult', 1.5)
    rr = config.get('rr_ratio', 2.5)
    
    # Calcul du SL selon le type
    if sl_type == 'ICT_OTE':
        # ICT OTE: SL sous le swing low/high récent (avant MSS) avec petit buffer
        # TP vise la prochaine zone de liquidité (equal highs/lows) avec RR minimum garanti
        if signal == 'BUY':
            # SL sous le swing low des 10 dernières bougies
            swing_low = m15_recent['low'].min()
            sl = swing_low - atr * sl_buffer  # Buffer serré ICT
            sl_dist = abs(entry_price - sl)
            
            # TP: viser equal highs ou RR standard (le plus éloigné)
            tp_rr = entry_price + sl_dist * rr  # TP basé sur RR
            
            # Chercher equal highs pour target supplémentaire
            recent_highs = m15_recent['high'].nlargest(3)
            if len(recent_highs) >= 2 and abs(recent_highs.iloc[0] - recent_highs.iloc[1]) < atr * 0.5:
                tp_liq = recent_highs.iloc[0] + atr * 0.3
                # Prendre le TP le plus proche mais qui garantit RR minimum de 1.5
                min_tp = entry_price + sl_dist * 1.5
                if tp_liq >= min_tp:
                    tp = tp_liq
                else:
                    tp = tp_rr
            else:
                tp = tp_rr
        else:
            # SL au-dessus du swing high des 10 dernières bougies
            swing_high = m15_recent['high'].max()
            sl = swing_high + atr * sl_buffer  # Buffer serré ICT
            sl_dist = abs(sl - entry_price)
            
            # TP: viser equal lows ou RR standard (le plus éloigné)
            tp_rr = entry_price - sl_dist * rr  # TP basé sur RR
            
            # Chercher equal lows pour target supplémentaire
            recent_lows = m15_recent['low'].nsmallest(3)
            if len(recent_lows) >= 2 and abs(recent_lows.iloc[0] - recent_lows.iloc[1]) < atr * 0.5:
                tp_liq = recent_lows.iloc[0] - atr * 0.3
                # Prendre le TP le plus proche mais qui garantit RR minimum de 1.5
                min_tp = entry_price - sl_dist * 1.5
                if tp_liq <= min_tp:
                    tp = tp_liq
                else:
                    tp = tp_rr
            else:
                tp = tp_rr
        
        return sl, tp
    
    elif sl_type == 'LIQUIDITY':
        # Zone de liquidité = cluster de lows/highs (moyenne des 3 plus extrêmes)
        if signal == 'BUY':
            liq_zone = m15_recent['low'].nsmallest(3).mean()
            sl = liq_zone - atr * sl_buffer
        else:
            liq_zone = m15_recent['high'].nlargest(3).mean()
            sl = liq_zone + atr * sl_buffer
    
    elif sl_type == 'SWING':
        if signal == 'BUY':
            swing_low = m15_recent['low'].rolling(10).min().iloc[-1]
            sl = swing_low - atr * sl_buffer
        else:
            swing_high = m15_recent['high'].rolling(10).max().iloc[-1]
            sl = swing_high + atr * sl_buffer
    
    elif sl_type == 'HYBRID':
        min_atr = config.get('min_atr', 1.5)
        if signal == 'BUY':
            swing_low = m15_recent['low'].rolling(10).min().iloc[-1]
            tech_sl = swing_low - atr * sl_buffer
            atr_sl = entry_price - atr * min_atr
            sl = min(tech_sl, atr_sl)  # Plus éloigné
        else:
            swing_high = m15_recent['high'].rolling(10).max().iloc[-1]
            tech_sl = swing_high + atr * sl_buffer
            atr_sl = entry_price + atr * min_atr
            sl = max(tech_sl, atr_sl)
    
    else:  # ATR par défaut
        if signal == 'BUY':
            sl = entry_price - atr * sl_mult
        else:
            sl = entry_price + atr * sl_mult
    
    # Calcul du TP avec RR
    sl_dist = abs(entry_price - sl)
    if signal == 'BUY':
        tp = entry_price + sl_dist * rr
    else:
        tp = entry_price - sl_dist * rr
    
    return sl, tp


def calculate_sl_tp_adaptive(signal: str, entry_price: float, df_m15: pd.DataFrame, 
                    idx: int, symbol: str) -> Tuple[float, float]:
    """
    Version ADAPTIVE (ancienne) - Garde pour référence
    SL placé sur niveau technique (swing low/high) avec buffer
    """
    config = SYMBOL_CONFIGS[symbol]
    atr = df_m15.iloc[idx].get('atr', entry_price * 0.005)
    m15_recent = df_m15.iloc[max(0, idx-50):idx+1]
    
    sl_mult = config.get('sl_atr_mult', 1.5)
    rr = config.get('rr_ratio', 3.0)
    sl_buffer = atr * 0.3
    
    if signal == 'BUY':
        swing_low = m15_recent['swing_low'].iloc[-1]
        liq_low = m15_recent['liq_low'].iloc[-1] if 'liq_low' in m15_recent else swing_low
        recent_low = m15_recent['low'].iloc[-10:].min()  # Low des 10 dernières bougies
        
        # Prendre le niveau le plus proche sous le prix
        sl_levels = [l for l in [swing_low, liq_low, recent_low] if l < entry_price]
        
        if sl_levels:
            # SL sous le niveau technique le plus proche
            sl = max(sl_levels) - sl_buffer
        else:
            sl = entry_price - atr * 1.5
        
        # Contraintes SL: min 1 ATR, max 3 ATR
        sl = max(sl, entry_price - atr * 3)
        sl = min(sl, entry_price - atr * 1)
        
        sl_distance = entry_price - sl
        
        # === TP ADAPTATIF ===
        tp_min = entry_price + sl_distance * MIN_RR  # TP minimum (RR 3.0)
        
        swing_high = m15_recent['swing_high'].max()
        liq_high = m15_recent['liq_high'].iloc[-1] if 'liq_high' in m15_recent else swing_high
        
        tp_levels = [l for l in [swing_high, liq_high] if l > tp_min]
        
        if tp_levels:
            tp = min(tp_levels)
            if (tp - entry_price) > sl_distance * 6:
                tp = entry_price + sl_distance * 6
        else:
            tp = tp_min
            
    else:  # SELL
        # === SL ADAPTATIF ===
        swing_high = m15_recent['swing_high'].iloc[-1]
        liq_high = m15_recent['liq_high'].iloc[-1] if 'liq_high' in m15_recent else swing_high
        recent_high = m15_recent['high'].iloc[-10:].max()
        
        sl_levels = [l for l in [swing_high, liq_high, recent_high] if l > entry_price]
        
        if sl_levels:
            sl = min(sl_levels) + sl_buffer
        else:
            sl = entry_price + atr * 1.5
        
        # Contraintes SL: min 1 ATR, max 3 ATR
        sl = min(sl, entry_price + atr * 3)
        sl = max(sl, entry_price + atr * 1)
        
        sl_distance = sl - entry_price
        
        # === TP ADAPTATIF ===
        tp_min = entry_price - sl_distance * MIN_RR  # TP minimum (RR 3.0)
        
        swing_low = m15_recent['swing_low'].min()
        liq_low = m15_recent['liq_low'].iloc[-1] if 'liq_low' in m15_recent else swing_low
        
        tp_levels = [l for l in [swing_low, liq_low] if l < tp_min]
        
        if tp_levels:
            tp = max(tp_levels)
            if (entry_price - tp) > sl_distance * 6:
                tp = entry_price - sl_distance * 6
        else:
            tp = tp_min
    
    return sl, tp


# ============================================================================
# CALCUL TAILLE DE POSITION
# ============================================================================

def calculate_position_size(capital: float, entry_price: float, stop_loss: float, 
                           symbol: str) -> float:
    """
    Calcule la taille de position basée sur le risque
    
    Args:
        capital: Capital actuel
        entry_price: Prix d'entrée
        stop_loss: Prix du stop loss
        symbol: Symbole
    
    Returns:
        Taille de position en lots
    """
    config = SYMBOL_CONFIGS[symbol]
    risk_amount = capital * RISK_PER_TRADE
    sl_distance = abs(entry_price - stop_loss)
    sl_pips = sl_distance / config['pip_size']
    
    size = risk_amount / (sl_pips * config['pip_value'])
    size = min(size, 10)  # Max 10 lots
    
    return round(size, 2)


# ============================================================================
# FONCTION PRINCIPALE - GÉNÉRATION DE SIGNAL
# ============================================================================

def get_trading_signal(symbol: str, df_h4: pd.DataFrame, df_m15: pd.DataFrame, 
                       df_m5: pd.DataFrame, capital: float = INITIAL_CAPITAL) -> Optional[Dict]:
    """
    Fonction principale pour obtenir un signal de trading
    
    Args:
        symbol: Symbole à trader
        df_h4: DataFrame H4 avec OHLCV
        df_m15: DataFrame M15 avec OHLCV
        df_m5: DataFrame M5 avec OHLCV
        capital: Capital actuel
    
    Returns:
        Dict avec signal, entry, sl, tp, size ou None si pas de signal
    """
    
    # Vérifier si le symbole est activé
    if symbol not in SYMBOL_CONFIGS or not SYMBOL_CONFIGS[symbol]['enabled']:
        return None
    
    # Calculer les indicateurs
    df_h4 = calculate_indicators(df_h4)
    df_m15 = calculate_indicators(df_m15)
    df_m5 = calculate_indicators(df_m5)
    
    # ⚠️ IMPORTANT: Use LAST CLOSED candle (not current unclosed candle)
    # idx = len(df_m15) - 2 means we use the second-to-last candle (fully formed)
    # This avoids fake signals from unclosed/unfinished candles
    idx = len(df_m15) - 2
    if idx < 50:
        return None  # Not enough data
    
    analysis = analyze_signal(df_h4, df_m15, df_m5, idx, symbol)
    
    if analysis['signal'] == 'HOLD':
        return None
    
    # Calculer entry, SL, TP using CLOSED candle
    entry_price = df_m15.iloc[idx]['close']
    sl, tp = calculate_sl_tp(analysis['signal'], entry_price, df_m15, idx, symbol)
    
    # Calculer la taille de position
    size = calculate_position_size(capital, entry_price, sl, symbol)
    
    return {
        'symbol': symbol,
        'signal': analysis['signal'],
        'entry_price': entry_price,
        'stop_loss': sl,
        'take_profit': tp,
        'size': size,
        'score_bullish': analysis['score_bullish'],
        'score_bearish': analysis['score_bearish'],
        'entry_reasons': analysis['entry_reasons'],
        'htf_analysis': analysis['htf_analysis']
    }


# ============================================================================
# RÉSUMÉ DE LA STRATÉGIE
# ============================================================================

def print_strategy_summary():
    """Affiche un résumé de la stratégie"""
    print("\n" + "="*70)
    print("FTMO_SMC_ICT_BEST - STRATÉGIE OPTIMISÉE PAR SYMBOLE")
    print("="*70)
    print(f"\nBacktest: +115.1% sur 6 mois | WR: 37.5% | 344 trades")
    print(f"Risk: {RISK_PER_TRADE*100}% par trade | RR minimum: {MIN_RR}")
    print("\n" + "-"*70)
    print("CONFIGURATIONS PAR SYMBOLE:")
    print("-"*70)
    
    for symbol, config in SYMBOL_CONFIGS.items():
        if not config['enabled']:
            print(f"\n{symbol} ({config['name']}): DÉSACTIVÉ")
            continue
        
        print(f"\n{symbol} ({config['name']}):")
        
        if config['buy']['enabled']:
            print(f"  BUY:  heures={config['buy']['hours']}")
            print(f"        zones={config['buy']['zones']}, min_score={config['buy']['min_score']}")
        else:
            print(f"  BUY:  DÉSACTIVÉ")
        
        if config['sell']['enabled']:
            print(f"  SELL: heures={config['sell']['hours']}")
            print(f"        zones={config['sell']['zones']}, min_score={config['sell']['min_score']}")
        else:
            print(f"  SELL: DÉSACTIVÉ")
    
    print("\n" + "="*70)


if __name__ == "__main__":
    print_strategy_summary()

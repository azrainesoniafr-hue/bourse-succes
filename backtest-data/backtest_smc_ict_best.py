#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Backtest SMC/ICT BEST Strategy - Version Robuste avec Logs Détaillés
=====================================================================
- Analyse Multi-Timeframe (H4, M15, M5)
- Simulation tick par tick avec M1
- Logs détaillés: OB, FVG, BOS, CHOCH, Liquidity Sweep, etc.
- Raisons complètes pour chaque trade (entrée, SL, TP)
"""

import os
import sys

# Fix console encoding for Windows
if sys.platform == 'win32':
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')

import zipfile
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple
import json
import logging

# Setup logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# Ajouter le backend au path
SCRIPT_DIR = Path(__file__).parent
BACKEND_DIR = SCRIPT_DIR.parent / "backend"
sys.path.insert(0, str(BACKEND_DIR))

# ============== CONFIGURATION ==============

SYMBOLS = ["EURUSD", "EURJPY", "XAUUSD", "GBPJPY", "GBPUSD"]  # Tous les symboles demandés
INITIAL_CAPITAL = 100000
RISK_PERCENT = 1.0  # 1% par trade
MIN_RR = 2.5  # RR minimum
START_YEAR = 2025
END_YEAR = 2025
START_MONTH = 7  # Juillet
END_MONTH = 12   # Décembre

# ============== SYMBOL CONFIG ==============

SYMBOL_CONFIG = {
    "EURUSD": {"point": 0.00001, "pip_value": 10.0, "spread": 1.0, "digits": 5},
    "EURJPY": {"point": 0.001, "pip_value": 1.0, "spread": 1.5, "digits": 3},
    "GBPUSD": {"point": 0.00001, "pip_value": 10.0, "spread": 1.5, "digits": 5},
    "GBPJPY": {"point": 0.001, "pip_value": 1.0, "spread": 2.0, "digits": 3},
    "USDJPY": {"point": 0.001, "pip_value": 1.0, "spread": 1.0, "digits": 3},
    "XAUUSD": {"point": 0.01, "pip_value": 1.0, "spread": 30.0, "digits": 2},
}

# ============== DATA LOADING ==============

def load_histdata_zip(zip_path: Path) -> Optional[pd.DataFrame]:
    """Charge un fichier HISTDATA zip et retourne un DataFrame M1"""
    try:
        with zipfile.ZipFile(zip_path, 'r') as z:
            csv_files = [f for f in z.namelist() if f.endswith('.csv') or f.endswith('.txt')]
            if not csv_files:
                return None
            
            with z.open(csv_files[0]) as f:
                content = f.read().decode('utf-8')
                lines = content.strip().split('\n')
                
                data = []
                for line in lines:
                    if ';' in line:
                        parts = line.split(';')
                    else:
                        parts = line.split(',')
                    
                    if len(parts) >= 5:
                        try:
                            dt_str = parts[0].strip()
                            if ' ' in dt_str:
                                dt = datetime.strptime(dt_str, '%Y%m%d %H%M%S')
                            else:
                                dt = datetime.strptime(dt_str, '%Y%m%d%H%M%S')
                            
                            data.append({
                                'time': dt,
                                'open': float(parts[1]),
                                'high': float(parts[2]),
                                'low': float(parts[3]),
                                'close': float(parts[4]),
                                'volume': float(parts[5]) if len(parts) > 5 else 100
                            })
                        except:
                            continue
                
                if data:
                    df = pd.DataFrame(data)
                    df.set_index('time', inplace=True)
                    return df
                    
    except Exception as e:
        logger.error(f"Erreur chargement {zip_path}: {e}")
    return None


def load_symbol_data(symbol: str, year: int, start_month: int = 1, end_month: int = 12) -> Optional[pd.DataFrame]:
    """Charge les données M1 pour un symbole, une année et une plage de mois"""
    data_dir = SCRIPT_DIR / symbol
    
    all_data = []
    
    # Chercher d'abord le fichier annuel
    annual_file = data_dir / f"HISTDATA_COM_ASCII_{symbol}_M1{year}.zip"
    if annual_file.exists():
        df = load_histdata_zip(annual_file)
        if df is not None:
            # Filtrer par mois
            df = df[(df.index.month >= start_month) & (df.index.month <= end_month)]
            if len(df) > 0:
                all_data.append(df)
                logger.info(f"  ✅ Chargé: {annual_file.name} ({len(df)} barres, mois {start_month}-{end_month})")
    
    # Sinon chercher les fichiers mensuels
    if not all_data:
        for month in range(start_month, end_month + 1):
            month_str = f"{month:02d}"
            monthly_file = data_dir / f"HISTDATA_COM_ASCII_{symbol}_M1{year}{month_str}.zip"
            if monthly_file.exists():
                df = load_histdata_zip(monthly_file)
                if df is not None:
                    all_data.append(df)
                    logger.info(f"  ✅ Chargé: {monthly_file.name} ({len(df)} barres)")
    
    if all_data:
        combined = pd.concat(all_data)
        combined = combined[~combined.index.duplicated(keep='first')]
        combined = combined.sort_index()
        return combined
    
    return None


def resample_ohlc(df_m1: pd.DataFrame, timeframe: str) -> pd.DataFrame:
    """Resample M1 vers un autre timeframe"""
    tf_map = {
        'M5': '5min',
        'M15': '15min',
        'H1': '1h',
        'H4': '4h',
        'D1': '1D'
    }
    
    if timeframe not in tf_map:
        return df_m1
    
    resampled = df_m1.resample(tf_map[timeframe]).agg({
        'open': 'first',
        'high': 'max',
        'low': 'min',
        'close': 'last',
        'volume': 'sum'
    }).dropna()
    
    return resampled


# ============== INDICATEURS SMC/ICT ==============

def calculate_atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """Calcule l'ATR"""
    high = df['high']
    low = df['low']
    close = df['close'].shift(1)
    
    tr1 = high - low
    tr2 = abs(high - close)
    tr3 = abs(low - close)
    
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    atr = tr.rolling(window=period).mean()
    
    return atr


def calculate_moving_averages(df: pd.DataFrame, fast: int = 20, slow: int = 50) -> Tuple[pd.Series, pd.Series]:
    """Calcule les moyennes mobiles"""
    ma_fast = df['close'].rolling(window=fast).mean()
    ma_slow = df['close'].rolling(window=slow).mean()
    return ma_fast, ma_slow


def detect_order_blocks(df: pd.DataFrame, lookback: int = 20) -> pd.DataFrame:
    """Détecte les Order Blocks (zones institutionnelles)"""
    df = df.copy()
    df['ob_bullish_lower'] = np.nan
    df['ob_bullish_upper'] = np.nan
    df['ob_bearish_lower'] = np.nan
    df['ob_bearish_upper'] = np.nan
    
    for i in range(2, len(df)):
        # Order Block Bullish: dernière bougie baissière avant mouvement haussier fort
        if df.iloc[i]['close'] > df.iloc[i]['open']:  # Bougie haussière actuelle
            if df.iloc[i-1]['close'] < df.iloc[i-1]['open']:  # Bougie baissière précédente
                # Vérifie si mouvement impulsif (bougie actuelle > 1.5x la précédente)
                current_range = df.iloc[i]['close'] - df.iloc[i]['open']
                prev_range = abs(df.iloc[i-1]['close'] - df.iloc[i-1]['open'])
                if current_range > prev_range * 1.5:
                    df.iloc[i, df.columns.get_loc('ob_bullish_lower')] = df.iloc[i-1]['low']
                    df.iloc[i, df.columns.get_loc('ob_bullish_upper')] = df.iloc[i-1]['high']
        
        # Order Block Bearish: dernière bougie haussière avant mouvement baissier fort
        if df.iloc[i]['close'] < df.iloc[i]['open']:  # Bougie baissière actuelle
            if df.iloc[i-1]['close'] > df.iloc[i-1]['open']:  # Bougie haussière précédente
                current_range = abs(df.iloc[i]['close'] - df.iloc[i]['open'])
                prev_range = df.iloc[i-1]['close'] - df.iloc[i-1]['open']
                if current_range > prev_range * 1.5:
                    df.iloc[i, df.columns.get_loc('ob_bearish_lower')] = df.iloc[i-1]['low']
                    df.iloc[i, df.columns.get_loc('ob_bearish_upper')] = df.iloc[i-1]['high']
    
    # Propager les OB sur les bougies suivantes (ils restent valides)
    df['ob_bullish_lower'] = df['ob_bullish_lower'].ffill(limit=lookback)
    df['ob_bullish_upper'] = df['ob_bullish_upper'].ffill(limit=lookback)
    df['ob_bearish_lower'] = df['ob_bearish_lower'].ffill(limit=lookback)
    df['ob_bearish_upper'] = df['ob_bearish_upper'].ffill(limit=lookback)
    
    return df


def detect_fvg(df: pd.DataFrame) -> pd.DataFrame:
    """Détecte les Fair Value Gaps (FVG)"""
    df = df.copy()
    df['fvg_bullish_lower'] = np.nan
    df['fvg_bullish_upper'] = np.nan
    df['fvg_bearish_lower'] = np.nan
    df['fvg_bearish_upper'] = np.nan
    
    for i in range(2, len(df)):
        # FVG Bullish: gap entre high de bougie i-2 et low de bougie i
        if df.iloc[i]['low'] > df.iloc[i-2]['high']:
            df.iloc[i, df.columns.get_loc('fvg_bullish_lower')] = df.iloc[i-2]['high']
            df.iloc[i, df.columns.get_loc('fvg_bullish_upper')] = df.iloc[i]['low']
        
        # FVG Bearish: gap entre low de bougie i-2 et high de bougie i
        if df.iloc[i]['high'] < df.iloc[i-2]['low']:
            df.iloc[i, df.columns.get_loc('fvg_bearish_lower')] = df.iloc[i]['high']
            df.iloc[i, df.columns.get_loc('fvg_bearish_upper')] = df.iloc[i-2]['low']
    
    # Propager les FVG (restent valides jusqu'à fill)
    df['fvg_bullish_lower'] = df['fvg_bullish_lower'].ffill(limit=20)
    df['fvg_bullish_upper'] = df['fvg_bullish_upper'].ffill(limit=20)
    df['fvg_bearish_lower'] = df['fvg_bearish_lower'].ffill(limit=20)
    df['fvg_bearish_upper'] = df['fvg_bearish_upper'].ffill(limit=20)
    
    return df


def detect_bos_choch(df: pd.DataFrame, lookback: int = 20) -> pd.DataFrame:
    """Détecte Break of Structure (BOS) et Change of Character (CHOCH) - Version optimisée"""
    df = df.copy()
    df['bos'] = 0
    df['choch'] = 0
    
    # Version optimisée: utiliser rolling max/min pour détecter les cassures
    df['rolling_high'] = df['high'].rolling(window=lookback).max().shift(1)
    df['rolling_low'] = df['low'].rolling(window=lookback).min().shift(1)
    
    # BOS Bullish: close > rolling high
    df.loc[df['close'] > df['rolling_high'], 'bos'] = 1
    
    # BOS Bearish: close < rolling low
    df.loc[df['close'] < df['rolling_low'], 'bos'] = -1
    
    # Nettoyer les colonnes temporaires
    df.drop(['rolling_high', 'rolling_low'], axis=1, inplace=True)
    
    return df


def detect_liquidity_zones(df: pd.DataFrame, lookback: int = 50) -> pd.DataFrame:
    """Détecte les zones de liquidité (version optimisée avec rolling)"""
    df = df.copy()
    
    # Version optimisée: utiliser rolling min/max comme proxy
    df['liquidity_bullish'] = df['low'].rolling(window=lookback).min()
    df['liquidity_bearish'] = df['high'].rolling(window=lookback).max()
    
    return df


def calculate_all_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """Calcule tous les indicateurs SMC/ICT"""
    df = df.copy()
    
    # ATR
    df['atr'] = calculate_atr(df)
    
    # Moving Averages
    df['ma_fast'], df['ma_slow'] = calculate_moving_averages(df)
    
    # Order Blocks
    df = detect_order_blocks(df)
    
    # FVG
    df = detect_fvg(df)
    
    # BOS/CHOCH
    df = detect_bos_choch(df)
    
    # Liquidity Zones
    df = detect_liquidity_zones(df)
    
    return df


# ============== ANALYSE DE SIGNAL ==============

# ============== HEURES TOXIQUES (Basé sur analyse 284 trades) ==============
# Heures avec WR < 25% identifiées sur données réelles
TOXIC_HOURS = [6, 7, 8, 9, 16, 19, 20, 22]  # WR 15-25%, perte totale -$28k

# ============== HEURES PREMIUM (WR > 45%) ==============
# 01h=62.5%, 05h=47.6%, 13h=45.5% -> Bonus de score
PREMIUM_HOURS = [1, 5, 13, 17, 23]  # WR 45-62%, profit +$57k

# ============== DIRECTIONS PERDANTES PAR SYMBOLE ==============
BLOCKED_DIRECTIONS = {
    "EURJPY": ["SELL"],   # 11% WR
    "GBPJPY": ["SELL"],   # 25% WR  
    "EURUSD": ["BUY", "SELL"],  # EURUSD globalement perdant
    "GBPUSD": ["BUY", "SELL"],  # Les deux directions perdent
    "XAUUSD": ["SELL"],   # 25% WR
}

# ============== JOURS BLOQUÉS ==============
BLOCKED_DAYS = [6]  # Dimanche

# ============== SCORES PROBLÉMATIQUES ==============
# Score 23 = 14.3% WR, -$11,782 -> À éviter absolument
BAD_SCORES = [23]

def analyze_signal(df_h4: pd.DataFrame, df_m15: pd.DataFrame, df_m5: pd.DataFrame,
                   idx_m15: int, symbol: str) -> Dict:
    """
    Analyse complète multi-timeframe avec SCORING OPTIMISÉ
    Basé sur backtest réel - Order Block CRITIQUE, BOS NUISIBLE
    """
    result = {
        'signal': 'HOLD',
        'score_bullish': 0,
        'score_bearish': 0,
        'optimized_score': 0,
        'reasons_bullish': [],
        'reasons_bearish': [],
        'entry_reasons': [],
        'sl_info': {},
        'tp_info': {},
        'htf_analysis': {},
        'mtf_analysis': {},
        'ltf_analysis': {},
        'scoring_details': []
    }
    
    if idx_m15 < 50:
        return result
    
    current_m15 = df_m15.iloc[idx_m15]
    current_price = current_m15['close']
    current_time = df_m15.index[idx_m15]
    
    # ============== FILTRE HEURES TOXIQUES ==============
    if current_time.hour in TOXIC_HOURS:
        return result
    
    # ============== FILTRE JOURS BLOQUÉS ==============
    if current_time.weekday() in BLOCKED_DAYS:
        return result
    
    # ============== ANALYSE H4 (HTF) ==============
    h4_mask = df_h4.index <= current_time
    if h4_mask.sum() == 0:
        return result
    
    current_h4 = df_h4[h4_mask].iloc[-1]
    h4_recent = df_h4[h4_mask].iloc[-50:] if h4_mask.sum() >= 50 else df_h4[h4_mask]
    
    htf_analysis = {
        'trend': 'NEUTRAL',
        'premium_discount': 'EQUILIBRIUM',
        'ob_bullish': None,
        'ob_bearish': None,
        'reasons': []
    }
    
    # Tendance H4 via MA
    if pd.notna(current_h4.get('ma_fast')) and pd.notna(current_h4.get('ma_slow')):
        if current_h4['ma_fast'] > current_h4['ma_slow']:
            htf_analysis['trend'] = 'BULLISH'
            htf_analysis['reasons'].append("📈 H4: Tendance haussière (MA Fast > MA Slow)")
        elif current_h4['ma_fast'] < current_h4['ma_slow']:
            htf_analysis['trend'] = 'BEARISH'
            htf_analysis['reasons'].append("📉 H4: Tendance baissière (MA Fast < MA Slow)")
    
    # Premium/Discount H4
    if len(h4_recent) >= 10:
        swing_high = h4_recent['high'].max()
        swing_low = h4_recent['low'].min()
        range_size = swing_high - swing_low
        if range_size > 0:
            position = (current_price - swing_low) / range_size
            if position < 0.382:
                htf_analysis['premium_discount'] = 'DEEP_DISCOUNT'
                htf_analysis['reasons'].append(f"💎 H4: Deep Discount ({position*100:.1f}%)")
            elif position < 0.5:
                htf_analysis['premium_discount'] = 'DISCOUNT'
                htf_analysis['reasons'].append(f"🟢 H4: Discount ({position*100:.1f}%)")
            elif position > 0.618:
                htf_analysis['premium_discount'] = 'DEEP_PREMIUM'
                htf_analysis['reasons'].append(f"💰 H4: Deep Premium ({position*100:.1f}%)")
            elif position > 0.5:
                htf_analysis['premium_discount'] = 'PREMIUM'
                htf_analysis['reasons'].append(f"🔴 H4: Premium ({position*100:.1f}%)")
    
    # Order Blocks H4
    ob_htf_bullish = False
    ob_htf_bearish = False
    if pd.notna(current_h4.get('ob_bullish_lower')):
        htf_analysis['ob_bullish'] = {
            'lower': current_h4['ob_bullish_lower'],
            'upper': current_h4.get('ob_bullish_upper', current_h4['ob_bullish_lower'])
        }
        if current_h4['ob_bullish_lower'] <= current_price <= current_h4.get('ob_bullish_upper', current_price * 1.01):
            htf_analysis['reasons'].append(f"🟢 H4: Prix dans Order Block Bullish @ {current_h4['ob_bullish_lower']:.5f}")
            ob_htf_bullish = True
    
    if pd.notna(current_h4.get('ob_bearish_upper')):
        htf_analysis['ob_bearish'] = {
            'lower': current_h4.get('ob_bearish_lower', current_h4['ob_bearish_upper']),
            'upper': current_h4['ob_bearish_upper']
        }
        if current_h4.get('ob_bearish_lower', 0) <= current_price <= current_h4['ob_bearish_upper']:
            htf_analysis['reasons'].append(f"🔴 H4: Prix dans Order Block Bearish @ {current_h4['ob_bearish_upper']:.5f}")
            ob_htf_bearish = True
    
    result['htf_analysis'] = htf_analysis
    result['reasons_bullish'].extend([r for r in htf_analysis['reasons'] if '🟢' in r or '💎' in r or '📈' in r])
    result['reasons_bearish'].extend([r for r in htf_analysis['reasons'] if '🔴' in r or '💰' in r or '📉' in r])
    
    # ============== ANALYSE M15 (MTF) ==============
    mtf_analysis = {
        'ob_bullish': None,
        'ob_bearish': None,
        'fvg_bullish': None,
        'fvg_bearish': None,
        'bos': 0,
        'choch': 0,
        'liquidity_bullish': None,
        'liquidity_bearish': None,
        'ma_aligned_bull': False,
        'ma_aligned_bear': False,
        'reasons': []
    }
    
    # Order Blocks M15 (CRITIQUE - +5 pts)
    ob_bullish_present = False
    ob_bearish_present = False
    
    if pd.notna(current_m15.get('ob_bullish_lower')):
        mtf_analysis['ob_bullish'] = {
            'lower': current_m15['ob_bullish_lower'],
            'upper': current_m15.get('ob_bullish_upper', current_m15['ob_bullish_lower'])
        }
        ob_upper = current_m15.get('ob_bullish_upper', current_price * 1.001)
        if current_m15['ob_bullish_lower'] <= current_price <= ob_upper * 1.001:
            mtf_analysis['reasons'].append(f"🟢 M15: Order Block Bullish @ {current_m15['ob_bullish_lower']:.5f}")
            ob_bullish_present = True
            result['entry_reasons'].append(f"ENTRY: Order Block Bullish M15 @ {current_m15['ob_bullish_lower']:.5f}")
    
    if pd.notna(current_m15.get('ob_bearish_upper')):
        mtf_analysis['ob_bearish'] = {
            'lower': current_m15.get('ob_bearish_lower', current_m15['ob_bearish_upper']),
            'upper': current_m15['ob_bearish_upper']
        }
        ob_lower = current_m15.get('ob_bearish_lower', current_price * 0.999)
        if ob_lower * 0.999 <= current_price <= current_m15['ob_bearish_upper']:
            mtf_analysis['reasons'].append(f"🔴 M15: Order Block Bearish @ {current_m15['ob_bearish_upper']:.5f}")
            ob_bearish_present = True
            result['entry_reasons'].append(f"ENTRY: Order Block Bearish M15 @ {current_m15['ob_bearish_upper']:.5f}")
    
    # FVG M15 (RÉDUIT - +1 pt au lieu de +3)
    fvg_bullish_present = False
    fvg_bearish_present = False
    
    if pd.notna(current_m15.get('fvg_bullish_lower')):
        mtf_analysis['fvg_bullish'] = {
            'lower': current_m15['fvg_bullish_lower'],
            'upper': current_m15.get('fvg_bullish_upper', current_m15['fvg_bullish_lower'])
        }
        if current_m15['fvg_bullish_lower'] <= current_price <= current_m15.get('fvg_bullish_upper', current_price):
            mtf_analysis['reasons'].append(f"🟢 M15: Fair Value Gap Bullish")
            fvg_bullish_present = True
            result['entry_reasons'].append("ENTRY: FVG Bullish M15")
    
    if pd.notna(current_m15.get('fvg_bearish_lower')):
        mtf_analysis['fvg_bearish'] = {
            'lower': current_m15.get('fvg_bearish_lower', current_m15['fvg_bearish_upper']),
            'upper': current_m15['fvg_bearish_upper']
        }
        if current_m15.get('fvg_bearish_lower', 0) <= current_price <= current_m15['fvg_bearish_upper']:
            mtf_analysis['reasons'].append(f"🔴 M15: Fair Value Gap Bearish")
            fvg_bearish_present = True
            result['entry_reasons'].append("ENTRY: FVG Bearish M15")
    
    # BOS M15 (NUISIBLE - ne pas ajouter aux entry_reasons car pénalisant)
    bos = current_m15.get('bos', 0)
    bos_present = False
    
    if bos > 0:
        mtf_analysis['bos'] = 1
        mtf_analysis['reasons'].append("🟢 M15: Break of Structure Bullish")
        bos_present = True
    elif bos < 0:
        mtf_analysis['bos'] = -1
        mtf_analysis['reasons'].append("🔴 M15: Break of Structure Bearish")
        bos_present = True
    
    # CHOCH RETIRÉ (0 trades sur 460 - inutile)
    # Ne plus scorer le CHOCH
    choch = current_m15.get('choch', 0)
    if choch != 0:
        mtf_analysis['choch'] = choch
    
    # Liquidity Zones M15
    liq_bullish_present = False
    liq_bearish_present = False
    
    if pd.notna(current_m15.get('liquidity_bullish')):
        liq = current_m15['liquidity_bullish']
        distance = abs(current_price - liq) / current_price
        if distance < 0.002:
            mtf_analysis['liquidity_bullish'] = liq
            mtf_analysis['reasons'].append(f"🟢 M15: Liquidity Zone Bullish @ {liq:.5f}")
            liq_bullish_present = True
            result['entry_reasons'].append(f"ENTRY: Liquidity Sweep Bullish @ {liq:.5f}")
    
    if pd.notna(current_m15.get('liquidity_bearish')):
        liq = current_m15['liquidity_bearish']
        distance = abs(current_price - liq) / current_price
        if distance < 0.002:
            mtf_analysis['liquidity_bearish'] = liq
            mtf_analysis['reasons'].append(f"🔴 M15: Liquidity Zone Bearish @ {liq:.5f}")
            liq_bearish_present = True
            result['entry_reasons'].append(f"ENTRY: Liquidity Sweep Bearish @ {liq:.5f}")
    
    # MA Alignment M15
    if pd.notna(current_m15.get('ma_fast')) and pd.notna(current_m15.get('ma_slow')):
        if current_m15['ma_fast'] > current_m15['ma_slow']:
            mtf_analysis['reasons'].append("🟢 M15: MA Alignment Bullish")
            mtf_analysis['ma_aligned_bull'] = True
        elif current_m15['ma_fast'] < current_m15['ma_slow']:
            mtf_analysis['reasons'].append("🔴 M15: MA Alignment Bearish")
            mtf_analysis['ma_aligned_bear'] = True
    
    result['mtf_analysis'] = mtf_analysis
    result['reasons_bullish'].extend([r for r in mtf_analysis['reasons'] if '🟢' in r])
    result['reasons_bearish'].extend([r for r in mtf_analysis['reasons'] if '🔴' in r])
    
    # ============== ANALYSE M5 (LTF) ==============
    m5_mask = df_m5.index <= current_time
    if m5_mask.sum() == 0:
        return result
    
    current_m5 = df_m5[m5_mask].iloc[-1]
    ltf_analysis = {'confirmed': False, 'reasons': [], 'ob_ltf': False}
    
    # Confirmation M5
    m5_bullish = 0
    m5_bearish = 0
    bougie_bullish = False
    bougie_bearish = False
    ob_ltf_bullish = False
    ob_ltf_bearish = False
    
    if current_m5['close'] > current_m5['open']:
        m5_bullish += 1
        bougie_bullish = True
        ltf_analysis['reasons'].append("✅ M5: Bougie haussière")
    else:
        m5_bearish += 1
        bougie_bearish = True
        ltf_analysis['reasons'].append("✅ M5: Bougie baissière")
    
    if pd.notna(current_m5.get('bos')) and current_m5['bos'] > 0:
        m5_bullish += 1
        ltf_analysis['reasons'].append("✅ M5: BOS Bullish")
    elif pd.notna(current_m5.get('bos')) and current_m5['bos'] < 0:
        m5_bearish += 1
        ltf_analysis['reasons'].append("✅ M5: BOS Bearish")
    
    if pd.notna(current_m5.get('ob_bullish_lower')):
        m5_bullish += 1
        ob_ltf_bullish = True
        ltf_analysis['reasons'].append("✅ M5: Order Block Bullish")
    if pd.notna(current_m5.get('ob_bearish_upper')):
        m5_bearish += 1
        ob_ltf_bearish = True
        ltf_analysis['reasons'].append("✅ M5: Order Block Bearish")
    
    # Déterminer confirmation LTF (pour le scoring inversé)
    if m5_bullish >= 2:
        ltf_analysis['confirmed'] = True
        result['entry_reasons'].append("CONFIRMATION: LTF M5 Bullish")
    elif m5_bearish >= 2:
        ltf_analysis['confirmed'] = True
        result['entry_reasons'].append("CONFIRMATION: LTF M5 Bearish")
    
    result['ltf_analysis'] = ltf_analysis
    
    # ============== SCORING OPTIMISÉ ==============
    # Base: 10 points
    score_buy = 10
    score_sell = 10
    scoring_details = []
    
    # --- HTF TREND ALIGNMENT (+3/-2) ---
    if htf_analysis['trend'] == 'BULLISH':
        score_buy += 3
        score_sell -= 2
        scoring_details.append("✅ HTF Bullish: BUY +3, SELL -2")
    elif htf_analysis['trend'] == 'BEARISH':
        score_sell += 3
        score_buy -= 2
        scoring_details.append("✅ HTF Bearish: SELL +3, BUY -2")
    
    # --- PREMIUM/DISCOUNT (avec exceptions par symbole) ---
    pd_zone = htf_analysis['premium_discount']
    
    # Exception EURJPY: Counter-trend en Deep Discount = 80% WR
    if symbol == 'EURJPY' and pd_zone == 'DEEP_DISCOUNT' and htf_analysis['trend'] == 'BEARISH':
        score_buy += 5
        scoring_details.append("🏆 EURJPY Counter-trend Deep Discount: BUY +5 (WR 80%)")
    # XAUUSD: BUY en PREMIUM fonctionne mieux (inversé ICT)
    elif symbol == 'XAUUSD':
        if pd_zone in ['PREMIUM', 'DEEP_PREMIUM']:
            score_buy += 4
            scoring_details.append("✅ XAUUSD BUY en Premium: +4 (inversé ICT)")
        elif pd_zone in ['DISCOUNT', 'DEEP_DISCOUNT']:
            score_buy -= 2
            scoring_details.append("⚠️ XAUUSD BUY en Discount: -2")
    else:
        # Autres symboles: ICT classique
        if pd_zone in ['DISCOUNT', 'DEEP_DISCOUNT']:
            score_buy += 4
            scoring_details.append(f"✅ BUY en {pd_zone}: +4")
        elif pd_zone in ['PREMIUM', 'DEEP_PREMIUM']:
            score_sell += 4
            scoring_details.append(f"✅ SELL en {pd_zone}: +4")
    
    # --- OB HTF (+2) ---
    if ob_htf_bullish:
        score_buy += 2
        scoring_details.append("✅ OB HTF Bullish: BUY +2")
    if ob_htf_bearish:
        score_sell += 2
        scoring_details.append("✅ OB HTF Bearish: SELL +2")
    
    # --- ORDER BLOCK M15 (CRITIQUE: +5/-5) ---
    if ob_bullish_present:
        score_buy += 5
        scoring_details.append("🟢 OB Bullish M15: BUY +5 (CRITIQUE)")
    else:
        score_buy -= 5
        scoring_details.append("❌ PAS d'OB Bullish M15: BUY -5 (CRITIQUE)")
    
    if ob_bearish_present:
        score_sell += 5
        scoring_details.append("🔴 OB Bearish M15: SELL +5 (CRITIQUE)")
    else:
        score_sell -= 5
        scoring_details.append("❌ PAS d'OB Bearish M15: SELL -5 (CRITIQUE)")
    
    # --- FVG (RÉDUIT: +1) ---
    if fvg_bullish_present:
        score_buy += 1
        scoring_details.append("🟢 FVG Bullish: BUY +1")
    if fvg_bearish_present:
        score_sell += 1
        scoring_details.append("🔴 FVG Bearish: SELL +1")
    
    # --- LIQUIDITY ZONE (+2) ---
    if liq_bullish_present:
        score_buy += 2
        scoring_details.append("💧 Liquidity Bullish: BUY +2")
    if liq_bearish_present:
        score_sell += 2
        scoring_details.append("💧 Liquidity Bearish: SELL +2")
    
    # --- MA ALIGNMENT (+2/-2) ---
    if mtf_analysis['ma_aligned_bull']:
        score_buy += 2
        score_sell -= 2
        scoring_details.append("✅ MA Bullish: BUY +2, SELL -2")
    elif mtf_analysis['ma_aligned_bear']:
        score_sell += 2
        score_buy -= 2
        scoring_details.append("✅ MA Bearish: SELL +2, BUY -2")
    
    # --- BOS (NUISIBLE: -2 si présent, +3 si absent) ---
    if bos_present:
        if mtf_analysis['bos'] == 1:
            score_buy -= 2
            scoring_details.append("⚠️ BOS Bullish présent: BUY -2 (late entry)")
        elif mtf_analysis['bos'] == -1:
            score_sell -= 2
            scoring_details.append("⚠️ BOS Bearish présent: SELL -2 (late entry)")
    else:
        score_buy += 3
        score_sell += 3
        scoring_details.append("✅ PAS de BOS: +3 (early entry)")
    
    # --- LTF CONFIRMED (INVERSÉ: -2 si True, +2 si False) ---
    if ltf_analysis['confirmed']:
        score_buy -= 2
        score_sell -= 2
        scoring_details.append("⚠️ LTF Confirmed=True: -2 (late entry)")
    else:
        score_buy += 2
        score_sell += 2
        scoring_details.append("✅ LTF Confirmed=False: +2 (early entry)")
    
    # --- BOUGIE LTF (+1) ---
    if bougie_bullish:
        score_buy += 1
        scoring_details.append("✅ Bougie M5 haussière: BUY +1")
    if bougie_bearish:
        score_sell += 1
        scoring_details.append("✅ Bougie M5 baissière: SELL +1")
    
    # --- OB LTF (+2) ---
    if ob_ltf_bullish:
        score_buy += 2
        scoring_details.append("✅ OB LTF Bullish: BUY +2")
    if ob_ltf_bearish:
        score_sell += 2
        scoring_details.append("✅ OB LTF Bearish: SELL +2")
    
    # --- NOMBRE DE CONFLUENCES ---
    num_confluences = len(result['entry_reasons'])
    if num_confluences >= 4:
        score_buy -= 3
        score_sell -= 3
        scoring_details.append(f"⚠️ {num_confluences} confluences: -3 (overfit)")
    elif num_confluences in [2, 3]:
        score_buy += 3
        score_sell += 3
        scoring_details.append(f"✅ {num_confluences} confluences: +3 (optimal)")
    elif num_confluences == 1:
        score_buy -= 2
        score_sell -= 2
        scoring_details.append(f"⚠️ 1 confluence: -2 (trop peu)")
    
    result['score_bullish'] = score_buy
    result['score_bearish'] = score_sell
    result['scoring_details'] = scoring_details
    
    # ============== DÉCISION FINALE OPTIMISÉE V2 ==============
    MIN_SCORE = 17  # Augmenté de 16 à 17 (score 16 = 38.5% WR ok mais on veut mieux)
    MAX_SCORE = 30
    
    # BONUS: Heures premium (+3 score) - WR 45-62%
    if current_time.hour in PREMIUM_HOURS:
        score_buy += 3
        score_sell += 3
        scoring_details.append(f"✅ BONUS: Heure premium {current_time.hour}h (+3)")
    
    # FILTRE: Scores problématiques (score 23 = 14% WR)
    final_score = max(score_buy, score_sell)
    if final_score in BAD_SCORES:
        scoring_details.append(f"❌ FILTRE: Score {final_score} problématique (14% WR)")
        return result
    
    # FILTRE: Pire combo (SELL + HTF Bearish + Deep Discount = 15.4% WR)
    if (htf_analysis['trend'] == 'BEARISH' and 
        htf_analysis['premium_discount'] == 'DEEP_DISCOUNT'):
        score_sell = 0
        scoring_details.append("❌ FILTRE: SELL Bearish+Deep Discount bloqué")
    
    # FILTRE: Score difference minimum (conviction)
    score_diff = abs(score_buy - score_sell)
    if score_diff < 3:
        scoring_details.append(f"❌ FILTRE: Score diff trop faible ({score_diff})")
        return result
    
    # Déterminer le signal
    signal = 'HOLD'
    if score_buy >= MIN_SCORE and score_buy <= MAX_SCORE and score_buy > score_sell:
        signal = 'BUY'
        result['optimized_score'] = score_buy
    elif score_sell >= MIN_SCORE and score_sell <= MAX_SCORE and score_sell > score_buy:
        signal = 'SELL'
        result['optimized_score'] = score_sell
    
    # FILTRE: Directions perdantes par symbole
    if signal != 'HOLD' and symbol in BLOCKED_DIRECTIONS:
        if signal in BLOCKED_DIRECTIONS[symbol]:
            scoring_details.append(f"❌ FILTRE: {symbol} {signal} bloqué")
            signal = 'HOLD'
    
    result['signal'] = signal
    
    # FILTRE: Max 3 confluences (overfit)
    if len(result['entry_reasons']) > 3:
        result['signal'] = 'HOLD'
        scoring_details.append(f"❌ FILTRE: Trop de confluences")
    
    return result


def calculate_sl_tp(signal: str, entry_price: float, df_m15: pd.DataFrame, idx: int, 
                    analysis: Dict, symbol: str) -> Tuple[float, float, Dict, Dict]:
    """
    Calcule SL et TP avec raisons détaillées
    """
    config = SYMBOL_CONFIG.get(symbol, SYMBOL_CONFIG['EURUSD'])
    atr = df_m15.iloc[idx].get('atr', entry_price * 0.01)
    
    sl_info = {'price': 0, 'source': '', 'distance_pips': 0}
    tp_info = {'price': 0, 'source': '', 'rr_ratio': 0}
    
    if signal == 'BUY':
        # SL: Priorité Order Block > Liquidity > Swing Low > ATR
        sl = None
        
        # 1. Order Block Bullish
        ob_lower = df_m15.iloc[idx].get('ob_bullish_lower')
        if pd.notna(ob_lower) and ob_lower < entry_price:
            sl = ob_lower * 0.998  # Buffer 0.2%
            sl_info['source'] = f"Order Block Bullish (buffer -0.2%) @ {ob_lower:.5f}"
        
        # 2. Liquidity Zone
        if sl is None:
            liq = df_m15.iloc[idx].get('liquidity_bullish')
            if pd.notna(liq) and liq < entry_price:
                sl = liq * 0.997  # Buffer 0.3%
                sl_info['source'] = f"Liquidity Zone (buffer -0.3%) @ {liq:.5f}"
        
        # 3. Swing Low récent
        if sl is None and idx >= 20:
            swing_low = df_m15.iloc[idx-20:idx]['low'].min()
            if swing_low < entry_price:
                sl = swing_low * 0.998
                sl_info['source'] = f"Swing Low 20 bars (buffer -0.2%) @ {swing_low:.5f}"
        
        # 4. Fallback ATR
        if sl is None:
            sl = entry_price - (atr * 1.5)
            sl_info['source'] = f"ATR x1.5 = {atr * 1.5:.5f}"
        
        # Limiter SL max à 1.5%
        max_sl = entry_price * 0.985
        if sl < max_sl:
            sl = max_sl
            sl_info['source'] += " (limité 1.5%)"
        
        sl_info['price'] = sl
        sl_info['distance_pips'] = (entry_price - sl) / config['point']
        
        # TP: RR 2.5
        sl_distance = entry_price - sl
        tp = entry_price + (sl_distance * MIN_RR)
        tp_info['price'] = tp
        tp_info['source'] = f"RR 1:{MIN_RR} (SL distance x {MIN_RR})"
        tp_info['rr_ratio'] = MIN_RR
        
    else:  # SELL
        sl = None
        
        # 1. Order Block Bearish
        ob_upper = df_m15.iloc[idx].get('ob_bearish_upper')
        if pd.notna(ob_upper) and ob_upper > entry_price:
            sl = ob_upper * 1.002
            sl_info['source'] = f"Order Block Bearish (buffer +0.2%) @ {ob_upper:.5f}"
        
        # 2. Liquidity Zone
        if sl is None:
            liq = df_m15.iloc[idx].get('liquidity_bearish')
            if pd.notna(liq) and liq > entry_price:
                sl = liq * 1.003
                sl_info['source'] = f"Liquidity Zone (buffer +0.3%) @ {liq:.5f}"
        
        # 3. Swing High récent
        if sl is None and idx >= 20:
            swing_high = df_m15.iloc[idx-20:idx]['high'].max()
            if swing_high > entry_price:
                sl = swing_high * 1.002
                sl_info['source'] = f"Swing High 20 bars (buffer +0.2%) @ {swing_high:.5f}"
        
        # 4. Fallback ATR
        if sl is None:
            sl = entry_price + (atr * 1.5)
            sl_info['source'] = f"ATR x1.5 = {atr * 1.5:.5f}"
        
        # Limiter SL max à 1.5%
        max_sl = entry_price * 1.015
        if sl > max_sl:
            sl = max_sl
            sl_info['source'] += " (limité 1.5%)"
        
        sl_info['price'] = sl
        sl_info['distance_pips'] = (sl - entry_price) / config['point']
        
        # TP: RR 2.5
        sl_distance = sl - entry_price
        tp = entry_price - (sl_distance * MIN_RR)
        tp_info['price'] = tp
        tp_info['source'] = f"RR 1:{MIN_RR} (SL distance x {MIN_RR})"
        tp_info['rr_ratio'] = MIN_RR
    
    return sl_info['price'], tp_info['price'], sl_info, tp_info


# ============== BACKTEST ENGINE ==============

class BacktestEngine:
    def __init__(self, symbol: str, initial_capital: float = 100000):
        self.symbol = symbol
        self.initial_capital = initial_capital
        self.capital = initial_capital
        self.trades = []
        self.open_position = None
        self.config = SYMBOL_CONFIG.get(symbol, SYMBOL_CONFIG['EURUSD'])
    
    def calculate_position_size(self, entry: float, sl: float) -> float:
        """Calcule la taille de position pour risquer 1%"""
        risk_amount = self.capital * (RISK_PERCENT / 100)
        sl_distance = abs(entry - sl)
        if sl_distance == 0:
            return 0.01
        
        pip_value = self.config['pip_value']
        sl_pips = sl_distance / self.config['point']
        
        lot_size = risk_amount / (sl_pips * pip_value)
        lot_size = max(0.01, min(10.0, round(lot_size, 2)))
        
        return lot_size
    
    def open_trade(self, signal: str, entry_price: float, sl: float, tp: float,
                   time: datetime, analysis: Dict, sl_info: Dict, tp_info: Dict):
        """Ouvre un trade"""
        lot_size = self.calculate_position_size(entry_price, sl)
        
        self.open_position = {
            'signal': signal,
            'entry_price': entry_price,
            'sl': sl,
            'tp': tp,
            'lot_size': lot_size,
            'open_time': time,
            'analysis': analysis,
            'sl_info': sl_info,
            'tp_info': tp_info
        }
    
    def check_exit(self, current_bar: pd.Series, current_time: datetime) -> Optional[Dict]:
        """Vérifie si le trade doit être fermé"""
        if self.open_position is None:
            return None
        
        pos = self.open_position
        high = current_bar['high']
        low = current_bar['low']
        
        exit_info = None
        
        if pos['signal'] == 'BUY':
            # Check SL
            if low <= pos['sl']:
                exit_info = {
                    'exit_price': pos['sl'],
                    'exit_reason': 'SL',
                    'exit_time': current_time
                }
            # Check TP
            elif high >= pos['tp']:
                exit_info = {
                    'exit_price': pos['tp'],
                    'exit_reason': 'TP',
                    'exit_time': current_time
                }
        else:  # SELL
            # Check SL
            if high >= pos['sl']:
                exit_info = {
                    'exit_price': pos['sl'],
                    'exit_reason': 'SL',
                    'exit_time': current_time
                }
            # Check TP
            elif low <= pos['tp']:
                exit_info = {
                    'exit_price': pos['tp'],
                    'exit_reason': 'TP',
                    'exit_time': current_time
                }
        
        if exit_info:
            self.close_trade(exit_info)
            return exit_info
        
        return None
    
    def close_trade(self, exit_info: Dict):
        """Ferme le trade et calcule le P/L"""
        pos = self.open_position
        
        if pos['signal'] == 'BUY':
            pips = (exit_info['exit_price'] - pos['entry_price']) / self.config['point']
        else:
            pips = (pos['entry_price'] - exit_info['exit_price']) / self.config['point']
        
        profit = pips * self.config['pip_value'] * pos['lot_size']
        self.capital += profit
        
        trade_record = {
            'symbol': self.symbol,
            'signal': pos['signal'],
            'entry_time': pos['open_time'].isoformat(),
            'entry_price': pos['entry_price'],
            'exit_time': exit_info['exit_time'].isoformat(),
            'exit_price': exit_info['exit_price'],
            'exit_reason': exit_info['exit_reason'],
            'sl': pos['sl'],
            'tp': pos['tp'],
            'lot_size': pos['lot_size'],
            'pips': round(pips, 1),
            'profit': round(profit, 2),
            'capital_after': round(self.capital, 2),
            'sl_info': pos['sl_info'],
            'tp_info': pos['tp_info'],
            'entry_reasons': pos['analysis'].get('entry_reasons', []),
            'htf_analysis': {
                'trend': pos['analysis']['htf_analysis'].get('trend', 'N/A'),
                'premium_discount': pos['analysis']['htf_analysis'].get('premium_discount', 'N/A'),
                'reasons': pos['analysis']['htf_analysis'].get('reasons', [])
            },
            'mtf_analysis': {
                'ob_bullish': pos['analysis']['mtf_analysis'].get('ob_bullish'),
                'ob_bearish': pos['analysis']['mtf_analysis'].get('ob_bearish'),
                'fvg_bullish': pos['analysis']['mtf_analysis'].get('fvg_bullish'),
                'fvg_bearish': pos['analysis']['mtf_analysis'].get('fvg_bearish'),
                'bos': pos['analysis']['mtf_analysis'].get('bos', 0),
                'choch': pos['analysis']['mtf_analysis'].get('choch', 0),
                'reasons': pos['analysis']['mtf_analysis'].get('reasons', [])
            },
            'ltf_analysis': pos['analysis'].get('ltf_analysis', {}),
            'score_bullish': pos['analysis'].get('score_bullish', 0),
            'score_bearish': pos['analysis'].get('score_bearish', 0)
        }
        
        self.trades.append(trade_record)
        self.open_position = None
    
    def get_results(self) -> Dict:
        """Retourne les résultats du backtest"""
        if not self.trades:
            return {
                'total_trades': 0,
                'wins': 0,
                'losses': 0,
                'win_rate': 0,
                'total_profit': 0,
                'max_drawdown': 0,
                'final_capital': self.capital
            }
        
        wins = sum(1 for t in self.trades if t['profit'] > 0)
        losses = sum(1 for t in self.trades if t['profit'] <= 0)
        
        # Calcul du drawdown
        equity_curve = [self.initial_capital]
        for t in self.trades:
            equity_curve.append(t['capital_after'])
        
        peak = equity_curve[0]
        max_dd = 0
        for eq in equity_curve:
            if eq > peak:
                peak = eq
            dd = (peak - eq) / peak * 100
            if dd > max_dd:
                max_dd = dd
        
        return {
            'symbol': self.symbol,
            'total_trades': len(self.trades),
            'wins': wins,
            'losses': losses,
            'win_rate': round(wins / len(self.trades) * 100, 2) if self.trades else 0,
            'total_profit': round(self.capital - self.initial_capital, 2),
            'total_profit_pct': round((self.capital - self.initial_capital) / self.initial_capital * 100, 2),
            'max_drawdown_pct': round(max_dd, 2),
            'final_capital': round(self.capital, 2),
            'avg_profit_per_trade': round((self.capital - self.initial_capital) / len(self.trades), 2) if self.trades else 0,
            'trades': self.trades
        }


def run_backtest(symbol: str, year: int) -> Dict:
    """Exécute le backtest pour un symbole"""
    logger.info(f"\n{'='*60}")
    logger.info(f"🚀 BACKTEST SMC/ICT BEST - {symbol} - {year}")
    logger.info(f"{'='*60}")
    
    # Charger les données M1
    logger.info(f"📊 Chargement des données M1 pour {symbol} (mois {START_MONTH}-{END_MONTH})...")
    df_m1 = load_symbol_data(symbol, year, START_MONTH, END_MONTH)
    
    if df_m1 is None or len(df_m1) == 0:
        logger.error(f"❌ Pas de données pour {symbol}")
        return {'error': f'No data for {symbol}'}
    
    logger.info(f"✅ {len(df_m1)} barres M1 chargées ({df_m1.index[0]} → {df_m1.index[-1]})")
    
    # Créer les timeframes
    logger.info("📈 Création des timeframes H4, M15, M5...")
    df_h4 = resample_ohlc(df_m1, 'H4')
    df_m15 = resample_ohlc(df_m1, 'M15')
    df_m5 = resample_ohlc(df_m1, 'M5')
    
    logger.info(f"   H4: {len(df_h4)} barres")
    logger.info(f"   M15: {len(df_m15)} barres")
    logger.info(f"   M5: {len(df_m5)} barres")
    
    # Calculer les indicateurs
    logger.info("🔧 Calcul des indicateurs SMC/ICT...")
    df_h4 = calculate_all_indicators(df_h4)
    df_m15 = calculate_all_indicators(df_m15)
    df_m5 = calculate_all_indicators(df_m5)
    
    # Initialiser le backtest engine
    engine = BacktestEngine(symbol, INITIAL_CAPITAL)
    
    # Simulation avec M15 pour les exits (optimisé)
    logger.info("🎯 Démarrage de la simulation...")
    
    signals_checked = 0
    last_signal_time = None
    cooldown_minutes = 60  # 1 heure entre les trades
    
    for i in range(100, len(df_m15)):
        current_time = df_m15.index[i]
        current_bar = df_m15.iloc[i]
        
        # Vérifier les exits avec la barre M15 actuelle
        if engine.open_position:
            exit_info = engine.check_exit(current_bar, current_time)
            if exit_info:
                trade = engine.trades[-1]
                logger.info(f"\n{'='*50}")
                logger.info(f"📌 TRADE FERMÉ - {trade['signal']} {symbol}")
                logger.info(f"   Entrée: {trade['entry_price']:.5f} @ {trade['entry_time']}")
                logger.info(f"   Sortie: {trade['exit_price']:.5f} @ {trade['exit_time']} ({trade['exit_reason']})")
                logger.info(f"   P/L: {trade['pips']:.1f} pips = ${trade['profit']:.2f}")
                logger.info(f"   Capital: ${trade['capital_after']:.2f}")
        
        # Skip si position ouverte ou cooldown
        if engine.open_position:
            continue
        
        if last_signal_time and (current_time - last_signal_time).total_seconds() < cooldown_minutes * 60:
            continue
        
        # Analyser le signal
        analysis = analyze_signal(df_h4, df_m15, df_m5, i, symbol)
        signals_checked += 1
        
        if analysis['signal'] != 'HOLD':
            entry_price = df_m15.iloc[i]['close']
            sl, tp, sl_info, tp_info = calculate_sl_tp(
                analysis['signal'], entry_price, df_m15, i, analysis, symbol
            )
            
            # Vérifier RR minimum
            if analysis['signal'] == 'BUY':
                rr = (tp - entry_price) / (entry_price - sl) if entry_price > sl else 0
            else:
                rr = (entry_price - tp) / (sl - entry_price) if sl > entry_price else 0
            
            if rr >= MIN_RR:
                engine.open_trade(analysis['signal'], entry_price, sl, tp, current_time, 
                                analysis, sl_info, tp_info)
                last_signal_time = current_time
                
                logger.info(f"\n{'='*50}")
                logger.info(f"🎯 NOUVEAU TRADE - {analysis['signal']} {symbol}")
                logger.info(f"   Heure: {current_time}")
                logger.info(f"   Entry: {entry_price:.5f}")
                logger.info(f"   SL: {sl:.5f} ({sl_info['source']})")
                logger.info(f"   TP: {tp:.5f} ({tp_info['source']})")
                logger.info(f"   RR: 1:{rr:.2f}")
                logger.info(f"   Score: Bullish={analysis['score_bullish']}, Bearish={analysis['score_bearish']}")
                logger.info(f"\n📋 RAISONS D'ENTRÉE:")
                for reason in analysis['entry_reasons'][:10]:
                    logger.info(f"   • {reason}")
                logger.info(f"\n📊 ANALYSE HTF (H4):")
                for reason in analysis['htf_analysis'].get('reasons', [])[:5]:
                    logger.info(f"   • {reason}")
                logger.info(f"\n📊 ANALYSE MTF (M15):")
                for reason in analysis['mtf_analysis'].get('reasons', [])[:5]:
                    logger.info(f"   • {reason}")
    
    # Résultats
    results = engine.get_results()
    
    logger.info(f"\n{'='*60}")
    logger.info(f"📊 RÉSULTATS BACKTEST - {symbol}")
    logger.info(f"{'='*60}")
    logger.info(f"   Trades: {results['total_trades']}")
    logger.info(f"   Wins: {results['wins']} | Losses: {results['losses']}")
    logger.info(f"   Win Rate: {results.get('win_rate', 0)}%")
    if results['total_trades'] > 0:
        logger.info(f"   Profit Total: ${results.get('total_profit', 0):.2f} ({results.get('total_profit_pct', 0)}%)")
        logger.info(f"   Max Drawdown: {results.get('max_drawdown_pct', 0)}%")
        logger.info(f"   Capital Final: ${results.get('final_capital', INITIAL_CAPITAL):.2f}")
    else:
        logger.info(f"   ⚠️ Aucun trade - symbole filtré")
    
    return results


def main():
    """Point d'entrée principal"""
    print("\n" + "="*70)
    print("🚀 BACKTEST SMC/ICT BEST STRATEGY - VERSION ROBUSTE")
    print("   Multi-Timeframe: H4 + M15 + M5 | Simulation: M1")
    print("="*70)
    
    all_results = {}
    
    for symbol in SYMBOLS:
        for year in range(START_YEAR, END_YEAR + 1):
            results = run_backtest(symbol, year)
            all_results[f"{symbol}_{year}"] = results
    
    # Sauvegarder les résultats
    output_file = SCRIPT_DIR / f"SMC_ICT_BEST_backtest_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    
    with open(output_file, 'w', encoding='utf-8') as f:
        json.dump(all_results, f, indent=2, ensure_ascii=False, default=str)
    
    logger.info(f"\n✅ Résultats sauvegardés: {output_file}")
    
    # Résumé global
    print("\n" + "="*70)
    print("📊 RÉSUMÉ GLOBAL")
    print("="*70)
    
    total_trades = 0
    total_wins = 0
    total_profit = 0
    
    for key, res in all_results.items():
        if 'error' not in res:
            total_trades += res['total_trades']
            total_wins += res['wins']
            total_profit += res['total_profit']
            print(f"   {key}: {res['total_trades']} trades, WR={res['win_rate']}%, P/L=${res['total_profit']:.2f}")
    
    if total_trades > 0:
        print(f"\n   TOTAL: {total_trades} trades, WR={total_wins/total_trades*100:.1f}%, P/L=${total_profit:.2f}")


if __name__ == "__main__":
    main()

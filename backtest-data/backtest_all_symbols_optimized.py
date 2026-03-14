#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Backtest SMC/ICT - TOUS LES SYMBOLES avec Configuration Adaptée par Symbole
8 Symboles: EURUSD, EURJPY, GBPUSD, GBPJPY, XAUUSD, USDJPY, US100, US500
"""

import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Tuple, Optional
import json
import logging
import zipfile
import sys

if sys.stdout:
    sys.stdout.reconfigure(encoding='utf-8')

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

SCRIPT_DIR = Path(__file__).parent
INITIAL_CAPITAL = 100000
RISK_PER_TRADE = 0.01
MIN_RR = 2.5

# ============================================================================
# CONFIGURATION PERSONNALISÉE PAR SYMBOLE (Optimisée)
# ============================================================================
# ============================================================================
# CONFIGURATION OPTIMISÉE PAR SYMBOLE (Basée sur analyse des trades)
# ============================================================================
SYMBOL_CONFIG = {
    'XAUUSD': {
        'folder': 'XAUUSD',
        'histdata_name': 'XAUUSD',
        'pip_value': 1.0,
        'pip_size': 0.01,
        'spread': 0.30,
        'name': 'Gold',
        # OPTIMISÉ: BUY only (+$79k), SELL perd (-$23k)
        'blocked_directions': ['SELL'],
        # Heures TOP: 5, 1, 13, 2, 4 | BAD: 11, 23, 22, 10, 0, 15, 17, 18
        'toxic_hours': [0, 10, 11, 15, 17, 18, 22, 23],
        'premium_hours': [1, 2, 4, 5, 13],
        'min_score': 15,
        # Zone: DISCOUNT/DEEP_DISCOUNT = TOP
        'blocked_zones': ['DEEP_PREMIUM'],
        'enabled': True
    },
    'EURJPY': {
        'folder': 'EURJPY',
        'histdata_name': 'EURJPY',
        'pip_value': 6.5,
        'pip_size': 0.01,
        'spread': 1.5,
        'name': 'EUR/JPY',
        # OPTIMISÉ: BUY only (+$45k), SELL perd (-$11k)
        'blocked_directions': ['SELL'],
        # Heures TOP: 1, 5, 13, 4, 17, 23 | BAD: 2, 11, 10, 22, 0, 15, 14
        'toxic_hours': [0, 2, 10, 11, 14, 15, 22],
        'premium_hours': [1, 4, 5, 13, 17, 23],
        'min_score': 15,
        'blocked_zones': ['DEEP_PREMIUM'],
        'enabled': True
    },
    'GBPJPY': {
        'folder': 'GBPJPY',
        'histdata_name': 'GBPJPY',
        'pip_value': 6.5,
        'pip_size': 0.01,
        'spread': 2.0,
        'name': 'GBP/JPY',
        # OPTIMISÉ: BUY (+$17k), SELL perd (-$4k)
        'blocked_directions': ['SELL'],
        # Heures TOP: 1, 5, 13, 2, 17 | BAD: 4, 11, 10, 22, 0, 23, 15, 14
        'toxic_hours': [0, 4, 10, 11, 14, 15, 22, 23],
        'premium_hours': [1, 2, 5, 13, 17],
        'min_score': 15,
        'blocked_zones': ['DEEP_PREMIUM'],
        'enabled': True
    },
    'US100': {
        'folder': 'US100',
        'histdata_name': 'NSXUSD',
        'pip_value': 0.20,
        'pip_size': 0.01,
        'spread': 1.5,
        'name': 'Nasdaq 100',
        # OPTIMISÉ: BUY only (-$3k vs SELL -$7k)
        'blocked_directions': ['SELL'],
        # Heures TOP: 15, 12, 19, 16 | BAD: 17, 22, 21, 13, 18, 20, 14, 11, 10
        'toxic_hours': [10, 11, 13, 14, 17, 18, 20, 21, 22],
        'premium_hours': [12, 15, 16, 19],
        'min_score': 15,
        # Zone: DEEP_DISCOUNT = TOP (+$5.9k)
        'blocked_zones': ['DEEP_PREMIUM', 'PREMIUM'],
        'enabled': True
    },
    'US500': {
        'folder': 'US500',
        'histdata_name': 'SPXUSD',
        'pip_value': 0.10,
        'pip_size': 0.01,
        'spread': 0.5,
        'name': 'S&P 500',
        # OPTIMISÉ: BUY only (+$10k), SELL perd (-$12k)
        'blocked_directions': ['SELL'],
        # Heures TOP: 14, 16, 15, 13 | BAD: 17, 21, 11, 18, 20, 12, 19, 10
        'toxic_hours': [10, 11, 12, 17, 18, 19, 20, 21],
        'premium_hours': [13, 14, 15, 16],
        'min_score': 15,
        'blocked_zones': ['DEEP_PREMIUM'],
        'enabled': True
    },
    'EURUSD': {
        'folder': 'EURUSD',
        'histdata_name': 'EURUSD',
        'pip_value': 10.0,
        'pip_size': 0.0001,
        'spread': 1.0,
        'name': 'EUR/USD',
        # OPTIMISÉ: SELL only (-$3.5k vs BUY -$17k)
        'blocked_directions': ['BUY'],
        # Heures TOP: 4, 1, 11, 10, 19 | BAD: 23, 18, 2, 14, 16, 3, 6, 0, 15, 13
        'toxic_hours': [0, 2, 3, 6, 13, 14, 15, 16, 18, 23],
        'premium_hours': [1, 4, 10, 11, 19],
        'min_score': 18,
        # Zone: DEEP_DISCOUNT = TOP (+$5.2k)
        'blocked_zones': ['DEEP_PREMIUM', 'PREMIUM', 'DISCOUNT'],
        'enabled': True
    },
    'GBPUSD': {
        'folder': 'GBPUSD',
        'histdata_name': 'GBPUSD',
        'pip_value': 10.0,
        'pip_size': 0.0001,
        'spread': 1.2,
        'name': 'GBP/USD',
        # OPTIMISÉ: SELL only (-$4k vs BUY -$24k)
        'blocked_directions': ['BUY'],
        # Heures TOP: 2, 0, 18, 1 | BAD: tout le reste
        'toxic_hours': [3, 4, 5, 10, 13, 14, 15, 16, 17, 20, 23],
        'premium_hours': [0, 1, 2, 18],
        'min_score': 18,
        # Toutes les zones sont BAD, on désactive
        'blocked_zones': ['DEEP_PREMIUM', 'PREMIUM', 'DISCOUNT', 'DEEP_DISCOUNT'],
        'enabled': False  # DÉSACTIVÉ - toutes configs perdantes
    },
    'USDJPY': {
        'folder': 'USDJPY',
        'histdata_name': 'USDJPY',
        'pip_value': 6.5,
        'pip_size': 0.01,
        'spread': 1.0,
        'name': 'USD/JPY',
        # OPTIMISÉ: BUY only (+$2.4k), SELL perd (-$23k)
        'blocked_directions': ['SELL'],
        # Heures TOP: 20, 11, 10, 4, 1 | BAD: 2, 5, 12, 17, 21, 14, 23, 16, 15, 13, 3
        'toxic_hours': [2, 3, 5, 12, 13, 14, 15, 16, 17, 21, 23],
        'premium_hours': [1, 4, 10, 11, 20],
        'min_score': 21,  # Score 21-23 = TOP (+$2.1k)
        'blocked_zones': [],  # Toutes les zones sont BAD
        'enabled': True
    }
}

BLOCKED_DAYS = [6]  # Dimanche
BAD_SCORES = [23]


def load_histdata_zip(filepath: Path, symbol: str) -> pd.DataFrame:
    """Charge un fichier ZIP HISTDATA"""
    with zipfile.ZipFile(filepath, 'r') as z:
        csv_name = [n for n in z.namelist() if n.endswith('.csv')][0]
        with z.open(csv_name) as f:
            # Détecter le format (indices US = ; | forex = ,)
            first_line = f.readline().decode('utf-8')
            f.seek(0)
            
            if ';' in first_line:
                # Format indices US: YYYYMMDD HHMMSS;open;high;low;close;volume
                df = pd.read_csv(f, header=None, sep=';',
                               names=['datetime_str', 'open', 'high', 'low', 'close', 'volume'])
                df['datetime'] = pd.to_datetime(df['datetime_str'], format='%Y%m%d %H%M%S')
            else:
                # Format forex: date,time,open,high,low,close,volume
                df = pd.read_csv(f, header=None, 
                               names=['date', 'time', 'open', 'high', 'low', 'close', 'volume'])
                df['datetime'] = pd.to_datetime(df['date'].astype(str) + ' ' + df['time'].astype(str), 
                                               format='%Y%m%d %H%M%S')
    
    df.set_index('datetime', inplace=True)
    df = df[['open', 'high', 'low', 'close', 'volume']]
    return df


def load_symbol_data(symbol: str, months: List[int] = None) -> pd.DataFrame:
    """Charge les données pour un symbole"""
    config = SYMBOL_CONFIG[symbol]
    folder = SCRIPT_DIR / config['folder']
    
    if months is None:
        months = [7, 8, 9, 10, 11, 12]  # Juillet à Décembre 2025
    
    logger.info(f"Chargement {symbol} ({config['name']})...")
    
    all_dfs = []
    for month in months:
        pattern = f"HISTDATA_COM_ASCII_{config['histdata_name']}_M12025{month:02d}.zip"
        filepath = folder / pattern
        
        if filepath.exists():
            try:
                df = load_histdata_zip(filepath, symbol)
                all_dfs.append(df)
                logger.info(f"  [OK] {pattern}: {len(df)} barres")
            except Exception as e:
                logger.warning(f"  [!] Erreur {pattern}: {e}")
    
    if not all_dfs:
        raise ValueError(f"Aucune donnee pour {symbol}")
    
    df = pd.concat(all_dfs).sort_index()
    df = df[~df.index.duplicated(keep='first')]
    logger.info(f"  Total: {len(df)} barres M1")
    
    return df


def resample_timeframe(df_m1: pd.DataFrame, timeframe: str) -> pd.DataFrame:
    tf_map = {'H4': '4h', 'M15': '15min', 'M5': '5min'}
    return df_m1.resample(tf_map[timeframe]).agg({
        'open': 'first', 'high': 'max', 'low': 'min', 'close': 'last', 'volume': 'sum'
    }).dropna()


def calculate_indicators(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df['ma_fast'] = df['close'].rolling(window=20).mean()
    df['ma_slow'] = df['close'].rolling(window=50).mean()
    
    high_low = df['high'] - df['low']
    high_close = abs(df['high'] - df['close'].shift())
    low_close = abs(df['low'] - df['close'].shift())
    tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
    df['atr'] = tr.rolling(window=14).mean()
    
    df['swing_high'] = df['high'].rolling(window=20).max()
    df['swing_low'] = df['low'].rolling(window=20).min()
    
    df['ob_bullish'] = np.nan
    df['ob_bearish'] = np.nan
    
    for i in range(3, len(df)):
        if (df['close'].iloc[i-2] < df['open'].iloc[i-2] and
            df['close'].iloc[i] > df['high'].iloc[i-2]):
            df.iloc[i, df.columns.get_loc('ob_bullish')] = df['low'].iloc[i-2]
        if (df['close'].iloc[i-2] > df['open'].iloc[i-2] and
            df['close'].iloc[i] < df['low'].iloc[i-2]):
            df.iloc[i, df.columns.get_loc('ob_bearish')] = df['high'].iloc[i-2]
    
    df['bos_bullish'] = False
    df['bos_bearish'] = False
    for i in range(5, len(df)):
        if df['close'].iloc[i] > df['high'].iloc[i-5:i].max():
            df.iloc[i, df.columns.get_loc('bos_bullish')] = True
        if df['close'].iloc[i] < df['low'].iloc[i-5:i].min():
            df.iloc[i, df.columns.get_loc('bos_bearish')] = True
    
    df['liq_high'] = df['high'].rolling(window=20).max()
    df['liq_low'] = df['low'].rolling(window=20).min()
    
    return df


def analyze_signal(df_h4: pd.DataFrame, df_m15: pd.DataFrame, df_m5: pd.DataFrame,
                   idx_m15: int, symbol: str) -> Dict:
    """Analyse avec configuration personnalisée par symbole"""
    
    config = SYMBOL_CONFIG[symbol]
    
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
    
    # Filtres personnalisés par symbole
    if current_time.hour in config['toxic_hours']:
        return result
    
    if current_time.weekday() in BLOCKED_DAYS:
        return result
    
    score_buy = 0
    score_sell = 0
    scoring_details = []
    
    # === HTF (H4) ===
    h4_mask = df_h4.index <= current_time
    if h4_mask.sum() < 20:
        return result
    
    h4_recent = df_h4[h4_mask].iloc[-20:]
    current_h4 = h4_recent.iloc[-1]
    
    htf_trend = 'BULLISH' if current_h4['ma_fast'] > current_h4['ma_slow'] else 'BEARISH'
    if htf_trend == 'BULLISH':
        score_buy += 3
    else:
        score_sell += 3
    result['htf_analysis']['trend'] = htf_trend
    
    # Premium/Discount
    h4_range = h4_recent['high'].max() - h4_recent['low'].min()
    if h4_range > 0:
        price_position = (current_price - h4_recent['low'].min()) / h4_range * 100
        if price_position < 30:
            score_buy += 3
            result['htf_analysis']['zone'] = 'DEEP_DISCOUNT'
        elif price_position < 50:
            score_buy += 2
            result['htf_analysis']['zone'] = 'DISCOUNT'
        elif price_position > 70:
            score_sell += 3
            result['htf_analysis']['zone'] = 'DEEP_PREMIUM'
        elif price_position > 50:
            score_sell += 2
            result['htf_analysis']['zone'] = 'PREMIUM'
        else:
            result['htf_analysis']['zone'] = 'EQUILIBRIUM'
        result['htf_analysis']['price_position'] = round(price_position, 1)
    
    # === MTF (M15) ===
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
    
    # BOS
    if m15_recent['bos_bullish'].iloc[-5:].any():
        score_buy += 3
        result['entry_reasons'].append("BOS Bullish")
    if m15_recent['bos_bearish'].iloc[-5:].any():
        score_sell += 3
        result['entry_reasons'].append("BOS Bearish")
    
    # MA Alignment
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
    
    # === LTF (M5) ===
    m5_mask = df_m5.index <= current_time
    if m5_mask.sum() > 10:
        m5_recent = df_m5[m5_mask].iloc[-10:]
        m5_current = m5_recent.iloc[-1]
        
        if m5_current['close'] > m5_current['open'] and m5_current['close'] > m5_recent['close'].iloc[-2]:
            score_buy += 2
            result['entry_reasons'].append("LTF M5 Bullish")
        elif m5_current['close'] < m5_current['open'] and m5_current['close'] < m5_recent['close'].iloc[-2]:
            score_sell += 2
            result['entry_reasons'].append("LTF M5 Bearish")
    
    # Bonus heures premium (personnalisé par symbole)
    if current_time.hour in config['premium_hours']:
        score_buy += 2
        score_sell += 2
    
    result['score_bullish'] = score_buy
    result['score_bearish'] = score_sell
    
    # Score diff minimum
    if abs(score_buy - score_sell) < 3:
        return result
    
    # Bad scores
    if max(score_buy, score_sell) in BAD_SCORES:
        return result
    
    # Signal avec MIN_SCORE personnalisé
    min_score = config['min_score']
    
    if score_buy >= min_score and score_buy > score_sell:
        signal = 'BUY'
    elif score_sell >= min_score and score_sell > score_buy:
        signal = 'SELL'
    else:
        return result
    
    # Filtre directions bloquées (personnalisé par symbole)
    if signal in config['blocked_directions']:
        return result
    
    # Filtre zones bloquées (personnalisé par symbole)
    zone = result['htf_analysis'].get('zone', 'EQUILIBRIUM')
    blocked_zones = config.get('blocked_zones', [])
    if zone in blocked_zones:
        return result
    
    result['signal'] = signal
    return result


def calculate_sl_tp(signal: str, entry_price: float, df_m15: pd.DataFrame, 
                    idx: int, symbol: str, analysis: Dict) -> Tuple[float, float]:
    """Calcule SL et TP"""
    atr = df_m15.iloc[idx].get('atr', entry_price * 0.005)
    m15_recent = df_m15.iloc[max(0, idx-20):idx+1]
    
    if signal == 'BUY':
        swing_low = m15_recent['swing_low'].iloc[-1]
        sl = min(entry_price - atr * 1.5, swing_low * 0.998)
        sl = max(sl, entry_price - atr * 3)  # Max SL
        tp = entry_price + (entry_price - sl) * MIN_RR
    else:
        swing_high = m15_recent['swing_high'].iloc[-1]
        sl = max(entry_price + atr * 1.5, swing_high * 1.002)
        sl = min(sl, entry_price + atr * 3)
        tp = entry_price - (sl - entry_price) * MIN_RR
    
    return sl, tp


def run_backtest_symbol(symbol: str) -> Dict:
    """Execute le backtest pour un symbole"""
    
    config = SYMBOL_CONFIG[symbol]
    
    if not config['enabled']:
        return {'symbol': symbol, 'enabled': False}
    
    logger.info(f"\n{'='*60}")
    logger.info(f"BACKTEST {symbol} ({config['name']})")
    logger.info(f"{'='*60}")
    logger.info(f"  Config: min_score={config['min_score']}, blocked={config['blocked_directions']}")
    logger.info(f"  Toxic hours: {config['toxic_hours']}")
    logger.info(f"  Premium hours: {config['premium_hours']}")
    
    try:
        df_m1 = load_symbol_data(symbol)
    except Exception as e:
        logger.error(f"Erreur chargement {symbol}: {e}")
        return {'symbol': symbol, 'error': str(e)}
    
    df_h4 = resample_timeframe(df_m1, 'H4')
    df_m15 = resample_timeframe(df_m1, 'M15')
    df_m5 = resample_timeframe(df_m1, 'M5')
    
    df_h4 = calculate_indicators(df_h4)
    df_m15 = calculate_indicators(df_m15)
    df_m5 = calculate_indicators(df_m5)
    
    logger.info(f"  H4: {len(df_h4)} | M15: {len(df_m15)} | M5: {len(df_m5)} barres")
    
    capital = INITIAL_CAPITAL
    max_capital = INITIAL_CAPITAL
    max_drawdown = 0
    trades = []
    position = None
    
    for idx in range(50, len(df_m15) - 1):
        current_time = df_m15.index[idx]
        
        # Gérer position ouverte
        if position:
            m1_mask = (df_m1.index > position['entry_time']) & (df_m1.index <= current_time)
            
            for _, bar in df_m1[m1_mask].iterrows():
                hit_sl = hit_tp = False
                
                if position['signal'] == 'BUY':
                    if bar['low'] <= position['sl']:
                        hit_sl, exit_price = True, position['sl']
                    elif bar['high'] >= position['tp']:
                        hit_tp, exit_price = True, position['tp']
                else:
                    if bar['high'] >= position['sl']:
                        hit_sl, exit_price = True, position['sl']
                    elif bar['low'] <= position['tp']:
                        hit_tp, exit_price = True, position['tp']
                
                if hit_sl or hit_tp:
                    if position['signal'] == 'BUY':
                        pnl_pips = (exit_price - position['entry_price']) / config['pip_size']
                    else:
                        pnl_pips = (position['entry_price'] - exit_price) / config['pip_size']
                    
                    pnl = pnl_pips * config['pip_value'] * position['size']
                    
                    position['exit_price'] = exit_price
                    position['exit_time'] = str(bar.name)
                    position['profit'] = round(pnl, 2)
                    position['result'] = 'TP' if hit_tp else 'SL'
                    
                    capital += pnl
                    max_capital = max(max_capital, capital)
                    dd = (max_capital - capital) / max_capital * 100
                    max_drawdown = max(max_drawdown, dd)
                    
                    trades.append(position)
                    position = None
                    break
        
        # Nouveau signal
        if not position:
            analysis = analyze_signal(df_h4, df_m15, df_m5, idx, symbol)
            
            if analysis['signal'] != 'HOLD':
                entry_price = df_m15.iloc[idx + 1]['open']
                sl, tp = calculate_sl_tp(analysis['signal'], entry_price, df_m15, idx, symbol, analysis)
                
                risk_amount = capital * RISK_PER_TRADE
                sl_distance = abs(entry_price - sl)
                size = risk_amount / (sl_distance / config['pip_size'] * config['pip_value'])
                size = min(size, 10)
                
                position = {
                    'symbol': symbol,
                    'signal': analysis['signal'],
                    'entry_time': str(df_m15.index[idx + 1]),
                    'entry_price': entry_price,
                    'sl': sl,
                    'tp': tp,
                    'size': round(size, 2),
                    'score_bullish': analysis['score_bullish'],
                    'score_bearish': analysis['score_bearish'],
                    'entry_reasons': analysis['entry_reasons'],
                    'htf_analysis': analysis['htf_analysis']
                }
    
    # Stats
    wins = len([t for t in trades if t['profit'] > 0])
    losses = len(trades) - wins
    total_profit = sum(t['profit'] for t in trades)
    win_rate = wins / len(trades) * 100 if trades else 0
    
    results = {
        'symbol': symbol,
        'name': config['name'],
        'period': f"{df_m1.index[0].strftime('%Y-%m-%d')} to {df_m1.index[-1].strftime('%Y-%m-%d')}",
        'total_trades': len(trades),
        'wins': wins,
        'losses': losses,
        'win_rate': round(win_rate, 2),
        'total_profit': round(total_profit, 2),
        'total_profit_pct': round(total_profit / INITIAL_CAPITAL * 100, 2),
        'final_capital': round(capital, 2),
        'max_drawdown': round(max_drawdown, 2),
        'config': {
            'min_score': config['min_score'],
            'blocked_directions': config['blocked_directions'],
            'toxic_hours': config['toxic_hours'],
            'premium_hours': config['premium_hours']
        },
        'trades': trades
    }
    
    status = "OK" if total_profit > 0 else "LOSS"
    logger.info(f"\n  RESULTATS {symbol}:")
    logger.info(f"    Trades: {len(trades)} | WR: {win_rate:.1f}%")
    logger.info(f"    Profit: ${total_profit:+,.2f} ({results['total_profit_pct']:+.1f}%) [{status}]")
    logger.info(f"    Max DD: {max_drawdown:.1f}%")
    
    return results


def main():
    print("\n" + "="*70)
    print("BACKTEST SMC/ICT - 8 SYMBOLES AVEC CONFIG ADAPTEE")
    print("Multi-Timeframe: H4 + M15 + M5 | Simulation: M1")
    print("="*70)
    
    all_results = {}
    
    # Ordre des symboles (du plus performant au moins)
    symbols_order = ['XAUUSD', 'GBPJPY', 'EURJPY', 'US100', 'US500', 'EURUSD', 'GBPUSD', 'USDJPY']
    
    for symbol in symbols_order:
        if symbol in SYMBOL_CONFIG:
            try:
                results = run_backtest_symbol(symbol)
                all_results[symbol] = results
            except Exception as e:
                logger.error(f"Erreur {symbol}: {e}")
                import traceback
                traceback.print_exc()
    
    # Sauvegarder
    output_file = SCRIPT_DIR / f"ALL_SYMBOLS_backtest_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    with open(output_file, 'w', encoding='utf-8') as f:
        json.dump(all_results, f, indent=2, ensure_ascii=False, default=str)
    
    logger.info(f"\n[OK] Resultats: {output_file}")
    
    # Résumé
    print("\n" + "="*70)
    print("RESUME GLOBAL - TOUS LES SYMBOLES")
    print("="*70)
    
    total_trades = 0
    total_wins = 0
    total_profit = 0
    
    for symbol in symbols_order:
        if symbol in all_results:
            res = all_results[symbol]
            if 'error' not in res and res.get('total_trades', 0) > 0:
                status = "OK" if res['total_profit'] > 0 else "!"
                print(f"   {symbol:8} ({res['name']:12}): {res['total_trades']:3} trades, WR={res['win_rate']:5.1f}%, P/L=${res['total_profit']:+10,.2f} {status}")
                total_trades += res['total_trades']
                total_wins += res['wins']
                total_profit += res['total_profit']
    
    overall_wr = total_wins / total_trades * 100 if total_trades > 0 else 0
    print(f"\n   {'TOTAL':8} {'':14}: {total_trades:3} trades, WR={overall_wr:5.1f}%, P/L=${total_profit:+10,.2f}")
    print(f"\n   Capital Initial: $100,000")
    print(f"   Capital Final:   ${100000 + total_profit:,.2f}")
    print(f"   Rendement:       {total_profit/1000:+.1f}%")


if __name__ == "__main__":
    main()

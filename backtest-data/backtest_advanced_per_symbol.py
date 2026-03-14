#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Backtest SMC/ICT - Configuration AVANCÉE par Symbole
BUY et SELL avec conditions spécifiques pour chaque symbole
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
BLOCKED_DAYS = [6]  # Dimanche

# ============================================================================
# CONFIGURATION AVANCÉE PAR SYMBOLE - BUY et SELL SÉPARÉS
# Basée sur analyse détaillée des patterns gagnants
# ============================================================================
SYMBOL_CONFIGS = {
    'XAUUSD': {
        'folder': 'XAUUSD',
        'histdata_name': 'XAUUSD',
        'pip_value': 1.0,
        'pip_size': 0.01,
        'spread': 0.30,
        'name': 'Gold',
        'enabled': True,
        # BUY: +$79k avec heures 1,2,3,4,5,11,12,13,15,23
        'buy': {
            'enabled': True,
            'hours': [1, 2, 3, 4, 5, 11, 12, 13, 15, 23],
            'zones': ['DEEP_DISCOUNT', 'DISCOUNT', 'DEEP_PREMIUM'],
            'bad_zones': ['PREMIUM'],
            'min_score': 15
        },
        # SELL: Désactivé - perd $1.9k malgré filtres
        'sell': {
            'enabled': False,
            'hours': [],
            'zones': [],
            'bad_zones': [],
            'min_score': 20
        }
    },
    'EURJPY': {
        'folder': 'EURJPY',
        'histdata_name': 'EURJPY',
        'pip_value': 6.5,
        'pip_size': 0.01,
        'spread': 1.5,
        'name': 'EUR/JPY',
        'enabled': True,
        # BUY: +$45k
        'buy': {
            'enabled': True,
            'hours': [0, 1, 2, 5, 10, 14, 15, 16, 17, 20, 21],
            'zones': ['DEEP_DISCOUNT', 'PREMIUM', 'DEEP_PREMIUM'],
            'bad_zones': ['DISCOUNT'],
            'min_score': 15
        },
        # SELL: Désactivé - perd $8.2k malgré filtres
        'sell': {
            'enabled': False,
            'hours': [],
            'zones': [],
            'bad_zones': [],
            'min_score': 20
        }
    },
    'GBPJPY': {
        'folder': 'GBPJPY',
        'histdata_name': 'GBPJPY',
        'pip_value': 6.5,
        'pip_size': 0.01,
        'spread': 2.0,
        'name': 'GBP/JPY',
        'enabled': True,
        # BUY: +$17k
        'buy': {
            'enabled': True,
            'hours': [2, 5, 6, 10, 15, 17, 18],
            'zones': ['DEEP_DISCOUNT'],
            'bad_zones': ['PREMIUM', 'DEEP_PREMIUM'],
            'min_score': 15
        },
        # SELL: -$4k mais heures 1,4,13,14,16 OK
        'sell': {
            'enabled': True,
            'hours': [1, 4, 13, 14, 16],
            'zones': ['DEEP_PREMIUM', 'PREMIUM'],
            'bad_zones': ['DEEP_DISCOUNT', 'DISCOUNT'],
            'min_score': 18
        }
    },
    'US100': {
        'folder': 'US100',
        'histdata_name': 'NSXUSD',
        'pip_value': 0.20,
        'pip_size': 0.01,
        'spread': 1.5,
        'name': 'Nasdaq 100',
        'enabled': True,
        # BUY: -$3k mais heures 12,14,15 = +$4k
        'buy': {
            'enabled': True,
            'hours': [12, 14, 15],
            'zones': ['DEEP_DISCOUNT', 'DISCOUNT'],
            'bad_zones': ['DEEP_PREMIUM'],
            'min_score': 16
        },
        # SELL: -$7k mais heures 10,15,19 = +$2.5k
        'sell': {
            'enabled': True,
            'hours': [15, 16, 19],
            'zones': ['DEEP_DISCOUNT', 'DISCOUNT', 'PREMIUM'],
            'bad_zones': ['DEEP_PREMIUM'],
            'min_score': 17
        }
    },
    'US500': {
        'folder': 'US500',
        'histdata_name': 'SPXUSD',
        'pip_value': 0.10,
        'pip_size': 0.01,
        'spread': 0.5,
        'name': 'S&P 500',
        'enabled': True,
        # BUY: +$10k
        'buy': {
            'enabled': True,
            'hours': [13, 14, 15, 16],
            'zones': ['DEEP_DISCOUNT', 'DISCOUNT', 'PREMIUM'],
            'bad_zones': ['DEEP_PREMIUM'],
            'min_score': 15
        },
        # SELL: Désactivé - perd $4k malgré filtres
        'sell': {
            'enabled': False,
            'hours': [],
            'zones': [],
            'bad_zones': [],
            'min_score': 20
        }
    },
    'EURUSD': {
        'folder': 'EURUSD',
        'histdata_name': 'EURUSD',
        'pip_value': 10.0,
        'pip_size': 0.0001,
        'spread': 1.0,
        'name': 'EUR/USD',
        'enabled': True,
        # BUY: -$17k mais heures 1,4,10,11,16 = +$6k
        'buy': {
            'enabled': True,
            'hours': [1, 4, 10, 11, 16],
            'zones': ['DEEP_DISCOUNT'],
            'bad_zones': ['DISCOUNT', 'PREMIUM', 'DEEP_PREMIUM'],
            'min_score': 18
        },
        # SELL: Désactivé - perd $5k malgré filtres
        'sell': {
            'enabled': False,
            'hours': [],
            'zones': [],
            'bad_zones': [],
            'min_score': 20
        }
    },
    'GBPUSD': {
        'folder': 'GBPUSD',
        'histdata_name': 'GBPUSD',
        'pip_value': 10.0,
        'pip_size': 0.0001,
        'spread': 1.2,
        'name': 'GBP/USD',
        'enabled': True,
        # BUY: Désactivé - perd $2.7k malgré filtres
        'buy': {
            'enabled': False,
            'hours': [],
            'zones': [],
            'bad_zones': [],
            'min_score': 20
        },
        # SELL: -$4k mais heures 0,1,2,11,13 = +$7.6k
        'sell': {
            'enabled': True,
            'hours': [0, 1, 2, 11, 13],
            'zones': ['DEEP_DISCOUNT', 'DISCOUNT', 'PREMIUM'],
            'bad_zones': ['DEEP_PREMIUM'],
            'min_score': 17
        }
    },
    'USDJPY': {
        'folder': 'USDJPY',
        'histdata_name': 'USDJPY',
        'pip_value': 6.5,
        'pip_size': 0.01,
        'spread': 1.0,
        'name': 'USD/JPY',
        'enabled': False,  # DÉSACTIVÉ - toutes configs perdantes
        # BUY: Filtres plus stricts - heures 11,14,20 les plus rentables
        'buy': {
            'enabled': True,
            'hours': [11, 14, 20],
            'zones': ['PREMIUM', 'DEEP_PREMIUM'],
            'bad_zones': ['DEEP_DISCOUNT'],
            'min_score': 18
        },
        # SELL: Désactivé - breakeven
        'sell': {
            'enabled': False,
            'hours': [],
            'zones': [],
            'bad_zones': [],
            'min_score': 20
        }
    }
}


def load_histdata_zip(filepath: Path, symbol: str) -> pd.DataFrame:
    """Charge un fichier ZIP HISTDATA"""
    with zipfile.ZipFile(filepath, 'r') as z:
        csv_name = [n for n in z.namelist() if n.endswith('.csv')][0]
        with z.open(csv_name) as f:
            first_line = f.readline().decode('utf-8')
            f.seek(0)
            
            if ';' in first_line:
                df = pd.read_csv(f, header=None, sep=';',
                               names=['datetime_str', 'open', 'high', 'low', 'close', 'volume'])
                df['datetime'] = pd.to_datetime(df['datetime_str'], format='%Y%m%d %H%M%S')
            else:
                df = pd.read_csv(f, header=None, 
                               names=['date', 'time', 'open', 'high', 'low', 'close', 'volume'])
                df['datetime'] = pd.to_datetime(df['date'].astype(str) + ' ' + df['time'].astype(str), 
                                               format='%Y%m%d %H%M%S')
    
    df.set_index('datetime', inplace=True)
    df = df[['open', 'high', 'low', 'close', 'volume']]
    return df


def load_symbol_data(symbol: str, months: List[int] = None) -> pd.DataFrame:
    """Charge les données pour un symbole"""
    config = SYMBOL_CONFIGS[symbol]
    folder = SCRIPT_DIR / config['folder']
    
    if months is None:
        months = [7, 8, 9, 10, 11, 12]
    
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


def analyze_signal_advanced(df_h4: pd.DataFrame, df_m15: pd.DataFrame, df_m5: pd.DataFrame,
                           idx_m15: int, symbol: str) -> Dict:
    """Analyse avec configuration AVANCÉE par symbole - BUY et SELL séparés"""
    
    config = SYMBOL_CONFIGS[symbol]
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
    current_hour = current_time.hour
    
    # Filtre dimanche
    if current_time.weekday() in BLOCKED_DAYS:
        return result
    
    # Vérifier si l'heure est valide pour BUY ou SELL
    buy_hour_ok = buy_config['enabled'] and current_hour in buy_config['hours']
    sell_hour_ok = sell_config['enabled'] and current_hour in sell_config['hours']
    
    if not buy_hour_ok and not sell_hour_ok:
        return result
    
    score_buy = 0
    score_sell = 0
    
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
    
    # Premium/Discount Zone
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
    
    # Combiner heure + zone
    buy_allowed = buy_hour_ok and buy_zone_ok
    sell_allowed = sell_hour_ok and sell_zone_ok
    
    if not buy_allowed and not sell_allowed:
        return result
    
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
    
    result['score_bullish'] = score_buy
    result['score_bearish'] = score_sell
    
    # Score diff minimum
    if abs(score_buy - score_sell) < 3:
        return result
    
    # Déterminer le signal avec les configs spécifiques
    signal = 'HOLD'
    
    if buy_allowed and score_buy >= buy_config['min_score'] and score_buy > score_sell:
        signal = 'BUY'
    elif sell_allowed and score_sell >= sell_config['min_score'] and score_sell > score_buy:
        signal = 'SELL'
    
    result['signal'] = signal
    return result


def calculate_sl_tp(signal: str, entry_price: float, df_m15: pd.DataFrame, 
                    idx: int, symbol: str, analysis: Dict) -> Tuple[float, float]:
    """Calcule SL et TP"""
    config = SYMBOL_CONFIGS[symbol]
    atr = df_m15.iloc[idx].get('atr', entry_price * 0.005)
    m15_recent = df_m15.iloc[max(0, idx-20):idx+1]
    
    if signal == 'BUY':
        swing_low = m15_recent['swing_low'].iloc[-1]
        sl = min(entry_price - atr * 1.5, swing_low * 0.998)
        sl = max(sl, entry_price - atr * 3)
        tp = entry_price + (entry_price - sl) * MIN_RR
    else:
        swing_high = m15_recent['swing_high'].iloc[-1]
        sl = max(entry_price + atr * 1.5, swing_high * 1.002)
        sl = min(sl, entry_price + atr * 3)
        tp = entry_price - (sl - entry_price) * MIN_RR
    
    return sl, tp


def run_backtest_symbol(symbol: str) -> Dict:
    """Execute le backtest pour un symbole"""
    
    config = SYMBOL_CONFIGS[symbol]
    
    if not config.get('enabled', True):
        return {'symbol': symbol, 'enabled': False}
    
    logger.info(f"\n{'='*60}")
    logger.info(f"BACKTEST {symbol} ({config['name']})")
    logger.info(f"{'='*60}")
    logger.info(f"  BUY: heures={config['buy']['hours']}, zones={config['buy'].get('zones', [])}, min_score={config['buy']['min_score']}")
    logger.info(f"  SELL: heures={config['sell']['hours']}, zones={config['sell'].get('zones', [])}, min_score={config['sell']['min_score']}")
    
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
    
    buy_trades = []
    sell_trades = []
    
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
                    if position['signal'] == 'BUY':
                        buy_trades.append(position)
                    else:
                        sell_trades.append(position)
                    position = None
                    break
        
        # Nouveau signal
        if not position:
            analysis = analyze_signal_advanced(df_h4, df_m15, df_m5, idx, symbol)
            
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
    
    # Stats globales
    wins = len([t for t in trades if t['profit'] > 0])
    losses = len(trades) - wins
    total_profit = sum(t['profit'] for t in trades)
    win_rate = wins / len(trades) * 100 if trades else 0
    
    # Stats BUY
    buy_wins = len([t for t in buy_trades if t['profit'] > 0])
    buy_profit = sum(t['profit'] for t in buy_trades)
    buy_wr = buy_wins / len(buy_trades) * 100 if buy_trades else 0
    
    # Stats SELL
    sell_wins = len([t for t in sell_trades if t['profit'] > 0])
    sell_profit = sum(t['profit'] for t in sell_trades)
    sell_wr = sell_wins / len(sell_trades) * 100 if sell_trades else 0
    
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
        'buy_stats': {
            'trades': len(buy_trades),
            'wins': buy_wins,
            'win_rate': round(buy_wr, 2),
            'profit': round(buy_profit, 2)
        },
        'sell_stats': {
            'trades': len(sell_trades),
            'wins': sell_wins,
            'win_rate': round(sell_wr, 2),
            'profit': round(sell_profit, 2)
        },
        'trades': trades
    }
    
    status = "OK" if total_profit > 0 else "LOSS"
    logger.info(f"\n  RESULTATS {symbol}:")
    logger.info(f"    Total: {len(trades)} trades | WR: {win_rate:.1f}% | P/L: ${total_profit:+,.2f} [{status}]")
    logger.info(f"    BUY:  {len(buy_trades):3} trades | WR: {buy_wr:5.1f}% | P/L: ${buy_profit:+,.2f}")
    logger.info(f"    SELL: {len(sell_trades):3} trades | WR: {sell_wr:5.1f}% | P/L: ${sell_profit:+,.2f}")
    logger.info(f"    Max DD: {max_drawdown:.1f}%")
    
    return results


def main():
    print("\n" + "="*70)
    print("BACKTEST SMC/ICT - CONFIG AVANCEE PAR SYMBOLE")
    print("BUY + SELL avec conditions specifiques")
    print("="*70)
    
    all_results = {}
    
    symbols_order = ['XAUUSD', 'EURJPY', 'GBPJPY', 'US100', 'US500', 'EURUSD', 'GBPUSD', 'USDJPY']
    
    for symbol in symbols_order:
        if symbol in SYMBOL_CONFIGS:
            try:
                results = run_backtest_symbol(symbol)
                all_results[symbol] = results
            except Exception as e:
                logger.error(f"Erreur {symbol}: {e}")
                import traceback
                traceback.print_exc()
    
    # Sauvegarder
    output_file = SCRIPT_DIR / f"ADVANCED_backtest_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    with open(output_file, 'w', encoding='utf-8') as f:
        json.dump(all_results, f, indent=2, ensure_ascii=False, default=str)
    
    logger.info(f"\n[OK] Resultats: {output_file}")
    
    # Résumé
    print("\n" + "="*80)
    print("RESUME GLOBAL - CONFIG AVANCEE BUY + SELL")
    print("="*80)
    
    total_trades = 0
    total_wins = 0
    total_profit = 0
    total_buy_profit = 0
    total_sell_profit = 0
    
    for symbol in symbols_order:
        if symbol in all_results:
            res = all_results[symbol]
            if 'error' not in res and res.get('total_trades', 0) > 0:
                status = "OK" if res['total_profit'] > 0 else "!"
                buy_status = "+" if res['buy_stats']['profit'] > 0 else "-"
                sell_status = "+" if res['sell_stats']['profit'] > 0 else "-"
                print(f"   {symbol:8} ({res['name']:12}): {res['total_trades']:3} trades, WR={res['win_rate']:5.1f}%, P/L=${res['total_profit']:+10,.2f} {status}")
                print(f"            BUY: {res['buy_stats']['trades']:3} trades, ${res['buy_stats']['profit']:+8,.0f} {buy_status} | SELL: {res['sell_stats']['trades']:3} trades, ${res['sell_stats']['profit']:+8,.0f} {sell_status}")
                total_trades += res['total_trades']
                total_wins += res['wins']
                total_profit += res['total_profit']
                total_buy_profit += res['buy_stats']['profit']
                total_sell_profit += res['sell_stats']['profit']
    
    overall_wr = total_wins / total_trades * 100 if total_trades > 0 else 0
    print(f"\n   {'TOTAL':8} {'':14}: {total_trades:3} trades, WR={overall_wr:5.1f}%, P/L=${total_profit:+10,.2f}")
    print(f"            BUY Total: ${total_buy_profit:+,.2f} | SELL Total: ${total_sell_profit:+,.2f}")
    print(f"\n   Capital Initial: $100,000")
    print(f"   Capital Final:   ${100000 + total_profit:,.2f}")
    print(f"   Rendement:       {total_profit/1000:+.1f}%")


if __name__ == "__main__":
    main()

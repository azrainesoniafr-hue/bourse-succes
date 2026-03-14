#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Backtest SMC/ICT BEST Strategy - US Indices (US100, US500)
Format HISTDATA - Backtest complet avec logs détaillés
"""

import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Tuple, Optional
import json
import logging
import zipfile
import io
import sys

# Encodage UTF-8
if sys.stdout:
    sys.stdout.reconfigure(encoding='utf-8')

# Configuration du logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# ============== CONFIGURATION ==============
SCRIPT_DIR = Path(__file__).parent

# Symboles US Indices avec format HISTDATA
US_SYMBOLS = {
    'US100': {
        'folder': 'US100',
        'histdata_name': 'NSXUSD',
        'pip_value': 0.20,  # $0.20 par 0.01 point pour 0.01 lot
        'pip_size': 0.01,
        'spread': 1.5,
        'name': 'Nasdaq 100',
        'lot_size': 0.1  # Mini lot
    },
    'US500': {
        'folder': 'US500',
        'histdata_name': 'SPXUSD',
        'pip_value': 0.10,
        'pip_size': 0.01,
        'spread': 0.5,
        'name': 'S&P 500',
        'lot_size': 0.1
    }
}

INITIAL_CAPITAL = 100000
RISK_PER_TRADE = 0.01  # 1%
MIN_RR = 2.5

# Filtres optimisés
TOXIC_HOURS = [6, 7, 8, 9, 16, 19, 20, 22]
PREMIUM_HOURS = [1, 5, 13, 14, 15, 17, 23]  # Ajusté pour session US
BLOCKED_DAYS = [6]  # Dimanche
MIN_SCORE = 15  # Plus bas pour les indices (moins de filtres)
BAD_SCORES = [23]


def load_histdata_zip(filepath: Path) -> pd.DataFrame:
    """Charge un fichier ZIP HISTDATA (format indices US avec ;)"""
    with zipfile.ZipFile(filepath, 'r') as z:
        csv_name = [n for n in z.namelist() if n.endswith('.csv')][0]
        with z.open(csv_name) as f:
            # Format: YYYYMMDD HHMMSS;open;high;low;close;volume
            df = pd.read_csv(f, header=None, sep=';',
                           names=['datetime_str', 'open', 'high', 'low', 'close', 'volume'])
    
    # Parser datetime au format "20250701 000000"
    df['datetime'] = pd.to_datetime(df['datetime_str'], format='%Y%m%d %H%M%S')
    df.set_index('datetime', inplace=True)
    df = df[['open', 'high', 'low', 'close', 'volume']]
    
    return df


def load_us_data(symbol: str, months: List[int] = None) -> pd.DataFrame:
    """Charge les données HISTDATA pour un indice US"""
    config = US_SYMBOLS[symbol]
    folder = SCRIPT_DIR / config['folder']
    
    if months is None:
        months = [6, 7, 8, 9, 10, 11, 12]  # Juin à Décembre 2025
    
    logger.info(f"Chargement de {symbol} ({config['name']}) - mois {months[0]}-{months[-1]}...")
    
    all_dfs = []
    for month in months:
        pattern = f"HISTDATA_COM_ASCII_{config['histdata_name']}_M12025{month:02d}.zip"
        filepath = folder / pattern
        
        if filepath.exists():
            df = load_histdata_zip(filepath)
            all_dfs.append(df)
            logger.info(f"  [OK] {pattern}: {len(df)} barres")
        else:
            logger.warning(f"  [!] {pattern} non trouvé")
    
    if not all_dfs:
        raise ValueError(f"Aucune donnée trouvée pour {symbol}")
    
    df = pd.concat(all_dfs).sort_index()
    df = df[~df.index.duplicated(keep='first')]
    
    logger.info(f"[OK] {len(df)} barres M1 chargées ({df.index[0]} -> {df.index[-1]})")
    
    return df


def resample_timeframe(df_m1: pd.DataFrame, timeframe: str) -> pd.DataFrame:
    """Resample M1 vers H4, M15, M5"""
    tf_map = {'H4': '4h', 'M15': '15min', 'M5': '5min'}
    
    df = df_m1.resample(tf_map[timeframe]).agg({
        'open': 'first',
        'high': 'max',
        'low': 'min',
        'close': 'last',
        'volume': 'sum'
    }).dropna()
    
    return df


def calculate_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """Calcule les indicateurs SMC/ICT"""
    df = df.copy()
    
    # Moving Averages
    df['ma_fast'] = df['close'].rolling(window=20).mean()
    df['ma_slow'] = df['close'].rolling(window=50).mean()
    
    # ATR
    high_low = df['high'] - df['low']
    high_close = abs(df['high'] - df['close'].shift())
    low_close = abs(df['low'] - df['close'].shift())
    tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
    df['atr'] = tr.rolling(window=14).mean()
    
    # Swing High/Low (20 périodes)
    df['swing_high'] = df['high'].rolling(window=20).max()
    df['swing_low'] = df['low'].rolling(window=20).min()
    
    # Order Blocks
    df['ob_bullish'] = np.nan
    df['ob_bearish'] = np.nan
    
    for i in range(3, len(df)):
        # Bullish OB: bougie baissière suivie de cassure haussière
        if (df['close'].iloc[i-2] < df['open'].iloc[i-2] and
            df['close'].iloc[i] > df['high'].iloc[i-2]):
            df.iloc[i, df.columns.get_loc('ob_bullish')] = df['low'].iloc[i-2]
        
        # Bearish OB
        if (df['close'].iloc[i-2] > df['open'].iloc[i-2] and
            df['close'].iloc[i] < df['low'].iloc[i-2]):
            df.iloc[i, df.columns.get_loc('ob_bearish')] = df['high'].iloc[i-2]
    
    # BOS (Break of Structure)
    df['bos_bullish'] = False
    df['bos_bearish'] = False
    
    for i in range(5, len(df)):
        prev_high = df['high'].iloc[i-5:i].max()
        prev_low = df['low'].iloc[i-5:i].min()
        
        if df['close'].iloc[i] > prev_high:
            df.iloc[i, df.columns.get_loc('bos_bullish')] = True
        if df['close'].iloc[i] < prev_low:
            df.iloc[i, df.columns.get_loc('bos_bearish')] = True
    
    # Liquidity zones
    df['liq_high'] = df['high'].rolling(window=20).max()
    df['liq_low'] = df['low'].rolling(window=20).min()
    
    return df


def analyze_signal(df_h4: pd.DataFrame, df_m15: pd.DataFrame, df_m5: pd.DataFrame,
                   idx_m15: int, symbol: str) -> Dict:
    """Analyse multi-timeframe pour signal de trading"""
    
    result = {
        'signal': 'HOLD',
        'score_bullish': 0,
        'score_bearish': 0,
        'entry_reasons': [],
        'htf_analysis': {},
        'mtf_analysis': {},
        'ltf_analysis': {},
        'scoring_details': []
    }
    
    if idx_m15 < 50:
        return result
    
    current_m15 = df_m15.iloc[idx_m15]
    current_time = df_m15.index[idx_m15]
    current_price = current_m15['close']
    
    # Filtre heures toxiques
    if current_time.hour in TOXIC_HOURS:
        return result
    
    # Filtre jours bloqués
    if current_time.weekday() in BLOCKED_DAYS:
        return result
    
    score_buy = 0
    score_sell = 0
    scoring_details = []
    
    # === ANALYSE H4 (HTF) ===
    h4_mask = df_h4.index <= current_time
    if h4_mask.sum() < 20:
        return result
    
    h4_recent = df_h4[h4_mask].iloc[-20:]
    current_h4 = h4_recent.iloc[-1]
    
    # Trend H4
    htf_trend = 'UNKNOWN'
    if current_h4['ma_fast'] > current_h4['ma_slow']:
        htf_trend = 'BULLISH'
        score_buy += 3
        scoring_details.append("H4 Trend Bullish: +3 BUY")
    else:
        htf_trend = 'BEARISH'
        score_sell += 3
        scoring_details.append("H4 Trend Bearish: +3 SELL")
    
    result['htf_analysis']['trend'] = htf_trend
    
    # Premium/Discount H4
    h4_range = h4_recent['high'].max() - h4_recent['low'].min()
    h4_mid = h4_recent['low'].min() + h4_range / 2
    price_position = (current_price - h4_recent['low'].min()) / h4_range * 100 if h4_range > 0 else 50
    
    if price_position < 30:
        zone = 'DEEP_DISCOUNT'
        score_buy += 3
        scoring_details.append(f"H4 Deep Discount ({price_position:.0f}%): +3 BUY")
    elif price_position < 50:
        zone = 'DISCOUNT'
        score_buy += 2
        scoring_details.append(f"H4 Discount ({price_position:.0f}%): +2 BUY")
    elif price_position > 70:
        zone = 'DEEP_PREMIUM'
        score_sell += 3
        scoring_details.append(f"H4 Deep Premium ({price_position:.0f}%): +3 SELL")
    elif price_position > 50:
        zone = 'PREMIUM'
        score_sell += 2
        scoring_details.append(f"H4 Premium ({price_position:.0f}%): +2 SELL")
    else:
        zone = 'EQUILIBRIUM'
    
    result['htf_analysis']['zone'] = zone
    result['htf_analysis']['price_position'] = round(price_position, 1)
    
    # === ANALYSE M15 (MTF) ===
    m15_recent = df_m15.iloc[max(0, idx_m15-50):idx_m15+1]
    
    # Order Block M15
    ob_bull_vals = m15_recent['ob_bullish'].dropna()
    ob_bear_vals = m15_recent['ob_bearish'].dropna()
    
    if len(ob_bull_vals) > 0:
        ob_price = ob_bull_vals.iloc[-1]
        if current_price <= ob_price * 1.003:  # Dans la zone OB
            score_buy += 5
            scoring_details.append(f"OB Bullish M15 @ {ob_price:.2f}: +5 BUY")
            result['entry_reasons'].append(f"Order Block Bullish M15 @ {ob_price:.2f}")
            result['mtf_analysis']['ob_bullish'] = ob_price
    
    if len(ob_bear_vals) > 0:
        ob_price = ob_bear_vals.iloc[-1]
        if current_price >= ob_price * 0.997:
            score_sell += 5
            scoring_details.append(f"OB Bearish M15 @ {ob_price:.2f}: +5 SELL")
            result['entry_reasons'].append(f"Order Block Bearish M15 @ {ob_price:.2f}")
            result['mtf_analysis']['ob_bearish'] = ob_price
    
    # BOS M15
    if m15_recent['bos_bullish'].iloc[-5:].any():
        score_buy += 3
        scoring_details.append("BOS Bullish M15: +3 BUY")
        result['entry_reasons'].append("BOS Bullish M15")
    
    if m15_recent['bos_bearish'].iloc[-5:].any():
        score_sell += 3
        scoring_details.append("BOS Bearish M15: +3 SELL")
        result['entry_reasons'].append("BOS Bearish M15")
    
    # MA Alignment M15
    if current_m15['ma_fast'] > current_m15['ma_slow']:
        score_buy += 2
        scoring_details.append("MA Alignment M15 Bullish: +2 BUY")
    else:
        score_sell += 2
        scoring_details.append("MA Alignment M15 Bearish: +2 SELL")
    
    # Liquidity Sweep M15
    if current_price <= m15_recent['liq_low'].iloc[-1] * 1.001:
        score_buy += 4
        scoring_details.append(f"Liquidity Sweep Low: +4 BUY")
        result['entry_reasons'].append(f"Liquidity Sweep @ {m15_recent['liq_low'].iloc[-1]:.2f}")
    
    if current_price >= m15_recent['liq_high'].iloc[-1] * 0.999:
        score_sell += 4
        scoring_details.append(f"Liquidity Sweep High: +4 SELL")
        result['entry_reasons'].append(f"Liquidity Sweep @ {m15_recent['liq_high'].iloc[-1]:.2f}")
    
    # === ANALYSE M5 (LTF Confirmation) ===
    m5_mask = df_m5.index <= current_time
    ltf_confirmed = False
    
    if m5_mask.sum() > 10:
        m5_recent = df_m5[m5_mask].iloc[-10:]
        m5_current = m5_recent.iloc[-1]
        
        # Confirmation LTF
        if m5_current['close'] > m5_current['open'] and m5_current['close'] > m5_recent['close'].iloc[-2]:
            score_buy += 2
            ltf_confirmed = True
            scoring_details.append("LTF M5 Bullish Confirmation: +2 BUY")
            result['entry_reasons'].append("LTF M5 Bullish")
        elif m5_current['close'] < m5_current['open'] and m5_current['close'] < m5_recent['close'].iloc[-2]:
            score_sell += 2
            ltf_confirmed = True
            scoring_details.append("LTF M5 Bearish Confirmation: +2 SELL")
            result['entry_reasons'].append("LTF M5 Bearish")
        
        result['ltf_analysis']['confirmed'] = ltf_confirmed
    
    # === BONUS HEURES PREMIUM ===
    if current_time.hour in PREMIUM_HOURS:
        score_buy += 2
        score_sell += 2
        scoring_details.append(f"Heure Premium ({current_time.hour}h): +2")
    
    # === SCORES FINAUX ===
    result['score_bullish'] = score_buy
    result['score_bearish'] = score_sell
    result['scoring_details'] = scoring_details
    
    # Score diff minimum (conviction)
    score_diff = abs(score_buy - score_sell)
    if score_diff < 3:
        return result
    
    # Score problématique
    final_score = max(score_buy, score_sell)
    if final_score in BAD_SCORES:
        return result
    
    # Signal final
    if score_buy >= MIN_SCORE and score_buy > score_sell:
        result['signal'] = 'BUY'
    elif score_sell >= MIN_SCORE and score_sell > score_buy:
        result['signal'] = 'SELL'
    
    return result


def calculate_sl_tp(signal: str, entry_price: float, df_m15: pd.DataFrame, 
                    idx: int, symbol: str, analysis: Dict) -> Tuple[float, float, Dict, Dict]:
    """Calcule SL et TP avec raisons détaillées"""
    config = US_SYMBOLS[symbol]
    atr = df_m15.iloc[idx].get('atr', entry_price * 0.005)
    
    sl_info = {'price': 0, 'source': '', 'distance': 0}
    tp_info = {'price': 0, 'source': '', 'rr_ratio': MIN_RR}
    
    m15_recent = df_m15.iloc[max(0, idx-20):idx+1]
    
    if signal == 'BUY':
        # SL sous le swing low ou OB
        swing_low = m15_recent['swing_low'].iloc[-1]
        ob_level = analysis.get('mtf_analysis', {}).get('ob_bullish', None)
        
        if ob_level and ob_level < entry_price:
            sl = ob_level * 0.998  # Buffer sous OB
            sl_info['source'] = f"Order Block ({ob_level:.2f}) - 0.2%"
        else:
            sl = swing_low * 0.998
            sl_info['source'] = f"Swing Low ({swing_low:.2f}) - 0.2%"
        
        sl_distance = entry_price - sl
        tp = entry_price + (sl_distance * MIN_RR)
        
        sl_info['price'] = sl
        sl_info['distance'] = round(sl_distance, 2)
        tp_info['price'] = tp
        tp_info['source'] = f"RR 1:{MIN_RR}"
        
    else:  # SELL
        swing_high = m15_recent['swing_high'].iloc[-1]
        ob_level = analysis.get('mtf_analysis', {}).get('ob_bearish', None)
        
        if ob_level and ob_level > entry_price:
            sl = ob_level * 1.002
            sl_info['source'] = f"Order Block ({ob_level:.2f}) + 0.2%"
        else:
            sl = swing_high * 1.002
            sl_info['source'] = f"Swing High ({swing_high:.2f}) + 0.2%"
        
        sl_distance = sl - entry_price
        tp = entry_price - (sl_distance * MIN_RR)
        
        sl_info['price'] = sl
        sl_info['distance'] = round(sl_distance, 2)
        tp_info['price'] = tp
        tp_info['source'] = f"RR 1:{MIN_RR}"
    
    return sl, tp, sl_info, tp_info


def run_backtest(symbol: str) -> Dict:
    """Execute le backtest complet pour un symbole US"""
    
    config = US_SYMBOLS[symbol]
    
    logger.info(f"\n{'='*70}")
    logger.info(f"BACKTEST SMC/ICT - {symbol} ({config['name']})")
    logger.info(f"{'='*70}")
    
    # Charger les données
    df_m1 = load_us_data(symbol)
    
    # Créer les timeframes
    logger.info("Creation des timeframes...")
    df_h4 = resample_timeframe(df_m1, 'H4')
    df_m15 = resample_timeframe(df_m1, 'M15')
    df_m5 = resample_timeframe(df_m1, 'M5')
    
    logger.info(f"   H4: {len(df_h4)} barres")
    logger.info(f"   M15: {len(df_m15)} barres")
    logger.info(f"   M5: {len(df_m5)} barres")
    
    # Calculer les indicateurs
    logger.info("Calcul des indicateurs SMC/ICT...")
    df_h4 = calculate_indicators(df_h4)
    df_m15 = calculate_indicators(df_m15)
    df_m5 = calculate_indicators(df_m5)
    
    # Backtest
    logger.info("Demarrage de la simulation...\n")
    
    capital = INITIAL_CAPITAL
    max_capital = INITIAL_CAPITAL
    max_drawdown = 0
    trades = []
    position = None
    
    for idx in range(50, len(df_m15) - 1):
        current_time = df_m15.index[idx]
        current_price = df_m15.iloc[idx]['close']
        
        # Vérifier position ouverte
        if position:
            # Simuler sur M1
            m1_mask = (df_m1.index > position['entry_time']) & (df_m1.index <= current_time)
            m1_bars = df_m1[m1_mask]
            
            for _, bar in m1_bars.iterrows():
                hit_sl = False
                hit_tp = False
                
                if position['signal'] == 'BUY':
                    if bar['low'] <= position['sl']:
                        hit_sl = True
                        exit_price = position['sl']
                    elif bar['high'] >= position['tp']:
                        hit_tp = True
                        exit_price = position['tp']
                else:  # SELL
                    if bar['high'] >= position['sl']:
                        hit_sl = True
                        exit_price = position['sl']
                    elif bar['low'] <= position['tp']:
                        hit_tp = True
                        exit_price = position['tp']
                
                if hit_sl or hit_tp:
                    # Calculer P/L
                    if position['signal'] == 'BUY':
                        pnl_points = exit_price - position['entry_price']
                    else:
                        pnl_points = position['entry_price'] - exit_price
                    
                    pnl = pnl_points * position['size'] * config['pip_value'] / config['pip_size']
                    
                    position['exit_price'] = exit_price
                    position['exit_time'] = bar.name
                    position['profit'] = round(pnl, 2)
                    position['result'] = 'TP' if hit_tp else 'SL'
                    position['pnl_points'] = round(pnl_points, 2)
                    
                    capital += pnl
                    max_capital = max(max_capital, capital)
                    drawdown = (max_capital - capital) / max_capital * 100
                    max_drawdown = max(max_drawdown, drawdown)
                    
                    trades.append(position)
                    
                    # Log détaillé du trade fermé
                    result_icon = "[WIN]" if pnl > 0 else "[LOSS]"
                    logger.info(f"{'='*60}")
                    logger.info(f"TRADE FERME {result_icon} - {position['signal']} {symbol}")
                    logger.info(f"   Entree: {position['entry_price']:.2f} @ {position['entry_time']}")
                    logger.info(f"   Sortie: {exit_price:.2f} @ {bar.name} ({position['result']})")
                    logger.info(f"   P/L: {pnl_points:+.2f} points = ${pnl:+,.2f}")
                    logger.info(f"   Capital: ${capital:,.2f} (DD: {drawdown:.1f}%)")
                    
                    position = None
                    break
        
        # Chercher nouveau signal
        if not position:
            analysis = analyze_signal(df_h4, df_m15, df_m5, idx, symbol)
            
            if analysis['signal'] != 'HOLD':
                entry_price = df_m15.iloc[idx + 1]['open']
                sl, tp, sl_info, tp_info = calculate_sl_tp(
                    analysis['signal'], entry_price, df_m15, idx, symbol, analysis
                )
                
                # Calcul taille position
                risk_amount = capital * RISK_PER_TRADE
                sl_distance = abs(entry_price - sl)
                
                # Taille en lots
                point_value = config['pip_value'] / config['pip_size']
                size = risk_amount / (sl_distance * point_value) if sl_distance > 0 else 0
                size = min(size, 10)  # Max 10 lots
                
                position = {
                    'symbol': symbol,
                    'signal': analysis['signal'],
                    'entry_time': df_m15.index[idx + 1],
                    'entry_price': entry_price,
                    'sl': sl,
                    'tp': tp,
                    'sl_info': sl_info,
                    'tp_info': tp_info,
                    'size': round(size, 2),
                    'score_bullish': analysis['score_bullish'],
                    'score_bearish': analysis['score_bearish'],
                    'entry_reasons': analysis['entry_reasons'],
                    'htf_analysis': analysis['htf_analysis'],
                    'scoring_details': analysis['scoring_details']
                }
                
                # Log détaillé du nouveau trade
                logger.info(f"\n{'='*60}")
                logger.info(f"NOUVEAU TRADE - {analysis['signal']} {symbol}")
                logger.info(f"   Heure: {position['entry_time']}")
                logger.info(f"   Entry: {entry_price:.2f}")
                logger.info(f"   SL: {sl:.2f} ({sl_info['source']})")
                logger.info(f"   TP: {tp:.2f} ({tp_info['source']})")
                logger.info(f"   Size: {size:.2f} lots | Risk: ${risk_amount:.0f}")
                logger.info(f"   Score: Bullish={analysis['score_bullish']}, Bearish={analysis['score_bearish']}")
                logger.info(f"\n   RAISONS D'ENTREE:")
                for reason in analysis['entry_reasons']:
                    logger.info(f"      - {reason}")
                logger.info(f"\n   HTF ANALYSIS:")
                logger.info(f"      - Trend: {analysis['htf_analysis'].get('trend', 'N/A')}")
                logger.info(f"      - Zone: {analysis['htf_analysis'].get('zone', 'N/A')} ({analysis['htf_analysis'].get('price_position', 0):.0f}%)")
                logger.info(f"\n   SCORING DETAILS:")
                for detail in analysis['scoring_details'][:5]:
                    logger.info(f"      - {detail}")
    
    # Fermer position ouverte à la fin
    if position:
        exit_price = df_m15.iloc[-1]['close']
        if position['signal'] == 'BUY':
            pnl_points = exit_price - position['entry_price']
        else:
            pnl_points = position['entry_price'] - exit_price
        
        pnl = pnl_points * position['size'] * config['pip_value'] / config['pip_size']
        position['exit_price'] = exit_price
        position['exit_time'] = df_m15.index[-1]
        position['profit'] = round(pnl, 2)
        position['result'] = 'OPEN_CLOSE'
        position['pnl_points'] = round(pnl_points, 2)
        capital += pnl
        trades.append(position)
        logger.info(f"\n[!] Position fermée à la fin: ${pnl:+,.2f}")
    
    # Résultats
    wins = len([t for t in trades if t['profit'] > 0])
    losses = len([t for t in trades if t['profit'] <= 0])
    total_profit = sum(t['profit'] for t in trades)
    win_rate = wins / len(trades) * 100 if trades else 0
    avg_win = np.mean([t['profit'] for t in trades if t['profit'] > 0]) if wins > 0 else 0
    avg_loss = np.mean([t['profit'] for t in trades if t['profit'] <= 0]) if losses > 0 else 0
    profit_factor = abs(sum(t['profit'] for t in trades if t['profit'] > 0) / 
                       sum(t['profit'] for t in trades if t['profit'] <= 0)) if losses > 0 else float('inf')
    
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
        'avg_win': round(avg_win, 2),
        'avg_loss': round(avg_loss, 2),
        'profit_factor': round(profit_factor, 2),
        'trades': [{k: str(v) if isinstance(v, (datetime, pd.Timestamp)) else v 
                   for k, v in t.items()} for t in trades]
    }
    
    logger.info(f"\n{'='*70}")
    logger.info(f"RESULTATS BACKTEST - {symbol} ({config['name']})")
    logger.info(f"{'='*70}")
    logger.info(f"   Periode: {results['period']}")
    logger.info(f"   Trades: {len(trades)}")
    logger.info(f"   Wins: {wins} | Losses: {losses}")
    logger.info(f"   Win Rate: {win_rate:.1f}%")
    logger.info(f"   Profit Total: ${total_profit:+,.2f} ({results['total_profit_pct']:+.1f}%)")
    logger.info(f"   Max Drawdown: {max_drawdown:.1f}%")
    logger.info(f"   Avg Win: ${avg_win:+,.2f} | Avg Loss: ${avg_loss:+,.2f}")
    logger.info(f"   Profit Factor: {profit_factor:.2f}")
    logger.info(f"   Capital Final: ${capital:,.2f}")
    
    return results


def main():
    print("\n" + "="*70)
    print("BACKTEST SMC/ICT - US INDICES (US100, US500)")
    print("Strategie Multi-Timeframe: H4 + M15 + M5 | Simulation: M1")
    print("="*70)
    
    all_results = {}
    
    # Backtest US100 et US500 seulement (pas US30)
    for symbol in ['US100', 'US500']:
        try:
            results = run_backtest(symbol)
            all_results[symbol] = results
        except Exception as e:
            logger.error(f"Erreur pour {symbol}: {e}")
            import traceback
            traceback.print_exc()
    
    # Sauvegarder
    output_file = SCRIPT_DIR / f"US_INDICES_backtest_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    
    with open(output_file, 'w', encoding='utf-8') as f:
        json.dump(all_results, f, indent=2, ensure_ascii=False, default=str)
    
    logger.info(f"\n[OK] Resultats sauvegardes: {output_file}")
    
    # Résumé global
    print("\n" + "="*70)
    print("RESUME GLOBAL - US INDICES")
    print("="*70)
    
    total_trades = 0
    total_wins = 0
    total_profit = 0
    
    for symbol, res in all_results.items():
        status = "OK" if res['total_profit'] > 0 else "!"
        print(f"   {symbol} ({res['name']}): {res['total_trades']} trades, WR={res['win_rate']}%, P/L=${res['total_profit']:+,.2f} {status}")
        total_trades += res['total_trades']
        total_wins += res['wins']
        total_profit += res['total_profit']
    
    overall_wr = total_wins / total_trades * 100 if total_trades > 0 else 0
    print(f"\n   TOTAL: {total_trades} trades, WR={overall_wr:.1f}%, P/L=${total_profit:+,.2f}")
    print(f"   Capital Final: ${INITIAL_CAPITAL + total_profit:,.2f}")


if __name__ == "__main__":
    main()

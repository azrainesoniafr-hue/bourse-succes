#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Optimisation par symbole - Test toutes les combinaisons SL/TP/Entry
Sans restrictions (heures, jours, zones)
"""
import sys
import os
sys.path.insert(0, '..')
sys.stdout.reconfigure(encoding='utf-8')

import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import Dict, List, Tuple
import json
import logging
from itertools import product

logging.basicConfig(level=logging.WARNING)
logger = logging.getLogger(__name__)

import MetaTrader5 as mt5

# Import indicateurs seulement
sys.path.insert(0, '..')
from FTMO_SMC_ICT_BEST import calculate_indicators

# 8 symboles à tester
SYMBOLS = {
    'XAUUSD': {'mt5': 'XAUUSD', 'pip_size': 0.1, 'pip_value': 1.0},
    'EURJPY': {'mt5': 'EURJPY', 'pip_size': 0.01, 'pip_value': 0.67},
    'GBPJPY': {'mt5': 'GBPJPY', 'pip_size': 0.01, 'pip_value': 0.67},
    'EURUSD': {'mt5': 'EURUSD', 'pip_size': 0.0001, 'pip_value': 10.0},
    'GBPUSD': {'mt5': 'GBPUSD', 'pip_size': 0.0001, 'pip_value': 10.0},
    'USDJPY': {'mt5': 'USDJPY', 'pip_size': 0.01, 'pip_value': 0.67},
    'US100': {'mt5': 'US100.cash', 'pip_size': 0.1, 'pip_value': 0.1},
    'US500': {'mt5': 'US500.cash', 'pip_size': 0.1, 'pip_value': 0.5},
}

# Paramètres à tester
SL_ATR_MULTIPLIERS = [1.0, 1.5, 2.0, 2.5, 3.0]  # SL = ATR * multiplier
RR_RATIOS = [2.0, 2.5, 3.0, 3.5, 4.0, 5.0]  # RR minimum
ENTRY_TYPES = ['MARKET', 'LIMIT_OB', 'LIMIT_SWING']  # Type d'entrée

INITIAL_CAPITAL = 100000
RISK_PER_TRADE = 0.01

def get_mt5_data(symbol_mt5, timeframe, bars):
    """Récupère données MT5"""
    rates = mt5.copy_rates_from_pos(symbol_mt5, timeframe, 0, bars)
    if rates is None or len(rates) == 0:
        return pd.DataFrame()
    
    df = pd.DataFrame(rates)
    df['time'] = pd.to_datetime(df['time'], unit='s')
    df.set_index('time', inplace=True)
    return df

def analyze_signal_no_filter(df_h4, df_m15, df_m5, idx):
    """
    Analyse signal SANS AUCUN FILTRE (heures, jours, zones)
    Retourne BUY, SELL ou HOLD basé uniquement sur les indicateurs
    """
    if idx < 50:
        return 'HOLD', 0, 0
    
    current_m15 = df_m15.iloc[idx]
    current_time = df_m15.index[idx]
    current_price = current_m15['close']
    
    # Dimanche uniquement bloqué
    if current_time.weekday() == 6:
        return 'HOLD', 0, 0
    
    score_buy = 0
    score_sell = 0
    
    # HTF Analysis
    h4_mask = df_h4.index <= current_time
    if h4_mask.sum() < 20:
        return 'HOLD', 0, 0
    
    h4_recent = df_h4[h4_mask].iloc[-20:]
    current_h4 = h4_recent.iloc[-1]
    
    # Tendance HTF
    if current_h4['ma_fast'] > current_h4['ma_slow']:
        score_buy += 3
    else:
        score_sell += 3
    
    # Zone Premium/Discount
    h4_range = h4_recent['high'].max() - h4_recent['low'].min()
    if h4_range > 0:
        price_position = (current_price - h4_recent['low'].min()) / h4_range * 100
        if price_position < 30:
            score_buy += 3
        elif price_position < 50:
            score_buy += 2
        elif price_position > 70:
            score_sell += 3
        elif price_position > 50:
            score_sell += 2
    
    # Structure M15
    if current_m15.get('structure_bullish', False):
        score_buy += 2
    if current_m15.get('structure_bearish', False):
        score_sell += 2
    
    # Order Blocks
    if current_m15.get('ob_bullish', False):
        score_buy += 2
    if current_m15.get('ob_bearish', False):
        score_sell += 2
    
    # Liquidité
    if current_m15.get('liq_swept_low', False):
        score_buy += 2
    if current_m15.get('liq_swept_high', False):
        score_sell += 2
    
    # FVG
    if current_m15.get('fvg_up', False):
        score_buy += 1
    if current_m15.get('fvg_down', False):
        score_sell += 1
    
    # M5 momentum
    m5_mask = df_m5.index <= current_time
    if m5_mask.sum() >= 5:
        m5_recent = df_m5[m5_mask].iloc[-5:]
        m5_bullish = sum(1 for _, c in m5_recent.iterrows() if c['close'] > c['open'])
        if m5_bullish >= 3:
            score_buy += 1
        elif m5_bullish <= 2:
            score_sell += 1
    
    # Décision
    min_score = 6
    score_diff = 2
    
    if score_buy >= min_score and score_buy - score_sell >= score_diff:
        return 'BUY', score_buy, score_sell
    elif score_sell >= min_score and score_sell - score_buy >= score_diff:
        return 'SELL', score_buy, score_sell
    
    return 'HOLD', score_buy, score_sell

def calculate_sl_tp_custom(signal, entry_price, df_m15, idx, atr_mult, rr_ratio):
    """Calcule SL/TP avec paramètres personnalisés"""
    atr = df_m15.iloc[idx].get('atr', entry_price * 0.005)
    m15_recent = df_m15.iloc[max(0, idx-30):idx+1]
    
    if signal == 'BUY':
        # SL adaptatif
        swing_low = m15_recent['swing_low'].iloc[-1]
        sl_atr = entry_price - atr * atr_mult
        sl = min(sl_atr, swing_low * 0.998)
        sl = max(sl, entry_price - atr * 4)  # Max 4 ATR
        
        sl_distance = entry_price - sl
        tp = entry_price + sl_distance * rr_ratio
        
    else:  # SELL
        swing_high = m15_recent['swing_high'].iloc[-1]
        sl_atr = entry_price + atr * atr_mult
        sl = max(sl_atr, swing_high * 1.002)
        sl = min(sl, entry_price + atr * 4)
        
        sl_distance = sl - entry_price
        tp = entry_price - sl_distance * rr_ratio
    
    return sl, tp

def get_entry_price(signal, df_m15, df_m5, idx, entry_type, current_price):
    """Calcule le prix d'entrée selon le type"""
    if entry_type == 'MARKET':
        return df_m15.iloc[idx + 1]['open'], True
    
    m15_recent = df_m15.iloc[max(0, idx-20):idx+1]
    atr = df_m15.iloc[idx].get('atr', current_price * 0.005)
    
    if entry_type == 'LIMIT_OB':
        # Entrée sur Order Block
        if signal == 'BUY':
            ob_mask = m15_recent['ob_bullish'] == True
            if ob_mask.any():
                limit_price = m15_recent[ob_mask]['low'].iloc[-1]
                if limit_price < current_price and current_price - limit_price < atr * 0.5:
                    return limit_price, check_limit_fill(signal, limit_price, df_m15, idx)
        else:
            ob_mask = m15_recent['ob_bearish'] == True
            if ob_mask.any():
                limit_price = m15_recent[ob_mask]['high'].iloc[-1]
                if limit_price > current_price and limit_price - current_price < atr * 0.5:
                    return limit_price, check_limit_fill(signal, limit_price, df_m15, idx)
        return df_m15.iloc[idx + 1]['open'], True
    
    elif entry_type == 'LIMIT_SWING':
        # Entrée sur Swing
        if signal == 'BUY':
            swing_low = m15_recent['swing_low'].iloc[-1]
            if swing_low < current_price and current_price - swing_low < atr * 0.5:
                return swing_low, check_limit_fill(signal, swing_low, df_m15, idx)
        else:
            swing_high = m15_recent['swing_high'].iloc[-1]
            if swing_high > current_price and swing_high - current_price < atr * 0.5:
                return swing_high, check_limit_fill(signal, swing_high, df_m15, idx)
        return df_m15.iloc[idx + 1]['open'], True
    
    return df_m15.iloc[idx + 1]['open'], True

def check_limit_fill(signal, limit_price, df_m15, idx):
    """Vérifie si le LIMIT est atteint dans les 4 prochaines bougies"""
    for future_idx in range(idx + 1, min(idx + 5, len(df_m15))):
        bar = df_m15.iloc[future_idx]
        if signal == 'BUY' and bar['low'] <= limit_price:
            return True
        elif signal == 'SELL' and bar['high'] >= limit_price:
            return True
    return False

def backtest_config(df_h4, df_m15, df_m5, config, pip_size, pip_value):
    """Backtest une configuration spécifique"""
    sl_mult = config['sl_atr']
    rr = config['rr']
    entry_type = config['entry']
    
    capital = INITIAL_CAPITAL
    max_capital = INITIAL_CAPITAL
    max_drawdown = 0
    trades = []
    position = None
    
    for idx in range(50, len(df_m15) - 5):
        current_time = df_m15.index[idx]
        
        # Gérer position
        if position:
            m5_mask = (df_m5.index > position['entry_time']) & (df_m5.index <= current_time)
            
            for _, bar in df_m5[m5_mask].iterrows():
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
                        pnl_pips = (exit_price - position['entry_price']) / pip_size
                    else:
                        pnl_pips = (position['entry_price'] - exit_price) / pip_size
                    
                    pnl = pnl_pips * pip_value * position['size']
                    capital += pnl
                    max_capital = max(max_capital, capital)
                    dd = (max_capital - capital) / max_capital * 100
                    max_drawdown = max(max_drawdown, dd)
                    
                    trades.append({
                        'signal': position['signal'],
                        'profit': pnl,
                        'result': 'TP' if hit_tp else 'SL'
                    })
                    position = None
                    break
        
        # Nouveau signal
        if not position:
            signal, score_buy, score_sell = analyze_signal_no_filter(df_h4, df_m15, df_m5, idx)
            
            if signal != 'HOLD':
                current_price = df_m15.iloc[idx]['close']
                entry_price, filled = get_entry_price(signal, df_m15, df_m5, idx, entry_type, current_price)
                
                if not filled:
                    continue
                
                sl, tp = calculate_sl_tp_custom(signal, entry_price, df_m15, idx, sl_mult, rr)
                
                risk_amount = capital * RISK_PER_TRADE
                sl_distance = abs(entry_price - sl)
                if sl_distance == 0:
                    continue
                size = risk_amount / (sl_distance / pip_size * pip_value)
                size = min(size, 10)
                
                position = {
                    'signal': signal,
                    'entry_time': df_m15.index[idx + 1],
                    'entry_price': entry_price,
                    'sl': sl,
                    'tp': tp,
                    'size': size
                }
    
    # Stats
    if not trades:
        return {'profit': 0, 'trades': 0, 'wr': 0, 'max_dd': 0}
    
    total_profit = sum(t['profit'] for t in trades)
    wins = sum(1 for t in trades if t['result'] == 'TP')
    buy_profit = sum(t['profit'] for t in trades if t['signal'] == 'BUY')
    sell_profit = sum(t['profit'] for t in trades if t['signal'] == 'SELL')
    buy_count = sum(1 for t in trades if t['signal'] == 'BUY')
    sell_count = sum(1 for t in trades if t['signal'] == 'SELL')
    
    return {
        'profit': round(total_profit, 2),
        'trades': len(trades),
        'wr': round(wins / len(trades) * 100, 1),
        'max_dd': round(max_drawdown, 1),
        'buy_profit': round(buy_profit, 2),
        'sell_profit': round(sell_profit, 2),
        'buy_count': buy_count,
        'sell_count': sell_count
    }

def optimize_symbol(symbol, symbol_info):
    """Optimise un symbole en testant toutes les combinaisons"""
    print(f"\n{'='*60}")
    print(f"OPTIMISATION {symbol}")
    print(f"{'='*60}")
    
    # Charger données
    df_h4 = get_mt5_data(symbol_info['mt5'], mt5.TIMEFRAME_H4, 2000)
    df_m15 = get_mt5_data(symbol_info['mt5'], mt5.TIMEFRAME_M15, 10000)
    df_m5 = get_mt5_data(symbol_info['mt5'], mt5.TIMEFRAME_M5, 30000)
    
    if df_h4.empty or df_m15.empty or df_m5.empty:
        print(f"  ERREUR: Données manquantes")
        return None
    
    print(f"  Période: {df_m15.index[0].date()} -> {df_m15.index[-1].date()}")
    
    # Calculer indicateurs
    df_h4 = calculate_indicators(df_h4)
    df_m15 = calculate_indicators(df_m15)
    df_m5 = calculate_indicators(df_m5)
    
    # Tester toutes les combinaisons
    results = []
    total_configs = len(SL_ATR_MULTIPLIERS) * len(RR_RATIOS) * len(ENTRY_TYPES)
    print(f"  Test de {total_configs} configurations...")
    
    for sl_mult in SL_ATR_MULTIPLIERS:
        for rr in RR_RATIOS:
            for entry in ENTRY_TYPES:
                config = {'sl_atr': sl_mult, 'rr': rr, 'entry': entry}
                result = backtest_config(df_h4, df_m15, df_m5, config, 
                                        symbol_info['pip_size'], symbol_info['pip_value'])
                result['config'] = config
                results.append(result)
    
    # Trier par profit
    results.sort(key=lambda x: x['profit'], reverse=True)
    
    # Top 5
    print(f"\n  TOP 5 CONFIGURATIONS:")
    print(f"  {'SL_ATR':<8} {'RR':<6} {'ENTRY':<12} {'PROFIT':>12} {'TRADES':>8} {'WR':>8} {'DD':>8}")
    print(f"  {'-'*70}")
    
    for r in results[:5]:
        c = r['config']
        print(f"  {c['sl_atr']:<8} {c['rr']:<6} {c['entry']:<12} ${r['profit']:>10,.0f} {r['trades']:>8} {r['wr']:>7}% {r['max_dd']:>7}%")
    
    # Meilleure config
    best = results[0]
    print(f"\n  MEILLEURE CONFIG: SL={best['config']['sl_atr']} ATR, RR={best['config']['rr']}, Entry={best['config']['entry']}")
    print(f"  Profit: ${best['profit']:,.0f} | Trades: {best['trades']} | WR: {best['wr']}% | DD: {best['max_dd']}%")
    print(f"  BUY: {best['buy_count']} trades, ${best['buy_profit']:,.0f}")
    print(f"  SELL: {best['sell_count']} trades, ${best['sell_profit']:,.0f}")
    
    return {
        'symbol': symbol,
        'best_config': best['config'],
        'profit': best['profit'],
        'trades': best['trades'],
        'wr': best['wr'],
        'max_dd': best['max_dd'],
        'buy_profit': best['buy_profit'],
        'sell_profit': best['sell_profit'],
        'buy_count': best['buy_count'],
        'sell_count': best['sell_count'],
        'all_results': results[:10]
    }

def main():
    print("="*70)
    print("OPTIMISATION PAR SYMBOLE - SANS RESTRICTIONS")
    print("="*70)
    
    if not mt5.initialize():
        print("MT5 non initialisé")
        return
    
    print(f"MT5: {mt5.version()}")
    
    all_results = {}
    
    for symbol, info in SYMBOLS.items():
        result = optimize_symbol(symbol, info)
        if result:
            all_results[symbol] = result
    
    mt5.shutdown()
    
    # Résumé global
    print("\n" + "="*70)
    print("RESUME GLOBAL - MEILLEURES CONFIGS PAR SYMBOLE")
    print("="*70)
    
    total_profit = 0
    print(f"\n{'SYMBOL':<10} {'SL_ATR':<8} {'RR':<6} {'ENTRY':<12} {'PROFIT':>12} {'TRADES':>8} {'WR':>8}")
    print("-"*70)
    
    for symbol, r in all_results.items():
        c = r['best_config']
        print(f"{symbol:<10} {c['sl_atr']:<8} {c['rr']:<6} {c['entry']:<12} ${r['profit']:>10,.0f} {r['trades']:>8} {r['wr']:>7}%")
        total_profit += r['profit']
    
    print("-"*70)
    print(f"{'TOTAL':<10} {'':<8} {'':<6} {'':<12} ${total_profit:>10,.0f}")
    print(f"\nRendement total: +{total_profit/INITIAL_CAPITAL*100:.1f}%")
    
    # Sauvegarder
    with open('optimization_results.json', 'w') as f:
        json.dump(all_results, f, indent=2, default=str)
    print(f"\nRésultats sauvegardés: optimization_results.json")

if __name__ == '__main__':
    main()

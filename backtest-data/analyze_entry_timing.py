#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Analyse du timing des entrées avec données M1
Vérifie si le bot entre trop tôt ou trop tard
"""
import sys
sys.path.insert(0, '..')
sys.stdout.reconfigure(encoding='utf-8')

import MetaTrader5 as mt5
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
import json

from FTMO_SMC_ICT_BEST import SYMBOL_CONFIGS, calculate_indicators, analyze_signal

FTMO_SYMBOLS = {
    'XAUUSD': 'XAUUSD',
    'EURJPY': 'EURJPY',
    'GBPJPY': 'GBPJPY',
    'US500': 'US500.cash',
    'EURUSD': 'EURUSD',
    'GBPUSD': 'GBPUSD'
}

def init_mt5():
    if not mt5.initialize():
        print(f"MT5 initialize() failed")
        return False
    print(f"MT5 initialized: {mt5.version()}")
    return True

def get_mt5_data(symbol: str, timeframe: int, bars: int) -> pd.DataFrame:
    ftmo_symbol = FTMO_SYMBOLS.get(symbol, symbol)
    rates = mt5.copy_rates_from_pos(ftmo_symbol, timeframe, 0, bars)
    if rates is None or len(rates) == 0:
        return pd.DataFrame()
    df = pd.DataFrame(rates)
    df['time'] = pd.to_datetime(df['time'], unit='s')
    df.set_index('time', inplace=True)
    df.rename(columns={'tick_volume': 'volume'}, inplace=True)
    return df[['open', 'high', 'low', 'close', 'volume']]

def analyze_entry_timing(symbol: str):
    """Analyse le timing des entrées pour un symbole"""
    
    config = SYMBOL_CONFIGS.get(symbol)
    if not config or not config.get('enabled'):
        return None
    
    print(f"\n{'='*80}")
    print(f"ANALYSE TIMING ENTREES - {symbol}")
    print(f"{'='*80}")
    
    # Charger données (utiliser M5 pour l'analyse fine)
    df_h4 = get_mt5_data(symbol, mt5.TIMEFRAME_H4, 2000)
    df_m15 = get_mt5_data(symbol, mt5.TIMEFRAME_M15, 10000)
    df_m5 = get_mt5_data(symbol, mt5.TIMEFRAME_M5, 50000)
    
    if df_m5.empty or len(df_m5) < 1000:
        print(f"  Pas assez de données M5 pour {symbol}")
        return None
    
    print(f"  Données: H4={len(df_h4)}, M15={len(df_m15)}, M5={len(df_m5)}")
    
    # Calculer indicateurs
    df_h4 = calculate_indicators(df_h4)
    df_m15 = calculate_indicators(df_m15)
    df_m5 = calculate_indicators(df_m5)
    
    timing_analysis = []
    
    # Simuler les signaux
    for idx in range(100, len(df_m15) - 5):
        analysis = analyze_signal(df_h4, df_m15, df_m5, idx, symbol)
        
        if analysis['signal'] != 'HOLD':
            signal_time = df_m15.index[idx]
            entry_time = df_m15.index[idx + 1]  # Entrée sur la bougie suivante
            entry_price = df_m15.iloc[idx + 1]['open']
            
            # Analyser les 60 minutes après le signal sur M5
            m5_after = df_m5[(df_m5.index >= signal_time) & (df_m5.index <= signal_time + timedelta(hours=1))]
            
            if len(m5_after) < 5:
                continue
            
            signal = analysis['signal']
            
            # Calculer le meilleur prix dans les 60 min
            if signal == 'BUY':
                best_price = m5_after['low'].min()
                best_time = m5_after['low'].idxmin()
                worst_price = m5_after['high'].max()
                
                # Combien de pips perdus en entrant au prix actuel vs meilleur prix
                pips_lost = (entry_price - best_price) / config['pip_size']
                entry_too_early = entry_price > best_price
                
                # Prix 5 min après le signal
                m5_5min = df_m5[(df_m5.index >= signal_time) & (df_m5.index <= signal_time + timedelta(minutes=10))]
                price_5min = m5_5min['close'].iloc[-1] if len(m5_5min) > 0 else entry_price
                
                # Prix 15 min après le signal
                m5_15min = df_m5[(df_m5.index >= signal_time) & (df_m5.index <= signal_time + timedelta(minutes=20))]
                price_15min = m5_15min['close'].iloc[-1] if len(m5_15min) > 0 else entry_price
                
            else:  # SELL
                best_price = m5_after['high'].max()
                best_time = m5_after['high'].idxmax()
                worst_price = m5_after['low'].min()
                
                pips_lost = (best_price - entry_price) / config['pip_size']
                entry_too_early = entry_price < best_price
                
                m5_5min = df_m5[(df_m5.index >= signal_time) & (df_m5.index <= signal_time + timedelta(minutes=10))]
                price_5min = m5_5min['close'].iloc[-1] if len(m5_5min) > 0 else entry_price
                
                m5_15min = df_m5[(df_m5.index >= signal_time) & (df_m5.index <= signal_time + timedelta(minutes=20))]
                price_15min = m5_15min['close'].iloc[-1] if len(m5_15min) > 0 else entry_price
            
            # Temps entre signal et meilleur prix
            time_to_best = (best_time - signal_time).total_seconds() / 60
            
            timing_analysis.append({
                'signal_time': signal_time,
                'signal': signal,
                'entry_price': entry_price,
                'best_price': best_price,
                'pips_lost': round(pips_lost, 1),
                'entry_too_early': entry_too_early,
                'time_to_best_min': round(time_to_best, 1),
                'price_5min': price_5min,
                'price_15min': price_15min
            })
    
    if not timing_analysis:
        print(f"  Pas de trades à analyser")
        return None
    
    # Statistiques
    total = len(timing_analysis)
    too_early = len([t for t in timing_analysis if t['entry_too_early']])
    avg_pips_lost = np.mean([t['pips_lost'] for t in timing_analysis])
    avg_time_to_best = np.mean([t['time_to_best_min'] for t in timing_analysis])
    
    print(f"\n  STATISTIQUES TIMING ({total} signaux analysés):")
    print(f"  " + "-"*60)
    print(f"  Entrées trop tôt: {too_early}/{total} ({too_early/total*100:.1f}%)")
    print(f"  Pips perdus en moyenne: {avg_pips_lost:.1f} pips")
    print(f"  Temps moyen jusqu'au meilleur prix: {avg_time_to_best:.1f} min")
    
    # Analyser si attendre améliore
    better_5min = 0
    better_15min = 0
    
    for t in timing_analysis:
        if t['signal'] == 'BUY':
            if t['price_5min'] < t['entry_price']:
                better_5min += 1
            if t['price_15min'] < t['entry_price']:
                better_15min += 1
        else:
            if t['price_5min'] > t['entry_price']:
                better_5min += 1
            if t['price_15min'] > t['entry_price']:
                better_15min += 1
    
    print(f"\n  ATTENDRE AMELIORE-T-IL LE PRIX?")
    print(f"  " + "-"*60)
    print(f"  Meilleur prix après 5 min: {better_5min}/{total} ({better_5min/total*100:.1f}%)")
    print(f"  Meilleur prix après 15 min: {better_15min}/{total} ({better_15min/total*100:.1f}%)")
    
    # Distribution du temps jusqu'au meilleur prix
    time_buckets = {'0-5min': 0, '5-15min': 0, '15-30min': 0, '30-60min': 0}
    for t in timing_analysis:
        ttb = t['time_to_best_min']
        if ttb <= 5:
            time_buckets['0-5min'] += 1
        elif ttb <= 15:
            time_buckets['5-15min'] += 1
        elif ttb <= 30:
            time_buckets['15-30min'] += 1
        else:
            time_buckets['30-60min'] += 1
    
    print(f"\n  QUAND ARRIVE LE MEILLEUR PRIX?")
    print(f"  " + "-"*60)
    for bucket, count in time_buckets.items():
        print(f"    {bucket}: {count}/{total} ({count/total*100:.1f}%)")
    
    # Recommandation
    print(f"\n  >>> RECOMMANDATION {symbol}:")
    if avg_pips_lost > 10 and too_early/total > 0.6:
        print(f"      ATTENDRE 5-15 min après le signal avant d'entrer")
        print(f"      Ou utiliser un ordre LIMIT au lieu de MARKET")
    elif avg_pips_lost > 5:
        print(f"      Considérer un léger délai (5 min) ou ordre LIMIT")
    else:
        print(f"      Timing OK - entrée immédiate acceptable")
    
    return timing_analysis

def main():
    print("="*80)
    print("ANALYSE DU TIMING DES ENTREES - DONNEES M1")
    print("="*80)
    
    if not init_mt5():
        return
    
    symbols = ['XAUUSD', 'EURJPY', 'GBPJPY', 'US500', 'EURUSD', 'GBPUSD']
    
    all_results = {}
    for symbol in symbols:
        if symbol in SYMBOL_CONFIGS and SYMBOL_CONFIGS[symbol].get('enabled'):
            result = analyze_entry_timing(symbol)
            if result:
                all_results[symbol] = result
    
    mt5.shutdown()
    
    # Résumé global
    print("\n" + "="*80)
    print("RESUME GLOBAL")
    print("="*80)
    
    total_signals = sum(len(r) for r in all_results.values())
    total_too_early = sum(len([t for t in r if t['entry_too_early']]) for r in all_results.values())
    
    if total_signals > 0:
        print(f"\nTotal signaux: {total_signals}")
        print(f"Entrées trop tôt: {total_too_early} ({total_too_early/total_signals*100:.1f}%)")

if __name__ == "__main__":
    main()

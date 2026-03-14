#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Diagnostic complet des 9 symboles"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import MetaTrader5 as mt5
import pandas as pd
from datetime import datetime

from FTMO_SMC_ICT_BEST import SYMBOL_CONFIGS, calculate_indicators, analyze_signal

SYMBOLS = ['EURUSD', 'GBPUSD', 'USDJPY', 'GBPJPY', 'EURJPY', 'XAUUSD', 'XAGUSD', 'US100.cash', 'US500.cash']

def check_all():
    print("="*70)
    print("DIAGNOSTIC COMPLET - 9 SYMBOLES")
    print("="*70)
    
    if not mt5.initialize():
        print("ERREUR: MT5 non initialise!")
        return
    
    results = []
    
    for symbol in SYMBOLS:
        symbol_key = symbol.replace('.cash', '')
        config = SYMBOL_CONFIGS.get(symbol_key, {})
        
        print(f"\n{'='*70}")
        print(f"SYMBOLE: {symbol}")
        print(f"{'='*70}")
        
        # 1. Config
        enabled = config.get('enabled', False)
        print(f"  Config enabled: {enabled}")
        print(f"  RR ratio: {config.get('rr_ratio', 'N/A')}")
        print(f"  SL type: {config.get('sl_type', 'N/A')}")
        print(f"  Entry type: {config.get('entry_type', 'N/A')}")
        
        if not enabled:
            print(f"  >>> DESACTIVE dans FTMO_SMC_ICT_BEST.py!")
            results.append({'symbol': symbol, 'status': 'DISABLED', 'signal': '-'})
            continue
        
        # 2. Donnees MT5
        rates_h4 = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_H4, 0, 200)
        rates_m15 = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_M15, 0, 200)
        rates_m5 = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_M5, 0, 200)
        
        if rates_h4 is None:
            print(f"  >>> ERREUR: Pas de donnees H4 pour {symbol}")
            results.append({'symbol': symbol, 'status': 'NO_DATA_H4', 'signal': '-'})
            continue
        if rates_m15 is None:
            print(f"  >>> ERREUR: Pas de donnees M15 pour {symbol}")
            results.append({'symbol': symbol, 'status': 'NO_DATA_M15', 'signal': '-'})
            continue
        if rates_m5 is None:
            print(f"  >>> ERREUR: Pas de donnees M5 pour {symbol}")
            results.append({'symbol': symbol, 'status': 'NO_DATA_M5', 'signal': '-'})
            continue
        
        print(f"  Donnees H4: {len(rates_h4)} barres")
        print(f"  Donnees M15: {len(rates_m15)} barres")
        print(f"  Donnees M5: {len(rates_m5)} barres")
        
        # 3. Indicateurs
        try:
            df_h4 = pd.DataFrame(rates_h4)
            df_h4['time'] = pd.to_datetime(df_h4['time'], unit='s')
            df_h4.set_index('time', inplace=True)
            df_h4 = calculate_indicators(df_h4)
            
            df_m15 = pd.DataFrame(rates_m15)
            df_m15['time'] = pd.to_datetime(df_m15['time'], unit='s')
            df_m15.set_index('time', inplace=True)
            df_m15 = calculate_indicators(df_m15)
            
            df_m5 = pd.DataFrame(rates_m5)
            df_m5['time'] = pd.to_datetime(df_m5['time'], unit='s')
            df_m5.set_index('time', inplace=True)
            df_m5 = calculate_indicators(df_m5)
            
            print(f"  Indicateurs calcules: OK")
        except Exception as e:
            print(f"  >>> ERREUR indicateurs: {e}")
            results.append({'symbol': symbol, 'status': 'INDICATOR_ERROR', 'signal': '-'})
            continue
        
        # 4. Signal
        try:
            result = analyze_signal(df_h4, df_m15, df_m5, len(df_m15)-1, symbol_key)
            signal = result.get('signal', 'HOLD')
            score_bull = result.get('score_bullish', 0)
            score_bear = result.get('score_bearish', 0)
            
            print(f"  Signal actuel: {signal}")
            print(f"  Scores: BULL={score_bull}, BEAR={score_bear}")
            
            # 5. Filtres direction
            buy_enabled = config.get('buy', {}).get('enabled', True)
            sell_enabled = config.get('sell', {}).get('enabled', True)
            print(f"  BUY enabled: {buy_enabled}")
            print(f"  SELL enabled: {sell_enabled}")
            
            status = 'OK'
            if signal == 'BUY' and not buy_enabled:
                status = 'BUY_DISABLED'
            elif signal == 'SELL' and not sell_enabled:
                status = 'SELL_DISABLED'
            
            results.append({'symbol': symbol, 'status': status, 'signal': signal, 'bull': score_bull, 'bear': score_bear})
            
        except Exception as e:
            print(f"  >>> ERREUR analyse: {e}")
            import traceback
            traceback.print_exc()
            results.append({'symbol': symbol, 'status': 'ANALYSIS_ERROR', 'signal': '-'})
    
    mt5.shutdown()
    
    # Resume
    print("\n" + "="*70)
    print("RESUME")
    print("="*70)
    print(f"{'Symbole':<15} {'Status':<20} {'Signal':<10} {'Bull':<6} {'Bear':<6}")
    print("-"*70)
    for r in results:
        print(f"{r['symbol']:<15} {r['status']:<20} {r['signal']:<10} {r.get('bull', '-'):<6} {r.get('bear', '-'):<6}")
    
    # Problemes
    problems = [r for r in results if r['status'] not in ['OK']]
    if problems:
        print(f"\n>>> {len(problems)} PROBLEME(S) DETECTE(S):")
        for p in problems:
            print(f"    - {p['symbol']}: {p['status']}")

if __name__ == "__main__":
    check_all()

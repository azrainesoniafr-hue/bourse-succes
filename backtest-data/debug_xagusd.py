#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Debug XAGUSD - pourquoi scores = 0"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import MetaTrader5 as mt5
import pandas as pd

from FTMO_SMC_ICT_BEST import SYMBOL_CONFIGS, calculate_indicators, analyze_signal

def debug_xagusd():
    print("="*70)
    print("DEBUG XAGUSD")
    print("="*70)
    
    if not mt5.initialize():
        print("ERREUR: MT5 non initialise!")
        return
    
    symbol = 'XAGUSD'
    
    # Charger donnees
    rates_m15 = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_M15, 0, 200)
    
    if rates_m15 is None:
        print(f"ERREUR: Pas de donnees M15 pour {symbol}")
        return
    
    df = pd.DataFrame(rates_m15)
    df['time'] = pd.to_datetime(df['time'], unit='s')
    df.set_index('time', inplace=True)
    
    print(f"\nDonnees brutes:")
    print(f"  Lignes: {len(df)}")
    print(f"  Colonnes: {list(df.columns)}")
    print(f"  Prix actuel: {df['close'].iloc[-1]}")
    print(f"  High/Low derniere bougie: {df['high'].iloc[-1]} / {df['low'].iloc[-1]}")
    
    # Calculer indicateurs
    print("\nCalcul indicateurs...")
    df = calculate_indicators(df)
    
    print(f"\nColonnes apres indicateurs:")
    print(f"  {list(df.columns)}")
    
    # Verifier indicateurs cles
    last = df.iloc[-1]
    print(f"\nIndicateurs derniere bougie:")
    print(f"  ATR: {last.get('atr', 'MANQUANT')}")
    print(f"  RSI: {last.get('rsi', 'MANQUANT')}")
    print(f"  EMA20: {last.get('ema_20', 'MANQUANT')}")
    print(f"  EMA50: {last.get('ema_50', 'MANQUANT')}")
    print(f"  Trend: {last.get('trend', 'MANQUANT')}")
    print(f"  Premium Zone: {last.get('premium_zone', 'MANQUANT')}")
    print(f"  OB Bullish: {last.get('ob_bullish', 'MANQUANT')}")
    print(f"  OB Bearish: {last.get('ob_bearish', 'MANQUANT')}")
    print(f"  FVG Up: {last.get('fvg_up', 'MANQUANT')}")
    print(f"  FVG Down: {last.get('fvg_down', 'MANQUANT')}")
    print(f"  Swing High: {last.get('swing_high', 'MANQUANT')}")
    print(f"  Swing Low: {last.get('swing_low', 'MANQUANT')}")
    
    # Verifier NaN
    nan_cols = df.columns[df.iloc[-1].isna()].tolist()
    if nan_cols:
        print(f"\n>>> COLONNES AVEC NaN: {nan_cols}")
    
    # Charger H4 et M5
    rates_h4 = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_H4, 0, 200)
    rates_m5 = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_M5, 0, 200)
    
    df_h4 = pd.DataFrame(rates_h4)
    df_h4['time'] = pd.to_datetime(df_h4['time'], unit='s')
    df_h4.set_index('time', inplace=True)
    df_h4 = calculate_indicators(df_h4)
    
    df_m5 = pd.DataFrame(rates_m5)
    df_m5['time'] = pd.to_datetime(df_m5['time'], unit='s')
    df_m5.set_index('time', inplace=True)
    df_m5 = calculate_indicators(df_m5)
    
    # Analyser signal avec debug
    print("\n" + "="*70)
    print("ANALYSE SIGNAL DETAILLEE")
    print("="*70)
    
    try:
        result = analyze_signal(df_h4, df, df_m5, len(df)-1, 'XAGUSD')
        print(f"\nResultat analyse:")
        for k, v in result.items():
            print(f"  {k}: {v}")
    except Exception as e:
        print(f"ERREUR analyse: {e}")
        import traceback
        traceback.print_exc()
    
    mt5.shutdown()

if __name__ == "__main__":
    debug_xagusd()

#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Test rapide que les configs LIMIT_PULLBACK_0.5 sont actives"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import MetaTrader5 as mt5
from FTMO_SMC_ICT_BEST import SYMBOL_CONFIGS, calculate_adaptive_entry, calculate_indicators

def test_configs():
    print("="*60)
    print("VERIFICATION CONFIGS LIVE")
    print("="*60)
    
    # Verifier EURUSD
    print("\n--- EURUSD ---")
    cfg = SYMBOL_CONFIGS.get('EURUSD', {})
    print(f"  enabled: {cfg.get('enabled')}")
    print(f"  rr_ratio: {cfg.get('rr_ratio')}")
    print(f"  entry_type: {cfg.get('entry_type')}")
    print(f"  sl_type: {cfg.get('sl_type')}")
    
    # Verifier USDJPY
    print("\n--- USDJPY ---")
    cfg = SYMBOL_CONFIGS.get('USDJPY', {})
    print(f"  enabled: {cfg.get('enabled')}")
    print(f"  rr_ratio: {cfg.get('rr_ratio')}")
    print(f"  entry_type: {cfg.get('entry_type')}")
    print(f"  sl_type: {cfg.get('sl_type')}")

def test_entry_calculation():
    print("\n" + "="*60)
    print("TEST CALCUL ENTREE LIMIT_PULLBACK_0.5")
    print("="*60)
    
    if not mt5.initialize():
        print("MT5 init failed")
        return
    
    # Test avec EURUSD
    print("\n--- Test EURUSD ---")
    rates = mt5.copy_rates_from_pos('EURUSD', mt5.TIMEFRAME_M15, 0, 200)
    if rates is not None:
        import pandas as pd
        df_m15 = pd.DataFrame(rates)
        df_m15['time'] = pd.to_datetime(df_m15['time'], unit='s')
        df_m15.set_index('time', inplace=True)
        df_m15 = calculate_indicators(df_m15)
        
        rates_m5 = mt5.copy_rates_from_pos('EURUSD', mt5.TIMEFRAME_M5, 0, 200)
        df_m5 = pd.DataFrame(rates_m5)
        df_m5['time'] = pd.to_datetime(df_m5['time'], unit='s')
        df_m5.set_index('time', inplace=True)
        df_m5 = calculate_indicators(df_m5)
        
        current_price = df_m15.iloc[-1]['close']
        atr = df_m15.iloc[-1].get('atr', current_price * 0.005)
        
        entry_buy, order_type_buy = calculate_adaptive_entry('BUY', current_price, df_m15, df_m5, len(df_m15)-1, 'EURUSD')
        entry_sell, order_type_sell = calculate_adaptive_entry('SELL', current_price, df_m15, df_m5, len(df_m15)-1, 'EURUSD')
        
        print(f"  Prix actuel: {current_price:.5f}")
        print(f"  ATR: {atr:.5f}")
        print(f"  0.5x ATR = {atr * 0.5:.5f}")
        print(f"  BUY Entry: {entry_buy:.5f} ({order_type_buy})")
        print(f"  SELL Entry: {entry_sell:.5f} ({order_type_sell})")
        print(f"  BUY diff: {current_price - entry_buy:.5f} (attendu: {atr * 0.5:.5f})")
        print(f"  SELL diff: {entry_sell - current_price:.5f} (attendu: {atr * 0.5:.5f})")
        
        if order_type_buy == 'LIMIT' and abs((current_price - entry_buy) - atr * 0.5) < 0.00001:
            print("  ✅ EURUSD BUY LIMIT_PULLBACK_0.5 OK!")
        else:
            print("  ❌ EURUSD BUY probleme!")
    
    # Test avec USDJPY
    print("\n--- Test USDJPY ---")
    rates = mt5.copy_rates_from_pos('USDJPY', mt5.TIMEFRAME_M15, 0, 200)
    if rates is not None:
        import pandas as pd
        df_m15 = pd.DataFrame(rates)
        df_m15['time'] = pd.to_datetime(df_m15['time'], unit='s')
        df_m15.set_index('time', inplace=True)
        df_m15 = calculate_indicators(df_m15)
        
        rates_m5 = mt5.copy_rates_from_pos('USDJPY', mt5.TIMEFRAME_M5, 0, 200)
        df_m5 = pd.DataFrame(rates_m5)
        df_m5['time'] = pd.to_datetime(df_m5['time'], unit='s')
        df_m5.set_index('time', inplace=True)
        df_m5 = calculate_indicators(df_m5)
        
        current_price = df_m15.iloc[-1]['close']
        atr = df_m15.iloc[-1].get('atr', current_price * 0.005)
        
        entry_buy, order_type_buy = calculate_adaptive_entry('BUY', current_price, df_m15, df_m5, len(df_m15)-1, 'USDJPY')
        entry_sell, order_type_sell = calculate_adaptive_entry('SELL', current_price, df_m15, df_m5, len(df_m15)-1, 'USDJPY')
        
        print(f"  Prix actuel: {current_price:.3f}")
        print(f"  ATR: {atr:.3f}")
        print(f"  0.5x ATR = {atr * 0.5:.3f}")
        print(f"  BUY Entry: {entry_buy:.3f} ({order_type_buy})")
        print(f"  SELL Entry: {entry_sell:.3f} ({order_type_sell})")
        
        if order_type_buy == 'LIMIT':
            print("  ✅ USDJPY LIMIT_PULLBACK_0.5 OK!")
        else:
            print("  ❌ USDJPY probleme!")
    
    mt5.shutdown()
    
    print("\n" + "="*60)
    print("RESUME")
    print("="*60)

if __name__ == "__main__":
    test_configs()
    test_entry_calculation()

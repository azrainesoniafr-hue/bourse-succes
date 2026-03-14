#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Debug: Compare server logic vs backtest logic"""
import sys
sys.path.insert(0, '..')
sys.path.insert(0, '../backend')
import pandas as pd
import MetaTrader5 as mt5

# Import both modules
from FTMO_SMC_ICT_BEST import calculate_indicators, analyze_signal, SYMBOL_CONFIGS
from backend.smc_ict_liquidity_strategy import smc_ict_liquidity

mt5.initialize()

symbol = 'EURUSD'
mt5_symbol = symbol

print("=" * 60)
print(f"DEBUG: {symbol}")
print("=" * 60)

# Get data like the server does
h4 = mt5.copy_rates_from_pos(mt5_symbol, mt5.TIMEFRAME_H4, 0, 100)
m15 = mt5.copy_rates_from_pos(mt5_symbol, mt5.TIMEFRAME_M15, 0, 200)
m5 = mt5.copy_rates_from_pos(mt5_symbol, mt5.TIMEFRAME_M5, 0, 100)

df_h4 = pd.DataFrame(h4)
df_h4['time'] = pd.to_datetime(df_h4['time'], unit='s')
df_h4.set_index('time', inplace=True)

df_m15 = pd.DataFrame(m15)
df_m15['time'] = pd.to_datetime(df_m15['time'], unit='s')
df_m15.set_index('time', inplace=True)

df_m5 = pd.DataFrame(m5)
df_m5['time'] = pd.to_datetime(df_m5['time'], unit='s')
df_m5.set_index('time', inplace=True)

idx = len(df_m15) - 1

print(f"\n1. RAW DATA (before indicators)")
print(f"   df_m15 columns: {list(df_m15.columns)}")
print(f"   df_h4 columns: {list(df_h4.columns)}")
print(f"   df_m5 columns: {list(df_m5.columns)}")

# Calculate indicators like backtest
df_h4_bt = calculate_indicators(df_h4.copy())
df_m15_bt = calculate_indicators(df_m15.copy())
df_m5_bt = calculate_indicators(df_m5.copy())

print(f"\n2. BACKTEST METHOD (calculate_indicators + analyze_signal)")
result_bt = analyze_signal(df_h4_bt, df_m15_bt, df_m5_bt, idx, symbol)
print(f"   Signal: {result_bt.get('signal')}")
print(f"   Scores: BULL={result_bt.get('score_bullish')} BEAR={result_bt.get('score_bearish')}")

# Test server method (smc_ict_liquidity.get_signal)
print(f"\n3. SERVER METHOD (smc_ict_liquidity.get_signal)")

# Simulate server - no indicators calculated yet
df_m15_srv = df_m15.copy()
df_h4_srv = df_h4.copy()
df_m5_srv = df_m5.copy()

# Create indicators dict like server does
indicators = {}

signal_srv, conf_srv, details_srv = smc_ict_liquidity.get_signal(
    df_m15=df_m15_srv,
    index_m15=idx,
    indicators_m15=indicators,
    symbol=symbol,
    df_h4=df_h4_srv,
    df_m5=df_m5_srv
)

print(f"   Signal: {signal_srv}")
print(f"   Confidence: {conf_srv}")
print(f"   Scores: BULL={details_srv.get('score_bullish')} BEAR={details_srv.get('score_bearish')}")
if 'error' in details_srv:
    print(f"   ERROR: {details_srv.get('error')}")

mt5.shutdown()

print("\n" + "=" * 60)
if result_bt.get('signal') == signal_srv:
    print("✅ MATCH - Both methods return same signal")
else:
    print("❌ MISMATCH!")
    print(f"   Backtest: {result_bt.get('signal')}")
    print(f"   Server:   {signal_srv}")

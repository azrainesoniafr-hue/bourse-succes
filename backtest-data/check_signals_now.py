#!/usr/bin/env python
"""Vérifier les signaux actuels vs réalité du marché"""
import sys
sys.stdout.reconfigure(encoding='utf-8')
sys.path.insert(0, '..')

import MetaTrader5 as mt5
from datetime import datetime, timedelta
import pandas as pd
from mt5_credentials import MT5_LOGIN, MT5_PASSWORD, MT5_SERVER

if not mt5.initialize():
    print("MT5 init failed")
    exit()

if not mt5.login(MT5_LOGIN, password=MT5_PASSWORD, server=MT5_SERVER):
    print("Login failed")
    exit()

symbols = ['EURUSD', 'XAGUSD', 'GBPUSD', 'XAUUSD']

print("=" * 70)
print("ANALYSE REALITE DU MARCHE vs STRATEGIE")
print("=" * 70)

for symbol in symbols:
    print(f"\n{'='*70}")
    print(f"SYMBOLE: {symbol}")
    print("=" * 70)
    
    # Get H4 data
    rates_h4 = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_H4, 0, 50)
    if rates_h4 is None:
        print(f"  Pas de données H4")
        continue
    
    df_h4 = pd.DataFrame(rates_h4)
    df_h4['time'] = pd.to_datetime(df_h4['time'], unit='s')
    
    # Get M15 data
    rates_m15 = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_M15, 0, 50)
    df_m15 = pd.DataFrame(rates_m15)
    df_m15['time'] = pd.to_datetime(df_m15['time'], unit='s')
    
    # Current price
    tick = mt5.symbol_info_tick(symbol)
    current_price = tick.bid
    
    # H4 Analysis - REALITE
    h4_open_24h = df_h4.iloc[-6]['open']  # 6 bougies H4 = 24h
    h4_close = df_h4.iloc[-1]['close']
    h4_change = ((h4_close - h4_open_24h) / h4_open_24h) * 100
    h4_trend_real = "HAUSSIER" if h4_change > 0.1 else "BAISSIER" if h4_change < -0.1 else "NEUTRE"
    
    # MA20 vs MA50 sur H4
    df_h4['ma20'] = df_h4['close'].rolling(20).mean()
    df_h4['ma50'] = df_h4['close'].rolling(50).mean()
    ma20 = df_h4['ma20'].iloc[-1]
    ma50 = df_h4['ma50'].iloc[-1]
    ma_trend = "HAUSSIER" if ma20 > ma50 else "BAISSIER"
    
    # Dernières bougies H4
    last_3_h4 = df_h4.iloc[-3:]
    bullish_candles = sum(1 for _, c in last_3_h4.iterrows() if c['close'] > c['open'])
    bearish_candles = 3 - bullish_candles
    candle_trend = "HAUSSIER" if bullish_candles >= 2 else "BAISSIER"
    
    # M15 trend - dernière heure
    m15_open_1h = df_m15.iloc[-4]['open']
    m15_close = df_m15.iloc[-1]['close']
    m15_change = ((m15_close - m15_open_1h) / m15_open_1h) * 100
    m15_trend = "HAUSSIER" if m15_change > 0.05 else "BAISSIER" if m15_change < -0.05 else "NEUTRE"
    
    print(f"\n  REALITE DU MARCHE:")
    print(f"    Prix actuel: {current_price:.5f}")
    print(f"    H4 24h: {h4_change:+.3f}% -> {h4_trend_real}")
    print(f"    MA20 vs MA50: MA20={ma20:.5f} MA50={ma50:.5f} -> {ma_trend}")
    print(f"    Dernières 3 bougies H4: {bullish_candles} haussières, {bearish_candles} baissières -> {candle_trend}")
    print(f"    M15 1h: {m15_change:+.3f}% -> {m15_trend}")
    
    # Consensus
    trends = [h4_trend_real, ma_trend, candle_trend, m15_trend]
    bullish_count = trends.count("HAUSSIER")
    bearish_count = trends.count("BAISSIER")
    
    if bearish_count >= 3:
        consensus = "BAISSIER FORT"
        signal_recommande = "SELL ou HOLD"
    elif bullish_count >= 3:
        consensus = "HAUSSIER FORT"
        signal_recommande = "BUY ou HOLD"
    elif bearish_count >= 2:
        consensus = "BAISSIER"
        signal_recommande = "SELL ou HOLD"
    elif bullish_count >= 2:
        consensus = "HAUSSIER"
        signal_recommande = "BUY ou HOLD"
    else:
        consensus = "NEUTRE"
        signal_recommande = "HOLD"
    
    print(f"\n  CONSENSUS: {consensus}")
    print(f"  SIGNAL RECOMMANDE: {signal_recommande}")
    
    # Mouvement récent (dernières heures)
    print(f"\n  MOUVEMENT RECENT:")
    for i in range(1, 6):
        h4_ago = df_h4.iloc[-i]
        time_str = h4_ago['time'].strftime("%H:%M")
        change = ((h4_ago['close'] - h4_ago['open']) / h4_ago['open']) * 100
        direction = "HAUSSE" if change > 0 else "BAISSE"
        print(f"    H4 {time_str}: {direction} {change:+.3f}%")

mt5.shutdown()

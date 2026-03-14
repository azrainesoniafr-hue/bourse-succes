#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Backtest 24h - SMC ICT LIQUIDITY
"""
import sys
sys.path.insert(0, '..')
import pandas as pd
import numpy as np
import MetaTrader5 as mt5
from datetime import datetime, timedelta

from FTMO_SMC_ICT_BEST import (
    calculate_indicators, 
    analyze_signal, 
    calculate_sl_tp,
    SYMBOL_CONFIGS
)

mt5.initialize()

SYMBOLS = ['XAUUSD', 'EURUSD', 'GBPUSD', 'USDJPY', 'GBPJPY', 'EURJPY', 'US100', 'US500']
CAPITAL = 100000
RISK_PCT = 0.01

print('='*70)
print('BACKTEST 24H - SMC ICT LIQUIDITY')
print('='*70)
print(f'Capital: ${CAPITAL:,}')
print(f'Risk: {RISK_PCT*100}% par trade')
print()

total_pnl = 0
total_trades = 0
total_wins = 0

for symbol in SYMBOLS:
    cfg = SYMBOL_CONFIGS.get(symbol, {})
    if not cfg.get('enabled'):
        continue
    
    mt5_symbol = symbol + '.cash' if symbol in ['US100', 'US500'] else symbol
    
    # Get 24h of M15 data (96 bars)
    m15 = mt5.copy_rates_from_pos(mt5_symbol, mt5.TIMEFRAME_M15, 0, 150)
    h4 = mt5.copy_rates_from_pos(mt5_symbol, mt5.TIMEFRAME_H4, 0, 100)
    m5 = mt5.copy_rates_from_pos(mt5_symbol, mt5.TIMEFRAME_M5, 0, 300)
    
    if m15 is None or h4 is None:
        print(f'{symbol}: No data')
        continue
    
    df_m15 = pd.DataFrame(m15)
    df_m15['time'] = pd.to_datetime(df_m15['time'], unit='s')
    df_m15.set_index('time', inplace=True)
    df_m15 = calculate_indicators(df_m15)
    
    df_h4 = pd.DataFrame(h4)
    df_h4['time'] = pd.to_datetime(df_h4['time'], unit='s')
    df_h4.set_index('time', inplace=True)
    df_h4 = calculate_indicators(df_h4)
    
    df_m5 = pd.DataFrame(m5)
    df_m5['time'] = pd.to_datetime(df_m5['time'], unit='s')
    df_m5.set_index('time', inplace=True)
    df_m5 = calculate_indicators(df_m5)
    
    # Last 24h = last 96 M15 bars
    start_idx = max(50, len(df_m15) - 96)
    
    trades = []
    position = None
    
    for i in range(start_idx, len(df_m15)):
        current = df_m15.iloc[i]
        current_time = df_m15.index[i]
        
        # Check if position hit SL/TP
        if position:
            if position['type'] == 'BUY':
                if current['low'] <= position['sl']:
                    pnl = -position['risk']
                    trades.append({'pnl': pnl, 'result': 'SL', 'time': current_time})
                    position = None
                elif current['high'] >= position['tp']:
                    pnl = position['risk'] * position['rr']
                    trades.append({'pnl': pnl, 'result': 'TP', 'time': current_time})
                    position = None
            else:  # SELL
                if current['high'] >= position['sl']:
                    pnl = -position['risk']
                    trades.append({'pnl': pnl, 'result': 'SL', 'time': current_time})
                    position = None
                elif current['low'] <= position['tp']:
                    pnl = position['risk'] * position['rr']
                    trades.append({'pnl': pnl, 'result': 'TP', 'time': current_time})
                    position = None
        
        # New signal if no position
        if not position:
            result = analyze_signal(df_h4, df_m15, df_m5, i, symbol)
            signal = result.get('signal', 'HOLD')
            
            if signal != 'HOLD':
                entry = current['close']
                sl, tp = calculate_sl_tp(signal, entry, df_m15, i, symbol)
                
                if sl > 0 and tp > 0:
                    # Calculer RR
                    if signal == 'BUY':
                        rr = (tp - entry) / (entry - sl) if entry > sl else 0
                    else:
                        rr = (entry - tp) / (sl - entry) if sl > entry else 0
                    
                    if rr >= 2.0:
                        risk_usd = CAPITAL * RISK_PCT
                        position = {
                            'type': signal,
                            'entry': entry,
                            'sl': sl,
                            'tp': tp,
                            'rr': rr,
                            'risk': risk_usd,
                            'time': current_time
                        }
    
    # Close open position at market
    if position:
        last = df_m15.iloc[-1]
        if position['type'] == 'BUY':
            pnl = (last['close'] - position['entry']) / (position['entry'] - position['sl']) * position['risk']
        else:
            pnl = (position['entry'] - last['close']) / (position['sl'] - position['entry']) * position['risk']
        trades.append({'pnl': pnl, 'result': 'OPEN', 'time': df_m15.index[-1]})
    
    # Stats
    symbol_pnl = sum(t['pnl'] for t in trades)
    wins = len([t for t in trades if t['pnl'] > 0])
    
    print(f'{symbol}:')
    print(f'  Trades: {len(trades)} | Wins: {wins} | Losses: {len(trades)-wins}')
    print(f'  PnL: ${symbol_pnl:+,.0f}')
    if trades:
        results = [t['result'] for t in trades]
        print(f'  Results: {results}')
    print()
    
    total_pnl += symbol_pnl
    total_trades += len(trades)
    total_wins += wins

mt5.shutdown()

print('='*70)
print('TOTAL')
print('='*70)
print(f'Trades: {total_trades}')
if total_trades > 0:
    print(f'Wins: {total_wins} ({total_wins/total_trades*100:.0f}%)')
else:
    print('Wins: 0')
print(f'PnL: ${total_pnl:+,.0f}')
print(f'Return: {total_pnl/CAPITAL*100:+.2f}%')

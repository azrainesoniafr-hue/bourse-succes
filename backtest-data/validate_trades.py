#!/usr/bin/env python
import sys
sys.path.insert(0, '..')
import MetaTrader5 as mt5
import pandas as pd
from FTMO_SMC_ICT_BEST import calculate_indicators, analyze_signal, SYMBOL_CONFIGS

mt5.initialize()

positions = mt5.positions_get()
print('=' * 70)
print('ANALYSE DES TRADES OUVERTS')
print('=' * 70)

for p in positions:
    symbol = p.symbol
    symbol_key = symbol.replace('.cash', '')
    typ = "BUY" if p.type == 0 else "SELL"
    
    print(f'\n### {symbol} - {typ} ###')
    print(f'Entry: {p.price_open:.5f} | Current: {p.price_current:.5f}')
    print(f'SL: {p.sl:.5f} | TP: {p.tp:.5f}')
    print(f'Profit: {p.profit:.2f}')
    
    # Get data
    h4 = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_H4, 0, 100)
    m15 = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_M15, 0, 200)
    m5 = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_M5, 0, 100)
    
    if h4 is None or m15 is None:
        print('  [!] Pas de donnees')
        continue
    
    df_h4 = pd.DataFrame(h4)
    df_h4['time'] = pd.to_datetime(df_h4['time'], unit='s')
    df_h4.set_index('time', inplace=True)
    
    df_m15 = pd.DataFrame(m15)
    df_m15['time'] = pd.to_datetime(df_m15['time'], unit='s')
    df_m15.set_index('time', inplace=True)
    
    df_m5 = pd.DataFrame(m5)
    df_m5['time'] = pd.to_datetime(df_m5['time'], unit='s')
    df_m5.set_index('time', inplace=True)
    
    # Calculate indicators
    df_h4 = calculate_indicators(df_h4)
    df_m15 = calculate_indicators(df_m15)
    df_m5 = calculate_indicators(df_m5)
    
    idx = len(df_m15) - 1
    
    # Analyze current signal
    result = analyze_signal(df_h4, df_m15, df_m5, idx, symbol_key)
    
    current_signal = result.get('signal', 'HOLD')
    score_bull = result.get('score_bullish', 0)
    score_bear = result.get('score_bearish', 0)
    reasons = result.get('entry_reasons', [])
    
    print(f'\nSignal actuel: {current_signal}')
    print(f'Scores: BULL={score_bull} BEAR={score_bear}')
    
    # Validate trade
    if typ == current_signal:
        print('[OK] Trade VALIDE - Signal confirme')
    elif current_signal == 'HOLD':
        print('[?] Signal neutre - Trade peut etre ok')
    else:
        print('[!] ATTENTION - Signal inverse!')
    
    # Show reasons
    if reasons:
        print('Raisons:')
        for r in reasons[:5]:
            print(f'  - {r}')
    
    # Check trend alignment
    current = df_m15.iloc[-1]
    h4_current = df_h4.iloc[-1]
    
    m15_trend = 'BULL' if current['ma_fast'] > current['ma_slow'] else 'BEAR'
    h4_trend = 'BULL' if h4_current['ma_fast'] > h4_current['ma_slow'] else 'BEAR'
    
    print(f'\nTendances: H4={h4_trend} | M15={m15_trend}')
    
    if typ == 'BUY' and m15_trend == 'BULL' and h4_trend == 'BULL':
        print('[OK] Tendances alignees pour BUY')
    elif typ == 'SELL' and m15_trend == 'BEAR' and h4_trend == 'BEAR':
        print('[OK] Tendances alignees pour SELL')
    else:
        print('[!] Tendances non alignees')

print('\n' + '=' * 70)
mt5.shutdown()

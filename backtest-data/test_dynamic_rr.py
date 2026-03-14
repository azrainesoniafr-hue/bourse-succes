#!/usr/bin/env python
"""Test du calcul RR dynamique"""
import sys
sys.path.insert(0, '..')
sys.path.insert(0, '../backend')
import MetaTrader5 as mt5
import pandas as pd
from FTMO_SMC_ICT_BEST import calculate_indicators
from smc_ict_liquidity_strategy import smc_ict_liquidity

mt5.initialize()

SYMBOLS = ['EURUSD', 'GBPJPY', 'XAUUSD', 'US100.cash', 'USDJPY', 'US500.cash']

print('=' * 70)
print('TEST RR DYNAMIQUE - Calcul base sur zones SMC')
print('=' * 70)

for symbol in SYMBOLS:
    print(f'\n### {symbol} ###')
    
    # Get data
    m15 = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_M15, 0, 200)
    if m15 is None:
        print('  No data')
        continue
    
    df = pd.DataFrame(m15)
    df['time'] = pd.to_datetime(df['time'], unit='s')
    df.set_index('time', inplace=True)
    df = calculate_indicators(df)
    
    idx = len(df) - 1
    entry_price = df.iloc[idx]['close']
    atr = df.iloc[idx].get('atr', entry_price * 0.01)
    
    # Test BUY
    result_buy = smc_ict_liquidity.calculate_sl_tp(
        'BUY', entry_price, atr, {},
        symbol=symbol, df=df, index=idx
    )
    
    if result_buy['valid']:
        print(f'  BUY: Entry={entry_price:.5f}')
        print(f'       SL={result_buy["sl"]:.5f} TP={result_buy["tp2"]:.5f}')
        print(f'       RR={result_buy["rr_ratio"]:.2f} (source: {result_buy["tp2_source"]})')
    else:
        print(f'  BUY: REJECTED - {result_buy["rejection_reason"]}')
    
    # Test SELL
    result_sell = smc_ict_liquidity.calculate_sl_tp(
        'SELL', entry_price, atr, {},
        symbol=symbol, df=df, index=idx
    )
    
    if result_sell['valid']:
        print(f'  SELL: Entry={entry_price:.5f}')
        print(f'        SL={result_sell["sl"]:.5f} TP={result_sell["tp2"]:.5f}')
        print(f'        RR={result_sell["rr_ratio"]:.2f} (source: {result_sell["tp2_source"]})')
    else:
        print(f'  SELL: REJECTED - {result_sell["rejection_reason"]}')

print('\n' + '=' * 70)
mt5.shutdown()

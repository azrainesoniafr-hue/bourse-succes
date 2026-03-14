import sys
sys.path.insert(0, '..')
import MetaTrader5 as mt5
import pandas as pd
from datetime import datetime, timedelta
from FTMO_SMC_ICT_BEST import analyze_signal, calculate_indicators, SYMBOL_CONFIGS
from mt5_credentials import MT5_LOGIN, MT5_PASSWORD, MT5_SERVER

mt5.initialize()
mt5.login(MT5_LOGIN, password=MT5_PASSWORD, server=MT5_SERVER)

symbols = ['EURUSD', 'GBPUSD', 'USDJPY', 'GBPJPY', 'EURJPY', 'XAUUSD', 'XAGUSD', 'US100.cash', 'US500.cash']

print("=" * 80)
print("DEBUG SIGNAUX - Pourquoi HOLD?")
print("=" * 80)

for symbol in symbols:
    config = SYMBOL_CONFIGS.get(symbol, {})
    if not config.get('enabled', False):
        print(f"\n{symbol}: DESACTIVE dans config")
        continue
    
    # Get data
    rates_h4 = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_H4, 0, 100)
    rates_m15 = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_M15, 0, 200)
    rates_m5 = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_M5, 0, 100)
    
    if rates_h4 is None or rates_m15 is None:
        print(f"\n{symbol}: PAS DE DATA")
        continue
    
    df_h4 = pd.DataFrame(rates_h4)
    df_m15 = pd.DataFrame(rates_m15)
    df_m5 = pd.DataFrame(rates_m5) if rates_m5 is not None else None
    
    df_h4['time'] = pd.to_datetime(df_h4['time'], unit='s')
    df_m15['time'] = pd.to_datetime(df_m15['time'], unit='s')
    if df_m5 is not None:
        df_m5['time'] = pd.to_datetime(df_m5['time'], unit='s')
    
    df_h4 = calculate_indicators(df_h4)
    df_m15 = calculate_indicators(df_m15)
    if df_m5 is not None:
        df_m5 = calculate_indicators(df_m5)
    
    idx = len(df_m15) - 1
    
    result = analyze_signal(df_h4, df_m15, df_m5, idx, symbol)
    
    print(f"\n{'='*60}")
    print(f"{symbol}")
    print(f"{'='*60}")
    print(f"  Signal: {result.get('signal', 'N/A')}")
    print(f"  Score BUY: {result.get('bullish_score', 0)}")
    print(f"  Score SELL: {result.get('bearish_score', 0)}")
    print(f"  Min score BUY: {config.get('buy', {}).get('min_score', 6)}")
    print(f"  Min score SELL: {config.get('sell', {}).get('min_score', 6)}")
    print(f"  BUY enabled: {config.get('buy', {}).get('enabled', False)}")
    print(f"  SELL enabled: {config.get('sell', {}).get('enabled', False)}")
    
    if result.get('entry_reasons'):
        print(f"  Raisons:")
        for r in result.get('entry_reasons', [])[:5]:
            print(f"    - {r}")

mt5.shutdown()

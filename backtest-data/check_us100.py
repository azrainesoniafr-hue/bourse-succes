import sys
sys.path.insert(0, '..')
import MetaTrader5 as mt5
import pandas as pd
from FTMO_SMC_ICT_BEST import calculate_indicators, analyze_signal

mt5.initialize()
symbol = 'US100.cash'

h4 = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_H4, 0, 100)
m15 = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_M15, 0, 200)
m5 = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_M5, 0, 100)

df_h4 = pd.DataFrame(h4)
df_h4['time'] = pd.to_datetime(df_h4['time'], unit='s')
df_h4.set_index('time', inplace=True)
df_h4 = calculate_indicators(df_h4)

df_m15 = pd.DataFrame(m15)
df_m15['time'] = pd.to_datetime(df_m15['time'], unit='s')
df_m15.set_index('time', inplace=True)
df_m15 = calculate_indicators(df_m15)

df_m5 = pd.DataFrame(m5)
df_m5['time'] = pd.to_datetime(df_m5['time'], unit='s')
df_m5.set_index('time', inplace=True)
df_m5 = calculate_indicators(df_m5)

tick = mt5.symbol_info_tick(symbol)
print(f'US100 Prix actuel: {tick.bid:.2f}')
print(f'Position fermee a: 25657.35')
print(f'Gain manque: {25657.35 - tick.bid:.2f} points')

result = analyze_signal(df_h4, df_m15, df_m5, len(df_m15)-1, 'US100')
print(f'\nSignal actuel: {result.get("signal")}')
print(f'Scores: BULL={result.get("score_bullish")} BEAR={result.get("score_bearish")}')

reasons = result.get('entry_reasons', [])
if reasons:
    print('Raisons:')
    for r in reasons[:5]:
        print(f'  - {r}')

mt5.shutdown()

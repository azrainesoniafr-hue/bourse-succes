import sys, time
sys.path.insert(0, '/app')
import numpy as np
import pandas as pd

from strategy_validation.data_loader import CSVDataLoader
from strategy_validation.validator import StrategyValidator
from strategies.strategy_factory import StrategyFactory

loader = CSVDataLoader()
df_m15 = loader.load('EURUSD', 'M15')
df_h4 = loader.load('EURUSD', 'H4')
df_m5 = loader.load('EURUSD', 'M5')
df_m15 = StrategyValidator._ensure_indicator_columns(df_m15)
df_h4 = StrategyValidator._ensure_indicator_columns(df_h4)
df_m5 = StrategyValidator._ensure_indicator_columns(df_m5)

which = sys.argv[1] if len(sys.argv) > 1 else 'QNN_REGIME'
if which == 'QNN_REGIME':
    df_m15 = StrategyValidator._ensure_qnn_columns(df_m15, 'M15')
    df_h4 = StrategyValidator._ensure_qnn_columns(df_h4, 'H4')
    df_m5 = StrategyValidator._ensure_qnn_columns(df_m5, 'M5')

strat = StrategyFactory.create(strategy_name=which, symbol='EURUSD',
                               timeframe=15, parameters={'risk_per_trade': 1.0})

n = len(df_m15)
CHUNK = 30000
start0 = 200  # warmup validator approx
cur_day = None
print(f'{which}: {n} barres, chunks de {CHUNK}')
j = start0
while j < n:
    end = min(j + CHUNK, n)
    t0 = time.time()
    for k in range(j, end):
        t = df_m15.index[k]
        d = t.date()
        if d != cur_day:
            StrategyFactory.reset_strategy_daily_state()
            cur_day = d
        p4 = df_h4.index.searchsorted(t, side='right')
        p5 = df_m5.index.searchsorted(t, side='right')
        strat.analyze(df=df_m15.iloc[:k+1], index=k, indicators={},
                      df_h4=df_h4.iloc[:p4], df_m5=df_m5.iloc[:p5])
    dt = time.time() - t0
    print(f'  barres {j:>7}-{end:>7}: {dt:6.1f}s  ({dt/(end-j)*1000:.2f} ms/appel)')
    j = end
print('termine')

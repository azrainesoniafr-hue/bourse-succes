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

n = len(df_m15)
start = n // 2
NB = 2000

for name in ('LIQUIDITY_SWEEP', 'ICT_KILLZONE_JUDAS', 'TRADING_SASHA'):
    strat = StrategyFactory.create(strategy_name=name, symbol='EURUSD',
                                   timeframe=15, parameters={'risk_per_trade': 1.0})
    # reset daily state entre strategies
    StrategyFactory.reset_strategy_daily_state()
    cur_day = None
    t0 = time.time()
    nsig = 0
    for j in range(start, start + NB):
        t = df_m15.index[j]
        d = t.date()
        if d != cur_day:
            StrategyFactory.reset_strategy_daily_state()
            cur_day = d
        p4 = df_h4.index.searchsorted(t, side='right')
        p5 = df_m5.index.searchsorted(t, side='right')
        try:
            s = strat.analyze(df=df_m15.iloc[:j+1], index=j, indicators={},
                              df_h4=df_h4.iloc[:p4], df_m5=df_m5.iloc[:p5])
            if str(s.signal) not in ('Signal.HOLD', 'HOLD'):
                nsig += 1
        except Exception as exc:
            print(f'  EXC {name} j={j}: {type(exc).__name__}: {exc}')
            break
    dt = time.time() - t0
    print(f'{name}: {NB} barres en {dt:.1f}s -> {dt/NB*1000:.2f} ms/appel '
          f'-> projection 150k: {dt/NB*150000/60:.1f} min | signaux: {nsig}')

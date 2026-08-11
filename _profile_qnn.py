import sys, time, cProfile, pstats, io
sys.path.insert(0, '/app')
import numpy as np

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
df_m15 = StrategyValidator._ensure_qnn_columns(df_m15, 'M15')
df_h4 = StrategyValidator._ensure_qnn_columns(df_h4, 'H4')
df_m5 = StrategyValidator._ensure_qnn_columns(df_m5, 'M5')

strat = StrategyFactory.create(strategy_name='QNN_REGIME', symbol='EURUSD',
                               timeframe=15, parameters={'risk_per_trade': 1.0})

n = len(df_m15)
p4 = df_h4.index.searchsorted(df_m15.index, side='right')
p5 = df_m5.index.searchsorted(df_m15.index, side='right')

positions = list(range(100000, 103000))

def run():
    cur = None
    for k in positions:
        t = df_m15.index[k]
        d = t.date()
        if d != cur:
            StrategyFactory.reset_strategy_daily_state()
            cur = d
        strat.analyze(df=df_m15.iloc[:k+1], index=k, indicators={},
                      df_h4=df_h4.iloc[:p4[k]], df_m5=df_m5.iloc[:p5[k]])

# warmup (remplit le cache modèle + pred cache)
for k in positions[:60]:
    strat.analyze(df=df_m15.iloc[:k+1], index=k, indicators={},
                  df_h4=df_h4.iloc[:p4[k]], df_m5=df_m5.iloc[:p5[k]])

t0 = time.time()
run()
dt = time.time() - t0
print(f'3000 barres: {dt:.1f}s ({dt/3000*1000:.2f} ms/appel)')

pr = cProfile.Profile()
pr.enable()
run()
pr.disable()
s = io.StringIO()
ps = pstats.Stats(pr, stream=s).sort_stats('tottime')
ps.print_stats(24)
print(s.getvalue())

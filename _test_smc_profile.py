import sys, time, cProfile, pstats, io
sys.path.insert(0, '/app')
import numpy as np
import pandas as pd

from strategy_validation.data_loader import CSVDataLoader
from strategy_validation.validator import StrategyValidator
from smc_ict_liquidity_strategy import smc_ict_liquidity as smc

loader = CSVDataLoader()
df_m15_raw = loader.load('EURUSD', 'M15')
df_h4_raw = loader.load('EURUSD', 'H4')
df_m5_raw = loader.load('EURUSD', 'M5')
df_m15_en = StrategyValidator._ensure_smc_columns(df_m15_raw)
df_h4_en = StrategyValidator._ensure_smc_columns(df_h4_raw)
df_m5_en = StrategyValidator._ensure_smc_columns(df_m5_raw)

n = len(df_m15_en)
# 2000 barres consécutives au milieu (réaliste pour la boucle de validation)
start = n // 2
idxs = list(range(start, start + 2000))

def run():
    for i in idxs:
        t = df_m15_en.index[i]
        p4 = df_h4_en.index.searchsorted(t, side='right')
        p5 = df_m5_en.index.searchsorted(t, side='right')
        smc.get_signal(df_m15_en.iloc[:i+1], i, {}, 'EURUSD',
                       df_h4=df_h4_en.iloc[:p4], df_m5=df_m5_en.iloc[:p5])

t0 = time.time()
run()
dt = time.time() - t0
print(f'2000 appels: {dt:.2f}s → {dt/2000*1000:.2f} ms/appel → projection 150k barres: {dt/2000*150000/60:.1f} min')

pr = cProfile.Profile()
pr.enable()
run()
pr.disable()
s = io.StringIO()
ps = pstats.Stats(pr, stream=s).sort_stats('cumulative')
ps.print_stats(25)
print(s.getvalue())

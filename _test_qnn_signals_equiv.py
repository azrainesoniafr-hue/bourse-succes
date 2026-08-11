import sys, time
sys.path.insert(0, '/app')
import numpy as np
import pandas as pd

from strategy_validation.data_loader import CSVDataLoader
from strategy_validation.validator import StrategyValidator
from strategies.strategy_factory import StrategyFactory
import strategies.implementations.qnn_regime_strategy as qnn

loader = CSVDataLoader()
df_m15_raw = loader.load('EURUSD', 'M15')
df_h4_raw = loader.load('EURUSD', 'H4')
df_m5_raw = loader.load('EURUSD', 'M5')
df_m15_en = StrategyValidator._ensure_qnn_columns(df_m15_raw.copy(), 'M15')
df_h4_en = StrategyValidator._ensure_qnn_columns(df_h4_raw.copy(), 'H4')
df_m5_en = StrategyValidator._ensure_qnn_columns(df_m5_raw.copy(), 'M5')

strat = StrategyFactory.create(strategy_name='QNN_REGIME', symbol='EURUSD',
                               timeframe=15, parameters={'risk_per_trade': 1.0})

n = len(df_m15_en)
# Scan de 40k barres consecutives au milieu pour trouver des positions signal
# (reset du daily cap par jour simule, comme le fait le validator).
start = n // 3
end = min(start + 40000, n)
signal_idx = []
cur_day = None
t0 = time.time()
for j in range(start, end):
    tj = df_m15_en.index[j]
    d = tj.date()
    if d != cur_day:
        qnn._daily_signals.clear()
        cur_day = d
    q4 = df_h4_en.index.searchsorted(tj, side='right')
    q5 = df_m5_en.index.searchsorted(tj, side='right')
    s = strat.analyze(df=df_m15_en.iloc[:j+1], index=j, indicators={},
                      df_h4=df_h4_en.iloc[:q4], df_m5=df_m5_en.iloc[:q5])
    if str(s.signal) not in ('Signal.HOLD', 'HOLD'):
        signal_idx.append(j)
print(f'scan {end-start} barres en {time.time()-t0:.1f}s -> {len(signal_idx)} signaux')

# Compare mode A (brut) vs mode B (enrichi) sur les positions signal + voisins
test_idx = sorted(set(signal_idx[:40]))
mismatches = 0
for i in test_idx:
    t = df_m15_en.index[i]
    p4 = df_h4_en.index.searchsorted(t, side='right')
    p5 = df_m5_en.index.searchsorted(t, side='right')

    qnn._daily_signals.clear()
    sigA = strat.analyze(df=df_m15_raw.iloc[:i+1], index=i, indicators={},
                         df_h4=df_h4_raw.iloc[:p4], df_m5=df_m5_raw.iloc[:p5])
    qnn._daily_signals.clear()
    sigB = strat.analyze(df=df_m15_en.iloc[:i+1], index=i, indicators={},
                         df_h4=df_h4_en.iloc[:p4], df_m5=df_m5_en.iloc[:p5])

    same = (sigA.signal == sigB.signal
            and sigA.confidence == sigB.confidence
            and sigA.entry_price == sigB.entry_price
            and sigA.stop_loss == sigB.stop_loss
            and sigA.take_profit == sigB.take_profit
            and sigA.reasons == sigB.reasons)
    if not same:
        mismatches += 1
        if mismatches <= 6:
            print(f'MISMATCH i={i} t={t}:')
            print(f'  A={sigA.signal} conf={sigA.confidence} e={sigA.entry_price} sl={sigA.stop_loss} tp={sigA.take_profit}')
            print(f'    reasons={sigA.reasons}')
            print(f'  B={sigB.signal} conf={sigB.confidence} e={sigB.entry_price} sl={sigB.stop_loss} tp={sigB.take_profit}')
            print(f'    reasons={sigB.reasons}')

print(f'\n{len(test_idx)} positions signal testees, {mismatches} mismatches')
print('EQUIVALENCE SIGNALS OK' if mismatches == 0 else 'EQUIVALENCE SIGNALS FAILED')

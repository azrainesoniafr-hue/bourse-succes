import sys, time
sys.path.insert(0, '/app')
import numpy as np
import pandas as pd

from strategy_validation.data_loader import CSVDataLoader
from strategy_validation.validator import StrategyValidator
from strategies.strategy_factory import StrategyFactory
import strategies.implementations.qnn_regime_strategy as qnn

loader = CSVDataLoader()
print('chargement EURUSD M15/H4/M5...')
df_m15_raw = loader.load('EURUSD', 'M15')
df_h4_raw = loader.load('EURUSD', 'H4')
df_m5_raw = loader.load('EURUSD', 'M5')
print(f'M15={len(df_m15_raw)} H4={len(df_h4_raw)} M5={len(df_m5_raw)}')

t0 = time.time()
df_m15_en = StrategyValidator._ensure_qnn_columns(df_m15_raw.copy(), 'M15')
df_h4_en = StrategyValidator._ensure_qnn_columns(df_h4_raw.copy(), 'H4')
df_m5_en = StrategyValidator._ensure_qnn_columns(df_m5_raw.copy(), 'M5')
print(f'precompute QNN: {time.time()-t0:.2f}s  cols_h4={len(df_h4_en.columns)} cols_m15={len(df_m15_en.columns)}')

strat = StrategyFactory.create(strategy_name='QNN_REGIME', symbol='EURUSD',
                               timeframe=15, parameters={'risk_per_trade': 1.0})

rng = np.random.default_rng(0)
n = len(df_m15_en)
test_idx = sorted(rng.choice(np.arange(200, n), size=min(120, n - 200), replace=False).tolist())

mismatches = 0
tb_total = 0.0
checked = 0
sigs = 0
for i in test_idx:
    t = df_m15_en.index[i]
    p4 = df_h4_en.index.searchsorted(t, side='right')
    p5 = df_m5_en.index.searchsorted(t, side='right')

    # Mode A : live (frames bruts, recalcul complet à chaque appel)
    qnn._daily_signals.clear()
    sigA = strat.analyze(df=df_m15_raw.iloc[:i+1], index=i, indicators={},
                         df_h4=df_h4_raw.iloc[:p4], df_m5=df_m5_raw.iloc[:p5])

    # Mode B : pré-calculé (colonnes qnn_* lues en O(1))
    qnn._daily_signals.clear()
    tb0 = time.time()
    sigB = strat.analyze(df=df_m15_en.iloc[:i+1], index=i, indicators={},
                         df_h4=df_h4_en.iloc[:p4], df_m5=df_m5_en.iloc[:p5])
    tb_total += time.time() - tb0
    checked += 1

    same = (sigA.signal == sigB.signal
            and sigA.confidence == sigB.confidence
            and sigA.entry_price == sigB.entry_price
            and sigA.stop_loss == sigB.stop_loss
            and sigA.take_profit == sigB.take_profit
            and sigA.reasons == sigB.reasons)
    if sigA.signal != sigB.signal or sigA.confidence != sigB.confidence:
        pass
    if str(sigA.signal) != 'Signal.HOLD' and str(sigA.signal) != 'HOLD':
        sigs += 1
    if not same:
        mismatches += 1
        if mismatches <= 8:
            print(f'MISMATCH i={i} t={t}:')
            print(f'  A={sigA.signal} conf={sigA.confidence} e={sigA.entry_price} sl={sigA.stop_loss} tp={sigA.take_profit}')
            print(f'    reasons={sigA.reasons}')
            print(f'  B={sigB.signal} conf={sigB.confidence} e={sigB.entry_price} sl={sigB.stop_loss} tp={sigB.take_profit}')
            print(f'    reasons={sigB.reasons}')

print(f'\n{checked} positions testees, {sigs} signaux non-HOLD (mode A), {mismatches} mismatches')
print(f'temps moyen mode B: {tb_total/max(checked,1)*1000:.2f} ms/appel')
print('EQUIVALENCE OK' if mismatches == 0 else 'EQUIVALENCE FAILED')

import sys, time
sys.path.insert(0, '/app')
import numpy as np

from strategy_validation.data_loader import CSVDataLoader
from strategy_validation.validator import StrategyValidator
from strategies.strategy_factory import StrategyFactory
import strategies.implementations.qnn_regime_strategy as qnn

loader = CSVDataLoader()
df_h4_raw = loader.load('EURUSD', 'H4')
df_h4_en = StrategyValidator._ensure_qnn_columns(df_h4_raw.copy(), 'H4')

strat = StrategyFactory.create(strategy_name='QNN_REGIME', symbol='EURUSD',
                               timeframe=15, parameters={'risk_per_trade': 1.0})

# Entraine via le chemin normal (n_jobs=-1)
model, acc, classes = qnn._train_or_load('EURUSD', df_h4_raw.iloc[:3000])
feat1 = df_h4_en[qnn._QNN_FEAT_COLS].iloc[-1:].values
ref = model.predict_proba(feat1)[0]

N = 300
t0 = time.time()
for _ in range(N):
    model.predict_proba(feat1)
print(f'n_jobs=-1: {(time.time()-t0)/N*1000:.2f} ms/appel')

model.n_jobs = 1
out1 = model.predict_proba(feat1)[0]
print(f'predict identique apres n_jobs=1: {np.array_equal(ref, out1)}')

t0 = time.time()
for _ in range(N):
    model.predict_proba(feat1)
print(f'n_jobs=1: {(time.time()-t0)/N*1000:.2f} ms/appel')

import sys, time
sys.path.insert(0, '/app')
import numpy as np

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

# warmup: entraine le RF une fois
i = 3000
t = df_m15_en.index[i]
p4 = df_h4_en.index.searchsorted(t, side='right')
p5 = df_m5_en.index.searchsorted(t, side='right')
qnn._daily_signals.clear()
strat.analyze(df=df_m15_en.iloc[:i+1], index=i, indicators={},
              df_h4=df_h4_en.iloc[:p4], df_m5=df_m5_en.iloc[:p5])
print('modele entraine (warmup fait)')

model = qnn._MODEL_CACHE['EURUSD']['model']
feat1 = df_h4_en[qnn._QNN_FEAT_COLS].iloc[-1:].values

N = 300
t0 = time.time()
for _ in range(N):
    model.predict_proba(feat1)
print(f'predict_proba seul (n_jobs={model.n_jobs}): {(time.time()-t0)/N*1000:.2f} ms/appel')

t0 = time.time()
for _ in range(N):
    f = df_h4_en[qnn._QNN_FEAT_COLS].iloc[-1:].values
print(f'lecture features: {(time.time()-t0)/N*1000:.3f} ms/appel')

# analyze complet, prefixe fixe (meme barre repetee)
t0 = time.time()
for _ in range(50):
    qnn._daily_signals.clear()
    strat.analyze(df=df_m15_en.iloc[:i+1], index=i, indicators={},
                  df_h4=df_h4_en.iloc[:p4], df_m5=df_m5_en.iloc[:p5])
print(f'analyze complet (meme barre): {(time.time()-t0)/50*1000:.2f} ms/appel')

# analyze sur barres consecutives (realiste)
t0 = time.time()
for j in range(i, i + 200):
    tj = df_m15_en.index[j]
    q4 = df_h4_en.index.searchsorted(tj, side='right')
    q5 = df_m5_en.index.searchsorted(tj, side='right')
    qnn._daily_signals.clear()
    strat.analyze(df=df_m15_en.iloc[:j+1], index=j, indicators={},
                  df_h4=df_h4_en.iloc[:q4], df_m5=df_m5_en.iloc[:q5])
print(f'analyze barres consecutives: {(time.time()-t0)/200*1000:.2f} ms/appel')

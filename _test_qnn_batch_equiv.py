import sys, time
sys.path.insert(0, '/app')

from strategy_validation.data_loader import CSVDataLoader
from strategy_validation.validator import StrategyValidator
import strategies.implementations.qnn_regime_strategy as qnn

loader = CSVDataLoader()
df_h4 = loader.load('EURUSD', 'H4')
df_h4 = StrategyValidator._ensure_indicator_columns(df_h4)
df_h4 = StrategyValidator._ensure_qnn_columns(df_h4, 'H4')
n = len(df_h4)
print(f'H4: {n} barres')

# --- Reference : chemin mono-ligne actuel (pre-batch) ---
qnn._MODEL_CACHE.clear()
qnn._PRED_CACHE.clear()
qnn._FULL_H4_CTX.clear()

t0 = time.time()
ref = {}
for L in range(2, n + 1):
    ref[L] = qnn._predict_regime_uncached('EURUSD', df_h4.iloc[:L], precomputed=True)
print(f'reference mono-ligne: {time.time()-t0:.1f}s pour {n-1} longueurs')

# --- Nouveau chemin : wrapper avec batch fill ---
qnn._MODEL_CACHE.clear()   # re-train deterministe (random_state=42) sur le meme prefixe
qnn._set_validation_h4_context('EURUSD', df_h4)

t0 = time.time()
new = {}
for L in range(2, n + 1):
    new[L] = qnn._predict_regime('EURUSD', df_h4.iloc[:L])
dt = time.time() - t0
print(f'nouveau wrapper batch: {dt:.1f}s pour {n-1} longueurs ({dt/(n-1)*1000:.3f} ms/appel)')

mism = 0
for L in ref:
    if ref[L] != new[L]:
        mism += 1
        if mism <= 10:
            print(f'MISMATCH L={L}: ref={ref[L]} new={new[L]}')
nz = sum(1 for L in ref if ref[L][0] != 0)
print(f'\n=== {len(ref)} longueurs comparees, {mism} mismatches (longueurs direction!=0: {nz}) ===')

import sys, time
sys.path.insert(0, '/app')
import numpy as np
import pandas as pd

from strategy_validation.data_loader import CSVDataLoader
from strategy_validation.validator import StrategyValidator
from smc_ict_liquidity_strategy import smc_ict_liquidity as smc

loader = CSVDataLoader()
print('chargement EURUSD M15/H4/M5...')
df_m15_raw = loader.load('EURUSD', 'M15')
df_h4_raw = loader.load('EURUSD', 'H4')
df_m5_raw = loader.load('EURUSD', 'M5')
print(f'M15={len(df_m15_raw)} H4={len(df_h4_raw)} M5={len(df_m5_raw)}')

t0 = time.time()
df_m15_en = StrategyValidator._ensure_smc_columns(df_m15_raw)
df_h4_en = StrategyValidator._ensure_smc_columns(df_h4_raw)
df_m5_en = StrategyValidator._ensure_smc_columns(df_m5_raw)
StrategyValidator._cache_smc_swings(df_m15_en, 'EURUSD')
print(f'enrichissement SMC: {time.time()-t0:.2f}s, cache={"_smc_swings_EURUSD" in smc.df_cache}')

rng = np.random.default_rng(0)
n = len(df_m15_en)
test_idx = sorted(rng.choice(np.arange(60, n), size=min(200, n - 60), replace=False).tolist())

mismatches = 0
tb_total = 0.0
checked = 0
for i in test_idx:
    t = df_m15_en.index[i]
    p4 = df_h4_en.index.searchsorted(t, side='right')
    p5 = df_m5_en.index.searchsorted(t, side='right')

    # Mode A : live (préfixes bruts, calculate_indicators recalculé à l'appel)
    sigA = smc.get_signal(df_m15_raw.iloc[:i+1], i, {}, 'EURUSD',
                          df_h4=df_h4_raw.iloc[:p4], df_m5=df_m5_raw.iloc[:p5])

    # Mode B : pré-calculé (préfixes enrichis + attrs)
    tb0 = time.time()
    sigB = smc.get_signal(df_m15_en.iloc[:i+1], i, {}, 'EURUSD',
                          df_h4=df_h4_en.iloc[:p4], df_m5=df_m5_en.iloc[:p5])
    tb_total += time.time() - tb0
    checked += 1

    same = (sigA[0] == sigB[0]
            and sigA[1] == sigB[1]
            and sigA[2].get('score_bullish') == sigB[2].get('score_bullish')
            and sigA[2].get('score_bearish') == sigB[2].get('score_bearish'))
    if not same:
        mismatches += 1
        if mismatches <= 8:
            print(f'MISMATCH i={i} t={t}:')
            print(f'  A={sigA[0]} conf={sigA[1]} bull={sigA[2].get("score_bullish")} bear={sigA[2].get("score_bearish")} reason={sigA[2].get("reason", sigA[2].get("blocked_reason", ""))}')
            print(f'  B={sigB[0]} conf={sigB[1]} bull={sigB[2].get("score_bullish")} bear={sigB[2].get("score_bearish")} reason={sigB[2].get("reason", sigB[2].get("blocked_reason", ""))}')

print(f'\n{checked} positions testées, {mismatches} mismatches')
print(f'temps moyen mode B: {tb_total/max(checked,1)*1000:.2f} ms/appel')
print('EQUIVALENCE OK' if mismatches == 0 else 'EQUIVALENCE FAILED')

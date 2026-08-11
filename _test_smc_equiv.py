import importlib.util, sys
import pandas as pd, numpy as np

sys.path.insert(0, '/app')

spec = importlib.util.spec_from_file_location('old_mod', '/tmp/old_calculate_indicators.py')
old_mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(old_mod)
import FTMO_SMC_ICT_BEST as new_mod

rng = np.random.default_rng(42)
def make_df(n):
    if n == 0:
        return pd.DataFrame({'open': [], 'high': [], 'low': [], 'close': []})
    base = 1.10 + np.cumsum(rng.normal(0, 0.0008, n))
    o = base + rng.normal(0, 0.0002, n)
    cl = base + rng.normal(0, 0.0002, n)
    hi = np.maximum(o, cl) + np.abs(rng.normal(0, 0.0003, n))
    lo = np.minimum(o, cl) - np.abs(rng.normal(0, 0.0003, n))
    idx = pd.date_range('2023-01-01', periods=n, freq='15min')
    return pd.DataFrame({'open': o, 'high': hi, 'low': lo, 'close': cl}, index=idx)

cols = ['ma_fast', 'ma_slow', 'atr', 'swing_high', 'swing_low', 'swing_high_price', 'swing_low_price',
        'ob_bullish', 'ob_bearish', 'bos_bullish', 'bos_bearish', 'bos_bullish_price', 'bos_bearish_price',
        'choch_bullish', 'choch_bearish', 'choch_bullish_price', 'choch_bearish_price', 'liq_high', 'liq_low']

def eq(av, bv):
    av = np.asarray(av); bv = np.asarray(bv)
    if av.dtype == bool or bv.dtype == bool:
        return bool((av.astype(bool) == bv.astype(bool)).all())
    af = pd.Series(av).astype(float).to_numpy(); bf = pd.Series(bv).astype(float).to_numpy()
    return bool(((af == bf) | (np.isnan(af) & np.isnan(bf))).all())

fails = 0
for n in [0, 1, 5, 10, 20, 100, 300, 517, 2000, 5000]:
    df = make_df(n)
    a = old_mod.calculate_indicators(df)
    b = new_mod.calculate_indicators(df)
    bad = [col for col in cols if not eq(a[col].to_numpy(), b[col].to_numpy())]
    if bad:
        fails += 1
        print(f'MISMATCH n={n} cols={bad}')
        for col in bad:
            af = a[col].to_numpy(); bf = b[col].to_numpy()
            if af.dtype != bool:
                af = pd.Series(af).astype(float).to_numpy(); bf = pd.Series(bf).astype(float).to_numpy()
            d = np.nonzero(~((af == bf) | ((af != af) & (bf != bf))))[0]
            print(f'  {col}: first diffs at {d[:5]}, old={af[d[:5]] if len(d) else []}, new={bf[d[:5]] if len(d) else []}')
    else:
        print(f'OK n={n}')
print('ALL EQUAL' if fails == 0 else f'{fails} FAILURES')

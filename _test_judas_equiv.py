import sys, time, types, random
sys.path.insert(0, '/app')
import numpy as np

from strategy_validation.data_loader import CSVDataLoader
from strategy_validation.validator import StrategyValidator
from strategies.strategy_factory import StrategyFactory
import strategies.implementations.ict_killzone_judas_strategy as new_mod

# --- Charger l'ancienne version (HEAD) comme module isole ---
src = open('/tmp/_old_judas_ref.py').read()
old_mod = types.ModuleType('old_judas_ref')
old_mod.__package__ = 'strategies.implementations'
exec(compile(src, 'old_judas_ref', 'exec'), old_mod.__dict__)
# Le decorateur @register de l'ancienne version a ecrase le registre : restaurer
StrategyFactory._strategy_registry['ICT_KILLZONE_JUDAS'] = new_mod.ICTKillzoneJudasStrategy

NewCls = new_mod.ICTKillzoneJudasStrategy
OldCls = old_mod.ICTKillzoneJudasStrategy
print('new module:', NewCls.__module__, '| old charge OK:', OldCls is not NewCls)

loader = CSVDataLoader()
df_m15 = StrategyValidator._ensure_indicator_columns(loader.load('EURUSD', 'M15'))
df_h4 = StrategyValidator._ensure_indicator_columns(loader.load('EURUSD', 'H4'))
df_m5 = StrategyValidator._ensure_indicator_columns(loader.load('EURUSD', 'M5'))

p4 = df_h4.index.searchsorted(df_m15.index, side='right')
p5 = df_m5.index.searchsorted(df_m15.index, side='right')
n = len(df_m15)

new_strat = NewCls(symbol='EURUSD', timeframe=15, parameters={'risk_per_trade': 1.0})
old_strat = OldCls(symbol='EURUSD', timeframe=15, parameters={'risk_per_trade': 1.0})

def norm(sig):
    d = {}
    d['signal'] = getattr(sig.signal, 'value', str(sig.signal))
    d['confidence'] = float(getattr(sig, 'confidence', 0.0) or 0.0)
    for f in ('entry_price', 'stop_loss', 'take_profit'):
        v = getattr(sig, f, None)
        d[f] = None if v is None else float(v)
    d['reasons'] = list(getattr(sig, 'reasons', []) or [])
    md = getattr(sig, 'metadata', {}) or {}
    d['metadata'] = {k: (float(v) if isinstance(v, (int, float, np.floating)) and not isinstance(v, bool) else v)
                     for k, v in md.items()}
    return d

def call(strat, k):
    return strat.analyze(df=df_m15.iloc[:k+1], index=k, indicators={},
                         df_h4=df_h4.iloc[:p4[k]], df_m5=df_m5.iloc[:p5[k]])

mismatches = 0
compared = 0

def compare(k):
    global mismatches, compared
    a = norm(call(new_strat, k))
    b = norm(call(old_strat, k))
    compared += 1
    if a != b:
        mismatches += 1
        if mismatches <= 5:
            print(f'MISMATCH barre {k} ({df_m15.index[k]})')
            for key in a:
                if a[key] != b[key]:
                    print(f'  {key}: new={a[key]!r}  old={b[key]!r}')

# 1) Nouvelle version sur TOUT l'historique -> positions signaux + timing
t0 = time.time()
signal_bars = []
cur = None
for k in range(200, n):
    t = df_m15.index[k]
    d = t.date()
    if d != cur:
        StrategyFactory.reset_strategy_daily_state()
        cur = d
    s = call(new_strat, k)
    if getattr(s.signal, 'value', str(s.signal)) != 'HOLD':
        signal_bars.append(k)
dt_new = time.time() - t0
print(f'NEW full run: {dt_new:.1f}s pour {n-200} barres | signaux: {len(signal_bars)}')

# 2) Chunk contigu ancien (200..12000) : old encore rapide sur petites tranches
t0 = time.time()
cur = None
for k in range(200, 12000):
    t = df_m15.index[k]
    d = t.date()
    if d != cur:
        StrategyFactory.reset_strategy_daily_state()
        cur = d
    compare(k)
print(f'chunk 200-12000 compare en {time.time()-t0:.1f}s')

# 3) Echantillon aleatoire sur le reste
random.seed(42)
sample = sorted(random.sample(range(12000, n), 700))
t0 = time.time()
for k in sample:
    StrategyFactory.reset_strategy_daily_state()
    compare(k)
print(f'700 aleatoires compares en {time.time()-t0:.1f}s')

# 4) Toutes les barres a signal
for k in signal_bars:
    StrategyFactory.reset_strategy_daily_state()
    compare(k)
print(f'{len(signal_bars)} barres a signal comparees')

print(f'\\n=== RESULTAT: {compared} comparaisons, {mismatches} mismatches ===')

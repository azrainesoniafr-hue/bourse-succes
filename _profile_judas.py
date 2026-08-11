import sys, time, cProfile, pstats, io
sys.path.insert(0, '/app')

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
print('m5 cols atr?', 'atr' in df_m5.columns, '| h4 ema_50?', 'ema_50' in df_h4.columns)

strat = StrategyFactory.create(strategy_name='ICT_KILLZONE_JUDAS', symbol='EURUSD',
                               timeframe=15, parameters={'risk_per_trade': 1.0})

n = len(df_m15)
start0 = 200
cur_day = None

# Trouver ~4000 barres en kill zone (meme logique que la strategie)
from datetime import datetime
try:
    from zoneinfo import ZoneInfo
    ny_tz = ZoneInfo('America/New_York')
except Exception:
    ny_tz = None

kz_hours = [(19, 21), (2, 5), (8, 11), (11, 13)]
def in_kz(ts):
    ny = ts.tz_convert(ny_tz)
    h = ny.hour
    return any(a <= h < b for a, b in kz_hours)

idx_ny = df_m15.index.tz_convert(ny_tz)
hours = idx_ny.hour
import numpy as np
kz_mask = np.zeros(n, dtype=bool)
for a, b in kz_hours:
    kz_mask |= (hours.values >= a) & (hours.values < b)
print(f'barres en KZ: {kz_mask.sum()} / {n} ({kz_mask.mean()*100:.1f}%)')

# Echantillon: 3000 premieres barres en KZ apres warmup
kz_positions = np.flatnonzero(kz_mask)
kz_positions = kz_positions[kz_positions >= start0][:3000]

# positions m5/h4 pre-calculees (pointeurs monotones comme le validator)
p4 = df_h4.index.searchsorted(df_m15.index, side='right')
p5 = df_m5.index.searchsorted(df_m15.index, side='right')

def run():
    cur = None
    for k in kz_positions:
        t = df_m15.index[k]
        d = t.date()
        if d != cur:
            StrategyFactory.reset_strategy_daily_state()
            cur = d
        strat.analyze(df=df_m15.iloc[:k+1], index=k, indicators={},
                      df_h4=df_h4.iloc[:p4[k]], df_m5=df_m5.iloc[:p5[k]])

# Warmup
for k in kz_positions[:50]:
    t = df_m15.index[k]
    strat.analyze(df=df_m15.iloc[:k+1], index=k, indicators={},
                  df_h4=df_h4.iloc[:p4[k]], df_m5=df_m5.iloc[:p5[k]])

t0 = time.time()
run()
dt = time.time() - t0
print(f'3000 barres KZ: {dt:.1f}s ({dt/3000*1000:.2f} ms/appel)')

pr = cProfile.Profile()
pr.enable()
run()
pr.disable()
s = io.StringIO()
ps = pstats.Stats(pr, stream=s).sort_stats('cumulative')
ps.print_stats(28)
print(s.getvalue())

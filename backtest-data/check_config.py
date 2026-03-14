import sys
sys.path.insert(0, '..')
from FTMO_SMC_ICT_BEST import SYMBOL_CONFIGS

cfg = SYMBOL_CONFIGS.get('GBPJPY', {})
print('GBPJPY Config:')
print('  RR ratio:', cfg.get('rr_ratio'))
print('  SL type:', cfg.get('sl_type'))
print('  SL buffer:', cfg.get('sl_buffer'))

# Trade analysis
entry = 211.334
sl = 211.093
tp = 211.655

sl_dist = entry - sl
tp_dist = tp - entry
actual_rr = tp_dist / sl_dist

print()
print('Trade Analysis:')
print('  SL dist:', round(sl_dist, 3))
print('  TP dist:', round(tp_dist, 3))
print('  Actual RR:', round(actual_rr, 2))
print('  Expected RR:', cfg.get('rr_ratio'))

# What TP should be with correct RR
correct_tp = entry + (sl_dist * cfg.get('rr_ratio', 2.5))
print()
print('Correct TP should be:', round(correct_tp, 3))

import json
from datetime import datetime
from collections import Counter

bt = json.load(open('backtest-data/walkforward_eurusd_dec2025_20260511_000742.json'))
trades = bt['trades']

durations = []
days = []
for t in trades:
    entry = datetime.strptime(str(t['entry_time']), '%Y-%m-%d %H:%M:%S')
    exit_ = datetime.strptime(str(t['exit_time']), '%Y-%m-%d %H:%M:%S')
    durations.append((exit_ - entry).total_seconds() / 60)
    days.append(entry.strftime('%Y-%m-%d'))

avg_dur = sum(durations) / len(durations)
max_dur = max(durations)
print('Trade DURATIONS:')
print('  Avg: ' + str(round(avg_dur)) + ' min (' + str(round(avg_dur/60, 1)) + ' h)')
print('  Max: ' + str(round(max_dur)) + ' min (' + str(round(max_dur/60, 1)) + ' h)')
print('  Min: ' + str(round(min(durations))) + ' min')
print()
print('  215 trades / 31 days = ' + str(round(215/31, 1)) + ' trades/day')

day_counts = Counter(days)
max_day = max(day_counts.values())
over_5 = sum(1 for c in day_counts.values() if c > 5)
print()
print('  Max trades in ONE day: ' + str(max_day))
print('  Days with >5 trades: ' + str(over_5))
print()

print('OVERLAP CHECK (2 trades simultaneously on EURUSD):')
overlaps = 0
overlap_days = []
for i in range(len(trades) - 1):
    entry = datetime.strptime(str(trades[i]['entry_time']), '%Y-%m-%d %H:%M:%S')
    exit_ = datetime.strptime(str(trades[i]['exit_time']), '%Y-%m-%d %H:%M:%S')
    next_entry = datetime.strptime(str(trades[i+1]['entry_time']), '%Y-%m-%d %H:%M:%S')
    if next_entry < exit_:
        overlaps += 1
        overlap_days.append(entry.strftime('%Y-%m-%d'))
        if overlaps <= 3:
            print('  OVERLAP ' + str(overlaps) + ': ' + str(trades[i]['type']) + ' ' + str(trades[i]['entry_time']) + ' -> ' + str(trades[i]['exit_time']))
            print('           || ' + str(trades[i+1]['type']) + ' ' + str(trades[i+1]['entry_time']))

print('  Total overlaps: ' + str(overlaps))

overlap_day_counts = Counter(overlap_days)
print()
print('Days with OVERLAPS: ' + str(len(overlap_day_counts)))
if overlap_day_counts:
    print('  Worst day: ' + str(max(overlap_day_counts.values())) + ' overlapping trades')

print()
print('=== ROOT CAUSE ANALYSIS ===')
print('If overlaps > 0 => multiple EURUSD positions simultaneously')
print('If max_day > 1 => multiple trades per day')
print()
print('PROBLEM: With 1 position max per symbol, each trade')
print('must fully close before next one opens.')
print('If avg duration is only X minutes and we have 215 trades:')
print('=> Total time = ' + str(round(sum(durations)/60)) + ' hours')
print('=> ' + str(round(sum(durations)/60)) + 'h / 24h/day = ' + str(round(sum(durations)/60/24, 1)) + ' days of coverage')
print('=> Only ' + str(round(31 - sum(durations)/60/24, 0)) + ' idle days')
print()
print('=> ' + str(overlaps) + ' overlaps means ' + str(overlaps) + ' trades opened before previous closed')
print('=> This is IMPOSSIBLE in live with 1-position-max rule')
print('=> The backtest is WRONG - it allows overlapping trades')

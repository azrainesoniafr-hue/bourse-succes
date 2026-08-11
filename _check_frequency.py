import json
from datetime import datetime
from collections import Counter

bt = json.load(open('backtest-data/walkforward_eurusd_dec2025_20260511_000742.json'))
trades = bt['trades']

print('=== TRADE FREQUENCY ANALYSIS ===')
print('Total trades: ' + str(len(trades)))
print()

# Durations
durations = []
for t in trades:
    entry = datetime.strptime(str(t['entry_time']), '%Y-%m-%d %H:%M:%S')
    exit_ = datetime.strptime(str(t['exit_time']), '%Y-%m-%d %H:%M:%S')
    durations.append((exit_ - entry).total_seconds() / 3600)  # hours

avg_dur_h = sum(durations) / len(durations)
print('Avg trade duration: ' + str(round(avg_dur_h, 1)) + ' hours')
print('Total trade hours: ' + str(round(sum(durations), 0)) + ' h / 744h available = ' + str(round(sum(durations)/744*100, 0)) + '% used')
print()

# Time between consecutive trades
time_between = []
for i in range(1, len(trades)):
    prev_exit = datetime.strptime(str(trades[i-1]['exit_time']), '%Y-%m-%d %H:%M:%S')
    curr_entry = datetime.strptime(str(trades[i]['entry_time']), '%Y-%m-%d %H:%M:%S')
    gap = (curr_entry - prev_exit).total_seconds() / 3600
    time_between.append(gap)

avg_gap = sum(time_between) / len(time_between)
print('Avg TIME between trade exit and next entry: ' + str(round(avg_gap, 1)) + ' hours')
print()

# How many hours were the market actually generating signals?
print('=== 1-POSITION-MAX REALITY CHECK ===')
print('With 1 position max per symbol:')
print('  Time used by trades: ' + str(round(sum(durations), 0)) + ' hours')
print('  Idle time: ' + str(round(744 - sum(durations), 0)) + ' hours')
print()
print('  Trades/day possible: ' + str(len(trades)) + ' / 31 = ' + str(round(len(trades)/31, 1)) + ' trades/day')
print()

# What does the strategy DO when no position is open?
# It generates HOLD signals (1125 HOLD signals out of 2881)
print('  215 BUY+SELL signals executed')
print('  1125 HOLD signals not executed (no position available?)')
print('  807 BUY + 949 SELL total signals = 1756 BUY+SELL')
print('  Of those: 215 executed, 1541 not executed (signal_executed=False)')
print()
print('=== THE REAL PROBLEM ===')
print('In live trading with 1-position-max:')
print('  - A BUY signal arrives, position opens')
print('  - 15 min later TP hits, position closes')
print('  - 30 min later a new BUY signal arrives')
print('  - Position reopens')
print()
print('=> But in the backtest, each NEW signal gets executed as a NEW trade')
print('=> Even if the previous position JUST closed')
print('=> This means the strategy generates ALMOST ONE SIGNAL PER TRADE EXIT')
print()
print('=> With 215 trades and 1756 BUY+SELL signals generated:')
print('=> Only 215/1756 = ' + str(round(215/1756*100, 1)) + '% of signals become trades')
print('=> That IS realistic for 1-position-max rule')
print()
print('=> BUT: if we had 7 different symbols, each generating 7 trades/day:')
print('=> Total: 49 trades/day = 1470/month')
print('=> FTMO max: 3 trades/day per symbol, 8/day total, 2 simultaneous max')
print()
print('=== FREQUENCY VERDICT ===')
print('7 trades/day on EURUSD = ALREADY TOO HIGH')
print('Realistic with 1-pos-max: 2-3 trades/day on a single pair')
print('With 4 pairs: 8-12 trades/day total (hits FTMO 8/day limit)')
print()
print('=== THE FIX NEEDED ===')
print('Add a MINIMUM GAP between trades:')
print('  - No new trade within 60 min of previous close (anti-overtrading)')
print('  - Or: limit signals to 1 per 2 hours regardless of position state')
print('  - This would reduce trades from 215 to ~30-50')
print('  - Expected return: 215 * $296 * (50/215) = ~$29,000')
print('  - Expected return %: +29% instead of +63%')

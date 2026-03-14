import json
from collections import defaultdict
from datetime import datetime

with open('SMC_ICT_BEST_backtest_20251224_184500.json', 'r', encoding='utf-8') as f:
    data = json.load(f)

all_trades = []
for key, symbol_data in data.items():
    symbol = key.split('_')[0]
    for trade in symbol_data.get('trades', []):
        trade['symbol'] = symbol
        all_trades.append(trade)

print('='*65)
print('PERFORMANCES PAR MOIS (Juillet - Decembre 2025)')
print('='*65)
print(f"{'MOIS':<12} {'TRADES':>6} {'WINS':>5} {'WR':>7} {'P/L':>12} {'CUMUL':>12}")
print('-'*65)

month_stats = defaultdict(lambda: {'wins': 0, 'losses': 0, 'pnl': 0})
for t in all_trades:
    month = datetime.fromisoformat(t['entry_time'].replace('Z','')).strftime('%Y-%m')
    if t['profit'] > 0:
        month_stats[month]['wins'] += 1
    else:
        month_stats[month]['losses'] += 1
    month_stats[month]['pnl'] += t['profit']

month_names = {'07': 'Juillet', '08': 'Aout', '09': 'Septembre', '10': 'Octobre', '11': 'Novembre', '12': 'Decembre'}

cumul = 0
for m in sorted(month_stats.keys()):
    s = month_stats[m]
    total = s['wins'] + s['losses']
    wr = s['wins']/total*100 if total > 0 else 0
    cumul += s['pnl']
    month_num = m.split('-')[1]
    month_name = month_names.get(month_num, m)
    status = "TOP" if wr >= 40 else ("OK" if wr >= 33 else "!")
    print(f"{month_name:<12} {total:>6} {s['wins']:>5} {wr:>6.1f}% ${s['pnl']:>+10,.0f} ${cumul:>+10,.0f} {status}")

print('-'*65)
print(f"{'TOTAL':<12} {len(all_trades):>6} {sum(s['wins'] for s in month_stats.values()):>5} {sum(s['wins'] for s in month_stats.values())/len(all_trades)*100:>6.1f}% ${sum(s['pnl'] for s in month_stats.values()):>+10,.0f}")
print('='*65)

# Detail par symbole par mois
print()
print('='*65)
print('DETAIL PAR SYMBOLE ET PAR MOIS')
print('='*65)

symbol_month = defaultdict(lambda: defaultdict(lambda: {'wins': 0, 'losses': 0, 'pnl': 0}))
for t in all_trades:
    month = datetime.fromisoformat(t['entry_time'].replace('Z','')).strftime('%Y-%m')
    symbol_month[t['symbol']][month]['pnl'] += t['profit']
    if t['profit'] > 0:
        symbol_month[t['symbol']][month]['wins'] += 1
    else:
        symbol_month[t['symbol']][month]['losses'] += 1

for symbol in ['XAUUSD', 'EURJPY', 'GBPJPY', 'EURUSD']:
    if symbol not in symbol_month:
        continue
    print(f'\n{symbol}:')
    print(f"  {'Mois':<12} {'Trades':>6} {'WR':>7} {'P/L':>12}")
    print(f"  {'-'*40}")
    for m in sorted(symbol_month[symbol].keys()):
        s = symbol_month[symbol][m]
        total = s['wins'] + s['losses']
        wr = s['wins']/total*100 if total > 0 else 0
        month_num = m.split('-')[1]
        month_name = month_names.get(month_num, m)
        print(f"  {month_name:<12} {total:>6} {wr:>6.1f}% ${s['pnl']:>+10,.0f}")

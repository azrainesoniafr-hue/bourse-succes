import json
import sys
sys.stdout.reconfigure(encoding='utf-8')

with open('ADVANCED_backtest_20251224_225446.json', 'r', encoding='utf-8') as f:
    data = json.load(f)

xau = data['XAUUSD']['trades']
dec_trades = [t for t in xau if '2025-12' in t.get('entry_time', '')]

print('TRADES XAUUSD DECEMBRE:')
print('='*80)
for t in dec_trades:
    entry = t['entry_price']
    sl = t['sl']
    tp = t['tp']
    size = t['size']
    profit = t['profit']
    result = t['result']
    
    sl_pips = abs(entry - sl) / 0.01
    tp_pips = abs(tp - entry) / 0.01
    rr = tp_pips / sl_pips if sl_pips > 0 else 0
    
    print(f"Entry: {entry:.2f} | SL: {sl:.2f} | TP: {tp:.2f}")
    print(f"Size: {size} lots | SL pips: {sl_pips:.0f} | TP pips: {tp_pips:.0f} | RR: {rr:.1f}")
    print(f"Profit: ${profit:+,.2f} | Result: {result}")
    print('-'*80)

print()
print('EXPLICATION DU CALCUL:')
print('='*80)
print('- RISK_PER_TRADE = 1% du capital')
print('- En decembre, capital ~ $120,000 donc risk = $1,200')
print('- Pip Value XAUUSD = $1 par pip par lot')
print('- RR minimum = 2.5')
print('- Profit = risk * RR = 1200 * 2.5 = $3,000 environ')
print()
print('Le capital augmente au fil du backtest (compound),')
print('donc les profits par trade augmentent aussi!')

#!/usr/bin/env python
# -*- coding: utf-8 -*-
import json
import sys
sys.stdout.reconfigure(encoding='utf-8')

with open('ADVANCED_backtest_20251224_225446.json', 'r', encoding='utf-8') as f:
    data = json.load(f)

print('='*60)
print('BACKTEST DECEMBRE 2025 UNIQUEMENT')
print('='*60)

total_trades = 0
total_wins = 0
total_profit = 0

for symbol, res in data.items():
    if 'trades' not in res:
        continue
    
    dec_trades = [t for t in res['trades'] if '2025-12' in t.get('entry_time', '')]
    if not dec_trades:
        print(f"{symbol:8}: 0 trades")
        continue
    
    wins = len([t for t in dec_trades if t['profit'] > 0])
    profit = sum(t['profit'] for t in dec_trades)
    wr = wins / len(dec_trades) * 100 if dec_trades else 0
    
    status = 'OK' if profit > 0 else '!'
    print(f"{symbol:8}: {len(dec_trades):3} trades, WR={wr:5.1f}%, P/L=${profit:+10,.2f} {status}")
    
    total_trades += len(dec_trades)
    total_wins += wins
    total_profit += profit

print('-'*60)
overall_wr = total_wins / total_trades * 100 if total_trades > 0 else 0
print(f"TOTAL   : {total_trades:3} trades, WR={overall_wr:5.1f}%, P/L=${total_profit:+10,.2f}")
print(f"\nRendement Decembre: {total_profit/1000:+.1f}%")

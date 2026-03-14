#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Analyse détaillée par symbole pour optimisation
"""
import json
import sys
from collections import defaultdict
from datetime import datetime

sys.stdout.reconfigure(encoding='utf-8')

# Charger le dernier backtest
with open('ALL_SYMBOLS_backtest_20251224_213834.json', 'r', encoding='utf-8') as f:
    data = json.load(f)

print("="*80)
print("ANALYSE DETAILLEE PAR SYMBOLE POUR OPTIMISATION")
print("="*80)

for symbol, symbol_data in data.items():
    if 'trades' not in symbol_data or len(symbol_data['trades']) == 0:
        continue
    
    trades = symbol_data['trades']
    
    print(f"\n{'='*80}")
    print(f"  {symbol} ({symbol_data.get('name', '')})")
    print(f"  Trades: {len(trades)} | WR: {symbol_data.get('win_rate', 0)}% | P/L: ${symbol_data.get('total_profit', 0):+,.2f}")
    print(f"{'='*80}")
    
    # Analyse par HEURE
    hour_stats = defaultdict(lambda: {'trades': 0, 'wins': 0, 'profit': 0})
    for t in trades:
        try:
            entry_time = datetime.fromisoformat(t['entry_time'].replace(' ', 'T'))
            hour = entry_time.hour
            hour_stats[hour]['trades'] += 1
            hour_stats[hour]['profit'] += t.get('profit', 0)
            if t.get('profit', 0) > 0:
                hour_stats[hour]['wins'] += 1
        except:
            pass
    
    print(f"\n  HEURES (meilleures -> pires):")
    sorted_hours = sorted(hour_stats.items(), key=lambda x: x[1]['profit'], reverse=True)
    best_hours = []
    worst_hours = []
    
    for hour, stats in sorted_hours:
        wr = stats['wins'] / stats['trades'] * 100 if stats['trades'] > 0 else 0
        status = "TOP" if stats['profit'] > 500 else ("OK" if stats['profit'] > 0 else "BAD")
        if stats['profit'] > 500:
            best_hours.append(hour)
        elif stats['profit'] < -500:
            worst_hours.append(hour)
        print(f"    {hour:02d}h: {stats['trades']:3} trades, WR={wr:5.1f}%, P/L=${stats['profit']:+8,.0f} {status}")
    
    # Analyse par DIRECTION
    dir_stats = defaultdict(lambda: {'trades': 0, 'wins': 0, 'profit': 0})
    for t in trades:
        signal = t.get('signal', 'UNKNOWN')
        dir_stats[signal]['trades'] += 1
        dir_stats[signal]['profit'] += t.get('profit', 0)
        if t.get('profit', 0) > 0:
            dir_stats[signal]['wins'] += 1
    
    print(f"\n  DIRECTION:")
    best_direction = None
    worst_direction = None
    for direction, stats in dir_stats.items():
        wr = stats['wins'] / stats['trades'] * 100 if stats['trades'] > 0 else 0
        status = "OK" if stats['profit'] > 0 else "BAD"
        print(f"    {direction:6}: {stats['trades']:3} trades, WR={wr:5.1f}%, P/L=${stats['profit']:+10,.0f} {status}")
        if best_direction is None or stats['profit'] > dir_stats[best_direction]['profit']:
            best_direction = direction
        if worst_direction is None or stats['profit'] < dir_stats[worst_direction]['profit']:
            worst_direction = direction
    
    # Analyse par SCORE
    score_stats = defaultdict(lambda: {'trades': 0, 'wins': 0, 'profit': 0})
    for t in trades:
        score = max(t.get('score_bullish', 0), t.get('score_bearish', 0))
        bucket = f"{(score // 3) * 3}-{(score // 3) * 3 + 2}"
        score_stats[bucket]['trades'] += 1
        score_stats[bucket]['profit'] += t.get('profit', 0)
        if t.get('profit', 0) > 0:
            score_stats[bucket]['wins'] += 1
    
    print(f"\n  SCORE (range):")
    best_score_range = None
    for bucket in sorted(score_stats.keys(), key=lambda x: int(x.split('-')[0])):
        stats = score_stats[bucket]
        wr = stats['wins'] / stats['trades'] * 100 if stats['trades'] > 0 else 0
        status = "TOP" if stats['profit'] > 500 else ("OK" if stats['profit'] > 0 else "BAD")
        print(f"    Score {bucket}: {stats['trades']:3} trades, WR={wr:5.1f}%, P/L=${stats['profit']:+8,.0f} {status}")
        if stats['profit'] > 0 and (best_score_range is None or stats['profit'] > score_stats[best_score_range]['profit']):
            best_score_range = bucket
    
    # Analyse par HTF ZONE
    zone_stats = defaultdict(lambda: {'trades': 0, 'wins': 0, 'profit': 0})
    for t in trades:
        zone = t.get('htf_analysis', {}).get('zone', 'UNKNOWN')
        zone_stats[zone]['trades'] += 1
        zone_stats[zone]['profit'] += t.get('profit', 0)
        if t.get('profit', 0) > 0:
            zone_stats[zone]['wins'] += 1
    
    print(f"\n  HTF ZONE:")
    for zone, stats in sorted(zone_stats.items(), key=lambda x: x[1]['profit'], reverse=True):
        wr = stats['wins'] / stats['trades'] * 100 if stats['trades'] > 0 else 0
        status = "TOP" if stats['profit'] > 500 else ("OK" if stats['profit'] > 0 else "BAD")
        print(f"    {zone:15}: {stats['trades']:3} trades, WR={wr:5.1f}%, P/L=${stats['profit']:+8,.0f} {status}")
    
    # RECOMMANDATIONS
    print(f"\n  >>> RECOMMANDATIONS {symbol}:")
    print(f"      Heures TOP: {best_hours}")
    print(f"      Heures BAD: {worst_hours}")
    print(f"      Direction: {best_direction} only" if dir_stats[worst_direction]['profit'] < -2000 else f"      Direction: Les deux OK")
    if best_score_range:
        min_score = int(best_score_range.split('-')[0])
        print(f"      Min Score: {min_score}")

print("\n" + "="*80)
print("FIN ANALYSE")
print("="*80)

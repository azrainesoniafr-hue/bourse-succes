#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Analyse approfondie des symboles perdants pour trouver des patterns gagnants
"""
import json
import sys
from collections import defaultdict
from datetime import datetime
sys.stdout.reconfigure(encoding='utf-8')

with open('MT5_FTMO_backtest_20251224_232553.json', 'r', encoding='utf-8') as f:
    data = json.load(f)

losing_symbols = ['US100', 'US500', 'EURUSD', 'GBPUSD']

print("="*90)
print("ANALYSE APPROFONDIE - SYMBOLES PERDANTS")
print("Objectif: Trouver les conditions EXACTES pour être rentable")
print("="*90)

for symbol in losing_symbols:
    if symbol not in data or 'trades' not in data[symbol]:
        continue
    
    res = data[symbol]
    trades = res['trades']
    
    print(f"\n{'='*90}")
    print(f"  {symbol} ({res.get('name', '')}) - Total: ${res.get('total_profit', 0):+,.0f}")
    print(f"{'='*90}")
    
    # Analyser chaque combinaison HEURE + ZONE + DIRECTION
    combos = defaultdict(lambda: {'trades': 0, 'wins': 0, 'profit': 0, 'details': []})
    
    for t in trades:
        try:
            entry_time = datetime.fromisoformat(str(t['entry_time']).replace(' ', 'T'))
            hour = entry_time.hour
            zone = t.get('htf_analysis', {}).get('zone', 'UNKNOWN')
            direction = t.get('signal', 'UNKNOWN')
            profit = t.get('profit', 0)
            
            key = f"{direction}_{hour:02d}h_{zone}"
            combos[key]['trades'] += 1
            combos[key]['profit'] += profit
            if profit > 0:
                combos[key]['wins'] += 1
            combos[key]['details'].append({
                'hour': hour,
                'zone': zone,
                'direction': direction,
                'profit': profit
            })
        except:
            pass
    
    # Trouver les combos rentables
    print(f"\n  COMBINAISONS RENTABLES (Heure + Zone + Direction):")
    print(f"  " + "-"*80)
    
    profitable_combos = []
    for key, stats in sorted(combos.items(), key=lambda x: x[1]['profit'], reverse=True):
        if stats['trades'] >= 2 and stats['profit'] > 0:
            wr = stats['wins'] / stats['trades'] * 100
            profitable_combos.append({
                'key': key,
                'trades': stats['trades'],
                'wins': stats['wins'],
                'wr': wr,
                'profit': stats['profit']
            })
            print(f"    {key:35}: {stats['trades']:2} trades, WR={wr:5.1f}%, P/L=${stats['profit']:+8,.0f} [OK]")
    
    # Analyser par jour de la semaine
    day_stats = defaultdict(lambda: {'trades': 0, 'wins': 0, 'profit': 0})
    for t in trades:
        try:
            entry_time = datetime.fromisoformat(str(t['entry_time']).replace(' ', 'T'))
            day = entry_time.weekday()
            day_stats[day]['trades'] += 1
            day_stats[day]['profit'] += t.get('profit', 0)
            if t.get('profit', 0) > 0:
                day_stats[day]['wins'] += 1
        except:
            pass
    
    print(f"\n  PAR JOUR DE LA SEMAINE:")
    days = ['Lundi', 'Mardi', 'Mercredi', 'Jeudi', 'Vendredi', 'Samedi', 'Dimanche']
    good_days = []
    for day in range(7):
        if day in day_stats and day_stats[day]['trades'] >= 2:
            stats = day_stats[day]
            wr = stats['wins'] / stats['trades'] * 100
            status = "[OK]" if stats['profit'] > 0 else "[BAD]"
            if stats['profit'] > 0:
                good_days.append(day)
            print(f"    {days[day]:10}: {stats['trades']:2} trades, WR={wr:5.1f}%, P/L=${stats['profit']:+8,.0f} {status}")
    
    # Analyser par score
    score_stats = defaultdict(lambda: {'trades': 0, 'wins': 0, 'profit': 0})
    for t in trades:
        direction = t.get('signal', 'BUY')
        if direction == 'BUY':
            score = t.get('score_bullish', 0)
        else:
            score = t.get('score_bearish', 0)
        bucket = f"{score}"
        score_stats[bucket]['trades'] += 1
        score_stats[bucket]['profit'] += t.get('profit', 0)
        if t.get('profit', 0) > 0:
            score_stats[bucket]['wins'] += 1
    
    print(f"\n  PAR SCORE:")
    good_scores = []
    for score in sorted(score_stats.keys(), key=lambda x: int(x)):
        stats = score_stats[score]
        if stats['trades'] >= 2:
            wr = stats['wins'] / stats['trades'] * 100
            status = "[OK]" if stats['profit'] > 0 else "[BAD]"
            if stats['profit'] > 0:
                good_scores.append(int(score))
            print(f"    Score {score:2}: {stats['trades']:2} trades, WR={wr:5.1f}%, P/L=${stats['profit']:+8,.0f} {status}")
    
    # Générer la config recommandée
    print(f"\n  >>> RECOMMANDATION {symbol}:")
    if profitable_combos:
        # Extraire heures, zones, directions des combos rentables
        good_hours_buy = set()
        good_hours_sell = set()
        good_zones_buy = set()
        good_zones_sell = set()
        
        for combo in profitable_combos:
            parts = combo['key'].split('_')
            direction = parts[0]
            hour = int(parts[1].replace('h', ''))
            zone = parts[2]
            
            if direction == 'BUY':
                good_hours_buy.add(hour)
                good_zones_buy.add(zone)
            else:
                good_hours_sell.add(hour)
                good_zones_sell.add(zone)
        
        if good_hours_buy:
            print(f"      BUY: heures={sorted(good_hours_buy)}, zones={list(good_zones_buy)}, jours={good_days}, scores={good_scores}")
        if good_hours_sell:
            print(f"      SELL: heures={sorted(good_hours_sell)}, zones={list(good_zones_sell)}, jours={good_days}, scores={good_scores}")
        
        # Calculer profit potentiel avec ces filtres
        potential_profit = sum(c['profit'] for c in profitable_combos)
        print(f"      Profit potentiel avec filtres: ${potential_profit:+,.0f}")
    else:
        print(f"      AUCUNE combinaison rentable trouvée - DESACTIVER ce symbole")

print("\n" + "="*90)

#!/usr/bin/env python
# -*- coding: utf-8 -*-
import json
import sys
from collections import defaultdict
from datetime import datetime
sys.stdout.reconfigure(encoding='utf-8')

with open('MT5_FTMO_backtest_20251224_232553.json', 'r', encoding='utf-8') as f:
    data = json.load(f)

print("="*80)
print("ANALYSE MT5 FTMO - OPTIMISATION PAR SYMBOLE")
print("="*80)

for symbol, res in data.items():
    if 'trades' not in res or len(res['trades']) == 0:
        continue
    
    trades = res['trades']
    total_profit = res.get('total_profit', 0)
    
    print(f"\n{'='*80}")
    print(f"  {symbol} ({res.get('name', '')}) - P/L: ${total_profit:+,.0f}")
    print(f"{'='*80}")
    
    # Séparer BUY et SELL
    buy_trades = [t for t in trades if t.get('signal') == 'BUY']
    sell_trades = [t for t in trades if t.get('signal') == 'SELL']
    
    for direction, dir_trades in [('BUY', buy_trades), ('SELL', sell_trades)]:
        if not dir_trades:
            continue
        
        dir_profit = sum(t.get('profit', 0) for t in dir_trades)
        dir_wins = len([t for t in dir_trades if t.get('profit', 0) > 0])
        dir_wr = dir_wins / len(dir_trades) * 100 if dir_trades else 0
        
        print(f"\n  === {direction} === ({len(dir_trades)} trades, WR={dir_wr:.1f}%, P/L=${dir_profit:+,.0f})")
        
        # Analyse par HEURE
        hour_stats = defaultdict(lambda: {'trades': 0, 'wins': 0, 'profit': 0})
        for t in dir_trades:
            try:
                entry_time = datetime.fromisoformat(str(t['entry_time']).replace(' ', 'T'))
                hour = entry_time.hour
                hour_stats[hour]['trades'] += 1
                hour_stats[hour]['profit'] += t.get('profit', 0)
                if t.get('profit', 0) > 0:
                    hour_stats[hour]['wins'] += 1
            except:
                pass
        
        print(f"      HEURES rentables:")
        good_hours = []
        for hour in sorted(hour_stats.keys()):
            stats = hour_stats[hour]
            if stats['trades'] >= 2:
                wr_h = stats['wins'] / stats['trades'] * 100
                status = "[OK]" if stats['profit'] > 0 else "[BAD]"
                if stats['profit'] > 0:
                    good_hours.append(hour)
                    print(f"        {hour:02d}h: {stats['trades']:2} trades, WR={wr_h:5.1f}%, P/L=${stats['profit']:+8,.0f} {status}")
        
        # Analyse par ZONE
        zone_stats = defaultdict(lambda: {'trades': 0, 'wins': 0, 'profit': 0})
        for t in dir_trades:
            zone = t.get('htf_analysis', {}).get('zone', 'UNKNOWN')
            zone_stats[zone]['trades'] += 1
            zone_stats[zone]['profit'] += t.get('profit', 0)
            if t.get('profit', 0) > 0:
                zone_stats[zone]['wins'] += 1
        
        print(f"      ZONES rentables:")
        good_zones = []
        for zone in ['DEEP_DISCOUNT', 'DISCOUNT', 'EQUILIBRIUM', 'PREMIUM', 'DEEP_PREMIUM']:
            if zone in zone_stats and zone_stats[zone]['trades'] >= 2:
                stats = zone_stats[zone]
                wr_z = stats['wins'] / stats['trades'] * 100
                status = "[OK]" if stats['profit'] > 0 else "[BAD]"
                if stats['profit'] > 0:
                    good_zones.append(zone)
                print(f"        {zone:15}: {stats['trades']:2} trades, WR={wr_z:5.1f}%, P/L=${stats['profit']:+8,.0f} {status}")
        
        print(f"      >>> {direction} heures OK: {good_hours}")
        print(f"      >>> {direction} zones OK: {good_zones}")

print("\n" + "="*80)
print("RECOMMANDATIONS POUR MT5 FTMO")
print("="*80)
print("""
SYMBOLES RENTABLES (garder):
  - XAUUSD: BUY only, excellentes performances
  - GBPJPY: BUY + SELL, très bon WR
  - EURJPY: BUY only, stable

SYMBOLES A DESACTIVER:
  - US100, US500, EURUSD, GBPUSD: perdants sur MT5 FTMO
""")

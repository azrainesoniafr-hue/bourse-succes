#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Analyse détaillée BUY vs SELL pour chaque symbole
Identifier les conditions gagnantes pour chaque direction
"""
import json
import sys
from collections import defaultdict
from datetime import datetime

sys.stdout.reconfigure(encoding='utf-8')

# Charger le premier backtest (avec toutes les directions)
with open('ALL_SYMBOLS_backtest_20251224_213834.json', 'r', encoding='utf-8') as f:
    data = json.load(f)

print("="*90)
print("ANALYSE BUY vs SELL PAR SYMBOLE - CONDITIONS GAGNANTES")
print("="*90)

configs = {}

for symbol, symbol_data in data.items():
    if 'trades' not in symbol_data or len(symbol_data['trades']) == 0:
        continue
    
    trades = symbol_data['trades']
    
    print(f"\n{'='*90}")
    print(f"  {symbol} ({symbol_data.get('name', '')})")
    print(f"{'='*90}")
    
    # Séparer BUY et SELL
    buy_trades = [t for t in trades if t.get('signal') == 'BUY']
    sell_trades = [t for t in trades if t.get('signal') == 'SELL']
    
    config = {
        'symbol': symbol,
        'buy': {'enabled': False, 'hours': [], 'zones': [], 'min_score': 15},
        'sell': {'enabled': False, 'hours': [], 'zones': [], 'min_score': 15}
    }
    
    for direction, dir_trades in [('BUY', buy_trades), ('SELL', sell_trades)]:
        if not dir_trades:
            print(f"\n  {direction}: Aucun trade")
            continue
        
        total_profit = sum(t.get('profit', 0) for t in dir_trades)
        wins = len([t for t in dir_trades if t.get('profit', 0) > 0])
        wr = wins / len(dir_trades) * 100 if dir_trades else 0
        
        print(f"\n  === {direction} === ({len(dir_trades)} trades, WR={wr:.1f}%, P/L=${total_profit:+,.0f})")
        
        # Analyse par HEURE pour cette direction
        hour_stats = defaultdict(lambda: {'trades': 0, 'wins': 0, 'profit': 0})
        for t in dir_trades:
            try:
                entry_time = datetime.fromisoformat(t['entry_time'].replace(' ', 'T'))
                hour = entry_time.hour
                hour_stats[hour]['trades'] += 1
                hour_stats[hour]['profit'] += t.get('profit', 0)
                if t.get('profit', 0) > 0:
                    hour_stats[hour]['wins'] += 1
            except:
                pass
        
        print(f"      HEURES rentables pour {direction}:")
        good_hours = []
        bad_hours = []
        for hour in range(24):
            if hour in hour_stats and hour_stats[hour]['trades'] >= 2:
                stats = hour_stats[hour]
                wr_h = stats['wins'] / stats['trades'] * 100 if stats['trades'] > 0 else 0
                if stats['profit'] > 0:
                    good_hours.append(hour)
                    print(f"        {hour:02d}h: {stats['trades']:2} trades, WR={wr_h:5.1f}%, P/L=${stats['profit']:+8,.0f} [OK]")
                elif stats['profit'] < -500:
                    bad_hours.append(hour)
        
        # Analyse par ZONE pour cette direction
        zone_stats = defaultdict(lambda: {'trades': 0, 'wins': 0, 'profit': 0})
        for t in dir_trades:
            zone = t.get('htf_analysis', {}).get('zone', 'UNKNOWN')
            zone_stats[zone]['trades'] += 1
            zone_stats[zone]['profit'] += t.get('profit', 0)
            if t.get('profit', 0) > 0:
                zone_stats[zone]['wins'] += 1
        
        print(f"      ZONES rentables pour {direction}:")
        good_zones = []
        bad_zones = []
        for zone in ['DEEP_DISCOUNT', 'DISCOUNT', 'EQUILIBRIUM', 'PREMIUM', 'DEEP_PREMIUM']:
            if zone in zone_stats and zone_stats[zone]['trades'] >= 2:
                stats = zone_stats[zone]
                wr_z = stats['wins'] / stats['trades'] * 100 if stats['trades'] > 0 else 0
                status = "[OK]" if stats['profit'] > 0 else "[BAD]"
                print(f"        {zone:15}: {stats['trades']:2} trades, WR={wr_z:5.1f}%, P/L=${stats['profit']:+8,.0f} {status}")
                if stats['profit'] > 0:
                    good_zones.append(zone)
                elif stats['profit'] < -500:
                    bad_zones.append(zone)
        
        # Analyse par SCORE pour cette direction
        score_profit = defaultdict(lambda: {'trades': 0, 'profit': 0})
        for t in dir_trades:
            score = t.get('score_bullish', 0) if direction == 'BUY' else t.get('score_bearish', 0)
            score_profit[score]['trades'] += 1
            score_profit[score]['profit'] += t.get('profit', 0)
        
        best_min_score = 15
        for score in sorted(score_profit.keys()):
            # Trades avec score >= X
            trades_above = sum(s['trades'] for sc, s in score_profit.items() if sc >= score)
            profit_above = sum(s['profit'] for sc, s in score_profit.items() if sc >= score)
            if trades_above >= 5 and profit_above > 0:
                best_min_score = score
                break
        
        # Décider si activer cette direction
        dir_key = direction.lower()
        if total_profit > 0 and len(good_hours) >= 2:
            config[dir_key]['enabled'] = True
            config[dir_key]['hours'] = good_hours
            config[dir_key]['zones'] = good_zones if good_zones else ['DEEP_DISCOUNT', 'DISCOUNT', 'PREMIUM', 'DEEP_PREMIUM']
            config[dir_key]['bad_zones'] = bad_zones
            config[dir_key]['min_score'] = best_min_score
            config[dir_key]['profit'] = total_profit
        elif total_profit < 0 and len(good_hours) >= 2:
            # Direction globalement perdante mais certaines heures sont rentables
            filtered_profit = sum(hour_stats[h]['profit'] for h in good_hours)
            if filtered_profit > 0:
                config[dir_key]['enabled'] = True
                config[dir_key]['hours'] = good_hours
                config[dir_key]['zones'] = good_zones if good_zones else []
                config[dir_key]['bad_zones'] = bad_zones
                config[dir_key]['min_score'] = max(best_min_score, 17)  # Plus strict
                config[dir_key]['profit'] = filtered_profit
                config[dir_key]['filtered'] = True
    
    configs[symbol] = config
    
    print(f"\n  >>> CONFIG RECOMMANDÉE {symbol}:")
    for dir_key in ['buy', 'sell']:
        dir_config = config[dir_key]
        if dir_config['enabled']:
            print(f"      {dir_key.upper()}: heures={dir_config['hours']}, zones={dir_config.get('zones', [])}, min_score={dir_config['min_score']}")
        else:
            print(f"      {dir_key.upper()}: DÉSACTIVÉ")

print("\n" + "="*90)
print("CONFIGS PYTHON GÉNÉRÉES")
print("="*90)

# Générer le code Python
print("\nSYMBOL_CONFIGS = {")
for symbol, config in configs.items():
    print(f"    '{symbol}': {{")
    print(f"        'buy': {{'enabled': {config['buy']['enabled']}, 'hours': {config['buy']['hours']}, 'zones': {config['buy'].get('zones', [])}, 'bad_zones': {config['buy'].get('bad_zones', [])}, 'min_score': {config['buy']['min_score']}}},")
    print(f"        'sell': {{'enabled': {config['sell']['enabled']}, 'hours': {config['sell']['hours']}, 'zones': {config['sell'].get('zones', [])}, 'bad_zones': {config['sell'].get('bad_zones', [])}, 'min_score': {config['sell']['min_score']}}},")
    print(f"    }},")
print("}")

#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Analyse SL/TP/RR US100 vs US500"""

import MetaTrader5 as mt5
import pandas as pd
from datetime import datetime, timedelta

mt5.initialize()

print('='*80)
print('ANALYSE SL/TP/RR - US100 vs US500')
print('='*80)

# Positions actuelles
positions = {
    'US100.cash': {'entry': 25650.55, 'sl': 25612.3, 'tp': 25797.7},
    'US500.cash': {'entry': 6925.08, 'sl': 6920.2, 'tp': 6935.8}
}

for sym, pos in positions.items():
    sl_dist = abs(pos['entry'] - pos['sl'])
    tp_dist = abs(pos['tp'] - pos['entry'])
    rr = tp_dist / sl_dist
    
    # En pourcentage du prix
    sl_pct = sl_dist / pos['entry'] * 100
    tp_pct = tp_dist / pos['entry'] * 100
    
    print(f"\n{sym}:")
    print(f"  Entry: {pos['entry']}")
    print(f"  SL: {pos['sl']} ({sl_dist:.2f} pts = {sl_pct:.3f}%)")
    print(f"  TP: {pos['tp']} ({tp_dist:.2f} pts = {tp_pct:.3f}%)")
    print(f"  RR: {rr:.1f}:1")

# Recuperer historique pour voir quand TP a ete touche
print('\n' + '='*80)
print('HISTORIQUE - Quand le TP a-t-il ete atteint?')
print('='*80)

for sym, pos in positions.items():
    rates = mt5.copy_rates_from_pos(sym, mt5.TIMEFRAME_H1, 0, 500)
    df = pd.DataFrame(rates)
    df['time'] = pd.to_datetime(df['time'], unit='s')
    
    tp = pos['tp']
    
    # Trouver la derniere fois que le prix a atteint le TP
    reached = df[df['high'] >= tp] if tp > pos['entry'] else df[df['low'] <= tp]
    
    if len(reached) > 0:
        last_time = reached.iloc[-1]['time']
        days_ago = (datetime.now() - last_time).days
        print(f"\n{sym}: TP={tp}")
        print(f"  Derniere fois atteint: {last_time}")
        print(f"  Il y a {days_ago} jours")
    else:
        print(f"\n{sym}: TP={tp} JAMAIS atteint dans les 500 dernieres heures")

# ATR pour contexte
print('\n' + '='*80)
print('ATR (volatilite) - Contexte')
print('='*80)

for sym in positions.keys():
    rates = mt5.copy_rates_from_pos(sym, mt5.TIMEFRAME_H1, 0, 100)
    df = pd.DataFrame(rates)
    
    # Calcul ATR simple
    df['tr'] = df['high'] - df['low']
    atr_14 = df['tr'].rolling(14).mean().iloc[-1]
    atr_50 = df['tr'].rolling(50).mean().iloc[-1]
    
    pos = positions[sym]
    sl_dist = abs(pos['entry'] - pos['sl'])
    tp_dist = abs(pos['tp'] - pos['entry'])
    
    print(f"\n{sym}:")
    print(f"  ATR(14): {atr_14:.2f} pts")
    print(f"  ATR(50): {atr_50:.2f} pts")
    print(f"  SL = {sl_dist/atr_14:.1f}x ATR(14)")
    print(f"  TP = {tp_dist/atr_14:.1f}x ATR(14)")

mt5.shutdown()

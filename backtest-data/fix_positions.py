#!/usr/bin/env python
"""Script pour analyser et corriger les positions MT5"""
import os, sys
if os.getenv("DRY_RUN", "true").strip().lower() != "false":
    sys.exit("DRY_RUN=true: this script sends real orders to MT5. Set DRY_RUN=false to run it.")

import sys
sys.stdout.reconfigure(encoding='utf-8')
import MetaTrader5 as mt5
from datetime import datetime
from mt5_credentials import MT5_LOGIN, MT5_PASSWORD, MT5_SERVER

# Arreter le serveur temporairement pour acceder a MT5
import requests
try:
    requests.post('http://localhost:5000/api/live/stop', timeout=2)
except:
    pass

import time
time.sleep(2)

if not mt5.initialize():
    print("MT5 init failed - fermer le serveur d'abord")
    exit()

if not mt5.login(MT5_LOGIN, password=MT5_PASSWORD, server=MT5_SERVER):
    print("Login failed:", mt5.last_error())
    exit()

acc = mt5.account_info()
print("=" * 70)
print("ETAT DU COMPTE")
print("=" * 70)
print(f"Balance: ${acc.balance:.2f}")
print(f"Equity: ${acc.equity:.2f}")
print(f"Profit: ${acc.profit:.2f}")

print()
print("=" * 70)
print("POSITIONS ACTUELLES MT5")
print("=" * 70)

positions = mt5.positions_get()
positions_to_fix = []

if positions:
    for p in positions:
        direction = "BUY" if p.type == 0 else "SELL"
        entry = p.price_open
        sl = p.sl
        tp = p.tp
        current = p.price_current
        
        if direction == "BUY":
            sl_dist = entry - sl if sl > 0 else 0
        else:
            sl_dist = sl - entry if sl > 0 else 0
        
        sl_pct = (sl_dist / entry * 100) if entry > 0 and sl > 0 else 0
        
        problems = []
        if sl == 0:
            problems.append("PAS DE SL")
        elif sl_pct < 0.05:
            problems.append(f"SL trop proche ({sl_pct:.4f}%)")
        
        status = "PROBLEME" if problems else "OK"
        
        print(f"\n[{status}] {p.symbol} {direction} (Ticket: {p.ticket})")
        print(f"   Entry: {entry:.5f} | Current: {current:.5f}")
        print(f"   SL: {sl:.5f} (distance: {sl_pct:.4f}%)")
        print(f"   TP: {tp:.5f}")
        print(f"   Profit: ${p.profit:.2f}")
        
        if problems:
            positions_to_fix.append({
                'ticket': p.ticket,
                'symbol': p.symbol,
                'direction': direction,
                'entry': entry,
                'current': current,
                'sl': sl,
                'tp': tp,
                'volume': p.volume,
                'problems': problems
            })
            for prob in problems:
                print(f"   >>> {prob}")
else:
    print("Aucune position")

print()
print("=" * 70)
print("POSITIONS A CORRIGER")
print("=" * 70)

if positions_to_fix:
    print(f"{len(positions_to_fix)} position(s) a corriger:")
    for pos in positions_to_fix:
        print(f"\n{pos['symbol']} {pos['direction']} Ticket:{pos['ticket']}")
        print(f"   Problemes: {', '.join(pos['problems'])}")
        
        # Calculer nouveau SL a 0.2% minimum
        new_sl_pct = 0.20  # 0.2% de distance minimum
        if pos['direction'] == 'BUY':
            new_sl = pos['current'] * (1 - new_sl_pct/100)
        else:
            new_sl = pos['current'] * (1 + new_sl_pct/100)
        
        print(f"   Nouveau SL suggere: {new_sl:.5f} (0.2% du prix actuel)")
        
        # Modifier la position
        request = {
            "action": mt5.TRADE_ACTION_SLTP,
            "symbol": pos['symbol'],
            "position": pos['ticket'],
            "sl": new_sl,
            "tp": pos['tp']
        }
        
        result = mt5.order_send(request)
        if result and result.retcode == mt5.TRADE_RETCODE_DONE:
            print(f"   >>> SL MODIFIE avec succes!")
        else:
            print(f"   >>> Erreur modification: {result.comment if result else 'No result'}")
else:
    print("Aucune position a corriger")

# Historique recent
print()
print("=" * 70)
print("TRADES FERMES AUJOURD'HUI")
print("=" * 70)

from datetime import timedelta
deals = mt5.history_deals_get(datetime.now() - timedelta(days=1), datetime.now())
if deals:
    total_pnl = 0
    for d in deals:
        if d.profit != 0:
            total_pnl += d.profit
            status = "WIN" if d.profit > 0 else "LOSS"
            time_str = datetime.fromtimestamp(d.time).strftime("%H:%M")
            print(f"[{status}] {time_str} {d.symbol} | PnL: ${d.profit:.2f}")
    print(f"\nTotal PnL: ${total_pnl:.2f}")
else:
    print("Aucun trade ferme")

mt5.shutdown()

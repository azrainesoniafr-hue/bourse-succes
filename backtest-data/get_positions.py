#!/usr/bin/env python
import sys
sys.stdout.reconfigure(encoding='utf-8')
from pymongo import MongoClient

c = MongoClient('mongodb://localhost:27017/')
db = c['msi_meta5_db']

print("=" * 70)
print("POSITIONS OUVERTES (MongoDB)")
print("=" * 70)

positions = list(db.positions.find().sort('updated_at', -1).limit(20))
print(f"Positions en DB: {len(positions)}")

for p in positions:
    symbol = p.get('symbol', '')
    direction = p.get('direction', '')
    entry = p.get('entry_price', 0)
    sl = p.get('stop_loss', 0)
    tp = p.get('take_profit', 0)
    ticket = p.get('ticket', '')
    profit = p.get('profit', 0)
    volume = p.get('lot_size', p.get('volume', 0))
    
    # Calcul distance SL
    if entry > 0 and sl > 0:
        if direction == 'BUY':
            sl_dist = entry - sl
        else:
            sl_dist = sl - entry
        sl_pct = (sl_dist / entry) * 100
    else:
        sl_dist = 0
        sl_pct = 0
    
    problems = []
    if sl == 0:
        problems.append("PAS DE SL!")
    elif sl_pct < 0.05:
        problems.append(f"SL trop proche ({sl_pct:.4f}%)")
    
    status = "PROBLEME" if problems else "OK"
    
    print(f"\n[{status}] {symbol} {direction} (Ticket: {ticket})")
    print(f"   Volume: {volume} lots")
    print(f"   Entry: {entry:.5f}")
    print(f"   SL: {sl:.5f} (distance: {sl_dist:.5f} = {sl_pct:.4f}%)")
    print(f"   TP: {tp:.5f}")
    print(f"   Profit: ${profit:.2f}")
    if problems:
        for prob in problems:
            print(f"   >>> {prob}")

print("\n" + "=" * 70)
print("TRADES EXECUTES RECENTS (signal_logs)")
print("=" * 70)

logs = list(db.signal_logs.find({
    'signal_executed': True
}).sort('timestamp', -1).limit(15))

for l in logs:
    ts = str(l.get('timestamp', ''))[:19]
    sym = l.get('symbol', '')
    direction = l.get('signal_direction', l.get('signal', ''))
    entry = l.get('entry_price', 0)
    sl = l.get('stop_loss_price', 0)
    tp = l.get('take_profit_price', 0)
    
    if entry > 0 and sl > 0:
        if direction == 'BUY':
            sl_dist = entry - sl
        else:
            sl_dist = sl - entry
        sl_pct = (sl_dist / entry) * 100
    else:
        sl_dist = 0
        sl_pct = 0
    
    problems = []
    if sl == 0:
        problems.append("NO SL")
    elif sl_pct < 0.05:
        problems.append(f"SL={sl_pct:.4f}%")
    
    status = "!!" if problems else "OK"
    probs = " ".join(problems) if problems else ""
    
    print(f"[{status}] {ts} {sym:10} {direction:4} Entry:{entry:.5f} SL:{sl:.5f} ({sl_pct:.3f}%) {probs}")

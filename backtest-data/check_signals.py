#!/usr/bin/env python
import sys
from datetime import datetime
sys.stdout.reconfigure(encoding='utf-8')
from pymongo import MongoClient
client = MongoClient('mongodb://localhost:27017/')
db = client['msi_meta5_db']

print("=" * 70)
print("TRADES EXECUTÉS RÉCEMMENT")
print("=" * 70)

# Get executed trades
logs = list(db.signal_logs.find({
    'signal_executed': True
}).sort('timestamp', -1).limit(30))

print(f"Trades exécutés: {len(logs)}")
for l in logs:
    ts = str(l.get('timestamp', ''))[:19]
    sym = l.get('symbol', '')
    direction = l.get('signal_direction', l.get('signal', ''))
    entry = l.get('entry_price', 0)
    sl = l.get('stop_loss_price', 0)
    tp = l.get('take_profit_price', 0)
    reason = l.get('reason', '')[:40]
    print(f"{ts} | {sym:10} | {direction:4} | Entry:{entry:.5f} SL:{sl:.5f} | {reason}")

print()
print("=" * 70)
print("TRADES BLOQUÉS / ERREURS")
print("=" * 70)

# Get blocked trades
blocked = list(db.signal_logs.find({
    'signal_executed': False,
    'signal_direction': {'$in': ['BUY', 'SELL']}
}).sort('timestamp', -1).limit(20))

print(f"Trades bloqués: {len(blocked)}")
for l in blocked:
    ts = str(l.get('timestamp', ''))[:19]
    sym = l.get('symbol', '')
    direction = l.get('signal_direction', '')
    reason = l.get('reason', '')[:60]
    print(f"{ts} | {sym:10} | {direction:4} | {reason}")

print()
print("=" * 70)
print("DERNIERS 10 SIGNAUX")
print("=" * 70)

# Check recent signal logs (last 2 minutes)
now = datetime.now()
recent = list(db.signal_logs.find().sort('timestamp', -1).limit(10))

errors = 0
success = 0
for l in recent:
    ts = l.get('timestamp', '')[:19]
    symbol = l.get('symbol', 'N/A')
    signal = l.get('signal', 'N/A')
    reason = l.get('reason', '')[:50]
    if 'No data' in reason or 'ERROR' in signal:
        errors += 1
        status = "ERR"
    else:
        success += 1
        status = "OK "
    print(f"[{status}] {ts} {symbol:12} {signal:6} {reason}")

print(f"\nResume: {success} OK, {errors} erreurs")

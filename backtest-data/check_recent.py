import sys
sys.stdout.reconfigure(encoding='utf-8')
from pymongo import MongoClient
c = MongoClient('mongodb://localhost:27017/')
db = c['msi_meta5_db']

recent = list(db.signal_logs.find().sort('timestamp', -1).limit(10))

print("DERNIERS 10 SIGNAUX:")
for l in recent:
    ts = str(l.get('timestamp', ''))[:19]
    sym = l.get('symbol', 'N/A')
    sig = l.get('signal', 'N/A')
    reason = str(l.get('reason', ''))[:50]
    print(f"{ts} {sym:12} {sig:6} {reason}")

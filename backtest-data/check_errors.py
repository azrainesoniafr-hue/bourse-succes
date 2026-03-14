#!/usr/bin/env python
# -*- coding: utf-8 -*-
from pymongo import MongoClient
client = MongoClient('mongodb://localhost:27017/')
db = client['msi_meta5_db']

logs = list(db.signal_logs.find({'strategy_name': 'SMC_ICT_LIQUIDITY'}).sort('timestamp', -1).limit(10))
print(f"Total logs: {len(logs)}")
for log in logs:
    ts = str(log.get('timestamp', ''))[-15:-7]
    sym = log.get('symbol', '')
    sig = log.get('signal', '')
    reason = str(log.get('validation_reason', log.get('reason', '')))
    print(f"{ts} | {sym} | {sig}")
    if sig == 'ERROR' or 'error' in reason.lower():
        # Print error safely
        error_msg = reason.encode('ascii', 'replace').decode('ascii')
        print(f"  -> {error_msg[:100]}")

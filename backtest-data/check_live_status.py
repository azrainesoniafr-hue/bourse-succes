#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Check live trading status"""
from pymongo import MongoClient
from datetime import datetime, timedelta

client = MongoClient('mongodb://localhost:27017/')
db = client['msi_meta5_db']

# Check signal logs in last hour
print("=" * 60)
print("SIGNAL LOGS (last hour)")
print("=" * 60)
logs = list(db.signal_logs.find({
    'timestamp': {'$gte': (datetime.utcnow() - timedelta(hours=1)).isoformat()}
}).sort('timestamp', -1).limit(15))

print(f'Total: {len(logs)}')
for log in logs[:10]:
    ts = str(log.get('timestamp', ''))[:19]
    strat = log.get('strategy_name', '')
    sym = log.get('symbol', '')
    sig = log.get('signal', '')
    valid = log.get('is_validated', '')
    reason = str(log.get('reason', log.get('validation_reason', '')))[:40]
    print(f"  {ts} | {strat} | {sym} | {sig} | valid={valid}")
    if reason:
        print(f"    -> {reason}")

# Check trades
print("\n" + "=" * 60)
print("RECENT TRADES")
print("=" * 60)
trades = list(db.trades.find().sort('open_time', -1).limit(5))
print(f'Total: {len(trades)}')
for t in trades:
    ot = str(t.get('open_time', ''))[:19]
    sym = t.get('symbol', '')
    typ = t.get('type', '')
    status = t.get('status', '')
    print(f"  {ot} | {sym} | {typ} | {status}")

# Check live trading config
print("\n" + "=" * 60)
print("LIVE TRADING CONFIG")
print("=" * 60)
config = db.live_trading_config.find_one()
if config:
    print(f"  Running: {config.get('is_running')}")
    strategies = config.get('enabled_strategies', {})
    for k, v in strategies.items():
        if v:
            print(f"  {k}: ENABLED")
else:
    print("  No config found!")

# Check if SMC_ICT_LIQUIDITY is enabled
print("\n" + "=" * 60)
print("SMC_ICT_LIQUIDITY STATUS")
print("=" * 60)
if config:
    liquidity_enabled = config.get('enabled_strategies', {}).get('SMC_ICT_LIQUIDITY', False)
    print(f"  SMC_ICT_LIQUIDITY enabled: {liquidity_enabled}")
    if not liquidity_enabled:
        print("  ⚠️ SMC_ICT_LIQUIDITY is NOT ENABLED in live config!")

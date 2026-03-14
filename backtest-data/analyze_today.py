#!/usr/bin/env python
import sys
sys.stdout.reconfigure(encoding='utf-8')
from pymongo import MongoClient
from datetime import datetime, timedelta

client = MongoClient('mongodb://localhost:27017/')
db = client['msi_meta5_db']

# Chercher les trades des dernières 24h
today = datetime.now() - timedelta(hours=24)

print("=" * 80)
print("ANALYSE DES TRADES DU", today.strftime("%d/%m/%Y"))
print("=" * 80)

# Tous les trades exécutés récents (sans filtre date)
executed = list(db.signal_logs.find({
    'signal_executed': True
}).sort('timestamp', -1).limit(30))

print(f"\nTrades executes: {len(executed)}")
print("-" * 80)

wins = []
losses = []
by_symbol = {}
by_hour = {}
issues = []

for t in executed:
    ts = t.get('timestamp', datetime.now())
    hour = ts.hour if hasattr(ts, 'hour') else 0
    symbol = t.get('symbol', 'UNKNOWN')
    direction = t.get('signal_direction', t.get('signal', ''))
    entry = t.get('entry_price', 0)
    sl = t.get('stop_loss_price', 0)
    tp = t.get('take_profit_price', 0)
    reason = t.get('reason', '')[:50]
    
    # Calcul SL distance
    if entry > 0 and sl > 0:
        if direction == 'BUY':
            sl_dist = entry - sl
        else:
            sl_dist = sl - entry
        sl_pct = (sl_dist / entry) * 100
    else:
        sl_dist = 0
        sl_pct = 0
    
    # Calcul RR
    if sl_dist > 0 and tp > 0:
        if direction == 'BUY':
            tp_dist = tp - entry
        else:
            tp_dist = entry - tp
        rr = tp_dist / sl_dist if sl_dist > 0 else 0
    else:
        rr = 0
    
    # Identifier problemes
    trade_issues = []
    if sl_pct < 0.05:
        trade_issues.append(f"SL trop proche ({sl_pct:.3f}%)")
    if sl_pct > 1.0:
        trade_issues.append(f"SL trop large ({sl_pct:.2f}%)")
    if rr < 1.5:
        trade_issues.append(f"RR faible ({rr:.1f})")
    
    # Stats par symbole
    if symbol not in by_symbol:
        by_symbol[symbol] = {'trades': 0, 'issues': []}
    by_symbol[symbol]['trades'] += 1
    by_symbol[symbol]['issues'].extend(trade_issues)
    
    # Stats par heure
    if hour not in by_hour:
        by_hour[hour] = 0
    by_hour[hour] += 1
    
    # Affichage
    time_str = ts.strftime("%H:%M") if hasattr(ts, 'strftime') else str(ts)[:5]
    status = "OK" if not trade_issues else "!!"
    
    print(f"[{status}] {time_str} {symbol:10} {direction:4} | Entry:{entry:.5f} SL:{sl:.5f} ({sl_pct:.3f}%) RR:{rr:.1f}")
    if trade_issues:
        for issue in trade_issues:
            print(f"         >>> {issue}")
        issues.extend(trade_issues)

# Trades bloques
print("\n" + "=" * 80)
print("TRADES BLOQUES AUJOURD'HUI")
print("=" * 80)

blocked = list(db.signal_logs.find({
    'signal_executed': False,
    'timestamp': {'$gte': today},
    'signal_direction': {'$in': ['BUY', 'SELL']}
}).sort('timestamp', 1))

blocked_reasons = {}
for b in blocked:
    reason = b.get('blocked_by', b.get('reason', 'unknown'))[:30]
    if reason not in blocked_reasons:
        blocked_reasons[reason] = 0
    blocked_reasons[reason] += 1

print(f"Total bloques: {len(blocked)}")
for reason, count in sorted(blocked_reasons.items(), key=lambda x: -x[1]):
    print(f"  {reason}: {count}")

# Resume
print("\n" + "=" * 80)
print("RESUME ET RECOMMANDATIONS")
print("=" * 80)

print(f"\nPar symbole:")
for sym, data in sorted(by_symbol.items(), key=lambda x: -x[1]['trades']):
    issue_count = len(data['issues'])
    status = "OK" if issue_count == 0 else f"{issue_count} problemes"
    print(f"  {sym}: {data['trades']} trades ({status})")

print(f"\nPar heure:")
for h in sorted(by_hour.keys()):
    print(f"  {h:02d}h: {by_hour[h]} trades")

print(f"\nProblemes identifies:")
issue_counts = {}
for issue in issues:
    key = issue.split('(')[0].strip()
    if key not in issue_counts:
        issue_counts[key] = 0
    issue_counts[key] += 1

if issue_counts:
    for issue, count in sorted(issue_counts.items(), key=lambda x: -x[1]):
        print(f"  - {issue}: {count}x")
else:
    print("  Aucun probleme majeur detecte")

print("\n" + "=" * 80)
print("RECOMMANDATIONS D'AMELIORATION")
print("=" * 80)

recommendations = []
if 'SL trop proche' in issue_counts:
    recommendations.append("Augmenter SL minimum a 0.1%")
if 'RR faible' in issue_counts:
    recommendations.append("Augmenter RR minimum a 2.0")
if len(by_symbol) > 5:
    top_symbols = sorted(by_symbol.items(), key=lambda x: -x[1]['trades'])[:3]
    recommendations.append(f"Concentrer sur: {', '.join([s[0] for s in top_symbols])}")

if recommendations:
    for r in recommendations:
        print(f"  -> {r}")
else:
    print("  Strategie OK - pas de changement necessaire")

import json
from collections import defaultdict
from datetime import datetime

with open('SMC_ICT_BEST_backtest_20251224_182030.json', 'r', encoding='utf-8') as f:
    data = json.load(f)

all_trades = []
for key, symbol_data in data.items():
    symbol = key.split('_')[0]
    for trade in symbol_data.get('trades', []):
        trade['symbol'] = symbol
        all_trades.append(trade)

print('='*70)
print('ANALYSE APPROFONDIE POUR OPTIMISATION ROBUSTE')
print('='*70)

# 1. Analyse par Score (granulaire)
print('\n1. ANALYSE PAR SCORE (détaillé)')
print('-'*50)
score_stats = defaultdict(lambda: {'wins': 0, 'losses': 0, 'pnl': 0})
for t in all_trades:
    score = max(t.get('score_bullish', 0), t.get('score_bearish', 0))
    if t['profit'] > 0:
        score_stats[score]['wins'] += 1
    else:
        score_stats[score]['losses'] += 1
    score_stats[score]['pnl'] += t['profit']

for s in sorted(score_stats.keys()):
    st = score_stats[s]
    total = st['wins'] + st['losses']
    wr = st['wins']/total*100 if total > 0 else 0
    avg = st['pnl']/total if total > 0 else 0
    emoji = "TOP" if wr >= 45 else ("OK" if wr >= 35 else "!")
    print(f"Score {s:2d}: {total:3d} trades, WR={wr:5.1f}%, P/L=${st['pnl']:+9,.0f}, Avg=${avg:+6,.0f} {emoji}")

# 2. Analyse par Heure (pour identifier les meilleures heures)
print('\n2. ANALYSE PAR HEURE (identifier les meilleures)')
print('-'*50)
hour_stats = defaultdict(lambda: {'wins': 0, 'losses': 0, 'pnl': 0})
for t in all_trades:
    hour = datetime.fromisoformat(t['entry_time'].replace('Z','')).hour
    if t['profit'] > 0:
        hour_stats[hour]['wins'] += 1
    else:
        hour_stats[hour]['losses'] += 1
    hour_stats[hour]['pnl'] += t['profit']

for h in sorted(hour_stats.keys()):
    s = hour_stats[h]
    total = s['wins'] + s['losses']
    wr = s['wins']/total*100 if total > 0 else 0
    emoji = "TOP" if wr >= 45 else ("OK" if wr >= 35 else "!")
    print(f"{h:02d}h: {total:3d} trades, WR={wr:5.1f}%, P/L=${s['pnl']:+9,.0f} {emoji}")

# 3. Analyse HTF Trend + Direction
print('\n3. ANALYSE HTF TREND + DIRECTION')
print('-'*50)
htf_dir_stats = defaultdict(lambda: {'wins': 0, 'losses': 0, 'pnl': 0})
for t in all_trades:
    analysis = t.get('analysis', {})
    htf = analysis.get('htf_analysis', {})
    trend = htf.get('trend', 'UNKNOWN')
    direction = t['signal']
    key = f"{trend}+{direction}"
    if t['profit'] > 0:
        htf_dir_stats[key]['wins'] += 1
    else:
        htf_dir_stats[key]['losses'] += 1
    htf_dir_stats[key]['pnl'] += t['profit']

for key in sorted(htf_dir_stats.keys(), key=lambda x: htf_dir_stats[x]['pnl'], reverse=True):
    s = htf_dir_stats[key]
    total = s['wins'] + s['losses']
    wr = s['wins']/total*100 if total > 0 else 0
    emoji = "TOP" if wr >= 45 else ("OK" if wr >= 35 else "!")
    print(f"{key:20s}: {total:3d} trades, WR={wr:5.1f}%, P/L=${s['pnl']:+9,.0f} {emoji}")

# 4. Analyse Premium/Discount + Direction
print('\n4. ANALYSE ZONE + DIRECTION (clé pour le futur)')
print('-'*50)
zone_dir_stats = defaultdict(lambda: {'wins': 0, 'losses': 0, 'pnl': 0})
for t in all_trades:
    analysis = t.get('analysis', {})
    htf = analysis.get('htf_analysis', {})
    zone = htf.get('premium_discount', 'UNKNOWN')
    direction = t['signal']
    key = f"{zone}+{direction}"
    if t['profit'] > 0:
        zone_dir_stats[key]['wins'] += 1
    else:
        zone_dir_stats[key]['losses'] += 1
    zone_dir_stats[key]['pnl'] += t['profit']

for key in sorted(zone_dir_stats.keys(), key=lambda x: zone_dir_stats[x]['pnl'], reverse=True):
    s = zone_dir_stats[key]
    total = s['wins'] + s['losses']
    wr = s['wins']/total*100 if total > 0 else 0
    emoji = "TOP" if wr >= 45 else ("OK" if wr >= 35 else "!")
    print(f"{key:25s}: {total:3d} trades, WR={wr:5.1f}%, P/L=${s['pnl']:+9,.0f} {emoji}")

# 5. Analyse Score Difference
print('\n5. ANALYSE SCORE DIFFERENCE (score_bullish - score_bearish)')
print('-'*50)
diff_stats = defaultdict(lambda: {'wins': 0, 'losses': 0, 'pnl': 0})
for t in all_trades:
    sb = t.get('score_bullish', 0)
    ss = t.get('score_bearish', 0)
    if t['signal'] == 'BUY':
        diff = sb - ss
    else:
        diff = ss - sb
    bucket = f"{(diff//3)*3}-{(diff//3)*3+2}"
    if t['profit'] > 0:
        diff_stats[bucket]['wins'] += 1
    else:
        diff_stats[bucket]['losses'] += 1
    diff_stats[bucket]['pnl'] += t['profit']

for bucket in sorted(diff_stats.keys(), key=lambda x: int(x.split('-')[0])):
    s = diff_stats[bucket]
    total = s['wins'] + s['losses']
    wr = s['wins']/total*100 if total > 0 else 0
    emoji = "TOP" if wr >= 45 else ("OK" if wr >= 35 else "!")
    print(f"Diff {bucket:>6}: {total:3d} trades, WR={wr:5.1f}%, P/L=${s['pnl']:+9,.0f} {emoji}")

# 6. Analyse LTF Confirmed
print('\n6. ANALYSE LTF CONFIRMED')
print('-'*50)
ltf_stats = defaultdict(lambda: {'wins': 0, 'losses': 0, 'pnl': 0})
for t in all_trades:
    analysis = t.get('analysis', {})
    ltf = analysis.get('ltf_analysis', {})
    confirmed = ltf.get('confirmed', False)
    key = f"LTF_Confirmed={confirmed}"
    if t['profit'] > 0:
        ltf_stats[key]['wins'] += 1
    else:
        ltf_stats[key]['losses'] += 1
    ltf_stats[key]['pnl'] += t['profit']

for key in sorted(ltf_stats.keys()):
    s = ltf_stats[key]
    total = s['wins'] + s['losses']
    wr = s['wins']/total*100 if total > 0 else 0
    print(f"{key}: {total:3d} trades, WR={wr:5.1f}%, P/L=${s['pnl']:+9,.0f}")

# 7. Analyse combinée: Score élevé + Bonne heure
print('\n7. COMBOS GAGNANTES (Score >= 20 par heure)')
print('-'*50)
combo_stats = defaultdict(lambda: {'wins': 0, 'losses': 0, 'pnl': 0})
for t in all_trades:
    score = max(t.get('score_bullish', 0), t.get('score_bearish', 0))
    hour = datetime.fromisoformat(t['entry_time'].replace('Z','')).hour
    if score >= 20:
        if t['profit'] > 0:
            combo_stats[hour]['wins'] += 1
        else:
            combo_stats[hour]['losses'] += 1
        combo_stats[hour]['pnl'] += t['profit']

for h in sorted(combo_stats.keys()):
    s = combo_stats[h]
    total = s['wins'] + s['losses']
    if total >= 3:
        wr = s['wins']/total*100 if total > 0 else 0
        emoji = "TOP" if wr >= 50 else ("OK" if wr >= 40 else "!")
        print(f"Score>=20 @ {h:02d}h: {total:3d} trades, WR={wr:5.1f}%, P/L=${s['pnl']:+9,.0f} {emoji}")

# 8. RR Analysis - trades gagnants vs perdants
print('\n8. ANALYSE PROFIT MOYEN')
print('-'*50)
wins = [t for t in all_trades if t['profit'] > 0]
losses = [t for t in all_trades if t['profit'] <= 0]
avg_win = sum(t['profit'] for t in wins) / len(wins) if wins else 0
avg_loss = sum(t['profit'] for t in losses) / len(losses) if losses else 0
print(f"Profit moyen gagnant: ${avg_win:+,.0f}")
print(f"Perte moyenne perdant: ${avg_loss:+,.0f}")
print(f"Ratio Gain/Perte: {abs(avg_win/avg_loss):.2f}" if avg_loss != 0 else "N/A")

# 9. Recommendations
print('\n' + '='*70)
print('RECOMMANDATIONS POUR OPTIMISATION ROBUSTE')
print('='*70)
print("""
PRINCIPES POUR GENERALISATION (pas d'overfitting):
1. Filtrer les combos ZONE+DIRECTION universellement mauvaises
2. Bonus pour scores très élevés (>= 22)
3. Filtrer les heures avec peu de volume (nuit)
4. Exiger un score_diff minimum pour plus de conviction
5. Augmenter RR si WR le permet
""")

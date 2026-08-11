import json
from pathlib import Path
p = Path('backtest-data/all_strategies_backtest_20260418_222424_summary.json')
d = json.loads(p.read_text(encoding='utf-8'))
print('TOTAL', len(d))
oks = [x for x in d if x.get('status') == 'ok']
errs = [x for x in d if x.get('status') != 'ok']
print('OK', len(oks), 'ERR', len(errs))
with_trades = [x for x in oks if (x.get('total_trades') or 0) > 0]
print('WITH_TRADES', len(with_trades))

for x in sorted(with_trades, key=lambda r: (r.get('total_return_pct') if r.get('total_return_pct') is not None else -10**9), reverse=True)[:10]:
    print('TOP', x['strategy'], x.get('total_trades'), x.get('win_rate'), x.get('total_return_pct'), x.get('max_drawdown_pct'))

for x in sorted(with_trades, key=lambda r: (r.get('total_return_pct') if r.get('total_return_pct') is not None else 10**9))[:5]:
    print('BOTTOM', x['strategy'], x.get('total_trades'), x.get('win_rate'), x.get('total_return_pct'), x.get('max_drawdown_pct'))

if errs:
    for x in errs[:10]:
        print('ERRSTRAT', x.get('strategy'), x.get('error'))

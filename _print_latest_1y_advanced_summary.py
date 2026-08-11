import json
from pathlib import Path

files = sorted(Path('backtest-data').glob('all_strategies_backtest_1y_advanced_*_summary.json'))
if not files:
    print('NO_1Y_ADVANCED_SUMMARY')
    raise SystemExit(1)

p = files[-1]
print(f'FILE {p}')

d = json.loads(p.read_text(encoding='utf-8'))
ok = [x for x in d if x.get('status') == 'ok']
err = [x for x in d if x.get('status') != 'ok']
with_trades = [x for x in ok if (x.get('total_trades') or 0) > 0]

print(f'TOTAL {len(d)}')
print(f'OK {len(ok)}')
print(f'ERR {len(err)}')
print(f'WITH_TRADES {len(with_trades)}')
print(f'ZERO_TRADES {len(ok)-len(with_trades)}')

print('TOP_BY_RETURN')
for x in sorted(with_trades, key=lambda r: (r.get('total_return_pct') if isinstance(r.get('total_return_pct'), (int, float)) else -10**9), reverse=True):
    print(f"{x['strategy']}|trades={x.get('total_trades')}|win_rate={x.get('win_rate')}|ret={x.get('total_return_pct')}|dd={x.get('max_drawdown_pct')}|sharpe={x.get('sharpe_ratio')}|pf={x.get('profit_factor')}|final={x.get('final_capital')}")

if err:
    print('ERRORS')
    for x in err:
        print(f"{x.get('strategy')}|{x.get('error')}")

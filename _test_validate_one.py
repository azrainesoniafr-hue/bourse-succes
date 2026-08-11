import sys, time, logging
sys.path.insert(0, '/app')

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(message)s')
for noisy in ('paper_trading', 'msi_meta5_db.strategy_factory', 'pymongo', 'urllib3'):
    logging.getLogger(noisy).setLevel(logging.CRITICAL)

from strategy_validation.validator import StrategyValidator

which = sys.argv[1]
v = StrategyValidator()
t0 = time.time()
res = v.validate(which, 'EURUSD')
dt = time.time() - t0
tests = res.get('tests') or {}
print(f'\n=== {which} x EURUSD en {dt:.1f}s ===')
print('error:', res.get('error'))
print('IS trades:', tests.get('in_sample_trades'), '| WF windows:', res.get('walk_forward_windows'))

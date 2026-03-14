import sys
sys.path.insert(0, '..')
from FTMO_SMC_ICT_BEST import SYMBOL_CONFIGS

print('=== CONFIGS OPTIMISEES ===')
for sym in ['USDJPY', 'US500']:
    cfg = SYMBOL_CONFIGS.get(sym, {})
    print(f'{sym}:')
    print(f'  RR: {cfg.get("rr_ratio")}')
    buy_cfg = cfg.get('buy', {})
    sell_cfg = cfg.get('sell', {})
    print(f'  BUY enabled: {buy_cfg.get("enabled")}')
    print(f'  BUY hours: {buy_cfg.get("hours", [])}')
    print(f'  SELL enabled: {sell_cfg.get("enabled")}')
    print(f'  SELL hours: {sell_cfg.get("hours", [])}')
    print()

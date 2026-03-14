import sys
sys.path.insert(0, '..')
sys.stdout.reconfigure(encoding='utf-8')

from FTMO_SMC_ICT_BEST import SYMBOL_CONFIGS

print('='*80)
print('FTMO_SMC_ICT_BEST - CONFIGURATION SPECIFIQUE PAR SYMBOLE')
print('='*80)

for symbol, cfg in SYMBOL_CONFIGS.items():
    name = cfg["name"]
    print(f'\n{symbol} ({name}):')
    print(f'  Enabled: {cfg["enabled"]}')
    print(f'  BUY:')
    print(f'    - enabled: {cfg["buy"]["enabled"]}')
    print(f'    - hours: {cfg["buy"]["hours"]}')
    print(f'    - zones: {cfg["buy"]["zones"]}')
    print(f'    - bad_zones: {cfg["buy"]["bad_zones"]}')
    print(f'    - min_score: {cfg["buy"]["min_score"]}')
    print(f'  SELL:')
    print(f'    - enabled: {cfg["sell"]["enabled"]}')
    print(f'    - hours: {cfg["sell"]["hours"]}')
    print(f'    - zones: {cfg["sell"]["zones"]}')
    print(f'    - bad_zones: {cfg["sell"]["bad_zones"]}')
    print(f'    - min_score: {cfg["sell"]["min_score"]}')

print('\n' + '='*80)
print('Chaque symbole a sa propre strategie BUY/SELL avec:')
print('- Heures specifiques')
print('- Zones specifiques')
print('- Score minimum specifique')
print('='*80)

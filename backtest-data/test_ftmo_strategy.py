#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Test de vérification: FTMO_SMC_ICT_BEST vs backtest_advanced_per_symbol
"""
import sys
sys.path.insert(0, '..')

from FTMO_SMC_ICT_BEST import SYMBOL_CONFIGS as FTMO_CONFIGS
from backtest_advanced_per_symbol import SYMBOL_CONFIGS as BACKTEST_CONFIGS

sys.stdout.reconfigure(encoding='utf-8')

print("="*70)
print("VERIFICATION: FTMO_SMC_ICT_BEST vs BACKTEST")
print("="*70)

all_match = True

for symbol in BACKTEST_CONFIGS:
    if symbol not in FTMO_CONFIGS:
        print(f"[ERREUR] {symbol} manquant dans FTMO_SMC_ICT_BEST")
        all_match = False
        continue
    
    bt = BACKTEST_CONFIGS[symbol]
    ft = FTMO_CONFIGS[symbol]
    
    errors = []
    
    # Vérifier enabled
    if bt.get('enabled') != ft.get('enabled'):
        errors.append(f"enabled: BT={bt.get('enabled')} vs FT={ft.get('enabled')}")
    
    # Vérifier BUY config
    for key in ['enabled', 'hours', 'zones', 'bad_zones', 'min_score']:
        bt_val = bt['buy'].get(key)
        ft_val = ft['buy'].get(key)
        if bt_val != ft_val:
            errors.append(f"buy.{key}: BT={bt_val} vs FT={ft_val}")
    
    # Vérifier SELL config
    for key in ['enabled', 'hours', 'zones', 'bad_zones', 'min_score']:
        bt_val = bt['sell'].get(key)
        ft_val = ft['sell'].get(key)
        if bt_val != ft_val:
            errors.append(f"sell.{key}: BT={bt_val} vs FT={ft_val}")
    
    if errors:
        print(f"\n[DIFF] {symbol}:")
        for e in errors:
            print(f"  - {e}")
        all_match = False
    else:
        print(f"[OK] {symbol}")

print("\n" + "="*70)
if all_match:
    print("RESULTAT: TOUT EST IDENTIQUE !")
else:
    print("RESULTAT: DES DIFFERENCES ONT ETE TROUVEES")
print("="*70)

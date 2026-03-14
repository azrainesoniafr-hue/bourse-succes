#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Analyse detaillee US100 vs US500"""

import MetaTrader5 as mt5

mt5.initialize()

print('='*80)
print('ANALYSE DETAILLEE US100 vs US500')
print('='*80)

# Positions actives
positions = [
    {'symbol': 'US100.cash', 'lot': 0.06, 'entry': 25650.55, 'sl': 25612.3, 'tp': 25797.7},
    {'symbol': 'US500.cash', 'lot': 0.21, 'entry': 6925.08, 'sl': 6920.2, 'tp': 6935.8}
]

print('\n1. SPECIFICATIONS MT5:')
print('-'*80)

for pos in positions:
    sym = pos['symbol']
    info = mt5.symbol_info(sym)
    tick = mt5.symbol_info_tick(sym)
    
    print(f"\n{sym}:")
    print(f"  digits: {info.digits}")
    print(f"  contract_size: {info.trade_contract_size}")
    print(f"  tick_size: {info.trade_tick_size}")
    print(f"  tick_value: {info.trade_tick_value}")
    print(f"  volume_min: {info.volume_min}")
    print(f"  volume_max: {info.volume_max}")
    print(f"  volume_step: {info.volume_step}")
    print(f"  prix actuel: {tick.ask}")

print('\n\n2. ANALYSE DES POSITIONS ACTUELLES:')
print('-'*80)

capital = 10000
risk_target = 100  # 1%

for pos in positions:
    sym = pos['symbol']
    info = mt5.symbol_info(sym)
    
    sl_dist = abs(pos['entry'] - pos['sl'])
    tp_dist = abs(pos['tp'] - pos['entry'])
    
    # Calcul perte au SL avec tick_value MT5
    num_ticks = sl_dist / info.trade_tick_size
    loss_at_sl = num_ticks * info.trade_tick_value * pos['lot']
    
    # Lot correct pour risquer 100 EUR
    loss_per_lot = num_ticks * info.trade_tick_value
    lot_correct = risk_target / loss_per_lot if loss_per_lot > 0 else 0
    
    print(f"\n{sym}:")
    print(f"  Entry: {pos['entry']}")
    print(f"  SL: {pos['sl']} (distance: {sl_dist:.2f} points = {num_ticks:.0f} ticks)")
    print(f"  TP: {pos['tp']} (distance: {tp_dist:.2f} points)")
    print(f"  RR ratio: {tp_dist/sl_dist:.1f}:1")
    print(f"  Lot actuel: {pos['lot']}")
    print(f"  Perte au SL: ${loss_at_sl:.2f}")
    print(f"  Lot correct pour 100 EUR: {lot_correct:.2f}")
    print(f"  Ratio lot_actuel/lot_correct: {pos['lot']/lot_correct:.2f}x")

print('\n\n3. TEST NOUVEAU CALCUL (config corrigee):')
print('-'*80)

# Ma nouvelle config
def get_pip_config(symbol):
    if 'US100' in symbol or 'US500' in symbol:
        return 1.0, 1.0  # pip=1 point, val=$1/point/lot
    return 0.01, 0.01

for pos in positions:
    sym = pos['symbol']
    info = mt5.symbol_info(sym)
    
    sl_dist = abs(pos['entry'] - pos['sl'])
    pip_value, pip_value_per_lot = get_pip_config(sym)
    
    # Calcul avec ma config
    sl_pips = sl_dist / pip_value
    lot_calc = risk_target / (sl_pips * pip_value_per_lot)
    
    # Calcul avec MT5 reel
    num_ticks = sl_dist / info.trade_tick_size
    loss_per_lot = num_ticks * info.trade_tick_value
    lot_mt5 = risk_target / loss_per_lot
    
    print(f"\n{sym}:")
    print(f"  Ma config: pip={pip_value}, val/lot={pip_value_per_lot}")
    print(f"  SL distance: {sl_dist:.2f} points")
    print(f"  Lot calcule (ma config): {lot_calc:.2f}")
    print(f"  Lot calcule (MT5 reel): {lot_mt5:.2f}")
    print(f"  Match: {'OK' if abs(lot_calc - lot_mt5) < 0.1 else 'ERREUR'}")

mt5.shutdown()

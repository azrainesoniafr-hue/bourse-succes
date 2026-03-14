#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Verification complete de tous les symboles avec MT5"""

import MetaTrader5 as mt5

symbols = ['EURUSD', 'GBPUSD', 'XAUUSD', 'USDJPY', 'GBPJPY', 'EURJPY', 'US100.cash', 'US500.cash', 'XAGUSD']

def _get_symbol_pip_config(symbol):
    """Config actuelle dans server.py"""
    symbol_upper = symbol.upper()
    
    if symbol_upper.startswith('XAU') or 'XAUUSD' in symbol_upper:
        pip_value = 0.01
    elif symbol_upper.startswith('XAG') or 'XAGUSD' in symbol_upper:
        pip_value = 0.001
    elif any(idx in symbol_upper for idx in ['US30', 'US100', 'US500', 'GER', 'NAS', 'SPX', 'DJI']):
        pip_value = 1.0
    elif 'JPY' in symbol_upper:
        pip_value = 0.001
    else:
        pip_value = 0.00001
    
    if symbol_upper.startswith('XAU') or 'XAUUSD' in symbol_upper:
        pip_value_per_lot = 1.0
    elif symbol_upper.startswith('XAG') or 'XAGUSD' in symbol_upper:
        pip_value_per_lot = 5.0
    elif 'US100' in symbol_upper or 'NAS100' in symbol_upper:
        pip_value_per_lot = 1.0
    elif 'US500' in symbol_upper or 'SPX500' in symbol_upper:
        pip_value_per_lot = 1.0
    elif 'US30' in symbol_upper:
        pip_value_per_lot = 1.0
    elif 'JPY' in symbol_upper:
        pip_value_per_lot = 0.64
    else:
        pip_value_per_lot = 1.0
    
    return pip_value, pip_value_per_lot

mt5.initialize()

print('='*100)
print('VERIFICATION COMPLETE - TOUS LES SYMBOLES')
print('='*100)
print()

capital = 10000
risk = 100  # 1%

results = []

for sym in symbols:
    info = mt5.symbol_info(sym)
    tick = mt5.symbol_info_tick(sym)
    
    if not info or not tick:
        print(f'{sym}: NOT FOUND')
        continue
    
    # Valeurs MT5 reelles
    digits = info.digits
    contract = info.trade_contract_size
    tick_size = info.trade_tick_size
    tick_value = info.trade_tick_value
    price = tick.ask
    
    # Ma config actuelle
    my_pip, my_pip_val = _get_symbol_pip_config(sym)
    
    # Test: SL = 1% du prix
    sl_distance = price * 0.01
    
    # Calcul avec MA config
    sl_pips = sl_distance / my_pip
    my_lot = risk / (sl_pips * my_pip_val)
    my_lot = max(0.01, min(my_lot, 100.0))
    my_loss = sl_pips * my_lot * my_pip_val
    
    # Calcul avec MT5 reel (ticks)
    num_ticks = sl_distance / tick_size
    mt5_loss_per_lot = num_ticks * tick_value
    mt5_lot = risk / mt5_loss_per_lot if mt5_loss_per_lot > 0 else 0.01
    mt5_lot = max(0.01, min(mt5_lot, 100.0))
    mt5_loss = mt5_loss_per_lot * mt5_lot
    
    # Comparaison
    ratio = my_lot / mt5_lot if mt5_lot > 0 else 0
    status = "OK" if 0.8 <= ratio <= 1.2 else "ERREUR"
    
    print(f'{sym}:')
    print(f'  MT5: digits={digits}, contract={contract}, tick_size={tick_size}, tick_val={tick_value:.4f}, price={price:.2f}')
    print(f'  SL distance: {sl_distance:.4f} ({sl_distance/tick_size:.0f} ticks)')
    print(f'  Ma config: pip={my_pip}, val/lot={my_pip_val} -> Lot={my_lot:.2f}, Perte=${my_loss:.0f}')
    print(f'  MT5 reel:  tick={tick_size}, val={tick_value:.4f} -> Lot={mt5_lot:.2f}, Perte=${mt5_loss:.0f}')
    print(f'  Ratio: {ratio:.2f}x [{status}]')
    print()
    
    results.append({
        'symbol': sym,
        'my_lot': my_lot,
        'mt5_lot': mt5_lot,
        'ratio': ratio,
        'status': status
    })

mt5.shutdown()

print('='*100)
print('RESUME:')
print('='*100)
for r in results:
    emoji = "✅" if r['status'] == "OK" else "❌"
    print(f"  {emoji} {r['symbol']:12} | Ma config: {r['my_lot']:.2f} | MT5: {r['mt5_lot']:.2f} | Ratio: {r['ratio']:.2f}x | {r['status']}")

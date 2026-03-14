#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Test calcul lots pour les 9 symboles"""

symbols = ['EURUSD', 'GBPUSD', 'XAUUSD', 'USDJPY', 'GBPJPY', 'EURJPY', 'US100.cash', 'US500.cash', 'XAGUSD']

def _get_symbol_pip_config(symbol):
    symbol_upper = symbol.upper()
    
    # Pip value (taille d'un pip/point)
    if symbol_upper.startswith('XAU') or 'XAUUSD' in symbol_upper:
        pip_value = 0.01
    elif symbol_upper.startswith('XAG') or 'XAGUSD' in symbol_upper:
        pip_value = 0.001
    elif any(idx in symbol_upper for idx in ['US30', 'US100', 'US500', 'GER', 'NAS', 'SPX', 'DJI']):
        pip_value = 1.0  # CORRIGE: Indices en POINTS
    elif 'JPY' in symbol_upper:
        pip_value = 0.001
    else:
        pip_value = 0.00001
    
    # Pip value per lot
    if symbol_upper.startswith('XAU') or 'XAUUSD' in symbol_upper:
        pip_value_per_lot = 1.0
    elif symbol_upper.startswith('XAG') or 'XAGUSD' in symbol_upper:
        pip_value_per_lot = 5.0
    elif 'US100' in symbol_upper or 'NAS100' in symbol_upper:
        pip_value_per_lot = 1.0  # CORRIGE: $1 par point
    elif 'US500' in symbol_upper or 'SPX500' in symbol_upper:
        pip_value_per_lot = 1.0  # CORRIGE: $1 par point
    elif 'US30' in symbol_upper:
        pip_value_per_lot = 1.0
    elif 'JPY' in symbol_upper:
        pip_value_per_lot = 0.64
    else:
        pip_value_per_lot = 1.0
    
    return pip_value, pip_value_per_lot

prices = {
    'EURUSD': 1.04, 'GBPUSD': 1.25, 'XAUUSD': 2600, 'USDJPY': 157,
    'GBPJPY': 196, 'EURJPY': 163, 'US100.cash': 21500, 'US500.cash': 5900, 'XAGUSD': 29.5
}

capital = 10000
risk_pct = 0.01
risk_amount = capital * risk_pct

print('='*85)
print('TEST CALCUL LOTS CORRIGE - 9 SYMBOLES')
print('='*85)
print(f'Capital: {capital} EUR | Risque: {risk_pct*100}% = {risk_amount} EUR')
print()

for symbol in symbols:
    price = prices[symbol]
    pip_value, pip_value_per_lot = _get_symbol_pip_config(symbol)
    
    sl_distance = price * 0.01
    sl_pips = sl_distance / pip_value
    
    if pip_value_per_lot > 0 and sl_pips > 0:
        lot_size = risk_amount / (sl_pips * pip_value_per_lot)
        lot_size = max(0.01, min(lot_size, 100.0))
    else:
        lot_size = 0.01
    
    loss_if_sl = sl_pips * lot_size * pip_value_per_lot
    status = "OK" if abs(loss_if_sl - risk_amount) < 5 else "ERREUR"
    
    print(f'{symbol:12} | Prix={price:>8.2f} | SL={sl_distance:>7.4f} | Pip={pip_value:>8.5f} | Val/lot={pip_value_per_lot:>5.2f} | Lot={lot_size:>6.2f} | Perte={loss_if_sl:>6.0f}EUR | {status}')

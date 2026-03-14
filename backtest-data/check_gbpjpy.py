import MetaTrader5 as mt5
from datetime import datetime
mt5.initialize()

positions = mt5.positions_get()
print('=== Positions Ouvertes ===')
for p in positions:
    typ = "BUY" if p.type == 0 else "SELL"
    open_time = datetime.fromtimestamp(p.time)
    
    # Calculate RR
    if p.type == 0:  # BUY
        sl_dist = p.price_open - p.sl
        tp_dist = p.tp - p.price_open
    else:
        sl_dist = p.sl - p.price_open
        tp_dist = p.price_open - p.tp
    rr = tp_dist / sl_dist if sl_dist > 0 else 0
    
    print(f'{p.symbol}: {typ} @ {p.price_open:.5f}')
    print(f'  SL: {p.sl:.5f} | TP: {p.tp:.5f} | RR: {rr:.2f}')
    print(f'  Open: {open_time} | Profit: {p.profit:.2f}')
    if rr < 2.0:
        print(f'  [!] RR too low!')
    print()

# GBPJPY
gbpjpy = [p for p in positions if 'GBPJPY' in p.symbol]
if gbpjpy:
    p = gbpjpy[0]
    print('=== GBPJPY Analysis ===')
    typ = "BUY" if p.type == 0 else "SELL"
    print(f'Type: {typ}')
    print(f'Entry: {p.price_open:.3f}')
    print(f'SL: {p.sl:.3f}')
    print(f'TP: {p.tp:.3f}')
    print(f'Current: {p.price_current:.3f}')
    print(f'Profit: {p.profit:.2f}')
    
    if p.type == 0:
        sl_dist = p.price_open - p.sl
        tp_dist = p.tp - p.price_open
    else:
        sl_dist = p.sl - p.price_open
        tp_dist = p.price_open - p.tp
    rr = tp_dist / sl_dist if sl_dist > 0 else 0
    print(f'RR: {rr:.2f}')
    
    # Check if SL/TP are reasonable
    print()
    if rr >= 2.0:
        print('[OK] RR >= 2.0')
    else:
        print('[!] RR < 2.0')
else:
    print('No GBPJPY position found')

mt5.shutdown()

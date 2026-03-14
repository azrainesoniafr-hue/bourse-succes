#!/usr/bin/env python
# Analyse positions indices CORRIGEE

positions = [
    {'symbol': 'US100.cash', 'lot': 0.06, 'entry': 25650.55, 'sl': 25612.3},
    {'symbol': 'US500.cash', 'lot': 0.21, 'entry': 6925.08, 'sl': 6920.2}
]

print('='*60)
print('VERIFICATION POSITIONS INDICES')
print('='*60)

for pos in positions:
    sl_dist = abs(pos['entry'] - pos['sl'])
    
    # Avec config corrigee: pip=1.0, val=1.0
    loss = sl_dist * 1.0 * pos['lot']
    
    print(f"\n{pos['symbol']}:")
    print(f"  Entry: {pos['entry']}")
    print(f"  SL: {pos['sl']}")
    print(f"  SL distance: {sl_dist:.2f} points")
    print(f"  Lot actuel: {pos['lot']}")
    print(f"  Perte au SL: ${loss:.2f}")

# Capital 10000, risque 1% = 100 EUR
print("\n" + "="*60)
print("LOT CORRECT pour risquer 100 EUR:")
print("="*60)
for pos in positions:
    sl_dist = abs(pos['entry'] - pos['sl'])
    lot_correct = 100 / (sl_dist * 1.0)
    ratio = lot_correct / pos['lot']
    print(f"  {pos['symbol']}: lot_correct={lot_correct:.2f} | actuel={pos['lot']} | ratio={ratio:.1f}x")

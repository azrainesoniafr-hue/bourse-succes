import sys
sys.path.insert(0, 'backend')

from paper_trading.paper_engine import _pip_size, _pip_value_per_lot, _calc_pips, _calc_profit

print("=== PIP SIZE ===")
for sym in ['EURUSD','GBPJPY','XAUUSD','XAGUSD','US30.cash','US100.cash','BTCUSD','NZDUSD']:
    print(f"  {sym:14} pip_size={_pip_size(sym)}")

print("\n=== PIP VALUE PER LOT ===")
for sym, price in [('EURUSD',1.18),('GBPJPY',208.9),('XAUUSD',5150),('XAGUSD',86.5),
                    ('US30.cash',49400),('US100.cash',24850),('BTCUSD',100000),('NZDUSD',0.596)]:
    print(f"  {sym:14} pip_val=${_pip_value_per_lot(sym, price)}/pip/lot")

print("\n=== PROFIT TESTS (1 lot, entry -> exit, 10 pips move) ===")
tests = [
    ('EURUSD',   'BUY', 1.18000, 1.18100, 1.0, "expected $100"),
    ('GBPJPY',   'BUY', 208.000, 208.100, 1.0, "expected ~$48"),
    ('XAUUSD',   'BUY', 5150.00, 5151.00, 1.0, "expected $100"),
    ('XAGUSD',   'BUY', 86.000,  86.100,  1.0, "expected $500"),
    ('US30.cash', 'BUY', 49400,  49410,   1.0, "expected $10"),
    ('US100.cash','BUY', 24850,  24860,   1.0, "expected $10"),
    ('BTCUSD',   'BUY', 100000, 100010,   1.0, "expected $10"),
]
for sym, act, en, ex, vol, expect in tests:
    pips = _calc_pips(en, ex, act, sym)
    profit = _calc_profit(en, ex, act, vol, sym)
    print(f"  {sym:14} {pips:+7.1f} pips  profit=${profit:+8.2f}  ({expect})")

print("\n=== VOLUME TESTS (balance=$10k, risk=0.5%, various SL distances) ===")
# Simulate _calc_volume
balance = 10000
risk_pct = 0.5 / 100
risk_usd = balance * risk_pct  # $50

vol_tests = [
    ('EURUSD',   1.18000, 1.17850, "SL=15 pips"),
    ('XAGUSD',   86.500,  86.200,  "SL=30 pips"),
    ('US30.cash', 49400,  49350,   "SL=50 pips"),
    ('US100.cash',24850,  24800,   "SL=50 pips"),
    ('XAUUSD',   5150.00, 5145.00, "SL=50 pips"),
    ('GBPJPY',   208.900, 208.650, "SL=25 pips"),
]
for sym, entry, sl, desc in vol_tests:
    ps = _pip_size(sym)
    pv = _pip_value_per_lot(sym, entry)
    sl_dist = abs(entry - sl)
    sl_pips = sl_dist / ps
    vol = risk_usd / (sl_pips * pv) if (sl_pips * pv) > 0 else 0.01
    vol = max(0.01, min(round(vol, 2), 10.0))
    print(f"  {sym:14} {desc:14} sl_pips={sl_pips:6.1f} pip_val=${pv:5.1f} -> volume={vol} lots")

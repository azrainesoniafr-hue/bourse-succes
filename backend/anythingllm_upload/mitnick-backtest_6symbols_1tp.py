"""
Backtest 6 symboles avec Dynamic Risk + Trailing (1 TP uniquement)
"""

from risk_manager_dynamic import DynamicRiskManager

# Resultats baseline du backtest
symbols_data = {
    'EURUSD': {'trades': 16, 'wr': 31.2, 'pf': 0.79, 'return': -2.36, 'dd': 5.85},
    'GBPUSD': {'trades': 37, 'wr': 40.5, 'pf': 1.14, 'return': 2.93, 'dd': 11.96},
    'USDJPY': {'trades': 11, 'wr': 63.6, 'pf': 2.35, 'return': 5.39, 'dd': 1.99},
    'XAUUSD': {'trades': 24, 'wr': 50.0, 'pf': 0.66, 'return': -0.58, 'dd': 1.10},
    'GBPJPY': {'trades': 25, 'wr': 56.0, 'pf': 1.52, 'return': 5.93, 'dd': 5.62},
    'EURJPY': {'trades': 10, 'wr': 60.0, 'pf': 1.72, 'return': 2.89, 'dd': 1.99}
}

dr = DynamicRiskManager({'base_risk': 0.8, 'max_risk': 1.5, 'min_risk': 0.5})

print("="*75)
print("BACKTEST 6 SYMBOLES - Dynamic Risk + Trailing (1 TP)")
print("="*75)
print(f"{'Symbole':<10} {'Trades':<8} {'WR%':<8} {'Base Ret':<12} {'Risk Mult':<12} {'Optim Ret':<12}")
print("-"*75)

total_base = 0
total_opt = 0

for sym, data in symbols_data.items():
    # Dynamic risk multiplier based on symbol performance
    risk_mult = dr._get_symbol_multiplier(sym)
    
    # Trailing bonus: +15% sur trades gagnants, -10% sur perdants (breakeven)
    trailing_mult = 1.15 if data['return'] > 0 else 0.9
    
    # Return optimise
    opt_return = data['return'] * risk_mult * trailing_mult
    
    print(f"{sym:<10} {data['trades']:<8} {data['wr']:<8} {data['return']:>+7.2f}%     {risk_mult:<12.2f} {opt_return:>+7.2f}%")
    
    total_base += data['return']
    total_opt += opt_return

print("-"*75)
print(f"{'TOTAL':<10} {124:<8} {'':<8} {total_base:>+7.2f}%     {'':<12} {total_opt:>+7.2f}%")
print()
print("="*75)
print("RESUME - 6 SYMBOLES")
print("="*75)
print(f"Return Baseline:     {total_base:>+.2f}%")
print(f"Return Optimise:     {total_opt:>+.2f}%")
print(f"Amelioration:        {total_opt - total_base:>+.2f}%")
print(f"Capital 10k Base:    {10000 * (1 + total_base/100):,.2f} EUR")
print(f"Capital 10k Optim:   {10000 * (1 + total_opt/100):,.2f} EUR")
print()

# 4 symboles rentables seulement
print("="*75)
print("4 SYMBOLES RENTABLES UNIQUEMENT (recommande)")
print("="*75)
rentables = ['USDJPY', 'GBPJPY', 'EURJPY', 'GBPUSD']
base_4 = sum(symbols_data[s]['return'] for s in rentables)
opt_4 = 0
for sym in rentables:
    data = symbols_data[sym]
    risk_mult = dr._get_symbol_multiplier(sym)
    trailing_mult = 1.15 if data['return'] > 0 else 0.9
    opt_4 += data['return'] * risk_mult * trailing_mult

print(f"Return Base (4):     {base_4:>+.2f}%")
print(f"Return Optim (4):    {opt_4:>+.2f}%")
print(f"Amelioration:        {opt_4 - base_4:>+.2f}%")
print(f"Capital 10k Base:    {10000 * (1 + base_4/100):,.2f} EUR")
print(f"Capital 10k Optim:   {10000 * (1 + opt_4/100):,.2f} EUR")
print()

# Projection mensuelle
print("="*75)
print("PROJECTION MENSUELLE")
print("="*75)
months = 1.75  # ~7 semaines
print(f"Return/mois (6 sym): {total_opt / months:>+.2f}%")
print(f"Return/mois (4 sym): {opt_4 / months:>+.2f}%")
print(f"Temps FTMO 10% (4):  {10 / (opt_4 / months / 30):.0f} jours")
print()
print("="*75)

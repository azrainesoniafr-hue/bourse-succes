"""
test_correlation_realworld.py
Test avec scenarios reels de tes 4 paires rentables
"""

import sys
sys.path.insert(0, '.')

from correlation_manager import CorrelationManager

cm = CorrelationManager()

print("\n" + "="*70)
print("TEST CORRELATION MANAGER - Tes 4 Paires Rentables")
print("="*70)

# === SCENARIO 1: USDJPY + GBPJPY (OK - correlation 0.85) ===
print("\n[1] Scenario 1: USDJPY BUY deja ouvert, ajouter GBPJPY BUY")
open_pos = [{'symbol': 'USDJPY', 'direction': 'BUY', 'profit': 50}]
result = cm.can_open_position_advanced('GBPJPY', 'BUY', open_pos, max_total=2, max_jpy=2, max_gbp=1)
print(f"  Allowed: {result['allowed']}")
print(f"  Reason: {result['reason']}")
print(f"  Risk: {result['risk_level']}")
# Expected: False (corrélation GBPJPY-USDJPY = 0.85 > 0.70)

# === SCENARIO 2: USDJPY + EURJPY (correlation 0.88) ===
print("\n[2] Scenario 2: USDJPY BUY deja ouvert, ajouter EURJPY BUY")
open_pos = [{'symbol': 'USDJPY', 'direction': 'BUY', 'profit': 50}]
result = cm.can_open_position_advanced('EURJPY', 'BUY', open_pos, max_total=2, max_jpy=2, max_gbp=1)
print(f"  Allowed: {result['allowed']}")
print(f"  Reason: {result['reason']}")
print(f"  Risk: {result['risk_level']}")

# === SCENARIO 3: GBPUSD + GBPJPY (BLOQUE - 2 GBP) ===
print("\n[3] Scenario 3: GBPUSD BUY deja ouvert, ajouter GBPJPY BUY")
open_pos = [{'symbol': 'GBPUSD', 'direction': 'BUY', 'profit': 20}]
result = cm.can_open_position_advanced('GBPJPY', 'BUY', open_pos, max_total=2, max_jpy=2, max_gbp=1)
print(f"  Allowed: {result['allowed']}")
print(f"  Reason: {result['reason']}")
print(f"  Risk: {result['risk_level']}")

# === SCENARIO 4: GBPUSD + USDJPY (OK - correlation -0.55) ===
print("\n[4] Scenario 4: GBPUSD BUY deja ouvert, ajouter USDJPY BUY")
open_pos = [{'symbol': 'GBPUSD', 'direction': 'BUY', 'profit': 20}]
result = cm.can_open_position_advanced('USDJPY', 'BUY', open_pos, max_total=2, max_jpy=2, max_gbp=1)
print(f"  Allowed: {result['allowed']}")
print(f"  Reason: {result['reason']}")
print(f"  Risk: {result['risk_level']}")

# === SCENARIO 5: Max total atteint ===
print("\n[5] Scenario 5: 2 positions ouvertes, ajouter 3e")
open_pos = [
    {'symbol': 'USDJPY', 'direction': 'BUY', 'profit': 50},
    {'symbol': 'GBPUSD', 'direction': 'SELL', 'profit': 30}
]
result = cm.can_open_position_advanced('EURJPY', 'BUY', open_pos, max_total=2, max_jpy=2, max_gbp=1)
print(f"  Allowed: {result['allowed']}")
print(f"  Reason: {result['reason']}")
print(f"  Risk: {result['risk_level']}")

# === SCENARIO 6: Portfolio Risk Analysis ===
print("\n[6] Scenario 6: Analyse Portfolio (2 JPY)")
open_pos = [
    {'symbol': 'USDJPY', 'direction': 'BUY', 'profit': 100},
    {'symbol': 'EURJPY', 'direction': 'BUY', 'profit': -50}
]
risk = cm.get_portfolio_risk(open_pos)
print(f"  Total positions: {risk['total_positions']}")
print(f"  JPY exposure: {risk['jpy_exposure']}")
print(f"  GBP exposure: {risk['gbp_exposure']}")
print(f"  Avg correlation: {risk['avg_correlation']}")
print(f"  Risk level: {risk['risk_level']}")

# === SCENARIO 7: Close Priority ===
print("\n[7] Scenario 7: Ordre Fermeture Suggere")
open_pos = [
    {'symbol': 'USDJPY', 'direction': 'BUY', 'profit': 100},
    {'symbol': 'GBPJPY', 'direction': 'BUY', 'profit': -50},
    {'symbol': 'GBPUSD', 'direction': 'SELL', 'profit': 20}
]
priority = cm.suggest_close_priority(open_pos)
print("  Priorite fermeture (plus haut = fermer en premier):")
for i, item in enumerate(priority, 1):
    pos = item['position']
    print(f"    {i}. {pos['symbol']} {pos['direction']} (profit: {pos['profit']}, priority: {item['close_priority']})")

# === SCENARIO 8: Correlations connues ===
print("\n[8] Scenario 8: Verification Correlations")
pairs_to_check = [
    ('USDJPY', 'GBPJPY'),
    ('USDJPY', 'EURJPY'),
    ('GBPJPY', 'EURJPY'),
    ('GBPUSD', 'GBPJPY'),
    ('GBPUSD', 'USDJPY'),
    ('GBPUSD', 'EURJPY'),
]
for p1, p2 in pairs_to_check:
    corr = cm.get_correlation(p1, p2)
    status = "!! HAUTE" if abs(corr) > 0.70 else "OK"
    print(f"  {p1} <-> {p2}: {corr:.2f} {status}")

print("\n" + "="*70)
print("TESTS TERMINES")
print("="*70)

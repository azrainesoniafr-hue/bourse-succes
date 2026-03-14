#!/usr/bin/env python
"""Auto-start live trading after server startup"""
import requests
import time

BACKEND_URL = "http://localhost:5000"

print("=" * 50)
print("AUTO-START LIVE TRADING")
print("=" * 50)

# Wait for server to be ready
print("\n[1] Attente du serveur...")
for i in range(10):
    try:
        r = requests.get(f"{BACKEND_URL}/api/status", timeout=2)
        if r.status_code == 200:
            print("    [OK] Serveur pret")
            break
    except:
        pass
    time.sleep(1)
else:
    print("    [ERREUR] Serveur non disponible")
    exit(1)

# Enable all pairs
print("\n[2] Activation des paires...")
pairs = ['EURUSD', 'GBPUSD', 'USDJPY', 'GBPJPY', 'EURJPY', 'XAUUSD', 'XAGUSD', 'US100.cash', 'US500.cash']
try:
    r = requests.post(f"{BACKEND_URL}/api/live/pairs", json={"pairs": pairs}, timeout=5)
    print(f"    [OK] Paires activees: {len(pairs)}")
except Exception as e:
    print(f"    [WARN] {e}")

# Enable SMC_ICT_LIQUIDITY strategy
print("\n[3] Activation de la strategie SMC_ICT_LIQUIDITY...")
try:
    r = requests.post(f"{BACKEND_URL}/api/live/strategies", json={
        "strategies": {"SMC_ICT_LIQUIDITY": True}
    }, timeout=5)
    print("    [OK] Strategie activee")
except Exception as e:
    print(f"    [WARN] {e}")

# Start live trading
print("\n[4] Demarrage du live trading...")
try:
    r = requests.post(f"{BACKEND_URL}/api/live/start", timeout=10)
    if r.status_code == 200:
        print("    [OK] Live trading demarre!")
    else:
        print(f"    [WARN] Status: {r.status_code}")
except Exception as e:
    print(f"    [WARN] {e}")

print("\n" + "=" * 50)
print("LIVE TRADING ACTIF")
print("=" * 50)

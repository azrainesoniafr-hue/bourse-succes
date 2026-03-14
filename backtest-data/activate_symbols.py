import MetaTrader5 as mt5
import time
import sys
from mt5_credentials import MT5_LOGIN, MT5_PASSWORD, MT5_SERVER

# Initialiser MT5
if not mt5.initialize():
    print("ERREUR: MT5 non disponible")
    sys.exit(1)

if not mt5.login(MT5_LOGIN, password=MT5_PASSWORD, server=MT5_SERVER):
    print(f"ERREUR: Login MT5 echoue: {mt5.last_error()}")
    sys.exit(1)

symbols = ['EURUSD','GBPUSD','USDJPY','GBPJPY','EURJPY','XAUUSD','XAGUSD','US100.cash','US500.cash']

print("Activation des symboles...")
for s in symbols:
    result = mt5.symbol_select(s, True)
    print(f"  {s}: {'OK' if result else 'FAILED'}")

time.sleep(2)

print("\nVerification des donnees:")
for s in symbols:
    tick = mt5.symbol_info_tick(s)
    if tick:
        print(f"  {s}: bid={tick.bid:.5f} ask={tick.ask:.5f}")
    else:
        print(f"  {s}: NO DATA")

mt5.shutdown()

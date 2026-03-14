import MetaTrader5 as mt5
from datetime import datetime, timedelta
from mt5_credentials import MT5_LOGIN, MT5_PASSWORD, MT5_SERVER

if not mt5.initialize():
    print("MT5 init failed")
    exit()

if not mt5.login(MT5_LOGIN, password=MT5_PASSWORD, server=MT5_SERVER):
    print("Login failed")
    exit()

acc = mt5.account_info()
print("=" * 60)
print("ÉTAT DU COMPTE")
print("=" * 60)
print(f"Balance: ${acc.balance:.2f}")
print(f"Equity: ${acc.equity:.2f}")
print(f"Profit flottant: ${acc.profit:.2f}")
print()

# Historique des deals
print("=" * 60)
print("HISTORIQUE DES TRADES (24h)")
print("=" * 60)
deals = mt5.history_deals_get(datetime.now() - timedelta(days=1), datetime.now())
if deals:
    print(f"Total deals: {len(deals)}")
    for d in deals:
        if d.profit != 0 or d.type in [0, 1]:  # Entry/Exit avec profit
            time_str = datetime.fromtimestamp(d.time).strftime("%H:%M:%S")
            type_str = "BUY" if d.type == 0 else "SELL" if d.type == 1 else f"Type{d.type}"
            print(f"{time_str} | {d.symbol:10} | {type_str:4} | {d.volume:.2f}L | Price: {d.price:.5f} | PnL: ${d.profit:.2f}")
else:
    print("Aucun deal trouvé")

# Historique des ordres
print()
print("=" * 60)
print("HISTORIQUE DES ORDRES (24h)")
print("=" * 60)
orders = mt5.history_orders_get(datetime.now() - timedelta(days=1), datetime.now())
if orders:
    print(f"Total ordres: {len(orders)}")
    for o in orders[-20:]:
        time_str = datetime.fromtimestamp(o.time_setup).strftime("%H:%M:%S")
        type_str = "BUY" if o.type == 0 else "SELL" if o.type == 1 else f"Type{o.type}"
        state_str = "FILLED" if o.state == 1 else "CANCELED" if o.state == 2 else f"State{o.state}"
        print(f"{time_str} | {o.symbol:10} | {type_str:4} | {o.volume_initial:.2f}L | {state_str}")
else:
    print("Aucun ordre trouvé")

mt5.shutdown()

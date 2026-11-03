import os, sys
if os.getenv("DRY_RUN", "true").strip().lower() != "false":
    sys.exit("DRY_RUN=true: this script sends real orders to MT5. Set DRY_RUN=false to run it.")

import MetaTrader5 as mt5

mt5.initialize()

positions = mt5.positions_get()
print(f'Fermeture de {len(positions)} position(s)...')

for p in positions:
    symbol = p.symbol
    ticket = p.ticket
    volume = p.volume
    typ = p.type  # 0=BUY, 1=SELL
    
    # Pour fermer: inverser le type
    close_type = mt5.ORDER_TYPE_SELL if typ == 0 else mt5.ORDER_TYPE_BUY
    
    # Get current price
    tick = mt5.symbol_info_tick(symbol)
    price = tick.bid if typ == 0 else tick.ask
    
    request = {
        "action": mt5.TRADE_ACTION_DEAL,
        "symbol": symbol,
        "volume": volume,
        "type": close_type,
        "position": ticket,
        "price": price,
        "deviation": 20,
        "magic": 1234,
        "comment": "Close for RR fix",
        "type_time": mt5.ORDER_TIME_GTC,
        "type_filling": mt5.ORDER_FILLING_IOC,
    }
    
    result = mt5.order_send(request)
    
    if result.retcode == mt5.TRADE_RETCODE_DONE:
        print(f'  [OK] {symbol} ferme @ {price:.5f} (profit: {p.profit:.2f})')
    else:
        print(f'  [FAIL] {symbol}: {result.comment}')

print()
print('Done! Le bot va rouvrir avec le bon RR.')

mt5.shutdown()

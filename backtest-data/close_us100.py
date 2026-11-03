import os, sys
if os.getenv("DRY_RUN", "true").strip().lower() != "false":
    sys.exit("DRY_RUN=true: this script sends real orders to MT5. Set DRY_RUN=false to run it.")

import MetaTrader5 as mt5

mt5.initialize()

positions = mt5.positions_get(symbol="US100.cash")
if positions:
    p = positions[0]
    symbol = p.symbol
    ticket = p.ticket
    volume = p.volume
    typ = p.type
    
    close_type = mt5.ORDER_TYPE_BUY if typ == 1 else mt5.ORDER_TYPE_SELL
    tick = mt5.symbol_info_tick(symbol)
    price = tick.ask if typ == 1 else tick.bid
    
    request = {
        "action": mt5.TRADE_ACTION_DEAL,
        "symbol": symbol,
        "volume": volume,
        "type": close_type,
        "position": ticket,
        "price": price,
        "deviation": 20,
        "magic": 1234,
        "comment": "Close - contre tendance",
        "type_time": mt5.ORDER_TIME_GTC,
        "type_filling": mt5.ORDER_FILLING_IOC,
    }
    
    result = mt5.order_send(request)
    
    if result.retcode == mt5.TRADE_RETCODE_DONE:
        print(f'[OK] US100 ferme @ {price:.2f} (profit: {p.profit:.2f})')
    else:
        print(f'[FAIL] {result.comment}')
else:
    print('Pas de position US100')

mt5.shutdown()

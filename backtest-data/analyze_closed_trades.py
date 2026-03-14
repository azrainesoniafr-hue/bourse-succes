#!/usr/bin/env python
import sys
sys.stdout.reconfigure(encoding='utf-8')
from pymongo import MongoClient
import MetaTrader5 as mt5
from datetime import datetime, timedelta
import pandas as pd
from mt5_credentials import MT5_LOGIN, MT5_PASSWORD, MT5_SERVER

# MongoDB
client = MongoClient('mongodb://localhost:27017/')
db = client['msi_meta5_db']

symbols_to_analyze = ['USDJPY', 'XAUUSD', 'EURJPY', 'XAGUSD', 'GBPUSD', 'EURUSD']

print("=" * 80)
print("ANALYSE DES TRADES FERMES MANUELLEMENT")
print("=" * 80)

# Get executed trades from signal_logs
for symbol in symbols_to_analyze:
    logs = list(db.signal_logs.find({
        'symbol': symbol,
        'signal_executed': True
    }).sort('timestamp', -1).limit(5))
    
    if logs:
        print(f"\n{'='*80}")
        print(f"SYMBOLE: {symbol}")
        print("=" * 80)
        
        for l in logs:
            ts = str(l.get('timestamp', ''))[:19]
            direction = l.get('signal_direction', l.get('signal', ''))
            entry = l.get('entry_price', 0)
            sl = l.get('stop_loss_price', 0)
            tp = l.get('take_profit_price', 0)
            strategy = l.get('strategy_name', '')
            
            # Calculate SL distance
            if entry > 0 and sl > 0:
                if direction == 'BUY':
                    sl_dist = entry - sl
                else:
                    sl_dist = sl - entry
                sl_pct = (sl_dist / entry) * 100
            else:
                sl_dist = 0
                sl_pct = 0
            
            # Calculate RR
            if sl_dist > 0 and tp > 0:
                if direction == 'BUY':
                    tp_dist = tp - entry
                else:
                    tp_dist = entry - tp
                rr = tp_dist / sl_dist if sl_dist > 0 else 0
            else:
                rr = 0
            
            # Identify problems
            problems = []
            if sl_pct < 0.05:
                problems.append(f"SL trop proche ({sl_pct:.4f}%)")
            if sl_pct > 2.0:
                problems.append(f"SL trop loin ({sl_pct:.2f}%)")
            if rr < 1.5:
                problems.append(f"RR faible ({rr:.1f})")
            
            # Get details
            details = l.get('details', {})
            reasons = details.get('reasons', [])
            htf = details.get('htf_analysis', {})
            
            print(f"\n  Trade: {direction} @ {ts}")
            print(f"  Entry: {entry:.5f}")
            print(f"  SL: {sl:.5f} (distance: {sl_pct:.3f}%)")
            print(f"  TP: {tp:.5f} (RR: {rr:.1f})")
            
            if htf:
                print(f"  HTF Trend: {htf.get('trend', 'N/A')}")
                print(f"  Zone: {htf.get('zone', 'N/A')}")
                print(f"  Price Action: {htf.get('price_action', 'N/A')}")
            
            if reasons:
                print(f"  Raisons: {', '.join(reasons[:3])}")
            
            if problems:
                print(f"  >>> PROBLEMES: {', '.join(problems)}")
            else:
                print(f"  Status: OK")

# Now check current market vs when trades were opened
print("\n" + "=" * 80)
print("VERIFICATION: Direction du marche au moment des trades")
print("=" * 80)

if not mt5.initialize():
    print("MT5 init failed")
else:
    if mt5.login(MT5_LOGIN, password=MT5_PASSWORD, server=MT5_SERVER):
        for symbol in ['USDJPY', 'XAUUSD', 'EURJPY']:
            rates = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_H4, 0, 20)
            if rates is not None:
                df = pd.DataFrame(rates)
                df['time'] = pd.to_datetime(df['time'], unit='s')
                
                # Check 08:00-09:00 timeframe (when trades were opened)
                morning_candles = df[df['time'].dt.hour.isin([4, 8])]
                
                print(f"\n{symbol}:")
                for _, c in morning_candles.iterrows():
                    change = ((c['close'] - c['open']) / c['open']) * 100
                    direction = "HAUSSE" if change > 0 else "BAISSE"
                    print(f"  {c['time'].strftime('%d/%m %H:%M')}: {direction} {change:+.3f}%")
                
                # Overall trend today
                first_open = df.iloc[-6]['open']  # 24h ago
                last_close = df.iloc[-1]['close']
                total_change = ((last_close - first_open) / first_open) * 100
                trend = "HAUSSIER" if total_change > 0.1 else "BAISSIER" if total_change < -0.1 else "NEUTRE"
                print(f"  TENDANCE 24h: {trend} ({total_change:+.3f}%)")
    
    mt5.shutdown()

print("\n" + "=" * 80)
print("CONCLUSION")
print("=" * 80)

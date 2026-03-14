#!/usr/bin/env python
# -*- coding: utf-8 -*-
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import MetaTrader5 as mt5
import pandas as pd
from datetime import datetime
from FTMO_SMC_ICT_BEST import calculate_indicators, analyze_signal

mt5.initialize()

def get_data(sym, tf, days):
    rates = mt5.copy_rates_from(sym, tf, datetime.now(), days*24*4)
    df = pd.DataFrame(rates)
    df['time'] = pd.to_datetime(df['time'], unit='s')
    df.set_index('time', inplace=True)
    return calculate_indicators(df)

def backtest(df_h4, df_m15, df_m5, rr, hours, buy_en, sell_en):
    capital = 100000
    trades = []
    pos = None
    for i in range(100, len(df_m15)):
        t = df_m15.index[i]
        h = t.hour
        p = df_m15.iloc[i]['close']
        atr = df_m15.iloc[i].get('atr', p*0.005)
        if pos:
            if pos['type']=='buy':
                if df_m15.iloc[i]['low']<=pos['sl']: capital-=pos['r']; trades.append('L'); pos=None
                elif df_m15.iloc[i]['high']>=pos['tp']: capital+=pos['r']*rr; trades.append('W'); pos=None
            else:
                if df_m15.iloc[i]['high']>=pos['sl']: capital-=pos['r']; trades.append('L'); pos=None
                elif df_m15.iloc[i]['low']<=pos['tp']: capital+=pos['r']*rr; trades.append('W'); pos=None
        if not pos and h in hours:
            h4m = df_h4.index<=t
            m5m = df_m5.index<=t
            if h4m.sum()<50 or m5m.sum()<20: continue
            try: res = analyze_signal(df_h4[h4m], df_m15.iloc[:i+1], df_m5[m5m], i, 'US100')
            except: continue
            sig = res.get('signal','HOLD')
            if sig=='HOLD': continue
            if sig=='BUY' and not buy_en: continue
            if sig=='SELL' and not sell_en: continue
            rec = df_m15.iloc[max(0,i-20):i+1]
            r = capital*0.01
            if sig=='BUY':
                sl = rec['low'].min()-atr*0.3
                sd = p-sl
                tp = p+sd*rr
            else:
                sl = rec['high'].max()+atr*0.3
                sd = sl-p
                tp = p-sd*rr
            if sd<=0 or sd>p*0.02: continue
            pos = {'type':sig.lower(),'sl':sl,'tp':tp,'r':r}
    if not trades: return 0,0,0
    w = trades.count('W')
    return len(trades), w/len(trades)*100, capital-100000

df_h4 = get_data('US100.cash', mt5.TIMEFRAME_H4, 90)
df_m15 = get_data('US100.cash', mt5.TIMEFRAME_M15, 90)
df_m5 = get_data('US100.cash', mt5.TIMEFRAME_M5, 90)

print('=== RR=3.0 TESTS ===')
tests = [
    ('Toutes+Both', list(range(24)), True, True),
    ('NY+Both', list(range(14,23)), True, True),
    ('NY+BUY', list(range(14,23)), True, False),
    ('NY+SELL', list(range(14,23)), False, True),
    ('Toutes+BUY', list(range(24)), True, False),
    ('Toutes+SELL', list(range(24)), False, True),
]
for name, hrs, b, s in tests:
    t,wr,pnl = backtest(df_h4, df_m15, df_m5, 3.0, hrs, b, s)
    print(f'{name}: {t} trades, WR={wr:.1f}%, PnL=${pnl:,.0f}')

print()
print('=== RR=2.5 TESTS ===')
tests2 = [
    ('Toutes+Both', list(range(24)), True, True),
    ('NY+Both', list(range(14,23)), True, True),
    ('NY+BUY', list(range(14,23)), True, False),
]
for name, hrs, b, s in tests2:
    t,wr,pnl = backtest(df_h4, df_m15, df_m5, 2.5, hrs, b, s)
    print(f'{name}: {t} trades, WR={wr:.1f}%, PnL=${pnl:,.0f}')

mt5.shutdown()

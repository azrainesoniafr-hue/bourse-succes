#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Optimisation SIMPLE et RAPIDE - Test sur M15 uniquement"""
import sys
sys.path.insert(0, '..')
import pandas as pd
import numpy as np
import MetaTrader5 as mt5
import json

SYMBOLS = {
    'XAUUSD': {'mt5': 'XAUUSD', 'pip': 0.1, 'pv': 1.0},
    'EURJPY': {'mt5': 'EURJPY', 'pip': 0.01, 'pv': 0.67},
    'GBPJPY': {'mt5': 'GBPJPY', 'pip': 0.01, 'pv': 0.67},
    'EURUSD': {'mt5': 'EURUSD', 'pip': 0.0001, 'pv': 10.0},
    'GBPUSD': {'mt5': 'GBPUSD', 'pip': 0.0001, 'pv': 10.0},
    'USDJPY': {'mt5': 'USDJPY', 'pip': 0.01, 'pv': 0.67},
    'US100': {'mt5': 'US100.cash', 'pip': 0.1, 'pv': 0.1},
    'US500': {'mt5': 'US500.cash', 'pip': 0.1, 'pv': 0.5},
}

SL_MULTS = [1.5, 2.0, 2.5, 3.0]
RR_RATIOS = [2.5, 3.0, 3.5, 4.0, 5.0]

def calc_indicators(df):
    df['ma_fast'] = df['close'].rolling(20).mean()
    df['ma_slow'] = df['close'].rolling(50).mean()
    df['atr'] = (df['high'] - df['low']).rolling(14).mean()
    df['rsi'] = 50  # Simplified
    return df

def get_signal(df, idx):
    if idx < 60: return 'HOLD'
    c = df.iloc[idx]
    recent = df.iloc[idx-20:idx]
    
    # Simple trend + position
    trend_up = c['ma_fast'] > c['ma_slow']
    rng = recent['high'].max() - recent['low'].min()
    if rng == 0: return 'HOLD'
    pos = (c['close'] - recent['low'].min()) / rng
    
    # Momentum
    mom = (c['close'] - df.iloc[idx-5]['close']) / c['close'] * 100
    
    if trend_up and pos < 0.4 and mom > 0: return 'BUY'
    if not trend_up and pos > 0.6 and mom < 0: return 'SELL'
    return 'HOLD'

def backtest_symbol(sym, info, sl_mult, rr):
    rates = mt5.copy_rates_from_pos(info['mt5'], mt5.TIMEFRAME_M15, 0, 10000)
    if rates is None or len(rates) < 100: return None
    
    df = pd.DataFrame(rates)
    df['time'] = pd.to_datetime(df['time'], unit='s')
    df = calc_indicators(df)
    
    cap = 100000
    trades = []
    pos = None
    
    for idx in range(60, len(df)-1):
        # Check position
        if pos:
            bar = df.iloc[idx]
            if pos['type'] == 'BUY':
                if bar['low'] <= pos['sl']: 
                    pnl = -abs(pos['entry']-pos['sl'])/info['pip']*info['pv']*pos['size']
                    trades.append({'type':'BUY','pnl':pnl,'win':False})
                    pos = None
                elif bar['high'] >= pos['tp']:
                    pnl = abs(pos['tp']-pos['entry'])/info['pip']*info['pv']*pos['size']
                    trades.append({'type':'BUY','pnl':pnl,'win':True})
                    pos = None
            else:
                if bar['high'] >= pos['sl']:
                    pnl = -abs(pos['sl']-pos['entry'])/info['pip']*info['pv']*pos['size']
                    trades.append({'type':'SELL','pnl':pnl,'win':False})
                    pos = None
                elif bar['low'] <= pos['tp']:
                    pnl = abs(pos['entry']-pos['tp'])/info['pip']*info['pv']*pos['size']
                    trades.append({'type':'SELL','pnl':pnl,'win':True})
                    pos = None
        
        # New signal
        if not pos and df.iloc[idx]['time'].weekday() != 6:
            sig = get_signal(df, idx)
            if sig != 'HOLD':
                entry = df.iloc[idx+1]['open']
                atr = df.iloc[idx]['atr']
                if atr == 0: atr = entry * 0.005
                
                if sig == 'BUY':
                    sl = entry - atr * sl_mult
                    tp = entry + atr * sl_mult * rr
                else:
                    sl = entry + atr * sl_mult
                    tp = entry - atr * sl_mult * rr
                
                sl_dist = abs(entry - sl)
                size = min(cap * 0.01 / (sl_dist/info['pip']*info['pv']), 10)
                pos = {'type': sig, 'entry': entry, 'sl': sl, 'tp': tp, 'size': size}
    
    if not trades: return {'pnl':0,'n':0,'wr':0,'buy':0,'sell':0}
    
    return {
        'pnl': sum(t['pnl'] for t in trades),
        'n': len(trades),
        'wr': sum(1 for t in trades if t['win'])/len(trades)*100,
        'buy': sum(t['pnl'] for t in trades if t['type']=='BUY'),
        'sell': sum(t['pnl'] for t in trades if t['type']=='SELL'),
        'buy_n': sum(1 for t in trades if t['type']=='BUY'),
        'sell_n': sum(1 for t in trades if t['type']=='SELL')
    }

def main():
    if not mt5.initialize():
        print("MT5 error"); return
    
    print(f"MT5: {mt5.version()}")
    print("="*70)
    
    results = {}
    
    for sym, info in SYMBOLS.items():
        print(f"\n{sym}:", end=" ", flush=True)
        best = {'pnl': -999999}
        best_cfg = None
        
        for sl in SL_MULTS:
            for rr in RR_RATIOS:
                r = backtest_symbol(sym, info, sl, rr)
                if r and r['pnl'] > best['pnl']:
                    best = r
                    best_cfg = {'sl': sl, 'rr': rr}
                print(".", end="", flush=True)
        
        if best_cfg:
            print(f" SL={best_cfg['sl']} RR={best_cfg['rr']} => ${best['pnl']:,.0f} ({best['n']} trades, WR={best['wr']:.0f}%)")
            print(f"         BUY: {best.get('buy_n',0)} trades ${best['buy']:,.0f} | SELL: {best.get('sell_n',0)} trades ${best['sell']:,.0f}")
            results[sym] = {'cfg': best_cfg, 'pnl': best['pnl'], 'trades': best['n'], 'wr': best['wr'],
                           'buy_pnl': best['buy'], 'sell_pnl': best['sell']}
        else:
            print(" NO DATA")
    
    mt5.shutdown()
    
    print("\n" + "="*70)
    print("RESUME FINAL")
    print("="*70)
    total = 0
    for sym, r in results.items():
        print(f"{sym:<8} SL={r['cfg']['sl']} RR={r['cfg']['rr']} ${r['pnl']:>10,.0f} WR={r['wr']:.0f}%")
        total += r['pnl']
    print(f"\nTOTAL: ${total:,.0f} (+{total/100000*100:.0f}%)")
    
    with open('optim_final.json', 'w') as f:
        json.dump(results, f, indent=2)
    print("Saved: optim_final.json")

if __name__ == '__main__':
    main()

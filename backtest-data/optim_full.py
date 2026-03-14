#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Optimisation COMPLETE avec indicateurs SMC/ICT"""
import sys
sys.path.insert(0, '..')
import pandas as pd
import numpy as np
import MetaTrader5 as mt5
import json
from FTMO_SMC_ICT_BEST import calculate_indicators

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

# Paramètres à tester
SL_TYPES = ['ATR_1.5', 'ATR_2.0', 'ATR_2.5', 'SWING']
RR_RATIOS = [2.5, 3.0, 3.5, 4.0, 5.0]
ENTRY_TYPES = ['MARKET', 'LIMIT_PULLBACK']

def get_signal_full(df_h4, df_m15, idx):
    """Signal avec indicateurs SMC complets"""
    if idx < 50: return 'HOLD', 0, 0
    
    c = df_m15.iloc[idx]
    t = df_m15.index[idx]
    price = c['close']
    
    if t.weekday() == 6: return 'HOLD', 0, 0
    
    # HTF
    h4_mask = df_h4.index <= t
    if h4_mask.sum() < 20: return 'HOLD', 0, 0
    h4 = df_h4[h4_mask].iloc[-20:]
    
    sb = ss = 0
    
    # Trend
    if h4.iloc[-1]['ma_fast'] > h4.iloc[-1]['ma_slow']: sb += 3
    else: ss += 3
    
    # Zone
    rng = h4['high'].max() - h4['low'].min()
    if rng > 0:
        pos = (price - h4['low'].min()) / rng * 100
        if pos < 30: sb += 3
        elif pos < 50: sb += 1
        elif pos > 70: ss += 3
        elif pos > 50: ss += 1
    
    # Structure M15
    if c.get('structure_bullish', False): sb += 2
    if c.get('structure_bearish', False): ss += 2
    if c.get('ob_bullish', False): sb += 2
    if c.get('ob_bearish', False): ss += 2
    if c.get('liq_swept_low', False): sb += 2
    if c.get('liq_swept_high', False): ss += 2
    if c.get('fvg_up', False): sb += 1
    if c.get('fvg_down', False): ss += 1
    
    if sb >= 6 and sb - ss >= 2: return 'BUY', sb, ss
    if ss >= 6 and ss - sb >= 2: return 'SELL', sb, ss
    return 'HOLD', sb, ss

def calc_sl(sig, entry, atr, m15_recent, sl_type):
    """Calcule SL selon le type"""
    if sl_type == 'ATR_1.5':
        return entry - atr*1.5 if sig=='BUY' else entry + atr*1.5
    elif sl_type == 'ATR_2.0':
        return entry - atr*2.0 if sig=='BUY' else entry + atr*2.0
    elif sl_type == 'ATR_2.5':
        return entry - atr*2.5 if sig=='BUY' else entry + atr*2.5
    elif sl_type == 'SWING':
        if sig == 'BUY':
            sw = m15_recent['low'].min() if 'swing_low' not in m15_recent else m15_recent['swing_low'].iloc[-1]
            return min(entry - atr*1.0, sw * 0.998)
        else:
            sw = m15_recent['high'].max() if 'swing_high' not in m15_recent else m15_recent['swing_high'].iloc[-1]
            return max(entry + atr*1.0, sw * 1.002)
    return entry - atr*2.0 if sig=='BUY' else entry + atr*2.0

def get_entry(sig, df_m15, idx, entry_type):
    """Calcule prix d'entrée"""
    if entry_type == 'MARKET':
        return df_m15.iloc[idx+1]['open']
    
    # LIMIT_PULLBACK
    m15_recent = df_m15.iloc[max(0,idx-10):idx+1]
    atr = df_m15.iloc[idx].get('atr', df_m15.iloc[idx]['close']*0.005)
    
    if sig == 'BUY':
        limit = m15_recent['low'].min() + atr*0.2
        # Check if filled in next 3 bars
        for i in range(idx+1, min(idx+4, len(df_m15))):
            if df_m15.iloc[i]['low'] <= limit:
                return limit
        return df_m15.iloc[idx+1]['open']
    else:
        limit = m15_recent['high'].max() - atr*0.2
        for i in range(idx+1, min(idx+4, len(df_m15))):
            if df_m15.iloc[i]['high'] >= limit:
                return limit
        return df_m15.iloc[idx+1]['open']

def backtest(df_h4, df_m15, sl_type, rr, entry_type, pip, pv):
    """Backtest une config"""
    cap = 100000
    trades = []
    pos = None
    
    for idx in range(50, len(df_m15)-5):
        t = df_m15.index[idx]
        
        if pos:
            bar = df_m15.iloc[idx]
            hit = None
            if pos['sig'] == 'BUY':
                if bar['low'] <= pos['sl']: hit = 'SL'
                elif bar['high'] >= pos['tp']: hit = 'TP'
            else:
                if bar['high'] >= pos['sl']: hit = 'SL'
                elif bar['low'] <= pos['tp']: hit = 'TP'
            
            if hit:
                exit_p = pos['sl'] if hit=='SL' else pos['tp']
                if pos['sig']=='BUY':
                    pnl = (exit_p - pos['entry'])/pip*pv*pos['size']
                else:
                    pnl = (pos['entry'] - exit_p)/pip*pv*pos['size']
                trades.append({'sig':pos['sig'],'pnl':pnl,'win':hit=='TP'})
                pos = None
        
        if not pos:
            sig, sb, ss = get_signal_full(df_h4, df_m15, idx)
            if sig != 'HOLD':
                entry = get_entry(sig, df_m15, idx, entry_type)
                atr = df_m15.iloc[idx].get('atr', entry*0.005)
                m15_recent = df_m15.iloc[max(0,idx-20):idx+1]
                
                sl = calc_sl(sig, entry, atr, m15_recent, sl_type)
                sl_dist = abs(entry - sl)
                if sl_dist == 0: continue
                
                if sig == 'BUY':
                    tp = entry + sl_dist * rr
                else:
                    tp = entry - sl_dist * rr
                
                size = min(cap*0.01/(sl_dist/pip*pv), 10)
                pos = {'sig':sig,'entry':entry,'sl':sl,'tp':tp,'size':size}
    
    if not trades: return None
    return {
        'pnl': sum(t['pnl'] for t in trades),
        'n': len(trades),
        'wr': sum(1 for t in trades if t['win'])/len(trades)*100,
        'buy_pnl': sum(t['pnl'] for t in trades if t['sig']=='BUY'),
        'sell_pnl': sum(t['pnl'] for t in trades if t['sig']=='SELL'),
        'buy_n': sum(1 for t in trades if t['sig']=='BUY'),
        'sell_n': sum(1 for t in trades if t['sig']=='SELL')
    }

def optimize_symbol(sym, info):
    print(f"\n{sym}:", flush=True)
    
    # Load data
    h4 = mt5.copy_rates_from_pos(info['mt5'], mt5.TIMEFRAME_H4, 0, 2000)
    m15 = mt5.copy_rates_from_pos(info['mt5'], mt5.TIMEFRAME_M15, 0, 10000)
    
    if h4 is None or m15 is None or len(h4)<100 or len(m15)<100:
        print("  NO DATA", flush=True)
        return None
    
    df_h4 = pd.DataFrame(h4)
    df_h4['time'] = pd.to_datetime(df_h4['time'], unit='s')
    df_h4.set_index('time', inplace=True)
    df_h4 = calculate_indicators(df_h4)
    
    df_m15 = pd.DataFrame(m15)
    df_m15['time'] = pd.to_datetime(df_m15['time'], unit='s')
    df_m15.set_index('time', inplace=True)
    df_m15 = calculate_indicators(df_m15)
    
    print(f"  Period: {df_m15.index[0].date()} -> {df_m15.index[-1].date()}", flush=True)
    
    best = {'pnl': -999999}
    best_cfg = None
    n = 0
    
    for sl_type in SL_TYPES:
        for rr in RR_RATIOS:
            for entry in ENTRY_TYPES:
                r = backtest(df_h4, df_m15, sl_type, rr, entry, info['pip'], info['pv'])
                if r and r['pnl'] > best['pnl']:
                    best = r
                    best_cfg = {'sl': sl_type, 'rr': rr, 'entry': entry}
                n += 1
                if n % 10 == 0: print(".", end="", flush=True)
    
    if best_cfg:
        print(f"\n  BEST: SL={best_cfg['sl']} RR={best_cfg['rr']} {best_cfg['entry']}", flush=True)
        print(f"  ${best['pnl']:,.0f} | {best['n']} trades | WR={best['wr']:.0f}%", flush=True)
        print(f"  BUY: {best['buy_n']} trades ${best['buy_pnl']:,.0f} | SELL: {best['sell_n']} trades ${best['sell_pnl']:,.0f}", flush=True)
        
        # Test si SELL rentable ou non
        sell_ok = best['sell_pnl'] > 0
        buy_ok = best['buy_pnl'] > 0
        
        return {
            'cfg': best_cfg,
            'pnl': best['pnl'],
            'trades': best['n'],
            'wr': best['wr'],
            'buy_pnl': best['buy_pnl'],
            'sell_pnl': best['sell_pnl'],
            'buy_n': best['buy_n'],
            'sell_n': best['sell_n'],
            'enable_buy': buy_ok,
            'enable_sell': sell_ok
        }
    return None

def main():
    if not mt5.initialize():
        print("MT5 error"); return
    
    print(f"MT5: {mt5.version()}")
    print("="*70)
    print("OPTIMISATION COMPLETE - 8 SYMBOLES")
    print(f"Configs: {len(SL_TYPES)}x{len(RR_RATIOS)}x{len(ENTRY_TYPES)} = {len(SL_TYPES)*len(RR_RATIOS)*len(ENTRY_TYPES)} par symbole")
    print("="*70)
    
    results = {}
    for sym, info in SYMBOLS.items():
        r = optimize_symbol(sym, info)
        if r: results[sym] = r
    
    mt5.shutdown()
    
    print("\n" + "="*70)
    print("CONFIGURATIONS OPTIMALES PAR SYMBOLE")
    print("="*70)
    
    total = 0
    for sym, r in results.items():
        c = r['cfg']
        buy_str = "BUY OK" if r['enable_buy'] else "NO BUY"
        sell_str = "SELL OK" if r['enable_sell'] else "NO SELL"
        print(f"{sym:<8} SL={c['sl']:<8} RR={c['rr']} {c['entry']:<15} ${r['pnl']:>10,.0f} | {buy_str} | {sell_str}")
        total += r['pnl']
    
    print("-"*70)
    print(f"TOTAL: ${total:,.0f} (+{total/100000*100:.0f}%)")
    
    with open('optim_full_results.json', 'w') as f:
        json.dump(results, f, indent=2)
    print("\nSaved: optim_full_results.json")

if __name__ == '__main__':
    main()

#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Optimisation RAPIDE par symbole - Version simplifiée
"""
import sys, os
sys.path.insert(0, '..')

import pandas as pd
import numpy as np
from datetime import datetime
import json
import MetaTrader5 as mt5

from FTMO_SMC_ICT_BEST import calculate_indicators

# 8 symboles
SYMBOLS = {
    'XAUUSD': {'mt5': 'XAUUSD', 'pip_size': 0.1, 'pip_value': 1.0},
    'EURJPY': {'mt5': 'EURJPY', 'pip_size': 0.01, 'pip_value': 0.67},
    'GBPJPY': {'mt5': 'GBPJPY', 'pip_size': 0.01, 'pip_value': 0.67},
    'EURUSD': {'mt5': 'EURUSD', 'pip_size': 0.0001, 'pip_value': 10.0},
    'GBPUSD': {'mt5': 'GBPUSD', 'pip_size': 0.0001, 'pip_value': 10.0},
    'USDJPY': {'mt5': 'USDJPY', 'pip_size': 0.01, 'pip_value': 0.67},
    'US100': {'mt5': 'US100.cash', 'pip_size': 0.1, 'pip_value': 0.1},
    'US500': {'mt5': 'US500.cash', 'pip_size': 0.1, 'pip_value': 0.5},
}

# Configs à tester (réduites)
SL_MULTS = [1.5, 2.0, 2.5]
RR_RATIOS = [2.5, 3.0, 3.5, 4.0]
ENTRY_TYPES = ['MARKET', 'LIMIT']

CAPITAL = 100000
RISK = 0.01

def get_data(symbol_mt5, tf, bars):
    rates = mt5.copy_rates_from_pos(symbol_mt5, tf, 0, bars)
    if rates is None: return pd.DataFrame()
    df = pd.DataFrame(rates)
    df['time'] = pd.to_datetime(df['time'], unit='s')
    df.set_index('time', inplace=True)
    return df

def get_signal(df_h4, df_m15, idx):
    if idx < 50: return 'HOLD', 0, 0
    
    current = df_m15.iloc[idx]
    current_time = df_m15.index[idx]
    price = current['close']
    
    if current_time.weekday() == 6: return 'HOLD', 0, 0
    
    score_buy = score_sell = 0
    
    h4_mask = df_h4.index <= current_time
    if h4_mask.sum() < 20: return 'HOLD', 0, 0
    h4 = df_h4[h4_mask].iloc[-20:]
    
    # Trend
    if h4.iloc[-1]['ma_fast'] > h4.iloc[-1]['ma_slow']: score_buy += 3
    else: score_sell += 3
    
    # Zone
    rng = h4['high'].max() - h4['low'].min()
    if rng > 0:
        pos = (price - h4['low'].min()) / rng * 100
        if pos < 35: score_buy += 2
        elif pos > 65: score_sell += 2
    
    # Structure
    if current.get('structure_bullish', False): score_buy += 2
    if current.get('structure_bearish', False): score_sell += 2
    if current.get('ob_bullish', False): score_buy += 2
    if current.get('ob_bearish', False): score_sell += 2
    if current.get('liq_swept_low', False): score_buy += 2
    if current.get('liq_swept_high', False): score_sell += 2
    
    if score_buy >= 6 and score_buy - score_sell >= 2: return 'BUY', score_buy, score_sell
    if score_sell >= 6 and score_sell - score_buy >= 2: return 'SELL', score_buy, score_sell
    return 'HOLD', score_buy, score_sell

def backtest(df_h4, df_m15, df_m5, sl_mult, rr, entry_type, pip_size, pip_value):
    capital = CAPITAL
    max_cap = CAPITAL
    max_dd = 0
    trades = []
    pos = None
    
    for idx in range(50, len(df_m15) - 5):
        current_time = df_m15.index[idx]
        
        if pos:
            m5_mask = (df_m5.index > pos['entry_time']) & (df_m5.index <= current_time)
            for _, bar in df_m5[m5_mask].iterrows():
                hit_sl = hit_tp = False
                if pos['sig'] == 'BUY':
                    if bar['low'] <= pos['sl']: hit_sl, exit_p = True, pos['sl']
                    elif bar['high'] >= pos['tp']: hit_tp, exit_p = True, pos['tp']
                else:
                    if bar['high'] >= pos['sl']: hit_sl, exit_p = True, pos['sl']
                    elif bar['low'] <= pos['tp']: hit_tp, exit_p = True, pos['tp']
                
                if hit_sl or hit_tp:
                    if pos['sig'] == 'BUY': pnl = (exit_p - pos['entry']) / pip_size * pip_value * pos['size']
                    else: pnl = (pos['entry'] - exit_p) / pip_size * pip_value * pos['size']
                    capital += pnl
                    max_cap = max(max_cap, capital)
                    dd = (max_cap - capital) / max_cap * 100
                    max_dd = max(max_dd, dd)
                    trades.append({'sig': pos['sig'], 'pnl': pnl, 'win': hit_tp})
                    pos = None
                    break
        
        if not pos:
            sig, sb, ss = get_signal(df_h4, df_m15, idx)
            if sig != 'HOLD':
                atr = df_m15.iloc[idx].get('atr', df_m15.iloc[idx]['close'] * 0.005)
                
                # Entry
                if entry_type == 'LIMIT':
                    m15_recent = df_m15.iloc[max(0,idx-10):idx+1]
                    if sig == 'BUY':
                        limit_p = m15_recent['low'].min()
                        filled = any(df_m15.iloc[i]['low'] <= limit_p for i in range(idx+1, min(idx+4, len(df_m15))))
                        entry = limit_p if filled else df_m15.iloc[idx+1]['open']
                    else:
                        limit_p = m15_recent['high'].max()
                        filled = any(df_m15.iloc[i]['high'] >= limit_p for i in range(idx+1, min(idx+4, len(df_m15))))
                        entry = limit_p if filled else df_m15.iloc[idx+1]['open']
                else:
                    entry = df_m15.iloc[idx+1]['open']
                
                # SL/TP
                if sig == 'BUY':
                    sl = entry - atr * sl_mult
                    tp = entry + (entry - sl) * rr
                else:
                    sl = entry + atr * sl_mult
                    tp = entry - (sl - entry) * rr
                
                sl_dist = abs(entry - sl)
                if sl_dist > 0:
                    size = min(capital * RISK / (sl_dist / pip_size * pip_value), 10)
                    pos = {'sig': sig, 'entry_time': df_m15.index[idx+1], 'entry': entry, 'sl': sl, 'tp': tp, 'size': size}
    
    if not trades: return {'pnl': 0, 'trades': 0, 'wr': 0, 'dd': 0, 'buy_pnl': 0, 'sell_pnl': 0}
    
    return {
        'pnl': sum(t['pnl'] for t in trades),
        'trades': len(trades),
        'wr': sum(1 for t in trades if t['win']) / len(trades) * 100,
        'dd': max_dd,
        'buy_pnl': sum(t['pnl'] for t in trades if t['sig'] == 'BUY'),
        'sell_pnl': sum(t['pnl'] for t in trades if t['sig'] == 'SELL'),
        'buy_n': sum(1 for t in trades if t['sig'] == 'BUY'),
        'sell_n': sum(1 for t in trades if t['sig'] == 'SELL')
    }

def optimize_symbol(sym, info):
    print(f"\n{'='*50}", flush=True)
    print(f"OPTIMISATION {sym}", flush=True)
    
    df_h4 = get_data(info['mt5'], mt5.TIMEFRAME_H4, 2000)
    df_m15 = get_data(info['mt5'], mt5.TIMEFRAME_M15, 10000)
    df_m5 = get_data(info['mt5'], mt5.TIMEFRAME_M5, 30000)
    
    if df_h4.empty or df_m15.empty or df_m5.empty:
        print(f"  ERREUR: Données manquantes", flush=True)
        return None
    
    print(f"  Période: {df_m15.index[0].date()} -> {df_m15.index[-1].date()}", flush=True)
    
    df_h4 = calculate_indicators(df_h4)
    df_m15 = calculate_indicators(df_m15)
    df_m5 = calculate_indicators(df_m5)
    
    results = []
    n_configs = len(SL_MULTS) * len(RR_RATIOS) * len(ENTRY_TYPES)
    print(f"  Test {n_configs} configs...", flush=True)
    
    for sl in SL_MULTS:
        for rr in RR_RATIOS:
            for entry in ENTRY_TYPES:
                r = backtest(df_h4, df_m15, df_m5, sl, rr, entry, info['pip_size'], info['pip_value'])
                r['cfg'] = {'sl': sl, 'rr': rr, 'entry': entry}
                results.append(r)
    
    results.sort(key=lambda x: x['pnl'], reverse=True)
    
    print(f"\n  TOP 3:", flush=True)
    for r in results[:3]:
        c = r['cfg']
        print(f"    SL={c['sl']} RR={c['rr']} {c['entry']:<6} => ${r['pnl']:>10,.0f} | {r['trades']} trades | WR={r['wr']:.0f}%", flush=True)
    
    best = results[0]
    print(f"\n  BEST: SL={best['cfg']['sl']} RR={best['cfg']['rr']} {best['cfg']['entry']}", flush=True)
    print(f"  BUY: {best.get('buy_n',0)} trades ${best['buy_pnl']:,.0f} | SELL: {best.get('sell_n',0)} trades ${best['sell_pnl']:,.0f}", flush=True)
    
    return {'symbol': sym, 'best': best['cfg'], 'pnl': best['pnl'], 'trades': best['trades'], 
            'wr': best['wr'], 'dd': best['dd'], 'buy_pnl': best['buy_pnl'], 'sell_pnl': best['sell_pnl']}

if __name__ == '__main__':
    print("="*50, flush=True)
    print("OPTIMISATION RAPIDE PAR SYMBOLE", flush=True)
    
    if not mt5.initialize():
        print("MT5 error")
        exit()
    
    print(f"MT5: {mt5.version()}", flush=True)
    
    all_results = {}
    for sym, info in SYMBOLS.items():
        r = optimize_symbol(sym, info)
        if r: all_results[sym] = r
    
    mt5.shutdown()
    
    print("\n" + "="*50, flush=True)
    print("RESUME FINAL", flush=True)
    print("="*50, flush=True)
    
    total = 0
    for sym, r in all_results.items():
        c = r['best']
        print(f"{sym:<8} SL={c['sl']} RR={c['rr']} {c['entry']:<6} ${r['pnl']:>10,.0f} WR={r['wr']:.0f}%", flush=True)
        total += r['pnl']
    
    print(f"\nTOTAL: ${total:,.0f} (+{total/CAPITAL*100:.0f}%)", flush=True)
    
    with open('optim_results_new.json', 'w') as f:
        json.dump(all_results, f, indent=2, default=str)
    print("Saved: optim_results_new.json", flush=True)

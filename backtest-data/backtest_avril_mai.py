#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Backtest Avril - Mai 2025 (sans indices US)
Utilise les configs LIQUIDITY optimisées
"""
import sys
sys.path.insert(0, '..')
import pandas as pd
import numpy as np
import MetaTrader5 as mt5
from datetime import datetime
from FTMO_SMC_ICT_BEST import calculate_indicators, calculate_sl_tp, SYMBOL_CONFIGS

# Symboles (sans US30, US100, US500)
SYMBOLS = {
    'XAUUSD': {'mt5': 'XAUUSD', 'pip': 0.1, 'pv': 1.0},
    'EURJPY': {'mt5': 'EURJPY', 'pip': 0.01, 'pv': 0.67},
    'GBPJPY': {'mt5': 'GBPJPY', 'pip': 0.01, 'pv': 0.67},
    'EURUSD': {'mt5': 'EURUSD', 'pip': 0.0001, 'pv': 10.0},
    'GBPUSD': {'mt5': 'GBPUSD', 'pip': 0.0001, 'pv': 10.0},
    'USDJPY': {'mt5': 'USDJPY', 'pip': 0.01, 'pv': 0.67},
}

# Période: Avril - Fin Mai 2025
START_DATE = datetime(2025, 4, 1)
END_DATE = datetime(2025, 5, 31, 23, 59, 59)

def get_signal(df_h4, df_m15, idx):
    if idx < 50: return 'HOLD', 0, 0
    c = df_m15.iloc[idx]
    t = df_m15.index[idx]
    price = c['close']
    if t.weekday() == 6: return 'HOLD', 0, 0
    
    h4_mask = df_h4.index <= t
    if h4_mask.sum() < 20: return 'HOLD', 0, 0
    h4 = df_h4[h4_mask].iloc[-20:]
    
    sb = ss = 0
    if h4.iloc[-1]['ma_fast'] > h4.iloc[-1]['ma_slow']: sb += 3
    else: ss += 3
    
    rng = h4['high'].max() - h4['low'].min()
    if rng > 0:
        pos = (price - h4['low'].min()) / rng * 100
        if pos < 30: sb += 3
        elif pos < 50: sb += 1
        elif pos > 70: ss += 3
        elif pos > 50: ss += 1
    
    if c.get('structure_bullish', False): sb += 2
    if c.get('structure_bearish', False): ss += 2
    if c.get('ob_bullish', False): sb += 2
    if c.get('ob_bearish', False): ss += 2
    if c.get('liq_swept_low', False): sb += 2
    if c.get('liq_swept_high', False): ss += 2
    
    if sb >= 6 and sb - ss >= 2: return 'BUY', sb, ss
    if ss >= 6 and ss - sb >= 2: return 'SELL', sb, ss
    return 'HOLD', sb, ss

def calc_sl_liquidity(sig, entry, df_m15, idx, buffer=0.3):
    atr = df_m15.iloc[idx].get('atr', entry * 0.005)
    m15_recent = df_m15.iloc[max(0, idx-20):idx+1]
    
    if sig == 'BUY':
        liq_zone = m15_recent['low'].nsmallest(3).mean()
        return liq_zone - atr * buffer
    else:
        liq_zone = m15_recent['high'].nlargest(3).mean()
        return liq_zone + atr * buffer

def backtest_symbol(sym, info, df_h4, df_m15, start, end):
    cfg = SYMBOL_CONFIGS.get(sym, {})
    rr = cfg.get('rr_ratio', 2.5)
    pip, pv = info['pip'], info['pv']
    
    # Filtrer période
    mask = (df_m15.index >= start) & (df_m15.index <= end)
    indices = df_m15.index[mask]
    
    cap = 100000
    max_cap = 100000
    max_dd = 0
    trades = []
    pos = None
    
    for t in indices:
        idx = df_m15.index.get_loc(t)
        if idx < 50: continue
        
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
                cap += pnl
                max_cap = max(max_cap, cap)
                dd = (max_cap - cap) / max_cap * 100
                max_dd = max(max_dd, dd)
                trades.append({
                    'time': t, 'sig': pos['sig'], 'pnl': pnl, 'win': hit=='TP',
                    'entry': pos['entry'], 'exit': exit_p
                })
                pos = None
        
        if not pos:
            sig, sb, ss = get_signal(df_h4, df_m15, idx)
            if sig != 'HOLD':
                # Entry LIMIT pullback
                m15_recent = df_m15.iloc[max(0,idx-10):idx+1]
                atr = df_m15.iloc[idx].get('atr', df_m15.iloc[idx]['close']*0.005)
                
                if sig == 'BUY':
                    limit = m15_recent['low'].min() + atr*0.2
                    filled = False
                    for i in range(idx+1, min(idx+4, len(df_m15))):
                        if df_m15.iloc[i]['low'] <= limit:
                            filled = True
                            break
                    entry = limit if filled else df_m15.iloc[min(idx+1, len(df_m15)-1)]['open']
                else:
                    limit = m15_recent['high'].max() - atr*0.2
                    filled = False
                    for i in range(idx+1, min(idx+4, len(df_m15))):
                        if df_m15.iloc[i]['high'] >= limit:
                            filled = True
                            break
                    entry = limit if filled else df_m15.iloc[min(idx+1, len(df_m15)-1)]['open']
                
                # SL LIQUIDITY
                sl = calc_sl_liquidity(sig, entry, df_m15, idx)
                sl_dist = abs(entry - sl)
                if sl_dist == 0: continue
                
                # TP avec RR
                if sig == 'BUY':
                    tp = entry + sl_dist * rr
                else:
                    tp = entry - sl_dist * rr
                
                size = min(cap*0.01/(sl_dist/pip*pv), 10)
                pos = {'sig':sig,'entry':entry,'sl':sl,'tp':tp,'size':size}
    
    if not trades:
        return None
    
    return {
        'pnl': sum(t['pnl'] for t in trades),
        'n': len(trades),
        'wr': sum(1 for t in trades if t['win'])/len(trades)*100,
        'dd': max_dd,
        'buy_pnl': sum(t['pnl'] for t in trades if t['sig']=='BUY'),
        'sell_pnl': sum(t['pnl'] for t in trades if t['sig']=='SELL'),
        'buy_n': sum(1 for t in trades if t['sig']=='BUY'),
        'sell_n': sum(1 for t in trades if t['sig']=='SELL'),
        'trades': trades
    }

def main():
    if not mt5.initialize():
        print("MT5 error"); return
    
    print(f"MT5: {mt5.version()}")
    print("="*70)
    print(f"BACKTEST AVRIL - MAI 2025")
    print(f"Période: {START_DATE.date()} -> {END_DATE.date()}")
    print(f"Symboles: {', '.join(SYMBOLS.keys())} (sans indices US)")
    print("="*70)
    
    results = {}
    
    for sym, info in SYMBOLS.items():
        print(f"\n{sym}:", end=" ", flush=True)
        
        # Charger données (besoin de plus pour avoir l'historique avant avril)
        h4 = mt5.copy_rates_range(info['mt5'], mt5.TIMEFRAME_H4, 
                                   datetime(2025, 1, 1), END_DATE)
        m15 = mt5.copy_rates_range(info['mt5'], mt5.TIMEFRAME_M15,
                                    datetime(2025, 3, 1), END_DATE)
        
        if h4 is None or m15 is None or len(h4) < 100 or len(m15) < 100:
            print("NO DATA")
            continue
        
        df_h4 = pd.DataFrame(h4)
        df_h4['time'] = pd.to_datetime(df_h4['time'], unit='s')
        df_h4.set_index('time', inplace=True)
        df_h4 = calculate_indicators(df_h4)
        
        df_m15 = pd.DataFrame(m15)
        df_m15['time'] = pd.to_datetime(df_m15['time'], unit='s')
        df_m15.set_index('time', inplace=True)
        df_m15 = calculate_indicators(df_m15)
        
        r = backtest_symbol(sym, info, df_h4, df_m15, START_DATE, END_DATE)
        
        if r:
            rr = SYMBOL_CONFIGS.get(sym, {}).get('rr_ratio', 2.5)
            print(f"RR={rr} => ${r['pnl']:,.0f} | {r['n']} trades | WR={r['wr']:.0f}% | DD={r['dd']:.1f}%")
            print(f"         BUY: {r['buy_n']} trades ${r['buy_pnl']:,.0f} | SELL: {r['sell_n']} trades ${r['sell_pnl']:,.0f}")
            results[sym] = r
        else:
            print("Aucun trade")
    
    mt5.shutdown()
    
    # Résumé
    print("\n" + "="*70)
    print("RESUME BACKTEST AVRIL-MAI 2025")
    print("="*70)
    
    total_pnl = 0
    total_trades = 0
    total_wins = 0
    
    for sym, r in results.items():
        rr = SYMBOL_CONFIGS.get(sym, {}).get('rr_ratio', 2.5)
        print(f"{sym:<8} RR={rr:.1f} ${r['pnl']:>10,.0f} | {r['n']:>3} trades | WR={r['wr']:.0f}%")
        total_pnl += r['pnl']
        total_trades += r['n']
        total_wins += sum(1 for t in r['trades'] if t['win'])
    
    print("-"*70)
    wr = total_wins/total_trades*100 if total_trades > 0 else 0
    print(f"TOTAL:   ${total_pnl:>10,.0f} | {total_trades:>3} trades | WR={wr:.0f}%")
    print(f"         +{total_pnl/100000*100:.1f}% sur capital initial")

if __name__ == '__main__':
    main()

#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Comparaison des types de SL: ATR vs SWING vs LIQUIDITY vs HYBRID
"""
import sys
sys.path.insert(0, '..')
import pandas as pd
import numpy as np
import MetaTrader5 as mt5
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

# Types de SL à tester
SL_TYPES = {
    'ATR_1.5': {'type': 'ATR', 'mult': 1.5},
    'ATR_2.0': {'type': 'ATR', 'mult': 2.0},
    'SWING': {'type': 'SWING', 'buffer': 0.2},  # buffer ATR sous swing
    'LIQUIDITY': {'type': 'LIQUIDITY', 'buffer': 0.3},
    'HYBRID_1.5': {'type': 'HYBRID', 'min_atr': 1.5, 'buffer': 0.2},
    'HYBRID_2.0': {'type': 'HYBRID', 'min_atr': 2.0, 'buffer': 0.2},
}

RR_RATIOS = [2.5, 3.0, 3.5, 4.0]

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

def calc_sl(sig, entry, df_m15, idx, sl_config):
    """Calcule le SL selon le type"""
    atr = df_m15.iloc[idx].get('atr', entry * 0.005)
    m15_recent = df_m15.iloc[max(0, idx-20):idx+1]
    
    sl_type = sl_config['type']
    
    if sl_type == 'ATR':
        mult = sl_config['mult']
        if sig == 'BUY':
            return entry - atr * mult
        else:
            return entry + atr * mult
    
    elif sl_type == 'SWING':
        buffer = sl_config['buffer']
        if sig == 'BUY':
            swing_low = m15_recent['low'].rolling(10).min().iloc[-1]
            return swing_low - atr * buffer
        else:
            swing_high = m15_recent['high'].rolling(10).max().iloc[-1]
            return swing_high + atr * buffer
    
    elif sl_type == 'LIQUIDITY':
        buffer = sl_config['buffer']
        if sig == 'BUY':
            # Zone de liquidité = cluster de lows
            lows = m15_recent['low'].nsmallest(3).mean()
            return lows - atr * buffer
        else:
            highs = m15_recent['high'].nlargest(3).mean()
            return highs + atr * buffer
    
    elif sl_type == 'HYBRID':
        min_atr = sl_config['min_atr']
        buffer = sl_config['buffer']
        
        if sig == 'BUY':
            # Niveau technique
            swing_low = m15_recent['low'].rolling(10).min().iloc[-1]
            tech_sl = swing_low - atr * buffer
            # Minimum ATR
            atr_sl = entry - atr * min_atr
            # Prendre le plus éloigné (plus de marge)
            return min(tech_sl, atr_sl)
        else:
            swing_high = m15_recent['high'].rolling(10).max().iloc[-1]
            tech_sl = swing_high + atr * buffer
            atr_sl = entry + atr * min_atr
            return max(tech_sl, atr_sl)
    
    return entry - atr * 1.5 if sig == 'BUY' else entry + atr * 1.5

def backtest(df_h4, df_m15, sl_config, rr, pip, pv):
    """Backtest une config"""
    cap = 100000
    trades = []
    pos = None
    
    for idx in range(50, len(df_m15)-5):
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
            sig, sb, ss = get_signal(df_h4, df_m15, idx)
            if sig != 'HOLD':
                # Entry LIMIT pullback
                m15_recent = df_m15.iloc[max(0,idx-10):idx+1]
                atr = df_m15.iloc[idx].get('atr', df_m15.iloc[idx]['close']*0.005)
                
                if sig == 'BUY':
                    limit = m15_recent['low'].min() + atr*0.2
                    filled = any(df_m15.iloc[i]['low'] <= limit for i in range(idx+1, min(idx+4, len(df_m15))))
                    entry = limit if filled else df_m15.iloc[idx+1]['open']
                else:
                    limit = m15_recent['high'].max() - atr*0.2
                    filled = any(df_m15.iloc[i]['high'] >= limit for i in range(idx+1, min(idx+4, len(df_m15))))
                    entry = limit if filled else df_m15.iloc[idx+1]['open']
                
                # SL selon type
                sl = calc_sl(sig, entry, df_m15, idx, sl_config)
                sl_dist = abs(entry - sl)
                if sl_dist == 0: continue
                
                # TP avec RR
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
    }

def main():
    if not mt5.initialize():
        print("MT5 error"); return
    
    print(f"MT5: {mt5.version()}")
    print("="*80)
    print("COMPARAISON DES TYPES DE SL")
    print("="*80)
    
    all_results = {}
    
    for sym, info in SYMBOLS.items():
        print(f"\n{sym}:", flush=True)
        
        h4 = mt5.copy_rates_from_pos(info['mt5'], mt5.TIMEFRAME_H4, 0, 2000)
        m15 = mt5.copy_rates_from_pos(info['mt5'], mt5.TIMEFRAME_M15, 0, 10000)
        
        if h4 is None or m15 is None:
            print("  NO DATA"); continue
        
        df_h4 = pd.DataFrame(h4)
        df_h4['time'] = pd.to_datetime(df_h4['time'], unit='s')
        df_h4.set_index('time', inplace=True)
        df_h4 = calculate_indicators(df_h4)
        
        df_m15 = pd.DataFrame(m15)
        df_m15['time'] = pd.to_datetime(df_m15['time'], unit='s')
        df_m15.set_index('time', inplace=True)
        df_m15 = calculate_indicators(df_m15)
        
        best_per_sl = {}
        
        for sl_name, sl_cfg in SL_TYPES.items():
            best = {'pnl': -999999}
            best_rr = None
            
            for rr in RR_RATIOS:
                r = backtest(df_h4, df_m15, sl_cfg, rr, info['pip'], info['pv'])
                if r and r['pnl'] > best['pnl']:
                    best = r
                    best_rr = rr
            
            if best_rr:
                best_per_sl[sl_name] = {'rr': best_rr, **best}
        
        # Afficher résultats triés
        sorted_sl = sorted(best_per_sl.items(), key=lambda x: x[1]['pnl'], reverse=True)
        
        print(f"  {'SL TYPE':<12} {'RR':>4} {'PROFIT':>12} {'TRADES':>7} {'WR':>5} {'BUY':>10} {'SELL':>10}")
        print(f"  {'-'*70}")
        
        for sl_name, data in sorted_sl:
            print(f"  {sl_name:<12} {data['rr']:>4.1f} ${data['pnl']:>10,.0f} {data['n']:>7} {data['wr']:>4.0f}% ${data['buy_pnl']:>9,.0f} ${data['sell_pnl']:>9,.0f}")
        
        # Stocker le meilleur
        if sorted_sl:
            best_sl = sorted_sl[0]
            all_results[sym] = {
                'sl_type': best_sl[0],
                'rr': best_sl[1]['rr'],
                'pnl': best_sl[1]['pnl'],
                'trades': best_sl[1]['n'],
                'wr': best_sl[1]['wr']
            }
    
    mt5.shutdown()
    
    # Résumé final
    print("\n" + "="*80)
    print("MEILLEUR SL PAR SYMBOLE")
    print("="*80)
    
    total = 0
    for sym, r in all_results.items():
        print(f"{sym:<8} {r['sl_type']:<12} RR={r['rr']:.1f} ${r['pnl']:>10,.0f} | {r['trades']} trades | WR={r['wr']:.0f}%")
        total += r['pnl']
    
    print("-"*80)
    print(f"TOTAL: ${total:,.0f} (+{total/100000*100:.0f}%)")

if __name__ == '__main__':
    main()

#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Optimisation ciblée de la stratégie - Test de différents paramètres
"""
import sys
sys.path.insert(0, '..')
sys.stdout.reconfigure(encoding='utf-8')

import MetaTrader5 as mt5
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
import json

from FTMO_SMC_ICT_BEST import (
    SYMBOL_CONFIGS, calculate_indicators, analyze_signal,
    INITIAL_CAPITAL, RISK_PER_TRADE
)

FTMO_SYMBOLS = {
    'XAUUSD': 'XAUUSD', 'EURJPY': 'EURJPY', 'GBPJPY': 'GBPJPY',
    'US500': 'US500.cash', 'EURUSD': 'EURUSD', 'GBPUSD': 'GBPUSD'
}

def get_data(symbol, tf, bars):
    ftmo = FTMO_SYMBOLS.get(symbol, symbol)
    rates = mt5.copy_rates_from_pos(ftmo, tf, 0, bars)
    if rates is None:
        return pd.DataFrame()
    df = pd.DataFrame(rates)
    df['time'] = pd.to_datetime(df['time'], unit='s')
    df.set_index('time', inplace=True)
    return df[['open', 'high', 'low', 'close', 'tick_volume']].rename(columns={'tick_volume': 'volume'})

def run_backtest_with_params(symbol, min_rr, score_diff_min, max_atr_mult):
    """Backtest avec paramètres personnalisés"""
    config = SYMBOL_CONFIGS.get(symbol)
    if not config or not config.get('enabled'):
        return None
    
    df_h4 = calculate_indicators(get_data(symbol, mt5.TIMEFRAME_H4, 2000))
    df_m15 = calculate_indicators(get_data(symbol, mt5.TIMEFRAME_M15, 10000))
    df_m5 = calculate_indicators(get_data(symbol, mt5.TIMEFRAME_M5, 30000))
    
    if df_m15.empty:
        return None
    
    capital = INITIAL_CAPITAL
    max_cap = INITIAL_CAPITAL
    max_dd = 0
    trades = []
    pos = None
    
    for idx in range(100, len(df_m15) - 1):
        if pos:
            curr = df_m15.iloc[idx]
            hit_sl = hit_tp = False
            
            if pos['signal'] == 'BUY':
                if curr['low'] <= pos['sl']:
                    hit_sl, exit_p = True, pos['sl']
                elif curr['high'] >= pos['tp']:
                    hit_tp, exit_p = True, pos['tp']
            else:
                if curr['high'] >= pos['sl']:
                    hit_sl, exit_p = True, pos['sl']
                elif curr['low'] <= pos['tp']:
                    hit_tp, exit_p = True, pos['tp']
            
            if hit_sl or hit_tp:
                if pos['signal'] == 'BUY':
                    pnl_pips = (exit_p - pos['entry']) / config['pip_size']
                else:
                    pnl_pips = (pos['entry'] - exit_p) / config['pip_size']
                
                pnl = pnl_pips * config['pip_value'] * pos['size']
                trades.append({'profit': pnl, 'result': 'WIN' if pnl > 0 else 'LOSS'})
                
                capital += pnl
                max_cap = max(max_cap, capital)
                max_dd = max(max_dd, (max_cap - capital) / max_cap * 100)
                pos = None
        
        if not pos:
            analysis = analyze_signal(df_h4, df_m15, df_m5, idx, symbol)
            
            if analysis['signal'] != 'HOLD':
                # Filtre score diff
                score_diff = abs(analysis['score_bullish'] - analysis['score_bearish'])
                if score_diff < score_diff_min:
                    continue
                
                entry = df_m15.iloc[idx + 1]['open']
                atr = df_m15.iloc[idx].get('atr', entry * 0.005)
                m15_recent = df_m15.iloc[max(0, idx-20):idx+1]
                
                # SL/TP avec RR personnalisé
                if analysis['signal'] == 'BUY':
                    swing_low = m15_recent['swing_low'].iloc[-1]
                    sl = min(entry - atr * 1.5, swing_low * 0.998)
                    sl = max(sl, entry - atr * max_atr_mult)
                    tp = entry + (entry - sl) * min_rr
                else:
                    swing_high = m15_recent['swing_high'].iloc[-1]
                    sl = max(entry + atr * 1.5, swing_high * 1.002)
                    sl = min(sl, entry + atr * max_atr_mult)
                    tp = entry - (sl - entry) * min_rr
                
                sl_dist = abs(entry - sl)
                if sl_dist == 0:
                    continue
                size = min(capital * RISK_PER_TRADE / (sl_dist / config['pip_size'] * config['pip_value']), 10)
                
                pos = {'signal': analysis['signal'], 'entry': entry, 'sl': sl, 'tp': tp, 'size': size}
    
    if not trades:
        return None
    
    wins = len([t for t in trades if t['profit'] > 0])
    total_pnl = sum(t['profit'] for t in trades)
    
    return {
        'trades': len(trades),
        'wins': wins,
        'wr': round(wins/len(trades)*100, 1),
        'pnl': round(total_pnl, 2),
        'max_dd': round(max_dd, 1)
    }

def main():
    print("="*70)
    print("OPTIMISATION PARAMETRES STRATEGIE")
    print("="*70)
    
    if not mt5.initialize():
        return
    print(f"MT5: {mt5.version()}")
    
    symbols = ['XAUUSD', 'EURJPY', 'GBPJPY']  # Top 3 symboles
    
    # Paramètres à tester
    rr_values = [2.0, 2.5, 3.0, 3.5]
    score_diff_values = [3, 4, 5, 6]
    atr_mult_values = [2.5, 3.0, 3.5]
    
    results = []
    
    # Baseline (actuel)
    print("\n[BASELINE] RR=2.5, ScoreDiff=3, ATR=3.0")
    baseline_total = 0
    for sym in symbols:
        res = run_backtest_with_params(sym, 2.5, 3, 3.0)
        if res:
            baseline_total += res['pnl']
            print(f"  {sym}: {res['trades']}t, WR={res['wr']}%, P/L=${res['pnl']:+,.0f}")
    print(f"  TOTAL: ${baseline_total:+,.0f}")
    
    results.append({'params': 'BASELINE (RR=2.5, Diff=3, ATR=3)', 'total_pnl': baseline_total})
    
    # Test différents RR
    print("\n[TEST RR]")
    for rr in rr_values:
        if rr == 2.5:
            continue
        total = 0
        for sym in symbols:
            res = run_backtest_with_params(sym, rr, 3, 3.0)
            if res:
                total += res['pnl']
        diff = total - baseline_total
        status = "✅" if diff > 0 else "❌"
        print(f"  RR={rr}: ${total:+,.0f} (diff: ${diff:+,.0f}) {status}")
        results.append({'params': f'RR={rr}', 'total_pnl': total})
    
    # Test différents score diff
    print("\n[TEST SCORE DIFF MIN]")
    for sd in score_diff_values:
        if sd == 3:
            continue
        total = 0
        for sym in symbols:
            res = run_backtest_with_params(sym, 2.5, sd, 3.0)
            if res:
                total += res['pnl']
        diff = total - baseline_total
        status = "✅" if diff > 0 else "❌"
        print(f"  ScoreDiff={sd}: ${total:+,.0f} (diff: ${diff:+,.0f}) {status}")
        results.append({'params': f'ScoreDiff={sd}', 'total_pnl': total})
    
    # Test différents ATR mult
    print("\n[TEST ATR MULTIPLIER]")
    for atr in atr_mult_values:
        if atr == 3.0:
            continue
        total = 0
        for sym in symbols:
            res = run_backtest_with_params(sym, 2.5, 3, atr)
            if res:
                total += res['pnl']
        diff = total - baseline_total
        status = "✅" if diff > 0 else "❌"
        print(f"  ATR={atr}: ${total:+,.0f} (diff: ${diff:+,.0f}) {status}")
        results.append({'params': f'ATR={atr}', 'total_pnl': total})
    
    # Combinaisons des meilleures
    print("\n[TEST COMBINAISONS]")
    combos = [
        (3.0, 4, 3.0),
        (3.0, 5, 3.0),
        (2.5, 4, 2.5),
        (3.0, 4, 2.5),
        (3.5, 4, 3.0),
    ]
    
    best_combo = None
    best_pnl = baseline_total
    
    for rr, sd, atr in combos:
        total = 0
        for sym in symbols:
            res = run_backtest_with_params(sym, rr, sd, atr)
            if res:
                total += res['pnl']
        diff = total - baseline_total
        status = "✅" if diff > 0 else "❌"
        print(f"  RR={rr}, Diff={sd}, ATR={atr}: ${total:+,.0f} (diff: ${diff:+,.0f}) {status}")
        
        if total > best_pnl:
            best_pnl = total
            best_combo = (rr, sd, atr)
        
        results.append({'params': f'RR={rr},Diff={sd},ATR={atr}', 'total_pnl': total})
    
    mt5.shutdown()
    
    # Résumé
    print("\n" + "="*70)
    print("MEILLEURE CONFIGURATION")
    print("="*70)
    
    if best_combo and best_pnl > baseline_total:
        print(f"\n✅ AMÉLIORATION TROUVÉE:")
        print(f"   RR = {best_combo[0]}")
        print(f"   Score Diff Min = {best_combo[1]}")
        print(f"   ATR Mult = {best_combo[2]}")
        print(f"   P/L: ${best_pnl:+,.0f} vs ${baseline_total:+,.0f} baseline")
        print(f"   Gain: ${best_pnl - baseline_total:+,.0f}")
    else:
        print(f"\n= BASELINE RESTE OPTIMAL (${baseline_total:+,.0f})")
    
    with open('optimization_results.json', 'w') as f:
        json.dump(results, f, indent=2)

if __name__ == "__main__":
    main()

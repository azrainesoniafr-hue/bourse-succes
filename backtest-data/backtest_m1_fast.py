#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Backtest RAPIDE avec données M1 HISTDATA - Version optimisée
"""
import sys
sys.path.insert(0, '..')
sys.stdout.reconfigure(encoding='utf-8')

import pandas as pd
import numpy as np
from datetime import datetime, timedelta
import zipfile
import os
import json

from FTMO_SMC_ICT_BEST import (
    SYMBOL_CONFIGS, calculate_indicators, analyze_signal,
    INITIAL_CAPITAL, RISK_PER_TRADE, MIN_RR
)

def load_m1_fast(symbol: str) -> pd.DataFrame:
    """Charge M1 rapidement"""
    base_path = f"./{symbol}"
    all_data = []
    
    for year in [2024, 2025]:
        for month in range(1, 13):
            zip_path = f"{base_path}/HISTDATA_COM_ASCII_{symbol}_M1{year}{month:02d}.zip"
            if os.path.exists(zip_path):
                try:
                    with zipfile.ZipFile(zip_path, 'r') as z:
                        for name in z.namelist():
                            if name.endswith('.csv'):
                                df = pd.read_csv(z.open(name), header=None, 
                                               names=['datetime', 'open', 'high', 'low', 'close', 'volume'],
                                               sep=';')
                                all_data.append(df)
                except:
                    pass
        
        zip_path = f"{base_path}/HISTDATA_COM_ASCII_{symbol}_M1{year}.zip"
        if os.path.exists(zip_path):
            try:
                with zipfile.ZipFile(zip_path, 'r') as z:
                    for name in z.namelist():
                        if name.endswith('.csv'):
                            df = pd.read_csv(z.open(name), header=None,
                                           names=['datetime', 'open', 'high', 'low', 'close', 'volume'],
                                           sep=';')
                            all_data.append(df)
            except:
                pass
    
    if not all_data:
        return pd.DataFrame()
    
    df = pd.concat(all_data, ignore_index=True)
    df['datetime'] = pd.to_datetime(df['datetime'].astype(str), format='%Y%m%d %H%M%S', errors='coerce')
    df = df.dropna(subset=['datetime']).set_index('datetime').sort_index()
    return df[~df.index.duplicated(keep='first')]

def resample(df, tf):
    tf_map = {'H4': '4h', 'M15': '15min', 'M5': '5min'}
    return df.resample(tf_map[tf]).agg({
        'open': 'first', 'high': 'max', 'low': 'min', 'close': 'last', 'volume': 'sum'
    }).dropna()

def backtest_fast(symbol: str, delay_min: int = 0):
    """Backtest rapide avec M1"""
    config = SYMBOL_CONFIGS.get(symbol)
    if not config or not config.get('enabled'):
        return None
    
    print(f"  {symbol} delay={delay_min}min...", end=" ", flush=True)
    
    df_m1 = load_m1_fast(symbol)
    if df_m1.empty:
        print("NO DATA")
        return None
    
    df_h4 = calculate_indicators(resample(df_m1, 'H4'))
    df_m15 = calculate_indicators(resample(df_m1, 'M15'))
    df_m5 = calculate_indicators(resample(df_m1, 'M5'))
    
    capital = INITIAL_CAPITAL
    max_cap = INITIAL_CAPITAL
    max_dd = 0
    trades = []
    pos = None
    
    # Pré-calculer les index M1 pour rapidité
    m1_times = df_m1.index
    m1_lows = df_m1['low'].values
    m1_highs = df_m1['high'].values
    m1_closes = df_m1['close'].values
    
    for idx in range(100, len(df_m15) - 2, 3):  # Step 3 pour rapidité
        t = df_m15.index[idx]
        
        # Gérer position
        if pos:
            # Trouver les barres M1 après l'entrée
            m1_window = df_m1[(df_m1.index > pos['entry_time']) & (df_m1.index <= t)]
            
            if len(m1_window) > 0:
                if pos['signal'] == 'BUY':
                    sl_hit = m1_window['low'].min() <= pos['sl']
                    tp_hit = m1_window['high'].max() >= pos['tp']
                else:
                    sl_hit = m1_window['high'].max() >= pos['sl']
                    tp_hit = m1_window['low'].min() <= pos['tp']
                
                if sl_hit or tp_hit:
                    exit_price = pos['tp'] if tp_hit and not sl_hit else pos['sl']
                    if pos['signal'] == 'BUY':
                        pnl_pips = (exit_price - pos['entry_price']) / config['pip_size']
                    else:
                        pnl_pips = (pos['entry_price'] - exit_price) / config['pip_size']
                    
                    pnl = pnl_pips * config['pip_value'] * pos['size']
                    pos['profit'] = round(pnl, 2)
                    pos['result'] = 'TP' if tp_hit and not sl_hit else 'SL'
                    
                    capital += pnl
                    max_cap = max(max_cap, capital)
                    max_dd = max(max_dd, (max_cap - capital) / max_cap * 100)
                    
                    trades.append(pos)
                    pos = None
        
        # Nouveau signal
        if not pos:
            analysis = analyze_signal(df_h4, df_m15, df_m5, idx, symbol)
            
            if analysis['signal'] != 'HOLD':
                # Prix d'entrée
                if delay_min == 0:
                    entry_time = df_m15.index[idx + 1]
                    entry_price = df_m15.iloc[idx + 1]['open']
                else:
                    target = t + timedelta(minutes=delay_min)
                    m1_at_delay = df_m1[(df_m1.index >= target) & (df_m1.index <= target + timedelta(minutes=1))]
                    if len(m1_at_delay) == 0:
                        continue
                    entry_time = m1_at_delay.index[0]
                    entry_price = m1_at_delay.iloc[0]['close']
                
                # SL/TP
                atr = df_m15.iloc[idx].get('atr', entry_price * 0.005)
                m15_recent = df_m15.iloc[max(0, idx-20):idx+1]
                
                if analysis['signal'] == 'BUY':
                    swing_low = m15_recent['swing_low'].iloc[-1]
                    sl = min(entry_price - atr * 1.5, swing_low * 0.998)
                    sl = max(sl, entry_price - atr * 3)
                    tp = entry_price + (entry_price - sl) * MIN_RR
                else:
                    swing_high = m15_recent['swing_high'].iloc[-1]
                    sl = max(entry_price + atr * 1.5, swing_high * 1.002)
                    sl = min(sl, entry_price + atr * 3)
                    tp = entry_price - (sl - entry_price) * MIN_RR
                
                # Taille
                risk = capital * RISK_PER_TRADE
                sl_dist = abs(entry_price - sl)
                if sl_dist == 0:
                    continue
                size = min(risk / (sl_dist / config['pip_size'] * config['pip_value']), 10)
                
                pos = {
                    'signal': analysis['signal'],
                    'entry_time': entry_time,
                    'entry_price': entry_price,
                    'sl': sl, 'tp': tp,
                    'size': round(size, 2)
                }
    
    if not trades:
        print("0 trades")
        return {'symbol': symbol, 'delay': delay_min, 'trades': 0}
    
    wins = len([t for t in trades if t['profit'] > 0])
    total_pnl = sum(t['profit'] for t in trades)
    wr = wins / len(trades) * 100
    
    status = "OK" if total_pnl > 0 else "!"
    print(f"{len(trades)} trades, WR={wr:.0f}%, P/L=${total_pnl:+,.0f} {status}")
    
    return {
        'symbol': symbol,
        'delay': delay_min,
        'trades': len(trades),
        'wins': wins,
        'wr': round(wr, 1),
        'pnl': round(total_pnl, 2),
        'max_dd': round(max_dd, 1)
    }

def main():
    print("="*60)
    print("BACKTEST M1 RAPIDE - MARKET vs DELAY")
    print("="*60)
    
    symbols = ['EURJPY', 'EURUSD']
    delays = [0, 5, 10, 15]
    
    results = {}
    for sym in symbols:
        if sym not in SYMBOL_CONFIGS or not SYMBOL_CONFIGS[sym].get('enabled'):
            continue
        results[sym] = {}
        for d in delays:
            r = backtest_fast(sym, d)
            if r:
                results[sym][d] = r
    
    # Résumé
    print("\n" + "="*60)
    print("COMPARAISON MARKET vs DELAY")
    print("="*60)
    
    for sym, data in results.items():
        print(f"\n{sym}:")
        print(f"  {'Mode':<12} {'Trades':<8} {'WR':<8} {'P/L':<12} {'MaxDD':<8}")
        print(f"  " + "-"*50)
        for d, r in sorted(data.items()):
            mode = "MARKET" if d == 0 else f"{d} min"
            print(f"  {mode:<12} {r['trades']:<8} {r['wr']:.0f}%     ${r['pnl']:>+8,.0f}   {r['max_dd']:.1f}%")
    
    # Sauvegarder
    with open(f"M1_fast_{datetime.now().strftime('%H%M%S')}.json", 'w') as f:
        json.dump(results, f, indent=2, default=str)
    print("\n[OK] Terminé")

if __name__ == "__main__":
    main()

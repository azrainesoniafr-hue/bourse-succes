#!/usr/bin/env python
"""
Analyse détaillée USDJPY et US500 - Pourquoi ils perdent et comment les optimiser
"""
import sys
sys.path.insert(0, '..')
import MetaTrader5 as mt5
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from FTMO_SMC_ICT_BEST import calculate_indicators, analyze_signal, SYMBOL_CONFIGS

mt5.initialize()

SYMBOLS = ['USDJPY', 'US500.cash']
DAYS_BACK = 30

for symbol in SYMBOLS:
    symbol_key = symbol.replace('.cash', '')
    config = SYMBOL_CONFIGS.get(symbol_key, {})
    
    print('=' * 70)
    print(f'ANALYSE DETAILLEE: {symbol}')
    print('=' * 70)
    print(f'Config actuelle: RR={config.get("rr_ratio")}, enabled={config.get("enabled")}')
    
    # Get data
    h4 = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_H4, 0, 500)
    m15 = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_M15, 0, 3000)
    m5 = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_M5, 0, 5000)
    
    if h4 is None or m15 is None:
        print('  No data')
        continue
    
    df_h4 = pd.DataFrame(h4)
    df_h4['time'] = pd.to_datetime(df_h4['time'], unit='s')
    df_h4.set_index('time', inplace=True)
    df_h4 = calculate_indicators(df_h4)
    
    df_m15 = pd.DataFrame(m15)
    df_m15['time'] = pd.to_datetime(df_m15['time'], unit='s')
    df_m15.set_index('time', inplace=True)
    df_m15 = calculate_indicators(df_m15)
    
    df_m5 = pd.DataFrame(m5)
    df_m5['time'] = pd.to_datetime(df_m5['time'], unit='s')
    df_m5.set_index('time', inplace=True)
    df_m5 = calculate_indicators(df_m5)
    
    cutoff = datetime.now() - timedelta(days=DAYS_BACK)
    df_m15 = df_m15[df_m15.index >= cutoff]
    
    # Test different RR ratios
    rr_results = {}
    for rr in [1.5, 2.0, 2.5, 3.0, 3.5, 4.0]:
        wins = 0
        losses = 0
        pnl = 0
        
        for i in range(100, len(df_m15), 16):
            current_time = df_m15.index[i]
            h4_mask = df_h4.index <= current_time
            m5_mask = df_m5.index <= current_time
            
            if h4_mask.sum() < 20 or m5_mask.sum() < 20:
                continue
            
            result = analyze_signal(df_h4[h4_mask], df_m15.iloc[:i+1], df_m5[m5_mask], i, symbol_key)
            signal = result.get('signal', 'HOLD')
            
            if signal == 'HOLD':
                continue
            
            entry = df_m15.iloc[i]['close']
            atr = df_m15.iloc[i].get('atr', entry * 0.01)
            
            if signal == 'BUY':
                sl = entry - atr * 1.5
                tp = entry + atr * 1.5 * rr
            else:
                sl = entry + atr * 1.5
                tp = entry - atr * 1.5 * rr
            
            # Simulate
            future = min(48, len(df_m15) - i - 1)
            hit_tp = False
            hit_sl = False
            
            for j in range(1, future + 1):
                bar = df_m15.iloc[i + j]
                if signal == 'BUY':
                    if bar['low'] <= sl:
                        hit_sl = True
                        break
                    if bar['high'] >= tp:
                        hit_tp = True
                        break
                else:
                    if bar['high'] >= sl:
                        hit_sl = True
                        break
                    if bar['low'] <= tp:
                        hit_tp = True
                        break
            
            if hit_tp:
                wins += 1
                pnl += rr
            elif hit_sl:
                losses += 1
                pnl -= 1
        
        total = wins + losses
        wr = (wins / total * 100) if total > 0 else 0
        rr_results[rr] = {'wins': wins, 'losses': losses, 'wr': wr, 'pnl': pnl, 'trades': total}
    
    print('\n[RESULTATS PAR RR]')
    print('-' * 50)
    best_rr = None
    best_pnl = -999
    for rr, r in rr_results.items():
        status = '[OK]' if r['pnl'] > 0 else '[X]'
        print(f"RR={rr}: {r['trades']} trades, WR={r['wr']:.0f}%, PnL={r['pnl']:+.1f}R {status}")
        if r['pnl'] > best_pnl:
            best_pnl = r['pnl']
            best_rr = rr
    
    print(f'\n=> Meilleur RR: {best_rr} (PnL={best_pnl:+.1f}R)')
    
    # Test BUY only vs SELL only
    print('\n[BUY vs SELL]')
    for direction in ['BUY', 'SELL']:
        wins = 0
        losses = 0
        rr = config.get('rr_ratio', 2.5)
        
        for i in range(100, len(df_m15), 16):
            current_time = df_m15.index[i]
            h4_mask = df_h4.index <= current_time
            m5_mask = df_m5.index <= current_time
            
            if h4_mask.sum() < 20 or m5_mask.sum() < 20:
                continue
            
            result = analyze_signal(df_h4[h4_mask], df_m15.iloc[:i+1], df_m5[m5_mask], i, symbol_key)
            signal = result.get('signal', 'HOLD')
            
            if signal != direction:
                continue
            
            entry = df_m15.iloc[i]['close']
            atr = df_m15.iloc[i].get('atr', entry * 0.01)
            
            if signal == 'BUY':
                sl = entry - atr * 1.5
                tp = entry + atr * 1.5 * rr
            else:
                sl = entry + atr * 1.5
                tp = entry - atr * 1.5 * rr
            
            future = min(48, len(df_m15) - i - 1)
            hit_tp = False
            hit_sl = False
            
            for j in range(1, future + 1):
                bar = df_m15.iloc[i + j]
                if signal == 'BUY':
                    if bar['low'] <= sl:
                        hit_sl = True
                        break
                    if bar['high'] >= tp:
                        hit_tp = True
                        break
                else:
                    if bar['high'] >= sl:
                        hit_sl = True
                        break
                    if bar['low'] <= tp:
                        hit_tp = True
                        break
            
            if hit_tp:
                wins += 1
            elif hit_sl:
                losses += 1
        
        total = wins + losses
        wr = (wins / total * 100) if total > 0 else 0
        pnl = wins * rr - losses
        status = '[OK]' if pnl > 0 else '[X]'
        print(f"  {direction}: {total} trades, WR={wr:.0f}%, PnL={pnl:+.1f}R {status}")
    
    # Test par session
    print('\n[PAR SESSION]')
    sessions = {
        'ASIA': (0, 8),
        'LONDON': (8, 16),
        'NY': (14, 22)
    }
    
    for session_name, (start_h, end_h) in sessions.items():
        wins = 0
        losses = 0
        rr = config.get('rr_ratio', 2.5)
        
        for i in range(100, len(df_m15), 16):
            current_time = df_m15.index[i]
            hour = current_time.hour
            
            if not (start_h <= hour < end_h):
                continue
            
            h4_mask = df_h4.index <= current_time
            m5_mask = df_m5.index <= current_time
            
            if h4_mask.sum() < 20 or m5_mask.sum() < 20:
                continue
            
            result = analyze_signal(df_h4[h4_mask], df_m15.iloc[:i+1], df_m5[m5_mask], i, symbol_key)
            signal = result.get('signal', 'HOLD')
            
            if signal == 'HOLD':
                continue
            
            entry = df_m15.iloc[i]['close']
            atr = df_m15.iloc[i].get('atr', entry * 0.01)
            
            if signal == 'BUY':
                sl = entry - atr * 1.5
                tp = entry + atr * 1.5 * rr
            else:
                sl = entry + atr * 1.5
                tp = entry - atr * 1.5 * rr
            
            future = min(48, len(df_m15) - i - 1)
            hit_tp = False
            hit_sl = False
            
            for j in range(1, future + 1):
                bar = df_m15.iloc[i + j]
                if signal == 'BUY':
                    if bar['low'] <= sl:
                        hit_sl = True
                        break
                    if bar['high'] >= tp:
                        hit_tp = True
                        break
                else:
                    if bar['high'] >= sl:
                        hit_sl = True
                        break
                    if bar['low'] <= tp:
                        hit_tp = True
                        break
            
            if hit_tp:
                wins += 1
            elif hit_sl:
                losses += 1
        
        total = wins + losses
        wr = (wins / total * 100) if total > 0 else 0
        pnl = wins * rr - losses
        status = '[OK]' if pnl > 0 else '[X]'
        print(f"  {session_name}: {total} trades, WR={wr:.0f}%, PnL={pnl:+.1f}R {status}")

print('\n' + '=' * 70)
print('RECOMMANDATIONS')
print('=' * 70)

mt5.shutdown()

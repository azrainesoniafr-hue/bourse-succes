#!/usr/bin/env python
"""
Backtest: SMC signals vs MA alignment
Compare:
1. Trades avec MA alignées (conservative)
2. Trades avec signaux SMC seulement (agressif)
"""
import sys
sys.path.insert(0, '..')
import MetaTrader5 as mt5
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from FTMO_SMC_ICT_BEST import calculate_indicators, analyze_signal, SYMBOL_CONFIGS

mt5.initialize()

SYMBOLS = ['EURUSD', 'GBPUSD', 'USDJPY', 'GBPJPY', 'XAUUSD', 'EURJPY', 'US100.cash', 'US500.cash', 'AUDUSD', 'USDCAD', 'NZDUSD', 'USDCHF', 'EURGBP', 'AUDNZD']
DAYS_BACK = 30  # 1 mois

results_ma_aligned = []
results_smc_only = []

print('=' * 70)
print(f'BACKTEST: SMC vs MA Alignment ({DAYS_BACK} jours)')
print('=' * 70)

for symbol in SYMBOLS:
    symbol_key = symbol.replace('.cash', '')
    config = SYMBOL_CONFIGS.get(symbol_key, {})
    if not config.get('enabled', False):
        continue
    
    rr_ratio = config.get('rr_ratio', 2.5)
    
    print(f'\n[{symbol}] Loading data...')
    
    # Get data
    h4 = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_H4, 0, 500)
    m15 = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_M15, 0, 3000)
    m5 = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_M5, 0, 5000)
    
    if h4 is None or m15 is None or m5 is None:
        print(f'  [!] No data')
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
    
    # Filter to last N days
    cutoff = datetime.now() - timedelta(days=DAYS_BACK)
    df_m15 = df_m15[df_m15.index >= cutoff]
    
    if len(df_m15) < 100:
        print(f'  [!] Not enough data')
        continue
    
    trades_ma = 0
    wins_ma = 0
    pnl_ma = 0.0
    
    trades_smc = 0
    wins_smc = 0
    pnl_smc = 0.0
    
    # Simulate trades every 4 hours (avoid overtrading)
    for i in range(100, len(df_m15), 16):
        current_time = df_m15.index[i]
        
        # Find corresponding H4 and M5 data
        h4_mask = df_h4.index <= current_time
        m5_mask = df_m5.index <= current_time
        
        if h4_mask.sum() < 20 or m5_mask.sum() < 20:
            continue
        
        result = analyze_signal(df_h4[h4_mask], df_m15.iloc[:i+1], df_m5[m5_mask], i, symbol_key)
        
        signal = result.get('signal', 'HOLD')
        if signal == 'HOLD':
            continue
        
        entry_price = df_m15.iloc[i]['close']
        atr = df_m15.iloc[i].get('atr', entry_price * 0.01)
        
        # Calculate SL/TP
        if signal == 'BUY':
            sl_distance = atr * 1.5
            sl = entry_price - sl_distance
            tp = entry_price + sl_distance * rr_ratio
        else:
            sl_distance = atr * 1.5
            sl = entry_price + sl_distance
            tp = entry_price - sl_distance * rr_ratio
        
        # Check MA alignment
        current = df_m15.iloc[i]
        h4_current = df_h4[h4_mask].iloc[-1]
        
        m15_trend = 'BULL' if current['ma_fast'] > current['ma_slow'] else 'BEAR'
        h4_trend = 'BULL' if h4_current['ma_fast'] > h4_current['ma_slow'] else 'BEAR'
        
        ma_aligned = (signal == 'BUY' and m15_trend == 'BULL' and h4_trend == 'BULL') or \
                     (signal == 'SELL' and m15_trend == 'BEAR' and h4_trend == 'BEAR')
        
        # Simulate trade outcome (look ahead 48 bars = 12h)
        future_bars = min(48, len(df_m15) - i - 1)
        if future_bars < 10:
            continue
        
        hit_tp = False
        hit_sl = False
        
        for j in range(1, future_bars + 1):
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
        
        # Calculate PnL
        if hit_tp:
            pnl = sl_distance * rr_ratio
            win = 1
        elif hit_sl:
            pnl = -sl_distance
            win = 0
        else:
            # Neither hit - use last price
            last_price = df_m15.iloc[min(i + future_bars, len(df_m15) - 1)]['close']
            if signal == 'BUY':
                pnl = last_price - entry_price
            else:
                pnl = entry_price - last_price
            win = 1 if pnl > 0 else 0
        
        # Normalize PnL to pips/points
        if 'JPY' in symbol:
            pnl_norm = pnl / 0.01
        elif 'XAU' in symbol:
            pnl_norm = pnl
        elif 'US' in symbol:
            pnl_norm = pnl
        else:
            pnl_norm = pnl / 0.0001
        
        # Record results
        if ma_aligned:
            trades_ma += 1
            wins_ma += win
            pnl_ma += pnl_norm
        else:
            # SMC signal but MA not aligned
            trades_smc += 1
            wins_smc += win
            pnl_smc += pnl_norm
    
    if trades_ma > 0:
        wr_ma = (wins_ma / trades_ma) * 100
        results_ma_aligned.append({
            'symbol': symbol,
            'trades': trades_ma,
            'wins': wins_ma,
            'wr': wr_ma,
            'pnl': pnl_ma
        })
        print(f'  MA Aligned: {trades_ma} trades, WR={wr_ma:.0f}%, PnL={pnl_ma:+.1f}')
    
    if trades_smc > 0:
        wr_smc = (wins_smc / trades_smc) * 100
        results_smc_only.append({
            'symbol': symbol,
            'trades': trades_smc,
            'wins': wins_smc,
            'wr': wr_smc,
            'pnl': pnl_smc
        })
        print(f'  SMC Only:   {trades_smc} trades, WR={wr_smc:.0f}%, PnL={pnl_smc:+.1f}')

# Summary
print('\n' + '=' * 70)
print('RESUME')
print('=' * 70)

total_ma = sum(r['trades'] for r in results_ma_aligned)
wins_ma = sum(r['wins'] for r in results_ma_aligned)
pnl_ma = sum(r['pnl'] for r in results_ma_aligned)

total_smc = sum(r['trades'] for r in results_smc_only)
wins_smc = sum(r['wins'] for r in results_smc_only)
pnl_smc = sum(r['pnl'] for r in results_smc_only)

print(f'\n[MA ALIGNED - Conservative]')
print(f'  Trades: {total_ma}')
print(f'  Win Rate: {(wins_ma/total_ma*100) if total_ma > 0 else 0:.1f}%')
print(f'  PnL: {pnl_ma:+.1f} pips')

print(f'\n[SMC ONLY - Agressif]')
print(f'  Trades: {total_smc}')
print(f'  Win Rate: {(wins_smc/total_smc*100) if total_smc > 0 else 0:.1f}%')
print(f'  PnL: {pnl_smc:+.1f} pips')

print(f'\n[COMBINED - Tous signaux SMC]')
print(f'  Trades: {total_ma + total_smc}')
total_wins = wins_ma + wins_smc
total_trades = total_ma + total_smc
print(f'  Win Rate: {(total_wins/total_trades*100) if total_trades > 0 else 0:.1f}%')
print(f'  PnL: {pnl_ma + pnl_smc:+.1f} pips')

print('\n' + '=' * 70)
if total_smc > 0 and pnl_smc > 0:
    print('CONCLUSION: Les signaux SMC sans MA alignees sont PROFITABLES')
    print('=> Garder les trades meme quand MA non alignees')
elif total_smc > 0:
    print('CONCLUSION: Les signaux SMC sans MA alignees sont PERDANTS')
    print('=> Filtrer les trades avec MA alignees')
else:
    print('CONCLUSION: Pas assez de donnees SMC-only')

mt5.shutdown()

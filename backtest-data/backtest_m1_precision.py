#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Backtest PRECIS avec données M1 HISTDATA
Compare entrée MARKET immédiate vs délai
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
    calculate_sl_tp, INITIAL_CAPITAL, RISK_PER_TRADE, MIN_RR
)

def load_histdata_m1(symbol: str, years: list = [2024, 2025]) -> pd.DataFrame:
    """Charge les données M1 HISTDATA"""
    
    base_path = f"./{symbol}"
    all_data = []
    
    def load_zip(zip_path):
        if not os.path.exists(zip_path):
            return None
        try:
            with zipfile.ZipFile(zip_path, 'r') as z:
                for name in z.namelist():
                    if name.endswith('.csv'):
                        with z.open(name) as f:
                            df = pd.read_csv(f, header=None, 
                                           names=['datetime', 'open', 'high', 'low', 'close', 'volume'],
                                           sep=';')
                            return df
        except:
            pass
        return None
    
    for year in years:
        # Fichiers mensuels
        for month in range(1, 13):
            zip_path = f"{base_path}/HISTDATA_COM_ASCII_{symbol}_M1{year}{month:02d}.zip"
            df = load_zip(zip_path)
            if df is not None:
                all_data.append(df)
        
        # Fichier annuel
        zip_path = f"{base_path}/HISTDATA_COM_ASCII_{symbol}_M1{year}.zip"
        df = load_zip(zip_path)
        if df is not None:
            all_data.append(df)
    
    if not all_data:
        return pd.DataFrame()
    
    df = pd.concat(all_data, ignore_index=True)
    df['datetime'] = pd.to_datetime(df['datetime'].astype(str), format='%Y%m%d %H%M%S', errors='coerce')
    df = df.dropna(subset=['datetime'])
    df.set_index('datetime', inplace=True)
    df = df[['open', 'high', 'low', 'close', 'volume']].sort_index()
    df = df[~df.index.duplicated(keep='first')]
    
    return df

def resample_tf(df_m1: pd.DataFrame, timeframe: str) -> pd.DataFrame:
    tf_map = {'H4': '4h', 'M15': '15min', 'M5': '5min'}
    tf = tf_map.get(timeframe, timeframe)
    
    return df_m1.resample(tf).agg({
        'open': 'first', 'high': 'max', 'low': 'min', 'close': 'last', 'volume': 'sum'
    }).dropna()

def run_backtest_m1(symbol: str, entry_delay_minutes: int = 0) -> dict:
    """
    Backtest précis avec données M1
    entry_delay_minutes: 0 = MARKET immédiat, >0 = attendre X minutes
    """
    
    config = SYMBOL_CONFIGS.get(symbol)
    if not config or not config.get('enabled'):
        return {'symbol': symbol, 'enabled': False}
    
    delay_str = f"MARKET" if entry_delay_minutes == 0 else f"DELAY {entry_delay_minutes}min"
    print(f"\n{'='*70}")
    print(f"BACKTEST M1 {symbol} - {delay_str}")
    print(f"{'='*70}")
    
    # Charger M1
    df_m1 = load_histdata_m1(symbol)
    if df_m1.empty:
        print(f"  Pas de données M1")
        return {'symbol': symbol, 'error': 'No M1 data'}
    
    print(f"  M1: {len(df_m1)} barres | {df_m1.index[0]} -> {df_m1.index[-1]}")
    
    # Créer timeframes
    df_h4 = resample_tf(df_m1, 'H4')
    df_m15 = resample_tf(df_m1, 'M15')
    df_m5 = resample_tf(df_m1, 'M5')
    
    df_h4 = calculate_indicators(df_h4)
    df_m15 = calculate_indicators(df_m15)
    df_m5 = calculate_indicators(df_m5)
    
    capital = INITIAL_CAPITAL
    max_capital = INITIAL_CAPITAL
    max_drawdown = 0
    trades = []
    position = None
    
    for idx in range(100, len(df_m15) - 5):
        current_time = df_m15.index[idx]
        
        # Gérer position ouverte avec M1
        if position:
            m1_window = df_m1[(df_m1.index > position['entry_time']) & (df_m1.index <= current_time)]
            
            for _, bar in m1_window.iterrows():
                hit_sl = hit_tp = False
                
                if position['signal'] == 'BUY':
                    if bar['low'] <= position['sl']:
                        hit_sl, exit_price = True, position['sl']
                    elif bar['high'] >= position['tp']:
                        hit_tp, exit_price = True, position['tp']
                else:
                    if bar['high'] >= position['sl']:
                        hit_sl, exit_price = True, position['sl']
                    elif bar['low'] <= position['tp']:
                        hit_tp, exit_price = True, position['tp']
                
                if hit_sl or hit_tp:
                    if position['signal'] == 'BUY':
                        pnl_pips = (exit_price - position['entry_price']) / config['pip_size']
                    else:
                        pnl_pips = (position['entry_price'] - exit_price) / config['pip_size']
                    
                    pnl = pnl_pips * config['pip_value'] * position['size']
                    
                    position['exit_price'] = exit_price
                    position['exit_time'] = str(bar.name)
                    position['profit'] = round(pnl, 2)
                    position['result'] = 'TP' if hit_tp else 'SL'
                    
                    capital += pnl
                    max_capital = max(max_capital, capital)
                    dd = (max_capital - capital) / max_capital * 100
                    max_drawdown = max(max_drawdown, dd)
                    
                    trades.append(position)
                    position = None
                    break
        
        # Nouveau signal
        if not position:
            analysis = analyze_signal(df_h4, df_m15, df_m5, idx, symbol)
            
            if analysis['signal'] != 'HOLD':
                signal_time = current_time
                signal = analysis['signal']
                
                # Déterminer le temps d'entrée
                if entry_delay_minutes == 0:
                    # MARKET: entrée sur l'open de la bougie M15 suivante
                    entry_time = df_m15.index[idx + 1]
                    entry_price = df_m15.iloc[idx + 1]['open']
                else:
                    # DELAY: attendre X minutes et prendre le prix M1
                    target_time = signal_time + timedelta(minutes=entry_delay_minutes)
                    m1_at_delay = df_m1[(df_m1.index >= target_time) & 
                                       (df_m1.index <= target_time + timedelta(minutes=1))]
                    if len(m1_at_delay) == 0:
                        continue
                    entry_time = m1_at_delay.index[0]
                    entry_price = m1_at_delay.iloc[0]['close']
                
                # Calculer SL/TP
                sl, tp = calculate_sl_tp(signal, entry_price, df_m15, idx, symbol)
                
                # Taille position
                risk_amount = capital * RISK_PER_TRADE
                sl_distance = abs(entry_price - sl)
                if sl_distance == 0:
                    continue
                size = risk_amount / (sl_distance / config['pip_size'] * config['pip_value'])
                size = min(size, 10)
                
                position = {
                    'symbol': symbol,
                    'signal': signal,
                    'signal_time': str(signal_time),
                    'entry_time': entry_time,
                    'entry_price': entry_price,
                    'sl': sl,
                    'tp': tp,
                    'size': round(size, 2),
                    'delay': entry_delay_minutes
                }
    
    if not trades:
        return {'symbol': symbol, 'total_trades': 0}
    
    wins = len([t for t in trades if t['profit'] > 0])
    total_profit = sum(t['profit'] for t in trades)
    win_rate = wins / len(trades) * 100
    
    buy_trades = [t for t in trades if t['signal'] == 'BUY']
    sell_trades = [t for t in trades if t['signal'] == 'SELL']
    
    results = {
        'symbol': symbol,
        'delay_minutes': entry_delay_minutes,
        'total_trades': len(trades),
        'wins': wins,
        'win_rate': round(win_rate, 2),
        'total_profit': round(total_profit, 2),
        'max_drawdown': round(max_drawdown, 2),
        'buy_count': len(buy_trades),
        'buy_profit': round(sum(t['profit'] for t in buy_trades), 2),
        'sell_count': len(sell_trades),
        'sell_profit': round(sum(t['profit'] for t in sell_trades), 2)
    }
    
    status = "OK" if total_profit > 0 else "LOSS"
    print(f"\n  RESULTATS {symbol} ({delay_str}):")
    print(f"    Trades: {len(trades)} | WR: {win_rate:.1f}% | P/L: ${total_profit:+,.2f} [{status}]")
    print(f"    BUY: {len(buy_trades)} trades, ${sum(t['profit'] for t in buy_trades):+,.2f}")
    print(f"    SELL: {len(sell_trades)} trades, ${sum(t['profit'] for t in sell_trades):+,.2f}")
    print(f"    Max DD: {max_drawdown:.1f}%")
    
    return results

def main():
    print("="*70)
    print("BACKTEST PRECISION M1 - MARKET vs DELAY")
    print("="*70)
    
    symbols = ['EURJPY', 'EURUSD']  # Symboles avec données M1
    delays = [0, 1, 5, 10, 15]  # 0 = MARKET immédiat
    
    all_results = {}
    
    for symbol in symbols:
        if symbol not in SYMBOL_CONFIGS or not SYMBOL_CONFIGS[symbol].get('enabled'):
            continue
        
        all_results[symbol] = {}
        for delay in delays:
            result = run_backtest_m1(symbol, delay)
            all_results[symbol][delay] = result
    
    # Résumé comparatif
    print("\n" + "="*70)
    print("COMPARAISON MARKET vs DELAY")
    print("="*70)
    
    for symbol, results in all_results.items():
        print(f"\n{symbol}:")
        print(f"  {'Délai':<15} {'Trades':<10} {'WR':<10} {'Profit':<15} {'Max DD':<10}")
        print(f"  " + "-"*60)
        
        for delay, res in sorted(results.items()):
            if res.get('total_trades', 0) > 0:
                delay_str = "MARKET" if delay == 0 else f"{delay} min"
                print(f"  {delay_str:<15} {res['total_trades']:<10} {res['win_rate']:.1f}%     ${res['total_profit']:>+10,.2f}   {res['max_drawdown']:.1f}%")
    
    # Sauvegarder
    output_file = f"M1_precision_backtest_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    with open(output_file, 'w', encoding='utf-8') as f:
        json.dump(all_results, f, indent=2, default=str)
    print(f"\n[OK] Résultats: {output_file}")

if __name__ == "__main__":
    main()

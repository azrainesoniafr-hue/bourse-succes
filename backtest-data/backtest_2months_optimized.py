#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
BACKTEST 2 MOIS - CONFIGS OPTIMISEES
Test des nouvelles configs EURUSD/USDJPY avec Entry=LIMIT_PULLBACK_0.5
"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import MetaTrader5 as mt5
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from FTMO_SMC_ICT_BEST import calculate_indicators, analyze_signal, SYMBOL_CONFIGS

INITIAL_CAPITAL = 10000
RISK_PER_TRADE = 0.01
BACKTEST_DAYS = 60  # 2 mois

SYMBOLS = ['EURUSD', 'USDJPY', 'GBPUSD', 'GBPJPY', 'EURJPY', 'XAUUSD', 'US100.cash', 'US500.cash']

def get_pip_config(symbol):
    s = symbol.upper()
    if 'XAU' in s:
        return 0.01, 1.0
    elif 'US100' in s or 'US500' in s:
        return 1.0, 1.0
    elif 'JPY' in s:
        return 0.001, 0.64
    else:
        return 0.00001, 1.0

def get_mt5_data(symbol, timeframe, days=60):
    tf_map = {'M5': mt5.TIMEFRAME_M5, 'M15': mt5.TIMEFRAME_M15, 'H4': mt5.TIMEFRAME_H4}
    rates = mt5.copy_rates_from(symbol, tf_map[timeframe], datetime.now(), days * 24 * 4)
    if rates is None:
        return None
    df = pd.DataFrame(rates)
    df['time'] = pd.to_datetime(df['time'], unit='s')
    df.set_index('time', inplace=True)
    return calculate_indicators(df)

def calculate_entry_price(entry_type, signal, current_price, atr):
    """Calcule prix d'entree selon type"""
    if entry_type == 'LIMIT_PULLBACK_0.5':
        if signal == 'BUY':
            return current_price - atr * 0.5
        else:
            return current_price + atr * 0.5
    elif entry_type == 'LIMIT_PULLBACK_0.3':
        if signal == 'BUY':
            return current_price - atr * 0.3
        else:
            return current_price + atr * 0.3
    else:  # MARKET or LIMIT_PULLBACK
        return current_price

def run_backtest(symbol, df_h4, df_m15, df_m5):
    """Backtest avec configs optimisees"""
    
    symbol_key = symbol.replace('.cash', '')
    config = SYMBOL_CONFIGS.get(symbol_key, {})
    
    if not config.get('enabled', False):
        return {'symbol': symbol, 'trades': [], 'pnl': 0, 'skipped': True}
    
    rr_ratio = config.get('rr_ratio', 2.5)
    sl_buffer = config.get('sl_buffer', 0.3)
    entry_type = config.get('entry_type', 'MARKET')
    buy_config = config.get('buy', {})
    sell_config = config.get('sell', {})
    buy_enabled = buy_config.get('enabled', True)
    sell_enabled = sell_config.get('enabled', True)
    buy_hours = buy_config.get('hours', list(range(24)))
    sell_hours = sell_config.get('hours', list(range(24)))
    
    pip_value, pip_value_per_lot = get_pip_config(symbol)
    
    capital = INITIAL_CAPITAL
    trades = []
    position = None
    
    for i in range(100, len(df_m15)):
        current_time = df_m15.index[i]
        current_hour = current_time.hour
        current_day = current_time.weekday()
        
        if current_day >= 5:
            continue
        
        current_price = df_m15.iloc[i]['close']
        high = df_m15.iloc[i]['high']
        low = df_m15.iloc[i]['low']
        atr = df_m15.iloc[i].get('atr', current_price * 0.001)
        
        # Gestion position
        if position is not None:
            if position['type'] == 'buy':
                if low <= position['sl']:
                    capital -= position['risk']
                    trades.append({'type': 'BUY', 'result': 'SL', 'pnl': -position['risk']})
                    position = None
                elif high >= position['tp']:
                    profit = position['risk'] * rr_ratio
                    capital += profit
                    trades.append({'type': 'BUY', 'result': 'TP', 'pnl': profit})
                    position = None
            else:
                if high >= position['sl']:
                    capital -= position['risk']
                    trades.append({'type': 'SELL', 'result': 'SL', 'pnl': -position['risk']})
                    position = None
                elif low <= position['tp']:
                    profit = position['risk'] * rr_ratio
                    capital += profit
                    trades.append({'type': 'SELL', 'result': 'TP', 'pnl': profit})
                    position = None
        
        if position is not None:
            continue
        
        # Detection signal
        h4_mask = df_h4.index <= current_time
        m5_mask = df_m5.index <= current_time
        
        if h4_mask.sum() < 50 or m5_mask.sum() < 20:
            continue
        
        try:
            result = analyze_signal(df_h4[h4_mask], df_m15.iloc[:i+1], df_m5[m5_mask], i, symbol_key)
        except:
            continue
        
        signal = result.get('signal', 'HOLD')
        
        if signal == 'HOLD':
            continue
        if signal == 'BUY' and (not buy_enabled or current_hour not in buy_hours):
            continue
        if signal == 'SELL' and (not sell_enabled or current_hour not in sell_hours):
            continue
        
        # Calcul entree/SL/TP
        m15_recent = df_m15.iloc[max(0, i-20):i+1]
        risk = capital * RISK_PER_TRADE
        
        entry = calculate_entry_price(entry_type, signal, current_price, atr)
        
        if signal == 'BUY':
            liq_zone = m15_recent['low'].min()
            sl = liq_zone - atr * sl_buffer
            sl_dist = entry - sl
            tp = entry + sl_dist * rr_ratio
        else:
            liq_zone = m15_recent['high'].max()
            sl = liq_zone + atr * sl_buffer
            sl_dist = sl - entry
            tp = entry - sl_dist * rr_ratio
        
        if sl_dist <= 0 or sl_dist > current_price * 0.02:
            continue
        
        position = {
            'type': signal.lower(),
            'entry': entry,
            'sl': sl,
            'tp': tp,
            'risk': risk
        }
    
    # Fermer position
    if position is not None:
        final_price = df_m15.iloc[-1]['close']
        if position['type'] == 'buy':
            final_pnl = (final_price - position['entry']) / pip_value * (risk / (abs(position['entry'] - position['sl']) / pip_value))
        else:
            final_pnl = (position['entry'] - final_price) / pip_value * (risk / (abs(position['sl'] - position['entry']) / pip_value))
        capital += final_pnl
        trades.append({'type': position['type'].upper(), 'result': 'END', 'pnl': final_pnl})
    
    return {
        'symbol': symbol,
        'trades': trades,
        'pnl': capital - INITIAL_CAPITAL,
        'config': {'rr': rr_ratio, 'entry': entry_type},
        'skipped': False
    }

def main():
    print("="*70)
    print("BACKTEST 2 MOIS - CONFIGS OPTIMISEES")
    print("EURUSD & USDJPY avec Entry=LIMIT_PULLBACK_0.5, RR=3.0")
    print("="*70)
    
    if not mt5.initialize():
        print("MT5 init failed")
        return
    
    results = []
    
    for symbol in SYMBOLS:
        print(f"\n{'='*50}")
        print(f"BACKTEST {symbol}")
        print(f"{'='*50}")
        
        symbol_key = symbol.replace('.cash', '')
        config = SYMBOL_CONFIGS.get(symbol_key, {})
        
        if not config.get('enabled', False):
            print(f"  Desactive")
            continue
        
        df_h4 = get_mt5_data(symbol, 'H4', BACKTEST_DAYS)
        df_m15 = get_mt5_data(symbol, 'M15', BACKTEST_DAYS)
        df_m5 = get_mt5_data(symbol, 'M5', BACKTEST_DAYS)
        
        if df_h4 is None or df_m15 is None or df_m5 is None:
            print(f"  Pas de donnees")
            continue
        
        print(f"  Config: RR={config.get('rr_ratio')}, Entry={config.get('entry_type')}")
        print(f"  Periode: {df_m15.index[0].date()} -> {df_m15.index[-1].date()}")
        
        result = run_backtest(symbol, df_h4, df_m15, df_m5)
        
        if result.get('skipped'):
            continue
        
        results.append(result)
        
        trades = result['trades']
        if trades:
            wins = len([t for t in trades if t['pnl'] > 0])
            wr = wins / len(trades) * 100
            print(f"  Trades: {len(trades)}")
            print(f"  Win Rate: {wr:.1f}%")
            print(f"  PnL: ${result['pnl']:,.0f}")
            print(f"  Return: {result['pnl']/INITIAL_CAPITAL*100:.1f}%")
    
    mt5.shutdown()
    
    # Resume
    print("\n" + "="*70)
    print("RESUME 2 MOIS - CONFIGS OPTIMISEES")
    print("="*70)
    
    total_pnl = 0
    total_trades = 0
    total_wins = 0
    
    print(f"\n{'Symbole':<12} {'RR':>5} {'Entry':<20} {'Trades':>7} {'WR':>7} {'PnL':>10} {'Return':>8}")
    print("-"*75)
    
    for r in results:
        cfg = r.get('config', {})
        trades = r['trades']
        wins = len([t for t in trades if t['pnl'] > 0])
        wr = wins / len(trades) * 100 if trades else 0
        
        print(f"{r['symbol']:<12} {cfg.get('rr', '-'):>5} {cfg.get('entry', '-'):<20} {len(trades):>7} {wr:>6.1f}% ${r['pnl']:>8,.0f} {r['pnl']/INITIAL_CAPITAL*100:>7.1f}%")
        
        total_pnl += r['pnl']
        total_trades += len(trades)
        total_wins += wins
    
    print("-"*75)
    total_wr = total_wins / total_trades * 100 if total_trades else 0
    print(f"{'TOTAL':<12} {'-':>5} {'-':<20} {total_trades:>7} {total_wr:>6.1f}% ${total_pnl:>8,.0f} {total_pnl/INITIAL_CAPITAL*100:>7.1f}%")
    
    print(f"\n{'='*70}")
    print(f"CAPITAL INITIAL: ${INITIAL_CAPITAL:,.0f}")
    print(f"CAPITAL FINAL: ${INITIAL_CAPITAL + total_pnl:,.0f}")
    print(f"GAIN 2 MOIS: ${total_pnl:,.0f} ({total_pnl/INITIAL_CAPITAL*100:.1f}%)")
    print(f"{'='*70}")

if __name__ == "__main__":
    main()

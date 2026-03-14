#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Optimisation US100 - trouver le bon RR"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import MetaTrader5 as mt5
import pandas as pd
import numpy as np
from datetime import datetime
from FTMO_SMC_ICT_BEST import calculate_indicators, analyze_signal

SYMBOL = "US100.cash"
INITIAL_CAPITAL = 100000
RISK_PER_TRADE = 0.01

def get_mt5_data(symbol, timeframe, days=90):
    if not mt5.initialize():
        return None
    rates = mt5.copy_rates_from(symbol, timeframe, datetime.now(), days * 24 * 4)
    if rates is None:
        return None
    df = pd.DataFrame(rates)
    df['time'] = pd.to_datetime(df['time'], unit='s')
    df.set_index('time', inplace=True)
    return df

def run_backtest(df_h4, df_m15, df_m5, rr_ratio, allowed_hours, buy_enabled=True, sell_enabled=True):
    capital = INITIAL_CAPITAL
    trades = []
    position = None
    
    for i in range(100, len(df_m15)):
        current_time = df_m15.index[i]
        current_hour = current_time.hour
        current_price = df_m15.iloc[i]['close']
        atr = df_m15.iloc[i].get('atr', current_price * 0.005)
        
        if position is not None:
            if position['type'] == 'buy':
                if df_m15.iloc[i]['low'] <= position['sl']:
                    capital -= position['risk']
                    position['result'] = 'SL'
                    trades.append(position)
                    position = None
                elif df_m15.iloc[i]['high'] >= position['tp']:
                    capital += position['risk'] * rr_ratio
                    position['result'] = 'TP'
                    trades.append(position)
                    position = None
            else:
                if df_m15.iloc[i]['high'] >= position['sl']:
                    capital -= position['risk']
                    position['result'] = 'SL'
                    trades.append(position)
                    position = None
                elif df_m15.iloc[i]['low'] <= position['tp']:
                    capital += position['risk'] * rr_ratio
                    position['result'] = 'TP'
                    trades.append(position)
                    position = None
        
        if position is None and current_hour in allowed_hours:
            h4_mask = df_h4.index <= current_time
            m5_mask = df_m5.index <= current_time
            if h4_mask.sum() < 50 or m5_mask.sum() < 20:
                continue
            
            try:
                result = analyze_signal(df_h4[h4_mask], df_m15.iloc[:i+1], df_m5[m5_mask], i, 'US100')
            except:
                continue
            
            signal = result.get('signal', 'HOLD')
            if signal == 'HOLD':
                continue
            if signal == 'BUY' and not buy_enabled:
                continue
            if signal == 'SELL' and not sell_enabled:
                continue
            
            m15_recent = df_m15.iloc[max(0, i-20):i+1]
            risk = capital * RISK_PER_TRADE
            
            if signal == 'BUY':
                liq = m15_recent['low'].min()
                sl = liq - atr * 0.3
                sl_dist = current_price - sl
                tp = current_price + sl_dist * rr_ratio
            else:
                liq = m15_recent['high'].max()
                sl = liq + atr * 0.3
                sl_dist = sl - current_price
                tp = current_price - sl_dist * rr_ratio
            
            if sl_dist <= 0 or sl_dist > current_price * 0.02:
                continue
            
            position = {'type': signal.lower(), 'entry': current_price, 'sl': sl, 'tp': tp, 'risk': risk, 'hour': current_hour}
    
    if not trades:
        return {'trades': 0, 'pnl': 0, 'wr': 0}
    
    wins = len([t for t in trades if t['result'] == 'TP'])
    pnl = capital - INITIAL_CAPITAL
    return {'trades': len(trades), 'wins': wins, 'pnl': pnl, 'wr': wins/len(trades)*100, 'trade_list': trades}

def main():
    print('='*70)
    print('OPTIMISATION US100')
    print('='*70)
    
    mt5.initialize()
    
    df_h4 = get_mt5_data(SYMBOL, mt5.TIMEFRAME_H4, 90)
    df_m15 = get_mt5_data(SYMBOL, mt5.TIMEFRAME_M15, 90)
    df_m5 = get_mt5_data(SYMBOL, mt5.TIMEFRAME_M5, 90)
    
    if df_h4 is None or df_m15 is None:
        print("Erreur chargement donnees")
        return
    
    print(f"Donnees: {len(df_m15)} bars M15")
    
    df_h4 = calculate_indicators(df_h4)
    df_m15 = calculate_indicators(df_m15)
    df_m5 = calculate_indicators(df_m5)
    
    # Test RR
    print('\n--- TEST RR RATIOS ---')
    for rr in [1.5, 2.0, 2.5, 3.0, 3.5, 4.0]:
        r = run_backtest(df_h4, df_m15, df_m5, rr, list(range(24)))
        print(f"RR={rr}: {r['trades']} trades, WR={r['wr']:.1f}%, PnL=${r['pnl']:,.0f}")
    
    # Test sessions
    print('\n--- TEST SESSIONS (RR=2.0) ---')
    sessions = [
        ("Toutes", list(range(24))),
        ("London (8-16)", list(range(8, 17))),
        ("NY (14-22)", list(range(14, 23))),
        ("US Open (14-18)", list(range(14, 19))),
    ]
    for name, hours in sessions:
        r = run_backtest(df_h4, df_m15, df_m5, 2.0, hours)
        print(f"{name}: {r['trades']} trades, WR={r['wr']:.1f}%, PnL=${r['pnl']:,.0f}")
    
    # Test direction
    print('\n--- TEST DIRECTION (RR=2.0, Toutes heures) ---')
    buy = run_backtest(df_h4, df_m15, df_m5, 2.0, list(range(24)), True, False)
    sell = run_backtest(df_h4, df_m15, df_m5, 2.0, list(range(24)), False, True)
    both = run_backtest(df_h4, df_m15, df_m5, 2.0, list(range(24)), True, True)
    print(f"BUY ONLY:  {buy['trades']} trades, WR={buy['wr']:.1f}%, PnL=${buy['pnl']:,.0f}")
    print(f"SELL ONLY: {sell['trades']} trades, WR={sell['wr']:.1f}%, PnL=${sell['pnl']:,.0f}")
    print(f"BUY+SELL:  {both['trades']} trades, WR={both['wr']:.1f}%, PnL=${both['pnl']:,.0f}")
    
    mt5.shutdown()

if __name__ == "__main__":
    main()

#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
OPTIMISATION COMPLETE XAGUSD (Silver)
Test de toutes les combinaisons pour maximiser les profits
"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import MetaTrader5 as mt5
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import Dict, List, Tuple
from itertools import combinations

from FTMO_SMC_ICT_BEST import calculate_indicators, analyze_signal, BLOCKED_DAYS

SYMBOL = "XAGUSD"
INITIAL_CAPITAL = 100000
RISK_PER_TRADE = 0.01

def get_mt5_data(symbol: str, timeframe, days: int = 90) -> pd.DataFrame:
    """Fetch data from MT5 - 3 mois de donnees"""
    if not mt5.initialize():
        return None
    
    rates = mt5.copy_rates_from(symbol, timeframe, datetime.now(), days * 24 * 4)
    if rates is None or len(rates) == 0:
        return None
    
    df = pd.DataFrame(rates)
    df['time'] = pd.to_datetime(df['time'], unit='s')
    df.set_index('time', inplace=True)
    return df

def run_backtest(df_h4, df_m15, df_m5, rr_ratio, allowed_hours, 
                 buy_enabled=True, sell_enabled=True) -> Dict:
    """Run backtest with specific parameters"""
    capital = INITIAL_CAPITAL
    trades = []
    position = None
    start_idx = 100
    
    for i in range(start_idx, len(df_m15)):
        current_time = df_m15.index[i]
        current_hour = current_time.hour
        current_day = current_time.weekday()
        
        if current_day in BLOCKED_DAYS:
            continue
        
        current_price = df_m15.iloc[i]['close']
        atr = df_m15.iloc[i].get('atr', current_price * 0.01)
        
        # Close position
        if position is not None:
            if position['type'] == 'buy':
                if df_m15.iloc[i]['low'] <= position['sl']:
                    pnl = -position['risk_amount']
                    capital += pnl
                    position['pnl'] = pnl
                    position['result'] = 'SL'
                    position['exit_time'] = current_time
                    trades.append(position)
                    position = None
                elif df_m15.iloc[i]['high'] >= position['tp']:
                    pnl = position['risk_amount'] * rr_ratio
                    capital += pnl
                    position['pnl'] = pnl
                    position['result'] = 'TP'
                    position['exit_time'] = current_time
                    trades.append(position)
                    position = None
            else:
                if df_m15.iloc[i]['high'] >= position['sl']:
                    pnl = -position['risk_amount']
                    capital += pnl
                    position['pnl'] = pnl
                    position['result'] = 'SL'
                    position['exit_time'] = current_time
                    trades.append(position)
                    position = None
                elif df_m15.iloc[i]['low'] <= position['tp']:
                    pnl = position['risk_amount'] * rr_ratio
                    capital += pnl
                    position['pnl'] = pnl
                    position['result'] = 'TP'
                    position['exit_time'] = current_time
                    trades.append(position)
                    position = None
        
        # New signal
        if position is None:
            if current_hour not in allowed_hours:
                continue
            
            h4_mask = df_h4.index <= current_time
            m5_mask = df_m5.index <= current_time
            
            if h4_mask.sum() < 50 or m5_mask.sum() < 20:
                continue
            
            try:
                result = analyze_signal(df_h4[h4_mask], df_m15.iloc[:i+1], df_m5[m5_mask], i, 'XAUUSD')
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
            risk_amount = capital * RISK_PER_TRADE
            
            if signal == 'BUY':
                liq_zone = m15_recent['low'].nsmallest(3).mean()
                sl = liq_zone - atr * 0.3
                sl_dist = current_price - sl
                tp = current_price + sl_dist * rr_ratio
            else:
                liq_zone = m15_recent['high'].nlargest(3).mean()
                sl = liq_zone + atr * 0.3
                sl_dist = sl - current_price
                tp = current_price - sl_dist * rr_ratio
            
            sl_dist = abs(current_price - sl)
            if sl_dist <= 0 or sl_dist > current_price * 0.05:
                continue
            
            position = {
                'type': signal.lower(),
                'entry_price': current_price,
                'entry_time': current_time,
                'sl': sl,
                'tp': tp,
                'risk_amount': risk_amount,
                'hour': current_hour
            }
    
    if len(trades) == 0:
        return {'total_trades': 0, 'win_rate': 0, 'total_pnl': 0, 'return_pct': 0, 'trades': []}
    
    wins = [t for t in trades if t['result'] == 'TP']
    return {
        'total_trades': len(trades),
        'wins': len(wins),
        'win_rate': len(wins) / len(trades) * 100,
        'total_pnl': sum(t['pnl'] for t in trades),
        'return_pct': (capital - INITIAL_CAPITAL) / INITIAL_CAPITAL * 100,
        'trades': trades
    }

def main():
    print("="*70)
    print("OPTIMISATION COMPLETE XAGUSD (Silver)")
    print("="*70)
    
    if not mt5.initialize():
        print("MT5 init failed")
        return
    
    print("\nChargement donnees 3 mois...")
    df_h4 = get_mt5_data(SYMBOL, mt5.TIMEFRAME_H4, 90)
    df_m15 = get_mt5_data(SYMBOL, mt5.TIMEFRAME_M15, 90)
    df_m5 = get_mt5_data(SYMBOL, mt5.TIMEFRAME_M5, 90)
    
    if df_h4 is None or df_m15 is None or df_m5 is None:
        print("Echec chargement donnees")
        mt5.shutdown()
        return
    
    print(f"M15: {len(df_m15)} bars | {df_m15.index[0]} -> {df_m15.index[-1]}")
    
    df_h4 = calculate_indicators(df_h4)
    df_m15 = calculate_indicators(df_m15)
    df_m5 = calculate_indicators(df_m5)
    
    results = []
    
    # Test RR ratios
    print("\n" + "="*70)
    print("TEST 1: RR RATIOS (toutes heures)")
    print("="*70)
    
    rr_tests = [1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5, 5.0]
    best_rr = 2.5
    best_rr_pnl = -999999
    
    for rr in rr_tests:
        r = run_backtest(df_h4, df_m15, df_m5, rr, list(range(24)))
        print(f"RR={rr}: {r['total_trades']} trades, WR={r['win_rate']:.1f}%, PnL=${r['total_pnl']:,.0f}")
        if r['total_pnl'] > best_rr_pnl:
            best_rr = rr
            best_rr_pnl = r['total_pnl']
    
    print(f"\n>>> Meilleur RR: {best_rr} (${best_rr_pnl:,.0f})")
    
    # Test sessions
    print("\n" + "="*70)
    print(f"TEST 2: SESSIONS (RR={best_rr})")
    print("="*70)
    
    sessions = [
        ("Toutes", list(range(24))),
        ("Asian (0-8h)", list(range(0, 9))),
        ("London (8-16h)", list(range(8, 17))),
        ("NY (14-22h)", list(range(14, 23))),
        ("London+NY (8-22h)", list(range(8, 23))),
        ("US Open (14-18h)", list(range(14, 19))),
        ("US Close (18-22h)", list(range(18, 23))),
        ("Overlap (14-16h)", list(range(14, 17))),
    ]
    
    best_session = "Toutes"
    best_session_hours = list(range(24))
    best_session_pnl = -999999
    
    for name, hours in sessions:
        r = run_backtest(df_h4, df_m15, df_m5, best_rr, hours)
        print(f"{name}: {r['total_trades']} trades, WR={r['win_rate']:.1f}%, PnL=${r['total_pnl']:,.0f}")
        if r['total_pnl'] > best_session_pnl:
            best_session = name
            best_session_hours = hours
            best_session_pnl = r['total_pnl']
    
    print(f"\n>>> Meilleure session: {best_session} (${best_session_pnl:,.0f})")
    
    # Test direction
    print("\n" + "="*70)
    print(f"TEST 3: DIRECTION (RR={best_rr}, {best_session})")
    print("="*70)
    
    buy_only = run_backtest(df_h4, df_m15, df_m5, best_rr, best_session_hours, True, False)
    sell_only = run_backtest(df_h4, df_m15, df_m5, best_rr, best_session_hours, False, True)
    both = run_backtest(df_h4, df_m15, df_m5, best_rr, best_session_hours, True, True)
    
    print(f"BUY ONLY:  {buy_only['total_trades']} trades, WR={buy_only['win_rate']:.1f}%, PnL=${buy_only['total_pnl']:,.0f}")
    print(f"SELL ONLY: {sell_only['total_trades']} trades, WR={sell_only['win_rate']:.1f}%, PnL=${sell_only['total_pnl']:,.0f}")
    print(f"BUY+SELL:  {both['total_trades']} trades, WR={both['win_rate']:.1f}%, PnL=${both['total_pnl']:,.0f}")
    
    best_dir = max([
        ("BUY ONLY", buy_only, True, False),
        ("SELL ONLY", sell_only, False, True),
        ("BUY+SELL", both, True, True)
    ], key=lambda x: x[1]['total_pnl'])
    
    print(f"\n>>> Meilleure direction: {best_dir[0]} (${best_dir[1]['total_pnl']:,.0f})")
    
    # Analyse par heure
    print("\n" + "="*70)
    print("TEST 4: ANALYSE PAR HEURE")
    print("="*70)
    
    best_result = best_dir[1]
    if best_result['trades']:
        hour_pnl = {}
        for h in range(24):
            h_trades = [t for t in best_result['trades'] if t['hour'] == h]
            if h_trades:
                h_pnl = sum(t['pnl'] for t in h_trades)
                h_wins = len([t for t in h_trades if t['result'] == 'TP'])
                hour_pnl[h] = {'trades': len(h_trades), 'pnl': h_pnl, 'wr': h_wins/len(h_trades)*100}
        
        print("\nHeures rentables:")
        profitable_hours = []
        for h in sorted(hour_pnl.keys()):
            stats = hour_pnl[h]
            status = "+" if stats['pnl'] > 0 else "-"
            print(f"  {h:02d}h: {stats['trades']} trades, WR={stats['wr']:.0f}%, PnL=${stats['pnl']:+,.0f} {status}")
            if stats['pnl'] > 0:
                profitable_hours.append(h)
        
        print(f"\nHeures rentables: {profitable_hours}")
    
    # Test avec heures rentables uniquement
    if profitable_hours:
        print("\n" + "="*70)
        print("TEST 5: HEURES RENTABLES UNIQUEMENT")
        print("="*70)
        
        r_profitable = run_backtest(df_h4, df_m15, df_m5, best_rr, profitable_hours, best_dir[2], best_dir[3])
        print(f"Heures rentables: {r_profitable['total_trades']} trades, WR={r_profitable['win_rate']:.1f}%, PnL=${r_profitable['total_pnl']:,.0f}")
        
        if r_profitable['total_pnl'] > best_dir[1]['total_pnl']:
            print(">>> AMELIORATION avec heures filtr ees!")
            best_session_hours = profitable_hours
            best_dir = (best_dir[0], r_profitable, best_dir[2], best_dir[3])
    
    # Test combinaisons RR + session optimisees
    print("\n" + "="*70)
    print("TEST 6: FINE-TUNING RR")
    print("="*70)
    
    fine_rr = [best_rr - 0.5, best_rr - 0.25, best_rr, best_rr + 0.25, best_rr + 0.5]
    fine_rr = [r for r in fine_rr if r >= 1.0]
    
    for rr in fine_rr:
        r = run_backtest(df_h4, df_m15, df_m5, rr, best_session_hours, best_dir[2], best_dir[3])
        print(f"RR={rr}: {r['total_trades']} trades, WR={r['win_rate']:.1f}%, PnL=${r['total_pnl']:,.0f}")
        if r['total_pnl'] > best_dir[1]['total_pnl']:
            best_rr = rr
            best_dir = (best_dir[0], r, best_dir[2], best_dir[3])
    
    # RESULTAT FINAL
    print("\n" + "="*70)
    print("CONFIGURATION OPTIMALE XAGUSD")
    print("="*70)
    
    final = best_dir[1]
    print(f"\nRR: {best_rr}")
    print(f"Session: {best_session_hours}")
    print(f"Direction: {best_dir[0]}")
    print(f"BUY: {best_dir[2]}")
    print(f"SELL: {best_dir[3]}")
    print(f"\nResultats 3 mois:")
    print(f"  Trades: {final['total_trades']}")
    print(f"  Win Rate: {final['win_rate']:.1f}%")
    print(f"  PnL: ${final['total_pnl']:,.0f}")
    print(f"  Return: {final['return_pct']:.1f}%")
    
    # Code config
    hours_list = best_session_hours
    if hours_list == list(range(24)):
        hours_str = "list(range(24))"
    elif hours_list == list(range(hours_list[0], hours_list[-1]+1)):
        hours_str = f"list(range({hours_list[0]}, {hours_list[-1]+1}))"
    else:
        hours_str = str(hours_list)
    
    print("\n" + "="*70)
    print("CODE CONFIG:")
    print("="*70)
    print(f"""
    'XAGUSD': {{
        'enabled': True,
        'pip_value': 50.0,
        'pip_size': 0.01,
        'spread': 0.03,
        'name': 'Silver',
        'sl_type': 'LIQUIDITY',
        'sl_buffer': 0.3,
        'rr_ratio': {best_rr},
        'entry_type': 'LIMIT_PULLBACK',
        'buy': {{
            'enabled': {best_dir[2]},
            'hours': {hours_str},
            'zones': ['DEEP_DISCOUNT', 'DISCOUNT', 'EQUILIBRIUM', 'PREMIUM', 'DEEP_PREMIUM'],
            'bad_zones': [],
            'min_score': 6
        }},
        'sell': {{
            'enabled': {best_dir[3]},
            'hours': {hours_str},
            'zones': ['DEEP_DISCOUNT', 'DISCOUNT', 'EQUILIBRIUM', 'PREMIUM', 'DEEP_PREMIUM'],
            'bad_zones': [],
            'min_score': 6
        }}
    }},
""")
    
    mt5.shutdown()
    print("\nOptimisation terminee!")

if __name__ == "__main__":
    main()

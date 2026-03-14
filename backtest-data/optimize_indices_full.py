#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
OPTIMISATION COMPLETE US100 & US500
Test de toutes les combinaisons pour maximiser les profits
"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import MetaTrader5 as mt5
import pandas as pd
import numpy as np
from datetime import datetime
from FTMO_SMC_ICT_BEST import calculate_indicators, analyze_signal

INITIAL_CAPITAL = 100000
RISK_PER_TRADE = 0.01

def get_mt5_data(symbol, timeframe, days=90):
    rates = mt5.copy_rates_from(symbol, timeframe, datetime.now(), days * 24 * 4)
    if rates is None:
        return None
    df = pd.DataFrame(rates)
    df['time'] = pd.to_datetime(df['time'], unit='s')
    df.set_index('time', inplace=True)
    return calculate_indicators(df)

def run_backtest(df_h4, df_m15, df_m5, rr_ratio, allowed_hours, buy_enabled=True, sell_enabled=True, symbol_ref='US100'):
    capital = INITIAL_CAPITAL
    trades = []
    position = None
    
    for i in range(100, len(df_m15)):
        current_time = df_m15.index[i]
        current_hour = current_time.hour
        current_day = current_time.weekday()
        
        if current_day >= 5:  # Skip weekend
            continue
        
        current_price = df_m15.iloc[i]['close']
        atr = df_m15.iloc[i].get('atr', current_price * 0.005)
        
        # Check position
        if position is not None:
            if position['type'] == 'buy':
                if df_m15.iloc[i]['low'] <= position['sl']:
                    capital -= position['risk']
                    trades.append({'result': 'SL', 'pnl': -position['risk'], 'hour': position['hour']})
                    position = None
                elif df_m15.iloc[i]['high'] >= position['tp']:
                    profit = position['risk'] * rr_ratio
                    capital += profit
                    trades.append({'result': 'TP', 'pnl': profit, 'hour': position['hour']})
                    position = None
            else:
                if df_m15.iloc[i]['high'] >= position['sl']:
                    capital -= position['risk']
                    trades.append({'result': 'SL', 'pnl': -position['risk'], 'hour': position['hour']})
                    position = None
                elif df_m15.iloc[i]['low'] <= position['tp']:
                    profit = position['risk'] * rr_ratio
                    capital += profit
                    trades.append({'result': 'TP', 'pnl': profit, 'hour': position['hour']})
                    position = None
        
        # New signal
        if position is None and current_hour in allowed_hours:
            h4_mask = df_h4.index <= current_time
            m5_mask = df_m5.index <= current_time
            
            if h4_mask.sum() < 50 or m5_mask.sum() < 20:
                continue
            
            try:
                result = analyze_signal(df_h4[h4_mask], df_m15.iloc[:i+1], df_m5[m5_mask], i, symbol_ref)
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
                liq_zone = m15_recent['low'].min()
                sl = liq_zone - atr * 0.3
                sl_dist = current_price - sl
                tp = current_price + sl_dist * rr_ratio
            else:
                liq_zone = m15_recent['high'].max()
                sl = liq_zone + atr * 0.3
                sl_dist = sl - current_price
                tp = current_price - sl_dist * rr_ratio
            
            if sl_dist <= 0 or sl_dist > current_price * 0.02:
                continue
            
            position = {
                'type': signal.lower(),
                'entry': current_price,
                'sl': sl,
                'tp': tp,
                'risk': risk,
                'hour': current_hour
            }
    
    if not trades:
        return {'trades': 0, 'wins': 0, 'wr': 0, 'pnl': 0, 'trade_list': []}
    
    wins = len([t for t in trades if t['result'] == 'TP'])
    return {
        'trades': len(trades),
        'wins': wins,
        'wr': wins / len(trades) * 100,
        'pnl': capital - INITIAL_CAPITAL,
        'trade_list': trades
    }

def optimize_symbol(symbol, symbol_ref):
    print(f"\n{'='*70}")
    print(f"OPTIMISATION {symbol}")
    print(f"{'='*70}")
    
    df_h4 = get_mt5_data(symbol, mt5.TIMEFRAME_H4, 90)
    df_m15 = get_mt5_data(symbol, mt5.TIMEFRAME_M15, 90)
    df_m5 = get_mt5_data(symbol, mt5.TIMEFRAME_M5, 90)
    
    if df_h4 is None or df_m15 is None or df_m5 is None:
        print(f"Erreur chargement donnees {symbol}")
        return None
    
    print(f"Donnees: {len(df_m15)} bars M15 | {df_m15.index[0]} -> {df_m15.index[-1]}")
    
    # 1. Test RR ratios
    print(f"\n--- TEST RR RATIOS ---")
    best_rr = 2.0
    best_rr_pnl = -999999
    
    for rr in [1.5, 2.0, 2.5, 3.0, 3.5, 4.0]:
        r = run_backtest(df_h4, df_m15, df_m5, rr, list(range(24)), True, True, symbol_ref)
        status = "***" if r['pnl'] > best_rr_pnl else ""
        print(f"RR={rr}: {r['trades']} trades, WR={r['wr']:.1f}%, PnL=${r['pnl']:,.0f} {status}")
        if r['pnl'] > best_rr_pnl:
            best_rr = rr
            best_rr_pnl = r['pnl']
    
    print(f">>> Meilleur RR: {best_rr}")
    
    # 2. Test sessions
    print(f"\n--- TEST SESSIONS (RR={best_rr}) ---")
    sessions = [
        ("Toutes (0-23)", list(range(24))),
        ("Asian (0-8)", list(range(0, 9))),
        ("London (8-16)", list(range(8, 17))),
        ("NY (14-22)", list(range(14, 23))),
        ("London+NY (8-22)", list(range(8, 23))),
        ("US Open (14-18)", list(range(14, 19))),
        ("US Close (18-22)", list(range(18, 23))),
    ]
    
    best_session = "Toutes"
    best_session_hours = list(range(24))
    best_session_pnl = -999999
    
    for name, hours in sessions:
        r = run_backtest(df_h4, df_m15, df_m5, best_rr, hours, True, True, symbol_ref)
        status = "***" if r['pnl'] > best_session_pnl else ""
        print(f"{name}: {r['trades']} trades, WR={r['wr']:.1f}%, PnL=${r['pnl']:,.0f} {status}")
        if r['pnl'] > best_session_pnl:
            best_session = name
            best_session_hours = hours
            best_session_pnl = r['pnl']
    
    print(f">>> Meilleure session: {best_session}")
    
    # 3. Test direction
    print(f"\n--- TEST DIRECTION (RR={best_rr}, {best_session}) ---")
    buy_only = run_backtest(df_h4, df_m15, df_m5, best_rr, best_session_hours, True, False, symbol_ref)
    sell_only = run_backtest(df_h4, df_m15, df_m5, best_rr, best_session_hours, False, True, symbol_ref)
    both = run_backtest(df_h4, df_m15, df_m5, best_rr, best_session_hours, True, True, symbol_ref)
    
    print(f"BUY ONLY:  {buy_only['trades']} trades, WR={buy_only['wr']:.1f}%, PnL=${buy_only['pnl']:,.0f}")
    print(f"SELL ONLY: {sell_only['trades']} trades, WR={sell_only['wr']:.1f}%, PnL=${sell_only['pnl']:,.0f}")
    print(f"BUY+SELL:  {both['trades']} trades, WR={both['wr']:.1f}%, PnL=${both['pnl']:,.0f}")
    
    directions = [
        ("BUY ONLY", buy_only, True, False),
        ("SELL ONLY", sell_only, False, True),
        ("BUY+SELL", both, True, True)
    ]
    best_dir = max(directions, key=lambda x: x[1]['pnl'])
    print(f">>> Meilleure direction: {best_dir[0]}")
    
    # 4. Analyse par heure
    print(f"\n--- ANALYSE PAR HEURE ---")
    best_result = best_dir[1]
    hour_stats = {}
    
    for h in range(24):
        h_trades = [t for t in best_result['trade_list'] if t['hour'] == h]
        if h_trades:
            h_pnl = sum(t['pnl'] for t in h_trades)
            h_wins = len([t for t in h_trades if t['result'] == 'TP'])
            hour_stats[h] = {'trades': len(h_trades), 'pnl': h_pnl, 'wr': h_wins/len(h_trades)*100 if h_trades else 0}
    
    profitable_hours = []
    print("Heures rentables:")
    for h in sorted(hour_stats.keys()):
        s = hour_stats[h]
        status = "+" if s['pnl'] > 0 else "-"
        print(f"  {h:02d}h: {s['trades']:2} trades, WR={s['wr']:4.0f}%, PnL=${s['pnl']:+8,.0f} {status}")
        if s['pnl'] > 0:
            profitable_hours.append(h)
    
    # 5. Test avec heures rentables uniquement
    if profitable_hours and len(profitable_hours) >= 3:
        print(f"\n--- TEST HEURES RENTABLES: {profitable_hours} ---")
        r_profit = run_backtest(df_h4, df_m15, df_m5, best_rr, profitable_hours, best_dir[2], best_dir[3], symbol_ref)
        print(f"Heures rentables: {r_profit['trades']} trades, WR={r_profit['wr']:.1f}%, PnL=${r_profit['pnl']:,.0f}")
        
        if r_profit['pnl'] > best_dir[1]['pnl']:
            print(">>> AMELIORATION avec heures filtrees!")
            best_session_hours = profitable_hours
            best_dir = (best_dir[0], r_profit, best_dir[2], best_dir[3])
    
    # 6. Fine-tuning RR
    print(f"\n--- FINE-TUNING RR ---")
    fine_rrs = [best_rr - 0.5, best_rr - 0.25, best_rr, best_rr + 0.25, best_rr + 0.5]
    fine_rrs = [r for r in fine_rrs if r >= 1.0]
    
    for rr in fine_rrs:
        r = run_backtest(df_h4, df_m15, df_m5, rr, best_session_hours, best_dir[2], best_dir[3], symbol_ref)
        status = "***" if r['pnl'] > best_dir[1]['pnl'] else ""
        print(f"RR={rr}: {r['trades']} trades, WR={r['wr']:.1f}%, PnL=${r['pnl']:,.0f} {status}")
        if r['pnl'] > best_dir[1]['pnl']:
            best_rr = rr
            best_dir = (best_dir[0], r, best_dir[2], best_dir[3])
    
    # RESULTAT FINAL
    print(f"\n{'='*70}")
    print(f"CONFIG OPTIMALE {symbol}")
    print(f"{'='*70}")
    
    final = best_dir[1]
    print(f"RR: {best_rr}")
    print(f"Heures: {best_session_hours}")
    print(f"Direction: {best_dir[0]} (BUY={best_dir[2]}, SELL={best_dir[3]})")
    print(f"Resultats 3 mois:")
    print(f"  Trades: {final['trades']}")
    print(f"  Win Rate: {final['wr']:.1f}%")
    print(f"  PnL: ${final['pnl']:,.0f}")
    print(f"  Return: {final['pnl']/INITIAL_CAPITAL*100:.1f}%")
    
    return {
        'symbol': symbol,
        'rr': best_rr,
        'hours': best_session_hours,
        'buy': best_dir[2],
        'sell': best_dir[3],
        'trades': final['trades'],
        'wr': final['wr'],
        'pnl': final['pnl']
    }

def main():
    print("="*70)
    print("OPTIMISATION COMPLETE US100 & US500")
    print("="*70)
    
    if not mt5.initialize():
        print("MT5 init failed")
        return
    
    results = []
    
    # Optimize US100
    r1 = optimize_symbol('US100.cash', 'US100')
    if r1:
        results.append(r1)
    
    # Optimize US500
    r2 = optimize_symbol('US500.cash', 'US500')
    if r2:
        results.append(r2)
    
    mt5.shutdown()
    
    # Generate code
    print("\n" + "="*70)
    print("CODE CONFIG A COPIER:")
    print("="*70)
    
    for r in results:
        sym_key = 'US100' if 'US100' in r['symbol'] else 'US500'
        hours_str = str(r['hours']) if r['hours'] != list(range(24)) else "list(range(24))"
        
        print(f"""
    '{sym_key}': {{
        'enabled': True,
        'pip_value': 0.1,
        'pip_size': 0.1,
        'spread': {'1.5' if sym_key == 'US100' else '0.5'},
        'name': '{'Nasdaq 100' if sym_key == 'US100' else 'S&P 500'}',
        'sl_type': 'LIQUIDITY',
        'sl_buffer': 0.3,
        'rr_ratio': {r['rr']},
        'entry_type': 'LIMIT_PULLBACK',
        'buy': {{
            'enabled': {r['buy']},
            'hours': {hours_str},
            'zones': ['DEEP_DISCOUNT', 'DISCOUNT', 'EQUILIBRIUM', 'PREMIUM', 'DEEP_PREMIUM'],
            'bad_zones': [],
            'min_score': 6
        }},
        'sell': {{
            'enabled': {r['sell']},
            'hours': {hours_str},
            'zones': ['DEEP_DISCOUNT', 'DISCOUNT', 'EQUILIBRIUM', 'PREMIUM', 'DEEP_PREMIUM'],
            'bad_zones': [],
            'min_score': 6
        }}
    }},
""")

if __name__ == "__main__":
    main()

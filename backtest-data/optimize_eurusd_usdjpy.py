#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
OPTIMISATION COMPLETE EURUSD & USDJPY
Test de tous les parametres: RR, SL type, Entry type, puis heures
"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import MetaTrader5 as mt5
import pandas as pd
import numpy as np
from datetime import datetime
from FTMO_SMC_ICT_BEST import calculate_indicators, analyze_signal

INITIAL_CAPITAL = 10000
RISK_PER_TRADE = 0.01
BACKTEST_DAYS = 90

def get_mt5_data(symbol, timeframe, days=90):
    tf_map = {'M5': mt5.TIMEFRAME_M5, 'M15': mt5.TIMEFRAME_M15, 'H4': mt5.TIMEFRAME_H4}
    rates = mt5.copy_rates_from(symbol, tf_map[timeframe], datetime.now(), days * 24 * 4)
    if rates is None:
        return None
    df = pd.DataFrame(rates)
    df['time'] = pd.to_datetime(df['time'], unit='s')
    df.set_index('time', inplace=True)
    return calculate_indicators(df)

def calculate_sl_by_type(sl_type, signal, df_recent, current_price, atr, sl_buffer=0.3):
    """Calcule SL selon differents types"""
    
    if sl_type == 'LIQUIDITY':
        # SL sur zone de liquidite (min/max recent)
        if signal == 'BUY':
            liq_zone = df_recent['low'].min()
            sl = liq_zone - atr * sl_buffer
        else:
            liq_zone = df_recent['high'].max()
            sl = liq_zone + atr * sl_buffer
    
    elif sl_type == 'ATR_1.5':
        # SL a 1.5x ATR
        if signal == 'BUY':
            sl = current_price - atr * 1.5
        else:
            sl = current_price + atr * 1.5
    
    elif sl_type == 'ATR_2.0':
        # SL a 2.0x ATR
        if signal == 'BUY':
            sl = current_price - atr * 2.0
        else:
            sl = current_price + atr * 2.0
    
    elif sl_type == 'ATR_2.5':
        # SL a 2.5x ATR
        if signal == 'BUY':
            sl = current_price - atr * 2.5
        else:
            sl = current_price + atr * 2.5
    
    elif sl_type == 'SWING':
        # SL sur dernier swing low/high
        if signal == 'BUY':
            # Trouver le dernier swing low (point bas local)
            lows = df_recent['low'].values
            swing_low = lows.min()
            for i in range(len(lows)-3, 0, -1):
                if lows[i] < lows[i-1] and lows[i] < lows[i+1]:
                    swing_low = lows[i]
                    break
            sl = swing_low - atr * 0.2
        else:
            highs = df_recent['high'].values
            swing_high = highs.max()
            for i in range(len(highs)-3, 0, -1):
                if highs[i] > highs[i-1] and highs[i] > highs[i+1]:
                    swing_high = highs[i]
                    break
            sl = swing_high + atr * 0.2
    
    elif sl_type == 'ORDER_BLOCK':
        # SL sur Order Block
        if signal == 'BUY':
            ob = df_recent[df_recent['ob_bullish'] == True]
            if len(ob) > 0:
                sl = ob['low'].min() - atr * 0.2
            else:
                sl = df_recent['low'].min() - atr * 0.3
        else:
            ob = df_recent[df_recent['ob_bearish'] == True]
            if len(ob) > 0:
                sl = ob['high'].max() + atr * 0.2
            else:
                sl = df_recent['high'].max() + atr * 0.3
    
    else:  # Default LIQUIDITY
        if signal == 'BUY':
            sl = df_recent['low'].min() - atr * sl_buffer
        else:
            sl = df_recent['high'].max() + atr * sl_buffer
    
    return sl

def calculate_entry_by_type(entry_type, signal, current_price, atr, df_recent):
    """Calcule prix d'entree selon type"""
    
    if entry_type == 'MARKET':
        return current_price
    
    elif entry_type == 'LIMIT_PULLBACK_0.3':
        # Entree sur pullback 0.3x ATR
        if signal == 'BUY':
            return current_price - atr * 0.3
        else:
            return current_price + atr * 0.3
    
    elif entry_type == 'LIMIT_PULLBACK_0.5':
        if signal == 'BUY':
            return current_price - atr * 0.5
        else:
            return current_price + atr * 0.5
    
    elif entry_type == 'LIMIT_OB':
        # Entree sur Order Block
        if signal == 'BUY':
            ob = df_recent[df_recent['ob_bullish'] == True]
            if len(ob) > 0:
                return ob['high'].iloc[-1]
            return current_price - atr * 0.3
        else:
            ob = df_recent[df_recent['ob_bearish'] == True]
            if len(ob) > 0:
                return ob['low'].iloc[-1]
            return current_price + atr * 0.3
    
    return current_price

def run_backtest(df_h4, df_m15, df_m5, symbol, rr_ratio, sl_type, entry_type, 
                 allowed_hours=None, buy_enabled=True, sell_enabled=True):
    """Execute backtest avec parametres specifiques"""
    
    if allowed_hours is None:
        allowed_hours = list(range(24))
    
    pip_value = 0.001 if 'JPY' in symbol else 0.00001
    pip_value_per_lot = 0.64 if 'JPY' in symbol else 1.0
    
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
                    trades.append({'result': 'SL', 'pnl': -position['risk'], 'hour': position['hour']})
                    position = None
                elif high >= position['tp']:
                    profit = position['risk'] * rr_ratio
                    capital += profit
                    trades.append({'result': 'TP', 'pnl': profit, 'hour': position['hour']})
                    position = None
            else:
                if high >= position['sl']:
                    capital -= position['risk']
                    trades.append({'result': 'SL', 'pnl': -position['risk'], 'hour': position['hour']})
                    position = None
                elif low <= position['tp']:
                    profit = position['risk'] * rr_ratio
                    capital += profit
                    trades.append({'result': 'TP', 'pnl': profit, 'hour': position['hour']})
                    position = None
        
        if position is not None:
            continue
        
        if current_hour not in allowed_hours:
            continue
        
        # Detection signal
        h4_mask = df_h4.index <= current_time
        m5_mask = df_m5.index <= current_time
        
        if h4_mask.sum() < 50 or m5_mask.sum() < 20:
            continue
        
        try:
            result = analyze_signal(df_h4[h4_mask], df_m15.iloc[:i+1], df_m5[m5_mask], i, symbol)
        except:
            continue
        
        signal = result.get('signal', 'HOLD')
        
        if signal == 'HOLD':
            continue
        if signal == 'BUY' and not buy_enabled:
            continue
        if signal == 'SELL' and not sell_enabled:
            continue
        
        # Calcul SL/TP
        m15_recent = df_m15.iloc[max(0, i-20):i+1]
        risk = capital * RISK_PER_TRADE
        
        sl = calculate_sl_by_type(sl_type, signal, m15_recent, current_price, atr)
        entry = calculate_entry_by_type(entry_type, signal, current_price, atr, m15_recent)
        
        if signal == 'BUY':
            sl_dist = entry - sl
            tp = entry + sl_dist * rr_ratio
        else:
            sl_dist = sl - entry
            tp = entry - sl_dist * rr_ratio
        
        if sl_dist <= 0 or sl_dist > current_price * 0.02:
            continue
        
        position = {
            'type': signal.lower(),
            'entry': entry,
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

def optimize_symbol(symbol):
    """Optimisation complete d'un symbole"""
    
    print(f"\n{'='*70}")
    print(f"OPTIMISATION COMPLETE {symbol}")
    print(f"{'='*70}")
    
    df_h4 = get_mt5_data(symbol, 'H4', BACKTEST_DAYS)
    df_m15 = get_mt5_data(symbol, 'M15', BACKTEST_DAYS)
    df_m5 = get_mt5_data(symbol, 'M5', BACKTEST_DAYS)
    
    if df_h4 is None or df_m15 is None or df_m5 is None:
        print("Erreur chargement donnees")
        return None
    
    print(f"Donnees: {len(df_m15)} bars M15")
    
    # ========================================
    # ETAPE 1: TEST DES TYPES DE SL
    # ========================================
    print(f"\n--- ETAPE 1: TEST TYPES DE SL ---")
    sl_types = ['LIQUIDITY', 'ATR_1.5', 'ATR_2.0', 'ATR_2.5', 'SWING', 'ORDER_BLOCK']
    best_sl = 'LIQUIDITY'
    best_sl_pnl = -999999
    
    for sl_type in sl_types:
        r = run_backtest(df_h4, df_m15, df_m5, symbol, 2.5, sl_type, 'MARKET')
        status = "***" if r['pnl'] > best_sl_pnl else ""
        print(f"SL={sl_type:<12}: {r['trades']:>3} trades, WR={r['wr']:>5.1f}%, PnL=${r['pnl']:>8,.0f} {status}")
        if r['pnl'] > best_sl_pnl:
            best_sl = sl_type
            best_sl_pnl = r['pnl']
    
    print(f">>> Meilleur SL: {best_sl}")
    
    # ========================================
    # ETAPE 2: TEST DES TYPES D'ENTREE
    # ========================================
    print(f"\n--- ETAPE 2: TEST TYPES D'ENTREE (SL={best_sl}) ---")
    entry_types = ['MARKET', 'LIMIT_PULLBACK_0.3', 'LIMIT_PULLBACK_0.5', 'LIMIT_OB']
    best_entry = 'MARKET'
    best_entry_pnl = -999999
    
    for entry_type in entry_types:
        r = run_backtest(df_h4, df_m15, df_m5, symbol, 2.5, best_sl, entry_type)
        status = "***" if r['pnl'] > best_entry_pnl else ""
        print(f"Entry={entry_type:<20}: {r['trades']:>3} trades, WR={r['wr']:>5.1f}%, PnL=${r['pnl']:>8,.0f} {status}")
        if r['pnl'] > best_entry_pnl:
            best_entry = entry_type
            best_entry_pnl = r['pnl']
    
    print(f">>> Meilleure entree: {best_entry}")
    
    # ========================================
    # ETAPE 3: TEST DES RR
    # ========================================
    print(f"\n--- ETAPE 3: TEST RR (SL={best_sl}, Entry={best_entry}) ---")
    rr_values = [1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5, 5.0]
    best_rr = 2.5
    best_rr_pnl = -999999
    
    for rr in rr_values:
        r = run_backtest(df_h4, df_m15, df_m5, symbol, rr, best_sl, best_entry)
        status = "***" if r['pnl'] > best_rr_pnl else ""
        print(f"RR={rr}: {r['trades']:>3} trades, WR={r['wr']:>5.1f}%, PnL=${r['pnl']:>8,.0f} {status}")
        if r['pnl'] > best_rr_pnl:
            best_rr = rr
            best_rr_pnl = r['pnl']
    
    print(f">>> Meilleur RR: {best_rr}")
    
    # ========================================
    # ETAPE 4: TEST DIRECTION
    # ========================================
    print(f"\n--- ETAPE 4: TEST DIRECTION ---")
    directions = [
        ("BUY+SELL", True, True),
        ("BUY ONLY", True, False),
        ("SELL ONLY", False, True)
    ]
    best_dir = ("BUY+SELL", True, True)
    best_dir_pnl = -999999
    
    for name, buy, sell in directions:
        r = run_backtest(df_h4, df_m15, df_m5, symbol, best_rr, best_sl, best_entry, None, buy, sell)
        status = "***" if r['pnl'] > best_dir_pnl else ""
        print(f"{name:<10}: {r['trades']:>3} trades, WR={r['wr']:>5.1f}%, PnL=${r['pnl']:>8,.0f} {status}")
        if r['pnl'] > best_dir_pnl:
            best_dir = (name, buy, sell)
            best_dir_pnl = r['pnl']
    
    print(f">>> Meilleure direction: {best_dir[0]}")
    
    # ========================================
    # ETAPE 5: ANALYSE PAR HEURE
    # ========================================
    print(f"\n--- ETAPE 5: ANALYSE PAR HEURE ---")
    r_all = run_backtest(df_h4, df_m15, df_m5, symbol, best_rr, best_sl, best_entry, 
                         None, best_dir[1], best_dir[2])
    
    hour_stats = {}
    for h in range(24):
        h_trades = [t for t in r_all['trade_list'] if t['hour'] == h]
        if h_trades:
            h_pnl = sum(t['pnl'] for t in h_trades)
            h_wins = len([t for t in h_trades if t['result'] == 'TP'])
            hour_stats[h] = {'trades': len(h_trades), 'pnl': h_pnl, 'wr': h_wins/len(h_trades)*100}
    
    profitable_hours = []
    print("Analyse par heure:")
    for h in sorted(hour_stats.keys()):
        s = hour_stats[h]
        status = "+" if s['pnl'] > 0 else "-"
        print(f"  {h:02d}h: {s['trades']:>2} trades, WR={s['wr']:>4.0f}%, PnL=${s['pnl']:>+8,.0f} {status}")
        if s['pnl'] > 0:
            profitable_hours.append(h)
    
    # ========================================
    # ETAPE 6: TEST AVEC HEURES PROFITABLES
    # ========================================
    print(f"\n--- ETAPE 6: TEST HEURES PROFITABLES ---")
    if profitable_hours and len(profitable_hours) >= 3:
        r_filtered = run_backtest(df_h4, df_m15, df_m5, symbol, best_rr, best_sl, best_entry,
                                  profitable_hours, best_dir[1], best_dir[2])
        print(f"Toutes heures:     {r_all['trades']:>3} trades, WR={r_all['wr']:>5.1f}%, PnL=${r_all['pnl']:>8,.0f}")
        print(f"Heures profitables:{r_filtered['trades']:>3} trades, WR={r_filtered['wr']:>5.1f}%, PnL=${r_filtered['pnl']:>8,.0f}")
        
        if r_filtered['pnl'] > r_all['pnl']:
            print(f">>> AMELIORATION avec filtrage horaire!")
            final_hours = profitable_hours
            final_result = r_filtered
        else:
            print(f">>> Garder toutes les heures")
            final_hours = list(range(24))
            final_result = r_all
    else:
        final_hours = list(range(24))
        final_result = r_all
    
    # ========================================
    # RESULTAT FINAL
    # ========================================
    print(f"\n{'='*70}")
    print(f"CONFIG OPTIMALE {symbol}")
    print(f"{'='*70}")
    print(f"SL Type: {best_sl}")
    print(f"Entry Type: {best_entry}")
    print(f"RR: {best_rr}")
    print(f"Direction: {best_dir[0]}")
    print(f"Heures: {final_hours}")
    print(f"\nResultats 3 mois:")
    print(f"  Trades: {final_result['trades']}")
    print(f"  Win Rate: {final_result['wr']:.1f}%")
    print(f"  PnL: ${final_result['pnl']:,.0f}")
    print(f"  Return: {final_result['pnl']/INITIAL_CAPITAL*100:.1f}%")
    
    return {
        'symbol': symbol,
        'sl_type': best_sl,
        'entry_type': best_entry,
        'rr': best_rr,
        'buy': best_dir[1],
        'sell': best_dir[2],
        'hours': final_hours,
        'trades': final_result['trades'],
        'wr': final_result['wr'],
        'pnl': final_result['pnl']
    }

def main():
    print("="*70)
    print("OPTIMISATION COMPLETE EURUSD & USDJPY")
    print("="*70)
    
    if not mt5.initialize():
        print("MT5 init failed")
        return
    
    results = []
    
    # Optimiser EURUSD
    r1 = optimize_symbol('EURUSD')
    if r1:
        results.append(r1)
    
    # Optimiser USDJPY
    r2 = optimize_symbol('USDJPY')
    if r2:
        results.append(r2)
    
    mt5.shutdown()
    
    # Generer code config
    print("\n" + "="*70)
    print("CODE CONFIG A COPIER DANS FTMO_SMC_ICT_BEST.py:")
    print("="*70)
    
    for r in results:
        hours_str = str(r['hours']) if r['hours'] != list(range(24)) else "list(range(24))"
        print(f"""
    '{r['symbol']}': {{
        'enabled': True,
        'pip_value': {'0.001' if 'JPY' in r['symbol'] else '0.00001'},
        'pip_size': {'0.001' if 'JPY' in r['symbol'] else '0.0001'},
        'spread': {'0.02' if 'JPY' in r['symbol'] else '0.00012'},
        'name': '{r['symbol']}',
        'sl_type': '{r['sl_type']}',
        'sl_buffer': 0.3,
        'rr_ratio': {r['rr']},
        'entry_type': '{r['entry_type']}',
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

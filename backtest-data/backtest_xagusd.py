#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Backtest XAGUSD (Silver) - Optimisation des parametres
"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import MetaTrader5 as mt5
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import Dict, List, Tuple

# Import strategy functions
from FTMO_SMC_ICT_BEST import calculate_indicators, analyze_signal, BLOCKED_DAYS

# Configuration
SYMBOL = "XAGUSD"
INITIAL_CAPITAL = 100000
RISK_PER_TRADE = 0.01

# Test different RR ratios
RR_RATIOS = [1.5, 2.0, 2.5, 3.0, 3.5, 4.0]

# Test different hour ranges
HOUR_RANGES = [
    ("All", list(range(24))),
    ("London", list(range(8, 17))),
    ("NY", list(range(14, 23))),
    ("London+NY", list(range(8, 23))),
    ("Asian", list(range(0, 8))),
]

def get_mt5_data(symbol: str, timeframe, days: int = 60) -> pd.DataFrame:
    """Fetch data from MT5"""
    if not mt5.initialize():
        print(f"MT5 init failed: {mt5.last_error()}")
        return None
    
    # Get rates
    rates = mt5.copy_rates_from(symbol, timeframe, datetime.now(), days * 24 * 4)  # M15 = 4 bars/hour
    
    if rates is None or len(rates) == 0:
        print(f"No data for {symbol}")
        return None
    
    df = pd.DataFrame(rates)
    df['time'] = pd.to_datetime(df['time'], unit='s')
    df.set_index('time', inplace=True)
    
    return df

def run_backtest(df_h4: pd.DataFrame, df_m15: pd.DataFrame, df_m5: pd.DataFrame,
                 rr_ratio: float, allowed_hours: List[int], 
                 buy_enabled: bool = True, sell_enabled: bool = True,
                 sl_type: str = 'LIQUIDITY') -> Dict:
    """Run backtest with specific parameters"""
    
    capital = INITIAL_CAPITAL
    trades = []
    position = None
    
    # Need at least 100 bars for indicators
    start_idx = 100
    
    for i in range(start_idx, len(df_m15)):
        current_time = df_m15.index[i]
        current_hour = current_time.hour
        current_day = current_time.weekday()
        
        # Skip blocked days
        if current_day in BLOCKED_DAYS:
            continue
        
        current_price = df_m15.iloc[i]['close']
        atr = df_m15.iloc[i].get('atr', current_price * 0.01)
        
        # Close position if exists
        if position is not None:
            if position['type'] == 'buy':
                if df_m15.iloc[i]['low'] <= position['sl']:
                    # SL hit
                    pnl = -position['risk_amount']
                    capital += pnl
                    position['exit_price'] = position['sl']
                    position['exit_time'] = current_time
                    position['pnl'] = pnl
                    position['result'] = 'SL'
                    trades.append(position)
                    position = None
                elif df_m15.iloc[i]['high'] >= position['tp']:
                    # TP hit
                    pnl = position['risk_amount'] * rr_ratio
                    capital += pnl
                    position['exit_price'] = position['tp']
                    position['exit_time'] = current_time
                    position['pnl'] = pnl
                    position['result'] = 'TP'
                    trades.append(position)
                    position = None
            else:  # sell
                if df_m15.iloc[i]['high'] >= position['sl']:
                    # SL hit
                    pnl = -position['risk_amount']
                    capital += pnl
                    position['exit_price'] = position['sl']
                    position['exit_time'] = current_time
                    position['pnl'] = pnl
                    position['result'] = 'SL'
                    trades.append(position)
                    position = None
                elif df_m15.iloc[i]['low'] <= position['tp']:
                    # TP hit
                    pnl = position['risk_amount'] * rr_ratio
                    capital += pnl
                    position['exit_price'] = position['tp']
                    position['exit_time'] = current_time
                    position['pnl'] = pnl
                    position['result'] = 'TP'
                    trades.append(position)
                    position = None
        
        # Check for new signal only if no position
        if position is None:
            # Hour filter
            if current_hour not in allowed_hours:
                continue
            
            # Get H4 and M5 data up to current time
            h4_mask = df_h4.index <= current_time
            m5_mask = df_m5.index <= current_time
            
            if h4_mask.sum() < 50 or m5_mask.sum() < 20:
                continue
            
            # Analyze signal (use XAUUSD config as base since XAGUSD not in config)
            try:
                result = analyze_signal(df_h4[h4_mask], df_m15.iloc[:i+1], df_m5[m5_mask], i, 'XAUUSD')
            except:
                continue
            
            signal = result.get('signal', 'HOLD')
            
            if signal == 'HOLD':
                continue
            
            # Check direction filter
            if signal == 'BUY' and not buy_enabled:
                continue
            if signal == 'SELL' and not sell_enabled:
                continue
            
            # Calculate SL/TP
            m15_recent = df_m15.iloc[max(0, i-20):i+1]
            risk_amount = capital * RISK_PER_TRADE
            
            if sl_type == 'LIQUIDITY':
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
            else:  # ATR
                if signal == 'BUY':
                    sl = current_price - atr * 1.5
                    tp = current_price + atr * 1.5 * rr_ratio
                else:
                    sl = current_price + atr * 1.5
                    tp = current_price - atr * 1.5 * rr_ratio
            
            # Validate SL distance
            sl_dist = abs(current_price - sl)
            if sl_dist <= 0 or sl_dist > current_price * 0.05:  # Max 5% SL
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
    
    # Calculate stats
    if len(trades) == 0:
        return {
            'total_trades': 0,
            'win_rate': 0,
            'total_pnl': 0,
            'final_capital': capital,
            'return_pct': 0,
            'avg_win': 0,
            'avg_loss': 0
        }
    
    wins = [t for t in trades if t['result'] == 'TP']
    losses = [t for t in trades if t['result'] == 'SL']
    
    return {
        'total_trades': len(trades),
        'wins': len(wins),
        'losses': len(losses),
        'win_rate': len(wins) / len(trades) * 100 if trades else 0,
        'total_pnl': sum(t['pnl'] for t in trades),
        'final_capital': capital,
        'return_pct': (capital - INITIAL_CAPITAL) / INITIAL_CAPITAL * 100,
        'avg_win': np.mean([t['pnl'] for t in wins]) if wins else 0,
        'avg_loss': np.mean([t['pnl'] for t in losses]) if losses else 0,
        'trades': trades
    }

def analyze_by_hour(trades: List[Dict]) -> Dict:
    """Analyze performance by hour"""
    hour_stats = {}
    for h in range(24):
        hour_trades = [t for t in trades if t['hour'] == h]
        if hour_trades:
            wins = len([t for t in hour_trades if t['result'] == 'TP'])
            hour_stats[h] = {
                'trades': len(hour_trades),
                'wins': wins,
                'win_rate': wins / len(hour_trades) * 100,
                'pnl': sum(t['pnl'] for t in hour_trades)
            }
    return hour_stats

def analyze_by_direction(trades: List[Dict]) -> Dict:
    """Analyze performance by direction"""
    buy_trades = [t for t in trades if t['type'] == 'buy']
    sell_trades = [t for t in trades if t['type'] == 'sell']
    
    return {
        'BUY': {
            'trades': len(buy_trades),
            'wins': len([t for t in buy_trades if t['result'] == 'TP']),
            'pnl': sum(t['pnl'] for t in buy_trades)
        },
        'SELL': {
            'trades': len(sell_trades),
            'wins': len([t for t in sell_trades if t['result'] == 'TP']),
            'pnl': sum(t['pnl'] for t in sell_trades)
        }
    }

def main():
    print("="*70)
    print("BACKTEST XAGUSD (Silver) - 2 mois")
    print("="*70)
    
    # Initialize MT5
    if not mt5.initialize():
        print(f"MT5 initialization failed: {mt5.last_error()}")
        return
    
    print(f"\nMT5 connected: {mt5.terminal_info().name}")
    
    # Get data for 2 months
    print("\nFetching MT5 data...")
    
    df_h4 = get_mt5_data(SYMBOL, mt5.TIMEFRAME_H4, 60)
    df_m15 = get_mt5_data(SYMBOL, mt5.TIMEFRAME_M15, 60)
    df_m5 = get_mt5_data(SYMBOL, mt5.TIMEFRAME_M5, 60)
    
    if df_h4 is None or df_m15 is None or df_m5 is None:
        print("Failed to get data")
        mt5.shutdown()
        return
    
    print(f"H4: {len(df_h4)} bars")
    print(f"M15: {len(df_m15)} bars")
    print(f"M5: {len(df_m5)} bars")
    print(f"Period: {df_m15.index[0]} to {df_m15.index[-1]}")
    
    # Calculate indicators
    print("\nCalculating indicators...")
    df_h4 = calculate_indicators(df_h4)
    df_m15 = calculate_indicators(df_m15)
    df_m5 = calculate_indicators(df_m5)
    
    # Test all RR ratios with all hours
    print("\n" + "="*70)
    print("PHASE 1: Test RR ratios (toutes heures)")
    print("="*70)
    
    best_rr = 2.5
    best_rr_result = None
    
    for rr in RR_RATIOS:
        result = run_backtest(df_h4, df_m15, df_m5, rr, list(range(24)))
        print(f"\nRR={rr}: {result['total_trades']} trades, WR={result['win_rate']:.1f}%, "
              f"PnL=${result['total_pnl']:,.0f}, Return={result['return_pct']:.1f}%")
        
        if best_rr_result is None or result['total_pnl'] > best_rr_result['total_pnl']:
            best_rr = rr
            best_rr_result = result
    
    print(f"\n>>> MEILLEUR RR: {best_rr} (PnL: ${best_rr_result['total_pnl']:,.0f})")
    
    # Test hour ranges with best RR
    print("\n" + "="*70)
    print(f"PHASE 2: Test sessions (RR={best_rr})")
    print("="*70)
    
    best_hours = list(range(24))
    best_hours_name = "All"
    best_hours_result = best_rr_result
    
    for name, hours in HOUR_RANGES:
        result = run_backtest(df_h4, df_m15, df_m5, best_rr, hours)
        print(f"\n{name} ({hours[0]}-{hours[-1]}h): {result['total_trades']} trades, "
              f"WR={result['win_rate']:.1f}%, PnL=${result['total_pnl']:,.0f}")
        
        if result['total_pnl'] > best_hours_result['total_pnl']:
            best_hours = hours
            best_hours_name = name
            best_hours_result = result
    
    print(f"\n>>> MEILLEURE SESSION: {best_hours_name} (PnL: ${best_hours_result['total_pnl']:,.0f})")
    
    # Test direction with best RR and hours
    print("\n" + "="*70)
    print(f"PHASE 3: Test direction (RR={best_rr}, Session={best_hours_name})")
    print("="*70)
    
    # BUY only
    buy_only = run_backtest(df_h4, df_m15, df_m5, best_rr, best_hours, buy_enabled=True, sell_enabled=False)
    print(f"\nBUY ONLY: {buy_only['total_trades']} trades, WR={buy_only['win_rate']:.1f}%, "
          f"PnL=${buy_only['total_pnl']:,.0f}")
    
    # SELL only
    sell_only = run_backtest(df_h4, df_m15, df_m5, best_rr, best_hours, buy_enabled=False, sell_enabled=True)
    print(f"SELL ONLY: {sell_only['total_trades']} trades, WR={sell_only['win_rate']:.1f}%, "
          f"PnL=${sell_only['total_pnl']:,.0f}")
    
    # Both
    both = run_backtest(df_h4, df_m15, df_m5, best_rr, best_hours, buy_enabled=True, sell_enabled=True)
    print(f"BUY+SELL: {both['total_trades']} trades, WR={both['win_rate']:.1f}%, "
          f"PnL=${both['total_pnl']:,.0f}")
    
    # Determine best direction
    best_buy = buy_only['total_pnl'] > 0
    best_sell = sell_only['total_pnl'] > 0
    
    # Analyze by hour for best config
    print("\n" + "="*70)
    print("PHASE 4: Analyse par heure")
    print("="*70)
    
    if both['total_trades'] > 0:
        hour_stats = analyze_by_hour(both.get('trades', []))
        print("\nPerformance par heure:")
        for h in sorted(hour_stats.keys()):
            stats = hour_stats[h]
            print(f"  {h:02d}h: {stats['trades']} trades, WR={stats['win_rate']:.0f}%, PnL=${stats['pnl']:,.0f}")
    
    # Final recommendation
    print("\n" + "="*70)
    print("CONFIGURATION OPTIMALE XAGUSD")
    print("="*70)
    
    final_buy = buy_only['total_pnl'] > 0
    final_sell = sell_only['total_pnl'] > 0
    
    # Choose best overall config
    configs = [
        ("BUY+SELL", both, True, True),
        ("BUY ONLY", buy_only, True, False),
        ("SELL ONLY", sell_only, False, True)
    ]
    
    best_config = max(configs, key=lambda x: x[1]['total_pnl'])
    
    print(f"\nRR optimal: {best_rr}")
    print(f"Session optimale: {best_hours_name} ({best_hours[0]}-{best_hours[-1]}h)")
    print(f"Direction: {best_config[0]}")
    print(f"BUY enabled: {best_config[2]}")
    print(f"SELL enabled: {best_config[3]}")
    print(f"\nResultats backtest 2 mois:")
    print(f"  Trades: {best_config[1]['total_trades']}")
    print(f"  Win Rate: {best_config[1]['win_rate']:.1f}%")
    print(f"  PnL: ${best_config[1]['total_pnl']:,.0f}")
    print(f"  Return: {best_config[1]['return_pct']:.1f}%")
    
    # Generate config code
    print("\n" + "="*70)
    print("CODE CONFIG A AJOUTER:")
    print("="*70)
    
    hours_str = f"list(range({best_hours[0]}, {best_hours[-1]+1}))" if best_hours != list(range(24)) else "list(range(24))"
    
    print(f"""
    'XAGUSD': {{
        'enabled': True,
        'pip_value': 50.0,  # 1 lot = 5000 oz, $0.01 = $50
        'pip_size': 0.01,
        'spread': 0.03,
        'name': 'Silver',
        'sl_type': 'LIQUIDITY',
        'sl_buffer': 0.3,
        'rr_ratio': {best_rr},
        'entry_type': 'LIMIT_PULLBACK',
        'buy': {{
            'enabled': {best_config[2]},
            'hours': {hours_str},
            'zones': ['DEEP_DISCOUNT', 'DISCOUNT', 'EQUILIBRIUM', 'PREMIUM', 'DEEP_PREMIUM'],
            'bad_zones': [],
            'min_score': 6
        }},
        'sell': {{
            'enabled': {best_config[3]},
            'hours': {hours_str},
            'zones': ['DEEP_DISCOUNT', 'DISCOUNT', 'EQUILIBRIUM', 'PREMIUM', 'DEEP_PREMIUM'],
            'bad_zones': [],
            'min_score': 6
        }}
    }},
""")
    
    mt5.shutdown()
    print("\nBacktest termine!")

if __name__ == "__main__":
    main()

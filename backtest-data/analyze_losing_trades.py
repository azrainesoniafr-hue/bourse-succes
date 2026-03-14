#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Analyse des trades perdants pour identifier des patterns à filtrer
"""
import sys
sys.path.insert(0, '..')
sys.stdout.reconfigure(encoding='utf-8')

import MetaTrader5 as mt5
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from collections import defaultdict
import json

from FTMO_SMC_ICT_BEST import (
    SYMBOL_CONFIGS, calculate_indicators, analyze_signal,
    calculate_sl_tp, INITIAL_CAPITAL, RISK_PER_TRADE
)

FTMO_SYMBOLS = {
    'XAUUSD': 'XAUUSD', 'EURJPY': 'EURJPY', 'GBPJPY': 'GBPJPY',
    'US500': 'US500.cash', 'EURUSD': 'EURUSD', 'GBPUSD': 'GBPUSD'
}

def get_mt5_data(symbol, timeframe, bars):
    ftmo = FTMO_SYMBOLS.get(symbol, symbol)
    rates = mt5.copy_rates_from_pos(ftmo, timeframe, 0, bars)
    if rates is None:
        return pd.DataFrame()
    df = pd.DataFrame(rates)
    df['time'] = pd.to_datetime(df['time'], unit='s')
    df.set_index('time', inplace=True)
    return df[['open', 'high', 'low', 'close', 'tick_volume']].rename(columns={'tick_volume': 'volume'})

def analyze_trade_context(df_h4, df_m15, df_m5, idx, symbol):
    """Analyse le contexte d'un trade pour identifier des patterns"""
    current = df_m15.iloc[idx]
    current_time = df_m15.index[idx]
    
    context = {
        'hour': current_time.hour,
        'day': current_time.weekday(),
        'day_name': current_time.strftime('%A'),
    }
    
    # Volatilité récente
    m15_recent = df_m15.iloc[max(0, idx-20):idx+1]
    atr = current.get('atr', 0)
    avg_atr = m15_recent['atr'].mean() if 'atr' in m15_recent else 0
    context['volatility'] = 'HIGH' if atr > avg_atr * 1.3 else ('LOW' if atr < avg_atr * 0.7 else 'NORMAL')
    
    # Tendance M15 récente
    if len(m15_recent) > 10:
        close_change = (m15_recent['close'].iloc[-1] - m15_recent['close'].iloc[-10]) / m15_recent['close'].iloc[-10] * 100
        context['m15_trend'] = 'UP' if close_change > 0.1 else ('DOWN' if close_change < -0.1 else 'FLAT')
        context['m15_change_pct'] = round(close_change, 3)
    
    # Position dans le range journalier
    day_data = df_m15[df_m15.index.date == current_time.date()]
    if len(day_data) > 5:
        day_high = day_data['high'].max()
        day_low = day_data['low'].min()
        day_range = day_high - day_low
        if day_range > 0:
            pos_in_day = (current['close'] - day_low) / day_range * 100
            context['day_position'] = round(pos_in_day, 1)
    
    # RSI
    context['rsi'] = round(current.get('rsi', 50), 1)
    
    # Distance aux MAs
    if 'ma_fast' in current and current['ma_fast'] > 0:
        ma_dist = (current['close'] - current['ma_fast']) / current['ma_fast'] * 100
        context['ma_distance_pct'] = round(ma_dist, 2)
    
    # Nombre de bougies depuis le dernier swing
    context['bars_since_swing_low'] = 0
    context['bars_since_swing_high'] = 0
    for i in range(1, min(20, len(m15_recent)-1)):
        try:
            if m15_recent.iloc[-i-1]['low'] == m15_recent['swing_low'].iloc[-i-1]:
                context['bars_since_swing_low'] = i
                break
        except:
            break
    for i in range(1, min(20, len(m15_recent)-1)):
        try:
            if m15_recent.iloc[-i-1]['high'] == m15_recent['swing_high'].iloc[-i-1]:
                context['bars_since_swing_high'] = i
                break
        except:
            break
    
    return context

def run_analysis():
    print("="*70)
    print("ANALYSE DES TRADES PERDANTS")
    print("="*70)
    
    if not mt5.initialize():
        return
    print(f"MT5: {mt5.version()}")
    
    symbols = ['XAUUSD', 'EURJPY', 'GBPJPY', 'US500', 'EURUSD', 'GBPUSD']
    
    all_trades = []
    losing_patterns = defaultdict(lambda: {'count': 0, 'total_loss': 0})
    winning_patterns = defaultdict(lambda: {'count': 0, 'total_profit': 0})
    
    for symbol in symbols:
        config = SYMBOL_CONFIGS.get(symbol)
        if not config or not config.get('enabled'):
            continue
        
        print(f"\n[{symbol}]", end=" ", flush=True)
        
        df_h4 = calculate_indicators(get_mt5_data(symbol, mt5.TIMEFRAME_H4, 2000))
        df_m15 = calculate_indicators(get_mt5_data(symbol, mt5.TIMEFRAME_M15, 10000))
        df_m5 = calculate_indicators(get_mt5_data(symbol, mt5.TIMEFRAME_M5, 30000))
        
        if df_m15.empty:
            continue
        
        trades = []
        position = None
        
        for idx in range(100, len(df_m15) - 1):
            current_time = df_m15.index[idx]
            
            if position:
                hit_sl = hit_tp = False
                curr = df_m15.iloc[idx]
                
                if position['signal'] == 'BUY':
                    if curr['low'] <= position['sl']:
                        hit_sl, exit_price = True, position['sl']
                    elif curr['high'] >= position['tp']:
                        hit_tp, exit_price = True, position['tp']
                else:
                    if curr['high'] >= position['sl']:
                        hit_sl, exit_price = True, position['sl']
                    elif curr['low'] <= position['tp']:
                        hit_tp, exit_price = True, position['tp']
                
                if hit_sl or hit_tp:
                    if position['signal'] == 'BUY':
                        pnl_pips = (exit_price - position['entry_price']) / config['pip_size']
                    else:
                        pnl_pips = (position['entry_price'] - exit_price) / config['pip_size']
                    
                    pnl = pnl_pips * config['pip_value'] * position['size']
                    position['profit'] = round(pnl, 2)
                    position['result'] = 'WIN' if pnl > 0 else 'LOSS'
                    position['pnl_pips'] = round(pnl_pips, 1)
                    
                    trades.append(position)
                    all_trades.append(position)
                    
                    # Analyser les patterns
                    ctx = position['context']
                    pattern_keys = [
                        f"hour_{ctx['hour']}",
                        f"day_{ctx['day_name']}",
                        f"volatility_{ctx['volatility']}",
                        f"m15_trend_{ctx.get('m15_trend', 'UNKNOWN')}",
                        f"rsi_zone_{int(ctx['rsi']//20)*20}-{int(ctx['rsi']//20)*20+20}",
                    ]
                    
                    for key in pattern_keys:
                        if pnl > 0:
                            winning_patterns[key]['count'] += 1
                            winning_patterns[key]['total_profit'] += pnl
                        else:
                            losing_patterns[key]['count'] += 1
                            losing_patterns[key]['total_loss'] += abs(pnl)
                    
                    position = None
            
            if not position:
                analysis = analyze_signal(df_h4, df_m15, df_m5, idx, symbol)
                
                if analysis['signal'] != 'HOLD':
                    entry_price = df_m15.iloc[idx + 1]['open']
                    sl, tp = calculate_sl_tp(analysis['signal'], entry_price, df_m15, idx, symbol)
                    
                    sl_dist = abs(entry_price - sl)
                    if sl_dist == 0:
                        continue
                    size = min(1000 * RISK_PER_TRADE / (sl_dist / config['pip_size'] * config['pip_value']), 10)
                    
                    context = analyze_trade_context(df_h4, df_m15, df_m5, idx, symbol)
                    
                    position = {
                        'symbol': symbol,
                        'signal': analysis['signal'],
                        'entry_time': str(df_m15.index[idx + 1]),
                        'entry_price': entry_price,
                        'sl': sl, 'tp': tp,
                        'size': round(size, 2),
                        'score_buy': analysis['score_bullish'],
                        'score_sell': analysis['score_bearish'],
                        'context': context
                    }
        
        wins = len([t for t in trades if t['profit'] > 0])
        losses = len(trades) - wins
        print(f"{len(trades)} trades ({wins}W/{losses}L)")
    
    mt5.shutdown()
    
    # Analyse des patterns perdants
    print("\n" + "="*70)
    print("PATTERNS DES TRADES PERDANTS (à éviter)")
    print("="*70)
    
    # Calculer le ratio win/loss pour chaque pattern
    pattern_analysis = []
    for pattern in set(list(losing_patterns.keys()) + list(winning_patterns.keys())):
        wins = winning_patterns[pattern]['count']
        losses = losing_patterns[pattern]['count']
        total = wins + losses
        if total >= 5:  # Minimum 5 trades pour être significatif
            win_rate = wins / total * 100
            profit = winning_patterns[pattern]['total_profit']
            loss = losing_patterns[pattern]['total_loss']
            net = profit - loss
            pattern_analysis.append({
                'pattern': pattern,
                'total': total,
                'wins': wins,
                'losses': losses,
                'win_rate': win_rate,
                'net_pnl': net
            })
    
    # Trier par net P/L
    pattern_analysis.sort(key=lambda x: x['net_pnl'])
    
    print(f"\n{'Pattern':<25} {'Total':<8} {'WR':<10} {'Net P/L':<15} {'Action'}")
    print("-"*70)
    
    patterns_to_avoid = []
    patterns_to_keep = []
    
    for p in pattern_analysis:
        status = "❌ EVITER" if p['net_pnl'] < -1000 else ("✅ BON" if p['net_pnl'] > 1000 else "= NEUTRE")
        print(f"{p['pattern']:<25} {p['total']:<8} {p['win_rate']:.0f}%       ${p['net_pnl']:>+10,.0f}   {status}")
        
        if p['net_pnl'] < -1000:
            patterns_to_avoid.append(p)
        elif p['net_pnl'] > 1000:
            patterns_to_keep.append(p)
    
    # Recommandations
    print("\n" + "="*70)
    print("RECOMMANDATIONS")
    print("="*70)
    
    if patterns_to_avoid:
        print("\n🚫 FILTRES À AJOUTER (éviter ces conditions):")
        for p in patterns_to_avoid[:5]:
            print(f"   - {p['pattern']}: WR={p['win_rate']:.0f}%, P/L=${p['net_pnl']:+,.0f}")
    
    if patterns_to_keep:
        print("\n✅ CONDITIONS FAVORABLES (privilégier):")
        for p in patterns_to_keep[:5]:
            print(f"   - {p['pattern']}: WR={p['win_rate']:.0f}%, P/L=${p['net_pnl']:+,.0f}")
    
    # Sauvegarder
    with open('losing_patterns_analysis.json', 'w') as f:
        json.dump({
            'patterns_to_avoid': patterns_to_avoid,
            'patterns_to_keep': patterns_to_keep,
            'all_patterns': pattern_analysis
        }, f, indent=2)
    
    print(f"\n[OK] Analyse sauvegardée: losing_patterns_analysis.json")

if __name__ == "__main__":
    run_analysis()

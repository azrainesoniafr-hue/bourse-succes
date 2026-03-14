#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
BACKTEST STRATEGIE LIVE - 9 SYMBOLES - 3 MOIS
Utilise exactement la meme strategie que le live trading
"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'backend'))

import MetaTrader5 as mt5
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
import zipfile

from FTMO_SMC_ICT_BEST import (
    calculate_indicators,
    analyze_signal,
    calculate_sl_tp,
    check_m5_confirmation,
    SYMBOL_CONFIGS,
    BLOCKED_DAYS
)

# Configuration
INITIAL_CAPITAL = 10000
RISK_PER_TRADE = 0.01  # 1%
BACKTEST_DAYS = 90

# 9 symboles comme en live
SYMBOLS = [
    'EURUSD', 'GBPUSD', 'USDJPY', 'GBPJPY', 'EURJPY',
    'XAUUSD', 'XAGUSD', 'US100.cash', 'US500.cash'
]

def get_pip_config(symbol):
    """Config pip identique au server.py"""
    s = symbol.upper()
    if 'XAU' in s:
        return 0.01, 1.0
    elif 'XAG' in s:
        return 0.001, 5.0
    elif 'US100' in s or 'US500' in s:
        return 1.0, 1.0
    elif 'JPY' in s:
        return 0.001, 0.64
    else:
        return 0.00001, 1.0

def load_xagusd_data():
    """Charge XAGUSD depuis fichiers ZIP"""
    data_dir = os.path.join(os.path.dirname(__file__), 'XAGUSD')
    all_data = []
    
    for filename in sorted(os.listdir(data_dir)):
        if filename.endswith('.zip'):
            zip_path = os.path.join(data_dir, filename)
            with zipfile.ZipFile(zip_path, 'r') as z:
                for name in z.namelist():
                    if name.endswith('.csv'):
                        with z.open(name) as f:
                            df = pd.read_csv(f, sep=';', header=None,
                                           names=['datetime', 'open', 'high', 'low', 'close', 'volume'],
                                           on_bad_lines='skip')
                            df['datetime'] = pd.to_datetime(df['datetime'], format='%Y%m%d %H%M%S', errors='coerce')
                            df = df.dropna(subset=['datetime'])
                            all_data.append(df)
    
    if not all_data:
        return None
    
    df = pd.concat(all_data, ignore_index=True)
    df = df.sort_values('datetime')
    df.set_index('datetime', inplace=True)
    return df[['open', 'high', 'low', 'close', 'volume']]

def resample_to_timeframe(df_m1, timeframe):
    """Resample M1 vers timeframe superieur"""
    rules = {'M5': '5min', 'M15': '15min', 'H1': '1h', 'H4': '4h'}
    rule = rules.get(timeframe, '15min')
    
    return df_m1.resample(rule).agg({
        'open': 'first', 'high': 'max', 'low': 'min', 'close': 'last', 'volume': 'sum'
    }).dropna()

def get_mt5_data(symbol, timeframe, days=90):
    """Charge donnees MT5"""
    tf_map = {'M5': mt5.TIMEFRAME_M5, 'M15': mt5.TIMEFRAME_M15, 'H4': mt5.TIMEFRAME_H4}
    rates = mt5.copy_rates_from(symbol, tf_map[timeframe], datetime.now(), days * 24 * 4)
    if rates is None or len(rates) == 0:
        return None
    df = pd.DataFrame(rates)
    df['time'] = pd.to_datetime(df['time'], unit='s')
    df.set_index('time', inplace=True)
    df = df.rename(columns={'tick_volume': 'volume'})
    return df[['open', 'high', 'low', 'close', 'volume']]

def run_backtest_live_strategy(symbol, df_h4, df_m15, df_m5):
    """
    Backtest avec la MEME logique que le live trading:
    - Filtrage horaire par symbole
    - Filtrage direction (BUY/SELL enabled)
    - Confirmation M5
    - SL sur zones de liquidite
    - RR par symbole
    """
    symbol_key = symbol.replace('.cash', '')
    config = SYMBOL_CONFIGS.get(symbol_key, {})
    
    if not config.get('enabled', False):
        return {'symbol': symbol, 'trades': [], 'pnl': 0, 'skipped': True}
    
    # Configs comme en live
    rr_ratio = config.get('rr_ratio', 2.5)
    sl_buffer = config.get('sl_buffer', 0.3)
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
    signals_filtered = {'hour': 0, 'direction': 0, 'm5': 0, 'blocked_day': 0}
    
    for i in range(100, len(df_m15)):
        current_time = df_m15.index[i]
        current_hour = current_time.hour
        current_day = current_time.weekday()
        
        # Jours bloques (comme en live)
        if current_day in BLOCKED_DAYS:
            signals_filtered['blocked_day'] += 1
            continue
        
        current_price = df_m15.iloc[i]['close']
        high = df_m15.iloc[i]['high']
        low = df_m15.iloc[i]['low']
        atr = df_m15.iloc[i].get('atr', current_price * 0.005)
        
        # === GESTION POSITION ===
        if position is not None:
            if position['type'] == 'buy':
                if low <= position['sl']:
                    capital -= position['risk']
                    trades.append({'type': 'BUY', 'entry': position['entry'], 'exit': position['sl'],
                                  'result': 'SL', 'pnl': -position['risk'], 'time': current_time})
                    position = None
                    continue
                elif high >= position['tp']:
                    profit = position['risk'] * rr_ratio
                    capital += profit
                    trades.append({'type': 'BUY', 'entry': position['entry'], 'exit': position['tp'],
                                  'result': 'TP', 'pnl': profit, 'time': current_time})
                    position = None
                    continue
            else:  # SELL
                if high >= position['sl']:
                    capital -= position['risk']
                    trades.append({'type': 'SELL', 'entry': position['entry'], 'exit': position['sl'],
                                  'result': 'SL', 'pnl': -position['risk'], 'time': current_time})
                    position = None
                    continue
                elif low <= position['tp']:
                    profit = position['risk'] * rr_ratio
                    capital += profit
                    trades.append({'type': 'SELL', 'entry': position['entry'], 'exit': position['tp'],
                                  'result': 'TP', 'pnl': profit, 'time': current_time})
                    position = None
                    continue
        
        # === DETECTION SIGNAL (comme en live) ===
        if position is not None:
            continue  # Deja en position
        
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
        
        # === FILTRAGE DIRECTION (comme en live) ===
        if signal == 'BUY' and not buy_enabled:
            signals_filtered['direction'] += 1
            continue
        if signal == 'SELL' and not sell_enabled:
            signals_filtered['direction'] += 1
            continue
        
        # === FILTRAGE HORAIRE (comme en live) ===
        if signal == 'BUY' and current_hour not in buy_hours:
            signals_filtered['hour'] += 1
            continue
        if signal == 'SELL' and current_hour not in sell_hours:
            signals_filtered['hour'] += 1
            continue
        
        # === CONFIRMATION M5 (comme en live) ===
        df_m5_current = df_m5[m5_mask]
        if len(df_m5_current) > 5:
            m5_confirmed = check_m5_confirmation(signal, df_m5_current, current_time)
            if not m5_confirmed:
                signals_filtered['m5'] += 1
                continue
        
        # === CALCUL SL/TP LIQUIDITY (comme en live) ===
        m15_recent = df_m15.iloc[max(0, i-20):i+1]
        risk = capital * RISK_PER_TRADE
        
        if signal == 'BUY':
            # SL sur zone de liquidite (cluster des lows)
            liq_zone = m15_recent['low'].min()
            sl = liq_zone - atr * sl_buffer
            sl_dist = current_price - sl
            tp = current_price + sl_dist * rr_ratio
        else:
            # SL sur zone de liquidite (cluster des highs)
            liq_zone = m15_recent['high'].max()
            sl = liq_zone + atr * sl_buffer
            sl_dist = sl - current_price
            tp = current_price - sl_dist * rr_ratio
        
        # Validation SL distance
        if sl_dist <= 0 or sl_dist > current_price * 0.03:
            continue
        
        # Calcul lot
        sl_pips = sl_dist / pip_value
        lot = risk / (sl_pips * pip_value_per_lot)
        lot = max(0.01, min(lot, 100.0))
        
        position = {
            'type': signal.lower(),
            'entry': current_price,
            'sl': sl,
            'tp': tp,
            'risk': risk,
            'lot': lot,
            'open_time': current_time
        }
    
    # Fermer position ouverte
    if position is not None:
        final_price = df_m15.iloc[-1]['close']
        if position['type'] == 'buy':
            final_pnl = (final_price - position['entry']) / pip_value * position['lot'] * pip_value_per_lot
        else:
            final_pnl = (position['entry'] - final_price) / pip_value * position['lot'] * pip_value_per_lot
        capital += final_pnl
        trades.append({'type': position['type'].upper(), 'entry': position['entry'], 'exit': final_price,
                      'result': 'END', 'pnl': final_pnl, 'time': df_m15.index[-1]})
    
    return {
        'symbol': symbol,
        'trades': trades,
        'pnl': capital - INITIAL_CAPITAL,
        'filtered': signals_filtered,
        'skipped': False
    }

def main():
    print("="*80)
    print("BACKTEST STRATEGIE LIVE - 9 SYMBOLES - 3 MOIS")
    print("Meme logique que le live trading (filtres, M5, SL liquidity)")
    print("="*80)
    print()
    
    if not mt5.initialize():
        print("MT5 init failed")
        return
    
    # Charger XAGUSD
    print("Chargement XAGUSD...")
    xagusd_m1 = load_xagusd_data()
    if xagusd_m1 is not None:
        end_date = xagusd_m1.index[-1]
        start_date = end_date - timedelta(days=BACKTEST_DAYS)
        xagusd_m1 = xagusd_m1[xagusd_m1.index >= start_date]
        print(f"  XAGUSD: {len(xagusd_m1)} bars M1")
    
    results = []
    
    for symbol in SYMBOLS:
        print(f"\n{'='*60}")
        print(f"BACKTEST {symbol}")
        print(f"{'='*60}")
        
        symbol_key = symbol.replace('.cash', '')
        config = SYMBOL_CONFIGS.get(symbol_key, {})
        
        if not config.get('enabled', False):
            print(f"  {symbol} desactive")
            continue
        
        # Charger donnees
        if symbol == 'XAGUSD':
            if xagusd_m1 is None or len(xagusd_m1) == 0:
                print(f"  Pas de donnees")
                continue
            df_h4 = resample_to_timeframe(xagusd_m1, 'H4')
            df_m15 = resample_to_timeframe(xagusd_m1, 'M15')
            df_m5 = resample_to_timeframe(xagusd_m1, 'M5')
        else:
            df_h4 = get_mt5_data(symbol, 'H4', BACKTEST_DAYS)
            df_m15 = get_mt5_data(symbol, 'M15', BACKTEST_DAYS)
            df_m5 = get_mt5_data(symbol, 'M5', BACKTEST_DAYS)
        
        if df_h4 is None or df_m15 is None or df_m5 is None:
            print(f"  Pas de donnees")
            continue
        
        print(f"  Config: RR={config.get('rr_ratio', 2.5)}, SL=LIQUIDITY")
        print(f"  BUY: {config.get('buy', {}).get('enabled', True)}, heures={len(config.get('buy', {}).get('hours', range(24)))}")
        print(f"  SELL: {config.get('sell', {}).get('enabled', True)}, heures={len(config.get('sell', {}).get('hours', range(24)))}")
        
        # Calculer indicateurs
        df_h4 = calculate_indicators(df_h4)
        df_m15 = calculate_indicators(df_m15)
        df_m5 = calculate_indicators(df_m5)
        
        # Executer backtest
        result = run_backtest_live_strategy(symbol, df_h4, df_m15, df_m5)
        
        if result.get('skipped'):
            continue
        
        results.append(result)
        
        trades = result['trades']
        filtered = result.get('filtered', {})
        
        if trades:
            wins = len([t for t in trades if t['pnl'] > 0])
            wr = wins / len(trades) * 100
            print(f"  Trades: {len(trades)}")
            print(f"  Win Rate: {wr:.1f}%")
            print(f"  PnL: ${result['pnl']:,.0f}")
            print(f"  Return: {result['pnl']/INITIAL_CAPITAL*100:.1f}%")
            print(f"  Signaux filtres: hour={filtered.get('hour', 0)}, dir={filtered.get('direction', 0)}, m5={filtered.get('m5', 0)}")
        else:
            print(f"  Aucun trade")
    
    mt5.shutdown()
    
    # === RESUME ===
    print("\n" + "="*80)
    print("RESUME STRATEGIE LIVE - 9 SYMBOLES")
    print("="*80)
    
    total_pnl = 0
    total_trades = 0
    total_wins = 0
    
    print(f"\n{'Symbole':<12} {'RR':>5} {'Trades':>8} {'WR':>8} {'PnL':>12} {'Return':>10}")
    print("-"*60)
    
    for r in results:
        symbol_key = r['symbol'].replace('.cash', '')
        config = SYMBOL_CONFIGS.get(symbol_key, {})
        rr = config.get('rr_ratio', 2.5)
        
        trades = r['trades']
        wins = len([t for t in trades if t['pnl'] > 0])
        wr = wins / len(trades) * 100 if trades else 0
        
        print(f"{r['symbol']:<12} {rr:>5.1f} {len(trades):>8} {wr:>7.1f}% ${r['pnl']:>10,.0f} {r['pnl']/INITIAL_CAPITAL*100:>9.1f}%")
        
        total_pnl += r['pnl']
        total_trades += len(trades)
        total_wins += wins
    
    print("-"*60)
    total_wr = total_wins / total_trades * 100 if total_trades else 0
    print(f"{'TOTAL':<12} {'-':>5} {total_trades:>8} {total_wr:>7.1f}% ${total_pnl:>10,.0f} {total_pnl/INITIAL_CAPITAL*100:>9.1f}%")
    
    print(f"\n{'='*80}")
    print(f"CAPITAL INITIAL: ${INITIAL_CAPITAL:,.0f}")
    print(f"CAPITAL FINAL: ${INITIAL_CAPITAL + total_pnl:,.0f}")
    print(f"GAIN TOTAL: ${total_pnl:,.0f} ({total_pnl/INITIAL_CAPITAL*100:.1f}%)")
    print(f"{'='*80}")

if __name__ == "__main__":
    main()

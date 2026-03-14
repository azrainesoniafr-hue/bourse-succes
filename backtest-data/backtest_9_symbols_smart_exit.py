#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
BACKTEST 9 SYMBOLES - 3 MOIS
Avec gestion intelligente des signaux opposes:
- Si position en PROFIT et signal oppose -> CLOSE et REVERSE
- Si position en PERTE et signal oppose -> GARDER la position
"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import MetaTrader5 as mt5
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
import zipfile
import io
from FTMO_SMC_ICT_BEST import calculate_indicators, analyze_signal, SYMBOL_CONFIGS

# Configuration
INITIAL_CAPITAL = 10000
RISK_PER_TRADE = 0.01  # 1%
BACKTEST_DAYS = 90

# 9 symboles
SYMBOLS = [
    'EURUSD', 'GBPUSD', 'USDJPY', 'GBPJPY', 'EURJPY',
    'XAUUSD', 'XAGUSD', 'US100.cash', 'US500.cash'
]

def get_pip_config(symbol):
    """Retourne pip_value et pip_value_per_lot pour le calcul des lots"""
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
    """Charge les donnees XAGUSD depuis les fichiers ZIP (format HistData)"""
    data_dir = os.path.join(os.path.dirname(__file__), 'XAGUSD')
    all_data = []
    
    for filename in sorted(os.listdir(data_dir)):
        if filename.endswith('.zip'):
            zip_path = os.path.join(data_dir, filename)
            with zipfile.ZipFile(zip_path, 'r') as z:
                for name in z.namelist():
                    if name.endswith('.csv'):
                        with z.open(name) as f:
                            # Format HistData: datetime;open;high;low;close;volume (semicolon separator)
                            df = pd.read_csv(f, sep=';', header=None,
                                            names=['datetime', 'open', 'high', 'low', 'close', 'volume'],
                                            on_bad_lines='skip')
                            # Format datetime: 20250601 180000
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
    """Resample M1 data to higher timeframe"""
    if timeframe == 'M5':
        rule = '5T'
    elif timeframe == 'M15':
        rule = '15T'
    elif timeframe == 'H1':
        rule = '1H'
    elif timeframe == 'H4':
        rule = '4H'
    else:
        return df_m1
    
    return df_m1.resample(rule).agg({
        'open': 'first',
        'high': 'max',
        'low': 'min',
        'close': 'last',
        'volume': 'sum'
    }).dropna()

def get_mt5_data(symbol, timeframe, days=90):
    """Charge les donnees depuis MT5"""
    tf_map = {
        'M1': mt5.TIMEFRAME_M1,
        'M5': mt5.TIMEFRAME_M5,
        'M15': mt5.TIMEFRAME_M15,
        'H1': mt5.TIMEFRAME_H1,
        'H4': mt5.TIMEFRAME_H4
    }
    
    rates = mt5.copy_rates_from(symbol, tf_map[timeframe], datetime.now(), days * 24 * 4)
    if rates is None or len(rates) == 0:
        return None
    
    df = pd.DataFrame(rates)
    df['time'] = pd.to_datetime(df['time'], unit='s')
    df.set_index('time', inplace=True)
    df = df.rename(columns={'tick_volume': 'volume'})
    return df[['open', 'high', 'low', 'close', 'volume']]

def run_backtest_symbol(symbol, df_h4, df_m15, df_m5, capital_start):
    """Execute le backtest pour un symbole avec gestion intelligente des signaux opposes"""
    
    symbol_key = symbol.replace('.cash', '')
    config = SYMBOL_CONFIGS.get(symbol_key, {})
    
    if not config.get('enabled', False):
        return {'symbol': symbol, 'trades': [], 'pnl': 0, 'skipped': True}
    
    rr_ratio = config.get('rr_ratio', 2.5)
    buy_config = config.get('buy', {})
    sell_config = config.get('sell', {})
    buy_hours = buy_config.get('hours', list(range(24)))
    sell_hours = sell_config.get('hours', list(range(24)))
    buy_enabled = buy_config.get('enabled', True)
    sell_enabled = sell_config.get('enabled', True)
    
    pip_value, pip_value_per_lot = get_pip_config(symbol)
    
    capital = capital_start
    trades = []
    position = None
    opposite_signals_handled = {'closed_profit': 0, 'closed_loss': 0}
    
    for i in range(100, len(df_m15)):
        current_time = df_m15.index[i]
        current_hour = current_time.hour
        current_day = current_time.weekday()
        
        if current_day >= 5:  # Skip weekend
            continue
        
        current_price = df_m15.iloc[i]['close']
        high = df_m15.iloc[i]['high']
        low = df_m15.iloc[i]['low']
        atr = df_m15.iloc[i].get('atr', current_price * 0.005)
        
        # === GESTION POSITION EXISTANTE ===
        if position is not None:
            # Calcul PnL non realise
            if position['type'] == 'buy':
                unrealized_pnl = (current_price - position['entry']) / pip_value * position['lot'] * pip_value_per_lot
                
                # Check SL/TP
                if low <= position['sl']:
                    capital -= position['risk']
                    trades.append({
                        'type': 'BUY', 'entry': position['entry'], 'exit': position['sl'],
                        'result': 'SL', 'pnl': -position['risk'], 'time': current_time
                    })
                    position = None
                    continue
                elif high >= position['tp']:
                    profit = position['risk'] * rr_ratio
                    capital += profit
                    trades.append({
                        'type': 'BUY', 'entry': position['entry'], 'exit': position['tp'],
                        'result': 'TP', 'pnl': profit, 'time': current_time
                    })
                    position = None
                    continue
            else:  # SELL
                unrealized_pnl = (position['entry'] - current_price) / pip_value * position['lot'] * pip_value_per_lot
                
                # Check SL/TP
                if high >= position['sl']:
                    capital -= position['risk']
                    trades.append({
                        'type': 'SELL', 'entry': position['entry'], 'exit': position['sl'],
                        'result': 'SL', 'pnl': -position['risk'], 'time': current_time
                    })
                    position = None
                    continue
                elif low <= position['tp']:
                    profit = position['risk'] * rr_ratio
                    capital += profit
                    trades.append({
                        'type': 'SELL', 'entry': position['entry'], 'exit': position['tp'],
                        'result': 'TP', 'pnl': profit, 'time': current_time
                    })
                    position = None
                    continue
        
        # === DETECTION SIGNAL ===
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
        
        # Verifier heures et direction
        if signal == 'BUY' and (not buy_enabled or current_hour not in buy_hours):
            continue
        if signal == 'SELL' and (not sell_enabled or current_hour not in sell_hours):
            continue
        
        # === GESTION SIGNAL OPPOSE ===
        if position is not None:
            is_opposite = (position['type'] == 'buy' and signal == 'SELL') or \
                         (position['type'] == 'sell' and signal == 'BUY')
            
            if is_opposite:
                # Calcul PnL actuel
                if position['type'] == 'buy':
                    current_pnl = (current_price - position['entry']) / pip_value * position['lot'] * pip_value_per_lot
                else:
                    current_pnl = (position['entry'] - current_price) / pip_value * position['lot'] * pip_value_per_lot
                
                # TOUJOURS CLOSE ET REVERSE (meme en perte)
                capital += current_pnl
                result_type = 'CLOSE_PROFIT' if current_pnl > 0 else 'CLOSE_LOSS'
                trades.append({
                    'type': position['type'].upper(), 'entry': position['entry'], 'exit': current_price,
                    'result': result_type, 'pnl': current_pnl, 'time': current_time
                })
                if current_pnl > 0:
                    opposite_signals_handled['closed_profit'] += 1
                else:
                    opposite_signals_handled['closed_loss'] += 1
                position = None
                # Continue pour ouvrir la nouvelle position
            else:
                # Meme direction, deja en position
                continue
        
        # === OUVERTURE NOUVELLE POSITION ===
        if position is None:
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
    
    # Fermer position ouverte a la fin
    if position is not None:
        final_price = df_m15.iloc[-1]['close']
        if position['type'] == 'buy':
            final_pnl = (final_price - position['entry']) / pip_value * position['lot'] * pip_value_per_lot
        else:
            final_pnl = (position['entry'] - final_price) / pip_value * position['lot'] * pip_value_per_lot
        capital += final_pnl
        trades.append({
            'type': position['type'].upper(), 'entry': position['entry'], 'exit': final_price,
            'result': 'END', 'pnl': final_pnl, 'time': df_m15.index[-1]
        })
    
    return {
        'symbol': symbol,
        'trades': trades,
        'pnl': capital - capital_start,
        'opposite_signals': opposite_signals_handled,
        'skipped': False
    }

def main():
    print("="*80)
    print("BACKTEST 9 SYMBOLES - 3 MOIS")
    print("Avec gestion intelligente des signaux opposes")
    print("="*80)
    print()
    
    if not mt5.initialize():
        print("Erreur MT5 init")
        return
    
    # Charger donnees XAGUSD depuis fichiers
    print("Chargement donnees XAGUSD depuis fichiers...")
    xagusd_m1 = load_xagusd_data()
    if xagusd_m1 is not None:
        print(f"  XAGUSD: {len(xagusd_m1)} bars M1 charges")
        print(f"  Periode disponible: {xagusd_m1.index[0]} -> {xagusd_m1.index[-1]}")
        # Utiliser les 3 derniers mois de donnees disponibles
        end_date = xagusd_m1.index[-1]
        start_date = end_date - timedelta(days=BACKTEST_DAYS)
        xagusd_m1 = xagusd_m1[xagusd_m1.index >= start_date]
        print(f"  XAGUSD filtre: {len(xagusd_m1)} bars M1")
    
    results = []
    total_capital = INITIAL_CAPITAL
    
    for symbol in SYMBOLS:
        print(f"\n{'='*60}")
        print(f"BACKTEST {symbol}")
        print(f"{'='*60}")
        
        # Charger donnees
        if symbol == 'XAGUSD':
            if xagusd_m1 is None or len(xagusd_m1) == 0:
                print(f"  Pas de donnees pour {symbol}")
                continue
            df_h4 = resample_to_timeframe(xagusd_m1, 'H4')
            df_m15 = resample_to_timeframe(xagusd_m1, 'M15')
            df_m5 = resample_to_timeframe(xagusd_m1, 'M5')
        else:
            df_h4 = get_mt5_data(symbol, 'H4', BACKTEST_DAYS)
            df_m15 = get_mt5_data(symbol, 'M15', BACKTEST_DAYS)
            df_m5 = get_mt5_data(symbol, 'M5', BACKTEST_DAYS)
        
        if df_h4 is None or df_m15 is None or df_m5 is None:
            print(f"  Pas de donnees pour {symbol}")
            continue
        
        print(f"  Donnees: H4={len(df_h4)}, M15={len(df_m15)}, M5={len(df_m5)}")
        print(f"  Periode: {df_m15.index[0]} -> {df_m15.index[-1]}")
        
        # Calculer indicateurs
        df_h4 = calculate_indicators(df_h4)
        df_m15 = calculate_indicators(df_m15)
        df_m5 = calculate_indicators(df_m5)
        
        # Executer backtest
        result = run_backtest_symbol(symbol, df_h4, df_m15, df_m5, INITIAL_CAPITAL)
        
        if result.get('skipped'):
            print(f"  {symbol} desactive dans config")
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
            print(f"  Signaux opposes: {result['opposite_signals']}")
            
            # Detail par type de sortie
            by_result = {}
            for t in trades:
                r = t['result']
                if r not in by_result:
                    by_result[r] = {'count': 0, 'pnl': 0}
                by_result[r]['count'] += 1
                by_result[r]['pnl'] += t['pnl']
            
            print("  Par type de sortie:")
            for r, data in by_result.items():
                print(f"    {r}: {data['count']} trades, PnL=${data['pnl']:,.0f}")
        else:
            print(f"  Aucun trade")
    
    mt5.shutdown()
    
    # === RESUME GLOBAL ===
    print("\n" + "="*80)
    print("RESUME GLOBAL - 9 SYMBOLES")
    print("="*80)
    
    total_pnl = 0
    total_trades = 0
    total_wins = 0
    total_closed_profit = 0
    total_closed_loss = 0
    
    print(f"\n{'Symbole':<12} {'Trades':>8} {'WR':>8} {'PnL':>12} {'Return':>10} {'CloseProfit':>12} {'CloseLoss':>10}")
    print("-"*85)
    
    for r in results:
        trades = r['trades']
        wins = len([t for t in trades if t['pnl'] > 0])
        wr = wins / len(trades) * 100 if trades else 0
        opp = r.get('opposite_signals', {})
        
        print(f"{r['symbol']:<12} {len(trades):>8} {wr:>7.1f}% ${r['pnl']:>10,.0f} {r['pnl']/INITIAL_CAPITAL*100:>9.1f}% {opp.get('closed_profit', 0):>12} {opp.get('closed_loss', 0):>10}")
        
        total_pnl += r['pnl']
        total_trades += len(trades)
        total_wins += wins
        total_closed_profit += opp.get('closed_profit', 0)
        total_closed_loss += opp.get('closed_loss', 0)
    
    print("-"*85)
    total_wr = total_wins / total_trades * 100 if total_trades else 0
    print(f"{'TOTAL':<12} {total_trades:>8} {total_wr:>7.1f}% ${total_pnl:>10,.0f} {total_pnl/INITIAL_CAPITAL*100:>9.1f}% {total_closed_profit:>12} {total_closed_loss:>10}")
    
    print(f"\n{'='*80}")
    print(f"CAPITAL FINAL: ${INITIAL_CAPITAL + total_pnl:,.0f}")
    print(f"GAIN TOTAL: ${total_pnl:,.0f} ({total_pnl/INITIAL_CAPITAL*100:.1f}%)")
    print(f"GESTION SIGNAUX OPPOSES:")
    print(f"  - Positions fermees en profit: {total_closed_profit}")
    print(f"  - Positions fermees en perte: {total_closed_loss}")
    print(f"{'='*80}")

if __name__ == "__main__":
    main()

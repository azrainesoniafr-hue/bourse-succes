#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Backtest 1 mois - 9 symboles avec nouvelles modifications
Règles FTMO:
- Max 5% daily drawdown
- Max 10% total drawdown
- Balance initiale: $10,000
"""

import sys
sys.path.insert(0, '..')
sys.stdout.reconfigure(encoding='utf-8')

import MetaTrader5 as mt5
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from FTMO_SMC_ICT_BEST import analyze_signal, calculate_indicators, SYMBOL_CONFIGS, calculate_sl_tp
from mt5_credentials import MT5_LOGIN, MT5_PASSWORD, MT5_SERVER

# Configuration
INITIAL_BALANCE = 10000
RISK_PER_TRADE = 0.5  # 0.5% par trade (FTMO safe)
MAX_DAILY_LOSS_PCT = 5.0  # FTMO: 5% max daily loss
MAX_TOTAL_DRAWDOWN_PCT = 10.0  # FTMO: 10% max drawdown
MIN_SL_PCT = 0.05  # Protection SL minimum

SYMBOLS = ['EURUSD', 'GBPUSD', 'USDJPY', 'GBPJPY', 'EURJPY', 'XAUUSD', 'XAGUSD', 'US100.cash', 'US500.cash']

# Connexion MT5
if not mt5.initialize():
    print("MT5 init failed")
    exit()

if not mt5.login(MT5_LOGIN, password=MT5_PASSWORD, server=MT5_SERVER):
    print("Login failed")
    exit()

print("=" * 80)
print("BACKTEST 1 MOIS - 9 SYMBOLES - NOUVELLES MODIFICATIONS")
print("=" * 80)
print(f"Balance initiale: ${INITIAL_BALANCE}")
print(f"Risque par trade: {RISK_PER_TRADE}%")
print(f"Max daily loss: {MAX_DAILY_LOSS_PCT}%")
print(f"Max drawdown: {MAX_TOTAL_DRAWDOWN_PCT}%")
print(f"SL minimum: {MIN_SL_PCT}%")
print("=" * 80)

# Période: 1 mois
end_date = datetime.now()
start_date = end_date - timedelta(days=30)

print(f"\nPériode: {start_date.strftime('%Y-%m-%d')} -> {end_date.strftime('%Y-%m-%d')}")

# Résultats globaux
all_trades = []
balance = INITIAL_BALANCE
equity_curve = [INITIAL_BALANCE]
daily_pnl = {}
max_balance = INITIAL_BALANCE
max_drawdown = 0
blocked_trades = {'sl_too_close': 0, 'contra_trend': 0, 'existing_position': 0}

# Charger les données pour tous les symboles
symbol_data = {}
for symbol in SYMBOLS:
    print(f"\nChargement {symbol}...", end=" ")
    
    # H4 data
    rates_h4 = mt5.copy_rates_range(symbol, mt5.TIMEFRAME_H4, start_date - timedelta(days=30), end_date)
    if rates_h4 is None or len(rates_h4) < 100:
        print(f"SKIP (pas assez de données H4)")
        continue
    df_h4 = pd.DataFrame(rates_h4)
    df_h4['time'] = pd.to_datetime(df_h4['time'], unit='s')
    df_h4.set_index('time', inplace=True)
    
    # M15 data
    rates_m15 = mt5.copy_rates_range(symbol, mt5.TIMEFRAME_M15, start_date - timedelta(days=7), end_date)
    if rates_m15 is None or len(rates_m15) < 500:
        print(f"SKIP (pas assez de données M15)")
        continue
    df_m15 = pd.DataFrame(rates_m15)
    df_m15['time'] = pd.to_datetime(df_m15['time'], unit='s')
    df_m15.set_index('time', inplace=True)
    
    # M5 data
    rates_m5 = mt5.copy_rates_range(symbol, mt5.TIMEFRAME_M5, start_date - timedelta(days=3), end_date)
    if rates_m5 is None or len(rates_m5) < 500:
        print(f"SKIP (pas assez de données M5)")
        continue
    df_m5 = pd.DataFrame(rates_m5)
    df_m5['time'] = pd.to_datetime(df_m5['time'], unit='s')
    df_m5.set_index('time', inplace=True)
    
    # Calculer indicateurs
    config = SYMBOL_CONFIGS.get(symbol, {})
    df_h4 = calculate_indicators(df_h4)
    df_m15 = calculate_indicators(df_m15)
    df_m5 = calculate_indicators(df_m5)
    
    symbol_data[symbol] = {
        'h4': df_h4,
        'm15': df_m15,
        'm5': df_m5,
        'config': config
    }
    print(f"OK ({len(df_h4)} H4, {len(df_m15)} M15)")

print(f"\n{len(symbol_data)} symboles chargés")

# Simuler le backtest bar par bar (M15)
print("\n" + "=" * 80)
print("SIMULATION EN COURS...")
print("=" * 80)

open_positions = {}  # {symbol: position_data}
trade_cooldown = {}  # {symbol: last_trade_time} - cooldown 4h après trade

# Itérer sur chaque bougie M15
reference_symbol = list(symbol_data.keys())[0]
m15_times = symbol_data[reference_symbol]['m15'].index

for current_time in m15_times:
    if current_time < start_date:
        continue
    
    current_date = current_time.date()
    
    # Initialiser daily PnL
    if current_date not in daily_pnl:
        daily_pnl[current_date] = 0
    
    # Vérifier limites FTMO
    daily_loss_pct = abs(min(0, daily_pnl[current_date])) / INITIAL_BALANCE * 100
    total_drawdown_pct = (max_balance - balance) / max_balance * 100
    
    if daily_loss_pct >= MAX_DAILY_LOSS_PCT:
        continue  # Stop trading pour aujourd'hui
    
    if total_drawdown_pct >= MAX_TOTAL_DRAWDOWN_PCT:
        break  # Stop complet
    
    # Mettre à jour les positions ouvertes
    for symbol in list(open_positions.keys()):
        pos = open_positions[symbol]
        if symbol not in symbol_data:
            continue
        
        df_m15 = symbol_data[symbol]['m15']
        if current_time not in df_m15.index:
            continue
        
        candle = df_m15.loc[current_time]
        current_price = candle['close']
        high = candle['high']
        low = candle['low']
        
        # Vérifier SL/TP
        closed = False
        pnl = 0
        
        if pos['direction'] == 'BUY':
            if low <= pos['sl']:
                # SL touché
                pnl = (pos['sl'] - pos['entry']) * pos['lot_value']
                closed = True
                pos['exit_reason'] = 'SL'
            elif high >= pos['tp']:
                # TP touché
                pnl = (pos['tp'] - pos['entry']) * pos['lot_value']
                closed = True
                pos['exit_reason'] = 'TP'
        else:  # SELL
            if high >= pos['sl']:
                # SL touché
                pnl = (pos['entry'] - pos['sl']) * pos['lot_value']
                closed = True
                pos['exit_reason'] = 'SL'
            elif low <= pos['tp']:
                # TP touché
                pnl = (pos['entry'] - pos['tp']) * pos['lot_value']
                closed = True
                pos['exit_reason'] = 'TP'
        
        if closed:
            balance += pnl
            daily_pnl[current_date] += pnl
            max_balance = max(max_balance, balance)
            equity_curve.append(balance)
            
            pos['exit_time'] = current_time
            pos['exit_price'] = pos['sl'] if pos['exit_reason'] == 'SL' else pos['tp']
            pos['pnl'] = pnl
            all_trades.append(pos)
            trade_cooldown[symbol] = current_time  # Activer cooldown 4h
            del open_positions[symbol]
    
    # Chercher nouveaux signaux toutes les 15 min (réaliste comme le live trading)
    # Pas de filtre - on vérifie à chaque bougie M15
    
    for symbol, data in symbol_data.items():
        # Skip si position déjà ouverte sur ce symbole
        if symbol in open_positions:
            blocked_trades['existing_position'] += 1
            continue
        
        # Skip si cooldown actif (4h après dernier trade)
        if symbol in trade_cooldown:
            time_since_last = (current_time - trade_cooldown[symbol]).total_seconds() / 3600
            if time_since_last < 4:  # 4 heures de cooldown
                continue
        
        df_h4 = data['h4']
        df_m15 = data['m15']
        df_m5 = data['m5']
        config = data['config']
        
        if current_time not in df_m15.index:
            continue
        
        # Analyser le signal
        try:
            idx_m15 = df_m15.index.get_loc(current_time)
            signal_result = analyze_signal(df_h4, df_m15, df_m5, idx_m15, symbol)
        except Exception as e:
            continue
        
        if not signal_result:
            continue
        
        signal = signal_result.get('signal', 'HOLD')
        if signal == 'HOLD':
            continue
        
        # Vérifier si bloqué par contra-tendance
        if 'blocked_reason' in signal_result:
            blocked_trades['contra_trend'] += 1
            continue
        
        # Obtenir prix actuel
        current_price = df_m15.loc[current_time]['close']
        
        # Calculer SL/TP
        try:
            idx = df_m15.index.get_loc(current_time)
            sl_price, tp_price = calculate_sl_tp(
                signal, current_price, df_m15, idx, symbol
            )
        except:
            continue
        
        if sl_price == 0 or tp_price == 0:
            continue
        
        # Vérifier SL minimum
        if signal == 'BUY':
            sl_distance = current_price - sl_price
        else:
            sl_distance = sl_price - current_price
        
        sl_pct = (sl_distance / current_price) * 100
        
        if sl_pct < MIN_SL_PCT:
            blocked_trades['sl_too_close'] += 1
            continue
        
        # Calculer taille de position
        risk_amount = balance * (RISK_PER_TRADE / 100)
        
        # Valeur par lot selon symbole
        if 'XAU' in symbol:
            lot_value = 100  # 1 lot = 100 oz
        elif 'XAG' in symbol:
            lot_value = 5000  # 1 lot = 5000 oz
        elif 'US100' in symbol or 'US500' in symbol:
            lot_value = 1  # Index
        else:
            lot_value = 100000  # Forex standard
        
        lot_size = risk_amount / (sl_distance * lot_value)
        lot_size = max(0.01, min(lot_size, 5.0))  # Limites
        
        # Ouvrir position
        position = {
            'symbol': symbol,
            'direction': signal,
            'entry_time': current_time,
            'entry': current_price,
            'sl': sl_price,
            'tp': tp_price,
            'lot_size': lot_size,
            'lot_value': lot_size * lot_value,
            'risk_amount': risk_amount,
            'sl_pct': sl_pct,
            'score_bull': signal_result.get('score_bullish', 0),
            'score_bear': signal_result.get('score_bearish', 0)
        }
        open_positions[symbol] = position

# Fermer positions restantes au prix actuel
for symbol, pos in open_positions.items():
    if symbol in symbol_data:
        last_price = symbol_data[symbol]['m15'].iloc[-1]['close']
        if pos['direction'] == 'BUY':
            pnl = (last_price - pos['entry']) * pos['lot_value']
        else:
            pnl = (pos['entry'] - last_price) * pos['lot_value']
        
        pos['exit_time'] = m15_times[-1]
        pos['exit_price'] = last_price
        pos['exit_reason'] = 'END'
        pos['pnl'] = pnl
        balance += pnl
        all_trades.append(pos)

mt5.shutdown()

# ============================================================================
# ANALYSE DES RESULTATS
# ============================================================================

print("\n" + "=" * 80)
print("RESULTATS DU BACKTEST")
print("=" * 80)

# Stats générales
total_trades = len(all_trades)
wins = [t for t in all_trades if t['pnl'] > 0]
losses = [t for t in all_trades if t['pnl'] <= 0]
win_rate = len(wins) / total_trades * 100 if total_trades > 0 else 0

total_pnl = sum(t['pnl'] for t in all_trades)
total_profit = sum(t['pnl'] for t in wins)
total_loss = sum(t['pnl'] for t in losses)

avg_win = total_profit / len(wins) if wins else 0
avg_loss = abs(total_loss / len(losses)) if losses else 0
profit_factor = total_profit / abs(total_loss) if total_loss != 0 else float('inf')

max_drawdown = max_balance - min(equity_curve) if equity_curve else 0
max_drawdown_pct = max_drawdown / max_balance * 100 if max_balance > 0 else 0

print(f"\n📊 STATISTIQUES GLOBALES")
print(f"   Trades total: {total_trades}")
print(f"   Wins: {len(wins)} | Losses: {len(losses)}")
print(f"   Win Rate: {win_rate:.1f}%")
print(f"   Profit Factor: {profit_factor:.2f}")
print(f"   Avg Win: ${avg_win:.2f} | Avg Loss: ${avg_loss:.2f}")

print(f"\n💰 PERFORMANCE")
print(f"   Balance initiale: ${INITIAL_BALANCE:.2f}")
print(f"   Balance finale: ${balance:.2f}")
print(f"   PnL Total: ${total_pnl:.2f} ({total_pnl/INITIAL_BALANCE*100:+.2f}%)")
print(f"   Max Drawdown: ${max_drawdown:.2f} ({max_drawdown_pct:.2f}%)")

print(f"\n🛡️ PROTECTIONS ACTIVEES")
print(f"   Trades bloqués (SL trop proche): {blocked_trades['sl_too_close']}")
print(f"   Trades bloqués (contra-tendance): {blocked_trades['contra_trend']}")
print(f"   Trades bloqués (position existante): {blocked_trades['existing_position']}")

# FTMO Compliance
print(f"\n✅ CONFORMITE FTMO")
ftmo_daily_ok = all(abs(min(0, pnl)) / INITIAL_BALANCE * 100 < MAX_DAILY_LOSS_PCT for pnl in daily_pnl.values())
ftmo_dd_ok = max_drawdown_pct < MAX_TOTAL_DRAWDOWN_PCT

print(f"   Daily Loss < 5%: {'✅ OK' if ftmo_daily_ok else '❌ VIOLATION'}")
print(f"   Max Drawdown < 10%: {'✅ OK' if ftmo_dd_ok else '❌ VIOLATION'} ({max_drawdown_pct:.2f}%)")

# Stats par symbole
print(f"\n📈 PERFORMANCE PAR SYMBOLE")
print("-" * 70)
print(f"{'Symbole':<12} {'Trades':>7} {'Wins':>6} {'WR%':>7} {'PnL':>12} {'Avg':>10}")
print("-" * 70)

for symbol in SYMBOLS:
    sym_trades = [t for t in all_trades if t['symbol'] == symbol]
    if sym_trades:
        sym_wins = len([t for t in sym_trades if t['pnl'] > 0])
        sym_wr = sym_wins / len(sym_trades) * 100
        sym_pnl = sum(t['pnl'] for t in sym_trades)
        sym_avg = sym_pnl / len(sym_trades)
        status = "✅" if sym_pnl > 0 else "❌"
        print(f"{status} {symbol:<10} {len(sym_trades):>7} {sym_wins:>6} {sym_wr:>6.1f}% ${sym_pnl:>10.2f} ${sym_avg:>8.2f}")
    else:
        print(f"⚪ {symbol:<10} {'0':>7} {'0':>6} {'0.0':>6}% ${'0.00':>10} ${'0.00':>8}")

print("-" * 70)

# Détail des trades
print(f"\n📋 DERNIERS 20 TRADES")
print("-" * 90)
for t in all_trades[-20:]:
    status = "✅" if t['pnl'] > 0 else "❌"
    entry_time = t['entry_time'].strftime('%m/%d %H:%M')
    print(f"{status} {entry_time} {t['symbol']:<10} {t['direction']:<4} Entry:{t['entry']:.5f} SL:{t['sl']:.5f} -> {t['exit_reason']} ${t['pnl']:+.2f}")

print("\n" + "=" * 80)
print("FIN DU BACKTEST")
print("=" * 80)

#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Backtest FTMO_SMC_ICT_BEST avec données MT5 FTMO
"""
import sys
import os
sys.path.insert(0, '..')
sys.stdout.reconfigure(encoding='utf-8')

import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import Dict, List, Tuple
import json
import logging

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# Import MT5
try:
    import MetaTrader5 as mt5
    MT5_AVAILABLE = True
except ImportError:
    MT5_AVAILABLE = False
    logger.error("MetaTrader5 non disponible. Installez avec: pip install MetaTrader5")

# Import stratégie
from FTMO_SMC_ICT_BEST import (
    SYMBOL_CONFIGS, 
    calculate_indicators, 
    analyze_signal, 
    calculate_sl_tp,
    calculate_adaptive_entry,
    INITIAL_CAPITAL, 
    RISK_PER_TRADE, 
    MIN_RR,
    BLOCKED_DAYS
)

# Mapping symboles FTMO
FTMO_SYMBOLS = {
    'XAUUSD': 'XAUUSD',
    'EURJPY': 'EURJPY',
    'GBPJPY': 'GBPJPY',
    'US100': 'US100.cash',
    'US500': 'US500.cash',
    'EURUSD': 'EURUSD',
    'GBPUSD': 'GBPUSD',
    'USDJPY': 'USDJPY'
}


def init_mt5():
    """Initialise MT5"""
    if not MT5_AVAILABLE:
        return False
    
    if not mt5.initialize():
        logger.error(f"MT5 initialize() failed: {mt5.last_error()}")
        return False
    
    logger.info(f"MT5 initialized: {mt5.version()}")
    return True


def get_mt5_data(symbol: str, timeframe: int, bars: int = 50000) -> pd.DataFrame:
    """Récupère les données MT5"""
    ftmo_symbol = FTMO_SYMBOLS.get(symbol, symbol)
    
    rates = mt5.copy_rates_from_pos(ftmo_symbol, timeframe, 0, bars)
    
    if rates is None or len(rates) == 0:
        logger.error(f"Pas de données pour {ftmo_symbol}")
        return pd.DataFrame()
    
    df = pd.DataFrame(rates)
    df['time'] = pd.to_datetime(df['time'], unit='s')
    df.set_index('time', inplace=True)
    df.rename(columns={'tick_volume': 'volume'}, inplace=True)
    
    return df[['open', 'high', 'low', 'close', 'volume']]


def run_backtest_symbol(symbol: str) -> Dict:
    """Execute le backtest pour un symbole avec données MT5"""
    
    config = SYMBOL_CONFIGS.get(symbol)
    if not config or not config.get('enabled', False):
        return {'symbol': symbol, 'enabled': False}
    
    ftmo_symbol = FTMO_SYMBOLS.get(symbol, symbol)
    
    logger.info(f"\n{'='*60}")
    logger.info(f"BACKTEST {symbol} ({config['name']}) - MT5 FTMO")
    logger.info(f"{'='*60}")
    
    # Récupérer les données MT5
    logger.info(f"Chargement données MT5 pour {ftmo_symbol}...")
    
    df_h4 = get_mt5_data(symbol, mt5.TIMEFRAME_H4, 2000)
    df_m15 = get_mt5_data(symbol, mt5.TIMEFRAME_M15, 10000)
    df_m5 = get_mt5_data(symbol, mt5.TIMEFRAME_M5, 30000)
    
    if df_h4.empty or df_m15.empty or df_m5.empty:
        logger.error(f"Données manquantes pour {symbol}")
        return {'symbol': symbol, 'error': 'Données manquantes'}
    
    logger.info(f"  H4: {len(df_h4)} | M15: {len(df_m15)} | M5: {len(df_m5)} barres")
    logger.info(f"  Période: {df_m15.index[0]} -> {df_m15.index[-1]}")
    
    # Calculer indicateurs
    df_h4 = calculate_indicators(df_h4)
    df_m15 = calculate_indicators(df_m15)
    df_m5 = calculate_indicators(df_m5)
    
    # Backtest
    capital = INITIAL_CAPITAL
    max_capital = INITIAL_CAPITAL
    max_drawdown = 0
    trades = []
    position = None
    
    buy_trades = []
    sell_trades = []
    
    for idx in range(50, len(df_m15) - 1):
        current_time = df_m15.index[idx]
        
        # Gérer position ouverte
        if position:
            # Simuler sur M5 pour plus de précision
            m5_mask = (df_m5.index > position['entry_time']) & (df_m5.index <= current_time)
            
            for _, bar in df_m5[m5_mask].iterrows():
                hit_sl = hit_tp = False
                
                if position['signal'] == 'BUY':
                    if bar['low'] <= position['sl']:
                        hit_sl, exit_price = True, position['sl']
                    elif bar['high'] >= position['tp']:
                        hit_tp, exit_price = True, position['tp']
                else:
                    if bar['high'] >= position['sl']:
                        hit_sl, exit_price = True, position['sl']
                    elif bar['low'] <= position['tp']:
                        hit_tp, exit_price = True, position['tp']
                
                if hit_sl or hit_tp:
                    if position['signal'] == 'BUY':
                        pnl_pips = (exit_price - position['entry_price']) / config['pip_size']
                    else:
                        pnl_pips = (position['entry_price'] - exit_price) / config['pip_size']
                    
                    pnl = pnl_pips * config['pip_value'] * position['size']
                    
                    position['exit_price'] = exit_price
                    position['exit_time'] = str(bar.name)
                    position['profit'] = round(pnl, 2)
                    position['result'] = 'TP' if hit_tp else 'SL'
                    
                    capital += pnl
                    max_capital = max(max_capital, capital)
                    dd = (max_capital - capital) / max_capital * 100
                    max_drawdown = max(max_drawdown, dd)
                    
                    trades.append(position)
                    if position['signal'] == 'BUY':
                        buy_trades.append(position)
                    else:
                        sell_trades.append(position)
                    position = None
                    break
        
        # Nouveau signal
        if not position:
            analysis = analyze_signal(df_h4, df_m15, df_m5, idx, symbol)
            
            if analysis['signal'] != 'HOLD':
                # Entrée ADAPTATIVE: cherche un meilleur prix via LIMIT ou MARKET
                current_price = df_m15.iloc[idx]['close']
                adaptive_entry, order_type = calculate_adaptive_entry(
                    analysis['signal'], current_price, df_m15, df_m5, idx, symbol
                )
                
                # Simuler si le LIMIT est atteint dans les prochaines bougies
                if order_type == 'LIMIT':
                    limit_filled = False
                    # Chercher dans les 4 prochaines bougies M15 (1h)
                    for future_idx in range(idx + 1, min(idx + 5, len(df_m15))):
                        future_bar = df_m15.iloc[future_idx]
                        if analysis['signal'] == 'BUY' and future_bar['low'] <= adaptive_entry:
                            entry_price = adaptive_entry
                            limit_filled = True
                            break
                        elif analysis['signal'] == 'SELL' and future_bar['high'] >= adaptive_entry:
                            entry_price = adaptive_entry
                            limit_filled = True
                            break
                    
                    if not limit_filled:
                        # LIMIT non atteint, passer au MARKET
                        entry_price = df_m15.iloc[idx + 1]['open']
                        order_type = 'MARKET'
                else:
                    entry_price = df_m15.iloc[idx + 1]['open']
                
                sl, tp = calculate_sl_tp(analysis['signal'], entry_price, df_m15, idx, symbol)
                
                risk_amount = capital * RISK_PER_TRADE
                sl_distance = abs(entry_price - sl)
                size = risk_amount / (sl_distance / config['pip_size'] * config['pip_value'])
                size = min(size, 10)
                
                position = {
                    'symbol': symbol,
                    'signal': analysis['signal'],
                    'entry_time': df_m15.index[idx + 1],
                    'entry_price': entry_price,
                    'sl': sl,
                    'tp': tp,
                    'size': round(size, 2),
                    'score_bullish': analysis['score_bullish'],
                    'score_bearish': analysis['score_bearish'],
                    'entry_reasons': analysis['entry_reasons'],
                    'htf_analysis': analysis['htf_analysis']
                }
    
    # Stats
    wins = len([t for t in trades if t['profit'] > 0])
    total_profit = sum(t['profit'] for t in trades)
    win_rate = wins / len(trades) * 100 if trades else 0
    
    buy_wins = len([t for t in buy_trades if t['profit'] > 0])
    buy_profit = sum(t['profit'] for t in buy_trades)
    buy_wr = buy_wins / len(buy_trades) * 100 if buy_trades else 0
    
    sell_wins = len([t for t in sell_trades if t['profit'] > 0])
    sell_profit = sum(t['profit'] for t in sell_trades)
    sell_wr = sell_wins / len(sell_trades) * 100 if sell_trades else 0
    
    results = {
        'symbol': symbol,
        'name': config['name'],
        'period': f"{df_m15.index[0].strftime('%Y-%m-%d')} to {df_m15.index[-1].strftime('%Y-%m-%d')}",
        'total_trades': len(trades),
        'wins': wins,
        'win_rate': round(win_rate, 2),
        'total_profit': round(total_profit, 2),
        'final_capital': round(capital, 2),
        'max_drawdown': round(max_drawdown, 2),
        'buy_stats': {'trades': len(buy_trades), 'wins': buy_wins, 'profit': round(buy_profit, 2)},
        'sell_stats': {'trades': len(sell_trades), 'wins': sell_wins, 'profit': round(sell_profit, 2)},
        'trades': [{**t, 'entry_time': str(t['entry_time'])} for t in trades]
    }
    
    status = "OK" if total_profit > 0 else "LOSS"
    logger.info(f"\n  RESULTATS {symbol}:")
    logger.info(f"    Total: {len(trades)} trades | WR: {win_rate:.1f}% | P/L: ${total_profit:+,.2f} [{status}]")
    logger.info(f"    BUY:  {len(buy_trades):3} trades | P/L: ${buy_profit:+,.2f}")
    logger.info(f"    SELL: {len(sell_trades):3} trades | P/L: ${sell_profit:+,.2f}")
    logger.info(f"    Max DD: {max_drawdown:.1f}%")
    
    return results


def main():
    print("\n" + "="*70)
    print("BACKTEST FTMO_SMC_ICT_BEST - DONNEES MT5 FTMO")
    print("="*70)
    
    if not init_mt5():
        print("ERREUR: Impossible d'initialiser MT5")
        print("Assurez-vous que MetaTrader 5 est ouvert et connecté à FTMO")
        return
    
    # Vérifier compte
    account = mt5.account_info()
    if account:
        print(f"\nCompte: {account.login} | Serveur: {account.server}")
        print(f"Balance: ${account.balance:,.2f}")
    
    all_results = {}
    symbols = ['XAUUSD', 'EURJPY', 'GBPJPY', 'US100', 'US500', 'EURUSD', 'GBPUSD']
    
    for symbol in symbols:
        if symbol in SYMBOL_CONFIGS and SYMBOL_CONFIGS[symbol].get('enabled', False):
            try:
                results = run_backtest_symbol(symbol)
                all_results[symbol] = results
            except Exception as e:
                logger.error(f"Erreur {symbol}: {e}")
                import traceback
                traceback.print_exc()
    
    mt5.shutdown()
    
    # Sauvegarder
    output_file = f"MT5_FTMO_backtest_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    with open(output_file, 'w', encoding='utf-8') as f:
        json.dump(all_results, f, indent=2, ensure_ascii=False, default=str)
    
    logger.info(f"\n[OK] Resultats: {output_file}")
    
    # Résumé
    print("\n" + "="*80)
    print("RESUME GLOBAL - MT5 FTMO DATA")
    print("="*80)
    
    total_trades = 0
    total_wins = 0
    total_profit = 0
    
    for symbol in symbols:
        if symbol in all_results:
            res = all_results[symbol]
            if 'error' not in res and res.get('total_trades', 0) > 0:
                status = "OK" if res['total_profit'] > 0 else "!"
                print(f"   {symbol:8} ({res['name']:12}): {res['total_trades']:3} trades, WR={res['win_rate']:5.1f}%, P/L=${res['total_profit']:+10,.2f} {status}")
                total_trades += res['total_trades']
                total_wins += res['wins']
                total_profit += res['total_profit']
    
    overall_wr = total_wins / total_trades * 100 if total_trades > 0 else 0
    print(f"\n   {'TOTAL':8} {'':14}: {total_trades:3} trades, WR={overall_wr:5.1f}%, P/L=${total_profit:+10,.2f}")
    print(f"\n   Capital Initial: $100,000")
    print(f"   Capital Final:   ${100000 + total_profit:,.2f}")
    print(f"   Rendement:       {total_profit/1000:+.1f}%")


if __name__ == "__main__":
    main()

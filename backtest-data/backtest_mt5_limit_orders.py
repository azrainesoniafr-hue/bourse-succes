#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Backtest avec ORDRES LIMIT pour un meilleur timing d'entrée
"""
import sys
sys.path.insert(0, '..')
sys.stdout.reconfigure(encoding='utf-8')

import MetaTrader5 as mt5
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
import json
import logging

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

from FTMO_SMC_ICT_BEST import (
    SYMBOL_CONFIGS, calculate_indicators, analyze_signal,
    calculate_sl_tp, calculate_optimal_entry, check_m5_confirmation,
    INITIAL_CAPITAL, RISK_PER_TRADE, MIN_RR
)

FTMO_SYMBOLS = {
    'XAUUSD': 'XAUUSD', 'EURJPY': 'EURJPY', 'GBPJPY': 'GBPJPY',
    'US500': 'US500.cash', 'EURUSD': 'EURUSD', 'GBPUSD': 'GBPUSD'
}

def init_mt5():
    if not mt5.initialize():
        return False
    logger.info(f"MT5 initialized: {mt5.version()}")
    return True

def get_mt5_data(symbol: str, timeframe: int, bars: int) -> pd.DataFrame:
    ftmo_symbol = FTMO_SYMBOLS.get(symbol, symbol)
    rates = mt5.copy_rates_from_pos(ftmo_symbol, timeframe, 0, bars)
    if rates is None or len(rates) == 0:
        return pd.DataFrame()
    df = pd.DataFrame(rates)
    df['time'] = pd.to_datetime(df['time'], unit='s')
    df.set_index('time', inplace=True)
    df.rename(columns={'tick_volume': 'volume'}, inplace=True)
    return df[['open', 'high', 'low', 'close', 'volume']]

def run_backtest_limit(symbol: str) -> dict:
    """Backtest avec ordres LIMIT"""
    
    config = SYMBOL_CONFIGS.get(symbol)
    if not config or not config.get('enabled'):
        return {'symbol': symbol, 'enabled': False}
    
    logger.info(f"\n{'='*60}")
    logger.info(f"BACKTEST LIMIT {symbol} ({config['name']})")
    logger.info(f"{'='*60}")
    
    # Charger données
    df_h4 = get_mt5_data(symbol, mt5.TIMEFRAME_H4, 2000)
    df_m15 = get_mt5_data(symbol, mt5.TIMEFRAME_M15, 10000)
    df_m5 = get_mt5_data(symbol, mt5.TIMEFRAME_M5, 50000)
    
    if df_m5.empty:
        return {'symbol': symbol, 'error': 'No data'}
    
    logger.info(f"  H4: {len(df_h4)} | M15: {len(df_m15)} | M5: {len(df_m5)}")
    
    df_h4 = calculate_indicators(df_h4)
    df_m15 = calculate_indicators(df_m15)
    df_m5 = calculate_indicators(df_m5)
    
    capital = INITIAL_CAPITAL
    max_capital = INITIAL_CAPITAL
    max_drawdown = 0
    trades = []
    pending_order = None
    position = None
    
    for idx in range(50, len(df_m15) - 1):
        current_time = df_m15.index[idx]
        current_price = df_m15.iloc[idx]['close']
        
        # Vérifier si ordre LIMIT pending est touché
        if pending_order and not position:
            # Simuler sur M5 si le prix LIMIT est atteint
            m5_window = df_m5[(df_m5.index > pending_order['signal_time']) & 
                             (df_m5.index <= current_time)]
            
            order_filled = False
            fill_price = None
            fill_time = None
            
            for _, bar in m5_window.iterrows():
                if pending_order['signal'] == 'BUY':
                    if bar['low'] <= pending_order['limit_price']:
                        order_filled = True
                        fill_price = pending_order['limit_price']
                        fill_time = bar.name
                        break
                else:  # SELL
                    if bar['high'] >= pending_order['limit_price']:
                        order_filled = True
                        fill_price = pending_order['limit_price']
                        fill_time = bar.name
                        break
            
            if order_filled:
                # Recalculer SL/TP avec le prix d'entrée réel
                sl, tp = calculate_sl_tp(pending_order['signal'], fill_price, df_m15, idx, symbol)
                
                risk_amount = capital * RISK_PER_TRADE
                sl_distance = abs(fill_price - sl)
                size = risk_amount / (sl_distance / config['pip_size'] * config['pip_value'])
                size = min(size, 10)
                
                position = {
                    'symbol': symbol,
                    'signal': pending_order['signal'],
                    'entry_time': fill_time,
                    'entry_price': fill_price,
                    'sl': sl,
                    'tp': tp,
                    'size': round(size, 2),
                    'order_type': 'LIMIT',
                    'original_price': pending_order['market_price'],
                    'improvement_pips': round((pending_order['market_price'] - fill_price) / config['pip_size'], 1) if pending_order['signal'] == 'BUY' else round((fill_price - pending_order['market_price']) / config['pip_size'], 1)
                }
                pending_order = None
            
            # Expiration après 1h
            elif (current_time - pending_order['signal_time']).total_seconds() > 3600:
                pending_order = None
        
        # Gérer position ouverte
        if position:
            m5_window = df_m5[(df_m5.index > position['entry_time']) & (df_m5.index <= current_time)]
            
            for _, bar in m5_window.iterrows():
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
                    position = None
                    break
        
        # Nouveau signal si pas de position ni ordre pending
        if not position and not pending_order:
            analysis = analyze_signal(df_h4, df_m15, df_m5, idx, symbol)
            
            if analysis['signal'] != 'HOLD':
                market_price = df_m15.iloc[idx + 1]['open']
                
                # Calculer prix LIMIT optimal
                m5_recent = df_m5[df_m5.index <= current_time]
                if len(m5_recent) > 20:
                    limit_price, order_type = calculate_optimal_entry(
                        analysis['signal'], market_price, m5_recent, symbol
                    )
                    
                    pending_order = {
                        'signal': analysis['signal'],
                        'signal_time': current_time,
                        'market_price': market_price,
                        'limit_price': limit_price,
                        'score_bullish': analysis['score_bullish'],
                        'score_bearish': analysis['score_bearish']
                    }
    
    # Stats
    if not trades:
        return {'symbol': symbol, 'total_trades': 0}
    
    wins = len([t for t in trades if t['profit'] > 0])
    total_profit = sum(t['profit'] for t in trades)
    win_rate = wins / len(trades) * 100
    avg_improvement = np.mean([t.get('improvement_pips', 0) for t in trades])
    
    buy_trades = [t for t in trades if t['signal'] == 'BUY']
    sell_trades = [t for t in trades if t['signal'] == 'SELL']
    
    results = {
        'symbol': symbol,
        'name': config['name'],
        'total_trades': len(trades),
        'wins': wins,
        'win_rate': round(win_rate, 2),
        'total_profit': round(total_profit, 2),
        'max_drawdown': round(max_drawdown, 2),
        'avg_improvement_pips': round(avg_improvement, 1),
        'buy_profit': round(sum(t['profit'] for t in buy_trades), 2),
        'sell_profit': round(sum(t['profit'] for t in sell_trades), 2),
        'trades': [{**t, 'entry_time': str(t['entry_time'])} for t in trades]
    }
    
    status = "OK" if total_profit > 0 else "LOSS"
    logger.info(f"\n  RESULTATS {symbol} (LIMIT):")
    logger.info(f"    Total: {len(trades)} trades | WR: {win_rate:.1f}% | P/L: ${total_profit:+,.2f} [{status}]")
    logger.info(f"    Amélioration moyenne: {avg_improvement:.1f} pips")
    logger.info(f"    Max DD: {max_drawdown:.1f}%")
    
    return results

def main():
    print("\n" + "="*70)
    print("BACKTEST ORDRES LIMIT - TIMING OPTIMISE")
    print("="*70)
    
    if not init_mt5():
        return
    
    symbols = ['XAUUSD', 'EURJPY', 'GBPJPY', 'US500', 'EURUSD', 'GBPUSD']
    all_results = {}
    
    for symbol in symbols:
        if symbol in SYMBOL_CONFIGS and SYMBOL_CONFIGS[symbol].get('enabled'):
            results = run_backtest_limit(symbol)
            all_results[symbol] = results
    
    mt5.shutdown()
    
    # Sauvegarder
    output_file = f"MT5_LIMIT_backtest_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    with open(output_file, 'w', encoding='utf-8') as f:
        json.dump(all_results, f, indent=2, default=str)
    
    # Résumé
    print("\n" + "="*80)
    print("RESUME - ORDRES LIMIT vs MARKET")
    print("="*80)
    
    total_trades = 0
    total_profit = 0
    total_improvement = 0
    
    for symbol, res in all_results.items():
        if res.get('total_trades', 0) > 0:
            status = "OK" if res['total_profit'] > 0 else "!"
            print(f"   {symbol:8}: {res['total_trades']:3} trades, WR={res['win_rate']:5.1f}%, P/L=${res['total_profit']:+10,.2f} | Improv: {res['avg_improvement_pips']:+.1f} pips {status}")
            total_trades += res['total_trades']
            total_profit += res['total_profit']
            total_improvement += res['avg_improvement_pips'] * res['total_trades']
    
    if total_trades > 0:
        avg_improv = total_improvement / total_trades
        print(f"\n   TOTAL: {total_trades} trades, P/L=${total_profit:+,.2f}")
        print(f"   Amélioration moyenne: {avg_improv:+.1f} pips/trade")
        print(f"   Rendement: {total_profit/1000:+.1f}%")

if __name__ == "__main__":
    main()

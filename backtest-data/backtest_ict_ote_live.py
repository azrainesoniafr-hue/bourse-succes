"""
Backtest ICT OTE - Simulation précise comme en live
Utilise les mêmes fonctions que le trading live
"""
import sys
import os
import io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import MetaTrader5 as mt5
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
import json

# Import des fonctions de stratégie
from FTMO_SMC_ICT_BEST import (
    SYMBOL_CONFIGS, 
    analyze_signal, 
    check_m5_confirmation,
    calculate_sl_tp,
    calculate_adaptive_entry,
    calculate_indicators
)

# Configuration
SYMBOLS = ['XAUUSD', 'GBPJPY', 'EURUSD', 'USDJPY', 'GBPUSD']
INITIAL_CAPITAL = 10000
RISK_PER_TRADE = 0.01  # 1%
START_DATE = datetime(2024, 12, 1)
END_DATE = datetime(2024, 12, 28)

# Résultats
results = {
    'trades': [],
    'equity_curve': [INITIAL_CAPITAL],
    'by_symbol': {}
}

def init_mt5():
    """Initialise MT5"""
    if not mt5.initialize():
        print("❌ MT5 initialization failed")
        return False
    print("✅ MT5 initialized")
    return True

def get_historical_data(symbol: str, timeframe, start: datetime, end: datetime) -> pd.DataFrame:
    """Récupère les données historiques MT5 et prépare les indicateurs"""
    # Récupérer plus de données pour les indicateurs
    extended_start = start - timedelta(days=30)
    rates = mt5.copy_rates_range(symbol, timeframe, extended_start, end)
    if rates is None or len(rates) == 0:
        return pd.DataFrame()
    
    df = pd.DataFrame(rates)
    df['time'] = pd.to_datetime(df['time'], unit='s')
    df.set_index('time', inplace=True)
    
    # Utiliser calculate_indicators pour calculer tous les indicateurs
    df = calculate_indicators(df)
    
    # Filtrer sur la période demandée
    df = df[df.index >= start]
    
    return df

def simulate_trade_execution(symbol: str, signal: str, entry_price: float, 
                             sl: float, tp: float, df_m5: pd.DataFrame, 
                             entry_time: datetime, capital: float) -> dict:
    """
    Simule l'exécution d'un trade comme en live
    Parcourt les bougies M5 après l'entrée pour voir si SL ou TP touché
    """
    config = SYMBOL_CONFIGS.get(symbol, {})
    pip_value = config.get('pip_value', 10.0)
    
    # Calcul du lot size basé sur le risque
    sl_distance = abs(entry_price - sl)
    if sl_distance == 0:
        return None
    
    risk_amount = capital * RISK_PER_TRADE
    
    # Calcul simplifié du lot
    if 'JPY' in symbol:
        lot_size = risk_amount / (sl_distance * 100 * pip_value)
    elif symbol in ['XAUUSD', 'XAGUSD']:
        lot_size = risk_amount / (sl_distance * 100)
    else:
        lot_size = risk_amount / (sl_distance * 10000 * pip_value)
    
    lot_size = max(0.01, min(lot_size, 1.0))
    lot_size = round(lot_size, 2)
    
    # Filtrer les données après l'entrée
    mask = df_m5.index > entry_time
    future_candles = df_m5[mask]
    
    if len(future_candles) == 0:
        return None
    
    # Simuler bougie par bougie
    for idx, candle in future_candles.iterrows():
        if signal == 'BUY':
            # Vérifier SL d'abord (pire cas)
            if candle['low'] <= sl:
                pnl = -abs(entry_price - sl) * lot_size * 100
                return {
                    'symbol': symbol,
                    'signal': signal,
                    'entry_price': entry_price,
                    'exit_price': sl,
                    'sl': sl,
                    'tp': tp,
                    'lot_size': lot_size,
                    'pnl': pnl,
                    'result': 'SL',
                    'entry_time': entry_time,
                    'exit_time': idx,
                    'duration_minutes': (idx - entry_time).total_seconds() / 60
                }
            # Vérifier TP
            if candle['high'] >= tp:
                pnl = abs(tp - entry_price) * lot_size * 100
                return {
                    'symbol': symbol,
                    'signal': signal,
                    'entry_price': entry_price,
                    'exit_price': tp,
                    'sl': sl,
                    'tp': tp,
                    'lot_size': lot_size,
                    'pnl': pnl,
                    'result': 'TP',
                    'entry_time': entry_time,
                    'exit_time': idx,
                    'duration_minutes': (idx - entry_time).total_seconds() / 60
                }
        else:  # SELL
            # Vérifier SL d'abord
            if candle['high'] >= sl:
                pnl = -abs(sl - entry_price) * lot_size * 100
                return {
                    'symbol': symbol,
                    'signal': signal,
                    'entry_price': entry_price,
                    'exit_price': sl,
                    'sl': sl,
                    'tp': tp,
                    'lot_size': lot_size,
                    'pnl': pnl,
                    'result': 'SL',
                    'entry_time': entry_time,
                    'exit_time': idx,
                    'duration_minutes': (idx - entry_time).total_seconds() / 60
                }
            # Vérifier TP
            if candle['low'] <= tp:
                pnl = abs(entry_price - tp) * lot_size * 100
                return {
                    'symbol': symbol,
                    'signal': signal,
                    'entry_price': entry_price,
                    'exit_price': tp,
                    'sl': sl,
                    'tp': tp,
                    'lot_size': lot_size,
                    'pnl': pnl,
                    'result': 'TP',
                    'entry_time': entry_time,
                    'exit_time': idx,
                    'duration_minutes': (idx - entry_time).total_seconds() / 60
                }
    
    # Trade toujours ouvert à la fin
    return None

def run_backtest():
    """Exécute le backtest comme en live"""
    global results
    
    if not init_mt5():
        return
    
    capital = INITIAL_CAPITAL
    open_positions = {}  # Un trade par symbole max
    
    print(f"\n{'='*60}")
    print(f"BACKTEST ICT OTE - {START_DATE.date()} à {END_DATE.date()}")
    print(f"Capital initial: ${INITIAL_CAPITAL:,.0f}")
    print(f"Symboles: {', '.join(SYMBOLS)}")
    print(f"{'='*60}\n")
    
    for symbol in SYMBOLS:
        config = SYMBOL_CONFIGS.get(symbol)
        if not config or not config.get('enabled', False):
            print(f"[SKIP] {symbol}: disabled")
            continue
        
        print(f"\n[INFO] Processing {symbol}...")
        
        # Récupérer données H4, M15 et M5
        df_h4 = get_historical_data(symbol, mt5.TIMEFRAME_H4, START_DATE, END_DATE)
        df_m15 = get_historical_data(symbol, mt5.TIMEFRAME_M15, START_DATE, END_DATE)
        df_m5 = get_historical_data(symbol, mt5.TIMEFRAME_M5, START_DATE, END_DATE)
        
        if df_m15.empty or df_m5.empty or df_h4.empty:
            print(f"   [ERROR] No data for {symbol}")
            continue
        
        print(f"   H4: {len(df_h4)}, M15: {len(df_m15)}, M5: {len(df_m5)} bars")
        
        symbol_trades = []
        signals_count = 0
        confirmed_count = 0
        
        # Parcourir chaque bougie M15
        for i in range(50, len(df_m15)):
            current_time = df_m15.index[i]
            
            # Vérifier si position déjà ouverte
            if symbol in open_positions:
                continue
            
            # Analyser le signal (comme en live) - avec H4, M15, M5
            try:
                analysis = analyze_signal(df_h4, df_m15, df_m5, i, symbol)
            except Exception as e:
                continue
            
            signal = analysis.get('signal', 'HOLD')
            if signal == 'HOLD':
                continue
            
            signals_count += 1
            
            # Vérifier confirmation M5 (ICT OTE)
            if not check_m5_confirmation(signal, df_m5, current_time):
                continue
            
            confirmed_count += 1
            
            # Calculer entrée, SL, TP
            current_price = df_m15.iloc[i]['close']
            entry_price, entry_type = calculate_adaptive_entry(
                signal, current_price, df_m15, df_m5, i, symbol
            )
            
            sl, tp = calculate_sl_tp(signal, entry_price, df_m15, i, symbol)
            
            # Valider RR minimum
            sl_dist = abs(entry_price - sl)
            tp_dist = abs(tp - entry_price)
            if sl_dist == 0 or tp_dist / sl_dist < 1.5:
                continue
            
            # Simuler le trade
            trade = simulate_trade_execution(
                symbol, signal, entry_price, sl, tp, 
                df_m5, current_time, capital
            )
            
            if trade:
                capital += trade['pnl']
                results['equity_curve'].append(capital)
                results['trades'].append(trade)
                symbol_trades.append(trade)
                
                result_icon = "[WIN]" if trade['result'] == 'TP' else "[LOSS]"
                print(f"   {result_icon} {trade['signal']} @ {trade['entry_price']:.5f} -> {trade['result']} | PnL: ${trade['pnl']:.2f}")
        
        print(f"   Signals: {signals_count}, Confirmed: {confirmed_count}, Trades: {len(symbol_trades)}")
        
        # Stats par symbole
        if symbol_trades:
            wins = len([t for t in symbol_trades if t['result'] == 'TP'])
            losses = len([t for t in symbol_trades if t['result'] == 'SL'])
            total_pnl = sum(t['pnl'] for t in symbol_trades)
            
            results['by_symbol'][symbol] = {
                'trades': len(symbol_trades),
                'wins': wins,
                'losses': losses,
                'win_rate': wins / len(symbol_trades) * 100 if symbol_trades else 0,
                'pnl': total_pnl
            }
    
    mt5.shutdown()
    
    # Afficher résultats
    print_results(capital)
    save_results()

def print_results(final_capital: float):
    """Affiche les résultats du backtest"""
    trades = results['trades']
    
    print(f"\n{'='*60}")
    print("RÉSULTATS DU BACKTEST ICT OTE")
    print(f"{'='*60}")
    
    if not trades:
        print("❌ Aucun trade exécuté")
        return
    
    wins = len([t for t in trades if t['result'] == 'TP'])
    losses = len([t for t in trades if t['result'] == 'SL'])
    total_pnl = sum(t['pnl'] for t in trades)
    win_rate = wins / len(trades) * 100 if trades else 0
    
    # Profit factor
    gross_profit = sum(t['pnl'] for t in trades if t['pnl'] > 0)
    gross_loss = abs(sum(t['pnl'] for t in trades if t['pnl'] < 0))
    profit_factor = gross_profit / gross_loss if gross_loss > 0 else float('inf')
    
    # Avg trade
    avg_win = gross_profit / wins if wins > 0 else 0
    avg_loss = gross_loss / losses if losses > 0 else 0
    
    # Max drawdown
    equity = results['equity_curve']
    peak = equity[0]
    max_dd = 0
    for e in equity:
        if e > peak:
            peak = e
        dd = (peak - e) / peak * 100
        if dd > max_dd:
            max_dd = dd
    
    print(f"\n📈 PERFORMANCE GLOBALE:")
    print(f"   Capital initial:  ${INITIAL_CAPITAL:,.2f}")
    print(f"   Capital final:    ${final_capital:,.2f}")
    print(f"   PnL total:        ${total_pnl:,.2f} ({total_pnl/INITIAL_CAPITAL*100:.1f}%)")
    print(f"   Max Drawdown:     {max_dd:.1f}%")
    
    print(f"\n📊 STATISTIQUES:")
    print(f"   Trades total:     {len(trades)}")
    print(f"   Gagnants:         {wins} ({win_rate:.1f}%)")
    print(f"   Perdants:         {losses}")
    print(f"   Profit Factor:    {profit_factor:.2f}")
    print(f"   Gain moyen:       ${avg_win:.2f}")
    print(f"   Perte moyenne:    ${avg_loss:.2f}")
    
    print(f"\n📋 PAR SYMBOLE:")
    for sym, stats in results['by_symbol'].items():
        emoji = "🟢" if stats['pnl'] > 0 else "🔴"
        print(f"   {emoji} {sym}: {stats['trades']} trades, WR={stats['win_rate']:.0f}%, PnL=${stats['pnl']:.2f}")
    
    print(f"\n{'='*60}")

def save_results():
    """Sauvegarde les résultats"""
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    filename = f"ICT_OTE_backtest_{timestamp}.json"
    filepath = os.path.join(os.path.dirname(__file__), filename)
    
    # Convertir datetime en string pour JSON
    trades_json = []
    for t in results['trades']:
        t_copy = t.copy()
        t_copy['entry_time'] = str(t_copy['entry_time'])
        t_copy['exit_time'] = str(t_copy['exit_time'])
        trades_json.append(t_copy)
    
    output = {
        'config': {
            'symbols': SYMBOLS,
            'start_date': str(START_DATE),
            'end_date': str(END_DATE),
            'initial_capital': INITIAL_CAPITAL,
            'strategy': 'ICT_OTE'
        },
        'trades': trades_json,
        'by_symbol': results['by_symbol'],
        'equity_curve': results['equity_curve']
    }
    
    with open(filepath, 'w') as f:
        json.dump(output, f, indent=2)
    
    print(f"\n💾 Résultats sauvegardés: {filename}")

if __name__ == '__main__':
    run_backtest()

#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Backtest SMC_ICT_BEST - 6 Symboles sur 6 Mois (Juillet-Decembre 2025)
======================================================================
"""
import os
import sys

if sys.platform == 'win32':
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')

import zipfile
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple
import json

# Ajouter le backend au path
SCRIPT_DIR = Path(__file__).parent
BACKEND_DIR = SCRIPT_DIR.parent / "backend"
sys.path.insert(0, str(BACKEND_DIR))

from smc_ict_best_strategy import SMC_ICT_BestStrategy

# ============== CONFIGURATION FTMO ==============
SYMBOLS = ["EURUSD", "GBPUSD", "EURJPY", "XAUUSD", "USDJPY", "GBPJPY"]
INITIAL_CAPITAL = 100000
RISK_PERCENT = 1.0          # 1% risque par trade (FTMO)
MAX_DAILY_DD_PCT = 0.5      # 0.5% drawdown max par jour (FTMO)
MAX_TOTAL_DD_PCT = 5.0      # 5% drawdown total max (FTMO)
MAX_TRADES_PER_SYMBOL = 1   # 1 trade max par symbole (FTMO)
MIN_BARS_BETWEEN_TRADES = 16  # Minimum 4h entre trades (16 x M15)
START_MONTH = 7   # Juillet
END_MONTH = 12    # Decembre
YEAR = 2025

# Desactiver les logs verbeux pour accelerer
import logging
logging.getLogger('smc_ict_best_strategy').setLevel(logging.WARNING)

SYMBOL_CONFIG = {
    "EURUSD": {"point": 0.00001, "pip_value": 10.0, "spread": 1.0, "digits": 5},
    "EURJPY": {"point": 0.001, "pip_value": 9.0, "spread": 1.5, "digits": 3},
    "GBPUSD": {"point": 0.00001, "pip_value": 10.0, "spread": 1.5, "digits": 5},
    "GBPJPY": {"point": 0.001, "pip_value": 9.0, "spread": 2.0, "digits": 3},
    "USDJPY": {"point": 0.001, "pip_value": 9.0, "spread": 1.0, "digits": 3},
    "XAUUSD": {"point": 0.01, "pip_value": 1.0, "spread": 30.0, "digits": 2},
}

def load_histdata_zip(zip_path: Path) -> Optional[pd.DataFrame]:
    """Charge un fichier HISTDATA zip"""
    try:
        with zipfile.ZipFile(zip_path, 'r') as z:
            csv_files = [f for f in z.namelist() if f.endswith('.csv') or f.endswith('.txt')]
            if not csv_files:
                return None
            
            with z.open(csv_files[0]) as f:
                content = f.read().decode('utf-8')
                lines = content.strip().split('\n')
                
                data = []
                for line in lines:
                    parts = line.split(';') if ';' in line else line.split(',')
                    if len(parts) >= 5:
                        try:
                            dt_str = parts[0].strip()
                            if ' ' in dt_str:
                                dt = datetime.strptime(dt_str, '%Y%m%d %H%M%S')
                            else:
                                dt = datetime.strptime(dt_str, '%Y%m%d%H%M%S')
                            
                            data.append({
                                'time': dt,
                                'open': float(parts[1]),
                                'high': float(parts[2]),
                                'low': float(parts[3]),
                                'close': float(parts[4]),
                                'tick_volume': float(parts[5]) if len(parts) > 5 else 100
                            })
                        except:
                            continue
                
                if data:
                    return pd.DataFrame(data).sort_values('time').reset_index(drop=True)
    except Exception as e:
        print(f"Erreur: {e}")
    return None

def load_symbol_data(symbol: str, months: List[int], year: int) -> Optional[pd.DataFrame]:
    """Charge les donnees d'un symbole pour plusieurs mois"""
    all_data = []
    
    for month in months:
        zip_name = f"HISTDATA_COM_ASCII_{symbol}_M1{year}{month:02d}.zip"
        zip_path = SCRIPT_DIR / symbol / zip_name
        
        if zip_path.exists():
            df = load_histdata_zip(zip_path)
            if df is not None:
                all_data.append(df)
                print(f"  [OK] {zip_name}: {len(df)} barres M1")
        else:
            print(f"  [!!] {zip_name} non trouve")
    
    if all_data:
        return pd.concat(all_data, ignore_index=True).sort_values('time').reset_index(drop=True)
    return None

def resample_to_timeframe(df_m1: pd.DataFrame, tf: str) -> pd.DataFrame:
    """Resample M1 vers timeframe superieur"""
    df = df_m1.copy()
    df.set_index('time', inplace=True)
    
    tf_map = {'M5': '5T', 'M15': '15T', 'H1': '1H', 'H4': '4H'}
    
    resampled = df.resample(tf_map[tf]).agg({
        'open': 'first', 'high': 'max', 'low': 'min', 
        'close': 'last', 'tick_volume': 'sum'
    }).dropna()
    
    return resampled.reset_index()

def calculate_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """Calcule les indicateurs SMC/ICT"""
    n = len(df)
    
    # MA
    df['ma_fast'] = df['close'].rolling(9).mean()
    df['ma_slow'] = df['close'].rolling(21).mean()
    
    # ATR
    tr = pd.DataFrame()
    tr['hl'] = df['high'] - df['low']
    tr['hc'] = abs(df['high'] - df['close'].shift(1))
    tr['lc'] = abs(df['low'] - df['close'].shift(1))
    df['atr'] = tr.max(axis=1).rolling(14).mean()
    
    # FVG
    df['fvg_bullish_upper'] = 0.0
    df['fvg_bullish_lower'] = 0.0
    df['fvg_bearish_upper'] = 0.0
    df['fvg_bearish_lower'] = 0.0
    
    last_bull_u, last_bull_l = 0.0, 0.0
    last_bear_u, last_bear_l = 0.0, 0.0
    
    for i in range(2, n):
        if df.iloc[i]['low'] > df.iloc[i-2]['high']:
            last_bull_l = df.iloc[i-2]['high']
            last_bull_u = df.iloc[i]['low']
        if df.iloc[i]['high'] < df.iloc[i-2]['low']:
            last_bear_u = df.iloc[i-2]['low']
            last_bear_l = df.iloc[i]['high']
        
        df.iloc[i, df.columns.get_loc('fvg_bullish_upper')] = last_bull_u
        df.iloc[i, df.columns.get_loc('fvg_bullish_lower')] = last_bull_l
        df.iloc[i, df.columns.get_loc('fvg_bearish_upper')] = last_bear_u
        df.iloc[i, df.columns.get_loc('fvg_bearish_lower')] = last_bear_l
    
    # OB
    df['ob_bullish_upper'] = 0.0
    df['ob_bullish_lower'] = 0.0
    df['ob_bearish_upper'] = 0.0
    df['ob_bearish_lower'] = 0.0
    
    last_ob_bu, last_ob_bl = 0.0, 0.0
    last_ob_beu, last_ob_bel = 0.0, 0.0
    
    for i in range(20, n):
        for j in range(i-1, max(i-20, 0), -1):
            if df.iloc[j]['close'] < df.iloc[j]['open']:
                if j < i-1 and df.iloc[j+1]['close'] > df.iloc[j+1]['open']:
                    if df.iloc[i]['close'] > df.iloc[j]['high'] * 1.0003:
                        last_ob_bl = df.iloc[j]['low']
                        last_ob_bu = df.iloc[j]['high']
                        break
        
        for j in range(i-1, max(i-20, 0), -1):
            if df.iloc[j]['close'] > df.iloc[j]['open']:
                if j < i-1 and df.iloc[j+1]['close'] < df.iloc[j+1]['open']:
                    if df.iloc[i]['close'] < df.iloc[j]['low'] * 0.9997:
                        last_ob_beu = df.iloc[j]['high']
                        last_ob_bel = df.iloc[j]['low']
                        break
        
        df.iloc[i, df.columns.get_loc('ob_bullish_upper')] = last_ob_bu
        df.iloc[i, df.columns.get_loc('ob_bullish_lower')] = last_ob_bl
        df.iloc[i, df.columns.get_loc('ob_bearish_upper')] = last_ob_beu
        df.iloc[i, df.columns.get_loc('ob_bearish_lower')] = last_ob_bel
    
    # Liquidity
    df['liquidity_bullish'] = df['low'].rolling(50).min()
    df['liquidity_bearish'] = df['high'].rolling(50).max()
    
    # BOS/CHoCH
    df['bos'] = 0.0
    df['choch'] = 0.0
    
    trend = 0
    last_sh, last_sl = 0.0, float('inf')
    last_bos_sig, last_bos_bar = 0.0, -100
    last_choch_sig, last_choch_bar = 0.0, -100
    
    for i in range(6, n):
        ch, cl = df.iloc[i]['high'], df.iloc[i]['low']
        wh = df.iloc[max(0,i-3):i+1]['high'].max()
        wl = df.iloc[max(0,i-3):i+1]['low'].min()
        
        if ch >= wh * 0.9998 and last_sh > 0:
            if ch > last_sh * 1.0001:
                if trend >= 0:
                    last_bos_sig, last_bos_bar = 1.0, i
                else:
                    last_choch_sig, last_choch_bar = 1.0, i
                trend = 1
            last_sh = ch
        
        if cl <= wl * 1.0002 and last_sl < float('inf'):
            if cl < last_sl * 0.9999:
                if trend <= 0:
                    last_bos_sig, last_bos_bar = -1.0, i
                else:
                    last_choch_sig, last_choch_bar = -1.0, i
                trend = -1
            last_sl = cl
        
        df.iloc[i, df.columns.get_loc('bos')] = last_bos_sig if i - last_bos_bar <= 10 else 0.0
        df.iloc[i, df.columns.get_loc('choch')] = last_choch_sig if i - last_choch_bar <= 10 else 0.0
    
    return df

def run_backtest(symbol: str, df_m15: pd.DataFrame, df_h4: pd.DataFrame, df_m5: pd.DataFrame,
                 strategy: SMC_ICT_BestStrategy, config: dict) -> Dict:
    """Execute le backtest pour un symbole avec regles FTMO strictes"""
    
    capital = INITIAL_CAPITAL
    peak_capital = INITIAL_CAPITAL
    daily_start_capital = INITIAL_CAPITAL
    current_day = None
    trades = []
    position = None
    daily_dd_breached = False
    total_dd_breached = False
    last_trade_bar = -100  # Pour cooldown entre trades
    
    point = config['point']
    pip_value = config['pip_value']
    spread = config['spread']
    
    print(f"\n  Analyse de {len(df_m15)} barres M15 (FTMO mode strict)...")
    
    for i in range(100, len(df_m15) - 1):
        current_time = df_m15.iloc[i]['time']
        current_price = df_m15.iloc[i]['close']
        
        # Reset daily DD check chaque jour
        trade_day = current_time.date() if hasattr(current_time, 'date') else None
        if trade_day and trade_day != current_day:
            current_day = trade_day
            daily_start_capital = capital
            daily_dd_breached = False
        
        # Verifier drawdown total (5% max)
        total_dd = (peak_capital - capital) / INITIAL_CAPITAL * 100
        if total_dd >= MAX_TOTAL_DD_PCT:
            if not total_dd_breached:
                print(f"  [FTMO] DD Total {total_dd:.2f}% >= {MAX_TOTAL_DD_PCT}% - STOP")
                total_dd_breached = True
            break
        
        # Verifier drawdown journalier (0.5% max)
        daily_dd = (daily_start_capital - capital) / INITIAL_CAPITAL * 100
        if daily_dd >= MAX_DAILY_DD_PCT:
            daily_dd_breached = True
            continue  # Pas de nouveau trade aujourd'hui
        
        # Trouver indices H4 et M5 correspondants
        h4_mask = df_h4['time'] <= current_time
        m5_mask = df_m5['time'] <= current_time
        
        if h4_mask.sum() < 20 or m5_mask.sum() < 50:
            continue
        
        h4_idx = h4_mask.sum() - 1
        m5_idx = m5_mask.sum() - 1
        
        # Gerer position existante (FTMO: 1 seul trade par symbole)
        if position is not None:
            high = df_m15.iloc[i]['high']
            low = df_m15.iloc[i]['low']
            
            if position['type'] == 'BUY':
                if low <= position['sl']:
                    pnl = (position['sl'] - position['entry']) / point * pip_value * position['lots']
                    capital += pnl
                    trades.append({**position, 'exit_price': position['sl'], 'pnl': pnl, 
                                   'exit_time': current_time, 'exit_reason': 'SL'})
                    position = None
                elif high >= position['tp']:
                    pnl = (position['tp'] - position['entry']) / point * pip_value * position['lots']
                    capital += pnl
                    trades.append({**position, 'exit_price': position['tp'], 'pnl': pnl,
                                   'exit_time': current_time, 'exit_reason': 'TP'})
                    position = None
            else:
                if high >= position['sl']:
                    pnl = (position['entry'] - position['sl']) / point * pip_value * position['lots']
                    capital += pnl
                    trades.append({**position, 'exit_price': position['sl'], 'pnl': pnl,
                                   'exit_time': current_time, 'exit_reason': 'SL'})
                    position = None
                elif low <= position['tp']:
                    pnl = (position['entry'] - position['tp']) / point * pip_value * position['lots']
                    capital += pnl
                    trades.append({**position, 'exit_price': position['tp'], 'pnl': pnl,
                                   'exit_time': current_time, 'exit_reason': 'TP'})
                    position = None
            
            # Update peak capital
            if capital > peak_capital:
                peak_capital = capital
            continue
        
        # FTMO: pas de nouveau trade si DD journalier atteint
        if daily_dd_breached:
            continue
        
        # Cooldown: attendre MIN_BARS_BETWEEN_TRADES avant nouveau trade
        if i - last_trade_bar < MIN_BARS_BETWEEN_TRADES:
            continue
        
        # Obtenir signal
        try:
            signal, confidence, details = strategy.get_signal(
                df_m15=df_m15,
                index_m15=i,
                indicators_m15={},
                symbol=symbol,
                df_h4=df_h4.iloc[max(0,h4_idx-30):h4_idx+1].reset_index(drop=True),
                df_m5=df_m5.iloc[max(0,m5_idx-60):m5_idx+1].reset_index(drop=True)
            )
        except:
            continue
        
        if signal not in ['BUY', 'SELL']:
            continue
        
        # Calculer SL/TP avec RR 1:2
        atr = df_m15.iloc[i].get('atr', 0)
        if pd.isna(atr) or atr <= 0:
            atr = current_price * 0.001
        
        if signal == 'BUY':
            entry = current_price + spread * point
            sl = entry - atr * 1.5
            tp = entry + atr * 3.0  # RR 1:2
        else:
            entry = current_price - spread * point
            sl = entry + atr * 1.5
            tp = entry - atr * 3.0  # RR 1:2
        
        # FTMO: Risk 1% par trade
        sl_distance = abs(entry - sl)
        risk_amount = capital * (RISK_PERCENT / 100)
        lots = risk_amount / (sl_distance / point * pip_value)
        lots = max(0.01, min(lots, 10.0))
        
        # Extraire les raisons du trade
        reasons = details.get('reasons', [])
        reason_summary = []
        for r in reasons[:5]:  # Top 5 raisons
            if 'FVG' in r or 'Fair Value' in r:
                reason_summary.append('FVG')
            elif 'Order Block' in r or 'OB' in r:
                reason_summary.append('OB')
            elif 'Liquidity' in r or 'Sweep' in r:
                reason_summary.append('LIQ_SWEEP')
            elif 'BOS' in r:
                reason_summary.append('BOS')
            elif 'CHoCH' in r:
                reason_summary.append('CHoCH')
            elif 'Silver Bullet' in r:
                reason_summary.append('SILVER_BULLET')
            elif 'Displacement' in r:
                reason_summary.append('DISPLACEMENT')
            elif 'OTE' in r:
                reason_summary.append('OTE')
            elif 'EQH' in r or 'EQL' in r:
                reason_summary.append('EQH/EQL')
            elif 'Mitigation' in r:
                reason_summary.append('MITIGATION')
            elif 'PO3' in r or 'MANIPULATION' in r:
                reason_summary.append('PO3')
        
        reason_str = '+'.join(list(set(reason_summary))) if reason_summary else 'CONFLUENCE'
        
        position = {
            'symbol': symbol,
            'type': signal,
            'entry': entry,
            'sl': sl,
            'tp': tp,
            'lots': lots,
            'entry_time': current_time,
            'score': details.get('bullish_score', 0) if signal == 'BUY' else details.get('bearish_score', 0),
            'confidence': confidence,
            'reason': reason_str,
            'full_reasons': reasons[:5]
        }
        
        print(f"  [{current_time}] {signal} @ {entry:.5f} | Raison: {reason_str}")
        last_trade_bar = i  # Marquer le moment du trade pour cooldown
    
    # Stats
    wins = [t for t in trades if t['pnl'] > 0]
    losses = [t for t in trades if t['pnl'] <= 0]
    
    total_pnl = sum(t['pnl'] for t in trades)
    win_rate = len(wins) / len(trades) * 100 if trades else 0
    avg_win = np.mean([t['pnl'] for t in wins]) if wins else 0
    avg_loss = abs(np.mean([t['pnl'] for t in losses])) if losses else 0
    profit_factor = (sum(t['pnl'] for t in wins) / abs(sum(t['pnl'] for t in losses))) if losses and sum(t['pnl'] for t in losses) != 0 else 0
    
    return {
        'symbol': symbol,
        'trades': len(trades),
        'wins': len(wins),
        'losses': len(losses),
        'win_rate': win_rate,
        'total_pnl': total_pnl,
        'avg_win': avg_win,
        'avg_loss': avg_loss,
        'profit_factor': profit_factor,
        'final_capital': capital,
        'return_pct': (capital - INITIAL_CAPITAL) / INITIAL_CAPITAL * 100,
        'trade_list': trades
    }

def main():
    print("=" * 80)
    print("BACKTEST SMC_ICT_BEST - 6 SYMBOLES - JUILLET-DECEMBRE 2025")
    print("=" * 80)
    print(f"Capital initial: ${INITIAL_CAPITAL:,.0f}")
    print(f"Risque par trade: {RISK_PERCENT}%")
    print(f"Periode: {YEAR}/{START_MONTH:02d} - {YEAR}/{END_MONTH:02d}")
    print("=" * 80)
    
    strategy = SMC_ICT_BestStrategy()
    months = list(range(START_MONTH, END_MONTH + 1))
    
    all_results = []
    all_trades = []
    
    for symbol in SYMBOLS:
        print(f"\n{'='*60}")
        print(f"[{symbol}] Chargement des donnees...")
        print("=" * 60)
        
        df_m1 = load_symbol_data(symbol, months, YEAR)
        if df_m1 is None or len(df_m1) < 1000:
            print(f"  [ERREUR] Donnees insuffisantes pour {symbol}")
            continue
        
        print(f"\n  Total M1: {len(df_m1)} barres")
        print(f"  Periode: {df_m1.iloc[0]['time']} -> {df_m1.iloc[-1]['time']}")
        
        print(f"\n  Resampling et calcul indicateurs...")
        df_m15 = calculate_indicators(resample_to_timeframe(df_m1, 'M15'))
        df_h4 = calculate_indicators(resample_to_timeframe(df_m1, 'H4'))
        df_m5 = calculate_indicators(resample_to_timeframe(df_m1, 'M5'))
        
        print(f"  M15: {len(df_m15)} | H4: {len(df_h4)} | M5: {len(df_m5)}")
        
        print(f"\n  Execution du backtest...")
        result = run_backtest(symbol, df_m15, df_h4, df_m5, strategy, SYMBOL_CONFIG[symbol])
        all_results.append(result)
        all_trades.extend(result['trade_list'])
        
        print(f"\n  [RESULTATS {symbol}]")
        print(f"  Trades: {result['trades']} | Wins: {result['wins']} | Losses: {result['losses']}")
        print(f"  Win Rate: {result['win_rate']:.1f}%")
        print(f"  P&L Total: ${result['total_pnl']:,.2f}")
        print(f"  Profit Factor: {result['profit_factor']:.2f}")
        print(f"  Retour: {result['return_pct']:+.2f}%")
    
    # Resume global
    print("\n" + "=" * 80)
    print("RESUME GLOBAL - TOUS LES SYMBOLES")
    print("=" * 80)
    
    total_trades = sum(r['trades'] for r in all_results)
    total_wins = sum(r['wins'] for r in all_results)
    total_pnl = sum(r['total_pnl'] for r in all_results)
    
    print(f"\n{'Symbole':<10} {'Trades':<8} {'Wins':<8} {'Win%':<10} {'P&L':<15} {'PF':<8} {'Return%':<10}")
    print("-" * 80)
    
    for r in all_results:
        print(f"{r['symbol']:<10} {r['trades']:<8} {r['wins']:<8} {r['win_rate']:<10.1f} ${r['total_pnl']:<14,.2f} {r['profit_factor']:<8.2f} {r['return_pct']:+.2f}%")
    
    print("-" * 80)
    global_wr = total_wins / total_trades * 100 if total_trades > 0 else 0
    print(f"{'TOTAL':<10} {total_trades:<8} {total_wins:<8} {global_wr:<10.1f} ${total_pnl:<14,.2f}")
    
    final_capital = INITIAL_CAPITAL + total_pnl
    print(f"\nCapital Final: ${final_capital:,.2f}")
    print(f"Retour Global: {(final_capital - INITIAL_CAPITAL) / INITIAL_CAPITAL * 100:+.2f}%")
    
    # Sauvegarder
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_file = SCRIPT_DIR / f"SMC_BEST_backtest_6months_{timestamp}.json"
    
    with open(output_file, 'w') as f:
        json.dump({
            'config': {
                'symbols': SYMBOLS,
                'period': f"{YEAR}/{START_MONTH:02d}-{YEAR}/{END_MONTH:02d}",
                'initial_capital': INITIAL_CAPITAL,
                'risk_percent': RISK_PERCENT,
                'max_daily_dd_pct': MAX_DAILY_DD_PCT,
                'max_total_dd_pct': MAX_TOTAL_DD_PCT,
                'min_bars_between_trades': MIN_BARS_BETWEEN_TRADES
            },
            'results': all_results,  # Inclut trade_list avec raisons
            'all_trades': all_trades,  # Liste complete de tous les trades
            'summary': {
                'total_trades': total_trades,
                'total_wins': total_wins,
                'global_win_rate': global_wr,
                'total_pnl': total_pnl,
                'final_capital': final_capital,
                'return_pct': (final_capital - INITIAL_CAPITAL) / INITIAL_CAPITAL * 100
            }
        }, f, indent=2, default=str)
    
    print(f"\nResultats sauvegardes: {output_file}")
    print("=" * 80)

if __name__ == "__main__":
    main()

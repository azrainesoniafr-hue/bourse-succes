#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Backtest SMC/ICT BEST Strategy - US Indices (US30, US100, US500)
Adapté du backtest principal pour les données CSV des indices US
"""

import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Tuple, Optional
import json
import logging

# Configuration du logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# ============== CONFIGURATION ==============
SCRIPT_DIR = Path(__file__).parent

# Symboles US Indices
US_SYMBOLS = {
    'US30': {
        'file': 'US30/USA30.IDX-USD_Minute_2025-06-24_UTC.csv',
        'pip_value': 1.0,  # $1 par point
        'pip_size': 1.0,
        'spread': 2.0,
        'name': 'Dow Jones'
    },
    'US100': {
        'file': 'US100/USATECH.IDX-USD_Minute_2025-06-24_UTC.csv',
        'pip_value': 1.0,
        'pip_size': 1.0,
        'spread': 1.5,
        'name': 'Nasdaq'
    },
    'US500': {
        'file': 'US500/USA500.IDX-USD_Minute_2025-06-24_UTC.csv',
        'pip_value': 1.0,
        'pip_size': 0.1,
        'spread': 0.5,
        'name': 'S&P 500'
    }
}

INITIAL_CAPITAL = 100000
RISK_PER_TRADE = 0.01  # 1%
MIN_RR = 2.5

# Filtres optimisés (depuis l'analyse des forex)
TOXIC_HOURS = [6, 7, 8, 9, 16, 19, 20, 22]
PREMIUM_HOURS = [1, 5, 13, 17, 23]
BLOCKED_DAYS = [6]  # Dimanche
MIN_SCORE = 17
BAD_SCORES = [23]


def load_us_data(symbol: str) -> pd.DataFrame:
    """Charge les données CSV des indices US"""
    config = US_SYMBOLS[symbol]
    filepath = SCRIPT_DIR / config['file']
    
    logger.info(f"Chargement de {symbol} ({config['name']})...")
    
    df = pd.read_csv(filepath)
    
    # Parser la date au format "24.06.2025 00:00:00.000 UTC"
    df['datetime'] = pd.to_datetime(df['UTC'], format='%d.%m.%Y %H:%M:%S.%f UTC')
    df.set_index('datetime', inplace=True)
    
    # Renommer les colonnes en minuscules
    df.columns = [c.lower() for c in df.columns]
    df = df.rename(columns={'open': 'open', 'high': 'high', 'low': 'low', 'close': 'close', 'volume': 'volume'})
    
    # Garder seulement OHLCV
    df = df[['open', 'high', 'low', 'close', 'volume']]
    
    logger.info(f"  ✅ {len(df)} barres M1: {df.index[0]} → {df.index[-1]}")
    
    return df


def resample_timeframe(df_m1: pd.DataFrame, timeframe: str) -> pd.DataFrame:
    """Resample M1 vers H4, M15, M5"""
    tf_map = {'H4': '4H', 'M15': '15T', 'M5': '5T'}
    
    df = df_m1.resample(tf_map[timeframe]).agg({
        'open': 'first',
        'high': 'max',
        'low': 'min',
        'close': 'last',
        'volume': 'sum'
    }).dropna()
    
    return df


def calculate_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """Calcule les indicateurs SMC/ICT"""
    df = df.copy()
    
    # Moving Averages
    df['ma_fast'] = df['close'].rolling(window=20).mean()
    df['ma_slow'] = df['close'].rolling(window=50).mean()
    
    # ATR
    high_low = df['high'] - df['low']
    high_close = abs(df['high'] - df['close'].shift())
    low_close = abs(df['low'] - df['close'].shift())
    tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
    df['atr'] = tr.rolling(window=14).mean()
    
    # Swing High/Low
    df['swing_high'] = df['high'].rolling(window=5, center=True).max()
    df['swing_low'] = df['low'].rolling(window=5, center=True).min()
    
    # Order Blocks (simplifiés)
    df['ob_bullish'] = None
    df['ob_bearish'] = None
    
    for i in range(3, len(df)):
        # Bullish OB: forte baisse suivie de hausse
        if (df['close'].iloc[i-2] < df['open'].iloc[i-2] and  # Bougie baissière
            df['close'].iloc[i-1] > df['open'].iloc[i-1] and  # Bougie haussière
            df['close'].iloc[i] > df['high'].iloc[i-2]):  # Cassure
            df.loc[df.index[i], 'ob_bullish'] = df['low'].iloc[i-2]
        
        # Bearish OB: forte hausse suivie de baisse
        if (df['close'].iloc[i-2] > df['open'].iloc[i-2] and  # Bougie haussière
            df['close'].iloc[i-1] < df['open'].iloc[i-1] and  # Bougie baissière
            df['close'].iloc[i] < df['low'].iloc[i-2]):  # Cassure
            df.loc[df.index[i], 'ob_bearish'] = df['high'].iloc[i-2]
    
    # FVG (Fair Value Gaps)
    df['fvg_bullish'] = None
    df['fvg_bearish'] = None
    
    for i in range(2, len(df)):
        # Bullish FVG
        if df['low'].iloc[i] > df['high'].iloc[i-2]:
            df.loc[df.index[i], 'fvg_bullish'] = (df['low'].iloc[i] + df['high'].iloc[i-2]) / 2
        # Bearish FVG
        if df['high'].iloc[i] < df['low'].iloc[i-2]:
            df.loc[df.index[i], 'fvg_bearish'] = (df['high'].iloc[i] + df['low'].iloc[i-2]) / 2
    
    # Liquidity zones
    df['liq_high'] = df['high'].rolling(window=20).max()
    df['liq_low'] = df['low'].rolling(window=20).min()
    
    return df


def analyze_signal(df_h4: pd.DataFrame, df_m15: pd.DataFrame, df_m5: pd.DataFrame,
                   idx_m15: int, symbol: str) -> Dict:
    """Analyse multi-timeframe pour signal de trading"""
    
    result = {
        'signal': 'HOLD',
        'score_bullish': 0,
        'score_bearish': 0,
        'entry_reasons': [],
        'analysis': {}
    }
    
    if idx_m15 < 50:
        return result
    
    current_m15 = df_m15.iloc[idx_m15]
    current_time = df_m15.index[idx_m15]
    current_price = current_m15['close']
    
    # Filtre heures toxiques
    if current_time.hour in TOXIC_HOURS:
        return result
    
    # Filtre jours bloqués
    if current_time.weekday() in BLOCKED_DAYS:
        return result
    
    score_buy = 0
    score_sell = 0
    
    # === ANALYSE H4 ===
    h4_mask = df_h4.index <= current_time
    if h4_mask.sum() < 20:
        return result
    
    h4_recent = df_h4[h4_mask].iloc[-20:]
    current_h4 = h4_recent.iloc[-1]
    
    # Trend H4
    if current_h4['ma_fast'] > current_h4['ma_slow']:
        score_buy += 3
        result['entry_reasons'].append("H4 Trend Bullish")
    else:
        score_sell += 3
        result['entry_reasons'].append("H4 Trend Bearish")
    
    # Premium/Discount
    h4_range = h4_recent['high'].max() - h4_recent['low'].min()
    h4_mid = h4_recent['low'].min() + h4_range / 2
    
    if current_price < h4_mid:
        score_buy += 2  # Discount = bon pour acheter
    else:
        score_sell += 2  # Premium = bon pour vendre
    
    # === ANALYSE M15 ===
    m15_recent = df_m15.iloc[max(0, idx_m15-50):idx_m15+1]
    
    # Order Block M15
    ob_bull = m15_recent['ob_bullish'].dropna()
    ob_bear = m15_recent['ob_bearish'].dropna()
    
    if len(ob_bull) > 0 and current_price <= ob_bull.iloc[-1] * 1.002:
        score_buy += 5
        result['entry_reasons'].append(f"OB Bullish M15 @ {ob_bull.iloc[-1]:.0f}")
    
    if len(ob_bear) > 0 and current_price >= ob_bear.iloc[-1] * 0.998:
        score_sell += 5
        result['entry_reasons'].append(f"OB Bearish M15 @ {ob_bear.iloc[-1]:.0f}")
    
    # FVG M15
    fvg_bull = m15_recent['fvg_bullish'].dropna()
    fvg_bear = m15_recent['fvg_bearish'].dropna()
    
    if len(fvg_bull) > 0:
        score_buy += 3
    if len(fvg_bear) > 0:
        score_sell += 3
    
    # MA Alignment M15
    if current_m15['ma_fast'] > current_m15['ma_slow']:
        score_buy += 2
    else:
        score_sell += 2
    
    # === ANALYSE M5 (Confirmation) ===
    m5_mask = df_m5.index <= current_time
    if m5_mask.sum() > 10:
        m5_recent = df_m5[m5_mask].iloc[-10:]
        m5_current = m5_recent.iloc[-1]
        
        if m5_current['close'] > m5_current['open']:
            score_buy += 2
            result['entry_reasons'].append("LTF M5 Bullish")
        else:
            score_sell += 2
            result['entry_reasons'].append("LTF M5 Bearish")
    
    # === BONUS HEURES PREMIUM ===
    if current_time.hour in PREMIUM_HOURS:
        score_buy += 3
        score_sell += 3
    
    # === DÉCISION ===
    result['score_bullish'] = score_buy
    result['score_bearish'] = score_sell
    
    # Score diff minimum
    score_diff = abs(score_buy - score_sell)
    if score_diff < 3:
        return result
    
    # Score problématique
    final_score = max(score_buy, score_sell)
    if final_score in BAD_SCORES:
        return result
    
    # Signal
    if score_buy >= MIN_SCORE and score_buy > score_sell:
        result['signal'] = 'BUY'
    elif score_sell >= MIN_SCORE and score_sell > score_buy:
        result['signal'] = 'SELL'
    
    return result


def calculate_sl_tp(signal: str, entry_price: float, df_m15: pd.DataFrame, 
                    idx: int, symbol: str) -> Tuple[float, float]:
    """Calcule SL et TP"""
    config = US_SYMBOLS[symbol]
    atr = df_m15.iloc[idx].get('atr', entry_price * 0.005)
    
    if signal == 'BUY':
        sl = entry_price - atr * 1.5
        tp = entry_price + (entry_price - sl) * MIN_RR
    else:
        sl = entry_price + atr * 1.5
        tp = entry_price - (sl - entry_price) * MIN_RR
    
    return sl, tp


def run_backtest(symbol: str) -> Dict:
    """Execute le backtest pour un symbole US"""
    
    logger.info(f"\n{'='*60}")
    logger.info(f"🚀 BACKTEST SMC/ICT - {symbol} ({US_SYMBOLS[symbol]['name']})")
    logger.info(f"{'='*60}")
    
    # Charger les données
    df_m1 = load_us_data(symbol)
    
    # Créer les timeframes
    logger.info("📈 Création des timeframes...")
    df_h4 = resample_timeframe(df_m1, 'H4')
    df_m15 = resample_timeframe(df_m1, 'M15')
    df_m5 = resample_timeframe(df_m1, 'M5')
    
    logger.info(f"   H4: {len(df_h4)} barres")
    logger.info(f"   M15: {len(df_m15)} barres")
    logger.info(f"   M5: {len(df_m5)} barres")
    
    # Calculer les indicateurs
    logger.info("🔧 Calcul des indicateurs...")
    df_h4 = calculate_indicators(df_h4)
    df_m15 = calculate_indicators(df_m15)
    df_m5 = calculate_indicators(df_m5)
    
    # Backtest
    logger.info("🎯 Démarrage de la simulation...")
    
    capital = INITIAL_CAPITAL
    trades = []
    position = None
    config = US_SYMBOLS[symbol]
    
    for idx in range(50, len(df_m15) - 1):
        current_time = df_m15.index[idx]
        current_price = df_m15.iloc[idx]['close']
        
        # Vérifier position ouverte
        if position:
            # Simuler sur M1
            m1_mask = (df_m1.index > position['entry_time']) & (df_m1.index <= current_time)
            m1_bars = df_m1[m1_mask]
            
            for _, bar in m1_bars.iterrows():
                if position['signal'] == 'BUY':
                    if bar['low'] <= position['sl']:
                        pnl = (position['sl'] - position['entry_price']) * position['size']
                        position['exit_price'] = position['sl']
                        position['exit_time'] = bar.name
                        position['profit'] = pnl
                        position['result'] = 'SL'
                        break
                    elif bar['high'] >= position['tp']:
                        pnl = (position['tp'] - position['entry_price']) * position['size']
                        position['exit_price'] = position['tp']
                        position['exit_time'] = bar.name
                        position['profit'] = pnl
                        position['result'] = 'TP'
                        break
                else:  # SELL
                    if bar['high'] >= position['sl']:
                        pnl = (position['entry_price'] - position['sl']) * position['size']
                        position['exit_price'] = position['sl']
                        position['exit_time'] = bar.name
                        position['profit'] = pnl
                        position['result'] = 'SL'
                        break
                    elif bar['low'] <= position['tp']:
                        pnl = (position['entry_price'] - position['tp']) * position['size']
                        position['exit_price'] = position['tp']
                        position['exit_time'] = bar.name
                        position['profit'] = pnl
                        position['result'] = 'TP'
                        break
            
            if 'exit_price' in position:
                capital += position['profit']
                trades.append(position)
                logger.info(f"📌 TRADE FERMÉ - {position['signal']} @ {position['exit_time']}")
                logger.info(f"   P/L: ${position['profit']:+.2f} | Capital: ${capital:,.2f}")
                position = None
        
        # Chercher nouveau signal
        if not position:
            analysis = analyze_signal(df_h4, df_m15, df_m5, idx, symbol)
            
            if analysis['signal'] != 'HOLD':
                entry_price = df_m15.iloc[idx + 1]['open']  # Entrée sur prochaine bougie
                sl, tp = calculate_sl_tp(analysis['signal'], entry_price, df_m15, idx, symbol)
                
                # Calcul taille position
                risk_amount = capital * RISK_PER_TRADE
                sl_distance = abs(entry_price - sl)
                size = risk_amount / sl_distance if sl_distance > 0 else 0
                
                position = {
                    'symbol': symbol,
                    'signal': analysis['signal'],
                    'entry_time': df_m15.index[idx + 1],
                    'entry_price': entry_price,
                    'sl': sl,
                    'tp': tp,
                    'size': size,
                    'score_bullish': analysis['score_bullish'],
                    'score_bearish': analysis['score_bearish'],
                    'entry_reasons': analysis['entry_reasons']
                }
                
                logger.info(f"\n🎯 NOUVEAU TRADE - {analysis['signal']} {symbol}")
                logger.info(f"   Entry: {entry_price:.2f} | SL: {sl:.2f} | TP: {tp:.2f}")
                logger.info(f"   Score: Bull={analysis['score_bullish']}, Bear={analysis['score_bearish']}")
    
    # Résultats
    wins = len([t for t in trades if t['profit'] > 0])
    losses = len([t for t in trades if t['profit'] <= 0])
    total_profit = sum(t['profit'] for t in trades)
    win_rate = wins / len(trades) * 100 if trades else 0
    
    results = {
        'symbol': symbol,
        'name': US_SYMBOLS[symbol]['name'],
        'total_trades': len(trades),
        'wins': wins,
        'losses': losses,
        'win_rate': round(win_rate, 2),
        'total_profit': round(total_profit, 2),
        'final_capital': round(capital, 2),
        'trades': trades
    }
    
    logger.info(f"\n{'='*60}")
    logger.info(f"📊 RÉSULTATS - {symbol} ({US_SYMBOLS[symbol]['name']})")
    logger.info(f"{'='*60}")
    logger.info(f"   Trades: {len(trades)}")
    logger.info(f"   Wins: {wins} | Losses: {losses}")
    logger.info(f"   Win Rate: {win_rate:.1f}%")
    logger.info(f"   Profit Total: ${total_profit:+,.2f}")
    logger.info(f"   Capital Final: ${capital:,.2f}")
    
    return results


def main():
    import sys
    sys.stdout.reconfigure(encoding='utf-8')
    
    print("\n" + "="*70)
    print("BACKTEST SMC/ICT - US INDICES (US30, US100, US500)")
    print("="*70)
    
    all_results = {}
    
    for symbol in US_SYMBOLS.keys():
        try:
            results = run_backtest(symbol)
            all_results[symbol] = results
        except Exception as e:
            logger.error(f"Erreur pour {symbol}: {e}")
            import traceback
            traceback.print_exc()
    
    # Sauvegarder
    output_file = SCRIPT_DIR / f"US_INDICES_backtest_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    
    with open(output_file, 'w', encoding='utf-8') as f:
        json.dump(all_results, f, indent=2, ensure_ascii=False, default=str)
    
    logger.info(f"\n✅ Résultats sauvegardés: {output_file}")
    
    # Résumé
    print("\n" + "="*70)
    print("📊 RÉSUMÉ GLOBAL - US INDICES")
    print("="*70)
    
    total_trades = 0
    total_wins = 0
    total_profit = 0
    
    for symbol, res in all_results.items():
        print(f"   {symbol} ({res['name']}): {res['total_trades']} trades, WR={res['win_rate']}%, P/L=${res['total_profit']:+,.2f}")
        total_trades += res['total_trades']
        total_wins += res['wins']
        total_profit += res['total_profit']
    
    overall_wr = total_wins / total_trades * 100 if total_trades > 0 else 0
    print(f"\n   TOTAL: {total_trades} trades, WR={overall_wr:.1f}%, P/L=${total_profit:+,.2f}")


if __name__ == "__main__":
    main()

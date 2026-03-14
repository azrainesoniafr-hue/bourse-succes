#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Analyse précise du timing d'entrée avec données M1 HISTDATA
"""
import sys
sys.path.insert(0, '..')
sys.stdout.reconfigure(encoding='utf-8')

import pandas as pd
import numpy as np
from datetime import datetime, timedelta
import zipfile
import io
import os
from collections import defaultdict

from FTMO_SMC_ICT_BEST import SYMBOL_CONFIGS, calculate_indicators, analyze_signal

def load_histdata_m1(symbol: str, year: int = 2025) -> pd.DataFrame:
    """Charge les données M1 HISTDATA depuis les fichiers zip"""
    
    base_path = f"./{symbol}"
    all_data = []
    
    # Format HISTDATA: datetime;open;high;low;close;volume
    # datetime format: 20240101 170600
    
    def load_zip(zip_path):
        if not os.path.exists(zip_path):
            return None
        try:
            with zipfile.ZipFile(zip_path, 'r') as z:
                for name in z.namelist():
                    if name.endswith('.csv'):
                        with z.open(name) as f:
                            df = pd.read_csv(f, header=None, 
                                           names=['datetime', 'open', 'high', 'low', 'close', 'volume'],
                                           sep=';')
                            return df
        except Exception as e:
            print(f"    Erreur {zip_path}: {e}")
        return None
    
    # Fichiers mensuels 2025
    for month in range(1, 13):
        zip_path = f"{base_path}/HISTDATA_COM_ASCII_{symbol}_M1{year}{month:02d}.zip"
        df = load_zip(zip_path)
        if df is not None:
            all_data.append(df)
    
    # Fichier annuel
    zip_path = f"{base_path}/HISTDATA_COM_ASCII_{symbol}_M1{year}.zip"
    df = load_zip(zip_path)
    if df is not None:
        all_data.append(df)
    
    if not all_data:
        return pd.DataFrame()
    
    df = pd.concat(all_data, ignore_index=True)
    
    # Parser le datetime (format: 20240101 170600)
    df['datetime'] = pd.to_datetime(df['datetime'].astype(str), format='%Y%m%d %H%M%S', errors='coerce')
    df = df.dropna(subset=['datetime'])
    df.set_index('datetime', inplace=True)
    df = df[['open', 'high', 'low', 'close', 'volume']].sort_index()
    df = df[~df.index.duplicated(keep='first')]
    
    return df

def resample_to_timeframe(df_m1: pd.DataFrame, timeframe: str) -> pd.DataFrame:
    """Resample M1 vers H4 ou M15"""
    
    tf_map = {'H4': '4H', 'M15': '15T', 'M5': '5T'}
    tf = tf_map.get(timeframe, timeframe)
    
    df_resampled = df_m1.resample(tf).agg({
        'open': 'first',
        'high': 'max',
        'low': 'min',
        'close': 'last',
        'volume': 'sum'
    }).dropna()
    
    return df_resampled

def analyze_timing_m1(symbol: str) -> dict:
    """Analyse le timing avec données M1"""
    
    config = SYMBOL_CONFIGS.get(symbol)
    if not config or not config.get('enabled'):
        return None
    
    print(f"\n{'='*80}")
    print(f"ANALYSE TIMING M1 - {symbol} ({config['name']})")
    print(f"{'='*80}")
    
    # Charger données M1
    print(f"  Chargement données M1 HISTDATA...")
    df_m1 = load_histdata_m1(symbol, 2025)
    
    if df_m1.empty:
        # Essayer 2024
        df_m1 = load_histdata_m1(symbol, 2024)
    
    if df_m1.empty:
        print(f"  Pas de données M1 pour {symbol}")
        return None
    
    print(f"  M1: {len(df_m1)} barres | {df_m1.index[0]} -> {df_m1.index[-1]}")
    
    # Créer H4, M15, M5 depuis M1
    df_h4 = resample_to_timeframe(df_m1, 'H4')
    df_m15 = resample_to_timeframe(df_m1, 'M15')
    df_m5 = resample_to_timeframe(df_m1, 'M5')
    
    print(f"  H4: {len(df_h4)} | M15: {len(df_m15)} | M5: {len(df_m5)}")
    
    # Calculer indicateurs
    df_h4 = calculate_indicators(df_h4)
    df_m15 = calculate_indicators(df_m15)
    df_m5 = calculate_indicators(df_m5)
    
    timing_results = []
    
    # Analyser les signaux
    for idx in range(100, len(df_m15) - 5):
        analysis = analyze_signal(df_h4, df_m15, df_m5, idx, symbol)
        
        if analysis['signal'] != 'HOLD':
            signal_time = df_m15.index[idx]
            signal = analysis['signal']
            
            # Prix au moment du signal (entrée M15)
            entry_price_m15 = df_m15.iloc[idx + 1]['open']
            
            # Analyser sur M1 les 60 minutes après le signal
            m1_after = df_m1[(df_m1.index >= signal_time) & 
                            (df_m1.index <= signal_time + timedelta(hours=1))]
            
            if len(m1_after) < 30:
                continue
            
            # Meilleur prix dans l'heure suivante
            if signal == 'BUY':
                best_price = m1_after['low'].min()
                best_time = m1_after['low'].idxmin()
                pips_lost = (entry_price_m15 - best_price) / config['pip_size']
                entry_too_early = entry_price_m15 > best_price
                
                # Vérifier les prix à différents délais
                delays = {}
                for delay_min in [1, 2, 3, 5, 10, 15, 20, 30]:
                    m1_delay = df_m1[(df_m1.index >= signal_time + timedelta(minutes=delay_min)) & 
                                    (df_m1.index <= signal_time + timedelta(minutes=delay_min+1))]
                    if len(m1_delay) > 0:
                        delays[delay_min] = m1_delay.iloc[0]['close']
                    else:
                        delays[delay_min] = entry_price_m15
            else:  # SELL
                best_price = m1_after['high'].max()
                best_time = m1_after['high'].idxmax()
                pips_lost = (best_price - entry_price_m15) / config['pip_size']
                entry_too_early = entry_price_m15 < best_price
                
                delays = {}
                for delay_min in [1, 2, 3, 5, 10, 15, 20, 30]:
                    m1_delay = df_m1[(df_m1.index >= signal_time + timedelta(minutes=delay_min)) & 
                                    (df_m1.index <= signal_time + timedelta(minutes=delay_min+1))]
                    if len(m1_delay) > 0:
                        delays[delay_min] = m1_delay.iloc[0]['close']
                    else:
                        delays[delay_min] = entry_price_m15
            
            time_to_best = (best_time - signal_time).total_seconds() / 60
            
            timing_results.append({
                'signal_time': signal_time,
                'signal': signal,
                'entry_price': entry_price_m15,
                'best_price': best_price,
                'pips_lost': round(pips_lost, 1),
                'entry_too_early': entry_too_early,
                'time_to_best_min': round(time_to_best, 1),
                'delays': delays
            })
    
    if not timing_results:
        print(f"  Pas de signaux trouvés")
        return None
    
    # Statistiques globales
    total = len(timing_results)
    too_early = len([t for t in timing_results if t['entry_too_early']])
    avg_pips_lost = np.mean([abs(t['pips_lost']) for t in timing_results])
    avg_time_to_best = np.mean([t['time_to_best_min'] for t in timing_results])
    
    print(f"\n  STATISTIQUES TIMING ({total} signaux)")
    print(f"  " + "-"*60)
    print(f"  Entrées sous-optimales: {too_early}/{total} ({too_early/total*100:.1f}%)")
    print(f"  Pips perdus en moyenne: {avg_pips_lost:.1f} pips")
    print(f"  Temps jusqu'au meilleur prix: {avg_time_to_best:.1f} min")
    
    # Analyser quel délai donne le meilleur prix
    print(f"\n  ANALYSE DU DELAI OPTIMAL:")
    print(f"  " + "-"*60)
    
    delay_improvements = defaultdict(list)
    
    for t in timing_results:
        entry = t['entry_price']
        signal = t['signal']
        
        for delay_min, price_at_delay in t['delays'].items():
            if signal == 'BUY':
                improvement = (entry - price_at_delay) / config['pip_size']
            else:
                improvement = (price_at_delay - entry) / config['pip_size']
            delay_improvements[delay_min].append(improvement)
    
    print(f"  {'Délai':<10} {'Amélioration moyenne':<25} {'% Meilleur':<15}")
    print(f"  " + "-"*50)
    
    best_delay = 0
    best_improvement = 0
    
    for delay_min in sorted(delay_improvements.keys()):
        improvements = delay_improvements[delay_min]
        avg_imp = np.mean(improvements)
        pct_better = len([i for i in improvements if i > 0]) / len(improvements) * 100
        
        print(f"  {delay_min:>3} min    {avg_imp:>+10.1f} pips             {pct_better:>6.1f}%")
        
        if avg_imp > best_improvement:
            best_improvement = avg_imp
            best_delay = delay_min
    
    # Distribution du temps jusqu'au meilleur prix
    print(f"\n  QUAND ARRIVE LE MEILLEUR PRIX:")
    print(f"  " + "-"*60)
    
    time_buckets = {'0-5min': 0, '5-10min': 0, '10-20min': 0, '20-30min': 0, '30-60min': 0}
    for t in timing_results:
        ttb = t['time_to_best_min']
        if ttb <= 5:
            time_buckets['0-5min'] += 1
        elif ttb <= 10:
            time_buckets['5-10min'] += 1
        elif ttb <= 20:
            time_buckets['10-20min'] += 1
        elif ttb <= 30:
            time_buckets['20-30min'] += 1
        else:
            time_buckets['30-60min'] += 1
    
    for bucket, count in time_buckets.items():
        print(f"    {bucket}: {count}/{total} ({count/total*100:.1f}%)")
    
    # Recommandation
    print(f"\n  >>> RECOMMANDATION {symbol}:")
    if best_delay > 0 and best_improvement > 2:
        print(f"      Attendre {best_delay} min après le signal (+{best_improvement:.1f} pips en moyenne)")
    elif avg_pips_lost < 5:
        print(f"      Timing OK - entrée immédiate acceptable")
    else:
        print(f"      Utiliser ordre LIMIT {avg_pips_lost:.0f} pips sous le prix actuel")
    
    return {
        'symbol': symbol,
        'total_signals': total,
        'too_early_pct': round(too_early/total*100, 1),
        'avg_pips_lost': round(avg_pips_lost, 1),
        'avg_time_to_best': round(avg_time_to_best, 1),
        'best_delay_min': best_delay,
        'best_improvement': round(best_improvement, 1)
    }

def main():
    print("="*80)
    print("ANALYSE TIMING PRECISE - DONNEES M1 HISTDATA")
    print("="*80)
    
    # Symboles avec données M1 disponibles
    symbols_with_m1 = ['EURJPY', 'EURUSD']
    
    results = {}
    for symbol in symbols_with_m1:
        result = analyze_timing_m1(symbol)
        if result:
            results[symbol] = result
    
    # Résumé global
    print("\n" + "="*80)
    print("RESUME GLOBAL - TIMING M1")
    print("="*80)
    
    print(f"\n{'Symbole':<10} {'Signaux':<10} {'Trop tôt':<12} {'Pips perdus':<15} {'Délai optimal':<15}")
    print("-"*70)
    
    for symbol, res in results.items():
        print(f"{symbol:<10} {res['total_signals']:<10} {res['too_early_pct']:.1f}%       {res['avg_pips_lost']:.1f} pips       {res['best_delay_min']} min (+{res['best_improvement']:.1f})")

if __name__ == "__main__":
    main()

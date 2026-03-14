#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Check bot status and why no trades detected"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import MetaTrader5 as mt5
import pandas as pd
from datetime import datetime, timedelta

from FTMO_SMC_ICT_BEST import (
    SYMBOL_CONFIGS, calculate_indicators, analyze_signal, 
    check_m5_confirmation, BLOCKED_DAYS
)

SYMBOLS = ['EURUSD', 'USDJPY', 'GBPUSD', 'GBPJPY', 'EURJPY', 'XAUUSD', 'US100.cash', 'US500.cash']

def check_status():
    print("="*60)
    print("DIAGNOSTIC BOT - POURQUOI PAS DE TRADES?")
    print("="*60)
    
    if not mt5.initialize():
        print("ERREUR: MT5 non initialise!")
        return
    
    # Info compte
    account = mt5.account_info()
    print(f"\nCompte: {account.login}")
    print(f"Serveur: {account.server}")
    print(f"Balance: ${account.balance:.2f}")
    print(f"Equity: ${account.equity:.2f}")
    
    # Positions ouvertes
    positions = mt5.positions_get()
    print(f"\nPositions ouvertes: {len(positions) if positions else 0}")
    if positions:
        for p in positions:
            print(f"  {p.symbol}: {p.type} {p.volume} lots, PnL=${p.profit:.2f}")
    
    # Date/heure
    now = datetime.now()
    print(f"\nDate/Heure: {now}")
    print(f"Jour: {now.strftime('%A')} (weekday={now.weekday()})")
    print(f"Heure: {now.hour}h")
    
    # Jour bloque?
    if now.weekday() in BLOCKED_DAYS:
        print(f"\n*** JOUR BLOQUE (dimanche) - Pas de trading! ***")
    
    # Verifier chaque symbole
    print("\n" + "="*60)
    print("ANALYSE DES SIGNAUX PAR SYMBOLE")
    print("="*60)
    
    for symbol in SYMBOLS:
        symbol_key = symbol.replace('.cash', '')
        config = SYMBOL_CONFIGS.get(symbol_key, {})
        
        if not config.get('enabled', False):
            print(f"\n{symbol}: DESACTIVE")
            continue
        
        print(f"\n--- {symbol} ---")
        
        # Charger donnees
        rates_h4 = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_H4, 0, 200)
        rates_m15 = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_M15, 0, 200)
        rates_m5 = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_M5, 0, 200)
        
        if rates_h4 is None or rates_m15 is None or rates_m5 is None:
            print(f"  ERREUR: Pas de donnees MT5")
            continue
        
        df_h4 = pd.DataFrame(rates_h4)
        df_h4['time'] = pd.to_datetime(df_h4['time'], unit='s')
        df_h4.set_index('time', inplace=True)
        df_h4 = calculate_indicators(df_h4)
        
        df_m15 = pd.DataFrame(rates_m15)
        df_m15['time'] = pd.to_datetime(df_m15['time'], unit='s')
        df_m15.set_index('time', inplace=True)
        df_m15 = calculate_indicators(df_m15)
        
        df_m5 = pd.DataFrame(rates_m5)
        df_m5['time'] = pd.to_datetime(df_m5['time'], unit='s')
        df_m5.set_index('time', inplace=True)
        df_m5 = calculate_indicators(df_m5)
        
        current_price = df_m15.iloc[-1]['close']
        current_time = df_m15.index[-1]
        current_hour = current_time.hour
        
        print(f"  Prix: {current_price}")
        print(f"  Derniere bougie M15: {current_time}")
        
        # Analyser signal
        try:
            result = analyze_signal(df_h4, df_m15, df_m5, len(df_m15)-1, symbol_key)
            signal = result.get('signal', 'HOLD')
            score_bull = result.get('score_bullish', 0)
            score_bear = result.get('score_bearish', 0)
            
            print(f"  Signal: {signal}")
            print(f"  Scores: BULL={score_bull}, BEAR={score_bear}")
            
            if signal != 'HOLD':
                # Verifier filtres
                buy_config = config.get('buy', {})
                sell_config = config.get('sell', {})
                
                if signal == 'BUY':
                    if not buy_config.get('enabled', True):
                        print(f"  FILTRE: BUY desactive pour {symbol_key}")
                        continue
                    allowed_hours = buy_config.get('hours', list(range(24)))
                    if current_hour not in allowed_hours:
                        print(f"  FILTRE: Heure {current_hour} pas dans heures BUY: {allowed_hours}")
                        continue
                
                if signal == 'SELL':
                    if not sell_config.get('enabled', True):
                        print(f"  FILTRE: SELL desactive pour {symbol_key}")
                        continue
                    allowed_hours = sell_config.get('hours', list(range(24)))
                    if current_hour not in allowed_hours:
                        print(f"  FILTRE: Heure {current_hour} pas dans heures SELL: {allowed_hours}")
                        continue
                
                # Confirmation M5
                m5_confirmed = check_m5_confirmation(signal, df_m5, current_time)
                print(f"  Confirmation M5: {m5_confirmed}")
                
                if m5_confirmed:
                    print(f"  >>> SIGNAL VALIDE: {signal} sur {symbol}!")
                else:
                    print(f"  FILTRE: En attente confirmation M5")
            else:
                print(f"  Pas de signal (scores insuffisants)")
                
        except Exception as e:
            print(f"  ERREUR analyse: {e}")
    
    mt5.shutdown()
    
    print("\n" + "="*60)
    print("FIN DIAGNOSTIC")
    print("="*60)

if __name__ == "__main__":
    check_status()

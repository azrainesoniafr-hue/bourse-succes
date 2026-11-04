#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Test: Compare Live Trading logic vs Backtest logic
Vérifie que les signaux et SL/TP sont identiques
"""
import sys
sys.path.insert(0, '..')
import pandas as pd
import numpy as np
import MetaTrader5 as mt5
from datetime import datetime

from FTMO_SMC_ICT_BEST import (
    calculate_indicators, 
    analyze_signal, 
    calculate_sl_tp,
    SYMBOL_CONFIGS,
    BLOCKED_DAYS
)

SYMBOLS = ['XAUUSD', 'EURUSD', 'GBPUSD', 'USDJPY', 'GBPJPY', 'EURJPY', 'US100', 'US500']

def test_symbol(symbol: str):
    """Test un symbole"""
    print(f"\n{'='*60}")
    print(f"TEST: {symbol}")
    print(f"{'='*60}")
    
    # Config
    cfg = SYMBOL_CONFIGS.get(symbol, {})
    if not cfg.get('enabled'):
        print(f"  [SKIP] Symbol disabled")
        return None
    
    print(f"  Config: SL={cfg.get('sl_type')} buffer={cfg.get('sl_buffer')} RR={cfg.get('rr_ratio')}")
    print(f"  BUY: {cfg['buy'].get('enabled')} | SELL: {cfg['sell'].get('enabled')}")
    
    # Charger données MT5
    mt5_symbol = symbol
    if symbol == 'US100':
        mt5_symbol = 'US100.cash'
    elif symbol == 'US500':
        mt5_symbol = 'US500.cash'
    
    h4 = mt5.copy_rates_from_pos(mt5_symbol, mt5.TIMEFRAME_H4, 0, 100)
    m15 = mt5.copy_rates_from_pos(mt5_symbol, mt5.TIMEFRAME_M15, 0, 200)
    m5 = mt5.copy_rates_from_pos(mt5_symbol, mt5.TIMEFRAME_M5, 0, 100)
    
    if h4 is None or m15 is None:
        print(f"  [ERROR] No data")
        return None
    
    # Convertir en DataFrame
    df_h4 = pd.DataFrame(h4)
    df_h4['time'] = pd.to_datetime(df_h4['time'], unit='s')
    df_h4.set_index('time', inplace=True)
    df_h4 = calculate_indicators(df_h4)
    
    df_m15 = pd.DataFrame(m15)
    df_m15['time'] = pd.to_datetime(df_m15['time'], unit='s')
    df_m15.set_index('time', inplace=True)
    df_m15 = calculate_indicators(df_m15)
    
    df_m5 = None
    if m5 is not None:
        df_m5 = pd.DataFrame(m5)
        df_m5['time'] = pd.to_datetime(df_m5['time'], unit='s')
        df_m5.set_index('time', inplace=True)
        df_m5 = calculate_indicators(df_m5)
    
    # Analyser signal actuel
    idx = len(df_m15) - 1
    current_time = df_m15.index[idx]
    current_price = df_m15.iloc[idx]['close']
    
    print(f"\n  Time: {current_time}")
    print(f"  Price: {current_price:.5f}")
    print(f"  ATR: {df_m15.iloc[idx].get('atr', 0):.5f}")
    
    # Signal
    result = analyze_signal(df_h4, df_m15, df_m5, idx, symbol)
    signal = result.get('signal', 'HOLD')
    score_bull = result.get('score_bullish', 0)
    score_bear = result.get('score_bearish', 0)
    
    print(f"\n  SIGNAL: {signal}")
    print(f"  Scores: BULL={score_bull} BEAR={score_bear}")
    
    if result.get('htf_analysis'):
        htf = result['htf_analysis']
        print(f"  HTF: trend={htf.get('trend')} zone={htf.get('zone')} pos={htf.get('price_position', 0):.1f}%")
    
    if result.get('entry_reasons'):
        print(f"  Reasons: {', '.join(result['entry_reasons'][:3])}")
    
    # Test SL/TP si signal
    if signal in ['BUY', 'SELL']:
        sl, tp = calculate_sl_tp(signal, current_price, df_m15, idx, symbol)
        
        sl_dist = abs(current_price - sl)
        tp_dist = abs(tp - current_price)
        rr = tp_dist / sl_dist if sl_dist > 0 else 0
        
        print(f"\n  === SL/TP LIQUIDITY ===")
        print(f"  Entry: {current_price:.5f}")
        print(f"  SL:    {sl:.5f} (dist={sl_dist:.5f})")
        print(f"  TP:    {tp:.5f} (dist={tp_dist:.5f})")
        print(f"  RR:    {rr:.2f} (config={cfg.get('rr_ratio')})")
        
        # Vérifier que RR correspond
        expected_rr = cfg.get('rr_ratio', 2.5)
        if abs(rr - expected_rr) > 0.1:
            print(f"  [WARNING] RR mismatch! Expected {expected_rr}, got {rr:.2f}")
        else:
            print(f"  [OK] RR matches config")
        
        # Vérifier SL LIQUIDITY
        m15_recent = df_m15.iloc[max(0, idx-20):idx+1]
        atr = df_m15.iloc[idx].get('atr', current_price * 0.005)
        
        if signal == 'BUY':
            liq_zone = m15_recent['low'].nsmallest(3).mean()
            expected_sl = liq_zone - atr * cfg.get('sl_buffer', 0.3)
        else:
            liq_zone = m15_recent['high'].nlargest(3).mean()
            expected_sl = liq_zone + atr * cfg.get('sl_buffer', 0.3)
        
        print(f"\n  === LIQUIDITY Zone Check ===")
        print(f"  Liq Zone: {liq_zone:.5f}")
        print(f"  Expected SL: {expected_sl:.5f}")
        print(f"  Actual SL:   {sl:.5f}")
        
        if abs(sl - expected_sl) < atr * 0.01:
            print(f"  [OK] SL LIQUIDITY correct")
        else:
            print(f"  [WARNING] SL mismatch!")
        
        return {
            'symbol': symbol,
            'signal': signal,
            'price': current_price,
            'sl': sl,
            'tp': tp,
            'rr': rr,
            'ok': abs(rr - expected_rr) < 0.1
        }
    
    return {'symbol': symbol, 'signal': signal, 'ok': True}


def test_backtest_logic():
    """Test la logique backtest sur données récentes"""
    print(f"\n{'='*60}")
    print("TEST BACKTEST LOGIC (dernières 24h)")
    print(f"{'='*60}")
    
    # Prendre XAUUSD comme exemple
    symbol = 'XAUUSD'
    cfg = SYMBOL_CONFIGS[symbol]
    
    h4 = mt5.copy_rates_from_pos('XAUUSD', mt5.TIMEFRAME_H4, 0, 100)
    m15 = mt5.copy_rates_from_pos('XAUUSD', mt5.TIMEFRAME_M15, 0, 200)
    
    df_h4 = pd.DataFrame(h4)
    df_h4['time'] = pd.to_datetime(df_h4['time'], unit='s')
    df_h4.set_index('time', inplace=True)
    df_h4 = calculate_indicators(df_h4)
    
    df_m15 = pd.DataFrame(m15)
    df_m15['time'] = pd.to_datetime(df_m15['time'], unit='s')
    df_m15.set_index('time', inplace=True)
    df_m15 = calculate_indicators(df_m15)
    
    # Scanner les dernières 96 bougies M15 (24h)
    signals_found = []
    
    for i in range(len(df_m15) - 96, len(df_m15)):
        if i < 50:
            continue
        
        result = analyze_signal(df_h4, df_m15, None, i, symbol)
        sig = result.get('signal', 'HOLD')
        
        if sig in ['BUY', 'SELL']:
            t = df_m15.index[i]
            p = df_m15.iloc[i]['close']
            sl, tp = calculate_sl_tp(sig, p, df_m15, i, symbol)
            rr = abs(tp - p) / abs(p - sl) if abs(p - sl) > 0 else 0
            
            signals_found.append({
                'time': t,
                'signal': sig,
                'price': p,
                'sl': sl,
                'tp': tp,
                'rr': rr
            })
    
    print(f"\n  Signals found in last 24h: {len(signals_found)}")
    
    for s in signals_found[-5:]:  # Derniers 5
        print(f"  {s['time'].strftime('%m/%d %H:%M')} {s['signal']:4} @ {s['price']:.2f} | SL={s['sl']:.2f} TP={s['tp']:.2f} RR={s['rr']:.1f}")
    
    return len(signals_found)


def main():
    print("="*60)
    print("VERIFICATION LIVE vs BACKTEST")
    print("="*60)
    
    if not mt5.initialize():
        print("[ERROR] MT5 not available")
        return
    
    print(f"MT5: {mt5.version()}")
    print(f"Account: {mt5.account_info().login if mt5.account_info() else 'N/A'}")
    
    # Test chaque symbole
    results = []
    for sym in SYMBOLS:
        r = test_symbol(sym)
        if r:
            results.append(r)
    
    # Test backtest logic
    signals_24h = test_backtest_logic()
    
    mt5.shutdown()
    
    # Résumé
    print(f"\n{'='*60}")
    print("RESUME")
    print(f"{'='*60}")
    
    all_ok = True
    for r in results:
        status = "[OK]" if r.get('ok', True) else "[FAIL]"
        if not r.get('ok', True):
            all_ok = False
        print(f"  {r['symbol']}: {r.get('signal', 'HOLD'):4} {status}")
    
    print(f"\n  Signals in last 24h: {signals_24h}")
    print(f"\n  OVERALL: {'[OK] RR checks passed (this does not validate the strategy)' if all_ok else '[WARNING] Check issues above'}")


if __name__ == '__main__':
    main()

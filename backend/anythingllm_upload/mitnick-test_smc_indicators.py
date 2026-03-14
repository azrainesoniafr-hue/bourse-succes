"""
Test script to verify all SMC_ICT_BEST indicators are working correctly
"""
import sys
import os
import numpy as np
import pandas as pd

# Fix encoding for Windows console
os.environ['PYTHONIOENCODING'] = 'utf-8'
sys.stdout.reconfigure(encoding='utf-8') if hasattr(sys.stdout, 'reconfigure') else None

# Add backend to path
sys.path.insert(0, '.')

import mt5_mock
import mt5_indicators

def test_smc_ict_best_indicators():
    """Test all indicators for SMC_ICT_BEST strategy"""
    
    print("=" * 70)
    print("TEST DES INDICATEURS SMC_ICT_BEST")
    print("=" * 70)
    
    # Initialize mock MT5
    mt5_mock.initialize()
    print("[OK] MT5 Mock initialized")
    
    symbol = "EURUSD"
    timeframe = 15  # M15
    
    # Get indicators
    print(f"\n[INFO] Recuperation des indicateurs pour {symbol} (M15)...")
    indicators = mt5_indicators.get_strategy_indicators("SMC_ICT_BEST", symbol, timeframe, mt5_mock)
    
    if indicators is None:
        print("❌ ERREUR: Impossible de calculer les indicateurs!")
        return False
    
    print(f"\n✅ Indicateurs récupérés: {list(indicators.keys())}")
    
    # Test each indicator
    results = {}
    
    expected_indicators = [
        # Moving Averages
        ('ma_fast', "Moving Average Fast (9)"),
        ('ma_slow', "Moving Average Slow (21)"),
        ('atr', "ATR (14)"),
        
        # FVG - Fair Value Gaps
        ('fvg_bullish_upper', "FVG Bullish Upper"),
        ('fvg_bullish_lower', "FVG Bullish Lower"),
        ('fvg_bearish_upper', "FVG Bearish Upper"),
        ('fvg_bearish_lower', "FVG Bearish Lower"),
        
        # Order Blocks
        ('ob_bullish_upper', "Order Block Bullish Upper"),
        ('ob_bullish_lower', "Order Block Bullish Lower"),
        ('ob_bearish_upper', "Order Block Bearish Upper"),
        ('ob_bearish_lower', "Order Block Bearish Lower"),
        
        # Liquidity Zones
        ('liquidity_bullish', "Liquidity Zone Bullish"),
        ('liquidity_bearish', "Liquidity Zone Bearish"),
        
        # Market Structure
        ('bos', "Break of Structure (BOS)"),
        ('choch', "Change of Character (CHoCH)"),
    ]
    
    print("\n" + "-" * 70)
    print(f"{'INDICATEUR':<30} {'STATUS':<15} {'VALEURS VALIDES':<15} {'DERNIÈRE VALEUR':<15}")
    print("-" * 70)
    
    all_ok = True
    
    for key, name in expected_indicators:
        values = indicators.get(key)
        
        if values is None:
            status = "❌ MANQUANT"
            valid_count = 0
            last_value = "N/A"
            all_ok = False
        elif len(values) == 0:
            status = "❌ VIDE"
            valid_count = 0
            last_value = "N/A"
            all_ok = False
        else:
            # Count non-NaN and non-zero values
            non_nan = sum(1 for v in values if not np.isnan(v))
            non_zero = sum(1 for v in values if not np.isnan(v) and v != 0.0)
            
            last_val = values[-1] if len(values) > 0 else np.nan
            
            if non_nan == 0:
                status = "⚠️ TOUT NaN"
                all_ok = False
            elif non_zero == 0:
                status = "⚠️ TOUT ZÉRO"
                # For some indicators, 0 means no signal (acceptable)
                if key in ['bos', 'choch']:
                    status = "⚪ OK (0=neutre)"
            else:
                status = "✅ OK"
            
            valid_count = f"{non_zero}/{len(values)}"
            last_value = f"{last_val:.5f}" if not np.isnan(last_val) else "NaN"
        
        print(f"{name:<30} {status:<15} {valid_count:<15} {last_value:<15}")
        results[key] = {
            'status': status,
            'values': values
        }
    
    print("-" * 70)
    
    # Test avec les données de prix
    print("\n📈 Test avec DataFrame de prix...")
    
    rates = mt5_mock.copy_rates_from_pos(symbol, timeframe, 0, 500)
    if rates is not None and len(rates) > 0:
        df = pd.DataFrame(rates)
        df['time'] = pd.to_datetime(df['time'], unit='s')
        
        # Add indicators to DataFrame
        for key, values in indicators.items():
            if values is not None and len(values) > 0:
                if len(values) > len(df):
                    df[key] = values[-len(df):]
                elif len(values) < len(df):
                    pad = np.full(len(df) - len(values), np.nan)
                    df[key] = np.concatenate([pad, values])
                else:
                    df[key] = values
        
        # Check last row
        last_idx = len(df) - 1
        last_row = df.iloc[last_idx]
        
        print(f"\n📊 Dernière bougie (index {last_idx}):")
        print(f"   Prix: Open={last_row['open']:.5f}, High={last_row['high']:.5f}, Low={last_row['low']:.5f}, Close={last_row['close']:.5f}")
        print(f"   MA Fast: {last_row.get('ma_fast', 'N/A')}")
        print(f"   MA Slow: {last_row.get('ma_slow', 'N/A')}")
        print(f"   ATR: {last_row.get('atr', 'N/A')}")
        print(f"   FVG Bullish: Lower={last_row.get('fvg_bullish_lower', 'N/A')}, Upper={last_row.get('fvg_bullish_upper', 'N/A')}")
        print(f"   FVG Bearish: Lower={last_row.get('fvg_bearish_lower', 'N/A')}, Upper={last_row.get('fvg_bearish_upper', 'N/A')}")
        print(f"   OB Bullish: Lower={last_row.get('ob_bullish_lower', 'N/A')}, Upper={last_row.get('ob_bullish_upper', 'N/A')}")
        print(f"   OB Bearish: Lower={last_row.get('ob_bearish_lower', 'N/A')}, Upper={last_row.get('ob_bearish_upper', 'N/A')}")
        print(f"   Liquidity: Bullish={last_row.get('liquidity_bullish', 'N/A')}, Bearish={last_row.get('liquidity_bearish', 'N/A')}")
        print(f"   BOS: {last_row.get('bos', 'N/A')}")
        print(f"   CHoCH: {last_row.get('choch', 'N/A')}")
        
        # Test get_signal
        print("\n🎯 Test de la fonction get_signal...")
        
        from smc_ict_best_strategy import SMC_ICT_BestStrategy
        strategy = SMC_ICT_BestStrategy()
        
        signal, confidence, details = strategy.get_signal(
            df_m15=df,
            index_m15=last_idx,
            indicators_m15=indicators,
            symbol=symbol,
            df_h4=None,
            df_m5=None
        )
        
        print(f"\n📊 RÉSULTAT DU SIGNAL:")
        print(f"   Signal: {signal}")
        print(f"   Confiance: {confidence:.1f}%")
        print(f"   Score Bullish: {details.get('bullish_score', 'N/A')}")
        print(f"   Score Bearish: {details.get('bearish_score', 'N/A')}")
        print(f"   Seuil minimum: {strategy.MIN_CONFLUENCE}")
        
        if 'reasons' in details:
            print(f"\n   Raisons ({len(details['reasons'])}):")
            for reason in details.get('reasons', [])[:10]:
                print(f"      {reason}")
        
        if 'message' in details:
            print(f"\n   Message: {details['message']}")
    
    print("\n" + "=" * 70)
    if all_ok:
        print("✅ TOUS LES INDICATEURS FONCTIONNENT CORRECTEMENT")
    else:
        print("⚠️ CERTAINS INDICATEURS ONT DES PROBLÈMES (voir ci-dessus)")
    print("=" * 70)
    
    return all_ok


if __name__ == "__main__":
    test_smc_ict_best_indicators()

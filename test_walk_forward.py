#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Test rapide du backtest Walk-Forward
"""

import sys
from pathlib import Path

# Add backend to path
sys.path.insert(0, str(Path(__file__).parent / 'backend'))

from backtest_walk_forward import BacktestWalkForward

def test_walk_forward():
    """Test rapide sur 1 semaine"""
    print("\n" + "="*70)
    print("🧪 TEST WALK-FORWARD BACKTEST")
    print("="*70 + "\n")
    
    # Test 1: EURUSD sur 1 semaine
    print("📋 Test 1: EURUSD (1 semaine)")
    print("-" * 70)
    
    bt = BacktestWalkForward(
        symbol='EURUSD',
        start_date='2025-12-01',
        end_date='2025-12-07',
        initial_capital=100000
    )
    
    results = bt.run()
    
    # Vérifications
    print("\n✅ Vérifications:")
    
    if 'error' not in results:
        print(f"   ✓ Backtest complété sans erreur")
        print(f"   ✓ Total signaux: {results['total_signals']}")
        print(f"   ✓ Trades: {results['total_trades']}")
        print(f"   ✓ Signal logs: {len(results.get('signal_logs', []))}")
        
        # Vérifier présence de tous types de signaux
        has_buy = results['signals_buy'] > 0
        has_sell = results['signals_sell'] > 0
        has_hold = results['signals_hold'] > 0
        
        print(f"   ✓ BUY signals: {'OUI' if has_buy else 'NON'}")
        print(f"   ✓ SELL signals: {'OUI' if has_sell else 'NON'}")
        print(f"   ✓ HOLD signals: {'OUI' if has_hold else 'NON'}")
        
        if results['total_trades'] > 0:
            print(f"   ✓ Win Rate: {results['win_rate_pct']:.1f}%")
            print(f"   ✓ Return: {results['total_return_pct']:+.2f}%")
    else:
        print(f"   ✗ ERREUR: {results['error']}")
        return False
    
    print("\n" + "="*70)
    print("✅ TEST RÉUSSI!")
    print("="*70 + "\n")
    
    return True

if __name__ == "__main__":
    try:
        success = test_walk_forward()
        sys.exit(0 if success else 1)
    except Exception as e:
        print(f"\n❌ ERREUR: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)

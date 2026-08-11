#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Test rapide du backtest Walk-Forward
"""

import sys
from pathlib import Path
from datetime import datetime

# Force UTF-8 console output to avoid Windows cp1252 UnicodeEncodeError
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# Add project root to path so mitnick_backtest_walk_forward can find FTMO_SMC_ICT_BEST.py
sys.path.insert(0, str(Path(__file__).parent))

from backend.backtest_walk_forward import BacktestWalkForward


def metric(d, canonical, legacy=None, default=0.0):
    value = d.get(canonical)
    if isinstance(value, (int, float)):
        return value
    if legacy:
        legacy_value = d.get(legacy)
        if isinstance(legacy_value, (int, float)):
            return legacy_value
    return default


def test_walk_forward():
    """Test complet sur 1 mois (Décembre 2025)"""
    print("\n" + "="*70)
    print("🧪 TEST WALK-FORWARD BACKTEST — 1 MOIS DÉCEMBRE 2025")
    print("="*70 + "\n")

    print("📋 Backtest EURUSD (Décembre 2025 — 1 mois)")
    print("-" * 70)

    bt = BacktestWalkForward(
        symbol='EURUSD',
        start_date='2025-12-01',
        end_date='2025-12-31',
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

        has_buy = results['signals_buy'] > 0
        has_sell = results['signals_sell'] > 0
        has_hold = results['signals_hold'] > 0

        print(f"   ✓ BUY signals: {'OUI' if has_buy else 'NON'}")
        print(f"   ✓ SELL signals: {'OUI' if has_sell else 'NON'}")
        print(f"   ✓ HOLD signals: {'OUI' if has_hold else 'NON'}")

        if results['total_trades'] > 0:
            print(f"   ✓ Win Rate: {metric(results, 'win_rate', 'win_rate_pct'):.1f}%")
            print(f"   ✓ Return: {metric(results, 'total_return', 'total_return_pct'):+.2f}%")

        # Sauvegarder JSON pour comparaison avec live
        import json, pathlib
        output_dir = pathlib.Path(__file__).parent / "backtest-data"
        output_dir.mkdir(exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_file = output_dir / f"walkforward_eurusd_dec2025_{ts}.json"
        results_json = dict(results)
        results_json['trades'] = [
            {**t, 'entry_time': str(t['entry_time']), 'exit_time': str(t['exit_time'])}
            for t in results_json.get('trades', [])
        ]
        results_json['signal_logs'] = [
            {**s, 'timestamp': str(s['timestamp'])}
            for s in results_json.get('signal_logs', [])
        ]
        results_json['equity_curve'] = [
            {**e, 'time': str(e['time'])}
            for e in results_json.get('equity_curve', [])
        ]
        with open(out_file, 'w', encoding='utf-8') as f:
            json.dump(results_json, f, indent=2, ensure_ascii=False)
        print(f"   💾 Résultats sauvegardés: {out_file.name}")
    else:
        print(f"   ✗ ERREUR: {results['error']}")
        assert False, results['error']

    print("\n" + "="*70)
    print("✅ TEST RÉUSSI!")
    print("="*70 + "\n")

    assert 'error' not in results

if __name__ == "__main__":
    try:
        test_walk_forward()
        sys.exit(0)
    except Exception as e:
        print(f"\n❌ ERREUR: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)

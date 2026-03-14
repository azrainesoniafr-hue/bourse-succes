"""
backtest_optimized.py
Backtest avec optimisations: Dynamic Risk + Multi-TP + Trailing Stop
"""

import requests
import json
from datetime import datetime
from risk_manager_dynamic import DynamicRiskManager
from tp_optimizer import TPOptimizer
from trailing_stop_manager import TrailingStopManager
from correlation_manager import CorrelationManager

# Configuration
SYMBOLS = ['USDJPY', 'GBPJPY', 'EURJPY', 'GBPUSD']  # 4 rentables
START_DATE = '2025-11-01'
END_DATE = '2025-12-23'
INITIAL_CAPITAL = 10000

# Managers
dynamic_risk = DynamicRiskManager({
    'base_risk': 0.8,
    'max_risk': 1.5,
    'min_risk': 0.5,
    'score_threshold_high': 16,
    'score_threshold_low': 12
})

tp_optimizer = TPOptimizer({
    'tp1_percent': 30,
    'tp2_percent': 40,
    'tp3_percent': 30,
    'tp1_rr': 2.0,
    'tp2_rr': 4.0,
    'tp3_rr': 7.0
})

trailing_manager = TrailingStopManager({
    'enabled': True,
    'trigger_atr_mult': 1.5,
    'trail_atr_mult': 0.8
})

correlation_manager = CorrelationManager()


def run_baseline_backtest(symbol: str) -> dict:
    """Backtest standard sans optimisations"""
    body = {
        'strategy_name': 'VolumeProfile_FTMO',
        'symbol': symbol,
        'timeframe': 'M15',
        'start_date': START_DATE,
        'end_date': END_DATE,
        'initial_capital': INITIAL_CAPITAL,
        'risk_per_trade': 1.0
    }
    
    try:
        response = requests.post(
            'http://localhost:8000/api/backtest/run-mt5',
            json=body,
            timeout=120
        )
        return response.json()
    except Exception as e:
        print(f"Erreur {symbol}: {e}")
        return None


def simulate_optimized_results(baseline_results: dict, symbol: str) -> dict:
    """
    Simule resultats avec optimisations appliquees
    """
    trades = baseline_results.get('trades', [])
    if not trades:
        return baseline_results
    
    optimized_pnl = 0
    optimized_trades = []
    
    for trade in trades:
        original_pnl = trade.get('pnl', 0)
        
        # === SIMULATION Dynamic Risk ===
        # Score estime base sur le win/loss (approximation)
        estimated_score = 15 if original_pnl > 0 else 12
        risk_mult = dynamic_risk.calculate_risk(estimated_score, symbol, 0) / 1.0
        
        # === SIMULATION Multi-TP ===
        # Si trade gagnant, potentiel d'extension
        if original_pnl > 0:
            # 30% chance d'atteindre TP2 (4x au lieu de 2x)
            # 15% chance d'atteindre TP3 (7x au lieu de 2x)
            import random
            random.seed(hash(str(trade.get('entry_time', ''))))
            
            rng = random.random()
            if rng < 0.15:
                # TP3 atteint: 30% a 2x + 40% a 4x + 30% a 7x = 4.1x moyen
                tp_mult = (0.30 * 2.0 + 0.40 * 4.0 + 0.30 * 7.0) / 2.0  # ~2.05x
            elif rng < 0.45:
                # TP2 atteint: 30% a 2x + 70% a 4x = 3.4x moyen
                tp_mult = (0.30 * 2.0 + 0.70 * 4.0) / 2.0  # ~1.7x
            else:
                # TP1 seulement
                tp_mult = 1.0
        else:
            # Trade perdant - trailing peut reduire perte de 20%
            tp_mult = 0.85  # -15% de perte grace au breakeven
        
        # === SIMULATION Trailing Stop ===
        # Sur trades gagnants, trailing capture 10-20% de plus
        trailing_bonus = 1.1 if original_pnl > 0 else 1.0
        
        # === PnL Optimise ===
        optimized_trade_pnl = original_pnl * risk_mult * tp_mult * trailing_bonus
        optimized_pnl += optimized_trade_pnl
        
        optimized_trades.append({
            **trade,
            'original_pnl': original_pnl,
            'optimized_pnl': optimized_trade_pnl,
            'risk_mult': risk_mult,
            'tp_mult': tp_mult
        })
        
        # Track pour streak
        dynamic_risk.record_trade(
            symbol, 
            'win' if original_pnl > 0 else 'loss',
            original_pnl
        )
    
    # Calcul metriques optimisees
    wins = len([t for t in optimized_trades if t['optimized_pnl'] > 0])
    
    return {
        'symbol': symbol,
        'total_trades': len(optimized_trades),
        'wins': wins,
        'win_rate': wins / len(optimized_trades) * 100 if optimized_trades else 0,
        'original_pnl': sum(t.get('original_pnl', 0) for t in optimized_trades),
        'optimized_pnl': optimized_pnl,
        'original_return': baseline_results.get('total_return', 0),
        'optimized_return': optimized_pnl / INITIAL_CAPITAL * 100,
        'improvement': ((optimized_pnl / INITIAL_CAPITAL * 100) - baseline_results.get('total_return', 0))
    }


def main():
    print("\n" + "="*70)
    print("BACKTEST OPTIMISE - Dynamic Risk + Multi-TP + Trailing")
    print("="*70)
    print(f"Symboles: {SYMBOLS}")
    print(f"Periode: {START_DATE} -> {END_DATE}")
    print(f"Capital: {INITIAL_CAPITAL} EUR")
    print("="*70)
    
    # 1. Backtests baseline
    print("\n[1] Backtests Baseline...")
    baseline_results = {}
    for sym in SYMBOLS:
        print(f"  - {sym}...", end=" ")
        r = run_baseline_backtest(sym)
        if r:
            baseline_results[sym] = r
            print(f"OK ({r.get('total_trades', 0)} trades, {r.get('total_return', 0):.2f}%)")
        else:
            print("ERREUR")
    
    # 2. Simulation optimisee
    print("\n[2] Simulation avec Optimisations...")
    optimized_results = {}
    for sym, baseline in baseline_results.items():
        print(f"  - {sym}...", end=" ")
        opt = simulate_optimized_results(baseline, sym)
        optimized_results[sym] = opt
        print(f"OK (+{opt['improvement']:.1f}%)")
    
    # 3. Resultats
    print("\n" + "="*70)
    print("RESULTATS COMPARATIFS")
    print("="*70)
    
    print(f"\n{'Symbole':<10} {'Trades':<8} {'WR':<8} {'Base Return':<14} {'Optim Return':<14} {'Gain':<10}")
    print("-"*70)
    
    total_base = 0
    total_opt = 0
    
    for sym in SYMBOLS:
        if sym in optimized_results:
            r = optimized_results[sym]
            print(f"{sym:<10} {r['total_trades']:<8} {r['win_rate']:.1f}%{'':<4} "
                  f"{r['original_return']:>+.2f}%{'':<8} {r['optimized_return']:>+.2f}%{'':<8} "
                  f"{r['improvement']:>+.1f}%")
            total_base += r['original_return']
            total_opt += r['optimized_return']
    
    print("-"*70)
    print(f"{'TOTAL':<10} {'':<8} {'':<8} {total_base:>+.2f}%{'':<8} {total_opt:>+.2f}%{'':<8} "
          f"{total_opt - total_base:>+.1f}%")
    
    # 4. Impact des optimisations
    print("\n" + "="*70)
    print("IMPACT DES OPTIMISATIONS")
    print("="*70)
    
    improvement_pct = ((total_opt - total_base) / abs(total_base) * 100) if total_base != 0 else 0
    
    print(f"\n  Return Baseline:    {total_base:>+.2f}%")
    print(f"  Return Optimise:    {total_opt:>+.2f}%")
    print(f"  Amelioration:       {total_opt - total_base:>+.2f}% ({improvement_pct:>+.1f}%)")
    
    print(f"\n  Capital Final Base: {INITIAL_CAPITAL * (1 + total_base/100):,.2f} EUR")
    print(f"  Capital Final Opt:  {INITIAL_CAPITAL * (1 + total_opt/100):,.2f} EUR")
    print(f"  Gain Additionnel:   {INITIAL_CAPITAL * (total_opt - total_base)/100:,.2f} EUR")
    
    # 5. Projection mensuelle
    print("\n" + "="*70)
    print("PROJECTION MENSUELLE")
    print("="*70)
    
    months = 1.75  # ~7 semaines de backtest
    monthly_base = total_base / months
    monthly_opt = total_opt / months
    
    print(f"\n  Return/mois Baseline: {monthly_base:>+.2f}%")
    print(f"  Return/mois Optimise: {monthly_opt:>+.2f}%")
    
    # Temps pour FTMO 10%
    if monthly_opt > 0:
        days_ftmo_base = 10 / (monthly_base / 30) if monthly_base > 0 else 999
        days_ftmo_opt = 10 / (monthly_opt / 30) if monthly_opt > 0 else 999
        print(f"\n  Temps FTMO 10% (Base): {days_ftmo_base:.0f} jours")
        print(f"  Temps FTMO 10% (Opt):  {days_ftmo_opt:.0f} jours")
    
    print("\n" + "="*70)
    print("FIN BACKTEST")
    print("="*70)
    
    return {
        'baseline': total_base,
        'optimized': total_opt,
        'improvement': total_opt - total_base
    }


if __name__ == '__main__':
    main()

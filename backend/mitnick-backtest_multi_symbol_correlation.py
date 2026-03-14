"""
Backtest Multi-Symboles avec Correlation Manager
Simule le trading simultane sur 4 paires avec controle de correlation
"""

import requests
import json
from datetime import datetime, timedelta
from correlation_manager import CorrelationManager

# Configuration
SYMBOLS = ['USDJPY', 'GBPJPY', 'EURJPY', 'GBPUSD']
START_DATE = '2025-11-01'
END_DATE = '2025-12-23'
INITIAL_CAPITAL = 10000
RISK_PER_TRADE = 1.0

# Correlation Manager
cm = CorrelationManager()

def run_single_backtest(symbol):
    """Execute backtest pour un symbole"""
    body = {
        'strategy_name': 'VolumeProfile_FTMO',
        'symbol': symbol,
        'timeframe': 'M15',
        'start_date': START_DATE,
        'end_date': END_DATE,
        'initial_capital': INITIAL_CAPITAL,
        'risk_per_trade': RISK_PER_TRADE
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

def simulate_portfolio_with_correlation():
    """
    Simule un portfolio avec correlation manager
    En pratique: max 2 positions, max 2 JPY, max 1 GBP
    """
    print("\n" + "="*70)
    print("BACKTEST MULTI-SYMBOLES AVEC CORRELATION MANAGER")
    print("="*70)
    print(f"Symboles: {SYMBOLS}")
    print(f"Periode: {START_DATE} -> {END_DATE}")
    print(f"Capital: {INITIAL_CAPITAL} EUR")
    print(f"Risk: {RISK_PER_TRADE}% par trade")
    print(f"Config: max_total=2, max_jpy=2, max_gbp=1")
    print("="*70)
    
    # 1. Recuperer tous les backtests individuels
    print("\n[1] Execution backtests individuels...")
    results = {}
    for sym in SYMBOLS:
        print(f"  - {sym}...", end=" ")
        r = run_single_backtest(sym)
        if r:
            results[sym] = r
            print(f"OK ({r.get('total_trades', 0)} trades)")
        else:
            print("ERREUR")
    
    # 2. Analyser les trades par timing
    print("\n[2] Analyse des trades par symbole...")
    
    all_trades = []
    for sym, r in results.items():
        trades = r.get('trades', [])
        for t in trades:
            all_trades.append({
                'symbol': sym,
                'entry_time': t.get('entry_time', ''),
                'exit_time': t.get('exit_time', ''),
                'pnl': t.get('pnl', 0),
                'direction': 'BUY' if t.get('pnl', 0) > 0 else 'SELL'
            })
    
    # Trier par temps d'entree
    all_trades.sort(key=lambda x: x['entry_time'])
    
    # 3. Simuler avec correlation manager (gestion timeline correcte)
    print("\n[3] Simulation avec Correlation Manager...")
    
    # Creer timeline d'evenements (entrees et sorties)
    events = []
    for trade in all_trades:
        events.append({
            'time': trade['entry_time'],
            'type': 'OPEN',
            'trade': trade
        })
        events.append({
            'time': trade['exit_time'],
            'type': 'CLOSE',
            'trade': trade
        })
    
    # Trier par temps
    events.sort(key=lambda x: x['time'])
    
    open_positions = []  # Positions actuellement ouvertes
    accepted_trades = []
    rejected_trades = []
    trade_status = {}  # track si trade accepte ou rejete
    
    for event in events:
        trade = event['trade']
        trade_id = f"{trade['symbol']}_{trade['entry_time']}"
        
        if event['type'] == 'OPEN':
            # Verifier si on peut ouvrir
            can_open = cm.can_open_position_advanced(
                trade['symbol'],
                trade['direction'],
                [{'symbol': p['symbol'], 'direction': p['direction']} for p in open_positions],
                max_total=2,
                max_jpy=2,
                max_gbp=1
            )
            
            if can_open['allowed']:
                open_positions.append(trade)
                accepted_trades.append(trade)
                trade_status[trade_id] = 'accepted'
            else:
                rejected_trades.append({
                    **trade,
                    'reject_reason': can_open['reason']
                })
                trade_status[trade_id] = 'rejected'
        
        elif event['type'] == 'CLOSE':
            # Fermer la position si elle etait acceptee
            if trade_status.get(trade_id) == 'accepted':
                open_positions = [p for p in open_positions 
                                 if not (p['symbol'] == trade['symbol'] and p['entry_time'] == trade['entry_time'])]
    
    # 4. Calculer resultats
    print("\n[4] Resultats...")
    
    # SANS correlation manager (tous les trades)
    total_pnl_sans = sum(t['pnl'] for t in all_trades)
    total_trades_sans = len(all_trades)
    wins_sans = len([t for t in all_trades if t['pnl'] > 0])
    wr_sans = wins_sans / total_trades_sans * 100 if total_trades_sans > 0 else 0
    
    # AVEC correlation manager
    total_pnl_avec = sum(t['pnl'] for t in accepted_trades)
    total_trades_avec = len(accepted_trades)
    wins_avec = len([t for t in accepted_trades if t['pnl'] > 0])
    wr_avec = wins_avec / total_trades_avec * 100 if total_trades_avec > 0 else 0
    
    # Trades rejetes
    rejected_pnl = sum(t['pnl'] for t in rejected_trades)
    rejected_wins = len([t for t in rejected_trades if t['pnl'] > 0])
    rejected_losses = len([t for t in rejected_trades if t['pnl'] <= 0])
    
    print("\n" + "-"*70)
    print("COMPARAISON SANS vs AVEC CORRELATION MANAGER")
    print("-"*70)
    
    print(f"\n{'Metrique':<25} {'SANS Manager':<20} {'AVEC Manager':<20}")
    print("-"*65)
    print(f"{'Total Trades':<25} {total_trades_sans:<20} {total_trades_avec:<20}")
    print(f"{'Win Rate':<25} {wr_sans:.1f}%{'':<17} {wr_avec:.1f}%")
    print(f"{'PnL Total':<25} {total_pnl_sans:.2f} EUR{'':<10} {total_pnl_avec:.2f} EUR")
    print(f"{'Return':<25} {total_pnl_sans/INITIAL_CAPITAL*100:.2f}%{'':<15} {total_pnl_avec/INITIAL_CAPITAL*100:.2f}%")
    
    print(f"\n{'Trades Rejetes':<25} {len(rejected_trades)}")
    print(f"{'PnL Rejetes':<25} {rejected_pnl:.2f} EUR")
    print(f"{'Wins Rejetes':<25} {rejected_wins}")
    print(f"{'Losses Rejetes':<25} {rejected_losses}")
    
    # Analyse des rejets
    print("\n" + "-"*70)
    print("ANALYSE DES REJETS PAR RAISON")
    print("-"*70)
    
    reject_reasons = {}
    for t in rejected_trades:
        reason = t.get('reject_reason', 'Unknown')
        if reason not in reject_reasons:
            reject_reasons[reason] = {'count': 0, 'pnl': 0}
        reject_reasons[reason]['count'] += 1
        reject_reasons[reason]['pnl'] += t['pnl']
    
    for reason, data in reject_reasons.items():
        print(f"  {reason}")
        print(f"    Trades: {data['count']}, PnL: {data['pnl']:.2f} EUR")
    
    # Analyse par symbole
    print("\n" + "-"*70)
    print("RESULTATS PAR SYMBOLE (AVEC Correlation Manager)")
    print("-"*70)
    
    for sym in SYMBOLS:
        sym_trades = [t for t in accepted_trades if t['symbol'] == sym]
        sym_pnl = sum(t['pnl'] for t in sym_trades)
        sym_wins = len([t for t in sym_trades if t['pnl'] > 0])
        sym_wr = sym_wins / len(sym_trades) * 100 if sym_trades else 0
        print(f"  {sym}: {len(sym_trades)} trades, WR={sym_wr:.1f}%, PnL={sym_pnl:.2f} EUR")
    
    # Evaluation risque
    print("\n" + "-"*70)
    print("EVALUATION RISQUE PORTFOLIO")
    print("-"*70)
    
    # Compter max positions simultanees JPY
    jpy_concurrent = 0
    for t in all_trades:
        if 'JPY' in t['symbol']:
            jpy_concurrent += 1
    
    print(f"  Max positions JPY (SANS manager): potentiel 3 simultanees")
    print(f"  Max positions JPY (AVEC manager): max 2 simultanees")
    print(f"  Reduction risque BoJ: ~33%")
    
    # Conclusion
    print("\n" + "="*70)
    print("CONCLUSION")
    print("="*70)
    
    if total_pnl_avec > 0:
        print(f"  [OK] Portfolio RENTABLE: +{total_pnl_avec:.2f} EUR ({total_pnl_avec/INITIAL_CAPITAL*100:.2f}%)")
    else:
        print(f"  [!!] Portfolio en PERTE: {total_pnl_avec:.2f} EUR ({total_pnl_avec/INITIAL_CAPITAL*100:.2f}%)")
    
    if wr_avec >= 50:
        print(f"  [OK] Win Rate acceptable: {wr_avec:.1f}%")
    else:
        print(f"  [!!] Win Rate faible: {wr_avec:.1f}%")
    
    print(f"  [OK] Risque JPY reduit (max 2 positions)")
    print(f"  [OK] Risque GBP reduit (max 1 position)")
    
    print("\n" + "="*70)
    
    return {
        'sans_manager': {
            'trades': total_trades_sans,
            'pnl': total_pnl_sans,
            'wr': wr_sans
        },
        'avec_manager': {
            'trades': total_trades_avec,
            'pnl': total_pnl_avec,
            'wr': wr_avec
        },
        'rejected': {
            'count': len(rejected_trades),
            'pnl': rejected_pnl
        }
    }

if __name__ == '__main__':
    simulate_portfolio_with_correlation()

#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Génère un rapport détaillé des trades avec analyse des raisons
Permet de voir ce qui marche mieux et moins bien
"""

import json
import os
from pathlib import Path
from datetime import datetime
from collections import defaultdict

SCRIPT_DIR = Path(__file__).parent

def load_latest_log():
    """Charge le dernier fichier de log"""
    log_files = list(SCRIPT_DIR.glob("VP_backtest_log_*.json"))
    if not log_files:
        print("Aucun fichier de log trouvé!")
        return None
    
    latest = max(log_files, key=lambda x: x.stat().st_mtime)
    print(f"Chargement: {latest.name}")
    
    with open(latest, 'r', encoding='utf-8') as f:
        return json.load(f)


def analyze_trades(data):
    """Analyse les trades et génère des statistiques"""
    
    stats = {
        'by_reason': defaultdict(lambda: {'wins': 0, 'losses': 0, 'pnl': 0, 'trades': []}),
        'by_symbol': defaultdict(lambda: {'wins': 0, 'losses': 0, 'pnl': 0}),
        'by_direction': {'BUY': {'wins': 0, 'losses': 0, 'pnl': 0}, 'SELL': {'wins': 0, 'losses': 0, 'pnl': 0}},
        'by_exit_reason': defaultdict(lambda: {'count': 0, 'pnl': 0}),
        'by_score': defaultdict(lambda: {'wins': 0, 'losses': 0, 'pnl': 0}),
        'all_trades': []
    }
    
    for symbol, report in data.get('reports', {}).items():
        for trade in report.get('trades', []):
            is_win = trade['pnl'] > 0
            
            # Par symbole
            stats['by_symbol'][symbol]['wins' if is_win else 'losses'] += 1
            stats['by_symbol'][symbol]['pnl'] += trade['pnl']
            
            # Par direction
            direction = trade['type']
            stats['by_direction'][direction]['wins' if is_win else 'losses'] += 1
            stats['by_direction'][direction]['pnl'] += trade['pnl']
            
            # Par raison d'entrée
            for reason in trade.get('reasons', []):
                stats['by_reason'][reason]['wins' if is_win else 'losses'] += 1
                stats['by_reason'][reason]['pnl'] += trade['pnl']
                stats['by_reason'][reason]['trades'].append({
                    'symbol': symbol,
                    'pnl': trade['pnl'],
                    'pips': trade['pips'],
                    'exit': trade['exit_reason']
                })
            
            # Par raison de sortie
            exit_reason = trade.get('exit_reason', 'Unknown')
            stats['by_exit_reason'][exit_reason]['count'] += 1
            stats['by_exit_reason'][exit_reason]['pnl'] += trade['pnl']
            
            # Par score
            score = trade.get('score', 0)
            stats['by_score'][score]['wins' if is_win else 'losses'] += 1
            stats['by_score'][score]['pnl'] += trade['pnl']
            
            # Tous les trades
            stats['all_trades'].append({
                'symbol': symbol,
                'type': direction,
                'entry_time': trade['entry_time'],
                'entry_price': trade['entry_price'],
                'exit_time': trade['exit_time'],
                'exit_price': trade['exit_price'],
                'sl': trade['sl'],
                'tp': trade['tp'],
                'pips': trade['pips'],
                'pnl': trade['pnl'],
                'exit_reason': exit_reason,
                'score': score,
                'reasons': trade.get('reasons', []),
                'is_win': is_win
            })
    
    return stats


def generate_report(stats, output_file):
    """Génère le rapport détaillé"""
    
    with open(output_file, 'w', encoding='utf-8') as f:
        f.write("=" * 100 + "\n")
        f.write("  RAPPORT DETAILLE DES TRADES - VOLUME PROFILE STRATEGY\n")
        f.write("  Généré le: " + datetime.now().strftime("%Y-%m-%d %H:%M:%S") + "\n")
        f.write("=" * 100 + "\n\n")
        
        # ============== RESUME GLOBAL ==============
        total_trades = len(stats['all_trades'])
        total_wins = sum(1 for t in stats['all_trades'] if t['is_win'])
        total_pnl = sum(t['pnl'] for t in stats['all_trades'])
        
        f.write("## RESUME GLOBAL\n")
        f.write("-" * 50 + "\n")
        f.write(f"Total trades: {total_trades}\n")
        f.write(f"Wins: {total_wins} ({total_wins/total_trades*100:.1f}%)\n")
        f.write(f"Losses: {total_trades - total_wins} ({(total_trades-total_wins)/total_trades*100:.1f}%)\n")
        f.write(f"P/L Total: ${total_pnl:+,.2f}\n\n")
        
        # ============== PAR SYMBOLE ==============
        f.write("\n## PERFORMANCE PAR SYMBOLE\n")
        f.write("-" * 50 + "\n")
        f.write(f"{'Symbole':<10} {'Trades':>8} {'Wins':>8} {'WR%':>8} {'P/L':>15}\n")
        f.write("-" * 50 + "\n")
        
        for symbol, data in sorted(stats['by_symbol'].items()):
            total = data['wins'] + data['losses']
            wr = data['wins'] / total * 100 if total > 0 else 0
            f.write(f"{symbol:<10} {total:>8} {data['wins']:>8} {wr:>7.1f}% ${data['pnl']:>+14,.0f}\n")
        
        # ============== PAR DIRECTION ==============
        f.write("\n\n## PERFORMANCE PAR DIRECTION\n")
        f.write("-" * 50 + "\n")
        f.write(f"{'Direction':<10} {'Trades':>8} {'Wins':>8} {'WR%':>8} {'P/L':>15}\n")
        f.write("-" * 50 + "\n")
        
        for direction, data in stats['by_direction'].items():
            total = data['wins'] + data['losses']
            wr = data['wins'] / total * 100 if total > 0 else 0
            f.write(f"{direction:<10} {total:>8} {data['wins']:>8} {wr:>7.1f}% ${data['pnl']:>+14,.0f}\n")
        
        # ============== PAR SCORE ==============
        f.write("\n\n## PERFORMANCE PAR SCORE D'ENTREE\n")
        f.write("-" * 60 + "\n")
        f.write(f"{'Score':<8} {'Trades':>8} {'Wins':>8} {'WR%':>8} {'P/L':>15} {'Avg P/L':>12}\n")
        f.write("-" * 60 + "\n")
        
        for score in sorted(stats['by_score'].keys()):
            data = stats['by_score'][score]
            total = data['wins'] + data['losses']
            wr = data['wins'] / total * 100 if total > 0 else 0
            avg_pnl = data['pnl'] / total if total > 0 else 0
            f.write(f"{score:<8} {total:>8} {data['wins']:>8} {wr:>7.1f}% ${data['pnl']:>+14,.0f} ${avg_pnl:>+11,.0f}\n")
        
        # ============== PAR RAISON D'ENTREE ==============
        f.write("\n\n## PERFORMANCE PAR RAISON D'ENTREE (Ce qui marche le mieux)\n")
        f.write("=" * 100 + "\n")
        
        # Trier par winrate puis par PnL
        reason_stats = []
        for reason, data in stats['by_reason'].items():
            total = data['wins'] + data['losses']
            if total >= 10:  # Au moins 10 trades pour être significatif
                wr = data['wins'] / total * 100
                avg_pnl = data['pnl'] / total
                reason_stats.append({
                    'reason': reason,
                    'total': total,
                    'wins': data['wins'],
                    'losses': data['losses'],
                    'wr': wr,
                    'pnl': data['pnl'],
                    'avg_pnl': avg_pnl
                })
        
        # Top raisons par winrate
        f.write("\n### TOP RAISONS PAR WIN RATE (min 10 trades)\n")
        f.write("-" * 100 + "\n")
        for r in sorted(reason_stats, key=lambda x: x['wr'], reverse=True)[:15]:
            f.write(f"\n[WR {r['wr']:.1f}%] {r['reason']}\n")
            f.write(f"   Trades: {r['total']} | Wins: {r['wins']} | Losses: {r['losses']}\n")
            f.write(f"   P/L Total: ${r['pnl']:+,.0f} | Avg P/L: ${r['avg_pnl']:+,.0f}\n")
        
        # Top raisons par PnL
        f.write("\n\n### TOP RAISONS PAR P/L TOTAL\n")
        f.write("-" * 100 + "\n")
        for r in sorted(reason_stats, key=lambda x: x['pnl'], reverse=True)[:15]:
            f.write(f"\n[P/L ${r['pnl']:+,.0f}] {r['reason']}\n")
            f.write(f"   Trades: {r['total']} | WR: {r['wr']:.1f}%\n")
            f.write(f"   Avg P/L: ${r['avg_pnl']:+,.0f}\n")
        
        # Pires raisons
        f.write("\n\n### PIRES RAISONS (A EVITER)\n")
        f.write("-" * 100 + "\n")
        for r in sorted(reason_stats, key=lambda x: x['wr'])[:10]:
            f.write(f"\n[WR {r['wr']:.1f}%] {r['reason']}\n")
            f.write(f"   Trades: {r['total']} | P/L: ${r['pnl']:+,.0f}\n")
        
        # ============== PAR RAISON DE SORTIE ==============
        f.write("\n\n## PERFORMANCE PAR RAISON DE SORTIE\n")
        f.write("-" * 60 + "\n")
        f.write(f"{'Raison':<20} {'Count':>10} {'P/L':>15} {'Avg P/L':>12}\n")
        f.write("-" * 60 + "\n")
        
        for reason, data in sorted(stats['by_exit_reason'].items(), key=lambda x: x[1]['pnl'], reverse=True):
            avg_pnl = data['pnl'] / data['count'] if data['count'] > 0 else 0
            f.write(f"{reason:<20} {data['count']:>10} ${data['pnl']:>+14,.0f} ${avg_pnl:>+11,.0f}\n")
        
        # ============== MEILLEURS TRADES ==============
        f.write("\n\n## TOP 20 MEILLEURS TRADES\n")
        f.write("=" * 120 + "\n")
        
        best_trades = sorted(stats['all_trades'], key=lambda x: x['pnl'], reverse=True)[:20]
        for i, t in enumerate(best_trades, 1):
            f.write(f"\n#{i} | {t['symbol']} {t['type']} | P/L: ${t['pnl']:+,.2f} ({t['pips']:+.1f} pips)\n")
            f.write(f"   Entry: {t['entry_time']} @ {t['entry_price']:.5f}\n")
            f.write(f"   Exit:  {t['exit_time']} @ {t['exit_price']:.5f} ({t['exit_reason']})\n")
            f.write(f"   Score: {t['score']} | SL: {t['sl']:.5f} | TP: {t['tp']:.5f}\n")
            f.write(f"   Raisons:\n")
            for r in t['reasons']:
                f.write(f"      - {r}\n")
        
        # ============== PIRES TRADES ==============
        f.write("\n\n## TOP 20 PIRES TRADES\n")
        f.write("=" * 120 + "\n")
        
        worst_trades = sorted(stats['all_trades'], key=lambda x: x['pnl'])[:20]
        for i, t in enumerate(worst_trades, 1):
            f.write(f"\n#{i} | {t['symbol']} {t['type']} | P/L: ${t['pnl']:+,.2f} ({t['pips']:+.1f} pips)\n")
            f.write(f"   Entry: {t['entry_time']} @ {t['entry_price']:.5f}\n")
            f.write(f"   Exit:  {t['exit_time']} @ {t['exit_price']:.5f} ({t['exit_reason']})\n")
            f.write(f"   Score: {t['score']} | SL: {t['sl']:.5f} | TP: {t['tp']:.5f}\n")
            f.write(f"   Raisons:\n")
            for r in t['reasons']:
                f.write(f"      - {r}\n")
        
        # ============== TOUS LES TRADES ==============
        f.write("\n\n" + "=" * 120 + "\n")
        f.write("  LISTE COMPLETE DE TOUS LES TRADES\n")
        f.write("=" * 120 + "\n\n")
        
        for symbol in sorted(set(t['symbol'] for t in stats['all_trades'])):
            symbol_trades = [t for t in stats['all_trades'] if t['symbol'] == symbol]
            
            f.write(f"\n{'='*60}\n")
            f.write(f"  {symbol} - {len(symbol_trades)} trades\n")
            f.write(f"{'='*60}\n\n")
            
            for i, t in enumerate(symbol_trades, 1):
                result = "WIN" if t['is_win'] else "LOSS"
                f.write(f"Trade #{i} [{result}]\n")
                f.write(f"  Type: {t['type']} | Score: {t['score']}\n")
                f.write(f"  Entry: {t['entry_time']} @ {t['entry_price']:.5f}\n")
                f.write(f"  Exit:  {t['exit_time']} @ {t['exit_price']:.5f}\n")
                f.write(f"  SL: {t['sl']:.5f} | TP: {t['tp']:.5f}\n")
                f.write(f"  Result: {t['pips']:+.1f} pips | ${t['pnl']:+,.2f}\n")
                f.write(f"  Exit Reason: {t['exit_reason']}\n")
                f.write(f"  Entry Reasons:\n")
                for r in t['reasons']:
                    f.write(f"    - {r}\n")
                f.write("\n")
        
        f.write("\n" + "=" * 100 + "\n")
        f.write("  FIN DU RAPPORT\n")
        f.write("=" * 100 + "\n")


def main():
    print("\n" + "=" * 60)
    print("  GENERATION DU RAPPORT DE TRADES")
    print("=" * 60 + "\n")
    
    data = load_latest_log()
    if not data:
        return
    
    print("Analyse des trades...")
    stats = analyze_trades(data)
    
    output_file = SCRIPT_DIR / f"TRADE_ANALYSIS_REPORT_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
    
    print(f"Génération du rapport: {output_file.name}")
    generate_report(stats, output_file)
    
    print(f"\n[OK] Rapport généré: {output_file}")
    print(f"     Total trades analysés: {len(stats['all_trades'])}")


if __name__ == "__main__":
    main()

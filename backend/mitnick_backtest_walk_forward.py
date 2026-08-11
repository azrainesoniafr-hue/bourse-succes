#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
BACKTEST WALK-FORWARD - Identique au Live Trading
===================================================
Backtest rigoureux avec analyse MTF (H4→M15→M5) identique au live.
Utilise FTMO_SMC_ICT_BEST.py pour la génération de signaux.

Caractéristiques:
- Walk-Forward Analysis: une bougie à la fois, pas de look-ahead bias
- Multi-TimeFrame: H4 (tendance) → M15 (signal) → M5 (confirmation)
- Signal Logging: TOUS les signaux loggés (BUY/SELL/HOLD)
- Debug intelligent: affiche progression et métriques clés
- Période par défaut: Décembre 2025 (01-12-2025 au 31-12-2025)
"""

import sys
import os
from pathlib import Path
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple
import logging

# Setup paths
ROOT_DIR   = Path(__file__).parent.parent          # project root (parent of backend/)
BACKEND_DIR = Path(__file__).parent                 # backend/
sys.path.insert(0, str(ROOT_DIR))
sys.path.insert(0, str(BACKEND_DIR))

# Import FTMO_SMC_ICT_BEST strategy
from FTMO_SMC_ICT_BEST import (
    calculate_indicators,
    analyze_signal,
    calculate_sl_tp,
    calculate_position_size,
    get_trading_signal,
    SYMBOL_CONFIGS,
    INITIAL_CAPITAL,
    RISK_PER_TRADE
)

# Import MT5 for data fetching
import mt5_mock

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    datefmt='%H:%M:%S'
)
logger = logging.getLogger(__name__)


class BacktestWalkForward:
    """
    Backtest Walk-Forward avec analyse MTF identique au live
    """
    
    def __init__(self, symbol: str, start_date: str, end_date: str, 
                 initial_capital: float = INITIAL_CAPITAL):
        """
        Args:
            symbol: Symbole à backtester (ex: EURUSD, XAUUSD, US100)
            start_date: Date de début (YYYY-MM-DD)
            end_date: Date de fin (YYYY-MM-DD)
            initial_capital: Capital initial
        """
        self.symbol = symbol.replace('.cash', '')  # Normaliser
        self.start_date = pd.to_datetime(start_date)
        self.end_date = pd.to_datetime(end_date)
        self.initial_capital = initial_capital
        
        # Vérifier si symbole supporté
        if self.symbol not in SYMBOL_CONFIGS:
            raise ValueError(f"Symbole {self.symbol} non supporté. Disponibles: {list(SYMBOL_CONFIGS.keys())}")
        
        self.config = SYMBOL_CONFIGS[self.symbol]
        if not self.config['enabled']:
            logger.warning(f"⚠️ {self.symbol} est désactivé dans la config")
        
        # Résultats
        self.capital = initial_capital
        self.trades = []
        self.signal_logs = []
        self.equity_curve = []
        
        # Position actuelle
        self.position = None

        # ── Règles FTMO / réalistes ────────────────────────────────────────
        self.max_trades_per_day   = 3    # FTMO max 3 trades/jour/symbole
        self.min_gap_minutes     = 60   # min 1h entre cloture et nouveau trade
        self.max_positions       = 1    # 1 position max par symbole
        self._last_exit_time     = None
        self._trades_today      = 0
        self._current_date       = None
        self._pending_signal     = None   # signal en attente après gap

        # Statistiques
        self.signals_checked = 0
        self.signals_buy = 0
        self.signals_sell = 0
        self.signals_hold = 0
        
        logger.info(f"🎯 Backtest Walk-Forward initialisé")
        logger.info(f"   Symbole: {self.symbol}")
        logger.info(f"   Période: {start_date} → {end_date}")
        logger.info(f"   Capital: ${initial_capital:,.2f}")
    
    def fetch_mtf_data(self) -> Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
        """
        Récupère les données Multi-TimeFrame (H4, M15, M5)
        Identique au live trading
        
        Returns:
            Tuple[df_h4, df_m15, df_m5]
        """
        logger.info(f"📊 Chargement données MTF pour {self.symbol}...")
        
        # Initialiser mt5_mock si pas déjà fait
        if not mt5_mock._state.connected:
            mt5_mock.initialize()
            logger.info("   ✅ MT5 Mock initialisé")
        
        # Symbole pour MT5
        mt5_symbol = self.symbol
        if self.symbol in ['US100', 'US500', 'US30']:
            mt5_symbol = f"{self.symbol}.cash"
        
        # Ajouter marge pour les indicateurs (lookback period)
        start_with_margin = self.start_date - timedelta(days=60)
        
        # H4: Analyse tendance HTF
        rates_h4 = mt5_mock.copy_rates_range(
            mt5_symbol,
            mt5_mock.TIMEFRAME_H4,
            start_with_margin,
            self.end_date
        )
        if rates_h4 is None or len(rates_h4) == 0:
            raise Exception(f"Pas de données H4 pour {mt5_symbol}")
        
        df_h4 = pd.DataFrame(rates_h4)
        df_h4['time'] = pd.to_datetime(df_h4['time'], unit='s')
        df_h4.set_index('time', inplace=True)
        logger.info(f"   ✅ H4: {len(df_h4)} bougies")
        
        # M15: Timeframe principal pour signaux
        rates_m15 = mt5_mock.copy_rates_range(
            mt5_symbol,
            mt5_mock.TIMEFRAME_M15,
            start_with_margin,
            self.end_date
        )
        if rates_m15 is None or len(rates_m15) == 0:
            raise Exception(f"Pas de données M15 pour {mt5_symbol}")
        
        df_m15 = pd.DataFrame(rates_m15)
        df_m15['time'] = pd.to_datetime(df_m15['time'], unit='s')
        df_m15.set_index('time', inplace=True)
        logger.info(f"   ✅ M15: {len(df_m15)} bougies")
        
        # M5: Confirmation fine timing
        rates_m5 = mt5_mock.copy_rates_range(
            mt5_symbol,
            mt5_mock.TIMEFRAME_M5,
            start_with_margin,
            self.end_date
        )
        if rates_m5 is None or len(rates_m5) == 0:
            raise Exception(f"Pas de données M5 pour {mt5_symbol}")
        
        df_m5 = pd.DataFrame(rates_m5)
        df_m5['time'] = pd.to_datetime(df_m5['time'], unit='s')
        df_m5.set_index('time', inplace=True)
        logger.info(f"   ✅ M5: {len(df_m5)} bougies")
        
        return df_h4, df_m15, df_m5
    
    def run(self) -> Dict:
        """
        Exécute le backtest Walk-Forward
        
        Returns:
            Dict avec résultats détaillés
        """
        logger.info(f"\n{'='*70}")
        logger.info(f"🚀 DÉMARRAGE BACKTEST WALK-FORWARD")
        logger.info(f"{'='*70}\n")
        
        # 1. Charger données MTF
        df_h4, df_m15, df_m5 = self.fetch_mtf_data()
        
        # 2. Calculer indicateurs (une seule fois pour toutes les bougies)
        logger.info(f"📈 Calcul des indicateurs techniques...")
        df_h4 = calculate_indicators(df_h4)
        df_m15 = calculate_indicators(df_m15)
        df_m5 = calculate_indicators(df_m5)
        logger.info(f"   ✅ Indicateurs calculés")
        
        # 3. Filtrer période de backtest (après calcul indicateurs)
        df_m15_backtest = df_m15[
            (df_m15.index >= self.start_date) & 
            (df_m15.index <= self.end_date)
        ]
        
        total_candles = len(df_m15_backtest)
        logger.info(f"\n📊 Période backtest: {total_candles} bougies M15")
        logger.info(f"   Du: {df_m15_backtest.index[0]}")
        logger.info(f"   Au: {df_m15_backtest.index[-1]}")
        
        # 4. Walk-Forward Analysis: bougie par bougie
        logger.info(f"\n🔄 Walk-Forward Analysis en cours...")
        logger.info(f"{'─'*70}\n")
        
        # Progress tracking
        last_progress = 0
        checkpoint_interval = max(1, total_candles // 20)  # 5% intervals
        
        for idx_backtest, (current_time, row_m15) in enumerate(df_m15_backtest.iterrows()):
            # ⚠️ CRITIQUE: Simuler qu'on ne connaît PAS la bougie actuelle
            # On utilise seulement les bougies FERMÉES avant current_time
            
            # Indices pour chaque TF (toutes les bougies AVANT current_time)
            idx_m15 = df_m15.index.get_loc(current_time)
            
            # Vérifier qu'on a assez de données historiques
            if idx_m15 < 50:
                continue
            
            self.signals_checked += 1
            
            # 5. Analyser signal (SANS regarder la bougie actuelle)
            analysis = analyze_signal(
                df_h4=df_h4,
                df_m15=df_m15,
                df_m5=df_m5,
                idx_m15=idx_m15 - 1,  # ⚠️ -1 pour simuler "bougie actuelle inconnue"
                symbol=self.symbol
            )
            
            signal = analysis['signal']
            
            # Compter signaux
            if signal == 'BUY':
                self.signals_buy += 1
            elif signal == 'SELL':
                self.signals_sell += 1
            else:
                self.signals_hold += 1
            
            # 6. Logger signal (identique au live)
            current_price = row_m15['close']
            signal_log = {
                'timestamp': current_time,
                'strategy_name': 'SMC_ICT_BEST',
                'symbol': self.symbol,
                'timeframe': 'M15',
                'signal': signal,
                'signal_executed': False,
                'current_price': current_price,
                'score_bullish': analysis['score_bullish'],
                'score_bearish': analysis['score_bearish'],
                'entry_reasons': analysis.get('entry_reasons', []),
                'htf_analysis': analysis.get('htf_analysis', {}),
                'has_position': self.position is not None,
                'reason': f"Score: {analysis['score_bullish']}/{analysis['score_bearish']}"
            }
            
            # 7. Gestion position
            if self.position is not None:
                # Vérifier SL/TP
                profit = self._check_position_exit(row_m15, current_time)
                if profit is not None:
                    # Position fermée → mettre à jour les compteurs
                    self.position = None
                    self._last_exit_time = current_time
                    self._trades_today += 1

                    # Conserver le signal en attente pour la prochaine bougie
                    if signal in ['BUY', 'SELL']:
                        self._pending_signal = {
                            'signal': signal,
                            'current_price': current_price,
                            'analysis': analysis,
                        }

            # ── Règles FTMO / réalistes avant d'ouvrir ────────────────────────
            # Reset compteur journalier si nouveau jour
            current_day = current_time.date()
            if self._current_date != current_day:
                self._current_date = current_day
                self._trades_today = 0

            # 8. Ouvrir nouvelle position via signal en attente
            if self._pending_signal is not None and self.position is None:
                pending = self._pending_signal
                self._pending_signal = None  # consume immediately

                reject_reason = None

                # Règle 1: min gap entre trades
                if (self._last_exit_time is not None and
                        (current_time - self._last_exit_time).total_seconds() < self.min_gap_minutes * 60):
                    reject_reason = (f"Min gap not respected: "
                        f"{(current_time - self._last_exit_time).total_seconds() / 60:.0f} min "
                        f"since last close (min {self.min_gap_minutes} min required)")

                # Règle 2: max trades par jour
                elif self._trades_today >= self.max_trades_per_day:
                    reject_reason = (f"Max {self.max_trades_per_day} trades/day reached "
                        f"({self._trades_today} today)")

                if reject_reason:
                    # Re-injecter le signal pour la prochaine bougie
                    self._pending_signal = pending
                    signal_log['signal_executed'] = False
                    signal_log['reason'] = reject_reason
                else:
                    signal_type = pending['signal']
                    entry_price = current_price
                    sl, tp = calculate_sl_tp(
                        signal=signal_type,
                        entry_price=entry_price,
                        df_m15=df_m15,
                        idx=idx_m15 - 1,
                        symbol=self.symbol
                    )
                    size = calculate_position_size(
                        capital=self.capital,
                        entry_price=entry_price,
                        stop_loss=sl,
                        symbol=self.symbol
                    )
                    self.position = {
                        'type': signal_type,
                        'entry_price': entry_price,
                        'entry_time': current_time,
                        'stop_loss': sl,
                        'take_profit': tp,
                        'size': size,
                        'analysis': pending['analysis']
                    }
                    signal_log['signal_executed'] = True
                    signal_log['reason'] = f"Position opened: {signal_type} @ {entry_price:.5f}"
            elif signal in ['BUY', 'SELL'] and self.position is None and self._pending_signal is None:
                # Nouveau signal direct (pas de pending) — même logique
                reject_reason = None

                if (self._last_exit_time is not None and
                        (current_time - self._last_exit_time).total_seconds() < self.min_gap_minutes * 60):
                    reject_reason = (f"Min gap not respected: "
                        f"{(current_time - self._last_exit_time).total_seconds() / 60:.0f} min "
                        f"since last close (min {self.min_gap_minutes} min required)")

                elif self._trades_today >= self.max_trades_per_day:
                    reject_reason = (f"Max {self.max_trades_per_day} trades/day reached "
                        f"({self._trades_today} today)")

                if reject_reason:
                    # Stocker le signal en attente pour la prochaine bougie
                    self._pending_signal = {
                        'signal': signal,
                        'current_price': current_price,
                        'analysis': analysis,
                    }
                    signal_log['signal_executed'] = False
                    signal_log['reason'] = reject_reason
                else:
                    entry_price = current_price
                    sl, tp = calculate_sl_tp(
                        signal=signal,
                        entry_price=entry_price,
                        df_m15=df_m15,
                        idx=idx_m15 - 1,
                        symbol=self.symbol
                    )
                    size = calculate_position_size(
                        capital=self.capital,
                        entry_price=entry_price,
                        stop_loss=sl,
                        symbol=self.symbol
                    )
                    self.position = {
                        'type': signal,
                        'entry_price': entry_price,
                        'entry_time': current_time,
                        'stop_loss': sl,
                        'take_profit': tp,
                        'size': size,
                        'analysis': analysis
                    }
                    signal_log['signal_executed'] = True
                    signal_log['reason'] = f"Position opened: {signal} @ {entry_price:.5f}"
            
            self.signal_logs.append(signal_log)
            
            # 9. Equity curve
            current_equity = self.capital
            if self.position is not None:
                unrealized_pnl = self._calculate_unrealized_pnl(current_price)
                current_equity += unrealized_pnl
            
            self.equity_curve.append({
                'time': current_time,
                'equity': current_equity,
                'capital': self.capital
            })
            
            # 10. Progress tracking (minimaliste)
            progress = int((idx_backtest + 1) / total_candles * 100)
            if progress >= last_progress + 5:  # Every 5%
                self._print_progress(progress, current_time)
                last_progress = progress
        
        # 11. Fermer position ouverte si nécessaire
        if self.position is not None:
            final_price = df_m15_backtest.iloc[-1]['close']
            profit = self._close_position(final_price, df_m15_backtest.index[-1], reason="End of backtest")
        
        # 12. Calculer statistiques finales
        results = self._calculate_statistics()
        
        logger.info(f"\n{'='*70}")
        logger.info(f"✅ BACKTEST TERMINÉ")
        logger.info(f"{'='*70}\n")
        
        self._print_results(results)
        
        return results
    
    def _check_position_exit(self, candle: pd.Series, current_time: datetime) -> Optional[float]:
        """
        Vérifie si position doit être fermée (SL ou TP touché)
        
        Returns:
            Profit/Loss si position fermée, None sinon
        """
        if self.position is None:
            return None
        
        pos_type = self.position['type']
        entry = self.position['entry_price']
        sl = self.position['stop_loss']
        tp = self.position['take_profit']
        
        # Vérifier SL/TP avec high/low de la bougie
        if pos_type == 'BUY':
            # SL touché ?
            if candle['low'] <= sl:
                return self._close_position(sl, current_time, reason="Stop Loss")
            # TP touché ?
            elif candle['high'] >= tp:
                return self._close_position(tp, current_time, reason="Take Profit")
        else:  # SELL
            # SL touché ?
            if candle['high'] >= sl:
                return self._close_position(sl, current_time, reason="Stop Loss")
            # TP touché ?
            elif candle['low'] <= tp:
                return self._close_position(tp, current_time, reason="Take Profit")
        
        return None
    
    def _close_position(self, exit_price: float, exit_time: datetime, reason: str) -> float:
        """
        Ferme la position actuelle et enregistre le trade
        
        Returns:
            Profit/Loss du trade
        """
        pos_type = self.position['type']
        entry = self.position['entry_price']
        size = self.position['size']
        
        # Calculer P&L
        if pos_type == 'BUY':
            pnl_pips = (exit_price - entry) / self.config['pip_size']
        else:  # SELL
            pnl_pips = (entry - exit_price) / self.config['pip_size']
        
        pnl_dollars = pnl_pips * self.config['pip_value'] * size
        
        # Mettre à jour capital
        self.capital += pnl_dollars
        
        # Enregistrer trade
        trade = {
            'entry_time': self.position['entry_time'],
            'exit_time': exit_time,
            'type': pos_type,
            'entry_price': entry,
            'exit_price': exit_price,
            'size': size,
            'stop_loss': self.position['stop_loss'],
            'take_profit': self.position['take_profit'],
            'pnl_pips': pnl_pips,
            'pnl_dollars': pnl_dollars,
            'exit_reason': reason,
            'analysis': self.position.get('analysis', {})
        }
        
        self.trades.append(trade)
        
        return pnl_dollars
    
    def _calculate_unrealized_pnl(self, current_price: float) -> float:
        """Calcule le P&L non réalisé de la position actuelle"""
        if self.position is None:
            return 0.0
        
        pos_type = self.position['type']
        entry = self.position['entry_price']
        size = self.position['size']
        
        if pos_type == 'BUY':
            pnl_pips = (current_price - entry) / self.config['pip_size']
        else:
            pnl_pips = (entry - current_price) / self.config['pip_size']
        
        return pnl_pips * self.config['pip_value'] * size
    
    def _print_progress(self, progress: int, current_time: datetime):
        """Affiche progression (debug minimaliste)"""
        bar_length = 30
        filled = int(bar_length * progress / 100)
        bar = '█' * filled + '░' * (bar_length - filled)
        
        logger.info(
            f"[{bar}] {progress}% | "
            f"{current_time.strftime('%Y-%m-%d %H:%M')} | "
            f"Trades: {len(self.trades)} | "
            f"Capital: ${self.capital:,.0f}"
        )
    
    def _calculate_statistics(self) -> Dict:
        """Calcule statistiques détaillées du backtest"""
        
        if len(self.trades) == 0:
            return {
                'error': 'No trades executed',
                'total_signals': self.signals_checked,
                'signals_buy': self.signals_buy,
                'signals_sell': self.signals_sell,
                'signals_hold': self.signals_hold
            }
        
        # Trades gagnants/perdants
        winning_trades = [t for t in self.trades if t['pnl_dollars'] > 0]
        losing_trades = [t for t in self.trades if t['pnl_dollars'] <= 0]
        
        # P&L
        total_pnl = sum(t['pnl_dollars'] for t in self.trades)
        avg_win = np.mean([t['pnl_dollars'] for t in winning_trades]) if winning_trades else 0
        avg_loss = np.mean([t['pnl_dollars'] for t in losing_trades]) if losing_trades else 0
        
        # Win Rate
        win_rate = len(winning_trades) / len(self.trades) * 100 if self.trades else 0
        
        # Profit Factor
        gross_profit = sum(t['pnl_dollars'] for t in winning_trades)
        gross_loss = abs(sum(t['pnl_dollars'] for t in losing_trades))
        profit_factor = gross_profit / gross_loss if gross_loss > 0 else float('inf')
        
        # Drawdown
        equity_series = pd.Series([e['equity'] for e in self.equity_curve])
        running_max = equity_series.expanding().max()
        drawdown = (equity_series - running_max) / running_max * 100
        max_drawdown = drawdown.min()
        
        # Return
        total_return = (self.capital - self.initial_capital) / self.initial_capital * 100
        
        return {
            'symbol': self.symbol,
            'period': f"{self.start_date.date()} to {self.end_date.date()}",
            'initial_capital': self.initial_capital,
            'final_capital': self.capital,
            'total_pnl': total_pnl,
            'total_return_pct': total_return,
            'total_trades': len(self.trades),
            'winning_trades': len(winning_trades),
            'losing_trades': len(losing_trades),
            'win_rate_pct': win_rate,
            'avg_win': avg_win,
            'avg_loss': avg_loss,
            'profit_factor': profit_factor,
            'max_drawdown_pct': max_drawdown,
            'total_signals': self.signals_checked,
            'signals_buy': self.signals_buy,
            'signals_sell': self.signals_sell,
            'signals_hold': self.signals_hold,
            'signal_execution_rate': len(self.trades) / self.signals_checked * 100 if self.signals_checked > 0 else 0,
            'trades': self.trades,
            'signal_logs': self.signal_logs,
            'equity_curve': self.equity_curve
        }
    
    def _print_results(self, results: Dict):
        """Affiche résultats formatés"""
        
        if 'error' in results:
            logger.error(f"❌ {results['error']}")
            return
        
        logger.info(f"📊 RÉSULTATS BACKTEST")
        logger.info(f"{'─'*70}")
        logger.info(f"Symbole:           {results['symbol']}")
        logger.info(f"Période:           {results['period']}")
        logger.info(f"")
        logger.info(f"💰 PERFORMANCE:")
        logger.info(f"   Capital initial:    ${results['initial_capital']:,.2f}")
        logger.info(f"   Capital final:      ${results['final_capital']:,.2f}")
        logger.info(f"   P&L total:          ${results['total_pnl']:,.2f} ({results['total_return_pct']:+.2f}%)")
        logger.info(f"   Max Drawdown:       {results['max_drawdown_pct']:.2f}%")
        logger.info(f"")
        logger.info(f"📈 TRADES:")
        logger.info(f"   Total trades:       {results['total_trades']}")
        logger.info(f"   Gagnants:           {results['winning_trades']} ({results['win_rate_pct']:.1f}%)")
        logger.info(f"   Perdants:           {results['losing_trades']}")
        logger.info(f"   Avg Win:            ${results['avg_win']:,.2f}")
        logger.info(f"   Avg Loss:           ${results['avg_loss']:,.2f}")
        logger.info(f"   Profit Factor:      {results['profit_factor']:.2f}")
        logger.info(f"")
        logger.info(f"🔍 SIGNAUX:")
        logger.info(f"   Total analysés:     {results['total_signals']}")
        logger.info(f"   BUY:                {results['signals_buy']}")
        logger.info(f"   SELL:               {results['signals_sell']}")
        logger.info(f"   HOLD:               {results['signals_hold']}")
        logger.info(f"   Taux exécution:     {results['signal_execution_rate']:.2f}%")
        logger.info(f"{'─'*70}\n")


def run_backtest_cli():
    """Interface CLI pour lancer un backtest"""
    import argparse
    
    parser = argparse.ArgumentParser(description='Backtest Walk-Forward avec FTMO_SMC_ICT_BEST')
    parser.add_argument('--symbol', type=str, default='EURUSD', help='Symbole à backtester')
    parser.add_argument('--start', type=str, default='2025-12-01', help='Date début (YYYY-MM-DD)')
    parser.add_argument('--end', type=str, default='2025-12-31', help='Date fin (YYYY-MM-DD)')
    parser.add_argument('--capital', type=float, default=100000, help='Capital initial')
    
    args = parser.parse_args()
    
    # Lancer backtest
    bt = BacktestWalkForward(
        symbol=args.symbol,
        start_date=args.start,
        end_date=args.end,
        initial_capital=args.capital
    )
    
    results = bt.run()
    
    # Sauvegarder résultats
    output_file = ROOT_DIR / f"backtest_results_{args.symbol}_{args.start}_{args.end}.json"
    import json
    with open(output_file, 'w') as f:
        # Convertir datetime en string pour JSON
        results_json = {**results}
        results_json['trades'] = [
            {**t, 'entry_time': str(t['entry_time']), 'exit_time': str(t['exit_time'])}
            for t in results_json['trades']
        ]
        results_json['signal_logs'] = [
            {**s, 'timestamp': str(s['timestamp'])}
            for s in results_json['signal_logs']
        ]
        results_json['equity_curve'] = [
            {**e, 'time': str(e['time'])}
            for e in results_json['equity_curve']
        ]
        json.dump(results_json, f, indent=2)
    
    logger.info(f"💾 Résultats sauvegardés: {output_file}")


if __name__ == "__main__":
    run_backtest_cli()

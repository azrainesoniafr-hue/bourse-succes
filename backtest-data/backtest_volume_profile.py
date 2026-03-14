#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Backtest Volume Profile + Order Flow Strategy
Utilise les données HISTDATA pour tester la stratégie VP+OF
Génère un fichier de log détaillé avec les raisons de chaque trade
"""

import os
import sys

# Fix console encoding for Windows
if sys.platform == 'win32':
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
import zipfile
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple
import json

# Ajouter le backend au path
SCRIPT_DIR = Path(__file__).parent
BACKEND_DIR = SCRIPT_DIR.parent / "backend"
sys.path.insert(0, str(BACKEND_DIR))

# Import de la stratégie
from volume_profile_strategy import VolumeProfileStrategy

# ============== CONFIGURATION ==============

SYMBOLS = ["EURUSD", "GBPUSD", "XAUUSD", "USDJPY", "GBPJPY", "EURJPY"]
INITIAL_CAPITAL = 100000
RISK_PERCENT = 0.5
START_YEAR = 2024  # Année de départ du backtest
END_YEAR = 2024    # Année de fin

# ============== SYMBOL CONFIG ==============

SYMBOL_CONFIG = {
    "EURUSD": {"point": 0.00001, "pip_value": 10.0, "spread": 1.0},
    "GBPUSD": {"point": 0.00001, "pip_value": 10.0, "spread": 1.5},
    "XAUUSD": {"point": 0.01, "pip_value": 1.0, "spread": 30.0},
    "USDJPY": {"point": 0.001, "pip_value": 1.0, "spread": 1.0},
    "GBPJPY": {"point": 0.001, "pip_value": 1.0, "spread": 2.0},
    "EURJPY": {"point": 0.001, "pip_value": 1.0, "spread": 1.5},
}

# ============== DATA LOADING ==============

def load_histdata_zip(zip_path: Path) -> Optional[pd.DataFrame]:
    """Charge un fichier HISTDATA zip et retourne un DataFrame M1"""
    try:
        with zipfile.ZipFile(zip_path, 'r') as z:
            # Trouver le fichier CSV dans le zip
            csv_files = [f for f in z.namelist() if f.endswith('.csv') or f.endswith('.txt')]
            if not csv_files:
                print(f"  ⚠️ Pas de CSV dans {zip_path.name}")
                return None
            
            with z.open(csv_files[0]) as f:
                # Format HISTDATA: DateTime,Open,High,Low,Close,Volume
                # ou: YYYYMMDD HHMMSS;Open;High;Low;Close;Volume
                content = f.read().decode('utf-8')
                lines = content.strip().split('\n')
                
                data = []
                for line in lines:
                    # Essayer différents séparateurs
                    if ';' in line:
                        parts = line.split(';')
                    else:
                        parts = line.split(',')
                    
                    if len(parts) >= 6:
                        try:
                            # Format: YYYYMMDD HHMMSS
                            dt_str = parts[0].strip()
                            if ' ' in dt_str:
                                dt = datetime.strptime(dt_str, '%Y%m%d %H%M%S')
                            else:
                                dt = datetime.strptime(dt_str, '%Y%m%d%H%M%S')
                            
                            data.append({
                                'time': dt,
                                'open': float(parts[1]),
                                'high': float(parts[2]),
                                'low': float(parts[3]),
                                'close': float(parts[4]),
                                'volume': float(parts[5]) if len(parts) > 5 else 100
                            })
                        except:
                            continue
                
                if data:
                    df = pd.DataFrame(data)
                    df.set_index('time', inplace=True)
                    return df
                    
    except Exception as e:
        print(f"  ❌ Erreur chargement {zip_path.name}: {e}")
    
    return None


def load_symbol_data(symbol: str, year: int) -> Optional[pd.DataFrame]:
    """Charge toutes les données d'un symbole pour une année"""
    symbol_dir = SCRIPT_DIR / symbol
    
    if not symbol_dir.exists():
        print(f"  ⚠️ Dossier {symbol} non trouvé")
        return None
    
    # Chercher les fichiers de l'année
    pattern = f"HISTDATA_COM_ASCII_{symbol}_M1{year}"
    zip_files = sorted(symbol_dir.glob(f"{pattern}*.zip"))
    
    if not zip_files:
        print(f"  ⚠️ Pas de données pour {symbol} en {year}")
        return None
    
    print(f"  📂 Chargement {symbol} {year}: {len(zip_files)} fichiers...")
    
    all_data = []
    for zf in zip_files:
        df = load_histdata_zip(zf)
        if df is not None:
            all_data.append(df)
    
    if all_data:
        combined = pd.concat(all_data)
        combined = combined[~combined.index.duplicated(keep='first')]
        combined.sort_index(inplace=True)
        print(f"  ✅ {symbol}: {len(combined)} barres M1 chargées")
        return combined
    
    return None


def resample_ohlcv(df_m1: pd.DataFrame, timeframe: str) -> pd.DataFrame:
    """Resample M1 vers un autre timeframe"""
    tf_map = {
        'M5': '5T',
        'M15': '15T',
        'H1': '1H',
        'H4': '4H',
        'D1': '1D'
    }
    
    rule = tf_map.get(timeframe, '15T')
    
    resampled = df_m1.resample(rule).agg({
        'open': 'first',
        'high': 'max',
        'low': 'min',
        'close': 'last',
        'volume': 'sum'
    }).dropna()
    
    return resampled


# ============== BACKTEST ENGINE ==============

class BacktestEngine:
    def __init__(self, symbol: str, capital: float = 100000):
        self.symbol = symbol
        self.initial_capital = capital
        self.capital = capital
        self.positions: List[Dict] = []
        self.trades: List[Dict] = []
        self.trade_log: List[Dict] = []
        
        # Config symbole
        self.config = SYMBOL_CONFIG.get(symbol, SYMBOL_CONFIG["EURUSD"])
        self.point = self.config["point"]
        self.pip_value = self.config["pip_value"]
        self.spread = self.config["spread"]
        
        # Stratégie
        self.strategy = VolumeProfileStrategy({
            'risk_percent': RISK_PERCENT,
            'rr_minimum': 2.0,
            'delta_threshold': 300,
            'score_min': 10,  # Plus bas pour backtest
            'vp_lookback_h4': 24,
            'bucket_size_pips': 2.0,
            'sessions_enabled': False,  # Désactiver pour backtest
            'mt5_bridge_url': 'http://localhost:5000'
        })
    
    def run(self, df_m1: pd.DataFrame) -> Dict:
        """Exécute le backtest"""
        print(f"\n{'='*60}")
        print(f"  BACKTEST {self.symbol}")
        print(f"  Capital: ${self.initial_capital:,.2f}")
        print(f"  Période: {df_m1.index[0]} → {df_m1.index[-1]}")
        print(f"{'='*60}")
        
        # Resample vers différentes timeframes
        print("  📊 Resampling données...")
        df_m5 = resample_ohlcv(df_m1, 'M5')
        df_m15 = resample_ohlcv(df_m1, 'M15')
        df_h1 = resample_ohlcv(df_m1, 'H1')
        df_h4 = resample_ohlcv(df_m1, 'H4')
        
        print(f"     M5: {len(df_m5)} | M15: {len(df_m15)} | H1: {len(df_h1)} | H4: {len(df_h4)}")
        
        # Variables de trading
        position = None
        cooldown_bars = 0
        
        # Itérer sur M15
        print("  🚀 Démarrage backtest...")
        
        for i in range(50, len(df_m15)):  # Start après warmup
            current_time = df_m15.index[i]
            current_price = df_m15.iloc[i]['close']
            
            # Cooldown entre trades
            if cooldown_bars > 0:
                cooldown_bars -= 1
                continue
            
            # Préparer les données pour la stratégie
            h4_window = df_h4[df_h4.index <= current_time].tail(30)
            h1_window = df_h1[df_h1.index <= current_time].tail(50)
            m15_window = df_m15.iloc[:i+1].tail(100)
            m5_window = df_m5[df_m5.index <= current_time].tail(50)
            
            if len(h4_window) < 20 or len(m15_window) < 50:
                continue
            
            # Reset index pour compatibilité
            h4_data = h4_window.reset_index()
            h1_data = h1_window.reset_index()
            m15_data = m15_window.reset_index()
            m5_data = m5_window.reset_index()
            
            # Gérer position existante
            if position is not None:
                exit_result = self._check_exit(position, current_price, current_time)
                if exit_result:
                    self._close_position(position, exit_result, current_time)
                    position = None
                    cooldown_bars = 4  # 1h cooldown
                continue
            
            # Obtenir signal
            try:
                signal, confidence, details = self.strategy.get_signal(
                    df_h4=h4_data,
                    df_h1=h1_data,
                    df_m15=m15_data,
                    df_m5=m5_data,
                    symbol=self.symbol,
                    current_spread=self.spread,
                    backtest_mode=True
                )
            except Exception as e:
                continue
            
            # Ouvrir position si signal valide
            if signal in ['BUY', 'SELL'] and confidence >= 50:
                vp_data = details.get('volume_profile', {})
                
                if vp_data:
                    # Calculer SL/TP
                    sl_tp = self.strategy.calculate_sl_tp(
                        signal, current_price, vp_data, self.symbol, backtest_mode=True
                    )
                    
                    if sl_tp.get('valid'):
                        # Calculer lot size
                        lot_size = self._calculate_lot_size(current_price, sl_tp['sl'])
                        
                        # Créer position
                        position = {
                            'type': signal,
                            'entry_price': current_price,
                            'entry_time': current_time,
                            'sl': sl_tp['sl'],
                            'tp': sl_tp['tp'],
                            'lot_size': lot_size,
                            'score': details.get('score', 0),
                            'reasons': details.get('reasons', []),
                            'vp': vp_data
                        }
                        
                        self._log_trade_entry(position)
        
        # Fermer position ouverte à la fin
        if position is not None:
            final_price = df_m15.iloc[-1]['close']
            self._close_position(position, {
                'exit_price': final_price,
                'exit_reason': 'End of backtest'
            }, df_m15.index[-1])
        
        return self._generate_report()
    
    def _calculate_lot_size(self, entry: float, sl: float) -> float:
        """Calcule la taille du lot"""
        risk_amount = self.capital * (RISK_PERCENT / 100)
        sl_pips = abs(entry - sl) / self.point
        
        if sl_pips == 0:
            return 0.01
        
        lot_size = risk_amount / (sl_pips * self.pip_value)
        return max(0.01, min(lot_size, 5.0))
    
    def _check_exit(self, position: Dict, current_price: float, current_time: datetime) -> Optional[Dict]:
        """Vérifie si la position doit être fermée"""
        entry = position['entry_price']
        sl = position['sl']
        tp = position['tp']
        
        if position['type'] == 'BUY':
            if current_price <= sl:
                return {'exit_price': sl, 'exit_reason': 'Stop Loss'}
            if current_price >= tp:
                return {'exit_price': tp, 'exit_reason': 'Take Profit'}
        else:  # SELL
            if current_price >= sl:
                return {'exit_price': sl, 'exit_reason': 'Stop Loss'}
            if current_price <= tp:
                return {'exit_price': tp, 'exit_reason': 'Take Profit'}
        
        return None
    
    def _close_position(self, position: Dict, exit_result: Dict, exit_time: datetime):
        """Ferme une position et calcule le P/L"""
        entry = position['entry_price']
        exit_price = exit_result['exit_price']
        lot_size = position['lot_size']
        
        if position['type'] == 'BUY':
            pips = (exit_price - entry) / self.point
        else:
            pips = (entry - exit_price) / self.point
        
        pnl = pips * self.pip_value * lot_size
        self.capital += pnl
        
        trade = {
            'symbol': self.symbol,
            'type': position['type'],
            'entry_time': position['entry_time'].isoformat(),
            'entry_price': entry,
            'exit_time': exit_time.isoformat(),
            'exit_price': exit_price,
            'sl': position['sl'],
            'tp': position['tp'],
            'lot_size': lot_size,
            'pips': pips,
            'pnl': pnl,
            'exit_reason': exit_result['exit_reason'],
            'score': position.get('score', 0),
            'reasons': position.get('reasons', []),
            'capital_after': self.capital
        }
        
        self.trades.append(trade)
        self._log_trade_exit(trade)
    
    def _log_trade_entry(self, position: Dict):
        """Log détaillé de l'entrée"""
        log_entry = {
            'timestamp': datetime.now().isoformat(),
            'action': 'ENTRY',
            'symbol': self.symbol,
            'type': position['type'],
            'entry_time': position['entry_time'].isoformat(),
            'entry_price': position['entry_price'],
            'sl': position['sl'],
            'tp': position['tp'],
            'lot_size': position['lot_size'],
            'score': position['score'],
            'reasons': position['reasons'],
            'volume_profile': {
                'poc': position['vp'].get('poc', 0),
                'vah': position['vp'].get('vah', 0),
                'val': position['vp'].get('val', 0)
            }
        }
        self.trade_log.append(log_entry)
        
        # Afficher
        print(f"\n  📈 {position['type']} @ {position['entry_price']:.5f}")
        print(f"     Time: {position['entry_time']}")
        print(f"     SL: {position['sl']:.5f} | TP: {position['tp']:.5f}")
        print(f"     Score: {position['score']} | Lot: {position['lot_size']:.2f}")
        for reason in position['reasons'][:3]:
            print(f"     → {reason}")
    
    def _log_trade_exit(self, trade: Dict):
        """Log détaillé de la sortie"""
        log_entry = {
            'timestamp': datetime.now().isoformat(),
            'action': 'EXIT',
            'symbol': self.symbol,
            'type': trade['type'],
            'exit_time': trade['exit_time'],
            'exit_price': trade['exit_price'],
            'exit_reason': trade['exit_reason'],
            'pips': trade['pips'],
            'pnl': trade['pnl'],
            'capital_after': trade['capital_after']
        }
        self.trade_log.append(log_entry)
        
        # Afficher
        emoji = "✅" if trade['pnl'] > 0 else "❌"
        print(f"  {emoji} EXIT: {trade['exit_reason']} | P/L: {trade['pnl']:+.2f}$ ({trade['pips']:+.1f} pips)")
    
    def _generate_report(self) -> Dict:
        """Génère le rapport de backtest"""
        if not self.trades:
            return {
                'symbol': self.symbol,
                'total_trades': 0,
                'message': 'Aucun trade exécuté'
            }
        
        wins = [t for t in self.trades if t['pnl'] > 0]
        losses = [t for t in self.trades if t['pnl'] <= 0]
        
        total_pnl = sum(t['pnl'] for t in self.trades)
        winrate = len(wins) / len(self.trades) * 100 if self.trades else 0
        
        avg_win = np.mean([t['pnl'] for t in wins]) if wins else 0
        avg_loss = np.mean([t['pnl'] for t in losses]) if losses else 0
        
        # Max drawdown
        equity_curve = [self.initial_capital]
        for t in self.trades:
            equity_curve.append(t['capital_after'])
        
        peak = equity_curve[0]
        max_dd = 0
        for eq in equity_curve:
            if eq > peak:
                peak = eq
            dd = (peak - eq) / peak * 100
            if dd > max_dd:
                max_dd = dd
        
        report = {
            'symbol': self.symbol,
            'initial_capital': self.initial_capital,
            'final_capital': self.capital,
            'total_pnl': total_pnl,
            'total_pnl_pct': (self.capital / self.initial_capital - 1) * 100,
            'total_trades': len(self.trades),
            'wins': len(wins),
            'losses': len(losses),
            'winrate': winrate,
            'avg_win': avg_win,
            'avg_loss': avg_loss,
            'profit_factor': abs(sum(t['pnl'] for t in wins) / sum(t['pnl'] for t in losses)) if losses and sum(t['pnl'] for t in losses) != 0 else 0,
            'max_drawdown_pct': max_dd,
            'trades': self.trades,
            'log': self.trade_log
        }
        
        return report


# ============== MAIN ==============

def main():
    print("\n" + "="*80)
    print("  BACKTEST VOLUME PROFILE + ORDER FLOW STRATEGY")
    print("  " + "="*76)
    print(f"  Symboles: {', '.join(SYMBOLS)}")
    print(f"  Période: {START_YEAR} - {END_YEAR}")
    print(f"  Capital initial: ${INITIAL_CAPITAL:,.2f}")
    print(f"  Risque par trade: {RISK_PERCENT}%")
    print("="*80 + "\n")
    
    all_reports = {}
    all_logs = []
    
    for symbol in SYMBOLS:
        print(f"\n📊 Traitement {symbol}...")
        
        # Charger données
        all_data = []
        for year in range(START_YEAR, END_YEAR + 1):
            df = load_symbol_data(symbol, year)
            if df is not None:
                all_data.append(df)
        
        if not all_data:
            print(f"  ⚠️ Pas de données pour {symbol}")
            continue
        
        # Combiner toutes les années
        df_m1 = pd.concat(all_data)
        df_m1 = df_m1[~df_m1.index.duplicated(keep='first')]
        df_m1.sort_index(inplace=True)
        
        # Exécuter backtest
        engine = BacktestEngine(symbol, INITIAL_CAPITAL)
        report = engine.run(df_m1)
        
        all_reports[symbol] = report
        all_logs.extend(report.get('log', []))
        
        # Afficher résumé
        if report.get('total_trades', 0) > 0:
            print(f"\n  📊 RÉSUMÉ {symbol}:")
            print(f"     Trades: {report['total_trades']} | Win Rate: {report['winrate']:.1f}%")
            print(f"     P/L: ${report['total_pnl']:+,.2f} ({report['total_pnl_pct']:+.2f}%)")
            print(f"     Max DD: {report['max_drawdown_pct']:.2f}%")
    
    # Sauvegarder les logs
    log_file = SCRIPT_DIR / f"backtest_trades_log_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    with open(log_file, 'w', encoding='utf-8') as f:
        json.dump({
            'backtest_info': {
                'strategy': 'VolumeProfile_OrderFlow',
                'symbols': SYMBOLS,
                'period': f"{START_YEAR}-{END_YEAR}",
                'initial_capital': INITIAL_CAPITAL,
                'risk_percent': RISK_PERCENT,
                'generated_at': datetime.now().isoformat()
            },
            'reports': all_reports,
            'trade_log': all_logs
        }, f, indent=2, default=str)
    
    print(f"\n✅ Log des trades sauvegardé: {log_file}")
    
    # Rapport global
    print("\n" + "="*80)
    print("  RAPPORT GLOBAL")
    print("="*80)
    
    total_trades = sum(r.get('total_trades', 0) for r in all_reports.values())
    total_pnl = sum(r.get('total_pnl', 0) for r in all_reports.values())
    
    print(f"  Total trades: {total_trades}")
    print(f"  P/L total: ${total_pnl:+,.2f}")
    
    for symbol, report in all_reports.items():
        if report.get('total_trades', 0) > 0:
            print(f"\n  {symbol}:")
            print(f"    Trades: {report['total_trades']} | WR: {report['winrate']:.1f}%")
            print(f"    P/L: ${report['total_pnl']:+,.2f} | Max DD: {report['max_drawdown_pct']:.2f}%")
    
    print("\n" + "="*80)
    print("  BACKTEST TERMINÉ")
    print("="*80 + "\n")


if __name__ == "__main__":
    main()

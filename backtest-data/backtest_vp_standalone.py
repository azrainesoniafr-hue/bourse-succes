#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Backtest Volume Profile Strategy - STANDALONE (No MT5 Bridge)
Version optimisée pour backtest offline avec données HISTDATA
"""

import os
import sys
import zipfile
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple
import json

# Fix console encoding for Windows
if sys.platform == 'win32':
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except:
        pass

# ============== CONFIGURATION ==============

SYMBOLS = ["EURUSD", "GBPUSD", "XAUUSD", "USDJPY", "GBPJPY", "EURJPY"]
INITIAL_CAPITAL = 100000
RISK_PERCENT = 0.5
START_YEAR = 2025
END_YEAR = 2025

SCRIPT_DIR = Path(__file__).parent

# ============== SYMBOL CONFIG ==============

SYMBOL_CONFIG = {
    "EURUSD": {"point": 0.00001, "pip_value": 10.0, "spread": 1.0},
    "GBPUSD": {"point": 0.00001, "pip_value": 10.0, "spread": 1.5},
    "XAUUSD": {"point": 0.01, "pip_value": 1.0, "spread": 30.0},
    "USDJPY": {"point": 0.001, "pip_value": 1.0, "spread": 1.0},
    "GBPJPY": {"point": 0.001, "pip_value": 1.0, "spread": 2.0},
    "EURJPY": {"point": 0.001, "pip_value": 1.0, "spread": 1.5},
}

# ============== VOLUME PROFILE CALCULATOR (STANDALONE) ==============

class VolumeProfileCalculator:
    """Calcul VP sans dépendance externe"""
    
    def __init__(self, symbol: str):
        self.symbol = symbol
        self.config = SYMBOL_CONFIG.get(symbol, SYMBOL_CONFIG["EURUSD"])
        self.point = self.config["point"]
    
    def calculate(self, df_h4: pd.DataFrame, lookback: int = 24) -> Optional[Dict]:
        """Calcule Volume Profile sur H4"""
        if df_h4 is None or len(df_h4) < 10:
            return None
        
        try:
            data = df_h4.tail(lookback)
            high = data['high'].max()
            low = data['low'].min()
            price_range = high - low
            
            if price_range <= 0:
                return None
            
            bucket_size = 2.0  # pips
            num_buckets = int(price_range / (bucket_size * self.point))
            num_buckets = max(20, min(num_buckets, 200))
            
            buckets = np.zeros(num_buckets)
            bucket_prices = np.linspace(low, high, num_buckets)
            bucket_width = (high - low) / num_buckets
            
            for _, row in data.iterrows():
                candle_low = row['low']
                candle_high = row['high']
                candle_volume = row['volume']
                
                start_bucket = int((candle_low - low) / bucket_width)
                end_bucket = int((candle_high - low) / bucket_width)
                
                start_bucket = max(0, min(start_bucket, num_buckets - 1))
                end_bucket = max(0, min(end_bucket, num_buckets - 1))
                
                buckets_crossed = end_bucket - start_bucket + 1
                volume_per_bucket = candle_volume / buckets_crossed if buckets_crossed > 0 else candle_volume
                
                for b in range(start_bucket, end_bucket + 1):
                    if 0 <= b < num_buckets:
                        buckets[b] += volume_per_bucket
            
            # POC
            poc_idx = np.argmax(buckets)
            poc = bucket_prices[poc_idx]
            
            # Value Area (70%)
            total_volume = buckets.sum()
            if total_volume == 0:
                return None
            
            target_volume = total_volume * 0.70
            current_volume = buckets[poc_idx]
            va_low_idx = poc_idx
            va_high_idx = poc_idx
            
            while current_volume < target_volume and (va_low_idx > 0 or va_high_idx < num_buckets - 1):
                vol_below = buckets[va_low_idx - 1] if va_low_idx > 0 else 0
                vol_above = buckets[va_high_idx + 1] if va_high_idx < num_buckets - 1 else 0
                
                if vol_below >= vol_above and va_low_idx > 0:
                    va_low_idx -= 1
                    current_volume += vol_below
                elif va_high_idx < num_buckets - 1:
                    va_high_idx += 1
                    current_volume += vol_above
                else:
                    break
            
            vah = bucket_prices[min(va_high_idx, num_buckets - 1)]
            val = bucket_prices[max(va_low_idx, 0)]
            
            # HVN / LVN
            mean_vol = buckets.mean()
            std_vol = buckets.std() if buckets.std() > 0 else mean_vol * 0.1
            
            hvn = [{'price': bucket_prices[i], 'vol': buckets[i]} 
                   for i in range(len(buckets)) if buckets[i] > mean_vol + 1.5 * std_vol]
            lvn = [{'price': bucket_prices[i], 'vol': buckets[i]} 
                   for i in range(len(buckets)) if 0 < buckets[i] < mean_vol - 0.5 * std_vol]
            
            return {
                'poc': poc,
                'vah': vah,
                'val': val,
                'hvn': hvn,
                'lvn': lvn
            }
        except Exception as e:
            return None
    
    def get_trend(self, df: pd.DataFrame) -> str:
        """Tendance EMA50"""
        if df is None or len(df) < 50:
            return 'neutral'
        try:
            ema50 = df['close'].ewm(span=50).mean().iloc[-1]
            price = df['close'].iloc[-1]
            if price > ema50 * 1.001:
                return 'bullish'
            elif price < ema50 * 0.999:
                return 'bearish'
            return 'neutral'
        except:
            return 'neutral'
    
    def analyze_signal(self, price: float, vp: Dict, trend: str) -> Tuple[str, int, List[str]]:
        """Analyse et retourne (signal, score, reasons) - VERSION OPTIMISEE"""
        long_score = 0
        short_score = 0
        long_reasons = []
        short_reasons = []
        
        # Calculer distances relatives
        va_range = vp['vah'] - vp['val']
        val_dist = abs(price - vp['val']) / va_range if va_range > 0 else 1
        vah_dist = abs(price - vp['vah']) / va_range if va_range > 0 else 1
        
        # ============== OPTIMISATION: Eviter les entrees trop proches (0-5%) ==============
        # Ces zones ont un WR de 10-36% - TRES MAUVAIS
        
        # LONG analysis - Prix dans zone basse
        if val_dist < 0.05:
            # TROP PROCHE du VAL - WR ~20% - EVITER
            pass  # Pas de points
        elif 0.15 <= val_dist <= 0.30:
            # ZONE OPTIMALE 15-30% - WR 92-100%
            long_score += 6
            long_reasons.append(f"Prix zone optimale basse ({val_dist*100:.1f}% dist)")
        elif 0.05 <= val_dist < 0.15:
            # Zone acceptable mais moins bonne
            long_score += 3
            long_reasons.append(f"Prix proche VAL ({val_dist*100:.1f}% dist)")
        
        if price < vp['poc']:
            long_score += 3
            long_reasons.append("Prix sous POC (zone discount)")
        
        if trend == 'bullish':
            long_score += 3
            long_reasons.append("Tendance H4 haussiere")
        elif trend == 'neutral':
            long_score += 1
        
        # Bonus LVN
        lvn_below = [l for l in vp['lvn'] if l['price'] < price]
        if lvn_below:
            long_score += 1
            long_reasons.append("LVN support identifie")
        
        # SHORT analysis - Prix dans zone haute
        if vah_dist < 0.05:
            # TROP PROCHE du VAH - WR ~15% - EVITER
            pass  # Pas de points
        elif 0.15 <= vah_dist <= 0.30:
            # ZONE OPTIMALE 15-30% - WR 92-100%
            short_score += 6
            short_reasons.append(f"Prix zone optimale haute ({vah_dist*100:.1f}% dist)")
        elif 0.05 <= vah_dist < 0.15:
            # Zone acceptable mais moins bonne
            short_score += 3
            short_reasons.append(f"Prix proche VAH ({vah_dist*100:.1f}% dist)")
        
        if price > vp['poc']:
            short_score += 3
            short_reasons.append("Prix au-dessus POC (zone premium)")
        
        if trend == 'bearish':
            short_score += 3
            short_reasons.append("Tendance H4 baissiere")
        elif trend == 'neutral':
            short_score += 1
        
        lvn_above = [l for l in vp['lvn'] if l['price'] > price]
        if lvn_above:
            short_score += 1
            short_reasons.append("LVN resistance identifie")
        
        # ============== OPTIMISATION: SELL legèrement favorisé (72.2% vs 69.8%) ==============
        short_score += 1  # Bonus SELL
        
        # ============== OPTIMISATION: Seuil à 8 (WR 78.7% vs 61.4% pour score 10) ==============
        min_score = 8
        
        if long_score >= min_score and long_score > short_score:
            return 'BUY', long_score, long_reasons
        elif short_score >= min_score and short_score > long_score:
            return 'SELL', short_score, short_reasons
        
        return 'HOLD', 0, []


# ============== DATA LOADING ==============

def load_histdata_zip(zip_path: Path) -> Optional[pd.DataFrame]:
    """Charge un fichier HISTDATA zip"""
    try:
        with zipfile.ZipFile(zip_path, 'r') as z:
            csv_files = [f for f in z.namelist() if f.endswith('.csv') or f.endswith('.txt')]
            if not csv_files:
                return None
            
            with z.open(csv_files[0]) as f:
                content = f.read().decode('utf-8')
                lines = content.strip().split('\n')
                
                data = []
                for line in lines:
                    if ';' in line:
                        parts = line.split(';')
                    else:
                        parts = line.split(',')
                    
                    if len(parts) >= 5:
                        try:
                            dt_str = parts[0].strip()
                            if ' ' in dt_str:
                                dt = datetime.strptime(dt_str, '%Y%m%d %H%M%S')
                            else:
                                dt = datetime.strptime(dt_str, '%Y%m%d%H%M%S')
                            
                            o = float(parts[1])
                            h = float(parts[2])
                            l = float(parts[3])
                            c = float(parts[4])
                            v = float(parts[5]) if len(parts) > 5 else 0
                            # HISTDATA a souvent volume=0, utiliser range comme proxy
                            if v == 0:
                                v = max((h - l) * 100000, 1)  # Range-based volume proxy
                            data.append({
                                'time': dt,
                                'open': o,
                                'high': h,
                                'low': l,
                                'close': c,
                                'volume': v
                            })
                        except:
                            continue
                
                if data:
                    df = pd.DataFrame(data)
                    df.set_index('time', inplace=True)
                    return df
    except Exception as e:
        print(f"    Erreur: {e}")
    return None


def load_symbol_data(symbol: str, year: int) -> Optional[pd.DataFrame]:
    """Charge les données d'un symbole"""
    symbol_dir = SCRIPT_DIR / symbol
    if not symbol_dir.exists():
        return None
    
    pattern = f"HISTDATA_COM_ASCII_{symbol}_M1{year}"
    zip_files = sorted(symbol_dir.glob(f"{pattern}*.zip"))
    
    if not zip_files:
        return None
    
    print(f"    Chargement {len(zip_files)} fichiers...")
    
    all_data = []
    for zf in zip_files:
        df = load_histdata_zip(zf)
        if df is not None:
            all_data.append(df)
    
    if all_data:
        combined = pd.concat(all_data)
        combined = combined[~combined.index.duplicated(keep='first')]
        combined.sort_index(inplace=True)
        return combined
    return None


def resample_ohlcv(df_m1: pd.DataFrame, timeframe: str) -> pd.DataFrame:
    """Resample M1 vers autre TF"""
    tf_map = {'M5': '5T', 'M15': '15T', 'H1': '1H', 'H4': '4H', 'D1': '1D'}
    rule = tf_map.get(timeframe, '15T')
    
    return df_m1.resample(rule).agg({
        'open': 'first', 'high': 'max', 'low': 'min', 'close': 'last', 'volume': 'sum'
    }).dropna()


# ============== BACKTEST ENGINE ==============

class BacktestEngine:
    def __init__(self, symbol: str, capital: float = 100000):
        self.symbol = symbol
        self.initial_capital = capital
        self.capital = capital
        self.trades = []
        self.trade_log = []
        
        self.config = SYMBOL_CONFIG.get(symbol, SYMBOL_CONFIG["EURUSD"])
        self.point = self.config["point"]
        self.pip_value = self.config["pip_value"]
        
        self.vp_calc = VolumeProfileCalculator(symbol)
    
    def run(self, df_m1: pd.DataFrame) -> Dict:
        """Execute backtest"""
        print(f"\n  [BACKTEST {self.symbol}]")
        print(f"  Capital: ${self.initial_capital:,.0f} | Period: {df_m1.index[0].date()} -> {df_m1.index[-1].date()}")
        
        # Resample
        df_m15 = resample_ohlcv(df_m1, 'M15')
        df_h1 = resample_ohlcv(df_m1, 'H1')
        df_h4 = resample_ohlcv(df_m1, 'H4')
        
        print(f"  Data: M15={len(df_m15)} | H1={len(df_h1)} | H4={len(df_h4)}")
        
        position = None
        cooldown = 0
        
        debug_count = 0
        signals_found = {'BUY': 0, 'SELL': 0, 'HOLD': 0}
        
        # Convert H4 to list for easier indexing
        h4_times = list(df_h4.index)
        h4_idx = 0
        
        for i in range(100, len(df_m15)):
            current_time = df_m15.index[i]
            current_price = df_m15.iloc[i]['close']
            
            if cooldown > 0:
                cooldown -= 1
                if position:
                    exit_result = self._check_exit(position, current_price)
                    if exit_result:
                        self._close_position(position, exit_result, current_time)
                        position = None
                continue
            
            if position:
                exit_result = self._check_exit(position, current_price)
                if exit_result:
                    self._close_position(position, exit_result, current_time)
                    position = None
                    cooldown = 8
                continue
            
            # Find corresponding H4 index
            while h4_idx < len(h4_times) - 1 and h4_times[h4_idx + 1] <= current_time:
                h4_idx += 1
            
            if h4_idx < 24:
                continue
            
            # Get H4 window
            h4_window = df_h4.iloc[max(0, h4_idx - 24):h4_idx + 1].copy()
            if len(h4_window) < 20:
                continue
            
            vp = self.vp_calc.calculate(h4_window)
            if not vp:
                continue
            
            trend = self.vp_calc.get_trend(h4_window)
            signal, score, reasons = self.vp_calc.analyze_signal(current_price, vp, trend)
            signals_found[signal] = signals_found.get(signal, 0) + 1
            
            # Debug
            if debug_count < 5 and signal != 'HOLD':
                print(f"    [SIG] {signal} @ {current_price:.5f} | Score={score} | POC={vp['poc']:.5f}")
                debug_count += 1
            
            if signal in ['BUY', 'SELL']:
                sl, tp = self._calculate_sl_tp(signal, current_price, vp)
                lot_size = self._calculate_lot_size(current_price, sl)
                
                position = {
                    'type': signal,
                    'entry_price': current_price,
                    'entry_time': current_time,
                    'sl': sl,
                    'tp': tp,
                    'lot_size': lot_size,
                    'score': score,
                    'reasons': reasons,
                    'vp': vp
                }
                
                self._log_entry(position)
        
        # Print signal stats
        print(f"  Signals: BUY={signals_found.get('BUY',0)} | SELL={signals_found.get('SELL',0)} | HOLD={signals_found.get('HOLD',0)}")
        
        # Close remaining position
        if position:
            self._close_position(position, {
                'exit_price': df_m15.iloc[-1]['close'],
                'exit_reason': 'End of backtest'
            }, df_m15.index[-1])
        
        return self._generate_report()
    
    def _calculate_sl_tp(self, direction: str, price: float, vp: Dict) -> Tuple[float, float]:
        """Calculate SL and TP"""
        if direction == 'BUY':
            sl = vp['val'] - 15 * self.point
            tp = vp['poc'] if vp['poc'] > price else vp['vah']
            # Ensure minimum RR
            sl_dist = price - sl
            tp_dist = tp - price
            if tp_dist < sl_dist * 2:
                tp = price + sl_dist * 2.5
        else:
            sl = vp['vah'] + 15 * self.point
            tp = vp['poc'] if vp['poc'] < price else vp['val']
            sl_dist = sl - price
            tp_dist = price - tp
            if tp_dist < sl_dist * 2:
                tp = price - sl_dist * 2.5
        
        return sl, tp
    
    def _calculate_lot_size(self, entry: float, sl: float) -> float:
        """Calculate position size"""
        risk_amount = self.capital * (RISK_PERCENT / 100)
        sl_pips = abs(entry - sl) / self.point
        if sl_pips == 0:
            return 0.01
        lot_size = risk_amount / (sl_pips * self.pip_value)
        return max(0.01, min(lot_size, 5.0))
    
    def _check_exit(self, pos: Dict, price: float) -> Optional[Dict]:
        """Check if position should exit"""
        if pos['type'] == 'BUY':
            if price <= pos['sl']:
                return {'exit_price': pos['sl'], 'exit_reason': 'Stop Loss'}
            if price >= pos['tp']:
                return {'exit_price': pos['tp'], 'exit_reason': 'Take Profit'}
        else:
            if price >= pos['sl']:
                return {'exit_price': pos['sl'], 'exit_reason': 'Stop Loss'}
            if price <= pos['tp']:
                return {'exit_price': pos['tp'], 'exit_reason': 'Take Profit'}
        return None
    
    def _close_position(self, pos: Dict, exit_result: Dict, exit_time):
        """Close position and record trade"""
        entry = pos['entry_price']
        exit_price = exit_result['exit_price']
        
        if pos['type'] == 'BUY':
            pips = (exit_price - entry) / self.point
        else:
            pips = (entry - exit_price) / self.point
        
        pnl = pips * self.pip_value * pos['lot_size']
        self.capital += pnl
        
        trade = {
            'symbol': self.symbol,
            'type': pos['type'],
            'entry_time': str(pos['entry_time']),
            'entry_price': entry,
            'exit_time': str(exit_time),
            'exit_price': exit_price,
            'sl': pos['sl'],
            'tp': pos['tp'],
            'lot_size': pos['lot_size'],
            'pips': pips,
            'pnl': pnl,
            'exit_reason': exit_result['exit_reason'],
            'score': pos['score'],
            'reasons': pos['reasons'],
            'capital_after': self.capital
        }
        
        self.trades.append(trade)
        self._log_exit(trade)
    
    def _log_entry(self, pos: Dict):
        """Log trade entry"""
        self.trade_log.append({
            'action': 'ENTRY',
            'time': str(pos['entry_time']),
            'type': pos['type'],
            'price': pos['entry_price'],
            'sl': pos['sl'],
            'tp': pos['tp'],
            'score': pos['score'],
            'reasons': pos['reasons'],
            'vp_poc': pos['vp']['poc'],
            'vp_vah': pos['vp']['vah'],
            'vp_val': pos['vp']['val']
        })
        
        win_marker = "+" if pos['type'] == 'BUY' else "-"
        print(f"    {win_marker} {pos['type']} @ {pos['entry_price']:.5f} | Score: {pos['score']} | SL: {pos['sl']:.5f} | TP: {pos['tp']:.5f}")
        for r in pos['reasons'][:2]:
            print(f"      -> {r}")
    
    def _log_exit(self, trade: Dict):
        """Log trade exit"""
        self.trade_log.append({
            'action': 'EXIT',
            'time': trade['exit_time'],
            'type': trade['type'],
            'exit_price': trade['exit_price'],
            'exit_reason': trade['exit_reason'],
            'pips': trade['pips'],
            'pnl': trade['pnl']
        })
        
        emoji = "[WIN]" if trade['pnl'] > 0 else "[LOSS]"
        print(f"    {emoji} {trade['exit_reason']} | P/L: ${trade['pnl']:+.2f} ({trade['pips']:+.1f} pips)")
    
    def _generate_report(self) -> Dict:
        """Generate backtest report"""
        if not self.trades:
            return {'symbol': self.symbol, 'total_trades': 0}
        
        wins = [t for t in self.trades if t['pnl'] > 0]
        losses = [t for t in self.trades if t['pnl'] <= 0]
        
        total_pnl = sum(t['pnl'] for t in self.trades)
        winrate = len(wins) / len(self.trades) * 100
        
        # Max drawdown
        equity = [self.initial_capital]
        for t in self.trades:
            equity.append(t['capital_after'])
        peak = equity[0]
        max_dd = 0
        for e in equity:
            if e > peak:
                peak = e
            dd = (peak - e) / peak * 100
            max_dd = max(max_dd, dd)
        
        return {
            'symbol': self.symbol,
            'initial_capital': self.initial_capital,
            'final_capital': self.capital,
            'total_pnl': total_pnl,
            'total_pnl_pct': (self.capital / self.initial_capital - 1) * 100,
            'total_trades': len(self.trades),
            'wins': len(wins),
            'losses': len(losses),
            'winrate': winrate,
            'avg_win': np.mean([t['pnl'] for t in wins]) if wins else 0,
            'avg_loss': np.mean([t['pnl'] for t in losses]) if losses else 0,
            'max_drawdown_pct': max_dd,
            'trades': self.trades,
            'log': self.trade_log
        }


# ============== MAIN ==============

def main():
    print("\n" + "="*70)
    print("  BACKTEST VOLUME PROFILE STRATEGY (Standalone)")
    print("="*70)
    print(f"  Symboles: {', '.join(SYMBOLS)}")
    print(f"  Periode: {START_YEAR}")
    print(f"  Capital: ${INITIAL_CAPITAL:,}")
    print("="*70)
    
    all_reports = {}
    all_logs = []
    
    for symbol in SYMBOLS:
        print(f"\n[{symbol}] Loading data...")
        
        all_data = []
        for year in range(START_YEAR, END_YEAR + 1):
            df = load_symbol_data(symbol, year)
            if df is not None:
                all_data.append(df)
        
        if not all_data:
            print(f"  No data for {symbol}")
            continue
        
        df_m1 = pd.concat(all_data)
        df_m1 = df_m1[~df_m1.index.duplicated(keep='first')]
        df_m1.sort_index(inplace=True)
        
        print(f"    Loaded {len(df_m1):,} M1 bars")
        
        engine = BacktestEngine(symbol, INITIAL_CAPITAL)
        report = engine.run(df_m1)
        
        all_reports[symbol] = report
        all_logs.extend(report.get('log', []))
        
        if report.get('total_trades', 0) > 0:
            print(f"\n  === {symbol} SUMMARY ===")
            print(f"  Trades: {report['total_trades']} | Win Rate: {report['winrate']:.1f}%")
            print(f"  P/L: ${report['total_pnl']:+,.2f} ({report['total_pnl_pct']:+.2f}%)")
            print(f"  Max DD: {report['max_drawdown_pct']:.2f}%")
    
    # Save logs
    log_file = SCRIPT_DIR / f"VP_backtest_log_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    with open(log_file, 'w', encoding='utf-8') as f:
        json.dump({
            'info': {
                'strategy': 'VolumeProfile',
                'symbols': SYMBOLS,
                'period': f"{START_YEAR}",
                'capital': INITIAL_CAPITAL,
                'generated': datetime.now().isoformat()
            },
            'reports': all_reports,
            'trade_log': all_logs
        }, f, indent=2, default=str)
    
    print(f"\n[OK] Log saved: {log_file.name}")
    
    # Global summary
    print("\n" + "="*70)
    print("  GLOBAL SUMMARY")
    print("="*70)
    
    total_trades = sum(r.get('total_trades', 0) for r in all_reports.values())
    total_pnl = sum(r.get('total_pnl', 0) for r in all_reports.values())
    
    print(f"  Total trades: {total_trades}")
    print(f"  Total P/L: ${total_pnl:+,.2f}")
    
    for sym, rep in all_reports.items():
        if rep.get('total_trades', 0) > 0:
            print(f"  {sym}: {rep['total_trades']} trades | WR: {rep['winrate']:.0f}% | P/L: ${rep['total_pnl']:+,.0f}")
    
    print("="*70 + "\n")


if __name__ == "__main__":
    main()

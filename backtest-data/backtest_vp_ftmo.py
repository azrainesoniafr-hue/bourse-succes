#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Backtest Volume Profile Strategy - CONDITIONS FTMO
- Compte: $10,000
- Risque: 1% par trade
- Max DD par trade: 0.5%
- Max 3 trades simultanés (pas même symbole)
- -4% daily = stop pour aujourd'hui
- -8% total = stop définitif
- Commissions et swaps FTMO inclus
"""

import os
import sys
import zipfile
import pandas as pd
import numpy as np
from datetime import datetime, timedelta, date
from pathlib import Path
from typing import Dict, List, Optional, Tuple
import json

if sys.platform == 'win32':
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except:
        pass

# ============== CONFIGURATION FTMO ==============

SYMBOLS = ["EURUSD", "GBPUSD", "XAUUSD", "USDJPY", "GBPJPY", "EURJPY"]
INITIAL_CAPITAL = 10000  # FTMO 10k
RISK_PERCENT = 1.0       # 1% par trade
MAX_DD_PER_TRADE = 0.5   # 0.5% max DD par trade
MAX_SIMULTANEOUS_TRADES = 3
DAILY_LOSS_LIMIT = -4.0  # -4% = stop pour aujourd'hui
TOTAL_LOSS_LIMIT = -8.0  # -8% = stop définitif

START_YEAR = 2025
END_YEAR = 2025

SCRIPT_DIR = Path(__file__).parent

# ============== FTMO COSTS (Commission + Spread + Swap) ==============
# Source: FTMO website - valeurs approximatives

FTMO_COSTS = {
    "EURUSD": {
        "commission": 3.0,      # $3 par lot round-trip
        "spread_pips": 0.8,     # Spread moyen en pips
        "swap_long": -6.5,      # Swap long $/lot/jour
        "swap_short": 1.2,      # Swap short $/lot/jour
        "point": 0.00001,
        "pip_value": 10.0
    },
    "GBPUSD": {
        "commission": 3.0,
        "spread_pips": 1.2,
        "swap_long": -4.8,
        "swap_short": 0.5,
        "point": 0.00001,
        "pip_value": 10.0
    },
    "XAUUSD": {
        "commission": 5.0,      # Gold = plus cher
        "spread_pips": 25,      # En centimes
        "swap_long": -35.0,
        "swap_short": 12.0,
        "point": 0.01,
        "pip_value": 1.0
    },
    "USDJPY": {
        "commission": 3.0,
        "spread_pips": 1.0,
        "swap_long": 8.5,
        "swap_short": -15.2,
        "point": 0.001,
        "pip_value": 6.5  # Varie avec USD/JPY
    },
    "GBPJPY": {
        "commission": 3.0,
        "spread_pips": 2.5,
        "swap_long": 5.2,
        "swap_short": -12.8,
        "point": 0.001,
        "pip_value": 6.5
    },
    "EURJPY": {
        "commission": 3.0,
        "spread_pips": 1.8,
        "swap_long": 4.8,
        "swap_short": -11.5,
        "point": 0.001,
        "pip_value": 6.5
    }
}

# ============== VOLUME PROFILE CALCULATOR ==============

class VolumeProfileCalculator:
    def __init__(self, symbol: str):
        self.symbol = symbol
        self.config = FTMO_COSTS.get(symbol, FTMO_COSTS["EURUSD"])
        self.point = self.config["point"]
    
    def calculate(self, df_h4: pd.DataFrame, lookback: int = 24) -> Optional[Dict]:
        if df_h4 is None or len(df_h4) < 10:
            return None
        
        try:
            data = df_h4.tail(lookback)
            high = data['high'].max()
            low = data['low'].min()
            price_range = high - low
            
            if price_range <= 0:
                return None
            
            bucket_size = 2.0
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
            
            poc_idx = np.argmax(buckets)
            poc = bucket_prices[poc_idx]
            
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
            
            mean_vol = buckets.mean()
            std_vol = buckets.std() if buckets.std() > 0 else mean_vol * 0.1
            
            hvn = [{'price': bucket_prices[i], 'vol': buckets[i]} 
                   for i in range(len(buckets)) if buckets[i] > mean_vol + 1.5 * std_vol]
            lvn = [{'price': bucket_prices[i], 'vol': buckets[i]} 
                   for i in range(len(buckets)) if 0 < buckets[i] < mean_vol - 0.5 * std_vol]
            
            return {'poc': poc, 'vah': vah, 'val': val, 'hvn': hvn, 'lvn': lvn}
        except:
            return None
    
    def get_trend(self, df: pd.DataFrame) -> str:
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
        """VERSION OPTIMISEE pour FTMO"""
        long_score = 0
        short_score = 0
        long_reasons = []
        short_reasons = []
        
        va_range = vp['vah'] - vp['val']
        val_dist = abs(price - vp['val']) / va_range if va_range > 0 else 1
        vah_dist = abs(price - vp['vah']) / va_range if va_range > 0 else 1
        
        # LONG - Eviter 0-5%, favoriser 15-30%
        if val_dist < 0.05:
            pass
        elif 0.15 <= val_dist <= 0.30:
            long_score += 6
            long_reasons.append(f"Prix zone optimale basse ({val_dist*100:.1f}% dist)")
        elif 0.05 <= val_dist < 0.15:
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
        
        lvn_below = [l for l in vp['lvn'] if l['price'] < price]
        if lvn_below:
            long_score += 1
            long_reasons.append("LVN support identifie")
        
        # SHORT - Eviter 0-5%, favoriser 15-30%
        if vah_dist < 0.05:
            pass
        elif 0.15 <= vah_dist <= 0.30:
            short_score += 6
            short_reasons.append(f"Prix zone optimale haute ({vah_dist*100:.1f}% dist)")
        elif 0.05 <= vah_dist < 0.15:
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
        
        short_score += 1  # Bonus SELL
        
        min_score = 8
        if long_score >= min_score and long_score > short_score:
            return 'BUY', long_score, long_reasons
        elif short_score >= min_score and short_score > long_score:
            return 'SELL', short_score, short_reasons
        
        return 'HOLD', 0, []


# ============== DATA LOADING ==============

def load_histdata_zip(zip_path: Path) -> Optional[pd.DataFrame]:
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
                            if v == 0:
                                v = max((h - l) * 100000, 1)
                            data.append({
                                'time': dt,
                                'open': o, 'high': h, 'low': l, 'close': c, 'volume': v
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
    symbol_dir = SCRIPT_DIR / symbol
    if not symbol_dir.exists():
        return None
    
    pattern = f"HISTDATA_COM_ASCII_{symbol}_M1{year}"
    zip_files = sorted(symbol_dir.glob(f"{pattern}*.zip"))
    
    if not zip_files:
        return None
    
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
    tf_map = {'M5': '5min', 'M15': '15min', 'H1': '1h', 'H4': '4h', 'D1': '1D'}
    rule = tf_map.get(timeframe, '15min')
    
    return df_m1.resample(rule).agg({
        'open': 'first', 'high': 'max', 'low': 'min', 'close': 'last', 'volume': 'sum'
    }).dropna()


# ============== FTMO BACKTEST ENGINE ==============

class FTMOBacktestEngine:
    def __init__(self):
        self.initial_capital = INITIAL_CAPITAL
        self.capital = INITIAL_CAPITAL
        self.daily_start_capital = INITIAL_CAPITAL
        self.current_date = None
        
        self.open_positions = []  # Positions ouvertes
        self.trades = []          # Historique trades
        self.trade_log = []
        
        self.is_stopped_daily = False
        self.is_stopped_total = False
        self.stopped_reason = None
        
        self.vp_calculators = {s: VolumeProfileCalculator(s) for s in SYMBOLS}
        
        # Stats
        self.total_commission = 0
        self.total_swap = 0
        self.daily_pnl = 0
        
        # Cooldown par symbole (évite overtrading)
        self.symbol_cooldown = {s: 0 for s in SYMBOLS}
        self.COOLDOWN_BARS = 16  # 4 heures en M15
    
    def _check_ftmo_limits(self):
        """Vérifie les limites FTMO"""
        # Daily loss limit (-4%)
        daily_loss_pct = (self.capital - self.daily_start_capital) / self.daily_start_capital * 100
        if daily_loss_pct <= DAILY_LOSS_LIMIT:
            self.is_stopped_daily = True
            self.stopped_reason = f"Daily loss limit ({daily_loss_pct:.2f}%)"
            return False
        
        # Total loss limit (-8%)
        total_loss_pct = (self.capital - self.initial_capital) / self.initial_capital * 100
        if total_loss_pct <= TOTAL_LOSS_LIMIT:
            self.is_stopped_total = True
            self.stopped_reason = f"Total loss limit ({total_loss_pct:.2f}%)"
            return False
        
        return True
    
    def _new_day(self, current_date):
        """Nouveau jour de trading"""
        if self.current_date != current_date:
            self.current_date = current_date
            self.daily_start_capital = self.capital
            self.daily_pnl = 0
            self.is_stopped_daily = False
    
    def _can_open_trade(self, symbol: str) -> Tuple[bool, str]:
        """Vérifie si on peut ouvrir un trade"""
        if self.is_stopped_total:
            return False, "Total loss limit atteint"
        
        if self.is_stopped_daily:
            return False, "Daily loss limit atteint"
        
        # Cooldown actif sur ce symbole?
        if self.symbol_cooldown[symbol] > 0:
            return False, f"Cooldown actif sur {symbol}"
        
        # Max 3 trades simultanés
        if len(self.open_positions) >= MAX_SIMULTANEOUS_TRADES:
            return False, f"Max {MAX_SIMULTANEOUS_TRADES} trades atteint"
        
        # Pas de trade sur même symbole
        for pos in self.open_positions:
            if pos['symbol'] == symbol:
                return False, f"Trade déjà ouvert sur {symbol}"
        
        return True, ""
    
    def _calculate_costs(self, symbol: str, lot_size: float, direction: str, hold_days: int) -> Dict:
        """Calcule les coûts FTMO (commission + swap)"""
        config = FTMO_COSTS[symbol]
        
        # Commission (round-trip)
        commission = config['commission'] * lot_size
        
        # Spread cost
        spread_cost = config['spread_pips'] * config['pip_value'] * lot_size
        
        # Swap (par jour)
        if direction == 'BUY':
            swap_per_day = config['swap_long'] * lot_size
        else:
            swap_per_day = config['swap_short'] * lot_size
        
        total_swap = swap_per_day * hold_days
        
        return {
            'commission': commission,
            'spread_cost': spread_cost,
            'swap': total_swap,
            'total_costs': commission + spread_cost + total_swap
        }
    
    def _calculate_lot_size(self, symbol: str, entry: float, sl: float) -> float:
        """Calcule lot size avec règles FTMO strictes - PAS DE COMPOUND"""
        config = FTMO_COSTS[symbol]
        
        # FTMO: Toujours baser sur capital INITIAL pour éviter compound excessif
        base_capital = self.initial_capital  # $10,000 fixe
        
        # DD max 0.5% par trade = $50 max perte
        max_loss_amount = base_capital * (MAX_DD_PER_TRADE / 100)
        
        sl_pips = abs(entry - sl) / config['point']
        if sl_pips == 0:
            return 0.01
        
        loss_per_lot = sl_pips * config['pip_value']
        
        if loss_per_lot == 0:
            return 0.01
        
        lot_size = max_loss_amount / loss_per_lot
        
        # FTMO 10k: Max 0.1 lot pour être conservateur
        lot_size = max(0.01, min(lot_size, 0.10))
        return round(lot_size, 2)
    
    def _calculate_sl_tp(self, symbol: str, direction: str, price: float, vp: Dict) -> Tuple[float, float]:
        config = FTMO_COSTS[symbol]
        point = config['point']
        
        if direction == 'BUY':
            sl = vp['val'] - 15 * point
            tp = vp['poc'] if vp['poc'] > price else vp['vah']
            sl_dist = price - sl
            tp_dist = tp - price
            if tp_dist < sl_dist * 2:
                tp = price + sl_dist * 2.5
        else:
            sl = vp['vah'] + 15 * point
            tp = vp['poc'] if vp['poc'] < price else vp['val']
            sl_dist = sl - price
            tp_dist = price - tp
            if tp_dist < sl_dist * 2:
                tp = price - sl_dist * 2.5
        
        return sl, tp
    
    def _check_exit(self, pos: Dict, current_price: float, current_time: datetime) -> Optional[Dict]:
        """Vérifie si position doit être fermée"""
        symbol = pos['symbol']
        config = FTMO_COSTS[symbol]
        
        if pos['type'] == 'BUY':
            if current_price <= pos['sl']:
                return {'exit_price': pos['sl'], 'exit_reason': 'Stop Loss', 'exit_time': current_time}
            if current_price >= pos['tp']:
                return {'exit_price': pos['tp'], 'exit_reason': 'Take Profit', 'exit_time': current_time}
        else:
            if current_price >= pos['sl']:
                return {'exit_price': pos['sl'], 'exit_reason': 'Stop Loss', 'exit_time': current_time}
            if current_price <= pos['tp']:
                return {'exit_price': pos['tp'], 'exit_reason': 'Take Profit', 'exit_time': current_time}
        
        return None
    
    def _close_position(self, pos: Dict, exit_result: Dict):
        """Ferme une position et calcule P/L avec coûts FTMO"""
        symbol = pos['symbol']
        config = FTMO_COSTS[symbol]
        
        entry = pos['entry_price']
        exit_price = exit_result['exit_price']
        exit_time = exit_result['exit_time']
        
        # Calcul P/L brut
        if pos['type'] == 'BUY':
            pips = (exit_price - entry) / config['point']
        else:
            pips = (entry - exit_price) / config['point']
        
        gross_pnl = pips * config['pip_value'] * pos['lot_size']
        
        # Calcul des coûts FTMO
        entry_time = datetime.fromisoformat(pos['entry_time']) if isinstance(pos['entry_time'], str) else pos['entry_time']
        hold_days = max(1, (exit_time - entry_time).days)
        
        costs = self._calculate_costs(symbol, pos['lot_size'], pos['type'], hold_days)
        
        net_pnl = gross_pnl - costs['total_costs']
        
        self.capital += net_pnl
        self.daily_pnl += net_pnl
        self.total_commission += costs['commission']
        self.total_swap += costs['swap']
        
        trade = {
            'symbol': symbol,
            'type': pos['type'],
            'entry_time': str(pos['entry_time']),
            'entry_price': entry,
            'exit_time': str(exit_time),
            'exit_price': exit_price,
            'sl': pos['sl'],
            'tp': pos['tp'],
            'lot_size': pos['lot_size'],
            'pips': pips,
            'gross_pnl': gross_pnl,
            'commission': costs['commission'],
            'spread_cost': costs['spread_cost'],
            'swap': costs['swap'],
            'total_costs': costs['total_costs'],
            'net_pnl': net_pnl,
            'exit_reason': exit_result['exit_reason'],
            'score': pos['score'],
            'reasons': pos['reasons'],
            'capital_after': self.capital
        }
        
        self.trades.append(trade)
        self._log_exit(trade)
        
        # Vérifier limites FTMO après chaque trade
        self._check_ftmo_limits()
    
    def _log_entry(self, pos: Dict):
        self.trade_log.append({
            'action': 'ENTRY',
            'time': str(pos['entry_time']),
            'symbol': pos['symbol'],
            'type': pos['type'],
            'price': pos['entry_price'],
            'lot_size': pos['lot_size'],
            'sl': pos['sl'],
            'tp': pos['tp'],
            'score': pos['score'],
            'reasons': pos['reasons']
        })
        
        marker = "+" if pos['type'] == 'BUY' else "-"
        print(f"    {marker} {pos['symbol']} {pos['type']} @ {pos['entry_price']:.5f} | Lot: {pos['lot_size']} | Score: {pos['score']}")
    
    def _log_exit(self, trade: Dict):
        self.trade_log.append({
            'action': 'EXIT',
            'time': trade['exit_time'],
            'symbol': trade['symbol'],
            'exit_price': trade['exit_price'],
            'exit_reason': trade['exit_reason'],
            'gross_pnl': trade['gross_pnl'],
            'costs': trade['total_costs'],
            'net_pnl': trade['net_pnl']
        })
        
        emoji = "[WIN]" if trade['net_pnl'] > 0 else "[LOSS]"
        print(f"    {emoji} {trade['symbol']} {trade['exit_reason']} | Gross: ${trade['gross_pnl']:+.2f} | Costs: ${trade['total_costs']:.2f} | Net: ${trade['net_pnl']:+.2f}")
    
    def run(self, all_data: Dict[str, pd.DataFrame]) -> Dict:
        """Execute backtest FTMO sur tous les symboles"""
        print("\n" + "="*70)
        print("  BACKTEST FTMO - Volume Profile Strategy")
        print("="*70)
        print(f"  Capital: ${self.initial_capital:,}")
        print(f"  Risque: {RISK_PERCENT}% | Max DD/trade: {MAX_DD_PER_TRADE}%")
        print(f"  Max trades simultanés: {MAX_SIMULTANEOUS_TRADES}")
        print(f"  Daily limit: {DAILY_LOSS_LIMIT}% | Total limit: {TOTAL_LOSS_LIMIT}%")
        print("="*70 + "\n")
        
        # Préparer données M15 et H4 pour chaque symbole
        symbol_data = {}
        for symbol, df_m1 in all_data.items():
            df_m15 = resample_ohlcv(df_m1, 'M15')
            df_h4 = resample_ohlcv(df_m1, 'H4')
            symbol_data[symbol] = {
                'm15': df_m15,
                'h4': df_h4,
                'h4_times': list(df_h4.index),
                'h4_idx': 0
            }
            print(f"  {symbol}: {len(df_m15)} M15 bars | {len(df_h4)} H4 bars")
        
        # Trouver la plage de temps commune
        all_times = set()
        for symbol, data in symbol_data.items():
            all_times.update(data['m15'].index)
        all_times = sorted(all_times)
        
        print(f"\n  Période: {all_times[0].date()} -> {all_times[-1].date()}")
        print(f"  Total bars: {len(all_times)}\n")
        
        # Boucle principale
        stats = {'signals': {s: {'BUY': 0, 'SELL': 0, 'HOLD': 0, 'BLOCKED': 0} for s in SYMBOLS}}
        
        for i, current_time in enumerate(all_times[100:], 100):
            # Nouveau jour?
            self._new_day(current_time.date())
            
            # Décrémenter cooldowns
            for s in SYMBOLS:
                if self.symbol_cooldown[s] > 0:
                    self.symbol_cooldown[s] -= 1
            
            # Stop total?
            if self.is_stopped_total:
                print(f"\n  [STOP] {self.stopped_reason}")
                break
            
            # Gérer positions ouvertes
            for pos in self.open_positions[:]:
                symbol = pos['symbol']
                if current_time in symbol_data[symbol]['m15'].index:
                    current_price = symbol_data[symbol]['m15'].loc[current_time, 'close']
                    exit_result = self._check_exit(pos, current_price, current_time)
                    if exit_result:
                        self._close_position(pos, exit_result)
                        self.open_positions.remove(pos)
                        # Activer cooldown après fermeture
                        self.symbol_cooldown[symbol] = self.COOLDOWN_BARS
            
            # Skip si daily stop
            if self.is_stopped_daily:
                continue
            
            # Chercher nouveaux signaux sur chaque symbole
            for symbol in SYMBOLS:
                data = symbol_data[symbol]
                
                if current_time not in data['m15'].index:
                    continue
                
                current_price = data['m15'].loc[current_time, 'close']
                
                # Peut-on ouvrir un trade?
                can_trade, reason = self._can_open_trade(symbol)
                if not can_trade:
                    stats['signals'][symbol]['BLOCKED'] += 1
                    continue
                
                # Trouver H4 correspondant
                h4_times = data['h4_times']
                h4_idx = data['h4_idx']
                while h4_idx < len(h4_times) - 1 and h4_times[h4_idx + 1] <= current_time:
                    h4_idx += 1
                data['h4_idx'] = h4_idx
                
                if h4_idx < 24:
                    continue
                
                h4_window = data['h4'].iloc[max(0, h4_idx - 24):h4_idx + 1].copy()
                if len(h4_window) < 20:
                    continue
                
                # Calcul VP et signal
                vp_calc = self.vp_calculators[symbol]
                vp = vp_calc.calculate(h4_window)
                if not vp:
                    continue
                
                trend = vp_calc.get_trend(h4_window)
                signal, score, reasons = vp_calc.analyze_signal(current_price, vp, trend)
                
                stats['signals'][symbol][signal] += 1
                
                if signal in ['BUY', 'SELL']:
                    sl, tp = self._calculate_sl_tp(symbol, signal, current_price, vp)
                    lot_size = self._calculate_lot_size(symbol, current_price, sl)
                    
                    position = {
                        'symbol': symbol,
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
                    
                    self.open_positions.append(position)
                    self._log_entry(position)
        
        # Fermer positions restantes
        for pos in self.open_positions[:]:
            symbol = pos['symbol']
            last_price = symbol_data[symbol]['m15'].iloc[-1]['close']
            self._close_position(pos, {
                'exit_price': last_price,
                'exit_reason': 'End of backtest',
                'exit_time': all_times[-1]
            })
            self.open_positions.remove(pos)
        
        return self._generate_report(stats)
    
    def _generate_report(self, stats: Dict) -> Dict:
        if not self.trades:
            return {'total_trades': 0}
        
        wins = [t for t in self.trades if t['net_pnl'] > 0]
        losses = [t for t in self.trades if t['net_pnl'] <= 0]
        
        total_gross = sum(t['gross_pnl'] for t in self.trades)
        total_net = sum(t['net_pnl'] for t in self.trades)
        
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
        
        # Par symbole
        by_symbol = {}
        for symbol in SYMBOLS:
            sym_trades = [t for t in self.trades if t['symbol'] == symbol]
            if sym_trades:
                sym_wins = [t for t in sym_trades if t['net_pnl'] > 0]
                by_symbol[symbol] = {
                    'trades': len(sym_trades),
                    'wins': len(sym_wins),
                    'winrate': len(sym_wins) / len(sym_trades) * 100,
                    'net_pnl': sum(t['net_pnl'] for t in sym_trades),
                    'costs': sum(t['total_costs'] for t in sym_trades)
                }
        
        return {
            'initial_capital': self.initial_capital,
            'final_capital': self.capital,
            'total_gross_pnl': total_gross,
            'total_net_pnl': total_net,
            'total_commission': self.total_commission,
            'total_swap': self.total_swap,
            'total_costs': self.total_commission + self.total_swap,
            'total_trades': len(self.trades),
            'wins': len(wins),
            'losses': len(losses),
            'winrate': len(wins) / len(self.trades) * 100,
            'max_drawdown_pct': max_dd,
            'by_symbol': by_symbol,
            'signals': stats['signals'],
            'trades': self.trades,
            'log': self.trade_log,
            'stopped': self.is_stopped_total,
            'stopped_reason': self.stopped_reason
        }


# ============== MAIN ==============

def main():
    print("\n" + "="*70)
    print("  BACKTEST VOLUME PROFILE - CONDITIONS FTMO")
    print("="*70)
    print(f"  Compte: ${INITIAL_CAPITAL:,}")
    print(f"  Risque: {RISK_PERCENT}% | Max DD/trade: {MAX_DD_PER_TRADE}%")
    print(f"  Daily limit: {DAILY_LOSS_LIMIT}% | Total limit: {TOTAL_LOSS_LIMIT}%")
    print(f"  Periode: {START_YEAR}")
    print("="*70 + "\n")
    
    # Charger données
    all_data = {}
    for symbol in SYMBOLS:
        print(f"[{symbol}] Chargement...")
        
        dfs = []
        for year in range(START_YEAR, END_YEAR + 1):
            df = load_symbol_data(symbol, year)
            if df is not None:
                dfs.append(df)
        
        if dfs:
            combined = pd.concat(dfs)
            combined = combined[~combined.index.duplicated(keep='first')]
            combined.sort_index(inplace=True)
            all_data[symbol] = combined
            print(f"    {len(combined):,} M1 bars")
    
    if not all_data:
        print("Aucune donnée trouvée!")
        return
    
    # Lancer backtest
    engine = FTMOBacktestEngine()
    report = engine.run(all_data)
    
    # Sauvegarder log
    log_file = SCRIPT_DIR / f"FTMO_backtest_log_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    with open(log_file, 'w', encoding='utf-8') as f:
        json.dump(report, f, indent=2, default=str)
    
    # Afficher résultats
    print("\n" + "="*70)
    print("  RESULTATS FTMO")
    print("="*70)
    print(f"  Capital initial: ${report['initial_capital']:,}")
    print(f"  Capital final:   ${report['final_capital']:,.2f}")
    print(f"  P/L Brut:        ${report['total_gross_pnl']:+,.2f}")
    print(f"  Commissions:     ${report['total_commission']:,.2f}")
    print(f"  Swaps:           ${report['total_swap']:+,.2f}")
    print(f"  P/L Net:         ${report['total_net_pnl']:+,.2f} ({(report['final_capital']/report['initial_capital']-1)*100:+.1f}%)")
    print("-"*70)
    print(f"  Total trades:    {report['total_trades']}")
    print(f"  Win Rate:        {report['winrate']:.1f}%")
    print(f"  Max Drawdown:    {report['max_drawdown_pct']:.2f}%")
    
    if report.get('stopped'):
        print(f"\n  [!] STOPPED: {report['stopped_reason']}")
    
    print("\n  Par symbole:")
    for symbol, data in report.get('by_symbol', {}).items():
        print(f"    {symbol}: {data['trades']} trades | WR: {data['winrate']:.0f}% | Net: ${data['net_pnl']:+,.0f} | Costs: ${data['costs']:.0f}")
    
    print(f"\n[OK] Log sauvegardé: {log_file.name}")
    print("="*70 + "\n")


if __name__ == "__main__":
    main()

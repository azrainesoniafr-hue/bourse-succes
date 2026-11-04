#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
LIVE TRADING - Volume Profile Strategy - CONDITIONS FTMO
- Compte: $10,000
- Risque: 1% par trade
- Max DD par trade: 0.5%
- Max 3 trades simultanés (pas même symbole)
- -4% daily = stop pour aujourd'hui
- -8% total = stop définitif
- Commissions et swaps FTMO inclus dans calculs
"""
import os, sys
if os.getenv("DRY_RUN", "true").strip().lower() != "false":
    sys.exit("DRY_RUN=true: this legacy module sends real orders to MT5. Set DRY_RUN=false to run it.")

import os
import sys
import time
import logging
import json
import requests
import pandas as pd
import numpy as np
from datetime import datetime, timedelta, date
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from threading import Thread, Event
import signal

from config.settings import get_settings

# Configuration logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('ftmo_live_trading.log', encoding='utf-8'),
        logging.StreamHandler(sys.stdout)
    ]
)
logger = logging.getLogger(__name__)

# ============== CONFIGURATION FTMO ==============

SYMBOLS = ["EURUSD", "GBPUSD", "XAUUSD", "USDJPY", "GBPJPY", "EURJPY"]
INITIAL_CAPITAL = 10000  # FTMO 10k
RISK_PERCENT = 1.0       # 1% par trade
MAX_DD_PER_TRADE = 0.5   # 0.5% max DD par trade
MAX_SIMULTANEOUS_TRADES = 3
DAILY_LOSS_LIMIT = -4.0  # -4% = stop pour aujourd'hui
TOTAL_LOSS_LIMIT = -8.0  # -8% = stop définitif

# MT5 Bridge
MT5_BRIDGE_URL = get_settings().bridge_url

# Intervalles
CHECK_INTERVAL = 60  # Vérifier chaque minute
SIGNAL_INTERVAL = 900  # Signal toutes les 15 min (M15)

# Cooldown
COOLDOWN_MINUTES = 240  # 4 heures

# ============== FTMO COSTS ==============

FTMO_COSTS = {
    "EURUSD": {"commission": 3.0, "spread_pips": 0.8, "swap_long": -6.5, "swap_short": 1.2, "point": 0.00001, "pip_value": 10.0},
    "GBPUSD": {"commission": 3.0, "spread_pips": 1.2, "swap_long": -4.8, "swap_short": 0.5, "point": 0.00001, "pip_value": 10.0},
    "XAUUSD": {"commission": 5.0, "spread_pips": 25, "swap_long": -35.0, "swap_short": 12.0, "point": 0.01, "pip_value": 1.0},
    "USDJPY": {"commission": 3.0, "spread_pips": 1.0, "swap_long": 8.5, "swap_short": -15.2, "point": 0.001, "pip_value": 6.5},
    "GBPJPY": {"commission": 3.0, "spread_pips": 2.5, "swap_long": 5.2, "swap_short": -12.8, "point": 0.001, "pip_value": 6.5},
    "EURJPY": {"commission": 3.0, "spread_pips": 1.8, "swap_long": 4.8, "swap_short": -11.5, "point": 0.001, "pip_value": 6.5}
}


# ============== MT5 BRIDGE CLIENT ==============

class MT5Client:
    def __init__(self, base_url: str = MT5_BRIDGE_URL):
        self.base_url = base_url
        self.connected = False
    
    def _request(self, endpoint: str, method: str = 'GET', data: dict = None) -> Optional[dict]:
        try:
            url = f"{self.base_url}{endpoint}"
            if method == 'GET':
                response = requests.get(url, timeout=10)
            else:
                response = requests.post(url, json=data, timeout=10)
            
            if response.status_code == 200:
                return response.json()
            else:
                logger.error(f"MT5 request failed: {response.status_code}")
                return None
        except Exception as e:
            logger.error(f"MT5 connection error: {e}")
            return None
    
    def connect(self) -> bool:
        result = self._request('/mt5/connect', 'POST')
        if result and result.get('success'):
            self.connected = True
            logger.info("MT5 connected")
            return True
        return False
    
    def get_account_info(self) -> Optional[dict]:
        return self._request('/mt5/account')
    
    def get_positions(self) -> List[dict]:
        result = self._request('/mt5/positions')
        if result and 'positions' in result:
            return result['positions']
        return []
    
    def get_rates(self, symbol: str, timeframe: str, count: int = 100) -> Optional[pd.DataFrame]:
        data = {'symbol': symbol, 'timeframe': timeframe, 'count': count}
        result = self._request('/mt5/rates', 'POST', data)
        if result and 'rates' in result:
            df = pd.DataFrame(result['rates'])
            if 'time' in df.columns:
                df['time'] = pd.to_datetime(df['time'], unit='s')
                df.set_index('time', inplace=True)
            return df
        return None
    
    def get_tick(self, symbol: str) -> Optional[dict]:
        result = self._request(f'/mt5/tick/{symbol}')
        return result
    
    def place_order(self, symbol: str, order_type: str, lot_size: float, 
                    sl: float = None, tp: float = None, comment: str = "") -> Optional[dict]:
        data = {
            'symbol': symbol,
            'type': order_type,
            'lot_size': lot_size,
            'sl': sl,
            'tp': tp,
            'comment': comment
        }
        return self._request('/mt5/trade', 'POST', data)
    
    def close_position(self, ticket: int) -> Optional[dict]:
        return self._request(f'/mt5/close/{ticket}', 'POST')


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
            
            num_buckets = max(20, min(int(price_range / (2.0 * self.point)), 200))
            buckets = np.zeros(num_buckets)
            bucket_prices = np.linspace(low, high, num_buckets)
            bucket_width = (high - low) / num_buckets
            
            for _, row in data.iterrows():
                candle_low = row['low']
                candle_high = row['high']
                candle_volume = row.get('tick_volume', row.get('volume', (candle_high - candle_low) * 100000))
                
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
            
            lvn = [{'price': bucket_prices[i], 'vol': buckets[i]} 
                   for i in range(len(buckets)) if 0 < buckets[i] < mean_vol - 0.5 * std_vol]
            
            return {'poc': poc, 'vah': vah, 'val': val, 'lvn': lvn}
        except Exception as e:
            logger.error(f"VP calculation error: {e}")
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
        """VERSION OPTIMISEE FTMO"""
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
            long_reasons.append(f"Prix zone optimale basse ({val_dist*100:.1f}%)")
        elif 0.05 <= val_dist < 0.15:
            long_score += 3
            long_reasons.append(f"Prix proche VAL ({val_dist*100:.1f}%)")
        
        if price < vp['poc']:
            long_score += 3
            long_reasons.append("Prix sous POC")
        
        if trend == 'bullish':
            long_score += 3
            long_reasons.append("Tendance H4 haussiere")
        elif trend == 'neutral':
            long_score += 1
        
        lvn_below = [l for l in vp['lvn'] if l['price'] < price]
        if lvn_below:
            long_score += 1
            long_reasons.append("LVN support")
        
        # SHORT - Eviter 0-5%, favoriser 15-30%
        if vah_dist < 0.05:
            pass
        elif 0.15 <= vah_dist <= 0.30:
            short_score += 6
            short_reasons.append(f"Prix zone optimale haute ({vah_dist*100:.1f}%)")
        elif 0.05 <= vah_dist < 0.15:
            short_score += 3
            short_reasons.append(f"Prix proche VAH ({vah_dist*100:.1f}%)")
        
        if price > vp['poc']:
            short_score += 3
            short_reasons.append("Prix au-dessus POC")
        
        if trend == 'bearish':
            short_score += 3
            short_reasons.append("Tendance H4 baissiere")
        elif trend == 'neutral':
            short_score += 1
        
        lvn_above = [l for l in vp['lvn'] if l['price'] > price]
        if lvn_above:
            short_score += 1
            short_reasons.append("LVN resistance")
        
        short_score += 1  # Bonus SELL
        
        min_score = 8
        if long_score >= min_score and long_score > short_score:
            return 'BUY', long_score, long_reasons
        elif short_score >= min_score and short_score > long_score:
            return 'SELL', short_score, short_reasons
        
        return 'HOLD', 0, []


# ============== FTMO LIVE TRADER ==============

class FTMOLiveTrader:
    def __init__(self):
        self.mt5 = MT5Client()
        self.vp_calculators = {s: VolumeProfileCalculator(s) for s in SYMBOLS}
        
        # État FTMO
        self.initial_capital = INITIAL_CAPITAL
        self.daily_start_capital = INITIAL_CAPITAL
        self.current_date = None
        
        self.is_stopped_daily = False
        self.is_stopped_total = False
        self.stopped_reason = None
        
        # Cooldowns
        self.symbol_cooldown = {s: datetime.min for s in SYMBOLS}
        
        # Trades log
        self.trades_log = []
        
        # Stop event
        self.stop_event = Event()
        
        # Last signal time
        self.last_signal_time = datetime.min
    
    def _get_account_balance(self) -> float:
        info = self.mt5.get_account_info()
        if info:
            return info.get('balance', self.initial_capital)
        return self.initial_capital
    
    def _check_ftmo_limits(self) -> bool:
        balance = self._get_account_balance()
        
        # Daily loss limit
        daily_pnl_pct = (balance - self.daily_start_capital) / self.daily_start_capital * 100
        if daily_pnl_pct <= DAILY_LOSS_LIMIT:
            self.is_stopped_daily = True
            self.stopped_reason = f"Daily loss limit ({daily_pnl_pct:.2f}%)"
            logger.warning(f"[FTMO LIMIT] {self.stopped_reason}")
            return False
        
        # Total loss limit
        total_pnl_pct = (balance - self.initial_capital) / self.initial_capital * 100
        if total_pnl_pct <= TOTAL_LOSS_LIMIT:
            self.is_stopped_total = True
            self.stopped_reason = f"Total loss limit ({total_pnl_pct:.2f}%)"
            logger.warning(f"[FTMO LIMIT] {self.stopped_reason}")
            return False
        
        return True
    
    def _new_day(self):
        today = date.today()
        if self.current_date != today:
            self.current_date = today
            self.daily_start_capital = self._get_account_balance()
            self.is_stopped_daily = False
            logger.info(f"[NEW DAY] {today} - Start capital: ${self.daily_start_capital:.2f}")
    
    def _can_open_trade(self, symbol: str) -> Tuple[bool, str]:
        if self.is_stopped_total:
            return False, "Total loss limit"
        
        if self.is_stopped_daily:
            return False, "Daily loss limit"
        
        # Cooldown
        if datetime.now() < self.symbol_cooldown[symbol]:
            remaining = (self.symbol_cooldown[symbol] - datetime.now()).seconds // 60
            return False, f"Cooldown ({remaining}min)"
        
        # Get open positions
        positions = self.mt5.get_positions()
        
        # Max 3 trades
        if len(positions) >= MAX_SIMULTANEOUS_TRADES:
            return False, f"Max {MAX_SIMULTANEOUS_TRADES} trades"
        
        # No duplicate symbol
        for pos in positions:
            if pos.get('symbol', '').replace('.', '') == symbol.replace('.', ''):
                return False, f"Trade already open on {symbol}"
        
        return True, ""
    
    def _calculate_lot_size(self, symbol: str, entry: float, sl: float) -> float:
        config = FTMO_COSTS[symbol]
        
        # Base sur capital initial (pas de compound)
        max_loss = self.initial_capital * (MAX_DD_PER_TRADE / 100)  # $50
        
        sl_pips = abs(entry - sl) / config['point']
        if sl_pips == 0:
            return 0.01
        
        loss_per_lot = sl_pips * config['pip_value']
        if loss_per_lot == 0:
            return 0.01
        
        lot_size = max_loss / loss_per_lot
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
        
        return round(sl, 5), round(tp, 5)
    
    def _process_symbol(self, symbol: str):
        """Process signal for a symbol"""
        can_trade, reason = self._can_open_trade(symbol)
        if not can_trade:
            logger.debug(f"[{symbol}] Cannot trade: {reason}")
            return
        
        # Get H4 data
        df_h4 = self.mt5.get_rates(symbol, 'H4', 50)
        if df_h4 is None or len(df_h4) < 24:
            logger.warning(f"[{symbol}] Not enough H4 data")
            return
        
        # Get current price
        tick = self.mt5.get_tick(symbol)
        if not tick:
            return
        
        current_price = (tick.get('bid', 0) + tick.get('ask', 0)) / 2
        if current_price == 0:
            return
        
        # Calculate VP
        vp_calc = self.vp_calculators[symbol]
        vp = vp_calc.calculate(df_h4)
        if not vp:
            return
        
        # Get trend
        trend = vp_calc.get_trend(df_h4)
        
        # Analyze signal
        signal, score, reasons = vp_calc.analyze_signal(current_price, vp, trend)
        
        if signal in ['BUY', 'SELL']:
            sl, tp = self._calculate_sl_tp(symbol, signal, current_price, vp)
            lot_size = self._calculate_lot_size(symbol, current_price, sl)
            
            # Place order
            comment = f"VP_{signal}_{score}"
            result = self.mt5.place_order(
                symbol=symbol,
                order_type=signal,
                lot_size=lot_size,
                sl=sl,
                tp=tp,
                comment=comment
            )
            
            if result and result.get('success'):
                # Set cooldown
                self.symbol_cooldown[symbol] = datetime.now() + timedelta(minutes=COOLDOWN_MINUTES)
                
                logger.info(f"[TRADE] {symbol} {signal} @ {current_price:.5f} | Lot: {lot_size} | SL: {sl:.5f} | TP: {tp:.5f}")
                logger.info(f"        Score: {score} | Reasons: {', '.join(reasons)}")
                
                self.trades_log.append({
                    'time': datetime.now().isoformat(),
                    'symbol': symbol,
                    'type': signal,
                    'price': current_price,
                    'lot_size': lot_size,
                    'sl': sl,
                    'tp': tp,
                    'score': score,
                    'reasons': reasons
                })
            else:
                logger.error(f"[{symbol}] Order failed: {result}")
    
    def run(self):
        """Main trading loop"""
        logger.info("="*60)
        logger.info("  FTMO LIVE TRADING - Volume Profile Strategy")
        logger.info("="*60)
        logger.info(f"  Capital: ${INITIAL_CAPITAL:,}")
        logger.info(f"  Risk: {RISK_PERCENT}% | Max DD/trade: {MAX_DD_PER_TRADE}%")
        logger.info(f"  Max trades: {MAX_SIMULTANEOUS_TRADES}")
        logger.info(f"  Daily limit: {DAILY_LOSS_LIMIT}% | Total limit: {TOTAL_LOSS_LIMIT}%")
        logger.info(f"  Symbols: {', '.join(SYMBOLS)}")
        logger.info("="*60)
        
        # Connect to MT5
        if not self.mt5.connect():
            logger.error("Failed to connect to MT5 Bridge")
            return
        
        # Get initial balance
        self.initial_capital = self._get_account_balance()
        self.daily_start_capital = self.initial_capital
        logger.info(f"Initial balance: ${self.initial_capital:.2f}")
        
        while not self.stop_event.is_set():
            try:
                # New day check
                self._new_day()
                
                # Check FTMO limits
                if not self._check_ftmo_limits():
                    if self.is_stopped_total:
                        logger.error("[STOPPED] Total loss limit reached - STOPPING TRADER")
                        break
                    # Daily stop - wait for next day
                    time.sleep(60)
                    continue
                
                # Check if it's time for signals (every 15 min aligned)
                now = datetime.now()
                if now.minute % 15 == 0 and (now - self.last_signal_time).seconds >= 60:
                    self.last_signal_time = now
                    
                    logger.info(f"\n[SIGNAL CHECK] {now.strftime('%H:%M')}")
                    
                    # Process each symbol
                    for symbol in SYMBOLS:
                        try:
                            self._process_symbol(symbol)
                        except Exception as e:
                            logger.error(f"[{symbol}] Error: {e}")
                    
                    # Log status
                    balance = self._get_account_balance()
                    positions = self.mt5.get_positions()
                    pnl_pct = (balance - self.initial_capital) / self.initial_capital * 100
                    logger.info(f"[STATUS] Balance: ${balance:.2f} ({pnl_pct:+.2f}%) | Positions: {len(positions)}")
                
                time.sleep(CHECK_INTERVAL)
                
            except KeyboardInterrupt:
                logger.info("Stopping trader...")
                break
            except Exception as e:
                logger.error(f"Main loop error: {e}")
                time.sleep(60)
        
        # Save trades log
        self._save_log()
        logger.info("Trader stopped")
    
    def _save_log(self):
        log_file = f"ftmo_trades_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        with open(log_file, 'w', encoding='utf-8') as f:
            json.dump({
                'initial_capital': self.initial_capital,
                'final_balance': self._get_account_balance(),
                'trades': self.trades_log,
                'stopped_reason': self.stopped_reason
            }, f, indent=2)
        logger.info(f"Log saved: {log_file}")
    
    def stop(self):
        self.stop_event.set()


# ============== MAIN ==============

def main():
    trader = FTMOLiveTrader()
    
    # Handle Ctrl+C
    def signal_handler(sig, frame):
        logger.info("\nReceived stop signal...")
        trader.stop()
    
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)
    
    trader.run()


if __name__ == "__main__":
    main()

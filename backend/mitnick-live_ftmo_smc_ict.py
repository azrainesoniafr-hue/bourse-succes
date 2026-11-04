#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
LIVE TRADING - SMC/ICT Strategy avec SL LIQUIDITY - CONDITIONS FTMO
Stratégie optimisée: +461% sur 6 mois de backtest

Configuration:
- Compte: $10,000 FTMO
- Risque: 1% par trade
- Max DD par trade: 0.5%
- Max 3 trades simultanés
- -4% daily = stop pour aujourd'hui
- -8% total = stop définitif
- SL: LIQUIDITY (zones de liquidité)
- Entry: LIMIT_PULLBACK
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
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple
from threading import Event
import signal as sig

# Ajouter le parent au path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from FTMO_SMC_ICT_BEST import (
    calculate_indicators,
    analyze_signal,
    calculate_sl_tp,
    SYMBOL_CONFIGS,
    BLOCKED_DAYS
)
from config.settings import get_settings

# Configuration logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('ftmo_smc_ict_live.log', encoding='utf-8'),
        logging.StreamHandler(sys.stdout)
    ]
)
logger = logging.getLogger(__name__)

# ============== CONFIGURATION FTMO ==============

# Symboles actifs (sans indices US pour l'instant)
ACTIVE_SYMBOLS = ["XAUUSD", "EURUSD", "GBPUSD", "USDJPY", "GBPJPY", "EURJPY"]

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

# Cooldown entre trades sur même symbole
COOLDOWN_MINUTES = 240  # 4 heures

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
    
    def get_positions(self) -> Optional[List[dict]]:
        result = self._request('/mt5/positions')
        if result:
            return result.get('positions', [])
        return None
    
    def get_rates(self, symbol: str, timeframe: str, count: int) -> Optional[pd.DataFrame]:
        result = self._request(f'/mt5/rates/{symbol}/{timeframe}/{count}')
        if result and 'rates' in result:
            df = pd.DataFrame(result['rates'])
            if 'time' in df.columns:
                df['time'] = pd.to_datetime(df['time'], unit='s')
                df.set_index('time', inplace=True)
            return df
        return None
    
    def get_tick(self, symbol: str) -> Optional[dict]:
        return self._request(f'/mt5/tick/{symbol}')
    
    def place_order(self, symbol: str, order_type: str, lot_size: float, 
                    sl: float, tp: float, comment: str = "") -> Optional[dict]:
        data = {
            'symbol': symbol,
            'type': order_type,
            'volume': lot_size,
            'sl': sl,
            'tp': tp,
            'comment': comment
        }
        return self._request('/mt5/order', 'POST', data)
    
    def place_limit_order(self, symbol: str, order_type: str, price: float,
                          lot_size: float, sl: float, tp: float, 
                          comment: str = "", expiration_minutes: int = 60) -> Optional[dict]:
        data = {
            'symbol': symbol,
            'type': f'{order_type}_LIMIT',
            'price': price,
            'volume': lot_size,
            'sl': sl,
            'tp': tp,
            'comment': comment,
            'expiration': expiration_minutes
        }
        return self._request('/mt5/pending_order', 'POST', data)


# ============== SMC/ICT LIVE TRADER ==============

class SMCICTLiveTrader:
    def __init__(self):
        self.mt5 = MT5Client()
        
        # État FTMO
        self.initial_capital = INITIAL_CAPITAL
        self.daily_start_capital = INITIAL_CAPITAL
        self.current_date = None
        
        self.is_stopped_daily = False
        self.is_stopped_total = False
        self.stopped_reason = None
        
        # Cooldowns
        self.symbol_cooldown = {s: datetime.min for s in ACTIVE_SYMBOLS}
        
        # Trades log
        self.trades_log = []
        
        # Stop event
        self.stop_event = Event()
        
        # Last signal time
        self.last_signal_time = datetime.min
        
        # Cache des données
        self.data_cache = {}
    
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
            if not self.is_stopped_daily:
                logger.warning(f"[FTMO] Daily loss limit reached: {daily_pnl_pct:.2f}%")
                self.is_stopped_daily = True
                self.stopped_reason = "Daily loss limit"
            return False
        
        # Total loss limit
        total_pnl_pct = (balance - self.initial_capital) / self.initial_capital * 100
        if total_pnl_pct <= TOTAL_LOSS_LIMIT:
            logger.error(f"[FTMO] Total loss limit reached: {total_pnl_pct:.2f}%")
            self.is_stopped_total = True
            self.stopped_reason = "Total loss limit"
            return False
        
        return True
    
    def _new_day(self):
        today = datetime.now().date()
        if self.current_date != today:
            self.current_date = today
            self.daily_start_capital = self._get_account_balance()
            self.is_stopped_daily = False
            logger.info(f"[NEW DAY] {today} | Start capital: ${self.daily_start_capital:.2f}")
    
    def _can_open_trade(self, symbol: str) -> Tuple[bool, str]:
        # Check if symbol is enabled
        config = SYMBOL_CONFIGS.get(symbol)
        if not config or not config.get('enabled', False):
            return False, "Symbol disabled"
        
        # Check blocked days
        if datetime.now().weekday() in BLOCKED_DAYS:
            return False, "Blocked day (Sunday)"
        
        # Check cooldown
        if datetime.now() < self.symbol_cooldown[symbol]:
            remaining = (self.symbol_cooldown[symbol] - datetime.now()).seconds // 60
            return False, f"Cooldown: {remaining}min"
        
        # Check max simultaneous trades
        positions = self.mt5.get_positions()
        if positions and len(positions) >= MAX_SIMULTANEOUS_TRADES:
            return False, "Max positions reached"
        
        # Check if already has position on this symbol
        if positions:
            for pos in positions:
                if pos.get('symbol', '').upper().startswith(symbol):
                    return False, "Already has position"
        
        return True, "OK"
    
    def _get_symbol_data(self, symbol: str) -> Tuple[Optional[pd.DataFrame], Optional[pd.DataFrame], Optional[pd.DataFrame]]:
        """Récupère les données H4, M15 et M5 pour un symbole"""
        try:
            df_h4 = self.mt5.get_rates(symbol, 'H4', 100)
            df_m15 = self.mt5.get_rates(symbol, 'M15', 200)
            df_m5 = self.mt5.get_rates(symbol, 'M5', 100)
            
            if df_h4 is not None and len(df_h4) >= 50:
                df_h4 = calculate_indicators(df_h4)
            else:
                df_h4 = None
            
            if df_m15 is not None and len(df_m15) >= 50:
                df_m15 = calculate_indicators(df_m15)
            else:
                df_m15 = None
            
            if df_m5 is not None and len(df_m5) >= 20:
                df_m5 = calculate_indicators(df_m5)
            else:
                df_m5 = None
            
            return df_h4, df_m15, df_m5
        except Exception as e:
            logger.error(f"[{symbol}] Data error: {e}")
            return None, None, None
    
    def _calculate_lot_size(self, symbol: str, entry: float, sl: float) -> float:
        config = SYMBOL_CONFIGS.get(symbol, {})
        pip_size = config.get('pip_size', 0.0001)
        pip_value = config.get('pip_value', 10.0)
        
        # Base sur capital initial (pas de compound pour FTMO)
        max_loss = self.initial_capital * (MAX_DD_PER_TRADE / 100)  # $50
        
        sl_pips = abs(entry - sl) / pip_size
        if sl_pips == 0:
            return 0.01
        
        loss_per_lot = sl_pips * pip_value
        if loss_per_lot == 0:
            return 0.01
        
        lot_size = max_loss / loss_per_lot
        lot_size = max(0.01, min(lot_size, 0.10))
        return round(lot_size, 2)
    
    def _process_symbol(self, symbol: str):
        """Analyse et trade un symbole"""
        can_trade, reason = self._can_open_trade(symbol)
        if not can_trade:
            logger.debug(f"[{symbol}] Skip: {reason}")
            return
        
        # Récupérer les données
        df_h4, df_m15, df_m5 = self._get_symbol_data(symbol)
        if df_h4 is None or df_m15 is None:
            logger.warning(f"[{symbol}] Not enough data")
            return
        
        # Analyser le signal
        idx_m15 = len(df_m15) - 1
        result = analyze_signal(df_h4, df_m15, df_m5, idx_m15, symbol)
        signal = result.get('signal', 'HOLD')
        
        if signal not in ['BUY', 'SELL']:
            return
        
        # Vérifier configuration BUY/SELL
        config = SYMBOL_CONFIGS[symbol]
        if signal == 'BUY' and not config['buy'].get('enabled', False):
            return
        if signal == 'SELL' and not config['sell'].get('enabled', False):
            return
        
        # Prix actuel
        tick = self.mt5.get_tick(symbol)
        if not tick:
            return
        
        current_price = (tick.get('bid', 0) + tick.get('ask', 0)) / 2
        if current_price == 0:
            return
        
        # Calculer SL/TP avec LIQUIDITY
        sl, tp = calculate_sl_tp(signal, current_price, df_m15, idx_m15, symbol)
        
        # Calculer lot size
        lot_size = self._calculate_lot_size(symbol, current_price, sl)
        
        # Calculer prix LIMIT pour pullback entry
        entry_type = config.get('entry_type', 'MARKET')
        atr = df_m15.iloc[idx_m15].get('atr', current_price * 0.005)
        
        if entry_type == 'LIMIT_PULLBACK':
            if signal == 'BUY':
                limit_price = current_price - atr * 0.2
            else:
                limit_price = current_price + atr * 0.2
            
            # Placer ordre LIMIT
            comment = f"SMC_{signal}_LIQ"
            result = self.mt5.place_limit_order(
                symbol=symbol,
                order_type=signal,
                price=limit_price,
                lot_size=lot_size,
                sl=sl,
                tp=tp,
                comment=comment,
                expiration_minutes=60
            )
            
            if result and result.get('success'):
                self.symbol_cooldown[symbol] = datetime.now() + timedelta(minutes=COOLDOWN_MINUTES)
                
                rr = abs(tp - limit_price) / abs(limit_price - sl) if abs(limit_price - sl) > 0 else 0
                
                logger.info(f"[LIMIT] {symbol} {signal} @ {limit_price:.5f}")
                logger.info(f"        SL: {sl:.5f} | TP: {tp:.5f} | RR: {rr:.1f}")
                logger.info(f"        Lot: {lot_size} | Score: {result.get('score_bullish', 0)}/{result.get('score_bearish', 0)}")
                
                self.trades_log.append({
                    'time': datetime.now().isoformat(),
                    'symbol': symbol,
                    'type': signal,
                    'entry_type': 'LIMIT',
                    'price': limit_price,
                    'lot_size': lot_size,
                    'sl': sl,
                    'tp': tp,
                    'rr': rr
                })
            else:
                logger.error(f"[{symbol}] Limit order failed")
        else:
            # Ordre MARKET
            comment = f"SMC_{signal}_LIQ"
            result = self.mt5.place_order(
                symbol=symbol,
                order_type=signal,
                lot_size=lot_size,
                sl=sl,
                tp=tp,
                comment=comment
            )
            
            if result and result.get('success'):
                self.symbol_cooldown[symbol] = datetime.now() + timedelta(minutes=COOLDOWN_MINUTES)
                
                rr = abs(tp - current_price) / abs(current_price - sl) if abs(current_price - sl) > 0 else 0
                
                logger.info(f"[TRADE] {symbol} {signal} @ {current_price:.5f}")
                logger.info(f"        SL: {sl:.5f} | TP: {tp:.5f} | RR: {rr:.1f}")
                logger.info(f"        Lot: {lot_size}")
                
                self.trades_log.append({
                    'time': datetime.now().isoformat(),
                    'symbol': symbol,
                    'type': signal,
                    'entry_type': 'MARKET',
                    'price': current_price,
                    'lot_size': lot_size,
                    'sl': sl,
                    'tp': tp,
                    'rr': rr
                })
            else:
                logger.error(f"[{symbol}] Market order failed")
    
    def _save_trades_log(self):
        """Sauvegarde le log des trades"""
        try:
            with open('trades_log_smc_ict.json', 'w') as f:
                json.dump(self.trades_log, f, indent=2)
        except Exception as e:
            logger.error(f"Failed to save trades log: {e}")
    
    def run(self):
        """Main trading loop"""
        logger.info("="*60)
        logger.info("  FTMO LIVE TRADING - SMC/ICT Strategy")
        logger.info("  SL: LIQUIDITY | Entry: LIMIT_PULLBACK")
        logger.info("="*60)
        logger.info(f"  Capital: ${INITIAL_CAPITAL:,}")
        logger.info(f"  Risk: {RISK_PERCENT}% | Max DD/trade: {MAX_DD_PER_TRADE}%")
        logger.info(f"  Max trades: {MAX_SIMULTANEOUS_TRADES}")
        logger.info(f"  Daily limit: {DAILY_LOSS_LIMIT}% | Total limit: {TOTAL_LOSS_LIMIT}%")
        logger.info(f"  Symbols: {', '.join(ACTIVE_SYMBOLS)}")
        logger.info("="*60)
        
        # Display symbol configs
        for sym in ACTIVE_SYMBOLS:
            cfg = SYMBOL_CONFIGS.get(sym, {})
            sl_type = cfg.get('sl_type', 'ATR')
            rr = cfg.get('rr_ratio', 2.5)
            buy = "BUY" if cfg.get('buy', {}).get('enabled') else ""
            sell = "SELL" if cfg.get('sell', {}).get('enabled') else ""
            logger.info(f"  {sym}: SL={sl_type} RR={rr} {buy} {sell}")
        logger.info("="*60)
        
        # Connect to MT5
        if not self.mt5.connect():
            logger.error("Failed to connect to MT5 Bridge")
            logger.info("Make sure mt5_bridge_service.py is running!")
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
                    
                    logger.info(f"[SCAN] {now.strftime('%H:%M')} - Analyzing {len(ACTIVE_SYMBOLS)} symbols...")
                    
                    for symbol in ACTIVE_SYMBOLS:
                        self._process_symbol(symbol)
                    
                    # Save trades log
                    self._save_trades_log()
                
                # Wait
                time.sleep(CHECK_INTERVAL)
                
            except KeyboardInterrupt:
                logger.info("Keyboard interrupt - stopping...")
                break
            except Exception as e:
                logger.error(f"Error in main loop: {e}")
                time.sleep(10)
        
        logger.info("Trader stopped")
        self._save_trades_log()
    
    def stop(self):
        self.stop_event.set()


def signal_handler(signum, frame):
    logger.info("Signal received, stopping...")
    if trader:
        trader.stop()

trader = None

if __name__ == '__main__':
    trader = SMCICTLiveTrader()
    sig.signal(sig.SIGINT, signal_handler)
    sig.signal(sig.SIGTERM, signal_handler)
    trader.run()

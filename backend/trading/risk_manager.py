"""
Risk management and portfolio correlation checks.
Adaptive money management: 1% risk normal, 0.5% risk in drawdown.

Uses REAL MT5 symbol specs (tick_value, tick_size) for accurate lot sizing.
Falls back to hardcoded values only when MT5 is unavailable.

FIX 3: Volatility Regime Filter applied to ALL strategies:
  - HIGH_VOL (ATR > 1.5x mean): reduce size by 50%
  - LOW_VOL  (ATR < 0.7x mean): increase size by 25%
  - NORMAL: no adjustment

FTMO 10K SAFETY:
  - Max 1% risk per trade (never exceed)
  - Min SL distance enforced per symbol
  - Lots capped by MT5 volume_max + safety cap
  - Max 3 trades per hour, 8 per day
  - Max 2 simultaneous positions
"""
import json
import math
from pathlib import Path
from typing import Dict, Any, List, Optional
from datetime import datetime, timezone, timedelta

import pandas as pd

from config.logging_config import get_logger
from config.settings import get_settings
from config.risk_config import (
    M15_RISK_NORMAL_PCT,
    M15_RISK_DRAWDOWN_PCT,
    M15_MAX_RISK_PCT,
    FTMO_MAX_DAILY_DD_PCT,
    FTMO_MAX_TOTAL_DD_PCT,
)
from mt5.connection_manager import MT5ConnectionManager
from mt5.position_manager import PositionManager, PositionsUnavailableError

# Import volatility regime filter
try:
    from strategies.implementations.volatility_regime_filter import (
        get_regime_multiplier,
        get_regime_label,
    )
except ImportError:
    def get_regime_multiplier(df): return 1.0
    def get_regime_label(df): return "NORMAL_VOL"

logger = get_logger("risk_manager")

# Kill-switch references must outlive a restart: otherwise each restart resets drawdown to 0.
RISK_STATE_PATH = Path(__file__).resolve().parent.parent / "logs" / "risk_state.json"

# ── Adaptive risk constants (B11: centralized in config/risk_config.py) ──
RISK_NORMAL_PCT   = M15_RISK_NORMAL_PCT      # 1 % of balance when account is in profit
RISK_DRAWDOWN_PCT = M15_RISK_DRAWDOWN_PCT    # 0.5 % of balance when account is in drawdown
MAX_RISK_PCT      = M15_MAX_RISK_PCT         # hard cap: NEVER risk more than 1 %

# ── Safety lot caps (absolute max to prevent catastrophic errors) ────
# These are last-resort caps, NOT the primary limiter.
# Primary limiter = risk formula + MT5 volume_max.
SAFETY_LOT_CAP = {
    "FOREX": 2.0,     # Max 2.0 lots for forex (=$20/pip, $300 risk at 15pip SL)
    "GOLD":  0.50,    # Max 0.50 lots for XAUUSD
    "SILVER": 0.20,   # Max 0.20 lots for XAGUSD
    "OIL":   0.20,    # Max 0.20 lots for USOIL.cash / UKOIL.cash
    "INDEX": 10.0,    # Max 10.0 lots for US30 ($1/point/lot → 10=$10/point)
    "CRYPTO": 0.10,   # Max 0.10 lots for BTC (small position for crypto)
    "GLOBAL": 10.0,   # Absolute global cap
}

# ── Minimum SL distance in pips (prevent micro-SL → huge lots) ──────
MIN_SL_PIPS = {
    "EURUSD": 15, "GBPUSD": 15, "USDJPY": 15, "EURJPY": 20,
    "GBPJPY": 25, "AUDUSD": 15, "NZDUSD": 15,
    "USDCAD": 15, "USDCHF": 15, "AUDJPY": 20,
    "XAUUSD": 50, "XAGUSD": 30,
    "USOIL": 60, "UKOIL": 60,  # looked up without the .cash suffix
    "US30.cash": 50, "US30": 50, "US100.cash": 50, "US100": 50,
    "BTCUSD": 200,
}
DEFAULT_MIN_SL_PIPS = 15

# ── Fallback values when MT5 symbol_info is unavailable ──────────────
# Format: {symbol_pattern: (tick_value, tick_size, pip_size)}
FALLBACK_SYMBOL_SPECS = {
    "EURUSD":     (1.0,    0.00001, 0.0001),
    "GBPUSD":     (1.0,    0.00001, 0.0001),
    "AUDUSD":     (1.0,    0.00001, 0.0001),
    "NZDUSD":     (1.0,    0.00001, 0.0001),
    "USDCAD":     (1.0,    0.00001, 0.0001),
    "USDCHF":     (1.218,  0.00001, 0.0001),  # measured on the account, 1.0 oversized lots by 22 %
    "USDJPY":     (0.655,  0.001,   0.01),
    "GBPJPY":     (0.655,  0.001,   0.01),
    "EURJPY":     (0.655,  0.001,   0.01),
    "AUDJPY":     (0.655,  0.001,   0.01),
    "XAUUSD":     (1.0,    0.01,    0.10),
    "XAGUSD":     (5.0,    0.001,   0.01),
    "USOIL.cash": (1.0,    0.01,    0.10),   # 1000 bbl × $0.01 = $10/pip/lot
    "UKOIL.cash": (1.0,    0.01,    0.10),   # 1000 bbl × $0.01 = $10/pip/lot
    "US30":       (0.01,   0.01,    1.0),
    "US30.cash":  (0.01,   0.01,    1.0),
    "US100":      (0.01,   0.01,    1.0),
    "US100.cash": (0.01,   0.01,    1.0),
    "BTCUSD":     (1.0,    0.01,    1.0),
}

# ── Anti-spam: trade frequency limits ────────────────────────────────
MAX_TRADES_PER_HOUR = 3
MAX_TRADES_PER_DAY  = 8
MAX_SIMULTANEOUS    = 2   # Max open positions at once


class RiskManager:
    """
    Manages risk and correlation checks for new positions.
    Implements adaptive money management for FTMO:
      • Normal (balance >= initial): risk = 1.0 % per trade
      • Drawdown (balance < initial): risk = 0.5 % per trade
      • Uses MT5 tick_value/tick_size for ACCURATE lot calculation
      • Min SL distance enforcement
      • Trade frequency limits (anti-spam)
    """
    
    def __init__(self, mt5_connection: MT5ConnectionManager):
        """
        Initialize risk manager.
        
        Args:
            mt5_connection: MT5 connection manager
        """
        self.mt5_conn = mt5_connection
        self.position_manager = PositionManager(mt5_connection)
        self.settings = get_settings()
        
        # Risk parameters
        self.risk_per_trade = min(self.settings.default_risk_per_trade, MAX_RISK_PCT)
        self.max_positions = min(self.settings.max_positions, MAX_SIMULTANEOUS)
        self.max_correlation = self.settings.max_correlation

        # Adaptive risk: initial balance is captured on first trade
        self._initial_balance: Optional[float] = None

        # B9: FTMO drawdown kill-switch state (day-start reference balance)
        self._day_start_balance: Optional[float] = None
        self._day_start_date: Optional[str] = None  # UTC date string YYYY-MM-DD
        
        # Cache for MT5 symbol info (refreshed every 5 minutes)
        self._symbol_info_cache: Dict[str, dict] = {}
        self._symbol_info_cache_time: Dict[str, datetime] = {}
        
        # Anti-spam: trade timestamp history
        self._trade_timestamps: List[datetime] = []
        self._state_login: Optional[Any] = None
        self._load_risk_state()

    # ── Persistence of the kill-switch references ─────────────────────
    def _load_risk_state(self) -> None:
        try:
            state = json.loads(RISK_STATE_PATH.read_text(encoding="utf-8"))
            self._state_login = state.get("login")
            self._initial_balance = state.get("initial_balance")
            self._day_start_balance = state.get("day_start_balance")
            self._day_start_date = state.get("day_start_date")
            self._trade_timestamps = [datetime.fromisoformat(t) for t in state.get("trades", [])]
        except FileNotFoundError:
            pass
        except Exception as e:
            logger.error(f"Risk state unreadable ({RISK_STATE_PATH}): {e}")

    def _save_risk_state(self) -> None:
        try:
            RISK_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
            tmp = RISK_STATE_PATH.with_suffix(".tmp")
            tmp.write_text(json.dumps({
                "login": self._state_login,
                "initial_balance": self._initial_balance,
                "day_start_balance": self._day_start_balance,
                "day_start_date": self._day_start_date,
                "trades": [t.isoformat() for t in self._trade_timestamps],
            }), encoding="utf-8")
            tmp.replace(RISK_STATE_PATH)
        except Exception as e:
            logger.error(f"Risk state not saved: {e}")

    def _sync_account(self, account_info: Any) -> None:
        """References belong to one account: a different login starts from a clean slate."""
        login = getattr(account_info, "login", None)
        if login is not None and login != self._state_login:
            if self._state_login is not None:
                logger.warning(f"Account changed ({self._state_login} → {login}): risk references reset")
            self._state_login = login
            self._initial_balance = None
            self._day_start_balance = None
            self._day_start_date = None
            self._trade_timestamps = []
    
    def set_risk_per_trade(self, risk_percentage: float) -> None:
        """Set base risk per trade percentage (will be overridden by adaptive logic)."""
        self.risk_per_trade = risk_percentage
        logger.info(f"Base risk per trade set to {risk_percentage}%")

    # ── Adaptive risk logic ───────────────────────────────────────────
    async def _get_adaptive_risk(self) -> tuple:
        """
        Determine risk% based on current account state.
        Returns (risk_pct, mode_label, balance).
        """
        try:
            if self.mt5_conn.is_bridge_mode:
                account_info = await self.mt5_conn.mt5.account_info()
            else:
                account_info = self.mt5_conn.mt5.account_info()

            if account_info is None:
                return self.risk_per_trade, "default", 0.0  # no balance = no size

            self._sync_account(account_info)
            balance = float(getattr(account_info, "balance", 0.0))

            # Capture initial balance on first call
            if self._initial_balance is None:
                self._initial_balance = balance
                self._save_risk_state()
                logger.info(f"💰 Initial balance captured: {balance:.2f}")

            # Decide risk mode
            if balance < self._initial_balance:
                risk_pct = RISK_DRAWDOWN_PCT        # 0.5 %
                mode = "drawdown"
            else:
                risk_pct = RISK_NORMAL_PCT           # 1.0 %
                mode = "normal"

            # Hard cap
            risk_pct = min(risk_pct, MAX_RISK_PCT)

            logger.info(
                f"📊 Adaptive risk: {risk_pct}% ({mode}) "
                f"| balance={balance:.2f} initial={self._initial_balance:.2f}"
            )
            return risk_pct, mode, balance

        except Exception as e:
            logger.warning(f"Adaptive risk error: {e}: no balance, no size")
            return self.risk_per_trade, "default", 0.0

    # ── B9: FTMO drawdown kill-switch ─────────────────────────────────
    async def check_drawdown_limits(self) -> Dict[str, Any]:
        """
        Prop-firm drawdown guard (FTMO rules).

        Blocks new entries when:
          • Daily DD  = (day_start_balance − equity) / day_start_balance
                        >= FTMO_MAX_DAILY_DD_PCT (5 %)
          • Total DD  = (initial_balance − equity) / initial_balance
                        >= FTMO_MAX_TOTAL_DD_PCT (10 %)

        Equity (not balance) is used so floating losses count, like FTMO.
        Day-start reference = first balance seen each UTC day (approximation
        of the FTMO server-midnight reset — documented).

        Fail-closed: if account state cannot be fetched, new trades are
        blocked by precaution (same policy as the D1 engine).
        """
        try:
            if self.mt5_conn.is_bridge_mode:
                account_info = await self.mt5_conn.mt5.account_info()
            else:
                account_info = self.mt5_conn.mt5.account_info()

            if account_info is None:
                return {
                    "allowed": False,
                    "reason": "DD check: account info unavailable — blocked by precaution",
                }

            balance = float(getattr(account_info, "balance", 0.0))
            equity = float(getattr(account_info, "equity", balance))

            if balance <= 0:
                return {
                    "allowed": False,
                    "reason": f"DD check: invalid balance ({balance}) — blocked by precaution",
                }

            # Capture initial balance (shared with adaptive risk)
            self._sync_account(account_info)
            if self._initial_balance is None:
                self._initial_balance = balance
                self._save_risk_state()
                logger.info(f"💰 Initial balance captured: {balance:.2f}")

            # Capture day-start reference on first check of each UTC day
            today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            if self._day_start_date != today:
                self._day_start_date = today
                self._day_start_balance = balance
                self._save_risk_state()
                logger.info(f"📅 Day-start balance captured: {balance:.2f} ({today} UTC)")

            # ── Daily drawdown (equity-based, FTMO-style) ──
            daily_dd_pct = 0.0
            if self._day_start_balance and self._day_start_balance > 0:
                daily_dd_pct = max(
                    0.0,
                    (self._day_start_balance - equity) / self._day_start_balance * 100.0,
                )
            if daily_dd_pct >= FTMO_MAX_DAILY_DD_PCT:
                reason = (
                    f"Daily DD limit hit: {daily_dd_pct:.2f}% >= {FTMO_MAX_DAILY_DD_PCT:.0f}% "
                    f"(day_start={self._day_start_balance:.2f} equity={equity:.2f}) — "
                    f"new trades halted today"
                )
                logger.warning(f"🛑 {reason}")
                return {"allowed": False, "reason": reason}

            # ── Total drawdown vs initial balance ──
            total_dd_pct = 0.0
            if self._initial_balance and self._initial_balance > 0:
                total_dd_pct = max(
                    0.0,
                    (self._initial_balance - equity) / self._initial_balance * 100.0,
                )
            if total_dd_pct >= FTMO_MAX_TOTAL_DD_PCT:
                reason = (
                    f"Total DD limit hit: {total_dd_pct:.2f}% >= {FTMO_MAX_TOTAL_DD_PCT:.0f}% "
                    f"(initial={self._initial_balance:.2f} equity={equity:.2f}) — "
                    f"new trades halted"
                )
                logger.warning(f"🛑 {reason}")
                return {"allowed": False, "reason": reason}

            logger.debug(
                f"DD check OK: daily={daily_dd_pct:.2f}% total={total_dd_pct:.2f}% "
                f"(equity={equity:.2f})"
            )
            return {"allowed": True, "reason": "DD limits OK"}

        except Exception as e:
            logger.warning(f"DD check error: {e} — blocked by precaution")
            return {
                "allowed": False,
                "reason": f"DD check failed ({e}) — blocked by precaution",
            }

    async def check_new_position(
        self,
        symbol: str,
        direction: str
    ) -> Dict[str, Any]:
        """
        Check if a new position can be opened based on risk rules.
        
        Checks:
          0. FTMO drawdown kill-switch (B9: daily 5 % / total 10 %, equity-based)
          1. Trade frequency limits (anti-spam)
          2. Max simultaneous positions
          3. No duplicate position on same symbol
          4. Correlation constraints

        Args:
            symbol: Trading symbol
            direction: Trade direction (BUY/SELL)

        Returns:
            Dictionary with 'allowed' bool and 'reason' string
        """
        # ── B9: FTMO drawdown kill-switch (daily / total) ──
        dd_check = await self.check_drawdown_limits()
        if not dd_check["allowed"]:
            logger.warning(f"🚫 Trade blocked for {symbol}: {dd_check['reason']}")
            return dd_check

        # ── Check trade frequency limits ──
        freq_ok, freq_reason = self._check_trade_frequency()
        if not freq_ok:
            logger.warning(f"🚫 Trade blocked for {symbol}: {freq_reason}")
            return {
                'allowed': False,
                'reason': freq_reason
            }
        
        # Get current positions (unknown exposure must block, not read as zero)
        try:
            positions = await self.position_manager.get_open_positions(strict=True)
        except PositionsUnavailableError as e:
            return {'allowed': False, 'reason': f"Open positions unavailable ({e}): blocked by precaution"}

        # ── Check max positions limit ──
        if len(positions) >= self.max_positions:
            return {
                'allowed': False,
                'reason': f"Maximum positions reached ({len(positions)}/{self.max_positions})"
            }
        
        # ── Check no duplicate position on same symbol ──
        for pos in positions:
            if pos.get('symbol', '').upper() == symbol.upper():
                return {
                    'allowed': False,
                    'reason': f"Already have position on {symbol}"
                }
        
        # Check correlation
        correlation_result = self._check_correlation(
            new_symbol=symbol,
            new_direction=direction,
            open_positions=positions
        )
        
        if not correlation_result['allowed']:
            return correlation_result
        
        # All checks passed
        return {
            'allowed': True,
            'reason': '',
            'risk_level': correlation_result.get('risk_level', 'LOW')
        }
    
    def _check_correlation(
        self,
        new_symbol: str,
        new_direction: str,
        open_positions: List[Dict[str, Any]]
    ) -> Dict[str, Any]:
        """
        Check correlation constraints.
        
        Uses external correlation_manager module.
        """
        try:
            from correlation_manager import correlation_manager
            
            # Convert positions to expected format
            formatted_positions = [
                {
                    'symbol': pos['symbol'],
                    'direction': 'BUY' if pos['type'] == 0 else 'SELL',
                    'ticket': pos['ticket'],
                    'profit': pos['profit'],
                    'lot_size': pos['volume']
                }
                for pos in open_positions
            ]
            
            # Check if position allowed
            result = correlation_manager.can_open_position_advanced(
                new_symbol=new_symbol,
                new_direction=new_direction,
                open_positions=formatted_positions,
                max_total=self.max_positions,
                max_jpy=2,  # Max 2 JPY pairs
                max_gbp=1   # Max 1 GBP pair
            )
            
            if not result['allowed']:
                logger.warning(f"Correlation check failed for {new_symbol} {new_direction}: {result['reason']}")
            
            return result
            
        except Exception as e:
            logger.error(f"Error checking correlation: {e}")
            return {
                'allowed': False,
                'reason': f"Correlation check failed ({e}): blocked by precaution",
                'risk_level': 'UNKNOWN'
            }
    
    def _get_safety_lot_cap(self, symbol: str) -> float:
        """Get last-resort safety lot cap for a given symbol."""
        sym = symbol.upper()
        if "XAU" in sym:
            return SAFETY_LOT_CAP["GOLD"]
        elif "XAG" in sym:
            return SAFETY_LOT_CAP["SILVER"]
        elif "USOIL" in sym or "UKOIL" in sym or "OIL" in sym:
            return SAFETY_LOT_CAP["OIL"]
        elif "US30" in sym or "US100" in sym or "US500" in sym:
            return SAFETY_LOT_CAP["INDEX"]
        elif "BTC" in sym or "ETH" in sym or "LTC" in sym:
            return SAFETY_LOT_CAP["CRYPTO"]
        else:
            return SAFETY_LOT_CAP["FOREX"]

    @staticmethod
    def _get_min_sl_pips(symbol: str) -> float:
        """Get minimum SL distance in pips for a given symbol."""
        sym = symbol.upper().replace(".CASH", "").replace(".SPOT", "")
        return MIN_SL_PIPS.get(sym, DEFAULT_MIN_SL_PIPS)

    @staticmethod
    def _get_fallback_specs(symbol: str) -> tuple:
        """Get fallback (tick_value, tick_size, pip_size) when MT5 is unavailable."""
        sym = symbol.upper().replace(".CASH", "").replace(".SPOT", "")
        if sym in FALLBACK_SYMBOL_SPECS:
            return FALLBACK_SYMBOL_SPECS[sym]
        # Generic fallback based on type
        if "JPY" in sym:
            return (0.655, 0.001, 0.01)
        elif "OIL" in sym or "USOIL" in sym or "UKOIL" in sym:
            return (1.0, 0.01, 0.10)
        elif "XAU" in sym:
            return (1.0, 0.01, 0.10)
        elif "XAG" in sym:
            return (5.0, 0.001, 0.01)
        elif "US30" in sym or "US100" in sym or "US500" in sym:
            return (0.01, 0.01, 1.0)
        else:
            return (1.0, 0.00001, 0.0001)

    async def _get_symbol_info(self, symbol: str) -> Optional[dict]:
        """
        Get symbol info from MT5 with caching (5min TTL).
        Returns dict with: tick_value, tick_size, volume_min, volume_max, volume_step, point
        """
        now = datetime.now(timezone.utc)
        cache_age = (now - self._symbol_info_cache_time.get(symbol, datetime.min.replace(tzinfo=timezone.utc))).total_seconds()
        
        if symbol in self._symbol_info_cache and cache_age < 300:
            return self._symbol_info_cache[symbol]
        
        try:
            if self.mt5_conn.is_bridge_mode:
                info = await self.mt5_conn.mt5.symbol_info(symbol)
            else:
                info = self.mt5_conn.mt5.symbol_info(symbol)
            
            if info is not None:
                result = {
                    "tick_value": float(getattr(info, "trade_tick_value", 0)),
                    "tick_size": float(getattr(info, "trade_tick_size", 0)),
                    "contract_size": float(getattr(info, "trade_contract_size", 0)),
                    "volume_min": float(getattr(info, "volume_min", 0.01)),
                    "volume_max": float(getattr(info, "volume_max", 100)),
                    "volume_step": float(getattr(info, "volume_step", 0.01)),
                    "point": float(getattr(info, "point", 0)),
                    "digits": int(getattr(info, "digits", 5)),
                }
                # Validate - tick_value must be > 0
                if result["tick_value"] > 0 and result["tick_size"] > 0:
                    self._symbol_info_cache[symbol] = result
                    self._symbol_info_cache_time[symbol] = now
                    return result
                else:
                    logger.warning(f"MT5 symbol_info for {symbol} has invalid tick_value={result['tick_value']} tick_size={result['tick_size']}")
        except Exception as e:
            logger.warning(f"Failed to get MT5 symbol_info for {symbol}: {e}")
        
        return None

    def _check_trade_frequency(self) -> tuple:
        """
        Check if trade frequency limits allow a new trade.
        Returns (allowed, reason).
        """
        now = datetime.now(timezone.utc)
        
        # Clean old timestamps (keep last 24h)
        self._trade_timestamps = [
            ts for ts in self._trade_timestamps
            if (now - ts).total_seconds() < 86400
        ]
        
        # Check hourly limit
        one_hour_ago = now - timedelta(hours=1)
        recent_hour = sum(1 for ts in self._trade_timestamps if ts > one_hour_ago)
        if recent_hour >= MAX_TRADES_PER_HOUR:
            return False, f"Hourly limit reached ({recent_hour}/{MAX_TRADES_PER_HOUR})"
        
        # Check daily limit
        today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        recent_day = sum(1 for ts in self._trade_timestamps if ts > today_start)
        if recent_day >= MAX_TRADES_PER_DAY:
            return False, f"Daily limit reached ({recent_day}/{MAX_TRADES_PER_DAY})"
        
        return True, ""

    def record_trade(self):
        """Record a trade timestamp for frequency limiting."""
        self._trade_timestamps.append(datetime.now(timezone.utc))
        self._save_risk_state()

    async def calculate_position_size(
        self,
        symbol: str,
        stop_loss_distance: float,
        df_h4: Optional[pd.DataFrame] = None,
    ) -> float:
        """
        Calculate position size using REAL MT5 tick_value/tick_size.
        
        Formula (MT5-accurate):
            sl_ticks = stop_loss_distance / tick_size
            risk_per_lot = sl_ticks * tick_value
            lot_size = risk_amount / risk_per_lot
        
        Falls back to hardcoded specs if MT5 is unavailable.
        
        Risk rules:
        • Normal (balance >= initial): risk = 1.0 % per trade
        • Drawdown (balance < initial): risk = 0.5 % per trade
        • Min SL distance enforced per symbol
        • Lots clamped to [volume_min, min(volume_max, safety_cap)]
        • Final verification: actual risk MUST be <= MAX_RISK_PCT
        
        FIX 3 — Volatility Regime Filter:
        • HIGH_VOL (ATR > 1.5x mean): multiply by 0.50 (reduce 50%)
        • LOW_VOL  (ATR < 0.7x mean): multiply by 1.25 (increase 25%)
        • NORMAL: multiply by 1.0

        Args:
            symbol: Trading symbol
            stop_loss_distance: Distance to stop loss in PRICE UNITS
            df_h4: Optional H4 DataFrame for volatility regime calculation
            
        Returns:
            Lot size (FTMO-safe, accurately calculated)
        """
        # ── Get adaptive risk % and current balance ──
        risk_pct, mode, balance = await self._get_adaptive_risk()
        
        if balance <= 0:
            logger.error(f"🚫 No account balance for {symbol}: size refused")
            return 0.0

        # ── Validate SL distance ──
        if not math.isfinite(stop_loss_distance) or stop_loss_distance <= 0:
            logger.error(f"🚫 Invalid SL distance {stop_loss_distance} for {symbol}: size refused")
            return 0.0
        
        # ── Get tick_value and tick_size from MT5 (or fallback) ──
        sym_info = await self._get_symbol_info(symbol)
        
        if sym_info and sym_info["tick_value"] > 0 and sym_info["tick_size"] > 0:
            tick_value = sym_info["tick_value"]
            tick_size = sym_info["tick_size"]
            vol_min = sym_info["volume_min"]
            vol_max = sym_info["volume_max"]
            vol_step = sym_info["volume_step"]
            source = "MT5"
        else:
            # Fallback to hardcoded values
            fb_tick_val, fb_tick_size, fb_pip_size = self._get_fallback_specs(symbol)
            tick_value = fb_tick_val
            tick_size = fb_tick_size
            vol_min = 0.01
            vol_max = 50.0
            vol_step = 0.01
            source = "FALLBACK"
            logger.warning(f"⚠️ Using FALLBACK specs for {symbol}: tick_val={tick_value}, tick_size={tick_size}")
        
        # ── Calculate SL in ticks ──
        sl_ticks = stop_loss_distance / tick_size
        
        # ── ENFORCE minimum SL distance ──
        # Convert min_sl_pips to ticks
        fb_specs = self._get_fallback_specs(symbol)
        pip_size = fb_specs[2]  # e.g. 0.0001 for EURUSD, 1.0 for US30
        min_sl_pips = self._get_min_sl_pips(symbol)
        min_sl_ticks = (min_sl_pips * pip_size) / tick_size
        
        if sl_ticks < min_sl_ticks:
            logger.warning(
                f"⚠️ SL too tight for {symbol}: {sl_ticks:.0f} ticks < min {min_sl_ticks:.0f} ticks "
                f"({min_sl_pips} pips). Adjusting to minimum."
            )
            sl_ticks = min_sl_ticks
        
        # ── Calculate risk amount ──
        risk_amount = balance * (risk_pct / 100.0)
        
        # ── Calculate lot size: lots = risk$ / (sl_ticks × tick_value) ──
        risk_per_lot = sl_ticks * tick_value
        
        if risk_per_lot <= 0:
            logger.error(f"🚫 risk_per_lot=0 for {symbol}: size refused")
            return 0.0
        lot_size = risk_amount / risk_per_lot
        
        # ── FIX 3: Apply Volatility Regime Multiplier ──
        # Owner policy caps risk at 1 %: the regime may reduce a trade, never enlarge it.
        regime_mult = min(get_regime_multiplier(df_h4), 1.0)
        regime_label = get_regime_label(df_h4)
        lot_size_pre_regime = lot_size
        lot_size = lot_size * regime_mult
        
        if regime_mult != 1.0:
            logger.info(
                f"📊 Volatility Regime: {regime_label} (mult={regime_mult:.2f}) | "
                f"{symbol}: {lot_size_pre_regime:.2f} → {lot_size:.2f} lots"
            )
        
        # ── Apply limits ──
        # 1. MT5 volume bounds
        lot_size = max(vol_min, lot_size)
        lot_size = min(lot_size, vol_max)
        
        # 2. Safety cap (last resort, per instrument type)
        safety_cap = self._get_safety_lot_cap(symbol)
        lot_size = min(lot_size, safety_cap)
        
        # 3. Global safety cap
        lot_size = min(lot_size, SAFETY_LOT_CAP["GLOBAL"])
        
        # 4. Round to volume_step
        if vol_step > 0:
            # Down, never up: rounding up put the risk above the owner's cap.
            lot_size = math.floor(round(lot_size / vol_step, 8)) * vol_step
        lot_size = round(max(vol_min, lot_size), 2)
        
        # ── FINAL SAFETY: verify actual risk does not exceed MAX_RISK_PCT ──
        actual_risk_usd = sl_ticks * tick_value * lot_size
        actual_risk_pct = (actual_risk_usd / balance) * 100 if balance > 0 else 999
        
        # Reduce lots if risk exceeds cap
        while actual_risk_pct > risk_pct + 1e-6 and lot_size > vol_min:
            lot_size = round(lot_size - vol_step, 2)
            if lot_size < vol_min:
                lot_size = vol_min
                break
            actual_risk_usd = sl_ticks * tick_value * lot_size
            actual_risk_pct = (actual_risk_usd / balance) * 100 if balance > 0 else 999
        
        lot_size = round(max(vol_min, lot_size), 2)
        
        # Recalculate final actual risk for logging
        actual_risk_usd = sl_ticks * tick_value * lot_size
        actual_risk_pct = (actual_risk_usd / balance) * 100 if balance > 0 else 0

        # Minimum lot still above the cap: the broker's minimum must not override the risk limit.
        if actual_risk_pct > risk_pct + 1e-6:
            logger.warning(
                f"🚫 {symbol}: {lot_size:.2f} lots would risk {actual_risk_pct:.2f}% "
                f"(cap {risk_pct}%): trade refused"
            )
            return 0.0
        sl_pips_display = (sl_ticks * tick_size) / pip_size if pip_size > 0 else sl_ticks
        
        logger.info(
            f"💰 [{source}] {symbol} risk={risk_pct}% ({mode}) "
            f"initial_bal=${self._initial_balance or balance:.0f} cur_bal=${balance:.0f} "
            f"SL={sl_pips_display:.1f}pips ({sl_ticks:.0f}ticks) "
            f"tick_val=${tick_value} → {lot_size:.2f} lots "
            f"risk=${actual_risk_usd:.2f} ({actual_risk_pct:.2f}%/{MAX_RISK_PCT}%) "
            f"regime={regime_label} (×{regime_mult:.2f})"
        )
        
        return lot_size

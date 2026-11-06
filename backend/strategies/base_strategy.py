"""
Base strategy class defining the interface for all trading strategies.
"""
from abc import ABC, abstractmethod
from typing import Dict, Any, Optional, Tuple
from dataclasses import dataclass
from datetime import date
from enum import Enum
from functools import wraps
import numpy as np
import pandas as pd
from config.logging_config import get_logger

logger = get_logger("strategy")


class Signal(Enum):
    """Trading signals."""
    BUY = "BUY"
    SELL = "SELL"
    HOLD = "HOLD"


def _plain(value: Any) -> Any:
    """numpy scalars cannot be stored in MongoDB: a paper trade with np.True_ in its metadata never opened."""
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


@dataclass
class StrategySignal:
    """
    Standardized strategy signal output.
    """
    signal: Signal
    confidence: float  # 0-100
    entry_price: Optional[float] = None
    stop_loss: Optional[float] = None
    take_profit: Optional[float] = None
    risk_reward_ratio: float = 2.5
    reasons: list = None
    metadata: Dict[str, Any] = None
    symbol: Optional[str] = None
    
    def __post_init__(self):
        if self.reasons is None:
            self.reasons = []
        self.metadata = _plain(self.metadata) if self.metadata else {}
        if self.entry_price is not None and (pd.isna(self.entry_price) or self.entry_price <= 0):
            raise ValueError(f"StrategySignal: invalid entry_price={self.entry_price}")
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary."""
        return {
            "signal": self.signal.value,
            "confidence": self.confidence,
            "entry_price": self.entry_price,
            "stop_loss": self.stop_loss,
            "take_profit": self.take_profit,
            "risk_reward_ratio": self.risk_reward_ratio,
            "reasons": self.reasons,
            "metadata": self.metadata,
            "symbol": self.symbol,
        }


_daily_signals: Dict[Any, int] = {}  # scoped for simulations by StrategyFactory


def _with_daily_cap(analyze):
    """Applies MAX_SIGNALS_PER_DAY, per strategy and symbol, on the bar's own date."""
    @wraps(analyze)
    def wrapper(self, *args, **kwargs):
        signal = analyze(self, *args, **kwargs)
        cap = self.MAX_SIGNALS_PER_DAY
        if cap is None or signal.signal == Signal.HOLD:
            return signal
        df = kwargs.get("df", args[0] if args else None)
        bar = df.index[-1] if df is not None and len(df) else None
        day = bar.date() if hasattr(bar, "date") else date.today()
        key = (self.get_name(), kwargs.get("symbol") or self.symbol, day)
        if _daily_signals.get(key, 0) >= cap:
            return StrategySignal(signal=Signal.HOLD, confidence=0.0,
                                  reasons=[f"{self.get_name()}: daily cap reached ({cap} signals)"])
        _daily_signals[key] = _daily_signals.get(key, 0) + 1
        return signal
    return wrapper


class BaseStrategy(ABC):
    """
    Abstract base class for all trading strategies.
    
    All strategies must implement:
    - analyze(): Generate trading signal from market data
    - calculate_position_size(): Determine lot size based on risk

    Strategies without a daily cap of their own set MAX_SIGNALS_PER_DAY.
    """

    MAX_SIGNALS_PER_DAY: Optional[int] = None

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        if "analyze" in cls.__dict__:
            cls.analyze = _with_daily_cap(cls.__dict__["analyze"])

    def __init__(self, symbol: str, timeframe: int, parameters: Optional[Dict[str, Any]] = None):
        """
        Initialize strategy.
        
        Args:
            symbol: Trading symbol (e.g., "EURUSD")
            timeframe: MT5 timeframe constant
            parameters: Strategy-specific parameters
        """
        self.symbol = symbol
        self.timeframe = timeframe
        self.parameters = parameters or {}
        self.logger = get_logger(f"strategy.{self.__class__.__name__}")
    
    @abstractmethod
    def analyze(
        self,
        df: pd.DataFrame,
        index: int,
        indicators: Dict[str, Any],
        **kwargs
    ) -> StrategySignal:
        """
        Analyze market data and generate trading signal.
        
        Args:
            df: DataFrame with OHLCV data
            index: Current bar index to analyze
            indicators: Pre-calculated technical indicators
            **kwargs: Additional context (e.g., multi-timeframe data)
            
        Returns:
            StrategySignal with trading decision
        """
        pass
    
    def calculate_position_size(
        self,
        account_balance: float,
        risk_percentage: float,
        stop_loss_distance: float,
        symbol_info: Dict[str, Any]
    ) -> float:
        """
        Calculate position size based on risk management rules.
        
        Args:
            account_balance: Current account balance
            risk_percentage: Risk per trade (e.g., 1.0 for 1%)
            stop_loss_distance: Distance to stop loss in price units
            symbol_info: Symbol specifications (pip_value, pip_value_per_lot, symbol)
            
        Returns:
            Lot size (minimum 0.01)
        """
        try:
            from paper_trading.paper_engine import _pip_size, _pip_value_per_lot as _pvpl
            symbol = symbol_info.get('symbol', self.symbol or '')
            pip_size = _pip_size(symbol) if symbol else symbol_info.get('pip_value', 0.0001)
            pvpl     = _pvpl(symbol) if symbol else symbol_info.get('pip_value_per_lot', 10.0)
        except Exception:
            pip_size = symbol_info.get('pip_value', 0.0001)
            pvpl     = symbol_info.get('pip_value_per_lot', 10.0)

        risk_amount    = account_balance * (risk_percentage / 100.0)
        stop_loss_pips = stop_loss_distance / pip_size if pip_size > 0 else 0
        if stop_loss_pips <= 0 or pvpl <= 0:
            return 0.01

        lot_size = risk_amount / (stop_loss_pips * pvpl)
        lot_size = max(0.01, lot_size)
        lot_size = min(lot_size, account_balance / 1000)

        return round(lot_size, 2)
    
    def calculate_stop_loss_take_profit(
        self,
        entry_price: float,
        signal: Signal,
        atr: float,
        risk_reward_ratio: float = 2.5
    ) -> Tuple[float, float]:
        """
        Calculate stop loss and take profit levels.
        
        Args:
            entry_price: Entry price
            signal: BUY or SELL signal
            atr: Average True Range value
            risk_reward_ratio: Risk:Reward ratio (e.g., 2.5 = 2.5:1)
            
        Returns:
            (stop_loss, take_profit) tuple
        """
        # ATR-based stop loss (1.2x ATR)
        sl_distance = atr * 1.2
        tp_distance = sl_distance * risk_reward_ratio
        
        if signal == Signal.BUY:
            stop_loss = entry_price - sl_distance
            take_profit = entry_price + tp_distance
        elif signal == Signal.SELL:
            stop_loss = entry_price + sl_distance
            take_profit = entry_price - tp_distance
        else:
            stop_loss = entry_price
            take_profit = entry_price
        
        return stop_loss, take_profit
    
    @staticmethod
    def is_geometry_valid(direction: str, entry: float, sl: float, tp: float) -> bool:
        """
        Garde-fou géométrie SL/TP (audit P1) — fail-safe partagé.

        Retourne True uniquement si les niveaux sont du bon côté de l'entrée :
            BUY/LONG  : sl < entry < tp
            SELL/SHORT: tp < entry < sl
        Ne « corrige » jamais silencieusement : l'appelant doit REJETER le
        signal quand le résultat est False. `direction` est insensible à la
        casse et accepte BUY/LONG, SELL/SHORT.
        """
        d = str(direction).strip().upper()
        if d in ("BUY", "LONG"):
            return sl < entry < tp
        if d in ("SELL", "SHORT"):
            return tp < entry < sl
        return False

    def validate_signal(self, signal: StrategySignal) -> bool:
        """
        Validate signal before execution.
        
        Args:
            signal: Strategy signal to validate
            
        Returns:
            True if signal is valid
        """
        # Check confidence threshold
        if signal.confidence < 40:
            self.logger.debug(f"Signal confidence too low: {signal.confidence}%")
            return False
        
        # Check for HOLD signal
        if signal.signal == Signal.HOLD:
            return False
        
        # Check SL/TP are set
        if signal.stop_loss is None or signal.take_profit is None:
            self.logger.warning("Signal missing SL/TP levels")
            return False
        
        # Validate SL/TP logic
        if signal.signal == Signal.BUY:
            if signal.stop_loss >= signal.entry_price:
                self.logger.error("Invalid BUY: SL must be below entry")
                return False
            if signal.take_profit <= signal.entry_price:
                self.logger.error("Invalid BUY: TP must be above entry")
                return False
        elif signal.signal == Signal.SELL:
            if signal.stop_loss <= signal.entry_price:
                self.logger.error("Invalid SELL: SL must be above entry")
                return False
            if signal.take_profit >= signal.entry_price:
                self.logger.error("Invalid SELL: TP must be below entry")
                return False
        
        return True
    
    def get_name(self) -> str:
        """Get strategy name."""
        # Return registered name if available (set by StrategyFactory),
        # otherwise fall back to class name
        return getattr(self, '_registered_name', self.__class__.__name__)
    
    def get_parameters(self) -> Dict[str, Any]:
        """Get strategy parameters."""
        return self.parameters.copy()
    
    def log_signal(self, signal: StrategySignal) -> None:
        """Log signal details."""
        if signal.signal == Signal.HOLD:
            return
        
        self.logger.info(
            f"📊 {self.get_name()} Signal: {signal.signal.value} "
            f"(Confidence: {signal.confidence:.1f}%)"
        )
        
        if signal.entry_price:
            self.logger.info(
                f"   Entry: {signal.entry_price:.5f} | "
                f"SL: {signal.stop_loss:.5f} | "
                f"TP: {signal.take_profit:.5f} | "
                f"RR: {signal.risk_reward_ratio:.1f}"
            )
        
        for reason in signal.reasons[:3]:  # Top 3 reasons
            self.logger.info(f"   ✓ {reason}")

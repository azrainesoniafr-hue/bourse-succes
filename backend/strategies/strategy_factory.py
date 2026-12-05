"""
Factory for creating strategy instances.
"""
from collections.abc import MutableMapping
from contextlib import contextmanager
from datetime import date as _real_date
from functools import wraps
from typing import Dict, Any, Optional, List
import importlib
import pkgutil
import threading

from .base_strategy import BaseStrategy
from config.logging_config import get_logger

logger = get_logger("strategy_factory")


_simulation = threading.local()
_scope_lock = threading.Lock()


class _SimulationScoped(MutableMapping):
    """
    Daily cap counters live in module globals, shared by the whole process. The nightly
    validation runs beside the paper monitor: it wiped the paper caps every simulated day
    and added its own signals to them. A simulated thread now sees a separate dict, and so
    does paper: its signals used up live's caps (live VWAP started at 3/3 on 2026-11-16).
    Each paper account has its own, like a real account: the 18-symbol strategy accounts used up
    the caps of PAPER_BEST_PER_SYMBOL, which missed three trades live took (2026-12-01 to 03).
    """

    def __init__(self, live):
        self._live = live
        self._simulated = {}
        self._paper = {}   # paper account id → that account's counters

    def _current(self):
        if getattr(_simulation, "active", False):
            return self._simulated
        account = getattr(_simulation, "paper", None)
        return self._paper.setdefault(account, {}) if account else self._live

    def __getitem__(self, key):
        return self._current()[key]

    def __setitem__(self, key, value):
        self._current()[key] = value

    def __delitem__(self, key):
        del self._current()[key]

    def __iter__(self):
        return iter(self._current())

    def __len__(self):
        return len(self._current())


class _SimDate(_real_date):
    """`date` as the strategy modules see it. Most key their daily caps on date.today(), the container's UTC day in
    live and paper. A simulation used to clear the caps at server midnight, 2 or 3 h before UTC midnight, so the
    backtest's caps restarted at another hour than live's. In a simulation today() is now the bar's UTC day."""

    @classmethod
    def today(cls):
        day = getattr(_simulation, "today", None)
        if day is not None and getattr(_simulation, "active", False):
            return day
        return _real_date.today()


def set_simulated_today(day: Optional[_real_date]) -> None:
    """The UTC day of the bar being simulated, read by date.today() inside the strategies (this thread only)."""
    _simulation.today = day


def in_simulation(fn):
    """Run fn with daily caps separate from live and paper. The caller's thread must be dedicated to it."""
    @wraps(fn)
    def wrapper(*args, **kwargs):
        StrategyFactory._scope_daily_state()
        previous = getattr(_simulation, "active", False), getattr(_simulation, "today", None)
        _simulation.active = True
        try:
            return fn(*args, **kwargs)
        finally:
            _simulation.active, _simulation.today = previous
    return wrapper


@contextmanager
def paper_caps(account: str = "paper"):
    """Daily caps of this paper account's own for the calls inside. Synchronous calls only: the flag is per
    thread and live runs on the same event loop thread, so an await inside would let live count as paper."""
    StrategyFactory._scope_daily_state()
    previous = getattr(_simulation, "paper", None)
    _simulation.paper = account
    try:
        yield
    finally:
        _simulation.paper = previous


class StrategyFactory:
    """
    Factory for instantiating trading strategies.
    """

    _strategy_registry: Dict[str, type] = {}

    # Aliases: maps the UI/API name → the registered factory name.
    # Needed because the frontend uses standardised names while each
    # strategy registers under its own internal name.
    _ALIASES: Dict[str, str] = {
        # Simple renames
        "RSI_STRATEGY":               "RSI",
        "RSI_MEAN_REVERSION":         "RSI",
        "MOVING_AVERAGE":             "MovingAverage",
        "VOLUME_PROFILE":             "VolumeProfile_FTMO",
        "VOLUME_PROFILE_FTMO":        "VolumeProfile_FTMO",
        "GAMMA_SCALPING":             "BB_SQUEEZE_SCALPING",
        # Longer registered names
        "SILVER_BULLET":              "ICT_SILVER_BULLET",
        "TJR_STRATEGY":               "TJR",
        "ASIAN_RANGE":                "ASIAN_RANGE_BREAKOUT",
        "EMA_PULLBACK":               "EMA_PULLBACK_TREND",
        # D1-edge names used by the frontend UI (suffix _EDGE)
        "EMA_TREND_PULLBACK_EDGE":    "EMA_PULLBACK_TREND",
        "RSI2_MEAN_REVERSION_EDGE":   "TREND_RSI_PULLBACK",
        "BOLLINGER_REVERSION_EDGE":   "SMC_ICT_BEST",   # closest proxy
        "LIQUIDITY_SWEEP":            "LIQUIDITY_SWEEP_REVERSAL",
        "VWAP_REVERSAL":              "VWAP_INSTITUTIONAL_REVERSAL",
        "KILLZONE_OB":                "KILLZONE_ORDER_BLOCK",
        "SMC_ICT_BOOST":              "SMC_ICT_BOOST",   # already matches
        "BB_SQUEEZE":                 "BB_SQUEEZE_SCALPING",
        "STAT_ARB":                   "STATISTICAL_ARBITRAGE",
        "TRIPLE_RSI":                 "TRIPLE_RSI_MEAN_REVERSION",
        # Extra names persisted from old sessions
        "ORB":                        "ORB_LONDON_OPEN",
        "Swing":                      "TRADING_SASHA",
        "MACD":                       "TREND_RSI_PULLBACK",
        "SupportResistance":          "SMC_ICT",
        "PriceAction":                "TRADING_SASHA",
        "SupplyDemand":               "SMC_ICT_LIQUIDITY",
    }

    # Canonical runtime contract used by backtest / validation / live / paper.
    # Timeframes are logical names; each engine maps them to its own loader.
    _RUNTIME_SPECS: Dict[str, Dict[str, Any]] = {
        # ── Standard ─────────────────────────────────────────────────────────
        "RSI": {
            "timeframes": {"df_h4": "H4"},
        },
        "MovingAverage": {
            "timeframes": {"df_h4": "H4"},
        },
        "TREND_RSI_PULLBACK": {
            "timeframes": {"df_h4": "H4"},
        },
        "VolumeProfile_FTMO": {
            "timeframes": {"df_h4": "H4"},
        },
        "ASIAN_RANGE_BREAKOUT": {
            "timeframes": {"df_h4": "H4"},
        },
        "EMA_PULLBACK_TREND": {
            "timeframes": {"df_h4": "H4", "df_m5": "M5"},
        },
        "KILLZONE_ORDER_BLOCK": {
            "timeframes": {"df_h4": "H4", "df_m5": "M5"},
        },
        "ICT_SILVER_BULLET": {
            "timeframes": {"df_h4": "H4", "df_m5": "M5"},
        },
        "ORB_LONDON_OPEN": {
            "timeframes": {"df_h4": "H4", "df_m5": "M5"},
        },
        "LIQUIDITY_SWEEP_REVERSAL": {
            "timeframes": {"df_h4": "H4", "df_m5": "M5"},
        },
        "VWAP_INSTITUTIONAL_REVERSAL": {
            "timeframes": {"df_h4": "H4", "df_m5": "M5"},
        },
        "QNN_REGIME": {
            "timeframes": {"df_h4": "H4", "df_m5": "M5"},
        },
        "ICT_KILLZONE_JUDAS": {
            "timeframes": {"df_h4": "H4", "df_m5": "M5"},
        },
        # ── SMC/ICT family ───────────────────────────────────────────────────
        "SMC_ICT": {
            "timeframes": {"df_h4": "H4", "df_m5": "M5"},
        },
        "SMC_ICT_BOOST": {
            "timeframes": {"df_h4": "H4", "df_m5": "M5"},
        },
        "SMC_ICT_BEST": {
            "timeframes": {"df_h4": "H4", "df_m5": "M5"},
        },
        "SMC_ICT_LIQUIDITY": {
            "timeframes": {"df_h4": "H4", "df_m5": "M5"},
        },
        "TRADING_SASHA": {
            "timeframes": {"df_h4": "H4", "df_m5": "M5"},
        },
        # ── Multi-TF / special ────────────────────────────────────────────────
        "TJR": {
            "timeframes": {"df_h4": "H4", "df_m5": "M5"},
            "smt": {
                "kwarg": "df_smt",
                "timeframe": "H4",
                "pairs": {
                    "EURUSD": "GBPUSD",
                    "GBPUSD": "EURUSD",
                    "USDJPY": "GBPJPY",
                    "GBPJPY": "USDJPY",
                    "XAUUSD": "XAGUSD",
                    "XAGUSD": "XAUUSD",
                },
            },
        },
        "TRIPLE_RSI_MEAN_REVERSION": {
            "timeframes": {"df_d1": "D1", "df_h4": "H4"},
        },
        "TREND_BREAKOUT_D1": {
            "timeframes": {"df_d1": "D1"},
        },
        "ICHIMOKU_XAU_H1": {
            "timeframes": {"df_h1": "H1"},
        },
        "CHOON_SCALP": {
            "timeframes": {"df_h1": "H1", "df_m5": "M5", "df_h4": "H4"},
        },
        "MACRO_NEWS_SNIPER": {
            # H4: its fallback when H1 is short. Undeclared, live and paper never fetched it.
            "timeframes": {"df_h1": "H1", "df_m5": "M5", "df_h4": "H4"},
            "requires_news_events": True,
        },
        "STATISTICAL_ARBITRAGE": {
            "timeframes": {"df_h1": "H1"},
            "basket": {
                "timeframe": "H1",
                "kwarg": "df_basket",
                "symbols": [
                    "EURUSD", "GBPUSD", "AUDUSD", "NZDUSD", "USDJPY",
                    "GBPJPY", "EURJPY", "XAUUSD", "XAGUSD",
                    "US100.cash", "US30.cash",
                ],
            },
        },
        "MOMENTUM_CROSS_ASSET": {
            "timeframes": {"df_d1": "D1"},
            "requires_last_rebalance_date": True,
            "basket": {
                "timeframe": "D1",
                "kwarg": "df_basket",
                "symbols": [
                    "EURUSD", "GBPUSD", "USDJPY", "GBPJPY", "EURJPY",
                    "AUDUSD", "NZDUSD", "XAUUSD", "XAGUSD",
                    "US100.cash", "US30.cash",
                ],
            },
        },
        # ── Added 2026-05-08: were missing from _RUNTIME_SPECS ───────────────
        "JUAN_SWING_FIB": {
            "timeframes": {"df_h1": "H1", "df_d1": "D1", "df_h4": "H4"},
            # Primary df (M15) passed as positional arg; no basket/SMT/news
        },
        "PEPIJN_PYRAMID": {
            "timeframes": {"df_h4": "H4", "df_h1": "H1", "df_m5": "M5"},
            # Primary df (M15) passed as positional arg; no basket/SMT/news
        },
        "PAUL_COT_FUNDAMENTAL": {
            "timeframes": {"df_h4": "H4", "df_h1": "H1"},
            # Primary df (M15) passed as positional arg; no basket/SMT/news
        },
        "BB_SQUEEZE_SCALPING": {
            "timeframes": {"df_h4": "H4", "df_m5": "M5"},
            # Primary df (M15) passed as positional arg; no basket/SMT/news
        },
    }

    _MT5_TIMEFRAME_CONSTANTS: Dict[str, int] = {
        "M5": 5,
        "M15": 15,
        "H1": 16385,
        "H4": 16388,
        "D1": 16408,
    }

    @classmethod
    def get_strategy_timeframes(cls, strategy_name: str) -> List[str]:
        """Return ordered list of timeframe labels used by a strategy.
        e.g. ['H4', 'M15', 'M5'] for SMC_ICT, ['D1', 'H4'] for TripleRSI.
        Used by Replay TV to show timeframe buttons in the Bot Logic panel.
        """
        tf_map = {
            # strategy_name: (main_tf, additional_tfs)
            "SMC_ICT":              ["M15", "H4", "M5"],
            "SMC_ICT_BOOST":        ["M15", "H4", "M5"],
            "SMC_ICT_BEST":        ["M15", "H4", "M5"],
            "SMC_ICT_LIQUIDITY":   ["M15", "H4", "M5"],
            "TRADING_SASHA":       ["M15", "H4", "M5"],
            "BB_SQUEEZE_SCALPING": ["M15", "H4", "M5"],
            "RSI":                 ["M15", "H4"],
            "MovingAverage":       ["M15", "H4"],
            "VolumeProfile_FTMO":  ["M15", "H4"],
            "TJR":                 ["M15", "H4", "M5"],
            "TRIPLE_RSI_MEAN_REVERSION": ["M15", "D1", "H4"],
            "TREND_BREAKOUT_D1":   ["M15", "D1"],
            "LONDON_BREAKOUT_XAU": ["M15"],
            "ICHIMOKU_XAU_H1":     ["M15", "H1"],
            "CHOON_SCALP":         ["M15", "H1", "H4", "M5"],
            # ── Added 2026-05-08: were missing from _RUNTIME_SPECS ─────────
            "JUAN_SWING_FIB":      ["M15", "H1", "D1", "H4"],
            "PEPIJN_PYRAMID":      ["M15", "H4", "H1", "M5"],
            "PAUL_COT_FUNDAMENTAL": ["M15", "H4", "H1"],
            "MACRO_NEWS_SNIPER":   ["M15", "H1", "M5", "H4"],
            "STATISTICAL_ARBITRAGE": ["M15", "H1"],
            "MOMENTUM_CROSS_ASSET": ["M15", "D1"],
            "ASIAN_RANGE_BREAKOUT": ["M15", "H4"],
            "EMA_PULLBACK_TREND":  ["M15", "H4", "M5"],
            "KILLZONE_ORDER_BLOCK": ["M15", "H4", "M5"],
            "ICT_SILVER_BULLET":   ["M15", "H4", "D1", "M5"],
            "ORB_LONDON_OPEN":    ["M5",  "H4", "M5"],
            "LIQUIDITY_SWEEP_REVERSAL": ["M15", "H4", "M5"],
            "VWAP_INSTITUTIONAL_REVERSAL": ["M15", "H4", "M5"],
            "QNN_REGIME":          ["M15", "H4", "M5"],
            "ICT_KILLZONE_JUDAS":  ["M15", "H4", "M5"],
            "TREND_RSI_PULLBACK":  ["M15", "H4"],
        }
        return tf_map.get(strategy_name) or tf_map.get(cls.base_name(strategy_name), ["M15"])

    _RUNTIME_BAR_COUNTS: Dict[str, int] = {
        "M5": 300,
        "M15": 300,
        "H1": 260,
        "H4": 500,  # EMA200 filters need 205-210 bars, and 500 for the EMA to settle like in validation
        "D1": 310,
    }

    _daily_state_dicts: Optional[List[dict]] = None

    @classmethod
    def resolve_name(cls, strategy_name: str) -> str:
        """Resolve UI/API aliases to the registered canonical name."""
        return cls._ALIASES.get(strategy_name, strategy_name)

    @staticmethod
    def base_name(strategy_name: str) -> str:
        """The strategy a strategy_lab variant (NAME__hash) or CHALOM copy (NAME_CHALOM_SYMBOL) was made from: they
        get its bars, precomputations and special cases, wherever those are keyed by name."""
        return strategy_name.split("__")[0].split("_CHALOM_")[0]

    @classmethod
    def get_runtime_spec(cls, strategy_name: str) -> Dict[str, Any]:
        """Return the canonical runtime requirements for a strategy."""
        resolved_name = cls.resolve_name(strategy_name)
        raw = cls._RUNTIME_SPECS.get(resolved_name) or cls._RUNTIME_SPECS.get(cls.base_name(resolved_name), {})

        basket = raw.get("basket")
        smt = raw.get("smt")

        return {
            "name": resolved_name,
            "timeframes": dict(raw.get("timeframes", {})),
            "basket": {
                "timeframe": basket["timeframe"],
                "kwarg": basket["kwarg"],
                "symbols": list(basket.get("symbols", [])),
            } if basket else None,
            "smt": {
                "kwarg": smt.get("kwarg", "df_smt"),
                "timeframe": smt.get("timeframe", "H4"),
                "pairs": dict(smt.get("pairs", {})),
            } if smt else None,
            "requires_news_events": bool(raw.get("requires_news_events", False)),
            "requires_last_rebalance_date": bool(raw.get("requires_last_rebalance_date", False)),
        }

    @classmethod
    def missing_runtime_inputs(cls, strategy_name: str, symbol: str, kwargs: Dict[str, Any]) -> List[str]:
        """Bars the strategy needs that kwargs lacks. Live and paper must not analyse without them: the strategy
        reads other bars, a smaller basket or no SMT pair instead (JUAN traded on M15 without H4, 2026-11-17/18).
        Fewer closed bars than live and paper read counts as missing too: at the start of a validation history
        JUAN took its 200-day average on H4 bars."""
        spec = cls.get_runtime_spec(strategy_name)

        def lacks(frame, tf: str) -> bool:
            if frame is None:
                return True
            return hasattr(frame, "__len__") and len(frame) < cls.get_runtime_bar_count(tf) - 1   # minus the forming bar

        missing = [tf for kwarg, tf in spec["timeframes"].items() if lacks(kwargs.get(kwarg), tf)]
        basket = spec["basket"]
        if basket:
            have = kwargs.get(basket["kwarg"]) or {}
            missing += [f"{s} {basket['timeframe']}" for s in basket["symbols"]
                        if s != symbol and lacks(have.get(s), basket["timeframe"])]
        pair = cls.get_smt_pair(strategy_name, symbol) if spec["smt"] else None
        if pair and lacks(kwargs.get(spec["smt"]["kwarg"]), spec["smt"]["timeframe"]):
            missing.append(f"{pair} {spec['smt']['timeframe']}")
        return missing

    @classmethod
    def get_smt_pair(cls, strategy_name: str, symbol: str) -> Optional[str]:
        """Return the correlated SMT pair for a strategy/symbol, if configured."""
        smt = cls.get_runtime_spec(strategy_name).get("smt")
        if not smt or not symbol:
            return None
        return smt["pairs"].get(symbol.upper())

    @classmethod
    def get_mt5_timeframe_constant(cls, timeframe_name: str) -> Optional[int]:
        """Map logical timeframe names to MT5 timeframe constants."""
        return cls._MT5_TIMEFRAME_CONSTANTS.get(timeframe_name)

    @classmethod
    def get_runtime_bar_count(cls, timeframe_name: str, default: int = 300) -> int:
        """Return the default live/paper bar count for a logical timeframe."""
        return cls._RUNTIME_BAR_COUNTS.get(timeframe_name, default)

    @classmethod
    def _scope_daily_state(cls) -> None:
        """Give simulations their own view of every module-level daily counter (once)."""
        if cls._daily_state_dicts is not None:
            return
        with _scope_lock:
            if cls._daily_state_dicts is not None:
                return
            dicts: List[MutableMapping] = []
            from . import base_strategy as _base
            _base._daily_signals = _SimulationScoped(_base._daily_signals)
            dicts.append(_base._daily_signals)
            if getattr(_base, "date", None) is _real_date:
                _base.date = _SimDate
            import strategies.implementations as _impls
            for info in pkgutil.iter_modules(_impls.__path__):
                try:
                    mod = importlib.import_module(f"strategies.implementations.{info.name}")
                except Exception as exc:
                    logger.debug("Daily state scan skipped for %s: %s", info.name, exc)
                    continue
                cls.scope_module(mod, dicts)
            cls._daily_state_dicts = dicts

    @classmethod
    def scope_module(cls, mod, dicts: Optional[List[MutableMapping]] = None) -> None:
        """Simulation views of one module's daily counters. strategy_lab loads its variants after the scan above."""
        dicts = cls._daily_state_dicts if dicts is None else dicts
        for name in ("_daily_signals", "_daily_traded"):
            if hasattr(mod, name):
                scoped = _SimulationScoped(getattr(mod, name))
                setattr(mod, name, scoped)
                dicts.append(scoped)
        daily_state = getattr(mod, "_DailyState", None)
        if daily_state is not None and hasattr(daily_state, "_data"):
            daily_state._data = _SimulationScoped(daily_state._data)
            dicts.append(daily_state._data)
        if getattr(mod, "date", None) is _real_date:
            mod.date = _SimDate   # the module's own name only: its file is unchanged

    @classmethod
    def reset_strategy_daily_state(cls) -> None:
        """
        Reset module-level per-day state used by strategies during simulated runs.
        """
        cls._scope_daily_state()
        for state_dict in cls._daily_state_dicts or []:
            state_dict.clear()

    @classmethod
    def register(cls, name: str):
        """
        Decorator to register a strategy class.

        Usage:
            @StrategyFactory.register("MovingAverage")
            class MovingAverageStrategy(BaseStrategy):
                ...
        """
        def decorator(strategy_class: type):
            cls._strategy_registry[name] = strategy_class
            logger.debug(f"Registered strategy: {name}")
            return strategy_class
        return decorator

    @classmethod
    def create(
        cls,
        strategy_name: str,
        symbol: str,
        timeframe: int,
        parameters: Optional[Dict[str, Any]] = None
    ) -> Optional[BaseStrategy]:
        """
        Create a strategy instance.

        Args:
            strategy_name: Name of the strategy
            symbol: Trading symbol
            timeframe: MT5 timeframe
            parameters: Strategy parameters

        Returns:
            Strategy instance or None if not found
        """
        original_name = strategy_name
        strategy_name = cls.resolve_name(strategy_name)
        if original_name != strategy_name:
            logger.debug("Strategy %r resolved via alias to %r", original_name, strategy_name)   # normal: 23 000 warnings in 18 days
        resolved_name = strategy_name
        strategy_class = cls._strategy_registry.get(resolved_name)

        if strategy_class is None:
            logger.error(f"Strategy not found: {strategy_name!r} (resolved: {resolved_name!r})")
            logger.info(f"Available strategies: {list(cls._strategy_registry.keys())}")
            return None

        try:
            strategy = strategy_class(
                symbol=symbol,
                timeframe=timeframe,
                parameters=parameters
            )
            # Store the registered name in the instance
            strategy._registered_name = strategy_name
            logger.debug(f"✅ Created strategy: {strategy_name} for {symbol}")
            return strategy

        except Exception as e:
            logger.exception(f"Failed to create strategy {strategy_name}: {e}")
            return None

    @classmethod
    def list_strategies(cls) -> list:
        """Get list of registered strategy names."""
        return list(cls._strategy_registry.keys())

    @classmethod
    def get_strategy_info(cls, strategy_name: str) -> Optional[Dict[str, Any]]:
        """
        Get information about a strategy.

        Returns:
            Dictionary with strategy metadata or None
        """
        strategy_name = cls.resolve_name(strategy_name)
        strategy_class = cls._strategy_registry.get(strategy_name)
        if strategy_class is None:
            return None

        return {
            "name": strategy_name,
            "class": strategy_class.__name__,
            "description": strategy_class.__doc__ or "No description",
            "module": strategy_class.__module__
        }

    # ─────────────────────────────────────────────────────────────────────────
    # Strategy → Indicator Defaults Mapping
    # Used by telegram_bot chart screenshots (AI Analysis) so each strategy
    # shows its own relevant overlays — not a generic SMC/ICT fallback.
    #
    # Keys match chart_generator.py flags: "MA Fast", "MA Slow", "BOS",
    # "CHoCH", "FVG", "OB", "EQH", "EQL", "Sweep", "Sessions", "ATR",
    # "Premium/Discount", "Judas Levels".
    #
    # Canonical registered names are used as keys.  Aliases are resolved via
    # StrategyFactory.resolve_name() before lookup.
    # ─────────────────────────────────────────────────────────────────────────
    _STRATEGY_INDICATOR_MAP: Dict[str, Dict[str, bool]] = {
        # ── SMC/ICT family ──────────────────────────────────────────────
        "SMC_ICT": {
            "MA Fast": True, "MA Slow": True, "BOS": True, "CHoCH": True,
            "FVG": True, "OB": True, "EQH": True, "EQL": True,
            "Sweep": True, "Sessions": False, "ATR": True,
            "Premium/Discount": True, "Judas Levels": False,
            "Liquidity": True,
        },
        "SMC_ICT_BEST": {
            "MA Fast": True, "MA Slow": True, "BOS": True, "CHoCH": True,
            "FVG": True, "OB": True, "EQH": True, "EQL": True,
            "Sweep": True, "Sessions": False, "ATR": True,
            "Premium/Discount": True, "Judas Levels": False,
            "Liquidity": True,
        },
        "SMC_ICT_BOOST": {
            "MA Fast": True, "MA Slow": True, "BOS": True, "CHoCH": True,
            "FVG": True, "OB": True, "EQH": True, "EQL": True,
            "Sweep": True, "Sessions": False, "ATR": True,
            "Premium/Discount": True, "Judas Levels": False,
            "Liquidity": True,
        },
        "SMC_ICT_LIQUIDITY": {
            "MA Fast": True, "MA Slow": True, "BOS": True, "CHoCH": True,
            "FVG": True, "OB": True, "EQH": True, "EQL": True,
            "Sweep": True, "Sessions": False, "ATR": True,
            "Premium/Discount": True, "Judas Levels": False,
            "Liquidity": True,
        },
        # ── ICT concepts ───────────────────────────────────────────────
        "ICT_SILVER_BULLET": {
            "MA Fast": False, "MA Slow": False, "BOS": False, "CHoCH": False,
            "FVG": True, "OB": True, "EQH": True, "EQL": True,
            "Sweep": True, "Sessions": False, "ATR": False,
            "Premium/Discount": False, "Judas Levels": False,
            "Liquidity": True,
        },
        "ICT_KILLZONE_JUDAS": {
            "MA Fast": True, "MA Slow": False, "BOS": False, "CHoCH": False,
            "FVG": True, "OB": False, "EQH": True, "EQL": True,
            "Sweep": True, "Sessions": True, "ATR": False,
            "Premium/Discount": False, "Judas Levels": True,
            "Liquidity": True,
        },
        "KILLZONE_ORDER_BLOCK": {
            "MA Fast": False, "MA Slow": False, "BOS": False, "CHoCH": False,
            "FVG": True, "OB": True, "EQH": False, "EQL": False,
            "Sweep": False, "Sessions": True, "ATR": False,
            "Premium/Discount": False, "Judas Levels": False,
            "Liquidity": True,
        },
        "ORB_LONDON_OPEN": {
            "MA Fast": True, "MA Slow": False, "BOS": False, "CHoCH": False,
            "FVG": False, "OB": False, "EQH": False, "EQL": False,
            "Sweep": False, "Sessions": False, "ATR": False,
            "Premium/Discount": False, "Judas Levels": False,
        },
        "LIQUIDITY_SWEEP_REVERSAL": {
            "MA Fast": False, "MA Slow": False, "BOS": True, "CHoCH": True,
            "FVG": True, "OB": True, "EQH": True, "EQL": True,
            "Sweep": True, "Sessions": False, "ATR": False,
            "Premium/Discount": False, "Judas Levels": False,
            "Liquidity": True,
        },
        # ── MA / EMA based ────────────────────────────────────────────
        "RSI": {
            "MA Fast": True, "MA Slow": False, "BOS": False, "CHoCH": False,
            "FVG": False, "OB": False, "EQH": False, "EQL": False,
            "Sweep": False, "Sessions": False, "ATR": True,
            "Premium/Discount": False, "Judas Levels": False,
            "RSI": True,
        },
        "MovingAverage": {
            "MA Fast": True, "MA Slow": True, "BOS": False, "CHoCH": False,
            "FVG": False, "OB": False, "EQH": False, "EQL": False,
            "Sweep": False, "Sessions": False, "ATR": True,
            "Premium/Discount": False, "Judas Levels": False,
        },
        "EMA_PULLBACK_TREND": {
            "MA Fast": True, "MA Slow": True, "BOS": True, "CHoCH": True,
            "FVG": True, "OB": True, "EQH": True, "EQL": True,
            "Sweep": True, "Sessions": False, "ATR": True,
            "Premium/Discount": False, "Judas Levels": False,
        },
        "TREND_RSI_PULLBACK": {
            "MA Fast": False, "MA Slow": False, "BOS": False, "CHoCH": False,
            "FVG": False, "OB": False, "EQH": False, "EQL": False,
            "Sweep": False, "Sessions": False, "ATR": False,
            "Premium/Discount": False, "Judas Levels": False,
            "RSI": True,
        },
        # ── VWAP ──────────────────────────────────────────────────────
        "VWAP_INSTITUTIONAL_REVERSAL": {
            "MA Fast": True, "MA Slow": True, "BOS": False, "CHoCH": False,
            "FVG": False, "OB": False, "EQH": False, "EQL": False,
            "Sweep": False, "Sessions": False, "ATR": False,
            "Premium/Discount": False, "Judas Levels": False,
            "VWAP": True,
        },
        # ── Range / session based ─────────────────────────────────────
        "ASIAN_RANGE_BREAKOUT": {
            "MA Fast": True, "MA Slow": True, "BOS": True, "CHoCH": True,
            "FVG": True, "OB": False, "EQH": False, "EQL": False,
            "Sweep": False, "Sessions": False, "ATR": False,
            "Premium/Discount": False, "Judas Levels": False,
        },
        "CHOON_SCALP": {
            "MA Fast": True, "MA Slow": False, "BOS": False, "CHoCH": False,
            "FVG": False, "OB": False, "EQH": False, "EQL": False,
            "Sweep": False, "Sessions": False, "ATR": False,
            "Premium/Discount": False, "Judas Levels": False,
        },
        # ── Fibonacci / swing based ────────────────────────────────────
        "JUAN_SWING_FIB": {
            "MA Fast": False, "MA Slow": False, "BOS": False, "CHoCH": False,
            "FVG": False, "OB": False, "EQH": False, "EQL": False,
            "Sweep": False, "Sessions": False, "ATR": False,
            "Premium/Discount": False, "Judas Levels": False,
        },
        "PAUL_COT_FUNDAMENTAL": {
            "MA Fast": False, "MA Slow": False, "BOS": False, "CHoCH": False,
            "FVG": False, "OB": False, "EQH": False, "EQL": False,
            "Sweep": False, "Sessions": False, "ATR": True,
            "Premium/Discount": False, "Judas Levels": False,
        },
        "PEPIJN_PYRAMID": {
            "MA Fast": False, "MA Slow": False, "BOS": True, "CHoCH": True,
            "FVG": True, "OB": True, "EQH": False, "EQL": False,
            "Sweep": False, "Sessions": False, "ATR": False,
            "Premium/Discount": False, "Judas Levels": False,
            "Liquidity": True,
        },
        # ── RSI family ────────────────────────────────────────────────
        "TRIPLE_RSI_MEAN_REVERSION": {
            "MA Fast": False, "MA Slow": False, "BOS": False, "CHoCH": False,
            "FVG": False, "OB": False, "EQH": False, "EQL": False,
            "Sweep": False, "Sessions": False, "ATR": False,
            "Premium/Discount": False, "Judas Levels": False,
            "RSI": True,
        },
        "TREND_BREAKOUT_D1": {
            "MA Fast": False, "MA Slow": False, "BOS": False, "CHoCH": False,
            "FVG": False, "OB": False, "EQH": False, "EQL": False,
            "Sweep": False, "Sessions": False, "ATR": True,
            "Premium/Discount": False, "Judas Levels": False,
        },
        "LONDON_BREAKOUT_XAU": {
            "MA Fast": False, "MA Slow": False, "BOS": False, "CHoCH": False,
            "FVG": False, "OB": False, "EQH": False, "EQL": False,
            "Sweep": False, "Sessions": True, "ATR": False,
            "Premium/Discount": False, "Judas Levels": False,
        },
        "ICHIMOKU_XAU_H1": {
            "MA Fast": False, "MA Slow": False, "BOS": False, "CHoCH": False,
            "FVG": False, "OB": False, "EQH": False, "EQL": False,
            "Sweep": False, "Sessions": False, "ATR": False,
            "Premium/Discount": False, "Judas Levels": False,
        },
        # ── Volume ────────────────────────────────────────────────────
        "VolumeProfile_FTMO": {
            "MA Fast": True, "MA Slow": False, "BOS": False, "CHoCH": False,
            "FVG": False, "OB": False, "EQH": False, "EQL": False,
            "Sweep": False, "Sessions": False, "ATR": False,
            "Premium/Discount": False, "Judas Levels": False,
            "VolumeProfile": True,
        },
        # ── Momentum / macro ───────────────────────────────────────────
        "MOMENTUM_CROSS_ASSET": {
            "MA Fast": False, "MA Slow": False, "BOS": False, "CHoCH": False,
            "FVG": False, "OB": False, "EQH": False, "EQL": False,
            "Sweep": False, "Sessions": False, "ATR": False,
            "Premium/Discount": False, "Judas Levels": False,
        },
        "MACRO_NEWS_SNIPER": {
            "MA Fast": True, "MA Slow": False, "BOS": False, "CHoCH": False,
            "FVG": False, "OB": False, "EQH": False, "EQL": False,
            "Sweep": False, "Sessions": False, "ATR": True,
            "Premium/Discount": False, "Judas Levels": False,
        },
        "QNN_REGIME": {
            "MA Fast": False, "MA Slow": False, "BOS": False, "CHoCH": False,
            "FVG": False, "OB": False, "EQH": False, "EQL": False,
            "Sweep": False, "Sessions": False, "ATR": False,
            "Premium/Discount": False, "Judas Levels": False,
        },
        # ── Statistical ───────────────────────────────────────────────
        "STATISTICAL_ARBITRAGE": {
            "MA Fast": False, "MA Slow": False, "BOS": False, "CHoCH": False,
            "FVG": False, "OB": False, "EQH": False, "EQL": False,
            "Sweep": False, "Sessions": False, "ATR": False,
            "Premium/Discount": False, "Judas Levels": False,
        },
        # ── TJR ──────────────────────────────────────────────────────
        "TJR": {
            "MA Fast": False, "MA Slow": False, "BOS": True, "CHoCH": True,
            "FVG": True, "OB": True, "EQH": True, "EQL": True,
            "Sweep": True, "Sessions": False, "ATR": False,
            "Premium/Discount": False, "Judas Levels": False,
            "Liquidity": True,
        },
        # ── Trading Sasha ─────────────────────────────────────────────
        "TRADING_SASHA": {
            "MA Fast": False, "MA Slow": False, "BOS": True, "CHoCH": True,
            "FVG": True, "OB": True, "EQH": True, "EQL": True,
            "Sweep": False, "Sessions": False, "ATR": False,
            "Premium/Discount": True, "Judas Levels": False,
            "Liquidity": True,
        },
        # ── BB Squeeze Scalping ────────────────────────────────────────
        "BB_SQUEEZE_SCALPING": {
            "MA Fast": True, "MA Slow": False, "BOS": False, "CHoCH": False,
            "FVG": False, "OB": False, "EQH": False, "EQL": False,
            "Sweep": False, "Sessions": False, "ATR": True,
            "Premium/Discount": False, "Judas Levels": False,
            "BB": True,
        },
        # ── Multi-timeframe scalping ─────────────────────────────────
        "BB_SQUEEZE": {
            "MA Fast": True, "MA Slow": False, "BOS": False, "CHoCH": False,
            "FVG": False, "OB": False, "EQH": False, "EQL": False,
            "Sweep": False, "Sessions": False, "ATR": True,
            "Premium/Discount": False, "Judas Levels": False,
            "BB": True,
        },
    }

    # ── Safe fallback when strategy not found in the map ──────────────
    # Shows no optional overlays — clean candlestick chart + ATR only.
    # Logs a warning so operators can extend the map.
    _FALLBACK_INDICATOR_DEFAULTS: Dict[str, bool] = {
        "MA Fast": False, "MA Slow": False, "BOS": False, "CHoCH": False,
        "FVG": False, "OB": False, "EQH": False, "EQL": False,
        "Sweep": False, "Sessions": False, "ATR": True,
        "Premium/Discount": False, "Judas Levels": False,
        "Liquidity": False, "BB": False, "VWAP": False,
        "VolumeProfile": False, "RSI": False,
    }

    @classmethod
    def get_strategy_indicator_defaults(cls, strategy_name: str) -> Dict[str, bool]:
        """
        Return the chart-generator indicator flags for a given strategy.

        The strategy name is resolved through aliases (e.g. "BB_SQUEEZE" →
        "BB_SQUEEZE_SCALPING") before lookup.  If the resolved canonical name
        is not in the mapping, a safe fallback is returned (clean chart + ATR
        only) and a WARNING is logged so the map can be extended.

        Args:
            strategy_name: Any known name or alias for the strategy.

        Returns:
            Dict[str, bool] with chart_generator-compatible flags:
            "MA Fast", "MA Slow", "BOS", "CHoCH", "FVG", "OB", "EQH",
            "EQL", "Sweep", "Sessions", "ATR", "Premium/Discount",
            "Judas Levels".
        """
        resolved = cls.resolve_name(strategy_name)
        result = cls._STRATEGY_INDICATOR_MAP.get(resolved)

        if result is None:
            logger.warning(
                f"[AI_ANALYSIS] Strategy '{strategy_name}' (resolved: '{resolved}') "
                f"not found in indicator mapping — falling back to default "
                f"(clean chart + ATR). Add it to _STRATEGY_INDICATOR_MAP."
            )
            result = cls._FALLBACK_INDICATOR_DEFAULTS

        # Merge over the fallback so newer flags (BB, VWAP, VolumeProfile,
        # RSI, Liquidity) are always present even for older map entries.
        return {**cls._FALLBACK_INDICATOR_DEFAULTS, **result}

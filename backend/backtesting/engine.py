"""
Unified backtesting engine with REALISTIC simulation.

Key features:
  - Multi-Timeframe support: H4, M15, M5 data aligned per bar
  - Slippage model (configurable per symbol)
  - Spread simulation
  - Execution delay simulation
  - Proper candle close handling (M5 uses only closed candles)
  - High/Low intra-bar SL/TP hit detection
"""
import asyncio
import csv
import json
from bisect import bisect_right
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple
from datetime import datetime, timezone, timedelta
import importlib
import pkgutil
import pandas as pd
import numpy as np
import uuid
import random
from dataclasses import dataclass, asdict

from config.ftmo_rules import pre_close_block, server_time, utc_day  # noqa: F401  server_time is imported from here too
from config.logging_config import get_logger
from config.risk_config import M15_MAX_RISK_PCT, M15_RISK_DRAWDOWN_PCT
from strategies.strategy_factory import StrategyFactory, in_simulation, set_simulated_today
from strategies.base_strategy import Signal
from .metrics import BacktestMetrics
from .data_provider import DataProvider
from .sizing import live_lots

logger = get_logger("backtest_engine")


# ═══════════════════════════════════════════════════════════════════════════
# REALISTIC EXECUTION PARAMETERS
# ═══════════════════════════════════════════════════════════════════════════

# Pip values from trade_tick_value (FTMO account, 2026-11-03). Spreads: the median over server hours 1-23 of FTMO's
# hourly mean on 2026-11-20..12-18 ticks (research/cost_check_2026_12_18, owner 2026-12-18). Slippage is still an
# assumption: live fills are not stored yet (executed_trades.fill_price is 0).
SYMBOL_EXECUTION: Dict[str, Dict[str, float]] = {
    "EURUSD":    {"spread_pips": 0.1, "slippage_pips": 0.3, "pip_size": 0.0001, "pip_value_per_lot": 10.0},
    "GBPUSD":    {"spread_pips": 0.41, "slippage_pips": 0.3, "pip_size": 0.0001, "pip_value_per_lot": 10.0},
    "AUDUSD":    {"spread_pips": 0.34, "slippage_pips": 0.3, "pip_size": 0.0001, "pip_value_per_lot": 10.0},
    "NZDUSD":    {"spread_pips": 0.46, "slippage_pips": 0.4, "pip_size": 0.0001, "pip_value_per_lot": 10.0},
    "USDCAD":    {"spread_pips": 0.48, "slippage_pips": 0.4, "pip_size": 0.0001, "pip_value_per_lot": 7.14},
    "USDCHF":    {"spread_pips": 0.51, "slippage_pips": 0.4, "pip_size": 0.0001, "pip_value_per_lot": 12.18},
    "USDJPY":    {"spread_pips": 0.44, "slippage_pips": 0.3, "pip_size": 0.01,   "pip_value_per_lot": 6.3},
    "EURJPY":    {"spread_pips": 0.89, "slippage_pips": 0.4, "pip_size": 0.01,   "pip_value_per_lot": 6.3},
    "GBPJPY":    {"spread_pips": 2.04, "slippage_pips": 0.5, "pip_size": 0.01,   "pip_value_per_lot": 6.3},
    "AUDJPY":    {"spread_pips": 0.99, "slippage_pips": 0.4, "pip_size": 0.01,   "pip_value_per_lot": 6.3},
    "XAUUSD":    {"spread_pips": 4.49, "slippage_pips": 1.0, "pip_size": 0.1,    "pip_value_per_lot": 10.0},
    "XAGUSD":    {"spread_pips": 4.28, "slippage_pips": 1.0, "pip_size": 0.01,   "pip_value_per_lot": 50.0},
    "US30.cash": {"spread_pips": 2.39, "slippage_pips": 1.0, "pip_size": 1.0,    "pip_value_per_lot": 1.0},
    "US100.cash":{"spread_pips": 1.8, "slippage_pips": 1.0, "pip_size": 1.0,    "pip_value_per_lot": 1.0},
    "US500.cash":{"spread_pips": 0.6, "slippage_pips": 0.5, "pip_size": 1.0,    "pip_value_per_lot": 1.0},
    "USOIL.cash":{"spread_pips": 0.77, "slippage_pips": 1.0, "pip_size": 0.1,    "pip_value_per_lot": 10.0},
    "UKOIL.cash":{"spread_pips": 0.7, "slippage_pips": 1.0, "pip_size": 0.1,    "pip_value_per_lot": 10.0},
    "BTCUSD":    {"spread_pips": 1.36, "slippage_pips": 2.0, "pip_size": 1.0,    "pip_value_per_lot": 1.0},
}

DEFAULT_EXECUTION = {"spread_pips": 1.5, "slippage_pips": 0.5, "pip_size": 0.0001, "pip_value_per_lot": 10.0}

# Round-trip commission, from the account's deals to 2026-12-18: forex $5, gold $6 (silver assumed the same), the
# .cash indices and oils free.
FOREX_COMMISSION_PER_LOT = 5.0
COMMISSION_PER_LOT = 6.0   # metals, and BTC when no price is given
_FOREX_CURRENCIES = {"EUR", "USD", "GBP", "JPY", "AUD", "NZD", "CAD", "CHF"}


# Bitcoin is charged on the price, 0.0325 % a side (deals of the account, 2026-11-25): $41 at 63 700.
BTC_COMMISSION_RATE = 0.00065


def commission_per_lot(symbol: str, price: float = 0.0) -> float:
    """Round trip, dollars. Without the price (closed studies in research/) BTC keeps the flat figure."""
    if price > 0 and symbol.upper().startswith("BTC"):
        return price * BTC_COMMISSION_RATE
    if symbol.endswith(".cash"):
        return 0.0
    if symbol[:3] in _FOREX_CURRENCIES and symbol[3:] in _FOREX_CURRENCIES:
        return FOREX_COMMISSION_PER_LOT
    return COMMISSION_PER_LOT


# Spread by server-clock hour, in price units: FTMO's mean spread at the first tick of each minute (what an entry at a
# bar open pays), ticks of 2026-11-20 to 12-18 (research/cost_check_2026_12_18/read_spreads.py, owner 2026-12-18).
# Hours without ticks (market shut) keep the 2026-11-11 figure. The rollover (hour 0) is 10 to 15 times the day's
# spread on forex. shortcut: today's spreads charged on every year; in points gold, silver, indices and oil were 3-4
# times cheaper in 2021-2023 (MT5 bars), so old years pay too much there. Per-bar spreads would fix it.
SPREAD_BY_HOUR: Dict[str, List[float]] = json.loads(Path(__file__).with_name("spread_by_hour.json").read_text())

# A trade whose round-trip cost is over this share of its stop is refused, in the validator, the backtest, paper and
# live alike (audit P3, owner 2026-12-06): with stops of 0.5 ATR the cost was 0.44 R a trade (median).
MAX_COST_SHARE_OF_STOP = 0.15
# Paper and live only (audit P2): a spread over this share of the stop at the order is a spike no backtest sees.
MAX_SPREAD_SHARE_OF_STOP = 0.10


def spread_at(symbol: str, hour: int) -> float:
    """Spread in price units at a server-clock hour; the flat figure for a symbol never measured."""
    hours = SPREAD_BY_HOUR.get(symbol)
    if hours:
        return hours[hour]
    spec = SYMBOL_EXECUTION.get(symbol, DEFAULT_EXECUTION)
    return spec["spread_pips"] * spec["pip_size"]


def cost_share_of_stop(symbol: str, entry: float, stop: float, hour: int) -> float:
    """Round trip as the validator charges it (spread at that server hour, slippage, commission), over the stop."""
    spec = SYMBOL_EXECUTION.get(symbol, DEFAULT_EXECUTION)
    cost = (spread_at(symbol, hour) + spec["slippage_pips"] * spec["pip_size"]
            + commission_per_lot(symbol, entry) * spec["pip_size"] / spec["pip_value_per_lot"])
    return cost / max(abs(entry - stop), 1e-12)


# Swap in dollars per lot per night (long, short). Read 2026-11-28 from the FTMO terminal (they were read 2026-11-05;
# FTMO had since moved gold shorts from -4.20 to -30, silver shorts from -0.55 to -9.45, UKOIL shorts from -23.36 to
# -11.99): swap points x MT5's own profit per point. Positive is paid to the account. swap_amount moves these figures
# with the price and the central bank rates of the time, see SWAP_REF_PRICE.
SWAP_PER_LOT: Dict[str, Tuple[float, float]] = {
    "EURUSD": (-10.11, 0.52), "GBPUSD": (-5.17, -4.73), "AUDUSD": (-3.38, -5.39), "NZDUSD": (-4.72, -0.47),
    "USDCAD": (0.71, -8.74), "USDCHF": (4.55, -20.82), "USDJPY": (1.81, -13.82), "EURJPY": (0.93, -7.01),
    "GBPJPY": (2.44, -15.47), "AUDJPY": (1.71, -8.59), "XAUUSD": (-65.00, -30.00), "XAGUSD": (-69.60, -9.45),
    "US30.cash": (-12.48, 0.39), "US100.cash": (-6.37, 0.09), "US500.cash": (-1.71, -0.03),
    "USOIL.cash": (1.25, -6.62), "UKOIL.cash": (2.46, -11.99),
}
BTC_SWAP_PCT_PER_YEAR = -30.0  # BTCUSD is charged as interest on the position value, both ways

# Prices of 2026-11-28, the day SWAP_PER_LOT was read. A swap is a rate on the position's value: a fixed
# figure per lot charged 2013 gold or Nasdaq lots, worth a third of today's, as if they were today's.
SWAP_REF_PRICE: Dict[str, float] = {
    "EURUSD": 1.09319, "GBPUSD": 1.30919, "AUDUSD": 0.66457, "NZDUSD": 0.54648, "USDCAD": 1.42483,
    "USDCHF": 0.83610, "USDJPY": 159.563, "EURJPY": 174.436, "GBPJPY": 208.897, "AUDJPY": 106.042,
    "XAUUSD": 3654.14, "XAGUSD": 43.717, "US30.cash": 50807.76, "US100.cash": 26705.33, "US500.cash": 7298.95,
    "USOIL.cash": 84.177, "UKOIL.cash": 93.301,
}
SWAP_REF_TIME = pd.Timestamp("2026-11-28")
_RATE_AREAS = {"USD": "US", "EUR": "XM", "GBP": "GB", "JPY": "JP", "AUD": "AU", "NZD": "NZ", "CAD": "CA", "CHF": "CH"}


def _load_policy_rates() -> Dict[str, Tuple[List[str], List[float]]]:
    with open(Path(__file__).resolve().parent.parent / "config" / "policy_rates.csv", encoding="utf-8") as f:
        rows = list(csv.DictReader(line for line in f if not line.startswith("#")))
    months = [row["month"] for row in rows]
    return {area: (months, [float(row[area]) / 100.0 for row in rows]) for area in rows[0] if area != "month"}


_POLICY_RATES = _load_policy_rates()


def _policy_rate(currency: Optional[str], when) -> Optional[float]:
    """Policy rate of a currency's central bank, as known at that time: a month's figure counts from the next month."""
    area = _RATE_AREAS.get(currency or "")
    if area is None:
        return None
    months, values = _POLICY_RATES[area]
    known = (pd.Timestamp(when) - pd.DateOffset(months=1)).strftime("%Y-%m")
    return values[max(bisect_right(months, known) - 1, 0)]


def _rate_gap(symbol: str, when) -> float:
    """Base minus quote rate. Metals, indices and oil earn no rate of their own: minus the dollar rate."""
    base, quote = (symbol[:3], symbol[3:6]) if len(symbol) == 6 and symbol.isalpha() else (None, "USD")
    quote_rate = _policy_rate(quote, when)
    if quote_rate is None:
        return 0.0
    return (_policy_rate(base, when) or 0.0) - quote_rate


def rollover_charges(symbol: str, opened, closed) -> int:
    """Nights charged between two server times: 3 on the triple day, none after Saturday or Sunday."""
    triple = 4 if symbol.endswith(".cash") or symbol == "BTCUSD" else 2  # Friday, else Wednesday
    day, last = pd.Timestamp(opened).date(), pd.Timestamp(closed).date()
    charges = 0
    while day < last:
        if day.weekday() < 5:
            charges += 3 if day.weekday() == triple else 1
        day += timedelta(days=1)
    return charges


def swap_amount(symbol: str, direction: str, lots: float, opened, closed, price: float = 0.0) -> float:
    """Swap of a position in dollars, negative when it costs. opened, closed: server time."""
    if symbol == "BTCUSD":
        per_lot = price * BTC_SWAP_PCT_PER_YEAR / 100.0 / 360.0
    else:
        buying = direction.lower() == "buy"
        long_swap, short_swap = SWAP_PER_LOT.get(symbol, (0.0, 0.0))
        per_lot = long_swap if buying else short_swap
        ref_price = SWAP_REF_PRICE.get(symbol)
        if price and ref_price:
            # Today's rate on the position's value, moved by how far that month's rates stood from today's.
            spec = SYMBOL_EXECUTION.get(symbol, DEFAULT_EXECUTION)
            notional = price * spec["pip_value_per_lot"] / spec["pip_size"]
            gap = _rate_gap(symbol, opened) - _rate_gap(symbol, SWAP_REF_TIME)
            per_lot = per_lot * price / ref_price + (1 if buying else -1) * notional / 360.0 * gap
    return round(rollover_charges(symbol, opened, closed) * per_lot * lots, 2)



# Duration of one bar per timeframe. A TF bar's timestamp is its OPEN time,
# so the bar is only fully closed at open + duration. Used to exclude the
# still-forming higher-timeframe bar from strategy slices (anti look-ahead, B1).
_TF_BAR_DURATION: Dict[str, timedelta] = {
    "M1": timedelta(minutes=1),
    "M5": timedelta(minutes=5),
    "M15": timedelta(minutes=15),
    "M30": timedelta(minutes=30),
    "H1": timedelta(hours=1),
    "H4": timedelta(hours=4),
    "D1": timedelta(days=1),
    "W1": timedelta(weeks=1),
}


@dataclass
class BacktestConfig:
    """Backtesting configuration."""
    strategy_name: str
    symbol: str
    timeframe: str            # Primary timeframe string, e.g., "M15"
    start_date: str
    end_date: str
    initial_capital: float = 10000.0
    risk_per_trade: float = 0.5  # percentage
    parameters: Optional[Dict[str, Any]] = None
    # Realistic simulation toggles
    enable_spread: bool = True
    enable_slippage: bool = True
    slippage_mode: str = "random"  # "random" | "worst_case" | "none"
    execution_delay_bars: int = 1  # Bars between signal close and execution (min 1 = fill at next bar open)
    enable_commission: bool = True
    enable_swap: bool = True
    seed: int = 42  # same config = same result

    def __post_init__(self):
        if self.parameters is None:
            self.parameters = {}


@dataclass
class Trade:
    """Single trade record."""
    entry_time: str
    exit_time: str
    entry_price: float
    exit_price: float
    lot_size: float
    pnl: float
    return_pct: float
    exit_reason: str
    signal_type: str
    spread_cost: float = 0.0
    slippage_cost: float = 0.0
    commission_cost: float = 0.0
    swap: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class BacktestResult:
    """Backtesting results."""
    id: str
    job_id: Optional[str]
    strategy_name: str
    symbol: str
    timeframe: str
    initial_capital: float
    final_capital: float
    total_trades: int
    winning_trades: int
    losing_trades: int
    win_rate: float
    profit_factor: float
    max_drawdown: float
    sharpe_ratio: float
    total_return: float
    trades: List[Dict[str, Any]]
    created_at: str
    result_type: str = "backtest"
    error: Optional[str] = None
    total_spread_cost: float = 0.0
    total_slippage_cost: float = 0.0
    total_commission_cost: float = 0.0
    total_swap: float = 0.0
    metadata: Optional[Dict[str, Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class BacktestEngine:
    """
    Realistic backtesting engine with multi-timeframe support.
    """

    _daily_cap_dicts: Optional[List[dict]] = None
    _daily_state_classes: Optional[List[type]] = None

    def __init__(self, data_provider: DataProvider):
        self.data_provider = data_provider
        self.logger = logger
        self._rng = random.Random(42)

    async def run_backtest(
        self,
        config: BacktestConfig,
        job_id: Optional[str] = None
    ) -> BacktestResult:
        job_id = job_id or str(uuid.uuid4())
        self._rng = random.Random(config.seed)

        self.logger.info(
            f"Starting backtest {job_id}: "
            f"{config.strategy_name} on {config.symbol} ({config.timeframe})"
        )

        try:
            # Warn if symbol not in known execution params (will use DEFAULT_EXECUTION)
            if config.symbol not in SYMBOL_EXECUTION:
                self.logger.warning(
                    f"Symbol '{config.symbol}' not in SYMBOL_EXECUTION — using default params. "
                    f"Known symbols: {list(SYMBOL_EXECUTION.keys())}"
                )

            # Load primary (M15) data
            df_m15, tf_int = await self._load_data(config)
            if df_m15 is None or len(df_m15) == 0:
                raise ValueError("No historical data available for M15")

            # Load MTF and optional runtime context data
            mtf_data = await self._load_mtf_data(config)
            basket_data = await self._load_basket_data(config)
            smt_data = await self._load_smt_data(config)

            # Initialize strategy
            strategy = StrategyFactory.create(
                strategy_name=config.strategy_name,
                symbol=config.symbol,
                timeframe=tf_int,
                parameters=config.parameters
            )
            if strategy is None:
                raise ValueError(f"Strategy not found: {config.strategy_name}")

            # Calculate indicators on M15
            indicators = await self._calculate_indicators(df_m15, config.strategy_name, tf_int)
            df_m15 = self._merge_indicators(df_m15, indicators)

            # Run simulation in a worker thread: this loop never awaits and would
            # freeze the API, the paper monitor and the live loop for its whole duration.
            trades = await asyncio.to_thread(
                in_simulation(lambda: asyncio.run(self._simulate_trading(
                    df_m15=df_m15,
                    mtf_data=mtf_data,
                    strategy=strategy,
                    indicators=indicators,
                    config=config,
                    timeframe_int=tf_int,
                    basket_data=basket_data,
                    smt_data=smt_data,
                )))
            )

            result = self._calculate_results(trades, config, job_id)

            self.logger.info(
                f"Backtest {job_id} completed: "
                f"{result.total_trades} trades, "
                f"{result.win_rate:.1f}% WR, "
                f"{result.total_return:.2f}% return, "
                f"spread cost: ${result.total_spread_cost:.2f}, "
                f"slippage cost: ${result.total_slippage_cost:.2f}"
            )

            return result

        except Exception as e:
            self.logger.error(f"Backtest {job_id} failed: {e}")
            import traceback
            self.logger.error(traceback.format_exc())
            raise

    async def _load_data(self, config: BacktestConfig) -> Tuple[Optional[pd.DataFrame], int]:
        start_date = datetime.strptime(config.start_date, "%Y-%m-%d")
        end_date = datetime.strptime(config.end_date, "%Y-%m-%d")

        df = await self.data_provider.get_data(
            symbol=config.symbol,
            timeframe=config.timeframe,
            start_date=start_date,
            end_date=end_date
        )
        timeframe_int = self.data_provider.get_timeframe_int(config.timeframe)
        return df, timeframe_int

    async def _load_mtf_data(self, config: BacktestConfig) -> Dict[str, Optional[pd.DataFrame]]:
        """Load MTF and optional runtime context data needed by strategies."""
        start_date = datetime.strptime(config.start_date, "%Y-%m-%d")
        end_date = datetime.strptime(config.end_date, "%Y-%m-%d")

        runtime_spec = StrategyFactory.get_runtime_spec(config.strategy_name)
        required_tfs = set(runtime_spec.get("timeframes", {}).values())

        loaded: Dict[str, Optional[pd.DataFrame]] = {}
        for tf_name in sorted(required_tfs):
            loaded[tf_name] = await self._load_context_dataframe(config, config.symbol, tf_name, start_date, end_date)

        return loaded

    async def _load_basket_data(self, config: BacktestConfig) -> Dict[str, pd.DataFrame]:
        runtime_spec = StrategyFactory.get_runtime_spec(config.strategy_name)
        basket_cfg = runtime_spec.get("basket")
        if not basket_cfg:
            return {}

        start_date = datetime.strptime(config.start_date, "%Y-%m-%d")
        end_date = datetime.strptime(config.end_date, "%Y-%m-%d")
        timeframe = basket_cfg["timeframe"]
        basket: Dict[str, pd.DataFrame] = {}

        for symbol in basket_cfg["symbols"]:
            if symbol == config.symbol:
                continue
            tf_df = await self._load_context_dataframe(config, symbol, timeframe, start_date, end_date)
            if isinstance(tf_df, pd.DataFrame) and len(tf_df) > 0:
                basket[symbol] = tf_df

        return basket

    async def _load_smt_data(self, config: BacktestConfig) -> Optional[pd.DataFrame]:
        runtime_spec = StrategyFactory.get_runtime_spec(config.strategy_name)
        smt_cfg = runtime_spec.get("smt")
        if not smt_cfg:
            return None

        smt_pair = StrategyFactory.get_smt_pair(config.strategy_name, config.symbol)
        if not smt_pair:
            return None

        start_date = datetime.strptime(config.start_date, "%Y-%m-%d")
        end_date = datetime.strptime(config.end_date, "%Y-%m-%d")
        return await self._load_context_dataframe(
            config,
            smt_pair,
            smt_cfg.get("timeframe", "H4"),
            start_date,
            end_date,
        )

    async def _load_context_dataframe(
        self,
        config: BacktestConfig,
        symbol: str,
        timeframe: str,
        start_date: datetime,
        end_date: datetime,
    ) -> Optional[pd.DataFrame]:
        cache = getattr(self, "_context_df_cache", None)
        if cache is None:
            cache = {}
            self._context_df_cache = cache

        cache_key = (symbol, timeframe, config.start_date, config.end_date, config.strategy_name)
        if cache_key in cache:
            return cache[cache_key]

        lookbacks = {
            "M5": timedelta(days=7),
            "M15": timedelta(days=14),
            "H1": timedelta(days=30),
            "H4": timedelta(days=60),
            "D1": timedelta(days=400),
        }
        # At least the bars live reads before the first day (H4: 60 days gave about 260 of 499), or every bar
        # until then is skipped by missing_runtime_inputs. Bars run 5 days of 7: x 1.4, plus holidays: x 1.5.
        minutes = {"M1": 1, "M5": 5, "M15": 15, "H1": 60, "H4": 240, "D1": 1440}.get(timeframe, 60)
        needed = timedelta(minutes=minutes * StrategyFactory.get_runtime_bar_count(timeframe) * 1.5 * 1.4)
        tf_start = start_date - max(lookbacks.get(timeframe, timedelta(days=30)), needed)

        try:
            tf_df = await self.data_provider.get_data(
                symbol=symbol,
                timeframe=timeframe,
                start_date=tf_start,
                end_date=end_date,
            )
            if isinstance(tf_df, pd.DataFrame):
                self.logger.info(f"{timeframe} data loaded for {symbol}: {len(tf_df)} bars")
            else:
                self.logger.info(f"{timeframe} data loaded for {symbol}: 0 bars")
        except Exception as e:
            tf_df = None
            self.logger.warning(f"Could not load {timeframe} data for {symbol}: {e}")

        if isinstance(tf_df, pd.DataFrame) and len(tf_df) > 20:
            try:
                context_tf_int = self.data_provider.get_timeframe_int(timeframe)
                tf_indicators = await self._calculate_indicators(tf_df, config.strategy_name, context_tf_int)
                tf_df = self._merge_indicators(tf_df, tf_indicators)
            except Exception as e:
                self.logger.debug(f"Indicator merge failed for {symbol} {timeframe}: {e}")

        cache[cache_key] = tf_df
        return tf_df

    async def _calculate_indicators(
        self,
        df: pd.DataFrame,
        strategy_name: str,
        timeframe: int
    ) -> Dict[str, Any]:
        """
        Calculate indicators directly on the DataFrame.
        Mirrors the live engine logic in live_trading_engine._get_market_data().
        """
        indicators = {}
        try:
            # Moving averages
            df['sma_20'] = df['close'].rolling(20).mean()
            df['sma_50'] = df['close'].rolling(50).mean()
            df['ma'] = df['sma_20']
            df['ma_fast'] = df['sma_20']
            df['ma_slow'] = df['sma_50']

            # RSI (14)
            delta = df['close'].diff()
            gain = delta.where(delta > 0, 0.0).ewm(com=13, adjust=False).mean()  # same RSI as live
            loss = (-delta.where(delta < 0, 0.0)).ewm(com=13, adjust=False).mean()
            rs = gain / loss.replace(0, 1e-10)
            df['rsi'] = 100 - (100 / (1 + rs))

            # ATR (14)
            high_low = df['high'] - df['low']
            high_close = (df['high'] - df['close'].shift()).abs()
            low_close = (df['low'] - df['close'].shift()).abs()
            true_range = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
            df['atr'] = true_range.rolling(14).mean()

            # Build indicators dict from last values
            indicators = {
                'sma_20': df['sma_20'].iloc[-1] if pd.notna(df['sma_20'].iloc[-1]) else None,
                'sma_50': df['sma_50'].iloc[-1] if pd.notna(df['sma_50'].iloc[-1]) else None,
                'rsi': df['rsi'].iloc[-1] if pd.notna(df['rsi'].iloc[-1]) else None,
                'atr': df['atr'].iloc[-1] if pd.notna(df['atr'].iloc[-1]) else None,
            }

        except Exception as e:
            self.logger.warning(f"Error calculating indicators: {e}")

        return indicators

    def _merge_indicators(
        self,
        df: pd.DataFrame,
        indicators: Dict[str, Any]
    ) -> pd.DataFrame:
        """Indicators are already merged into df during _calculate_indicators."""
        return df

    # ═══════════════════════════════════════════════════════════════════════
    # REALISTIC EXECUTION SIMULATION
    # ═══════════════════════════════════════════════════════════════════════

    def _get_execution_params(self, symbol: str) -> Dict[str, float]:
        return SYMBOL_EXECUTION.get(symbol, DEFAULT_EXECUTION)

    def _apply_spread(self, price: float, direction: str, symbol: str,
                      enable: bool) -> Tuple[float, float]:
        """Bars are MT5 Bid prices (2026-11-29): a buy, to open or to close, fills at the Ask, Bid plus the
        spread; a sell at the Bid itself. Returns (adjusted_price, spread_cost_per_lot)."""
        if not enable:
            return price, 0.0
        params = self._get_execution_params(symbol)
        if direction == "buy":
            return price + params["spread_pips"] * params["pip_size"], params["spread_pips"] * params["pip_value_per_lot"]
        return price, 0.0

    def _apply_slippage(self, price: float, direction: str, symbol: str,
                        mode: str) -> Tuple[float, float]:
        """Apply slippage. Always unfavorable. Returns (adjusted_price, slippage_cost_per_lot)."""
        if mode == "none":
            return price, 0.0
        params = self._get_execution_params(symbol)
        max_slip = params["slippage_pips"] * params["pip_size"]

        if mode == "worst_case":
            slip = max_slip
        else:  # random
            slip = self._rng.uniform(0, max_slip)

        # Slippage is always unfavorable
        if direction == "buy":
            return price + slip, slip / params["pip_size"] * params["pip_value_per_lot"]
        else:
            return price - slip, slip / params["pip_size"] * params["pip_value_per_lot"]

    def _check_intrabar_hit(self, position: Dict, bar: pd.Series) -> Optional[str]:
        """
        Check if SL or TP was hit within the bar using High/Low.
        Returns 'stop_loss', 'take_profit', or None.

        For realistic simulation, if both SL and TP could be hit in the same bar,
        we assume the WORST case (SL hit first).
        """
        pos_type = position["type"]
        sl = position["stop_loss"]
        tp = position["take_profit"]
        ask_shift = position.get("ask_shift", 0.0)   # bars are Bid: a sell is watched on the Ask
        bar_high = float(bar["high"]) + ask_shift
        bar_low = float(bar["low"]) + ask_shift

        sl_hit = False
        tp_hit = False

        if pos_type == "buy":
            sl_hit = bar_low <= sl
            tp_hit = bar_high >= tp
        else:  # sell
            sl_hit = bar_high >= sl
            tp_hit = bar_low <= tp

        if sl_hit and tp_hit:
            # Both hit — assume worst case (SL first)
            return "stop_loss"
        elif sl_hit:
            return "stop_loss"
        elif tp_hit:
            return "take_profit"
        return None

    # ═══════════════════════════════════════════════════════════════════════
    # MAIN SIMULATION LOOP
    # ═══════════════════════════════════════════════════════════════════════

    async def _simulate_trading(
        self,
        df_m15: pd.DataFrame,
        mtf_data: Dict[str, Optional[pd.DataFrame]],
        strategy,
        indicators: Dict[str, Any],
        config: BacktestConfig,
        timeframe_int: int,
        basket_data: Optional[Dict[str, pd.DataFrame]] = None,
        smt_data: Optional[pd.DataFrame] = None,
    ) -> List[Trade]:
        trades: List[Trade] = []
        capital = config.initial_capital
        position = None

        min_period = self._calculate_min_period(indicators)

        timeframes_for_slice = ["H4", "H1", "M5", "D1"]
        tf_positions: Dict[str, int] = {tf: 0 for tf in timeframes_for_slice}
        tf_indexes: Dict[str, Any] = {}
        tf_lengths: Dict[str, int] = {}
        for tf_name in timeframes_for_slice:
            tf_df = mtf_data.get(tf_name)
            if isinstance(tf_df, pd.DataFrame) and len(tf_df) > 0:
                tf_indexes[tf_name] = tf_df.index
                tf_lengths[tf_name] = len(tf_df)

        self.logger.debug(
            f"Simulating: {len(df_m15)} bars, start={min_period}"
        )

        last_sim_date = last_utc_day = None
        last_entry = None   # (signal bar, direction) of the last trade opened: live's 15-min duplicate rule
        day_start = server_day_start = utc_day_start = min_period
        # No clearing at each day any more: the keys carry the day, as in live (one clear per run).
        StrategyFactory.reset_strategy_daily_state()

        def ask(j: int):
            """The strategy's signal at the close of bar j and the frames it read, or None where live does not ask."""
            bar_indicators = {}
            for col in ["atr", "rsi", "sma_20", "sma_50"]:
                if col in df_m15.columns and pd.notna(df_m15[col].iloc[j]):
                    bar_indicators[col] = float(df_m15[col].iloc[j])
            bar_j = df_m15.iloc[j]
            time_j = bar_j["time"] if "time" in bar_j.index else bar_j.name
            # bar j's own UTC day as the strategies' date.today(), also when asked late (exit replay)
            set_simulated_today(utc_day(time_j) if hasattr(time_j, "date") else None)
            kwargs = self._build_runtime_kwargs(
                config=config,
                current_time=time_j,
                mtf_data=mtf_data,
                tf_positions=tf_positions,
                tf_indexes=tf_indexes,
                tf_lengths=tf_lengths,
                basket_data=basket_data or {},
                smt_data=smt_data,
            )
            # Same rule as live, paper and the validation: no analysis without the bars live reads.
            if StrategyFactory.missing_runtime_inputs(config.strategy_name, strategy.symbol, kwargs):
                return None
            try:
                return strategy.analyze(df=df_m15.iloc[:j + 1], symbol=strategy.symbol, index=j,
                                        indicators=bar_indicators, **kwargs), kwargs
            except Exception as e:
                self.logger.debug(f"analyze() error at bar {j}: {e}")
                return None

        for i in range(min_period, len(df_m15)):
            current_bar = df_m15.iloc[i]
            current_price = float(current_bar["close"])
            current_time = current_bar["time"] if "time" in current_bar.index else (
                current_bar.name if hasattr(current_bar, "name") else datetime.now(timezone.utc)
            )

            sim_date = current_time.date() if hasattr(current_time, "date") else None
            day_utc = utc_day(current_time) if sim_date is not None else None   # ask() sets the strategies' today
            if sim_date != last_sim_date:
                last_sim_date, server_day_start = sim_date, i
            if day_utc != last_utc_day:
                last_utc_day, utc_day_start = day_utc, i
            # Caps keyed on the bar's (server) day or on date.today()'s UTC day: both days' bars count.
            day_start = min(server_day_start, utc_day_start)

            # An entry delayed beyond the next bar must not be stopped before it exists.
            if position is not None and i >= position["active_from"]:
                exit_result = self._check_exit_realistic(
                    position=position,
                    current_bar=current_bar,
                    current_time=current_time,
                    config=config,
                )
                if exit_result:
                    trade, pnl = exit_result
                    trades.append(trade)
                    capital += pnl
                    if capital <= 0:
                        self.logger.warning(f"Account blown at bar {i}: simulation stopped")
                        break
                    # As live (2026-11-29): the strategy is asked at every closed bar, in a position too, and the
                    # refusals come after it, so a daily cap counts the signals given while the position was open.
                    # Only the exit day's count can still matter: those bars are asked now, in order (see the
                    # validator, which gives the same trades as asking every bar).
                    for j in range(max(position["signal_bar"] + 1, day_start), i):
                        ask(j)
                    position = None
                    # No skip: the broker closed it inside the bar, live analyses this bar flat at its close.
                else:
                    continue
            elif position is not None:
                continue

            asked = ask(i)
            if asked is None:
                continue
            signal_result, kwargs = asked

            signal_value = getattr(signal_result.signal, "value", str(signal_result.signal)).upper()
            if signal_value == "HOLD":
                continue

            # Live refuses it before any order: BaseStrategy.validate_signal, confidence below 40.
            if signal_result.confidence < 40:
                continue

            if signal_result.stop_loss is None or signal_result.take_profit is None:
                continue

            direction = "buy" if signal_value == "BUY" else "sell"
            # Live's SignalValidator: same side under 900 s after an order, i.e. at the next bar's analysis.
            if last_entry == (i - 1, direction):
                continue

            # FTMO gap trading (live's risk manager, at the bar's close): no new trade two hours or less before a closure.
            if hasattr(current_time, "weekday") and pre_close_block(config.symbol, current_time + timedelta(minutes=15)):
                continue

            exec_bar_index, exec_time, exec_price = self._get_execution_bar(df_m15, i, config)
            if exec_bar_index is None:
                continue

            if not self._is_signal_geometry_valid(signal_result, exec_price, direction, config.symbol):
                continue
            # Audit P3: the validator, paper and live refuse it too (stop measured from the open, before the spread).
            if cost_share_of_stop(config.symbol, exec_price, signal_result.stop_loss,
                                  pd.Timestamp(exec_time).hour) > MAX_COST_SHARE_OF_STOP:
                continue

            position = self._open_position_realistic(
                signal=signal_result,
                execution_price=exec_price,
                current_time=exec_time,
                capital=capital,
                risk_per_trade=config.risk_per_trade,
                symbol=config.symbol,
                config=config,
                df_h4=kwargs.get("df_h4"),
            )
            if position is None:
                continue
            position["active_from"] = exec_bar_index
            position["signal_bar"] = i
            last_entry = (i, direction)

        if position is not None:
            final_bar = df_m15.iloc[-1]
            final_price = float(final_bar["close"])
            final_time = final_bar["time"] if "time" in final_bar.index else (
                final_bar.name if hasattr(final_bar, "name") else datetime.now(timezone.utc)
            )
            trade, pnl = self._close_position_realistic(
                position, final_price, final_time, "end_of_period", config
            )
            trades.append(trade)
            capital += pnl

        return trades

    def _build_runtime_kwargs(
        self,
        config: BacktestConfig,
        current_time,
        mtf_data: Dict[str, Optional[pd.DataFrame]],
        tf_positions: Dict[str, int],
        tf_indexes: Dict[str, Any],
        tf_lengths: Dict[str, int],
        basket_data: Dict[str, pd.DataFrame],
        smt_data: Optional[pd.DataFrame] = None,
    ) -> Dict[str, Any]:
        kwargs: Dict[str, Any] = {"current_time": current_time}
        runtime_spec = StrategyFactory.get_runtime_spec(config.strategy_name)
        # The signal is known at the close of the primary bar: like live, the other timeframes
        # are read up to that close. current_time stays the bar's stamp, as live passes it.
        closed_at = current_time + _TF_BAR_DURATION.get(config.timeframe, timedelta(hours=1))  # unknown names load H1

        for kwarg_name, tf_name in runtime_spec.get("timeframes", {}).items():
            tf_slice = self._slice_timeframe_until(
                mtf_data.get(tf_name), tf_name, closed_at, tf_positions, tf_indexes, tf_lengths
            )
            if tf_slice is not None and len(tf_slice) > 0:
                kwargs[kwarg_name] = tf_slice

        basket_cfg = runtime_spec.get("basket")
        if basket_cfg and basket_data:
            # Same anti look-ahead rule as _slice_timeframe_until (B1):
            # exclude the basket bar that is still forming at current_time.
            basket_duration = _TF_BAR_DURATION.get(basket_cfg.get("timeframe", ""))
            sliced_basket: Dict[str, pd.DataFrame] = {}
            for symbol, df in basket_data.items():
                if not isinstance(df, pd.DataFrame) or len(df) == 0:
                    continue
                if basket_duration is not None:
                    sliced = df.loc[df.index + basket_duration <= closed_at]
                else:
                    sliced = df.loc[df.index <= closed_at]
                sliced = sliced.iloc[-(StrategyFactory.get_runtime_bar_count(basket_cfg.get("timeframe", "")) - 1):]
                if len(sliced) > 0:
                    sliced_basket[symbol] = sliced
            if sliced_basket:
                kwargs[basket_cfg["kwarg"]] = sliced_basket

        smt_cfg = runtime_spec.get("smt")
        if smt_cfg and isinstance(smt_data, pd.DataFrame) and len(smt_data) > 0:
            tf_name = smt_cfg.get("timeframe", "H4")
            tf_slice = self._slice_timeframe_until(
                smt_data, tf_name, closed_at, tf_positions, tf_indexes, tf_lengths
            )
            if tf_slice is not None and len(tf_slice) > 0:
                kwargs[smt_cfg.get("kwarg", "df_smt")] = tf_slice

        if runtime_spec.get("requires_news_events"):
            kwargs.setdefault("news_events", [])

        if runtime_spec.get("requires_last_rebalance_date"):
            kwargs.setdefault("last_rebalance_date", None)

        return kwargs

    def _slice_timeframe_until(
        self,
        tf_df: Optional[pd.DataFrame],
        tf_name: str,
        current_time,
        tf_positions: Dict[str, int],
        tf_indexes: Dict[str, Any],
        tf_lengths: Dict[str, int],
    ) -> Optional[pd.DataFrame]:
        if not isinstance(tf_df, pd.DataFrame) or tf_name not in tf_indexes:
            return tf_df

        pos = tf_positions.get(tf_name, 0)
        idx = tf_indexes[tf_name]
        length = tf_lengths[tf_name]
        bar_duration = _TF_BAR_DURATION.get(tf_name)

        if bar_duration is not None:
            # Only include bars fully CLOSED at current_time (anti look-ahead B1):
            # a TF bar timestamped at its open is still forming until open+duration,
            # and its close is future data.
            while pos < length and idx[pos] + bar_duration <= current_time:
                pos += 1
        else:
            while pos < length and idx[pos] <= current_time:
                pos += 1

        tf_positions[tf_name] = pos
        # Live's last closed bars only, as the validator (_slice_named_dataframe_until).
        return tf_df.iloc[max(0, pos - (StrategyFactory.get_runtime_bar_count(tf_name) - 1)):pos]

    def _get_execution_bar(self, df_m15: pd.DataFrame, i: int, config: BacktestConfig):
        # Anti look-ahead (B2): a signal computed at the close of bar i cannot be
        # filled at that same close — the earliest attainable price is the OPEN of
        # the next bar. execution_delay_bars is therefore clamped to >= 1 and the
        # fill price is the execution bar's open (not its close).
        exec_bar = i + max(config.execution_delay_bars, 1)
        if exec_bar >= len(df_m15):
            return None, None, None
        bar = df_m15.iloc[exec_bar]
        exec_time = bar["time"] if "time" in bar.index else (bar.name if hasattr(bar, "name") else datetime.now(timezone.utc))
        exec_price = float(bar["open"]) if "open" in bar.index else float(bar["close"])
        return exec_bar, exec_time, exec_price

    def _is_signal_geometry_valid(self, signal, execution_price: float, direction: str, symbol: str) -> bool:
        if signal.stop_loss is None or signal.take_profit is None:
            return False

        if direction == "buy":
            if signal.stop_loss >= execution_price or signal.take_profit <= execution_price:
                return False
        else:
            if signal.stop_loss <= execution_price or signal.take_profit >= execution_price:
                return False

        params = self._get_execution_params(symbol)
        min_sl_distance = 2 * params["pip_size"]
        sl_dist = abs(execution_price - signal.stop_loss)
        return sl_dist >= min_sl_distance

    def _calculate_min_period(self, indicators: Dict[str, Any]) -> int:
        min_period = 50
        for key, value in indicators.items():
            if value is not None and hasattr(value, '__len__') and not isinstance(value, (str, dict, list)):
                try:
                    first_valid = next(
                        (i for i, v in enumerate(value) if not np.isnan(v)),
                        None
                    )
                    if first_valid is not None:
                        min_period = max(min_period, first_valid + 1)
                except (TypeError, StopIteration):
                    pass
        return min_period

    def _open_position_realistic(
        self, signal, execution_price: float, current_time,
        capital: float, risk_per_trade: float, symbol: str,
        config: BacktestConfig, df_h4: Optional[pd.DataFrame] = None
    ) -> Optional[Dict[str, Any]]:
        """Open position with spread + slippage applied. None when live would refuse the size."""
        direction = signal.signal.value.lower()

        # Apply spread
        entry_price, spread_cost = self._apply_spread(
            execution_price, direction, symbol, config.enable_spread
        )
        # Apply slippage
        entry_price, slippage_cost = self._apply_slippage(
            entry_price, direction, symbol,
            config.slippage_mode if config.enable_slippage else "none"
        )

        # Same rule as trading/risk_manager.py: 1 % at most, 0.5 % once below the starting capital, on the
        # initial capital and never on the gains.
        params = self._get_execution_params(symbol)
        risk_pct = min(risk_per_trade, M15_MAX_RISK_PCT)
        if capital < config.initial_capital:
            risk_pct = min(risk_pct, M15_RISK_DRAWDOWN_PCT)
        risk_amount = min(capital, config.initial_capital) * (risk_pct / 100.0)
        lot_size = live_lots(symbol, entry_price, signal.stop_loss, risk_amount,
                             params["pip_value_per_lot"] / params["pip_size"], df_h4)
        if lot_size <= 0:
            return None

        position = {
            "type": direction,
            "entry_price": entry_price,
            "entry_time": current_time,
            "lot_size": lot_size,
            "stop_loss": signal.stop_loss,
            "take_profit": signal.take_profit,
            "risk_amount": risk_amount,
            "symbol": symbol,
            "spread_cost": spread_cost * lot_size,
            "slippage_cost": slippage_cost * lot_size,
            "ask_shift": (params["spread_pips"] * params["pip_size"]
                          if direction == "sell" and config.enable_spread else 0.0),   # a sell's levels are Ask
        }

        self.logger.debug(
            f"Open {direction}: {entry_price:.5f}, "
            f"SL: {signal.stop_loss:.5f}, TP: {signal.take_profit:.5f}, "
            f"Lot: {lot_size:.2f}, Spread: ${spread_cost * lot_size:.2f}"
        )

        return position

    def _check_exit_realistic(
        self, position: Dict, current_bar: pd.Series,
        current_time, config: BacktestConfig
    ) -> Optional[Tuple[Trade, float]]:
        """Check exit using intra-bar high/low for realistic SL/TP detection."""
        hit = self._check_intrabar_hit(position, current_bar)

        if hit == "stop_loss":
            # A stop is a market order: a gap through it fills at the open, not at the stop.
            # A sell's levels are Ask prices: passed as Bid, the close (a buy) adds the spread back.
            bar_open = float(current_bar["open"])
            sl = position["stop_loss"] - position.get("ask_shift", 0.0)
            fill = min(bar_open, sl) if position["type"] == "buy" else max(bar_open, sl)
            return self._close_position_realistic(
                position, fill, current_time, "stop_loss", config
            )
        elif hit == "take_profit":
            return self._close_position_realistic(
                position, position["take_profit"] - position.get("ask_shift", 0.0), current_time, "take_profit", config
            )

        return None

    def _close_position_realistic(
        self, position: Dict, exit_price: float, exit_time,
        exit_reason: str, config: BacktestConfig
    ) -> Tuple[Trade, float]:
        """Close with spread and slippage on exit too."""
        symbol = position["symbol"]
        direction = position["type"]

        # Exit spread + slippage (opposite direction)
        close_dir = "sell" if direction == "buy" else "buy"
        adj_exit, exit_spread = self._apply_spread(
            exit_price, close_dir, symbol, config.enable_spread
        )
        adj_exit, exit_slip = self._apply_slippage(
            adj_exit, close_dir, symbol,
            config.slippage_mode if config.enable_slippage else "none"
        )

        params = self._get_execution_params(symbol)
        pip_value = params["pip_size"]
        pip_value_per_lot = params["pip_value_per_lot"]

        if direction == "buy":
            price_diff = adj_exit - position["entry_price"]
        else:
            price_diff = position["entry_price"] - adj_exit

        pips = price_diff / pip_value
        pnl = pips * position["lot_size"] * pip_value_per_lot
        commission = (commission_per_lot(symbol, position["entry_price"]) * position["lot_size"]
                      if config.enable_commission else 0.0)
        pnl -= commission
        swap = swap_amount(
            symbol, direction, position["lot_size"], position["entry_time"], exit_time, position["entry_price"]
        ) if config.enable_swap else 0.0
        pnl += swap
        return_pct = (pnl / position["risk_amount"]) * 100 if position["risk_amount"] > 0 else 0

        total_spread = position.get("spread_cost", 0) + exit_spread * position["lot_size"]
        total_slip = position.get("slippage_cost", 0) + exit_slip * position["lot_size"]

        trade = Trade(
            entry_time=position["entry_time"].isoformat() if hasattr(position["entry_time"], "isoformat") else str(position["entry_time"]),
            exit_time=exit_time.isoformat() if hasattr(exit_time, "isoformat") else str(exit_time),
            entry_price=float(position["entry_price"]),
            exit_price=float(adj_exit),
            lot_size=float(position["lot_size"]),
            pnl=float(pnl),
            return_pct=float(return_pct),
            exit_reason=exit_reason,
            signal_type=direction,
            spread_cost=float(total_spread),
            slippage_cost=float(total_slip),
            commission_cost=float(commission),
            swap=float(swap),
        )

        self.logger.debug(
            f"Close {direction}: {adj_exit:.5f}, "
            f"PnL: {pnl:.2f} ({return_pct:.1f}%), Reason: {exit_reason}, "
            f"Spread: ${total_spread:.2f}, Slip: ${total_slip:.2f}"
        )

        return trade, pnl

    def _calculate_results(
        self, trades: List[Trade], config: BacktestConfig, job_id: str
    ) -> BacktestResult:
        years = (
            datetime.strptime(config.end_date, "%Y-%m-%d") - datetime.strptime(config.start_date, "%Y-%m-%d")
        ).days / 365.25
        metrics_calculator = BacktestMetrics(
            trades=trades,
            initial_capital=config.initial_capital,
            period_years=years,
        )
        metrics = metrics_calculator.calculate()

        total_spread = sum(t.spread_cost for t in trades)
        total_slip = sum(t.slippage_cost for t in trades)

        result = BacktestResult(
            id=str(uuid.uuid4()),
            job_id=job_id,
            strategy_name=config.strategy_name,
            symbol=config.symbol,
            timeframe=config.timeframe,
            initial_capital=config.initial_capital,
            final_capital=metrics["final_capital"],
            total_trades=metrics["total_trades"],
            winning_trades=metrics["winning_trades"],
            losing_trades=metrics["losing_trades"],
            win_rate=metrics["win_rate"],
            profit_factor=metrics["profit_factor"],
            max_drawdown=metrics["max_drawdown"],
            sharpe_ratio=metrics["sharpe_ratio"],
            total_return=metrics["total_return"],
            trades=[t.to_dict() for t in trades[:200]],
            created_at=datetime.now(timezone.utc).isoformat(),
            total_spread_cost=round(total_spread, 2),
            total_slippage_cost=round(total_slip, 2),
            total_commission_cost=round(sum(t.commission_cost for t in trades), 2),
            total_swap=round(sum(t.swap for t in trades), 2),
        )

        return result

"""
Live trading engine orchestrator.
Manages strategy execution, signal generation, and trade execution.
Includes economic-calendar news filter and adaptive money management.

FIX 3: Volatility Regime Filter — passes H4 data to risk_manager for
       adaptive position sizing based on ATR volatility regime.
"""
from typing import List, Dict, Any, Optional, Set
from datetime import datetime, timezone
import asyncio
import aiohttp
import sys, os
import math

import pandas as pd

from config.logging_config import get_logger
from config.ftmo_rules import server_time
from config.settings import get_settings
from strategies.strategy_factory import StrategyFactory
from strategies.base_strategy import Signal, BaseStrategy
from mt5.connection_manager import get_mt5_connection, MT5ConnectionManager
from mt5.order_executor import MT5OrderExecutor
from mt5.position_manager import PositionManager, PositionsUnavailableError
from database.repositories import SignalRepository, TradeRepository
from .signal_validator import SignalValidator
from .risk_manager import RiskManager
from .trade_executor import TradeExecutor

# ── Import closed trade logger ────────────────────────────────────────
try:
    import importlib.util as _ct_ilu
    _ct_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "closed_trade_logger.py")
    _ct_spec = _ct_ilu.spec_from_file_location("closed_trade_logger", _ct_path)
    _ct_mod = _ct_ilu.module_from_spec(_ct_spec)
    _ct_spec.loader.exec_module(_ct_mod)
    ClosedTradeLogger = _ct_mod.ClosedTradeLogger
    closed_trade_logger = _ct_mod.closed_trade_logger
    _HAS_CLOSED_TRADE_LOGGER = True
except Exception as _ct_err:
    _HAS_CLOSED_TRADE_LOGGER = False
    closed_trade_logger = None

# ── Import post-trade notifier (Prompt 1) ────────────────────────────
try:
    import importlib.util as _ptn_ilu
    _ptn_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "post_trade_notifier.py")
    _ptn_spec = _ptn_ilu.spec_from_file_location("post_trade_notifier", _ptn_path)
    _ptn_mod  = _ptn_ilu.module_from_spec(_ptn_spec)
    _ptn_spec.loader.exec_module(_ptn_mod)
    _post_trade_send = _ptn_mod.send_detailed_analysis
    _HAS_POST_TRADE_NOTIFIER = True
except Exception as _ptn_err:
    _HAS_POST_TRADE_NOTIFIER = False
    _post_trade_send = None

# ── Import AI analysis scheduler (Prompt 2) ──────────────────────────
try:
    import importlib.util as _ais_ilu
    _ais_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "ai_analysis_scheduler.py")
    _ais_spec = _ais_ilu.spec_from_file_location("ai_analysis_scheduler", _ais_path)
    _ais_mod  = _ais_ilu.module_from_spec(_ais_spec)
    _ais_spec.loader.exec_module(_ais_mod)
    _ai_scheduler = _ais_mod.ai_analysis_scheduler
    _HAS_AI_SCHEDULER = True
except Exception as _ais_err:
    _HAS_AI_SCHEDULER = False
    _ai_scheduler = None

# ── Import economic calendar (mitnick- prefixed file) ─────────────────
# The file lives at backend/mitnick-economic_calendar.py (not a package)
try:
    import importlib.util as _ilu
    _ec_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "mitnick-economic_calendar.py")
    _spec = _ilu.spec_from_file_location("mitnick_economic_calendar", _ec_path)
    _ec_mod = _ilu.module_from_spec(_spec)
    _spec.loader.exec_module(_ec_mod)
    EconomicCalendar = _ec_mod.EconomicCalendar
    _HAS_ECONOMIC_CALENDAR = True
except Exception as _ec_err:
    _HAS_ECONOMIC_CALENDAR = False

logger = get_logger("live_trading_engine")

class LiveTradingEngine:
    """
    Orchestrates live trading operations.
    
    Responsibilities:
    - Manage active strategies
    - Generate signals periodically
    - Validate signals
    - Execute trades
    - Monitor positions
    """
    
    def __init__(
        self,
        mt5_connection: MT5ConnectionManager,
        signal_repo: Optional[SignalRepository] = None,
        trade_repo: Optional[TradeRepository] = None,
        position_repo: Optional = None,
        validation_repo: Optional = None,
    ):
        """
        Initialize live trading engine.
        
        Args:
            mt5_connection: MT5 connection manager
            signal_repo: Signal repository for logging
            trade_repo: Trade repository for logging
            position_repo: Position repository for checking existing positions
        """
        self.mt5_conn = mt5_connection
        self._last_analyzed_bar: Dict[Any, Any] = {}
        self.signal_repo = signal_repo
        self.trade_repo = trade_repo
        self.position_repo = position_repo
        self.validation_repo = validation_repo
        self.settings = get_settings()
        
        # Components
        self.order_executor = MT5OrderExecutor(mt5_connection)
        self.position_manager = PositionManager(mt5_connection)
        self.signal_validator = SignalValidator()
        self.risk_manager = RiskManager(mt5_connection)
        self.trade_executor = TradeExecutor(
            order_executor=self.order_executor,
            position_manager=self.position_manager,
            signal_repo=signal_repo,
            trade_repo=trade_repo,
            risk_manager=self.risk_manager
        )
        
        # Economic calendar (news filter)
        self.economic_calendar = None
        if _HAS_ECONOMIC_CALENDAR:
            try:
                self.economic_calendar = EconomicCalendar()
                logger.info("📅 Economic calendar loaded — news filter active (±15 min high-impact)")
            except Exception as e:
                logger.warning(f"Economic calendar init failed: {e}")
        else:
            logger.warning("⚠️ Economic calendar module not available — news filter disabled")

        # State
        self._is_running: bool = False
        self._active_strategies: Dict[str, List[BaseStrategy]] = {}  # {symbol: [strategies]}
        self._trading_task: Optional[asyncio.Task] = None
        self._last_signal_time: Dict[str, datetime] = {}  # {symbol: last_time}
        self._processed_signals: Set[str] = set()  # Signal deduplication
        self._last_status_message: Optional[str] = None
        self._ftmo_halt_reason: Optional[str] = None
        
        # ── Track open positions for closed-trade detection ──────────────
        # {ticket: {symbol, action, entry_price, sl, tp, volume, strategy,
        #           signal_metadata, signal_reasons, open_time, ...}}
        self._tracked_positions: Dict[int, Dict[str, Any]] = {}
        
        # Configuration
        self.check_interval = 60  # Check for signals every 60 seconds
        self.signal_cooldown = 300  # 5 minutes cooldown between signals per symbol
        self._momentum_rebalanced: Dict[str, str] = {}  # {symbol: last rebalance month}

    @property
    def is_running(self) -> bool:
        return self._is_running

    async def start(
        self,
        strategies: List[str],
        symbols: List[str],
        risk_per_trade: float = 0.5
    ) -> bool:
        """
        Start live trading.
        
        Args:
            strategies: List of strategy names to activate
            symbols: List of symbols to trade
            risk_per_trade: Risk percentage per trade
            
        Returns:
            True if started successfully
        """
        if self._is_running:
            logger.warning("Live trading is already running")
            return False

        self._last_status_message = None

        # Check MT5 connection — try to reconnect once in case bridge
        # started after the backend (e.g. app boot order on Docker Compose)
        if not self.mt5_conn.is_connected:
            logger.info("MT5 not connected at start — attempting reconnect…")
            try:
                await self.mt5_conn.initialize()
            except Exception as e:
                self._last_status_message = f"MT5 reconnect failed: {e}"
                logger.error(self._last_status_message)
                raise RuntimeError(self._last_status_message) from e

            if not self.mt5_conn.is_connected:
                self._last_status_message = "MT5 reconnect failed: not connected after initialize()"
                logger.error(self._last_status_message)
                raise RuntimeError(self._last_status_message)

        try:
            # Guard: if registry is empty, try to re-import (handles rare
            # import-order races where strategies/__init__.py ran before
            # the decorator registrations completed)
            if not StrategyFactory._strategy_registry:
                logger.warning("Strategy registry is empty — forcing reimport of implementations")
                try:
                    import importlib, strategies.implementations as _si
                    importlib.reload(_si)
                except Exception as _rei:
                    logger.error(f"Strategy reimport failed: {_rei}")

            registered = list(StrategyFactory._strategy_registry.keys())
            logger.info(f"Registry has {len(registered)} strategies: {registered}")

            disabled = {s.strip() for s in self.settings.live_disabled_strategies.split(",") if s.strip()}

            # Initialize strategies for each symbol
            for symbol in symbols:
                symbol_strategies = []

                for strategy_name in strategies:
                    if StrategyFactory.resolve_name(strategy_name) in disabled:
                        logger.warning(f"⛔ {strategy_name} is in LIVE_DISABLED_STRATEGIES: not activated")
                        continue
                    strategy = StrategyFactory.create(
                        strategy_name=strategy_name,
                        symbol=symbol,
                        timeframe=15,  # M15 default (most strategies use M15)
                        parameters={"risk_per_trade": risk_per_trade}
                    )

                    if strategy:
                        symbol_strategies.append(strategy)
                        logger.info(f"✅ Activated {strategy_name} for {symbol}")
                    else:
                        logger.warning(f"⚠️ Failed to create {strategy_name} for {symbol}")

                if symbol_strategies:
                    self._active_strategies[symbol] = symbol_strategies

            if not self._active_strategies:
                unknown = [s for s in strategies if s not in StrategyFactory._strategy_registry
                           and s not in StrategyFactory._ALIASES]
                if unknown:
                    raise RuntimeError(
                        f"Unknown strategy names: {unknown}. "
                        f"Registered: {list(StrategyFactory._strategy_registry.keys())}"
                    )
                raise RuntimeError(
                    f"All strategy instances failed to create for symbols={symbols}. "
                    f"Requested: {strategies}. "
                    f"Registered: {list(StrategyFactory._strategy_registry.keys())}"
                )
            
            # Update risk manager
            self.risk_manager.set_risk_per_trade(risk_per_trade)
            
            # The Start button is the switch for orders: demo accounts only, the bridge checks.
            if not await self._set_order_arming(True):
                raise RuntimeError(self._last_status_message or "Order arming refused")

            # Start trading loop
            self._is_running = True
            self._trading_task = asyncio.create_task(self._trading_loop())
            
            logger.info(
                f"🚀 Live trading started: {len(strategies)} strategies, "
                f"{len(symbols)} symbols, risk 1% (0.5% in drawdown)"
            )
            
            return True

        except RuntimeError:
            self._is_running = False
            raise
        except Exception as e:
            logger.error(f"Failed to start live trading: {e}")
            self._is_running = False
            raise RuntimeError(f"Failed to start live trading: {e}") from e
    
    async def stop(self, close_positions: bool = False) -> None:
        """
        Stop live trading.
        
        Args:
            close_positions: Whether to close all open positions
        """
        if not self._is_running:
            logger.warning("Live trading is not running")
            return
        
        logger.info("🛑 Stopping live trading...")
        
        # Stop trading loop
        self._is_running = False
        
        if self._trading_task:
            self._trading_task.cancel()
            try:
                await self._trading_task
            except asyncio.CancelledError:
                pass
        
        # Close positions if requested
        if close_positions:
            await self._close_all_positions()

        await self._set_order_arming(False)

        # Clear state
        self._active_strategies.clear()
        self._last_signal_time.clear()
        self._processed_signals.clear()
        self._momentum_rebalanced = {}

        self._last_status_message = "Live trading stopped"

        logger.info("✅ Live trading stopped")

    def _demo_trades_unvalidated(self) -> bool:
        """Owner's decision 2026-11-05: a demo account may trade strategies that failed validation.

        Under DRY_RUN, armed means the bridge found a demo account, and it checks again on every
        order. With DRY_RUN=false real orders are possible, so the validation gate stays.
        """
        return self.settings.dry_run and self.order_executor.armed

    async def _set_order_arming(self, armed: bool) -> bool:
        """Allow or forbid orders for this run. False if arming was refused."""
        if not self.mt5_conn.is_bridge_mode:
            # No bridge to check the account type: orders stay under DRY_RUN alone.
            self.order_executor.armed = False
            return not armed or not self.settings.dry_run

        result = await self.mt5_conn.mt5.set_arming(armed)
        ok = bool(result.get("success"))
        self.order_executor.armed = armed and ok
        if armed and not ok:
            self._last_status_message = f"Orders not armed: {result.get('error', 'bridge refused')}"
            logger.error(self._last_status_message)
            return False
        return True

    def _normalize_news_events_for_strategies(
        self,
        events: Optional[List[Dict[str, Any]]],
    ) -> List[Dict[str, Any]]:
        normalized: List[Dict[str, Any]] = []
        for event in events or []:
            impact = str(event.get("impact") or "").capitalize()
            if impact != "High":
                continue

            raw_time = event.get("date") or event.get("time")
            event_iso = ""
            if isinstance(raw_time, datetime):
                dt = raw_time if raw_time.tzinfo else raw_time.replace(tzinfo=timezone.utc)
                event_iso = dt.astimezone(timezone.utc).isoformat()
            elif isinstance(raw_time, str) and raw_time:
                try:
                    dt = datetime.fromisoformat(raw_time.replace("Z", "+00:00"))
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=timezone.utc)
                    event_iso = dt.astimezone(timezone.utc).isoformat()
                except Exception:
                    event_iso = raw_time

            if not event_iso:
                continue

            normalized.append({
                "title": event.get("title", ""),
                "country": str(event.get("country") or event.get("currency") or "").upper(),
                "impact": impact,
                "date": event_iso,
            })
        return normalized

    async def _get_last_momentum_rebalance_month(self, symbol: str) -> Optional[str]:
        """Per symbol: one month for all of them let a single symbol open each month."""
        if symbol in self._momentum_rebalanced:
            return self._momentum_rebalanced[symbol]

        if self.trade_repo is None or not hasattr(self.trade_repo, "collection"):
            return None

        try:
            doc = await self.trade_repo.collection.find_one(
                {"strategy": "MOMENTUM_CROSS_ASSET", "symbol": symbol},
                sort=[("timestamp", -1)],
            )
            if not doc or not doc.get("timestamp"):
                return None

            dt = datetime.fromisoformat(str(doc["timestamp"]).replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)

            self._momentum_rebalanced[symbol] = f"{dt.year}-{dt.month:02d}"
            return self._momentum_rebalanced[symbol]
        except Exception as e:
            logger.debug(f"Could not load MOMENTUM_CROSS_ASSET rebalance month: {e}")
            return None

    async def _get_cached_market_data(
        self,
        symbol: str,
        timeframe: int,
        market_data_cache: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        cache_key = f"{symbol}_{timeframe}"
        if cache_key not in market_data_cache:
            market_data_cache[cache_key] = await self._get_market_data(symbol, timeframe)
        return market_data_cache.get(cache_key)

    @staticmethod
    def _closed_bars_only(df: Optional[pd.DataFrame]) -> Optional[pd.DataFrame]:
        """Drop the still-forming last candle (MT5 copy_rates always returns it
        as the last row). Strategies read .iloc[-1] internally, so passing the
        forming candle would diverge live from backtest (anti look-ahead B3)."""
        if not isinstance(df, pd.DataFrame) or len(df) < 2:
            return None
        return df.iloc[:-1]

    async def _build_strategy_runtime_kwargs(
        self,
        symbol: str,
        strategy_name: str,
        market_data_cache: Dict[str, Any],
        momentum_last_rebalance_month: Optional[str] = None,
        candle_time: Optional[Any] = None,
    ) -> Dict[str, Any]:
        runtime_spec = StrategyFactory.get_runtime_spec(strategy_name)
        extra_kwargs: Dict[str, Any] = {
            "current_time": candle_time or datetime.now(timezone.utc),
            # Bar stamps are broker server time; news calendars are true UTC.
            "wall_clock_utc": datetime.now(timezone.utc),
        }

        for kwarg_name, tf_name in runtime_spec.get("timeframes", {}).items():
            tf_const = StrategyFactory.get_mt5_timeframe_constant(tf_name)
            if tf_const is None:
                continue
            tf_market = await self._get_cached_market_data(symbol, tf_const, market_data_cache)
            if tf_market is not None:
                closed_df = self._closed_bars_only(tf_market.get("df"))
                if closed_df is not None:
                    extra_kwargs[kwarg_name] = closed_df

        basket_cfg = runtime_spec.get("basket")
        if basket_cfg:
            basket_tf_name = basket_cfg.get("timeframe")
            basket_tf_const = StrategyFactory.get_mt5_timeframe_constant(basket_tf_name)
            if basket_tf_const is not None:
                df_basket: Dict[str, pd.DataFrame] = {}
                for basket_symbol in basket_cfg.get("symbols", []):
                    if basket_symbol == symbol:
                        continue
                    basket_market = await self._get_cached_market_data(
                        basket_symbol,
                        basket_tf_const,
                        market_data_cache,
                    )
                    if basket_market is not None:
                        basket_df = self._closed_bars_only(basket_market.get("df"))
                        if basket_df is not None and not basket_df.empty:
                            df_basket[basket_symbol] = basket_df
                if df_basket:
                    extra_kwargs[basket_cfg.get("kwarg", "df_basket")] = df_basket

        smt_cfg = runtime_spec.get("smt")
        if smt_cfg:
            smt_pair = StrategyFactory.get_smt_pair(strategy_name, symbol)
            smt_tf_const = StrategyFactory.get_mt5_timeframe_constant(smt_cfg.get("timeframe", "H4"))
            if smt_pair and smt_tf_const is not None:
                smt_market = await self._get_cached_market_data(smt_pair, smt_tf_const, market_data_cache)
                if smt_market is not None:
                    smt_df = self._closed_bars_only(smt_market.get("df"))
                    if smt_df is not None and not smt_df.empty:
                        extra_kwargs[smt_cfg.get("kwarg", "df_smt")] = smt_df

        if runtime_spec.get("requires_news_events"):
            events = []
            if self.economic_calendar is not None:
                try:
                    events = self.economic_calendar.get_upcoming_events(hours=48, min_impact="High")
                except Exception as e:
                    logger.debug(f"Could not normalize economic-calendar events for {strategy_name}: {e}")
            extra_kwargs["news_events"] = self._normalize_news_events_for_strategies(events)

        if runtime_spec.get("requires_last_rebalance_date"):
            extra_kwargs["last_rebalance_date"] = momentum_last_rebalance_month

        return extra_kwargs

    async def _trading_loop(self) -> None:
        """
        Main trading loop.
        Runs continuously while trading is active.
        """
        logger.info("🔄 Trading loop started")

        # Initial calendar fetch
        if self.economic_calendar:
            try:
                await self.economic_calendar.update_events(force=True)
            except Exception as e:
                logger.warning(f"Initial calendar fetch failed: {e}")
        
        while self._is_running:
            try:
                # Arming expires on the bridge: if this loop dies, orders stop by themselves.
                await self._set_order_arming(True)

                # FTMO's daily reference is the balance at midnight CE(S)T: read it every cycle,
                # not only when a signal shows up, and say once when the kill switch trips.
                ftmo_status = await self.risk_manager.check_drawdown_limits()
                if not ftmo_status["allowed"] and ftmo_status["reason"] != self._ftmo_halt_reason:
                    await self._notify_ftmo_halt(ftmo_status["reason"])
                self._ftmo_halt_reason = None if ftmo_status["allowed"] else ftmo_status["reason"]
                await self._flatten_before_close()

                # Refresh economic calendar (cached — only fetches if > 30 min old)
                if self.economic_calendar:
                    try:
                        await self.economic_calendar.update_events()
                    except Exception as e:
                        logger.warning(f"Calendar update error: {e}")

                # Check for new signals
                await self._check_signals()
                
                # Monitor existing positions
                await self._monitor_positions()
                
                # Wait before next iteration
                await asyncio.sleep(self.check_interval)
                
            except asyncio.CancelledError:
                logger.info("Trading loop cancelled")
                break
            except Exception as e:
                logger.error(f"Error in trading loop: {e}")
                import traceback
                logger.error(traceback.format_exc())
                await asyncio.sleep(self.check_interval)
        
        logger.info("🔄 Trading loop stopped")
    
    async def _notify_ftmo_halt(self, reason: str) -> None:
        logger.warning(f"🛑 FTMO: new trades stopped — {reason}")
        try:
            async with aiohttp.ClientSession() as session:
                await self._send_telegram_text(session, f"🛑 FTMO: new trades stopped\n{reason}")
        except Exception as e:
            logger.error(f"FTMO halt not sent to Telegram: {e}")

    async def _flatten_before_close(self) -> None:
        """A funded Standard account must be flat before the weekend. Challenge and Swing may hold."""
        rules = self.risk_manager.rules
        clock = server_time(datetime.now(timezone.utc))
        if not rules.must_flatten_before_close or clock.weekday() != 4 or (clock.hour, clock.minute) < (23, 30):
            return
        logger.warning("FTMO funded Standard account: closing all positions before the weekend")
        await self._close_all_positions()

    async def _check_signals(self) -> None:
        """
        Check all active strategies for signals.
        """
        market_data_cache: Dict[str, Any] = {}
        for symbol, strategies in self._active_strategies.items():
            if not self._check_cooldown(symbol):
                continue

            try:
                for strategy in strategies:
                    try:
                        tf = getattr(strategy, "timeframe", 15)
                        market_data = await self._get_cached_market_data(symbol, tf, market_data_cache)
                        if market_data is None:
                            continue

                        # ── Candle timestamp (anti look-ahead) ────────────────────
                        # Use the SECOND-TO-LAST bar so we never analyze the
                        # current forming candle. This mirrors the server-side
                        # look-ahead guard (len(df) - 2) exactly.
                        df_main = market_data.get("df")
                        if df_main is None or len(df_main) < 2:
                            continue
                        candle_time = df_main.index[-2]   # last closed bar

                        # One analysis per closed bar, like the validation that approved it.
                        # Re-running each minute burned daily caps on the same setup.
                        bar_key = (symbol, strategy.get_name(), tf)
                        if self._last_analyzed_bar.get(bar_key) == candle_time:
                            continue
                        self._last_analyzed_bar[bar_key] = candle_time

                        if hasattr(candle_time, 'timestamp'):
                            candle_time_for_kwargs = candle_time
                        else:
                            candle_time_for_kwargs = datetime.fromtimestamp(
                                candle_time, tz=timezone.utc
                            )

                        extra_kwargs = await self._build_strategy_runtime_kwargs(
                            symbol=symbol,
                            strategy_name=strategy.get_name(),
                            market_data_cache=market_data_cache,
                            momentum_last_rebalance_month=(
                                await self._get_last_momentum_rebalance_month(symbol)
                                if strategy.get_name() == "MOMENTUM_CROSS_ASSET" else None
                            ),
                            candle_time=candle_time_for_kwargs,
                        )
                        missing = StrategyFactory.missing_runtime_inputs(strategy.get_name(), symbol, extra_kwargs)
                        if missing:
                            # Without them the strategy reads M15 bars instead and trades another setup (JUAN
                            # GBPUSD 2026-11-17, AUDUSD 2026-11-18 without H4). The bar is asked again next cycle.
                            self._last_analyzed_bar.pop(bar_key, None)
                            logger.warning(f"{symbol} [{strategy.get_name()}] {'/'.join(missing)} bars unreadable: "
                                           f"not analysed, retried next cycle")
                            continue

                        signal = strategy.analyze(
                            df=df_main.iloc[:-1],      # closed bars only (anti look-ahead B3)
                            symbol=symbol,
                            index=len(df_main) - 2,    # last closed bar == iloc[-1] of sliced df
                            indicators=market_data.get("indicators", {}),
                            **extra_kwargs
                        )

                        if signal.signal != Signal.HOLD:
                            df_h4_for_process = extra_kwargs.get("df_h4")
                            executed = await self._process_signal(
                                symbol,
                                strategy,
                                signal,
                                market_data=market_data,
                                df_h4=df_h4_for_process,
                            )
                            if executed and strategy.get_name() == "MOMENTUM_CROSS_ASSET":
                                now_utc = datetime.now(timezone.utc)
                                self._momentum_rebalanced[symbol] = f"{now_utc.year}-{now_utc.month:02d}"
                        else:
                            if signal.entry_price is None and market_data is not None:
                                try:
                                    signal.entry_price = float(market_data["df"].iloc[-1]["close"])
                                except Exception:
                                    pass
                            hold_reasons = getattr(signal, "reasons", []) or []
                            if hold_reasons:
                                reasons_str = " | ".join(hold_reasons[:4])
                                logger.info(f"📊 {symbol} [{strategy.get_name()}] HOLD: {reasons_str}")
                                for i, reason in enumerate(hold_reasons):
                                    logger.debug(f"   {symbol} HOLD reason {i+1}: {reason}")
                            hold_reason_text = " | ".join(hold_reasons[:4]) if hold_reasons else "No trading opportunity detected (HOLD)"
                            await self._log_signal(
                                symbol=symbol,
                                strategy=strategy,
                                signal=signal,
                                executed=False,
                                reason=hold_reason_text,
                            )

                    except Exception as e:
                        logger.error(f"Error analyzing {strategy.get_name()} on {symbol}: {e}")

            except Exception as e:
                logger.error(f"Error checking signals for {symbol}: {e}")
    
    async def _process_signal(
        self,
        symbol: str,
        strategy: BaseStrategy,
        signal,
        market_data: Optional[Dict[str, Any]] = None,
        df_h4: Optional[pd.DataFrame] = None,
    ) -> bool:
        """
        Process a trading signal.
        
        Args:
            symbol: Trading symbol
            strategy: Strategy that generated signal
            signal: Strategy signal object
            market_data: Market data dictionary
            df_h4: H4 DataFrame for volatility regime sizing (FIX 3)
        """
        # ── Candle timestamp for deduplication (not wall-clock time) ──────
        # Use the last closed bar's timestamp so a signal is deduplicated
        # regardless of when the bot processes it (prevents past-signals
        # from leaking through after a restart).
        try:
            _df_main = market_data.get("df")
            _candle_ts = (
                _df_main.index[-2].timestamp()
                if _df_main is not None and len(_df_main) >= 2
                else datetime.now(timezone.utc).timestamp()
            )
        except Exception:
            _candle_ts = datetime.now(timezone.utc).timestamp()

        signal_id = (
            f"{symbol}_{strategy.get_name()}_{signal.signal.value}_"
            f"{int(_candle_ts)}"       # last closed bar timestamp (seconds)
        )

        
        if signal_id in self._processed_signals:
            return False  # Already processed
        
        logger.info(
            f"📊 Signal detected: {symbol} {signal.signal.value} "
            f"from {strategy.get_name()} (confidence: {signal.confidence:.1f}%)"
        )
        
        # ── Check if a position already exists on this symbol ────────
        try:
            existing_positions = await self.position_manager.get_open_positions(strict=True)
            symbol_positions = [p for p in existing_positions if p.get("symbol") == symbol]
            if symbol_positions:
                reason = f"Position already open on {symbol} (ticket: {symbol_positions[0].get('ticket')})"
                logger.info(f"⏭️ Skipping: {reason}")
                await self._log_signal(symbol, strategy, signal, executed=False, reason=reason)
                return False
        except PositionsUnavailableError as e:
            reason = f"Open positions unavailable ({e}): blocked by precaution"
            logger.warning(f"⛔ {reason}")
            await self._log_signal(symbol, strategy, signal, executed=False, reason=reason)
            return False

        # ── Economic calendar / news filter (±15 min high-impact) ────
        if not self.economic_calendar:
            reason = "Economic calendar unavailable: blocked by precaution"
            logger.warning(f"⛔ {reason}")
            await self._log_signal(symbol, strategy, signal, executed=False, reason=reason)
            return False
        else:
            try:
                can_trade, news_reason = self.economic_calendar.can_trade_now(symbol)
                if not can_trade:
                    logger.warning(f"🚨 TRADE BLOQUÉ PAR NEWS: {symbol} — {news_reason}")
                    await self._log_signal(symbol, strategy, signal, executed=False, reason=news_reason)
                    return False
                else:
                    logger.debug(f"📅 News check OK for {symbol}: {news_reason}")
            except Exception as e:
                reason = f"Economic calendar check error ({e}): blocked by precaution"
                logger.warning(f"⛔ {reason}")
                await self._log_signal(symbol, strategy, signal, executed=False, reason=reason)
                return False
        
        # ── Strategy validation gate ──────────────────────────────────────
        if self.validation_repo is not None:
            try:
                is_approved = await self.validation_repo.is_strategy_approved(
                    strategy.get_name(), symbol
                )
                if not is_approved and self._demo_trades_unvalidated():
                    logger.warning(f"🧪 {strategy.get_name()} not validated for {symbol}: allowed on the demo account")
                elif not is_approved:
                    reason = f"Strategy {strategy.get_name()} not validated for {symbol}"
                    logger.warning(f"⛔ {reason}")
                    await self._log_signal(symbol, strategy, signal,
                                           executed=False, reason=reason)
                    return False
            except Exception as _ve:
                reason = f"Validation gate check failed for {strategy.get_name()} on {symbol}: {_ve}"
                logger.warning(f"⛔ {reason}")
                await self._log_signal(symbol, strategy, signal, executed=False, reason=reason)
                return False

        # Validate signal (SL/TP, confidence, etc.)
        if not strategy.validate_signal(signal):
            reason = "Validation failed"
            if signal.stop_loss is None:
                reason += " (missing SL)"
            if signal.take_profit is None:
                reason += " (missing TP)"
            if signal.confidence < getattr(strategy, 'min_confidence', 0):
                reason += f" (low confidence: {signal.confidence:.1f}%)"
            logger.warning(f"Signal validation failed: {symbol} {signal.signal.value} - {reason}")
            await self._log_signal(symbol, strategy, signal, executed=False, reason=reason)
            return False
        
        # Check with signal validator
        validation_result = await self.signal_validator.validate(
            symbol=symbol,
            signal=signal.signal.value,
            strategy_name=strategy.get_name()
        )
        
        if not validation_result['valid']:
            logger.warning(f"Signal rejected: {validation_result['reason']}")
            await self._log_signal(symbol, strategy, signal, executed=False, reason=validation_result['reason'])
            return False
        
        # Check risk management
        risk_check = await self.risk_manager.check_new_position(
            symbol=symbol,
            direction=signal.signal.value
        )
        
        if not risk_check['allowed']:
            logger.warning(f"Risk check failed: {risk_check['reason']}")
            await self._log_signal(symbol, strategy, signal, executed=False, reason=risk_check['reason'])
            return False

        # ── Sentiment filter (Tâche 1 — FinDPO-lite) ────────────────────
        # Appliqué uniformément à TOUTES les stratégies via ce point unique
        # (exemptions gérées dans la config : news-trading / contrarian / basket).
        volume_multiplier = 1.0
        try:
            from sentiment_filter import get_sentiment_filter
            sentiment = await get_sentiment_filter().evaluate(
                symbol=symbol,
                direction=signal.signal.value,
                strategy_name=strategy.get_name(),
            )
            if sentiment["decision"] == "BLOCK":
                reason = (
                    f"Sentiment filter BLOCK: score={sentiment['score']:+.2f} "
                    f"({sentiment['reason']})"
                )
                logger.warning(f"🚫 {reason} — {symbol} {signal.signal.value} {strategy.get_name()}")
                await self._log_signal(symbol, strategy, signal, executed=False, reason=reason)
                return False
            volume_multiplier = sentiment["volume_multiplier"]
            if sentiment["decision"] == "REDUCE":
                logger.info(
                    f"📉 Sentiment filter REDUCE ×{volume_multiplier}: {symbol} "
                    f"{signal.signal.value} (score={sentiment['score']:+.2f})"
                )
        except Exception as e:
            reason = f"Sentiment filter error ({e}): blocked by precaution"
            logger.warning(f"⛔ {reason}")
            await self._log_signal(symbol, strategy, signal, executed=False, reason=reason)
            return False

        # Execute trade
        # FIX 3: Pass df_h4 for volatility regime sizing
        try:
            result = await self.trade_executor.execute_signal(
                symbol=symbol,
                strategy_name=strategy.get_name(),
                signal=signal,
                df_h4=df_h4,  # FIX 3: Pass H4 for volatility regime sizing
                volume_multiplier=volume_multiplier,
            )
            
            if result['success']:
                logger.info(f"✅ Trade executed: {symbol} {signal.signal.value} (ticket: {result.get('ticket')})")
                self._last_signal_time[symbol] = datetime.now(timezone.utc)
                self._processed_signals.add(signal_id)
                # Record trade for frequency limiting
                if hasattr(self, 'risk_manager') and self.risk_manager:
                    self.risk_manager.record_trade()
                # Mark signal as executed in validator to prevent re-entry
                self.signal_validator.mark_executed(symbol, signal.signal.value, strategy.get_name())
                await self._log_signal(symbol, strategy, signal, executed=True)
                
                # ── Track position for closed-trade detection ─────────
                ticket = result.get('ticket')
                if ticket:
                    self._tracked_positions[ticket] = {
                        "ticket": ticket,
                        "symbol": symbol,
                        "action": signal.signal.value,
                        "entry_price": signal.entry_price,
                        "fill_price": result.get("fill_price", result.get("price")),  # B10
                        "slippage": result.get("slippage"),  # B10
                        "stop_loss": signal.stop_loss,
                        "take_profit": signal.take_profit,
                        "volume": result.get("volume", 0.01),
                        "strategy": strategy.get_name(),
                        "confidence": signal.confidence,
                        "signal_metadata": getattr(signal, "metadata", {}) or {},
                        "signal_reasons": getattr(signal, "reasons", []) or [],
                        "open_time": datetime.now(timezone.utc).isoformat(),
                    }
                    logger.info(f"📋 Position #{ticket} tracked for close detection")
                
                # ── Send Telegram notification + chart ────────────────
                await self._send_telegram_trade(
                    symbol=symbol,
                    strategy_name=strategy.get_name(),
                    signal=signal,
                    result=result,
                    market_data=market_data,
                )
                return True
            else:
                logger.error(f"❌ Trade execution failed: {result.get('error')}")
                await self._log_signal(symbol, strategy, signal, executed=False, reason=result.get('error'))
                return False

        except Exception as e:
            logger.error(f"Error executing trade: {e}")
            await self._log_signal(symbol, strategy, signal, executed=False, reason=str(e))
            return False
    
    # ── Telegram trade notification + chart ──────────────────────────────
    async def _send_telegram_trade(
        self,
        symbol: str,
        strategy_name: str,
        signal,
        result: Dict[str, Any],
        market_data: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Send a chart image + caption to Telegram when a trade is executed."""
        if not self.settings.telegram_notifications_enabled:
            logger.debug("Telegram trade notification skipped — notifications disabled by configuration")
            return

        try:
            sig = signal.signal.value  # "BUY" / "SELL"
            emoji = "\U0001f7e2" if sig == "BUY" else "\U0001f534"
            direction = "ACHAT (BUY)" if sig == "BUY" else "VENTE (SELL)"

            entry = signal.entry_price if signal.entry_price is not None else 0
            sl = signal.stop_loss if signal.stop_loss is not None else 0
            tp = signal.take_profit if signal.take_profit is not None else 0

            # Risk/Reward
            if sig == "BUY":
                sl_dist = abs(entry - sl) if sl else 0
                tp_dist = abs(tp - entry) if tp else 0
            else:
                sl_dist = abs(sl - entry) if sl else 0
                tp_dist = abs(entry - tp) if tp else 0
            rr = tp_dist / sl_dist if sl_dist > 0 else 0

            # Volume: prefer result from MT5, fallback to requested volume
            volume = result.get("volume", 0) or result.get("requested_volume", 0.01)
            if volume == 0:
                volume = 0.01  # absolute fallback
            ticket = result.get("ticket", "N/A")

            reasons_list = getattr(signal, "reasons", []) or []
            zone_reasons = [r for r in reasons_list if not r.startswith("TRADING_SASHA")]

            meta = getattr(signal, "metadata", {}) or {}
            # v3 metadata keys (directional pipeline)
            h4_dir = meta.get("h4_direction", "?")
            m15_conf = meta.get("m15_confluence", "?")
            m15_opp = meta.get("m15_opposing", 0)
            opp_ratio = meta.get("opposing_ratio", 0)
            sl_pips_meta = meta.get("sl_pips", "?")
            actual_rr_meta = meta.get("actual_rr", "?")

            # Decimal places
            sym_up = symbol.upper()
            if "JPY" in sym_up:
                dp = 3
            elif "XAU" in sym_up:
                dp = 2
            elif "XAG" in sym_up:
                dp = 3
            elif any(idx in sym_up for idx in ("US30", "US100", "US500")):
                dp = 1
            else:
                dp = 5

            now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

            # ── Build caption (Telegram limits: 1024 chars for photo caption) ──
            caption_lines = [
                f"{emoji} <b>TRADE {direction}</b> {emoji}",
                f"\U0001f4ca {symbol} | {strategy_name} | {now_str}",
                "",
                f"\U0001f4cd Entry: <b>{entry:.{dp}f}</b>",
                f"\U0001f6e1\ufe0f SL: <b>{sl:.{dp}f}</b>",
                f"\U0001f3af TP: <b>{tp:.{dp}f}</b>",
                f"\U0001f4e6 Volume: <b>{volume:.2f}</b> lots  |  R:R 1:{rr:.1f}",
                f"\U0001f3ab Ticket: #{ticket}",
                "",
                f"\U0001f9e0 H4: {h4_dir} | Confluence: {m15_conf} | Opposing: {m15_opp} ({opp_ratio:.0%})",
                f"   SL: {sl_pips_meta} pips | RR r\u00e9el: {actual_rr_meta}",
            ]
            if zone_reasons:
                caption_lines.append("")
                caption_lines.append("\U0001f4cd <b>Zones utilis\u00e9es:</b>")
                for i, r in enumerate(zone_reasons[:4], 1):
                    clean = r.replace("<", "&lt;").replace(">", "&gt;")
                    caption_lines.append(f"  {i}. {clean}")

            caption_lines.append(f"\n\u2705 Trade ex\u00e9cut\u00e9")
            caption = "\n".join(caption_lines)
            # Telegram photo caption max is 1024 chars
            if len(caption) > 1020:
                caption = caption[:1017] + "..."

            # ── Generate chart image ─────────────────────────────────
            chart_bytes = None
            if market_data and "df" in market_data:
                try:
                    from .trade_chart_generator import generate_trade_chart
                    indicators = market_data.get("indicators", {})
                    chart_bytes = generate_trade_chart(
                        df=market_data["df"],
                        symbol=symbol,
                        direction=sig,
                        entry_price=entry,
                        stop_loss=sl,
                        take_profit=tp,
                        confidence=signal.confidence,
                        strategy_name=strategy_name,
                        reasons=reasons_list,
                        indicators=indicators,
                        metadata=meta,
                    )
                    if chart_bytes:
                        logger.info(f"\U0001f4f8 Chart generated for {symbol} ({len(chart_bytes)} bytes)")
                except Exception as e:
                    logger.warning(f"Chart generation failed: {e}")

            # ── Send to Telegram ─────────────────────────────────────
            timeout = aiohttp.ClientTimeout(total=15)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                if chart_bytes:
                    # Send as photo with caption
                    form = aiohttp.FormData()
                    form.add_field("chat_id", self.settings.telegram_chat_id)
                    form.add_field("caption", caption)
                    form.add_field("parse_mode", "HTML")
                    form.add_field(
                        "photo",
                        chart_bytes,
                        filename=f"trade_{symbol}_{sig}.png",
                        content_type="image/png",
                    )
                    async with session.post(f"{self.settings.telegram_api_base}/sendPhoto", data=form) as resp:
                        if resp.status == 200:
                            logger.info(f"\U0001f4e8 Telegram chart+caption sent for {symbol} {sig}")
                        else:
                            body = await resp.text()
                            logger.warning(f"Telegram photo failed ({resp.status}): {body}")
                            # Fallback: send text only
                            await self._send_telegram_text(session, caption)
                else:
                    # No chart — send text only
                    await self._send_telegram_text(session, caption)

        except Exception as e:
            logger.warning(f"Telegram notification error: {e}")

    async def _send_telegram_text(self, session: aiohttp.ClientSession, text: str) -> None:
        """Fallback: send a text-only Telegram message."""
        try:
            payload = {
                "chat_id": self.settings.telegram_chat_id,
                "text": text,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            }
            async with session.post(f"{self.settings.telegram_api_base}/sendMessage", json=payload) as resp:
                if resp.status == 200:
                    logger.info("\U0001f4e8 Telegram text fallback sent")
                else:
                    body = await resp.text()
                    logger.warning(f"Telegram text fallback failed ({resp.status}): {body}")
        except Exception as e:
            logger.warning(f"Telegram text fallback error: {e}")

    async def _monitor_positions(self) -> None:
        """
        Monitor open positions for management.
        Detects closed positions and logs them to 'executed trade' folder.
        """
        try:
            # strict: a failed read must not look like every tracked position closed
            positions = await self.position_manager.get_open_positions(strict=True)

            # Log position summary
            if positions:
                total_pnl = sum(p.get('profit', 0.0) for p in positions)
                logger.debug(
                    f"📈 Open positions: {len(positions)}, "
                    f"Total P&L: {total_pnl:.2f}"
                )
            
            # ── Detect closed positions ─────────────────────────────────
            # Compare current positions with tracked ones
            current_tickets = {p.get('ticket') for p in positions if p.get('ticket')}
            
            # Also register any positions we find that we're not tracking yet
            # (e.g. positions opened before the bot started)
            for pos in positions:
                ticket = pos.get('ticket')
                if ticket and ticket not in self._tracked_positions:
                    self._tracked_positions[ticket] = {
                        "ticket": ticket,
                        "symbol": pos.get("symbol", ""),
                        "action": "BUY" if pos.get("type", 0) == 0 else "SELL",
                        "entry_price": pos.get("price_open", 0),
                        "stop_loss": pos.get("sl", 0),
                        "take_profit": pos.get("tp", 0),
                        "volume": pos.get("volume", 0.01),
                        "strategy": pos.get("comment", "UNKNOWN"),
                        "confidence": 0,
                        "signal_metadata": {},
                        "signal_reasons": [],
                        "open_time": datetime.now(timezone.utc).isoformat(),
                    }
            
            # Find positions that disappeared (= closed)
            closed_tickets = set(self._tracked_positions.keys()) - current_tickets
            
            for ticket in closed_tickets:
                tracked = self._tracked_positions.pop(ticket, None)
                if tracked is None:
                    continue
                
                logger.info(f"🔍 Position #{ticket} ({tracked['symbol']}) disappeared - detecting close reason...")
                
                # Try to get deal history to determine how it was closed
                await self._log_closed_trade(ticket, tracked)
            
        except Exception as e:
            logger.error(f"Error monitoring positions: {e}")
            import traceback
            logger.error(traceback.format_exc())

    async def _log_closed_trade(self, ticket: int, tracked_data: Dict[str, Any]) -> None:
        """
        Query deal history and log a closed trade to 'executed trade' folder.
        
        Args:
            ticket: MT5 position ticket
            tracked_data: Tracked position data with signal analysis info
        """
        if not _HAS_CLOSED_TRADE_LOGGER:
            logger.warning("ClosedTradeLogger not available - skipping closed trade log")
            return
        
        try:
            # ── Get deal history from MT5 ───────────────────────────────
            exit_price = 0
            profit = 0
            deal_reason = None
            close_time = datetime.now(timezone.utc)
            
            if self.mt5_conn.is_bridge_mode:
                # Use bridge HTTP endpoint
                try:
                    import aiohttp
                    timeout = aiohttp.ClientTimeout(total=10)
                    async with aiohttp.ClientSession(timeout=timeout) as session:
                        url = f"{self.settings.bridge_url.rstrip('/')}/mt5/history_deals"
                        async with session.post(url, json={"position_ticket": ticket}) as resp:
                            if resp.status == 200:
                                data = await resp.json()
                                if data.get("success") and data.get("deals"):
                                    deals = data["deals"]
                                    # Find the OUT deal (entry=1 means closing deal)
                                    for deal in deals:
                                        if deal.get("entry") == 1:  # OUT deal
                                            exit_price = deal.get("price", 0)
                                            profit = deal.get("profit", 0)
                                            deal_reason = deal.get("reason")
                                            deal_time = deal.get("time", 0)
                                            if deal_time:
                                                close_time = datetime.fromtimestamp(deal_time, tz=timezone.utc)
                                            # Add swap and commission
                                            profit += deal.get("swap", 0) + deal.get("commission", 0)
                                            break
                except Exception as e:
                    logger.warning(f"Could not get deal history from bridge: {e}")
            else:
                # Direct MT5 access
                try:
                    mt5_mod = self.mt5_conn.mt5
                    deals = mt5_mod.history_deals_get(position=ticket)
                    if deals:
                        for deal in deals:
                            if deal.entry == 1:  # OUT deal
                                exit_price = deal.price
                                profit = deal.profit
                                deal_reason = deal.reason
                                if deal.time:
                                    close_time = datetime.fromtimestamp(deal.time, tz=timezone.utc)
                                profit += getattr(deal, 'swap', 0) + getattr(deal, 'commission', 0)
                                break
                except Exception as e:
                    logger.warning(f"Could not get deal history from MT5: {e}")
            
            # ── Build trade data for logging ────────────────────────────
            trade_data = {
                "ticket": ticket,
                "symbol": tracked_data.get("symbol", "UNKNOWN"),
                "action": tracked_data.get("action", "UNKNOWN"),
                "entry_price": tracked_data.get("entry_price", 0),
                "exit_price": exit_price,
                "stop_loss": tracked_data.get("stop_loss", 0),
                "take_profit": tracked_data.get("take_profit", 0),
                "profit": profit,
                "volume": tracked_data.get("volume", 0.01),
                "deal_reason": deal_reason,
                "open_time": tracked_data.get("open_time"),
                "close_time": close_time,
                "strategy": tracked_data.get("strategy", "UNKNOWN"),
                "confidence": tracked_data.get("confidence", 0),
                "signal_metadata": tracked_data.get("signal_metadata", {}),
                "signal_reasons": tracked_data.get("signal_reasons", []),
            }
            
            # ── Log via ClosedTradeLogger ───────────────────────────────
            filepath = closed_trade_logger.log_closed_trade(trade_data)
            
            if filepath:
                logger.info(f"📝 Closed trade logged: {filepath}")

                # ── Send detailed Telegram + save JSON/TXT (Prompt 1) ───
                analysis = None
                if _HAS_POST_TRADE_NOTIFIER and _post_trade_send:
                    try:
                        analysis = await _post_trade_send(trade_data)
                    except Exception as _ptn_exc:
                        logger.warning(f"PostTradeNotifier error: {_ptn_exc}")
                        # Fallback to simple notification
                        await self._send_telegram_closed_trade(trade_data)
                else:
                    await self._send_telegram_closed_trade(trade_data)

                # ── Trigger AI analysis in background thread (Prompt 2) ─
                if _HAS_AI_SCHEDULER and _ai_scheduler and analysis:
                    try:
                        import threading as _threading
                        _threading.Thread(
                            target=_ai_scheduler.trigger,
                            args=(analysis,),
                            daemon=True,
                        ).start()
                    except Exception as _ais_exc:
                        logger.warning(f"AIScheduler trigger error: {_ais_exc}")
            else:
                logger.error(f"Failed to log closed trade for ticket #{ticket}")
                
        except Exception as e:
            logger.error(f"Error logging closed trade #{ticket}: {e}")
            import traceback
            logger.error(traceback.format_exc())

    async def _send_telegram_closed_trade(self, trade_data: Dict[str, Any]) -> None:
        """Send a Telegram notification when a trade is closed."""
        if not self.settings.telegram_notifications_enabled:
            logger.debug("Telegram closed-trade notification skipped — notifications disabled by configuration")
            return

        try:
            symbol = trade_data.get("symbol", "?")
            action = trade_data.get("action", "?")
            profit = trade_data.get("profit", 0)
            entry = trade_data.get("entry_price", 0)
            exit_p = trade_data.get("exit_price", 0)
            sl = trade_data.get("stop_loss", 0)
            tp = trade_data.get("take_profit", 0)
            
            # Determine close reason text
            deal_reason = trade_data.get("deal_reason")
            if deal_reason == 4:
                reason_text = "STOP LOSS"
                emoji = "\U0001f534"  # Red circle
            elif deal_reason == 5:
                reason_text = "TAKE PROFIT"
                emoji = "\U0001f7e2"  # Green circle
            elif deal_reason in (0, 1, 2):
                reason_text = "MANUAL CLOSE"
                emoji = "\U0001f7e1"  # Yellow circle
            else:
                reason_text = "CLOSED"
                emoji = "\U0001f7e1" if profit >= 0 else "\U0001f534"
            
            win_loss = "WIN" if profit >= 0 else "LOSS"
            profit_str = f"+{profit:.2f}$" if profit >= 0 else f"{profit:.2f}$"
            
            dp = 5
            sym_up = symbol.upper()
            if "JPY" in sym_up: dp = 3
            elif "XAU" in sym_up: dp = 2
            elif "BTC" in sym_up: dp = 2
            
            text_lines = [
                f"{emoji} <b>TRADE CLOTURE - {win_loss}</b> {emoji}",
                f"",
                f"\U0001f4ca {symbol} | {action} | {reason_text}",
                f"",
                f"\U0001f4cd Entry: <b>{entry:.{dp}f}</b>",
                f"\U0001f3c1 Exit: <b>{exit_p:.{dp}f}</b>",
                f"\U0001f4b0 P&L: <b>{profit_str}</b>",
                f"",
                f"\U0001f4dd File saved in 'executed trade/' folder",
            ]
            
            text = "\n".join(text_lines)
            
            timeout = aiohttp.ClientTimeout(total=10)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                payload = {
                    "chat_id": self.settings.telegram_chat_id,
                    "text": text,
                    "parse_mode": "HTML",
                    "disable_web_page_preview": True,
                }
                async with session.post(f"{self.settings.telegram_api_base}/sendMessage", json=payload) as resp:
                    if resp.status == 200:
                        logger.info(f"\U0001f4e8 Telegram closed trade notification sent for {symbol}")
                    else:
                        body = await resp.text()
                        logger.warning(f"Telegram closed trade notification failed ({resp.status}): {body}")
                        
        except Exception as e:
            logger.warning(f"Telegram closed trade notification error: {e}")
    
    async def _get_market_data(self, symbol: str, timeframe: int = 15) -> Optional[Dict[str, Any]]:
        """
        Get current market data for analysis.
        
        Args:
            symbol: Trading symbol
            timeframe: MT5 timeframe constant (default M15=15)
            
        Returns:
            Dictionary with market data or None
        """
        try:
            # Bar counts by timeframe — match paper trading bar counts:
            # H4 (16388): same count as paper, see StrategyFactory._RUNTIME_BAR_COUNTS
            # M15 (15):   300 bars ≈ 3 days  (main analysis TF)
            # M5  (5):    300 bars ≈ 25 hours (confirmation TF)
            # D1  (16408):310 bars ≈ 1.2 years (momentum/SMA200)
            # H1  (16385):260 bars ≈ 11 days
            _BAR_COUNTS = {
                16408: 310,   # D1
                16388: StrategyFactory.get_runtime_bar_count("H4"),
                16385: 260,   # H1
                15:    300,   # M15
                5:     300,   # M5
            }
            n_bars = _BAR_COUNTS.get(timeframe, 300)

            # Get historical data
            if self.mt5_conn.is_bridge_mode:
                rates = await self.mt5_conn.mt5.copy_rates_from_pos(symbol, timeframe, 0, n_bars)
            else:
                rates = self.mt5_conn.mt5.copy_rates_from_pos(symbol, timeframe, 0, n_bars)
            
            if rates is None or len(rates) == 0:
                logger.warning(f"No market data for {symbol} (tf={timeframe})")
                return None
            
            # Convert to DataFrame (handle both dict and numpy structured array)
            import pandas as pd
            times, opens, highs, lows, closes, volumes = [], [], [], [], [], []
            for r in rates:
                if isinstance(r, dict):
                    times.append(r['time'])
                    opens.append(r['open'])
                    highs.append(r['high'])
                    lows.append(r['low'])
                    closes.append(r['close'])
                    volumes.append(r.get('tick_volume', 0))
                else:
                    # numpy structured array element
                    times.append(int(r['time']))
                    opens.append(float(r['open']))
                    highs.append(float(r['high']))
                    lows.append(float(r['low']))
                    closes.append(float(r['close']))
                    volumes.append(int(r['tick_volume']))
            
            # MT5 timestamps are epoch seconds in UTC.
            time_index = pd.to_datetime(times, unit='s', utc=True)
            df = pd.DataFrame({
                'time': time_index,
                'open': opens,
                'high': highs,
                'low': lows,
                'close': closes,
                'volume': volumes
            })
            # Set datetime index (required by SMC/ICT for time-based filtering)
            df.index = time_index
            
            # Calculate basic indicators that strategies expect
            indicators = {}
            try:
                # Moving averages (strategies use different column names)
                df['sma_20'] = df['close'].rolling(20).mean()
                df['sma_50'] = df['close'].rolling(50).mean()
                df['ma'] = df['sma_20']        # alias used by RSI strategy
                df['ma_fast'] = df['sma_20']   # alias used by MA strategy
                df['ma_slow'] = df['sma_50']   # alias used by MA strategy
                
                # RSI (14)
                delta = df['close'].diff()
                gain = delta.where(delta > 0, 0.0).ewm(com=13, adjust=False).mean()
                loss = (-delta.where(delta < 0, 0.0)).ewm(com=13, adjust=False).mean()
                rs = gain / loss.replace(0, 1e-10)
                df['rsi'] = 100 - (100 / (1 + rs))
                
                # ATR (14) — needed for SL/TP calculation
                high_low = df['high'] - df['low']
                high_close = (df['high'] - df['close'].shift()).abs()
                low_close = (df['low'] - df['close'].shift()).abs()
                true_range = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
                df['atr'] = true_range.rolling(14).mean()
                
                # Scalars describe the LAST CLOSED bar (iloc[-2]); iloc[-1] is the
                # still-forming candle (anti look-ahead B3). Rolling columns are
                # causal, so closed-bar values are unaffected by the forming bar.
                indicators = {
                    'sma_20': df['sma_20'].iloc[-2] if pd.notna(df['sma_20'].iloc[-2]) else None,
                    'sma_50': df['sma_50'].iloc[-2] if pd.notna(df['sma_50'].iloc[-2]) else None,
                    'rsi': df['rsi'].iloc[-2] if pd.notna(df['rsi'].iloc[-2]) else None,
                    'atr': df['atr'].iloc[-2] if pd.notna(df['atr'].iloc[-2]) else None,
                }
                
                # ═══════════════════════════════════════════════════════════════
                # SMC/ICT INDICATORS - Required for TRADING_SASHA strategy
                # ═══════════════════════════════════════════════════════════════
                
                # 1. Fair Value Gaps (FVG)
                fvg_bullish = []
                fvg_bearish = []
                for i in range(3, len(df) - 1):
                    # Bullish FVG: gap between bar[i-2] high and bar[i] low
                    if df.iloc[i-2]['high'] < df.iloc[i]['low']:
                        gap_upper = float(df.iloc[i]['low'])
                        gap_lower = float(df.iloc[i-2]['high'])
                        # Check if gap is still unfilled (closed bars only — B3)
                        is_unfilled = True
                        for j in range(i + 1, len(df) - 1):
                            if df.iloc[j]['low'] <= gap_lower:
                                is_unfilled = False
                                break
                        if is_unfilled:
                            fvg_bullish.append({'upper': gap_upper, 'lower': gap_lower, 'index': i})
                    
                    # Bearish FVG: gap between bar[i-2] low and bar[i] high
                    if df.iloc[i-2]['low'] > df.iloc[i]['high']:
                        gap_upper = float(df.iloc[i-2]['low'])
                        gap_lower = float(df.iloc[i]['high'])
                        is_unfilled = True
                        for j in range(i + 1, len(df) - 1):
                            if df.iloc[j]['high'] >= gap_upper:
                                is_unfilled = False
                                break
                        if is_unfilled:
                            fvg_bearish.append({'upper': gap_upper, 'lower': gap_lower, 'index': i})
                
                indicators['fvg_bullish'] = fvg_bullish[-5:] if fvg_bullish else []
                indicators['fvg_bearish'] = fvg_bearish[-5:] if fvg_bearish else []
                
                # 2. Order Blocks (OB)
                ob_bullish = []
                ob_bearish = []
                atr_val = indicators.get('atr', 0) or 0.001
                
                for i in range(10, len(df) - 3):
                    candle = df.iloc[i]
                    # Bullish OB: Strong bearish candle followed by bullish reaction
                    if candle['close'] < candle['open']:
                        body_size = candle['open'] - candle['close']
                        if body_size > 1.2 * atr_val:
                            # Check for bullish reaction after (closed bars only — B3)
                            has_reacted = False
                            for j in range(i + 1, min(i + 8, len(df) - 1)):
                                if df.iloc[j]['close'] > candle['open']:
                                    has_reacted = True
                                    break
                            if has_reacted:
                                ob_bullish.append({
                                    'upper': float(candle['open']),
                                    'lower': float(candle['low']),
                                    'zone_high': float(candle['open']),
                                    'zone_low': float(candle['low']),
                                    'index': i
                                })
                    
                    # Bearish OB: Strong bullish candle followed by bearish reaction
                    if candle['close'] > candle['open']:
                        body_size = candle['close'] - candle['open']
                        if body_size > 1.2 * atr_val:
                            has_reacted = False
                            for j in range(i + 1, min(i + 8, len(df) - 1)):
                                if df.iloc[j]['close'] < candle['open']:
                                    has_reacted = True
                                    break
                            if has_reacted:
                                ob_bearish.append({
                                    'upper': float(candle['high']),
                                    'lower': float(candle['open']),
                                    'zone_high': float(candle['high']),
                                    'zone_low': float(candle['open']),
                                    'index': i
                                })
                
                indicators['order_blocks_bullish'] = ob_bullish[-5:] if ob_bullish else []
                indicators['order_blocks_bearish'] = ob_bearish[-5:] if ob_bearish else []
                indicators['ob_bullish'] = indicators['order_blocks_bullish']
                indicators['ob_bearish'] = indicators['order_blocks_bearish']
                
                # 3. Break of Structure (BOS)
                bos_list = []
                lookback = 20
                for i in range(lookback, len(df) - 2):
                    window = df.iloc[i-lookback:i]
                    swing_high = float(window['high'].max())
                    swing_low = float(window['low'].min())
                    
                    # Bullish BOS: Close breaks above previous swing high
                    if df.iloc[i]['close'] > swing_high:
                        bos_list.append({'direction': 'bullish', 'price': swing_high, 'index': i})
                    # Bearish BOS: Close breaks below previous swing low
                    elif df.iloc[i]['close'] < swing_low:
                        bos_list.append({'direction': 'bearish', 'price': swing_low, 'index': i})
                
                indicators['bos'] = bos_list[-10:] if bos_list else []
                
                # 4. Change of Character (CHoCH) - similar to BOS but for reversals
                choch_list = []
                # Detect trend direction changes
                if len(df) >= 30:
                    for i in range(25, len(df) - 2):
                        # Check for higher high/higher low vs lower high/lower low patterns
                        recent = df.iloc[i-5:i+1]
                        prev = df.iloc[i-15:i-5]
                        
                        recent_hh = recent['high'].max() > prev['high'].max()
                        recent_ll = recent['low'].min() < prev['low'].min()
                        
                        if recent_hh and not recent_ll:
                            choch_list.append({'direction': 'bullish', 'index': i})
                        elif recent_ll and not recent_hh:
                            choch_list.append({'direction': 'bearish', 'index': i})
                
                indicators['choch'] = choch_list[-5:] if choch_list else []
                
                # 5. Equal Highs / Equal Lows (EQH/EQL) - Liquidity pools
                eqh_list = []
                eql_list = []
                tolerance = atr_val * 0.3  # 30% of ATR tolerance
                
                for i in range(5, len(df) - 1):
                    for j in range(max(0, i - 20), i - 3):
                        # Equal Highs
                        if abs(df.iloc[i]['high'] - df.iloc[j]['high']) < tolerance:
                            eqh_list.append({
                                'price': float(df.iloc[i]['high']),
                                'level': float(df.iloc[i]['high']),
                                'index': i
                            })
                            break
                        # Equal Lows
                        if abs(df.iloc[i]['low'] - df.iloc[j]['low']) < tolerance:
                            eql_list.append({
                                'price': float(df.iloc[i]['low']),
                                'level': float(df.iloc[i]['low']),
                                'index': i
                            })
                            break
                
                indicators['eqh'] = eqh_list[-5:] if eqh_list else []
                indicators['equal_highs'] = indicators['eqh']
                indicators['eql'] = eql_list[-5:] if eql_list else []
                indicators['equal_lows'] = indicators['eql']
                
                # 6. Liquidity Sweeps
                sweeps = []
                for i in range(10, len(df) - 1):
                    window = df.iloc[i-10:i]
                    prev_high = float(window['high'].max())
                    prev_low = float(window['low'].min())
                    
                    current = df.iloc[i]
                    # Bullish sweep: wick below previous low, close above it
                    if current['low'] < prev_low and current['close'] > prev_low:
                        sweeps.append({'direction': 'bullish', 'price': prev_low, 'index': i})
                    # Bearish sweep: wick above previous high, close below it
                    if current['high'] > prev_high and current['close'] < prev_high:
                        sweeps.append({'direction': 'bearish', 'price': prev_high, 'index': i})
                
                indicators['sweeps'] = sweeps[-5:] if sweeps else []
                
                # 7. Premium/Discount Zone (closed bars only — B3)
                if len(df) >= 51:
                    lookback_window = df.iloc[-51:-1]
                    range_high = float(lookback_window['high'].max())
                    range_low = float(lookback_window['low'].min())
                    range_mid = (range_high + range_low) / 2
                    current_price = float(df.iloc[-2]['close'])
                    
                    if current_price > range_mid + (range_high - range_mid) * 0.2:
                        indicators['premium_discount_zone'] = 'PREMIUM'
                        indicators['zone'] = 'PREMIUM'
                    elif current_price < range_mid - (range_mid - range_low) * 0.2:
                        indicators['premium_discount_zone'] = 'DISCOUNT'
                        indicators['zone'] = 'DISCOUNT'
                    else:
                        indicators['premium_discount_zone'] = 'EQUILIBRIUM'
                        indicators['zone'] = 'EQUILIBRIUM'
                else:
                    indicators['premium_discount_zone'] = 'EQUILIBRIUM'
                    indicators['zone'] = 'EQUILIBRIUM'
                
                logger.debug(f"SMC Indicators for {symbol}: FVG_bull={len(indicators.get('fvg_bullish', []))}, FVG_bear={len(indicators.get('fvg_bearish', []))}, OB_bull={len(indicators.get('ob_bullish', []))}, OB_bear={len(indicators.get('ob_bearish', []))}, BOS={len(indicators.get('bos', []))}, Zone={indicators.get('zone', 'N/A')}")
                
            except Exception as e:
                logger.error(f"Error calculating indicators: {e}")
            
            return {
                'df': df,
                'index': len(df) - 1,
                'indicators': indicators
            }
            
        except Exception as e:
            logger.error(f"Error getting market data for {symbol}: {e}")
            return None
    
    def _check_cooldown(self, symbol: str) -> bool:
        """
        Check if enough time has passed since last signal.
        
        Args:
            symbol: Trading symbol
            
        Returns:
            True if cooldown period has passed
        """
        if symbol not in self._last_signal_time:
            return True
        
        elapsed = (datetime.now(timezone.utc) - self._last_signal_time[symbol]).total_seconds()
        return elapsed >= self.signal_cooldown
    
    async def _close_all_positions(self) -> None:
        """Close all open positions."""
        try:
            # strict: a failed read must be logged, not look like "nothing to close"
            positions = await self.position_manager.get_open_positions(strict=True)
            
            for pos in positions:
                try:
                    result = await self.order_executor.close_position(
                        ticket=pos['ticket'],
                        symbol=pos['symbol'],
                        volume=pos['volume'],
                        position_type=pos['type']
                    )
                    
                    if result['success']:
                        logger.info(f"✅ Closed position {pos['ticket']}")
                    else:
                        logger.error(f"❌ Failed to close position {pos['ticket']}: {result.get('error')}")
                
                except Exception as e:
                    logger.error(f"Error closing position {pos['ticket']}: {e}")
        
        except Exception as e:
            logger.error(f"Error getting positions for closure: {e}")
    
    async def _log_signal(
        self,
        symbol: str,
        strategy: BaseStrategy,
        signal,
        executed: bool,
        reason: str = ""
    ) -> None:
        """
        Log signal to database.
        
        Args:
            symbol: Trading symbol
            strategy: Strategy instance
            signal: Strategy signal
            executed: Whether signal was executed
            reason: Reason if not executed
        """
        if self.signal_repo is None:
            return
        
        # Map timeframe int to string
        tf_int = getattr(strategy, 'timeframe', 15)
        tf_map = {1: "M1", 5: "M5", 15: "M15", 30: "M30", 16385: "H1", 16388: "H4", 16408: "D1", 60: "H1", 240: "H4", 1440: "D1"}
        tf_str = tf_map.get(tf_int, f"TF{tf_int}")
        
        # Check if position exists for this symbol
        has_position = False
        position_count = 0
        try:
            if self.position_repo:
                open_positions = await self.position_repo.get_open_positions()
                symbol_positions = [p for p in open_positions if p.get('symbol') == symbol]
                has_position = len(symbol_positions) > 0
                position_count = len(symbol_positions)
        except Exception as e:
            logger.debug(f"Could not check positions: {e}")
        
        try:
            signal_metadata = getattr(signal, "metadata", {}) or {}
            signal_reasons = signal.reasons if hasattr(signal, 'reasons') else []

            indicators_snapshot: Dict[str, Any] = {}
            for key, value in signal_metadata.items():
                if value is None:
                    continue
                if isinstance(value, bool):
                    indicators_snapshot[key] = value
                elif isinstance(value, (int, float)):
                    if isinstance(value, float) and not math.isfinite(value):
                        continue
                    indicators_snapshot[key] = round(float(value), 6)
                elif isinstance(value, str):
                    indicators_snapshot[key] = value

            rr_value = getattr(signal, "risk_reward_ratio", None)
            if rr_value is None:
                rr_value = signal_metadata.get("rr")

            signal_log = {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "symbol": symbol,
                "signal": signal.signal.value,
                "strategy_name": strategy.get_name(),
                "timeframe": tf_str,
                "confidence": signal.confidence,
                "current_price": signal.entry_price,  # Changed from 'entry_price' to 'current_price'
                "entry_price": signal.entry_price,
                "stop_loss": signal.stop_loss,
                "stop_loss_price": signal.stop_loss,
                "take_profit": signal.take_profit,
                "take_profit_price": signal.take_profit,
                "rr_ratio": rr_value,
                "signal_executed": executed,
                "reason": reason if not executed else f"Trade executed successfully - {signal.signal.value} at {signal.entry_price:.5f}" if signal.entry_price is not None else f"Trade executed successfully - {signal.signal.value}",
                "reasons": signal_reasons,
                "strategy_metadata": signal_metadata,
                "indicators_snapshot": indicators_snapshot,
                "has_position": has_position,
                "position_count": position_count
            }
            
            await self.signal_repo.save_signal(signal_log)
        
        except Exception as e:
            logger.error(f"Error logging signal: {e}")
    
    async def get_status(self) -> Dict[str, Any]:
        """
        Get current trading engine status.

        Returns:
            Status dictionary
        """
        mt5_message: Optional[str] = self._last_status_message
        stored_credentials = getattr(self.mt5_conn, "_credentials", None) or {}
        health = await self.mt5_conn.health_check()

        account_balance = health.get("balance")
        server = health.get("server") or stored_credentials.get("server")
        connection_type = health.get("type") or self.mt5_conn.connection_type
        mt5_connected = bool(health.get("connected"))

        if not mt5_connected:
            mt5_message = health.get("error") or mt5_message or "Not connected"
        elif health.get("error") and not mt5_message:
            mt5_message = health.get("error")

        positions = await self.position_manager.get_open_positions()
        total_pnl = sum(p.get('profit', 0.0) for p in positions)

        active_strategies = []
        active_symbols = []
        for symbol, strategies in self._active_strategies.items():
            active_symbols.append(symbol)
            for strategy in strategies:
                strategy_name = strategy.get_name()
                if strategy_name not in active_strategies:
                    active_strategies.append(strategy_name)

        return {
            "is_running": self._is_running,
            "active_strategies": active_strategies,
            "active_symbols": active_symbols,
            "open_positions": len(positions),
            "total_pnl": round(total_pnl, 2),
            "mt5_connected": mt5_connected,
            "connection_type": connection_type,
            "server": server,
            "mt5_message": mt5_message,
            "account_balance": account_balance
        }
    
    async def get_active_positions(self) -> List[Dict[str, Any]]:
        """
        Get current active positions.
        
        Returns:
            List of position dictionaries
        """
        try:
            positions = await self.position_manager.get_open_positions()
            return positions
        except Exception as e:
            logger.error(f"Error getting active positions: {e}")
            return []


# Global engine instance
_live_trading_engine: Optional[LiveTradingEngine] = None
_engine_lock = asyncio.Lock()


async def get_live_trading_engine() -> LiveTradingEngine:
    """
    Get global live trading engine instance.
    FastAPI dependency.
    """
    global _live_trading_engine

    async with _engine_lock:
        if _live_trading_engine is None:
            # Get dependencies
            mt5_conn = await get_mt5_connection()

            # Get repositories (optional)
            from database.connection import get_database
            db = await get_database()

            signal_repo = None
            trade_repo = None
            validation_repo = None

            if db is not None:
                from database.repositories import SignalRepository, TradeRepository
                signal_repo = SignalRepository(db)
                trade_repo = TradeRepository(db)
                try:
                    from database.repositories.validation_repository import ValidationRepository
                    validation_repo = ValidationRepository(db)
                except Exception as _vr_err:
                    logger.warning(f"ValidationRepository unavailable: {_vr_err}")

            _live_trading_engine = LiveTradingEngine(
                mt5_connection=mt5_conn,
                signal_repo=signal_repo,
                trade_repo=trade_repo,
                validation_repo=validation_repo,
            )

    return _live_trading_engine

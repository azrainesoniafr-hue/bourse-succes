"""
Strategy Validator — implements the 4 anti-overfit tests.

Tests:
  1. In-Sample Excellence       — full period backtest on CSV data
  2. In-Sample Permutation Test — shuffle returns, p-value < 0.05
  3. Walk-Forward Test          — 3-month train + 1-month OOS, rolling by 1 month
  4. Walk-Forward Permutation   — permutation on each OOS period

Calls strategy.analyze(df, index, indicators, **kwargs) exactly as
BacktestEngine._simulate_trading() does.  No MT5 required.
"""
from typing import Dict, List, Optional, Any, Tuple
from datetime import datetime, timezone, timedelta
from dateutil.relativedelta import relativedelta
import logging
import random
import math

import pandas as pd
import numpy as np

from strategies.strategy_factory import StrategyFactory

from .data_loader import CSVDataLoader
from .performance_calculator import (
    compute_metrics,
    run_permutation_test,
    compute_sharpe,
    N_PERMUTATIONS_DEFAULT,
)

logger = logging.getLogger("strategy_validator")

# ── Execution specs (from BacktestEngine.SYMBOL_EXECUTION) ──────────────────
_SYMBOL_SPECS: Dict[str, Dict[str, float]] = {
    "EURUSD":    {"spread": 1.0,  "pip": 0.0001, "pip_val": 10.0},
    "GBPUSD":    {"spread": 1.2,  "pip": 0.0001, "pip_val": 10.0},
    "AUDUSD":    {"spread": 1.2,  "pip": 0.0001, "pip_val": 10.0},
    "NZDUSD":    {"spread": 1.5,  "pip": 0.0001, "pip_val": 10.0},
    "USDJPY":    {"spread": 1.0,  "pip": 0.01,   "pip_val": 6.7},
    "EURJPY":    {"spread": 1.5,  "pip": 0.01,   "pip_val": 6.7},
    "GBPJPY":    {"spread": 2.0,  "pip": 0.01,   "pip_val": 6.7},
    "XAUUSD":    {"spread": 3.0,  "pip": 0.1,    "pip_val": 10.0},
    "XAGUSD":    {"spread": 3.0,  "pip": 0.01,   "pip_val": 50.0},
    "US30.cash": {"spread": 2.0,  "pip": 1.0,    "pip_val": 1.0},
    "US100.cash":{"spread": 2.0,  "pip": 1.0,    "pip_val": 1.0},
    "BTCUSD":    {"spread": 5.0,  "pip": 0.01,   "pip_val": 1.0},
}
_DEFAULT_SPEC = {"spread": 1.5, "pip": 0.0001, "pip_val": 10.0}

# Approval thresholds
THRESHOLD_IS_SHARPE      = 0.5    # In-sample Sharpe must exceed this
THRESHOLD_IS_PVALUE      = 0.05   # IS bootstrap p-value (full period → high power)
THRESHOLD_WF_PVALUE      = 0.15   # WF bootstrap p-value (per-window → fewer trades → more noise)
THRESHOLD_WF_PASS_RATE   = 0.50   # ≥50% of OOS windows must be profitable
# Legacy alias kept for reference
THRESHOLD_PVALUE         = THRESHOLD_IS_PVALUE

# Walk-forward window sizes (calendar months)
WF_TRAIN_MONTHS = 3
WF_TEST_MONTHS  = 1

# Simulation parameters
INITIAL_CAPITAL   = 10_000.0
RISK_PCT          = 0.5   # 0.5% per trade
WARMUP_BARS       = 50    # Skip first N bars for indicator warm-up
COOLDOWN_BARS     = 16    # Bars between trades (≈4 h for M15)
SMC_STRATEGIES = {
    "SMC_ICT_BEST", "SMC_ICT_LIQUIDITY", "SMC_ICT", "ICT_KILLZONE_JUDAS",
    "TRADING_SASHA", "TJR", "TJR_STRATEGY", "SILVER_BULLET",
    "BB_SQUEEZE_SCALPING", "LIQUIDITY_SWEEP",
    # ORB needs M5 bars to build 07:00-07:15 opening range (requires ≥2 bars)
    # and H4 for trend alignment — same MTF pattern as SMC strategies
    "ORB_LONDON_OPEN",
    # VolumeProfile uses df_h4 for Step4 trend filter (BULL/BEAR/NEUTRAL) in live trading.
    # Without H4, _h4_trend() returns "NEUTRAL" always → no blocking → more trades →
    # validation results NOT representative of live behavior.
    "VOLUME_PROFILE", "VolumeProfile_FTMO",
    # TREND_RSI_PULLBACK uses H4 trend (BULL/BEAR/NEUTRAL) as primary regime filter.
    # Without H4, all regimes fall through to NEUTRAL mean-reversion mode.
    "TREND_RSI_PULLBACK",
}


class StrategyValidator:
    """Run the 4 anti-overfit validation tests for one strategy × symbol pair."""

    _daily_cap_dicts: Optional[List] = None  # cached refs to module _daily_signals dicts

    def __init__(self, data_loader: Optional[CSVDataLoader] = None):
        self.loader = data_loader or CSVDataLoader()

    # ── Public entry point ───────────────────────────────────────────────────

    def validate(
        self,
        strategy_name: str,
        symbol: str,
        progress_callback: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """
        Run all 4 tests and return a consolidated validation result dict.
        Returns None tests on error (no data, strategy not found).
        progress_callback(pct: int): optional callable, receives 0-100 progress.
        """
        self._progress_cb = progress_callback  # store for _simulate to use
        logger.info(f"[Validator] Starting validation: {strategy_name} × {symbol}")

        # Load data
        df_m15 = self.loader.load(symbol, "M15")
        df_h4  = self.loader.load(symbol, "H4")
        df_m5  = self.loader.load(symbol, "M5")

        if df_m15 is None or len(df_m15) < WARMUP_BARS + 20:
            return self._error_result(strategy_name, symbol, "Insufficient M15 data")

        # Create strategy instance
        strategy = StrategyFactory.create(
            strategy_name=strategy_name,
            symbol=symbol,
            timeframe=15,
            parameters={"risk_per_trade": RISK_PCT}
        )
        if strategy is None:
            return self._error_result(strategy_name, symbol, f"Strategy {strategy_name} not found")

        use_mtf = strategy_name in SMC_STRATEGIES

        def _cb(pct: int) -> None:
            if self._progress_cb:
                self._progress_cb(pct)

        # ── Test 1: In-Sample (0-50%) ─────────────────────────────────────
        logger.info(f"[Validator] Test 1 — In-Sample: {strategy_name} {symbol}")
        _cb(0)
        is_trades = self._simulate(strategy, df_m15, df_h4, df_m5, symbol, use_mtf,
                                   bar_progress_start=0, bar_progress_end=50,
                                   bar_progress_cb=_cb)
        is_metrics = compute_metrics(is_trades, INITIAL_CAPITAL)
        _cb(50)

        # ── Test 2: In-Sample Permutation (50-55%) ────────────────────────
        logger.info(f"[Validator] Test 2 — Permutation: {strategy_name} {symbol}")
        is_perm = run_permutation_test(is_metrics["trade_returns"], N_PERMUTATIONS_DEFAULT)
        _cb(55)

        # ── Test 3: Walk-Forward (55-95%) ──────────────────────────────────
        logger.info(f"[Validator] Test 3 — Walk-Forward: {strategy_name} {symbol}")
        wf_result = self._walk_forward(strategy, strategy_name, df_m15, df_h4, df_m5,
                                        symbol, use_mtf, progress_cb=_cb,
                                        prog_start=55, prog_end=95)

        # ── Test 4: Walk-Forward Permutation ─────────────────────────────
        logger.info(f"[Validator] Test 4 — WF Permutation: {strategy_name} {symbol}")
        wf_perm_pvalue = self._wf_permutation(wf_result["oos_returns_list"])

        # ── Approval decision ─────────────────────────────────────────────
        approved = (
            is_metrics["sharpe"]           >= THRESHOLD_IS_SHARPE
            and is_perm["p_value"]         <  THRESHOLD_IS_PVALUE
            and wf_result["pass_rate"]     >= THRESHOLD_WF_PASS_RATE
            and wf_perm_pvalue             <  THRESHOLD_WF_PVALUE
        )

        result = {
            "strategy_name":  strategy_name,
            "symbol":         symbol,
            "validated_at":   datetime.now(timezone.utc).isoformat(),
            "data_rows_used": len(df_m15),
            "walk_forward_windows": wf_result["n_windows"],
            "tests": {
                "in_sample_sharpe":      is_metrics["sharpe"],
                "in_sample_p_value":     is_perm["p_value"],
                "in_sample_max_dd":      is_metrics["max_drawdown"],
                "in_sample_win_rate":    is_metrics["win_rate"],
                "in_sample_trades":      is_metrics["total_trades"],
                "walk_forward_sharpe":   wf_result["wf_sharpe"],
                "walk_forward_pass_rate": wf_result["pass_rate"],
                "walk_forward_p_value":  wf_perm_pvalue,
                "max_drawdown":          is_metrics["max_drawdown"],
                "approved":              approved,
                "leaderboard_rank":      None,
            },
            "wf_window_sharpes": wf_result["window_sharpes"],
            "equity_curve":      is_metrics["equity_curve"][:500],  # cap for DB
            "error":             None,
        }
        logger.info(
            f"[Validator] Done: {strategy_name}×{symbol} — "
            f"IS Sharpe={is_metrics['sharpe']:.2f} p={is_perm['p_value']:.3f} "
            f"WF={wf_result['wf_sharpe']:.2f} pass={wf_result['pass_rate']:.0%} "
            f"WFp={wf_perm_pvalue:.3f} → {'✅ APPROVED' if approved else '❌ FAILED'}"
        )
        return result

    # ── Simulation loop ──────────────────────────────────────────────────────

    @staticmethod
    def _ensure_atr_column(df: pd.DataFrame, n: int = 14) -> pd.DataFrame:
        """
        Pre-compute ATR and add it as a column if not already present.
        Strategies call _atr(df_slice) which checks `"atr" in df.columns` first.
        Pre-computing avoids O(n²) recomputation from a growing slice each bar.
        """
        if "atr" not in df.columns:
            hl = df["high"] - df["low"]
            hc = (df["high"] - df["close"].shift()).abs()
            lc = (df["low"]  - df["close"].shift()).abs()
            df = df.copy()
            df["atr"] = pd.concat([hl, hc, lc], axis=1).max(axis=1).rolling(n).mean()
        return df

    def _simulate(
        self,
        strategy,
        df_m15: pd.DataFrame,
        df_h4: Optional[pd.DataFrame],
        df_m5: Optional[pd.DataFrame],
        symbol: str,
        use_mtf: bool,
        start_idx: int = 0,
        end_idx: Optional[int] = None,
        bar_progress_cb: Optional[Any] = None,
        bar_progress_start: int = 0,
        bar_progress_end: int = 100,
    ) -> List[Dict[str, Any]]:
        """
        Lightweight simulation loop — mirrors BacktestEngine._simulate_trading().
        Returns list of trade dicts.
        bar_progress_cb: optional callable(pct) called every ~20k bars.
        bar_progress_start/end: maps bar progress to a pct sub-range.
        """
        # Pre-compute ATR on the full m15 frame so strategy _atr() calls are O(1)
        # (avoids the O(n²) growing-slice recomputation for 145k-bar datasets)
        df_m15 = self._ensure_atr_column(df_m15)

        if end_idx is None:
            end_idx = len(df_m15)

        spec = _SYMBOL_SPECS.get(symbol, _DEFAULT_SPEC)
        pip  = spec["pip"]
        pv   = spec["pip_val"]   # $/pip/lot
        half_spread = spec["spread"] * pip / 2.0

        trades: List[Dict[str, Any]] = []
        capital   = INITIAL_CAPITAL
        position  = None
        last_exit = start_idx - COOLDOWN_BARS

        actual_start = max(start_idx, WARMUP_BARS)
        _last_sim_date = None

        # Pre-compute monotonic MTF index pointers for O(n) total slicing.
        # Avoids O(n) boolean filter per bar (which would be O(n²) total).
        _h4_idx = df_h4.index if df_h4 is not None else None
        _m5_idx = df_m5.index if df_m5 is not None else None
        _h4_pos = 0
        _m5_pos = 0
        _h4_len = len(df_h4) if df_h4 is not None else 0
        _m5_len = len(df_m5) if df_m5 is not None else 0

        _total_bars = max(end_idx - actual_start, 1)
        _prog_range = bar_progress_end - bar_progress_start
        _last_pct   = bar_progress_start

        for i in range(actual_start, end_idx):
            # Report bar-level progress every 10k bars
            if bar_progress_cb and (i - actual_start) % 10000 == 0:
                _pct = bar_progress_start + int(
                    (i - actual_start) / _total_bars * _prog_range
                )
                if _pct != _last_pct:
                    bar_progress_cb(_pct)
                    _last_pct = _pct

            bar = df_m15.iloc[i]
            price = float(bar["close"])
            t = df_m15.index[i]

            # Skip Sunday
            if hasattr(t, "weekday") and t.weekday() == 6:
                continue

            # Reset strategy daily signal caps at each new simulated day.
            # Strategies use date.today() (wall-clock) for caps; we reset their
            # module-level counters so each simulated day gets a fresh cap.
            try:
                _sim_date = t.date()
            except Exception:
                _sim_date = t.to_pydatetime().date()
            if _sim_date != _last_sim_date:
                self._reset_strategy_daily_caps()
                _last_sim_date = _sim_date

            # ── Check exit ───────────────────────────────────────────────
            if position is not None:
                exit_reason = self._check_exit(position, bar)
                if exit_reason:
                    if exit_reason == "take_profit":
                        exit_price = position["tp"]
                    elif exit_reason == "stop_loss":
                        exit_price = position["sl"]
                    else:
                        exit_price = price
                    pnl, ret = self._calc_pnl(position, exit_price, pv)
                    trades.append({
                        "entry_time":  position["entry_time"],
                        "exit_time":   t,
                        "entry_price": position["entry_price"],
                        "exit_price":  exit_price,
                        "pnl":         pnl,
                        "return_pct":  ret,
                        "exit_reason": exit_reason,
                        "lot_size":    position["lots"],
                    })
                    capital += pnl
                    position = None
                    last_exit = i
                    continue

            # ── Cooldown ─────────────────────────────────────────────────
            if position is not None or (i - last_exit) < COOLDOWN_BARS:
                continue

            # ── Build indicators dict ────────────────────────────────────
            bar_indicators = {}
            for col in ("atr", "rsi", "sma_20", "sma_50"):
                if col in df_m15.columns:
                    val = df_m15[col].iloc[i]
                    if pd.notna(val):
                        bar_indicators[col] = float(val)

            # Slice df to current bar so strategy.analyze() sees .iloc[-1] = bar i
            df_slice = df_m15.iloc[:i + 1]

            kwargs: Dict[str, Any] = {"current_time": t}
            if use_mtf:
                if df_h4 is not None:
                    # Advance pointer monotonically — O(1) amortized per bar
                    while _h4_pos < _h4_len and _h4_idx[_h4_pos] <= t:
                        _h4_pos += 1
                    kwargs["df_h4"] = df_h4.iloc[:_h4_pos]
                if df_m5 is not None:
                    while _m5_pos < _m5_len and _m5_idx[_m5_pos] <= t:
                        _m5_pos += 1
                    kwargs["df_m5"] = df_m5.iloc[:_m5_pos]

            # ── Signal ───────────────────────────────────────────────────
            try:
                sig = strategy.analyze(df=df_slice, index=i,
                                       indicators=bar_indicators, **kwargs)
            except Exception as e:
                logger.debug(f"analyze() error at bar {i}: {e}")
                continue

            # Normalize signal to string (handles both enum and string signals)
            _sig_str = getattr(sig.signal, "value", str(sig.signal)).upper()
            if _sig_str == "HOLD":
                continue
            # validate_signal() is intentionally skipped here — it enforces
            # live-trading geometry checks (entry_price != None, SL/TP bounds)
            # that don't apply in backtest simulation mode.
            if sig.stop_loss is None or sig.take_profit is None:
                continue

            # ── Open position ────────────────────────────────────────────
            direction = "buy" if _sig_str == "BUY" else "sell"
            if direction == "buy":
                entry = price + half_spread
            else:
                entry = price - half_spread

            sl_dist = abs(entry - sig.stop_loss)
            if sl_dist < pip * 2:
                continue

            # Lot sizing: risk_amount / (sl_pips × pip_value)
            risk_amount = capital * (RISK_PCT / 100.0)
            sl_pips = sl_dist / pip
            lots = risk_amount / max(sl_pips * pv, 1e-10)
            lots = max(0.01, min(lots, 2.0))

            position = {
                "direction":   direction,
                "entry_price": entry,
                "sl":          sig.stop_loss,
                "tp":          sig.take_profit,
                "lots":        lots,
                "entry_time":  t,
                "pip":         pip,   # symbol-specific pip size for P&L calculation
            }

        # Force-close remaining position at last bar
        if position is not None and end_idx > 0:
            final_price = float(df_m15["close"].iloc[end_idx - 1])
            pnl, ret = self._calc_pnl(position, final_price, pv)
            trades.append({
                "entry_time":  position["entry_time"],
                "exit_time":   df_m15.index[end_idx - 1],
                "entry_price": position["entry_price"],
                "exit_price":  final_price,
                "pnl":         pnl,
                "return_pct":  ret,
                "exit_reason": "end_of_period",
                "lot_size":    position["lots"],
            })

        return trades

    def _check_exit(self, position: Dict, bar: pd.Series) -> Optional[str]:
        """Return 'stop_loss', 'take_profit', or None."""
        hi = float(bar["high"])
        lo = float(bar["low"])
        sl = position["sl"]
        tp = position["tp"]
        if position["direction"] == "buy":
            sl_hit = lo <= sl
            tp_hit = hi >= tp
        else:
            sl_hit = hi >= sl
            tp_hit = lo <= tp
        if sl_hit and tp_hit:
            return "stop_loss"  # worst case
        if sl_hit:
            return "stop_loss"
        if tp_hit:
            return "take_profit"
        return None

    def _calc_pnl(
        self, position: Dict, exit_price: float, pip_value: float
    ) -> Tuple[float, float]:
        entry = position["entry_price"]
        lots  = position["lots"]
        pip   = position.get("pip", _DEFAULT_SPEC["pip"])  # symbol-specific pip size

        if position["direction"] == "buy":
            pips = (exit_price - entry) / max(pip, 1e-12)
        else:
            pips = (entry - exit_price) / max(pip, 1e-12)

        pnl = pips * pip_value * lots
        ret = pnl / INITIAL_CAPITAL * 100.0
        return round(pnl, 4), round(ret, 6)

    # ── Walk-Forward ─────────────────────────────────────────────────────────

    def _walk_forward(
        self,
        strategy,
        strategy_name: str,
        df_m15: pd.DataFrame,
        df_h4: Optional[pd.DataFrame],
        df_m5: Optional[pd.DataFrame],
        symbol: str,
        use_mtf: bool,
        progress_cb: Optional[Any] = None,
        prog_start: int = 55,
        prog_end: int = 95,
    ) -> Dict[str, Any]:
        """
        Rolling walk-forward:
          - Train: 3 months (unused in validation — we just test OOS)
          - Test (OOS): 1 month
          - Step: 1 month
        """
        if df_m15.empty:
            return {"wf_sharpe": 0.0, "pass_rate": 0.0, "n_windows": 0,
                    "window_sharpes": [], "oos_returns_list": []}

        start_dt = df_m15.index[0]
        end_dt   = df_m15.index[-1]

        # Derive number of OOS months available
        total_months = (end_dt.year - start_dt.year) * 12 + (end_dt.month - start_dt.month)
        if total_months < WF_TRAIN_MONTHS + WF_TEST_MONTHS:
            return {"wf_sharpe": 0.0, "pass_rate": 0.0, "n_windows": 0,
                    "window_sharpes": [], "oos_returns_list": []}

        expected_windows = max(total_months - WF_TRAIN_MONTHS, 1)
        window_sharpes: List[float] = []
        oos_returns_list: List[List[float]] = []

        cursor = start_dt
        n_windows = 0

        while True:
            # Train window: [cursor, cursor + 3 months)  — create strategy fresh
            train_end = cursor + relativedelta(months=WF_TRAIN_MONTHS)
            oos_start = train_end
            oos_end   = oos_start + relativedelta(months=WF_TEST_MONTHS)

            if oos_end > end_dt:
                break

            # Slice OOS data
            oos_mask = (df_m15.index >= oos_start) & (df_m15.index < oos_end)
            df_oos = df_m15[oos_mask]

            if len(df_oos) < 20:
                cursor += relativedelta(months=1)
                continue

            # Re-create strategy for this window (fresh parameters)
            strat_window = StrategyFactory.create(
                strategy_name=strategy_name,
                symbol=symbol,
                timeframe=15,
                parameters={"risk_per_trade": RISK_PCT}
            )
            if strat_window is None:
                cursor += relativedelta(months=1)
                continue

            # Get OOS row indices in full df
            oos_start_idx = df_m15.index.get_loc(df_oos.index[0])
            oos_end_idx   = oos_start_idx + len(df_oos)

            oos_trades = self._simulate(
                strat_window, df_m15, df_h4, df_m5, symbol, use_mtf,
                start_idx=oos_start_idx,
                end_idx=oos_end_idx,
            )
            oos_metrics = compute_metrics(oos_trades, INITIAL_CAPITAL)
            sharpe = oos_metrics["sharpe"]
            window_sharpes.append(sharpe)
            oos_returns_list.append(oos_metrics["trade_returns"])
            n_windows += 1

            if progress_cb:
                _pct = prog_start + int(n_windows / expected_windows * (prog_end - prog_start))
                progress_cb(min(_pct, prog_end))

            cursor += relativedelta(months=1)

        if n_windows == 0:
            return {"wf_sharpe": 0.0, "pass_rate": 0.0, "n_windows": 0,
                    "window_sharpes": [], "oos_returns_list": []}

        arr = np.array(window_sharpes)
        wf_sharpe  = float(arr.mean())
        pass_rate  = float((arr > 0).mean())

        return {
            "wf_sharpe":       round(wf_sharpe, 4),
            "pass_rate":       round(pass_rate, 4),
            "n_windows":       n_windows,
            "window_sharpes":  [round(s, 4) for s in window_sharpes],
            "oos_returns_list": oos_returns_list,
        }

    def _wf_permutation(
        self,
        oos_returns_list: List[List[float]],
        n_permutations: int = N_PERMUTATIONS_DEFAULT,
    ) -> float:
        """
        Bootstrap significance test on each OOS window, return median p-value.
        p_value per window = fraction of bootstrapped Sharpes <= 0.
        Returns median across all OOS windows.
        If no OOS data, return 1.0 (fail).

        Bootstrap (with replacement) is used instead of shuffling because
        Sharpe ratio is invariant to permutation of returns.
        """
        if not oos_returns_list:
            return 1.0

        p_values = []
        rng = np.random.default_rng(99)
        for returns in oos_returns_list:
            arr = np.asarray(returns, dtype=float)
            arr = arr[np.isfinite(arr)]
            if len(arr) < 2:
                p_values.append(1.0)
                continue
            n = len(arr)
            bootstrap_sharpes = np.empty(n_permutations)
            for k in range(n_permutations):
                sample = arr[rng.integers(0, n, size=n)]
                bootstrap_sharpes[k] = compute_sharpe(sample)
            p_values.append(float(np.mean(bootstrap_sharpes <= 0)))

        return round(float(np.median(p_values)), 4)

    # ── Helpers ──────────────────────────────────────────────────────────────

    # Cache of module-level daily-cap dicts (populated lazily once)
    _daily_cap_dicts: Optional[List] = None

    def _reset_strategy_daily_caps(self) -> None:
        """
        Reset per-day signal counters in all strategy implementation modules.
        Strategies use date.today() (wall-clock) for daily caps; in simulation
        we clear their module-level counters at each new simulated day.
        Handles both _daily_signals (most strategies) and _daily_traded (ORB).
        Module scan is cached after first call for O(1) subsequent resets.
        """
        if StrategyValidator._daily_cap_dicts is None:
            dicts = []
            try:
                import pkgutil
                import importlib
                import strategies.implementations as _impls
                for _info in pkgutil.iter_modules(_impls.__path__):
                    try:
                        _mod = importlib.import_module(
                            f"strategies.implementations.{_info.name}"
                        )
                        # _daily_signals: most strategies (VP, ICT, etc.)
                        if hasattr(_mod, "_daily_signals"):
                            dicts.append(_mod._daily_signals)
                        # _daily_traded: ORB_LONDON_OPEN uses a bool dict
                        if hasattr(_mod, "_daily_traded"):
                            dicts.append(_mod._daily_traded)
                    except Exception:
                        pass
            except Exception as e:
                logger.debug(f"[Validator] daily cap init error: {e}")
            StrategyValidator._daily_cap_dicts = dicts

        for d in StrategyValidator._daily_cap_dicts:
            d.clear()

    def _error_result(self, strategy_name: str, symbol: str, msg: str) -> Dict[str, Any]:
        logger.warning(f"[Validator] Error {strategy_name}×{symbol}: {msg}")
        return {
            "strategy_name": strategy_name,
            "symbol":        symbol,
            "validated_at":  datetime.now(timezone.utc).isoformat(),
            "data_rows_used": 0,
            "walk_forward_windows": 0,
            "tests": {
                "in_sample_sharpe":      0.0,
                "in_sample_p_value":     1.0,
                "in_sample_max_dd":      0.0,
                "in_sample_win_rate":    0.0,
                "in_sample_trades":      0,
                "walk_forward_sharpe":   0.0,
                "walk_forward_pass_rate": 0.0,
                "walk_forward_p_value":  1.0,
                "max_drawdown":          0.0,
                "approved":              False,
                "leaderboard_rank":      None,
            },
            "wf_window_sharpes": [],
            "equity_curve":      [],
            "error":             msg,
        }

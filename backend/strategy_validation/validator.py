"""
Strategy Validator — implements the 4 anti-overfit tests, then the controls of research/chalom/PLAN.md.

Tests:
  1. In-Sample Excellence       — full period backtest on CSV data
  2. In-Sample Permutation Test — shuffle returns, p-value < 0.05
  3. Walk-Forward Test          — 3-month train + 1-month OOS, rolling by 1 month
  4. Walk-Forward Permutation   — permutation on each OOS period
Controls (_trade_controls, _shuffled_prices): years, without the 5 best trades, random entries, stop and target
±20 %, the FTMO Monte Carlo (_ftmo_paths), and shuffled prices for a pair that passes everything else.
Information only (_optimise): the entry, stop and target optimiser of research/optimizer/PLAN.md on the same trades.

Calls strategy.analyze(df, index, indicators, **kwargs) exactly as
BacktestEngine._simulate_trading() does. No MT5 required.
"""
from typing import Dict, List, Optional, Any, Tuple
from datetime import datetime, timezone
from dateutil.relativedelta import relativedelta
import logging
import math
import threading
import time

import pandas as pd
import numpy as np

from strategies.strategy_factory import StrategyFactory, in_simulation, set_simulated_today
from strategies.base_strategy import BaseStrategy
from config.ftmo_rules import build_rules, pre_close_block, utc_day
from config.risk_config import M15_RISK_DRAWDOWN_PCT, M15_RISK_NORMAL_PCT
from config.settings import get_settings
from optimization.monte_carlo import MonteCarloSimulator, ftmo_risk_paths
from backtesting.engine import (
    DEFAULT_EXECUTION,
    MAX_COST_SHARE_OF_STOP,
    SYMBOL_EXECUTION,
    _TF_BAR_DURATION,
    commission_per_lot,
    cost_share_of_stop,
    spread_at,
    swap_amount,
)

from backtesting.sizing import live_lots
from strategy_lab import registry as lab_registry
from . import optimizer
from .data_loader import CSVDataLoader, ShuffledLoader
from .validation_engine import PER_TEST_TIMEOUT, SLOW_STRATEGIES, SLOW_TEST_TIMEOUT, STRATEGIES, SYMBOLS
from .forward_test import FORWARD_START
from .ftmo_simulation import challenge_attempts
from .performance_calculator import (
    compute_metrics,
    run_permutation_test,
    compute_sharpe,
    deflated_sharpe,
    pack_trades,
    weekly_returns,
    year_controls,
    N_PERMUTATIONS_DEFAULT,
)

logger = logging.getLogger("strategy_validator")


class _ValidationAborted(Exception):
    """Levée dans la boucle de simulation quand l'engine demande l'arrêt
    après un timeout (asyncio.wait_for ne peut pas tuer un thread — abort
    coopératif)."""


# ── Execution specs: single source of truth in the backtest engine ──────────
def _to_spec(e: Dict[str, float]) -> Dict[str, float]:
    return {
        "spread": e["spread_pips"], "pip": e["pip_size"],
        "pip_val": e["pip_value_per_lot"], "slippage": e["slippage_pips"],
    }


_SYMBOL_SPECS: Dict[str, Dict[str, float]] = {_sym: _to_spec(_e) for _sym, _e in SYMBOL_EXECUTION.items()}
_DEFAULT_SPEC = _to_spec(DEFAULT_EXECUTION)


def stop_value_per_lot(symbol: str, entry: float, stop: float) -> Tuple[float, float]:
    """(what the stop distance is worth on one lot, its round-trip commission): 1 R is their sum, what a trade loses
    at its stop. Criterion 13 holds the forward against the backtest in R (owner, 2026-12-16): the lot, which the
    regime filter and the drawdown cut in the backtest, drops out."""
    spec = _SYMBOL_SPECS.get(symbol, _DEFAULT_SPEC)
    return abs(entry - stop) / spec["pip"] * spec["pip_val"], commission_per_lot(symbol, entry)

# Approval thresholds
THRESHOLD_IS_SHARPE = 0.5     # In-sample Sharpe must exceed this
THRESHOLD_IS_PVALUE = 0.05    # IS bootstrap p-value (full period → high power)
THRESHOLD_WF_PVALUE = 0.05    # bootstrap p-value on all OOS trades pooled
THRESHOLD_DEFLATED_SHARPE = 0.95  # survives every trial made on these markets
# Every trial ever made counts, not only tonight's pairs: 5 560 settings were tried in research/ up to 2026-11-25
# (research/chalom/PLAN.md). With 270 the Deflated Sharpe forgave the search. Add each new study here.
# + 26 090 on 2026-11-30 (research/combos/PLAN.md): 25 680 same-symbol filters, 396 unions, 14 Chalom pairs.
# + 165 on 2026-12-06 (research/social_strategies/PLAN.md) and 54 the same day (research/repo_strategies/PLAN.md).
# + 594 the same day (research/repo_strategies/PLAN_ALL.md): 33 tqsdk, je-suis-tm and vn.py rules x 18 symbols.
# + 57 on 2026-12-07 (research/repo_strategies/PLAN_FREQTRADE.md): freqtrade-strategies on BTCUSD.
# + 580 on 2026-12-09 (research/repo_strategies/PLAN_REPOS3.md): 58 crypto-bot rules on BTCUSD, 29 x 18 symbols.
# + 6 on 2026-12-17 (research/web_sweep_2026_12_17/PLAN.md): intraday momentum on USOIL, UKOIL (x2), XAGUSD, BTCUSD.
# + 77 on 2026-12-18 (research/prop_rules_ftmo_2026_12_18/PLAN.md): 7 prop-study rules x 11 FTMO symbols.
# + 216 on 2026-12-19 (research/swing_hf_2026_12_19/PLAN.md): M1/M5 fade grid, 72 cells x 3 symbols.
# + 36 the same day (research/macro_2026_12_19/PLAN.md): 2 macro rules on FRED data x 18 symbols.
# + 7 on 2026-12-20 (research/macro_v2_2026_12_20/PLAN.md): real-yield rule x 5, H4-stop variant x 2.
# The strategy lab's trials are counted from its registry (owner, 2026-12-01): no need to add them here.
RESEARCH_TRIALS = 33_442


def validation_trials() -> int:
    """Every trial made on these markets: research, tonight's pairs and the strategy lab's settings so far."""
    try:
        lab = lab_registry.trials_total()
    except Exception as exc:   # a lab file must not stop the night's validation
        logger.warning(f"[Validator] strategy lab trials not counted: {exc!r}")
        lab = 0
    return RESEARCH_TRIALS + len(STRATEGIES) * len(SYMBOLS) + lab


N_VALIDATION_TRIALS = validation_trials()
THRESHOLD_WF_PASS_RATE = 0.50 # ≥50% of the OOS windows that traded must be profitable
# A window counts when it holds 2 trades or more (owner, 2026-12-16): months with 0 or 1 trade have no Sharpe and
# counted as losing ones, so 223 of 396 pairs could not reach 50 % whatever their edge. Approval also needs 12 of them.
WF_MIN_WINDOW_TRADES = 2
WF_MIN_TRADED_WINDOWS = 12
# Controls of research/chalom/PLAN.md stage 1, with its thresholds (point 3 of the Discord list, 2026-11-26).
THRESHOLD_YEARS_POSITIVE = 0.6    # share of the years with 10 trades or more whose mean trade is positive
THRESHOLD_RANDOM_P = 0.05         # random entries: same clock time, direction, stop, target and costs
THRESHOLD_EXITS_POSITIVE = 0.75   # stop and target 20 % nearer or further: 3 replays of 4 still positive
THRESHOLD_SHUFFLED_P = 0.05       # on shuffled prices the strategy must not gain significantly (a look-ahead would)
# FTMO Monte Carlo (optimization.monte_carlo.ftmo_risk_paths, live sizing, +10 % target), audit 2026-12-06 §3, owner
# 2026-12-06: the challenge fails in under 5 % of the paths and the 99th-percentile loss stays under 8 %. The loss is
# measured from the starting balance, as FTMO's max loss is (owner, 2026-12-16): from the peak, a path at +8 % back
# to -2 % failed, and a 0.45 R a trade strategy that never broke an account was refused (p99 9.9 %).
THRESHOLD_FTMO_BREACH = 0.05
THRESHOLD_FTMO_LOSS_P99 = 8.0
# Risk a trade the FTMO Monte Carlo tries, in order, half of it below the start like live (owner, 2026-12-17, A of
# research/filter_power_2026_12_17): the pair is judged at the first that passes, stored as ftmo_risk_pct, and live
# trades it at that risk. At live's 1 % the two criteria above refused every edge up to +0.2 R a trade.
FTMO_RISKS_PCT = (1.0, 0.5, 0.25)
FTMO_PATHS = 2_000                # 5 000 in the audit; 2 000 keeps the draw table small in a lane (RAM is the limit)
RANDOM_DRAWS = 200
SHUFFLED_YEARS = 2                # simulated after one year of shuffled warm-up
OPTIMISER_RESERVE = 120           # s left before the limit to start it: it took 5 s at most on 2 500 trades (2026-11-27)
# Legacy alias kept for reference
THRESHOLD_PVALUE = THRESHOLD_IS_PVALUE
# Below this a reported Sharpe means nothing: 2 near-identical trades gave -1100.
# Display only: approval already needs 30 trades through the Deflated Sharpe.
MIN_TRADES_FOR_SHARPE = 10

# Walk-forward window sizes (calendar months)
WF_TRAIN_MONTHS = 3
WF_TEST_MONTHS = 1

# Simulation parameters
INITIAL_CAPITAL = 10_000.0
RISK_PCT = 0.5      # strategy parameter only: sizing follows the live policy, see _simulate
WARMUP_BARS = 50    # Skip first N bars for indicator warm-up

# Stratégies déléguant à smc_ict_liquidity.get_signal() — nécessitent le
# pré-calcul calculate_indicators (sinon O(n²) → timeout 600s systématique).
SMC_PRECOMPUTE_STRATEGIES = frozenset({
    "SMC_ICT", "SMC_ICT_BOOST", "SMC_ICT_LIQUIDITY", "SMC_ICT_BEST",
})


def _replay(o, h, l, c, unusable, fill, direction, stop_frac, target_frac, cap: int, cost: float) -> np.ndarray:
    """R of trades replayed on bars with a stop and a target only.

    Filled at the open of bar `fill` plus `cost` (half spread and slippage; one figure or one a trade), the stop and the target set at fractions
    of that price. Out at the stop (at the open when it gaps through), the target, or the last close before `cap` bars,
    the end of the data or an unusable bar; the stop wins a bar that holds both. NaN when the fill bar is unusable."""
    n, span = len(o), np.arange(cap)
    out = np.full(len(fill), np.nan)
    step = max(1, 2_000_000 // cap)   # rows per block: a few arrays of 2 M cells at a time
    for a in range(0, len(fill), step):
        f, d = fill[a:a + step], direction[a:a + step]
        side_cost = cost[a:a + step] if np.ndim(cost) else cost
        idx = f[:, None] + span
        bad = idx >= n
        idx = np.minimum(idx, n - 1)
        bad |= unusable[idx]
        end = np.where(bad.any(1), bad.argmax(1), cap)
        price = o[f] + d * side_cost
        risk = stop_frac[a:a + step] * price
        stop = price - d * risk
        target = price + d * target_frac[a:a + step] * price
        buy, highs, lows = (d > 0)[:, None], h[idx], l[idx]
        hit_stop = np.where(buy, lows <= stop[:, None], highs >= stop[:, None])
        hit_target = np.where(buy, highs >= target[:, None], lows <= target[:, None])
        k_stop = np.where(hit_stop.any(1), hit_stop.argmax(1), cap)
        k_target = np.where(hit_target.any(1), hit_target.argmax(1), cap)
        rows = np.arange(len(f))
        exit_price = c[idx[rows, np.maximum(end - 1, 0)]]
        exit_price = np.where((k_target < k_stop) & (k_target < end), target, exit_price)
        gap = o[idx[rows, np.minimum(k_stop, cap - 1)]]
        stop_fill = np.where(d > 0, np.minimum(gap, stop), np.maximum(gap, stop))
        exit_price = np.where((k_stop <= k_target) & (k_stop < end), stop_fill, exit_price)
        out[a:a + step] = np.where(end > 0, (d * (exit_price - price) - side_cost) / risk, np.nan)
    return out


# backend/FTMO_SMC_ICT_BEST.py is an empty file, Docker's mount point for the repository's root file (docker-compose).
SMC_ENGINE_MISSING = "FTMO_SMC_ICT_BEST.py not importable (mount the repository's root file over the empty backend one)"


def smc_engine_loaded() -> bool:
    """Whether the SMC strategies' engine imported. Without it they return HOLD at every bar, with no error."""
    import smc_ict_liquidity_strategy
    return smc_ict_liquidity_strategy.STRATEGY_AVAILABLE


def _trade_spread(trade: Dict[str, Any], spec: Dict[str, float]) -> float:
    """Spread a simulated trade paid at its fill; the flat figure for a trade made before it was recorded."""
    spread = trade.get("spread")
    return float(spread) if spread is not None else spec["spread"] * spec["pip"]


def _finite(x: float) -> Optional[float]:
    """JSON has no NaN: the API would fail on the result."""
    return round(float(x), 4) if np.isfinite(x) else None


class StrategyValidator:
    """Run the 4 anti-overfit validation tests for one strategy × symbol pair."""

    def __init__(self, data_loader: Optional[CSVDataLoader] = None):
        self.loader = data_loader or CSVDataLoader()
        self._abort_event = threading.Event()
        self._thread = threading.local()  # a timed-out thread must keep seeing its own abort

    def request_abort(self) -> None:
        """Demande l'arrêt coopératif de la validation en cours (thread)."""
        self._abort_event.set()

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
        self._progress_cb = progress_callback
        self._abort_event = self._thread.abort = threading.Event()
        logger.info(f"[Validator] Starting validation: {strategy_name} × {symbol}")
        started = time.monotonic()

        prepared = self._prepare(strategy_name, symbol)
        if isinstance(prepared, str):
            return self._error_result(strategy_name, symbol, prepared)
        df_m15, runtime_context, strategy = prepared

        def _cb(pct: int) -> None:
            if self._progress_cb:
                self._progress_cb(pct)

        logger.info(f"[Validator] Test 1 — In-Sample: {strategy_name} {symbol}")
        _cb(0)
        is_trades = self._simulate(
            strategy=strategy,
            df_m15=df_m15,
            strategy_name=strategy_name,
            runtime_context=runtime_context,
            symbol=symbol,
            bar_progress_start=0,
            bar_progress_end=50,
            bar_progress_cb=_cb,
        )
        is_seconds = time.monotonic() - started
        first_bar, last_bar = df_m15.index[0], df_m15.index[-1]
        is_years = max((last_bar - first_bar).days / 365.25, 1 / 12)
        is_metrics = compute_metrics(is_trades, INITIAL_CAPITAL, period_years=is_years)
        _cb(50)

        logger.info(f"[Validator] Test 2 — Permutation: {strategy_name} {symbol}")
        is_perm = run_permutation_test(is_metrics["trade_returns"], N_PERMUTATIONS_DEFAULT)
        _cb(55)

        logger.info(f"[Validator] Test 3 — Walk-Forward: {strategy_name} {symbol}")
        wf_result = self._walk_forward(
            strategy_name=strategy_name,
            df_m15=df_m15,
            runtime_context=runtime_context,
            symbol=symbol,
            progress_cb=_cb,
            prog_start=55,
            prog_end=95,
        )

        logger.info(f"[Validator] Test 4 — WF Permutation: {strategy_name} {symbol}")
        wf_perm_pvalue = self._wf_permutation(wf_result["oos_returns_list"])

        dsr = deflated_sharpe(is_metrics["trade_returns"], N_VALIDATION_TRIALS)

        # Information only: the approval rule above does not read it.
        monte_carlo = MonteCarloSimulator(seed=42).run_simulations(
            is_trades, n_simulations=1000, methods=["block_bootstrap"], initial_capital=INITIAL_CAPITAL,
        )
        monte_carlo.pop("histogram_data", None)
        curve_step = max(1, math.ceil(len(is_metrics["equity_curve"]) / 500))

        controls = self._trade_controls(is_trades, df_m15, symbol)
        ftmo_risk_pct, ftmo_paths = None, {}
        for risk_pct in FTMO_RISKS_PCT:
            ftmo_paths = self._ftmo_paths(is_trades, symbol, risk_pct)
            # under 20 trading days, or an error, gives no p_breach: not approved
            if (ftmo_paths.get("p_breach", 1.0) < THRESHOLD_FTMO_BREACH
                    and (ftmo_paths.get("loss_from_start_pct") or {}).get("p99", 100.0) < THRESHOLD_FTMO_LOSS_P99):
                ftmo_risk_pct = risk_pct
                break
        approved = (
            is_metrics["sharpe"] >= THRESHOLD_IS_SHARPE
            and is_perm["p_value"] < THRESHOLD_IS_PVALUE
            and wf_result["pass_rate"] >= THRESHOLD_WF_PASS_RATE
            and wf_result["windows_traded"] >= WF_MIN_TRADED_WINDOWS
            and wf_perm_pvalue < THRESHOLD_WF_PVALUE
            and dsr >= THRESHOLD_DEFLATED_SHARPE
            and controls["years_positive_share"] >= THRESHOLD_YEARS_POSITIVE
            and controls["without_best5_pnl"] > 0
            and controls["random_entries_p_value"] < THRESHOLD_RANDOM_P
            and controls["exits_20pct_positive_share"] >= THRESHOLD_EXITS_POSITIVE
            and ftmo_risk_pct is not None
        )
        # A whole simulation more: only for a pair nothing else rejects, as it cannot change any other verdict.
        controls["shuffled_prices_p_value"] = None
        timeout = SLOW_TEST_TIMEOUT if StrategyFactory.base_name(strategy_name) in SLOW_STRATEGIES else PER_TEST_TIMEOUT
        if approved:
            needed = is_seconds * SHUFFLED_YEARS / is_years + 60
            if time.monotonic() - started + needed < timeout - 60:
                logger.info(f"[Validator] Control — shuffled prices: {strategy_name} {symbol}")
                controls["shuffled_prices_p_value"] = self._shuffled_prices(strategy_name, symbol)
            else:   # killed at the limit it would lose the whole result: kept, not approved, and said why
                logger.warning(f"[Validator] {strategy_name}×{symbol}: no time left for the shuffled prices")
            approved = (controls["shuffled_prices_p_value"] or 0.0) >= THRESHOLD_SHUFFLED_P

        # Information only, like the stress costs below: the approval does not read it. Set even when not run, so a
        # stored result never keeps an older night's verdict ($set upsert).
        optimised = {"verdict": "not_run", "reasons": ["no time left before the test's limit"]}
        if time.monotonic() - started < timeout - OPTIMISER_RESERVE:
            logger.info(f"[Validator] Optimiser — entry, stop and target: {strategy_name} {symbol}")
            try:
                optimised = self._optimise(is_trades, df_m15, symbol)
            except Exception as exc:   # never costs the validation result
                logger.warning(f"[Validator] {strategy_name}×{symbol}: optimiser failed: {exc!r}")
                optimised = {"verdict": "error", "reasons": [repr(exc)[:300]]}

        result = {
            "strategy_name": strategy_name,
            "symbol": symbol,
            "validated_at": datetime.now(timezone.utc).isoformat(),
            "data_rows_used": len(df_m15),
            "walk_forward_windows": wf_result["n_windows"],
            "tests": {
                "in_sample_sharpe": is_metrics["sharpe"] if is_metrics["total_trades"] >= MIN_TRADES_FOR_SHARPE else 0.0,
                "in_sample_p_value": is_perm["p_value"],
                "in_sample_max_dd": is_metrics["max_drawdown"],
                "in_sample_win_rate": is_metrics["win_rate"],
                "in_sample_trades": is_metrics["total_trades"],
                "walk_forward_sharpe": wf_result["wf_sharpe"],
                "walk_forward_pass_rate": wf_result["pass_rate"],
                "walk_forward_windows_traded": wf_result["windows_traded"],
                "walk_forward_p_value": wf_perm_pvalue,
                "deflated_sharpe": dsr,
                "max_drawdown": is_metrics["max_drawdown"],
                **{key: controls[key] for key in (
                    "years_positive_share", "without_best5_pnl", "random_entries_p_value",
                    "exits_20pct_positive_share", "shuffled_prices_p_value")},
                "approved": approved,
                "leaderboard_rank": None,
            },
            "controls": controls,
            "wf_window_sharpes": wf_result["window_sharpes"],
            # Sampled, not cut: keeping the first 500 points hid the end of long curves.
            "equity_curve": is_metrics["equity_curve"][::curve_step],
            "equity_curve_step": curve_step,
            "monte_carlo": monte_carlo,
            "ftmo_risk_paths": ftmo_paths,   # read by the approval rule: at ftmo_risk_pct, or at the last risk tried
            "ftmo_risk_pct": ftmo_risk_pct,   # the risk live trades the pair at once approved; None: no risk passes
            # Information only: the approval rule above does not read these either.
            "stress_costs": self._stress_costs(is_trades, symbol, is_years),
            "ftmo_challenge": self._ftmo_attempts(is_trades, symbol, df_m15),
            "weekly_returns": weekly_returns(is_trades),
            # The account replay (portfolio.py): every symbol of a strategy together, over the bars they all cover.
            "portfolio_trades": pack_trades(is_trades),
            "data_range": [first_bar.isoformat(), last_bar.isoformat()],
            "optimizer": optimised,
            "error": None,
        }
        logger.info(
            f"[Validator] Done: {strategy_name}×{symbol} — "
            f"IS Sharpe={is_metrics['sharpe']:.2f} p={is_perm['p_value']:.3f} "
            f"WF={wf_result['wf_sharpe']:.2f} pass={wf_result['pass_rate']:.0%} "
            f"WFp={wf_perm_pvalue:.3f} → {'✅ APPROVED' if approved else '❌ FAILED'}"
        )
        return result

    def _prepare(self, strategy_name: str, symbol: str):
        """The M15 bars, the runtime context and a new strategy for one pair, or why it cannot be validated."""
        df_m15 = self.loader.load(symbol, "M15")
        if df_m15 is not None:
            # The forward period stays unseen, even if newer data lands in backtest-data.
            df_m15 = df_m15[df_m15.index < pd.Timestamp(FORWARD_START)]
        if df_m15 is None or len(df_m15) < WARMUP_BARS + 20:
            return "Insufficient M15 data"

        # Pré-calcul unique des colonnes d'indicateurs pour TOUT le combo
        # (IS + ~71 fenêtres WF). Sinon chaque appel _simulate refaisait le
        # pré-calcul sur sa copie privée → 72× le coût (ex. QNN_REGIME :
        # 5× rolling.apply WMA sur 150k barres ≈ 2,4 s × 72 ≈ 170 s de pur
        # pré-calcul → timeout 600 s du combo, run du 2026-08-10).
        # _simulate refait les mêmes appels de façon idempotente (gardes sur
        # colonnes existantes) → no-op, résultats inchangés.
        df_m15 = self._ensure_indicator_columns(df_m15)
        if StrategyFactory.base_name(strategy_name) in SMC_PRECOMPUTE_STRATEGIES:
            if not smc_engine_loaded():
                return f"{SMC_ENGINE_MISSING}: the SMC strategies would only return HOLD"
            df_m15 = self._ensure_smc_columns(df_m15)
            self._cache_smc_swings(df_m15, symbol)
        if StrategyFactory.base_name(strategy_name) == "QNN_REGIME":
            df_m15 = self._ensure_qnn_columns(df_m15, "M15")

        runtime_context = self._load_runtime_context(strategy_name, symbol)
        spec = runtime_context.get("runtime_spec")
        if spec:
            full = {kwarg: runtime_context["timeframes"].get(tf) for kwarg, tf in spec["timeframes"].items()}
            if spec["basket"]:
                full[spec["basket"]["kwarg"]] = runtime_context["basket"]
            if spec["smt"]:
                full[spec["smt"]["kwarg"]] = runtime_context["smt"]
            absent = StrategyFactory.missing_runtime_inputs(strategy_name, symbol, full)
            if absent:   # every bar would be skipped: say why instead of reporting no trades
                return f"No backtest data for {', '.join(absent)}"

        strategy = StrategyFactory.create(
            strategy_name=strategy_name,
            symbol=symbol,
            timeframe=15,
            parameters={"risk_per_trade": RISK_PCT},
        )
        if strategy is None:
            return f"Strategy {strategy_name} not found"
        return df_m15, runtime_context, strategy

    # ── Runtime context ──────────────────────────────────────────────────────

    @staticmethod
    def _ensure_atr_column(df: Optional[pd.DataFrame], n: int = 14) -> Optional[pd.DataFrame]:
        """
        Pre-compute ATR and add it as a column if not already present.
        Strategies call _atr(df_slice) which checks "atr" in df.columns first.
        Pre-computing avoids O(n²) recomputation from a growing slice each bar.
        """
        if df is None:
            return None
        if "atr" not in df.columns:
            hl = df["high"] - df["low"]
            hc = (df["high"] - df["close"].shift()).abs()
            lc = (df["low"] - df["close"].shift()).abs()
            df = df.copy()
            df["atr"] = pd.concat([hl, hc, lc], axis=1).max(axis=1).rolling(n).mean()
        return df

    @staticmethod
    def _ensure_indicator_columns(df: Optional[pd.DataFrame], timeframe: str = "M15") -> Optional[pd.DataFrame]:
        """
        Pré-calcule ATR + RSI(14 Wilder) + SMA20/50 en une seule passe.
        `timeframe`: the frame's bars, for the EMA columns (computed on the bars live reads).

        Sans colonne `rsi`, les stratégies qui la lisent (ex.
        TREND_RSI_PULLBACK) retombent sur un recalcul ewm du préfixe COMPLET
        à chaque barre → O(n²) → timeout 600s systématique en validation
        (constaté : TREND_RSI_PULLBACK × tous symboles, 2026-08-09).
        La boucle de simulation lit ces colonnes en O(1) via bar_indicators.
        """
        df = StrategyValidator._ensure_atr_column(df)
        if df is None:
            return None
        if "rsi" not in df.columns:
            df = df.copy()
            delta = df["close"].diff()
            gain = delta.where(delta > 0, 0.0).ewm(alpha=1 / 14, adjust=False).mean()
            loss = (-delta.where(delta < 0, 0.0)).ewm(alpha=1 / 14, adjust=False).mean()
            df["rsi"] = 100 - (100 / (1 + gain / loss.replace(0, 1e-10)))
        if "sma_20" not in df.columns:
            df = df.copy()
            df["sma_20"] = df["close"].rolling(20).mean()
        if "sma_50" not in df.columns:
            df = df.copy()
            df["sma_50"] = df["close"].rolling(50).mean()
        # EMA pullback / VWAP reversal : idem que rsi — sans ces colonnes,
        # _h4_ema_trend() / _h4_bias() recalculent les ewm sur le préfixe
        # complet à CHAQUE barre → O(n²) → timeout 600s (EMA_PULLBACK ×8 et
        # VWAP_REVERSAL ×8, run du 2026-08-09). ewm(adjust=False) est causal :
        # la valeur à la position i ne dépend que des barres ≤ i, donc la
        # colonne pré-calculée sur le DF complet donne EXACTEMENT la même
        # valeur qu'un recalcul sur la tranche iloc[:i+1].
        # But live and paper compute it on their last closed bars only (499 H4), so the EMA starts there:
        # two adjust=False recursions on the same closes differ by (1-a)^k times their gap k bars earlier.
        # Full history put the H4 close on the other side of EMA200 on 0.22 % of bars (2026-12-09).
        window = StrategyFactory.get_runtime_bar_count(timeframe) - 1   # minus the forming bar
        for span in (20, 50, 200):
            col = f"ema_{span}"
            if col not in df.columns:
                df = df.copy()
                close = df["close"]
                full = close.ewm(span=span, adjust=False).mean()
                lag = window - 1
                start_gap = close.shift(lag) - full.shift(lag)
                df[col] = (full + (1 - 2 / (span + 1)) ** lag * start_gap).fillna(full)
        if "adx" not in df.columns:
            # Réplique exacte de ema_pullback_strategy._adx (n=14, Wilder ewm).
            df = df.copy()
            n = 14
            hi, lo, cl = df["high"], df["low"], df["close"]
            tr = pd.concat([hi - lo, (hi - cl.shift()).abs(),
                            (lo - cl.shift()).abs()], axis=1).max(axis=1)
            dm_p = (hi.diff()).clip(lower=0).where((hi.diff()) > (lo.shift() - lo), 0)
            dm_m = (lo.shift() - lo).clip(lower=0).where((lo.shift() - lo) > (hi.diff()), 0)
            atr_n = tr.ewm(alpha=1 / n, adjust=False).mean()
            di_p = 100 * dm_p.ewm(alpha=1 / n, adjust=False).mean() / atr_n.replace(0, np.nan)
            di_m = 100 * dm_m.ewm(alpha=1 / n, adjust=False).mean() / atr_n.replace(0, np.nan)
            dx = (100 * (di_p - di_m).abs() / (di_p + di_m).replace(0, np.nan)).fillna(0)
            df["adx"] = dx.ewm(alpha=1 / n, adjust=False).mean()
        return df

    @staticmethod
    def _ensure_smc_columns(df: Optional[pd.DataFrame]) -> Optional[pd.DataFrame]:
        """
        Pré-calcule les indicateurs SMC/ICT en une seule passe O(n) pour les
        stratégies SMC_ICT* (SMCICT*Strategy délègue à
        smc_ict_liquidity.get_signal, qui sinon rappelle calculate_indicators()
        sur le préfixe COMPLET à chaque barre → O(n²) → timeout 600s ;
        constaté : SMC_ICT_LIQUIDITY ×8, SMC_ICT_BEST ×6, run du 2026-08-10).

        Toutes les colonnes produites sont causales (identiques en mode
        préfixe) SAUF bos_*/choch_*/swing_* sur les 5 dernières barres —
        les swings sont centrés ±5. get_signal() applique un "tail fix" qui
        fige l'état des swings à t-5 via le cache posé par _cache_smc_swings.
        Pour toute position p ≤ t-5, le swing centré calculé sur le DF
        complet est IDENTIQUE à celui du préfixe iloc[:t+1] (fenêtre
        entièrement ≤ t), donc les arrays complets tronqués à p ≤ t-5
        reproduisent exactement la liste des swings du préfixe.

        NB : les arrays ne sont PAS stockés dans df.attrs — pandas deepcopy
        les attrs à chaque slice/finalize (O(n) par barre → O(n²)).
        """
        if df is None or "ob_bullish" in df.columns:
            return df
        try:
            from FTMO_SMC_ICT_BEST import calculate_indicators
        except ImportError as exc:   # silently returning df gave 0 trades, read as a verdict (audit P10)
            raise RuntimeError(SMC_ENGINE_MISSING) from exc
        return calculate_indicators(df)

    @staticmethod
    def _cache_smc_swings(df_m15: pd.DataFrame, symbol: str) -> None:
        """
        Pose les arrays de swings complets du M15 enrichi dans le cache du
        singleton smc_ict_liquidity (clé par symbole) pour le tail fix
        anti-look-ahead de get_signal(). Appelé une fois par run dans
        _simulate, après _ensure_smc_columns.
        """
        if not isinstance(df_m15, pd.DataFrame) or "swing_high" not in df_m15.columns:
            return
        try:
            from smc_ict_liquidity_strategy import smc_ict_liquidity
        except ImportError:
            return
        sh = df_m15["swing_high"].to_numpy(dtype=bool)
        sl = df_m15["swing_low"].to_numpy(dtype=bool)
        shp = df_m15["swing_high_price"].to_numpy(dtype=float)
        slp = df_m15["swing_low_price"].to_numpy(dtype=float)
        smc_ict_liquidity.df_cache[f"_smc_swings_{symbol}"] = {
            "sh_pos": np.flatnonzero(sh),
            "sh_px": shp[sh],
            "sl_pos": np.flatnonzero(sl),
            "sl_px": slp[sl],
            "full_len": len(df_m15),
            "first_ts": df_m15.index[0] if len(df_m15) else None,
        }

    @staticmethod
    def _ensure_qnn_columns(df: Optional[pd.DataFrame], tf_name: str) -> Optional[pd.DataFrame]:
        """
        Pré-calcule les colonnes QNN_REGIME en une seule passe O(n).

        Sans ce pré-calcul, chaque barre de validation recalcule
        _build_features (5× rolling.apply WMA) + ewm/ATR/RSI sur le préfixe
        COMPLET → O(n²) → timeout 600s (QNN_REGIME, run du 2026-08-10).

        Tous les indicateurs sont causaux (ewm / rolling trailing / diff /
        shift) : la valeur à la position i calculée sur le DF complet est
        EXACTEMENT celle d'un recalcul sur iloc[:i+1] → aucun tail fix requis
        (contrairement aux swings centrés SMC). _train_or_load N'EST PAS
        modifié (cache TTL 24h wall-clock, entraînement sur préfixe inchangé).

        Le df passé est toujours une copie privée (sortie de
        _ensure_indicator_columns) → mutation in-place sûre.
        """
        if df is None or len(df) == 0:
            return df
        try:
            from strategies.implementations.qnn_regime_strategy import (
                _qwi, _atr, _rsi, _macd_hist, _QNN_FEAT_COLS,
            )
        except ImportError:
            return df
        tf = (tf_name or "").upper()
        if tf == "H4":
            if _QNN_FEAT_COLS[0] in df.columns:
                return df
            atr    = _atr(df, 14)
            qwi_df = _qwi(df)
            rsi    = _rsi(df["close"], 14)
            ema21  = df["close"].ewm(span=21, adjust=False).mean()
            ema55  = df["close"].ewm(span=55, adjust=False).mean()
            macdh  = _macd_hist(df["close"])
            atr20  = atr.rolling(20).mean()
            atr_nz   = atr.replace(0, np.nan)
            close_nz = df["close"].replace(0, np.nan)
            df["qnn_f_qwi_norm"]       = qwi_df["qwi"] / atr_nz
            df["qnn_f_qwi_cross"]      = np.sign(qwi_df["qwi"] - qwi_df["qwi_sig"])
            df["qnn_f_rsi14"]          = rsi / 100.0
            df["qnn_f_ema_spread"]     = (ema21 - ema55) / close_nz
            df["qnn_f_macd_hist_norm"] = macdh / atr_nz
            df["qnn_f_vol_ratio"]      = atr / atr20.replace(0, np.nan)
            df["qnn_ema21"] = ema21
            df["qnn_ema55"] = ema55
            df["qnn_atr"]   = atr
            df["qnn_atr20"] = atr20
        elif tf == "M15":
            if "qnn_qwi" in df.columns:
                return df
            qwi_df = _qwi(df)
            df["qnn_qwi"]     = qwi_df["qwi"]
            df["qnn_qwi_sig"] = qwi_df["qwi_sig"]
            df["qnn_ema21"]   = df["close"].ewm(span=21, adjust=False).mean()
            df["qnn_atr"]     = _atr(df, 14)
            df["qnn_rsi"]     = _rsi(df["close"], 14)
        elif tf == "M5":
            if "qnn_atr" in df.columns:
                return df
            df["qnn_atr"] = _atr(df, 14)
        return df

    def _load_runtime_context(self, strategy_name: str, symbol: str) -> Dict[str, Any]:
        runtime_spec = StrategyFactory.get_runtime_spec(strategy_name)

        timeframes: Dict[str, pd.DataFrame] = {}
        for tf_name in sorted(set(runtime_spec.get("timeframes", {}).values())):
            tf_df = self.loader.load(symbol, tf_name)
            if isinstance(tf_df, pd.DataFrame) and not tf_df.empty:
                tf_df = self._ensure_indicator_columns(tf_df, tf_name)
                if StrategyFactory.base_name(strategy_name) in SMC_PRECOMPUTE_STRATEGIES:
                    tf_df = self._ensure_smc_columns(tf_df)
                if StrategyFactory.base_name(strategy_name) == "QNN_REGIME":
                    tf_df = self._ensure_qnn_columns(tf_df, tf_name)
                timeframes[tf_name] = tf_df

        if StrategyFactory.base_name(strategy_name) == "QNN_REGIME" and "H4" in timeframes:
            # Trame H4 complète → remplissage batch du cache de prédictions
            # RF (1 passe au lieu de ~18 000 appels mono-ligne en IS+WF →
            # timeout 600 s du combo, run 2026-08-10). Validation uniquement.
            from strategies.implementations.qnn_regime_strategy import (
                _set_validation_h4_context,
            )
            _set_validation_h4_context(symbol, timeframes["H4"])

        basket_data: Dict[str, pd.DataFrame] = {}
        basket_cfg = runtime_spec.get("basket")
        if basket_cfg:
            basket_tf = basket_cfg["timeframe"]
            for basket_symbol in basket_cfg.get("symbols", []):
                if basket_symbol == symbol:
                    continue
                basket_df = self.loader.load(basket_symbol, basket_tf)
                if isinstance(basket_df, pd.DataFrame) and not basket_df.empty:
                    basket_data[basket_symbol] = self._ensure_indicator_columns(basket_df, basket_tf)

        smt_data = None
        smt_cfg = runtime_spec.get("smt")
        if smt_cfg:
            smt_pair = StrategyFactory.get_smt_pair(strategy_name, symbol)
            if smt_pair:
                smt_tf = smt_cfg.get("timeframe", "H4")
                smt_df = self.loader.load(smt_pair, smt_tf)
                if isinstance(smt_df, pd.DataFrame) and not smt_df.empty:
                    smt_data = self._ensure_indicator_columns(smt_df, smt_tf)

        context: Dict[str, Any] = {
            "runtime_spec": runtime_spec,
            "timeframes": timeframes,
            "basket": basket_data,
            "smt": smt_data,
            # QNN's validation prediction cache is keyed on the H4 prefix length: a fixed window would give every bar
            # the same prediction. Its model differs from live's anyway (trained once vs live's daily 499 bars).
            "whole_prefix": StrategyFactory.base_name(strategy_name) == "QNN_REGIME",
        }

        if runtime_spec.get("requires_news_events"):
            context["news_events"] = []

        if runtime_spec.get("requires_last_rebalance_date"):
            context["last_rebalance_date"] = None

        return context

    @staticmethod
    def _slice_named_dataframe_until(
        df: Optional[pd.DataFrame],
        key: str,
        current_time,
        positions: Dict[str, int],
        indexes: Dict[str, Any],
        lengths: Dict[str, int],
        timeframe: Optional[str] = None,
        window: bool = True,
    ) -> Optional[pd.DataFrame]:
        if not isinstance(df, pd.DataFrame) or key not in indexes:
            return df

        pos = positions.get(key, 0)
        idx = indexes[key]
        length = lengths[key]

        # Anti look-ahead (same rule as BacktestEngine B1 and live): a bar is stamped at its
        # open, so a bar still forming at current_time would expose its future close.
        duration = _TF_BAR_DURATION.get(timeframe)
        if duration is None:
            raise ValueError(f"Unknown bar duration for timeframe {timeframe!r}")
        while pos < length and idx[pos] + duration <= current_time:
            pos += 1

        positions[key] = pos
        # Live and paper hand a strategy their last closed bars only (runtime count minus the forming bar).
        # PAUL_COT samples its weekly proxy from the frame's first bar: the whole prefix gave other signals (2026-12-09).
        start = max(0, pos - (StrategyFactory.get_runtime_bar_count(timeframe) - 1)) if window else 0
        return df.iloc[start:pos]

    def _build_runtime_kwargs(
        self,
        runtime_context: Dict[str, Any],
        current_time,
        tf_positions: Dict[str, int],
        tf_indexes: Dict[str, Any],
        tf_lengths: Dict[str, int],
        basket_positions: Dict[str, int],
        basket_indexes: Dict[str, Any],
        basket_lengths: Dict[str, int],
        smt_state: Dict[str, Any],
    ) -> Dict[str, Any]:
        runtime_spec = runtime_context["runtime_spec"]
        kwargs: Dict[str, Any] = {"current_time": current_time}
        # The signal is known at the close of the M15 bar: like live, the other timeframes
        # are read up to that close. current_time stays the bar's stamp, as live passes it.
        closed_at = current_time + _TF_BAR_DURATION["M15"]

        for kwarg_name, tf_name in runtime_spec.get("timeframes", {}).items():
            tf_df = runtime_context["timeframes"].get(tf_name)
            tf_slice = self._slice_named_dataframe_until(
                tf_df,
                tf_name,
                closed_at,
                tf_positions,
                tf_indexes,
                tf_lengths,
                timeframe=tf_name,
                window=not runtime_context.get("whole_prefix", False),
            )
            if isinstance(tf_slice, pd.DataFrame) and not tf_slice.empty:
                kwargs[kwarg_name] = tf_slice

        basket_cfg = runtime_spec.get("basket")
        if basket_cfg and runtime_context.get("basket"):
            sliced_basket: Dict[str, pd.DataFrame] = {}
            for basket_symbol, basket_df in runtime_context["basket"].items():
                basket_slice = self._slice_named_dataframe_until(
                    basket_df,
                    basket_symbol,
                    closed_at,
                    basket_positions,
                    basket_indexes,
                    basket_lengths,
                    timeframe=basket_cfg["timeframe"],
                )
                if isinstance(basket_slice, pd.DataFrame) and not basket_slice.empty:
                    sliced_basket[basket_symbol] = basket_slice
            if sliced_basket:
                kwargs[basket_cfg["kwarg"]] = sliced_basket

        smt_cfg = runtime_spec.get("smt")
        smt_df = runtime_context.get("smt")
        if smt_cfg and isinstance(smt_df, pd.DataFrame) and not smt_df.empty:
            smt_slice = self._slice_named_dataframe_until(
                smt_df,
                smt_state["key"],
                closed_at,
                smt_state["positions"],
                smt_state["indexes"],
                smt_state["lengths"],
                timeframe=smt_cfg.get("timeframe", "H4"),
            )
            if isinstance(smt_slice, pd.DataFrame) and not smt_slice.empty:
                kwargs[smt_cfg.get("kwarg", "df_smt")] = smt_slice

        if "news_events" in runtime_context:
            kwargs["news_events"] = runtime_context["news_events"]

        if "last_rebalance_date" in runtime_context:
            kwargs["last_rebalance_date"] = runtime_context["last_rebalance_date"]

        return kwargs

    # ── Simulation loop ──────────────────────────────────────────────────────

    @in_simulation
    def _simulate(
        self,
        strategy,
        df_m15: pd.DataFrame,
        strategy_name: str,
        runtime_context: Dict[str, Any],
        symbol: str,
        start_idx: int = 0,
        end_idx: Optional[int] = None,
        bar_progress_cb: Optional[Any] = None,
        bar_progress_start: int = 0,
        bar_progress_end: int = 100,
    ) -> List[Dict[str, Any]]:
        """
        Lightweight simulation loop — mirrors BacktestEngine._simulate_trading().
        Returns list of trade dicts.
        bar_progress_cb: optional callable(pct) called every ~10k bars.
        bar_progress_start/end: maps bar progress to a pct sub-range.
        """
        df_m15 = self._ensure_indicator_columns(df_m15)
        if StrategyFactory.base_name(strategy_name) in SMC_PRECOMPUTE_STRATEGIES:
            df_m15 = self._ensure_smc_columns(df_m15)
            self._cache_smc_swings(df_m15, symbol)
        if StrategyFactory.base_name(strategy_name) == "QNN_REGIME":
            df_m15 = self._ensure_qnn_columns(df_m15, "M15")
        if hasattr(strategy, "prepare_frame"):   # strategy_lab: its series once as columns, not at every bar
            df_m15 = strategy.prepare_frame(df_m15)

        if end_idx is None:
            end_idx = len(df_m15)

        spec = _SYMBOL_SPECS.get(symbol, _DEFAULT_SPEC)
        pip = spec["pip"]
        pv = spec["pip_val"]
        # MT5 bars are Bid prices (2026-11-29). As at the broker: a buy fills at the Ask (Bid + spread) and leaves
        # at the Bid; a sell fills at the Bid, and its stop and target go off on the Ask. Treating the bars as mid
        # prices kept the round-trip cost but went off a spread late on the stops of sells: replayed against
        # the paper, 20 sells were stopped there and not here. The spread is FTMO's at each bar's server hour (P6).
        bar_spread = np.array([spread_at(symbol, h) for h in range(24)])[df_m15.index.hour]
        # Expected value of the engine's uniform(0, max) slippage; deterministic on purpose.
        slippage = spec["slippage"] * pip / 2.0

        trades: List[Dict[str, Any]] = []
        capital = INITIAL_CAPITAL
        position = None
        last_entry = None   # (signal bar, direction) of the last trade opened: live's 15-min duplicate rule

        actual_start = max(start_idx, WARMUP_BARS)
        last_sim_date = last_utc_day = None
        # No clearing at each day any more: the keys carry the day, as in live (one clear per run).
        StrategyFactory.reset_strategy_daily_state()

        tf_positions: Dict[str, int] = {}
        tf_indexes: Dict[str, Any] = {}
        tf_lengths: Dict[str, int] = {}
        for tf_name, tf_df in runtime_context.get("timeframes", {}).items():
            if isinstance(tf_df, pd.DataFrame) and not tf_df.empty:
                tf_positions[tf_name] = 0
                tf_indexes[tf_name] = tf_df.index
                tf_lengths[tf_name] = len(tf_df)

        basket_positions: Dict[str, int] = {}
        basket_indexes: Dict[str, Any] = {}
        basket_lengths: Dict[str, int] = {}
        for basket_symbol, basket_df in runtime_context.get("basket", {}).items():
            if isinstance(basket_df, pd.DataFrame) and not basket_df.empty:
                basket_positions[basket_symbol] = 0
                basket_indexes[basket_symbol] = basket_df.index
                basket_lengths[basket_symbol] = len(basket_df)

        smt_state = {
            "key": "__smt__",
            "positions": {},
            "indexes": {},
            "lengths": {},
        }
        smt_df = runtime_context.get("smt")
        if isinstance(smt_df, pd.DataFrame) and not smt_df.empty:
            smt_state["positions"]["__smt__"] = 0
            smt_state["indexes"]["__smt__"] = smt_df.index
            smt_state["lengths"]["__smt__"] = len(smt_df)

        total_bars = max(end_idx - actual_start, 1)
        prog_range = bar_progress_end - bar_progress_start
        last_pct = bar_progress_start
        day_start = server_day_start = utc_day_start = actual_start

        def ask(j: int):
            """The strategy's signal at the close of bar j and the frames it read, or None where live does not ask."""
            set_simulated_today(utc_day(df_m15.index[j]))   # bar j's own day, also when asked late (exit replay)
            bar_indicators = {}
            for col in ("atr", "rsi", "sma_20", "sma_50"):
                if col in df_m15.columns:
                    val = df_m15[col].iloc[j]
                    if pd.notna(val):
                        bar_indicators[col] = float(val)
            kwargs = self._build_runtime_kwargs(
                runtime_context=runtime_context,
                current_time=df_m15.index[j],
                tf_positions=tf_positions,
                tf_indexes=tf_indexes,
                tf_lengths=tf_lengths,
                basket_positions=basket_positions,
                basket_indexes=basket_indexes,
                basket_lengths=basket_lengths,
                smt_state=smt_state,
            )
            # Live and paper never analyse without these bars: no fallback on other ones here either
            # (start of the history, a basket member's data ending earlier).
            if StrategyFactory.missing_runtime_inputs(strategy_name, symbol, kwargs):
                return None
            try:
                return strategy.analyze(df=df_m15.iloc[:j + 1], symbol=strategy.symbol, index=j,
                                        indicators=bar_indicators, **kwargs), kwargs
            except Exception as exc:
                logger.debug(f"analyze() error at bar {j} for {strategy_name}: {exc}")
                return None

        for i in range(actual_start, end_idx):
            # Abort coopératif : l'engine ne peut pas tuer ce thread au
            # timeout — on sort proprement dès que request_abort() est appelé.
            if getattr(self._thread, "abort", self._abort_event).is_set():
                raise _ValidationAborted(
                    f"{strategy_name}×{symbol}: aborted at bar {i}"
                )

            if bar_progress_cb and (i - actual_start) % 10000 == 0:
                pct = bar_progress_start + int((i - actual_start) / total_bars * prog_range)
                if pct != last_pct:
                    bar_progress_cb(pct)
                    last_pct = pct

            bar = df_m15.iloc[i]
            price = float(bar["close"])
            current_time = df_m15.index[i]

            try:
                sim_date = current_time.date()
            except Exception:
                sim_date = current_time.to_pydatetime().date()
            day_utc = utc_day(current_time)   # ask() sets it as the strategies' date.today(), live's UTC day
            if sim_date != last_sim_date:
                last_sim_date, server_day_start = sim_date, i
            if day_utc != last_utc_day:
                last_utc_day, utc_day_start = day_utc, i
            # Caps keyed on the bar's (server) day or on date.today()'s UTC day: both days' bars count.
            day_start = min(server_day_start, utc_day_start)

            if position is not None:
                spread = float(bar_spread[i])
                if position["direction"] == "sell":
                    position["ask_shift"] = spread   # watched on this bar's Ask
                exit_reason = self._check_exit(position, bar)
                if exit_reason:
                    if exit_reason == "take_profit":
                        exit_price = position["tp"]
                    elif exit_reason == "stop_loss":
                        # A stop is a market order: a gap through it fills at the open.
                        exit_price = (
                            min(float(bar["open"]), position["sl"]) if position["direction"] == "buy"
                            else max(float(bar["open"]) + spread, position["sl"])
                        )
                    else:
                        exit_price = price if position["direction"] == "buy" else price + spread
                    pnl, ret = self._calc_pnl(position, exit_price, pv, current_time)
                    trades.append({
                        "entry_time": position["entry_time"],
                        "exit_time": current_time,
                        "entry_price": position["entry_price"],
                        "exit_price": exit_price,
                        "pnl": pnl,
                        "return_pct": ret,
                        "exit_reason": exit_reason,
                        "lot_size": position["lots"],
                        "symbol": symbol,
                        "direction": position["direction"],
                        "stop_loss": position["sl"],
                        "initial_stop": position.get("initial_stop", position["sl"]),
                        "take_profit": position["tp"],
                        "spread": position["spread"],
                    })
                    capital += pnl
                    # As live (2026-11-29): the strategy is asked at every closed bar, in a position too, and the
                    # refusals come after it (live_trading_engine _check_signals, _process_signal). A daily cap
                    # counts the signals given while the position was open: skipping those bars let the backtest
                    # take trades live's cap blocks. Only the exit day's count can still matter, the caps restart
                    # each day: those bars are asked now, in order, before this one (asking every bar cost up
                    # to 6.5 times the time, measured on SMC_ICT_BEST, for the same trades).
                    for j in range(max(position["signal_bar"] + 1, day_start), i):
                        ask(j)
                    position = None
                    # No skip: the broker closed it inside the bar, live analyses this bar flat at its close.
                else:
                    continue

            # Needs a next bar to fill on (signal known at the close of bar i).
            if i + 1 >= end_idx:
                continue

            asked = ask(i)   # no pause after a trade (live waits 5 min per symbol), every day of the week
            if asked is None:
                continue
            sig, kwargs = asked

            sig_str = getattr(sig.signal, "value", str(sig.signal)).upper()
            if sig_str == "HOLD":
                continue

            # Live refuses it before any order: BaseStrategy.validate_signal, confidence below 40.
            if sig.confidence < 40:
                continue

            if sig.stop_loss is None or sig.take_profit is None:
                continue

            direction = "buy" if sig_str == "BUY" else "sell"
            # Live's SignalValidator: same side under 900 s after an order. The next bar's analysis comes 15 min
            # after the last one, a few seconds less after its order: refused.
            if last_entry == (i - 1, direction):
                continue

            # FTMO gap trading (live's risk manager): no new trade two hours or less before a closure.
            if pre_close_block(symbol, df_m15.index[i + 1]):
                continue
            # Same fill as BacktestEngine: open of the next bar, at the Ask for a buy, and slippage.
            next_open = float(df_m15["open"].iloc[i + 1])
            spread = float(bar_spread[i + 1])
            if direction == "buy":
                entry = next_open + spread + slippage
            else:
                entry = next_open - slippage

            # Garde-fou géométrie (audit P1) — miroir du funnel
            # backtesting/engine.py:_is_signal_geometry_valid. Sans ce check,
            # un SL/TP du mauvais côté de l'entrée (ex. swing fractal âgé)
            # simulait un trade inversé → métriques de validation faussées.
            if not BaseStrategy.is_geometry_valid(
                direction, entry, sig.stop_loss, sig.take_profit
            ):
                logger.debug(
                    f"{strategy_name}: invalid SL/TP geometry at bar {i} "
                    f"({direction} entry={entry:.5g} SL={sig.stop_loss:.5g} "
                    f"TP={sig.take_profit:.5g}) — skipped"
                )
                continue

            sl_dist = abs(entry - sig.stop_loss)
            if sl_dist < pip * 2:
                continue
            # Live, paper and BacktestEngine refuse it too (audit P3): its costs would eat the edge.
            if cost_share_of_stop(symbol, entry, sig.stop_loss, df_m15.index[i + 1].hour) > MAX_COST_SHARE_OF_STOP:
                continue

            # Same policy as trading/risk_manager.py: 1 %, 0.5 % once below the starting capital.
            risk_pct = M15_RISK_NORMAL_PCT if capital >= INITIAL_CAPITAL else M15_RISK_DRAWDOWN_PCT
            risk_amount = min(capital, INITIAL_CAPITAL) * (risk_pct / 100.0)
            lots = live_lots(symbol, entry, sig.stop_loss, risk_amount, pv / pip, kwargs.get("df_h4"))
            if lots <= 0:
                continue

            position = {
                "direction": direction,
                "symbol": symbol,
                "entry_price": entry,
                "sl": sig.stop_loss,
                "initial_stop": sig.stop_loss,   # "sl" moves at break-even
                "tp": sig.take_profit,
                "lots": lots,
                "entry_time": current_time,
                "pip": pip,
                # Exit costs: slippage (a sell's exit price is already an Ask), round-trip commission.
                "exit_cost": slippage,
                "ask_shift": 0.0 if direction == "buy" else spread,   # a sell's stop and target are Ask levels
                "spread": spread,   # paid at the fill: the controls below charge each trade its own
                "commission": commission_per_lot(symbol, entry) * lots,
                # Exits a signal may ask for: LONDON_BREAKOUT_XAU, the only one so far.
                "breakeven_r": sig.metadata.get("breakeven_r"),
                "exit_server_time": sig.metadata.get("exit_server_time"),
                "signal_bar": i,
            }
            last_entry = (i, direction)

        if position is not None and end_idx > 0:
            trades.append(self._close_at(position, df_m15, end_idx - 1, pv, "end_of_period"))

        return trades

    def _close_at(self, position: Dict[str, Any], df_m15: pd.DataFrame, i: int, pip_value: float, reason: str) -> Dict[str, Any]:
        exit_price = float(df_m15["close"].iloc[i]) + position.get("ask_shift", 0.0)
        pnl, ret = self._calc_pnl(position, exit_price, pip_value, df_m15.index[i])
        return {
            "entry_time": position["entry_time"],
            "exit_time": df_m15.index[i],
            "entry_price": position["entry_price"],
            "exit_price": exit_price,
            "pnl": pnl,
            "return_pct": ret,
            "exit_reason": reason,
            "lot_size": position["lots"],
            "symbol": position["symbol"],
            "direction": position["direction"],
            "stop_loss": position["sl"],
            "initial_stop": position.get("initial_stop", position["sl"]),
            "take_profit": position["tp"],
            "spread": position.get("spread"),
        }

    def _check_exit(self, position: Dict[str, Any], bar: pd.Series) -> Optional[str]:
        """Return 'stop_loss', 'take_profit', or None."""
        ask_shift = position.get("ask_shift", 0.0)   # bars are Bid: a sell is watched on the Ask
        hi = float(bar["high"]) + ask_shift
        lo = float(bar["low"]) + ask_shift
        sl = position["sl"]
        tp = position["tp"]
        if position["direction"] == "buy":
            sl_hit = lo <= sl
            tp_hit = hi >= tp
        else:
            sl_hit = hi >= sl
            tp_hit = lo <= tp
        if sl_hit and tp_hit:
            return self._first_hit_on_m1(position, bar)
        if sl_hit:
            return "stop_loss"
        if tp_hit:
            return "take_profit"
        if position.get("breakeven_r"):
            # The bar is over when this runs: the new stop only counts from the next bar.
            entry = position["entry_price"]
            reach = position["breakeven_r"] * position.setdefault("initial_risk", abs(entry - sl))
            if (hi >= entry + reach) if position["direction"] == "buy" else (lo <= entry - reach):
                position["sl"] = entry
        if position.get("exit_server_time"):
            closes_at = bar.name + _TF_BAR_DURATION["M15"]
            if closes_at >= pd.Timestamp(position["exit_server_time"], tz="UTC"):
                return "time_exit"
        return None

    def _first_hit_on_m1(self, position: Dict[str, Any], bar: pd.Series) -> str:
        """Stop and target both inside one M15 bar: the M1 bars say which came first. The stop when they cannot."""
        extremes = getattr(getattr(self, "loader", None), "m1_extremes", None)
        minutes = extremes(position["symbol"], bar.name, bar.name + _TF_BAR_DURATION["M15"]) if extremes else None
        if minutes is None:
            return "stop_loss"
        highs, lows = minutes
        highs, lows = highs + position.get("ask_shift", 0.0), lows + position.get("ask_shift", 0.0)
        buying = position["direction"] == "buy"
        stop_hits = lows <= position["sl"] if buying else highs >= position["sl"]
        target_hits = highs >= position["tp"] if buying else lows <= position["tp"]
        if not target_hits.any():
            return "stop_loss"
        if not stop_hits.any():
            return "take_profit"
        return "take_profit" if target_hits.argmax() < stop_hits.argmax() else "stop_loss"  # same minute: the stop

    @staticmethod
    def _stress_costs(trades: List[Dict[str, Any]], symbol: str, period_years: float) -> Dict[str, float]:
        """The same trades with spread and slippage paid twice. Stops are not replayed, so this is a little kind."""
        spec = _SYMBOL_SPECS.get(symbol, _DEFAULT_SPEC)
        stressed = []
        for trade in trades:
            extra_pips = _trade_spread(trade, spec) / spec["pip"] + spec["slippage"]  # what _simulate charged it
            pnl = float(trade["pnl"]) - extra_pips * spec["pip_val"] * float(trade["lot_size"])
            stressed.append({"pnl": pnl, "return_pct": pnl / INITIAL_CAPITAL * 100.0})
        metrics = compute_metrics(stressed, INITIAL_CAPITAL, period_years=period_years)
        return {key: metrics[key] for key in ("total_return", "profit_factor", "sharpe")}

    @staticmethod
    def _trade_controls(trades: List[Dict[str, Any]], df_m15: pd.DataFrame, symbol: str) -> Dict[str, Any]:
        """Years, without the 5 best trades, random entries, stop and target ±20 % (research/chalom/stage1.py).

        The last two replay the trades with their stop and target only (_replay), the observed entries too, so both
        sides of each comparison are simulated alike. Random entries: each trade moved by the same random number of
        whole weeks, so it keeps its weekday, clock time, direction, stop and target; 200 draws."""
        returns = np.array([float(trade["return_pct"]) for trade in trades])
        r = np.array([float(trade["pnl"]) / (float(trade["lot_size"]) * sum(stop_value_per_lot(
            trade["symbol"], float(trade["entry_price"]), float(trade["initial_stop"])))) for trade in trades])
        out: Dict[str, Any] = {
            # What the forward trades are held against (forward_test.drift): % of the capital a trade, live's lot.
            "return_per_trade": [len(returns), _finite(returns.mean()) if len(returns) else None,
                                 _finite(returns.std(ddof=1)) if len(returns) > 1 else None],
            # Criterion 13's reference (forward_test.sprt): R a trade, the P&L over what the trade lost at its stop.
            "r_per_trade": [len(r), _finite(r.mean()) if len(r) else None, _finite(r.std(ddof=1)) if len(r) > 1 else None],
            **year_controls(trades),
            "random_entries_p_value": 1.0,
            "exits_20pct_positive_share": 0.0,
        }
        if len(trades) < MIN_TRADES_FOR_SHARPE:
            return out

        index = df_m15.index
        fill = index.get_indexer(pd.DatetimeIndex([t["entry_time"] for t in trades])) + 1
        entry = np.array([float(t["entry_price"]) for t in trades])
        direction = np.array([1 if t["direction"] == "buy" else -1 for t in trades])
        stop = np.abs(entry - np.array([float(t.get("initial_stop", t["stop_loss"])) for t in trades])) / entry
        target = np.abs(np.array([float(t.get("take_profit", np.nan)) for t in trades]) - entry) / entry
        held = index.get_indexer(pd.DatetimeIndex([t["exit_time"] for t in trades])) - fill + 1
        ok = (fill > 0) & (fill < len(index)) & (stop > 0) & (target > 0)   # NaN compares False
        if ok.sum() < MIN_TRADES_FOR_SHARPE:
            return out
        spec = _SYMBOL_SPECS.get(symbol, _DEFAULT_SPEC)
        # per side, as _simulate charged each trade; moved by whole weeks, a random entry keeps its hour and spread
        cost = np.array([(_trade_spread(t, spec) + spec["slippage"] * spec["pip"]) / 2.0 for t in trades])[ok]
        fill, direction, stop, target = fill[ok], direction[ok], stop[ok], target[ok]
        cap = int(np.clip(held[ok].max(), 16, 2880))
        bars = (df_m15["open"].to_numpy(float), df_m15["high"].to_numpy(float), df_m15["low"].to_numpy(float),
                df_m15["close"].to_numpy(float), np.zeros(len(index), bool))   # no unusable bar on FTMO's bars

        observed = float(np.nanmean(_replay(*bars, fill, direction, stop, target, cap, cost)))
        moved = [float(np.nanmean(_replay(*bars, fill, direction, stop * a, target * b, cap, cost)))
                 for a, b in ((0.8, 0.8), (1.2, 1.2), (0.8, 1.2), (1.2, 0.8))]
        draws = []
        weeks = int((index[-1] - index[0]) / pd.Timedelta(weeks=1))
        if weeks > 8 and np.isfinite(observed):
            rng = np.random.default_rng(7)
            since_start = index[fill] - index[0]
            for _ in range(RANDOM_DRAWS):
                shift = pd.Timedelta(weeks=int(rng.integers(4, weeks - 4)))
                moved_to = index.get_indexer(index[0] + (since_start + shift) % pd.Timedelta(weeks=weeks))
                keep = moved_to >= 0
                if keep.any():
                    r = _replay(*bars, moved_to[keep], direction[keep], stop[keep], target[keep], cap, cost[keep])
                    if np.isfinite(r).any():
                        draws.append(float(np.nanmean(r)))
        draws = np.array(draws)
        out.update({
            "replay_mean_r": _finite(observed),
            "random_mean_r": _finite(draws.mean()) if len(draws) else None,
            "random_draws": int(len(draws)),
            "exits_20pct_mean_r": [_finite(m) for m in moved],
            "exits_20pct_positive_share": float(np.mean([m > 0 for m in moved])),
        })
        if len(draws):
            out["random_entries_p_value"] = round(float((np.sum(draws >= observed) + 1) / (len(draws) + 1)), 4)
        return out

    @staticmethod
    def _optimise(trades: List[Dict[str, Any]], df_m15: pd.DataFrame, symbol: str) -> Dict[str, Any]:
        """research/optimizer/PLAN.md on the in-sample trades, with this validator's costs and commission."""
        spec = _SYMBOL_SPECS.get(symbol, _DEFAULT_SPEC)
        # per side; the optimiser takes one figure: the mean of what _simulate charged these trades
        spreads = [_trade_spread(t, spec) for t in trades] or [spec["spread"] * spec["pip"]]
        cost = (float(np.mean(spreads)) + spec["slippage"] * spec["pip"]) / 2.0
        per_price = spec["pip_val"] / spec["pip"]                        # $ per lot per 1.0 of price
        m, s = optimizer.prepare(trades, df_m15, cost, lambda p: commission_per_lot(symbol, p) / per_price)
        return optimizer.optimise(m, s)

    def _shuffled_prices(self, strategy_name: str, symbol: str) -> Optional[float]:
        """Bootstrap p-value of test 1 on the symbol's prices shuffled within each clock time (ShuffledLoader).

        Nothing is left to find in them, so a significant gain means the strategy sees what it should not (a
        look-ahead, a bug), not the market. The last three years before the forward period, after one of warm-up. None when it cannot run."""
        real = self.loader.load(symbol, "M15")
        end = real.index[real.index < pd.Timestamp(FORWARD_START)][-1]
        since = end - pd.DateOffset(years=SHUFFLED_YEARS + 1)
        shuffled = StrategyValidator(ShuffledLoader(self.loader, symbol, since, seed=11))
        prepared = shuffled._prepare(strategy_name, symbol)
        if isinstance(prepared, str):
            logger.warning(f"[Validator] Shuffled prices not run for {strategy_name}×{symbol}: {prepared}")
            return None
        df, context, strategy = prepared
        start = int(df.index.searchsorted(df.index[0] + pd.DateOffset(years=1)))
        if start >= len(df) - WARMUP_BARS:
            return None
        trades = shuffled._simulate(strategy=strategy, df_m15=df, strategy_name=strategy_name,
                                    runtime_context=context, symbol=symbol, start_idx=start)
        years = max((df.index[-1] - df.index[start]).days / 365.25, 1 / 12)
        metrics = compute_metrics(trades, INITIAL_CAPITAL, period_years=years)
        return run_permutation_test(metrics["trade_returns"], N_PERMUTATIONS_DEFAULT)["p_value"]

    @staticmethod
    def _ftmo_attempts(trades: List[Dict[str, Any]], symbol: str, df_m15: pd.DataFrame) -> Dict[str, Any]:
        try:
            return challenge_attempts(trades, {symbol: df_m15}, build_rules(get_settings()))
        except Exception as exc:  # information only: it must not cost the validation
            logger.warning(f"[Validator] FTMO attempts not computed for {symbol}: {exc}")
            return {"attempts": 0, "error": str(exc)[:120]}

    @staticmethod
    def _ftmo_paths(trades: List[Dict[str, Any]], symbol: str, risk_pct: float = 1.0) -> Dict[str, Any]:
        """ftmo_risk_paths on each trade's R (net P&L over the dollars at its first stop), booked on its exit day as
        FTMO counts it: server clock - 1 h, like research/audit_2026_12_06/mc_ftmo.py. risk_pct a trade, half of it
        below the start, as live's 1 % and 0.5 %."""
        try:
            spec = _SYMBOL_SPECS.get(symbol, _DEFAULT_SPEC)
            day_r: Dict[Any, List[float]] = {}
            for t in sorted(trades, key=lambda t: t["exit_time"]):
                stop = abs(float(t["entry_price"]) - float(t.get("initial_stop", t["stop_loss"])))
                risk = stop / spec["pip"] * spec["pip_val"] * float(t["lot_size"])
                if risk > 0:
                    day = (pd.Timestamp(t["exit_time"]) - pd.Timedelta(hours=1)).date()
                    day_r.setdefault(day, []).append(float(t["pnl"]) / risk)
            return ftmo_risk_paths(list(day_r.values()), n_paths=FTMO_PATHS, target_pct=10.0, risk_pct=risk_pct,
                                   drawdown_risk_pct=risk_pct / 2)
        except Exception as exc:   # a gate: the pair stays unapproved, the rest of the result is kept
            logger.warning(f"[Validator] FTMO Monte Carlo not computed for {symbol}: {exc!r}")
            return {"paths": 0, "error": repr(exc)[:200]}

    def _calc_pnl(
        self,
        position: Dict[str, Any],
        exit_price: float,
        pip_value: float,
        exit_time: Any = None,
    ) -> Tuple[float, float]:
        entry = position["entry_price"]
        lots = position["lots"]
        pip = position.get("pip", _DEFAULT_SPEC["pip"])

        exit_cost = position.get("exit_cost", 0.0)
        if position["direction"] == "buy":
            pips = (exit_price - exit_cost - entry) / max(pip, 1e-12)
        else:
            pips = (entry - exit_price - exit_cost) / max(pip, 1e-12)

        pnl = pips * pip_value * lots - position.get("commission", 0.0)
        if exit_time is not None:
            # The file's clock is the server's: its midnights are the rollovers.
            pnl += swap_amount(position["symbol"], position["direction"], lots, position["entry_time"], exit_time, entry)
        ret = pnl / INITIAL_CAPITAL * 100.0
        return round(pnl, 4), round(ret, 6)

    # ── Walk-Forward ─────────────────────────────────────────────────────────

    def _walk_forward(
        self,
        strategy_name: str,
        df_m15: pd.DataFrame,
        runtime_context: Dict[str, Any],
        symbol: str,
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
            return {
                "wf_sharpe": 0.0,
                "pass_rate": 0.0,
                "windows_traded": 0,
                "n_windows": 0,
                "window_sharpes": [],
                "oos_returns_list": [],
            }

        start_dt = df_m15.index[0]
        end_dt = df_m15.index[-1]

        total_months = (end_dt.year - start_dt.year) * 12 + (end_dt.month - start_dt.month)
        if total_months < WF_TRAIN_MONTHS + WF_TEST_MONTHS:
            return {
                "wf_sharpe": 0.0,
                "pass_rate": 0.0,
                "windows_traded": 0,
                "n_windows": 0,
                "window_sharpes": [],
                "oos_returns_list": [],
            }

        expected_windows = max(total_months - WF_TRAIN_MONTHS, 1)
        window_sharpes: List[float] = []
        oos_returns_list: List[List[float]] = []

        cursor = start_dt
        n_windows = 0

        while True:
            train_end = cursor + relativedelta(months=WF_TRAIN_MONTHS)
            oos_start = train_end
            oos_end = oos_start + relativedelta(months=WF_TEST_MONTHS)

            if oos_end > end_dt:
                break

            oos_mask = (df_m15.index >= oos_start) & (df_m15.index < oos_end)
            df_oos = df_m15[oos_mask]

            if len(df_oos) < 20:
                cursor += relativedelta(months=1)
                continue

            strat_window = StrategyFactory.create(
                strategy_name=strategy_name,
                symbol=symbol,
                timeframe=15,
                parameters={"risk_per_trade": RISK_PCT},
            )
            if strat_window is None:
                cursor += relativedelta(months=1)
                continue

            oos_start_idx = df_m15.index.get_loc(df_oos.index[0])
            oos_end_idx = oos_start_idx + len(df_oos)

            oos_trades = self._simulate(
                strategy=strat_window,
                df_m15=df_m15,
                strategy_name=strategy_name,
                runtime_context=runtime_context,
                symbol=symbol,
                start_idx=oos_start_idx,
                end_idx=oos_end_idx,
            )
            oos_metrics = compute_metrics(oos_trades, INITIAL_CAPITAL, period_years=WF_TEST_MONTHS / 12)
            sharpe = oos_metrics["sharpe"]
            window_sharpes.append(sharpe)
            oos_returns_list.append(oos_metrics["trade_returns"])
            n_windows += 1

            if progress_cb:
                pct = prog_start + int(n_windows / expected_windows * (prog_end - prog_start))
                progress_cb(min(pct, prog_end))

            cursor += relativedelta(months=1)

        if n_windows == 0:
            return {
                "wf_sharpe": 0.0,
                "pass_rate": 0.0,
                "windows_traded": 0,
                "n_windows": 0,
                "window_sharpes": [],
                "oos_returns_list": [],
            }

        # Pooled over all OOS trades: a mean of per-window Sharpes explodes on windows of
        # 2-3 near-identical trades (std close to 0 gave values like -448).
        oos_returns = [r for window in oos_returns_list for r in window]
        oos_years = n_windows * WF_TEST_MONTHS / 12
        wf_sharpe = (
            compute_sharpe(np.array(oos_returns), len(oos_returns) / oos_years)
            if len(oos_returns) >= MIN_TRADES_FOR_SHARPE else 0.0
        )
        # A month is profitable when its trades sum above zero; only months with WF_MIN_WINDOW_TRADES trades count.
        traded = [sum(returns) > 0 for returns in oos_returns_list if len(returns) >= WF_MIN_WINDOW_TRADES]
        pass_rate = float(np.mean(traded)) if traded else 0.0

        return {
            "wf_sharpe": round(wf_sharpe, 4),
            "pass_rate": round(pass_rate, 4),
            "windows_traded": len(traded),
            "n_windows": n_windows,
            "window_sharpes": [round(s, 4) for s in window_sharpes],
            "oos_returns_list": oos_returns_list,
        }

    def _wf_permutation(
        self,
        oos_returns_list: List[List[float]],
        n_permutations: int = N_PERMUTATIONS_DEFAULT,
    ) -> float:
        """
        Bootstrap significance test on all OOS trades pooled.
        p_value = fraction of bootstrapped Sharpes <= 0. No OOS trade returns 1.0 (fail).

        Pooled, not a median of per-window p-values: a month holds too few trades for its
        own p-value to mean anything, which is what the old 0.15 threshold compensated for.
        """
        pooled = [r for returns in oos_returns_list for r in returns]
        return run_permutation_test(pooled, n_permutations, rng_seed=99)["p_value"]

    # ── Helpers ──────────────────────────────────────────────────────────────

    def _error_result(self, strategy_name: str, symbol: str, msg: str) -> Dict[str, Any]:
        logger.warning(f"[Validator] Error {strategy_name}×{symbol}: {msg}")
        return {
            "strategy_name": strategy_name,
            "symbol": symbol,
            "validated_at": datetime.now(timezone.utc).isoformat(),
            "data_rows_used": 0,
            "walk_forward_windows": 0,
            "tests": {
                "in_sample_sharpe": 0.0,
                "in_sample_p_value": 1.0,
                "in_sample_max_dd": 0.0,
                "in_sample_win_rate": 0.0,
                "in_sample_trades": 0,
                "walk_forward_sharpe": 0.0,
                "walk_forward_pass_rate": 0.0,
                "walk_forward_windows_traded": 0,
                "walk_forward_p_value": 1.0,
                "deflated_sharpe": 0.0,
                "max_drawdown": 0.0,
                "approved": False,
                "leaderboard_rank": None,
            },
            "wf_window_sharpes": [],
            "equity_curve": [],
            "error": msg,
        }

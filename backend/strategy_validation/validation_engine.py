"""
Validation Engine — orchestrates configured strategy × symbol validation runs.

Executes each test in a thread pool (CPU-bound work, no asyncio blocking).
Progress is tracked in a class-level dict accessible from the API.
"""
from typing import List, Dict, Any, Optional, Callable
from datetime import datetime, timedelta, timezone
import asyncio
import logging
import multiprocessing
import os
import queue

from database import run_state
from strategies import StrategyFactory
from . import rust_shadow
from .forward_test import forward_gate

# Max seconds to wait for a single strategy×symbol validation before skipping
# JUAN_SWING_FIB x EURUSD took 613 s (2026-11-18). Since 2026-11-29 the strategy is also asked during positions
# (live's daily caps): one SMC_ICT_BEST x EURJPY pass went from 86 to 299 s, about 700 s a test.
PER_TEST_TIMEOUT = 1200
SLOW_TEST_TIMEOUT = 3600  # SLOW_STRATEGIES, run by name only
RUN_KEY = "validation_run"            # run_state: the run in progress, so a restart resumes it
LAST_RUN_KEY = "validation_last_run"  # run_state: start and end of the last full run, for the lab's time left
RESUME_WITHIN = timedelta(hours=20)  # an older cut run is left to the next nightly one

logger = logging.getLogger("validation_engine")

# ── Strategy + symbol lists ──────────────────────────────────────────────────

STRATEGIES: List[str] = [
    # API-visible names. Aliases are allowed here but must resolve cleanly via StrategyFactory.
    # Order is intentional: simpler / faster validations first, complex MTF strategies later.
    "TREND_RSI_PULLBACK",
    "MOVING_AVERAGE",
    "RSI_STRATEGY",
    "EMA_PULLBACK",
    "VWAP_REVERSAL",
    "ASIAN_RANGE",
    "MOMENTUM_CROSS_ASSET",
    "MACRO_NEWS_SNIPER",
    "VOLUME_PROFILE",
    "ORB_LONDON_OPEN",
    "SILVER_BULLET",
    "TJR_STRATEGY",
    "LIQUIDITY_SWEEP",
    "KILLZONE_OB",
    "ICT_KILLZONE_JUDAS",
    "SMC_ICT_LIQUIDITY",
    "SMC_ICT_BEST",
    "QNN_REGIME",
    "TRADING_SASHA",
    "TREND_BREAKOUT_D1",
    "BB_SQUEEZE_SCALPING",
    "CHOON_SCALP",
    "JUAN_SWING_FIB",
    "PAUL_COT_FUNDAMENTAL",
    "PEPIJN_PYRAMID",
    "STATISTICAL_ARBITRAGE",
    "TRIPLE_RSI_MEAN_REVERSION",
]

# 12 to 50 min per test, measured 2026-11-06: at night they would only write timeouts, for 7 more
# hours of CPU next to the paper scans. Not in the default run: run them by name (POST /run).
SLOW_STRATEGIES = frozenset({
    "BB_SQUEEZE_SCALPING",
    "CHOON_SCALP",
    "PEPIJN_PYRAMID",
    "STATISTICAL_ARBITRAGE",
    "TRIPLE_RSI_MEAN_REVERSION",
})

SYMBOLS: List[str] = [
    "EURUSD",
    "GBPUSD",
    "USDJPY",
    "EURJPY",
    "GBPJPY",
    "XAUUSD",
    "XAGUSD",
    "US30.cash",
    "US100.cash",
    "AUDUSD",
    # The other live symbols (2026-11-26). Order matters: lanes take every other symbol (all on FTMO's M1 from
    # 2020 since 2026-11-28).
    "NZDUSD",
    "US500.cash",
    "USDCAD",
    "USDCHF",
    "AUDJPY",
    "BTCUSD",
    "USOIL.cash",
    "UKOIL.cash",
]

# Each lane is its own child process and keeps the bars of its own symbols only (one symbol is never in two lanes).
# The number of lanes is set at each run by lane_count: as many as the cores and the memory left hold (owner,
# 2026-11-29: "use the PC to the full, by itself"). Memory of one lane, measured 2026-11-29 (EURUSD, XAUUSD, BTCUSD
# loaded as validate() loads them, and the night's lanes of 9 symbols peaking at 1.9-2.0 GB): about 0.5 GB, plus
# 0.13-0.2 GB a symbol, plus 0.35 GB while a symbol's M1 file is read.
LANE_BASE_BYTES = 0.5e9
LANE_SYMBOL_BYTES = 0.17e9
MEMORY_RESERVE_BYTES = 1.0e9   # MongoDB's cache grows, paper and live keep running
SPARE_CORES = 2                # the backend's own loop (paper, live, API) and MongoDB


def _available_memory() -> int:
    """Bytes the kernel can still hand out: MemAvailable, under the container's own limit when it has one."""
    with open("/proc/meminfo") as fh:
        available = next(int(line.split()[1]) * 1024 for line in fh if line.startswith("MemAvailable:"))
    try:
        limit = open("/sys/fs/cgroup/memory.max").read().strip()
        if limit != "max":
            available = min(available, int(limit) - int(open("/sys/fs/cgroup/memory.current").read()))
    except (OSError, ValueError):
        pass
    return available


def lane_count(n_symbols: int, cores: Optional[int] = None, available: Optional[int] = None,
               lane_extra: float = 0.0) -> int:
    """Lanes for a run: one per core left over, fewer while their memory would not fit in what is free now. Read at
    the start of each run, with the last run's lanes already stopped: more memory given to Docker, more lanes.
    `lane_extra`: what each lane holds besides its Python child (the lab's botcore rows server)."""
    cores = (os.cpu_count() or 1) if cores is None else cores
    budget = (_available_memory() if available is None else available) - MEMORY_RESERVE_BYTES
    n = max(1, min(cores - SPARE_CORES, n_symbols))
    while n > 1 and n * (LANE_BASE_BYTES + LANE_SYMBOL_BYTES * -(-n_symbols // n) + lane_extra) > budget:
        n -= 1
    return n


def chalom_pairs() -> List[tuple]:
    """(copy, symbol) of every registered CHALOM copy (strategy_lab.tune) but those of slow strategies."""
    by_tag = {s.upper().replace(".", "_"): s for s in SYMBOLS}
    return [(n, by_tag[n.split("_CHALOM_", 1)[1]]) for n in sorted(StrategyFactory.list_strategies())
            if "_CHALOM_" in n and n.split("_CHALOM_", 1)[1] in by_tag
            and StrategyFactory.base_name(n) not in SLOW_STRATEGIES]


def get_validation_strategies() -> List[str]:
    """Return the normalized list of strategy names exposed by validation APIs/UI."""
    return list(STRATEGIES)


def get_validation_symbols() -> List[str]:
    """Return the normalized list of symbols exposed by validation APIs/UI."""
    return list(SYMBOLS)


def get_validation_strategy_options() -> List[Dict[str, Any]]:
    """Return validation strategy options with canonical-name metadata."""
    registered = set(StrategyFactory.list_strategies())
    options: List[Dict[str, Any]] = []

    for name in STRATEGIES:
        canonical_name = StrategyFactory.resolve_name(name)
        info = StrategyFactory.get_strategy_info(canonical_name)
        options.append({
            "name": name,
            "canonical_name": canonical_name,
            "registered": canonical_name in registered,
            "description": info.get("description", "") if info else "",
        })

    return options


def _validation_worker(tasks, results, progress) -> None:
    """Child process: validations one after the other, keeping its loaded bars between tests."""
    try:   # short of memory, the kernel kills a validation lane, not MongoDB or the backend running paper and live
        with open("/proc/self/oom_score_adj", "w") as fh:
            fh.write("1000")
    except OSError:
        pass
    from strategy_validation.validator import StrategyValidator

    validator = StrategyValidator()

    def on_progress(pct: int) -> None:
        progress.value = int(pct)

    while True:
        job = tasks.get()
        if job is None:
            return
        try:
            results.put(("ok", validator.validate(job[0], job[1], on_progress)))
        except Exception as exc:
            results.put(("error", f"{type(exc).__name__}: {exc}"))


class _ValidationProcess:
    """Validations in a child process. In the backend's own process they shared the GIL with the paper and live
    loops: JUDAS, LIQUIDITY_SWEEP and KILLZONE_OB ran in 387-422 s alone and timed out at 600 s at night
    (2026-11-21), and the API answered in 14 s. A child is also killed at the time limit, where a thread could
    only be asked to stop."""

    def __init__(self) -> None:
        self._ctx = multiprocessing.get_context("spawn")   # no fork of a process running threads and an event loop
        self._proc = None

    def _start(self) -> None:
        self._tasks, self._results = self._ctx.Queue(), self._ctx.Queue()
        self._progress = self._ctx.Value("i", 0)
        self._proc = self._ctx.Process(target=_validation_worker, args=(self._tasks, self._results, self._progress),
                                       daemon=True, name="validation")
        self._proc.start()

    async def run(self, strategy_name: str, symbol: str, timeout: float,
                  on_progress: Optional[Callable[[int], None]] = None) -> Dict[str, Any]:
        if self._proc is None or not self._proc.is_alive():
            self._start()
        self._progress.value = 0
        self._tasks.put((strategy_name, symbol))
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            try:
                kind, payload = self._results.get_nowait()
                break
            except queue.Empty:
                pass
            if not self._proc.is_alive():
                self._proc = None
                raise RuntimeError("validation process stopped")
            if loop.time() >= deadline:
                self.stop()
                raise asyncio.TimeoutError()
            if on_progress is not None:
                on_progress(self._progress.value)
            await asyncio.sleep(0.5)
        if kind == "error":
            raise RuntimeError(payload)
        return payload

    def stop(self) -> None:
        if self._proc is not None:
            if self._proc.is_alive():
                self._proc.terminate()
                self._proc.join(5)
            self._proc = None


class ValidationEngine:
    """
    Orchestrator for all validation runs.
    Progress is stored as a class-level dict so any request can poll it.
    """

    _progress: Dict[str, Any] = {
        "total":   0,
        "done":    0,
        "running": False,
        "current": "",
        "current_pct": 0,    # % within current test (0-100)
        "started_at": None,
        "errors":  [],
    }

    def __init__(self):
        self._runners: List[_ValidationProcess] = []

    def _new_runners(self, n_symbols: int) -> List["_ValidationProcess"]:
        n = lane_count(n_symbols)
        logger.info(f"[Engine] {n} lanes: {os.cpu_count()} cores, {_available_memory() / 1e9:.1f} GB free")
        return [_ValidationProcess() for _ in range(n)]

    def stop_current(self) -> None:
        """Kill the tests in progress (the run itself stops between tests)."""
        for runner in self._runners:
            runner.stop()

    # ── Public API ───────────────────────────────────────────────────────────

    async def run_all(
        self,
        db,
        strategies: Optional[List[str]] = None,
        symbols: Optional[List[str]] = None,
        resume_from: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """
        Run strategy × symbol combinations and save to MongoDB.
        Uses asyncio.run_in_executor + per-test timeout to avoid blocking forever.
        Optional `strategies` / `symbols` lists to run a subset only.
        resume_from: start of a run cut by a restart; the tests it saved since then are not run again.
        """
        if ValidationEngine._progress["running"]:
            logger.warning("[Engine] Validation already running — skipping")
            return []

        strat_list = strategies if strategies else [s for s in STRATEGIES if s not in SLOW_STRATEGIES]
        sym_list   = symbols   if symbols   else SYMBOLS
        combos     = [(s, sym) for s in strat_list for sym in sym_list]
        if not strategies:   # strategy_lab: each CHALOM copy, on the one symbol it was made for
            combos += [pair for pair in chalom_pairs() if pair[1] in sym_list]
        all_combos = list(combos)   # a resumed run skips those saved before the restart; the Rust shadow takes all

        started_at = resume_from or datetime.now(timezone.utc).isoformat()
        ValidationEngine._progress.update({
            "total":       len(combos),
            "done":        0,
            "running":     True,
            "current":     "",
            "current_pct": 0,
            "started_at":  started_at,
            "resumed_at":  datetime.now(timezone.utc).isoformat() if resume_from else None,
            "errors":      [],
        })

        results: List[Dict[str, Any]] = []
        current: Dict[int, str] = {}
        pcts: Dict[int, int] = {}
        repo = None
        mode, n_trials = "python", 0   # rust_shadow: set from user_settings once the run starts

        def _bar_progress(lane: int, pct: int) -> None:
            pcts[lane] = pct
            ValidationEngine._progress["current_pct"] = sum(pcts.values()) // len(pcts)

        async def _lane(lane: int, runner: "_ValidationProcess", jobs) -> None:
            for strategy_name, symbol in jobs:
                if not ValidationEngine._progress["running"]:
                    # Stop requested externally
                    logger.info("[Engine] Stop requested — aborting validation")
                    break

                current[lane], pcts[lane] = f"{strategy_name} × {symbol}", 0
                ValidationEngine._progress["current"] = " | ".join(current[k] for k in sorted(current))
                timeout = SLOW_TEST_TIMEOUT if StrategyFactory.base_name(strategy_name) in SLOW_STRATEGIES else PER_TEST_TIMEOUT
                try:
                    result = None
                    if mode == "rust":
                        try:
                            result = await rust_shadow.botcore_validate(strategy_name, symbol, n_trials)
                            result["engine"] = "rust"
                        except RuntimeError as exc:
                            logger.warning(f"[Engine] {strategy_name}×{symbol}: {exc}; validated by Python")
                    if result is None:
                        result = await runner.run(strategy_name, symbol, timeout, lambda pct: _bar_progress(lane, pct))
                    if repo is not None:
                        result = await forward_gate(db, result)   # P8: approved needs the forward too
                    results.append(result)
                    if repo is not None:
                        await repo.save(result)
                except asyncio.TimeoutError:
                    err_msg = f"{strategy_name}×{symbol}: timeout after {timeout}s"
                    logger.error(f"[Engine] {err_msg}")   # the runner has killed its process
                    ValidationEngine._progress["errors"].append(err_msg)
                    if repo is not None:
                        await repo.save({
                            "strategy_name": strategy_name,
                            "symbol": symbol,
                            "validated_at": datetime.now(timezone.utc).isoformat(),
                            "error": f"Timeout after {timeout}s",
                            "tests": {"approved": False, "in_sample_trades": 0},
                        })
                except Exception as e:
                    err_msg = f"{strategy_name}×{symbol}: {e}"
                    logger.error(f"[Engine] Validation error — {err_msg}")
                    ValidationEngine._progress["errors"].append(err_msg)
                finally:
                    ValidationEngine._progress["done"] += 1
            current.pop(lane, None)

        try:
            from database.repositories.validation_repository import ValidationRepository
            repo = ValidationRepository(db) if db is not None else None
            if db is not None:
                mode = await rust_shadow.engine_mode(db)
            if mode != "python":   # tonight's count, as the lanes compute it when they start
                from strategy_validation.validator import validation_trials
                n_trials = validation_trials()
            logger.info(f"[Engine] validation engine: {mode}")
            if resume_from and db is not None:
                saved = await db["strategy_validations"].find(
                    {"validated_at": {"$gte": resume_from}}, {"strategy_name": 1, "symbol": 1, "_id": 0}).to_list(None)
                done = {(d["strategy_name"], d["symbol"]) for d in saved}
                combos = [c for c in combos if c not in done]
                ValidationEngine._progress["done"] = ValidationEngine._progress["total"] - len(combos)
                logger.info(f"[Engine] Resuming the run of {started_at}: {len(combos)} tests left")
            await run_state.save(db, RUN_KEY, {"strategies": strategies, "symbols": symbols, "started_at": started_at})
            from strategy_lab import job as lab   # its tuning lanes stop now, before the free memory is read: 30 s
            lab.release_memory()                   # later (its own guard), the nights of 2026-12 ran on 1 lane, ~18 h
            self._runners = self._new_runners(len(sym_list))
            lanes = [[c for c in combos if sym_list.index(c[1]) % len(self._runners) == k]
                     for k in range(len(self._runners))]

            await asyncio.gather(*(_lane(k, r, jobs) for k, (r, jobs) in enumerate(zip(self._runners, lanes)) if jobs))

            # Update leaderboard ranks
            if repo is not None:
                await repo.update_leaderboard_ranks()
            if ValidationEngine._progress["running"]:   # ended by itself (a stop or a shutdown leaves it False)
                await run_state.clear(db, RUN_KEY)
                # the nightly run's length: the lab's lanes pause that long. A resumed run's clock counts the
                # restarts' downtime (12-06: 22.7 h, so the page showed 100 days), so the last clean night stays
                if not strategies and not symbols and not resume_from:
                    await run_state.save(db, LAST_RUN_KEY, {"started_at": started_at,
                                                            "ended_at": datetime.now(timezone.utc).isoformat()})
                if mode == "shadow" and all_combos:
                    for runner in self._runners:
                        runner.stop()   # their loaded bars, before botcore's processes start
                    checked = [0]

                    def _tick() -> None:
                        checked[0] += 1
                        ValidationEngine._progress["current"] = f"Rust shadow {checked[0]}/{len(all_combos)}"
                    try:   # information only: it never changes what the bot uses
                        await rust_shadow.shadow_pass(db, all_combos, n_trials, started_at, _tick)
                    except Exception as exc:
                        logger.error(f"[Engine] Rust shadow failed: {exc!r}")
                elif mode == "rust" and all_combos:
                    picked = rust_shadow.sample(all_combos)
                    checker = _ValidationProcess()
                    self._runners.append(checker)   # stopped with the others below, a shutdown included
                    checked = [0]

                    def _tick() -> None:
                        checked[0] += 1
                        ValidationEngine._progress["current"] = f"Python check {checked[0]}/{len(picked)}"

                    async def _python(name: str, symbol: str) -> Dict[str, Any]:
                        slow = StrategyFactory.base_name(name) in SLOW_STRATEGIES
                        return await checker.run(name, symbol, SLOW_TEST_TIMEOUT if slow else PER_TEST_TIMEOUT)
                    try:   # information only: the stored results stay Rust's
                        await rust_shadow.python_check(db, picked, started_at, _python, _tick)
                    except Exception as exc:
                        logger.error(f"[Engine] Python check failed: {exc!r}")
                    try:   # the Backtest page's Rust results of the day
                        ValidationEngine._progress["current"] = "Python check of the Rust backtests"
                        await rust_shadow.backtest_check(db)
                    except Exception as exc:
                        logger.error(f"[Engine] backtest check failed: {exc!r}")
                    try:   # the validation page's Rust reports
                        ValidationEngine._progress["current"] = "Python check of the Rust reports"
                        from strategy_validation import rust_reports
                        await rust_reports.python_check(db)
                    except Exception as exc:
                        logger.error(f"[Engine] reports check failed: {exc!r}")

        finally:
            ValidationEngine._progress["running"] = False
            ValidationEngine._progress["current"] = ""
            for runner in self._runners:
                runner.stop()   # their loaded bars would stay in memory until the next night

        logger.info(
            f"[Engine] Validation complete — "
            f"{len(results)}/{len(combos)} successful, "
            f"{len(ValidationEngine._progress['errors'])} errors"
        )
        return results

    async def run_single(
        self,
        strategy_name: str,
        symbol: str,
        db,
    ) -> Dict[str, Any]:
        """Run validation for a single strategy × symbol pair, in a process of its own (a full run may be going); by
        botcore in the "rust" engine mode, Python when it cannot."""
        result = None
        if db is not None and await rust_shadow.engine_mode(db) == "rust":
            try:
                from strategy_validation.validator import validation_trials
                result = await rust_shadow.botcore_validate(strategy_name, symbol, validation_trials())
                result["engine"] = "rust"
            except RuntimeError as exc:
                logger.warning(f"[Engine] {strategy_name} × {symbol} by Python: {exc}")
        if result is None:
            runner = _ValidationProcess()
            try:
                result = await runner.run(strategy_name, symbol, SLOW_TEST_TIMEOUT)
            finally:
                runner.stop()
        if db is not None:
            try:
                from database.repositories.validation_repository import ValidationRepository
                repo = ValidationRepository(db)
                await repo.save(await forward_gate(db, result))   # P8: approved needs the forward too
            except Exception as e:
                logger.error(f"[Engine] DB save error: {e}")
        return result

    @classmethod
    def get_progress(cls) -> Dict[str, Any]:
        return dict(cls._progress)


async def cut_run(db) -> Optional[Dict[str, Any]]:
    """The run a restart cut (its saved request), or None. One older than RESUME_WITHIN is dropped: the nightly
    run of 02:00 UTC covers everything again."""
    state = await run_state.load(db, RUN_KEY)
    if not state:
        return None
    if datetime.now(timezone.utc) - datetime.fromisoformat(state["started_at"]) > RESUME_WITHIN:
        logger.info(f"[Engine] The run of {state['started_at']} was cut too long ago: left to the nightly run")
        await run_state.clear(db, RUN_KEY)
        return None
    return state


# Singleton
_engine: Optional[ValidationEngine] = None


def get_validation_engine() -> ValidationEngine:
    global _engine
    if _engine is None:
        _engine = ValidationEngine()
    return _engine

"""The lab's runs: each candidate's settings simulated in child processes, as many lanes as validation_engine's
lane_count allows and each simulation under its PER_TEST_TIMEOUT, then the judge (param_search.run) in a child too.

Weekly, Saturday 12:00 UTC (markets shut) to Sunday 01:30 UTC, half an hour before the nightly validation. Any run,
manual ones included, stops starting work at the next 01:30 UTC and never runs next to a validation. What a run
did not finish resumes the next time from the saved trades; a run a restart cut (Docker stopped, PC off) is taken up
at the next startup (run_state). Child processes, as the validation's: in the backend's own process they would share
the GIL with paper and live.
"""
from __future__ import annotations

import asyncio
import os
import json
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from database import run_state
from strategies.strategy_factory import StrategyFactory
from strategy_validation import rust_shadow
from strategy_validation.best_per_symbol import live_available_strategies
from strategy_validation.validation_engine import (
    LAST_RUN_KEY, PER_TEST_TIMEOUT, ValidationEngine, _ValidationProcess, lane_count,
)

from . import param_search, registry, rust_rows

logger = logging.getLogger("strategy_lab.job")

SLOT_LENGTH = timedelta(hours=13, minutes=30)   # Saturday 12:00 to Sunday 01:30 UTC
JUDGE_TIMEOUT = 3600       # the validator's controls on each market and the final period
JUDGE_MIN_TIME = 600       # not started with less left before the deadline
TUNE_TIMEOUT = 72 * 3600   # one strategy on one symbol: hundreds of settings for the slow ones; saved as it goes
RUN_KEY = "lab_run"        # run_state: the run in progress, so a restart resumes it
LISTING_TTL = 30.0         # seconds between two listings of the saved simulations for /status
ORDER = {"paper": 0, "forward": 1, "validated": 2, "candidate": 3, "to_clarify": 4, "rejected": 5}

_progress: Dict[str, Any] = {"running": False, "kind": None, "current": "", "done": 0, "total": 0, "started_at": None,
                             "deadline": None, "finished": [], "errors": []}
_lanes: List["_LabProcess"] = []
_listing: Dict[str, Any] = {"at": 0.0, "files": {}, "trials": {}, "left": {}}


def _lab_worker(tasks, results, progress) -> None:
    """Child process: lab jobs one after the other. A job: (strategy, JSON of {"kind": "simulate", "setting",
    "symbol"}, {"kind": "judge", "family"} or {"kind": "tune", "symbol", "family"})."""
    try:   # short of memory, the kernel kills a lab lane, not MongoDB or the backend running paper and live
        with open("/proc/self/oom_score_adj", "w") as fh:
            fh.write("1000")
    except OSError:
        pass
    from strategy_validation.validator import StrategyValidator

    validator = StrategyValidator(param_search.CutLoader(param_search.HOLDOUT_START))
    symbol_held = None
    while True:
        job = tasks.get()
        if job is None:
            return
        try:
            name, payload = job[0], json.loads(job[1])
            rust_rows.enabled = payload.get("engine") == "rust"
            if payload["kind"] == "simulate":
                param_search.simulate_one(validator, registry.load(name), payload["setting"], payload["symbol"])
                results.put(("ok", {}))
            elif payload["kind"] == "tune":
                from . import tune
                if payload["symbol"] != symbol_held:   # a tuning lane holds one symbol's bars at a time
                    from strategy_validation.data_loader import CSVDataLoader
                    CSVDataLoader.clear_cache()
                    tune._frames.clear()
                    symbol_held = payload["symbol"]
                results.put(("ok", tune.run_unit(name, payload["symbol"], payload["family"])))
            else:
                results.put(("ok", param_search.run(name, payload["family"])))
        except Exception as exc:
            results.put(("error", f"{type(exc).__name__}: {exc}"))


class _LabProcess(_ValidationProcess):
    """The validation's child process (time limit, kill, restart), running lab jobs."""

    def _start(self) -> None:
        self._tasks, self._results = self._ctx.Queue(), self._ctx.Queue()
        self._progress = self._ctx.Value("i", 0)
        self._proc = self._ctx.Process(target=_lab_worker, args=(self._tasks, self._results, self._progress),
                                       daemon=True, name="strategy-lab")
        self._proc.start()


# ── time ──────────────────────────────────────────────────────────────────────

def next_slot(now: datetime) -> datetime:
    """Start of the weekly slot: now when inside it, else the next Saturday 12:00 UTC."""
    base = (now + timedelta(days=5 - now.weekday())).replace(hour=12, minute=0, second=0, microsecond=0)
    for k in (-1, 0, 1):
        start = base + timedelta(weeks=k)
        if now < start + SLOT_LENGTH:
            return max(start, now)
    raise AssertionError("unreachable: next week's slot always ends after now")


def deadline(now: datetime) -> datetime:
    """The next 01:30 UTC: half an hour before the nightly validation."""
    t = now.replace(hour=1, minute=30, second=0, microsecond=0)
    return t if t > now else t + timedelta(days=1)


def _may_go_on(until: datetime) -> bool:
    return (_progress["running"] and datetime.now(timezone.utc) < until
            and not ValidationEngine.get_progress()["running"])


# ── runs ──────────────────────────────────────────────────────────────────────

async def family_p_values(db, disabled_csv: str) -> List[float]:
    """Walk-forward p of the latest validation of every pair best_per_symbol picks from (its strategies live may
    run): the lab's Benjamini-Hochberg counts that selection too."""
    validations = await db["strategy_validations"].find(
        {"tests.walk_forward_p_value": {"$exists": True}},
        {"strategy_name": 1, "symbol": 1, "validated_at": 1, "tests.walk_forward_p_value": 1, "_id": 0},
    ).to_list(None)
    available, latest = set(live_available_strategies(disabled_csv)), {}
    for v in sorted(validations, key=lambda v: str(v.get("validated_at", ""))):
        latest[(StrategyFactory.resolve_name(v["strategy_name"]), v["symbol"])] = v
    return [float(v["tests"]["walk_forward_p_value"]) for (s, _), v in latest.items() if s in available]


async def _search(record: Dict[str, Any], family: List[float], until: datetime, engine: str = "python") -> None:
    name, sheet = record["name"], record["versions"][-1]["sheet"]
    todo = [(s, m) for s in param_search.settings(sheet) for m in sheet["markets"]
            if not param_search.cache_path(record, s, m).exists()]
    _progress["total"] += len(todo)
    extra = rust_rows.LANE_BYTES if engine == "rust" else 0.0
    _lanes[:] = [_LabProcess() for _ in range(max(1, min(lane_count(len(sheet["markets"]), lane_extra=extra),
                                                        len(todo) or 1)))]
    failed: List[str] = []

    async def lane(proc: _LabProcess) -> None:
        while todo and _may_go_on(until):
            setting, symbol = todo.pop(0)
            _progress["current"] = f"{name}: {param_search.key(setting)} on {symbol}"
            try:
                await proc.run(name, json.dumps({"kind": "simulate", "setting": setting, "symbol": symbol,
                                                 "engine": engine}), PER_TEST_TIMEOUT)
            except Exception as exc:
                failed.append(f"{param_search.key(setting)} on {symbol}: {type(exc).__name__} {exc}")
            _progress["done"] += 1

    try:
        await asyncio.gather(*(lane(p) for p in _lanes))
        if not _progress["running"] or todo:   # stopped, out of time or a validation started: resumes later
            return
        if failed:
            _progress["errors"] += failed
            registry.record_verdict(name, "simulation_failed", f"{len(failed)} simulation(s) failed, the search "
                                    f"waits for the next run: {'; '.join(failed[:3])}", details={"failed": failed})
            return
        left = (until - datetime.now(timezone.utc)).total_seconds()
        if left < JUDGE_MIN_TIME or not _may_go_on(until):
            return
        _progress["current"] = f"{name}: judging"
        await _lanes[0].run(name, json.dumps({"kind": "judge", "family": family, "engine": engine}),
                            min(JUDGE_TIMEOUT, left))
        record = registry.load(name)
        _progress["finished"].append({"name": name, "status": record["status"],
                                      "reason": record["history"][-1]["reason"]})
    except Exception as exc:
        _progress["errors"].append(f"{name}: {type(exc).__name__} {exc}")
        logger.error(f"[Lab] {name}: {exc!r}")
    finally:
        for p in _lanes:
            p.stop()
        _lanes.clear()


async def run_all(db, names: Optional[List[str]] = None, until: Optional[datetime] = None,
                  disabled_csv: str = "") -> None:
    """Search every candidate (or those named) until `until`, the next 01:30 UTC by default."""
    if _progress["running"] or ValidationEngine.get_progress()["running"]:
        logger.info("[Lab] not started: a lab run or a validation is in progress")
        return
    now = datetime.now(timezone.utc)
    until = until or deadline(now)
    _progress.update(running=True, kind="sheets", current="", done=0, total=0, started_at=now.isoformat(timespec="seconds"),
                     deadline=until.isoformat(timespec="seconds"), finished=[], errors=[])
    await run_state.save(db, RUN_KEY, {"kind": "sheets", "names": names, "deadline": _progress["deadline"],
                                       "started_at": _progress["started_at"]})
    try:
        family = await family_p_values(db, disabled_csv) if db is not None else []
        engine = await rust_shadow.engine_mode(db, rust_rows.ENGINE_KEY) if db is not None else "python"
        logger.info(f"[Lab] simulations by {engine}")
        for record in registry.all_records():
            if record["status"] == "candidate" and (not names or record["name"] in names) and _may_go_on(until):
                await _search(record, family, until, engine)
        if _progress["running"]:   # ended by itself (a stop or a shutdown leaves it False)
            await run_state.clear(db, RUN_KEY)
    finally:
        _progress.update(running=False, current="")
        if db is not None:
            await rust_rows.report(db, _progress["started_at"])


def tune_lanes(n_symbols: int, cores: Optional[int] = None, available: Optional[int] = None,
               lane_extra: float = 0.0) -> int:
    """Lanes of a tuning run: a lane holds one symbol's bars at a time, so as many as the free memory holds at the
    validation's own sizes (lane base + one symbol, + `lane_extra` for its botcore server), one core or more left
    over."""
    from strategy_validation import validation_engine as ve
    cores = (os.cpu_count() or 1) if cores is None else cores
    budget = (ve._available_memory() if available is None else available) - ve.MEMORY_RESERVE_BYTES
    return max(1, min(cores - ve.SPARE_CORES, n_symbols,
                      int(budget // (ve.LANE_BASE_BYTES + ve.LANE_SYMBOL_BYTES + lane_extra))))


async def run_tune(db, names: List[str], disabled_csv: str = "", first_started_at: Optional[str] = None) -> None:
    """Tune the named bot strategies on every symbol, until done (owner: it may run day and night). Each lane takes
    the next symbol and tunes every strategy on it. The nightly validation goes first: while it runs, the lanes are
    stopped (their memory is its lanes') and their searches resume afterwards from the saved simulations.
    first_started_at: start of the run a restart cut, which this one goes on with."""
    from strategy_validation.validation_engine import SYMBOLS
    from . import tune

    if _progress["running"]:
        logger.info("[Lab] tuning not started: a lab run is in progress")
        return
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    _progress.update(running=True, kind="tune", current="", done=0, total=0, started_at=now, work_started_at=None,
                     first_started_at=first_started_at or now, resumed_at=now if first_started_at else None,
                     names=list(names), deadline=None, finished=[], errors=[], lanes={})
    await run_state.save(db, RUN_KEY, {"kind": "tune", "names": list(names), "started_at": first_started_at or now})
    validating = lambda: ValidationEngine.get_progress()["running"]   # noqa: E731
    try:
        symbols = [s for s in SYMBOLS if any(not tune.done(n, s) for n in names)]
        _progress["total"] = len(names) * len(SYMBOLS)   # the whole run, what earlier runs did counted done
        _progress["done"] = _progress["total"] - sum(not tune.done(n, s) for n in names for s in symbols)
        while validating() and _progress["running"]:   # lanes sized on the memory the validation leaves
            _progress["current"] = "waiting for the validation to end"
            await asyncio.sleep(60)
        family = await family_p_values(db, disabled_csv) if db is not None else []
        engine = await rust_shadow.engine_mode(db, rust_rows.ENGINE_KEY) if db is not None else "python"
        logger.info(f"[Lab] tuning simulations by {engine}")
        _progress["files_at_start"] = sum(len(v) for v in _saved_simulations(force=True).values())
        await _pace_inputs(db)
        _progress["work_started_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        _lanes[:] = [_LabProcess() for _ in range(
            tune_lanes(len(symbols) or 1, lane_extra=rust_rows.LANE_BYTES if engine == "rust" else 0.0))]
        finished = asyncio.Event()

        async def guard() -> None:
            ticks = 0
            while not finished.is_set():
                if validating():
                    release_memory()
                ticks += 1
                if ticks % 120 == 0:   # hourly: the lanes measure strategies not tuned before
                    await _pace_inputs(db)
                await asyncio.sleep(30)

        async def lane(proc: _LabProcess) -> None:
            k = _lanes.index(proc)
            while symbols and _progress["running"]:
                symbol = symbols.pop(0)
                queue = [n for n in names if not tune.done(n, symbol)]
                while queue and _progress["running"]:
                    while _progress["running"] and validating():
                        _progress["current"] = "paused while the validation runs"
                        _progress["lanes"][k] = {"unit": "paused while the validation runs"}
                        await asyncio.sleep(60)
                    name = queue[0]
                    _progress["current"] = f"{name} on {symbol}"
                    _progress["lanes"][k] = {"unit": f"{name} on {symbol}", "name": name, "symbol": symbol,
                                             "since": datetime.now(timezone.utc).isoformat(timespec="seconds")}
                    try:
                        out = await proc.run(name, json.dumps({"kind": "tune", "symbol": symbol, "family": family,
                                                               "engine": engine}), TUNE_TIMEOUT)
                    except Exception as exc:
                        if validating() or not _progress["running"]:
                            continue   # stopped for the validation (or by the owner): resumes from saved simulations
                        out = {"status": "error", "reason": f"{type(exc).__name__} {exc}"}
                        _progress["errors"].append(f"{name} on {symbol}: {out['reason']}")
                    queue.pop(0)
                    if out.get("copy"):
                        tune.import_copy(out["copy"])   # paper, live and best_per_symbol see it at once
                    _progress["finished"].append({"name": name, "symbol": symbol, "status": out.get("status"),
                                                  "reason": out.get("reason")})
                    _progress["done"] += 1

        watcher = asyncio.create_task(guard())
        await asyncio.gather(*(lane(p) for p in list(_lanes)))
        finished.set()
        await watcher
        if _progress["running"]:   # every search done (a stop or a shutdown leaves it False)
            await run_state.clear(db, RUN_KEY)
    finally:
        for p in _lanes:
            p.stop()
        _lanes.clear()
        _progress.update(running=False, current="", lanes={})
        if db is not None:
            await rust_rows.report(db, now)


def stop() -> None:
    _progress["running"] = False
    _progress["current"] = "Stopping…"
    for p in list(_lanes):
        p.stop()


def release_memory() -> None:
    """A tuning run's lanes stop at once and give their memory back; they resume from their saved simulations once
    the validation ends. Called by the validation before it reads the free memory for its own lanes."""
    if _progress.get("kind") == "tune":
        for p in list(_lanes):
            p.stop()


def is_running() -> bool:
    return bool(_progress["running"])


def _saved_simulations(force: bool = False) -> Dict[str, List[str]]:
    """File names of the saved tuning simulations by strategy, and the settings each finished search tried, read at
    most every LISTING_TTL seconds and with no stat: on the Windows bind mount, 1 088 stats took 2 to 8 s and /status
    held the API that long every 10 s."""
    from strategy_validation.validation_engine import SYMBOLS
    from . import tune
    if force or time.monotonic() - _listing["at"] > LISTING_TTL:
        root = tune.RUNS_DIR
        dirs = os.listdir(root) if root.exists() else []
        _listing["files"] = {d: os.listdir(root / d) for d in dirs if (root / d).is_dir()}
        _listing["trials"], _listing["left"] = {}, {}
        for n in _progress.get("names") or []:
            entries = tune.load_store(n)["symbols"]
            _listing["trials"][n] = [e["trials"] for e in entries.values()
                                     if e.get("status") in tune.DONE and e.get("trials")]
            _listing["left"][n] = sum(entries.get(s, {}).get("status") not in tune.DONE for s in SYMBOLS)
        _listing["at"] = time.monotonic()
    return _listing["files"]


def _median_setting_seconds() -> Dict[str, float]:
    """Median time a lane took for one setting, strategy by strategy, from the saved simulations' times (gaps between
    two settings of the same search; over 4 h is a stop). Read at the start of a run and hourly (one stat a file), so
    the time left shows at once. Per strategy, as they differ 60-fold: RSI or MovingAverage about 35 s a setting,
    BB_SQUEEZE_SCALPING or CHOON_SCALP 30 to 36 min (2026-12-05); one median for all said 53 s while every lane was
    on a slow one."""
    from . import tune
    root, out = tune.RUNS_DIR, {}
    for d in (os.listdir(root) if root.exists() else []):
        times: Dict[str, List[float]] = {}
        for f in os.listdir(root / d):
            times.setdefault(f.split("_", 1)[-1], []).append(os.path.getmtime(root / d / f))
        gaps = []
        for ts in times.values():
            ts.sort()
            gaps += [b - a for a, b in zip(ts, ts[1:]) if 0 < b - a < 4 * 3600]
        if gaps:
            out[d] = sorted(gaps)[len(gaps) // 2]
    return out


async def _pace_inputs(db) -> None:
    """What the time left reads: each strategy's median time a setting, and how long the last full validation took
    (the lanes pause while it runs). At the start of a run, then hourly."""
    _progress["setting_seconds"] = await asyncio.to_thread(_median_setting_seconds)
    try:
        last = await run_state.load(db, LAST_RUN_KEY)
    except Exception as exc:   # the guard calling this hourly must go on pausing the lanes
        logger.warning(f"[Lab] last validation's length not read: {exc!r}")
        last = None
    if last:
        _progress["validation_seconds"] = (datetime.fromisoformat(last["ended_at"])
                                           - datetime.fromisoformat(last["started_at"])).total_seconds()


def _seconds_left(out: Dict[str, Any]) -> Optional[int]:
    """Time until the tuning ends, rough. Each search left costs its strategy's mean settings a search (all strategies'
    mean before one has finished) times its median time a setting, less what the lanes did on theirs; the lanes
    share it; and each day the nightly validation takes its last length off. Strategies differ 60-fold, so not the
    lanes' pace of the moment: on slow strategies it said 186 days (2026-12-06). A strategy not measured yet counts
    at the mean of those measured (as the slowest, the first estimate was about 4 times too long); a lane measures
    it after 2 settings, read within the hour."""
    known, trials = out.get("setting_seconds") or {}, _listing["trials"]
    every = [t for v in trials.values() for t in v]
    if not out["running"] or not out.get("lanes") or not known or not every:
        return None
    typical = sum(known.values()) / len(known)
    mean = lambda v: sum(v) / len(v)   # noqa: E731
    work = sum(left * mean(trials.get(n) or every) * known.get(n, typical) for n, left in _listing["left"].items())
    work -= sum(v.get("simulations", 0) * known.get(v["name"], typical) for v in out["lanes"].values() if "name" in v)
    night = min(out.get("validation_seconds") or 0.0, 20 * 3600.0)
    return int(max(work, 0.0) / len(out["lanes"]) * 86400 / (86400 - night))


def progress() -> Dict[str, Any]:
    """The run's state; for a tuning run also what each lane is on, the settings simulated so far, and a rough
    time left (seconds_left)."""
    out = dict(_progress)
    if out.get("kind") != "tune" or not out.get("started_at"):
        return out
    files = _saved_simulations()
    out["simulations_total"] = sum(len(v) for v in files.values())
    out["simulations_this_run"] = max(out["simulations_total"] - out.get("files_at_start", out["simulations_total"]), 0)
    out["lanes"] = {k: {**v, "simulations": sum(f.endswith(f"_{v['symbol']}.json") for f in files.get(v["name"], []))}
                    if "name" in v else dict(v) for k, v in (out.get("lanes") or {}).items()}
    out["seconds_left"] = _seconds_left(out)
    return out


async def resume_after_restart(db, disabled_csv: str = "") -> None:
    """The lab run a restart cut goes on: a tuning from its saved simulations, a sheet search until its deadline."""
    from . import tune
    state = await run_state.load(db, RUN_KEY)
    if not state:
        return
    if state.get("kind") == "tune":
        usable = {o["name"] for o in await asyncio.to_thread(tune.options) if o["usable"]}
        names = [n for n in state.get("names") or [] if n in usable]
        if names:
            logger.info(f"[Lab] Resuming the tuning started {state['started_at']} ({len(names)} strategies)")
            await run_tune(db, names, disabled_csv, first_started_at=state["started_at"])
            return
    elif state.get("kind") == "sheets" and datetime.fromisoformat(state["deadline"]) > datetime.now(timezone.utc):
        logger.info(f"[Lab] Resuming the sheet search started {state['started_at']}")
        await run_all(db, state.get("names"), datetime.fromisoformat(state["deadline"]), disabled_csv)
        return
    await run_state.clear(db, RUN_KEY)


def leaderboard(records: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """Every lab strategy: status, last verdict and its reason, the search's figures, versions and history."""
    rows = []
    for r in registry.all_records() if records is None else records:
        sheet, last = r["versions"][-1]["sheet"], r["history"][-1]
        search = next((h["details"] for h in reversed(r["history"]) if h["verdict"] == "search"), {})
        oos = search.get("oos") or {}
        rows.append({
            "name": r["name"], "status": r["status"], "version": len(r["versions"]), "source": sheet["source"],
            "idea": sheet["idea"], "markets": sheet["markets"], "verdict": last["verdict"], "reason": last["reason"],
            "at": last["at"], "setting": search.get("final"), "kept_default": search.get("kept_default"),
            "test_trades": oos.get("trades"), "test_mean_pct": oos.get("mean_pct"), "p_value": oos.get("p_value"),
            "deflated_sharpe": oos.get("deflated_sharpe"), "good_markets": oos.get("good_markets"),
            "holdout": search.get("holdout"), "trials": registry.trials_total([r]),
            "versions": [{k: v[k] for k in ("version", "at", "fingerprint")} for v in r["versions"]],
            "history": [{k: h[k] for k in ("at", "version", "verdict", "status_from", "status_to", "reason")}
                        for h in r["history"]],
        })
    return sorted(rows, key=lambda x: (ORDER.get(x["status"], 9), -(x["test_mean_pct"] or -1e9), x["name"]))


class LabScheduler:
    """The weekly slot, as validation_scheduler's daily one."""

    def __init__(self, db, disabled_csv: str = ""):
        self.db, self.disabled_csv = db, disabled_csv
        self._task: Optional[asyncio.Task] = None

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop())

    def stop(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
        self._task = None
        stop()

    @property
    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def _loop(self) -> None:
        while True:
            now = datetime.now(timezone.utc)
            start = next_slot(now)
            logger.info(f"[Lab] next run {start.isoformat(timespec='minutes')}")
            try:
                await asyncio.sleep(max((start - now).total_seconds(), 1.0))
                await run_all(self.db, disabled_csv=self.disabled_csv)
                # once a slot: wait for its end, so the next start is next week's
                left = (deadline(start) - datetime.now(timezone.utc)).total_seconds()
                await asyncio.sleep(max(left, 0.0) + 60)
            except asyncio.CancelledError:
                return
            except Exception as exc:
                logger.error(f"[Lab] scheduled run failed: {exc!r}")

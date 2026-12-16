"""The Rust core next to the nightly validation: phase 1 of the Rust wiring (owner, 2026-12-15).

rust/ ports the whole validate(), proven identical on every stored result (research/rust_port/linux_proof.sh); its
Linux build is backend/bin/botcore (git-ignored, /app/bin/botcore in the container). The engine mode, read at the start
of each run from run_state ENGINE_KEY ({"mode": ...}), so nothing needs a restart to change it:
  "shadow": the Python validation stays the one the bot uses. Once a run has ended by itself, botcore
      validates the same pairs again, through the same forward gate, into strategy_validations_rust, each result held
      against the stored Python one value by value; the summary goes to the log, run_state SHADOW_KEY and Telegram.
  "rust", the default (owner, 2026-12-15: "tu peux déjà tout brancher et la nuit il y aura une vérif"): botcore validates the
      pairs instead of Python (results marked engine "rust"); a pair it cannot do falls back to Python. Once the run
      has ended, Python validates SAMPLE_PAIRS of them again (a different slice each night, all pairs in about 40
      nights), held against the stored Rust results; summary in CHECK_KEY, strategy_validations_python_check and
      Telegram.
  "python": no Rust at all. An unknown mode or a missing binary also means "python".
"""
import asyncio
import html
import json
import logging
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from database import run_state

logger = logging.getLogger("validation_engine")

BACKEND_DIR = Path(__file__).resolve().parents[1]
BOTCORE = BACKEND_DIR / "bin" / "botcore"
ENGINE_KEY = "validation_engine"
SHADOW_KEY = "validation_shadow_last"
COLLECTION = "strategy_validations_rust"
CHECK_KEY = "validation_python_check_last"
CHECK_COLLECTION = "strategy_validations_python_check"
BACKTEST_KEY = "backtest_engine"    # the Backtest page's
BACKTEST_TIMEOUT = 1800
BACKTEST_CHECK_KEY = "backtest_python_check_last"
BACKTEST_CHECKS = 3   # the latest Rust backtests of the day Python runs again at night
BACKTEST_SKIP = {"id", "job_id", "created_at", "engine", "config"}
SAMPLE_PAIRS = 10   # Python: about 2 min a pair on average, 10 min for the slowest
MODES = ("python", "shadow", "rust")
DEFAULT_MODE = "rust"
PARALLEL = 4        # 2026-12-15, Linux build: at most 344 MB and 20 s a pair, the 396 pairs in 4 min 42 s on 4 cores
PAIR_TIMEOUT = 300  # seconds
# The clock, the rank the leaderboard sets after the run, and a field no engine writes any more (since 2026-11-28) that
# stays in the documents saved before.
SKIP = {"validated_at", "leaderboard_rank", "excluded_period"}
MAX_LISTED = 20


async def engine_mode(db, key: str = ENGINE_KEY, default: str = DEFAULT_MODE, modes=MODES) -> str:
    """run_state `key`'s {"mode"}: the validation's (ENGINE_KEY), the lab's, the Backtest page's; paper, live and
    the daily check have only "python" and "shadow" (default)."""
    try:
        mode = (await run_state.load(db, key) or {}).get("mode", default)
    except Exception as exc:
        logger.warning(f"[Engine] {key} not read ({exc!r}): python")
        return "python"
    if mode not in modes:
        logger.warning(f"[Engine] unknown {key} {mode!r}: python")
        return "python"
    if mode != "python" and not BOTCORE.is_file():
        logger.warning(f"[Engine] {BOTCORE} missing: {key} {mode} runs as python")
        return "python"
    return mode


async def botcore_validate(strategy_name: str, symbol: str, n_trials: int) -> Dict[str, Any]:
    """botcore validate: validator.validate's result, or RuntimeError with botcore's reason."""
    from strategy_validation.data_loader import DATA_PATH
    return await _botcore(["validate", strategy_name, symbol, str(n_trials), str(DATA_PATH), str(BACKEND_DIR)],
                          PAIR_TIMEOUT)


async def botcore_backtest(config: Dict[str, Any], job_id: str) -> Dict[str, Any]:
    """botcore backtest: BacktestEngine.run_backtest(config, job_id).to_dict() as the Backtest page stores it (its
    id, job_id and created_at made here as Python makes them), marked engine "rust"; RuntimeError when botcore
    refuses it (strategy parameters, a strategy it does not have) or fails."""
    from strategy_validation.data_loader import DATA_PATH
    result = await _botcore(["backtest", json.dumps(config), str(DATA_PATH), str(BACKEND_DIR)], BACKTEST_TIMEOUT)
    out = {"id": str(uuid.uuid4()), "job_id": job_id, **result}
    out.update(created_at=datetime.now(timezone.utc).isoformat(), engine="rust", config=config)
    return out


async def backtest_check(db, since: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Rust mode's check of the Backtest page: Python's BacktestEngine (a child process,
    strategy_validation.backtest_check) again on the BACKTEST_CHECKS latest Rust results stored since `since`,
    compared value by value but for id, job_id, created_at. Summary in BACKTEST_CHECK_KEY; None when there was none."""
    import sys
    from datetime import timedelta
    if since is None:   # since the last check, a day back the first time
        since = (await run_state.load(db, BACKTEST_CHECK_KEY) or {}).get("ended_at") or \
            (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    docs = await db["backtest_results"].find({"engine": "rust", "created_at": {"$gte": since}}, {"_id": 0}) \
        .sort("created_at", -1).to_list(BACKTEST_CHECKS)
    if not docs:
        return None
    counts, listed = {"identical": 0, "different": 0, "python_error": 0}, []
    for doc in docs:
        label = f"{doc.get('strategy_name')}×{doc.get('symbol')} {doc['config'].get('start_date')}..{doc['config'].get('end_date')}"
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "strategy_validation.backtest_check", json.dumps(doc["config"]), cwd=str(BACKEND_DIR),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            out, err = await asyncio.wait_for(proc.communicate(), BACKTEST_TIMEOUT)
            python = json.loads(out) if proc.returncode == 0 else None
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            python, err = None, b"no answer in time"
        if python is None:
            counts["python_error"] += 1
            listed.append(f"{label}: Python {(err.decode(errors='replace').strip().splitlines() or ['?'])[-1][:200]}")
            continue
        diffs: List[str] = []
        _diff({k: v for k, v in doc.items() if k not in BACKTEST_SKIP}, python, "", diffs)
        counts["different" if diffs else "identical"] += 1
        if diffs:
            listed.append(f"{label}: {len(diffs)} values, first {diffs[0][:200]}")
    summary = {**counts, "results": len(docs), "since": since, "listed": listed,
               "ended_at": datetime.now(timezone.utc).isoformat()}
    await run_state.save(db, BACKTEST_CHECK_KEY, summary)
    compared = counts["identical"] + counts["different"]
    text = (("✅" if counts["different"] == 0 and counts["python_error"] == 0 else "⚠️")
            + f" <b>Rust backtests, Python check</b>: {counts['identical']}/{compared} identical"
            + (f", {counts['python_error']} Python error(s)" if counts["python_error"] else "")
            + "".join(f"\n• {html.escape(x[:300])}" for x in listed[:5]))
    try:
        from trading.daily_check import _telegram
        summary["notified"] = await _telegram(text)
    except Exception as exc:
        logger.warning(f"[Engine] backtest check summary not sent: {exc!r}")
    return summary


async def _botcore(args: List[str], timeout: float, stdin: Optional[bytes] = None) -> Dict[str, Any]:
    # like the Python lanes: short of memory, the kernel kills this process, not MongoDB or the backend
    proc = await asyncio.create_subprocess_exec(
        "sh", "-c", 'echo 1000 > /proc/self/oom_score_adj 2>/dev/null; exec "$0" "$@"', str(BOTCORE), *args,
        stdin=asyncio.subprocess.PIPE if stdin is not None else None,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(proc.communicate(stdin), timeout)
    except BaseException as exc:   # timeout, or the run cancelled by a shutdown
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
        if isinstance(exc, asyncio.TimeoutError):
            raise RuntimeError(f"botcore gave no answer in {timeout:.0f} s") from None
        raise
    if proc.returncode != 0:
        reason = (err.decode(errors="replace").strip().splitlines() or ["no message"])[-1]
        raise RuntimeError(f"botcore exit {proc.returncode}: {reason[:300]}")
    return json.loads(out)


def _diff(rust: Any, ref: Any, path: str, out: List[str]) -> None:
    """research/rust_port/validation_compare.py's rule: every value Rust gives, exactly, types included."""
    if isinstance(rust, dict):
        if not isinstance(ref, dict):
            out.append(f"{path}: rust {rust!r:.80} python {ref!r:.80}")
            return
        for k, v in rust.items():
            if k in SKIP:
                continue
            if k not in ref:
                out.append(f"{path}.{k}: absent in python")
            else:
                _diff(v, ref[k], f"{path}.{k}", out)
        if path.endswith("weekly_returns") or path.endswith("years"):
            out += [f"{path}.{k}: absent in rust" for k in ref.keys() - rust.keys()]
    elif isinstance(rust, list):
        if not isinstance(ref, list) or len(rust) != len(ref):
            out.append(f"{path}: rust {len(rust)} items, python {len(ref) if isinstance(ref, list) else repr(ref)[:80]}")
            return
        for i, (a, b) in enumerate(zip(rust, ref)):
            _diff(a, b, f"{path}[{i}]", out)
    elif rust != ref or (type(rust) is bool) != (type(ref) is bool):
        out.append(f"{path}: rust {rust!r} python {ref!r}")


def differences(rust: Dict[str, Any], python: Dict[str, Any]) -> Tuple[List[str], List[str]]:
    """Where botcore's raw result and the stored Python one differ, and what was left out because the Python test
    ran short of time (it skips the optimiser, and the shuffled prices of a pair nothing else rejects, near its
    limit; Rust always has the time)."""
    py_tests = dict(python.get("tests") or {})
    if "backtest_approved" in py_tests:   # the stored verdict is forward_gate's: validate's own is kept here
        py_tests["approved"] = py_tests["backtest_approved"]
    python = {**python, "tests": py_tests}
    rust = {k: dict(v) if k in ("tests", "controls") else v for k, v in rust.items()}   # the caller's stays as it is
    left_out = []
    if (python.get("optimizer") or {}).get("verdict") == "not_run":
        rust.pop("optimizer", None)
        left_out.append("optimizer")
    rust_tests = rust.get("tests", {})
    if py_tests.get("shuffled_prices_p_value") is None and rust_tests.get("shuffled_prices_p_value") is not None:
        for d in (rust_tests, rust.get("controls", {})):
            d.pop("shuffled_prices_p_value", None)
        rust_tests.pop("approved", None)
        left_out.append("shuffled_prices")
    out: List[str] = []
    _diff(rust, python, "", out)
    return out, left_out


async def shadow_pass(db, pairs: List[Tuple[str, str]], n_trials: int, since: str,
                      on_done=None) -> Dict[str, Any]:
    """botcore on each pair of the run that ended, against what Python stored for it since `since` (the run's start).
    Writes strategy_validations_rust and run_state SHADOW_KEY, sends the summary to Telegram; touches nothing else."""
    from strategy_validation.forward_test import forward_gate
    started = time.monotonic()
    sem = asyncio.Semaphore(PARALLEL)
    counts = {"identical": 0, "different": 0, "python_error": 0, "python_missing": 0, "rust_error": 0}
    listed: List[str] = []

    async def one(name: str, symbol: str) -> None:
        async with sem:
            key = {"strategy_name": name, "symbol": symbol}
            python = await db["strategy_validations"].find_one(key, {"_id": 0})
            if python is not None and str(python.get("validated_at", "")) < since:
                python = None   # an older night's result: tonight's test failed before saving
            shadow: Dict[str, Any] = {"n_trials": n_trials, "python_validated_at": (python or {}).get("validated_at")}
            try:
                rust = await botcore_validate(name, symbol, n_trials)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                shadow["status"] = "rust_error"
                listed.append(f"{name}×{symbol}: {exc}")
                doc = {**key, "validated_at": datetime.now(timezone.utc).isoformat(), "error": str(exc)}
            else:
                if python is None:
                    shadow["status"] = "python_missing"
                elif python.get("error"):
                    shadow["status"] = "python_error"
                else:
                    diffs, left_out = differences(rust, python)
                    shadow.update(status="different" if diffs else "identical", n_differences=len(diffs),
                                  differences=diffs[:MAX_LISTED], left_out=left_out)
                    if diffs:
                        listed.append(f"{name}×{symbol}: {len(diffs)} values, first {diffs[0][:200]}")
                doc = await forward_gate(db, rust)   # P8, as the Python result went through it
            counts[shadow["status"]] += 1
            doc["shadow"] = shadow
            try:
                await db[COLLECTION].update_one(key, {"$set": doc}, upsert=True)
            except Exception as exc:
                logger.error(f"[Engine] Rust shadow {name}×{symbol} not saved: {exc!r}")
            if on_done is not None:
                on_done()

    await asyncio.gather(*(one(n, s) for n, s in pairs))
    summary = {**counts, "pairs": len(pairs), "seconds": round(time.monotonic() - started, 1), "n_trials": n_trials,
               "run_started_at": since, "ended_at": datetime.now(timezone.utc).isoformat(), "listed": listed[:MAX_LISTED]}
    logger.info(f"[Engine] Rust shadow: {summary}")
    await run_state.save(db, SHADOW_KEY, summary)
    try:
        from trading.daily_check import _telegram
        summary["notified"] = await _telegram(telegram_text(summary))
    except Exception as exc:
        logger.warning(f"[Engine] Rust shadow summary not sent: {exc!r}")
    return summary


def telegram_text(s: Dict[str, Any]) -> str:
    compared = s["identical"] + s["different"]
    head = ("✅" if s["different"] == 0 and s["rust_error"] == 0 else "⚠️") + " <b>Rust validation (shadow)</b>: "
    lines = [head + f"{s['identical']}/{compared} pairs identical to Python, {s['different']} different, "
             f"in {s['seconds'] / 60:.1f} min"]
    other = [f"{s[k]} {k.replace('_', ' ')}" for k in ("rust_error", "python_error", "python_missing") if s[k]]
    if other:
        lines.append("Not compared: " + ", ".join(other))
    lines += [f"• {html.escape(x[:300])}" for x in s["listed"][:8]]
    return "\n".join(lines)


def sample(pairs: List[Tuple[str, str]], day: Optional[int] = None) -> List[Tuple[str, str]]:
    """The night's slice of the pairs for the Python check: SAMPLE_PAIRS in a row, moving on each day."""
    pairs = sorted(pairs)
    if len(pairs) <= SAMPLE_PAIRS:
        return pairs
    day = datetime.now(timezone.utc).toordinal() if day is None else day
    start = day * SAMPLE_PAIRS % len(pairs)
    return [pairs[(start + k) % len(pairs)] for k in range(SAMPLE_PAIRS)]


def ungated(doc: Dict[str, Any]) -> Dict[str, Any]:
    """A stored result as validate() returned it: without forward_gate's keys and the engine mark."""
    out = {k: v for k, v in doc.items() if k not in ("_id", "forward", "engine")}
    tests = dict(out.get("tests") or {})
    if "backtest_approved" in tests:
        tests["approved"] = tests.pop("backtest_approved")
    out["tests"] = tests
    return out


async def python_check(db, pairs: List[Tuple[str, str]], since: str, validate, on_done=None) -> Dict[str, Any]:
    """Rust mode's check: Python's validate (the coroutine `validate(name, symbol)`, the engine's lanes) on `pairs`,
    against the Rust results stored since `since`. Writes strategy_validations_python_check and CHECK_KEY, sends the
    summary to Telegram; touches nothing else."""
    started = time.monotonic()
    counts = {"identical": 0, "different": 0, "python_error": 0, "rust_missing": 0}
    listed: List[str] = []
    for name, symbol in pairs:
        key = {"strategy_name": name, "symbol": symbol}
        stored = await db["strategy_validations"].find_one(key, {"_id": 0})
        check: Dict[str, Any] = {"rust_validated_at": (stored or {}).get("validated_at")}
        if stored is None or stored.get("engine") != "rust" or str(stored.get("validated_at", "")) < since:
            check["status"], python = "rust_missing", None   # Python did it tonight (fallback) or nothing was saved
        else:
            try:
                python = await validate(name, symbol)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                check["status"], python = "python_error", {"error": f"{type(exc).__name__}: {exc}"[:300]}
                listed.append(f"{name}×{symbol}: Python {python['error']}")
            else:
                diffs, left_out = differences(ungated(stored), python)
                check.update(status="different" if diffs else "identical", n_differences=len(diffs),
                             differences=diffs[:MAX_LISTED], left_out=left_out)
                if diffs:
                    listed.append(f"{name}×{symbol}: {len(diffs)} values, first {diffs[0][:200]}")
        counts[check["status"]] += 1
        doc = {**(python or {}), **key, "check": check}
        try:
            await db[CHECK_COLLECTION].update_one(key, {"$set": doc}, upsert=True)
        except Exception as exc:
            logger.error(f"[Engine] Python check {name}×{symbol} not saved: {exc!r}")
        if on_done is not None:
            on_done()
    summary = {**counts, "pairs": len(pairs), "seconds": round(time.monotonic() - started, 1),
               "run_started_at": since, "ended_at": datetime.now(timezone.utc).isoformat(), "listed": listed[:MAX_LISTED]}
    logger.info(f"[Engine] Python check of the Rust validation: {summary}")
    await run_state.save(db, CHECK_KEY, summary)
    compared = counts["identical"] + counts["different"]
    text = (("✅" if counts["different"] == 0 and counts["python_error"] == 0 else "⚠️")
            + f" <b>Rust validation, Python check</b>: {counts['identical']}/{compared} pairs identical, "
            + f"{counts['different']} different, in {summary['seconds'] / 60:.1f} min")
    other = [f"{counts[k]} {k.replace('_', ' ')}" for k in ("python_error", "rust_missing") if counts[k]]
    if other:
        text += "\nNot compared: " + ", ".join(other)
    text += "".join(f"\n• {html.escape(x[:300])}" for x in listed[:8])
    try:
        from trading.daily_check import _telegram
        summary["notified"] = await _telegram(text)
    except Exception as exc:
        logger.warning(f"[Engine] Python check summary not sent: {exc!r}")
    return summary

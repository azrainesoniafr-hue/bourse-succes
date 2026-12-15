"""The lab's simulations in Rust (owner, 2026-12-15: "tu peux déjà tout brancher et la nuit il y aura une vérif").

In each lab lane (a child process), `botcore rows` writes a setting's trades file the way tune.trades and
param_search.simulate_one save it; the Python judges read it as before. Python simulates one file in CHECK_EVERY
again and keeps its own rows when they differ; every such check goes to CHECK_LOG, and the run's end sends the count
to Telegram (report). botcore off (user_settings "lab_engine" {"mode": "python"}), missing or failing on a setting
(a strategy it does not have, a non-finite value): Python simulates, as before 2026-12-15.
"""
from __future__ import annotations

import html
import json
import logging
import subprocess
import zlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from strategy_validation.rust_shadow import BACKEND_DIR, BOTCORE

logger = logging.getLogger("strategy_lab.rust_rows")

ENGINE_KEY = "lab_engine"
# A lane's botcore rows server holds one symbol's bars besides the Python child: 0.7-1.4 GB measured (2026-12-15
# OOM kills, MOMENTUM's basket the most); lanes counted without it filled Docker's 10 GB with 9 lanes.
LANE_BYTES = 1.4e9
CHECK_KEY = "lab_python_check_last"
CHECK_EVERY = 20    # Python again on one file in 20: 5 % of the Python lab's time
CHECK_LOG = Path(__file__).with_name("runs") / "rust_check.jsonl"

enabled = False     # set by the lane from each job's "engine"
_proc: Optional[subprocess.Popen] = None


def _server() -> subprocess.Popen:
    global _proc
    if _proc is None or _proc.poll() is not None:
        from strategy_validation.data_loader import DATA_PATH
        from .param_search import HOLDOUT_START
        # its oom_score_adj is the lane's (1000): short of memory, the kernel kills it, not paper or live
        _proc = subprocess.Popen([str(BOTCORE), "rows", str(DATA_PATH), str(BACKEND_DIR), HOLDOUT_START.isoformat()],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
    return _proc


def stop() -> None:
    global _proc
    if _proc is not None:
        _proc.kill()
        _proc.wait()
        _proc = None


def _rust(path: Path, symbol: str, setting: Dict[str, float], name: Optional[str], sheet: Optional[Dict[str, Any]]) -> bool:
    if not enabled or not BOTCORE.is_file():
        return False
    request = {"out": str(path), "symbol": symbol, "setting": [[k, float(v)] for k, v in setting.items()]}
    request.update({"name": name} if sheet is None else {"sheet": sheet})
    try:
        proc = _server()
        proc.stdin.write(json.dumps(request) + "\n")
        proc.stdin.flush()
        answer = json.loads(proc.stdout.readline())
    except Exception as exc:   # dead or garbled: restarted at the next setting
        logger.warning(f"[Lab] botcore rows stopped ({exc!r}): Python simulates")
        stop()
        return False
    if not answer.get("ok"):
        logger.warning(f"[Lab] botcore rows {name or sheet.get('name')} x {symbol}: {answer.get('error')}; Python simulates")
        return False
    return True


def _write(path: Path, rows: List[list]) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(rows), encoding="utf-8")
    tmp.replace(path)   # a simulation killed at its time limit leaves no half file


def save(path: Path, symbol: str, setting: Dict[str, float], python: Callable[[], List[list]],
         name: Optional[str] = None, sheet: Optional[Dict[str, Any]] = None) -> None:
    """Write a setting's trades file: by botcore when on (`python()` again for one file in CHECK_EVERY, its rows
    kept when they differ), else by `python()`. name: a bot strategy (tune); sheet: a lab sheet (param_search)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if not _rust(path, symbol, setting, name, sheet):
        _write(path, python())
        return
    if zlib.crc32(str(path).encode()) % CHECK_EVERY:
        return
    rust = json.loads(path.read_text(encoding="utf-8"))
    own = json.loads(json.dumps(python()))   # as the file would read back
    same = own == rust
    entry = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "file": str(path), "same": same,
             "rust_trades": len(rust), "python_trades": len(own)}
    if not same:
        k = next((i for i, (a, b) in enumerate(zip(own, rust)) if a != b), min(len(own), len(rust)))
        entry["first"] = {"at": k, "python": own[k] if k < len(own) else None, "rust": rust[k] if k < len(rust) else None}
        logger.error(f"[Lab] Rust and Python differ on {path}: {entry['first']}; Python's rows kept")
        _write(path, own)
    try:
        with CHECK_LOG.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")
    except OSError as exc:
        logger.warning(f"[Lab] Rust check not logged: {exc!r}")


def checks_since(since: str) -> List[Dict[str, Any]]:
    try:
        lines = CHECK_LOG.read_text(encoding="utf-8").splitlines() if CHECK_LOG.exists() else []
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue   # a line two lanes wrote at once
        if entry.get("at", "") >= since:
            out.append(entry)
    return out


async def report(db, since: str) -> Optional[Dict[str, Any]]:
    """The run's Python checks of Rust's files: run_state CHECK_KEY and Telegram; None when nothing was checked."""
    checks = checks_since(since)
    if not checks:
        return None
    different = [c for c in checks if not c["same"]]
    summary = {"checked": len(checks), "identical": len(checks) - len(different), "different": len(different),
               "since": since, "ended_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "listed": [f"{c['file']}: {c.get('first')}" for c in different[:20]]}
    from database import run_state
    try:
        await run_state.save(db, CHECK_KEY, summary)
    except Exception as exc:
        logger.warning(f"[Lab] Python check summary not saved: {exc!r}")
    text = (("✅" if not different else "⚠️") + f" <b>Rust lab, Python check</b>: {summary['identical']}/{len(checks)} "
            f"simulations identical" + "".join(f"\n• {html.escape(x[:300])}" for x in summary["listed"][:5]))
    try:
        from trading.daily_check import _telegram
        summary["notified"] = await _telegram(text)
    except Exception as exc:
        logger.warning(f"[Lab] Python check summary not sent: {exc!r}")
    return summary

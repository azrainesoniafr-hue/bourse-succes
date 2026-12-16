"""botcore's engines on the bot's real edges: pipe mode (rust/src/live.rs `Tape::pipe`, owner 2026-12-15: "lance tout").

The paper loop, the live engine and the daily check were ported to Rust and proven identical on recorded tapes
(research/rust_port: paper_loop_check, live_check, daily_check, pipe_check.py). In pipe mode the same Rust code runs
on the bot's own data: botcore writes each question it would have read from a tape on its stdout, one JSON line
({"k": "call", "fn", "args"}, {"k": "emit", "event"}, {"k": "next"}), and reads the answer on its stdin. The callers
(paper_trading/rust_paper.py, trading/rust_live.py, trading/daily_check_rust.py) answer with the real bridge and
MongoDB, as shadows: Rust's writes go to its own collections, it sends no order and no Telegram message, and what it
decides is held against what Python decided.
"""
import asyncio
import json
import logging
import math
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from strategy_validation.rust_shadow import BACKEND_DIR, BOTCORE

logger = logging.getLogger(__name__)

MATCH_SECONDS = 120   # a trade or a signal of the other engine this close is the same one
LINE_LIMIT = 256 * 2**20   # one answer can hold every trade excursion of the bot
OOM_FIRST = 'echo 1000 > /proc/self/oom_score_adj 2>/dev/null; exec "$0" "$@"'   # short of memory: botcore dies first


def num(x: float) -> Any:
    """research/rust_port/py_live.py's: NaN and infinities as strings, which the Rust side reads back."""
    if x != x:
        return "nan"
    if math.isinf(x):
        return "inf" if x > 0 else "-inf"
    return x


def clean(v: Any) -> Any:
    """A value as Motor or the bridge gives it, as JSON: ObjectId as its hex string, times as ISO strings, numpy
    numbers as Python's."""
    if isinstance(v, dict):
        return {str(k): clean(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [clean(x) for x in v]
    if v is None or isinstance(v, (bool, str)):
        return v
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        return num(v)
    if isinstance(v, datetime):
        return v.isoformat()
    if hasattr(v, "item"):   # numpy scalars
        return clean(v.item())
    return str(v)   # ObjectId


def bars(rates: Any) -> Optional[Dict[str, Any]]:
    """copy_rates_from_pos's answer for botcore: {"bars": [[time, open, high, low, close, tick_volume], ...]}, None
    when the bridge gave nothing (what _get_candles turns into "no candle data")."""
    if rates is None or len(rates) == 0:
        return None
    return {"bars": [[int(r["time"]), float(r["open"]), float(r["high"]), float(r["low"]), float(r["close"]),
                      int(r["tick_volume"])] for r in rates]}


class Pipe:
    """One botcore run in pipe mode. `call(fn, args)` answers a question (its result goes back as {"res"}; an
    exception there stops the run: the shadow would go on with an answer Python never gave), `emit(event)` takes
    an event, `next()` gives the next clock or case, or {"k": "end"}."""

    def __init__(self, name: str, args: List[str], header: Dict[str, Any],
                 call: Callable[[str, Any], Awaitable[Any]], emit: Callable[[Dict[str, Any]], Awaitable[None]],
                 next_: Callable[[], Awaitable[Dict[str, Any]]]):
        self.name, self.args, self.header = name, args, header
        self.call, self.emit, self.next = call, emit, next_
        self.proc: Optional[asyncio.subprocess.Process] = None
        self.questions = 0

    async def run(self) -> Optional[str]:
        """Until botcore ends: None when it ended cleanly, else why it stopped."""
        self.proc = proc = await asyncio.create_subprocess_exec(
            "sh", "-c", OOM_FIRST, str(BOTCORE), *self.args, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, limit=LINE_LIMIT, cwd=str(BACKEND_DIR))
        err = asyncio.create_task(proc.stderr.read())
        failure = None
        try:
            await self._send(self.header)
            while True:
                line = await proc.stdout.readline()
                if not line:   # botcore ends: its exit code first, kill() would reap it and asyncio report 255
                    try:
                        await asyncio.wait_for(proc.wait(), 10)
                    except asyncio.TimeoutError:
                        failure = "botcore closed its output and did not end"
                    break
                m = json.loads(line)
                self.questions += 1
                if m["k"] == "call":
                    try:
                        res = await self.call(m["fn"], m["args"])
                    except Exception as e:
                        failure = f"the bot's answer to {m['fn']} failed: {e!r}"
                        break
                    await self._send({"res": clean(res)})
                elif m["k"] == "emit":
                    await self.emit(m["event"])
                elif m["k"] == "next":
                    await self._send(await self.next())
                else:
                    failure = f"unknown message {line[:200]!r}"
                    break
        finally:
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
            await proc.wait()
            stderr = (await err).decode(errors="replace").strip().splitlines()
        if failure:
            return failure
        if proc.returncode != 0:
            return (stderr or [f"botcore exit {proc.returncode}"])[-1][:500]
        if stderr:
            logger.info(f"[Rust {self.name}] {stderr[-1][:300]}")
        return None

    def stop(self) -> None:
        if self.proc is not None and self.proc.returncode is None:
            try:
                self.proc.kill()
            except ProcessLookupError:
                pass

    async def _send(self, msg: Any) -> None:
        self.proc.stdin.write((json.dumps(msg, allow_nan=False) + "\n").encode())
        await self.proc.stdin.drain()


def first_differences(rust: Any, python: Any, path: str = "", out: Optional[List[str]] = None,
                      skip: frozenset = frozenset(), limit: int = 10) -> List[str]:
    """Where two JSON values differ (numbers compared as numbers: Python's 20 is Rust's 20.0); `python` passed
    through clean() first."""
    out = [] if out is None else out
    if len(out) >= limit:
        return out
    if isinstance(rust, dict) and isinstance(python, dict):
        for k in sorted(set(rust) | set(python)):
            if k in skip:
                continue
            if k not in python or k not in rust:
                out.append(f"{path}.{k}: only in {'rust' if k in rust else 'python'}")
            else:
                first_differences(rust[k], python[k], f"{path}.{k}", out, skip, limit)
    elif isinstance(rust, list) and isinstance(python, list):
        if len(rust) != len(python):
            out.append(f"{path}: rust {len(rust)} items, python {len(python)}")
        for i, (a, b) in enumerate(zip(rust, python)):
            first_differences(a, b, f"{path}[{i}]", out, skip, limit)
    elif rust != python or isinstance(rust, bool) != isinstance(python, bool):
        out.append(f"{path}: rust {json.dumps(rust)[:120]} python {json.dumps(python)[:120]}")
    return out[:limit]


def iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


def day(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).date().isoformat()


def stamp(s: Any) -> Optional[float]:
    """An ISO time as epoch seconds, None when it is not one."""
    try:
        t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).timestamp()


def match(python: List[Dict[str, Any]], rust: List[Dict[str, Any]], key, at) -> Tuple[list, list, list]:
    """Pairs of the same key at most MATCH_SECONDS apart, each used once; then what is left on each side."""
    left = list(rust)
    pairs, alone = [], []
    for p in sorted(python, key=lambda d: at(d) or 0):
        k, tp = key(p), at(p)
        j = next((i for i, r in enumerate(left) if key(r) == k and tp is not None and at(r) is not None
                  and abs(at(r) - tp) <= MATCH_SECONDS), None)
        if j is None:
            alone.append(p)
        else:
            pairs.append((p, left.pop(j)))
    return pairs, alone, left

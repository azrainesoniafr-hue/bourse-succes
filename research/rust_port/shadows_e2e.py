"""The paper and live shadows (paper_trading/rust_paper.py, trading/rust_live.py) with the real Linux botcore, on FTMO
M1 bars served as the bridge serves them, in the isolated backend container:

    python /rp/shadows_e2e.py <accounts.json> [paper] [live]     (PYTHONPATH=/pt:/app, /app/bin/botcore the Linux build)

The database is the tests' small Motor-like one; the bridge a fake that cuts the M1 files at the shadow's clock. The
point is the contract between the bot and botcore in pipe mode on real-shaped answers (bars, ticks, account, specs,
documents): every cycle must run to its end, and what Rust writes must land in its own collections only. The paper
part runs the bot's whole monitor beside its shadow and wants them identical.
"""
import asyncio
import json
import os
import sys
import types
from datetime import datetime, timezone

import numpy as np
import pandas as pd

sys.path.insert(0, "/app")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from tests.test_rust_engines_shadow import DB   # noqa: E402

TF_SECONDS = {1: 60, 5: 300, 15: 900, 30: 1800, 16385: 3600, 16388: 14400, 16408: 86400, 32769: 604800}
START = datetime(2025, 6, 3, 6, 50, tzinfo=timezone.utc).timestamp()   # London open, M15 closes inside


class Bridge:
    """MT5 through the bridge at `clock()`: bars opened before now, the forming one included."""

    def __init__(self, symbols, clock):
        from config.ftmo_rules import server_time
        self.server_time, self.clock, self.m1, self.calls, self.heads = server_time, clock, {}, 0, {}
        for s in symbols:
            df = pd.read_csv(f"/backtest-data/m1/{s.replace('.cash', '')}_M1.csv.gz")
            t = pd.to_datetime(df["time"].astype(str), format="%Y%m%d %H%M%S").to_numpy("datetime64[s]").astype("int64")
            keep = (t >= START - 520 * 86400) & (t < START + 5 * 86400)
            self.m1[s] = {k: (t if k == "t" else df[c].to_numpy(float))[keep]
                          for k, c in (("t", None), ("o", "open"), ("h", "high"), ("l", "low"), ("c", "close"), ("v", "volume"))}

    def _now(self):
        return int(pd.Timestamp(self.server_time(datetime.fromtimestamp(self.clock(), timezone.utc))).value // 10**9)

    async def copy_rates_from_pos(self, symbol, tf, start, n):
        self.calls += 1
        d = self.m1.get(symbol)
        if d is None:
            return None
        k = int(np.searchsorted(d["t"], self._now(), side="left"))
        secs = TF_SECONDS[tf]
        if (symbol, tf) not in self.heads:
            whole = d["t"] - d["t"] % secs
            self.heads[symbol, tf] = whole, np.flatnonzero(np.r_[True, whole[1:] != whole[:-1]])
        b, heads = self.heads[symbol, tf]
        heads = heads[:np.searchsorted(heads, k, side="left")]
        ends = np.r_[heads[1:], k]
        lo, hi = max(0, len(heads) - start - n), max(0, len(heads) - start)
        out = []
        for h, e in zip(heads[lo:hi], ends[lo:hi]):
            out.append({"time": int(b[h]), "open": float(d["o"][h]), "high": float(d["h"][h:e].max()),
                        "low": float(d["l"][h:e].min()), "close": float(d["c"][e - 1]), "tick_volume": int(d["v"][h:e].sum())})
        return out

    async def symbol_info_tick(self, symbol):
        self.calls += 1
        d = self.m1[symbol]
        k = int(np.searchsorted(d["t"], self._now(), side="left"))
        bid = float(d["c"][k - 1])
        return types.SimpleNamespace(bid=bid, ask=bid + (0.00008 if bid < 50 else 0.08))

    async def account_info(self):
        return types.SimpleNamespace(login=5100123, balance=10000.0, equity=10000.0)

    async def positions_get(self, symbol=None):
        return ()

    async def symbol_info(self, symbol):
        jpy = "JPY" in symbol
        return types.SimpleNamespace(trade_tick_value=0.65 if jpy else 1.0, trade_tick_size=0.001 if jpy else 0.00001,
                                     trade_contract_size=100000, volume_min=0.01, volume_max=50, volume_step=0.01,
                                     point=0.001 if jpy else 0.00001, digits=3 if jpy else 5)

    async def order_send(self, request):
        raise AssertionError("a shadow sent an order")

    async def close_position(self, ticket):
        raise AssertionError("a shadow closed a position")

    async def set_arming(self, armed):
        raise AssertionError("a shadow armed the bridge")


def _rss(pipe) -> str:
    """botcore's resident and peak MiB, and its program (to be sure the pid is botcore, not the sh wrapper)."""
    try:
        st = {l.split(":")[0]: l.split()[1] for l in open(f"/proc/{pipe.proc.pid}/status") if l.startswith(("VmRSS", "VmHWM"))}
        prog = open(f"/proc/{pipe.proc.pid}/cmdline").read().split("\0")[0].rsplit("/", 1)[-1]
        return f"{prog}:{int(st['VmRSS']) // 1024}/{int(st['VmHWM']) // 1024}"
    except Exception as e:
        return repr(e)[:30]


class Sentiment:
    async def evaluate(self, symbol, direction, strategy_name):
        return {"decision": "ALLOW", "score": 0.1, "reason": "e2e", "volume_multiplier": 1.0}


def moving_clock(start, rnd):
    """The bot's modules on a clock that moves at each reading, as py_paperloop.py replaces them (names only)."""
    import importlib
    import pkgutil
    import time as real_time
    from datetime import date as real_date
    real_datetime, clock = datetime, {"t": start}

    def now():
        clock["t"] += rnd.uniform(0.0005, 0.03)
        return clock["t"]

    class _Meta(type):
        def __instancecheck__(cls, obj):
            return isinstance(obj, real_datetime if cls is Moving else real_date)

    class Moving(real_datetime, metaclass=_Meta):
        @classmethod
        def now(cls, tz=None):
            n = real_datetime.fromtimestamp(now(), timezone.utc)
            return n.astimezone(tz) if tz else n.replace(tzinfo=None)

    class MovingDate(real_date, metaclass=_Meta):
        @classmethod
        def today(cls):
            return real_datetime.fromtimestamp(clock["t"], timezone.utc).date()

    class TimeProxy(types.ModuleType):
        def __getattr__(self, k):
            return getattr(real_time, k)

    proxy = TimeProxy("time")
    proxy.time = proxy.monotonic = now
    import paper_trading.paper_engine as pe
    import paper_trading.paper_monitor as pm
    import strategies.base_strategy as base_strategy
    import strategies.implementations
    import strategies.strategy_factory as sf
    from paper_trading import rust_paper
    sf.StrategyFactory._scope_daily_state()
    pm.datetime = pe.datetime = Moving
    rust_paper.time = proxy
    for mod in [base_strategy] + [importlib.import_module(f"strategies.implementations.{i.name}")
                                  for i in pkgutil.iter_modules(strategies.implementations.__path__)]:
        if getattr(mod, "date", None) in (real_date, sf._SimDate):
            mod.date = MovingDate
        if getattr(mod, "datetime", None) is real_datetime:
            mod.datetime = Moving
        if getattr(mod, "time", None) is real_time:
            mod.time = proxy
    sys.modules["time"] = proxy   # the monitor's `import time` inside its methods
    return clock


class MaxTicketDB(DB):
    """The tests' database, with the ticket counter's aggregate (paper_engine._init_ticket_counter)."""

    def __missing__(self, name):
        col = super().__missing__(name)

        def aggregate(pipeline):
            async def gen():
                tickets = [d["ticket"] for d in col.docs if d.get("ticket")]
                if tickets:
                    yield {"_id": None, "max_t": max(tickets)}
            return gen()

        col.aggregate = aggregate
        return col


async def paper(accounts):
    """The bot's own monitor, its loop unchanged, and its Rust shadow: PAPER_HOURS from PAPER_FROM, PAPER_SYMBOLS. The
    clock moves at each reading, each bridge answer takes 0.02 to 1.2 s and gives another price, so Rust comes out
    identical only if it decides on Python's own answers and instants. PAPER_TAMPER=1 halves Rust's balances at the
    start: the first UTC day must come out different, the copy of midnight makes the next ones identical."""
    import random

    import aiohttp
    from paper_trading import paper_monitor as pm, rust_paper
    from backtesting.engine import spread_at
    rnd = random.Random(7)
    start = datetime.fromisoformat(os.environ.get("PAPER_FROM", "2025-06-03T06:50")).replace(tzinfo=timezone.utc).timestamp()
    end = start + 3600 * float(os.environ.get("PAPER_HOURS", 3))
    symbols = os.environ.get("PAPER_SYMBOLS", "EURUSD,GBPUSD,USDJPY,XAUUSD,US100.cash").split(",")
    tamper = os.environ.get("PAPER_TAMPER") == "1"
    clock = moving_clock(start, rnd)
    db = MaxTicketDB()
    for a in accounts:
        kept = {s: n for s, n in (a.get("assignments") or {}).items() if s in symbols}
        db.paper_accounts.docs.append(dict(a, symbols=[s for s in a["symbols"] if s in symbols], assignments=kept))

    class LiveBridge(Bridge):
        async def copy_rates_from_pos(self, *a):
            clock["t"] += rnd.uniform(0.02, 1.2)
            return None if rnd.random() < 0.002 else await super().copy_rates_from_pos(*a)

        async def symbol_info_tick(self, symbol):
            clock["t"] += rnd.uniform(0.02, 0.6)
            if rnd.random() < 0.005:
                return None
            bid = (await super().symbol_info_tick(symbol)).bid * (1 + rnd.gauss(0, 3e-5))
            return types.SimpleNamespace(bid=bid, ask=bid + spread_at(symbol, 12) * rnd.choice([1, 1, 1, 1.5]))

    bridge = LiveBridge(sorted(set(symbols) | {"USDJPY", "EURUSD", "GBPUSD", "XAUUSD", "US100.cash", "US30.cash", "XAGUSD"}),
                        lambda: clock["t"])

    class Response:
        status = 200

        def __init__(self, data):
            self.data = data

        async def json(self, content_type=None):
            return self.data

        async def text(self):
            return ""

        async def __aenter__(self):
            if rnd.random() < 0.2:
                raise aiohttp.ClientConnectionError("e2e")
            return self

        async def __aexit__(self, *exc):
            return False

    from py_live import raw_calendar
    at = lambda x: datetime.fromtimestamp(x, timezone.utc)
    calendar = raw_calendar(at(start), at(end))

    class Session:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        def get(self, url, **k):
            return Response({"events": calendar} if "127.0.0.1" in url else calendar)

        def post(self, url, **k):
            return Response({})

    async def nothing(*a, **k):
        return None

    pm.aiohttp = types.SimpleNamespace(ClientSession=Session, ClientTimeout=aiohttp.ClientTimeout)
    pm._send_detailed_analysis, pm._build_analysis, pm._ai_scheduler = nothing, (lambda *a: None), None

    class RandomSentiment:
        async def evaluate(self, symbol, direction, strategy_name):
            u = rnd.random()
            return {"decision": "BLOCK" if u > 0.95 else "REDUCE" if u > 0.8 else "ALLOW", "score": u, "reason": "e2e",
                    "volume_multiplier": 0.5 if 0.8 < u <= 0.95 else 1.0}

    import sentiment_filter
    sentiment_filter.get_sentiment_filter = lambda: RandomSentiment()
    shadow, monitor = rust_paper.shadow, pm.PaperPositionMonitor()
    seen = {"cycles": 0, "behind": 0}

    async def sleep(s):   # the loop's pause: the clock jumps, Rust catches up
        seen["cycles"] += 1
        seen["behind"] = max(seen["behind"], shadow.cycles.qsize())
        while shadow._running() and not shadow.cycles.empty():
            await asyncio.sleep(0.005)
        clock["t"] += s
        if tamper and seen["cycles"] == 5:
            for d in db.rust_paper_accounts.docs:   # half the lots
                d["balance"] *= 0.5
        if seen["cycles"] == 40:   # the owner stops an account and reassigns another in the app
            db.paper_accounts.docs[3]["is_running"] = False
            db.paper_accounts.docs[4]["strategy"] = "MovingAverage"
        if clock["t"] >= end:
            monitor._running = False
            shadow.cycle_done(clock["t"])   # an empty cycle, for Rust to see the end
            await asyncio.wait_for(shadow.task, 120)

    real_asyncio = pm.asyncio
    pm.asyncio = types.SimpleNamespace(**{k: getattr(real_asyncio, k) for k in dir(real_asyncio)} | {"sleep": sleep})
    monitor._db, monitor._running = db, True
    monitor._mt5_conn = types.SimpleNamespace(mt5=bridge, is_bridge_mode=True)
    monitor._task = asyncio.create_task(monitor._loop())
    await monitor._task
    checks = db.rust_paper_checks.docs
    print(f"paper: {seen['cycles']} cycles to {at(clock['t'])}, {bridge.calls} bridge calls")
    for c in checks:
        print(f"  {c['since'][:19]} -> {c['until'][:19]}: {c['status']} {c.get('error', '')}, opened {c['opened']['matched']}, "
              f"closed {c['closed']['matched']} (same {c['closed']['same_exit']}), signals {c['signals']['matched']}, "
              f"own questions {c['own_questions']} of {c['questions']}")
        if c["status"] != "identical":
            print("    ", json.dumps({k: {x: y for x, y in c[k].items() if y} for k in ("opened", "closed", "signals")})[:1500])
    strip = lambda p: [{k: v for k, v in d.items() if k not in ("_id", "ticket", "signal_reasons", "signal_metadata")}
                       for d in db[p + "paper_positions"].docs]
    same = strip("") == strip("rust_")
    money = [(a["balance"], r["balance"]) for a in db.paper_accounts.docs for r in db.rust_paper_accounts.docs
             if a["account_id"] == r["account_id"]]
    print(f"  open positions: {len(strip(''))}, the same to the cent and the microsecond: {same}; "
          f"balances equal: {sum(x == y for x, y in money)}/{len(money)}")
    if not tamper:
        assert all(c["status"] == "identical" and c["own_questions"] == 0 for c in checks) and same, "Rust is not Python"
        assert all(x == y for x, y in money)
    else:
        assert checks[0]["status"] == "different" and checks[-1]["status"] == "identical" and same, "no recovery"


async def live():
    from trading import rust_live
    symbols = ["EURUSD", "GBPUSD", "USDJPY"]
    db = DB()
    clock = {"t": START}
    bridge = Bridge(symbols, lambda: clock["t"])
    tape = json.load(open("/val/live/A/tape.json"))["header"]

    class Validations:
        async def is_strategy_approved(self, name, symbol):
            return True

    settings = types.SimpleNamespace(live_disabled_strategies="", dry_run=True, max_positions=5,
                                     default_risk_per_trade=0.5, max_correlation=0.7)
    engine = types.SimpleNamespace(
        signal_repo=types.SimpleNamespace(collection=types.SimpleNamespace(database=db)),
        trade_repo=types.SimpleNamespace(collection=db.executed_trades), validation_repo=Validations(),
        mt5_conn=types.SimpleNamespace(mt5=bridge, is_bridge_mode=True), settings=settings,
        risk_manager=types.SimpleNamespace(rules=types.SimpleNamespace(**tape["rules"])), check_interval=60,
        _is_running=True, _start_args={"strategies": ["RSI", "MovingAverage", "TJR", "EMA_PULLBACK_TREND"],
                                       "symbols": symbols, "risk_per_trade": 0.5, "assignments": None})
    shadow = rust_live.Shadow()
    rss = []
    for k in range(int(os.environ.get("LIVE_MINUTES", 90))):
        clock["t"] = START + 60 * k
        shadow.cycle_done(engine, clock["t"])
        for _ in range(600):
            await asyncio.sleep(0.02)
            if shadow.now >= clock["t"] and not shadow.cycle.is_set() and shadow.pipe is not None:
                break
        rss.append(_rss(shadow.pipe))
    print("live botcore RSS/peak MiB by cycle:", rss[:3], "...", rss[-3:])
    engine._is_running = False
    await shadow.stop()
    check = db[rust_live.CHECKS].docs[0]
    print(f"live: {check['status']} {check.get('error', '')}, {check['questions']} questions, "
          f"{len(db[rust_live.SIGNALS].docs)} BUY/SELL signals, {len(db[rust_live.ORDERS].docs)} would-be orders")
    assert "error" not in check, check
    return check


async def main(accounts_path):
    import sentiment_filter
    sentiment_filter.get_sentiment_filter = lambda: Sentiment()
    from trading import daily_check

    async def no_telegram(text):
        print("   telegram (not sent):", text.splitlines()[0])
        return True

    daily_check._telegram = no_telegram
    accounts = json.load(open(accounts_path))
    if "paper" in parts:
        await paper(accounts)
    if "live" in parts:
        await live()
    # botcore's own peak is the VmHWM printed by cycle: RUSAGE_CHILDREN would count this process's size at fork
    print(f"shadows e2e: {'+'.join(parts)} ran to their end")


if __name__ == "__main__":
    parts = sys.argv[2:] or ["paper", "live"]
    asyncio.run(main(sys.argv[1]))

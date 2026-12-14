"""Paper monitor's loop, Python against Rust (rust/src/paper_loop.rs, rust/src/bin/paper_loop_check.rs). Read-only.

1. Python, in an isolated copy of the backend image (no network; the docker run line of py_live.py, scratch as
   /scratch, with py_live.py and accounts.json there; accounts.json is the paper_accounts collection exported with
   mongosh, read-only):
       python /scratch/py_paperloop.py run /scratch/<dir> <preset> <from YYYY-MM-DD[THH:MM]> <to ...>
   runs the bot's own PaperPositionMonitor._loop (positions, stops and targets, the M1 gap replay, breakeven, time,
   RSI, Tenkan/Kijun and rule exits, the signal scan of every running account with the gates, lots and fills of
   paper_engine, followed signals, MAE/MFE, the HOLD purge) on a simulated UTC clock. Only its edges are simulated,
   and every answer they give goes on the tape in the order the monitor asked: Mongo (an in-memory database seeded
   with the preset's accounts and made-up positions, trades, followed signals and live orders; every read, write
   and its arguments), the MT5 bridge (bars built from FTMO's M1 bars, the forming bar last, paged as the bridge
   pages them; ticks from the M1 closes with the backtest's spread), the ForexFactory and local calendar downloads,
   the bridge's MT5 deals of live orders, FinBERT's sentiment, Telegram and the post-trade notifier. Faults are mixed
   in on purpose (no bars, no tick, zero tick, wide spread, Mongo errors, calendar down, sentiment errors, notifier
   errors, deals unreadable) so the refusal and fallback branches run, and the clock jumps now and then (the PC
   off) so the gap replay closes positions late. The tape also holds every strategy answer.
2. rust/target/release/paper_loop_check <dir>/tape.json backtest-data: replays the tape, exit 1 at the first
   difference.
3. python research/rust_port/py_paperloop.py stats <dir>/tape.json: what the tape covers.

Changed for the test, by name only (no file changes): the poll interval (60 s; 15 s in the paper), FORWARD_START
(the M1 files end on 2026-11-06, before the forward test's start), the monitor's clocks. The strategies' reasons and
their metadata but breakeven_r, exit_server_time and entry_bar (the exits the monitor reads) are cut from each
signal before the monitor sees it: the Rust strategies do not produce them.
"""
import copy
import json
import random
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from py_live import TF_SECONDS, fnv, num, raw_calendar, unit  # noqa: E402

META_KEPT = ("breakeven_r", "exit_server_time", "entry_bar")
MISSING = object()

PRESETS = {
    # accounts (strategy names; BEST_PER_SYMBOL is PAPER_BEST_PER_SYMBOL), the symbols they scan, poll, clock jumps
    # (server-independent UTC times when a sleep lasts longer: the PC off), seed positions
    "S": {"accounts": ["RSI", "MovingAverage", "LONDON_BREAKOUT_XAU", "PROP_NR7"], "symbols": ["EURUSD", "XAUUSD"],
          "poll": 60, "jumps": [("T06:00", 7200)], "positions": 4},
    "A": {"accounts": ["SMC_ICT", "RSI", "MovingAverage", "TRIPLE_RSI_MEAN_REVERSION", "LONDON_BREAKOUT_XAU",
                       "ICHIMOKU_XAU_H1", "BEST_PER_SYMBOL", "MACRO_NEWS_SNIPER", "MOMENTUM_CROSS_ASSET", "PROP_NR7",
                       "SCALP_ORB5_US100", "TREND_RSI_PULLBACK"],
          "symbols": ["EURUSD", "XAUUSD", "US100.cash", "USDJPY", "GBPJPY"], "poll": 60,
          "jumps": [("T05:10", 5400), ("T13:40", 900)], "positions": 10},
    # the exits: RSI(4), Tenkan/Kijun, the research rules' own, breakeven at 0.3 R, M1 rules on every symbol
    "X": {"accounts": ["TRIPLE_RSI_MEAN_REVERSION", "ICHIMOKU_XAU_H1", "PROP_DONCHIAN", "PROP_SUPERTREND", "PROP_RSI2",
                       "PROP_BOLLINGER_MR", "PROP_IBS", "PROP_NIGHT_MR", "PROP_TTM_SQUEEZE", "PROP_EMA_CROSS_ADX",
                       "SCALP_EMA_STOCH", "SCALP_EMA_RSI", "LEAD_NOISE_AREA_US100", "SCALP_VWAP_TREND_US100",
                       "LEAD_OVERNIGHT_US100", "LEAD_FORMED_ORB_US100"],
          "symbols": ["EURUSD", "XAUUSD", "US100.cash"], "poll": 60, "jumps": [("T09:20", 2400)], "positions": 24,
          "be": [0.3, 1.0], "exit_every": 7},
    # the other bot strategies (STATISTICAL_ARBITRAGE is paused in paper: skipped)
    # wide stops so TRIPLE_RSI's RSI(4) and ICHIMOKU's Tenkan/Kijun exits get their turn
    "W": {"accounts": ["TRIPLE_RSI_MEAN_REVERSION", "ICHIMOKU_XAU_H1"], "symbols": ["EURUSD", "XAUUSD", "US100.cash"],
          "poll": 60, "jumps": [], "positions": 6, "widths": [5.0, 9.0], "exit_every": 0},
    "B": {"accounts": ["SMC_ICT_LIQUIDITY", "SMC_ICT_BOOST", "SMC_ICT_BEST", "VolumeProfile_FTMO", "TREND_BREAKOUT_D1",
                       "TRADING_SASHA", "TJR", "JUAN_SWING_FIB", "PEPIJN_PYRAMID", "PAUL_COT_FUNDAMENTAL", "CHOON_SCALP",
                       "STATISTICAL_ARBITRAGE", "BB_SQUEEZE_SCALPING", "ASIAN_RANGE_BREAKOUT", "EMA_PULLBACK_TREND",
                       "KILLZONE_ORDER_BLOCK", "ICT_SILVER_BULLET", "ORB_LONDON_OPEN", "LIQUIDITY_SWEEP_REVERSAL",
                       "VWAP_INSTITUTIONAL_REVERSAL", "QNN_REGIME", "ICT_KILLZONE_JUDAS"],
          "symbols": ["EURUSD", "GBPUSD", "XAUUSD", "BTCUSD"], "poll": 60, "jumps": [("T11:00", 1800)], "positions": 12},
    # MACRO_NEWS_SNIPER after the releases, on every symbol it maps
    "M": {"accounts": ["MACRO_NEWS_SNIPER"],
          "symbols": ["EURUSD", "GBPUSD", "USDJPY", "XAUUSD", "US100.cash", "US30.cash", "GBPJPY", "EURJPY", "AUDUSD",
                      "NZDUSD"], "poll": 60, "jumps": [], "positions": 4},
    # the monitor's own poll, 15 s
    "Q": {"accounts": ["RSI", "MovingAverage", "LONDON_BREAKOUT_XAU", "PROP_NR7", "SCALP_EMA_RSI"],
          "symbols": ["EURUSD", "XAUUSD"], "poll": 15, "jumps": [("T08:00", 600)], "positions": 6, "be": [0.3]},
}


# ── a Mongo in memory ───────────────────────────────────────────────────────────────────────────────────────────────

def get_path(doc, path):
    cur = doc
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return MISSING
        cur = cur[part]
    return cur


def bracket(v):
    if v is None or v is MISSING:
        return 0
    if isinstance(v, bool):
        return 4
    if isinstance(v, (int, float)):
        return 1
    if isinstance(v, str):
        return 2
    return 3


def matches(doc, query):
    for key, cond in query.items():
        v = get_path(doc, key)
        if isinstance(cond, dict) and cond and all(k.startswith("$") for k in cond):
            for op, arg in cond.items():
                if op == "$exists":
                    ok = (v is not MISSING) == bool(arg)
                elif op in ("$gte", "$lte", "$lt", "$gt"):
                    ok = v is not MISSING and v is not None and bracket(v) == bracket(arg) and {
                        "$gte": v >= arg, "$lte": v <= arg, "$lt": v < arg, "$gt": v > arg}[op]
                elif op == "$ne":
                    ok = (None if v is MISSING else v) != arg
                else:
                    raise NotImplementedError(op)
                if not ok:
                    return False
        elif (None if v is MISSING else v) != cond:
            return False
    return True


def project(doc, fields):
    if not fields:
        return copy.deepcopy(doc)
    inc = {k for k, v in fields.items() if v and k != "_id"}
    if not inc:   # exclusion
        return {k: copy.deepcopy(v) for k, v in doc.items() if fields.get(k, 1)}
    out = {k: copy.deepcopy(doc[k]) for k in doc if k in inc}
    if fields.get("_id", 1) and "_id" in doc:
        out["_id"] = doc["_id"]
    return out


def sort_docs(docs, spec):
    for key, direction in reversed(spec or []):
        docs = sorted(docs, key=lambda d: (bracket(get_path(d, key)),
                                           get_path(d, key) if bracket(get_path(d, key)) in (1, 2) else 0),
                      reverse=direction < 0)
    return docs


def clean(v):
    """JSON of a value as Python holds it: numpy numbers as Python's, NaN and infinities as strings."""
    import numpy as np
    if isinstance(v, dict):
        return {str(k): clean(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [clean(x) for x in v]
    if isinstance(v, (bool, np.bool_)):
        return bool(v)
    if isinstance(v, (int, np.integer)):
        return int(v)
    if isinstance(v, (float, np.floating)):
        return num(float(v))
    if v is None or isinstance(v, str):
        return v
    raise TypeError(f"{type(v)} on the tape: {v!r}")


def run(out_dir, preset, first, last):
    import asyncio
    import logging
    import types
    from datetime import date, datetime, timedelta, timezone

    import numpy as np
    import pandas as pd

    sys.path.insert(0, "/app")
    logging.disable(logging.WARNING)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    P = PRESETS[preset]
    tape, parts = [], []
    rnd = random.Random(zlib.crc32(f"{preset}|{first}".encode()))

    def flush():
        path = out / f"tape_{len(parts):03d}.json"
        path.write_text(json.dumps(tape, allow_nan=False), encoding="utf-8")
        parts.append(path.name)
        tape.clear()

    def edge(fn, args, res):
        tape.append({"k": "call", "fn": fn, "args": clean(args), "res": clean(res)})
        return res

    # ── the clock ────────────────────────────────────────────────────────────────────────────────────────────────
    real_datetime, real_date = datetime, date

    def at(s):
        return datetime.fromisoformat(s if "T" in s else s + "T00:00").replace(tzinfo=timezone.utc)

    clock = {"now": at(first) + timedelta(seconds=20)}
    start, end = clock["now"], at(last)

    class _Meta(type):
        def __instancecheck__(cls, obj):
            return isinstance(obj, real_datetime)

    class Frozen(real_datetime, metaclass=_Meta):
        @classmethod
        def now(cls, tz=None):
            n = clock["now"]
            return n.astimezone(tz) if tz else n.replace(tzinfo=None)

        @classmethod
        def utcnow(cls):
            return clock["now"].replace(tzinfo=None)

    class _DMeta(type):
        def __instancecheck__(cls, obj):
            return isinstance(obj, real_date)

    class FrozenDate(real_date, metaclass=_DMeta):
        @classmethod
        def today(cls):
            return clock["now"].date()   # the container runs on UTC

    import time as real_time
    frozen_time = types.SimpleNamespace(time=lambda: clock["now"].timestamp(), sleep=lambda s: None,
                                        monotonic=lambda: clock["now"].timestamp())

    # ── the bot's modules, their clocks frozen (module names only: no file changes) ────────────────────────────────
    import config.settings as settings_mod
    settings = settings_mod.get_settings()
    for key, value in (("telegram_bot_token", "0"), ("telegram_chat_id", "0"),   # no real token on the tape
                       ("bridge_url", "http://bridge.invalid:5000")):
        object.__setattr__(settings, key, value)
    import strategies.implementations  # noqa: F401  registers the strategies
    import strategies.base_strategy as base_strategy
    import strategies.strategy_factory as sf
    from strategies.strategy_factory import StrategyFactory
    import paper_trading.paper_monitor as pm
    import paper_trading.paper_engine as pe
    import strategy_validation.forward_test as fwd
    import sentiment_filter
    import pkgutil
    import importlib
    import aiohttp

    StrategyFactory._scope_daily_state()   # paper's caps per account; their `date` replaced just below
    pm.datetime = pe.datetime = Frozen
    for mod in [base_strategy] + [importlib.import_module(f"strategies.implementations.{i.name}")
                                  for i in pkgutil.iter_modules(strategies.implementations.__path__)]:
        if getattr(mod, "date", None) in (real_date, sf._SimDate):
            mod.date = FrozenDate
        if getattr(mod, "datetime", None) is real_datetime:
            mod.datetime = Frozen
        if getattr(mod, "time", None) is real_time:
            mod.time = frozen_time
    forward_start = (start - timedelta(days=40)).isoformat()
    fwd.FORWARD_START = forward_start

    class TimeProxy(types.ModuleType):   # the monitor's own `import time` inside its methods
        def __getattr__(self, k):
            return getattr(real_time, k)

    proxy = TimeProxy("time")
    proxy.time = proxy.monotonic = lambda: clock["now"].timestamp()

    # ── FTMO M1 bars ─────────────────────────────────────────────────────────────────────────────────────────────
    from config.ftmo_rules import server_time
    from backtesting.engine import spread_at
    accounts_all = json.loads((Path(__file__).parent / "accounts.json").read_text(encoding="utf-8"))
    by_strategy = {a["strategy"]: a for a in accounts_all}
    chosen = []
    for name in P["accounts"]:
        a = copy.deepcopy(by_strategy[name])
        a["symbols"] = [s for s in a["symbols"] if s in P["symbols"]]
        if a.get("assignments"):
            a["assignments"] = {s: n for s, n in a["assignments"].items() if s in P["symbols"]}
        a["balance"] = round(a["initial_balance"] * rnd.choice([0.93, 0.97, 1.0, 1.04, 1.1]), 2)
        a["equity"] = a["balance"]
        chosen.append(a)
    stopped = copy.deepcopy(next(a for a in accounts_all if a["strategy"] not in P["accounts"]
                                 and a["strategy"].startswith("PROP_")))
    stopped["is_running"] = False   # not scanned; its positions are still watched
    stopped["symbols"] = [s for s in stopped["symbols"] if s in P["symbols"]]
    accounts = chosen + [stopped]
    qnn = [s for a in chosen if a["strategy"] == "QNN_REGIME" for s in a["symbols"]]
    assert len(qnn) == len(set(qnn)), "QNN's model is shared per symbol in Python: one QNN account a symbol"

    needed = set(P["symbols"]) | {"USDJPY"}
    for a in chosen:
        for n in {a["strategy"], *(a.get("assignments") or {}).values()}:
            spec = StrategyFactory.get_runtime_spec(n)
            if spec.get("basket"):
                needed |= set(spec["basket"]["symbols"])
            if spec.get("smt"):
                needed |= {spec["smt"]["pairs"][s] for s in P["symbols"] if s in spec["smt"]["pairs"]}
    m1 = {}
    for sym in sorted(needed):
        df = pd.read_csv(f"/backtest-data/m1/{sym.replace('.cash', '')}_M1.csv.gz")
        t = pd.to_datetime(df["time"].astype(str), format="%Y%m%d %H%M%S").to_numpy(dtype="datetime64[s]").astype("int64")
        cut = (t >= (start - timedelta(days=500)).timestamp()) & (t < (end + timedelta(days=2)).timestamp())
        m1[sym] = {"t": t[cut], "o": df["open"].to_numpy(float)[cut], "h": df["high"].to_numpy(float)[cut],
                   "l": df["low"].to_numpy(float)[cut], "c": df["close"].to_numpy(float)[cut],
                   "v": df["volume"].to_numpy(float)[cut]}
    buckets = {}

    def server_epoch():
        return int(pd.Timestamp(server_time(clock["now"])).value // 10**9)

    def rates(symbol, tf, start_pos, n):
        """MT5's copy_rates_from_pos(symbol, tf, start_pos, n): n bars ending start_pos bars back from the forming
        one (0), from the M1 bars opened before now (the minute in progress taken whole)."""
        d, secs, now = m1[symbol], TF_SECONDS[tf], server_epoch()
        k = int(np.searchsorted(d["t"], now, side="left"))     # rows t < now
        if k == 0 or n <= 0:
            return []
        if (symbol, secs) not in buckets:
            b = d["t"] - d["t"] % secs
            first_rows = np.flatnonzero(np.r_[True, b[1:] != b[:-1]])
            buckets[(symbol, secs)] = (b[first_rows], first_rows)
        bt, bs = buckets[(symbol, secs)]
        last = int(np.searchsorted(bt, d["t"][k - 1], side="right")) - 1
        hi_b = last - start_pos
        if hi_b < 0:
            return []
        lo_b = max(0, hi_b - n + 1)
        lo = bs[lo_b:hi_b + 1]
        hi = np.r_[bs[lo_b + 1:hi_b + 1], k if hi_b == last else bs[hi_b + 1]]
        off = lo - lo[0]
        seg = slice(int(lo[0]), int(hi[-1]))
        high = np.maximum.reduceat(d["h"][seg], off)
        low = np.minimum.reduceat(d["l"][seg], off)
        vol = np.add.reduceat(d["v"][seg], off)
        return [{"time": int(bt[lo_b + i]), "open": float(d["o"][lo[i]]), "high": float(high[i]),
                 "low": float(low[i]), "close": float(d["c"][hi[i] - 1]), "tick_volume": int(vol[i])}
                for i in range(len(lo))]

    def last_close(symbol):
        d, now = m1[symbol], server_epoch()
        k = int(np.searchsorted(d["t"], now, side="left"))
        return float(d["c"][k - 1]) if k else None

    def tick_of(symbol):
        bid = last_close(symbol)
        if bid is None:
            return None
        return bid, bid + spread_at(symbol, server_time(clock["now"]).hour)

    counter = {"n": 0}

    def draw(name):
        counter["n"] += 1
        return unit(f"{preset}{name}", counter["n"])

    class Bridge:
        async def copy_rates_from_pos(self, symbol, tf, pos, n):
            if draw("rates") < 0.004:
                edge("copy_rates_from_pos", [symbol, tf, pos, n], None)
                return None
            bars = rates(symbol, tf, pos, n)
            flat = [x for b in bars for x in (b["time"], b["open"], b["high"], b["low"], b["close"], b["tick_volume"])]
            edge("copy_rates_from_pos", [symbol, tf, pos, n], {"n": len(bars), "fnv": fnv(flat)})
            return bars

        async def symbol_info_tick(self, symbol):
            t, u = tick_of(symbol), draw("tick")
            if t is None or u < 0.01:
                edge("symbol_info_tick", [symbol], None)
                return None
            bid, ask = t
            if u < 0.02:
                bid = 0.0                              # a dead quote: asked again, then the M5 close
            elif u > 0.98:
                ask = bid + (ask - bid) * 25           # a wide spread now and then
            edge("symbol_info_tick", [symbol], {"bid": bid, "ask": ask})
            return types.SimpleNamespace(bid=bid, ask=ask)

    class Conn:
        is_connected, is_bridge_mode, connection_type = True, True, "bridge"
        mt5 = Bridge()

    # ── Mongo ────────────────────────────────────────────────────────────────────────────────────────────────────
    store = {}
    ids = {"n": 0}

    def new_id():
        ids["n"] += 1
        return f"oid{ids['n']:06d}"

    def docs_of(c):
        return store.setdefault(c, [])

    FAULTS = {("paper_accounts", "find"): 0.003, ("paper_positions", "find"): 0.002,
              ("paper_signal_logs", "insert_one"): 0.002}

    def fault(c, op, q=None):
        p = FAULTS.get((c, op), 0.0)
        if op == "find" and q:   # only the scans of the whole collection
            p = 0.0
        return p and draw(f"db{c}{op}") < p

    class Cursor:
        def __init__(self, c, q, f):
            self.c, self.q, self.f, self.spec = c, q, f, None

        def sort(self, key, direction=1):
            self.spec = [(key, direction)]
            return self

        async def to_list(self, length=None):
            args = [self.c, self.q, self.f, [list(s) for s in self.spec] if self.spec else None]
            if fault(self.c, "find", self.q):
                edge("db.find", args, {"raise": "mongo down"})
                raise RuntimeError("mongo down")
            docs = [project(d, self.f) for d in sort_docs([d for d in docs_of(self.c) if matches(d, self.q)], self.spec)]
            if length:
                docs = docs[:length]
            edge("db.find", args, docs)
            return copy.deepcopy(docs)

    class Agg:
        def __init__(self, docs):
            self.docs = docs

        def __aiter__(self):
            self.it = iter(self.docs)
            return self

        async def __anext__(self):
            try:
                return next(self.it)
            except StopIteration:
                raise StopAsyncIteration

    class Collection:
        def __init__(self, c):
            self.c = c

        def find(self, q=None, f=None):
            return Cursor(self.c, q or {}, f)

        async def find_one(self, q, f=None):
            hit = next((d for d in docs_of(self.c) if matches(d, q)), None)
            res = project(hit, f) if hit is not None else None
            edge("db.find_one", [self.c, q, f], res)
            return copy.deepcopy(res)

        async def insert_one(self, doc):
            snap = copy.deepcopy(doc)
            if fault(self.c, "insert_one"):
                edge("db.insert_one", [self.c, snap], {"raise": "mongo down"})
                raise RuntimeError("mongo down")
            edge("db.insert_one", [self.c, snap], None)
            doc["_id"] = new_id()   # Motor sets the caller's dict's _id
            docs_of(self.c).append(copy.deepcopy(doc))

        async def insert_many(self, docs, ordered=True):
            edge("db.insert_many", [self.c, copy.deepcopy(docs)], None)
            for d in docs:
                d["_id"] = new_id()
                docs_of(self.c).append(copy.deepcopy(d))

        def _update(self, q, u, upsert):
            hit = next((d for d in docs_of(self.c) if matches(d, q)), None)
            if hit is None and upsert:
                hit = {k: v for k, v in q.items() if not isinstance(v, dict)}
                hit["_id"] = new_id()
                docs_of(self.c).append(hit)
            if hit is not None:
                assert set(u) == {"$set"}, u
                hit.update(copy.deepcopy(u["$set"]))

        async def update_one(self, q, u, upsert=False):
            edge("db.update_one", [self.c, q, u, upsert], None)
            self._update(q, u, upsert)

        async def delete_one(self, q):
            edge("db.delete_one", [self.c, q], None)
            docs = docs_of(self.c)
            k = next((i for i, d in enumerate(docs) if matches(d, q)), None)
            if k is not None:
                docs.pop(k)

        async def delete_many(self, q):
            docs = docs_of(self.c)
            keep = [d for d in docs if not matches(d, q)]
            n = len(docs) - len(keep)
            store[self.c] = keep
            edge("db.delete_many", [self.c, q], n)
            return types.SimpleNamespace(deleted_count=n)

        def aggregate(self, pipeline):
            assert pipeline == [{"$group": {"_id": None, "max_t": {"$max": "$ticket"}}}], pipeline
            vals = [d["ticket"] for d in docs_of(self.c) if isinstance(d.get("ticket"), (int, float))]
            res = [{"_id": None, "max_t": max(vals)}] if vals else []
            edge("db.aggregate", [self.c, pipeline], res)
            return Agg(copy.deepcopy(res))

        async def bulk_write(self, ops, ordered=True):
            pairs = [[op._filter, op._doc] for op in ops]
            edge("db.bulk_write", [self.c, pairs], None)
            for q, u in pairs:
                self._update(q, u, False)

    class FakeDB:
        def __getitem__(self, c):
            return Collection(c)

        def __getattr__(self, c):
            if c.startswith("__"):
                raise AttributeError(c)
            return Collection(c)

    # ── HTTP: Telegram, the calendars, the bridge's deals ────────────────────────────────────────────────────────
    calendar = raw_calendar(start, end)
    FF = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
    LOCAL = "http://127.0.0.1:8000/api/economic-calendar/events"
    executed = []   # live orders, seeded below

    class Response:
        def __init__(self, answer):
            self.answer, self.status = answer, answer.get("status", 0)

        async def json(self):
            return copy.deepcopy(self.answer.get("json"))

        async def text(self):
            return self.answer.get("text", "")

        async def __aenter__(self):
            if "raise" in self.answer:
                raise aiohttp.ClientConnectionError(self.answer["raise"])
            return self

        async def __aexit__(self, *exc):
            return False

    def calendar_answer(url):
        u = draw("cal")
        if url == FF:
            if u < 0.25:
                return {"status": 429, "text": "rate limited"}
            if u < 0.30:
                return {"raise": "timeout"}
            return {"status": 200, "json": calendar}
        if u < 0.3:
            return {"raise": "local api down"}
        if u < 0.4:
            return {"status": 500, "text": "error"}
        return {"status": 200, "json": {"events": calendar[::2]}}

    def deals_answer(ticket):
        order = next(o for o in executed if o["ticket"] == ticket)
        u = draw("deals")
        if u < 0.08:
            return {"raise": "bridge unreachable"}
        if u < 0.16:
            return {"status": 500, "text": "bridge error"}
        kind = zlib.crc32(f"{preset}|{ticket}".encode()) % 7
        r = random.Random(ticket)
        buy = order["action"] == "BUY"
        entry, stop = order["price"], order["stop_loss"]
        dist = abs(entry - stop)
        opened = datetime.fromisoformat(order["timestamp"]) + timedelta(seconds=3)
        closed = opened + timedelta(minutes=r.choice([25, 240, 1300]))
        sign = 1.0 if buy else -1.0
        exit_ = entry + sign * dist * r.choice([-1.0, 1.5, 0.6])
        srv = lambda t: int(pd.Timestamp(server_time(t)).value // 10**9)
        vol = order["volume"]
        ins = {"ticket": ticket + 7, "position_id": ticket, "entry": 0, "price": entry, "volume": vol,
               "time": srv(opened)}
        if kind == 0:
            return {"status": 200, "json": {"deals": []}}
        if kind == 1:   # still partly open
            return {"status": 200, "json": {"deals": [ins, {"entry": 1, "price": exit_, "volume": round(vol / 2, 2),
                                                            "time": srv(closed)}]}}
        if kind == 2:   # two exits
            half = round(vol / 2, 2)
            return {"status": 200, "json": {"deals": [ins, {"entry": 1, "price": exit_, "volume": half,
                                                            "time": srv(closed - timedelta(minutes=9))},
                                                       {"entry": 1, "price": exit_ + sign * dist * 0.3,
                                                        "volume": round(vol - half, 2), "time": srv(closed)}]}}
        if kind == 3:   # closed by an opposite position
            return {"status": 200, "json": {"deals": [ins, {"entry": 3, "price": exit_, "volume": vol,
                                                            "time": srv(closed)}]}}
        if kind == 4:
            return {"status": 200, "json": {"error": "no deals key"}}
        return {"status": 200, "json": {"deals": [ins, {"entry": 1, "price": exit_, "volume": vol, "time": srv(closed)}]}}

    class Session:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        def get(self, url, **kwargs):
            return Response(edge("http.get", [url], calendar_answer(url)))

        def post(self, url, json=None, **kwargs):
            if url.endswith("/sendMessage"):
                tape.append({"k": "telegram", "text": json["text"]})
                return Response({"status": 200})
            path = url[len(settings.bridge_url.rstrip("/")):]
            assert path == "/mt5/history_deals", url
            return Response(edge("http.post", [path, json], deals_answer(json["position_ticket"])))

    pm.aiohttp = types.SimpleNamespace(ClientSession=Session, ClientTimeout=aiohttp.ClientTimeout)

    class Sentiment:
        async def evaluate(self, symbol, direction, strategy_name):
            u = draw("sent")
            if u < 0.04:
                edge("sentiment", [symbol, direction, strategy_name], {"raise": "news provider down"})
                raise RuntimeError("news provider down")
            score = round((u - 0.5) * 1.6, 4)
            decision = "BLOCK" if u > 0.92 else "REDUCE" if u > 0.80 else "ALLOW"
            res = {"decision": decision, "score": score, "reason": f"made-up score {score}",
                   "volume_multiplier": 0.5 if decision == "REDUCE" else 1.0}
            return edge("sentiment", [symbol, direction, strategy_name], res)

    sentiment_filter.get_sentiment_filter = lambda: Sentiment()

    async def detailed(trade_data):
        res = {"raise": "notifier failed"} if draw("notifier") < 0.15 else None
        edge("send_detailed_analysis", [trade_data], res)
        if res:
            raise RuntimeError("notifier failed")
        return None

    pm._send_detailed_analysis, pm._build_analysis, pm._ai_scheduler = detailed, (lambda *a: None), None

    # ── strategy answers, with the metadata Rust does not produce cut ───────────────────────────────────────────
    real_analyze = pm._analyze_as_paper
    real_create = StrategyFactory.create.__func__

    def create(cls, name, *args, **kwargs):
        s = real_create(cls, name, *args, **kwargs)
        if s is not None:
            s._tape_name = name
        return s

    StrategyFactory.create = classmethod(create)

    def analyze_as_paper(strategy, market_data, extra_kwargs, account_id):
        sig = real_analyze(strategy, market_data, extra_kwargs, account_id)
        md = getattr(sig, "metadata", None) or {}
        sig.metadata = {k: md[k] for k in META_KEPT if k in md}
        sig.reasons = []
        tape.append({"k": "answer", "account": account_id, "symbol": market_data["symbol"],
                     "strategy": strategy._tape_name, "bar": int(market_data["df"].index[-1].timestamp()),
                     "signal": sig.signal.value, "confidence": num(sig.confidence), "entry": num(sig.entry_price),
                     "sl": num(sig.stop_loss), "tp": num(sig.take_profit), "meta": clean(sig.metadata)})
        return sig

    pm._analyze_as_paper = analyze_as_paper
    real_missing = StrategyFactory.missing_runtime_inputs.__func__

    def missing(cls, name, symbol, kwargs):
        got = real_missing(cls, name, symbol, kwargs)
        if got:
            tape.append({"k": "missing", "symbol": symbol, "strategy": name, "missing": got})
        return got

    StrategyFactory.missing_runtime_inputs = classmethod(missing)

    # ── the database's first state ──────────────────────────────────────────────────────────────────────────────
    def price_at(symbol, t):
        d = m1[symbol]
        k = int(np.searchsorted(d["t"], int(pd.Timestamp(server_time(t)).value // 10**9), side="left"))
        return float(d["c"][k - 1])

    WIDTH = {"XAU": 0.004, "XAG": 0.006, "US": 0.003, "BTC": 0.012, "OIL": 0.01}

    def width(symbol):
        return next((w for k, w in WIDTH.items() if k in symbol), 0.0025)

    store["paper_accounts"] = copy.deepcopy(accounts)
    owners = [a for a in chosen if a["symbols"]] + [stopped]
    positions = []
    for k in range(P["positions"]):
        a = owners[k % len(owners)]
        symbol = rnd.choice(a["symbols"] or P["symbols"])
        if any(p["account_id"] == a["account_id"] and p["symbol"] == symbol for p in positions):
            continue
        name = (a.get("assignments") or {}).get(symbol, a["strategy"])
        opened = start - timedelta(minutes=rnd.choice([30, 200, 900, 3000]))
        buy = rnd.random() < 0.5
        entry = price_at(symbol, opened)
        w = width(symbol) * rnd.choice(P.get("widths", [0.4, 0.8, 1.5]))
        stop, target = (entry * (1 - w), entry * (1 + 2 * w)) if buy else (entry * (1 + w), entry * (1 - 2 * w))
        meta = {}
        if k % 3 == 0:
            meta["breakeven_r"] = rnd.choice(P["be"]) if "be" in P else 1.0
        if P.get("exit_every", 4) and k % P.get("exit_every", 4) == 1:
            meta["exit_server_time"] = (pd.Timestamp(server_time(start)).floor("15min")
                                        + pd.Timedelta(hours=rnd.choice([2, 9]))).isoformat()
        if name.startswith(("PROP_", "LEAD_", "SCALP_")):
            meta["entry_bar"] = (pd.Timestamp(server_time(opened)).floor("15min")).isoformat()
        checked = opened if k % 2 == 0 else start - timedelta(seconds=40)
        positions.append({
            "account_id": a["account_id"], "ticket": 905100 + k, "symbol": symbol, "action": "BUY" if buy else "SELL",
            "entry_price": entry, "stop_loss": stop, "initial_stop": stop, "take_profit": target,
            "volume": rnd.choice([0.01, 0.05, 0.3, 1.2]), "strategy": name, "confidence": 61.5,
            "signal_metadata": meta, "signal_reasons": [], "opened_at": opened.isoformat(),
            "checked_at": checked.isoformat(), "commission": 1.75, "unrealized_pnl": 0.0, "current_price": entry,
            "is_paper": True, "_id": new_id()})
    store["paper_positions"] = positions
    trades = []
    for k in range(8):
        a = owners[k % len(owners)]
        symbol = rnd.choice(a["symbols"] or P["symbols"])
        opened = start - timedelta(days=rnd.choice([2, 6, 20, 39]), minutes=rnd.randint(0, 600))
        closed = opened + timedelta(minutes=rnd.choice([40, 300, 2000]))
        entry = price_at(symbol, opened)
        w = width(symbol)
        stop = entry * (1 - w) if k % 2 else entry * (1 + w)
        trades.append({"account_id": a["account_id"], "ticket": 904000 + k, "symbol": symbol,
                       "action": "BUY" if k % 2 else "SELL", "entry_price": entry, "stop_loss": stop,
                       "initial_stop": stop if k != 3 else None, "take_profit": entry, "volume": 0.1,
                       "strategy": a["strategy"], "signal_metadata": {}, "signal_reasons": [],
                       "exit_price": price_at(symbol, closed), "opened_at": opened.isoformat(),
                       "closed_at": closed.isoformat(), "_id": new_id()})
    trades.append({"account_id": owners[0]["account_id"], "ticket": 905432, "symbol": P["symbols"][0],
                   "action": "BUY", "entry_price": 1.0, "stop_loss": 0.0, "take_profit": 0.0, "exit_price": 1.0,
                   "opened_at": (start - timedelta(days=90)).isoformat(),
                   "closed_at": (start - timedelta(days=89)).isoformat(), "_id": new_id()})   # before the forward start
    store["paper_trades"] = trades
    outcomes = []
    for k in range(6):
        a = owners[k % len(owners)]
        symbol = rnd.choice(a["symbols"] or P["symbols"])
        opened = start - timedelta(minutes=rnd.choice([20, 400, 2500, 9000]))
        buy = k % 2 == 0
        entry = price_at(symbol, opened)
        w = width(symbol) * 0.6
        stop, target = (entry * (1 - w), entry * (1 + 2 * w)) if buy else (entry * (1 + w), entry * (1 - 2 * w))
        outcomes.append({"account_id": a["account_id"], "strategy": a["strategy"], "symbol": symbol,
                         "action": "BUY" if buy else "SELL", "gate": ["news", "taken", "cost"][k % 3],
                         "entry_price": entry, "stop_loss": stop, "initial_stop": stop, "take_profit": target,
                         "spread": spread_at(symbol, 10), "signal_metadata": {"breakeven_r": 1.0} if k % 2 else {},
                         "opened_at": opened.isoformat(),
                         "next_bar": (pd.Timestamp(server_time(opened)).floor("min") + pd.Timedelta(minutes=1)).isoformat(),
                         "closed_at": None, "_id": new_id()})
    store["paper_signal_outcomes"] = outcomes
    for k in range(5):
        symbol = P["symbols"][k % len(P["symbols"])]
        when_ = start - timedelta(days=rnd.choice([1, 4, 12]), minutes=rnd.randint(0, 900))
        entry = price_at(symbol, when_)
        buy = k % 2 == 1
        executed.append({"ticket": 7700100 + k, "symbol": symbol, "action": "BUY" if buy else "SELL", "price": entry,
                         "stop_loss": entry * (1 - width(symbol)) if buy else entry * (1 + width(symbol)),
                         "volume": 0.2, "strategy": "SMC_ICT", "timestamp": when_.isoformat(), "_id": new_id()})
    store["executed_trades"] = copy.deepcopy(executed) + [{"symbol": "EURUSD", "note": "no ticket", "_id": new_id()}]
    store["trade_excursions"] = [{"source": "paper", "account_id": trades[0]["account_id"], "ticket": trades[0]["ticket"],
                                  "_id": new_id()}]
    store["paper_momentum_rebalance"] = [{"account_id": a["account_id"], "symbol": s, "last_rebalance_month":
                                          f"{start.year}-{start.month:02d}", "_id": new_id()}
                                         for a in chosen if a["strategy"] == "MOMENTUM_CROSS_ASSET" for s in a["symbols"][:1]]
    store["paper_signal_logs"] = [{"signal": "HOLD", "timestamp": (start - timedelta(days=d)).isoformat(), "_id": new_id()}
                                  for d in (2, 8, 30)]

    # ── the loop ────────────────────────────────────────────────────────────────────────────────────────────────
    monitor = pm.PaperPositionMonitor()
    monitor.POLL_INTERVAL = P["poll"]
    monitor._db, monitor._mt5_conn = FakeDB(), Conn()
    jumps = sorted({(start.date() + timedelta(days=d)).isoformat() + hm: s
                    for d in range((end - start).days + 1) for hm, s in P["jumps"]}.items())
    used = set()

    async def fake_sleep(seconds):
        now = clock["now"]
        step = seconds
        for t, s in jumps:
            if t not in used and now < at(t) <= now + timedelta(seconds=seconds):
                used.add(t)
                step = s
        clock["now"] = now + timedelta(seconds=step)
        tape.append({"k": "sleep", "asked": seconds, "s": step})
        if clock["now"] > end:
            monitor._running = False
        if len(tape) > 150_000:
            flush()

    pm.asyncio = types.SimpleNamespace(sleep=fake_sleep, to_thread=asyncio.to_thread,
                                       CancelledError=asyncio.CancelledError, create_task=asyncio.create_task)
    header = {"preset": preset, "start": start.isoformat(), "end": end.isoformat(), "poll": P["poll"],
              "forward_start": forward_start, "db": clean(store), "telegram": True}

    async def main():
        t = real_time.time()
        sys.modules["time"] = proxy
        try:
            monitor._running = True
            await monitor._loop()
        finally:
            sys.modules["time"] = real_time
        print(f"{preset}: {real_time.time() - t:.0f} s, {len(store.get('paper_trades', []))} trades, "
              f"{len(store.get('paper_positions', []))} open", flush=True)

    asyncio.run(main())
    flush()
    (out / "tape.json").write_text(json.dumps({"header": header, "parts": parts}), encoding="utf-8")
    print("exit 0", flush=True)


def events(tape_path):
    p = Path(tape_path)
    head = json.loads(p.read_text(encoding="utf-8"))
    for part in head["parts"]:
        yield from json.loads((p.parent / part).read_text(encoding="utf-8"))


def stats(tape_path):
    from collections import Counter
    c = Counter()
    for e in events(tape_path):
        k = e["k"]
        if k == "answer":
            c[f"answer {e['signal']}"] += 1
        elif k == "call":
            fn = e["fn"]
            if fn.startswith("db."):
                fn = f"{fn} {e['args'][0]}"
                if fn == "db.insert_one paper_signal_logs":
                    d = e["args"][1]
                    r = d["reason"]
                    head = "EXECUTED" if d["executed"] else r.split(":")[0].split("(")[0][:40]
                    c[f"log {d['signal'] if d['signal'] == 'HOLD' else 'BUY/SELL'} {head}"] += 1
            res = e["res"]
            bad = " None" if res is None and not fn.startswith("db.") else (" raise" if isinstance(res, dict) and "raise" in res else "")
            c[f"call {fn}{bad}"] += 1
        else:
            c[k] += 1
    for key, n in sorted(c.items()):
        print(f"{n:8d}  {key}")


if __name__ == "__main__":
    if sys.argv[1] == "run":
        run(sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5])
    elif sys.argv[1] == "stats":
        stats(sys.argv[2])

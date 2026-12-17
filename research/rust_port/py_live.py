"""Live engine, Python against Rust (rust/src/live.rs, rust/src/bin/live_check.rs). Read-only.

1. Python, in an isolated copy of the backend image (no network; the docker run line of py_ref.py, scratch as /scratch,
   plus -e DRY_RUN / FTMO_PHASE as the variant says):
       python /scratch/py_live.py run /scratch/<dir> <variant> <from YYYY-MM-DD> <to YYYY-MM-DD> <SYM,SYM,...> [NAME,...]
   runs the bot's own LiveTradingEngine (start, _trading_loop, _check_signals, _process_signal, TradeExecutor,
   RiskManager, PositionManager, MT5OrderExecutor, SignalValidator, EconomicCalendar, correlation_manager, the 28
   strategies live allows) on a simulated UTC clock, one cycle every 15 minutes at 30 s past each quarter
   (check_interval set to 900 s: live cycles every 60 s, and nothing new happens between M15 closes but its five-minute
   cooldown, shorter than a quarter). Only the engine's edges are simulated, and every answer they give goes on the
   tape in the order the engine asked: the MT5 bridge (bars built from FTMO's M1 bars with the forming bar last,
   prices, symbol specs, account, positions, orders, arming, a broker that closes positions at their stop or target on
   the M1 bars), Mongo (signals, trades, the MOMENTUM month, the validation gate), the ForexFactory download (made-up
   weekly items run through the calendar's own _parse_event), FinBERT's sentiment, Telegram. Faults are mixed in on
   purpose (no account, no positions, no specs, no price, wide spreads, refused orders, refused arming, calendar down,
   sentiment and validation errors) so every refusal branch runs. The tape also holds every strategy answer and every
   document the engine saves, in order.
2. rust/target/release/live_check <dir>/tape.json backtest-data backend: replays the tape, exit 1 at the first
   difference.
3. python research/rust_port/py_live.py stats <dir>/tape.json: what the tape covers.

Not compared: the strategies' reasons, metadata and reward-to-risk text (signal logs' reasons, strategy_metadata,
indicators_snapshot, rr_ratio, a HOLD's reason), which the Rust strategies do not produce.
"""
import json
import sys
import zlib
from pathlib import Path

VARIANTS = {
    # balance, faults on, approved share
    "A": {"balance": 10_000.0},   # DRY_RUN=true: a demo trades unvalidated strategies; normal 1 % risk
    "B": {"balance": 9_150.0},    # DRY_RUN=false, FTMO_PHASE=funded: validation gate, 0.5 % risk, total kill switch,
                                  # flat before the weekend
    "C": {"balance": 11_050.0},   # objective reached once 4 trading days have a trade
}
TF_SECONDS = {1: 60, 5: 300, 15: 900, 16385: 3600, 16388: 14400, 16408: 86400}
FNV_OFFSET, FNV_PRIME, MASK = 0xcbf29ce484222325, 0x100000001b3, (1 << 64) - 1


def fnv(values):
    """FNV-1a 64 over little-endian int64/float64 bytes: the Rust side hashes its own bars the same way."""
    import struct
    h = FNV_OFFSET
    for v in values:
        for b in (struct.pack("<q", v) if isinstance(v, int) else struct.pack("<d", v)):
            h = ((h ^ b) * FNV_PRIME) & MASK
    return f"{h:016x}"


def num(x):
    if x is None:
        return None
    if isinstance(x, bool):
        return x
    x = float(x)
    if x != x:
        return "nan"
    if x in (float("inf"), float("-inf")):
        return "inf" if x > 0 else "-inf"
    return x


def unit(key, n):
    """A deterministic number in [0, 1) for a fault draw: the same run gives the same faults."""
    return (zlib.crc32(f"{key}|{n}".encode()) % 1_000_000) / 1_000_000


def raw_calendar(start, end):
    """Made-up ForexFactory items, this week's JSON as the site serves it (ISO dates at New York's offset): high-impact
    releases on most weekdays, some medium and low ones, an 'All' item and a currency the calendar drops."""
    from datetime import timedelta
    from zoneinfo import ZoneInfo
    ny = ZoneInfo("America/New_York")
    items, day = [], (start - timedelta(days=7)).replace(hour=0, minute=0, second=0, microsecond=0)
    plan = [  # (weekday, NY hour, minute, country, impact, title)
        (0, 10, 0, "USD", "High", "ISM Services PMI"), (1, 3, 0, "EUR", "High", "German ZEW"),
        (1, 8, 30, "USD", "High", "CPI m/m"), (1, 19, 50, "JPY", "High", "BoJ Summary"),
        (2, 2, 0, "GBP", "High", "CPI y/y"), (2, 14, 0, "USD", "High", "FOMC Statement"),
        (2, 10, 30, "USD", "Medium", "Crude Oil Inventories"), (3, 8, 15, "EUR", "High", "Main Refinancing Rate"),
        (3, 8, 30, "USD", "High", "Unemployment Claims"), (3, 21, 30, "AUD", "High", "Employment Change"),
        (4, 8, 30, "USD", "High", "Retail Sales m/m"), (4, 4, 30, "GBP", "Medium", "GDP m/m"),
        (4, 10, 0, "ALL", "High", "G7 Meetings"), (0, 21, 0, "CNY", "High", "Trade Balance"),
        (2, 17, 0, "NZD", "Low", "GDT Price Index"), (1, 9, 45, "CAD", "High", "BoC Rate Statement"),
    ]
    while day <= end + timedelta(days=7):
        for wd, h, m, country, impact, title in plan:
            if day.weekday() == wd:
                at = day.replace(hour=h, minute=m, tzinfo=ny)
                items.append({"title": title, "country": country, "date": at.isoformat(), "impact": impact,
                              "forecast": "", "previous": ""})
        day += timedelta(days=1)
    return items


def run(out_dir, variant, first, last, symbols, only=None):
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
    cfg = VARIANTS[variant]
    tape = []

    # ── the clock ────────────────────────────────────────────────────────────────────────────────────────────────
    real_datetime, real_date = datetime, date
    clock = {"now": datetime.fromisoformat(first).replace(tzinfo=timezone.utc) + timedelta(seconds=30)}
    end = datetime.fromisoformat(last).replace(tzinfo=timezone.utc)

    class _Meta(type):
        def __instancecheck__(cls, obj):   # isinstance(x, datetime) must still hold for real datetimes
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

    frozen_time = types.SimpleNamespace(time=lambda: clock["now"].timestamp(), sleep=lambda s: None,
                                        monotonic=lambda: clock["now"].timestamp())

    # ── the bot's modules, their clocks frozen (module names only: no file changes) ────────────────────────────────
    import config.settings as settings_mod
    settings = settings_mod.get_settings()
    import strategies.implementations  # noqa: F401  registers the strategies
    import strategies.base_strategy as base_strategy
    from strategies.strategy_factory import StrategyFactory
    import trading.live_trading_engine as lte
    import trading.risk_manager as rm
    import trading.trade_executor as te
    import trading.signal_validator as sv
    import mt5.position_manager as pmgr
    import sentiment_filter
    import pkgutil
    import importlib

    for mod in (lte, rm, te, sv, pmgr, lte._ec_mod):
        mod.datetime = Frozen
    base_strategy.date = FrozenDate
    for info in pkgutil.iter_modules(strategies.implementations.__path__):
        mod = importlib.import_module(f"strategies.implementations.{info.name}")
        if getattr(mod, "date", None) is real_date:
            mod.date = FrozenDate
        if getattr(mod, "datetime", None) is real_datetime:
            mod.datetime = Frozen
        if getattr(mod, "time", None) is not None and getattr(mod.time, "time", None) is not None \
                and mod.time.__name__ == "time":
            mod.time = frozen_time
    risk_state = out / "risk_state.json"
    risk_state.unlink(missing_ok=True)
    rm.RISK_STATE_PATH = risk_state            # never the host's backend/logs/risk_state.json
    lte._HAS_CLOSED_TRADE_LOGGER = False       # files and Telegram: replaced by a tape entry below

    def edge(fn, args, res):
        tape.append({"k": "call", "fn": fn, "args": args, "res": res})

    # ── FTMO M1 bars ─────────────────────────────────────────────────────────────────────────────────────────────
    from config.ftmo_rules import server_time
    from backtesting.engine import spread_at
    spec_basket = set()
    for name in ("STATISTICAL_ARBITRAGE", "MOMENTUM_CROSS_ASSET"):
        spec_basket.update(StrategyFactory.get_runtime_spec(name)["basket"]["symbols"])
    pairs = StrategyFactory.get_runtime_spec("TJR")["smt"]["pairs"]
    needed = sorted(set(symbols) | spec_basket | {pairs[s] for s in symbols if s in pairs})
    m1 = {}
    for sym in needed:
        df = pd.read_csv(f"/backtest-data/m1/{sym.replace('.cash', '')}_M1.csv.gz")
        t = pd.to_datetime(df["time"].astype(str), format="%Y%m%d %H%M%S").to_numpy(dtype="datetime64[s]").astype("int64")
        cut = (t >= (datetime.fromisoformat(first) - timedelta(days=500)).timestamp()) & \
              (t < (end + timedelta(days=2)).timestamp())
        m1[sym] = {"t": t[cut], "o": df["open"].to_numpy(float)[cut], "h": df["high"].to_numpy(float)[cut],
                   "l": df["low"].to_numpy(float)[cut], "c": df["close"].to_numpy(float)[cut],
                   "v": df["volume"].to_numpy(float)[cut]}

    def server_epoch():
        return int(pd.Timestamp(server_time(clock["now"])).value // 10**9)

    def rates(symbol, tf, n):
        """MT5's copy_rates_from_pos(symbol, tf, 0, n): the last n bars, the forming one last, from the M1 bars
        opened before now (the minute in progress taken whole)."""
        d, secs, now = m1[symbol], TF_SECONDS[tf], server_epoch()
        k = int(np.searchsorted(d["t"], now, side="left"))     # rows t < now
        if k == 0:
            return []
        start = (d["t"][k - 1] // secs) * secs                  # the forming bar's open
        # Walk back bucket by bucket from the last row (n buckets at most).
        bars, hi = [], k
        while hi > 0 and len(bars) < n:
            b0 = (d["t"][hi - 1] // secs) * secs
            lo = int(np.searchsorted(d["t"][:hi], b0, side="left"))
            bars.append({"time": int(b0), "open": float(d["o"][lo]), "high": float(d["h"][lo:hi].max()),
                         "low": float(d["l"][lo:hi].min()), "close": float(d["c"][hi - 1]),
                         "tick_volume": int(d["v"][lo:hi].sum())})
            hi = lo
        assert bars[0]["time"] == start
        return bars[::-1]

    def last_price(symbol):
        d, now = m1[symbol], server_epoch()
        k = int(np.searchsorted(d["t"], now, side="left"))
        return float(d["c"][k - 1]) if k else None

    # ── the broker ──────────────────────────────────────────────────────────────────────────────────────────────
    SPECS = {  # FTMO's figures: tick value, tick size, contract, min, max, step, digits
        "EURUSD": (1.0, 1e-05, 100000, 0.01, 50.0, 0.01, 5), "GBPUSD": (1.0, 1e-05, 100000, 0.01, 50.0, 0.01, 5),
        "USDJPY": (0.6544, 0.001, 100000, 0.01, 50.0, 0.01, 3), "XAUUSD": (1.0, 0.01, 100, 0.01, 50.0, 0.01, 2),
        "US100.cash": (0.01, 0.01, 1, 0.01, 1000.0, 0.01, 2), "BTCUSD": (0.01, 0.01, 1, 0.01, 20.0, 0.01, 2),
        "XAGUSD": (5.0, 0.001, 5000, 0.01, 50.0, 0.01, 3), "GBPJPY": (0.6544, 0.001, 100000, 0.01, 50.0, 0.01, 3),
    }   # UKOIL.cash and any other: no specs (the fallback branch)
    broker = {"balance": cfg["balance"], "positions": [], "ticket": 1000, "calls": 0}

    def draw(name):
        broker["calls"] += 1
        return unit(f"{variant}{name}", broker["calls"])

    def tick_of(symbol):
        bid = last_price(symbol)
        if bid is None:
            return None
        spread = spread_at(symbol, server_time(clock["now"]).hour)
        return bid, bid + spread

    def profit_of(p, price):
        tv, ts = SPECS.get(p["symbol"], (1.0, 0.01))[:2]
        sign = 1 if p["type"] == 0 else -1
        return (price - p["price_open"]) * sign / ts * tv * p["volume"]

    def marked(p):
        t = tick_of(p["symbol"])
        cur = (t[0] if p["type"] == 0 else t[1]) if t else p["price_open"]
        return {**p, "price_current": cur, "profit": profit_of(p, cur), "swap": 0.0}

    def close(p, price):
        broker["balance"] += profit_of(p, price)
        broker["positions"].remove(p)

    def broker_step(t0, t1):
        """Stops and targets hit on the M1 bars opened in [t0, t1) of the server clock: the stop first."""
        for p in list(broker["positions"]):
            d = m1[p["symbol"]]
            a, b = np.searchsorted(d["t"], [max(t0, p["time"]), t1], side="left")
            for i in range(a, b):
                buy = p["type"] == 0
                if p["sl"] and ((buy and d["l"][i] <= p["sl"]) or (not buy and d["h"][i] >= p["sl"])):
                    close(p, p["sl"])
                    break
                if p["tp"] and ((buy and d["h"][i] >= p["tp"]) or (not buy and d["l"][i] <= p["tp"])):
                    close(p, p["tp"])
                    break

    class Bridge:
        async def copy_rates_from_pos(self, symbol, tf, pos, n):
            bars = rates(symbol, tf, n)
            flat = [x for b in bars for x in (b["time"], b["open"], b["high"], b["low"], b["close"], b["tick_volume"])]
            edge("copy_rates_from_pos", [symbol, tf, pos, n], {"n": len(bars), "fnv": fnv(flat)})
            return bars

        async def account_info(self):
            if draw("acct") < 0.01:
                edge("account_info", [], None)
                return None
            equity = broker["balance"] + sum(marked(p)["profit"] for p in broker["positions"])
            res = {"login": 5100123, "balance": broker["balance"], "equity": equity}
            edge("account_info", [], res)
            return types.SimpleNamespace(**res)

        async def positions_get(self, symbol=None):
            if draw("pos") < 0.01:
                edge("positions_get", [symbol], None)
                return None
            res = [marked(p) for p in broker["positions"]]
            edge("positions_get", [symbol], res)
            return tuple(types.SimpleNamespace(**p) for p in res)

        async def symbol_info(self, symbol):
            spec = SPECS.get(symbol)
            if spec is None or draw("spec") < 0.03:
                edge("symbol_info", [symbol], None)
                return None
            tv, ts, cs, vmin, vmax, step, digits = spec
            res = {"trade_tick_value": tv, "trade_tick_size": ts, "trade_contract_size": cs, "volume_min": vmin,
                   "volume_max": vmax, "volume_step": step, "point": ts, "digits": digits}
            edge("symbol_info", [symbol], res)
            return types.SimpleNamespace(**res)

        async def symbol_info_tick(self, symbol):
            t, u = tick_of(symbol), draw("tick")
            if t is None or u < 0.01:
                edge("symbol_info_tick", [symbol], None)
                return None
            bid, ask = t
            if u > 0.98:
                ask = bid + (ask - bid) * 25      # a wide spread now and then
            res = {"bid": bid, "ask": ask}
            edge("symbol_info_tick", [symbol], res)
            return types.SimpleNamespace(**res)

        async def order_send(self, request):
            u = draw("order")
            t = tick_of(request["symbol"])
            if u < 0.04 or t is None:
                res = {"retcode": 10004, "order": 0, "deal": 0, "volume": 0.0, "price": 0.0}
            else:
                buy = request["type"] == 0
                price = (t[1] if buy else t[0]) + (1 if buy else -1) * (u - 0.5) * 2 * (t[1] - t[0])
                volume = round(request["volume"] / 2, 2) if u > 0.97 and request["volume"] >= 0.02 else request["volume"]
                broker["ticket"] += 1
                res = {"retcode": 10010 if volume != request["volume"] else 10009, "order": broker["ticket"],
                       "deal": broker["ticket"] + 500000, "volume": volume, "price": price}
                broker["positions"].append({
                    "ticket": broker["ticket"], "symbol": request["symbol"], "type": request["type"],
                    "volume": volume, "price_open": price, "sl": request["sl"], "tp": request["tp"],
                    "time": server_epoch(), "magic": request["magic"], "comment": request["comment"]})
            edge("order_send", [{k: num(v) if isinstance(v, float) else v for k, v in request.items()}], res)
            return types.SimpleNamespace(**res)

        async def set_arming(self, armed):
            ok = not (armed and draw("arm") < 0.03 and clock["now"] > started["at"])
            res = {"success": ok} if ok else {"success": False, "error": "bridge refused"}
            edge("set_arming", [armed], res)
            return res

        async def close_position(self, ticket):
            p = next((p for p in broker["positions"] if p["ticket"] == ticket), None)
            t = tick_of(p["symbol"]) if p else None
            if p and t:
                close(p, t[0] if p["type"] == 0 else t[1])
                res = {"success": True, "ticket": ticket, "retcode": 10009}
            else:
                res = {"success": False, "error": "no such position"}
            edge("close_position", [ticket], res)
            return res

    class Conn:
        is_connected, is_bridge_mode, connection_type = True, True, "bridge"
        mt5 = Bridge()

        async def initialize(self):
            return True

        async def health_check(self):
            return {"connected": True}

    started = {"at": clock["now"]}

    # ── Mongo, FinBERT, Telegram ──────────────────────────────────────────────────────────────────────────────────
    strip_signal = ("reasons", "strategy_metadata", "indicators_snapshot", "rr_ratio")

    class Signals:
        async def save_signal(self, doc):
            doc = {k: (num(v) if isinstance(v, (float, np.floating)) else v) for k, v in doc.items()
                   if k not in strip_signal and not (k == "reason" and doc["signal"] == "HOLD")}
            tape.append({"k": "signal", "doc": doc})

    saved_trades = []

    class Collection:
        async def find_one(self, flt, sort=None):
            docs = [d for d in saved_trades if all(d.get(k) == v for k, v in flt.items())]
            res = max(docs, key=lambda d: d["timestamp"]) if docs else None
            edge("trades.find_one", [flt], res)
            return res

    class Trades:
        collection = Collection()

        async def save_trade(self, doc):
            doc = {k: (num(v) if isinstance(v, (float, np.floating)) else v) for k, v in doc.items()}
            saved_trades.append(doc)
            tape.append({"k": "trade", "doc": doc})

    class Validations:
        async def approved_risk_pct(self, name, symbol):   # the edge keeps its name: older tapes answer a bool
            u = draw("val")
            if u < 0.02:
                edge("is_strategy_approved", [name, symbol], {"error": "validation db down"})
                raise RuntimeError("validation db down")
            crc = zlib.crc32(f"{name}|{symbol}".encode())
            pct = (1.0, 0.5, 0.25)[crc // 3 % 3] if crc % 3 == 0 else None   # approved at the risk its FTMO check passed
            edge("is_strategy_approved", [name, symbol], pct)
            return pct

    class Sentiment:
        async def evaluate(self, symbol, direction, strategy_name):
            u = draw("sent")
            if u < 0.04:
                edge("sentiment", [symbol, direction, strategy_name], {"error": "news provider down"})
                raise RuntimeError("news provider down")
            score = round((u - 0.5) * 1.6, 4)
            decision = "BLOCK" if u > 0.92 else "REDUCE" if u > 0.80 else "ALLOW"
            res = {"decision": decision, "score": score, "reason": f"made-up score {score}",
                   "volume_multiplier": 0.5 if decision == "REDUCE" else 1.0}
            edge("sentiment", [symbol, direction, strategy_name], res)
            return res

    sentiment_filter.get_sentiment_filter = lambda: Sentiment()
    raw = raw_calendar(clock["now"], end)

    # ── the engine ────────────────────────────────────────────────────────────────────────────────────────────────
    engine = lte.LiveTradingEngine(Conn(), signal_repo=Signals(), trade_repo=Trades(),
                                   validation_repo=Validations())
    engine.check_interval = 900

    async def fetch_events():
        """EconomicCalendar.fetch_events without the download: the items through its own _parse_event."""
        down = variant_down(clock["now"])
        edge("calendar.fetch", [], [] if down else raw)
        if down:
            return []
        return [e for e in (engine.economic_calendar._parse_event(i, clock["now"]) for i in raw) if e]

    def variant_down(now):   # the calendar site down three hours on the run's third day: stale data blocks trades
        day3 = started["at"] + timedelta(days=2)
        return day3 <= now < day3 + timedelta(hours=3)

    engine.economic_calendar.fetch_events = fetch_events

    async def send_text(session, text):
        tape.append({"k": "telegram", "text": text})
        return False

    engine._send_telegram_text = send_text

    async def closed(ticket, tracked):
        tape.append({"k": "closed", "ticket": ticket,
                     "tracked": {k: num(v) if isinstance(v, (float, np.floating)) else v for k, v in tracked.items()
                                 if k not in ("signal_metadata", "signal_reasons")}})

    engine._log_closed_trade = closed

    real_missing = StrategyFactory.missing_runtime_inputs.__func__

    def missing(cls, name, symbol, kwargs):
        got = real_missing(cls, name, symbol, kwargs)
        if got:
            tape.append({"k": "missing", "symbol": symbol, "strategy": name, "missing": got})
        return got

    StrategyFactory.missing_runtime_inputs = classmethod(missing)

    async def fake_sleep(seconds):
        t0 = server_epoch()
        clock["now"] += timedelta(seconds=seconds)
        broker_step(t0, server_epoch())
        tape.append({"k": "sleep", "s": seconds})
        if clock["now"] > end:
            engine._is_running = False
        if len(tape) > 200_000:
            flush()

    lte.asyncio = types.SimpleNamespace(sleep=fake_sleep, create_task=asyncio.create_task,
                                        CancelledError=asyncio.CancelledError, Lock=asyncio.Lock)

    live_names = [n for n in StrategyFactory._strategy_registry
                  if n not in {s.strip() for s in settings.live_disabled_strategies.split(",")}]
    if only:   # a targeted tape: some of the live strategies, for those that rarely signal
        assert set(only) <= set(live_names), set(only) - set(live_names)
        live_names = [n for n in live_names if n in only]
    header = {
        "variant": variant, "start": clock["now"].isoformat(), "end": end.isoformat(), "symbols": symbols,
        "strategies": live_names, "check_interval": 900, "dry_run": settings.dry_run,
        "max_positions": settings.max_positions, "default_risk_per_trade": settings.default_risk_per_trade,
        "max_correlation": settings.max_correlation, "rules": engine.risk_manager.rules.__dict__,
        "risk_per_trade": 0.5,
    }
    parts = []

    def flush():
        path = out / f"tape_{len(parts):03d}.json"
        path.write_text(json.dumps(tape, allow_nan=False), encoding="utf-8")
        parts.append(path.name)
        tape.clear()

    def wrap(strategy, symbol):
        inner = strategy.analyze

        def analyze(*args, **kwargs):
            sig = inner(*args, **kwargs)
            md = getattr(sig, "metadata", None) or {}
            tape.append({"k": "answer", "symbol": symbol, "strategy": strategy.get_name(),
                         "bar": int(kwargs["df"].index[-1].timestamp()), "signal": sig.signal.value,
                         "confidence": num(sig.confidence), "entry": num(sig.entry_price), "sl": num(sig.stop_loss),
                         "tp": num(sig.take_profit),
                         "exits": sorted(k for k in ("exit_server_time", "breakeven_r") if md.get(k))})
            return sig
        strategy.analyze = analyze

    async def main():
        import time
        t = time.time()
        await engine.start(live_names, symbols, risk_per_trade=0.5)
        for symbol, strategies in engine._active_strategies.items():
            for s in strategies:
                wrap(s, symbol)
        await engine._trading_task
        print(f"{variant}: {len(parts)} parts, {time.time() - t:.0f} s, balance {broker['balance']:.2f}", flush=True)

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
        elif k == "signal":
            d = e["doc"]
            reason = d.get("reason") or ""
            head = reason.split(":")[0].split("(")[0][:48] if not d["signal_executed"] else "EXECUTED"
            c[f"signal {d['signal']} {head}" if d["signal"] != "HOLD" else "signal HOLD"] += 1
        elif k == "call":
            c[f"call {e['fn']}{' None' if e['res'] is None else ''}"] += 1
        else:
            c[k] += 1
    for key, n in sorted(c.items()):
        print(f"{n:8d}  {key}")


if __name__ == "__main__":
    if sys.argv[1] == "run":
        run(sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5], sys.argv[6].split(","),
            sys.argv[7].split(",") if len(sys.argv) > 7 else None)
    elif sys.argv[1] == "stats":
        stats(sys.argv[2])

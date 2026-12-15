"""The paper and live shadows (paper_trading/rust_paper.py, trading/rust_live.py) with the real Linux botcore, on FTMO
M1 bars served as the bridge serves them, in the isolated backend container:

    python /rp/shadows_e2e.py <accounts.json> [paper] [live]     (PYTHONPATH=/pt:/app, /app/bin/botcore the Linux build)

The database is the tests' small Motor-like one; the bridge a fake that cuts the M1 files at the shadow's clock. The
point is the contract between the bot and botcore in pipe mode on real-shaped answers (bars, ticks, account, specs,
documents): every cycle must run to its end, and what Rust writes must land in its own collections only.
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
from tests.test_rust_engines_shadow import DB   # noqa: E402

TF_SECONDS = {1: 60, 5: 300, 15: 900, 30: 1800, 16385: 3600, 16388: 14400, 16408: 86400, 32769: 604800}
START = datetime(2025, 6, 3, 6, 50, tzinfo=timezone.utc).timestamp()   # London open, M15 closes inside


class Bridge:
    """MT5 through the bridge at `clock()`: bars opened before now, the forming one included."""

    def __init__(self, symbols, clock):
        from config.ftmo_rules import server_time
        self.server_time, self.clock, self.m1, self.calls = server_time, clock, {}, 0
        for s in symbols:
            df = pd.read_csv(f"/backtest-data/m1/{s.replace('.cash', '')}_M1.csv.gz")
            t = pd.to_datetime(df["time"].astype(str), format="%Y%m%d %H%M%S").to_numpy("datetime64[s]").astype("int64")
            keep = (t >= START - 400 * 86400) & (t < START + 5 * 86400)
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
        b = d["t"][:k] - d["t"][:k] % secs
        heads = np.flatnonzero(np.r_[True, b[1:] != b[:-1]])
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


async def paper(accounts):
    from paper_trading import rust_paper
    symbols = ["EURUSD", "GBPUSD", "USDJPY"]
    db = DB()
    for a in accounts:
        if a["strategy"] in ("MovingAverage", "RSI", "PROP_NR7", "SCALP_EMA_RSI", "ICT_SILVER_BULLET"):
            db.paper_accounts.docs.append(dict(a, symbols=[s for s in a["symbols"] if s in symbols], assignments=None))
    shadow = rust_paper.Shadow()
    clock = {"t": START}
    bridge = Bridge(symbols, lambda: clock["t"])
    bid = (await bridge.symbol_info_tick("EURUSD")).bid
    db.paper_positions.docs.append({"account_id": db.paper_accounts.docs[0]["account_id"], "ticket": 900001,
                                    "symbol": "EURUSD", "action": "BUY", "entry_price": bid, "stop_loss": bid - 0.002,
                                    "initial_stop": bid - 0.002, "take_profit": bid + 0.004, "volume": 0.1,
                                    "strategy": db.paper_accounts.docs[0]["strategy"], "confidence": 60.0,
                                    "opened_at": datetime.fromtimestamp(START - 3600, timezone.utc).isoformat(),
                                    "commission": 0.5, "is_paper": True})
    monitor = types.SimpleNamespace(_db=db, _running=True, POLL_INTERVAL=15, _news_cache={"events": [], "fetched_at": 0},
                                    _mt5_conn=types.SimpleNamespace(mt5=bridge, is_bridge_mode=True))
    cycles = 120   # 30 minutes
    rss = []
    for k in range(cycles):
        clock["t"] = START + 15 * k
        shadow.cycle_done(monitor, clock["t"])
        for _ in range(600):   # Rust's cycle: done when it asks for the next one
            await asyncio.sleep(0.02)
            if shadow.now >= clock["t"] and shadow.cycle.is_set() is False and shadow.pipe is not None:
                break
        rss.append(_rss(shadow.pipe))
    print("paper botcore RSS/peak MiB by cycle:", rss[:3], "...", rss[-3:])
    monitor._running = False
    shadow.cycle_done(monitor, clock["t"] + 15)
    await asyncio.wait_for(shadow.task, 120)
    check = db.rust_paper_checks.docs[0]
    pos = db.rust_paper_positions.docs
    print(f"paper: {check['status']} {check.get('error', '')}, {check['questions']} questions, "
          f"{len(db.rust_paper_signal_logs.docs)} BUY/SELL logs, positions {len(pos)} "
          f"(checked_at {pos[0].get('checked_at') if pos else None}), bridge calls {bridge.calls}")
    assert "error" not in check, check
    assert pos and pos[0].get("checked_at"), "Rust never priced the copied position"
    assert not db.paper_signal_logs.docs and len(db.paper_positions.docs) == 1, "Rust wrote to Python's collections"
    return check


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

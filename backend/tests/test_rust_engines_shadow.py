"""botcore's paper loop, live engine and daily check on the bot's real edges, as shadows (trading/rust_pipe.py,
paper_trading/rust_paper.py, trading/rust_live.py, trading/daily_check_rust.py). botcore is a small Python script
speaking the pipe protocol here; the real binary through the pipe is research/rust_port/pipe_check.py's."""
import asyncio
import os
import re
from datetime import datetime, timezone

import pytest
from bson import ObjectId

from trading import rust_pipe


# ── a small Motor-like database ───────────────────────────────────────────────────────────────────────────────────
def _ok(v, cond):
    if isinstance(cond, dict) and cond and all(k.startswith("$") for k in cond):
        for op, arg in cond.items():
            if op == "$not":
                if _ok(v, arg):
                    return False
            elif op == "$in":
                if v not in arg:
                    return False
            elif op in ("$gt", "$gte", "$lt", "$lte"):
                if v is None or not {"$gt": v > arg if v is not None else False, "$gte": v >= arg, "$lt": v < arg,
                                     "$lte": v <= arg}[op]:
                    return False
            elif op == "$ne":
                if v == arg:
                    return False
            elif op == "$exists":
                if (v is not None) != arg:
                    return False
            else:
                raise NotImplementedError(op)
        return True
    return v == cond


def _match(doc, q):
    for k, cond in (q or {}).items():
        if k == "$and":
            if not all(_match(doc, x) for x in cond):
                return False
        elif not _ok(doc.get(k), cond):
            return False
    return True


class Cursor:
    def __init__(self, docs):
        self.docs = docs

    def sort(self, spec, direction=1):
        spec = spec if isinstance(spec, list) else [(spec, direction)]
        docs = list(self.docs)
        for key, d in reversed(spec):
            docs.sort(key=lambda x: x.get(key) or "", reverse=d < 0)
        return Cursor(docs)

    async def to_list(self, length=None):
        return [dict(d) for d in self.docs][:length]


class Collection:
    def __init__(self):
        self.docs = []

    def find(self, q=None, f=None):
        return Cursor([d for d in self.docs if _match(d, q)])

    async def find_one(self, q=None, f=None, sort=None):
        docs = await (self.find(q).sort(sort) if sort else self.find(q)).to_list(1)
        return docs[0] if docs else None

    async def insert_one(self, doc):
        doc.setdefault("_id", ObjectId())
        self.docs.append(dict(doc))

    async def insert_many(self, docs):
        for d in docs:
            await self.insert_one(d)

    async def update_one(self, q, u, upsert=False):
        doc = next((d for d in self.docs if _match(d, q)), None)
        if doc is None and upsert:
            doc = {k: v for k, v in q.items() if not isinstance(v, dict)}
            self.docs.append(doc)
        if doc is not None:
            doc.update(u["$set"])

    async def delete_one(self, q):
        doc = next((d for d in self.docs if _match(d, q)), None)
        if doc is not None:
            self.docs.remove(doc)

    async def delete_many(self, q):
        keep = [d for d in self.docs if not _match(d, q)]
        n, self.docs = len(self.docs) - len(keep), keep
        return type("R", (), {"deleted_count": n})()

    async def bulk_write(self, ops, ordered=True):
        for op in ops:
            await self.update_one(op._filter, op._doc)

    async def count_documents(self, q):
        return len(self.find(q).docs)

    async def distinct(self, key):
        return sorted({d.get(key) for d in self.docs if key in d})

    async def create_index(self, *a, **k):
        return "i"

    def aggregate(self, pipeline):
        async def gen():
            for d in []:
                yield d
        return gen()


class DB(dict):
    def __missing__(self, name):
        self[name] = Collection()
        return self[name]

    def __getattr__(self, name):
        return self[name]


def _fake_botcore(tmp_path, monkeypatch, body: str):
    bot = tmp_path / "botcore"
    bot.write_text("#!/usr/bin/env python3\nimport json, sys\n"
                   "def ask(m):\n    print(json.dumps(m), flush=True)\n    return json.loads(sys.stdin.readline())\n"
                   "def emit(e):\n    print(json.dumps({'k': 'emit', 'event': e}), flush=True)\n"
                   "header = json.loads(sys.stdin.readline())\n" + body)
    os.chmod(bot, 0o755)
    from strategy_validation import rust_shadow
    monkeypatch.setattr(rust_pipe, "BOTCORE", bot)
    monkeypatch.setattr(rust_shadow, "BOTCORE", bot)   # engine_mode: the binary is there
    return bot


@pytest.fixture
def no_telegram(monkeypatch):
    from trading import daily_check
    sent = []

    async def tg(text):
        sent.append(text)
        return True

    monkeypatch.setattr(daily_check, "_telegram", tg)
    return sent


# ── the pipe ────────────────────────────────────────────────────────────────────────────────────────────────────
def test_pipe_round_trip_and_failure(tmp_path, monkeypatch):
    _fake_botcore(tmp_path, monkeypatch, """
a = ask({"k": "call", "fn": "f", "args": [header["x"]]})
emit({"k": "seen", "res": a["res"]})
n = ask({"k": "next"})
if n["k"] != "end":
    print("expected the end", file=sys.stderr); sys.exit(3)
if header["x"] == 2:
    print("boom at the end", file=sys.stderr); sys.exit(1)
""")
    oid = ObjectId()
    events = []

    async def call(fn, args):
        return {"id": oid, "v": float("nan"), "t": datetime(2026, 12, 15, tzinfo=timezone.utc), "n": args[0]}

    async def emit(e):
        events.append(e)

    async def nxt():
        return {"k": "end"}

    assert asyncio.run(rust_pipe.Pipe("t", [], {"x": 1}, call, emit, nxt).run()) is None
    assert events == [{"k": "seen", "res": {"id": str(oid), "v": "nan", "t": "2026-12-15T00:00:00+00:00", "n": 1}}]
    assert asyncio.run(rust_pipe.Pipe("t", [], {"x": 2}, call, emit, nxt).run()) == "boom at the end"


def test_first_differences_numbers_and_bools():
    f = rust_pipe.first_differences
    assert f({"a": 20.0, "b": [1, 2]}, {"a": 20, "b": [1, 2]}) == []
    assert f({"a": True}, {"a": 1}) == [".a: rust true python 1"]
    assert f({"a": [1]}, {"a": [1, 2]}) == [".a: rust 1 items, python 2"]


# ── the daily check ─────────────────────────────────────────────────────────────────────────────────────────────
def test_daily_check_hides_later_documents_and_holds_the_docs(tmp_path, monkeypatch, no_telegram):
    from strategy_validation import forward_test
    from trading import daily_check, daily_check_rust
    _fake_botcore(tmp_path, monkeypatch, """
case = ask({"k": "next"})
prev = ask({"k": "call", "fn": "find_one", "args": {"c": "daily_checks", "q": {}, "f": {"_id": 0}, "sort": [["at", -1]]}})["res"]
logs = ask({"k": "call", "fn": "find", "args": {"c": "signal_logs", "q": {}, "f": {"_id": 0}, "sort": None}})["res"]
ask({"k": "call", "fn": "insert_one", "args": {"c": "daily_checks", "doc": {}}})
emit({"k": "doc", "doc": {"at": case["now"], "prev": prev["at"], "logs": len(logs), "alerts": []}, "summary": case["now"]})
assert ask({"k": "next"})["k"] == "end"
""")
    monkeypatch.setattr(forward_test, "load_manifest", lambda: {})
    monkeypatch.setattr(forward_test, "strategy_fingerprint", lambda n: "fp")
    monkeypatch.setattr(daily_check, "summary", lambda doc: doc["at"])
    now = "2026-12-15T21:30:00.000100+00:00"
    db = DB()
    db.daily_checks.docs += [{"at": "2026-12-14T21:30:00+00:00"}, {"at": now}]   # yesterday's, and Python's just stored
    db.signal_logs.docs += [{"timestamp": "2026-12-15T21:00:00+00:00"}, {"timestamp": "2026-12-15T21:30:05+00:00"}]
    python = {"at": now, "prev": "2026-12-14T21:30:00+00:00", "logs": 1, "alerts": []}
    r = asyncio.run(daily_check_rust.check(db, dict(python), notify=True))
    assert r["status"] == "identical", r
    assert len(db.daily_checks.docs) == 2 and no_telegram == []   # the shadow stores and sends nothing
    r = asyncio.run(daily_check_rust.check(db, dict(python, logs=2), notify=True))
    assert r["status"] == "different" and r["differences"] == [".logs: rust 1 python 2"]
    assert len(no_telegram) == 1 and "different" in no_telegram[0]


def test_daily_check_python_mode_runs_no_rust(monkeypatch):
    from trading import daily_check_rust
    db = DB()
    db.user_settings.docs.append({"key": daily_check_rust.ENGINE_KEY, "value": {"mode": "python"}})
    assert asyncio.run(daily_check_rust.check(db, {"at": "x"}, notify=True)) is None


# ── paper ───────────────────────────────────────────────────────────────────────────────────────────────────────
class Bridge:
    def __init__(self):
        self.calls = []

    async def copy_rates_from_pos(self, *a):
        self.calls.append(("rates", a))
        return [{"time": 60, "open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5, "tick_volume": 7}]

    async def symbol_info_tick(self, symbol):
        self.calls.append(("tick", symbol))
        return type("T", (), {"bid": 1.1, "ask": 1.2})()

    async def order_send(self, request):
        raise AssertionError("the shadow sent an order")

    async def close_position(self, ticket):
        raise AssertionError("the shadow closed a position")

    async def set_arming(self, armed):
        raise AssertionError("the shadow armed the bridge")


class Monitor:
    POLL_INTERVAL = 15

    def __init__(self, db):
        self._db, self._running = db, True
        self._mt5_conn = type("C", (), {"mt5": Bridge(), "is_bridge_mode": True})()
        self._news_cache = {"events": [{"title": "NFP", "impact": "High"}], "fetched_at": 1.0}


def test_paper_edges_go_to_the_rust_collections():
    from paper_trading.rust_paper import Shadow
    db = DB()
    s = Shadow()
    s.monitor = Monitor(db)
    db.executed_trades.docs.append({"ticket": 1})
    run = lambda fn, a: asyncio.run(s._call(fn, a))
    run("db.insert_one", ["paper_signal_logs", {"signal": "HOLD"}])
    run("db.insert_one", ["paper_signal_logs", {"signal": "BUY"}])
    run("db.insert_one", ["paper_positions", {"ticket": 5, "account_id": "A"}])
    assert [d["signal"] for d in db.rust_paper_signal_logs.docs] == ["BUY"] and db.paper_positions.docs == []
    assert run("db.find", ["paper_positions", {}, {"_id": 0}, [["opened_at", -1]]])[0]["ticket"] == 5
    assert run("db.find", ["executed_trades", {}, None, None])[0]["ticket"] == 1   # live's, read as is
    oid = db.rust_paper_positions.docs[0]["_id"]
    run("db.bulk_write", ["paper_positions", [[{"_id": str(oid)}, {"$set": {"x": 1}}]]])
    assert db.rust_paper_positions.docs[0]["x"] == 1
    # the cycle's bars from Python, the others from the bridge
    s.seen(("copy_rates_from_pos", "EURUSD", 15, 0, 300), [{"time": 1, "open": 1, "high": 1, "low": 1, "close": 1,
                                                             "tick_volume": 2}])
    assert run("copy_rates_from_pos", ["EURUSD", 15, 0, 300]) == {"bars": [[1, 1.0, 1.0, 1.0, 1.0, 2]]}
    assert s.monitor._mt5_conn.mt5.calls == []
    assert run("copy_rates_from_pos", ["GBPUSD", 15, 0, 300]) == {"bars": [[60, 1.0, 2.0, 0.5, 1.5, 7]]}
    assert run("symbol_info_tick", ["GBPUSD"]) == {"bid": 1.1, "ask": 1.2}
    assert run("http.get", ["https://nfs.faireconomy.media/ff_calendar_thisweek.json"])["status"] == 200
    assert run("send_detailed_analysis", [{}]) is None


def test_paper_compare_matches_by_key_and_time():
    from paper_trading.rust_paper import compare, verdict
    db = DB()
    base = {"account_id": "A", "symbol": "EURUSD", "action": "BUY", "strategy": "S"}
    db.paper_trades.docs += [dict(base, opened_at="2026-12-15T10:00:00+00:00", closed_at="2026-12-15T11:00:00+00:00",
                                  profit=10.0, close_reason="TP")]
    db.rust_paper_trades.docs += [dict(base, opened_at="2026-12-15T10:00:30+00:00", closed_at="2026-12-15T11:00:00+00:00",
                                       profit=10.0, close_reason="TP")]
    db.paper_signal_logs.docs += [{"account_id": "A", "symbol": "EURUSD", "signal": "BUY", "strategy_name": "S",
                                   "executed": True, "timestamp": "2026-12-15T10:00:00+00:00"}]
    db.rust_paper_signal_logs.docs += [{"account_id": "A", "symbol": "EURUSD", "signal": "BUY", "strategy_name": "S",
                                        "executed": True, "timestamp": "2026-12-15T10:00:30+00:00"}]
    c = asyncio.run(compare(db, "2026-12-15T00:00:00+00:00", "2026-12-16T00:00:00+00:00"))
    assert (c["opened"]["matched"], c["closed"]["matched"], c["closed"]["same_exit"], c["signals"]["matched"]) == (1, 1, 1, 1)
    assert verdict(c) == "identical"
    db.rust_paper_trades.docs[0]["profit"] = 9.0
    assert verdict(asyncio.run(compare(db, "2026-12-15T00:00:00+00:00", "2026-12-16T00:00:00+00:00"))) == "different"


def test_paper_shadow_day_copies_state_runs_and_compares(tmp_path, monkeypatch, no_telegram):
    from paper_trading import rust_paper
    _fake_botcore(tmp_path, monkeypatch, """
accounts = ask({"k": "call", "fn": "db.find", "args": ["paper_accounts", {}, {"_id": 0}, None]})["res"]
ask({"k": "call", "fn": "db.insert_one", "args": ["paper_signal_logs", {"signal": "SELL", "account_id": accounts[0]["account_id"], "timestamp": header["start"]}]})
while ask({"k": "next"})["k"] != "end":
    pass
""")
    db = DB()
    db.paper_accounts.docs.append({"account_id": "A", "balance": 10.0})
    db.rust_paper_accounts.docs.append({"account_id": "OLD"})
    monitor = Monitor(db)
    t0 = datetime(2026, 12, 15, 10, tzinfo=timezone.utc).timestamp()

    async def go():
        shadow = rust_paper.Shadow()
        shadow.cycle_done(monitor, t0)
        for k in range(200):
            await asyncio.sleep(0.05)
            if shadow.now and db.rust_paper_signal_logs.docs:
                break
        shadow.cycle_done(monitor, t0 + 15)
        await asyncio.sleep(0.2)
        monitor._running = False
        shadow.cycle_done(monitor, t0 + 30)
        await asyncio.wait_for(shadow.task, 10)
        return shadow

    shadow = asyncio.run(go())
    assert [a["account_id"] for a in db.rust_paper_accounts.docs] == ["A"]   # Python's accounts, copied
    check = db.rust_paper_checks.docs[0]
    assert check["status"] == "different" and check["signals"]["n_rust_only"] == 1, check
    assert shadow.now == int(t0 + 15) and len(no_telegram) == 1 and "Paper en Rust" in no_telegram[0]


# ── live ────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_live_shadow_never_trades():
    from trading.rust_live import ORDERS, REJECTED, Shadow
    db = DB()
    repo = type("Repo", (), {"collection": type("Col", (), {"database": db})()})()
    engine = type("E", (), {"signal_repo": repo, "mt5_conn": Monitor(db)._mt5_conn, "_is_running": True})()
    s = Shadow()
    s.engine = engine
    run = lambda fn, a: asyncio.run(s._call(fn, a))
    assert run("set_arming", [True]) == {"success": True}
    assert run("order_send", [{"symbol": "EURUSD", "type": 0, "volume": 0.1}]) == REJECTED
    assert run("close_position", [7]) == {"success": False, "error": "shadow: not sent"}
    assert [d["kind"] for d in db[ORDERS].docs] == ["order", "close"]
    engine._start_args = {"strategies": ["RSI"], "symbols": ["EURUSD"], "assignments": {"EURUSD": ["RSI"]}}
    assert s._header(0) is None   # live per symbol: not ported, no shadow


def test_shadows_stay_halted_after_a_failure(monkeypatch):
    from paper_trading import rust_paper
    from trading import rust_live
    runs = []

    async def failing(self):
        runs.append(type(self).__module__)
        raise RuntimeError("botcore: a divergence")

    monkeypatch.setattr(rust_live.Shadow, "_runs", failing)
    monkeypatch.setattr(rust_paper.Shadow, "_runs", failing)

    async def go():
        live, paper = rust_live.Shadow(), rust_paper.Shadow()
        for k in range(3):   # three cycles: one run each, then nothing (no message a minute)
            live.cycle_done(object(), k)
            paper.cycle_done(Monitor(DB()), k)
            await asyncio.sleep(0.05)
        await live.stop()   # live stopped and started again: a new run
        live.cycle_done(object(), 9)
        await asyncio.sleep(0.05)
        return paper

    paper = asyncio.run(go())
    assert runs.count("trading.rust_live") == 2 and runs.count("paper_trading.rust_paper") == 1
    assert paper.halted_until > datetime.now(timezone.utc).timestamp()


def test_hooks_are_wired():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    read = lambda p: open(os.path.join(root, p), encoding="utf-8").read()
    pm, lte, dc = read("paper_trading/paper_monitor.py"), read("trading/live_trading_engine.py"), read("trading/daily_check.py")
    assert "rust_shadow.cycle_done(self, started)" in pm and pm.count("_rust_seen(") == 3
    assert "rust_shadow.cycle_done(self, started)" in lte and "rust_shadow.seen(" in lte and "_start_args" in lte
    assert re.search(r"daily_check_rust\.check\(db, doc", dc)


# ── the validation page's reports ───────────────────────────────────────────────────────────────────────────────
def test_reports_by_botcore_cached_then_python_when_it_fails(tmp_path, monkeypatch):
    from strategy_validation import rust_reports
    bot = _fake_botcore(tmp_path, monkeypatch, "")
    log = tmp_path / "calls"
    bot.write_text(f"""#!/usr/bin/env python3
import json, sys
data = json.load(sys.stdin)
open({str(log)!r}, "a").write("x")
if data["context"]["now"] == "fail":
    print("not ported", file=sys.stderr); sys.exit(1)
print(json.dumps({{"forward": {{"accounts": len(data["files"]["accounts"])}}, "pbo": {{"pbo": 0.5}}, "portfolio": {{}}}}))
""")
    now = {"v": "2026-12-15T00:00:00+00:00"}

    async def inputs(db, at):
        return {"context": {"now": now["v"]}, "files": {"accounts": [1, 2]}}

    monkeypatch.setattr(rust_reports, "inputs", inputs)
    monkeypatch.setattr(rust_reports, "_cache", {"at": 0.0, "page": None})
    db = DB()

    async def go():
        a = await rust_reports.report(db, "forward")
        b = await rust_reports.report(db, "pbo")
        now["v"] = "fail"
        rust_reports._cache["at"] = -10**9
        c = await rust_reports.report(db, "forward")
        db.user_settings.docs.append({"key": rust_reports.ENGINE_KEY, "value": {"mode": "python"}})
        d = await rust_reports.report(db, "forward")
        return a, b, c, d

    a, b, c, d = asyncio.run(go())
    assert a == {"accounts": 2} and b == {"pbo": 0.5}   # one botcore call for the page
    assert c is None and d is None                        # botcore failed, then the python mode: Python answers
    assert log.read_text() == "xx"


def test_report_routes_ask_rust_first():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    src = open(os.path.join(root, "api/routes/validation_routes.py"), encoding="utf-8").read()
    for name in ("forward", "pbo", "portfolio"):
        assert f'rust_reports.report(db, "{name}")' in src

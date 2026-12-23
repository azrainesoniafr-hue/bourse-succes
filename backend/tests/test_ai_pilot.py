"""ai_pilot: the paper gate (same cases as Rust's paper::tests::ai_regime_gate_as_python), the strict reading of the
LLM's JSON, the schedule, the new attempts after a technical failure (never after a NO_TRADE of the model's), a whole run
on a fake database with the LLM down then answering, and the Ollama client
against a fake Ollama."""
import asyncio
import json
from datetime import datetime, timedelta, timezone

from ai_pilot import context_builder, llm_client, regime_agent as ra

UTC = timezone.utc
NOW = datetime(2026, 12, 21, 8, 0, tzinfo=UTC)   # a Monday
LATER = "2026-12-21T13:15:00+00:00"


def acc(regime, mult, until):
    return {"account_id": ra.ACCOUNT_ID,
            "ai_regime": {"XAUUSD": {"regime": regime, "risk_multiplier": mult, "valid_until": until}}}


def test_gate():
    no = lambda m: (m, 0.0)  # noqa: E731
    assert ra.gate({"account_id": "PAPER_X"}, "XAUUSD", "SELL", NOW) == (None, 1.0)
    assert ra.gate({"account_id": ra.ACCOUNT_ID}, "XAUUSD", "BUY", NOW) == no("Rejected: AI regime of XAUUSD expired or missing")
    assert ra.gate(acc("BULL", 1.0, NOW.isoformat()), "XAUUSD", "BUY", NOW) == no("Rejected: AI regime of XAUUSD expired or missing")
    assert ra.gate(acc("BULL", 1.0, LATER), "XAUUSD", "BUY", NOW) == (None, 1.0)
    assert ra.gate(acc("BULL", 1.0, LATER), "XAUUSD", "SELL", NOW) == no("Rejected: AI regime BULL on XAUUSD allows no SELL")
    assert ra.gate(acc("BEAR", 0.5, LATER), "XAUUSD", "SELL", NOW) == (None, 0.5)
    assert ra.gate(acc("BEAR", 0.5, LATER), "XAUUSD", "BUY", NOW) == no("Rejected: AI regime BEAR on XAUUSD allows no BUY")
    assert ra.gate(acc("RANGE", 1.0, LATER), "XAUUSD", "SELL", NOW) == (None, 0.5)
    assert ra.gate(acc("BULL", 0.0, LATER), "XAUUSD", "BUY", NOW) == no("Rejected: AI regime BULL on XAUUSD, no new entry")
    assert ra.gate(acc("NO_TRADE", 0.0, LATER), "XAUUSD", "BUY", NOW) == no("Rejected: AI regime NO_TRADE on XAUUSD, no new entry")
    assert ra.gate(acc("BULL", 1.0, LATER), "EURUSD", "BUY", NOW) == no("Rejected: AI regime of EURUSD expired or missing")


def test_parse_keeps_only_what_the_schema_allows():
    good = {"regime": "BEAR", "risk_multiplier": 0.5, "rationale": " Below both SMAs. "}
    got = ra.parse({"A": good, "B": {**good, "regime": "SHORT"}, "C": {**good, "risk_multiplier": 2},
                    "D": {**good, "regime": "NO_TRADE"}, "E": {**good, "risk_multiplier": True}, "F": "x"},
                   ["A", "B", "C", "D", "E", "F", "G"])
    assert got["A"] == {"regime": "BEAR", "risk_multiplier": 0.5, "rationale": "Below both SMAs."}
    assert all(got[s] == ra.no_trade("invalid JSON answer") for s in "BCDEFG")
    assert ra.parse(None, ["A"])["A"]["regime"] == "NO_TRADE"



def test_consensus_needs_the_same_regime_in_both_passes(monkeypatch):
    bull = {"regime": "BULL", "risk_multiplier": 1.0, "rationale": "Above both SMAs."}
    half = {**bull, "risk_multiplier": 0.5}
    a = {"A": bull, "B": bull, "C": bull, "D": ra.no_trade("x"), "E": half, "F": bull}
    b = {"A": {**bull, "rationale": "other words"}, "B": half,
         "C": {**bull, "regime": "RANGE", "risk_multiplier": 0.5}, "D": ra.no_trade("y"), "E": bull, "F": ra.no_trade("z")}
    got = ra.consensus(a, b)
    assert got["A"] == bull and got["D"] == ra.no_trade("x")
    assert got["B"] == got["E"] == half   # the lower multiplier, whichever pass gave it
    assert got["C"] == ra.no_trade("passes disagree: BULL x1 vs RANGE x0.5")
    assert got["F"] == ra.no_trade("passes disagree: BULL x1 vs NO_TRADE x0")

    bars = [{"open": 1.0, "high": 1.1, "low": 0.9, "close": 1.0}] * 60
    ctx = {"symbols": {s: context_builder.structure(bars, bars) for s in context_builder.SYMBOLS}}
    calls = []

    async def build(now):
        return ctx

    async def second_fails(messages, schema):
        calls.append(1)
        if len(calls) == 2:
            raise llm_client.LLMError("timeout")
        return {s: bull for s in schema["required"]}, "model-x"

    monkeypatch.setattr(context_builder, "build", build)
    monkeypatch.setattr(llm_client, "chat_json", second_fails)
    d = asyncio.run(ra.decide(NOW))
    assert d["errors"] == ["LLM: timeout"] and len(d["passes"]) == 1
    assert all(r == ra.no_trade("LLM unavailable") for r in d["regimes"].values())
    assert d["failed"] == {s: "LLM: timeout" for s in context_builder.SYMBOLS}


def test_only_technical_causes_count_as_failed(monkeypatch):
    bars = [{"open": 1.0, "high": 1.1, "low": 0.9, "close": 1.0}] * 60
    ctx = {"symbols": {s: context_builder.structure(bars, bars) for s in ALL}}
    ctx["symbols"]["EURUSD"] = {"error": "ClientConnectorError('port 5000')"}
    calls = []

    async def build(now):
        return ctx

    async def fred_down(now):
        raise context_builder.ContextError("FRED VIXCLS: HTTP 500")

    async def answers(messages, schema):   # NO_TRADE on gold, the two passes disagree on USDJPY, BULL elsewhere
        calls.append(schema["required"])
        out = {s: BULL for s in schema["required"]}
        out["XAUUSD"] = ra.no_trade("High-impact event")
        if len(calls) == 2:
            out["USDJPY"] = {**BULL, "regime": "BEAR"}
        return out, "model-x"

    monkeypatch.setattr(context_builder, "build", build)
    monkeypatch.setattr(llm_client, "chat_json", answers)
    d = asyncio.run(ra.decide(NOW))
    assert d["failed"] == {"EURUSD": "MT5 bridge: ClientConnectorError('port 5000')"}
    assert [d["regimes"][s]["regime"] for s in ALL] == ["NO_TRADE", "NO_TRADE", "NO_TRADE", "BULL", "BULL"]
    calls.clear()
    d = asyncio.run(ra.decide(NOW, ["XAUUSD", "US100.cash"]))
    assert calls == [["XAUUSD", "US100.cash"], ["US100.cash", "XAUUSD"]] and d["failed"] == {} and len(d["regimes"]) == 2
    monkeypatch.setattr(context_builder, "build", fred_down)
    d = asyncio.run(ra.decide(NOW))
    assert set(d["failed"]) == set(ALL) and "FRED VIXCLS: HTTP 500" in d["failed"]["XAUUSD"]

def test_schedule():
    assert ra.next_run(NOW) == datetime(2026, 12, 21, 13, 0, tzinfo=UTC)
    assert ra.valid_until(datetime(2026, 12, 21, 7, 30, tzinfo=UTC)) == datetime(2026, 12, 21, 13, 15, tzinfo=UTC)
    assert ra.valid_until(datetime(2026, 12, 21, 13, 0, tzinfo=UTC)) == datetime(2026, 12, 22, 7, 45, tzinfo=UTC)
    friday = datetime(2026, 12, 25, 13, 0, tzinfo=UTC)
    assert ra.next_run(friday) == datetime(2026, 12, 28, 7, 30, tzinfo=UTC)
    assert ra.valid_until(friday) == datetime(2026, 12, 26, 7, 45, tzinfo=UTC)   # not over the weekend



ALL = list(context_builder.SYMBOLS)
BULL = {"regime": "BULL", "risk_multiplier": 1.0, "rationale": "Above both SMAs."}


def scheduled(monkeypatch, start, script, db=None):
    """scheduler_loop from `start` on a clock that wakes a second early, as on 2026-12-21. `script`: for each attempt,
    the symbols that fail technically (the others get a NO_TRADE of the model's), or an exception. Returns what each
    attempt was asked, the Telegram messages and the database."""
    from trading import daily_check
    clock, seen, sent, script = [start], [], [], list(script)
    db = _Db() if db is None else db

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0]

    async def early_sleep(s):
        clock[0] += timedelta(seconds=s - 1 if s > 1 else s)

    async def decide(now, asked=None):
        assert now == clock[0]
        if not script:
            raise asyncio.CancelledError
        seen.append((f"{now:%a %H:%M}", asked))
        failed = script.pop(0)
        if isinstance(failed, Exception):
            raise failed
        return {"model": "m", "regimes": {s: ra.no_trade("bridge" if s in failed else "High-impact event") for s in asked},
                "passes": [], "errors": [], "failed": {s: "MT5 bridge: down" for s in failed}, "context": None}

    async def assignments(db):
        return {"XAUUSD": "EMA_PULLBACK_TREND"}

    async def telegram(text):
        sent.append(text)
        return True

    monkeypatch.setattr(ra, "datetime", Clock)
    monkeypatch.setattr(ra.asyncio, "sleep", early_sleep)
    monkeypatch.setattr(ra, "decide", decide)
    monkeypatch.setattr(ra, "_assignments", assignments)
    monkeypatch.setattr(daily_check, "_telegram", telegram)
    try:
        asyncio.run(ra.scheduler_loop(db))
    except asyncio.CancelledError:
        pass
    return seen, sent, db


def test_a_no_trade_of_the_model_is_never_asked_again(monkeypatch):
    seen, sent, db = scheduled(monkeypatch, datetime(2026, 12, 21, 7, 0, tzinfo=UTC), [[], [], [], []])
    assert seen == [("Mon 07:00", ALL), ("Mon 07:30", ALL), ("Mon 13:00", ALL), ("Tue 07:30", ALL)]
    assert len(sent) == 4 and {d["attempt"] for d in db[ra.RUNS].docs} == {1}


def test_a_technical_failure_is_tried_again_every_10_minutes(monkeypatch):
    left = ["USDJPY", "US100.cash"]
    seen, sent, db = scheduled(monkeypatch, datetime(2026, 12, 22, 13, 0, tzinfo=UTC), [ALL, ALL, left, [], ALL])
    # the 3rd attempt answered for 3 symbols: only the 2 others are asked again, then nothing until the next run
    assert seen == [("Tue 13:00", ALL), ("Tue 13:10", ALL), ("Tue 13:20", ALL), ("Tue 13:30", left), ("Wed 07:30", ALL)]
    runs = db[ra.RUNS].docs
    assert [(r["attempt"], len(r["failed"]), r["notified"]) for r in runs] == \
        [(1, 5, True), (2, 5, False), (3, 2, True), (4, 0, True), (1, 5, True)]
    assert runs[1]["failed"]["XAUUSD"] == "MT5 bridge: down"
    assert "tried again every 10 minutes" in sent[0] and "Valid until" not in sent[0] and "attempt 3" in sent[1]


def test_attempts_stop_at_the_next_run_and_at_the_weekend(monkeypatch):
    seen, _, _ = scheduled(monkeypatch, datetime(2026, 12, 21, 12, 35, tzinfo=UTC), [ALL] * 4)
    assert [t for t, _ in seen] == ["Mon 12:35", "Mon 12:45", "Mon 12:55", "Mon 13:00"]
    seen, _, _ = scheduled(monkeypatch, datetime(2026, 12, 25, 23, 45, tzinfo=UTC), [ALL] * 3)
    assert [t for t, _ in seen] == ["Fri 23:45", "Fri 23:55", "Mon 07:30"]


def test_a_restart_goes_on_from_the_account(monkeypatch):
    at = datetime(2026, 12, 23, 9, 0, tzinfo=UTC)
    held = {s: {**BULL, "valid_until": "2026-12-23T13:15:00+00:00"} for s in ALL}
    account = lambda regimes: _Db(paper_accounts=_Col([{"account_id": ra.ACCOUNT_ID, "ai_regime": regimes}]))  # noqa: E731
    seen, _, db = scheduled(monkeypatch, at, [[]], account(held))   # all answered: nothing before 13:00
    assert seen == [("Wed 13:00", ALL)]
    over = {**held, "EURUSD": {**ra.no_trade("bridge"), "valid_until": "2026-12-23T07:30:00+00:00"}}
    seen, _, db = scheduled(monkeypatch, at, [[]], account(over))   # one failed before the restart: asked at once, alone
    assert seen == [("Wed 09:00", ["EURUSD"])]
    regimes = db["paper_accounts"].docs[0]["ai_regime"]
    assert regimes["XAUUSD"] == held["XAUUSD"] and regimes["EURUSD"]["valid_until"] == "2026-12-23T13:15:00+00:00"
    # the backend came back at 07:35, the 07:30 run missed: last evening's regimes, valid until 07:45, are not enough
    old = {s: {**BULL, "valid_until": "2026-12-23T07:45:00+00:00"} for s in ALL}
    seen, _, _ = scheduled(monkeypatch, datetime(2026, 12, 23, 7, 35, tzinfo=UTC), [[]], account(old))
    assert seen == [("Wed 07:35", ALL)]


def test_an_attempt_that_crashes_is_tried_again(monkeypatch):
    seen, _, _ = scheduled(monkeypatch, datetime(2026, 12, 23, 13, 0, tzinfo=UTC), [RuntimeError("Mongo"), [], []])
    assert seen == [("Wed 13:00", ALL), ("Wed 13:10", ALL), ("Thu 07:30", ALL)]


def test_structure_reads_closed_bars():
    bars = [{"open": 100 + i, "high": 101 + i, "low": 99 + i, "close": 100.5 + i} for i in range(60)]
    s = context_builder.structure(bars, bars)
    assert s["price"] == 159.5 and s["high_5d"] == 159 and s["low_20d"] == 138   # the forming bar is the price only
    assert s["d1_trend"]["label"] == "up" and s["atr14_h4"] == 2.0


class _Col:
    def __init__(self, docs=None):
        self.docs = list(docs or [])

    def _ok(self, d, q):
        def one(k, v):
            if not isinstance(v, dict):
                return d.get(k) == v
            return ("$exists" not in v or (k in d) == v["$exists"]) and ("$gte" not in v or str(d.get(k, "")) >= v["$gte"])
        return all(one(k, v) for k, v in q.items())

    async def find_one(self, q, *a, **k):
        return next((d for d in self.docs if self._ok(d, q)), None)

    async def insert_one(self, d):
        self.docs.append(d)

    async def update_one(self, q, u, upsert=False):
        d = await self.find_one(q)
        d.update(u["$set"])

    def find(self, q, *a):
        docs = [d for d in self.docs if self._ok(d, q)]

        class C:
            async def to_list(self, n):
                return docs
        return C()

    async def count_documents(self, q):
        return 0


class _Db(dict):
    def __missing__(self, k):
        self[k] = _Col()
        return self[k]


def test_a_calendar_that_fails_is_not_an_empty_calendar(monkeypatch):
    """ForexFactory down: technical failure, tried again. Nothing left this week: an answer, passed to the model."""
    from aiohttp import web
    from api.routes import economic_calendar_routes as routes
    from config.settings import get_settings
    real = datetime.now(UTC)
    ahead, past = [{"title": "Core PCE", "country": "USD", "impact": "High", "date": (real + timedelta(hours=h)).isoformat()}
                   for h in (2, -30)]
    feed, asked = {}, []
    bars = [{"open": 1.0, "high": 1.1, "low": 0.9, "close": 1.0}] * 60

    async def forexfactory(request):
        if feed.get("drop"):
            request.transport.close()
        return web.Response(status=feed.get("status", 200), text=feed.get("text", ""), content_type="application/json")

    async def events(request):
        return web.json_response(await routes.get_calendar_events())

    async def fred(*a):
        return {"value": 1.0}

    async def rates(*a):
        return bars

    async def nothing(*a):
        return None

    async def answers(messages, schema):
        asked.append(json.loads(messages[1]["content"])["calendar_next_24h"])
        return {s: BULL for s in schema["required"]}, "model-x"

    async def decide(**answer):
        app = web.Application()
        app.router.add_get("/ff", forexfactory)
        app.router.add_get("/events", events)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        url = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"
        monkeypatch.setattr(routes, "_ec", None)   # a backend that has just started: no event kept from before
        routes._get_ec().API_URL = url + "/ff"
        monkeypatch.setattr(context_builder, "CALENDAR_URL", url + "/events")
        feed.clear()
        feed.update(answer)
        asked.clear()
        try:
            return await ra.decide(real)
        finally:
            await runner.cleanup()

    monkeypatch.setattr(get_settings(), "fred_api_key", "k")
    monkeypatch.setattr(context_builder, "_fred", fred)
    monkeypatch.setattr(context_builder, "_bars", rates)
    monkeypatch.setattr(context_builder, "_headlines", nothing)
    monkeypatch.setattr(llm_client, "chat_json", answers)

    for answer, cause in (({"status": 429}, "HTTP 429"), ({"drop": True}, "ServerDisconnectedError"),
                          ({"text": "<html>busy</html>"}, "JSONDecodeError"), ({"text": "{}"}, "not a list"),
                          ({"text": "[]"}, "no readable event in the 0"),
                          ({"text": '[{"title": "CPI", "date": "soon"}]'}, "no readable event in the 1")):
        down = asyncio.run(decide(**answer))
        assert set(down["failed"]) == set(ALL) and cause in down["failed"]["XAUUSD"], (answer, down["errors"])
        assert asked == [] and {r["regime"] for r in down["regimes"].values()} == {"NO_TRADE"}
    empty = asyncio.run(decide(text=json.dumps([past])))
    assert empty["failed"] == {} and asked == [[], []] and empty["regimes"]["XAUUSD"] == BULL
    busy = asyncio.run(decide(text=json.dumps([past, ahead])))
    assert busy["failed"] == {} and [e["event"] for e in asked[0]] == ["Core PCE"]

    start = datetime(2026, 12, 22, 13, 0, tzinfo=UTC)
    seen, _, db = scheduled(monkeypatch, start, [list(down["failed"]), []])
    assert seen == [("Tue 13:00", ALL), ("Tue 13:10", ALL)]
    seen, _, _ = scheduled(monkeypatch, start, [list(empty["failed"]), []])
    assert seen == [("Tue 13:00", ALL), ("Wed 07:30", ALL)]


def test_a_calendar_timeout_has_its_cause(monkeypatch):
    from types import SimpleNamespace
    from api.routes import economic_calendar_routes as routes

    def session():
        raise asyncio.TimeoutError

    monkeypatch.setattr(routes, "_ec", None)
    cal = routes._get_ec()
    monkeypatch.setitem(cal.fetch_events.__func__.__globals__, "aiohttp", SimpleNamespace(ClientSession=session))
    answer = asyncio.run(routes.get_calendar_events())
    assert answer["events"] == [] and answer["fetch_error"] == "ForexFactory: timeout"


def test_a_run_fails_closed_then_follows_the_answer(monkeypatch):
    db = _Db(paper_accounts=_Col([{"account_id": ra.BEST_ACCOUNT_ID, "assignments": {
        "XAUUSD": "EMA_PULLBACK_TREND", "GBPUSD": "ORB_LONDON_OPEN", "USDJPY": "ASIAN_RANGE_BREAKOUT"}}]))
    bars = [{"open": 1.0, "high": 1.1, "low": 0.9, "close": 1.0}] * 60
    ctx = {"at": NOW.isoformat(), "macro": {}, "calendar_next_24h": [],
           "symbols": {s: context_builder.structure(bars, bars) for s in context_builder.SYMBOLS}}
    ctx["symbols"]["US500.cash"] = {"error": "ContextError('no bars')"}
    sent = []

    async def build(now):
        return ctx

    async def down(messages, schema):
        raise llm_client.LLMError("HTTP 503")

    async def telegram(text):
        sent.append(text)
        return True

    from trading import daily_check
    monkeypatch.setattr(context_builder, "build", build)
    monkeypatch.setattr(llm_client, "chat_json", down)
    monkeypatch.setattr(daily_check, "_telegram", telegram)
    doc = asyncio.run(ra.run(db, now=NOW))
    pilot = db["paper_accounts"].docs[1]
    assert pilot["account_id"] == ra.ACCOUNT_ID and pilot["is_running"] and pilot["risk_pct"] == 1.0
    assert pilot["assignments"] == {"XAUUSD": "EMA_PULLBACK_TREND", "USDJPY": "ASIAN_RANGE_BREAKOUT"}
    assert all(r["regime"] == "NO_TRADE" for r in pilot["ai_regime"].values())
    assert pilot["ai_regime"]["US500.cash"]["rationale"].startswith("no price data")
    assert doc["errors"] == ["LLM: HTTP 503"] and db[ra.RUNS].docs and sent[0].startswith("🤖 <b>AI regime</b>")

    asked = []

    async def answers(messages, schema):
        asked.append(schema["required"])
        one = {"regime": "BULL", "risk_multiplier": 1.0, "rationale": "Above both SMAs."}
        return {s: one for s in schema["required"]}, "model-x"

    monkeypatch.setattr(llm_client, "chat_json", answers)
    doc = asyncio.run(ra.run(db, now=NOW))
    order = ["XAUUSD", "USDJPY", "EURUSD", "US100.cash"]   # US500 had no bars
    assert asked == [order, order[::-1]] and len(doc["passes"]) == 2
    pilot = db["paper_accounts"].docs[1]
    assert pilot["ai_regime"]["XAUUSD"] == {"regime": "BULL", "risk_multiplier": 1.0, "rationale": "Above both SMAs.",
                                            "valid_until": "2026-12-21T13:15:00+00:00"}
    assert ra.gate(pilot, "XAUUSD", "BUY", NOW) == (None, 1.0)
    assert doc["failed"] == {"US500.cash": "MT5 bridge: ContextError('no bars')"}
    assert ra.gate(pilot, "US500.cash", "BUY", NOW)[0] == "Rejected: AI regime of US500.cash expired or missing"


def test_direction_score(monkeypatch):
    from ai_pilot import direction_score as ds
    at = datetime(2026, 12, 28, 7, 30, tzinfo=UTC)   # a Monday; server clock = UTC + 2 in winter
    assert ds.session_end(at) == at.replace(hour=13, minute=0) and ds.session_end(at.replace(hour=13)).hour == 21
    side = lambda d1, h4: ds.trend_side({"d1_trend": {"label": d1}, "h4_trend": {"label": h4}})  # noqa: E731
    assert (side("up", "mixed"), side("mixed", "down"), side("up", "down"), side("mixed", "mixed")) == (1, -1, 0, 0)

    def bar(h, m, close):
        return {"time": datetime(2026, 12, 28, h, m, tzinfo=UTC).timestamp(), "close": close}

    # server 09:30 to 15:00: the bar before the run and the one closing after the session do not count
    bars = [bar(9, 15, 1.0), bar(9, 30, 2.0), bar(14, 45, 3.0), bar(15, 0, 9.0)]
    assert ds.session_close(bars, at, ds.session_end(at)) == 3.0
    assert ds.session_close(bars[:1], at, ds.session_end(at)) is None   # market shut

    def doc(at, **regimes):
        s = {"price": 2.0, "atr14_h4": 0.5, "d1_trend": {"label": "down"}, "h4_trend": {"label": "mixed"}}
        return {"at": at.isoformat(), "model": "m", "regimes": {k: {"regime": v} for k, v in regimes.items()},
                "context": {"symbols": {**{k: s for k in regimes}, "US500.cash": {"error": "x"}}}}

    db, asked = _Db(), []
    db[ds.RUNS].docs = [
        doc(datetime(2026, 12, 23, 7, 30, tzinfo=UTC), EURUSD="BEAR"),                      # before the rule
        {**doc(at, XAUUSD="BULL"), "model": None, "context": None},                         # technical failure
        doc(at + timedelta(minutes=10), **{"XAUUSD": "BULL", "EURUSD": "NO_TRADE", "US500.cash": "BULL"}),
        doc(at.replace(hour=11, minute=30), XAUUSD="BULL"),                                 # too late in its session
        doc(at.replace(hour=13), XAUUSD="BULL")]                                            # session not over

    async def bridge(session, symbol, tf, count):
        asked.append((symbol, tf))
        return bars

    monkeypatch.setattr(context_builder, "_bars", bridge)
    asyncio.run(ds.score_pending(db, at.replace(hour=13, minute=1)))
    old, failed, scored, late, not_over = db[ds.RUNS].docs
    assert "direction" not in old and "direction" not in not_over and failed["direction"] == late["direction"] == {}
    assert scored["direction"] == {"XAUUSD": {"llm": 1, "trend": -1, "move_atr": 2.0},
                                   "EURUSD": {"llm": 0, "trend": -1, "move_atr": 2.0}}
    assert asked == [("XAUUSD", 15), ("EURUSD", 15)]
    text = asyncio.run(ds.report(db, "m"))
    assert "LLM 100% right on 1 calls (+2.00 H4 ATR each)" in text and "trend 0% right on 2 calls" in text
    assert text.endswith("1/780 calls, no verdict yet")
    t = lambda right: {"calls": ds.TARGET, "right": right, "move_atr": 0.0}  # noqa: E731
    assert [ds.verdict(t(a), t(b)) for a, b in ((0.56, 0.54), (0.56, 0.57), (0.54, 0.50))] == ["KEEP", "DROP", "DROP"]


def test_the_direction_score_goes_to_telegram_and_its_failure_costs_no_run(monkeypatch):
    from ai_pilot import direction_score as ds
    start = datetime(2026, 12, 21, 7, 30, tzinfo=UTC)
    seen, sent, db = scheduled(monkeypatch, start, [[]])
    assert "🎯 Direction since" in sent[0]

    async def broken(db, now):
        raise RuntimeError("bridge")

    monkeypatch.setattr(ds, "score_pending", broken)
    seen, sent, db = scheduled(monkeypatch, start, [[]])
    assert len(seen) == 1 and len(db[ra.RUNS].docs) == 1 and "🎯" not in sent[0] and "📒 Pilot" in sent[0]


def test_ollama_client_loads_then_asks_for_the_schema(monkeypatch):
    from aiohttp import web
    from config.settings import get_settings
    seen, replies = [], ['{"XAUUSD": {"regime": "BULL"}}', "[1]", "no json", "{}"]

    async def chat(request):
        seen.append(await request.json())
        tokens = 8000 if len(replies) == 1 else 2200   # the last answer fills the context window
        return web.json_response({"model": "qwen3:8b", "message": {"content": replies.pop(0) if seen[-1]["messages"] else ""},
                                  "prompt_eval_count": tokens, "eval_count": 200})

    async def main():
        app = web.Application()
        app.router.add_post("/api/chat", chat)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        monkeypatch.setattr(get_settings(), "ai_pilot_ollama_url", f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}")
        monkeypatch.setattr(get_settings(), "ai_pilot_ollama_model", "qwen3:8b")
        msgs = [{"role": "user", "content": "x"}]
        try:
            assert await llm_client.chat_json(msgs, {"type": "object"}) == ({"XAUUSD": {"regime": "BULL"}}, "qwen3:8b")
            for _ in range(3):   # not an object, not JSON, context full
                try:
                    await llm_client.chat_json(msgs, {"type": "object"})
                    raise AssertionError("no LLMError")
                except llm_client.LLMError:
                    pass
        finally:
            await runner.cleanup()

    asyncio.run(main())
    assert seen[0] == {"model": "qwen3:8b", "messages": [], "keep_alive": "2m", "options": seen[1]["options"]}
    assert seen[1] == {"model": "qwen3:8b", "messages": [{"role": "user", "content": "x"}], "format": {"type": "object"},
                       "think": True, "stream": False, "keep_alive": "2m", "options": {"temperature": 0, "num_ctx": 8192}}

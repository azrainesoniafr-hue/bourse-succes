"""ai_pilot: the paper gate (same cases as Rust's paper::tests::ai_regime_gate_as_python), the strict reading of the
LLM's JSON, the schedule, a whole run on a fake database with the LLM down then answering, and the Ollama client
against a fake Ollama."""
import asyncio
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
    regimes, model, errors, _, passes = asyncio.run(ra.decide(NOW))
    assert errors == ["LLM: timeout"] and len(passes) == 1
    assert all(r == ra.no_trade("LLM unavailable") for r in regimes.values())

def test_schedule():
    assert ra.next_run(NOW) == datetime(2026, 12, 21, 13, 0, tzinfo=UTC)
    assert ra.valid_until(datetime(2026, 12, 21, 7, 30, tzinfo=UTC)) == datetime(2026, 12, 21, 13, 15, tzinfo=UTC)
    assert ra.valid_until(datetime(2026, 12, 21, 13, 0, tzinfo=UTC)) == datetime(2026, 12, 22, 7, 45, tzinfo=UTC)
    friday = datetime(2026, 12, 25, 13, 0, tzinfo=UTC)
    assert ra.next_run(friday) == datetime(2026, 12, 28, 7, 30, tzinfo=UTC)
    assert ra.valid_until(friday) == datetime(2026, 12, 26, 7, 45, tzinfo=UTC)   # not over the weekend



def test_scheduler_never_runs_before_the_hour(monkeypatch):
    clock, seen = [datetime(2026, 12, 21, 7, 0, tzinfo=UTC)], []

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0]

    async def early_sleep(s):   # wakes a second early, as on 2026-12-21
        clock[0] += timedelta(seconds=s - 1 if s > 1 else s)

    async def run(db, **k):
        seen.append(clock[0])
        if len(seen) == 3:
            raise asyncio.CancelledError

    monkeypatch.setattr(ra, "datetime", Clock)
    monkeypatch.setattr(ra.asyncio, "sleep", early_sleep)
    monkeypatch.setattr(ra, "run", run)
    try:
        asyncio.run(ra.scheduler_loop(_Db()))
    except asyncio.CancelledError:
        pass
    assert seen[1:] == [datetime(2026, 12, 21, 7, 30, tzinfo=UTC), datetime(2026, 12, 21, 13, 0, tzinfo=UTC)]

def test_structure_reads_closed_bars():
    bars = [{"open": 100 + i, "high": 101 + i, "low": 99 + i, "close": 100.5 + i} for i in range(60)]
    s = context_builder.structure(bars, bars)
    assert s["price"] == 159.5 and s["high_5d"] == 159 and s["low_20d"] == 138   # the forming bar is the price only
    assert s["d1_trend"]["label"] == "up" and s["atr14_h4"] == 2.0


class _Col:
    def __init__(self, docs=None):
        self.docs = list(docs or [])

    def _ok(self, d, q):
        return all(d.get(k) == v for k, v in q.items() if not isinstance(v, dict))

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
    assert ra.gate(pilot, "US500.cash", "BUY", NOW)[0] == "Rejected: AI regime NO_TRADE on US500.cash, no new entry"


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
    assert seen[0] == {"model": "qwen3:8b", "messages": [], "keep_alive": "2m"}
    assert seen[1] == {"model": "qwen3:8b", "messages": [{"role": "user", "content": "x"}], "format": {"type": "object"},
                       "think": True, "stream": False, "keep_alive": "2m", "options": {"temperature": 0, "num_ctx": 8192}}

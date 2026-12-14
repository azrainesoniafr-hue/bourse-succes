"""The daily check (backend/trading/daily_check.py) run by the backend's own Python on a read-only export, recorded as
a tape for the Rust port (rust/src/daily_check.rs, bin daily_check).

    python py_daily.py run <dump.json> <out dir>      in the isolated backend container (see py_live.py)

dump.json is daily_dump.js. A fake database serves it to the real `daily_check.run`, with Mongo's filters, projections
and sorts, as the database held it at each check time (documents stamped later are hidden; paper trades are not, the
balance rebuild needs every trade of an account). Each case is a check time and a variant: the MT5 bridge up, down or
disconnected, the MT5 deals of each live order made up (closed at the stop or the target, partly closed, closed by an
opposite position, unreadable), the lab and validation states, the previous check, Telegram on, off or failing, and
mutations of the data (paper twins or logs removed, accounts stopped, orders with quotes) for the branches the real
data never reaches.

Every edge answer is written on the tape in the order Python asked for it (Mongo reads and writes, HTTP, the lab and
validation progress), then the stored document and the Telegram summary. Rust replays the tape: it must ask the same
things in the same order and write the same document. One block is unordered: _paper_lots reads each account's
history in the order of a Python set, which depends on the string hash seed; those reads are marked "unordered".
"""
import asyncio
import copy
import hashlib
import json
import math
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, "/app")

MISSING = object()
# hidden after the check time: documents stamped later did not exist then
TIME_FIELDS = {"daily_checks": "at", "strategy_validations": "validated_at", "paper_signal_logs": "timestamp",
               "signal_logs": "timestamp", "executed_trades": "timestamp", "paper_positions": "opened_at",
               "paper_signal_outcomes": "closed_at"}


def plain(v):
    """mongosh's relaxed extended JSON back to what Motor returns."""
    if isinstance(v, dict):
        if "$numberDouble" in v:
            return float(v["$numberDouble"])
        if "$numberLong" in v or "$numberInt" in v:
            return int(v.get("$numberLong", v.get("$numberInt")))
        if "$oid" in v:
            return v["$oid"]
        assert not any(k.startswith("$") for k in v), v
        return {k: plain(x) for k, x in v.items()}
    if isinstance(v, list):
        return [plain(x) for x in v]
    return v


def when(value):
    try:
        t = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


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
                elif op == "$nin":
                    ok = (None if v is MISSING else v) not in arg
                elif op == "$in":
                    ok = (None if v is MISSING else v) in arg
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
    out = {}
    for k in inc:
        v = get_path(doc, k)
        if v is MISSING:
            continue
        parts, cur = k.split("."), out
        for p in parts[:-1]:
            cur = cur.setdefault(p, {})
        cur[parts[-1]] = copy.deepcopy(v)
    if fields.get("_id", 1) and "_id" in doc:
        out["_id"] = doc["_id"]
    return out


def sort_docs(docs, spec):
    for key, direction in reversed(spec or []):
        docs = sorted(docs, key=lambda d: (bracket(get_path(d, key)),
                                           get_path(d, key) if bracket(get_path(d, key)) in (1, 2) else 0),
                      reverse=direction < 0)
    return docs


class Recorder:
    def __init__(self):
        self.events = []
        self.unordered = False

    def call(self, fn, args, res):
        e = {"k": "call", "fn": fn, "args": args, "res": res}
        if self.unordered:
            e["unordered"] = True
        self.events.append(e)
        return copy.deepcopy(res)


REC = Recorder()
WORLD = None


class Cursor:
    def __init__(self, coll, query, fields):
        self.coll, self.query, self.fields, self.spec = coll, query, fields, None

    def sort(self, key, direction=1):
        self.spec = [(key, direction)]
        return self

    async def to_list(self, length=None):
        docs = WORLD.query(self.coll, self.query, self.fields, self.spec)
        unordered = self.coll == "paper_trades" and set(self.query) == {"account_id"}
        REC.unordered = unordered
        res = REC.call("find", {"c": self.coll, "q": self.query, "f": self.fields,
                                "sort": [list(s) for s in self.spec] if self.spec else None}, docs)
        REC.unordered = False
        return res


class Collection:
    def __init__(self, name):
        self.name = name

    def find(self, query, fields=None):
        return Cursor(self.name, query, fields)

    async def find_one(self, query, fields=None, sort=None):
        docs = WORLD.query(self.name, query, fields, sort)
        return REC.call("find_one", {"c": self.name, "q": query, "f": fields,
                                     "sort": [list(s) for s in sort] if sort else None}, docs[0] if docs else None)

    async def insert_one(self, doc):
        REC.call("insert_one", {"c": self.name, "doc": json.loads(json.dumps(doc))}, None)


class FakeDB:
    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return Collection(name)

    def __getitem__(self, name):
        return Collection(name)


class FakeResponse:
    def __init__(self, answer):
        self.answer, self.status = answer, answer["status"]

    async def json(self):
        return copy.deepcopy(self.answer.get("json"))

    async def text(self):
        return self.answer.get("text", "")

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class FakeSession:
    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def get(self, url, **kwargs):
        return self._ask("GET", url, None)

    def post(self, url, json=None, **kwargs):
        return self._ask("POST", url, json)

    def _ask(self, method, url, body):
        import aiohttp
        from config.settings import get_settings
        s = get_settings()
        bridge, telegram = s.bridge_url.rstrip("/"), s.telegram_api_base
        path = ("bridge" + url[len(bridge):]) if url.startswith(bridge) else ("telegram" + url[len(telegram):])
        answer = REC.call("http", {"method": method, "path": path, "json": body}, WORLD.http(method, path, body))
        if "raise" in answer:
            raise aiohttp.ClientError(answer["raise"])
        return FakeResponse(answer)


def h(*parts) -> int:
    return int(hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:12], 16)


def server_seconds(t: datetime) -> int:
    from config.ftmo_rules import server_time
    return int((server_time(t) - datetime(1970, 1, 1)).total_seconds())


class World:
    """One case: the data as the database held it at the check time, and the edges' answers."""

    def __init__(self, data, now, case):
        self.now, self.case = now, case
        self.data = data

    def query(self, coll, query, fields, sort):
        docs = self.data.get(coll, [])
        field = None if coll in self.data.get("_no_travel", ()) else TIME_FIELDS.get(coll)
        if field:
            docs = [d for d in docs if not (isinstance(d.get(field), str) and when(d[field]) and when(d[field]) > self.now)]
        docs = [d for d in docs if matches(d, query)]
        return [project(d, fields) for d in sort_docs(docs, sort)]

    def http(self, method, path, body):
        c = self.case
        if path == "bridge/health":
            return c["bridge"]
        if path == "bridge/mt5/history_deals":
            return self.deals(body["position_ticket"])
        if path == "telegram/sendMessage":
            return c["telegram"]
        raise AssertionError(path)

    def deals(self, ticket):
        """MT5 deals of a live order, made up from the order: kinds by a hash of the ticket and the case."""
        order = next(o for o in self.data["executed_trades"] if o.get("ticket") == ticket)
        kind = h(ticket, self.case["name"]) % 10
        if kind == 0:
            return {"status": 500, "text": "bridge error"}
        if kind == 1:
            return {"raise": "ClientConnectorError"}
        if kind == 2:
            return {"status": 200, "json": {"deals": []}}
        if kind == 3:
            return {"status": 200, "json": {"error": "no deals key"}}
        rnd = random.Random(h(ticket, self.case["name"], "deals"))
        buy = str(order.get("action", "")).upper() == "BUY"
        stop = float(order.get("stop_loss") or 0.0)
        entry = float(order.get("price") or 0.0) or stop * (1.001 if buy else 0.999)
        dist = abs(entry - stop) or entry * 0.001
        vol = float(order.get("volume") or 0.1)
        risk = rnd.choice([30.0, 60.0, 95.0, 105.0, 112.0, 150.0, 240.0, 3.0])   # $ at the stop, some over 110
        per_unit = risk / dist
        opened = when(order["timestamp"]) + timedelta(seconds=rnd.randint(0, 5))
        closed = opened + timedelta(minutes=rnd.choice([20, 240, 900, 1700, 3000]))
        sign = 1.0 if buy else -1.0
        exit_ = entry + sign * dist * rnd.choice([-1.0, 1.5, 2.0, -0.4, 0.7])
        def deal(entry_flag, price, volume, at, reason=3):
            gross = 0.0 if entry_flag == 0 else per_unit * (price - entry) * sign * volume / vol
            return {"ticket": rnd.randint(1, 10**9), "position_id": ticket, "entry": entry_flag, "price": price,
                    "volume": volume, "time": server_seconds(at), "profit": round(gross, 2),
                    "swap": round(-rnd.random() * 3, 2) if entry_flag else 0.0,
                    "commission": round(-vol * 2.5, 2), "reason": reason}
        ins = [deal(0, entry, vol, opened)]
        if kind == 4:   # partly closed: still open
            return {"status": 200, "json": {"deals": ins + [deal(1, exit_, round(vol / 2, 2), closed, 0)]}}
        if kind == 5:   # closed in two parts
            half = round(vol / 2, 2)
            return {"status": 200, "json": {"deals": ins + [deal(1, exit_, half, closed - timedelta(minutes=10), 5),
                                                             deal(1, exit_ + sign * dist * 0.3, vol - half, closed, 4)]}}
        if kind == 6:   # closed by an opposite position
            return {"status": 200, "json": {"deals": ins + [deal(3, exit_, vol, closed, 7)]}}
        if kind == 7:   # closed at entry
            return {"status": 200, "json": {"deals": ins + [deal(1, entry, vol, closed, 0)]}}
        return {"status": 200, "json": {"deals": ins + [deal(1, exit_, vol, closed, rnd.choice([4, 5, 0, 1, 99]))]}}


# ── cases ──────────────────────────────────────────────────────────────────────────────────────────────────────────

BRIDGES = [
    {"status": 200, "json": {"status": "ok", "mt5_connected": True, "mt5_terminal": True}},
    {"raise": "ClientConnectorError"},
    {"status": 200, "json": {"status": "ok", "mt5_connected": True}},
    {"status": 503, "text": "down"},
    {"status": 200, "json": {"status": "ok", "mt5_connected": False}},
    {"status": 200, "json": {"status": "ok", "mt5_connected": True, "mt5_terminal": False}},
    {"status": 200, "json": {}},
]
LABS = [
    {"running": False},
    {"running": True, "kind": "tune", "done": 3, "total": 27, "simulations_total": 4224,
     "errors": ["ORB_LONDON_OPEN EURUSD: Timeout after 600s", "TJR US100.cash: ValueError('x')"]},
    {"running": True, "kind": "sheet", "errors": None},
    {"running": False, "kind": "tune", "simulations_total": 5000, "errors": ["e" * 120, "TJR US100.cash: ValueError('x')", "a", "b", "c"]},
    {"running": True, "kind": "tune", "done": 0, "total": 0, "simulations_total": None},
    {},
]
TELEGRAMS = [
    (True, True, {"status": 200, "json": {"ok": True}}),
    (False, True, None),
    (True, False, None),
    (True, True, {"status": 400, "text": "Bad Request: can't parse entities"}),
    (True, True, {"raise": "ServerTimeoutError"}),
]


def variants(nows, orders):
    """(name, now, mutation) of every case: each check time as stored, then mutations on the days with live orders."""
    out = [(f"real {n}", n, None) for n in nows]
    firsts = {}
    for o in orders:   # the first live order of each day
        t = when(o["timestamp"])
        firsts[t.date()] = min(firsts.get(t.date(), t), t)
    order_days = sorted(firsts.values())
    for k, t in enumerate(order_days):
        now = (t + timedelta(hours=2, minutes=17, microseconds=313)).isoformat()
        for m in ("drop_paper_twins", "drop_paper_logs", "stop_accounts", "no_followers", "quotes", "live_holds"):
            if (k + len(m)) % 2 == 0 or m in ("drop_paper_twins", "quotes", "live_holds"):
                out.append((f"{m} {now}", now, m))
    for day in ("07", "09", "11"):   # every stored validation seen: drift flagged, against the stored previous check
        now = f"2026-12-{day}T21:30:00.000417+00:00"
        out.append((f"all_validations {now}", now, "all_validations"))
    out.append(("validation_errors 2026-12-14T17:00:00.5+00:00", "2026-12-14T17:00:00.5+00:00", "validation_errors"))
    out.append(("no_validations 2026-12-05T21:30:00.000417+00:00", "2026-12-05T21:30:00.000417+00:00", "no_validations"))
    out.append(("offset_times 2026-12-04T16:00:00.1+00:00", "2026-12-04T16:00:00.1+00:00", "offset_times"))
    return out


def mutate(data, m, now):
    if m is None:
        return data
    data = copy.deepcopy(data)
    if m == "drop_paper_twins":
        data["paper_trades"] = [t for i, t in enumerate(data["paper_trades"]) if i % 2 == 0]
    elif m == "drop_paper_logs":
        data["paper_signal_logs"] = [l for i, l in enumerate(data["paper_signal_logs"]) if i % 3 != 0]
        data["signal_logs"] = [l for i, l in enumerate(data["signal_logs"]) if i % 4 != 0]
    elif m == "stop_accounts":
        for i, a in enumerate(data["paper_accounts"]):   # every third, and every follower of a live order
            if i % 3 == 0 or a.get("assignments") or a.get("strategy") in ("JUAN_SWING_FIB", "ASIAN_RANGE_BREAKOUT"):
                a["is_running"] = False
    elif m == "no_followers":
        data["paper_accounts"] = [a for a in data["paper_accounts"] if a.get("strategy") not in ("JUAN_SWING_FIB",)]
        for a in data["paper_accounts"]:
            if a.get("assignments"):
                a["assignments"] = {k: v for k, v in a["assignments"].items() if v != "SMC_ICT_BEST"}
    elif m == "quotes":   # orders with a quote and a fill, several a symbol, as since 2026-12-06
        extra = []
        for o in data["executed_trades"]:
            for j in range(8):
                c = copy.deepcopy(o)
                rnd = random.Random(h(o["ticket"], j))
                stop = float(c.get("stop_loss") or 1.0)
                c["ticket"] = o["ticket"] * 10 + j
                c["timestamp"] = (when(o["timestamp"]) - timedelta(hours=6 * j)).isoformat()
                c["quote_price"] = stop * (1 + rnd.choice([-1, 1]) * 0.002)
                c["fill_price"] = c["quote_price"] * (1 + rnd.uniform(-0.0004, 0.0006)) if j != 3 else 0
                c["spread_at_send"] = abs(c["quote_price"]) * rnd.uniform(0.00001, 0.0004)
                if j == 2:
                    c["stop_loss"] = c["fill_price"]
                extra.append(c)
        data["executed_trades"] += extra
    elif m == "live_holds":   # live answered HOLD where it had refused a signal: a paper trade without an explanation
        refused = [l for l in data["signal_logs"] if l.get("signal") in ("BUY", "SELL") and not l.get("signal_executed")]
        for l in refused:
            l["signal"] = "HOLD"
    elif m == "all_validations":
        data["_no_travel"] = ["strategy_validations"]
    elif m == "validation_errors":   # tests of last night's run failed, some with long errors
        for i, v in enumerate(sorted(data["strategy_validations"], key=lambda v: v.get("validated_at", ""))[-7:]):
            v["error"] = ["Timeout after 1200s", "x" * 90, "ValueError('no bars') " * 4, "", None, "KeyError('close')", "e"][i]
    elif m == "no_validations":
        data["strategy_validations"] = []
    elif m == "offset_times":   # stored times with another offset, a Z, or naive
        for i, l in enumerate(data["signal_logs"]):
            t = when(l["timestamp"])
            if i % 3 == 0:
                l["timestamp"] = t.astimezone(timezone(timedelta(hours=1))).isoformat()
            elif i % 3 == 1:
                l["timestamp"] = t.replace(tzinfo=None).isoformat()
            else:
                l["timestamp"] = t.isoformat().replace("+00:00", "Z")
    else:
        raise AssertionError(m)
    return data


def case_edges(k, name, data, now):
    notify, enabled, telegram = TELEGRAMS[k % len(TELEGRAMS)]
    settings = [d for d in data["user_settings"]]
    live_run = next((d for d in settings if d["key"] == "live_run"), None)
    lab_run = next((d for d in settings if d["key"] == "lab_run"), None)
    users = []
    lr = k % 4
    if lr == 0 and live_run:
        users.append(live_run)
    elif lr == 1:
        users.append({"key": "live_run", "value": {"running": True, "at": (now - timedelta(hours=30)).isoformat()}})
    elif lr == 2:
        users.append({"key": "live_run", "value": {"running": True, "at": (now - timedelta(hours=5, minutes=3)).isoformat()}})
    if k % 3 != 0 and lab_run:
        users.append(lab_run)
    if k % 5 == 2:
        users.append({"key": "validation_run", "value": {"started_at": "x"}})
    lab = LABS[k % len(LABS)]
    prev_kind = k % 4
    daily = [d for d in data["daily_checks"] if when(d["at"]) <= now]
    if prev_kind == 1:   # the tuning saved nothing since, drift statuses changed, some lab errors seen
        daily = [{"at": (now - timedelta(days=1)).isoformat(),
                  "runs": {"lab_running": True, "lab_simulations": lab.get("simulations_total"),
                           "lab_errors": ["TJR US100.cash: ValueError('x')", "a"]},
                  "drift": {"JUAN_SWING_FIB": {"status": "better", "z": 2.5}, "RSI": {"status": "worse", "z": -2.1}}}]
    elif prev_kind == 2:
        daily = []
    return {"name": name, "notify": notify, "telegram_enabled": enabled, "telegram": telegram,
            "bridge": BRIDGES[k % len(BRIDGES)], "lab": lab, "validation": {"running": k % 6 == 4},
            "user_settings": users, "daily_checks": daily}


async def run_case(daily_check, data, name, now_iso, k):
    global WORLD
    from config.settings import get_settings
    now = when(now_iso)
    edges = case_edges(k, name, data, now)
    data = dict(data, user_settings=edges["user_settings"], daily_checks=edges["daily_checks"])
    WORLD = World(data, now, edges)
    s = get_settings()
    object.__setattr__(s, "telegram_chat_id", "0" if edges["telegram_enabled"] else "")   # enabled: token and chat
    REC.events.append({"k": "case", "name": name, "now": now_iso, "notify": edges["notify"],
                       "telegram_enabled": edges["telegram_enabled"]})
    daily_check._NOW = now
    doc = await daily_check.run(FakeDB(), notify=edges["notify"])
    REC.events.append({"k": "doc", "doc": json.loads(json.dumps(doc)), "summary": daily_check.summary(doc)})
    return doc


def main(dump: Path, out: Path) -> None:
    import aiohttp
    import strategies.implementations  # noqa: F401  registers the strategies, as server.py does
    from config.settings import get_settings
    from strategy_lab import job
    from strategy_validation import forward_test as fwd
    from strategy_validation.validation_engine import ValidationEngine
    from trading import daily_check

    raw = plain(json.loads(dump.read_text(encoding="utf-8")))
    nows = raw.pop("nows")
    s = get_settings()
    for key, value in (("telegram_bot_token", "0"), ("telegram_chat_id", "0"),   # no real token on the tape
                       ("bridge_url", "http://bridge.invalid:5000")):
        object.__setattr__(s, key, value)
    aiohttp.ClientSession = FakeSession

    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return daily_check._NOW.astimezone(tz) if tz else daily_check._NOW.replace(tzinfo=None)

    daily_check.datetime = Frozen
    real_forward = fwd.forward_report
    fwd.forward_report = lambda db, now=None: real_forward(db, now=now or daily_check._NOW)
    ValidationEngine.get_progress = staticmethod(lambda: REC.call("validation_progress", {}, WORLD.case["validation"]))
    job.progress = lambda: REC.call("lab_progress", {}, WORLD.case["lab"])

    names = sorted({a.get("strategy", "") for a in raw["paper_accounts"]} | {t.get("strategy", "") for t in raw["paper_trades"]})
    header = {"ftmo_initial_capital": s.ftmo_initial_capital, "telegram_chat_id": "0",
              "frozen": fwd.load_manifest(), "fingerprints": {n: fwd.strategy_fingerprint(n) for n in names}}
    out.mkdir(parents=True, exist_ok=True)
    parts = []
    cases = variants(nows, raw["executed_trades"])
    if len(sys.argv) > 4:   # a few cases only: python py_daily.py run <dump> <out> <first> <last>
        cases = cases[int(sys.argv[4]):int(sys.argv[5])]
    for k, (name, now_iso, m) in enumerate(cases):
        data = mutate(raw, m, when(now_iso))
        REC.events = []
        doc = asyncio.run(run_case(daily_check, data, name, now_iso, k))
        part = f"case_{k:03d}.json"
        (out / part).write_text(json.dumps(REC.events, allow_nan=False), encoding="utf-8")
        parts.append(part)
        print(f"{k:3d} {name}: {len(REC.events)} events, {len(doc['alerts'])} alerts, {len(doc['info'])} info, "
              f"twins {doc['twins']['matched']}/{len(doc['twins']['explained'])}/{len(doc['twins']['unexplained'])}, "
              f"lots {doc['lots']['checked']}/{len(doc['lots']['over'])}", flush=True)
    (out / "tape.json").write_text(json.dumps({"parts": parts, "header": header}), encoding="utf-8")


if __name__ == "__main__":
    assert sys.argv[1] == "run"
    main(Path(sys.argv[2]), Path(sys.argv[3]))

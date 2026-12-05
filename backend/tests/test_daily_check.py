"""trading/daily_check.py: live and paper twins explained from the logs, the risk each closed trade took at its stop,
silences of live, and one whole run on a fake database."""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from trading import daily_check as dc

UTC = timezone.utc
SINCE = datetime(2026, 12, 3, 21, 30, tzinfo=UTC)   # a Thursday evening: the next 24 h are open market
JUAN = {"account_id": "PAPER_JUAN", "strategy": "JUAN", "symbols": ["EURUSD", "GBPJPY"], "is_running": True}
BEST = {"account_id": "PAPER_BEST_PER_SYMBOL", "strategy": "BEST_PER_SYMBOL", "assignments": {"EURUSD": "JUAN"},
        "is_running": True}


def at(hours, minutes=0):
    return (SINCE + timedelta(hours=hours, minutes=minutes)).isoformat()


def live_order(symbol="EURUSD", side="BUY", when=at(17)):
    return {"ticket": 1, "strategy": "JUAN", "symbol": symbol, "action": side, "timestamp": when}


def test_a_live_order_with_its_paper_twins_is_matched():
    paper = [{"account_id": a, "strategy": "JUAN", "symbol": "EURUSD", "action": "BUY", "opened_at": at(17, 1)}
             for a in ("PAPER_JUAN", "PAPER_BEST_PER_SYMBOL")]
    out = dc.twin_report([live_order()], [], paper, [], [JUAN, BEST], SINCE)
    assert out == {"matched": 2, "explained": [], "unexplained": []}


def test_a_missing_twin_is_explained_by_the_refusal_or_flagged_when_the_other_side_saw_hold():
    paper_logs = [
        {"account_id": "PAPER_JUAN", "symbol": "EURUSD", "signal": "BUY", "executed": False,
         "reason": "Rejected: max positions", "timestamp": at(17, 0)},
        {"account_id": "PAPER_BEST_PER_SYMBOL", "symbol": "EURUSD", "signal": "HOLD", "executed": False,
         "reason": "JUAN: no M15 BOS", "timestamp": at(16, 59)},
    ]
    out = dc.twin_report([live_order()], [], [], paper_logs, [JUAN, BEST], SINCE)
    assert out["matched"] == 0 and len(out["explained"]) == 1 and "max positions" in out["explained"][0]
    assert len(out["unexplained"]) == 1 and "PAPER_BEST_PER_SYMBOL saw HOLD (JUAN: no M15 BOS)" in out["unexplained"][0]

    stopped = dc.twin_report([live_order("GBPJPY")], [], [], [], [dict(JUAN, is_running=False)], SINCE)
    assert stopped["explained"] == ["live BUY GBPJPY JUAN 04/12 14:30: its paper account is stopped or paused"]


def test_a_paper_trade_is_held_against_live_only_when_live_analysed_the_pair():
    paper = [{"account_id": "PAPER_JUAN", "strategy": "JUAN", "symbol": s, "action": "SELL", "opened_at": at(h)}
             for s, h in (("EURUSD", 3), ("GBPJPY", 5), ("EURUSD", 9))]
    paper.append(dict(paper[0], account_id="PAPER_BEST_PER_SYMBOL"))   # the same signal twice: counted once
    live_logs = [
        {"strategy_name": "JUAN", "symbol": "EURUSD", "signal": "HOLD", "signal_executed": False,
         "reason": "off-hours", "timestamp": at(3, 5)},
        {"strategy_name": "JUAN", "symbol": "GBPJPY", "signal": "SELL", "signal_executed": False,
         "reason": "High correlation with AUDJPY (0.83)", "timestamp": at(5)},
    ]   # nothing near 9 h: live was not running then
    out = dc.twin_report([], live_logs, paper, [], [JUAN, BEST], SINCE)
    assert out["unexplained"] == ["paper SELL EURUSD JUAN 04/12 00:30: live saw HOLD (off-hours)"]
    assert out["explained"] == ["paper SELL GBPJPY JUAN 04/12 02:30, live: High correlation with AUDJPY (0.83)"]


def test_risk_at_the_stop_against_the_rule():
    # EURUSD 1 lot: 10 $ a pip. 20-pip stop = 200 $ + 7 $ commission, on a 10 000 $ account allowed 100 $
    over = {"label": "x", "entry": 1.1000, "exit": 1.1010, "stop": 1.0980, "gross": 100.0, "commission": -7.0,
            "limit": dc.risk_limit(1.0, 10_000, 10_000)}
    fine = dict(over, gross=45.0)     # 0.45 lot: 90 $ + 7 $
    tiny = dict(over, gross=0.4)      # a P&L of cents cannot tell its $ a pip
    out = dc.lot_report([over, fine, tiny])
    assert out["checked"] == 2 and out["not_measurable"] == 1
    assert out["over"] == ["x: 207 $ at its stop, the rule allows 100 $"]
    assert dc.risk_limit(1.0, 10_000, 9_800) == pytest.approx(49.0)     # drawdown: 0.5 % of the balance
    assert dc.risk_limit(2.0, 10_000, 12_000) == pytest.approx(100.0)   # 1 % cap, on the initial capital
    assert dc.risk_limit(1.0, 10_000, None) == pytest.approx(100.0)


def test_live_silences_alert_only_when_live_was_on():
    logs = [at(h, m) for h in range(0, 24) for m in (0, 15, 30, 45) if not 10 <= h < 14]   # 4 h without logs
    now = SINCE + timedelta(hours=24)
    alerts, info = dc.live_silences(logs, SINCE, now, {"running": True, "at": "2026-12-01T08:00:00+00:00"})
    assert alerts == ["live analysed nothing from 04/12 07:15 to 04/12 11:30 UTC (4.2 h of open market)"]
    alerts, info = dc.live_silences(logs, SINCE, now, {"running": False, "at": at(23, 50)})
    assert alerts == [] and len(info) == 1 and "may have been stopped" in info[0]
    weekend = datetime(2026, 12, 5, 21, 30, tzinfo=UTC)   # Saturday: forex closed, no silence to report
    assert dc.live_silences([], weekend - timedelta(hours=24), weekend, {"running": True, "at": None}) == ([], [])


class _Cursor:
    def __init__(self, docs):
        self.docs = docs

    async def to_list(self, length=None):
        return list(self.docs)


class _Collection:
    def __init__(self, docs=None):
        self.docs = list(docs or [])

    @staticmethod
    def _match(doc, query):
        for k, v in query.items():
            if isinstance(v, dict):
                if "$exists" in v and (k in doc) != v["$exists"]:
                    return False
                if "$gte" in v and not (k in doc and doc[k] >= v["$gte"]):
                    return False
                if "$lte" in v and not (k in doc and doc[k] <= v["$lte"]):
                    return False
                if "$nin" in v and doc.get(k) in v["$nin"]:
                    return False
            elif doc.get(k) != v:
                return False
        return True

    def find(self, query=None, projection=None):
        return _Cursor([d for d in self.docs if self._match(d, query or {})])

    async def find_one(self, query=None, projection=None, sort=None):
        docs = [d for d in self.docs if self._match(d, query or {})]
        if sort:
            key, direction = sort[0]
            docs.sort(key=lambda d: d.get(key, ""), reverse=direction < 0)
        return docs[0] if docs else None

    async def insert_one(self, doc):
        self.docs.append(doc)


class _Db:
    def __init__(self, **collections):
        self.c = {k: _Collection(v) for k, v in collections.items()}

    def __getitem__(self, name):
        return self.c.setdefault(name, _Collection())

    __getattr__ = __getitem__


def test_a_whole_run_stores_its_alerts_and_sends_the_summary(monkeypatch):
    from strategy_lab import job
    from strategy_validation.validation_engine import ValidationEngine

    now = datetime.now(UTC)
    iso = lambda d: (now - d).isoformat()
    db = _Db(
        paper_accounts=[dict(JUAN, initial_balance=10_000, balance=10_043.0, risk_pct=1.0)],
        executed_trades=[dict(live_order(when=iso(timedelta(hours=3))))],
        signal_logs=[],
        paper_trades=[{"account_id": "PAPER_JUAN", "strategy": "JUAN", "symbol": "EURUSD", "action": "SELL",
                       "volume": 1.0, "entry_price": 1.1, "exit_price": 1.099, "initial_stop": 1.102,
                       "gross_profit": 100.0, "commission": -7.0, "profit": 93.0,
                       "opened_at": iso(timedelta(hours=30)), "closed_at": iso(timedelta(hours=2))},
                      {"account_id": "PAPER_JUAN", "strategy": "JUAN", "symbol": "GBPJPY", "action": "BUY",
                       "profit": -50.0, "opened_at": iso(timedelta(hours=41)), "closed_at": iso(timedelta(hours=40))}],
        paper_positions=[],
        paper_signal_logs=[{"account_id": "PAPER_JUAN", "symbol": "EURUSD", "signal": "HOLD", "executed": False,
                            "reason": "no setup", "timestamp": iso(timedelta(hours=3))}],
        strategy_validations=[{"strategy_name": "RSI", "symbol": "EURUSD", "validated_at": iso(timedelta(hours=20)),
                               "error": "Timeout after 900s"}],
        user_settings=[{"key": "lab_run", "value": {"kind": "tune"}}],
    )
    sent = []

    async def telegram(text):
        sent.append(text)
        return True

    async def no_drift(db_, prev):
        return {"flagged": {}, "alerts": [], "info": []}

    async def no_bridge():
        return None

    monkeypatch.setattr(dc, "_telegram", telegram)
    monkeypatch.setattr(dc, "_drift", no_drift)
    monkeypatch.setattr(dc, "_bridge_health", no_bridge)
    monkeypatch.setattr(job, "progress", lambda: {"running": False, "errors": []})
    monkeypatch.setattr(ValidationEngine, "get_progress", classmethod(lambda cls: {"running": False}))
    doc = asyncio.run(dc.run(db))
    alerts = " | ".join(doc["alerts"])
    assert "twin: live BUY EURUSD JUAN" in alerts and "saw HOLD (no setup)" in alerts
    # 1 lot: 10 $ a pip x 20 pips + 7 $. The balance before it was 9 950 $ (the GBPJPY loss): 0.5 % = 49.75 $
    assert "lot: paper PAPER_JUAN SELL EURUSD 1.0 lot" in alerts and "207 $ at its stop, the rule allows 50 $" in alerts
    assert "RSI EURUSD: Timeout after 900s" in alerts and "strategy lab: a run was cut" in alerts
    assert "MT5 bridge unreachable" in alerts
    assert doc["notified"] and db["daily_checks"].docs[0]["at"] == doc["at"] and not dc.is_running()
    assert sent[0].startswith("🔎 <b>Daily check</b>") and "Lots: 1 checked, 1 over" in sent[0]

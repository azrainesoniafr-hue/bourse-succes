"""Paper engine core, Python against Rust (rust/src/paper.rs, rust/src/bin/paper_check.rs). Read-only.

1. Export the paper collections (read-only) into <dir>:
       for c in paper_trades paper_positions paper_accounts paper_signal_outcomes; do
         docker exec trading-bot-mongodb mongoexport --quiet -d msi_meta5_db -c $c --jsonArray > <dir>/$c.json; done
2. Cases and Python's answers, in an isolated copy of the backend image (docker run line in py_ref.py, <dir> as /scratch):
       python /scratch/py_paper.py cases /scratch [--research]
   writes cases.json and py.json. Every answer comes from the bot's own functions (paper_engine, paper_monitor,
   correlation_manager, ftmo_rules, the strategies' exits) on the real stored trades, accounts, positions and
   followed signals; the M1 bars are FTMO's (backtest-data/m1), the trades moved onto them in time and price.
   Pieces written inline in _check_signals, _replay_bars or _follow_signal (fill and cost refusals, sentiment lot,
   reward to risk, gap replay start, followed next bar and levels) are transcribed here: marked TRANSCRIBED.
3. rust/target/release/paper_check <dir>/cases.json backtest-data backend <dir>/rs.json
4. python research/rust_port/py_paper.py compare <dir>/py.json <dir>/rs.json   (exit 1 on any difference)
"""
import json
import sys
from pathlib import Path


def plain(v):
    if isinstance(v, dict):
        if set(v) == {"$oid"}:
            return v["$oid"]
        assert not any(k.startswith("$") for k in v), v
        return {k: plain(x) for k, x in v.items()}
    if isinstance(v, list):
        return [plain(x) for x in v]
    return v


def cases(out_dir, research):
    import asyncio
    import random
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace

    import pandas as pd
    sys.path.insert(0, "/app")
    import paper_trading.paper_engine as pe
    import paper_trading.paper_monitor as pm
    from paper_trading.paper_monitor import PaperPositionMonitor as PM
    from backtesting.engine import MAX_COST_SHARE_OF_STOP, MAX_SPREAD_SHARE_OF_STOP, cost_share_of_stop
    from config.ftmo_rules import pre_close_block, server_time
    from strategies.base_strategy import BaseStrategy, Signal, StrategySignal
    from strategies.implementations.ichimoku_xau_h1_strategy import exit_due as ichimoku_exit_due

    out = Path(out_dir)
    load = lambda name: plain(json.loads((out / f"{name}.json").read_text(encoding="utf-8")))  # noqa: E731
    trades, positions, accounts, followed = (load(c) for c in ("paper_trades", "paper_positions", "paper_accounts",
                                                                 "paper_signal_outcomes"))
    rng = random.Random(20261213)
    EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
    us = lambda dt: (dt - EPOCH) // timedelta(microseconds=1)  # noqa: E731
    at_us = lambda u: EPOCH + timedelta(microseconds=u)  # noqa: E731
    secs = lambda ts: int(pd.Timestamp(ts).value // 10**9)  # naive server-clock bar time  # noqa: E731
    run = asyncio.run
    mon = object.__new__(PM)

    class Frozen(datetime):
        NOW = None

        @classmethod
        def now(cls, tz=None):
            return cls.NOW

    def frozen(u):
        Frozen.NOW = at_us(u)
    pe.datetime = Frozen
    pm.datetime = Frozen

    async def no_telegram(*a, **k):
        return None
    pm._tg_send = no_telegram

    class Cursor:
        def __init__(self, docs):
            self.docs = list(docs)

        def sort(self, key, direction):
            self.docs = sorted(self.docs, key=lambda d: d.get(key), reverse=direction < 0)
            return self

        def skip(self, n):
            self.docs = self.docs[n:]
            return self

        def limit(self, n):
            self.docs = self.docs[:n]
            return self

        async def to_list(self, length=None):
            return [dict(d) for d in self.docs[:length]]

    match = lambda d, q: all(d.get(k) == v for k, v in (q or {}).items())  # noqa: E731

    class Col:
        def __init__(self, docs=()):
            self.docs = [dict(d) for d in docs]

        async def find_one(self, q, proj=None):
            return next((d for d in self.docs if match(d, q)), None)

        def find(self, q=None, proj=None):
            found = [d for d in self.docs if match(d, q)]
            if proj and proj.get("_id") == 0:
                found = [{k: v for k, v in d.items() if k != "_id"} for d in found]
            return Cursor(found)

        async def insert_one(self, doc):
            self.docs.append(dict(doc))

        async def update_one(self, q, update):
            d = next((d for d in self.docs if match(d, q)), None)
            if d is not None:
                d.update(update["$set"])

        async def delete_one(self, q):
            k = next((i for i, d in enumerate(self.docs) if match(d, q)), None)
            if k is not None:
                del self.docs[k]

    class DB(dict):
        def __missing__(self, key):
            self[key] = Col()
            return self[key]

    def db_of(**cols):
        db = DB()
        for k, v in cols.items():
            db[k] = Col(v)
        return db

    acc_by_id = {a["account_id"]: a for a in accounts}
    rates = [155.0, 151.37, 147.913]
    C, P = {}, {}   # cases and Python's answers, by section

    def add(section, case, answer):
        C.setdefault(section, []).append(case)
        P.setdefault(section, []).append(answer)

    # ── paper_engine ──────────────────────────────────────────────────────────────────────────────────────────────
    odd = ["us100.cash", "XAUUSD.x", "CADJPY", "EUR", "", "GBP JPY", "ETHUSD", "NAS100", "usdjpy", "XAGUSD"]
    for t in trades + [{**rng.choice(trades), "symbol": s} for s in odd for _ in range(5)]:
        rate = rng.choice(rates)
        pe._usdjpy_rate = rate
        action = rng.choice([t["action"], t["action"].lower()])
        case = {"symbol": t["symbol"], "entry": t["entry_price"], "exit": t["exit_price"], "action": action,
                "volume": t["volume"], "usdjpy": rate}
        add("pnl", case, [pe._calc_pips(case["entry"], case["exit"], action, t["symbol"]),
                          pe._calc_profit(case["entry"], case["exit"], action, t["volume"], t["symbol"]),
                          pe._pip_value_per_lot(t["symbol"], case["exit"]), list(pe._get_spec(t["symbol"]))])

    pe._init_ticket_counter = lambda db: asyncio.sleep(0)
    sig_keys = ["symbol", "action", "entry_price", "stop_loss", "take_profit", "volume", "strategy", "confidence",
                "signal_metadata", "signal_reasons"]
    for t in rng.sample(trades, 1500):
        signal = {k: t[k] for k in sig_keys if rng.random() > 0.08}
        if rng.random() < 0.2 and "action" in signal:
            signal["action"] = signal["action"].lower()
        account = dict(acc_by_id.get(t["account_id"]) or {"account_id": t["account_id"]})
        if rng.random() < 0.1:
            account.pop("balance", None)
        ticket, now = rng.randrange(900_000, 999_999), us(datetime.fromisoformat(t["opened_at"]))
        pe._next_ticket = lambda: ticket
        frozen(now)
        db = db_of(paper_accounts=[account])
        doc = run(pe.paper_engine.open_position(db, account["account_id"], signal))
        bal = db["paper_accounts"].docs[0].get("balance")
        add("open", {"account": account, "account_id": account["account_id"], "ticket": ticket, "signal": signal,
                     "now": now}, [doc, bal])

    close_keys = {"exit_price", "gross_profit", "swap", "profit", "pips", "result", "close_reason", "deal_reason",
                  "closed_at", "duration_secs"}
    reasons = ["SL", "TP", "manual", "TP_GAP", "sl_gap", "RULE_EXIT", "WEEKEND_GAP"]
    for k, t in enumerate(trades):
        pos = {key: v for key, v in t.items() if key not in close_keys}
        pos["_id"], pos["unrealized_pnl"], pos["current_price"] = f"p{k}", 1.5, t["exit_price"]
        pos["commission"] = round(t["commission"] / 2, 2) if rng.random() < 0.9 else 0
        r = rng.random()
        if r < 0.03:
            pos.pop("opened_at")
        elif r < 0.06:
            pos["opened_at"] = pos["opened_at"][:19]   # naive
        elif r < 0.08:
            pos["opened_at"] = "not a time"
        account = acc_by_id.get(t["account_id"]) or {"account_id": t["account_id"], "balance": 10_000.0}
        remaining = [{"account_id": t["account_id"], "ticket": 10 + j, "unrealized_pnl": rng.choice([0, 12.5, -3.21, 0.1])}
                     for j in range(rng.randrange(4))]
        reason = t["close_reason"] if rng.random() < 0.8 else rng.choice(reasons)
        rate = rng.choice(rates)
        pe._usdjpy_rate = rate
        closed = us(datetime.fromisoformat(t["closed_at"]))
        db = db_of(paper_positions=[pos] + remaining, paper_accounts=[account])
        doc = run(pe.paper_engine.close_position(db, t["ticket"], t["exit_price"], reason, 0.0, 0.0,
                                                 account_id_hint=t["account_id"], closed_at=at_us(closed)))
        acc = db["paper_accounts"].docs[0]
        add("close", {"pos": pos, "account": account, "remaining": remaining, "exit": t["exit_price"],
                      "reason": reason, "closed_at": closed, "usdjpy": rate}, [doc, acc["balance"], acc["equity"]])

    for t in positions + rng.sample(trades, 800):
        pos = {key: v for key, v in t.items() if key not in close_keys}
        rate = rng.choice(rates)
        pe._usdjpy_rate = rate
        opened = us(datetime.fromisoformat(pos["opened_at"]))
        now = opened + rng.randrange(0, 20 * 86_400 * 10**6)
        price = pos["entry_price"] * (1 + rng.uniform(-0.01, 0.01))
        frozen(now)
        db = db_of(paper_positions=[pos])
        run(pe.paper_engine.update_unrealized_pnl(db, pos["ticket"], price, account_id=pos["account_id"]))
        add("unrealized", {"pos": pos, "price": price, "now": now, "usdjpy": rate},
            db["paper_positions"].docs[0]["unrealized_pnl"])

    for a in accounts + [{k: v for k, v in a.items() if k not in ("balance", "initial_balance")} for a in accounts[3:6]]:
        mine = [p for p in positions if p["account_id"] == a["account_id"]]
        done = [t for t in trades if t["account_id"] == a["account_id"]]
        db = db_of(paper_accounts=[a], paper_positions=mine, paper_trades=done)
        frozen(0)
        stats = run(pe.paper_engine.get_account_stats(db, a["account_id"]))
        open_sorted = run(db["paper_positions"].find({"account_id": a["account_id"]}, {"_id": 0})
                          .sort("opened_at", -1).to_list(500))
        trades_sorted = run(db["paper_trades"].find({"account_id": a["account_id"]}, {"_id": 0})
                            .sort("closed_at", -1).skip(0).limit(10_000).to_list(10_000))
        add("stats", {"account": a, "open": open_sorted, "trades": trades_sorted}, stats)

    # ── M1 bars: FTMO's, one symbol at a time ─────────────────────────────────────────────────────────────────────
    def m1(symbol):
        f = f"/backtest-data/m1/{symbol.removesuffix('.cash')}_M1.csv.gz"
        df = pd.read_csv(f, float_precision="round_trip", dtype={"time": str})
        df.index = pd.to_datetime(df.pop("time"), format="%Y%m%d %H%M%S")
        return df[df.index >= "2024-01-01"][["open", "high", "low", "close"]]

    def window(symbol, df, i, n):
        n = max(0, min(n, len(df) - i))
        to = secs(df.index[i + n - 1]) + 60 if n else secs(df.index[i])
        return df.iloc[i:i + n], {"symbol": symbol, "from": secs(df.index[i]), "to": to}

    by_symbol = {}
    for t in trades:
        by_symbol.setdefault(t["symbol"], []).append(t)
    followed_by = {}
    for d in followed:
        followed_by.setdefault(d["symbol"], []).append(d)

    for symbol in sorted(by_symbol):
        df = m1(symbol)
        mine = by_symbol[symbol]
        pip = pe._pip_size(symbol)

        def rebase(t, base, scale):
            return lambda x: 0.0 if not x else base + (x - t["entry_price"]) * scale

        # replay_exit
        for _ in range(250):
            t = rng.choice(mine)
            i = rng.randrange(5_000, len(df) - 5_000)
            bars, ref = window(symbol, df, i, rng.choice([1, 5, 60, 400, 1500, 3000]))
            base, scale = float(df["close"].iat[i - 1]), rng.choice([0.3, 1.0, 1.0, 2.5])
            lv = rebase(t, base, scale)
            meta = {k: v for k, v in (t.get("signal_metadata") or {}).items() if k != "exit_server_time"}
            if rng.random() < 0.4 and len(bars):
                stamp = bars.index[rng.randrange(len(bars))] + pd.Timedelta(seconds=rng.choice([0, 0, 30]))
                meta["exit_server_time"] = stamp.isoformat()
            be = rng.choice([None, None, 0, 0.5, 1.0, 2])
            if be is not None:
                meta["breakeven_r"] = be
            pos = {"action": rng.choice([t["action"], t["action"].lower()]), "entry_price": base,
                   "stop_loss": lv(t["stop_loss"]) if rng.random() > 0.05 else 0.0,
                   "take_profit": lv(t["take_profit"]) if rng.random() > 0.05 else 0.0, "signal_metadata": meta}
            spread = rng.choice([0.0, 1.5 * pip, 4 * pip])
            hit = pm.replay_exit(pos, bars, spread)
            add("replay", {**ref, "pos": pos, "spread": spread},
                None if hit is None else [hit[0], float(hit[1]), secs(hit[2])])

        # excursions
        for _ in range(120):
            t = rng.choice(mine)
            i = rng.randrange(5_000, len(df) - 5_000)
            bars, ref = window(symbol, df, i, rng.choice([0, 1, 30, 600]))
            base, scale = float(df["close"].iat[i - 1]), rng.choice([0.5, 1.0])
            lv = rebase(t, base, scale)
            stop = lv(t.get("initial_stop") or t["stop_loss"])
            if not stop or stop == base:
                continue
            exit_price = lv(t["exit_price"]) or base
            action = rng.choice([t["action"], t["action"].lower()])
            add("excursions", {**ref, "action": action, "entry": base, "stop": stop, "exit": exit_price},
                list(pm.excursions(action, base, stop, exit_price, bars)))

        # _followed_updates
        docs_src = followed_by.get(symbol) or []
        for k in range(12 if docs_src else 0):
            i = rng.randrange(5_000, len(df) - 8_000)
            bars, ref = window(symbol, df, i, rng.choice([200, 1500, 5000]))
            docs = []
            for j in range(rng.randrange(1, 25)):
                d = dict(rng.choice(docs_src))
                r = rng.randrange(-20, len(bars) + 20)
                anchor = df.index[i + r]
                base = float(df["close"].iat[i + r - 1])
                shift = base - d["entry_price"]
                meta = dict(d.get("signal_metadata") or {})
                if meta.get("exit_server_time"):
                    meta["exit_server_time"] = (pd.Timestamp(meta["exit_server_time"]) - pd.Timestamp(d["next_bar"])
                                                + anchor).isoformat()
                if rng.random() < 0.2:
                    meta["breakeven_r"] = rng.choice([0.5, 1.0])
                stop_moved = d["stop_loss"] != d["initial_stop"]
                d.update({"_id": f"f{k}-{j}", "entry_price": base, "initial_stop": d["initial_stop"] + shift,
                          "stop_loss": base if stop_moved else d["initial_stop"] + shift,
                          "take_profit": d["take_profit"] + shift, "signal_metadata": meta,
                          "next_bar": (anchor + pd.Timedelta(seconds=rng.choice([0, 0, 20]))).isoformat()})
                for key in ("closed_at", "exit_price", "exit_reason", "r"):
                    d.pop(key, None)
                docs.append(d)
            before = None if rng.random() < 0.4 or not len(bars) else (
                bars.index[rng.randrange(len(bars))] + pd.Timedelta(seconds=rng.choice([0, 30])))
            got = PM._followed_updates(docs, bars, before)
            add("followed", {**ref, "docs": docs, "before": None if before is None else secs(before)},
                [[i_, f] for i_, f in got])

        # _excursion_rows
        for k in range(10):
            i = rng.randrange(5_000, len(df) - 30_000)
            bars, ref = window(symbol, df, i, rng.choice([3000, 20_000]))
            rows = []
            for j in range(rng.randrange(1, 15)):
                t = rng.choice(mine)
                r = rng.randrange(-200, max(1, len(bars) - 100))
                base = float(df["close"].iat[i + r - 1])
                lv = rebase(t, base, 1.0)
                opened = pm.from_server_time(df.index[i + r]) + timedelta(microseconds=rng.randrange(60 * 10**6))
                closed = opened + (datetime.fromisoformat(t["closed_at"]) - datetime.fromisoformat(t["opened_at"]))
                stop = t.get("initial_stop", t.get("stop_loss"))
                rows.append({"source": "paper", "account_id": t["account_id"], "ticket": t["ticket"],
                             "strategy": t.get("strategy", ""), "symbol": symbol, "action": t["action"],
                             "entry": base, "stop": None if stop is None else lv(stop), "exit": lv(t["exit_price"]) or base,
                             "opened_at": opened.isoformat(), "closed_at": closed.isoformat()})
            add("excursion_rows", {**ref, "trades": rows}, PM._excursion_rows(rows, bars))

        # _calc_volume, on H4 bars of this symbol
        h4 = df.resample("4h").agg({"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
        for t in rng.sample(mine, min(len(mine), 90)):
            account = dict(acc_by_id.get(t["account_id"]) or {})
            account["balance"] = rng.choice([10_000.0, 9_412.37, 11_250.5, account.get("balance", 10_000.0)])
            v = rng.random()
            if v < 0.1:
                account.pop("initial_balance", None)
            elif v < 0.15:
                account["initial_balance"] = 0
            account["risk_pct"] = rng.choice([0.5, 1.0, 2.0, account.get("risk_pct", 1.0)])
            if rng.random() < 0.05:
                account.pop("risk_pct")
            stop = t.get("initial_stop") or t["stop_loss"]
            s = rng.random()
            stop = 0.0 if s < 0.1 else (-1.0 if s < 0.12 else (t["entry_price"] * (1 - 1e-5) if s < 0.18 else stop))
            actual = rng.choice([0.0, t["entry_price"], t["entry_price"] * (1 + rng.uniform(-2e-4, 2e-4))])
            n = rng.choice([None, 5, 16, 30, 150, 400])
            frame, case_h4 = None, None
            if n is not None:
                e = rng.randrange(n, len(h4))
                frame = h4.iloc[e - n:e]
                case_h4 = {"h": frame["high"].tolist(), "l": frame["low"].tolist(), "c": frame["close"].tolist()}
            rate = rng.choice(rates)
            pe._usdjpy_rate = rate
            signal = SimpleNamespace(symbol=symbol, entry_price=t["entry_price"], stop_loss=stop or None)
            vol = mon._calc_volume(account, signal, frame, current_symbol=symbol, actual_entry=actual)
            add("volume", {"account": account, "symbol": symbol, "entry": t["entry_price"], "actual": actual,
                           "stop": stop or 0.0, "h4": case_h4, "usdjpy": rate}, vol)

        # Ichimoku and Triple RSI exits, on H1 and D1 bars
        h1 = df.resample("1h").agg({"high": "max", "low": "min"}).dropna()
        d1 = df.resample("1D").agg({"close": "last"}).dropna()
        for _ in range(25):
            n = rng.choice([10, 25, 26, 60])
            e = rng.randrange(n, len(h1))
            frame = h1.iloc[e - n:e]
            action = rng.choice(["BUY", "SELL", "buy"])
            add("ichimoku", {"h": frame["high"].tolist(), "l": frame["low"].tolist(), "action": action},
                ichimoku_exit_due(frame, action))
        for _ in range(25):
            n = rng.choice([5, 9, 10, 60])
            e = rng.randrange(n, len(d1))
            frame = d1.iloc[e - n:e]

            async def candles(sym, tf, count, frame=frame):
                return frame
            mon._get_candles = candles
            add("rsi", {"close": frame["close"].tolist()}, run(mon._check_triple_rsi_exit({"symbol": symbol, "ticket": 1})))
        del df, h4, h1, d1
        print(f"bars {symbol}", flush=True)

    # ── Gates ─────────────────────────────────────────────────────────────────────────────────────────────────────
    symbols = sorted(by_symbol) + ["ETHUSD", "us100.cash"]
    edges = ["2024-03-08", "2024-11-01", "2025-03-07", "2025-10-31", "2026-03-06", "2026-10-30", "2026-06-12"]
    instants = [us(datetime.fromisoformat(f"{d}T00:00:00+00:00")) + k * (7 * 60 + 13) * 10**6 + rng.randrange(10**6)
                for d in edges for k in range(0, 4 * 86_400 // (7 * 60 + 13))]
    for now in instants:
        sym = rng.choice(symbols)
        st = server_time(at_us(now))
        add("closed", {"symbol": sym, "now": now},
            [(st - datetime(1970, 1, 1)) // timedelta(microseconds=1), pm._market_closed(sym, at_us(now)),
             pre_close_block(sym, st)])
    for d in edges:
        start = pd.Timestamp(d) + pd.Timedelta(hours=1)
        for k in range(0, 4 * 24 * 6):
            stamp = start + pd.Timedelta(minutes=10 * k)
            add("from_server", {"t": secs(stamp)}, pm.from_server_time(stamp).isoformat())

    countries = ["USD", "EUR", "GBP", "JPY", "CAD", "ALL", "XXX", None]
    for _ in range(3000):
        sym = rng.choice(symbols)
        now = rng.choice(instants)
        events = []
        for _ in range(rng.randrange(0, 5)):
            off = rng.choice([-30, -15.0, -15.000001, -14, 0, 3, 14.999999, 15.0, 15.0000001, 22]) * 60 * 10**6
            moment = at_us(now + int(off))
            fmt = rng.random()
            if fmt < 0.6:
                date = moment.isoformat()
            elif fmt < 0.7:
                date = moment.astimezone(timezone(timedelta(hours=-5))).isoformat()
            elif fmt < 0.8:
                date = moment.isoformat().replace("+00:00", "Z")
            elif fmt < 0.9:
                date = moment.replace(tzinfo=None).isoformat()   # naive: skipped
            else:
                date = rng.choice(["tomorrow", "", "2026-13-01T00:00:00+00:00"])
            events.append({"title": rng.choice(["CPI m/m", "Non-Farm Employment Change", None]),
                           "country": rng.choice(countries), "impact": "High", "date": date})
        add("news", {"symbol": sym, "now": now, "events": events}, pm._ftmo_entry_block(sym, events, at_us(now)))

    def fill_refusal(sig_value, actual_entry, sl_price, tp_price):   # TRANSCRIBED from _check_signals
        if sl_price > 0:
            if sig_value == "BUY" and actual_entry <= sl_price:
                return f"Rejected: market {actual_entry:.5f} already at/below SL {sl_price:.5f}"
            if sig_value == "SELL" and actual_entry >= sl_price:
                return f"Rejected: market {actual_entry:.5f} already at/above SL {sl_price:.5f}"
        if tp_price > 0:
            if sig_value == "BUY" and actual_entry >= tp_price:
                return f"Rejected: market {actual_entry:.5f} already at/above TP {tp_price:.5f}"
            if sig_value == "SELL" and actual_entry <= tp_price:
                return f"Rejected: market {actual_entry:.5f} already at/below TP {tp_price:.5f}"
        return None

    def cost_refusal(symbol, actual_entry, sl_price, tick, now):   # TRANSCRIBED from _check_signals
        if sl_price > 0:
            real_stop = abs(actual_entry - sl_price)
            spread = max(float(tick["ask"]) - float(tick["bid"]), 0.0)
            share = cost_share_of_stop(symbol, actual_entry, sl_price, server_time(now).hour)
            if spread > MAX_SPREAD_SHARE_OF_STOP * real_stop or share > MAX_COST_SHARE_OF_STOP:
                return (f"Rejected: spread {spread:.5g}, costs {share:.0%} of the stop {real_stop:.5g} "
                        f"(max {MAX_SPREAD_SHARE_OF_STOP:.0%} and {MAX_COST_SHARE_OF_STOP:.0%})")
        return None

    for t in rng.sample(trades, 2500):
        entry, sl, tp = t["entry_price"], t["stop_loss"], t["take_profit"]
        action = rng.choice(["BUY", "SELL", "HOLD"])
        conf = rng.choice([39.999, 40.0, 75.0])
        s, tp_ = rng.choice([(sl, tp), (tp, sl), (None, tp), (sl, None), (entry, tp)])
        sig = StrategySignal(signal=Signal[action], confidence=conf, entry_price=entry, stop_loss=s, take_profit=tp_)
        add("validate", {"action": action, "confidence": conf, "entry": entry, "sl": s, "tp": tp_},
            BaseStrategy.validate_signal(SimpleNamespace(logger=pm.logger), sig))
        market = entry * (1 + rng.choice([-0.02, -0.001, 0.0, 0.001, 0.02]))
        sl_, tp2 = rng.choice([sl, 0.0, market]), rng.choice([tp, 0.0, market])
        add("fill", {"action": t["action"], "entry": market, "sl": sl_, "tp": tp2},
            fill_refusal(t["action"], market, sl_, tp2))
        spread = abs(entry - sl) * rng.choice([0.0, 0.01, 0.09, 0.1, 0.2]) + rng.choice([0.0, 1e-5])
        bid = market - spread / 2
        tick = {"bid": bid, "ask": rng.choice([bid + spread, bid - spread])}
        now = rng.choice(instants)
        stop = rng.choice([sl, sl, 0.0])
        add("cost", {"symbol": t["symbol"], "entry": market, "sl": stop, "bid": tick["bid"], "ask": tick["ask"], "now": now},
            cost_refusal(t["symbol"], market, stop, tick, at_us(now)))
        vol, mult = t["volume"], rng.choice([1.0, 0.5, 0.25])
        add("sentiment", {"volume": vol, "mult": mult},
            vol if mult == 1.0 else max(0.01, round(vol * mult, 2)))   # TRANSCRIBED
        rr = 0.0   # TRANSCRIBED
        if sl > 0 and tp > 0 and market > 0:
            sl_dist, tp_dist = abs(market - sl), abs(tp - market)
            if sl_dist > 0:
                rr = round(tp_dist / sl_dist, 2)
        add("rr", {"entry": market, "sl": sl, "tp": tp}, rr)

    names = sorted(by_symbol)
    for _ in range(3000):
        held = rng.sample(names, rng.randrange(0, 5))
        new = rng.choice(names + held[:1])
        rule = PM._position_rule(new, rng.choice(["BUY", "SELL"]),
                                 [{"symbol": h, "action": rng.choice(["BUY", "SELL"]), "unrealized_pnl": 0.0} for h in held])
        add("rule", {"symbol": new, "held": held}, None if rule["allowed"] else rule["reason"])

    # ── Live checks of an open position ───────────────────────────────────────────────────────────────────────────
    for t in positions + rng.sample(trades, 2500):
        pos = {k: v for k, v in t.items() if k not in close_keys}
        meta = dict(pos.get("signal_metadata") or {})
        if rng.random() < 0.3:
            meta["breakeven_r"] = rng.choice([0.5, 1.0, 0])
        pos["signal_metadata"] = meta
        entry, sl, tp = pos["entry_price"], pos["stop_loss"], pos["take_profit"]
        bid = rng.choice([entry, sl, tp, entry + (tp - entry) * rng.uniform(-1.2, 1.2), entry + abs(entry - sl) * 0.5])
        ask = bid + abs(entry - sl) * rng.choice([0.0, 0.05])
        if meta.get("exit_server_time"):
            ref = us(pm.from_server_time(pd.Timestamp(meta["exit_server_time"])))
            now = ref + rng.choice([-61, -1, 0, 1, 3600]) * 10**6 + rng.choice([0, 1])
        else:
            now = rng.choice(instants)
        add("sltp", {"pos": pos, "bid": bid, "ask": ask, "now": now},
            [mon._check_sl_tp(pos, bid, ask), PM._time_exit_due(pos, at_us(now)), PM._breakeven_due(pos, bid, ask)])

    def gap_start(pos):   # TRANSCRIBED from _replay_bars
        try:
            opened = datetime.fromisoformat(pos.get("opened_at"))
            since = datetime.fromisoformat(pos.get("checked_at") or pos.get("opened_at"))
        except (TypeError, ValueError):
            return None
        opened, since = (x if x.tzinfo else x.replace(tzinfo=timezone.utc) for x in (opened, since))
        start = max(server_time(since).replace(second=0, microsecond=0),
                    server_time(opened).replace(second=0, microsecond=0) + pd.Timedelta(minutes=1))
        return secs(start)

    for t in positions + rng.sample(trades, 1500):
        pos = {k: t[k] for k in ("opened_at", "checked_at") if k in t}
        r = rng.random()
        if r < 0.05:
            pos["checked_at"] = None
        elif r < 0.1:
            pos["opened_at"] = pos["opened_at"][:19]
        elif r < 0.12:
            pos.pop("opened_at")
        elif r < 0.14:
            pos["checked_at"] = "garbage"
        add("gap_start", {"pos": pos}, gap_start(pos))

    for now in rng.sample(instants, 1500):   # TRANSCRIBED from _follow_signal
        t = rng.choice(trades)
        buy, entry = t["action"] == "BUY", t["entry_price"] * (1 + rng.choice([-0.01, 0.0, 0.01]))
        stop, target = rng.choice([t["stop_loss"], 0.0]), rng.choice([t["take_profit"], 0.0])
        sign = 1 if buy else -1
        ok = not (not stop or not target or (entry - stop) * sign <= 0 or (target - entry) * sign <= 0)
        add("follow", {"now": now, "buy": buy, "entry": entry, "stop": stop, "target": target},
            [(pd.Timestamp(server_time(at_us(now))).floor("min") + pd.Timedelta(minutes=1)).isoformat(), ok])
        last = secs(pd.Timestamp(server_time(at_us(now))).floor("min")) - rng.choice([0, 540, 600, 601, 660, 7200])
        frame = pd.DataFrame({"close": [1.0]}, index=pd.DatetimeIndex([pd.Timestamp(last, unit="s")], tz="UTC"))
        frozen(now)
        add("fresh", {"last": last, "now": now}, PM._bars_fresh({"X": (1, frame)}, "X"))

    # ── Research rules' own exit (heavy: 2 symbols) ────────────────────────────────────────────────────────────────
    if research:
        import strategies.implementations.research_rules_strategy as rr
        from strategy_validation.data_loader import CSVDataLoader

        real_run, memo = rr.run_rule, {}

        def cached(name, symbol, df, df_m1):
            key = (name, symbol, df.index[0], df.index[-1], len(df),
                   None if df_m1 is None else (df_m1.index[0], df_m1.index[-1], len(df_m1)))
            if key not in memo:
                memo.clear()
                memo[key] = real_run(name, symbol, df, df_m1)
            return memo[key]
        rr.run_rule = cached
        loader = CSVDataLoader()
        for symbol in ("US100.cash", "EURUSD"):
            m15, m1_ = loader.load(symbol, "M15"), loader.load(symbol, "M1")
            tz = m15.index.tz
            plain_s = lambda ts: int((ts.tz_localize(None) if ts.tzinfo else ts).value // 10**9)  # noqa: E731

            def frames(T):
                ts = pd.Timestamp(T, unit="s", tz=tz) if tz else pd.Timestamp(T, unit="s")
                e15 = int(m15.index.searchsorted(ts - pd.Timedelta(minutes=15), side="right"))
                e1 = int(m1_.index.searchsorted(ts - pd.Timedelta(minutes=1), side="right"))
                return m15.iloc[max(0, e15 - 24_010):e15], m1_.iloc[max(0, e1 - 1999):e1]

            for name in rr.RULES:
                step = 60 if name in rr.M1_RULES else 900
                scan_T = plain_s(m15.index[rng.randrange(len(m15) - 40_000, len(m15) - 200)]) + 900
                df15, df1 = frames(scan_T)
                sig, m, n = real_run(name, symbol, df15.iloc[-24_000:], df1.iloc[-2_000:])
                flagged = [plain_s(m.t[k]) + step for k in range(max(0, n - 600), n)
                           if sig["exit_long"][k] or sig["exit_short"][k]]
                Ts = rng.sample(flagged, min(3, len(flagged))) + [scan_T, scan_T - 3 * 86_400]
                for T in Ts:
                    df15, df1 = frames(T)
                    if len(df15) < 2:
                        continue
                    sig, m, n = cached(name, symbol, df15.iloc[-24_000:], df1.iloc[-2_000:])
                    bars = [None] + [m.t[k].isoformat() for k in (n - 2, n - 1, n) if 0 <= k < m.n]
                    for action in ("BUY", "SELL"):
                        for entry_bar in bars:
                            add("research", {"name": name, "symbol": symbol, "action": action, "entry_bar": entry_bar,
                                             "T": T}, rr.exit_due(name, symbol, action, entry_bar, df15, df1))
                print(f"research {symbol} {name}: {len(Ts)} times, {len(flagged)} flagged", flush=True)
            del m15, m1_

    (out / "cases.json").write_text(json.dumps(C))
    (out / "py.json").write_text(json.dumps(P))
    print({k: len(v) for k, v in C.items()})


def same(a, b):
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b or (a != a and b != b)
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    return a == b


def compare(py_path, rs_path):
    py, rs = (json.loads(Path(p).read_text(encoding="utf-8")) for p in (py_path, rs_path))
    bad = 0
    for section in py:
        a, b = py[section], rs.get(section)
        if b is None or len(a) != len(b):
            print(f"{section}: {len(a)} Python answers, {None if b is None else len(b)} Rust")
            bad += 1
            continue
        diffs = [k for k, (x, y) in enumerate(zip(a, b)) if not same(x, y)]
        if diffs:
            bad += 1
            k = diffs[0]
            print(f"{section}: DIFFERENT in {len(diffs)} of {len(a)}, first case {k}:\n   Python {json.dumps(a[k])[:900]}"
                  f"\n   Rust   {json.dumps(b[k])[:900]}")
        else:
            print(f"{section}: IDENTICAL, {len(a)} cases")
    missing = set(rs) - set(py)
    if missing:
        print(f"Rust only: {sorted(missing)}")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    if sys.argv[1] == "cases":
        cases(sys.argv[2], "--research" in sys.argv)
    else:
        compare(sys.argv[2], sys.argv[3])

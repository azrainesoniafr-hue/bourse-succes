"""What the AI regime pilot reads before London and New York: FRED macro series, the next 24 h of the economic
calendar, the bot's news headlines, and each symbol's price structure from the MT5 bridge. Read-only.

FRED is asked directly (OpenBB's FRED provider asks the same API; OpenBB is not in the backend image). A failed FRED
series or calendar raises ContextError (the run then gives NO_TRADE everywhere); a symbol without bars gets an
"error" entry (NO_TRADE for it alone); missing headlines are only noted, the sentiment gate blocks paper entries then.
"""
import asyncio
from datetime import datetime, timedelta, timezone
from statistics import mean
from typing import Any, Dict, List, Optional

import aiohttp

from config.settings import get_settings

SYMBOLS = ("XAUUSD", "USDJPY", "EURUSD", "US100.cash", "US500.cash")
FRED_SERIES = {"DGS10": "US 10-year Treasury yield, %", "DFII10": "US 10-year real yield (TIPS), %",
               "VIXCLS": "VIX close", "T10Y2Y": "US 10y minus 2y spread, %"}
FRED_URL = "https://api.stlouisfed.org/fred/series/observations"
CALENDAR_URL = "http://127.0.0.1:8000/api/economic-calendar/events"
CURRENCIES = {"USD", "EUR", "JPY"}
H4, D1 = 16388, 16408   # MT5 timeframe constants, as the bridge takes them
HEADLINES = 8


class ContextError(RuntimeError):
    pass


async def _fred(session: aiohttp.ClientSession, series: str, key: str) -> Dict[str, Any]:
    params = {"series_id": series, "api_key": key, "file_type": "json", "sort_order": "desc", "limit": 40}
    try:
        async with session.get(FRED_URL, params=params) as r:
            if r.status != 200:
                raise ContextError(f"FRED {series}: HTTP {r.status}")
            data = await r.json()
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
        raise ContextError(f"FRED {series}: {type(e).__name__}") from None   # the message would hold the key's URL
    obs = [(o["date"], float(o["value"])) for o in data.get("observations", []) if o.get("value") not in (".", "", None)]
    if len(obs) < 21:
        raise ContextError(f"FRED {series}: {len(obs)} observations")
    return {"label": FRED_SERIES[series], "date": obs[0][0], "value": obs[0][1],
            "change_1w": round(obs[0][1] - obs[5][1], 3), "change_1m": round(obs[0][1] - obs[20][1], 3)}


async def _calendar(session: aiohttp.ClientSession, now: datetime) -> List[Dict[str, Any]]:
    try:
        async with session.get(CALENDAR_URL) as r:
            if r.status != 200:
                raise ContextError(f"calendar: HTTP {r.status}")
            answer = await r.json()
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
        raise ContextError(f"calendar: {e!r}") from None
    # a failed fetch answers 200 with an empty or old list: the model would read it as "no event ahead"
    cause = answer.get("fetch_error") or answer.get("error")
    if cause or not answer.get("success"):
        raise ContextError(f"calendar: {cause or 'no success in the answer'}")
    out = []
    for e in answer["events"]:
        try:
            at = datetime.fromisoformat(e["date"])
        except (KeyError, TypeError, ValueError):
            continue
        if now <= at < now + timedelta(hours=24) and e.get("impact") in ("High", "Medium") \
                and e.get("currency") in CURRENCIES:
            out.append({"utc": at.strftime("%H:%M"), "currency": e["currency"], "impact": e["impact"],
                        "event": e.get("title"), "forecast": e.get("forecast"), "previous": e.get("previous")})
    return out


async def _bars(session: aiohttp.ClientSession, symbol: str, tf: int, count: int) -> List[Dict[str, Any]]:
    async with session.post(f"{get_settings().bridge_url}/mt5/copy_rates_from_pos",
                            json={"symbol": symbol, "timeframe": tf, "start_pos": 0, "count": count}) as r:
        data = await r.json() if r.status == 200 else {}
    rates = data.get("rates") or []
    if len(rates) < 52:
        raise ContextError(f"{symbol}: {len(rates)} bars of timeframe {tf}")
    return rates


def _trend(closes: List[float]) -> Dict[str, Any]:
    last, sma20, sma50 = closes[-1], mean(closes[-20:]), mean(closes[-50:])
    label = "up" if last > sma20 > sma50 else "down" if last < sma20 < sma50 else "mixed"
    return {"label": label, "close": last, "sma20": round(sma20, 5), "sma50": round(sma50, 5)}


def structure(h4: List[Dict[str, float]], d1: List[Dict[str, float]]) -> Dict[str, Any]:
    """Bars oldest first, each list ending with the forming bar: it gives the price, the closed bars the rest."""
    h4c, d1c = h4[:-1], d1[:-1]
    trs = [max(b["high"] - b["low"], abs(b["high"] - p["close"]), abs(b["low"] - p["close"]))
           for p, b in zip(h4c, h4c[1:])]
    closes = [b["close"] for b in d1c]
    return {
        "price": d1[-1]["close"],
        "d1_trend": _trend(closes),
        "h4_trend": _trend([b["close"] for b in h4c]),
        "high_5d": max(b["high"] for b in d1c[-5:]), "low_5d": min(b["low"] for b in d1c[-5:]),
        "high_20d": max(b["high"] for b in d1c[-20:]), "low_20d": min(b["low"] for b in d1c[-20:]),
        "change_5d_pct": round(100 * (closes[-1] / closes[-6] - 1), 2),
        "atr14_h4": round(mean(trs[-14:]), 5),
    }


async def _headlines(symbol: str) -> Optional[List[str]]:
    try:
        from sentiment_filter import get_sentiment_filter
        return (await get_sentiment_filter().provider.get_symbol_headlines(symbol))[:HEADLINES]
    except Exception:
        return None


async def build(now: Optional[datetime] = None) -> Dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    key = get_settings().fred_api_key
    if not key:
        raise ContextError("FRED_API_KEY missing in backend/.env")
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as session:
        macro = dict(zip(FRED_SERIES, await asyncio.gather(*(_fred(session, s, key) for s in FRED_SERIES))))
        calendar = await _calendar(session, now)
        symbols: Dict[str, Any] = {}
        for symbol in SYMBOLS:   # one at a time: the bridge serves one request at a time anyway
            try:
                h4 = await _bars(session, symbol, H4, 120)
                d1 = await _bars(session, symbol, D1, 60)
                symbols[symbol] = {**structure(h4, d1), "headlines": await _headlines(symbol)}
            except (ContextError, aiohttp.ClientError, asyncio.TimeoutError, ValueError, KeyError) as e:
                symbols[symbol] = {"error": repr(e)[:200]}
    return {"at": now.isoformat(), "macro": macro, "calendar_next_24h": calendar, "symbols": symbols}

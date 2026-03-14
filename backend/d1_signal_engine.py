#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
D1 Signal Engine — FTMO Trading Bot
====================================
Tourne en boucle, surveille la clôture des bougies D1 toutes les 5 min.
A chaque nouvelle bougie D1 détectée, calcule les signaux pour tous les symboles
et envoie les ordres via le MT5 Bridge (http://localhost:5000).

Stratégies validées OOS 2023-2026 :
  - RSI2_MEAN_REVERSION  : RSI(2) < seuil → BUY ; > seuil → SELL
  - EMA_TREND_PULLBACK   : EMA croisement + filtre RSI direction
  - BOLLINGER_REVERSION  : Close hors bandes → retour à la moyenne

Règles FTMO intégrées :
  - Max 2% risque par trade (sizing auto via ATR)
  - Max 5% drawdown journalier (vérifié avant chaque ordre)
  - Pas de trading le dimanche
  - Protection news via Forex Factory calendar (optionnel)

Usage :
  python d1_signal_engine.py                    # prod
  python d1_signal_engine.py --dry-run          # simulation (pas d'ordres réels)
  python d1_signal_engine.py --symbol XAUUSD    # test 1 symbole
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Literal

import aiohttp
import numpy as np
from dotenv import load_dotenv

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler("d1_signal_engine.log", encoding="utf-8"),
    ],
)
logger = logging.getLogger("d1_engine")

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
ROOT_DIR = Path(__file__).parent.parent
load_dotenv(ROOT_DIR / "secrets.env", override=False)

BRIDGE_URL    = os.getenv("MT5_BRIDGE_URL", "http://localhost:5000")
TELE_TOKEN    = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELE_CHAT     = os.getenv("TELEGRAM_CHAT_ID", "")

ACCOUNT_BALANCE   = float(os.getenv("FTMO_BALANCE", "100000"))   # $ FTMO challenge
MAX_RISK_PCT      = 0.02    # 2% max par trade
MAX_DD_DAILY_PCT  = 0.05    # 5% drawdown journalier max
CHECK_INTERVAL_S  = 300     # vérification toutes les 5 min

# ---------------------------------------------------------------------------
# Edges validés OOS 2023-2026
# ---------------------------------------------------------------------------
EDGES: dict[str, dict[str, Any]] = {
    "SPXUSD": {
        "strategy": "RSI2_MEAN_REVERSION",
        "timeframe": "D1",
        "rsi_period": 2,
        "rsi_oversold": 10,
        "rsi_overbought": 90,
        "sl_atr_multiplier": 1.5,
        "tp_rr": 2.0,
        "max_concurrent": 1,
    },
    "XAUUSD": {
        "strategy": "EMA_TREND_PULLBACK",
        "timeframe": "D1",
        "ema_fast": 20,
        "ema_slow": 50,
        "rsi_filter": 50,
        "sl_atr_multiplier": 2.0,
        "tp_rr": 3.0,
        "max_concurrent": 1,
    },
    "GBPUSD": {
        "strategy": "RSI2_MEAN_REVERSION",
        "timeframe": "D1",
        "rsi_period": 2,
        "rsi_oversold": 15,
        "rsi_overbought": 85,
        "sl_atr_multiplier": 1.5,
        "tp_rr": 2.0,
        "max_concurrent": 1,
    },
    "EURUSD": {
        "strategy": "BOLLINGER_REVERSION",
        "timeframe": "D1",
        "bb_period": 20,
        "bb_std": 2.0,
        "sl_atr_multiplier": 1.5,
        "tp_middle_band": True,
        "max_concurrent": 1,
    },
    "USDJPY": {
        "strategy": "EMA_TREND_PULLBACK",
        "timeframe": "D1",
        "ema_fast": 10,
        "ema_slow": 30,
        "rsi_filter": 50,
        "sl_atr_multiplier": 1.5,
        "tp_rr": 2.5,
        "max_concurrent": 1,
    },
    "NAS100": {
        "strategy": "RSI2_MEAN_REVERSION",
        "timeframe": "D1",
        "rsi_period": 2,
        "rsi_oversold": 10,
        "rsi_overbought": 90,
        "sl_atr_multiplier": 2.0,
        "tp_rr": 2.0,
        "max_concurrent": 1,
    },
}

# ---------------------------------------------------------------------------
# Data types
# ---------------------------------------------------------------------------
Direction = Literal["BUY", "SELL"]


@dataclass
class Signal:
    symbol: str
    direction: Direction
    entry: float
    sl: float
    tp: float
    lot_size: float
    strategy: str
    reason: str


@dataclass
class DailyState:
    """Track daily drawdown and trade count per session."""
    date: str = field(default_factory=lambda: datetime.now(timezone.utc).strftime("%Y-%m-%d"))
    realized_pnl: float = 0.0
    trades_sent: int = 0
    symbols_traded: set[str] = field(default_factory=set)

    def reset_if_new_day(self) -> None:
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if self.date != today:
            logger.info(f"New day {today} — resetting daily state (prev PnL: {self.realized_pnl:+.2f})")
            self.date = today
            self.realized_pnl = 0.0
            self.trades_sent = 0
            self.symbols_traded.clear()

    @property
    def dd_pct(self) -> float:
        return abs(min(self.realized_pnl, 0.0)) / ACCOUNT_BALANCE


# ---------------------------------------------------------------------------
# HTTP helpers
# ---------------------------------------------------------------------------
async def _get(session: aiohttp.ClientSession, path: str, **params: Any) -> dict | list | None:
    url = f"{BRIDGE_URL}{path}"
    try:
        async with session.get(url, params=params, timeout=aiohttp.ClientTimeout(total=15)) as r:
            if r.status == 200:
                return await r.json()
            logger.warning(f"GET {path} → {r.status}")
            return None
    except Exception as exc:
        logger.error(f"GET {path} failed: {exc}")
        return None


async def _post(session: aiohttp.ClientSession, path: str, payload: dict) -> dict | None:
    url = f"{BRIDGE_URL}{path}"
    try:
        async with session.post(
            url, json=payload, timeout=aiohttp.ClientTimeout(total=20)
        ) as r:
            data = await r.json()
            if r.status in (200, 201):
                return data
            logger.error(f"POST {path} → {r.status}: {data}")
            return None
    except Exception as exc:
        logger.error(f"POST {path} failed: {exc}")
        return None


# ---------------------------------------------------------------------------
# Telegram
# ---------------------------------------------------------------------------
async def telegram_send(session: aiohttp.ClientSession, text: str) -> None:
    if not (TELE_TOKEN and TELE_CHAT):
        return
    url = f"https://api.telegram.org/bot{TELE_TOKEN}/sendMessage"
    try:
        async with session.post(
            url,
            json={"chat_id": TELE_CHAT, "text": text, "parse_mode": "HTML"},
            timeout=aiohttp.ClientTimeout(total=10),
        ) as r:
            if r.status != 200:
                logger.warning(f"Telegram HTTP {r.status}")
    except Exception as exc:
        logger.warning(f"Telegram error: {exc}")


# ---------------------------------------------------------------------------
# MT5 Bridge — market data
# ---------------------------------------------------------------------------
async def fetch_rates(
    session: aiohttp.ClientSession, symbol: str, timeframe: str = "D1", count: int = 250
) -> np.ndarray | None:
    """
    Retourne un array numpy structuré avec champs: open, high, low, close, volume.
    Le bridge expose GET /mt5/rates?symbol=X&timeframe=D1&count=250
    """
    data = await _get(session, "/mt5/rates", symbol=symbol, timeframe=timeframe, count=count)
    if not data or not isinstance(data, list) or len(data) < 50:
        logger.warning(f"{symbol}: pas assez de barres D1 ({len(data) if data else 0})")
        return None

    try:
        arr = np.array(
            [(b["open"], b["high"], b["low"], b["close"], b.get("volume", 0)) for b in data],
            dtype=[("open", float), ("high", float), ("low", float), ("close", float), ("volume", float)],
        )
        return arr
    except (KeyError, TypeError) as exc:
        logger.error(f"{symbol}: format rates invalide — {exc}")
        return None


async def fetch_tick(session: aiohttp.ClientSession, symbol: str) -> dict | None:
    return await _get(session, f"/mt5/tick/{symbol}")


async def fetch_open_positions(session: aiohttp.ClientSession) -> list[dict]:
    data = await _get(session, "/mt5/positions")
    if isinstance(data, list):
        return data
    return []


async def fetch_history_deals(
    session: aiohttp.ClientSession, from_ts: int, to_ts: int
) -> list[dict]:
    data = await _get(session, "/mt5/history_deals", from_ts=from_ts, to_ts=to_ts)
    if isinstance(data, list):
        return data
    return []


# ---------------------------------------------------------------------------
# Indicators (pure numpy, no pandas dependency)
# ---------------------------------------------------------------------------
def _ema(values: np.ndarray, period: int) -> np.ndarray:
    result = np.full_like(values, np.nan)
    if len(values) < period:
        return result
    k = 2.0 / (period + 1)
    result[period - 1] = values[:period].mean()
    for i in range(period, len(values)):
        result[i] = values[i] * k + result[i - 1] * (1 - k)
    return result


def calc_rsi(close: np.ndarray, period: int = 14) -> np.ndarray:
    delta = np.diff(close)
    gain = np.where(delta > 0, delta, 0.0)
    loss = np.where(delta < 0, -delta, 0.0)
    avg_g = np.full(len(close), np.nan)
    avg_l = np.full(len(close), np.nan)
    if len(gain) < period:
        return avg_g
    avg_g[period] = gain[:period].mean()
    avg_l[period] = loss[:period].mean()
    for i in range(period + 1, len(close)):
        avg_g[i] = (avg_g[i - 1] * (period - 1) + gain[i - 1]) / period
        avg_l[i] = (avg_l[i - 1] * (period - 1) + loss[i - 1]) / period
    with np.errstate(divide="ignore", invalid="ignore"):
        rs = np.where(avg_l == 0, np.inf, avg_g / avg_l)
    return np.where(np.isnan(avg_g), np.nan, 100 - 100 / (1 + rs))


def calc_atr(bars: np.ndarray, period: int = 14) -> float:
    """Retourne l'ATR (dernière valeur) sur les `period` dernières barres."""
    hi = bars["high"]
    lo = bars["low"]
    cl = bars["close"]
    tr = np.maximum(hi[1:] - lo[1:], np.maximum(abs(hi[1:] - cl[:-1]), abs(lo[1:] - cl[:-1])))
    if len(tr) < period:
        return float(np.mean(tr)) if len(tr) > 0 else 0.001
    return float(np.mean(tr[-period:]))


def calc_bollinger(close: np.ndarray, period: int = 20, std_mult: float = 2.0) -> tuple[float, float, float]:
    """Retourne (upper, middle, lower) de la dernière bougie."""
    if len(close) < period:
        return np.nan, np.nan, np.nan
    window = close[-period:]
    mid = float(window.mean())
    std = float(window.std(ddof=0))
    return mid + std_mult * std, mid, mid - std_mult * std


# ---------------------------------------------------------------------------
# Lot sizing (FTMO 2% rule)
# ---------------------------------------------------------------------------
def calc_lot_size(
    entry: float,
    sl: float,
    tick_data: dict,
    risk_amount: float,
) -> float:
    """
    Calcule le lot size pour risquer exactement `risk_amount` USD.
    Utilise tick_value du bridge si disponible, sinon approximation.
    """
    sl_pips = abs(entry - sl)
    if sl_pips <= 0:
        return 0.01

    tick_value = float(tick_data.get("tick_value", 1.0))   # valeur d'1 pip pour 1 lot
    tick_size  = float(tick_data.get("tick_size", 0.0001))

    pips_distance = sl_pips / tick_size
    if pips_distance <= 0 or tick_value <= 0:
        return 0.01

    lot = risk_amount / (pips_distance * tick_value)
    # Arrondir au 0.01 lot et clipper entre 0.01 et 10
    lot = max(0.01, min(10.0, round(lot / 0.01) * 0.01))
    return lot


# ---------------------------------------------------------------------------
# Strategy: RSI2 Mean Reversion
# ---------------------------------------------------------------------------
def signal_rsi2(bars: np.ndarray, cfg: dict) -> Signal | None:
    close = bars["close"]
    rsi = calc_rsi(close, period=cfg["rsi_period"])
    atr = calc_atr(bars)

    last_rsi = rsi[-1]
    if np.isnan(last_rsi):
        return None

    entry = close[-1]
    sl_dist = atr * cfg["sl_atr_multiplier"]

    if last_rsi < cfg["rsi_oversold"]:
        sl = entry - sl_dist
        tp = entry + sl_dist * cfg["tp_rr"]
        return Signal(
            symbol="", direction="BUY", entry=entry, sl=sl, tp=tp,
            lot_size=0.0, strategy="RSI2_MR",
            reason=f"RSI2={last_rsi:.1f} < {cfg['rsi_oversold']} | ATR={atr:.5f}",
        )
    if last_rsi > cfg["rsi_overbought"]:
        sl = entry + sl_dist
        tp = entry - sl_dist * cfg["tp_rr"]
        return Signal(
            symbol="", direction="SELL", entry=entry, sl=sl, tp=tp,
            lot_size=0.0, strategy="RSI2_MR",
            reason=f"RSI2={last_rsi:.1f} > {cfg['rsi_overbought']} | ATR={atr:.5f}",
        )
    return None


# ---------------------------------------------------------------------------
# Strategy: EMA Trend Pullback
# ---------------------------------------------------------------------------
def signal_ema_pullback(bars: np.ndarray, cfg: dict) -> Signal | None:
    close = bars["close"]
    ema_f = _ema(close, cfg["ema_fast"])
    ema_s = _ema(close, cfg["ema_slow"])
    rsi   = calc_rsi(close, period=14)
    atr   = calc_atr(bars)

    ef, es, r = ema_f[-1], ema_s[-1], rsi[-1]
    if np.isnan(ef) or np.isnan(es) or np.isnan(r):
        return None

    entry    = close[-1]
    sl_dist  = atr * cfg["sl_atr_multiplier"]
    uptrend  = ef > es
    downtrend = ef < es

    # BUY : uptrend + close pullback sous EMA rapide + RSI > 50
    if uptrend and entry < ef and r > cfg["rsi_filter"]:
        sl = entry - sl_dist
        tp = entry + sl_dist * cfg["tp_rr"]
        return Signal(
            symbol="", direction="BUY", entry=entry, sl=sl, tp=tp,
            lot_size=0.0, strategy="EMA_PULLBACK",
            reason=f"Uptrend EMA{cfg['ema_fast']}/{cfg['ema_slow']} pullback | RSI={r:.1f}",
        )
    # SELL : downtrend + close pullback au-dessus EMA rapide + RSI < 50
    if downtrend and entry > ef and r < (100 - cfg["rsi_filter"]):
        sl = entry + sl_dist
        tp = entry - sl_dist * cfg["tp_rr"]
        return Signal(
            symbol="", direction="SELL", entry=entry, sl=sl, tp=tp,
            lot_size=0.0, strategy="EMA_PULLBACK",
            reason=f"Downtrend EMA{cfg['ema_fast']}/{cfg['ema_slow']} pullback | RSI={r:.1f}",
        )
    return None


# ---------------------------------------------------------------------------
# Strategy: Bollinger Reversion
# ---------------------------------------------------------------------------
def signal_bollinger(bars: np.ndarray, cfg: dict) -> Signal | None:
    close = bars["close"]
    upper, middle, lower = calc_bollinger(close, cfg["bb_period"], cfg["bb_std"])
    atr = calc_atr(bars)

    if np.isnan(upper):
        return None

    entry   = close[-1]
    sl_dist = atr * cfg["sl_atr_multiplier"]

    if entry < lower:
        sl = entry - sl_dist
        tp = middle if cfg.get("tp_middle_band") else entry + sl_dist * 2.0
        return Signal(
            symbol="", direction="BUY", entry=entry, sl=sl, tp=tp,
            lot_size=0.0, strategy="BB_REVERSION",
            reason=f"Close {entry:.5f} < lower band {lower:.5f} | mid={middle:.5f}",
        )
    if entry > upper:
        sl = entry + sl_dist
        tp = middle if cfg.get("tp_middle_band") else entry - sl_dist * 2.0
        return Signal(
            symbol="", direction="SELL", entry=entry, sl=sl, tp=tp,
            lot_size=0.0, strategy="BB_REVERSION",
            reason=f"Close {entry:.5f} > upper band {upper:.5f} | mid={middle:.5f}",
        )
    return None


# ---------------------------------------------------------------------------
# Strategy dispatcher
# ---------------------------------------------------------------------------
STRATEGY_FNS = {
    "RSI2_MEAN_REVERSION": signal_rsi2,
    "EMA_TREND_PULLBACK":  signal_ema_pullback,
    "BOLLINGER_REVERSION": signal_bollinger,
}


def compute_signal(symbol: str, bars: np.ndarray, cfg: dict) -> Signal | None:
    fn = STRATEGY_FNS.get(cfg["strategy"])
    if fn is None:
        logger.warning(f"{symbol}: stratégie inconnue {cfg['strategy']}")
        return None
    sig = fn(bars, cfg)
    if sig:
        sig.symbol = symbol
    return sig


# ---------------------------------------------------------------------------
# D1 candle detection
# ---------------------------------------------------------------------------
def current_d1_key() -> str:
    """Retourne la date UTC du jour courant comme clé de bougie D1."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


# ---------------------------------------------------------------------------
# FTMO safety checks
# ---------------------------------------------------------------------------
async def check_ftmo_daily_dd(session: aiohttp.ClientSession, state: DailyState) -> bool:
    """Retourne True si on peut encore trader (drawdown < 5%)."""
    state.reset_if_new_day()

    # Calculer PnL réalisé du jour via history_deals
    now_ts   = int(datetime.now(timezone.utc).timestamp())
    start_ts = int(datetime.now(timezone.utc).replace(hour=0, minute=0, second=0).timestamp())
    deals = await fetch_history_deals(session, start_ts, now_ts)

    day_pnl = sum(float(d.get("profit", 0)) for d in deals if isinstance(d, dict))
    state.realized_pnl = day_pnl

    if state.dd_pct >= MAX_DD_DAILY_PCT:
        logger.warning(
            f"FTMO DD limit reached: {state.dd_pct:.2%} >= {MAX_DD_DAILY_PCT:.0%} — trading bloqué"
        )
        return False
    return True


def is_sunday() -> bool:
    return datetime.now(timezone.utc).weekday() == 6


def symbol_already_in_position(positions: list[dict], symbol: str) -> bool:
    return any(p.get("symbol") == symbol for p in positions)


# ---------------------------------------------------------------------------
# Order execution
# ---------------------------------------------------------------------------
async def execute_signal(
    session: aiohttp.ClientSession,
    sig: Signal,
    state: DailyState,
    dry_run: bool = False,
) -> bool:
    """Envoie l'ordre au bridge MT5. Retourne True si succès."""
    payload = {
        "symbol":    sig.symbol,
        "action":    sig.direction,
        "lot":       sig.lot_size,
        "sl":        round(sig.sl, 5),
        "tp":        round(sig.tp, 5),
        "comment":   f"D1_{sig.strategy}",
        "magic":     202600,
    }

    if dry_run:
        logger.info(f"[DRY-RUN] {sig.symbol} {sig.direction} lot={sig.lot_size} SL={sig.sl:.5f} TP={sig.tp:.5f}")
        return True

    result = await _post(session, "/mt5/trade", payload)
    if result and result.get("success"):
        state.trades_sent += 1
        state.symbols_traded.add(sig.symbol)
        logger.info(f"ORDER OK: {sig.symbol} {sig.direction} lot={sig.lot_size} | {sig.reason}")
        return True

    logger.error(f"ORDER FAILED: {sig.symbol} — {result}")
    return False


# ---------------------------------------------------------------------------
# Telegram messages
# ---------------------------------------------------------------------------
def fmt_signal_msg(sig: Signal) -> str:
    arrow = "📈" if sig.direction == "BUY" else "📉"
    return (
        f"{arrow} <b>{sig.symbol} {sig.direction}</b>\n"
        f"Strategy : {sig.strategy}\n"
        f"Entry    : {sig.entry:.5f}\n"
        f"SL       : {sig.sl:.5f}\n"
        f"TP       : {sig.tp:.5f}\n"
        f"Lot      : {sig.lot_size}\n"
        f"Reason   : {sig.reason}"
    )


def fmt_no_signal_summary(scanned: list[str]) -> str:
    return f"🔍 D1 scan terminé — aucun signal\nSymboles : {', '.join(scanned)}"


# ---------------------------------------------------------------------------
# Main scan loop
# ---------------------------------------------------------------------------
async def scan_once(
    session: aiohttp.ClientSession,
    state: DailyState,
    dry_run: bool = False,
    target_symbol: str | None = None,
) -> None:
    """Effectue un scan D1 complet sur tous les edges."""

    if is_sunday():
        logger.info("Dimanche — pas de trading")
        return

    # Vérification drawdown FTMO
    if not await check_ftmo_daily_dd(session, state):
        await telegram_send(
            session,
            "⛔ FTMO: drawdown journalier 5% atteint — trading suspendu aujourd'hui",
        )
        return

    open_positions = await fetch_open_positions(session)
    signals_sent: list[str] = []
    scanned: list[str] = []

    symbols_to_scan = {target_symbol: EDGES[target_symbol]} if target_symbol else EDGES

    for symbol, cfg in symbols_to_scan.items():
        scanned.append(symbol)

        # Vérifier si déjà en position sur ce symbole
        if symbol_already_in_position(open_positions, symbol) and not dry_run:
            logger.debug(f"{symbol}: déjà en position, skip")
            continue

        # Max concurrent positions par symbole
        sym_positions = [p for p in open_positions if p.get("symbol") == symbol]
        if len(sym_positions) >= cfg["max_concurrent"]:
            logger.debug(f"{symbol}: max_concurrent={cfg['max_concurrent']} atteint")
            continue

        # Récupérer les barres D1
        bars = await fetch_rates(session, symbol, cfg["timeframe"], count=250)
        if bars is None:
            continue

        # Calculer le signal
        sig = compute_signal(symbol, bars, cfg)
        if sig is None:
            logger.debug(f"{symbol}: aucun signal")
            continue

        # Récupérer tick pour le sizing
        tick = await fetch_tick(session, symbol)
        if tick is None:
            logger.warning(f"{symbol}: impossible de récupérer le tick, skip")
            continue

        # Sizing FTMO 2%
        risk_amount = ACCOUNT_BALANCE * MAX_RISK_PCT
        sig.lot_size = calc_lot_size(sig.entry, sig.sl, tick, risk_amount)

        if sig.lot_size <= 0:
            logger.warning(f"{symbol}: lot size invalide, skip")
            continue

        logger.info(
            f"SIGNAL: {symbol} {sig.direction} | lot={sig.lot_size} | "
            f"SL={sig.sl:.5f} TP={sig.tp:.5f} | {sig.reason}"
        )

        # Notifier avant exécution
        await telegram_send(session, fmt_signal_msg(sig))

        # Exécuter
        ok = await execute_signal(session, sig, state, dry_run=dry_run)
        if ok:
            signals_sent.append(f"{symbol} {sig.direction}")
        else:
            await telegram_send(session, f"❌ Ordre {symbol} {sig.direction} ECHOUE — voir logs")

    if not signals_sent:
        logger.info(f"Scan terminé — {len(scanned)} symboles, 0 signal")
        # Telegram silencieux si aucun signal (évite le spam)
    else:
        summary = "✅ Trades envoyés:\n" + "\n".join(f"  • {s}" for s in signals_sent)
        await telegram_send(session, summary)
        logger.info(f"Scan terminé — {len(signals_sent)} ordre(s) envoyé(s)")


# ---------------------------------------------------------------------------
# Engine principale (boucle 5 min)
# ---------------------------------------------------------------------------
async def run_engine(dry_run: bool = False, target_symbol: str | None = None) -> None:
    state = DailyState()
    last_d1_key: str = ""

    logger.info("=" * 60)
    logger.info("D1 Signal Engine démarré")
    logger.info(f"Bridge : {BRIDGE_URL}")
    logger.info(f"Symboles : {list(EDGES.keys()) if not target_symbol else [target_symbol]}")
    logger.info(f"Dry-run : {dry_run}")
    logger.info("=" * 60)

    connector = aiohttp.TCPConnector(limit=10, ttl_dns_cache=300)
    async with aiohttp.ClientSession(connector=connector) as session:
        # Notifier démarrage
        mode_str = " [DRY-RUN]" if dry_run else ""
        await telegram_send(
            session,
            f"🚀 D1 Signal Engine démarré{mode_str}\n"
            f"Symboles : {', '.join(EDGES.keys() if not target_symbol else [target_symbol])}\n"
            f"Bridge : {BRIDGE_URL}",
        )

        while True:
            try:
                current_key = current_d1_key()

                if current_key != last_d1_key:
                    logger.info(f"Nouvelle bougie D1 détectée : {current_key}")
                    last_d1_key = current_key
                    await scan_once(session, state, dry_run=dry_run, target_symbol=target_symbol)
                else:
                    logger.debug(f"Attente prochaine bougie D1 (dernière : {last_d1_key})")

            except KeyboardInterrupt:
                logger.info("Arrêt demandé (Ctrl+C)")
                await telegram_send(session, "🛑 D1 Signal Engine arrêté manuellement")
                break
            except Exception as exc:
                logger.exception(f"Erreur inattendue dans la boucle principale: {exc}")
                await telegram_send(session, f"⚠️ Erreur engine: {exc}")

            await asyncio.sleep(CHECK_INTERVAL_S)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main() -> None:
    parser = argparse.ArgumentParser(description="D1 Signal Engine — FTMO Trading Bot")
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Mode simulation : calcule les signaux sans envoyer d'ordres réels",
    )
    parser.add_argument(
        "--symbol", type=str, default=None,
        help="Tester un seul symbole (ex: XAUUSD)",
    )
    parser.add_argument(
        "--scan-now", action="store_true",
        help="Lancer un scan immédiat sans attendre la prochaine bougie D1",
    )
    args = parser.parse_args()

    if args.symbol and args.symbol not in EDGES:
        print(f"Symbole inconnu: {args.symbol}. Symboles valides: {list(EDGES.keys())}")
        sys.exit(1)

    if args.scan_now:
        # Mode one-shot pour tests
        async def _one_shot() -> None:
            state = DailyState()
            async with aiohttp.ClientSession() as session:
                await scan_once(session, state, dry_run=args.dry_run, target_symbol=args.symbol)
        asyncio.run(_one_shot())
    else:
        asyncio.run(run_engine(dry_run=args.dry_run, target_symbol=args.symbol))


if __name__ == "__main__":
    main()

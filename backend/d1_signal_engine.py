#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# MOD-6: docstring mis à jour
"""
D1 Signal Engine — FTMO Trading Bot
=====================================
Surveille la clôture des bougies D1 toutes les 5 min.
À chaque nouvelle bougie D1, calcule les signaux pour les 6 symboles
et envoie les ordres via le MT5 Bridge (http://localhost:5000).

Stratégies (validées OOS 2023-2026) :
  - RSI2_MEAN_REVERSION  : RSI(2) < seuil → BUY ; > seuil → SELL
  - EMA_TREND_PULLBACK   : EMA croisement + pullback ±0.5% + filtre RSI
  - BOLLINGER_REVERSION  : Close hors bandes → retour à la moyenne

Règles FTMO intégrées :
  - Max 2% risque par trade (sizing auto via ATR + symbol_info)
  - Max 5% drawdown journalier (vérifié avant chaque scan)
  - Max 3 positions ouvertes simultanément
  - Pas de trading vendredi >20h UTC, lundi <2h UTC, dimanche
  - Retry 2x sur ordre échoué (délai 5s)
  - Rapport journalier Telegram à 22h UTC

Usage :
  python backend/d1_signal_engine.py                              # prod
  python backend/d1_signal_engine.py --dry-run                   # simulation
  python backend/d1_signal_engine.py --symbol XAUUSD --scan-now  # test 1 symbole
  python backend/d1_signal_engine.py --dry-run --scan-now        # test tous symboles
"""
from __future__ import annotations

import argparse
import asyncio
import calendar
import json
import math
import logging
import os
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

import aiohttp
import numpy as np
from dotenv import load_dotenv

from config.settings import get_settings
from config.ftmo_rules import CEST, build_rules, server_time
from config.risk_config import D1_DRAWDOWN_RISK_FRACTION, D1_MAX_RISK_FRACTION, FTMO_MAX_DAILY_DD_PCT

# ---------------------------------------------------------------------------
# Logging — dossier dédié
# ---------------------------------------------------------------------------
_log_dir = Path(__file__).parent / "logs"
_log_dir.mkdir(exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[
        logging.StreamHandler(  # UTF-8 pour emojis dans les logs (Windows cp1252 fix)
            open(sys.stdout.fileno(), "w", encoding="utf-8", buffering=1, closefd=False)
        ),
        logging.FileHandler(_log_dir / "d1_signal_engine.log", encoding="utf-8"),
    ],
)
logger = logging.getLogger("d1_engine")

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
ROOT_DIR = Path(__file__).parent.parent
load_dotenv(ROOT_DIR / "secrets.env", override=False)
settings = get_settings()

BRIDGE_URL        = settings.bridge_url
ACCOUNT_BALANCE   = 0.0  # set from MT5 before every scan: lots are never sized on a default
# B11: centralized risk constants (config/risk_config.py) — values unchanged
MAX_RISK_PCT      = D1_MAX_RISK_FRACTION              # 0.01 (fraction)
D1_RISK_STATE     = Path(__file__).resolve().parent / "logs" / "d1_risk_state.json"
MAX_DD_DAILY_PCT  = FTMO_MAX_DAILY_DD_PCT / 100.0     # 0.05 (fraction)
MAX_TOTAL_POSITIONS = 3   # MOD-4: limite globale FTMO
# TÂCHE 3 : groupes corrélés — 1 seul trade autorisé par groupe simultanément
CORRELATED_GROUPS: list[set[str]] = [
    {"US500.cash", "US100.cash"},   # indices US (corrélation >0.85)
    {"EURUSD", "GBPUSD"},   # majors EUR/GBP (corrélation >0.75)
]
CHECK_INTERVAL_S  = 300

# ---------------------------------------------------------------------------
# Edges validés OOS 2023-2026
# ---------------------------------------------------------------------------
EDGES: dict[str, dict[str, Any]] = {
    "US500.cash": {"strategy": "RSI2_MEAN_REVERSION", "timeframe": "D1",
               "rsi_period": 2, "rsi_oversold": 10, "rsi_overbought": 90,
               "sl_atr_multiplier": 1.5, "tp_rr": 2.0, "max_concurrent": 1},
    "XAUUSD": {"strategy": "EMA_TREND_PULLBACK", "timeframe": "D1",
               "ema_fast": 20, "ema_slow": 50, "rsi_filter": 50,
               "sl_atr_multiplier": 2.0, "tp_rr": 3.0, "max_concurrent": 1},
    "GBPUSD": {"strategy": "RSI2_MEAN_REVERSION", "timeframe": "D1",
               "rsi_period": 2, "rsi_oversold": 15, "rsi_overbought": 85,
               "sl_atr_multiplier": 1.5, "tp_rr": 2.0, "max_concurrent": 1},
    "EURUSD": {"strategy": "BOLLINGER_REVERSION", "timeframe": "D1",
               "bb_period": 20, "bb_std": 2.0, "sl_atr_multiplier": 1.5,
               "tp_middle_band": True, "max_concurrent": 1},
    "USDJPY": {"strategy": "EMA_TREND_PULLBACK", "timeframe": "D1",
               "ema_fast": 10, "ema_slow": 30, "rsi_filter": 50,
               "sl_atr_multiplier": 1.5, "tp_rr": 2.5, "max_concurrent": 1},
    "US100.cash": {"strategy": "RSI2_MEAN_REVERSION", "timeframe": "D1",
               "rsi_period": 2, "rsi_oversold": 10, "rsi_overbought": 90,
               "sl_atr_multiplier": 2.0, "tp_rr": 2.0, "max_concurrent": 1},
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


# MOD-1: last_d1_ts et last_d1_date déplacés dans DailyState — plus de _last_scanned_date global
@dataclass
class DailyState:
    """Tracks daily drawdown, trade count, and D1 candle detection state."""
    date: str = field(default_factory=lambda: datetime.now(timezone.utc).strftime("%Y-%m-%d"))
    realized_pnl: float = 0.0
    trades_sent: int = 0
    symbols_traded: set[str] = field(default_factory=set)
    last_d1_ts: int = 0        # MOD-1: timestamp de la dernière bougie scannée
    last_d1_date: str = ""     # MOD-1: date de la dernière bougie scannée
    report_sent_today: bool = False  # FIX-1: garde-fou contre double envoi rapport 22h
    dd_blocked_notified: bool = False       # FIX-11: anti-spam telegram DD block
    maxpos_blocked_notified: bool = False   # FIX-11: anti-spam telegram max-positions block

    def reset_if_new_day(self) -> None:
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if self.date != today:
            logger.info(f"New day {today} — reset daily state (prev PnL: {self.realized_pnl:+.2f})")
            self.date = today
            self.realized_pnl = 0.0
            self.trades_sent = 0
            self.symbols_traded.clear()
            self.report_sent_today = False      # FIX-1: réinitialiser chaque nouvelle journée
            self.dd_blocked_notified = False    # FIX-11: réinitialiser
            self.maxpos_blocked_notified = False  # FIX-11: réinitialiser

    @property
    def dd_pct(self) -> float:
        return abs(min(self.realized_pnl, 0.0)) / ACCOUNT_BALANCE if ACCOUNT_BALANCE > 0 else 0.0


# ---------------------------------------------------------------------------
# HTTP helpers
# ---------------------------------------------------------------------------
async def _get(session: aiohttp.ClientSession, path: str, **params: Any) -> dict | list | None:
    try:
        async with session.get(
            f"{BRIDGE_URL}{path}", params=params, timeout=aiohttp.ClientTimeout(total=15)
        ) as r:
            if r.status == 200:
                return await r.json()
            logger.warning(f"GET {path} → {r.status}")
    except Exception as exc:
        logger.error(f"GET {path} failed: {exc}")
    return None


async def _post(session: aiohttp.ClientSession, path: str, payload: dict,
                timeout: int = 20) -> dict | None:
    url = f"{BRIDGE_URL}{path}"
    try:
        async with session.post(url, json=payload, timeout=aiohttp.ClientTimeout(total=timeout)) as r:
            text = await r.text()
            if r.status not in (200, 201):
                logger.error("POST %s → %s: %s", path, r.status, text[:200])
                return None
            try:
                return json.loads(text)
            except Exception:
                logger.error("POST %s → non-JSON response: %s", path, text[:200])
                return None
    except Exception as exc:
        logger.error(f"POST {path} failed: {exc}")
    return None


# ---------------------------------------------------------------------------
# Telegram
# ---------------------------------------------------------------------------
async def telegram_send(session: aiohttp.ClientSession, text: str) -> None:
    if not settings.telegram_notifications_enabled:
        return
    try:
        async with session.post(
            f"{settings.telegram_api_base}/sendMessage",
            json={"chat_id": settings.telegram_chat_id, "text": text, "parse_mode": "HTML"},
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
    """POST /mt5/rates → {"success": True, "rates": [{time,open,high,low,close,tick_volume}]}"""
    data = await _post(session, "/mt5/rates", {"symbol": symbol, "timeframe": timeframe, "count": count})
    if not data or not data.get("success") or "rates" not in data:
        logger.warning(f"{symbol}: réponse rates invalide — {data}")
        return None
    raw = data["rates"]
    if len(raw) < 50:
        logger.warning(f"{symbol}: pas assez de barres D1 ({len(raw)})")
        return None
    try:
        return np.array(
            [(int(b["time"]), float(b["open"]), float(b["high"]), float(b["low"]),
              float(b["close"]), float(b.get("tick_volume", b.get("volume", 0)))) for b in raw],
            dtype=[("time", np.int64), ("open", float), ("high", float),
                   ("low", float), ("close", float), ("volume", float)],
        )
    except (KeyError, TypeError, ValueError) as exc:
        logger.error(f"{symbol}: format rates invalide — {exc}")
        return None


async def fetch_open_positions(session: aiohttp.ClientSession) -> list[dict] | None:
    """GET /mt5/positions → {"success": bool, "positions": [...]}. None on failure: unknown is not "no position"."""
    data = await _get(session, "/mt5/positions")
    if data and isinstance(data, dict) and data.get("success"):
        return data.get("positions", [])
    logger.error("Positions MT5 indisponibles")
    return None


async def fetch_history_deals(session: aiohttp.ClientSession, hours_back: int = 24) -> list[dict]:
    """POST /mt5/history_deals body: {"hours_back": int} → {"success": bool, "deals": [...]}"""
    data = await _post(session, "/mt5/history_deals", {"hours_back": hours_back})
    if data and isinstance(data, dict) and data.get("success"):
        return data.get("deals", [])
    return []


async def fetch_account_balance(session: aiohttp.ClientSession) -> float | None:
    """GET /mt5/account → real MT5 balance, or None: an assumed balance would size lots wrongly."""
    data = await _get(session, "/mt5/account")
    if data and isinstance(data, dict) and data.get("success"):
        bal = float(data.get("balance") or 0)
        if bal > 0:
            logger.info(f"Balance récupérée depuis MT5 : ${bal:,.2f}")
            return bal
    logger.error("Balance MT5 indisponible")
    return None


# ---------------------------------------------------------------------------
# Indicators (pure numpy)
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
    gain, loss = np.where(delta > 0, delta, 0.0), np.where(delta < 0, -delta, 0.0)
    avg_g, avg_l = np.full(len(close), np.nan), np.full(len(close), np.nan)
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


def calc_atr(bars: np.ndarray, period: int = 14) -> float | None:
    hi, lo, cl = bars["high"], bars["low"], bars["close"]
    tr = np.maximum(hi[1:] - lo[1:], np.maximum(abs(hi[1:] - cl[:-1]), abs(lo[1:] - cl[:-1])))
    if len(tr) < period:
        return float(np.mean(tr)) if len(tr) > 0 else None
    return float(np.mean(tr[-period:]))


def calc_bollinger(
    close: np.ndarray, period: int = 20, std_mult: float = 2.0
) -> tuple[float, float, float]:
    if len(close) < period:
        return np.nan, np.nan, np.nan
    mid = float(close[-period:].mean())
    std = float(close[-period:].std(ddof=0))
    return mid + std_mult * std, mid, mid - std_mult * std


# ---------------------------------------------------------------------------
# Lot sizing (FTMO 2% rule)
# ---------------------------------------------------------------------------
def d1_risk_fraction(balance: float) -> float:
    """1 % of balance, 0.5 % once below the first balance seen (kept across restarts)."""
    try:
        initial = json.loads(D1_RISK_STATE.read_text(encoding="utf-8"))["initial_balance"]
    except FileNotFoundError:
        D1_RISK_STATE.parent.mkdir(parents=True, exist_ok=True)
        D1_RISK_STATE.write_text(json.dumps({"initial_balance": balance}), encoding="utf-8")
        initial = balance
    except Exception as exc:
        logger.error(f"D1 risk state unreadable ({exc}): using the drawdown risk")
        return D1_DRAWDOWN_RISK_FRACTION
    return MAX_RISK_PCT if balance >= initial else D1_DRAWDOWN_RISK_FRACTION


def calc_lot_size(entry: float, sl: float, sym_info: dict, risk_amount: float) -> float:
    """Sizing via trade_tick_value / trade_tick_size depuis POST /mt5/symbol_info."""
    sl_pips = abs(entry - sl)
    if sl_pips <= 0:
        return 0.0
    tick_value = float(sym_info.get("trade_tick_value", 10.0))
    tick_size  = float(sym_info.get("trade_tick_size", 0.0001))
    vol_min    = float(sym_info.get("volume_min", 0.01))
    if vol_min <= 0:  # FIX-10: éviter ZeroDivisionError
        vol_min = 0.01
    if tick_size <= 0 or tick_value <= 0:
        return 0.0  # unknown risk: refused rather than guessed
    pips_dist = sl_pips / tick_size
    vol_step = float(sym_info.get("volume_step", vol_min)) or vol_min
    if vol_step <= 0:
        vol_step = vol_min

    lot = risk_amount / (pips_dist * tick_value)
    lot = math.floor(round(lot / vol_step, 8)) * vol_step  # down, never above the risk cap

    # Respect broker precision derived from volume_step (not always 2 decimals)
    step_txt = f"{vol_step:.10f}".rstrip("0")
    decimals = len(step_txt.split(".")[1]) if "." in step_txt else 0

    clamped = round(max(vol_min, min(10.0, lot)), decimals)
    # The broker's minimum must not override the risk limit (same rule as the M15 engine).
    return clamped if clamped * pips_dist * tick_value <= risk_amount * (1 + 1e-6) else 0.0


# ---------------------------------------------------------------------------
# Strategies
# ---------------------------------------------------------------------------
def signal_rsi2(bars: np.ndarray, cfg: dict) -> Signal | None:
    close = bars["close"]
    rsi = calc_rsi(close, period=cfg["rsi_period"])
    atr = calc_atr(bars)
    if atr is None or atr <= 0:
        return None
    last_rsi = rsi[-1]
    if np.isnan(last_rsi):
        return None
    entry, sl_dist = close[-1], atr * cfg["sl_atr_multiplier"]
    if last_rsi < cfg["rsi_oversold"]:
        return Signal("", "BUY", entry, entry - sl_dist, entry + sl_dist * cfg["tp_rr"],
                      0.0, "RSI2_MR", f"RSI2={last_rsi:.1f} < {cfg['rsi_oversold']} | ATR={atr:.5f}")
    if last_rsi > cfg["rsi_overbought"]:
        return Signal("", "SELL", entry, entry + sl_dist, entry - sl_dist * cfg["tp_rr"],
                      0.0, "RSI2_MR", f"RSI2={last_rsi:.1f} > {cfg['rsi_overbought']} | ATR={atr:.5f}")
    return None


def signal_ema_pullback(bars: np.ndarray, cfg: dict) -> Signal | None:
    close = bars["close"]
    ema_f, ema_s = _ema(close, cfg["ema_fast"]), _ema(close, cfg["ema_slow"])
    rsi, atr = calc_rsi(close, period=14), calc_atr(bars)
    if atr is None or atr <= 0:
        return None
    ef, es, r = ema_f[-1], ema_s[-1], rsi[-1]
    if np.isnan(ef) or np.isnan(es) or np.isnan(r):
        return None
    entry, sl_dist = close[-1], atr * cfg["sl_atr_multiplier"]
    # MOD-2: tolérance ±0.5% autour de l'EMA rapide pour capter les pullbacks proches
    ema_tol = ef * 0.005
    reason_base = f"EMA{cfg['ema_fast']}/{cfg['ema_slow']} pullback | RSI={r:.1f}"
    if ef > es and entry < (ef + ema_tol) and r > cfg["rsi_filter"]:
        return Signal("", "BUY", entry, entry - sl_dist, entry + sl_dist * cfg["tp_rr"],
                      0.0, "EMA_PULLBACK", f"Uptrend {reason_base}")
    if ef < es and entry > (ef - ema_tol) and r < (100 - cfg["rsi_filter"]):
        return Signal("", "SELL", entry, entry + sl_dist, entry - sl_dist * cfg["tp_rr"],
                      0.0, "EMA_PULLBACK", f"Downtrend {reason_base}")
    return None


def signal_bollinger(bars: np.ndarray, cfg: dict) -> Signal | None:
    close = bars["close"]
    upper, middle, lower = calc_bollinger(close, cfg["bb_period"], cfg["bb_std"])
    atr = calc_atr(bars)
    if atr is None or atr <= 0:
        return None
    if np.isnan(upper):
        return None
    entry, sl_dist = close[-1], atr * cfg["sl_atr_multiplier"]
    use_mid = cfg.get("tp_middle_band")
    if entry < lower:
        return Signal("", "BUY", entry, entry - sl_dist, middle if use_mid else entry + sl_dist * 2.0,
                      0.0, "BB_REVERSION", f"Close {entry:.5f} < lower {lower:.5f} | mid={middle:.5f}")
    if entry > upper:
        return Signal("", "SELL", entry, entry + sl_dist, middle if use_mid else entry - sl_dist * 2.0,
                      0.0, "BB_REVERSION", f"Close {entry:.5f} > upper {upper:.5f} | mid={middle:.5f}")
    return None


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
    # Anti look-ahead (B4): the last bar returned by MT5 is the still-forming
    # D1 candle (the scan fires right after its open at 00:00 UTC). Indicators
    # must be computed on CLOSED bars only, i.e. up to yesterday's bar.
    closed_bars = bars[:-1] if len(bars) > 1 else bars
    sig = fn(closed_bars, cfg)
    if sig:
        sig.symbol = symbol
    return sig


# ---------------------------------------------------------------------------
# FTMO safety checks
# ---------------------------------------------------------------------------
def current_d1_key() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


# MOD-3: remplace is_sunday() — protection étendue vendredi soir + lundi matin
def is_dangerous_session() -> bool:
    """True si session dangereuse pour FTMO (gap week-end, ouverture lundi)."""
    now = datetime.now(timezone.utc)
    wd, h = now.weekday(), now.hour
    if wd == 4 and h >= 20:   # vendredi après 20h UTC
        logger.info("Session dangereuse : vendredi après 20h UTC — skip")
        return True
    if wd == 0 and h < 2:     # lundi avant 2h UTC
        logger.info("Session dangereuse : lundi avant 2h UTC — skip")
        return True
    if wd in (5, 6):           # FIX-7: samedi + dimanche (marchés fermés)
        return True
    return False


def symbol_already_in_position(positions: list[dict], symbol: str) -> bool:
    return any(p.get("symbol") == symbol for p in positions)


async def check_ftmo_daily_dd(session: aiohttp.ClientSession, state: DailyState) -> bool:
    """Same limits as the live engine (config/ftmo_rules.py). False when they cannot be checked."""
    state.reset_if_new_day()
    # FIX-2: appel direct pour distinguer échec API vs 0 deals
    data = await _post(session, "/mt5/history_deals", {"hours_back": 48})
    account = await _get(session, "/mt5/account")
    if not data or not data.get("success") or not isinstance(account, dict) or account.get("balance") is None:
        logger.warning("Impossible de vérifier le DD FTMO — trades suspendus par précaution")
        return False
    # Deal times are on the server clock; FTMO's day starts at midnight CE(S)T.
    midnight = datetime.now(CEST).replace(hour=0, minute=0, second=0, microsecond=0)
    since = calendar.timegm(server_time(midnight).timetuple())
    deals = [d for d in data.get("deals", []) if isinstance(d, dict) and int(d.get("time", 0)) >= since]
    state.realized_pnl = sum(float(d.get("profit", 0)) + float(d.get("swap", 0)) + float(d.get("commission", 0)) for d in deals)
    balance = float(account["balance"])
    status = build_rules(get_settings()).evaluate(
        balance=balance,
        equity=float(account.get("equity", balance)),
        day_start_balance=balance - state.realized_pnl,
    )
    if not status["allowed"]:
        logger.warning(f"FTMO: {status['reason']} — bloqué")
        return False
    logger.debug(f"FTMO DD: PnL={state.realized_pnl:+.2f} perte du jour={status['daily_loss']:.2f} — OK")
    return True


# ---------------------------------------------------------------------------
# Order execution
# ---------------------------------------------------------------------------
def _fmt_price(p: float) -> str:
    return f"{p:.8f}".rstrip("0").rstrip(".")


async def execute_signal(
    session: aiohttp.ClientSession, sig: Signal, state: DailyState, dry_run: bool = False
) -> bool:
    """Envoie l'ordre. Retry 2x avec délai 5s. Retourne True si succès."""
    payload: dict[str, Any] = {
        "symbol": sig.symbol,
        "type": sig.direction,
        "lot_size": sig.lot_size,
        # Keep raw prices (bridge/broker enforce symbol precision). Avoid hard-coded 5 decimals.
        "sl": float(sig.sl),
        "tp": float(sig.tp),
        "comment": f"D1_{sig.strategy}",
    }
    if dry_run:
        logger.info(f"[DRY-RUN] {sig.symbol} {sig.direction} lot={sig.lot_size} "
                    f"SL={_fmt_price(sig.sl)} TP={_fmt_price(sig.tp)} | {sig.reason}")
        return True
    result: dict | None = None
    for attempt in range(1, 3):
        result = await _post(session, "/mt5/trade", payload)
        if result and result.get("success"):
            state.trades_sent += 1
            state.symbols_traded.add(sig.symbol)
            logger.info(f"ORDER OK: {sig.symbol} {sig.direction} lot={sig.lot_size} "
                        f"order={result.get('order', '?')} | {sig.reason}")
            return True
        logger.warning(f"Tentative {attempt}/2 échouée {sig.symbol}: {result}")
        if attempt < 2:
            await asyncio.sleep(5)
    logger.error(f"ORDER FAILED après 2 tentatives: {sig.symbol} — {result}")
    return False


# ---------------------------------------------------------------------------
# Telegram helpers
# ---------------------------------------------------------------------------
def fmt_signal_msg(sig: Signal) -> str:
    arrow = "📈" if sig.direction == "BUY" else "📉"
    return (f"{arrow} <b>{sig.symbol} {sig.direction}</b>\n"
            f"Strategy : {sig.strategy}\nEntry : {_fmt_price(sig.entry)}\n"
            f"SL : {_fmt_price(sig.sl)}\nTP : {_fmt_price(sig.tp)}\nLot : {sig.lot_size}\nReason : {sig.reason}")


# MOD-5: rapport journalier
async def send_daily_report(session: aiohttp.ClientSession, state: DailyState) -> None:
    """Envoie un bilan journalier à 22h UTC."""
    positions = await fetch_open_positions(session) or []
    deals     = await fetch_history_deals(session, hours_back=24)
    closed    = [d for d in deals if isinstance(d, dict) and d.get("profit") is not None]
    wins      = [d for d in closed if float(d.get("profit", 0)) > 0]
    losses    = [d for d in closed if float(d.get("profit", 0)) < 0]
    total_pnl = sum(float(d.get("profit", 0)) for d in closed)
    win_rate  = len(wins) / len(closed) * 100 if closed else 0
    pos_lines = ""  # TÂCHE 4 : détail positions ouvertes
    for p in positions:
        pt = p.get("type", "?"); arrow = "📈" if pt == "BUY" else "📉"
        pnl = float(p.get("profit", 0) or 0); sw = float(p.get("swap", 0) or 0)
        pos_lines += (f"  {arrow} {p.get('symbol','?')} {pt} {p.get('volume','?')}L "
                      f"@ {p.get('price_open','?')}\n"
                      f"     SL={p.get('sl','?')} TP={p.get('tp','?')}\n"
                      f"     PnL={pnl:+.2f}$ | Swap={sw:.2f}$\n")
    if pos_lines:
        pos_lines = "\n\n📂 <b>Positions ouvertes :</b>\n" + pos_lines
    msg = (
        f"📊 <b>Rapport journalier — {state.date}</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"Trades fermés : {len(closed)}\n"
        f"Wins / Losses : {len(wins)} / {len(losses)}\n"
        f"Win rate      : {win_rate:.0f}%\n"
        f"PnL réalisé   : {total_pnl:+.2f} USD\n"
        f"DD journalier : {state.dd_pct:.2%}\n"
        f"Positions open: {len(positions)}\n"
        f"Balance départ: ${ACCOUNT_BALANCE:,.2f}{pos_lines}"
    )
    await telegram_send(session, msg)
    logger.info(f"Rapport journalier envoyé — PnL={total_pnl:+.2f} WR={win_rate:.0f}%")


# TÂCHE 2 : Trailing Stop Loss sur positions ouvertes
async def manage_open_positions(
    session: aiohttp.ClientSession, positions: list[dict], dry_run: bool = False,
) -> None:
    """Trailing SL : si profit >= 1×ATR(D1) → déplace SL à current ± 1×ATR."""
    for pos in positions:
        symbol, ticket = pos.get("symbol", ""), pos.get("ticket")
        pos_type = pos.get("type", "")
        entry   = float(pos.get("price_open", 0) or 0)
        current = float(pos.get("price_current", entry) or entry)
        sl_cur  = float(pos.get("sl", 0) or 0)
        if not symbol or not ticket or entry <= 0:
            continue
        bars = await fetch_rates(session, symbol, "D1", count=50)
        if bars is None:
            continue
        atr = calc_atr(bars, period=14)
        if atr is None or atr <= 0:
            continue
        new_sl: float | None = None
        if pos_type == "BUY":
            if (current - entry) / atr >= 1.0:
                candidate = round(current - atr, 5)
                if candidate > sl_cur:
                    new_sl = candidate
        elif pos_type == "SELL":
            if (entry - current) / atr >= 1.0:
                candidate = round(current + atr, 5)
                if sl_cur == 0 or candidate < sl_cur:
                    new_sl = candidate
        if new_sl is None:
            continue
        logger.info(f"TRAIL SL : {symbol} #{ticket} {pos_type} | "
                    f"entry={entry:.5f} cur={current:.5f} | "
                    f"SL {sl_cur:.5f}→{new_sl:.5f} (ATR={atr:.5f})")
        if dry_run:
            logger.info(f"[DRY-RUN] TRAIL SL {symbol} #{ticket} → {new_sl:.5f}")
            continue
        # NOTE: /mt5/modify_position absent du bridge actuel
        # Ajouter cet endpoint dans mt5_bridge_service.py pour activer le trailing SL réel
        result = await _post(session, "/mt5/modify_position", {"ticket": ticket, "sl": new_sl})
        if result and result.get("success"):
            logger.info(f"TRAIL OK : {symbol} #{ticket} → SL={new_sl:.5f}")
        else:
            logger.warning(f"TRAIL FAIL : {symbol} #{ticket} → {result}")


# TÂCHE 3 : Filtre de corrélation entre symboles
def is_correlated_blocked(symbol: str, open_positions: list[dict]) -> bool:
    """Retourne True si un actif corrélé est déjà en position ouverte."""
    open_syms = {p.get("symbol") for p in open_positions}
    for group in CORRELATED_GROUPS:
        if symbol in group:
            already = (group & open_syms) - {symbol}  # FIX-5: parenthèses explicites
            if already:
                logger.info(f"{symbol} : bloqué par corrélation — "
                            f"déjà en position sur : {', '.join(already)}")
                return True
    return False


# ---------------------------------------------------------------------------
# Main scan
# ---------------------------------------------------------------------------
async def scan_once(
    session: aiohttp.ClientSession,
    state: DailyState,
    active_edges: dict[str, dict[str, Any]],
    dry_run: bool = False,
    target_symbol: str | None = None,
) -> int:
    """Scan D1. Retourne timestamp dernière bougie (0 si rien scanné)."""
    # MOD-3: protection étendue (remplace is_sunday)
    if is_dangerous_session():
        logger.info("Session dangereuse détectée — pas de trading")
        return 0

    global ACCOUNT_BALANCE
    balance = await fetch_account_balance(session)
    if balance is None:
        logger.error("Scan annulé : aucun lot n'est calculé sans balance MT5 réelle")
        return 0
    ACCOUNT_BALANCE = balance

    if not await check_ftmo_daily_dd(session, state):
        # FIX-11: 1 seul telegram par jour pour éviter le spam si scan retry
        if not state.dd_blocked_notified:
            await telegram_send(session, "⛔ FTMO: DD journalier atteint ou API injoignable — trading suspendu")
            state.dd_blocked_notified = True
        return 0

    open_positions = await fetch_open_positions(session)
    if open_positions is None:
        logger.error("Scan annulé : exposition inconnue")
        return 0
    # NOTE: manage_open_positions déplacé dans la boucle principale (toutes les 5 min)

    # MOD-4: limite globale de positions
    if len(open_positions) >= MAX_TOTAL_POSITIONS and not dry_run:
        logger.info(f"Max positions atteint ({len(open_positions)}/{MAX_TOTAL_POSITIONS}) — scan annulé")
        if not state.maxpos_blocked_notified:
            await telegram_send(session,
                f"ℹ️ Max {MAX_TOTAL_POSITIONS} positions ouvertes — aucun nouveau trade ce cycle")
            state.maxpos_blocked_notified = True
        return 0

    signals_sent: list[str] = []
    scanned: list[str] = []
    last_bar_ts: int = 0
    symbols_to_scan: dict[str, dict[str, Any]] = (  # TÂCHE 1 : active_edges validés
        {target_symbol: active_edges[target_symbol]}
        if target_symbol and target_symbol in active_edges else dict(active_edges)
    )

    for symbol, cfg in symbols_to_scan.items():
        scanned.append(symbol)
        if symbol_already_in_position(open_positions, symbol) and not dry_run:
            logger.debug(f"{symbol}: déjà en position, skip")
            continue
        if is_correlated_blocked(symbol, open_positions) and not dry_run:  # TÂCHE 3
            continue
        sym_pos = [p for p in open_positions if p.get("symbol") == symbol]
        if len(sym_pos) >= cfg["max_concurrent"]:
            logger.debug(f"{symbol}: max_concurrent={cfg['max_concurrent']} atteint")
            continue

        bars = await fetch_rates(session, symbol, cfg["timeframe"], count=250)
        if bars is None:
            continue
        bar_ts = int(bars["time"][-1])
        if bar_ts > last_bar_ts:
            last_bar_ts = bar_ts

        sig = compute_signal(symbol, bars, cfg)
        if sig is None:
            logger.debug(f"{symbol}: aucun signal")
            continue

        sym_info = await _post(session, "/mt5/symbol_info", {"symbol": symbol})
        if not sym_info or not sym_info.get("success"):
            logger.warning(f"{symbol}: impossible de récupérer symbol_info, skip")
            continue

        # The order fills at the market, up to a day after the close that gave the signal.
        market = float(sym_info.get("ask" if sig.direction == "BUY" else "bid") or 0)
        if market <= 0 or ((market <= sig.sl) if sig.direction == "BUY" else (market >= sig.sl)):
            logger.warning(f"{symbol}: prix {market} absent ou déjà au-delà du SL {sig.sl}, skip")
            continue
        sizing_entry = market if abs(market - sig.sl) > abs(sig.entry - sig.sl) else sig.entry
        sig.lot_size = calc_lot_size(sizing_entry, sig.sl, sym_info, ACCOUNT_BALANCE * d1_risk_fraction(ACCOUNT_BALANCE))
        if sig.lot_size <= 0:
            logger.warning(f"{symbol}: lot size invalide, skip")
            continue

        # ── Sentiment filter (Tâche 1 — FinDPO-lite) ─────────────────────
        # Même politique que le moteur M15 : BLOCK → skip, REDUCE → lot ×0.5
        try:
            from sentiment_filter import get_sentiment_filter
            sentiment = await get_sentiment_filter().evaluate(
                symbol=symbol,
                direction=sig.direction,
                strategy_name=f"D1_{sig.strategy}",
            )
            if sentiment["decision"] == "BLOCK":
                logger.warning(
                    f"🚫 Sentiment BLOCK: {symbol} {sig.direction} "
                    f"score={sentiment['score']:+.2f} ({sentiment['reason']})"
                )
                await telegram_send(
                    session,
                    f"🚫 {symbol} {sig.direction} bloqué par filtre sentiment "
                    f"(score {sentiment['score']:+.2f})",
                )
                continue
            if sentiment["decision"] == "REDUCE":
                vol_min = float(sym_info.get("volume_min", 0.01))
                sig.lot_size = max(
                    vol_min, round(sig.lot_size * sentiment["volume_multiplier"], 2)
                )
                logger.info(
                    f"📉 Sentiment REDUCE ×{sentiment['volume_multiplier']}: "
                    f"{symbol} lot→{sig.lot_size} (score={sentiment['score']:+.2f})"
                )
        except Exception as e:
            logger.warning(f"Sentiment filter error: {e} — trade bloqué par précaution")
            continue

        logger.info(f"SIGNAL: {symbol} {sig.direction} | lot={sig.lot_size} | "
                    f"SL={sig.sl:.5f} TP={sig.tp:.5f} | {sig.reason}")
        await telegram_send(session, fmt_signal_msg(sig))

        ok = await execute_signal(session, sig, state, dry_run=dry_run)
        if ok:
            signals_sent.append(f"{symbol} {sig.direction}")
        else:
            await telegram_send(session, f"❌ Ordre {symbol} {sig.direction} ECHOUE — voir logs")

    if signals_sent:
        await telegram_send(session, "✅ Trades envoyés:\n" + "\n".join(f"  • {s}" for s in signals_sent))
    logger.info(f"Scan terminé — {len(scanned)} symboles, {len(signals_sent)} signal(s)")
    return last_bar_ts


# TÂCHE 1 : Validation des symboles au démarrage
async def validate_symbols(session: aiohttp.ClientSession, target_symbol: str | None = None) -> dict[str, dict[str, Any]]:
    """Vérifie les symboles via /mt5/symbol_info. Retourne les symboles valides."""
    valid: dict[str, dict[str, Any]] = {}

    if target_symbol:
        cfg = EDGES.get(target_symbol)
        if cfg is None:
            logger.error(f"Symbole cible inconnu dans EDGES: {target_symbol}")
            return {}
        symbols_to_check = [(target_symbol, cfg)]
    else:
        symbols_to_check = list(EDGES.items())

    for symbol, cfg in symbols_to_check:
        info = await _post(session, "/mt5/symbol_info", {"symbol": symbol})

        # Distinguish connectivity failure from invalid symbol mapping
        if info and str(info.get("detail", "")).lower().startswith("mt5 not connected"):
            logger.error("MT5 non connecté — validation des symboles impossible")
            return {}

        if info and info.get("success"):
            valid[symbol] = cfg
            logger.info(f"✅ Symbole validé : {symbol}")
        else:
            logger.warning(f"⚠️  Symbole INVALIDE : {symbol} — introuvable chez ce broker. "
                           f"Corrige la clé dans EDGES{{}} (ex: SP500, US500, NASDAQ...)")

    if not valid:
        logger.error("AUCUN symbole valide — vérifier connexion MT5 et noms dans EDGES{}")
    return valid


# ---------------------------------------------------------------------------
# Engine principale
# ---------------------------------------------------------------------------
async def run_engine(dry_run: bool = False, target_symbol: str | None = None) -> None:
    global ACCOUNT_BALANCE
    # MOD-1: état de détection D1 dans DailyState — plus de _last_scanned_date global
    state = DailyState()

    logger.info("=" * 60)
    logger.info("D1 Signal Engine démarré")
    logger.info(f"Bridge : {BRIDGE_URL} | Dry-run : {dry_run}")
    logger.info(f"Symboles : {list(EDGES.keys()) if not target_symbol else [target_symbol]}")
    logger.info("=" * 60)

    connector = aiohttp.TCPConnector(limit=10, ttl_dns_cache=300)
    async with aiohttp.ClientSession(connector=connector) as session:
        ACCOUNT_BALANCE = await fetch_account_balance(session) or 0.0
        active_edges = await validate_symbols(session, target_symbol=target_symbol)  # TÂCHE 1
        if not active_edges:
            logger.error("Arrêt engine : aucun symbole valide")
            await telegram_send(session, "🚨 Engine arrêté : aucun symbole valide dans MT5")
            return
        mode_str = " [DRY-RUN]" if dry_run else ""
        display_symbols = list(active_edges.keys())
        await telegram_send(session,
            f"🚀 D1 Signal Engine démarré{mode_str}\n"
            f"Symboles : {', '.join(display_symbols)}\n"
            f"Balance  : ${ACCOUNT_BALANCE:,.2f} | Bridge : {BRIDGE_URL}\n"
            f"🔍 Actifs ({len(active_edges)}/{len(EDGES)}) : {', '.join(display_symbols)}"
        )

        while True:
            try:
                current_key = current_d1_key()
                # MOD-1: comparaison sur state.last_d1_date (plus de _last_scanned_date)
                if current_key != state.last_d1_date:
                    logger.info(f"Nouvelle bougie D1 détectée : {current_key}")
                    new_ts = await scan_once(session, state, active_edges,
                                             dry_run=dry_run, target_symbol=target_symbol)
                    # FIX-3+9: marquer APRÈS scan réussi uniquement (new_ts > 0)
                    # Si exception → retry au cycle suivant (FIX-3)
                    # Si bloqué (session/DD/maxpos) → retry aussi (FIX-9)
                    if new_ts > 0:
                        state.last_d1_date = current_key
                        if new_ts > state.last_d1_ts:
                            state.last_d1_ts = new_ts
                            logger.debug(f"Timestamp D1 mis à jour : {state.last_d1_ts}")
                else:
                    logger.debug(f"Pas de nouvelle bougie D1 (dernière : {state.last_d1_date})")

                # TÂCHE 2: trailing SL toutes les 5 min (indépendant du scan D1)
                trail_positions = await fetch_open_positions(session)
                if trail_positions:
                    await manage_open_positions(session, trail_positions, dry_run=dry_run)

                # FIX-8: sleep + rapport DANS le try/except (crash-safe)
                await asyncio.sleep(CHECK_INTERVAL_S)

                # MOD-5 / FIX-1: rapport journalier à 22h UTC, 1 seul envoi/jour
                now_utc = datetime.now(timezone.utc)
                # FIX-4: fenêtre élargie (< 10 au lieu de < 5)
                if now_utc.hour == 22 and now_utc.minute < 10 and not state.report_sent_today:
                    await send_daily_report(session, state)
                    state.report_sent_today = True

            except KeyboardInterrupt:
                logger.info("Arrêt demandé (Ctrl+C)")
                await telegram_send(session, "🛑 D1 Signal Engine arrêté manuellement")
                break
            except Exception as exc:
                logger.exception(f"Erreur boucle principale: {exc}")
                await telegram_send(session, f"⚠️ Erreur engine: {exc}")
                await asyncio.sleep(CHECK_INTERVAL_S)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main() -> None:
    parser = argparse.ArgumentParser(description="D1 Signal Engine — FTMO Trading Bot")
    parser.add_argument("--dry-run", action="store_true",
                        help="Simulation : calcule les signaux sans envoyer d'ordres réels")
    parser.add_argument("--symbol", type=str, default=None,
                        help="Tester un seul symbole (ex: XAUUSD)")
    parser.add_argument("--scan-now", action="store_true",
                        help="Lancer un scan immédiat sans attendre la prochaine bougie D1")
    args = parser.parse_args()

    if args.symbol and args.symbol not in EDGES:
        print(f"Symbole inconnu: {args.symbol}. Valides: {list(EDGES.keys())}")
        sys.exit(1)

    if args.scan_now:
        async def _one_shot() -> None:
            global ACCOUNT_BALANCE
            state = DailyState()
            async with aiohttp.ClientSession() as session:
                ACCOUNT_BALANCE = await fetch_account_balance(session) or 0.0
                active_edges = await validate_symbols(session, target_symbol=args.symbol)
                if not active_edges:
                    logger.error("Aucun symbole valide — abandon")
                    return
                # TÂCHE 2: trailing SL sur positions existantes
                positions = await fetch_open_positions(session)
                if positions:
                    await manage_open_positions(session, positions, dry_run=args.dry_run)
                await scan_once(
                    session, state, active_edges,
                    dry_run=args.dry_run,
                    target_symbol=args.symbol,
                )
        asyncio.run(_one_shot())
    else:
        asyncio.run(run_engine(dry_run=args.dry_run, target_symbol=args.symbol))


if __name__ == "__main__":
    main()

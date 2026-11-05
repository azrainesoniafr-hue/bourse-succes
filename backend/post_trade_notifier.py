#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Post-Trade Notifier
===================
Envoie une analyse complète multi-timeframe sur Telegram après la clôture
d'un trade (TP ou SL) et sauvegarde JSON + TXT dans le dossier executed-trade/.

Appelé depuis live_trading_engine._log_closed_trade() en remplacement de
_send_telegram_closed_trade().
"""

import html
import json
import logging
import asyncio
import aiohttp
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Any, Optional, List

from config.settings import get_settings

logger = logging.getLogger(__name__)
_settings = get_settings()

# ── Dossier de sortie ────────────────────────────────────────────────────────
PROJECT_ROOT = Path(__file__).parent.parent
EXECUTED_TRADE_DIR = PROJECT_ROOT / "executed-trade"
EXECUTED_TRADE_DIR.mkdir(exist_ok=True)


# ── Config Telegram (mirroir de live_trading_engine) ─────────────────────────
def _telegram_message_url() -> Optional[str]:
    if not _settings.telegram_notifications_enabled:
        return None
    return f"{_settings.telegram_api_base}/sendMessage"


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def _dp(symbol: str) -> int:
    s = symbol.upper()
    if "JPY" in s:   return 3
    if "XAU" in s:   return 2
    if "XAG" in s:   return 3
    if "BTC" in s:   return 2
    if "ETH" in s:   return 2
    if any(x in s for x in ("US30", "US100", "US500", "NAS", "SP5")): return 1
    return 5


def _pips(entry: float, exit_p: float, symbol: str) -> str:
    try:
        from paper_trading.paper_engine import _pip_size
        ps = _pip_size(symbol)
        return f"{abs(exit_p - entry) / ps:.1f}"
    except Exception:
        return "N/A"


def _duration(open_time, close_time) -> str:
    try:
        if isinstance(open_time, str):
            open_time = datetime.fromisoformat(open_time)
        if isinstance(close_time, str):
            close_time = datetime.fromisoformat(close_time)
        if open_time and close_time:
            delta = close_time - open_time
            total = int(delta.total_seconds())
            h, rem = divmod(total, 3600)
            m, s   = divmod(rem, 60)
            if h > 0:
                return f"{h}h{m:02d}m"
            return f"{m}m{s:02d}s"
    except Exception:
        pass
    return "N/A"


def _calc_rr(entry: float, sl: float, tp: float) -> str:
    try:
        sl_d = abs(entry - sl)
        tp_d = abs(entry - tp)
        if sl_d == 0:
            return "N/A"
        return f"1:{tp_d/sl_d:.1f}"
    except Exception:
        return "N/A"


def _close_reason(trade_data: Dict) -> tuple:
    """Returns (reason_str, outcome_str) where outcome is 'TP' or 'SL'."""
    dr = trade_data.get("deal_reason")
    if dr == 4:
        return "STOP LOSS", "SL"
    if dr == 5:
        return "TAKE PROFIT", "TP"
    if dr == 6:
        return "STOP OUT", "SL"
    if dr in (0, 1, 2):
        profit = trade_data.get("profit", 0)
        return "MANUAL CLOSE", "TP" if profit >= 0 else "SL"
    profit = trade_data.get("profit", 0)
    return ("TAKE PROFIT", "TP") if profit >= 0 else ("STOP LOSS", "SL")


def _gate_scores(meta: Dict, action: str) -> Dict:
    """
    Calcule les scores par gate depuis les métadonnées du signal.
    Gate 1 — H4 Structure  : direction définie + score bullish/bearish
    Gate 2 — M15 Opposing  : ratio opposing < seuil
    Gate 3 — M5 Pattern    : pattern détecté
    """
    action_up = action.upper()

    # Gate 1 : H4
    h4_dir = meta.get("h4_direction", "") or meta.get("htf_analysis", {}).get("trend", "")
    score_bull = float(meta.get("score_bullish", 0) or 0)
    score_bear = float(meta.get("score_bearish", 0) or 0)
    if action_up == "BUY":
        raw_g1 = score_bull
    else:
        raw_g1 = score_bear
    g1 = min(10, max(0, round(raw_g1 / 10))) if raw_g1 > 0 else (7 if h4_dir and h4_dir != "N/A" else 5)

    # Gate 2 : M15 opposing ratio
    opp_ratio = float(meta.get("opposing_ratio", 0) or 0)
    if opp_ratio <= 1:  # fraction 0-1
        opp_pct = opp_ratio
    else:               # already a percentage
        opp_pct = opp_ratio / 100
    # Lower opposing ratio → better score
    if opp_pct <= 0.10:
        g2 = 10
    elif opp_pct <= 0.20:
        g2 = 8
    elif opp_pct <= 0.30:
        g2 = 6
    elif opp_pct <= 0.40:
        g2 = 4
    else:
        g2 = 2

    # Gate 3 : M5 pattern
    m5 = meta.get("m5_pattern", "") or ""
    g3 = 8 if m5 and m5 not in ("N/A", "NONE", "") else 5

    return {
        "g1": g1, "g2": g2, "g3": g3,
        "total": g1 + g2 + g3,
        "opp_pct": opp_pct,
    }


def _split_reasons(reasons: List[str], action: str) -> tuple:
    """Returns (confluence_list, opposing_list)."""
    conf, opp = [], []
    a = action.upper()
    for r in reasons:
        rl = r.lower()
        if any(w in rl for w in ("warning", "opposing", "contre", "against", "counter")):
            opp.append(r)
        elif (a == "BUY" and "bearish" in rl) or (a == "SELL" and "bullish" in rl):
            opp.append(r)
        else:
            conf.append(r)
    return conf, opp


def _determine_trade_reason(trade_data: Dict, gates: Dict) -> tuple:
    """Returns (main_reason, risk_factors) based on analysis."""
    profit = trade_data.get("profit", 0)
    meta   = trade_data.get("signal_metadata", {}) or {}
    opp_pct = gates["opp_pct"]
    g1, g2, g3 = gates["g1"], gates["g2"], gates["g3"]

    if profit >= 0:
        if g1 >= 8 and g2 >= 6:
            main = "H4 structure aligned + low opposing ratio"
        elif g3 >= 7:
            main = "Strong M5 confirmation pattern"
        else:
            main = "Multi-timeframe confluence validated"
        risks = f"Opposing ratio {opp_pct:.0%} | Gates {g1}/{g2}/{g3}"
    else:
        if opp_pct > 0.30:
            main = f"High opposing ratio ({opp_pct:.0%}) overrode confluence"
        elif g1 < 6:
            main = "Weak H4 structure — direction uncertain"
        elif g3 < 6:
            main = "M5 confirmation was insufficient"
        else:
            main = "Market conditions changed after entry"
        risks = f"Opposing ratio {opp_pct:.0%} (threshold below 30%) | Gate3: {g3}/10"

    return main, risks


# ─────────────────────────────────────────────────────────────────────────────
# Main builder
# ─────────────────────────────────────────────────────────────────────────────

def build_analysis(trade_data: Dict) -> Dict:
    """
    Construit le dictionnaire d'analyse complet à partir de trade_data.
    Ce dictionnaire sert à la fois pour le message Telegram, le JSON et le TXT.
    """
    meta    = trade_data.get("signal_metadata", {}) or {}
    reasons = trade_data.get("signal_reasons", []) or []
    conf_reasons, opp_reasons = _split_reasons(reasons, trade_data.get("action", "BUY"))

    ticket     = trade_data.get("ticket", 0)
    symbol     = trade_data.get("symbol", "UNKNOWN")
    action     = trade_data.get("action", "BUY").upper()
    entry      = trade_data.get("entry_price", 0)
    exit_p     = trade_data.get("exit_price", 0)
    sl         = trade_data.get("stop_loss", 0)
    tp         = trade_data.get("take_profit", 0)
    volume     = trade_data.get("volume", 0.01)
    profit     = trade_data.get("profit", 0)
    open_time  = trade_data.get("open_time")
    close_time = trade_data.get("close_time", datetime.now(timezone.utc))
    strategy   = trade_data.get("strategy", "SMC_ICT")

    close_reason_str, outcome = _close_reason(trade_data)
    rr    = _calc_rr(entry, sl, tp)
    pips  = _pips(entry, exit_p, symbol)
    dur   = _duration(open_time, close_time)
    gates = _gate_scores(meta, action)
    main_reason, risk_factors = _determine_trade_reason(trade_data, gates)

    # H4 data
    h4_dir = meta.get("h4_direction", "") or meta.get("htf_analysis", {}).get("trend", "N/A")
    h4_zone = meta.get("htf_analysis", {}).get("zone", "N/A")
    h4_price_pos = meta.get("htf_analysis", {}).get("price_position", "N/A")
    h4_structure = f"{h4_dir} — {h4_price_pos}" if h4_price_pos != "N/A" else h4_dir
    score_bull = meta.get("score_bullish", 0)
    score_bear = meta.get("score_bearish", 0)
    h4_conf = int(score_bull if action == "BUY" else score_bear) or len(conf_reasons)
    h4_opp  = int(score_bear if action == "BUY" else score_bull) or len(opp_reasons)
    # H4 zones (up to 2)
    h4_zones = []
    if h4_zone and h4_zone != "N/A":
        h4_zones.append(h4_zone)
    if h4_price_pos and h4_price_pos != "N/A" and h4_price_pos not in h4_zones:
        h4_zones.append(h4_price_pos)
    while len(h4_zones) < 2:
        h4_zones.append("—")

    # M15 data
    m15_conf = int(meta.get("m15_confluence", len(conf_reasons)))
    m15_opp  = int(meta.get("m15_opposing", len(opp_reasons)))
    opp_ratio = float(meta.get("opposing_ratio", 0) or 0)
    if opp_ratio > 1:
        opp_ratio = opp_ratio / 100

    ob_low  = meta.get("ob_low",  meta.get("ob_range_low",  "N/A"))
    ob_high = meta.get("ob_high", meta.get("ob_range_high", "N/A"))
    fvg_low  = meta.get("fvg_low",  meta.get("fvg_range_low",  "N/A"))
    fvg_high = meta.get("fvg_high", meta.get("fvg_range_high", "N/A"))
    sweep    = meta.get("sweep_detected", meta.get("liquidity_swept", "N/A"))
    eqh_eql  = meta.get("eqh_eql", meta.get("equal_highs_lows", "N/A"))

    sl_source = meta.get("sl_source", meta.get("sl_type", "N/A"))
    tp_source = meta.get("tp2_source", meta.get("tp_source", "N/A"))
    m15_bos   = meta.get("m15_last_bos", meta.get("last_bos", "N/A"))
    h4_bos    = meta.get("h4_last_bos", "N/A")
    # M15 zones (up to 3)
    m15_zones = []
    if sl_source and sl_source != "N/A": m15_zones.append(f"SL: {sl_source}")
    if tp_source and tp_source != "N/A": m15_zones.append(f"TP: {tp_source}")
    if conf_reasons:
        for r in conf_reasons[:3]:
            if r not in m15_zones:
                m15_zones.append(r)
    while len(m15_zones) < 3:
        m15_zones.append("—")

    # M5 data
    m5_pattern = meta.get("m5_pattern", "N/A")
    m5_mss     = meta.get("m5_mss", meta.get("mss_detected", "N/A"))
    m5_momentum = meta.get("m5_momentum", meta.get("momentum", "N/A"))
    m5_entry   = meta.get("m5_entry_candle", meta.get("entry_candle", "N/A"))

    dp = _dp(symbol)

    # Format times
    def _fmt(t):
        if not t:
            return "N/A"
        if isinstance(t, str):
            try:
                t = datetime.fromisoformat(t)
            except Exception:
                return t
        try:
            return t.strftime("%Y-%m-%d %H:%M UTC")
        except Exception:
            return str(t)

    open_str  = _fmt(open_time)
    close_str = _fmt(close_time)

    return {
        # Trade core
        "ticket":    ticket,
        "symbol":    symbol,
        "action":    action,
        "volume":    volume,
        "entry":     entry,
        "exit_price": exit_p,
        "sl":        sl,
        "tp":        tp,
        "profit":    profit,
        "pips":      pips,
        "rr":        rr,
        "duration":  dur,
        "open_time":  open_str,
        "close_time": close_str,
        "close_reason": close_reason_str,
        "outcome":   outcome,
        "strategy":  strategy,
        "dp":        dp,
        # H4
        "h4_direction":  h4_dir,
        "h4_confluence": h4_conf,
        "h4_opposing":   h4_opp,
        "h4_opposing_ratio": h4_opp / (h4_conf + h4_opp) if (h4_conf + h4_opp) > 0 else 0,
        "h4_zone_1":   h4_zones[0],
        "h4_zone_2":   h4_zones[1],
        "h4_last_bos": h4_bos,
        "h4_structure": h4_structure,
        # M15
        "m15_confluence":  m15_conf,
        "m15_opposing":    m15_opp,
        "m15_opposing_ratio": opp_ratio,
        "m15_zone_1": m15_zones[0],
        "m15_zone_2": m15_zones[1],
        "m15_zone_3": m15_zones[2],
        "ob_low":   ob_low,
        "ob_high":  ob_high,
        "fvg_low":  fvg_low,
        "fvg_high": fvg_high,
        "sweep_detected": sweep,
        "eqh_eql":  eqh_eql,
        "m15_last_bos": m15_bos,
        # M5
        "m5_pattern":      m5_pattern,
        "m5_mss":          m5_mss,
        "m5_momentum":     m5_momentum,
        "m5_entry_candle": m5_entry,
        # Gates
        "g1_score": gates["g1"],
        "g2_score": gates["g2"],
        "g3_score": gates["g3"],
        "total_score": gates["total"],
        # Result
        "main_reason":   main_reason,
        "risk_factors":  risk_factors,
        # Raw signal data (preserved for AI)
        "signal_metadata": meta,
        "signal_reasons":  reasons,
        "conf_reasons":    conf_reasons,
        "opp_reasons":     opp_reasons,
    }


# ─────────────────────────────────────────────────────────────────────────────
# Telegram message builder
# ─────────────────────────────────────────────────────────────────────────────

def build_telegram_message(a: Dict) -> str:
    """Construit le message Telegram détaillé depuis le dict d'analyse."""
    # Telegram refuses the whole HTML message for one stray '<', and strategy reasons contain some.
    a = {k: html.escape(v, quote=False) if isinstance(v, str) else v for k, v in a.items()}
    win   = a["profit"] >= 0
    emoji = "✅" if win else "❌"
    label = "TRADE WIN" if win else "TRADE LOSS"
    dp    = a["dp"]

    lines = [
        f"{'='*50}",
        f"{emoji} <b>{label}</b> — <b>{a['symbol']}</b>",
        f"{'='*50}",
        "",
        f"🎫 Ticket: <b>#{a['ticket']}</b>",
        f"📊 {a['action']} | {a['volume']} lots | R:R {a['rr']}",
        f"📅 Open: {a['open_time']} → Close: {a['close_time']}",
        f"⏱️ Duration: {a['duration']}",
        "",
        "💰 <b>RESULT</b>",
        f"Entry: {a['entry']:.{dp}f} → Exit: {a['exit_price']:.{dp}f}",
        f"SL: {a['sl']:.{dp}f} | TP: {a['tp']:.{dp}f}",
        f"P&amp;L: <b>{'+' if win else ''}{a['profit']:.2f}$</b> | Pips: {a['pips']}",
        "",
        f"{'='*50}",
        "📊 <b>FULL MULTI-TIMEFRAME ANALYSIS</b>",
        f"{'='*50}",
        "",
        "🔵 <b>H4 TIMEFRAME</b>",
        f"  Direction   : {a['h4_direction']}",
        f"  Confluence  : {a['h4_confluence']} signals",
        f"  Opposing    : {a['h4_opposing']} ({a['h4_opposing_ratio']:.0%})",
        f"  Zones used  :",
        f"    -  {a['h4_zone_1']}",
        f"    -  {a['h4_zone_2']}",
        f"  Last BOS    : {a['h4_last_bos']}",
        f"  Structure   : {a['h4_structure']}",
        "",
        "🟡 <b>M15 TIMEFRAME</b>",
        f"  Confluence  : {a['m15_confluence']} signals",
        f"  Opposing    : {a['m15_opposing']} ({a['m15_opposing_ratio']:.0%})",
        f"  Zones used  :",
        f"    -  {a['m15_zone_1']}",
        f"    -  {a['m15_zone_2']}",
        f"    -  {a['m15_zone_3']}",
        f"  OB Range    : [{a['ob_low']} — {a['ob_high']}]",
        f"  FVG Range   : [{a['fvg_low']} — {a['fvg_high']}]",
        f"  Sweep       : {a['sweep_detected']} | EQH/EQL: {a['eqh_eql']}",
        f"  Last BOS    : {a['m15_last_bos']}",
        "",
        "🔴 <b>M5 TIMEFRAME</b>",
        f"  Pattern     : {a['m5_pattern']}",
        f"  MSS         : {a['m5_mss']}",
        f"  Momentum    : {a['m5_momentum']}",
        f"  Entry candle: {a['m5_entry_candle']}",
        "",
        f"{'='*50}",
        "⚙️ <b>GATE ANALYSIS</b>",
        f"{'='*50}",
        f"  Gate 1 (H4 Structure)  : {'✅ PASS' if a['g1_score'] >= 6 else '❌ FAIL'} | Score: {a['g1_score']}/10",
        f"  Gate 2 (M15 Opposing)  : {'✅ PASS' if a['g2_score'] >= 6 else '❌ FAIL'} | Score: {a['g2_score']}/10",
        f"  Gate 3 (M5 Pattern)    : {'✅ PASS' if a['g3_score'] >= 6 else '❌ FAIL'} | Score: {a['g3_score']}/10",
        f"  Overall Gate Score     : {a['total_score']}/30",
        "",
        f"{'='*50}",
        f"🔍 <b>WHY THIS TRADE {'WON' if win else 'LOST'}</b>",
        f"{'='*50}",
        f"  Main reason : {a['main_reason']}",
        f"  Risk factors: {a['risk_factors']}",
        f"  Opposing ratio was {a['m15_opposing_ratio']:.0%} (threshold: &lt;30%)",
    ]
    return "\n".join(lines)


# ─────────────────────────────────────────────────────────────────────────────
# File savers
# ─────────────────────────────────────────────────────────────────────────────

def _base_filename(a: Dict) -> str:
    """Pattern: EURUSD_123456_TP or EURUSD_123456_SL"""
    return f"{a['symbol']}_{a['ticket']}_{a['outcome']}"


def save_json(a: Dict) -> Optional[str]:
    """Sauvegarde le JSON complet dans executed-trade/."""
    try:
        payload = {
            "trade": {
                "ticket":    a["ticket"],
                "symbol":    a["symbol"],
                "action":    a["action"],
                "volume":    a["volume"],
                "entry":     a["entry"],
                "exit":      a["exit_price"],
                "sl":        a["sl"],
                "tp":        a["tp"],
                "profit":    a["profit"],
                "pips":      a["pips"],
                "rr":        a["rr"],
                "strategy":  a["strategy"],
            },
            "h4_analysis": {
                "direction":      a["h4_direction"],
                "confluence":     a["h4_confluence"],
                "opposing":       a["h4_opposing"],
                "opposing_ratio": round(a["h4_opposing_ratio"], 4),
                "zones":          [a["h4_zone_1"], a["h4_zone_2"]],
                "last_bos":       a["h4_last_bos"],
                "structure":      a["h4_structure"],
            },
            "m15_analysis": {
                "confluence":     a["m15_confluence"],
                "opposing":       a["m15_opposing"],
                "opposing_ratio": round(a["m15_opposing_ratio"], 4),
                "zones":          [a["m15_zone_1"], a["m15_zone_2"], a["m15_zone_3"]],
                "ob_range":       {"low": a["ob_low"], "high": a["ob_high"]},
                "fvg_range":      {"low": a["fvg_low"], "high": a["fvg_high"]},
                "sweep":          a["sweep_detected"],
                "eqh_eql":        a["eqh_eql"],
                "last_bos":       a["m15_last_bos"],
            },
            "m5_analysis": {
                "pattern":      a["m5_pattern"],
                "mss":          a["m5_mss"],
                "momentum":     a["m5_momentum"],
                "entry_candle": a["m5_entry_candle"],
            },
            "gates": {
                "gate1_score":  a["g1_score"],
                "gate2_score":  a["g2_score"],
                "gate3_score":  a["g3_score"],
                "total_score":  a["total_score"],
            },
            "result": {
                "outcome":      a["outcome"],
                "profit":       a["profit"],
                "pips":         a["pips"],
                "main_reason":  a["main_reason"],
                "risk_factors": a["risk_factors"],
            },
            "timestamps": {
                "executed_at": a["open_time"],
                "closed_at":   a["close_time"],
                "duration":    a["duration"],
            },
        }
        fpath = EXECUTED_TRADE_DIR / f"{_base_filename(a)}.json"
        with open(fpath, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False, default=str)
        logger.info(f"📄 JSON saved: {fpath}")
        return str(fpath)
    except Exception as e:
        logger.error(f"Error saving JSON: {e}")
        return None


def save_txt(a: Dict) -> Optional[str]:
    """Sauvegarde la version texte lisible dans executed-trade/."""
    try:
        win  = a["profit"] >= 0
        dp   = a["dp"]
        lines = [
            "=" * 70,
            f"{'✅ TRADE WIN' if win else '❌ TRADE LOSS'} — {a['symbol']}",
            "=" * 70,
            "",
            f"Ticket : #{a['ticket']}",
            f"Action : {a['action']} | {a['volume']} lots | R:R {a['rr']}",
            f"Open   : {a['open_time']}",
            f"Close  : {a['close_time']}",
            f"Duration: {a['duration']}",
            "",
            "── RESULT ──────────────────────────────────────────",
            f"Entry  : {a['entry']:.{dp}f}  →  Exit: {a['exit_price']:.{dp}f}",
            f"SL     : {a['sl']:.{dp}f}  |  TP : {a['tp']:.{dp}f}",
            f"P&L    : {'+' if win else ''}{a['profit']:.2f}$  |  Pips: {a['pips']}",
            "",
            "── H4 TIMEFRAME ────────────────────────────────────",
            f"Direction   : {a['h4_direction']}",
            f"Confluence  : {a['h4_confluence']} signals",
            f"Opposing    : {a['h4_opposing']} ({a['h4_opposing_ratio']:.0%})",
            f"Zones       : {a['h4_zone_1']} | {a['h4_zone_2']}",
            f"Last BOS    : {a['h4_last_bos']}",
            f"Structure   : {a['h4_structure']}",
            "",
            "── M15 TIMEFRAME ───────────────────────────────────",
            f"Confluence  : {a['m15_confluence']} signals",
            f"Opposing    : {a['m15_opposing']} ({a['m15_opposing_ratio']:.0%})",
            f"Zones       : {a['m15_zone_1']} | {a['m15_zone_2']} | {a['m15_zone_3']}",
            f"OB Range    : [{a['ob_low']} — {a['ob_high']}]",
            f"FVG Range   : [{a['fvg_low']} — {a['fvg_high']}]",
            f"Sweep       : {a['sweep_detected']}  |  EQH/EQL: {a['eqh_eql']}",
            f"Last BOS    : {a['m15_last_bos']}",
            "",
            "── M5 TIMEFRAME ────────────────────────────────────",
            f"Pattern     : {a['m5_pattern']}",
            f"MSS         : {a['m5_mss']}",
            f"Momentum    : {a['m5_momentum']}",
            f"Entry candle: {a['m5_entry_candle']}",
            "",
            "── GATE ANALYSIS ───────────────────────────────────",
            f"Gate 1 (H4 Structure)  : {'✅ PASS' if a['g1_score'] >= 6 else '❌ FAIL'} | {a['g1_score']}/10",
            f"Gate 2 (M15 Opposing)  : {'✅ PASS' if a['g2_score'] >= 6 else '❌ FAIL'} | {a['g2_score']}/10",
            f"Gate 3 (M5 Pattern)    : {'✅ PASS' if a['g3_score'] >= 6 else '❌ FAIL'} | {a['g3_score']}/10",
            f"Overall Gate Score     : {a['total_score']}/30",
            "",
            "── WHY THIS TRADE " + ("WON" if win else "LOST") + " ─────────────────────────────",
            f"Main reason : {a['main_reason']}",
            f"Risk factors: {a['risk_factors']}",
            f"Opposing ratio: {a['m15_opposing_ratio']:.0%} (threshold: <30%)",
            "",
        ]

        if a.get("conf_reasons"):
            lines.append("── CONFLUENCE SIGNALS ──────────────────────────────")
            for i, r in enumerate(a["conf_reasons"], 1):
                lines.append(f"  {i}. {r}")
            lines.append("")

        if a.get("opp_reasons"):
            lines.append("── OPPOSING SIGNALS ────────────────────────────────")
            for i, r in enumerate(a["opp_reasons"], 1):
                lines.append(f"  {i}. {r}")
            lines.append("")

        lines.append("=" * 70)

        fpath = EXECUTED_TRADE_DIR / f"{_base_filename(a)}.txt"
        with open(fpath, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
        logger.info(f"📄 TXT saved: {fpath}")
        return str(fpath)
    except Exception as e:
        logger.error(f"Error saving TXT: {e}")
        return None


# ─────────────────────────────────────────────────────────────────────────────
# Main entry point (async)
# ─────────────────────────────────────────────────────────────────────────────

async def send_detailed_analysis(trade_data: Dict) -> Dict:
    """
    Point d'entrée principal appelé depuis live_trading_engine._log_closed_trade().

    1. Construit l'analyse complète
    2. Sauvegarde JSON + TXT
    3. Envoie le message Telegram détaillé
    4. Retourne le dict d'analyse (utilisé par ai_analysis_scheduler)
    """
    analysis = build_analysis(trade_data)

    # Save files
    json_path = save_json(analysis)
    txt_path  = save_txt(analysis)

    # Send Telegram
    message = build_telegram_message(analysis)
    url = _telegram_message_url()
    if url:
        try:
            timeout = aiohttp.ClientTimeout(total=15)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                payload = {
                    "chat_id": _settings.telegram_chat_id,
                    "text": message,
                    "parse_mode": "HTML",
                    "disable_web_page_preview": True,
                }
                async with session.post(url, json=payload) as resp:
                    if resp.status == 200:
                        logger.info(f"📨 Telegram detailed analysis sent for {analysis['symbol']} #{analysis['ticket']}")
                    else:
                        body = await resp.text()
                        logger.warning(f"Telegram send failed ({resp.status}): {body}")
        except Exception as e:
            logger.warning(f"Telegram send error: {e}")
    else:
        logger.debug("Telegram detailed analysis skipped — notifications disabled by configuration")

    analysis["_json_path"] = json_path
    analysis["_txt_path"]  = txt_path
    return analysis


class PostTradeNotifier:
    """Wrapper class pour usage futur / injection de dépendances."""

    async def notify(self, trade_data: Dict) -> Dict:
        return await send_detailed_analysis(trade_data)

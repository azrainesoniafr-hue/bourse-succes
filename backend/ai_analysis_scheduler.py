#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
AI Analysis Scheduler
=====================
Déclenche l'analyse AI post-trade en arrière-plan (thread non-bloquant)
5 secondes après la clôture d'un trade.

Flux :
  trade closes → trigger(analysis) → wait 5s → AIPostTradeAnalyzer.analyze()
                                             → save JSON to executed-trade/
                                             → update MongoDB (si dispo)
                                             → send Telegram summary
"""

import json
import time
import logging
import threading
import asyncio
import aiohttp
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Any, Optional

from config.settings import get_settings

logger = logging.getLogger(__name__)
_settings = get_settings()

# ── Config ────────────────────────────────────────────────────────────────────
PROJECT_ROOT      = Path(__file__).parent.parent
EXECUTED_TRADE_DIR = PROJECT_ROOT / "executed-trade"
EXECUTED_TRADE_DIR.mkdir(exist_ok=True)


def _telegram_message_url() -> Optional[str]:
    if not _settings.telegram_notifications_enabled:
        return None
    return f"{_settings.telegram_api_base}/sendMessage"


_DELAY_SECONDS = 5  # délai avant de lancer l'analyse


# ─────────────────────────────────────────────────────────────────────────────
# Telegram message builder (résumé AI)
# ─────────────────────────────────────────────────────────────────────────────

def _html(text: str) -> str:
    """Échappe les caractères HTML spéciaux dans du texte généré par l'IA."""
    if not text:
        return ""
    return (str(text)
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;"))


def _build_ai_telegram_message(analysis: Dict, ai_result: Dict) -> str:
    ta   = ai_result.get("trading_analysis", {})
    ca   = ai_result.get("code_analysis", {})
    crit = ai_result.get("critical_flag", False)

    symbol  = analysis.get("symbol", "?")
    ticket  = analysis.get("ticket", 0)
    outcome = analysis.get("outcome", "?")

    score      = ta.get("score", "?")
    verdict    = ta.get("verdict", "?")
    weakness   = _html(ta.get("main_weakness",    "N/A"))
    suggestion = _html(ta.get("filter_suggestion","N/A"))
    recom      = _html(ta.get("recommendation",   "N/A"))

    bug_found = ca.get("bug_found", False)
    bug_file  = _html(ca.get("bug_file", ""))
    bug_line  = _html(ca.get("bug_line", ""))
    fix_code  = _html(ca.get("fix_code", ""))

    lines = [
        "=" * 50,
        "🤖 <b>AI POST-TRADE ANALYSIS</b>",
        "=" * 50,
        "",
        f"Trade: {symbol} #{ticket} → <b>{outcome}</b>",
        "",
        "📊 <b>TRADING ANALYSIS</b>",
        f"  Score      : <b>{score}/100</b> ({verdict})",
        f"  Weakness   : {weakness}",
        f"  Suggestion : {suggestion}",
    ]

    if outcome == "SL":
        lines.append("")
        lines.append("🐛 <b>CODE ANALYSIS (SL detected)</b>")
        if bug_found:
            lines.append(f"  Bug found  : <code>{bug_file}:{bug_line}</code>")
            if fix_code:
                fix_short = fix_code[:120] + ("…" if len(fix_code) > 120 else "")
                lines.append(f"  Fix needed : <code>{fix_short}</code>")
        else:
            lines.append("  No bug detected")

    lines += [
        "",
        "💡 <b>RECOMMENDATION:</b>",
        f"  {recom}",
        "",
        "⚠️ <b>CRITICAL ISSUE FLAGGED — Review needed</b>" if crit else "✅ <b>Strategy performing as expected</b>",
    ]

    return "\n".join(lines)


# ─────────────────────────────────────────────────────────────────────────────
# File saver
# ─────────────────────────────────────────────────────────────────────────────

def _save_ai_json(analysis: Dict, ai_result: Dict) -> Optional[str]:
    try:
        base     = f"{analysis.get('symbol')}_{analysis.get('ticket')}_AI_ANALYSIS"
        fpath    = EXECUTED_TRADE_DIR / f"{base}.json"
        ta       = ai_result.get("trading_analysis", {})
        ca       = ai_result.get("code_analysis", {})
        payload  = {
            "trade": {
                "symbol":  analysis.get("symbol"),
                "ticket":  analysis.get("ticket"),
                "outcome": analysis.get("outcome"),
                "profit":  analysis.get("profit"),
            },
            "trading_analysis": {
                "score":             ta.get("score"),
                "verdict":           ta.get("verdict"),
                "main_weakness":     ta.get("main_weakness"),
                "filter_suggestion": ta.get("filter_suggestion"),
                "recommendation":    ta.get("recommendation"),
            },
            "code_analysis": {
                "bug_found":      ca.get("bug_found"),
                "bug_file":       ca.get("bug_file"),
                "bug_line":       ca.get("bug_line"),
                "bug_code":       ca.get("bug_code"),
                "fix_code":       ca.get("fix_code"),
                "trades_blocked": ca.get("trades_blocked"),
            },
            "critical_flag":  ai_result.get("critical_flag"),
            "analyzed_at":    datetime.now(timezone.utc).isoformat(),
        }
        with open(fpath, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False, default=str)
        logger.info(f"📄 AI JSON saved: {fpath}")
        return str(fpath)
    except Exception as e:
        logger.error(f"Error saving AI JSON: {e}")
        return None


# ─────────────────────────────────────────────────────────────────────────────
# MongoDB updater (optionnel, fail silently)
# ─────────────────────────────────────────────────────────────────────────────

def _update_mongodb(analysis: Dict, ai_result: Dict) -> None:
    """Met à jour le document trade dans MongoDB avec le champ ai_analysis."""
    try:
        from pymongo import MongoClient  # type: ignore
        client = MongoClient(_settings.mongodb_url, serverSelectionTimeoutMS=3000)
        db = client[_settings.mongodb_database]

        ta   = ai_result.get("trading_analysis", {})
        ca   = ai_result.get("code_analysis", {})
        doc  = {
            "ai_analysis": {
                "score":             ta.get("score"),
                "verdict":           ta.get("verdict"),
                "main_weakness":     ta.get("main_weakness"),
                "filter_suggestion": ta.get("filter_suggestion"),
                "bug_found":         ca.get("bug_found"),
                "bug_line":          ca.get("bug_line"),
                "critical_flag":     ai_result.get("critical_flag"),
                "analyzed_at":       datetime.now(timezone.utc).isoformat(),
            }
        }
        res = db.executed_trades.update_one(
            {"ticket": analysis.get("ticket")},
            {"$set": doc},
        )
        if res.matched_count:
            logger.info(f"🗄️  MongoDB updated for ticket #{analysis.get('ticket')}")
        client.close()
    except Exception as e:
        logger.debug(f"MongoDB update skipped: {e}")


# ─────────────────────────────────────────────────────────────────────────────
# Background worker
# ─────────────────────────────────────────────────────────────────────────────

def _background_worker(analysis: Dict) -> None:
    """
    Fonction exécutée dans un thread daemon.
    1. Attend _DELAY_SECONDS
    2. Lance l'analyse AI
    3. Sauvegarde + Telegram + MongoDB
    """
    time.sleep(_DELAY_SECONDS)

    symbol = analysis.get("symbol", "?")
    ticket = analysis.get("ticket", 0)
    logger.info(f"🤖 Starting AI post-trade analysis for {symbol} #{ticket}…")

    try:
        from ai_post_trade_analyzer import AIPostTradeAnalyzer
        analyzer  = AIPostTradeAnalyzer()
        ai_result = analyzer.analyze(analysis)
    except Exception as e:
        logger.error(f"AIPostTradeAnalyzer error: {e}")
        return

    if ai_result.get("unavailable"):
        logger.info(f"AI analysis unavailable for {symbol} #{ticket}: nothing saved or sent")
        return

    # Save JSON
    _save_ai_json(analysis, ai_result)

    # MongoDB (best-effort)
    _update_mongodb(analysis, ai_result)

    # Send Telegram summary
    message = _build_ai_telegram_message(analysis, ai_result)
    url = _telegram_message_url()
    if not url:
        logger.debug("AI Telegram summary skipped — notifications disabled by configuration")
        return

    try:
        # Build new event loop for this thread (not the main asyncio loop)
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

        async def _send():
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
                        logger.info(f"📨 AI Telegram summary sent for {symbol} #{ticket}")
                    else:
                        body = await resp.text()
                        logger.warning(f"AI Telegram failed ({resp.status}): {body}")

        loop.run_until_complete(_send())
        loop.close()
    except Exception as e:
        logger.warning(f"AI Telegram send error: {e}")


# ─────────────────────────────────────────────────────────────────────────────
# Public API
# ─────────────────────────────────────────────────────────────────────────────

class AIAnalysisScheduler:
    """
    Planifie l'analyse AI en arrière-plan après chaque trade.
    Thread daemon → ne bloque jamais la boucle de trading principale.
    """

    def trigger(self, analysis: Dict) -> None:
        """
        Déclenche l'analyse en arrière-plan.

        Args:
            analysis: dict retourné par post_trade_notifier.build_analysis()
                      (ou send_detailed_analysis)
        """
        t = threading.Thread(
            target=_background_worker,
            args=(analysis,),
            daemon=True,
            name=f"ai-analysis-{analysis.get('symbol', 'UNK')}-{analysis.get('ticket', 0)}",
        )
        t.start()
        logger.info(
            f"🧵 AI analysis thread started for "
            f"{analysis.get('symbol')} #{analysis.get('ticket')} "
            f"(delay: {_DELAY_SECONDS}s)"
        )


# Global instance
ai_analysis_scheduler = AIAnalysisScheduler()

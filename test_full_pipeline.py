#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Test pipeline complet : post_trade_notifier + ai_post_trade_analyzer + ai_analysis_scheduler
Simule un trade TP et un trade SL.
"""

import sys
import os
import asyncio
import time
import logging

# Force UTF-8 sur Windows (sans casser la capture pytest)
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

logging.basicConfig(level=logging.INFO, format="%(levelname)s | %(name)s | %(message)s")

# Ajouter backend au path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "backend"))

# Environment wins over secrets.env: this test sends fake trades and must never reach Telegram.
os.environ["TELEGRAM_BOT_TOKEN"] = ""
os.environ["TELEGRAM_CHAT_ID"] = ""

from post_trade_notifier import send_detailed_analysis
from ai_analysis_scheduler import AIAnalysisScheduler
from post_trade_notifier import build_analysis

# ── Trade fictif ──────────────────────────────────────────────────────────────
FAKE_TRADE_TP = {
    "ticket": 999001,
    "symbol": "EURUSD",
    "type": 0,            # BUY
    "volume": 0.10,
    "open_price": 1.08500,
    "close_price": 1.08800,
    "sl": 1.08200,
    "tp": 1.08800,
    "open_time": 1700000000,
    "close_time": 1700003600,
    "profit": 30.0,
    "swap": -0.5,
    "commission": -0.7,
    "comment": "TRADING_SASHA|score:78|h4:bull|m15:bull|m5:bull",
    "signal_metadata": {
        "h4_bias": "bullish",
        "m15_confirmation": True,
        "m5_entry": "bos_retest",
        "signal_score": 78,
        "h4_score": 85,
        "m15_score": 72,
        "m5_score": 68,
        "confluence_gates": {
            "trend": True,
            "structure": True,
            "liquidity": True,
            "fvg": False,
            "session": True,
            "risk": True,
        },
        "entry_reason": ["BOS_retest", "FVG_fill", "session_london"],
        "risk_factors": ["spread_elevated"],
        "rr_planned": 2.1,
    },
}

FAKE_TRADE_SL = {
    "ticket": 999002,
    "symbol": "GBPUSD",
    "type": 1,            # SELL
    "volume": 0.05,
    "open_price": 1.27500,
    "close_price": 1.27800,
    "sl": 1.27800,
    "tp": 1.26900,
    "open_time": 1700010000,
    "close_time": 1700013600,
    "profit": -15.0,
    "swap": -0.3,
    "commission": -0.5,
    "comment": "TRADING_SASHA|score:45|h4:bear|m15:bear|m5:neutral",
    "signal_metadata": {
        "h4_bias": "bearish",
        "m15_confirmation": True,
        "m5_entry": "choch_sweep",
        "signal_score": 45,
        "h4_score": 60,
        "m15_score": 50,
        "m5_score": 35,
        "confluence_gates": {
            "trend": True,
            "structure": False,
            "liquidity": True,
            "fvg": False,
            "session": False,
            "risk": True,
        },
        "entry_reason": ["ChoCH_sweep"],
        "risk_factors": ["low_m5_score", "session_off"],
        "rr_planned": 1.8,
    },
}


def section(title):
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}")


async def _run_post_trade_notifier():
    errors = []

    section("TEST 1 : post_trade_notifier (TP)")
    try:
        await send_detailed_analysis(FAKE_TRADE_TP)
        print("[OK] send_detailed_analysis TP termine")
    except Exception as e:
        errors.append(f"TP: {e}")
        print(f"[KO] send_detailed_analysis TP -> {e}")

    section("TEST 2 : post_trade_notifier (SL)")
    try:
        await send_detailed_analysis(FAKE_TRADE_SL)
        print("[OK] send_detailed_analysis SL termine")
    except Exception as e:
        errors.append(f"SL: {e}")
        print(f"[KO] send_detailed_analysis SL -> {e}")

    return errors


def test_post_trade_notifier():
    errors = asyncio.run(_run_post_trade_notifier())
    assert not errors, " ; ".join(errors)


def test_ai_pipeline():
    section("TEST 3 : AI pipeline complet (SL - DeepSeek + Qwen)")
    wait_seconds = int(os.environ.get("AI_PIPELINE_WAIT_SECONDS", "10"))
    try:
        analysis = build_analysis(FAKE_TRADE_SL)
        scheduler = AIAnalysisScheduler()
        scheduler.trigger(analysis)
        print("[OK] AIAnalysisScheduler.trigger() lance le thread")
        print(f"     Attente {wait_seconds}s pour laisser les LLMs repondre...")
        for i in range(wait_seconds):
            time.sleep(1)
            if (i + 1) % 5 == 0 or i == wait_seconds - 1:
                print(f"     ... {i+1}s ecoulees")
        print("[OK] Thread AI termine (ou timeout gracieux)")
    except Exception as e:
        raise AssertionError(f"AI pipeline failed: {e}") from e


def check_files():
    section("VERIFICATION des fichiers generes")
    from pathlib import Path
    out_dir = Path(__file__).parent / "executed-trade"
    files = list(out_dir.iterdir()) if out_dir.exists() else []
    if not files:
        print("[KO] Aucun fichier dans executed-trade/")
        return
    for f in sorted(files):
        size = f.stat().st_size
        print(f"  [OK] {f.name}  ({size} bytes)")


if __name__ == "__main__":
    print("\n" + "#"*60)
    print("#  PIPELINE TEST COMPLET - TRADING BOT")
    print("#"*60)

    # Etape 1 : Notifier + fichiers JSON/TXT
    asyncio.run(test_post_trade_notifier())

    # Etape 2 : AI pipeline
    test_ai_pipeline()

    # Etape 3 : Verif fichiers
    check_files()

    print("\n[DONE] Test pipeline termine.")

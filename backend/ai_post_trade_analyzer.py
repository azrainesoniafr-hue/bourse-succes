#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
AI Post-Trade Analyzer
======================
Envoie chaque trade clôturé aux workspaces AnythingLLM pour:
  • trading-analysis  → DeepSeek-R1  → score qualité + recommandation
  • code-analysis     → Qwen2.5      → détection de bug (uniquement sur SL)

Timeout : 60s par appel. En cas d'erreur AnythingLLM, skip silencieux.
"""

import re
import json
import logging
import requests
from typing import Dict, Any, Optional

logger = logging.getLogger(__name__)

# ── AnythingLLM config ────────────────────────────────────────────────────────
ANYTHINGLLM_BASE = "http://127.0.0.1:3001"
ANYTHINGLLM_API_KEY = "YQ98YWA-EFNMXPD-J3YJR1G-Y313RNQ"

WORKSPACE_TRADING = "mon-espace-de-travail"   # slug reel AnythingLLM "Trading Analysis"
WORKSPACE_CODE    = "code-analysis"            # slug reel AnythingLLM "Code Analysis"

_HEADERS = {
    "Authorization": f"Bearer {ANYTHINGLLM_API_KEY}",
    "Content-Type":  "application/json",
}
_TIMEOUT = 120  # secondes (GPU peut être chaud après un premier appel)


# ─────────────────────────────────────────────────────────────────────────────
# Prompt builders
# ─────────────────────────────────────────────────────────────────────────────

def _build_trading_prompt(a: Dict) -> str:
    all_zones = [a.get("h4_zone_1", ""), a.get("h4_zone_2", ""),
                 a.get("m15_zone_1", ""), a.get("m15_zone_2", ""), a.get("m15_zone_3", "")]
    zones_str = " | ".join(z for z in all_zones if z and z != "—")

    return f"""POST-TRADE ANALYSIS REQUEST

Trade: {a.get('symbol')} {a.get('action')} #{a.get('ticket')}
Result: {a.get('outcome')} ({a.get('profit', 0):.2f}$)
Duration: {a.get('duration')}

H4: {a.get('h4_direction')} | Confluence: {a.get('h4_confluence')} | Opposing: {a.get('h4_opposing')} ({a.get('h4_opposing_ratio', 0):.0%})
M15: Confluence: {a.get('m15_confluence')} | Opposing: {a.get('m15_opposing')} ({a.get('m15_opposing_ratio', 0):.0%})
Zones: {zones_str}
M5: {a.get('m5_pattern')}
Gate Scores: {a.get('g1_score')}/{a.get('g2_score')}/{a.get('g3_score')} (total: {a.get('total_score')}/30)

QUESTIONS:
1. Score this setup 0-100
2. Was this trade worth taking? (yes/no + reason)
3. What was the main weakness?
4. What filter would have improved this?
5. One-line recommendation to improve the strategy

OUTPUT FORMAT (use EXACTLY these labels):
SCORE: XX/100
VERDICT: GOOD/MEDIOCRE/POOR
MAIN_WEAKNESS: [one sentence]
FILTER_SUGGESTION: [specific filter]
RECOMMENDATION: [one sentence]"""


def _build_code_prompt(a: Dict, ai_score: int, main_weakness: str) -> str:
    return f"""BUG HUNT REQUEST

This trade hit STOP LOSS:
Symbol: {a.get('symbol')} | Opposing ratio: {a.get('m15_opposing_ratio', 0):.0%}
Gate scores: {a.get('g1_score')}/{a.get('g2_score')}/{a.get('g3_score')}
Trading Analysis score: {ai_score}/100
Main weakness identified: {main_weakness}

Search in uploaded strategy files (trading_sasha_strategy.py, all gates):
1. Find the exact line that allowed this trade to pass despite weakness
2. Show the buggy condition
3. Show the fixed condition
4. Estimate how many similar trades would be blocked

OUTPUT FORMAT (use EXACTLY these labels):
BUG_FILE: [filename]
BUG_LINE: [line number]
BUG_CODE: [current code]
FIX_CODE: [fixed code]
TRADES_BLOCKED: [estimated number]"""


# ─────────────────────────────────────────────────────────────────────────────
# AnythingLLM API caller
# ─────────────────────────────────────────────────────────────────────────────

def _call_workspace(workspace_slug: str, message: str) -> Optional[str]:
    """
    Envoie un message à un workspace AnythingLLM.
    Retourne le texte de réponse ou None si erreur.
    """
    url = f"{ANYTHINGLLM_BASE}/api/v1/workspace/{workspace_slug}/chat"
    payload = {
        "message": message,
        "mode":    "chat",   # "chat" utilise le LLM directement; "query" RAG uniquement
    }
    try:
        resp = requests.post(url, headers=_HEADERS, json=payload, timeout=_TIMEOUT)
        if resp.status_code == 200:
            data = resp.json()
            # AnythingLLM response format: {"textResponse": "...", ...}
            text = data.get("textResponse") or data.get("text") or ""
            logger.info(f"✅ AnythingLLM [{workspace_slug}] responded ({len(text)} chars)")
            return text
        else:
            logger.warning(f"AnythingLLM [{workspace_slug}] HTTP {resp.status_code}: {resp.text[:200]}")
            return None
    except requests.exceptions.Timeout:
        logger.warning(f"AnythingLLM [{workspace_slug}] timeout after {_TIMEOUT}s")
        return None
    except Exception as e:
        logger.warning(f"AnythingLLM [{workspace_slug}] error: {e}")
        return None


# ─────────────────────────────────────────────────────────────────────────────
# Response parsers
# ─────────────────────────────────────────────────────────────────────────────

def _parse_trading_response(text: str) -> Dict:
    """Parse la réponse du workspace trading-analysis.
    Gère les formats: standard, DeepSeek <think>...</think>, **LABEL**: valeur.
    """
    if not text:
        return {}

    # Strip <think>...</think> blocks (DeepSeek-R1 reasoning)
    clean = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()
    if not clean:
        clean = text  # fallback si tout était dans <think>

    def _extract(label: str, default: str = "") -> str:
        for src in (clean, text):
            for pat in [
                rf"^{label}:\s*(.+)$",              # SCORE: 85/100
                rf"^\*\*{label}\*\*:\s*(.+)$",      # **SCORE**: 85/100
                rf"^#+\s*{label}:\s*(.+)$",          # ## SCORE: 85/100
                rf"^-\s*{label}:\s*(.+)$",           # - SCORE: 85/100
                rf"{label}[:\s]+([^\n]+)",            # relaxé
            ]:
                m = re.search(pat, src, re.MULTILINE | re.IGNORECASE)
                if m:
                    val = m.group(1).strip().rstrip(".")
                    # Nettoyer les préfixes markdown résiduels (**val** ou *val*)
                    val = re.sub(r"^\*+\s*", "", val)
                    val = re.sub(r"\s*\*+$", "", val)
                    return val
        return default

    score_raw   = _extract("SCORE", "0/100")
    score_match = re.search(r"(\d+)", score_raw)
    score       = int(score_match.group(1)) if score_match else 0
    if score > 100:
        score = 100

    verdict = _extract("VERDICT", "MEDIOCRE").upper().split()[0]
    if verdict not in ("GOOD", "MEDIOCRE", "POOR"):
        # Infer from score
        if score >= 65:   verdict = "GOOD"
        elif score >= 40: verdict = "MEDIOCRE"
        else:             verdict = "POOR"

    return {
        "score":             score,
        "verdict":           verdict,
        "main_weakness":     _extract("MAIN_WEAKNESS",     "N/A"),
        "filter_suggestion": _extract("FILTER_SUGGESTION", "N/A"),
        "recommendation":    _extract("RECOMMENDATION",    "N/A"),
        "raw_response":      text,
    }


def _parse_code_response(text: str) -> Dict:
    """Parse la réponse du workspace code-analysis.
    Stratégie : utilise la DERNIÈRE section après le dernier '---' séparateur,
    ce qui évite de parser l'écho du prompt et les placeholders templates.
    Gère: BUG_FILE: val  /  #### BUG_FILE: val  /  **BUG_FILE**: val
    et les blocs de code multilignes pour BUG_CODE / FIX_CODE.
    """
    if not text:
        return {}

    # Couper après le dernier séparateur --- pour ignorer l'écho du prompt
    parts = re.split(r"\n---+\n", text)
    # Chercher dans la dernière section non-vide d'abord, puis remonter
    search_order = list(reversed(parts)) + [text]

    _is_placeholder = lambda s: not s or re.match(r"^\[.*\]$", s.strip()) or s.lower() in ("none", "n/a", "")

    def _extract_label(label: str) -> str:
        patterns = [
            rf"^{label}:\s*(.+)$",
            rf"^#+\s*{label}:\s*(.+)$",
            rf"^\*\*{label}\*\*:\s*(.+)$",
            rf"^-\s*{label}:\s*(.+)$",
        ]
        for src in search_order:
            for pat in patterns:
                # findall pour prendre TOUTES les occurrences et garder la dernière non-placeholder
                matches = re.findall(pat, src, re.MULTILINE | re.IGNORECASE)
                for val in reversed(matches):
                    val = val.strip()
                    val = re.sub(r"^\*+\s*|\s*\*+$", "", val)
                    if not _is_placeholder(val):
                        return val
        return ""

    def _extract_code_block(label: str) -> str:
        for src in search_order:
            m = re.search(
                rf"^(?:#+\s*|[-*]\s*)?\*?{label}\*?:\s*\n```(?:python)?\n(.*?)```",
                src, re.MULTILINE | re.DOTALL | re.IGNORECASE
            )
            if m:
                return m.group(1).strip()
        return _extract_label(label)

    bug_file       = _extract_label("BUG_FILE")
    bug_line       = _extract_label("BUG_LINE")
    bug_code       = _extract_code_block("BUG_CODE")
    fix_code       = _extract_code_block("FIX_CODE")
    trades_blocked = _extract_label("TRADES_BLOCKED") or "0"

    bug_found = not _is_placeholder(bug_file) and not _is_placeholder(bug_line)

    return {
        "bug_found":      bug_found,
        "bug_file":       bug_file,
        "bug_line":       bug_line,
        "bug_code":       bug_code,
        "fix_code":       fix_code,
        "trades_blocked": trades_blocked,
        "raw_response":   text,
    }


# ─────────────────────────────────────────────────────────────────────────────
# Main class
# ─────────────────────────────────────────────────────────────────────────────

class AIPostTradeAnalyzer:
    """
    Analyse post-trade via AnythingLLM.
    Appelé en arrière-plan par AIAnalysisScheduler.
    """

    def analyze(self, analysis: Dict) -> Dict:
        """
        Lance l'analyse complète et retourne les résultats parsés.

        Args:
            analysis: dict retourné par post_trade_notifier.build_analysis()

        Returns:
            dict avec trading_analysis, code_analysis, critical_flag
        """
        result = {
            "trading_analysis": {},
            "code_analysis":    {},
            "critical_flag":    False,
        }

        # ── Step 1 : Trading Analysis (tous les trades) ───────────────────
        logger.info(f"🤖 AI trading-analysis pour {analysis.get('symbol')} #{analysis.get('ticket')}…")
        ta_prompt   = _build_trading_prompt(analysis)
        ta_raw      = _call_workspace(WORKSPACE_TRADING, ta_prompt)
        ta_parsed   = _parse_trading_response(ta_raw)
        result["trading_analysis"] = ta_parsed

        ai_score     = ta_parsed.get("score", 50)
        main_weakness = ta_parsed.get("main_weakness", "N/A")

        # ── Step 2 : Code Analysis (uniquement sur SL) ────────────────────
        if analysis.get("outcome") == "SL":
            logger.info(f"🐛 AI code-analysis (SL détecté) pour #{analysis.get('ticket')}…")
            ca_prompt = _build_code_prompt(analysis, ai_score, main_weakness)
            ca_raw    = _call_workspace(WORKSPACE_CODE, ca_prompt)
            ca_parsed = _parse_code_response(ca_raw)
            result["code_analysis"] = ca_parsed
        else:
            result["code_analysis"] = {"bug_found": False}

        # ── Step 3 : Critical flag ────────────────────────────────────────
        bug_found = result["code_analysis"].get("bug_found", False)
        result["critical_flag"] = ai_score < 40 or bug_found

        logger.info(
            f"🤖 AI analysis done: score={ai_score}/100 verdict={ta_parsed.get('verdict')} "
            f"bug={bug_found} critical={result['critical_flag']}"
        )
        return result

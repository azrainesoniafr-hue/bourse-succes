"""
Telegram Bot for MSI-Meta5 Trading System.
Provides interactive chart generation with symbol selection and indicator toggles.

Commands:
  /start  — Welcome message
  /chart  — Select symbol → toggle indicators → receive chart image

Uses raw Telegram Bot API via aiohttp (no extra library needed).
"""

import asyncio
import json
import logging
import aiohttp
from typing import Dict, Any, Optional

from config.settings import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()

# ──────────────────────────────────────────────
# CONFIG
# ──────────────────────────────────────────────
API_BASE = settings.telegram_api_base

SYMBOLS = [
    "EURUSD", "USDJPY", "GBPJPY", "XAUUSD", "USOIL.cash", "UKOIL.cash",
    "GBPUSD", "XAGUSD", "US30.cash", "EURJPY",
]

INDICATORS = [
    "MA Fast", "MA Slow", "BOS", "CHoCH",
    "FVG", "OB", "EQH", "EQL", "Sweep", "Sessions",
    "ATR", "Premium/Discount",
]

# In-memory session store  { chat_id: { symbol, indicators: {name: bool}, ... } }
sessions: Dict[int, Dict[str, Any]] = {}

# Internal API base URL (same server)
INTERNAL_API = f"http://localhost:8000{settings.api_prefix}"


# ──────────────────────────────────────────────
# TELEGRAM API HELPERS
# ──────────────────────────────────────────────

async def api_call(method: str, data: Dict = None, files: Dict = None) -> Dict:
    """Call Telegram Bot API."""
    if not settings.telegram_bot_enabled or not API_BASE:
        return {"ok": False, "description": "Telegram bot is disabled or not configured"}

    url = f"{API_BASE}/{method}"
    try:
        async with aiohttp.ClientSession() as session:
            if files:
                form = aiohttp.FormData()
                for k, v in (data or {}).items():
                    form.add_field(k, str(v))
                for k, (filename, content, content_type) in files.items():
                    form.add_field(k, content, filename=filename, content_type=content_type)
                async with session.post(url, data=form) as resp:
                    return await resp.json()
            else:
                async with session.post(url, json=data or {}) as resp:
                    return await resp.json()
    except Exception as e:
        logger.error(f"Telegram API error ({method}): {e}")
        return {"ok": False, "description": str(e)}


async def send_message(chat_id, text, reply_markup=None, parse_mode="HTML"):
    data = {"chat_id": chat_id, "text": text, "parse_mode": parse_mode}
    if reply_markup:
        data["reply_markup"] = json.dumps(reply_markup)
    return await api_call("sendMessage", data)


async def edit_message(chat_id, message_id, text, reply_markup=None, parse_mode="HTML"):
    data = {
        "chat_id": chat_id,
        "message_id": message_id,
        "text": text,
        "parse_mode": parse_mode,
    }
    if reply_markup:
        data["reply_markup"] = json.dumps(reply_markup)
    return await api_call("editMessageText", data)


async def answer_callback(callback_query_id, text=""):
    return await api_call("answerCallbackQuery", {
        "callback_query_id": callback_query_id,
        "text": text,
    })


async def send_photo(chat_id, photo_bytes, caption=""):
    return await api_call("sendPhoto",
        data={"chat_id": chat_id, "caption": caption, "parse_mode": "HTML"},
        files={"photo": ("chart.png", photo_bytes, "image/png")},
    )


async def send_chat_action(chat_id, action="upload_photo"):
    return await api_call("sendChatAction", {"chat_id": chat_id, "action": action})


# ──────────────────────────────────────────────
# KEYBOARD BUILDERS
# ──────────────────────────────────────────────

def build_symbol_keyboard():
    """Build inline keyboard for symbol selection (2 columns)."""
    rows = []
    for i in range(0, len(SYMBOLS), 2):
        row = []
        for s in SYMBOLS[i:i+2]:
            row.append({"text": s, "callback_data": f"sym_{s}"})
        rows.append(row)
    return {"inline_keyboard": rows}


def build_indicator_keyboard(chat_id: int):
    """Build inline keyboard with indicator toggles (checkboxes)."""
    sess = sessions.get(chat_id, {})
    indicators = sess.get("indicators", {k: True for k in INDICATORS})
    symbol = sess.get("symbol", "?")

    rows = []
    # Indicators in rows of 3
    for i in range(0, len(INDICATORS), 3):
        row = []
        for ind in INDICATORS[i:i+3]:
            enabled = indicators.get(ind, True)
            check = "✅" if enabled else "⬜"
            row.append({
                "text": f"{check} {ind}",
                "callback_data": f"tog_{ind}",
            })
        rows.append(row)

    # Select/Deselect all
    rows.append([
        {"text": "✅ Tout cocher", "callback_data": "tog_ALL_ON"},
        {"text": "⬜ Tout décocher", "callback_data": "tog_ALL_OFF"},
    ])

    # Generate button
    rows.append([
        {"text": f"📊 Générer graphique {symbol}", "callback_data": "generate"},
    ])

    # Back to symbol selection
    rows.append([
        {"text": "⬅️ Changer de symbole", "callback_data": "back_symbols"},
    ])

    return {"inline_keyboard": rows}


# ──────────────────────────────────────────────
# COMMAND HANDLERS
# ──────────────────────────────────────────────

async def handle_start(chat_id):
    text = (
        "🤖 <b>MSI-Meta5 Trading Bot</b>\n\n"
        "Commandes disponibles :\n"
        "  /chart — Générer un graphique avec indicateurs\n\n"
        "Sélectionne un symbole, choisis tes indicateurs, "
        "et reçois un graphique professionnel avec ta dernière analyse !"
    )
    await send_message(chat_id, text)


async def handle_chart(chat_id):
    text = "📈 <b>Choisis un symbole :</b>"
    await send_message(chat_id, text, reply_markup=build_symbol_keyboard())


async def handle_symbol_selected(chat_id, message_id, symbol):
    """User selected a symbol → show indicator toggles."""
    sessions[chat_id] = {
        "symbol": symbol,
        "indicators": {k: True for k in INDICATORS},
        "message_id": message_id,
    }
    
    text = (
        f"📈 <b>{symbol}</b>\n\n"
        f"Coche les indicateurs que tu veux sur le graphique :"
    )
    await edit_message(chat_id, message_id, text,
                       reply_markup=build_indicator_keyboard(chat_id))


async def handle_toggle(chat_id, message_id, indicator_name):
    """Toggle an indicator on/off."""
    sess = sessions.get(chat_id)
    if not sess:
        return

    if indicator_name == "ALL_ON":
        sess["indicators"] = {k: True for k in INDICATORS}
    elif indicator_name == "ALL_OFF":
        sess["indicators"] = {k: False for k in INDICATORS}
    else:
        current = sess["indicators"].get(indicator_name, True)
        sess["indicators"][indicator_name] = not current

    symbol = sess.get("symbol", "?")
    # Count enabled
    enabled_count = sum(1 for v in sess["indicators"].values() if v)
    text = (
        f"📈 <b>{symbol}</b>\n\n"
        f"Indicateurs sélectionnés : {enabled_count}/{len(INDICATORS)}\n"
        f"Coche les indicateurs que tu veux sur le graphique :"
    )
    await edit_message(chat_id, message_id, text,
                       reply_markup=build_indicator_keyboard(chat_id))


async def handle_generate(chat_id, message_id):
    """Generate the chart and send it."""
    sess = sessions.get(chat_id)
    if not sess:
        await send_message(chat_id, "⚠️ Session expirée. Utilise /chart pour recommencer.")
        return

    symbol = sess["symbol"]
    indicators_enabled = sess["indicators"]

    # Show loading
    await edit_message(chat_id, message_id,
                       f"⏳ <b>Génération du graphique {symbol}...</b>\n"
                       f"Récupération des données MT5 et calcul des indicateurs...")
    await send_chat_action(chat_id, "upload_photo")

    try:
        # Step 1: Fetch candle data from internal API
        async with aiohttp.ClientSession() as session:
            url = f"{INTERNAL_API}/live/candles/{symbol}?timeframe=M15&bars=1000"
            async with session.get(url) as resp:
                if resp.status != 200:
                    await send_message(chat_id, f"❌ Erreur API: status {resp.status}")
                    return
                data = await resp.json()

        if not data.get("success"):
            await send_message(chat_id, f"❌ Erreur: {data.get('error', 'Pas de données')}")
            return

        candles = data.get("candles", [])
        if len(candles) < 20:
            await send_message(chat_id, "❌ Pas assez de données pour ce symbole.")
            return

        # Step 2: Get last signal log for this symbol
        signal_log = None
        try:
            async with aiohttp.ClientSession() as session:
                url = f"{INTERNAL_API}/live/signal-logs?hours=48&limit=50"
                async with session.get(url) as resp:
                    if resp.status == 200:
                        logs_data = await resp.json()
                        if logs_data.get("success"):
                            for log in logs_data.get("logs", []):
                                if log.get("symbol") == symbol:
                                    signal_log = log
                                    break
        except Exception as e:
            logger.warning(f"Could not fetch signal logs: {e}")

        # Step 3: Generate chart image
        from chart_generator import generate_chart_image

        try:
            # Merge indicators_snapshot with top-level ATR/Premium data
            indicators_data = data.get("indicators_snapshot", {})
            indicators_data["atr_values"] = data.get("atr_values", [])
            indicators_data["premium_discount"] = data.get("premium_discount")

            chart_bytes = generate_chart_image(
                candles=candles,
                indicators=indicators_data,
                fvg_bullish=data.get("fvg_bullish_zones", []),
                fvg_bearish=data.get("fvg_bearish_zones", []),
                ob_bullish=data.get("ob_bullish_zones", []),
                ob_bearish=data.get("ob_bearish_zones", []),
                eqh_zones=data.get("eqh_zones", []),
                eql_zones=data.get("eql_zones", []),
                symbol=symbol,
                timeframe="M15",
                signal_log=signal_log,
                enabled_indicators=indicators_enabled,
            )
        except Exception as chart_err:
            await send_message(chat_id,
                f"❌ Erreur chart_generator:\n<code>{str(chart_err)[:400]}</code>")
            return

        if not chart_bytes:
            from chart_generator import HAS_MATPLOTLIB, _matplotlib_error
            await send_message(chat_id,
                f"❌ Chart vide inattendu.\n"
                f"HAS_MATPLOTLIB={HAS_MATPLOTLIB}\n"
                f"matplotlib_error={_matplotlib_error}\n"
                f"candles={len(candles)}\n"
                f"chart_bytes type={type(chart_bytes).__name__}")
            return

        # Step 4: Build caption
        current_price = candles[-1]["close"] if candles else 0
        enabled_list = [k for k, v in indicators_enabled.items() if v]
        
        caption_lines = [
            f"📊 <b>{symbol} M15</b>",
            f"💰 Prix: {current_price:.5f}" if current_price < 10 else f"💰 Prix: {current_price:.2f}",
        ]
        
        if signal_log and signal_log.get("signal") in ("BUY", "SELL"):
            s = signal_log
            emoji = "🟢" if s["signal"] == "BUY" else "🔴"
            caption_lines.append(f"{emoji} Signal: {s['signal']}")
            if s.get("stop_loss_price"):
                caption_lines.append(f"🛑 SL: {s['stop_loss_price']:.5f}" if current_price < 10 else f"🛑 SL: {s['stop_loss_price']:.2f}")
            if s.get("take_profit_price"):
                caption_lines.append(f"🎯 TP: {s['take_profit_price']:.5f}" if current_price < 10 else f"🎯 TP: {s['take_profit_price']:.2f}")
            if s.get("rr_ratio"):
                caption_lines.append(f"⚖️ R:R 1:{s['rr_ratio']:.1f}")
        
        caption_lines.append(f"\n📌 Indicateurs: {', '.join(enabled_list)}")
        caption = "\n".join(caption_lines)

        # Step 5: Send chart photo
        result = await send_photo(chat_id, chart_bytes, caption)

        if result.get("ok"):
            # Update the original message
            await edit_message(chat_id, message_id,
                               f"✅ Graphique <b>{symbol}</b> envoyé !",
                               reply_markup=build_indicator_keyboard(chat_id))
        else:
            error = result.get("description", "Unknown")
            await send_message(chat_id, f"❌ Erreur Telegram: {error}")

    except Exception as e:
        import traceback
        tb = traceback.format_exc()
        logger.error(f"Chart generation error: {e}\n{tb}")
        # Send the actual error to Telegram so user can see it
        error_text = str(e)[:300]
        await send_message(chat_id, f"❌ Erreur:\n<code>{error_text}</code>")


# ──────────────────────────────────────────────
# NANO-GPT AI ANALYSIS CALLBACK HANDLER
# ──────────────────────────────────────────────

async def _handle_nano_confirmed(chat_id: int, message_id: int, pending_id: str, confirmed: bool):
    """Handle YES/NO response from Telegram for NanoGPT analysis request."""
    try:
        # Import here to avoid circular import at module load time
        from api.routes.live_trading_routes import get_pending_nano_requests
        pending_store = get_pending_nano_requests()

        if pending_id not in pending_store:
            await edit_message(
                chat_id, message_id,
                "⚠️ <b>Demande expirée</b>\n\nLa demande d'analyse a expiré ou n'existe plus. Veuillez réessayer depuis Replay TV.",
            )
            return

        entry = pending_store[pending_id]

        if not confirmed:
            # User clicked NON. Kept in the store so frontend polling reads "rejected".
            entry["status"] = "rejected"
            await edit_message(
                chat_id, message_id,
                "❌ <b>Analyse annulée</b>\n\nL'analyse NanoGPT a été annulée.",
            )
            return

        # Write status immediately so frontend polling can detect "confirmed"
        entry["status"] = "confirmed"

        if not settings.nano_gpt_api_key:
            entry["status"] = "error"
            entry["analysis_data"] = {"error": "NANO_GPT_API_KEY manquante"}
            await edit_message(chat_id, message_id, "❌ <b>NANO_GPT_API_KEY manquante</b> dans backend/.env")
            return

        # User clicked OUI — trigger analysis
        await edit_message(
            chat_id, message_id,
            "⏳ <b>Analyse NanoGPT en cours...</b>\n\n"
            "Génération des graphiques et envoi à Gemini pour analyse critique."
        )
        await send_chat_action(chat_id, "typing")

        # Build trade context
        symbol = entry.get("symbol", "?")
        signal = entry.get("signal", "?")
        strategy = entry.get("strategy", "?")
        timeframes = entry.get("timeframes", ["M15"])
        reason = entry.get("reason", "")
        reasons = entry.get("reasons") or []
        entry_price = entry.get("entry_price", 0)
        sl = entry.get("sl")
        tp = entry.get("tp")
        rr = entry.get("rr")

        # Get strategy-specific indicator settings from StrategyFactory
        strategy_key = strategy  # strategy already stores the resolved canonical name
        try:
            from strategies.strategy_factory import StrategyFactory
            strategy_defaults = StrategyFactory.get_strategy_indicator_defaults(strategy_key)
        except Exception as e:
            logger.warning(
                f"[AI_ANALYSIS] get_strategy_indicator_defaults failed for "
                f"'{strategy_key}': {e} — falling back to clean chart + ATR"
            )
            strategy_defaults = {
                "MA Fast": False, "MA Slow": False, "BOS": False, "CHoCH": False,
                "FVG": False, "OB": False, "EQH": False, "EQL": False,
                "Sweep": False, "Sessions": False, "ATR": True,
                "Premium/Discount": False, "Judas Levels": False,
                "Liquidity": False, "BB": False, "VWAP": False,
                "VolumeProfile": False, "RSI": False,
            }

        # Build trade context text (to go with images in Gemini prompt)
        from datetime import datetime, timezone
        trade_context = f"""TRADE: {signal} {symbol}
<environment_details>
Current time: {datetime.now(timezone.utc).isoformat()}
</environment_details>

Strategy: {strategy}
Timeframes: {', '.join(timeframes)}
Entry: {entry_price}
SL: {sl}
TP: {tp}
R:R: {rr}
Bot reasoning: {reason}
Step-by-step: {reasons}
""".strip()

        # Strategy-specific prompt: description + indicators + checklist
        # (reuses strategies_prompt_config — single source of truth)
        try:
            from strategies_prompt_config import STRATEGIES_CONFIG, DEFAULT_STRATEGY_CONFIG
            from strategies.strategy_factory import StrategyFactory as _SF
            _resolved = _SF.resolve_name(str(strategy))
            strat_cfg = (STRATEGIES_CONFIG.get(_resolved)
                         or STRATEGIES_CONFIG.get(_resolved.upper())
                         or DEFAULT_STRATEGY_CONFIG)
        except Exception:
            strat_cfg = {}

        enabled_list = [k for k, v in strategy_defaults.items() if v]
        cfg_indicators = strat_cfg.get("indicators") or []
        cfg_checklist = strat_cfg.get("checklist") or []
        indicator_context = (
            f"STRATEGY: {strategy}\n"
            f"HOW IT WORKS: {strat_cfg.get('description', 'n/a')}\n"
            f"INDICATORS USED BY THIS STRATEGY: "
            f"{', '.join(cfg_indicators) if cfg_indicators else 'n/a'}\n"
            f"DRAWN ON CHART: "
            f"{', '.join(enabled_list) if enabled_list else 'clean chart (price + ATR only)'}"
        )
        if cfg_checklist:
            checks_text = "\n".join(f"   - {q}" for q in cfg_checklist)
        else:
            checks_text = "   - Evaluate each visible indicator's accuracy with specific evidence."

        prompt_text = f"""{trade_context}

{indicator_context}

Look at the chart images above ({', '.join(timeframes)}) and evaluate our trading bot's analysis.

YOUR TASK — Be specific and critical:
1. TREND CHECK: Is the higher timeframe aligned with the signal direction?
2. STRATEGY CHECKLIST (specific to {strategy}):
{checks_text}
3. INDICATOR ACCURACY: For each indicator drawn on the chart (listed in DRAWN ON CHART), is it correctly computed and placed? Call out anything mislabeled with evidence.
4. ENTRY QUALITY: Is the entry zone well-chosen? Are candles showing rejection/absorption before entry?
5. SL/TP PLACEMENT: Are SL and TP at logical structural points (not too tight, not too loose)?
6. OVERALL VERDICT: Good trade or poor trade? And WHY specifically.

Be brutally honest. If an indicator is wrong or mislabeled, call it out with specific evidence from the chart."""

        # Send charts to Telegram first (so user sees them) + collect base64
        chart_base64_list = []

        async with aiohttp.ClientSession() as session:
            for tf in timeframes:
                try:
                    # Fetch more bars so chart_generator has good data
                    url = f"http://localhost:8000/api/live/candles/{symbol}?timeframe={tf}&bars=1000"
                    async with session.get(url, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                        if resp.status != 200:
                            logger.warning(f"Could not fetch {symbol} {tf}: status {resp.status}")
                            continue
                        data = await resp.json()
                        candles = data.get("candles", [])
                        if len(candles) < 20:
                            continue
                except Exception as tf_err:
                    logger.warning(f"Failed to fetch {tf}: {tf_err}")
                    continue

                try:
                    from chart_generator import generate_chart_image
                    indicators_data = data.get("indicators_snapshot", {})
                    indicators_data["atr_values"] = data.get("atr_values", [])
                    indicators_data["premium_discount"] = data.get("premium_discount")
                    # Strategy-specific series already computed by /live/candles
                    indicators_data["bb_upper"] = data.get("bb_upper", [])
                    indicators_data["bb_basis"] = data.get("bb_basis", [])
                    indicators_data["bb_lower"] = data.get("bb_lower", [])
                    indicators_data["vwap_values"] = data.get("vwap_values", [])
                    indicators_data["volume_profile"] = data.get("volume_profile")

                    chart_bytes = generate_chart_image(
                        candles=candles,
                        indicators=indicators_data,
                        fvg_bullish=data.get("fvg_bullish_zones", []),
                        fvg_bearish=data.get("fvg_bearish_zones", []),
                        ob_bullish=data.get("ob_bullish_zones", []),
                        ob_bearish=data.get("ob_bearish_zones", []),
                        eqh_zones=data.get("eqh_zones", []),
                        eql_zones=data.get("eql_zones", []),
                        symbol=symbol,
                        timeframe=tf,
                        signal_log=None,
                        enabled_indicators=strategy_defaults,
                    )
                    logger.info(
                        f"[AI_ANALYSIS] Generating chart for strategy: {strategy} "
                        f"| indicators: {[k for k, v in strategy_defaults.items() if v]}"
                    )

                    if chart_bytes:
                        # Send to Telegram for user to see
                        current_price = candles[-1]["close"] if candles else 0
                        signal_emoji = "🟢" if signal == "BUY" else "🔴" if signal == "SELL" else "⏸️"
                        caption = (
                            f"{signal_emoji} <b>{signal} {symbol}</b> | {tf}\n"
                            f"Strategy: <b>{strategy}</b>\n"
                            f"💰 {current_price:.5f}"
                        )
                        await send_photo(chat_id, chart_bytes, caption)
                        # Store base64 for Gemini
                        import base64
                        chart_base64_list.append({
                            "timeframe": tf,
                            "b64": base64.b64encode(chart_bytes).decode(),
                        })
                        logger.info(f"✅ Chart sent to Telegram: {symbol} {tf}")
                except Exception as chart_err:
                    logger.warning(f"Chart generation for {tf} failed: {chart_err}")

        # Call Gemini with images (base64) + trade context
        signal_emoji = "🟢" if signal == "BUY" else "🔴" if signal == "SELL" else "⏸️"

        nano_messages = [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt_text},
                    *[
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:image/png;base64,{item['b64']}",
                                "detail": "high",
                            }
                        }
                        for item in chart_base64_list
                    ],
                ],
            }
        ]

        try:
            async with aiohttp.ClientSession() as session:
                nano_resp = await session.post(
                    "https://nano-gpt.com/api/v1/chat/completions",
                    json={
                        "model": "google/gemini-pro-latest",
                        "messages": nano_messages,
                        "max_tokens": 2048,
                        "temperature": 0.3,
                    },
                    headers={
                        "Content-Type": "application/json",
                        "Authorization": f"Bearer {settings.nano_gpt_api_key}",
                    },
                    timeout=aiohttp.ClientTimeout(total=120),
                )

                if nano_resp.status == 200:
                    nano_data = await nano_resp.json()
                    analysis = nano_data.get("choices", [{}])[0].get("message", {}).get("content", "")

                    if analysis:
                        # ── Clean Markdown and truncate for Telegram ──
                        import re
                        clean = analysis
                        clean = re.sub(r'\*\*(.+?)\*\*', r'<b>\1</b>', clean)
                        clean = re.sub(r'(?<!<)\*(?!\*)(.+?)(?<!<)\*(?!\*)', r'\1', clean)
                        clean = re.sub(r'(?<!<)_(.+?)_(?![>*])', r'\1', clean)
                        clean = re.sub(r'^#{1,3}\s+', '● ', clean, flags=re.MULTILINE)
                        clean = re.sub(r'^[-•]\s+', '○ ', clean, flags=re.MULTILINE)
                        clean = re.sub(r'^\d+\.\s+', '○ ', clean, flags=re.MULTILINE)
                        clean = re.sub(r'```[\w]*', '', clean)
                        clean = re.sub(r'```', '', clean)
                        clean = re.sub(r'`(.+?)`', r"'\1'", clean)
                        clean = re.sub(r'\n{3,}', '\n\n', clean)
                        if len(clean) > 3500:
                            clean = clean[:3497] + '...'

                        report_lines = [
                            f"🤖 <b>Rapport Gemini — {strategy}</b>",
                            f"",
                            f"{signal_emoji} <b>{signal} {symbol}</b>",
                            f"📊 Timeframes: <b>{', '.join(timeframes)}</b>",
                            f"💰 Entry: <code>{entry_price}</code>",
                            f"🛑 SL: <code>{sl}</code>",
                            f"🎯 TP: <code>{tp}</code>",
                            f"",
                            f"━━━━━━━━━━━━━━━━━━━━",
                            f"",
                        ]
                        report_lines.append(clean)
                        report_lines.append("")
                        report_lines.append("━━━━━━━━━━━━━━━━━━━━")
                        report_lines.append(f"<b>Bot reasoning:</b> {reason}")

                        # Expose the report to the frontend via /live/nano-status
                        # (raw markdown version, before Telegram HTML cleaning)
                        entry["analysis_data"] = {
                            "report": analysis,
                            "strategy": strategy,
                            "symbol": symbol,
                            "signal": signal,
                            "timeframes": timeframes,
                            "entry_price": entry_price,
                            "sl": sl,
                            "tp": tp,
                            "rr": rr,
                        }
                        entry["status"] = "done"

                        await edit_message(chat_id, message_id, "\n".join(report_lines))
                        logger.info(f"✅ NanoGPT analysis complete for {symbol} ({strategy})")
                    else:
                        entry["status"] = "error"
                        entry["analysis_data"] = {"error": "Réponse Gemini vide"}
                        await edit_message(chat_id, message_id,
                            f"⚠️ <b>Réponse Gemini vide</b>\n\nL'analyse n'a pas pu être générée. Veuillez réessayer.")
                else:
                    nano_err = await nano_resp.text()
                    logger.error(f"NanoGPT API error: {nano_resp.status} — {nano_err}")
                    entry["status"] = "error"
                    entry["analysis_data"] = {"error": f"Gemini HTTP {nano_resp.status}"}
                    await edit_message(chat_id, message_id,
                        f"❌ <b>Erreur Gemini</b>\n\nCode: {nano_resp.status}\n<code>{nano_err[:200]}</code>")

        except aiohttp.ClientError as e:
            logger.error(f"NanoGPT connection error: {e}")
            entry["status"] = "error"
            entry["analysis_data"] = {"error": f"Connexion Gemini: {e}"}
            await edit_message(chat_id, message_id,
                f"❌ <b>Erreur de connexion Gemini</b>\n\n<code>{str(e)[:200]}</code>")

    except Exception as e:
        logger.error(f"_handle_nano_confirmed error: {e}", exc_info=True)
        try:
            await send_message(chat_id, f"❌ Erreur lors de l'analyse:\n<code>{str(e)[:200]}</code>")
        except Exception:
            pass


# ──────────────────────────────────────────────
# UPDATE PROCESSOR
# ──────────────────────────────────────────────

def _is_owner_chat(chat_id) -> bool:
    """The bot token leaked once: only the configured chat may spend the NanoGPT key."""
    return str(chat_id) == str(settings.telegram_chat_id).strip()


async def process_update(update: Dict):
    """Process a single Telegram update."""
    try:
        # Handle text commands
        if "message" in update:
            msg = update["message"]
            chat_id = msg["chat"]["id"]
            if not _is_owner_chat(chat_id):
                logger.warning("Telegram message ignored: chat is not the configured one")
                return
            text = msg.get("text", "")

            if text.startswith("/start"):
                await handle_start(chat_id)
            elif text.startswith("/chart"):
                await handle_chart(chat_id)

        # Handle inline keyboard callbacks
        elif "callback_query" in update:
            cb = update["callback_query"]
            cb_id = cb["id"]
            chat_id = cb["message"]["chat"]["id"]
            if not _is_owner_chat(chat_id):
                logger.warning("Telegram callback ignored: chat is not the configured one")
                return
            message_id = cb["message"]["message_id"]
            data = cb.get("data", "")

            if data.startswith("sym_"):
                symbol = data[4:]
                await answer_callback(cb_id, f"Symbole: {symbol}")
                await handle_symbol_selected(chat_id, message_id, symbol)

            elif data.startswith("tog_"):
                indicator = data[4:]
                await answer_callback(cb_id)
                await handle_toggle(chat_id, message_id, indicator)

            elif data == "generate":
                await answer_callback(cb_id, "Génération en cours...")
                await handle_generate(chat_id, message_id)

            elif data == "back_symbols":
                await answer_callback(cb_id)
                text = "📈 <b>Choisis un symbole :</b>"
                await edit_message(chat_id, message_id, text,
                                   reply_markup=build_symbol_keyboard())

            # ── NanoGPT AI Analysis Confirmation ──────────────────────────────
            elif data.startswith("nano_yes_"):
                pending_id = data[len("nano_yes_"):]
                await answer_callback(cb_id, "Analyse en cours... ⏳")
                await _handle_nano_confirmed(chat_id, message_id, pending_id, confirmed=True)

            elif data.startswith("nano_no_"):
                pending_id = data[len("nano_no_"):]
                await answer_callback(cb_id, "Analyse annulée.")
                await _handle_nano_confirmed(chat_id, message_id, pending_id, confirmed=False)

    except Exception as e:
        logger.error(f"Error processing update: {e}", exc_info=True)


# ──────────────────────────────────────────────
# POLLING LOOP
# ──────────────────────────────────────────────

async def run_telegram_bot():
    """Main polling loop for the Telegram bot."""
    if not settings.telegram_bot_enabled or not API_BASE:
        logger.info("Telegram bot is disabled or not configured")
        return

    logger.info("🤖 Telegram bot starting (polling)...")

    # Delete any pending webhook (in case one was set before)
    await api_call("deleteWebhook", {"drop_pending_updates": True})
    
    # Verify bot identity
    me = await api_call("getMe")
    if me.get("ok"):
        bot_name = me["result"].get("username", "?")
        logger.info(f"🤖 Telegram bot connected: @{bot_name}")
    else:
        logger.error(f"❌ Failed to connect Telegram bot: {me}")
        return

    offset = 0
    error_count = 0
    max_errors = 10

    while True:
        try:
            result = await api_call("getUpdates", {
                "offset": offset,
                "timeout": 30,
                "allowed_updates": ["message", "callback_query"],
            })

            if result.get("ok"):
                error_count = 0
                for update in result.get("result", []):
                    offset = update["update_id"] + 1
                    # Process each update in a separate task (non-blocking)
                    asyncio.create_task(process_update(update))
            else:
                error_count += 1
                logger.warning(f"getUpdates error ({error_count}/{max_errors}): {result}")
                if error_count >= max_errors:
                    logger.error("Too many consecutive errors, stopping bot")
                    break
                await asyncio.sleep(5)

        except asyncio.CancelledError:
            logger.info("🤖 Telegram bot stopping (cancelled)")
            break
        except Exception as e:
            error_count += 1
            logger.error(f"Polling error ({error_count}/{max_errors}): {e}")
            if error_count >= max_errors:
                break
            await asyncio.sleep(5)

    logger.info("🤖 Telegram bot stopped")

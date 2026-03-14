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

logger = logging.getLogger(__name__)

# ──────────────────────────────────────────────
# CONFIG
# ──────────────────────────────────────────────
BOT_TOKEN = "8322078416:AAHNLNYoPZ3zykHfnaUOQl_hek0-LNusJRw"
CHAT_ID = "-1002724439915"
API_BASE = f"https://api.telegram.org/bot{BOT_TOKEN}"

SYMBOLS = [
    "EURUSD", "USDJPY", "GBPJPY", "XAUUSD",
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
INTERNAL_API = "http://localhost:8000/api"


# ──────────────────────────────────────────────
# TELEGRAM API HELPERS
# ──────────────────────────────────────────────

async def api_call(method: str, data: Dict = None, files: Dict = None) -> Dict:
    """Call Telegram Bot API."""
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
# UPDATE PROCESSOR
# ──────────────────────────────────────────────

async def process_update(update: Dict):
    """Process a single Telegram update."""
    try:
        # Handle text commands
        if "message" in update:
            msg = update["message"]
            chat_id = msg["chat"]["id"]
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

    except Exception as e:
        logger.error(f"Error processing update: {e}", exc_info=True)


# ──────────────────────────────────────────────
# POLLING LOOP
# ──────────────────────────────────────────────

async def run_telegram_bot():
    """Main polling loop for the Telegram bot."""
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

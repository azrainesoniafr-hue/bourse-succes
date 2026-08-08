"""
Server-side chart generator using matplotlib.
Generates professional candlestick charts with SMC/ICT indicators.
Used by the Telegram bot to send chart images.
"""

import io
import logging
from datetime import datetime
from typing import Dict, List, Optional, Any

import numpy as np

logger = logging.getLogger(__name__)

HAS_MATPLOTLIB = False
_matplotlib_error = None

try:
    import matplotlib
    matplotlib.use('Agg')  # Non-interactive backend (no GUI needed)
    import matplotlib.pyplot as plt
    import matplotlib.patches as mpatches
    HAS_MATPLOTLIB = True
    print(f"[chart_generator] matplotlib {matplotlib.__version__} loaded OK (backend: {matplotlib.get_backend()})")
except Exception as _e:
    _matplotlib_error = str(_e)
    print(f"[chart_generator] *** matplotlib FAILED: {_e}")
    logger.warning(f"matplotlib init failed: {_e}")


# ──────────────────────────────────────────────
# PUBLIC API
# ──────────────────────────────────────────────

def generate_chart_image(
    candles: List[Dict],
    indicators: Dict[str, Any],
    fvg_bullish: List[Dict] = None,
    fvg_bearish: List[Dict] = None,
    ob_bullish: List[Dict] = None,
    ob_bearish: List[Dict] = None,
    eqh_zones: List[Dict] = None,
    eql_zones: List[Dict] = None,
    symbol: str = "",
    timeframe: str = "M15",
    signal_log: Dict = None,
    enabled_indicators: Dict[str, bool] = None,
) -> Optional[bytes]:
    """Generate a PNG chart image with candlesticks and selected indicators."""
    if not HAS_MATPLOTLIB:
        raise RuntimeError(f"matplotlib non disponible: {_matplotlib_error or 'import failed'}")

    if not candles or len(candles) < 10:
        raise ValueError(f"Pas assez de candles: {len(candles) if candles else 0}")

    try:
        return _generate_chart_impl(
            candles, indicators, fvg_bullish, fvg_bearish,
            ob_bullish, ob_bearish, eqh_zones, eql_zones,
            symbol, timeframe, signal_log, enabled_indicators,
        )
    except Exception as e:
        logger.error(f"Chart generation FAILED: {e}", exc_info=True)
        try:
            plt.close('all')
        except Exception:
            pass
        raise


# ──────────────────────────────────────────────
# HELPERS
# ──────────────────────────────────────────────

def _compute_rsi(closes: List[float], period: int = 14) -> List[Optional[float]]:
    """Wilder RSI. Returns a list aligned with *closes* (None during warmup)."""
    n = len(closes)
    out: List[Optional[float]] = [None] * n
    if n < period + 1:
        return out
    avg_gain = sum(max(closes[i] - closes[i - 1], 0.0) for i in range(1, period + 1)) / period
    avg_loss = sum(max(closes[i - 1] - closes[i], 0.0) for i in range(1, period + 1)) / period
    out[period] = 100.0 if avg_loss == 0 else 100.0 - 100.0 / (1.0 + avg_gain / avg_loss)
    for i in range(period + 1, n):
        d = closes[i] - closes[i - 1]
        avg_gain = (avg_gain * (period - 1) + max(d, 0.0)) / period
        avg_loss = (avg_loss * (period - 1) + max(-d, 0.0)) / period
        out[i] = 100.0 if avg_loss == 0 else 100.0 - 100.0 / (1.0 + avg_gain / avg_loss)
    return out


# ──────────────────────────────────────────────
# COLORS
# ──────────────────────────────────────────────
BG_COLOR = '#0a0e27'
GRID_COLOR = '#1a1e3a'
BORDER_COLOR = '#333'
TEXT_DIM = '#888'

C_BULL = '#10b981'   # Green
C_BEAR = '#ef4444'   # Red
C_MA_FAST = '#3b82f6' # Blue
C_MA_SLOW = '#f59e0b' # Amber
C_BOS_BULL = '#10b981'
C_BOS_BEAR = '#ef4444'
C_CHOCH = '#f59e0b'  # Amber/yellow
C_FVG_BULL = '#10b981'
C_FVG_BEAR = '#ef4444'
C_OB_BULL = '#22c55e'
C_OB_BEAR = '#dc2626'
C_EQH = '#a855f7'    # Purple
C_EQL = '#ec4899'    # Pink
C_SWEEP_BULL = '#2ed573'
C_SWEEP_BEAR = '#ff4757'
C_LIQ_BULL = '#10b981'
C_LIQ_BEAR = '#ef4444'
C_ENTRY = '#fbbf24'  # Gold
C_SL = '#ef4444'
C_TP = '#10b981'
C_SESSION_ASIA = '#ffc107'
C_SESSION_LDN = '#2196f3'
C_SESSION_NY = '#4caf50'


# ──────────────────────────────────────────────
# CHART IMPLEMENTATION
# ──────────────────────────────────────────────

def _generate_chart_impl(
    candles, indicators, fvg_bullish, fvg_bearish,
    ob_bullish, ob_bearish, eqh_zones, eql_zones,
    symbol, timeframe, signal_log, enabled_indicators,
) -> bytes:
    """Internal chart generation — all errors propagate to caller."""

    # Default: clean chart + ATR only (never assume SMC/ICT).
    # The AI Analysis pipeline always passes explicit strategy_defaults.
    if enabled_indicators is None:
        logger.warning(
            "[chart_generator] enabled_indicators=None — falling back to "
            "clean chart + ATR (no SMC/ICT overlays)."
        )
        enabled_indicators = {
            "MA Fast": False, "MA Slow": False, "BOS": False, "CHoCH": False,
            "FVG": False, "OB": False, "EQH": False, "EQL": False,
            "Sweep": False, "Sessions": False, "ATR": True,
            "Premium/Discount": False, "Judas Levels": False,
            "Liquidity": False, "BB": False, "VWAP": False,
            "VolumeProfile": False, "RSI": False,
        }

    if indicators is None:
        indicators = {}

    # ── Show last 500 candles (matches frontend better) ──
    N_DISPLAY = min(500, len(candles))
    display_candles = candles[-N_DISPLAY:]

    times = [datetime.utcfromtimestamp(int(c["time"])) for c in display_candles]
    opens = [float(c["open"]) for c in display_candles]
    highs = [float(c["high"]) for c in display_candles]
    lows = [float(c["low"]) for c in display_candles]
    closes = [float(c["close"]) for c in display_candles]

    first_time = int(display_candles[0]["time"])
    last_time = int(display_candles[-1]["time"])
    n = len(display_candles)

    # Helper: unix timestamp → display index (clamped to [0, n-1])
    def t2i(t):
        t = int(t) if t else 0
        if t <= first_time:
            return 0
        if t >= last_time:
            return n - 1
        for i, candle in enumerate(display_candles):
            if int(candle["time"]) >= t:
                return i
        return n - 1

    # ──────────────────────────────────────────────
    # FIGURE SETUP — Dark theme (+ optional RSI sub-panel)
    # ──────────────────────────────────────────────
    rsi_display = None
    if enabled_indicators.get("RSI", False):
        rsi_full = indicators.get("rsi_values")
        if not rsi_full or len(rsi_full) < len(candles):
            rsi_full = _compute_rsi([float(c["close"]) for c in candles], 14)
        rsi_display = rsi_full[-N_DISPLAY:]

    if rsi_display is not None:
        fig, (ax, ax_rsi) = plt.subplots(
            2, 1, figsize=(18, 12), facecolor=BG_COLOR, sharex=True,
            gridspec_kw={"height_ratios": [4, 1], "hspace": 0.05},
        )
        ax_rsi.set_facecolor(BG_COLOR)
        ax_rsi.tick_params(colors=TEXT_DIM, labelsize=7)
        for spine in ax_rsi.spines.values():
            spine.set_color(BORDER_COLOR)
        ax_rsi.grid(True, color=GRID_COLOR, linewidth=0.5, alpha=0.5)
    else:
        fig, ax = plt.subplots(1, 1, figsize=(18, 10), facecolor=BG_COLOR)
        ax_rsi = None
    ax.set_facecolor(BG_COLOR)
    ax.tick_params(colors=TEXT_DIM, labelsize=7)
    for spine in ax.spines.values():
        spine.set_color(BORDER_COLOR)
    ax.grid(True, color=GRID_COLOR, linewidth=0.5, alpha=0.5)
    ax.yaxis.tick_right()
    ax.yaxis.set_label_position("right")

    # Track indicator counts for subtitle
    ind_counts = {}

    # ──────────────────────────────────────────────
    # 1. SESSIONS BACKGROUND
    # ──────────────────────────────────────────────
    if enabled_indicators.get("Sessions", False):
        for i, t in enumerate(times):
            hour = t.hour
            if 0 <= hour < 8:
                ax.axvspan(i - 0.5, i + 0.5, color=C_SESSION_ASIA, alpha=0.03)
            elif 8 <= hour < 16:
                ax.axvspan(i - 0.5, i + 0.5, color=C_SESSION_LDN, alpha=0.03)
            elif 13 <= hour < 21:
                ax.axvspan(i - 0.5, i + 0.5, color=C_SESSION_NY, alpha=0.03)

    # ──────────────────────────────────────────────
    # 2. CANDLESTICKS
    # ──────────────────────────────────────────────
    for i in range(n):
        o, h, lo, c = opens[i], highs[i], lows[i], closes[i]
        color = C_BULL if c >= o else C_BEAR
        body_bottom = min(o, c)
        body_height = max(abs(c - o), (h - lo) * 0.008)
        ax.add_patch(mpatches.Rectangle(
            (i - 0.35, body_bottom), 0.7, body_height,
            facecolor=color, edgecolor=color, linewidth=0.5
        ))
        ax.plot([i, i], [lo, body_bottom], color=color, linewidth=0.7)
        ax.plot([i, i], [body_bottom + body_height, h], color=color, linewidth=0.7)

    # ──────────────────────────────────────────────
    # 3. MOVING AVERAGES
    # ──────────────────────────────────────────────
    if enabled_indicators.get("MA Fast", False):
        ma_fast = [float(c.get("ma_fast", 0) or 0) for c in display_candles]
        pts = [(i, v) for i, v in enumerate(ma_fast) if v > 0]
        if pts:
            ax.plot([p[0] for p in pts], [p[1] for p in pts],
                    color=C_MA_FAST, linewidth=1.2, alpha=0.9, label='MA 20')
            ind_counts["MA20"] = len(pts)

    if enabled_indicators.get("MA Slow", False):
        ma_slow = [float(c.get("ma_slow", 0) or 0) for c in display_candles]
        pts = [(i, v) for i, v in enumerate(ma_slow) if v > 0]
        if pts:
            ax.plot([p[0] for p in pts], [p[1] for p in pts],
                    color=C_MA_SLOW, linewidth=1.2, alpha=0.9, label='MA 50')
            ind_counts["MA50"] = len(pts)

    # ──────────────────────────────────────────────
    # 3b. BOLLINGER BANDS (basis + upper/lower, data from /live/candles)
    # ──────────────────────────────────────────────
    if enabled_indicators.get("BB", False):
        def _tail(key):
            vals = indicators.get(key) or []
            return vals[-N_DISPLAY:] if len(vals) >= N_DISPLAY else vals
        for key, color, lbl in (
            ("bb_upper", '#8b5cf6', 'BB upper'),
            ("bb_basis", '#60a5fa', 'BB basis'),
            ("bb_lower", '#8b5cf6', 'BB lower'),
        ):
            series = _tail(key)
            pts = [(i, float(v)) for i, v in enumerate(series)
                   if v is not None]
            if pts:
                ax.plot([p[0] for p in pts], [p[1] for p in pts],
                        color=color, linewidth=1.0, alpha=0.85, label=lbl)
        # Fill between upper/lower for the squeeze visual
        up, lo = _tail("bb_upper"), _tail("bb_lower")
        xs = [i for i in range(min(len(up), len(lo)))
              if up[i] is not None and lo[i] is not None]
        if xs:
            ax.fill_between(xs, [float(lo[i]) for i in xs],
                            [float(up[i]) for i in xs],
                            color='#8b5cf6', alpha=0.07)
            ind_counts["BB"] = len(xs)

    # ──────────────────────────────────────────────
    # 3c. VWAP
    # ──────────────────────────────────────────────
    if enabled_indicators.get("VWAP", False):
        vwap_series = indicators.get("vwap_values") or []
        vwap_series = (vwap_series[-N_DISPLAY:]
                       if len(vwap_series) >= N_DISPLAY else vwap_series)
        pts = [(i, float(v)) for i, v in enumerate(vwap_series)
               if v is not None]
        if pts:
            ax.plot([p[0] for p in pts], [p[1] for p in pts],
                    color='#22d3ee', linewidth=1.4, alpha=0.9, label='VWAP')
            ind_counts["VWAP"] = len(pts)

    # ──────────────────────────────────────────────
    # 4. FVG ZONES (filled rectangles that extend to right edge)
    # ──────────────────────────────────────────────
    if enabled_indicators.get("FVG", False):
        fvg_count = 0
        for zone in (fvg_bullish or []):
            x_start = t2i(zone["start_time"])
            x_end = t2i(zone.get("end_time", last_time))
            width = max(x_end - x_start, 3)
            height = zone["upper"] - zone["lower"]
            if height > 0:
                ax.add_patch(mpatches.Rectangle(
                    (x_start, zone["lower"]), width, height,
                    facecolor=C_FVG_BULL, alpha=0.18, edgecolor=C_FVG_BULL,
                    linewidth=0.8, linestyle='--'
                ))
                fvg_count += 1
        for zone in (fvg_bearish or []):
            x_start = t2i(zone["start_time"])
            x_end = t2i(zone.get("end_time", last_time))
            width = max(x_end - x_start, 3)
            height = zone["upper"] - zone["lower"]
            if height > 0:
                ax.add_patch(mpatches.Rectangle(
                    (x_start, zone["lower"]), width, height,
                    facecolor=C_FVG_BEAR, alpha=0.18, edgecolor=C_FVG_BEAR,
                    linewidth=0.8, linestyle='--'
                ))
                fvg_count += 1
        if fvg_count:
            ind_counts["FVG"] = fvg_count

    # ──────────────────────────────────────────────
    # 5. ORDER BLOCKS (filled rectangles that extend to right edge)
    # ──────────────────────────────────────────────
    if enabled_indicators.get("OB", False):
        ob_count = 0
        for zone in (ob_bullish or []):
            x_start = t2i(zone["start_time"])
            x_end = t2i(zone.get("end_time", last_time))
            width = max(x_end - x_start, 4)
            height = zone["upper"] - zone["lower"]
            if height > 0:
                ax.add_patch(mpatches.Rectangle(
                    (x_start, zone["lower"]), width, height,
                    facecolor=C_OB_BULL, alpha=0.22, edgecolor=C_OB_BULL, linewidth=1.2
                ))
                mid_x = x_start + width * 0.5
                mid_y = zone["lower"] + height * 0.5
                ax.annotate('OB', xy=(mid_x, mid_y), fontsize=5.5, fontweight='bold',
                            color=C_OB_BULL, ha='center', va='center', alpha=0.7)
                ob_count += 1
        for zone in (ob_bearish or []):
            x_start = t2i(zone["start_time"])
            x_end = t2i(zone.get("end_time", last_time))
            width = max(x_end - x_start, 4)
            height = zone["upper"] - zone["lower"]
            if height > 0:
                ax.add_patch(mpatches.Rectangle(
                    (x_start, zone["lower"]), width, height,
                    facecolor=C_OB_BEAR, alpha=0.22, edgecolor=C_OB_BEAR, linewidth=1.2
                ))
                mid_x = x_start + width * 0.5
                mid_y = zone["lower"] + height * 0.5
                ax.annotate('OB', xy=(mid_x, mid_y), fontsize=5.5, fontweight='bold',
                            color=C_OB_BEAR, ha='center', va='center', alpha=0.7)
                ob_count += 1
        if ob_count:
            ind_counts["OB"] = ob_count

    # ──────────────────────────────────────────────
    # 6. BOS EVENTS — show ALL (don't skip if outside window)
    # ──────────────────────────────────────────────
    if enabled_indicators.get("BOS", False):
        bos_count = 0
        for event in (indicators.get("bos_events") or []):
            evt_time = int(event["time"])
            # Skip only if the event is entirely after the display window
            if evt_time > last_time:
                continue
            idx = t2i(evt_time)
            start_idx = t2i(event.get("start_time", evt_time))
            color = C_BOS_BULL if event["direction"] == "bullish" else C_BOS_BEAR

            # Clamp line start to 0
            line_start = max(0, start_idx)
            if line_start < idx:
                ax.plot([line_start, idx], [event["price"], event["price"]],
                        color=color, linewidth=1, linestyle='--', alpha=0.7)
            ax.annotate('BOS', xy=(idx, event["price"]), fontsize=6, fontweight='bold',
                        color=color, ha='center',
                        va='bottom' if event["direction"] == "bullish" else 'top')
            bos_count += 1
        if bos_count:
            ind_counts["BOS"] = bos_count

    # ──────────────────────────────────────────────
    # 7. CHoCH EVENTS — show ALL
    # ──────────────────────────────────────────────
    if enabled_indicators.get("CHoCH", False):
        choch_count = 0
        for event in (indicators.get("choch_events") or []):
            evt_time = int(event["time"])
            if evt_time > last_time:
                continue
            idx = t2i(evt_time)
            start_idx = t2i(event.get("start_time", evt_time))
            is_bull = event.get("direction") == "bullish"
            color = C_CHOCH

            line_start = max(0, start_idx)
            if line_start < idx:
                ax.plot([line_start, idx], [event["price"], event["price"]],
                        color=color, linewidth=1.2, linestyle='--', alpha=0.8)
            ax.annotate('CHoCH', xy=(idx, event["price"]), fontsize=6, fontweight='bold',
                        color=color, ha='center',
                        va='bottom' if is_bull else 'top')
            choch_count += 1
        if choch_count:
            ind_counts["CHoCH"] = choch_count

    # ──────────────────────────────────────────────
    # 8. EQH ZONES (dotted lines with touch markers)
    # ──────────────────────────────────────────────
    if enabled_indicators.get("EQH", False):
        eqh_count = 0
        for zone in (eqh_zones or []):
            price = float(zone.get("level", zone.get("price", 0)))
            if not price:
                continue
            x_start = t2i(zone["start_time"])
            x_end = t2i(zone.get("end_time", last_time))

            # Draw dotted line across the zone
            ax.plot([x_start, n - 1], [price, price],
                    color=C_EQH, linewidth=1.2, linestyle=':', alpha=0.7)

            # Label at the right side
            count = zone.get("count", 2)
            ax.annotate(f'EQH x{count}', xy=(n - 1, price), fontsize=6.5,
                        fontweight='bold', color=C_EQH, ha='right',
                        va='bottom', xytext=(0, 3), textcoords='offset points',
                        bbox=dict(boxstyle='round,pad=0.2', facecolor=C_EQH, alpha=0.15))

            # Touch point markers
            for tt in zone.get("touch_times", []):
                ti = t2i(tt)
                if 0 <= ti < n:
                    ax.plot(ti, price, 'o', color=C_EQH, markersize=2.5, alpha=0.5)
            eqh_count += 1
        if eqh_count:
            ind_counts["EQH"] = eqh_count

    # ──────────────────────────────────────────────
    # 9. EQL ZONES (dotted lines with touch markers)
    # ──────────────────────────────────────────────
    if enabled_indicators.get("EQL", False):
        eql_count = 0
        for zone in (eql_zones or []):
            price = float(zone.get("level", zone.get("price", 0)))
            if not price:
                continue
            x_start = t2i(zone["start_time"])
            x_end = t2i(zone.get("end_time", last_time))

            ax.plot([x_start, n - 1], [price, price],
                    color=C_EQL, linewidth=1.2, linestyle=':', alpha=0.7)

            count = zone.get("count", 2)
            ax.annotate(f'EQL x{count}', xy=(n - 1, price), fontsize=6.5,
                        fontweight='bold', color=C_EQL, ha='right',
                        va='top', xytext=(0, -3), textcoords='offset points',
                        bbox=dict(boxstyle='round,pad=0.2', facecolor=C_EQL, alpha=0.15))

            for tt in zone.get("touch_times", []):
                ti = t2i(tt)
                if 0 <= ti < n:
                    ax.plot(ti, price, 'o', color=C_EQL, markersize=2.5, alpha=0.5)
            eql_count += 1
        if eql_count:
            ind_counts["EQL"] = eql_count

    # ──────────────────────────────────────────────
    # 10. SWEEP EVENTS — show ALL within window
    # ──────────────────────────────────────────────
    if enabled_indicators.get("Sweep", False):
        sweep_count = 0
        for event in (indicators.get("sweep_events") or []):
            evt_time = int(event["time"])
            if evt_time > last_time:
                continue
            idx = t2i(evt_time)
            is_bearish = event["direction"] == "bearish"
            color = C_SWEEP_BEAR if is_bearish else C_SWEEP_BULL

            # Dashed line from level start to sweep point
            level_start = t2i(event.get("level_start_time", evt_time))
            line_start = max(0, level_start)
            if line_start < idx:
                ax.plot([line_start, idx], [event["price"], event["price"]],
                        color=color, linewidth=1.5, linestyle='--', alpha=0.8)

            # Sweep area (filled zone between level and extreme)
            extreme = event.get("sweep_extreme", event["price"])
            if extreme != event["price"]:
                zone_lo = min(float(event["price"]), float(extreme))
                zone_hi = max(float(event["price"]), float(extreme))
                zone_h = zone_hi - zone_lo
                if zone_h > 0:
                    ax.add_patch(mpatches.Rectangle(
                        (idx - 1.5, zone_lo), 3, zone_h,
                        facecolor=color, alpha=0.25, edgecolor=color, linewidth=0.8
                    ))

            # Label
            label = "SWEEP"
            src = event.get("source", "")
            if src in ("eqh", "eql"):
                label += f" {src.upper()}"
            sweep_type = event.get("type", "")
            if sweep_type:
                label += f" ({sweep_type})"
            ax.annotate(label, xy=(idx, event["price"]), fontsize=5.5, fontweight='bold',
                        color='white', ha='center',
                        va='bottom' if not is_bearish else 'top',
                        xytext=(0, 5 if not is_bearish else -5),
                        textcoords='offset points',
                        bbox=dict(boxstyle='round,pad=0.3', facecolor=color, alpha=0.7,
                                  edgecolor=color))
            sweep_count += 1
        if sweep_count:
            ind_counts["SWEEP"] = sweep_count

    # ──────────────────────────────────────────────
    # 11. LIQUIDITY LEVELS (gated behind the "Liquidity" flag)
    # ──────────────────────────────────────────────
    if enabled_indicators.get("Liquidity", False):
        liq_bull = indicators.get("liquidity_bullish")
        liq_bear = indicators.get("liquidity_bearish")
        if liq_bull:
            ax.axhline(y=liq_bull, color=C_LIQ_BULL, linewidth=0.8, linestyle=':', alpha=0.6)
            fmt = f'{liq_bull:.5f}' if liq_bull < 10 else f'{liq_bull:.2f}'
            ax.annotate(f'Liq. Bull {fmt}', xy=(n - 1, liq_bull),
                        fontsize=5.5, color=C_LIQ_BULL, ha='right',
                        bbox=dict(boxstyle='round,pad=0.15', facecolor=BG_COLOR, alpha=0.8))
        if liq_bear:
            ax.axhline(y=liq_bear, color=C_LIQ_BEAR, linewidth=0.8, linestyle=':', alpha=0.6)
            fmt = f'{liq_bear:.5f}' if liq_bear < 10 else f'{liq_bear:.2f}'
            ax.annotate(f'Liq. Bear {fmt}', xy=(n - 1, liq_bear),
                        fontsize=5.5, color=C_LIQ_BEAR, ha='right',
                        bbox=dict(boxstyle='round,pad=0.15', facecolor=BG_COLOR, alpha=0.8))

    # ──────────────────────────────────────────────
    # 11b. VOLUME PROFILE LEVELS (POC / VAH / VAL)
    # ──────────────────────────────────────────────
    if enabled_indicators.get("VolumeProfile", False):
        vp = indicators.get("volume_profile") or {}
        for vp_key, vp_color, vp_lbl in (
            ("poc", '#fbbf24', 'POC'),
            ("vah", '#10b981', 'VAH'),
            ("val", '#ef4444', 'VAL'),
        ):
            lvl = vp.get(vp_key)
            if lvl:
                ax.axhline(y=lvl, color=vp_color, linewidth=1.1,
                           linestyle='--', alpha=0.75)
                fmt = f'{lvl:.5f}' if lvl < 10 else f'{lvl:.2f}'
                ax.annotate(f'{vp_lbl} {fmt}', xy=(n - 1, lvl),
                            fontsize=6, fontweight='bold', color=vp_color,
                            ha='right', va='bottom' if vp_key != 'val' else 'top',
                            bbox=dict(boxstyle='round,pad=0.15',
                                      facecolor=BG_COLOR, alpha=0.85,
                                      edgecolor=vp_color))
                ind_counts[vp_lbl] = fmt

    # ──────────────────────────────────────────────
    # 12a. ATR (as a second Y-axis panel)
    # ──────────────────────────────────────────────
    if enabled_indicators.get("ATR", False):
        atr_vals = indicators.get("atr_values")
        if atr_vals and len(atr_vals) >= len(candles):
            # Use last N_DISPLAY values
            atr_display = atr_vals[-N_DISPLAY:]
            pts = [(i, v) for i, v in enumerate(atr_display) if v is not None and v > 0]
            if pts:
                ax2 = ax.twinx()
                ax2.plot([p[0] for p in pts], [p[1] for p in pts],
                         color='#FF6B6B', linewidth=0.8, linestyle=':', alpha=0.7)
                ax2.set_ylabel('ATR', color='#FF6B6B', fontsize=7)
                ax2.tick_params(axis='y', colors='#FF6B6B', labelsize=6)
                ax2.spines['right'].set_color('#FF6B6B')
                ax2.spines['right'].set_alpha(0.3)
                ind_counts["ATR"] = len(pts)

    # ──────────────────────────────────────────────
    # 12b. PREMIUM / DISCOUNT ZONES (Fibonacci)
    # ──────────────────────────────────────────────
    if enabled_indicators.get("Premium/Discount", False):
        pd_data = indicators.get("premium_discount")
        if pd_data and pd_data.get("swing_high") and pd_data.get("swing_low"):
            sh = pd_data["swing_high"]
            sl_fib = pd_data["swing_low"]
            eq = pd_data["equilibrium"]
            zone = pd_data.get("zone", "")
            is_small = sh < 10

            # Equilibrium line
            ax.axhline(y=eq, color='#FFA500', linewidth=1.5, linestyle='--', alpha=0.7)
            fmt = f'{eq:.5f}' if is_small else f'{eq:.2f}'
            ax.annotate(f'EQ {fmt}', xy=(n - 1, eq),
                        fontsize=6, color='#FFA500', ha='right',
                        bbox=dict(boxstyle='round,pad=0.15', facecolor=BG_COLOR, alpha=0.8))

            # Premium zone (red shading)
            ax.axhspan(eq, sh, color='#ff0000', alpha=0.04)
            # Discount zone (green shading)
            ax.axhspan(sl_fib, eq, color='#00ff00', alpha=0.04)

            # Fibonacci levels
            for lev_name, lev_val in (pd_data.get("levels") or {}).items():
                if lev_name in ("0.236", "0.382", "0.618", "0.786"):
                    ax.axhline(y=lev_val, color='#404040', linewidth=0.5, linestyle=':', alpha=0.5)
                    fmt = f'{lev_val:.5f}' if is_small else f'{lev_val:.2f}'
                    ax.annotate(f'Fib {lev_name}', xy=(0, lev_val),
                                fontsize=4.5, color='#555', ha='left', va='bottom')

            # Zone badge in corner
            zone_color = '#ef4444' if 'PREMIUM' in zone else '#10b981' if 'DISCOUNT' in zone else '#FFA500'
            ax.text(0.98, 0.97, zone.replace('_', ' '),
                    transform=ax.transAxes, fontsize=9, fontweight='bold',
                    color=zone_color, ha='right', va='top',
                    bbox=dict(boxstyle='round,pad=0.4', facecolor=BG_COLOR, edgecolor=zone_color, alpha=0.9))
            ind_counts["P/D"] = zone

    # ──────────────────────────────────────────────
    # 12. SIGNAL (TP / SL / Entry) from last analysis
    # ──────────────────────────────────────────────
    if signal_log:
        entry = signal_log.get("entry_price") or signal_log.get("current_price")
        sl = signal_log.get("stop_loss_price")
        tp = signal_log.get("take_profit_price")
        signal = signal_log.get("signal", "HOLD")
        is_small = (entry or 0) < 10  # Forex vs commodities decimals

        if entry and signal in ("BUY", "SELL"):
            ax.axhline(y=entry, color=C_ENTRY, linewidth=1.5, linestyle='-', alpha=0.8)
            fmt = f'{entry:.5f}' if is_small else f'{entry:.2f}'
            ax.annotate(f'ENTRY {fmt}', xy=(n - 3, entry),
                        fontsize=7, fontweight='bold', color=C_ENTRY, ha='right',
                        bbox=dict(boxstyle='round,pad=0.3', facecolor=C_ENTRY, alpha=0.2))

        if sl:
            ax.axhline(y=sl, color=C_SL, linewidth=2, linestyle='-', alpha=0.9)
            fmt = f'{sl:.5f}' if is_small else f'{sl:.2f}'
            ax.annotate(f'SL {fmt}', xy=(n - 3, sl),
                        fontsize=7, fontweight='bold', color=C_SL, ha='right',
                        bbox=dict(boxstyle='round,pad=0.3', facecolor=C_SL, alpha=0.2))

        if tp:
            ax.axhline(y=tp, color=C_TP, linewidth=2, linestyle='-', alpha=0.9)
            fmt = f'{tp:.5f}' if is_small else f'{tp:.2f}'
            ax.annotate(f'TP {fmt}', xy=(n - 3, tp),
                        fontsize=7, fontweight='bold', color=C_TP, ha='right',
                        bbox=dict(boxstyle='round,pad=0.3', facecolor=C_TP, alpha=0.2))

    # ──────────────────────────────────────────────
    # TITLE with indicator counts
    # ──────────────────────────────────────────────
    signal_text = ""
    if signal_log and signal_log.get("signal") in ("BUY", "SELL"):
        s = signal_log
        rr = s.get("rr_ratio")
        price_val = s.get("current_price", 0)
        pfmt = f'{price_val:.5f}' if price_val < 10 else f'{price_val:.2f}'
        signal_text = f"  |  {s['signal']} @ {pfmt}"
        if rr:
            signal_text += f"  R:R 1:{rr:.1f}"

    ax.set_title(f"{symbol} {timeframe}{signal_text}",
                 color='white', fontsize=14, fontweight='bold', pad=12)

    # Subtitle: indicator counts
    if ind_counts:
        subtitle_parts = [f"{k}:{v}" for k, v in ind_counts.items()]
        ax.text(0.5, 1.01, "  |  ".join(subtitle_parts),
                transform=ax.transAxes, fontsize=7, color='#666',
                ha='center', va='bottom')

    # ──────────────────────────────────────────────
    # RSI SUB-PANEL (drawn last, below the price chart)
    # ──────────────────────────────────────────────
    if ax_rsi is not None and rsi_display is not None:
        pts = [(i, float(v)) for i, v in enumerate(rsi_display) if v is not None]
        if pts:
            ax_rsi.plot([p[0] for p in pts], [p[1] for p in pts],
                        color='#a78bfa', linewidth=1.1, alpha=0.95)
            ax_rsi.axhline(y=70, color='#ef4444', linewidth=0.7,
                           linestyle='--', alpha=0.6)
            ax_rsi.axhline(y=30, color='#10b981', linewidth=0.7,
                           linestyle='--', alpha=0.6)
            ax_rsi.axhspan(30, 70, color='#a78bfa', alpha=0.04)
            ax_rsi.annotate('70', xy=(n - 1, 70), fontsize=5.5,
                            color='#ef4444', ha='right', va='bottom')
            ax_rsi.annotate('30', xy=(n - 1, 30), fontsize=5.5,
                            color='#10b981', ha='right', va='top')
            ax_rsi.set_ylim(0, 100)
            ax_rsi.set_xlim(-2, n + 2)
            ax_rsi.set_ylabel('RSI(14)', color='#a78bfa', fontsize=7)
            ind_counts["RSI"] = len(pts)

    # ──────────────────────────────────────────────
    # X-AXIS TIME LABELS (on the bottom-most axis)
    # ──────────────────────────────────────────────
    x_ax = ax_rsi if ax_rsi is not None else ax
    n_labels = min(15, n // 30)
    if n_labels > 0:
        step = max(1, n // n_labels)
        tick_pos = list(range(0, n, step))
        tick_lbl = [times[i].strftime('%m/%d %H:%M') for i in tick_pos if i < len(times)]
        x_ax.set_xticks(tick_pos[:len(tick_lbl)])
        x_ax.set_xticklabels(tick_lbl, rotation=30, ha='right', fontsize=6, color=TEXT_DIM)
    if ax_rsi is not None:
        plt.setp(ax.get_xticklabels(), visible=False)

    ax.set_xlim(-2, n + 2)

    # Y-AXIS
    price_range = max(highs) - min(lows)
    ax.set_ylim(min(lows) - price_range * 0.03, max(highs) + price_range * 0.05)
    ax.yaxis.label.set_color(TEXT_DIM)

    # Footer: active indicators list
    active = [k for k, v in enabled_indicators.items() if v]
    if active:
        fig.text(0.01, 0.005, f"Indicators: {' | '.join(active)}  ({n} candles)",
                 fontsize=6.5, color='#555', ha='left', va='bottom')

    # ──────────────────────────────────────────────
    # EXPORT TO PNG BYTES
    # ──────────────────────────────────────────────
    plt.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format='png', dpi=150, bbox_inches='tight',
                facecolor=fig.get_facecolor(), edgecolor='none')
    plt.close(fig)
    buf.seek(0)

    result = buf.getvalue()
    logger.info(f"Chart generated: {symbol} ({n} candles, {len(result)} bytes, indicators: {ind_counts})")
    return result

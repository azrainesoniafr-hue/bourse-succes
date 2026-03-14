"""
Trade Chart Generator — clean candlestick chart with Entry / SL / TP only.
Sent to Telegram after each trade execution.
"""

import io
import logging
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

_BG         = "#0e1117"
_CANDLE_UP  = "#26a69a"
_CANDLE_DN  = "#ef5350"
_ENTRY_CLR  = "#ffd600"
_SL_CLR     = "#ff1744"
_TP_CLR     = "#00e676"


def generate_trade_chart(
    df: pd.DataFrame,
    symbol: str,
    direction: str,
    entry_price: float,
    stop_loss: float,
    take_profit: float,
    confidence: float,
    strategy_name: str,
    reasons: List[str],
    indicators: Dict[str, Any],
    metadata: Optional[Dict[str, Any]] = None,
) -> Optional[bytes]:
    """Generate a clean candlestick chart with Entry/SL/TP lines. Returns PNG bytes."""
    try:
        plot_df = df.tail(60).copy()
        if len(plot_df) < 5:
            return None

        for col in ("open", "high", "low", "close"):
            if col not in plot_df.columns:
                return None
            plot_df[col] = pd.to_numeric(plot_df[col], errors="coerce")

        # Decimal places per instrument
        sym = symbol.upper()
        if "JPY" in sym:
            dp = 3
        elif "XAU" in sym:
            dp = 2
        elif "XAG" in sym:
            dp = 3
        elif any(s in sym for s in ("US30", "US100", "US500")):
            dp = 1
        else:
            dp = 5

        # ── Figure ──────────────────────────────────────────────────
        fig, ax = plt.subplots(figsize=(12, 6), facecolor=_BG)
        ax.set_facecolor(_BG)

        x = np.arange(len(plot_df))
        opens  = plot_df["open"].values
        highs  = plot_df["high"].values
        lows   = plot_df["low"].values
        closes = plot_df["close"].values

        # Draw candles
        for i in range(len(x)):
            clr = _CANDLE_UP if closes[i] >= opens[i] else _CANDLE_DN
            ax.plot([x[i], x[i]], [lows[i], highs[i]], color=clr, linewidth=0.8)
            body_lo = min(opens[i], closes[i])
            body_hi = max(opens[i], closes[i])
            body_h  = max(body_hi - body_lo, (highs[i] - lows[i]) * 0.005)
            rect = mpatches.FancyBboxPatch(
                (x[i] - 0.35, body_lo), 0.7, body_h,
                boxstyle="round,pad=0.02", facecolor=clr, edgecolor=clr, linewidth=0.5,
            )
            ax.add_patch(rect)

        x_max = x[-1] + 3

        # ── Entry / SL / TP lines ──────────────────────────────────
        lkw = dict(linewidth=1.8, zorder=10)
        ax.axhline(entry_price, color=_ENTRY_CLR, linestyle="--", **lkw)
        ax.axhline(stop_loss,   color=_SL_CLR,    linestyle="--", **lkw)
        ax.axhline(take_profit, color=_TP_CLR,     linestyle="--", **lkw)

        lbl_x = x_max + 0.5
        ax.text(lbl_x, entry_price, f" ENTRY {entry_price:.{dp}f}",
                color=_ENTRY_CLR, fontsize=9, fontweight="bold", va="center")
        ax.text(lbl_x, stop_loss, f" SL {stop_loss:.{dp}f}",
                color=_SL_CLR, fontsize=9, fontweight="bold", va="center")
        ax.text(lbl_x, take_profit, f" TP {take_profit:.{dp}f}",
                color=_TP_CLR, fontsize=9, fontweight="bold", va="center")

        # Direction arrow on last candle
        arrow_clr = _CANDLE_UP if direction == "BUY" else _CANDLE_DN
        arrow_mk  = "^" if direction == "BUY" else "v"
        ax.scatter(x[-1], closes[-1], marker=arrow_mk, color=arrow_clr,
                   s=200, zorder=15, edgecolors="white", linewidths=0.8)

        # ── Title ───────────────────────────────────────────────────
        dir_label = "BUY" if direction == "BUY" else "SELL"
        ax.set_title(
            f"{strategy_name}  |  {symbol}  |  {dir_label}  |  Conf {confidence:.0f}%",
            color="white", fontsize=13, fontweight="bold", pad=10,
        )

        # ── Axes ────────────────────────────────────────────────────
        y_lo = float(plot_df["low"].min())
        y_hi = float(plot_df["high"].max())
        pad = (y_hi - y_lo) * 0.08
        ax.set_xlim(x[0] - 1, x_max + 8)
        ax.set_ylim(
            min(y_lo, stop_loss, take_profit) - pad,
            max(y_hi, stop_loss, take_profit) + pad,
        )
        ax.tick_params(colors="gray", labelsize=8)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        ax.spines["bottom"].set_color("gray")
        ax.spines["left"].set_color("gray")
        ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:.{dp}f}"))

        if hasattr(plot_df.index, "strftime"):
            ticks = list(range(0, len(x), max(1, len(x) // 6)))
            ax.set_xticks([x[i] for i in ticks])
            ax.set_xticklabels(
                [plot_df.index[i].strftime("%H:%M") for i in ticks],
                color="gray", fontsize=7,
            )
        else:
            ax.set_xticks([])

        now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        ax.text(0.98, 0.97, now_str, transform=ax.transAxes,
                fontsize=7, color="gray", va="top", ha="right")

        fig.tight_layout()

        buf = io.BytesIO()
        fig.savefig(buf, format="png", dpi=150, facecolor=_BG, bbox_inches="tight")
        plt.close(fig)
        buf.seek(0)
        return buf.getvalue()

    except Exception as e:
        logger.error(f"Chart generation error: {e}", exc_info=True)
        try:
            plt.close("all")
        except Exception:
            pass
        return None

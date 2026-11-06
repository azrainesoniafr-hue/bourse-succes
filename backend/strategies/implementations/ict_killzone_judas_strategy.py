"""
ICT_KILLZONE_JUDAS - ICT Kill Zone + Judas Swing strategy.

Core idea:
- Trade only in ICT kill zones (New York local time)
- Use HTF bias (H4 + previous daily range)
- Wait for liquidity sweep against HTF bias (Judas)
- Require MSS + displacement + FVG/OTE confluence
- Enforce minimum RR and symbol-aware SL buffers
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from ..base_strategy import BaseStrategy, Signal, StrategySignal
from ..strategy_factory import StrategyFactory

try:
    from zoneinfo import ZoneInfo
except Exception:  # pragma: no cover
    ZoneInfo = None


SUPPORTED_SYMBOLS = {
    "EURUSD",
    "USDJPY",
    "XAUUSD",
    "XAGUSD",
    "GBPUSD",
    "GBPJPY",
    "US30.CASH",
    "EURJPY",
}

SYMBOL_CONFIGS: Dict[str, Dict[str, float]] = {
    "EURUSD": {"pip": 0.0001, "sl_buffer": 0.0005, "min_sl_pips": 10, "rr": 2.5},
    "USDJPY": {"pip": 0.01, "sl_buffer": 0.05, "min_sl_pips": 10, "rr": 2.5},
    "XAUUSD": {"pip": 0.1, "sl_buffer": 2.0, "min_sl_pips": 25, "rr": 2.5},
    "XAGUSD": {"pip": 0.01, "sl_buffer": 0.2, "min_sl_pips": 20, "rr": 2.5},
    "GBPUSD": {"pip": 0.0001, "sl_buffer": 0.0005, "min_sl_pips": 12, "rr": 2.5},
    "GBPJPY": {"pip": 0.01, "sl_buffer": 0.05, "min_sl_pips": 18, "rr": 2.5},
    "US30.CASH": {"pip": 1.0, "sl_buffer": 20.0, "min_sl_pips": 40, "rr": 2.5},
    "EURJPY": {"pip": 0.01, "sl_buffer": 0.05, "min_sl_pips": 12, "rr": 2.5},
}

DEFAULT_CONFIG = {"pip": 0.0001, "sl_buffer": 0.0005, "min_sl_pips": 10, "rr": 2.5}

# NY/ET local kill zones (inclusive start, exclusive end) — ICT-standard times
KILL_ZONES: Dict[str, Tuple[int, int]] = {
    "ASIAN":        (19, 21),   # 19:00-21:00 NY = 00:00-02:00 UTC in winter
    "LONDON":       (2,  5),    # 02:00-05:00 NY = 07:00-10:00 UTC in winter
    "NY":           (8,  11),   # 08:00-11:00 NY = 13:00-16:00 UTC in winter
    "LONDON_CLOSE": (11, 13),   # 11:00-13:00 NY = 16:00-18:00 UTC in winter
}


def _cfg(symbol: str) -> Dict[str, float]:
    return SYMBOL_CONFIGS.get(symbol, DEFAULT_CONFIG)


SERVER_HOURS_FROM_NEW_YORK = pd.Timedelta(hours=7)


def _utc_timestamp(ts: Any) -> pd.Timestamp:
    """Bar stamps are on the server clock (New York + 7 h), even when labelled UTC.
    Read as true UTC they put every New York kill zone 2 to 3 hours off."""
    p = pd.Timestamp(ts)
    wall = p.tz_localize(None) if p.tzinfo is not None else p
    return (wall - SERVER_HOURS_FROM_NEW_YORK).tz_localize(
        "America/New_York", ambiguous=True, nonexistent="shift_forward"
    ).tz_convert("UTC")


def _utc_index(df: pd.DataFrame) -> pd.DatetimeIndex:
    if isinstance(df.index, pd.DatetimeIndex):
        idx = df.index
    elif "time" in df.columns:
        idx = pd.to_datetime(df["time"])
    else:
        # Fail loud (B8): this strategy is time-dependent (kill zones). The old
        # fallback fabricated a date_range anchored at wall-clock now(), which
        # silently anchored kill zones to the wrong time of day. Callers
        # (backtest/live engines) catch the exception and skip the bar.
        raise ValueError(
            "ICT_KILLZONE_JUDAS requires a DatetimeIndex or a 'time' column; "
            "cannot derive kill zones without real timestamps"
        )

    wall = idx.tz_localize(None) if idx.tz is not None else idx
    return (wall - SERVER_HOURS_FROM_NEW_YORK).tz_localize(
        "America/New_York", ambiguous=np.ones(len(wall), dtype=bool), nonexistent="shift_forward"
    ).tz_convert("UTC")


def _atr(df: pd.DataFrame, n: int = 14) -> float:
    if "atr" in df.columns and pd.notna(df["atr"].iloc[-1]):
        return float(df["atr"].iloc[-1])
    high_low = df["high"] - df["low"]
    high_close = (df["high"] - df["close"].shift()).abs()
    low_close = (df["low"] - df["close"].shift()).abs()
    tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
    val = tr.rolling(n).mean().iloc[-1]
    if pd.notna(val):
        return float(val)
    return float((df["high"] - df["low"]).iloc[-n:].mean())


def _ny_timezone():
    if ZoneInfo is not None:
        try:
            return ZoneInfo("America/New_York")
        except Exception:
            pass
    # DST-aware fallback: EDT (UTC-4) runs 2nd Sunday March → 1st Sunday November.
    # Using conservative date ranges: March 8 → November 1.
    _now = datetime.now(timezone.utc)
    _in_edt = (
        (_now.month > 3 or (_now.month == 3 and _now.day >= 8))
        and (_now.month < 11)
    )
    return timezone(timedelta(hours=-4 if _in_edt else -5))


def _active_killzone(ny_dt: datetime) -> str:
    h = ny_dt.hour
    if KILL_ZONES["ASIAN"][0] <= h < KILL_ZONES["ASIAN"][1]:
        return "ASIAN"
    if KILL_ZONES["LONDON"][0] <= h < KILL_ZONES["LONDON"][1]:
        return "LONDON"
    if KILL_ZONES["NY"][0] <= h < KILL_ZONES["NY"][1]:
        return "NY"
    if KILL_ZONES["LONDON_CLOSE"][0] <= h < KILL_ZONES["LONDON_CLOSE"][1]:
        return "LONDON_CLOSE"
    return "OFF"


def _find_fvg(df: pd.DataFrame, direction: str, start_idx: int = 0, lookback: int = 25) -> Optional[Dict[str, float]]:
    end = len(df) - 1
    start = max(max(2, start_idx + 2), end - lookback)
    for i in range(end, start - 1, -1):
        h_prev = float(df["high"].iloc[i - 2])
        l_prev = float(df["low"].iloc[i - 2])
        h_cur = float(df["high"].iloc[i])
        l_cur = float(df["low"].iloc[i])

        if direction == "BUY" and h_prev < l_cur:
            return {"high": l_cur, "low": h_prev, "mid": (l_cur + h_prev) / 2.0, "index": i}
        if direction == "SELL" and l_prev > h_cur:
            return {"high": l_prev, "low": h_cur, "mid": (l_prev + h_cur) / 2.0, "index": i}
    return None


def _detect_sweep(df_m5: pd.DataFrame, direction: str, reference_level: float, lookback: int = 24) -> Dict[str, Any]:
    if len(df_m5) < lookback + 3:
        return {"found": False, "reason": "insufficient M5 data for sweep"}

    start = max(1, len(df_m5) - lookback)
    # Lecture numpy : valeurs strictement identiques a df_m5.iloc[i]["high"...]
    # mais ~100x plus rapide que l'extraction de lignes pandas (4.4 ms/appel
    # mesure en validation → timeout 600 s, run 2026-08-10).
    highs = df_m5["high"].to_numpy()
    lows = df_m5["low"].to_numpy()
    closes = df_m5["close"].to_numpy()
    for i in range(len(df_m5) - 1, start - 1, -1):
        high = float(highs[i])
        low = float(lows[i])
        close = float(closes[i])

        if direction == "SELL":
            if high > reference_level and close < reference_level:
                return {
                    "found": True,
                    "index": i,
                    "sweep_level": reference_level,
                    "sweep_extreme": high,
                    "reason": f"buy-side sweep: wick {high:.5g} > level {reference_level:.5g}, close back below",
                }
        else:
            if low < reference_level and close > reference_level:
                return {
                    "found": True,
                    "index": i,
                    "sweep_level": reference_level,
                    "sweep_extreme": low,
                    "reason": f"sell-side sweep: wick {low:.5g} < level {reference_level:.5g}, close back above",
                }

    return {"found": False, "reason": f"no {direction} Judas sweep around key liquidity"}


def _pick_reference_level(direction: str, current_price: float, levels: Dict[str, float]) -> Tuple[float, str]:
    """Pick the closest relevant liquidity level to current price.

    This avoids anchoring only to extreme levels (too far away intraday), which can
    make sweep detection unrealistically strict in live conditions.
    """
    if direction == "SELL":
        candidates = [(name, level) for name, level in levels.items() if level >= current_price]
        if candidates:
            name, level = min(candidates, key=lambda item: item[1] - current_price)
            return float(level), name
        name, level = max(levels.items(), key=lambda item: item[1])
        return float(level), f"{name}_fallback"

    candidates = [(name, level) for name, level in levels.items() if level <= current_price]
    if candidates:
        name, level = max(candidates, key=lambda item: item[1])
        return float(level), name
    name, level = min(levels.items(), key=lambda item: item[1])
    return float(level), f"{name}_fallback"


def _detect_mss(df_m5: pd.DataFrame, direction: str, sweep_idx: int) -> Dict[str, Any]:
    if sweep_idx < 5 or len(df_m5) < sweep_idx + 3:
        return {"confirmed": False, "reason": "insufficient data for MSS"}

    left = df_m5.iloc[max(0, sweep_idx - 10):sweep_idx]
    right = df_m5.iloc[sweep_idx + 1:]

    if left.empty or right.empty:
        return {"confirmed": False, "reason": "missing bars around sweep"}

    if direction == "SELL":
        pivot = float(left["low"].min())
        for i in range(sweep_idx + 1, len(df_m5)):
            if float(df_m5["close"].iloc[i]) < pivot:
                return {
                    "confirmed": True,
                    "index": i,
                    "break_level": pivot,
                    "reason": f"MSS down: close broke recent swing low {pivot:.5g}",
                }
    else:
        pivot = float(left["high"].max())
        for i in range(sweep_idx + 1, len(df_m5)):
            if float(df_m5["close"].iloc[i]) > pivot:
                return {
                    "confirmed": True,
                    "index": i,
                    "break_level": pivot,
                    "reason": f"MSS up: close broke recent swing high {pivot:.5g}",
                }

    bars_without_mss = (len(df_m5) - 1) - sweep_idx
    if bars_without_mss >= 12:
        return {"confirmed": False, "reason": "no MSS within 1h after sweep"}
    return {"confirmed": False, "reason": "MSS not confirmed yet (within window)"}


def _detect_displacement(df_m5: pd.DataFrame, direction: str, mss_idx: int, atr_mult: float = 1.2) -> Dict[str, Any]:
    atr = _atr(df_m5)
    min_body = atr * atr_mult
    start = max(mss_idx, 1)
    end = min(len(df_m5), mss_idx + 8)  # was +4 (20min) → now +8 (40min)

    for i in range(start, end):
        o = float(df_m5["open"].iloc[i])
        c = float(df_m5["close"].iloc[i])
        body = abs(c - o)
        bullish = c > o
        aligned = (direction == "BUY" and bullish) or (direction == "SELL" and not bullish)
        if aligned and body >= min_body:
            return {
                "confirmed": True,
                "index": i,
                "body": body,
                "atr": atr,
                "reason": f"displacement body {body:.5g} >= {atr_mult}xATR {min_body:.5g}",
            }

    return {
        "confirmed": False,
        "atr": atr,
        "reason": f"no displacement candle >= {atr_mult}xATR after MSS",
    }


@StrategyFactory.register("ICT_KILLZONE_JUDAS")
class ICTKillzoneJudasStrategy(BaseStrategy):
    """ICT Kill Zone + Judas Swing strategy adapted to this bot architecture."""

    MAX_SIGNALS_PER_DAY = 2  # its description says 2 a day, nothing applied it

    MIN_CONFIDENCE = 62.0

    def analyze(
        self,
        df: pd.DataFrame,
        index: int = -1,
        indicators: Optional[Dict[str, Any]] = None,
        df_h4: Optional[pd.DataFrame] = None,
        df_m5: Optional[pd.DataFrame] = None,
        current_time: Optional[datetime] = None,
        symbol: str = "",
        **kwargs,
    ) -> StrategySignal:
        indicators = indicators or {}

        def _hold(reasons: List[str], conf: float = 0.0, metadata: Optional[Dict[str, Any]] = None) -> StrategySignal:
            return StrategySignal(
                signal=Signal.HOLD,
                confidence=conf,
                reasons=reasons,
                metadata=metadata or {},
            )

        sym = (symbol or self.symbol or "").upper().replace(" ", "")
        if sym not in SUPPORTED_SYMBOLS:
            return _hold([f"JUDAS: symbol {sym} not supported"], conf=0.0)

        if df is None or len(df) < 80:
            return _hold(["JUDAS: insufficient M15 data"], conf=0.0)

        if df_h4 is None or len(df_h4) < 60:
            return _hold(["JUDAS: missing H4 context"], conf=5.0)

        work_m5 = df_m5 if (df_m5 is not None and len(df_m5) >= 80) else None
        if work_m5 is None:
            return _hold(["JUDAS: missing M5 data for Judas/MSS/FVG validation"], conf=8.0)

        now_utc = _utc_timestamp(current_time if current_time is not None else df.index[-1])
        if now_utc.tzinfo is None:
            now_utc = now_utc.tz_localize("UTC")
        else:
            now_utc = now_utc.tz_convert("UTC")
        ny_tz = _ny_timezone()
        now_ny = now_utc.tz_convert(ny_tz)
        active_kz = _active_killzone(now_ny)

        if active_kz == "OFF":
            return _hold(
                ["JUDAS Step1 FAIL: outside kill zones (Asian 19-21 NY | London 02-05 NY | NY 08-11 NY | LondonClose 11-13 NY)"],
                conf=0.0,
                metadata={"killzone": "OFF", "alert": "WAIT_MSS"},
            )

        reasons: List[str] = [f"Step1 OK: active {active_kz} kill zone (NY time {now_ny.strftime('%H:%M')})"]
        meta: Dict[str, Any] = {"killzone": active_kz, "ny_time": now_ny.isoformat()}

        # --- HTF bias (H4 + previous NY day range)
        h4_close = float(df_h4["close"].iloc[-1])
        # Fast path : colonne ema_50 pré-calculée (validator/backtest) —
        # ewm causal → valeur identique au recalcul sur tranche.
        if "ema_50" in df_h4.columns and pd.notna(df_h4["ema_50"].iloc[-1]):
            h4_ema = float(df_h4["ema_50"].iloc[-1])
        else:
            h4_ema = float(df_h4["close"].ewm(span=50, adjust=False).mean().iloc[-1])

        # Anti-O(n²) : toutes les lectures de `tmp` sont bornées (jour NY
        # précédent, session asiatique ~16 h, minuit, 40 dernières barres).
        # Construire `tmp` sur la tranche M15 COMPLÈTE à chaque barre
        # (tz_convert + .date + masques = O(n) par barre → timeout 600 s en
        # validation, run 2026-08-10). 1000 barres M15 ≈ 10 jours : couvre
        # toujours le jour NY précédent, week-ends et ponts inclus.
        df_tail = df.iloc[-1000:] if len(df) > 1000 else df
        df_utc_idx = _utc_index(df_tail)
        df_ny_idx = df_utc_idx.tz_convert(ny_tz)
        tmp = pd.DataFrame({"high": df_tail["high"].values, "low": df_tail["low"].values, "close": df_tail["close"].values}, index=df_ny_idx)
        # .index.date calcule UNE fois (avant : 3 appels a ~0.5-1 ms sur 1000
        # timestamps tz-aware par barre → timeout validation, run 2026-08-10).
        idx_dates = df_ny_idx.date
        tmp["ny_date"] = idx_dates

        today = now_ny.date()
        prev_days = sorted([d for d in tmp["ny_date"].unique().tolist() if d < today])
        if prev_days:
            prev_day = prev_days[-1]
            prev_day_df = tmp[tmp["ny_date"] == prev_day]
            pdh = float(prev_day_df["high"].max())
            pdl = float(prev_day_df["low"].min())
        else:
            pdh = float(tmp["high"].iloc[-96:].max())
            pdl = float(tmp["low"].iloc[-96:].min())

        # Daily midpoint proxy for premium/discount context.
        daily_mid = (pdh + pdl) / 2.0

        # HTF bias: H4 price vs EMA50 determines direction.
        # daily_mid is kept as metadata context but is NOT a blocking condition —
        # requiring both EMA alignment AND daily_mid alignment simultaneously
        # caused NEUTRAL bias ~60% of the time in ranging conditions.
        if h4_close > h4_ema:
            htf_bias = "BULL"
            direction = "BUY"
        elif h4_close < h4_ema:
            htf_bias = "BEAR"
            direction = "SELL"
        else:
            htf_bias = "NEUTRAL"
            return _hold(
                reasons + ["Step2 FAIL: HTF bias neutral (H4 exactly on EMA50)"],
                conf=20.0,
                metadata={"killzone": active_kz, "h4_bias": htf_bias, "pdh": pdh, "pdl": pdl,
                          "daily_mid": daily_mid, "alert": "WAIT_MSS"},
            )

        reasons.append(f"Step2 OK: HTF bias {htf_bias} | H4={h4_close:.5g} EMA50={h4_ema:.5g} | PDH={pdh:.5g} PDL={pdl:.5g} mid={daily_mid:.5g}")
        meta.update({"h4_bias": htf_bias, "pdh": pdh, "pdl": pdl, "daily_mid": daily_mid})

        # --- Liquidity map: midnight open + asian high/low + EQ levels
        day_start = datetime(now_ny.year, now_ny.month, now_ny.day, tzinfo=ny_tz)
        asian_start = day_start - timedelta(hours=4)  # previous day 20:00 NY
        asian_end = day_start

        asian_df = tmp[(tmp.index >= asian_start) & (tmp.index < asian_end)]
        if asian_df.empty:
            asian_df = tmp.iloc[-64:]  # fallback ~16h on M15

        asian_high = float(asian_df["high"].max())
        asian_low = float(asian_df["low"].min())

        midnight_rows = tmp[(idx_dates == today) & (tmp.index.hour == 0)]
        if midnight_rows.empty:
            today_rows = tmp[idx_dates == today]
            midnight_open = float(today_rows["close"].iloc[0]) if not today_rows.empty else float(tmp["close"].iloc[-1])
        else:
            midnight_open = float(midnight_rows["close"].iloc[0])

        recent_h = tmp["high"].iloc[-40:].to_numpy()
        recent_l = tmp["low"].iloc[-40:].to_numpy()
        # numpy : identique a nlargest/nsmallest(min(2, n)).mean() (NaN exclus,
        # comme pandas selectn) mais sans l'overhead ~1 ms/appel du dispatch.
        _rh = recent_h[~np.isnan(recent_h)]
        _rl = recent_l[~np.isnan(recent_l)]
        _kh = min(2, len(_rh))
        _kl = min(2, len(_rl))
        eq_high = float(np.sort(_rh)[-_kh:].mean()) if _kh else float("nan")
        eq_low = float(np.sort(_rl)[:_kl].mean()) if _kl else float("nan")

        reasons.append(
            f"Step3 OK: liquidity map | AsianH={asian_high:.5g} AsianL={asian_low:.5g} Midnight={midnight_open:.5g}"
        )
        meta.update(
            {
                "asian_high": asian_high,
                "asian_low": asian_low,
                "midnight_open": midnight_open,
                "eq_high": eq_high,
                "eq_low": eq_low,
            }
        )

        # --- Detect Judas sweep against HTF bias and aligned direction
        current_m5_price = float(work_m5["close"].iloc[-1])
        if direction == "SELL":
            ref, ref_source = _pick_reference_level(
                direction,
                current_m5_price,
                {
                    "asian_high": asian_high,
                    "pdh": pdh,
                    "midnight_open": midnight_open,
                    "eq_high": eq_high,
                },
            )
        else:
            ref, ref_source = _pick_reference_level(
                direction,
                current_m5_price,
                {
                    "asian_low": asian_low,
                    "pdl": pdl,
                    "midnight_open": midnight_open,
                    "eq_low": eq_low,
                },
            )

        sweep_lookback = {"ASIAN": 36, "LONDON": 72, "NY": 48, "LONDON_CLOSE": 36}.get(active_kz, 48)
        meta.update(
            {
                "sweep_reference": ref,
                "sweep_reference_source": ref_source,
                "sweep_lookback_m5": sweep_lookback,
            }
        )

        sweep = _detect_sweep(work_m5, direction, reference_level=ref, lookback=sweep_lookback)
        if not sweep.get("found"):
            return _hold(
                reasons + [
                    f"Step4 FAIL: {sweep.get('reason', 'sweep not found')} "
                    f"| ref={ref_source}:{ref:.5g} lookback={sweep_lookback}"
                ],
                conf=32.0,
                metadata={**meta, "alert": "WAIT_MSS"},
            )

        reasons.append(f"Step4 OK: {sweep['reason']}")
        meta.update(
            {
                "judas_detected": True,
                "sweep_level": float(sweep["sweep_level"]),
                "sweep_extreme": float(sweep["sweep_extreme"]),
                "direction": direction,
            }
        )

        # Volume spike on sweep (confluence)
        vol_col = None
        for candidate in ("volume", "tick_volume", "real_volume"):
            if candidate in work_m5.columns:
                vol_col = candidate
                break
        vol_spike = False
        if vol_col is not None and len(work_m5) > 25:
            sweep_idx = int(sweep["index"])
            if sweep_idx >= 20:
                baseline = float(work_m5[vol_col].iloc[sweep_idx - 20:sweep_idx].mean())
                cur_vol = float(work_m5[vol_col].iloc[sweep_idx])
                vol_spike = baseline > 0 and cur_vol >= baseline * 1.3
        meta["volume_spike"] = vol_spike

        # --- MSS and displacement
        mss = _detect_mss(work_m5, direction, int(sweep["index"]))
        if not mss.get("confirmed"):
            return _hold(
                reasons + [f"Step4b FAIL: {mss.get('reason', 'MSS not confirmed')}"],
                conf=40.0,
                metadata={**meta, "alert": "WAIT_MSS"},
            )

        reasons.append(f"Step4b OK: {mss['reason']}")
        meta.update({"mss": True, "mss_index": int(mss["index"]), "mss_break_level": float(mss["break_level"])})

        displacement = _detect_displacement(work_m5, direction, int(mss["index"]), atr_mult=1.2)
        if not displacement.get("confirmed"):
            return _hold(
                reasons + [f"Step4c FAIL: {displacement.get('reason', 'no displacement')}"],
                conf=46.0,
                metadata={**meta, "alert": "WAIT_MSS"},
            )

        reasons.append(f"Step4c OK: {displacement['reason']}")
        meta.update({"displacement": True, "displacement_index": int(displacement["index"])})

        # --- Entry zone: FVG + OTE (62-79)
        fvg = _find_fvg(work_m5, direction, start_idx=int(mss["index"]), lookback=25)
        if fvg is None:
            return _hold(
                reasons + ["Step5 FAIL: no post-MSS FVG for entry"],
                conf=52.0,
                metadata={**meta, "alert": "WAIT_MSS"},
            )

        entry = float(work_m5["close"].iloc[-1])
        fvg_tol = (fvg["high"] - fvg["low"]) * 0.2
        in_fvg = (fvg["low"] - fvg_tol) <= entry <= (fvg["high"] + fvg_tol)

        sweep_extreme = float(sweep["sweep_extreme"])
        mss_level = float(mss["break_level"])
        move = abs(sweep_extreme - mss_level)
        if move <= 0:
            return _hold(reasons + ["Step5 FAIL: invalid swing for OTE"], conf=40.0, metadata={**meta, "alert": "WAIT_MSS"})

        if direction == "SELL":
            ote_low = mss_level + move * 0.62
            ote_high = mss_level + move * 0.79
            in_ote = ote_low <= entry <= ote_high
        else:
            ote_high = mss_level - move * 0.62
            ote_low = mss_level - move * 0.79
            in_ote = ote_low <= entry <= ote_high

        meta.update(
            {
                "fvg_low": float(fvg["low"]),
                "fvg_high": float(fvg["high"]),
                "fvg_mid": float(fvg["mid"]),
                "ote_low": float(ote_low),
                "ote_high": float(ote_high),
                "price_in_fvg": in_fvg,
                "price_in_ote": in_ote,
            }
        )

        if not in_fvg or not in_ote:
            reason_wait = "price not yet in entry zone"
            if not in_fvg and in_ote:
                reason_wait = "price in OTE but not on FVG retest"
            elif in_fvg and not in_ote:
                reason_wait = "price touched FVG but outside OTE 62-79"
            return _hold(
                reasons + [f"Step5 WAIT: {reason_wait}"],
                conf=58.0,
                metadata={**meta, "alert": "WAIT_MSS"},
            )

        reasons.append(
            f"Step5 OK: entry confluence FVG {fvg['low']:.5g}-{fvg['high']:.5g} + OTE {ote_low:.5g}-{ote_high:.5g}"
        )

        # --- Risk / SL / TP
        cfg = _cfg(sym)
        if direction == "BUY":
            sl = sweep_extreme - cfg["sl_buffer"]
        else:
            sl = sweep_extreme + cfg["sl_buffer"]

        sl_distance = abs(entry - sl)
        min_sl = cfg["min_sl_pips"] * cfg["pip"]
        if sl_distance < min_sl:
            sl_distance = min_sl
            sl = entry - sl_distance if direction == "BUY" else entry + sl_distance

        if direction == "BUY":
            liq_candidates = [x for x in [asian_high, pdh, eq_high] if x > entry]
            tp1 = min(liq_candidates) if liq_candidates else entry + sl_distance * cfg["rr"]
            tp2 = max(tp1, entry + sl_distance * cfg["rr"])
        else:
            liq_candidates = [x for x in [asian_low, pdl, eq_low] if x < entry]
            tp1 = max(liq_candidates) if liq_candidates else entry - sl_distance * cfg["rr"]
            tp2 = min(tp1, entry - sl_distance * cfg["rr"])

        rr = abs(tp2 - entry) / sl_distance if sl_distance > 0 else cfg["rr"]
        if rr < 2.5:
            if direction == "BUY":
                tp2 = entry + sl_distance * 2.5
            else:
                tp2 = entry - sl_distance * 2.5
            rr = 2.5

        # --- Confidence scoring
        kz_bonus = {"NY": 12, "LONDON": 10, "LONDON_CLOSE": 9, "ASIAN": 6}.get(active_kz, 0)
        conf = 44.0 + kz_bonus
        conf += 10.0  # sweep
        conf += 10.0  # mss
        conf += 8.0   # displacement
        conf += 8.0   # fvg + ote
        if vol_spike:
            conf += 5.0
        conf = min(conf, 95.0)

        if conf < self.MIN_CONFIDENCE:
            return _hold(
                reasons + [f"Step6 FAIL: confidence {conf:.1f}% below threshold"],
                conf=conf,
                metadata={**meta, "alert": "WAIT_MSS"},
            )

        reasons.append(
            f"Step6 OK: SL={sl:.5g} TP1={tp1:.5g} TP2={tp2:.5g} RR=1:{rr:.2f} | no-news filter handled by engine"
        )

        graph_annotation = (
            f"Sweep {sweep_extreme:.5g} vs level {ref:.5g}, "
            f"MSS break {mss_level:.5g}, FVG {fvg['low']:.5g}-{fvg['high']:.5g}, "
            f"OTE {ote_low:.5g}-{ote_high:.5g}"
        )

        meta.update(
            {
                "entry": round(entry, 6),
                "stop_loss": round(sl, 6),
                "tp1": round(tp1, 6),
                "tp2": round(tp2, 6),
                "rr": round(rr, 2),
                "risk_mode": "0.5-1% managed by global risk manager",
                "judas_direction": direction,
                "graph_annotation": graph_annotation,
                "alert": "EXECUTE_NOW",
                "summary": f"Bias {htf_bias} + {active_kz} kill zone + confirmed Judas {direction}",
            }
        )

        signal = Signal.BUY if direction == "BUY" else Signal.SELL
        return StrategySignal(
            signal=signal,
            confidence=round(conf, 1),
            entry_price=round(entry, 6),
            stop_loss=round(sl, 6),
            take_profit=round(tp2, 6),
            risk_reward_ratio=round(rr, 2),
            reasons=reasons,
            metadata=meta,
            symbol=sym,
        )

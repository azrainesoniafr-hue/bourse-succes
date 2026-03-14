"""
LuxAlgo-style Order Block Detector
===================================
Based on Smart Money Concepts (SMC/ICT) methodology.

Detects institutional order blocks using:
- Swing point detection (pivot highs/lows)
- Volume peak confirmation
- Configurable zone calculation (full candle or body)
- Mitigation tracking (wick or close method)

Reference: LuxAlgo Order Block Detector indicator for TradingView.
"""


class OrderBlockDetector:
    """
    Detects Order Blocks following the LuxAlgo methodology.

    An Order Block is the last opposing candle before an impulsive move
    that creates a new swing point. Institutions accumulate positions
    at these levels, making them significant support/resistance zones.
    """

    def __init__(
        self,
        swing_lookback: int = 5,
        volume_pivot_length: int = 10,
        use_candle_body: bool = False,
        mitigation_method: str = "wick",   # "wick" or "close"
        max_bullish_obs: int = 5,
        max_bearish_obs: int = 5,
    ):
        self.swing_lookback = swing_lookback
        self.volume_pivot_length = volume_pivot_length
        self.use_candle_body = use_candle_body
        self.mitigation_method = mitigation_method
        self.max_bullish_obs = max_bullish_obs
        self.max_bearish_obs = max_bearish_obs

    # ------------------------------------------------------------------
    # 1. Swing point detection
    # ------------------------------------------------------------------

    def detect_swing_highs(self, candles):
        """
        Find swing highs: a high surrounded by `swing_lookback` lower
        highs on EACH side (strict pivot).
        """
        indices = []
        n = len(candles)
        lb = self.swing_lookback

        for i in range(lb, n - lb):
            current_high = float(candles[i]["high"])
            is_swing = True

            for j in range(1, lb + 1):
                if (float(candles[i - j]["high"]) >= current_high or
                        float(candles[i + j]["high"]) >= current_high):
                    is_swing = False
                    break

            if is_swing:
                indices.append(i)

        return indices

    def detect_swing_lows(self, candles):
        """
        Find swing lows: a low surrounded by `swing_lookback` higher
        lows on EACH side (strict pivot).
        """
        indices = []
        n = len(candles)
        lb = self.swing_lookback

        for i in range(lb, n - lb):
            current_low = float(candles[i]["low"])
            is_swing = True

            for j in range(1, lb + 1):
                if (float(candles[i - j]["low"]) <= current_low or
                        float(candles[i + j]["low"]) <= current_low):
                    is_swing = False
                    break

            if is_swing:
                indices.append(i)

        return indices

    # ------------------------------------------------------------------
    # 2. Volume peak detection
    # ------------------------------------------------------------------

    def detect_volume_peaks(self, candles):
        """
        Find candles where tick_volume is strictly greater than the
        surrounding `volume_pivot_length` candles on each side.
        """
        indices = []
        n = len(candles)
        vpl = self.volume_pivot_length

        for i in range(vpl, n - vpl):
            vol = float(candles[i].get("tick_volume", 0) or 0)
            if vol <= 0:
                continue

            is_peak = True
            for j in range(1, vpl + 1):
                left_vol = float(candles[i - j].get("tick_volume", 0) or 0)
                right_vol = float(candles[i + j].get("tick_volume", 0) or 0)
                if left_vol >= vol or right_vol >= vol:
                    is_peak = False
                    break

            if is_peak:
                indices.append(i)

        return indices

    # ------------------------------------------------------------------
    # 3. Zone calculation
    # ------------------------------------------------------------------

    def _calculate_zone(self, candle, ob_type):
        """
        Calculate the OB zone boundaries.

        Method A — Full Candle Range (default, use_candle_body=False):
          Bullish OB : low  →  midpoint(low, high)
          Bearish OB : midpoint(low, high)  →  high

        Method B — Candle Body (use_candle_body=True):
          Bullish OB : min(open, close)  →  midpoint(body)
          Bearish OB : midpoint(body)    →  max(open, close)
        """
        high = float(candle["high"])
        low = float(candle["low"])
        open_p = float(candle["open"])
        close_p = float(candle["close"])

        if self.use_candle_body:
            body_high = max(open_p, close_p)
            body_low = min(open_p, close_p)
            body_mid = (body_high + body_low) / 2
            if ob_type == "bullish":
                return body_low, body_mid
            else:
                return body_mid, body_high
        else:
            mid = low + (high - low) / 2
            if ob_type == "bullish":
                return low, mid
            else:
                return mid, high

    # ------------------------------------------------------------------
    # 4. Order Block identification
    # ------------------------------------------------------------------

    def identify_orderblocks(self, candles):
        """
        Core detection logic (LuxAlgo style):

        1. Compute all swing highs and swing lows.
        2. For each swing LOW  → search backward for the last BEARISH
           candle → that candle is a **Bullish Order Block** (institutions
           bought there).
        3. For each swing HIGH → search backward for the last BULLISH
           candle → that candle is a **Bearish Order Block** (institutions
           sold there).
        4. Optionally confirm with a volume peak near the OB candle.
        """
        if len(candles) < self.swing_lookback * 2 + 1:
            return []

        swing_highs = self.detect_swing_highs(candles)
        swing_lows = self.detect_swing_lows(candles)
        volume_peaks = set(self.detect_volume_peaks(candles))

        orderblocks = []

        # --- Bullish OBs (at swing lows) ---
        for sl_idx in swing_lows:
            ob_candle_idx = None
            # Walk backward from the swing low to find the last bearish candle
            search_start = sl_idx
            search_end = max(sl_idx - self.swing_lookback - 2, -1)
            for k in range(search_start, search_end, -1):
                c = candles[k]
                if float(c["close"]) < float(c["open"]):   # bearish candle
                    ob_candle_idx = k
                    break

            if ob_candle_idx is None:
                continue

            # Volume confirmation (nearby peak within 3 bars)
            has_volume = any(
                v in volume_peaks
                for v in range(max(ob_candle_idx - 1, 0),
                               min(ob_candle_idx + 3, len(candles)))
            )

            zone_low, zone_high = self._calculate_zone(
                candles[ob_candle_idx], "bullish"
            )

            orderblocks.append({
                "timestamp": int(candles[ob_candle_idx]["time"]),
                "type": "bullish",
                "zone_high": zone_high,
                "zone_low": zone_low,
                "zone_mid": (zone_high + zone_low) / 2,
                "candle_index": ob_candle_idx,
                "is_mitigated": False,
                "mitigation_timestamp": None,
                "has_volume_confirmation": has_volume,
            })

        # --- Bearish OBs (at swing highs) ---
        for sh_idx in swing_highs:
            ob_candle_idx = None
            search_start = sh_idx
            search_end = max(sh_idx - self.swing_lookback - 2, -1)
            for k in range(search_start, search_end, -1):
                c = candles[k]
                if float(c["close"]) > float(c["open"]):   # bullish candle
                    ob_candle_idx = k
                    break

            if ob_candle_idx is None:
                continue

            has_volume = any(
                v in volume_peaks
                for v in range(max(ob_candle_idx - 1, 0),
                               min(ob_candle_idx + 3, len(candles)))
            )

            zone_low, zone_high = self._calculate_zone(
                candles[ob_candle_idx], "bearish"
            )

            orderblocks.append({
                "timestamp": int(candles[ob_candle_idx]["time"]),
                "type": "bearish",
                "zone_high": zone_high,
                "zone_low": zone_low,
                "zone_mid": (zone_high + zone_low) / 2,
                "candle_index": ob_candle_idx,
                "is_mitigated": False,
                "mitigation_timestamp": None,
                "has_volume_confirmation": has_volume,
            })

        return orderblocks

    # ------------------------------------------------------------------
    # 5. Mitigation check
    # ------------------------------------------------------------------

    def check_mitigation(self, candles, orderblocks):
        """
        Mark OBs as mitigated when price returns to the zone.

        Wick method  : uses high/low (more aggressive – OB invalidated
                       as soon as a wick touches the zone edge).
        Close method : uses close price (conservative – OB only invalidated
                       when a candle CLOSES beyond the zone edge).
        """
        for ob in orderblocks:
            if ob["is_mitigated"]:
                continue

            for j in range(ob["candle_index"] + 1, len(candles)):
                c = candles[j]

                if ob["type"] == "bullish":
                    trigger = (float(c["low"]) if self.mitigation_method == "wick"
                               else float(c["close"]))
                    if trigger <= ob["zone_low"]:
                        ob["is_mitigated"] = True
                        ob["mitigation_timestamp"] = int(c["time"])
                        break

                elif ob["type"] == "bearish":
                    trigger = (float(c["high"]) if self.mitigation_method == "wick"
                               else float(c["close"]))
                    if trigger >= ob["zone_high"]:
                        ob["is_mitigated"] = True
                        ob["mitigation_timestamp"] = int(c["time"])
                        break

        return orderblocks

    # ------------------------------------------------------------------
    # 6. Public API
    # ------------------------------------------------------------------

    def get_active_orderblocks(self, candles):
        """
        Full pipeline: detect → check mitigation → keep only active OBs.

        Returns
        -------
        (bullish_obs, bearish_obs) : tuple of lists
        """
        orderblocks = self.identify_orderblocks(candles)
        orderblocks = self.check_mitigation(candles, orderblocks)

        active = [ob for ob in orderblocks if not ob["is_mitigated"]]

        bullish = sorted(
            [ob for ob in active if ob["type"] == "bullish"],
            key=lambda x: x["candle_index"], reverse=True
        )[:self.max_bullish_obs]

        bearish = sorted(
            [ob for ob in active if ob["type"] == "bearish"],
            key=lambda x: x["candle_index"], reverse=True
        )[:self.max_bearish_obs]

        return bullish, bearish

    def to_chart_format(self, candles, bullish_obs, bearish_obs):
        """
        Convert to the dict format expected by the frontend
        (TradingChart.jsx → renderZoneRectangle).
        """
        last_time = int(candles[-1]["time"]) if candles else 0

        bull_zones = []
        for ob in bullish_obs:
            bull_zones.append({
                "start_time": ob["timestamp"],
                "end_time": last_time,
                "upper": ob["zone_high"],
                "lower": ob["zone_low"],
                "index": ob["candle_index"],
                "broken": False,
                "strength": 2.0 if ob["has_volume_confirmation"] else 1.0,
            })

        bear_zones = []
        for ob in bearish_obs:
            bear_zones.append({
                "start_time": ob["timestamp"],
                "end_time": last_time,
                "upper": ob["zone_high"],
                "lower": ob["zone_low"],
                "index": ob["candle_index"],
                "broken": False,
                "strength": 2.0 if ob["has_volume_confirmation"] else 1.0,
            })

        return bull_zones, bear_zones

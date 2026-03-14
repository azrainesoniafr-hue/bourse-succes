"""
SMC/ICT Backtest Engine — bar-by-bar with full indicator confluence.
No look-ahead bias: at bar i only candles[:i+1] are visible.
"""
import numpy as np
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple


def _swing_points(candles, lb=3):
    n = len(candles)
    sh, sl = [], []
    for i in range(lb, n - lb):
        h = float(candles[i]["high"])
        lo = float(candles[i]["low"])
        if all(float(candles[i-j]["high"]) < h and float(candles[i+j]["high"]) < h for j in range(1, lb+1)):
            sh.append({"p": h, "i": i})
        if all(float(candles[i-j]["low"]) > lo and float(candles[i+j]["low"]) > lo for j in range(1, lb+1)):
            sl.append({"p": lo, "i": i})
    return sh, sl


def _detect_fvg(candles, min_pct=0.05):
    n = len(candles)
    if n < 3: return [], []
    avg = sum(float(c["close"]) for c in candles[-50:]) / min(50, n)
    gap = avg * (min_pct / 100.0)
    bull, bear = [], []
    for i in range(2, n):
        h1, l3 = float(candles[i-2]["high"]), float(candles[i]["low"])
        if l3 > h1 and (l3-h1) >= gap:
            filled = any(float(candles[j]["low"]) <= h1 for j in range(i+1, n))
            if not filled: bull.append({"upper": l3, "lower": h1, "i": i})
        l1, h3 = float(candles[i-2]["low"]), float(candles[i]["high"])
        if l1 > h3 and (l1-h3) >= gap:
            filled = any(float(candles[j]["high"]) >= l1 for j in range(i+1, n))
            if not filled: bear.append({"upper": l1, "lower": h3, "i": i})
    return bull[-8:], bear[-8:]


def _detect_obs(candles, lb=5, vol_thr=1.5):
    n = len(candles)
    if n < lb*2+5: return [], []
    vols = [int(c.get("tick_volume", 0) or 0) for c in candles]
    sh, sl = _swing_points(candles, min(lb, 3))
    bull, bear = [], []
    for sw in sl[-15:]:
        idx = sw["i"]
        if idx < 5 or idx >= n-3: continue
        avg_v = max(np.mean(vols[max(0,idx-20):idx]), 1)
        if vols[idx] >= avg_v * vol_thr:
            if any(float(candles[j]["close"]) > float(candles[idx]["high"]) for j in range(idx+1, min(idx+5, n))):
                if not any(float(candles[j]["low"]) < float(candles[idx]["low"]) for j in range(idx+5, n)):
                    bull.append({"upper": float(candles[idx]["high"]), "lower": float(candles[idx]["low"]), "i": idx})
    for sw in sh[-15:]:
        idx = sw["i"]
        if idx < 5 or idx >= n-3: continue
        avg_v = max(np.mean(vols[max(0,idx-20):idx]), 1)
        if vols[idx] >= avg_v * vol_thr:
            if any(float(candles[j]["close"]) < float(candles[idx]["low"]) for j in range(idx+1, min(idx+5, n))):
                if not any(float(candles[j]["high"]) > float(candles[idx]["high"]) for j in range(idx+5, n)):
                    bear.append({"upper": float(candles[idx]["high"]), "lower": float(candles[idx]["low"]), "i": idx})
    return bull[-5:], bear[-5:]


def _detect_bos_choch(candles, lb=3):
    sh, sl = _swing_points(candles, lb)
    n = len(candles)
    bos, choch = [], []
    for idx in range(len(sh)):
        s = sh[idx]
        for j in range(s["i"]+1, n):
            if float(candles[j]["close"]) > s["p"]:
                if idx > 0 and s["p"] <= sh[idx-1]["p"]:
                    choch.append({"dir": "bullish", "bar": j})
                else:
                    bos.append({"dir": "bullish", "bar": j})
                break
    for idx in range(len(sl)):
        s = sl[idx]
        for j in range(s["i"]+1, n):
            if float(candles[j]["close"]) < s["p"]:
                if idx > 0 and s["p"] >= sl[idx-1]["p"]:
                    choch.append({"dir": "bearish", "bar": j})
                else:
                    bos.append({"dir": "bearish", "bar": j})
                break
    return bos, choch


def _session_ok(ts, session):
    if session == "all": return True
    h = datetime.fromtimestamp(ts, tz=timezone.utc).hour
    if session == "london": return 7 <= h < 16
    if session == "newyork": return 13 <= h < 21
    if session == "london_newyork": return 7 <= h < 21
    return True


class SMCBacktestEngine:
    def __init__(self, params: Dict):
        self.p = params
        self.trades = []
        self.position = None

    def run(self, candles: List[Dict]) -> List[Dict]:
        n = len(candles)
        if n < 120: return []
        self.trades = []
        self.position = None

        from indicators.atr import calculate_atr
        atr_all = calculate_atr(candles, period=self.p.get("atr_period", 14))

        cache = {}
        for i in range(80, n-1):
            c = candles[i]
            price = float(c["close"])
            ts = int(c["time"])
            atr = atr_all[i]
            if atr is None or atr <= 0: continue
            if not _session_ok(ts, self.p.get("session_filter", "all")): continue

            if self.position is not None:
                self._check_exit(candles, i, atr)
                if self.position is not None: continue

            if i % 25 == 0 or not cache:
                w = candles[max(0, i-300):i+1]
                cache = self._compute(w)

            bull, bear = self._confluence(cache, candles, i, price)
            mn = self.p.get("min_confluence_score", 2)

            if self.p.get("premium_discount_enabled", False):
                from indicators.premium_discount import calculate_premium_discount
                lb = self.p.get("premium_discount_lookback", 50)
                pd = calculate_premium_discount(candles[max(0,i-lb):i+1], lb)
                if pd:
                    z = pd["zone"]
                    if "PREMIUM" in z: bull = 0
                    if "DISCOUNT" in z: bear = 0

            if bull >= mn: self._open("BUY", candles, i, atr)
            elif bear >= mn: self._open("SELL", candles, i, atr)

        if self.position: self._force_close(candles, n-1)
        return self.trades

    def _compute(self, w):
        p = self.p
        r = {}
        lb = p.get("ob_swing_lookback", 5)
        sh, sl = _swing_points(w, min(lb, 3))
        r["sh"], r["sl"] = sh, sl
        r["fvg_b"], r["fvg_br"] = _detect_fvg(w, p.get("fvg_min_size_pct", 0.05)) if p.get("fvg_enabled") else ([], [])
        r["ob_b"], r["ob_br"] = _detect_obs(w, lb, 1.5) if p.get("ob_enabled") else ([], [])
        r["bos"], r["choch"] = _detect_bos_choch(w, 3)
        return r

    def _confluence(self, c, candles, i, price):
        p = self.p
        bull, bear = 0, 0
        if p.get("fvg_enabled"):
            for f in c.get("fvg_b", []):
                if f["lower"] <= price <= f["upper"]: bull += 1; break
            for f in c.get("fvg_br", []):
                if f["lower"] <= price <= f["upper"]: bear += 1; break
        if p.get("ob_enabled"):
            for o in c.get("ob_b", []):
                if o["lower"] <= price <= o["upper"]: bull += 1; break
            for o in c.get("ob_br", []):
                if o["lower"] <= price <= o["upper"]: bear += 1; break
        if p.get("bos_required"):
            for b in c.get("bos", [])[-5:]:
                if b["dir"] == "bullish": bull += 1; break
            for b in c.get("bos", [])[-5:]:
                if b["dir"] == "bearish": bear += 1; break
        if p.get("choch_required"):
            for ch in c.get("choch", [])[-3:]:
                if ch["dir"] == "bullish": bull += 1; break
            for ch in c.get("choch", [])[-3:]:
                if ch["dir"] == "bearish": bear += 1; break
        if p.get("eqh_eql_enabled"):
            tol = 0.0015
            nearby_l = [s for s in c.get("sl", []) if abs(s["p"] - price)/max(price, 1e-6) < tol]
            if len(nearby_l) >= 2: bull += 1
            nearby_h = [s for s in c.get("sh", []) if abs(s["p"] - price)/max(price, 1e-6) < tol]
            if len(nearby_h) >= 2: bear += 1
        return bull, bear

    def _open(self, d, candles, i, atr):
        p = self.p
        entry = float(candles[i]["close"])
        rr = p.get("risk_reward_ratio", 2.5)
        mult = p.get("atr_multiplier", 2.0)
        if p.get("stop_loss_mode") == "swing":
            w = candles[max(0,i-20):i+1]
            if d == "BUY":
                sl_p = min(float(wc["low"]) for wc in w[-10:])
                dist = max(entry - sl_p, atr * 0.5)
            else:
                sl_p = max(float(wc["high"]) for wc in w[-10:])
                dist = max(sl_p - entry, atr * 0.5)
        else:
            dist = atr * mult
        tp_dist = dist * rr
        if d == "BUY": sl, tp = entry - dist, entry + tp_dist
        else: sl, tp = entry + dist, entry - tp_dist
        self.position = {"d": d, "entry": entry, "sl": sl, "tp": tp, "i": i,
                         "time": int(candles[i]["time"]), "best_rr": 0.0, "sl_dist": dist}

    def _check_exit(self, candles, i, atr):
        pos = self.position
        h, lo = float(candles[i]["high"]), float(candles[i]["low"])
        sd = pos["sl_dist"] or atr
        if pos["d"] == "BUY":
            if lo <= pos["sl"]: self._close(pos["sl"] - pos["entry"], "LOSS", i, candles); return
            if h >= pos["tp"]: self._close(pos["tp"] - pos["entry"], "WIN", i, candles); return
            if self.p.get("trailing_stop_enabled"):
                rr = (h - pos["entry"]) / sd if sd > 0 else 0
                pos["best_rr"] = max(pos["best_rr"], rr)
                if pos["best_rr"] >= 1.5: pos["sl"] = max(pos["sl"], pos["entry"] + (pos["best_rr"]-0.5)*sd)
        else:
            if h >= pos["sl"]: self._close(pos["entry"] - pos["sl"], "LOSS", i, candles); return
            if lo <= pos["tp"]: self._close(pos["entry"] - pos["tp"], "WIN", i, candles); return
            if self.p.get("trailing_stop_enabled"):
                rr = (pos["entry"] - lo) / sd if sd > 0 else 0
                pos["best_rr"] = max(pos["best_rr"], rr)
                if pos["best_rr"] >= 1.5: pos["sl"] = min(pos["sl"], pos["entry"] - (pos["best_rr"]-0.5)*sd)

    def _close(self, pnl, result, i, candles):
        pos = self.position
        entry = pos["entry"]
        # Normalize PnL to pips based on instrument
        if entry < 10:         # EURUSD, GBPUSD, EURJPY-like (4-digit)
            pnl_n = pnl * 10000
        elif entry < 200:      # USDJPY, GBPJPY, XAGUSD (2-3 digit)
            pnl_n = pnl * 100
        elif entry < 3000:     # XAUUSD (gold)
            pnl_n = pnl * 10
        else:                  # US30.cash (indices)
            pnl_n = pnl
        self.trades.append({"signal": pos["d"], "pnl": round(pnl_n, 2), "result": result,
                            "entry_price": pos["entry"], "exit_time": int(candles[i]["time"])})
        self.position = None

    def _force_close(self, candles, i):
        if not self.position: return
        p = self.position
        c = float(candles[i]["close"])
        pnl = (c - p["entry"]) if p["d"] == "BUY" else (p["entry"] - c)
        self._close(pnl, "WIN" if pnl > 0 else "LOSS", i, candles)

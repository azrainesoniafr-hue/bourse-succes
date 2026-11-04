"""
QNN_REGIME -- Real Backtest
==========================
Fetches real OHLCV data from MT5 via the backend API, then runs a
walk-forward bar-by-bar backtest of the QNN_REGIME strategy.

Usage (run from project root, with Docker backend running):
    python backtest_qnn_regime.py

Results are printed to stdout and saved to backtest_qnn_regime_results.json
"""
from __future__ import annotations

import json
import sys
import os
import math
import time
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import requests

# -- Config --------------------------------------------------------------------

BACKEND_URL = "http://localhost:8000"
SYMBOLS     = ["EURUSD", "GBPUSD", "USDJPY", "GBPJPY", "EURJPY",
               "XAUUSD", "XAGUSD", "US30.cash"]

# MT5 timeframe constants used by the backend
TF_M5   = 5
TF_M15  = 15
TF_H4   = 16388

# Backtest window: use ALL available data from the API
# BT_START/BT_END are set dynamically from the fetched M15 data
BT_START = None   # filled at runtime
BT_END   = None   # filled at runtime

# Risk per trade (fraction of equity)
RISK_PCT   = 0.01    # 1 %
INIT_EQUITY = 10_000.0
SPREAD_MULT  = 1.0   # use exact cfg spread (no extra)
MIN_RR       = 2.5
MAX_DAILY    = 2

# -- Backend data fetch --------------------------------------------------------

_TF_MAP = {TF_M5: "M5", TF_M15: "M15", TF_H4: "H4"}

def fetch_candles(symbol: str, tf: int, count: int) -> Optional[pd.DataFrame]:
    """Fetch OHLCV candles from the running backend /api/live/candles/<symbol> endpoint."""
    tf_str = _TF_MAP.get(tf, "M15")
    try:
        r = requests.get(
            f"{BACKEND_URL}/api/live/candles/{symbol}",
            params={"timeframe": tf_str, "bars": count},
            timeout=20,
        )
        if r.status_code != 200:
            print(f"  [fetch] {symbol} {tf_str}: HTTP {r.status_code}")
            return None
        payload = r.json()
        candles = payload.get("candles") if isinstance(payload, dict) else payload
        if not candles:
            return None
        df = pd.DataFrame(candles)
        df.columns = [c.lower() for c in df.columns]
        # "time" is a Unix timestamp (seconds)
        if "time" in df.columns:
            df["time"] = pd.to_datetime(df["time"], unit="s", utc=True)
            df = df.set_index("time").sort_index()
        for col in ["open", "high", "low", "close"]:
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors="coerce")
        return df.dropna(subset=["open", "high", "low", "close"])
    except Exception as e:
        print(f"  [fetch] {symbol} {tf_str}: {e}")
        return None


# -- Indicator helpers (inline -- no import from strategy) ---------------------

def _wma(s: pd.Series, n: int) -> pd.Series:
    w = np.arange(1, n + 1, dtype=float)
    return s.rolling(n).apply(lambda x: np.dot(x, w) / w.sum(), raw=True)

def _qwi(df: pd.DataFrame) -> pd.DataFrame:
    spread   = _wma(df["close"], 9) - _wma(df["open"], 9)
    qwi_line = _wma(spread, 21) - _wma(spread, 5)
    qwi_sig  = _wma(qwi_line, 5)
    return pd.DataFrame({"qwi": qwi_line, "qwi_sig": qwi_sig}, index=df.index)

def _rsi(s: pd.Series, n: int = 14) -> pd.Series:
    d = s.diff()
    g = d.clip(lower=0).ewm(com=n-1, min_periods=n).mean()
    l = (-d.clip(upper=0)).ewm(com=n-1, min_periods=n).mean()
    return 100 - 100 / (1 + g / l.replace(0, np.nan))

def _atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    tr = pd.concat([
        df["high"] - df["low"],
        (df["high"] - df["close"].shift()).abs(),
        (df["low"]  - df["close"].shift()).abs(),
    ], axis=1).max(axis=1)
    return tr.ewm(com=n-1, min_periods=n).mean()

def _macd_hist(s: pd.Series) -> pd.Series:
    e = s.ewm(span=12, adjust=False).mean() - s.ewm(span=26, adjust=False).mean()
    return e - e.ewm(span=9, adjust=False).mean()

def _build_features(df: pd.DataFrame) -> pd.DataFrame:
    atr   = _atr(df, 14)
    q     = _qwi(df)
    rsi   = _rsi(df["close"], 14)
    ema21 = df["close"].ewm(span=21, adjust=False).mean()
    ema55 = df["close"].ewm(span=55, adjust=False).mean()
    macdh = _macd_hist(df["close"])
    atr20 = atr.rolling(20).mean()
    return pd.DataFrame({
        "qwi_norm":       q["qwi"] / atr.replace(0, np.nan),
        "qwi_cross":      np.sign(q["qwi"] - q["qwi_sig"]),
        "rsi14":          rsi / 100.0,
        "ema_spread":     (ema21 - ema55) / df["close"].replace(0, np.nan),
        "macd_hist_norm": macdh / atr.replace(0, np.nan),
        "vol_ratio":      atr / atr20.replace(0, np.nan),
    }, index=df.index)

def _build_labels(df: pd.DataFrame, horizon: int = 3) -> pd.Series:
    fwd = df["close"].shift(-horizon) / df["close"] - 1.0
    lbl = pd.Series(0, index=df.index)
    lbl[fwd >  0.002] =  1
    lbl[fwd < -0.002] = -1
    return lbl


# -- Symbol pip/spread config (mirrors strategy) -------------------------------

SYMBOL_CONFIGS = {
    "EURUSD":    {"pip": 0.0001, "min_sl_pips": 10,  "spread": 0.00010},
    "GBPUSD":    {"pip": 0.0001, "min_sl_pips": 12,  "spread": 0.00012},
    "USDJPY":    {"pip": 0.01,   "min_sl_pips": 10,  "spread": 0.010},
    "GBPJPY":    {"pip": 0.01,   "min_sl_pips": 20,  "spread": 0.020},
    "EURJPY":    {"pip": 0.01,   "min_sl_pips": 15,  "spread": 0.015},
    "XAUUSD":    {"pip": 0.1,    "min_sl_pips": 30,  "spread": 0.30},
    "XAGUSD":    {"pip": 0.01,   "min_sl_pips": 20,  "spread": 0.030},
    "US30":      {"pip": 1.0,    "min_sl_pips": 50,  "spread": 3.0},
    "US30.cash": {"pip": 1.0,    "min_sl_pips": 50,  "spread": 3.0},
    "US100.cash":{"pip": 1.0,    "min_sl_pips": 30,  "spread": 2.0},
}
_DEF_CFG = {"pip": 0.0001, "min_sl_pips": 10, "spread": 0.00015}


# -- Backtest core -------------------------------------------------------------

def _train_rf(df_h4: pd.DataFrame):
    """Train RF on first 80% of H4 data, return model."""
    try:
        from sklearn.ensemble import RandomForestClassifier
        from sklearn.metrics import accuracy_score
    except ImportError:
        print("  [ERROR] scikit-learn not installed. pip install scikit-learn")
        return None, 0.0, None

    feat   = _build_features(df_h4)
    labels = _build_labels(df_h4, horizon=3)
    valid  = feat.dropna().index.intersection(labels.dropna().index)
    if len(valid) < 120:
        return None, 0.0, None

    X, y   = feat.loc[valid].values, labels.loc[valid].values
    split  = int(len(X) * 0.80)
    X_tr, X_te, y_tr, y_te = X[:split], X[split:], y[:split], y[split:]

    from sklearn.ensemble import RandomForestClassifier
    from sklearn.metrics import accuracy_score
    clf = RandomForestClassifier(n_estimators=200, max_depth=6,
                                 min_samples_leaf=10, random_state=42, n_jobs=-1)
    clf.fit(X_tr, y_tr)
    acc = accuracy_score(y_te, clf.predict(X_te))
    # Labels look 3 H4 bars ahead, so the bars after the split are still tainted
    return clf, acc, valid[min(split + 3, len(valid) - 1)]


def run_backtest(symbol: str,
                 df_h4: pd.DataFrame,
                 df_m15: pd.DataFrame,
                 df_m5: pd.DataFrame) -> Dict[str, Any]:
    """
    Walk-forward bar-by-bar backtest.
    Trains the RF on the first 80% of H4, then runs signal detection
    bar-by-bar on the M15 bars that come after the training data.
    """
    cfg     = SYMBOL_CONFIGS.get(symbol, _DEF_CFG)
    pip     = cfg["pip"]
    spread  = cfg["spread"]

    print(f"\n{'-'*60}")
    print(f"  Backtest: {symbol}")

    # -- Train RF --------------------------------------------------------------
    model, rf_acc, train_end = _train_rf(df_h4)
    if model is None:
        print(f"  [SKIP] {symbol}: RF training failed (not enough data)")
        return {}
    print(f"  RF accuracy on holdout: {rf_acc:.1%}  ({len(df_h4)} H4 bars available)")

    # Pre-compute features for H4 (needed for rolling regime)
    feat_h4 = _build_features(df_h4)

    # -- Use all available M15 data (skip first 20% as in-sample warmup for RF) -
    df_m15_bt = df_m15[df_m15.index >= train_end].copy()
    if len(df_m15_bt) < 200:
        print(f"  [SKIP] {symbol}: insufficient M15 bars after warmup ({len(df_m15_bt)})")
        return {}
    print(f"  Backtest window: {df_m15_bt.index[0].date()} -> {df_m15_bt.index[-1].date()} ({len(df_m15_bt)} bars)")

    # Pre-compute M15 indicators
    q_m15  = _qwi(df_m15)
    rsi_m15= _rsi(df_m15["close"], 14)
    atr_m15= _atr(df_m15, 14)

    # -- Walk-forward simulation -----------------------------------------------
    equity        = INIT_EQUITY
    trades: List[Dict] = []
    daily_counts: Dict[str, int] = {}
    open_trade: Optional[Dict] = None   # one at a time per symbol for simplicity

    m15_bars = df_m15_bt.index.tolist()
    warmup   = 60   # skip first 60 bars (indicators need warmup)

    for bar_idx in range(warmup, len(m15_bars)):
        bar_time = m15_bars[bar_idx]

        # -- Check if open trade hit SL or TP ----------------------------------
        if open_trade is not None:
            bar   = df_m15_bt.iloc[bar_idx]
            hi, lo = bar["high"], bar["low"]
            ot = open_trade
            hit_sl = (ot["direction"] ==  1 and lo <= ot["sl"]) or \
                     (ot["direction"] == -1 and hi >= ot["sl"])
            hit_tp = (ot["direction"] ==  1 and hi >= ot["tp"]) or \
                     (ot["direction"] == -1 and lo <= ot["tp"])

            if hit_sl or hit_tp:
                exit_price  = ot["tp"] if hit_tp else ot["sl"]
                pnl_pips    = (exit_price - ot["entry"]) * ot["direction"] / pip
                pnl_usd     = pnl_pips * ot["pip_val_per_lot"] * ot["lots"]
                equity     += pnl_usd
                trades.append({
                    "symbol":    symbol,
                    "direction": "BUY" if ot["direction"] == 1 else "SELL",
                    "entry":     ot["entry"],
                    "exit":      round(exit_price, 5),
                    "sl":        ot["sl"],
                    "tp":        ot["tp"],
                    "result":    "WIN" if hit_tp else "LOSS",
                    "pnl_pips":  round(pnl_pips, 1),
                    "pnl_usd":   round(pnl_usd, 2),
                    "equity":    round(equity, 2),
                    "open_time": ot["open_time"].isoformat(),
                    "close_time":bar_time.isoformat(),
                    "rf_acc":    ot["rf_acc"],
                    "regime":    ot["regime"],
                })
                open_trade = None

        if open_trade is not None:
            continue   # already in a trade -- wait for it to close

        # -- Daily cap ---------------------------------------------------------
        day_key = bar_time.strftime("%Y-%m-%d")
        if daily_counts.get(day_key, 0) >= MAX_DAILY:
            continue

        # -- Locate corresponding H4 bar ---------------------------------------
        h4_past = df_h4[df_h4.index + pd.Timedelta(hours=4) <= bar_time]
        if len(h4_past) < 80:
            continue

        # Predict regime from H4 features at this bar
        feat_now = feat_h4.reindex(h4_past.index).iloc[-1:]
        if feat_now.isnull().values.any():
            continue
        regime = int(model.predict(feat_now.values)[0])
        if regime == 0:
            continue

        # -- M15 QWI crossover -------------------------------------------------
        q_now   = q_m15.reindex(df_m15.index)
        pos_now = df_m15.index.get_loc(bar_time) if bar_time in df_m15.index else None
        if pos_now is None or pos_now < 3:
            continue
        prev_above = q_now["qwi"].iloc[pos_now-2] > q_now["qwi_sig"].iloc[pos_now-2]
        curr_above = q_now["qwi"].iloc[pos_now-1] > q_now["qwi_sig"].iloc[pos_now-1]
        cross = 0
        if not prev_above and curr_above:
            cross =  1
        elif prev_above and not curr_above:
            cross = -1
        if cross == 0 or cross != regime:
            continue

        # -- RSI not exhausted -------------------------------------------------
        rsi_val = rsi_m15.reindex(df_m15.index).iloc[pos_now-1]
        if regime ==  1 and not np.isnan(rsi_val) and rsi_val > 70:
            continue
        if regime == -1 and not np.isnan(rsi_val) and rsi_val < 30:
            continue

        # -- M5 displacement candle (only when M5 covers this bar) -------------
        if df_m5 is not None and len(df_m5) > 15:
            m5_past = df_m5[df_m5.index <= bar_time]
            if len(m5_past) >= 15:  # only apply filter if M5 data is available here
                atr_m5 = _atr(m5_past, 14).iloc[-2]
                if not (np.isnan(atr_m5) or atr_m5 <= 0):
                    c      = m5_past.iloc[-2]
                    body   = abs(c["close"] - c["open"])
                    disp_ok = (
                        (regime ==  1 and c["close"] > c["open"] and body >= 0.8 * atr_m5) or
                        (regime == -1 and c["close"] < c["open"] and body >= 0.8 * atr_m5)
                    )
                    if not disp_ok:
                        continue

        # -- Build SL / TP -----------------------------------------------------
        atr_val  = float(atr_m15.reindex(df_m15.index).iloc[pos_now-1])
        entry    = float(df_m15_bt.iloc[bar_idx]["open"])   # fill on next bar open
        if atr_val <= 0 or np.isnan(atr_val) or np.isnan(entry):
            continue

        sl_dist = max(atr_val * 1.5, cfg["min_sl_pips"] * pip)
        tp_dist = sl_dist * MIN_RR

        if regime == 1:
            sl = entry - sl_dist - spread
            tp = entry + tp_dist
        else:
            sl = entry + sl_dist + spread
            tp = entry - tp_dist

        # -- Lot size: 1% risk -------------------------------------------------
        # pip_val_per_lot: for forex $10/lot for USD-quoted; simplified here
        if "JPY" in symbol:
            pvpl = (1.0 / 150.0) * 100_000 * pip   # approx
        elif symbol in ("XAUUSD",):
            pvpl = 1.0   # $1 per 0.01 pip × 100 oz
        elif symbol in ("XAGUSD",):
            pvpl = 5.0
        elif "US30" in symbol or "US100" in symbol:
            pvpl = 1.0
        else:
            pvpl = 10.0  # standard forex USD-quote

        sl_pips = sl_dist / pip
        lots    = (equity * RISK_PCT) / (sl_pips * pvpl)
        lots    = max(0.01, min(round(lots, 2), equity / 1000))

        # -- Register trade ----------------------------------------------------
        daily_counts[day_key] = daily_counts.get(day_key, 0) + 1
        open_trade = {
            "entry":           entry,
            "sl":              round(sl, 5),
            "tp":              round(tp, 5),
            "direction":       regime,
            "lots":            lots,
            "pip_val_per_lot": pvpl,
            "open_time":       bar_time,
            "rf_acc":          round(rf_acc, 3),
            "regime":          "BULL" if regime == 1 else "BEAR",
        }

    # -- Statistics ------------------------------------------------------------
    if not trades:
        print(f"  No trades generated for {symbol}")
        return {"symbol": symbol, "trades": 0}

    df_trades = pd.DataFrame(trades)
    wins      = df_trades[df_trades["result"] == "WIN"]
    losses    = df_trades[df_trades["result"] == "LOSS"]
    wr        = len(wins) / len(df_trades) * 100
    total_pnl = df_trades["pnl_usd"].sum()
    avg_win   = wins["pnl_usd"].mean()   if len(wins) > 0 else 0
    avg_loss  = losses["pnl_usd"].mean() if len(losses) > 0 else 0
    pf        = abs(wins["pnl_usd"].sum() / losses["pnl_usd"].sum()) if len(losses) > 0 and losses["pnl_usd"].sum() != 0 else float("inf")

    # Drawdown
    eq_curve  = [INIT_EQUITY] + df_trades["equity"].tolist()
    peak      = INIT_EQUITY
    max_dd    = 0.0
    for e in eq_curve:
        if e > peak:
            peak = e
        dd = (peak - e) / peak * 100
        if dd > max_dd:
            max_dd = dd

    # Sharpe (daily PnL)
    df_trades["open_date"] = pd.to_datetime(df_trades["open_time"]).dt.date
    daily_pnl = df_trades.groupby("open_date")["pnl_usd"].sum()
    sharpe    = (daily_pnl.mean() / daily_pnl.std() * math.sqrt(252)) if daily_pnl.std() > 0 else 0.0

    result = {
        "symbol":       symbol,
        "trades":       len(df_trades),
        "wins":         len(wins),
        "losses":       len(losses),
        "win_rate_pct": round(wr, 1),
        "total_pnl_usd": round(total_pnl, 2),
        "profit_factor": round(pf, 2),
        "avg_win_usd":   round(avg_win, 2),
        "avg_loss_usd":  round(avg_loss, 2),
        "max_dd_pct":    round(max_dd, 2),
        "sharpe_ratio":  round(sharpe, 2),
        "final_equity":  round(eq_curve[-1], 2),
        "rf_accuracy":   round(rf_acc, 3),
        "trade_log":     trades,
    }

    print(f"  Trades: {len(df_trades)} | WR: {wr:.1f}% | PF: {pf:.2f} | "
          f"P&L: ${total_pnl:+,.0f} | MaxDD: {max_dd:.1f}% | Sharpe: {sharpe:.2f}")
    return result


# -- Main ----------------------------------------------------------------------

def main():
    print("=" * 60)
    print("  QNN_REGIME Backtest -- Jan 2024 -> Feb 2026")
    print("=" * 60)

    all_results = []
    saved = False
    out_path = os.path.join(os.path.dirname(__file__), "backtest_qnn_regime_results.json")

    try:
        for symbol in SYMBOLS:
            print(f"\n[{symbol}] Fetching data ...")

            # Fetch large history: H4 ~2500 bars ≈ 2.5 years, M15 ~8000 bars, M5 ~2000
            df_h4  = fetch_candles(symbol, TF_H4,  2500)
            df_m15 = fetch_candles(symbol, TF_M15, 8000)
            df_m5  = fetch_candles(symbol, TF_M5,  3000)

            if df_h4 is None or len(df_h4) < 150:
                print(f"  [SKIP] {symbol}: no H4 data")
                continue
            if df_m15 is None or len(df_m15) < 200:
                print(f"  [SKIP] {symbol}: no M15 data")
                continue

            print(f"  Data: H4={len(df_h4)} bars, M15={len(df_m15)} bars, "
                  f"M5={len(df_m5) if df_m5 is not None else 'N/A'} bars")

            res = run_backtest(symbol, df_h4, df_m15, df_m5)
            if res:
                all_results.append(res)

        # -- Aggregate -------------------------------------------------------------
        print("\n" + "=" * 60)
        print("  AGGREGATE RESULTS")
        print("=" * 60)

        total_trades = sum(r.get("trades", 0) for r in all_results)
        total_wins   = sum(r.get("wins",   0) for r in all_results)
        total_pnl    = sum(r.get("total_pnl_usd", 0) for r in all_results)
        avg_wr       = (total_wins / total_trades * 100) if total_trades > 0 else 0
        avg_pf       = np.mean([r["profit_factor"] for r in all_results if "profit_factor" in r and r["profit_factor"] != float("inf")])
        avg_sharpe   = np.mean([r["sharpe_ratio"] for r in all_results if "sharpe_ratio" in r])
        max_dd_worst = max((r.get("max_dd_pct", 0) for r in all_results), default=0)

        print(f"  Total trades : {total_trades}")
        print(f"  Win rate     : {avg_wr:.1f}%")
        print(f"  Avg PF       : {avg_pf:.2f}")
        print(f"  Total P&L    : ${total_pnl:+,.0f}  (on $10,000 initial per symbol)")
        print(f"  Worst MaxDD  : {max_dd_worst:.1f}%")
        print(f"  Avg Sharpe   : {avg_sharpe:.2f}")
        print()

        # Per-symbol summary table
        print(f"  {'Symbol':<14} {'Trades':>6} {'WR%':>6} {'PF':>6} {'P&L':>10} {'MaxDD%':>7} {'Sharpe':>7}")
        print(f"  {'-'*60}")
        for r in all_results:
            if not r.get("trades"):
                continue
            print(f"  {r['symbol']:<14} {r['trades']:>6} {r['win_rate_pct']:>6.1f} "
                  f"{r['profit_factor']:>6.2f} {r['total_pnl_usd']:>+10,.0f} "
                  f"{r['max_dd_pct']:>7.1f} {r['sharpe_ratio']:>7.2f}")

        # -- Save results ----------------------------------------------------------
        summary = [{k: v for k, v in r.items() if k != "trade_log"} for r in all_results]
        with open(out_path, "w") as f:
            json.dump({
                "strategy":      "QNN_REGIME",
                "period":        f"{df_m15.index[0].date() if all_results else 'N/A'} -> {df_m15.index[-1].date() if all_results else 'N/A'}",
                "symbols":       SYMBOLS,
                "aggregate": {
                    "total_trades": total_trades,
                    "win_rate_pct": round(avg_wr, 1),
                    "avg_profit_factor": round(float(avg_pf), 2),
                    "total_pnl_usd": round(total_pnl, 2),
                    "worst_maxdd_pct": round(max_dd_worst, 2),
                    "avg_sharpe": round(float(avg_sharpe), 2),
                },
                "per_symbol": summary,
            }, f, indent=2)
        saved = True
        print(f"\n  Results saved -> {out_path}")
        print("=" * 60)
    finally:
        if all_results and not saved:
            summary = [{k: v for k, v in r.items() if k != "trade_log"} for r in all_results]
            with open(out_path, "w") as f:
                json.dump(summary, f, indent=2)


if __name__ == "__main__":
    main()

#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
QNN_REGIME -- Real Walk-Forward Backtest
=========================================
Uses MT5 directly (same pattern as other backtest scripts in this folder).
Fetches H4 + M15 + M5 OHLCV, trains RandomForest on H4 for regime detection,
then runs bar-by-bar signal generation on M15 with M5 displacement filter.

Run from backtest-data/ folder:
    python backtest_qnn_regime.py

Results saved to: backtest_qnn_regime_results.json
"""
import sys
import os
sys.path.insert(0, '..')
sys.stdout.reconfigure(encoding='utf-8')

import json
import math
import time
import numpy as np
import pandas as pd
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional, Tuple

import logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# -- MT5 -----------------------------------------------------------------------
try:
    import MetaTrader5 as mt5
    MT5_AVAILABLE = True
except ImportError:
    MT5_AVAILABLE = False
    logger.error("MetaTrader5 non disponible. pip install MetaTrader5")

# -- Credentials ---------------------------------------------------------------
from mt5_credentials import MT5_LOGIN, MT5_PASSWORD, MT5_SERVER

# -- Config --------------------------------------------------------------------
SYMBOLS = [
    "EURUSD", "GBPUSD", "USDJPY", "GBPJPY", "EURJPY",
    "XAUUSD", "XAGUSD", "US30.cash",
]
SYMBOL_FTMO_MAP = {
    "US30.cash": "US30.cash",
    "US100.cash": "US100.cash",
}

# Backtest period
BT_START = datetime(2024, 1, 1)
BT_END   = datetime(2026, 2, 1)

RISK_PCT       = 0.01    # 1% per trade
INIT_EQUITY    = 10_000.0
MIN_RR         = 2.5
MAX_DAILY      = 1
RF_PROBA_MIN   = 0.52
ATR_EXP_MIN    = 1.05
EMA_PULL_MULT  = 0.6     # price within EMA21 ± 0.6*ATR (tight pullback)
RSI_RANGE_LO   = 35
RSI_RANGE_HI   = 65

SYMBOL_CONFIGS = {
    "EURUSD":    {"pip": 0.0001, "min_sl_pips": 10,  "spread": 0.00010, "pvpl": 10.0},
    "GBPUSD":    {"pip": 0.0001, "min_sl_pips": 12,  "spread": 0.00012, "pvpl": 10.0},
    "USDJPY":    {"pip": 0.01,   "min_sl_pips": 10,  "spread": 0.010,   "pvpl": 6.67},
    "GBPJPY":    {"pip": 0.01,   "min_sl_pips": 20,  "spread": 0.020,   "pvpl": 6.67},
    "EURJPY":    {"pip": 0.01,   "min_sl_pips": 15,  "spread": 0.015,   "pvpl": 6.67},
    "XAUUSD":    {"pip": 0.1,    "min_sl_pips": 30,  "spread": 0.30,    "pvpl": 1.0},
    "XAGUSD":    {"pip": 0.01,   "min_sl_pips": 20,  "spread": 0.030,   "pvpl": 5.0},
    "US30.cash": {"pip": 1.0,    "min_sl_pips": 50,  "spread": 3.0,     "pvpl": 1.0},
    "US100.cash":{"pip": 1.0,    "min_sl_pips": 30,  "spread": 2.0,     "pvpl": 1.0},
}
_DEF_CFG = {"pip": 0.0001, "min_sl_pips": 10, "spread": 0.00015, "pvpl": 10.0}


# -- MT5 helpers ---------------------------------------------------------------

def init_mt5() -> bool:
    if not MT5_AVAILABLE:
        return False
    ok = mt5.initialize(login=MT5_LOGIN, password=MT5_PASSWORD, server=MT5_SERVER)
    if not ok:
        logger.error(f"MT5 init failed: {mt5.last_error()}")
    return ok


def get_mt5_data(symbol: str, timeframe: int, bars: int = 50000) -> pd.DataFrame:
    ftmo_sym = SYMBOL_FTMO_MAP.get(symbol, symbol)
    rates = mt5.copy_rates_from_pos(ftmo_sym, timeframe, 0, bars)
    if rates is None or len(rates) == 0:
        logger.warning(f"No data: {ftmo_sym} TF={timeframe}")
        return pd.DataFrame()
    df = pd.DataFrame(rates)
    df["time"] = pd.to_datetime(df["time"], unit="s")
    df.set_index("time", inplace=True)
    df.sort_index(inplace=True)
    for col in ["open", "high", "low", "close"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    return df.dropna(subset=["open", "high", "low", "close"])


# -- Indicators ----------------------------------------------------------------

def _wma(s: pd.Series, n: int) -> pd.Series:
    w = np.arange(1, n + 1, dtype=float)
    return s.rolling(n).apply(lambda x: np.dot(x, w) / w.sum(), raw=True)


def _qwi(df: pd.DataFrame) -> pd.DataFrame:
    """Quantum Wave Indicator: WMA difference of close-open spread."""
    spread   = _wma(df["close"], 9) - _wma(df["open"], 9)
    qwi_line = _wma(spread, 21) - _wma(spread, 5)
    qwi_sig  = _wma(qwi_line, 5)
    return pd.DataFrame({"qwi": qwi_line, "qwi_sig": qwi_sig}, index=df.index)


def _rsi(s: pd.Series, n: int = 14) -> pd.Series:
    d = s.diff()
    g = d.clip(lower=0).ewm(com=n - 1, min_periods=n).mean()
    l = (-d.clip(upper=0)).ewm(com=n - 1, min_periods=n).mean()
    return 100 - 100 / (1 + g / l.replace(0, np.nan))


def _atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    tr = pd.concat([
        df["high"] - df["low"],
        (df["high"] - df["close"].shift()).abs(),
        (df["low"]  - df["close"].shift()).abs(),
    ], axis=1).max(axis=1)
    return tr.ewm(com=n - 1, min_periods=n).mean()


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
    """3-class labels for feature analysis only."""
    fwd = df["close"].shift(-horizon) / df["close"] - 1.0
    lbl = pd.Series(0, index=df.index, dtype=int)
    lbl[fwd >  0.002] =  1
    lbl[fwd < -0.002] = -1
    return lbl


def _build_binary_labels(df: pd.DataFrame, horizon: int = 4) -> pd.Series:
    """
    Binary label: 1 if close[+horizon] > close[now] else 0.
    Applied only on bars where |return| > threshold (directional bars).
    """
    fwd = df["close"].shift(-horizon) / df["close"] - 1.0
    return (fwd > 0).astype(int)


# -- RF training (binary: UP vs DOWN) -----------------------------------------

def train_rf(df_h4: pd.DataFrame):
    """
    Binary RF: predicts P(next 4 H4 bars close higher).
    Returns (model, accuracy, classes).
    Using binary model avoids class-imbalance collapse to NEUTRAL.
    """
    try:
        from sklearn.ensemble import RandomForestClassifier
        from sklearn.metrics import accuracy_score
    except ImportError:
        logger.error("scikit-learn not installed: pip install scikit-learn")
        return None, 0.0, None

    feat   = _build_features(df_h4)
    labels = _build_binary_labels(df_h4, horizon=4)   # binary: 1=up, 0=down
    valid  = feat.dropna().index.intersection(labels.dropna().index)
    # Drop last 4 bars (no forward label)
    valid  = valid[:-4]
    if len(valid) < 150:
        logger.warning(f"Not enough H4 bars for RF training ({len(valid)} valid)")
        return None, 0.0, None

    X, y  = feat.loc[valid].values, labels.loc[valid].values
    split = int(len(X) * 0.80)
    X_tr, X_te = X[:split], X[split:]
    y_tr, y_te = y[:split], y[split:]

    clf = RandomForestClassifier(
        n_estimators=300, max_depth=5,
        min_samples_leaf=15, random_state=42, n_jobs=-1,
    )
    clf.fit(X_tr, y_tr)
    acc = accuracy_score(y_te, clf.predict(X_te))
    return clf, acc, clf.classes_


# -- Core backtest per symbol --------------------------------------------------

def run_backtest_symbol(
    symbol: str,
    df_h4: pd.DataFrame,
    df_m15: pd.DataFrame,
    df_m5: Optional[pd.DataFrame],
) -> Dict[str, Any]:

    cfg    = SYMBOL_CONFIGS.get(symbol, _DEF_CFG)
    pip    = cfg["pip"]
    spread = cfg["spread"]
    pvpl   = cfg["pvpl"]

    print(f"\n{'='*60}")
    print(f"  {symbol}")

    # -- Train RF on H4 before BT_START (out-of-sample) -----------------------
    df_h4_train = df_h4[df_h4.index < BT_START]
    if len(df_h4_train) < 150:
        split_idx   = int(len(df_h4) * 0.70)
        df_h4_train = df_h4.iloc[:split_idx]

    print(f"  RF training on {len(df_h4_train)} H4 bars up to {df_h4_train.index[-1].date()}")
    model, rf_acc, rf_classes = train_rf(df_h4_train)
    if model is None:
        print(f"  [SKIP] RF training failed")
        return {"symbol": symbol, "trades": 0, "error": "RF training failed"}
    print(f"  RF holdout accuracy: {rf_acc:.1%}")

    # Binary model: classes_ = [0, 1]  (0=down, 1=up)
    classes_list = list(rf_classes)
    idx_up = classes_list.index(1) if 1 in classes_list else 1

    # -- Pre-compute H4 regime using predict_proba (binary) -------------------
    feat_h4    = _build_features(df_h4)
    valid_feat = feat_h4.dropna()
    if len(valid_feat) == 0:
        return {"symbol": symbol, "trades": 0, "error": "No valid H4 features"}

    probas  = model.predict_proba(valid_feat.values)   # shape (n, 2)
    p_up    = probas[:, idx_up]                         # P(bullish next 4 bars)

    # BULL  if P(up) >= RF_PROBA_MIN
    # BEAR  if P(up) <= 1 - RF_PROBA_MIN
    # NEUTRAL otherwise
    regimes_arr = np.zeros(len(valid_feat), dtype=int)
    regimes_arr[p_up >= RF_PROBA_MIN]        =  1
    regimes_arr[p_up <= 1 - RF_PROBA_MIN]   = -1

    h4_regimes = pd.Series(regimes_arr, index=valid_feat.index, dtype=int)
    h4_regimes = h4_regimes.reindex(df_h4.index, fill_value=0)

    pct_bull   = (regimes_arr == 1).mean()
    pct_bear   = (regimes_arr == -1).mean()
    print(f"  H4 regime dist: BULL={pct_bull:.1%} BEAR={pct_bear:.1%} NEUTRAL={1-pct_bull-pct_bear:.1%}")

    # -- H4 EMA trend confirmation (EMA21 vs EMA55) ---------------------------
    ema21_h4 = df_h4["close"].ewm(span=21, adjust=False).mean()
    ema55_h4 = df_h4["close"].ewm(span=55, adjust=False).mean()
    h4_trend = pd.Series(0, index=df_h4.index, dtype=int)
    h4_trend[ema21_h4 > ema55_h4] =  1   # bullish structure
    h4_trend[ema21_h4 < ema55_h4] = -1   # bearish structure
    # Only keep regime if aligned with H4 EMA trend
    h4_regimes = h4_regimes.where(h4_regimes == h4_trend, other=0)

    # -- ATR expansion map (H4) — only trade when vol is expanding ------------
    atr_h4     = _atr(df_h4, 14)
    atr20_h4   = atr_h4.rolling(20).mean()
    h4_atr_exp = (atr_h4 / atr20_h4.replace(0, np.nan)) >= ATR_EXP_MIN

    # -- M15 backtest window --------------------------------------------------
    df_bt = df_m15[
        (df_m15.index >= pd.Timestamp(BT_START)) &
        (df_m15.index <= pd.Timestamp(BT_END))
    ].copy()
    if len(df_bt) < 200:
        print(f"  [SKIP] Only {len(df_bt)} M15 bars in window")
        return {"symbol": symbol, "trades": 0, "error": "Not enough M15 data"}
    print(f"  Backtest: {df_bt.index[0].date()} -> {df_bt.index[-1].date()} ({len(df_bt)} M15 bars)")

    # -- Pre-compute M15 indicators (on full df_m15 for warmup) ---------------
    q_m15    = _qwi(df_m15)
    rsi_m15  = _rsi(df_m15["close"], 14)
    atr_m15  = _atr(df_m15, 14)
    ema21_m15 = df_m15["close"].ewm(span=21, adjust=False).mean()

    # -- Map H4 regime + ATR expansion to M15 bars via merge_asof (O(n)) ------
    h4_combined = pd.DataFrame({
        "regime":  h4_regimes,
        "atr_exp": h4_atr_exp.astype(int),
    }, index=df_h4.index)
    h4_combined_r = h4_combined.reset_index().rename(columns={"index": "time"})
    # df_h4.index name may vary — handle both
    if "time" not in h4_combined_r.columns:
        h4_combined_r = h4_combined_r.rename(columns={h4_combined_r.columns[0]: "time"})

    m15_time_df = pd.DataFrame({"time": df_m15.index})
    merged = pd.merge_asof(
        m15_time_df.sort_values("time"),
        h4_combined_r.sort_values("time"),
        on="time",
        direction="backward",
    ).set_index("time")
    m15_regime  = merged["regime"].reindex(df_m15.index).fillna(0).astype(int)
    m15_atr_exp = merged["atr_exp"].reindex(df_m15.index).fillna(0).astype(int)

    # -- Pre-compute M15 QWI crossover signal (vectorised, no FutureWarning) --
    qwi_above  = (q_m15["qwi"] > q_m15["qwi_sig"]).astype(bool)
    prev_above = qwi_above.shift(1).astype("boolean").fillna(False).astype(bool)
    cross_up   = (~prev_above) & qwi_above
    cross_dn   = prev_above & (~qwi_above)
    m15_cross  = pd.Series(0, index=df_m15.index, dtype=int)
    m15_cross[cross_up] =  1
    m15_cross[cross_dn] = -1

    # -- Pre-compute M5 displacement (merge_asof, O(n)) -----------------------
    m5_disp = None
    if df_m5 is not None and len(df_m5) >= 15:
        atr_m5_s  = _atr(df_m5, 14)
        m5_body   = (df_m5["close"] - df_m5["open"]).abs()
        m5_bull   = (df_m5["close"] > df_m5["open"]) & (m5_body >= 0.8 * atr_m5_s)
        m5_bear   = (df_m5["close"] < df_m5["open"]) & (m5_body >= 0.8 * atr_m5_s)
        m5_disp_df = pd.DataFrame({"bull": m5_bull, "bear": m5_bear}, index=df_m5.index)
        # shift(1) so we use the previous completed M5 candle
        m5_disp_df = m5_disp_df.shift(1).dropna()
        # merge_asof onto M15 times
        m5_merged = pd.merge_asof(
            pd.DataFrame({"time": df_bt.index}).sort_values("time"),
            m5_disp_df.reset_index().rename(columns={"index": "time", "time": "time"}).sort_values("time"),
            on="time",
            direction="backward",
        ).set_index("time")
        m5_disp = m5_merged.reindex(df_bt.index)

    # -- Arrays aligned to df_bt for fast access ------------------------------
    bt_idx      = df_bt.index
    bt_open     = df_bt["open"].values
    bt_high     = df_bt["high"].values
    bt_low      = df_bt["low"].values
    atr_bt      = atr_m15.reindex(bt_idx).values
    ema21_bt    = ema21_m15.reindex(bt_idx).values
    regime_bt   = m15_regime.reindex(bt_idx).values
    atrexp_bt   = m15_atr_exp.reindex(bt_idx).values
    cross_bt    = m15_cross.reindex(bt_idx).values
    rsi_bt      = rsi_m15.reindex(bt_idx).values

    # -- Walk-forward loop (O(n), no inner pandas calls) ----------------------
    equity        = INIT_EQUITY
    trades: List[Dict] = []
    daily_counts: Dict[str, int] = {}
    open_trade: Optional[Dict]   = None
    warmup = 60

    for i in range(warmup, len(bt_idx)):
        bar_time = bt_idx[i]
        hi       = float(bt_high[i])
        lo       = float(bt_low[i])

        # --- Check open trade SL/TP ------------------------------------------
        if open_trade is not None:
            ot = open_trade
            hit_sl = (ot["dir"] ==  1 and lo <= ot["sl"]) or \
                     (ot["dir"] == -1 and hi >= ot["sl"])
            hit_tp = (ot["dir"] ==  1 and hi >= ot["tp"]) or \
                     (ot["dir"] == -1 and lo <= ot["tp"])

            if hit_sl or hit_tp:
                exit_p   = ot["tp"] if hit_tp else ot["sl"]
                pnl_pips = (exit_p - ot["entry"]) * ot["dir"] / pip
                pnl_usd  = pnl_pips * pvpl * ot["lots"]
                equity  += pnl_usd
                trades.append({
                    "symbol":    symbol,
                    "dir":       "BUY" if ot["dir"] == 1 else "SELL",
                    "entry":     round(ot["entry"], 5),
                    "exit":      round(exit_p, 5),
                    "result":    "WIN" if hit_tp else "LOSS",
                    "pnl_pips":  round(pnl_pips, 1),
                    "pnl_usd":   round(pnl_usd, 2),
                    "equity":    round(equity, 2),
                    "open_time": ot["open_time"].isoformat(),
                    "close_time":bar_time.isoformat(),
                    "regime":    ot["regime"],
                    "rf_acc":    ot["rf_acc"],
                })
                open_trade = None

        if open_trade is not None:
            continue

        # --- Daily cap -------------------------------------------------------
        day_key = bar_time.strftime("%Y-%m-%d")
        if daily_counts.get(day_key, 0) >= MAX_DAILY:
            continue

        # --- H4 regime with RF proba + EMA trend (pre-mapped) ---------------
        regime = int(regime_bt[i])
        if regime == 0:
            continue

        # --- H4 ATR expansion — only trade in expanding volatility -----------
        if int(atrexp_bt[i]) == 0:
            continue

        # --- M15 QWI cross in regime direction -------------------------------
        cross = int(cross_bt[i])
        if cross == 0 or cross != regime:
            continue

        # --- M15 pullback to EMA21 zone (price within EMA21 ± 0.6×ATR) ------
        close_now = float(bt_open[i])   # using open as proxy for close[i-1]
        ema21_now = float(ema21_bt[i])
        atr_now   = float(atr_bt[i])
        if not np.isnan(ema21_now) and not np.isnan(atr_now) and atr_now > 0:
            dist = abs(close_now - ema21_now)
            if dist > EMA_PULL_MULT * atr_now:
                continue   # price too far from EMA21 — not a pullback entry

        # --- RSI in valid range (35-65) — avoid extended/exhausted moves -----
        rsi_val = float(rsi_bt[i])
        if not np.isnan(rsi_val):
            if rsi_val < RSI_RANGE_LO or rsi_val > RSI_RANGE_HI:
                continue

        # --- M5 displacement (pre-mapped, skip if no data) -------------------
        if m5_disp is not None and bar_time in m5_disp.index:
            row = m5_disp.loc[bar_time]
            bull_ok = bool(row.get("bull", False)) if not pd.isna(row.get("bull", np.nan)) else True
            bear_ok = bool(row.get("bear", False)) if not pd.isna(row.get("bear", np.nan)) else True
            if regime ==  1 and not bull_ok:
                continue
            if regime == -1 and not bear_ok:
                continue

        # --- Build SL / TP ---------------------------------------------------
        atr_val = float(atr_bt[i])
        entry   = float(bt_open[i])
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

        # --- Lot size: 1% risk -----------------------------------------------
        sl_pips = sl_dist / pip
        lots    = (equity * RISK_PCT) / (sl_pips * pvpl)
        lots    = max(0.01, min(round(lots, 2), equity / 1000.0))

        # --- Register trade --------------------------------------------------
        daily_counts[day_key] = daily_counts.get(day_key, 0) + 1
        open_trade = {
            "dir":       regime,
            "entry":     entry,
            "sl":        round(sl, 5),
            "tp":        round(tp, 5),
            "lots":      lots,
            "open_time": bar_time,
            "regime":    "BULL" if regime == 1 else "BEAR",
            "rf_acc":    round(rf_acc, 3),
        }

    # --- Statistics -----------------------------------------------------------
    if not trades:
        print(f"  No trades generated")
        return {"symbol": symbol, "trades": 0}

    df_t   = pd.DataFrame(trades)
    wins   = df_t[df_t["result"] == "WIN"]
    losses = df_t[df_t["result"] == "LOSS"]
    n      = len(df_t)
    wr     = len(wins) / n * 100
    total  = df_t["pnl_usd"].sum()
    pf     = abs(wins["pnl_usd"].sum() / losses["pnl_usd"].sum()) \
             if len(losses) > 0 and losses["pnl_usd"].sum() != 0 else float("inf")

    # Max drawdown
    eq = [INIT_EQUITY] + df_t["equity"].tolist()
    peak, max_dd = INIT_EQUITY, 0.0
    for e in eq:
        peak = max(peak, e)
        max_dd = max(max_dd, (peak - e) / peak * 100)

    # Sharpe (annualised, daily PnL)
    df_t["date"] = pd.to_datetime(df_t["open_time"]).dt.date
    dpnl   = df_t.groupby("date")["pnl_usd"].sum()
    sharpe = (dpnl.mean() / dpnl.std() * math.sqrt(252)) if dpnl.std() > 0 else 0.0

    # Expectancy per trade
    exp    = (wr / 100 * wins["pnl_usd"].mean() if len(wins) else 0) + \
             ((1 - wr / 100) * losses["pnl_usd"].mean() if len(losses) else 0)

    result = {
        "symbol":         symbol,
        "trades":         n,
        "wins":           len(wins),
        "losses":         len(losses),
        "win_rate_pct":   round(wr, 1),
        "total_pnl_usd":  round(total, 2),
        "profit_factor":  round(pf, 2),
        "avg_win_usd":    round(float(wins["pnl_usd"].mean()), 2) if len(wins) else 0,
        "avg_loss_usd":   round(float(losses["pnl_usd"].mean()), 2) if len(losses) else 0,
        "expectancy_usd": round(float(exp), 2),
        "max_dd_pct":     round(max_dd, 2),
        "sharpe_ratio":   round(sharpe, 2),
        "final_equity":   round(eq[-1], 2),
        "rf_accuracy":    round(rf_acc, 3),
        "trade_log":      trades,
    }

    print(f"  Trades: {n:3d} | WR: {wr:5.1f}% | PF: {pf:5.2f} | "
          f"P&L: ${total:+8,.0f} | MaxDD: {max_dd:5.1f}% | "
          f"Sharpe: {sharpe:5.2f} | Exp/trade: ${exp:+.2f}")
    return result


# -- Main ----------------------------------------------------------------------

def main():
    print("=" * 60)
    print(f"  QNN_REGIME Backtest  {BT_START.date()} -> {BT_END.date()}")
    print("=" * 60)

    if not init_mt5():
        logger.error("Cannot connect to MT5. Aborting.")
        return

    all_results = []
    saved = False
    out_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "backtest_qnn_regime_results.json")

    try:
        for symbol in SYMBOLS:
            print(f"\n[{symbol}] Fetching MT5 data...")
            try:
                df_h4  = get_mt5_data(symbol, mt5.TIMEFRAME_H4,  10000)
                df_m15 = get_mt5_data(symbol, mt5.TIMEFRAME_M15, 50000)
                df_m5  = get_mt5_data(symbol, mt5.TIMEFRAME_M5,  20000)
            except Exception as e:
                print(f"  [ERROR] Data fetch failed: {e}")
                continue

            if df_h4.empty or len(df_h4) < 200:
                print(f"  [SKIP] Not enough H4 data ({len(df_h4)} bars)")
                continue
            if df_m15.empty or len(df_m15) < 500:
                print(f"  [SKIP] Not enough M15 data ({len(df_m15)} bars)")
                continue

            print(f"  H4: {len(df_h4)} bars ({df_h4.index[0].date()} -> {df_h4.index[-1].date()})")
            print(f"  M15: {len(df_m15)} bars ({df_m15.index[0].date()} -> {df_m15.index[-1].date()})")
            if not df_m5.empty:
                print(f"  M5: {len(df_m5)} bars ({df_m5.index[0].date()} -> {df_m5.index[-1].date()})")

            res = run_backtest_symbol(symbol, df_h4, df_m15, df_m5 if not df_m5.empty else None)
            if res and res.get("trades", 0) > 0:
                all_results.append(res)

        # --- Aggregate ------------------------------------------------------------
        print("\n" + "=" * 60)
        print("  AGGREGATE RESULTS")
        print("=" * 60)

        if not all_results:
            print("  No results to aggregate.")
            return

        total_trades = sum(r["trades"] for r in all_results)
        total_wins   = sum(r["wins"]   for r in all_results)
        total_pnl    = sum(r["total_pnl_usd"] for r in all_results)
        avg_wr       = total_wins / total_trades * 100 if total_trades else 0
        valid_pf     = [r["profit_factor"] for r in all_results if r["profit_factor"] != float("inf")]
        avg_pf       = float(np.mean(valid_pf)) if valid_pf else 0.0
        avg_sharpe   = float(np.mean([r["sharpe_ratio"] for r in all_results]))
        worst_dd     = max(r["max_dd_pct"] for r in all_results)

        print(f"  Total trades  : {total_trades}")
        print(f"  Win rate      : {avg_wr:.1f}%")
        print(f"  Avg PF        : {avg_pf:.2f}")
        print(f"  Total P&L     : ${total_pnl:+,.0f}  (${INIT_EQUITY:,.0f} initial per symbol)")
        print(f"  Worst MaxDD   : {worst_dd:.1f}%")
        print(f"  Avg Sharpe    : {avg_sharpe:.2f}")

        print()
        print(f"  {'Symbol':<14} {'Trades':>6} {'WR%':>6} {'PF':>6} {'P&L':>10} {'MaxDD%':>7} {'Sharpe':>7} {'RF Acc':>7}")
        print(f"  {'-'*65}")
        for r in all_results:
            print(f"  {r['symbol']:<14} {r['trades']:>6} {r['win_rate_pct']:>6.1f} "
                  f"{r['profit_factor']:>6.2f} {r['total_pnl_usd']:>+10,.0f} "
                  f"{r['max_dd_pct']:>7.1f} {r['sharpe_ratio']:>7.2f} "
                  f"{r['rf_accuracy']:>7.1%}")

        # --- Save -----------------------------------------------------------------
        summary = [{k: v for k, v in r.items() if k != "trade_log"} for r in all_results]
        out = {
            "strategy":  "QNN_REGIME",
            "period":    f"{BT_START.date()} -> {BT_END.date()}",
            "symbols":   SYMBOLS,
            "aggregate": {
                "total_trades":      total_trades,
                "win_rate_pct":      round(avg_wr, 1),
                "avg_profit_factor": round(avg_pf, 2),
                "total_pnl_usd":     round(total_pnl, 2),
                "worst_maxdd_pct":   round(worst_dd, 2),
                "avg_sharpe":        round(avg_sharpe, 2),
            },
            "per_symbol": summary,
        }
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=2, ensure_ascii=False)
        saved = True
        print(f"\n  Results saved -> {out_path}")
        print("=" * 60)
    finally:
        mt5.shutdown()
        if all_results and not saved:
            summary = [{k: v for k, v in r.items() if k != "trade_log"} for r in all_results]
            with open(out_path, "w", encoding="utf-8") as f:
                json.dump(summary, f, indent=2, ensure_ascii=False)


if __name__ == "__main__":
    main()

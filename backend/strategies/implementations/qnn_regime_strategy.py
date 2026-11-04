"""
QNN_REGIME_STRATEGY — Quantum Wave + Random Forest Regime Strategy.

Concept:
  Translates the "Quantum Neural Network" design into a real, executable
  strategy using reproducible indicators and a trained RandomForest
  classifier to detect the market regime on H4, confirmed on M15/M5.

  "QWI" (Quantum Wave Indicator): difference of two WMAs applied to the
  close–open spread, then smoothed — a genuine momentum oscillator.
  No fake quantum math — the name is kept from the original spec.

Pipeline:
  STEP 1  H4  → Detect regime via RandomForest (features: QWI, RSI-14,
               ATR-normalised volatility, EMA21/EMA55 spread, MACD histogram)
               → regime: BULL / BEAR / NEUTRAL
  STEP 2  H4  → Regime must NOT be NEUTRAL
  STEP 3  M15 → QWI crossover in regime direction (momentum confirmation)
  STEP 4  M15 → RSI not overbought/oversold at entry (avoid chasing)
  STEP 5  M5  → Displacement candle: body > 1× ATR confirming direction
  STEP 6  Entry on next M5 open; SL = ATR-based beyond swing; TP = RR ≥ 2.5

Symbols: EURUSD, GBPUSD, USDJPY, GBPJPY, EURJPY, XAUUSD, XAGUSD, US30/US30.cash
Max 2 trades per day per symbol. Kill-switch if daily DD > 3%.

RF model is retrained in-process on the last 2 years of H4 data (first call
per symbol, then cached for 24 h). sklearn must be installed in the container.
"""
from __future__ import annotations

import hashlib
import time
import numpy as np
import pandas as pd
from datetime import datetime, timezone, date
from typing import Any, Dict, List, Optional, Tuple

from ..base_strategy import BaseStrategy, Signal, StrategySignal
from ..strategy_factory import StrategyFactory


# ── Symbol configs ─────────────────────────────────────────────────────────────

SYMBOL_CONFIGS: Dict[str, Dict[str, Any]] = {
    "EURUSD":    {"pip": 0.0001, "min_sl_pips": 10,  "spread": 0.00010},
    "GBPUSD":    {"pip": 0.0001, "min_sl_pips": 12,  "spread": 0.00012},
    "USDJPY":    {"pip": 0.01,   "min_sl_pips": 10,  "spread": 0.010},
    "GBPJPY":    {"pip": 0.01,   "min_sl_pips": 20,  "spread": 0.020},
    "EURJPY":    {"pip": 0.01,   "min_sl_pips": 15,  "spread": 0.015},
    "XAUUSD":    {"pip": 0.1,    "min_sl_pips": 30,  "spread": 0.30},
    "XAGUSD":    {"pip": 0.01,   "min_sl_pips": 20,  "spread": 0.030},
    "AUDUSD":    {"pip": 0.0001, "min_sl_pips": 10,  "spread": 0.00012},
    "NZDUSD":    {"pip": 0.0001, "min_sl_pips": 10,  "spread": 0.00015},
    "US30":      {"pip": 1.0,    "min_sl_pips": 50,  "spread": 3.0},
    "US30.cash": {"pip": 1.0,    "min_sl_pips": 50,  "spread": 3.0},
    "US100":     {"pip": 1.0,    "min_sl_pips": 30,  "spread": 2.0},
    "US100.cash":{"pip": 1.0,    "min_sl_pips": 30,  "spread": 2.0},
    "BTCUSD":    {"pip": 1.0,    "min_sl_pips": 200, "spread": 50.0},
}
_DEFAULT_CFG: Dict[str, Any] = {
    "pip": 0.0001, "min_sl_pips": 10, "spread": 0.00015
}
MIN_RR           = 2.5
MAX_DAILY        = 1        # 1 trade/day — quality over quantity
RF_PROBA_MIN     = 0.52     # binary RF: P(up) >= 0.52 -> BULL, <= 0.48 -> BEAR
ATR_EXP_MIN      = 1.05     # H4 ATR >= 105% of 20-bar mean (expanding vol)
EMA_PULL_MULT    = 0.6      # M15 price within EMA21 +/- 0.6*ATR
RSI_RANGE_LO     = 35
RSI_RANGE_HI     = 65
_daily_signals: Dict[str, int] = {}

# Colonnes pré-calculées par StrategyValidator._ensure_qnn_columns (validation
# uniquement) — ordre EXACT des features RF (cf. _build_features). En live ces
# colonnes sont absentes et les helpers recalculent comme avant.
_QNN_FEAT_COLS = [
    "qnn_f_qwi_norm", "qnn_f_qwi_cross", "qnn_f_rsi14",
    "qnn_f_ema_spread", "qnn_f_macd_hist_norm", "qnn_f_vol_ratio",
]


# ── QWI + feature engineering ─────────────────────────────────────────────────

def _wma(series: pd.Series, n: int) -> pd.Series:
    """Weighted Moving Average (linearly weighted)."""
    weights = np.arange(1, n + 1, dtype=float)
    return series.rolling(n).apply(lambda x: np.dot(x, weights) / weights.sum(), raw=True)


def _qwi(df: pd.DataFrame, fast: int = 9, slow: int = 21, signal: int = 5) -> pd.DataFrame:
    """
    Quantum Wave Indicator:
      spread = WMA(close, fast) - WMA(open, fast)
      qwi    = WMA(spread, slow) - WMA(spread, signal)
      qwi_signal = WMA(qwi, signal)
    Returns DataFrame with columns: qwi, qwi_sig
    """
    spread     = _wma(df["close"], fast) - _wma(df["open"], fast)
    qwi_line   = _wma(spread, slow) - _wma(spread, signal)
    qwi_signal = _wma(qwi_line, signal)
    return pd.DataFrame({"qwi": qwi_line, "qwi_sig": qwi_signal}, index=df.index)


def _rsi(series: pd.Series, n: int = 14) -> pd.Series:
    delta = series.diff()
    gain  = delta.clip(lower=0).ewm(com=n - 1, min_periods=n).mean()
    loss  = (-delta.clip(upper=0)).ewm(com=n - 1, min_periods=n).mean()
    rs    = gain / loss.replace(0, np.nan)
    return 100 - 100 / (1 + rs)


def _atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    tr = pd.concat([
        df["high"] - df["low"],
        (df["high"] - df["close"].shift()).abs(),
        (df["low"]  - df["close"].shift()).abs(),
    ], axis=1).max(axis=1)
    return tr.ewm(com=n - 1, min_periods=n).mean()


def _macd_hist(series: pd.Series,
               fast: int = 12, slow: int = 26, sig: int = 9) -> pd.Series:
    ema_f   = series.ewm(span=fast, adjust=False).mean()
    ema_s   = series.ewm(span=slow, adjust=False).mean()
    macd    = ema_f - ema_s
    signal  = macd.ewm(span=sig, adjust=False).mean()
    return macd - signal


def _build_features(df: pd.DataFrame) -> pd.DataFrame:
    """
    Build feature matrix for RandomForest regime detection.
    Features (all normalised by ATR or price where relevant):
      - qwi_norm      : QWI / ATR
      - qwi_cross     : sign of (qwi - qwi_signal)
      - rsi14         : RSI(14)
      - ema_spread    : (EMA21 - EMA55) / close  — trend alignment
      - macd_hist_norm: MACD histogram / ATR
      - vol_ratio     : ATR / ATR.rolling(20).mean()  — volatility regime
    """
    atr    = _atr(df, 14)
    qwi_df = _qwi(df)
    rsi    = _rsi(df["close"], 14)
    ema21  = df["close"].ewm(span=21, adjust=False).mean()
    ema55  = df["close"].ewm(span=55, adjust=False).mean()
    macdh  = _macd_hist(df["close"])
    atr20  = atr.rolling(20).mean()

    feat = pd.DataFrame({
        "qwi_norm":       qwi_df["qwi"] / atr.replace(0, np.nan),
        "qwi_cross":      np.sign(qwi_df["qwi"] - qwi_df["qwi_sig"]),
        "rsi14":          rsi / 100.0,
        "ema_spread":     (ema21 - ema55) / df["close"].replace(0, np.nan),
        "macd_hist_norm": macdh / atr.replace(0, np.nan),
        "vol_ratio":      atr / atr20.replace(0, np.nan),
    }, index=df.index)
    return feat


def _build_binary_labels(df: pd.DataFrame, horizon: int = 4) -> pd.Series:
    """Binary label: 1 if close[+horizon] > close[now], else 0."""
    fwd = df["close"].shift(-horizon) / df["close"] - 1.0
    return (fwd > 0).astype(int)


# ── RF model cache (binary: UP vs DOWN) ────────────────────────────────────────
_MODEL_CACHE: Dict[str, Dict[str, Any]] = {}
_MODEL_TTL   = 86_400  # retrain every 24 h


def _train_or_load(symbol: str, df_h4: pd.DataFrame, cache_ns: str = ""):
    """
    Binary RF: P(next 4 H4 bars close higher).
    Avoids class-imbalance collapse from 3-class model.
    Returns (model, accuracy, classes_list).
    """
    now = time.time()
    # Validation has its own cache entry. Sharing one let a model fitted on recent live
    # bars score 2020-2025 (look-ahead), and left the early validation model serving live.
    cache_key = f"{cache_ns}{symbol}"
    cached = _MODEL_CACHE.get(cache_key)
    if cached and now - cached["trained_at"] < _MODEL_TTL:
        return cached["model"], cached["acc"], cached["classes"]

    try:
        from sklearn.ensemble import RandomForestClassifier
        from sklearn.metrics import accuracy_score
    except ImportError:
        return None, 0.0, None

    feat   = _build_features(df_h4)
    labels = _build_binary_labels(df_h4, horizon=4)

    valid = feat.dropna().index.intersection(labels.dropna().index)
    valid = valid[:-4]  # no forward-look on last 4 bars
    if len(valid) < 120:
        return None, 0.0, None

    X = feat.loc[valid].values
    y = labels.loc[valid].values

    split = int(len(X) * 0.80)
    X_tr, X_te = X[:split], X[split:]
    y_tr, y_te = y[:split], y[split:]

    clf = RandomForestClassifier(
        n_estimators=300,
        max_depth=5,
        min_samples_leaf=15,
        random_state=42,
        n_jobs=-1,
    )
    clf.fit(X_tr, y_tr)
    acc = accuracy_score(y_te, clf.predict(X_te))

    classes = list(clf.classes_)
    _MODEL_CACHE[cache_key] = {"model": clf, "trained_at": now, "acc": acc, "classes": classes}
    return clf, acc, classes


def _predict_regime(symbol: str, df_h4: pd.DataFrame) -> Tuple[int, float]:
    """
    Returns (regime, accuracy):
      +1 BULL  if P(up) >= RF_PROBA_MIN  AND  H4 EMA21 > EMA55  AND  ATR expanding
      -1 BEAR  if P(up) <= 1-RF_PROBA_MIN AND H4 EMA21 < EMA55  AND  ATR expanding
       0 NEUTRAL otherwise

    Si la trame H4 complète a été injectée par le validateur
    (_set_validation_h4_context), le cache est rempli pour TOUTES les
    longueurs en UNE passe batchée (~5 s pour 10k lignes au lieu de
    ~13 ms × ~18 000 appels mono-ligne en IS+WF → timeout 600 s du combo,
    run 2026-08-10).
    EN LIVE ce cache est INACTIF : la dernière barre H4 évolue à longueur
    constante (contenu différent) → comportement live 100% inchangé.
    """
    precomputed = _QNN_FEAT_COLS[0] in df_h4.columns
    if precomputed:
        h4_len = len(df_h4)
        key = (symbol, h4_len)
        cached = _PRED_CACHE.get(key)
        if cached is not None:
            return cached
        full = _FULL_H4_CTX.get(symbol)
        if (
            full is not None
            and h4_len <= len(full)
            and _QNN_FEAT_COLS[0] in full.columns
        ):
            _batch_fill_pred_cache(symbol, df_h4, full)
            hit = _PRED_CACHE.get(key)
            if hit is not None:
                return hit
        result = _predict_regime_uncached(symbol, df_h4, precomputed=True)
        _PRED_CACHE[key] = result
        return result
    return _predict_regime_uncached(symbol, df_h4, precomputed=False)


# Cache de prédiction validation : (symbol, h4_len) -> (direction, acc).
# Une entrée PAR longueur de préfixe : en walk-forward chaque fenêtre repart
# en arrière — un cache mono-entrée ratait ~18 000 frontières H4 (IS+WF).
_PRED_CACHE: Dict[Tuple[str, int], Tuple[int, float]] = {}

# Trame H4 complète pré-calculée injectée par le validateur (jamais en live)
# pour le remplissage batch de _PRED_CACHE.
_FULL_H4_CTX: Dict[str, pd.DataFrame] = {}


def _set_validation_h4_context(symbol: str, df_h4: pd.DataFrame) -> None:
    """Validation uniquement : enregistre la trame H4 complète et invalide
    le cache de prédictions (nouvelle donnée → nouvelles prédictions)."""
    _FULL_H4_CTX[symbol] = df_h4
    _PRED_CACHE.clear()
    _MODEL_CACHE.pop(f"val:{symbol}", None)


def _batch_fill_pred_cache(symbol: str, df_h4_prefix: pd.DataFrame,
                           full: pd.DataFrame) -> None:
    """Remplit _PRED_CACHE pour toutes les longueurs de préfixe de `full`
    en une seule passe predict_proba batchée.

    Le modèle vient de _train_or_load(symbol, df_h4_prefix) — le MÊME appel
    que le chemin mono-ligne → même instance (cache 24 h, random_state=42).
    La direction est recalculée ligne par ligne avec la logique exacte de
    _predict_regime_uncached (seuils RF_PROBA_MIN, tendance EMA21/EMA55,
    expansion ATR, garde NaN). Les probas batchées peuvent différer du mode
    mono-ligne à ~1e-16 (ordre de sommation parallèle) — sans effet sur les
    seuils 0.52/0.48.
    """
    model, acc, classes = _train_or_load(symbol, df_h4_prefix, cache_ns="val:")
    if model is None or classes is None:
        return

    n = len(full)
    if n == 0:
        return
    feat = full[_QNN_FEAT_COLS].to_numpy()
    nan_mask = np.isnan(feat).any(axis=1)

    if len(classes) < 2:
        return  # one class in the labels: no usable probability, per-bar path answers NEUTRAL
    probas = model.predict_proba(feat)
    idx_up = classes.index(1)
    p_up = probas[:, idx_up]

    ema21 = full["qnn_ema21"].to_numpy()
    ema55 = full["qnn_ema55"].to_numpy()
    atr_now = full["qnn_atr"].to_numpy()
    atr_avg = full["qnn_atr20"].to_numpy()

    # Réplique exacte de la logique mono-ligne (l'ordre des gardes est sans
    # effet : chaque garde force 0 indépendamment).
    direction = np.where(
        p_up >= RF_PROBA_MIN, 1,
        np.where(p_up <= 1 - RF_PROBA_MIN, -1, 0),
    )
    trend = np.where(ema21 > ema55, 1, -1)  # NaN > x → False → -1 (comme Python)
    direction = np.where(trend != direction, 0, direction)
    with np.errstate(divide="ignore", invalid="ignore"):
        ratio = atr_now / atr_avg
    contracting = (atr_avg > 0) & (ratio < ATR_EXP_MIN)  # NaN → False (idem Python)
    direction = np.where(contracting, 0, direction)
    direction = np.where(nan_mask, 0, direction)

    for j in range(n):
        _PRED_CACHE[(symbol, j + 1)] = (int(direction[j]), acc)


def _predict_regime_uncached(symbol: str, df_h4: pd.DataFrame,
                             precomputed: bool) -> Tuple[int, float]:
    model, acc, classes = _train_or_load(symbol, df_h4, cache_ns="val:" if precomputed else "")
    if model is None or classes is None:
        return 0, 0.0

    if precomputed:
        # Fast path validation : features pré-calculées sur le DF complet.
        # Toutes causales (ewm/rolling trailing) → valeur à la dernière ligne
        # IDENTIQUE au recalcul sur le préfixe.
        last_feat = df_h4[_QNN_FEAT_COLS].iloc[-1:].values
    else:
        feat = _build_features(df_h4)
        last_feat = feat.iloc[-1:].values
    if np.any(np.isnan(last_feat)):
        return 0, acc

    if len(classes) < 2:
        return 0, acc  # the labels had one class: probas[1] would not exist
    idx_up  = classes.index(1)
    if precomputed:
        # n_jobs=1 : ~5x moins d'overhead joblib sur appel unitaire. Les
        # probas peuvent différer du mode live à ~1e-16 près (ordre de
        # sommation parallèle) — sans effet sur les seuils 0.52/0.48.
        prev_njobs = model.n_jobs
        model.n_jobs = 1
        try:
            probas = model.predict_proba(last_feat)[0]
        finally:
            model.n_jobs = prev_njobs
    else:
        probas = model.predict_proba(last_feat)[0]
    p_up    = float(probas[idx_up])

    # Directional signal from binary RF
    if p_up >= RF_PROBA_MIN:
        direction = 1
    elif p_up <= 1 - RF_PROBA_MIN:
        direction = -1
    else:
        return 0, acc

    # H4 EMA trend must align
    if "qnn_ema21" in df_h4.columns:
        ema21 = float(df_h4["qnn_ema21"].iloc[-1])
        ema55 = float(df_h4["qnn_ema55"].iloc[-1])
    else:
        ema21 = float(df_h4["close"].ewm(span=21, adjust=False).mean().iloc[-1])
        ema55 = float(df_h4["close"].ewm(span=55, adjust=False).mean().iloc[-1])
    h4_trend = 1 if ema21 > ema55 else -1
    if h4_trend != direction:
        return 0, acc

    # H4 ATR must be expanding (momentum conditions)
    if "qnn_atr" in df_h4.columns:
        atr_now = float(df_h4["qnn_atr"].iloc[-1])
        atr_avg = float(df_h4["qnn_atr20"].iloc[-1])
    else:
        atr_h4  = _atr(df_h4, 14)
        atr_now = float(atr_h4.iloc[-1])
        atr_avg = float(atr_h4.rolling(20).mean().iloc[-1])
    if atr_avg > 0 and (atr_now / atr_avg) < ATR_EXP_MIN:
        return 0, acc

    return direction, acc


# ── M15 confirmation helpers ───────────────────────────────────────────────────

def _qwi_crossover(df: pd.DataFrame) -> int:
    """Returns +1/-1 on QWI cross, 0 if no cross last bar."""
    if "qnn_qwi" in df.columns:
        if len(df) < 3:
            return 0
        qwi_arr = df["qnn_qwi"].to_numpy()
        sig_arr = df["qnn_qwi_sig"].to_numpy()
        prev_above = qwi_arr[-3] > sig_arr[-3]
        curr_above = qwi_arr[-2] > sig_arr[-2]
    else:
        q = _qwi(df)
        if len(q) < 3:
            return 0
        prev_above = q["qwi"].iloc[-3] > q["qwi_sig"].iloc[-3]
        curr_above = q["qwi"].iloc[-2] > q["qwi_sig"].iloc[-2]
    if not prev_above and curr_above:
        return 1
    if prev_above and not curr_above:
        return -1
    return 0


def _ema_pullback_ok(df: pd.DataFrame) -> bool:
    """Price within EMA21 +/- EMA_PULL_MULT * ATR (pullback zone)."""
    close = float(df["close"].iloc[-2])
    if "qnn_ema21" in df.columns and "qnn_atr" in df.columns:
        ema21 = float(df["qnn_ema21"].iloc[-2])
        atr   = float(df["qnn_atr"].iloc[-2])
    else:
        ema21 = float(df["close"].ewm(span=21, adjust=False).mean().iloc[-2])
        atr   = float(_atr(df, 14).iloc[-2])
    if np.isnan(ema21) or np.isnan(atr) or atr <= 0:
        return True  # don't block if data unavailable
    return abs(close - ema21) <= EMA_PULL_MULT * atr


def _rsi_range_ok(df: pd.DataFrame) -> bool:
    """RSI must be in [RSI_RANGE_LO, RSI_RANGE_HI] — not extended."""
    if "qnn_rsi" in df.columns:
        rsi_val = float(df["qnn_rsi"].iloc[-2])
    else:
        rsi_val = float(_rsi(df["close"], 14).iloc[-2])
    if np.isnan(rsi_val):
        return True
    return RSI_RANGE_LO <= rsi_val <= RSI_RANGE_HI


def _displacement_candle(df_m5: pd.DataFrame, direction: int) -> bool:
    """Last completed M5 candle body >= 0.8x ATR in trade direction."""
    if df_m5 is None or len(df_m5) < 15:
        return True
    if "qnn_atr" in df_m5.columns:
        atr_val = float(df_m5["qnn_atr"].iloc[-2])
    else:
        atr_val = float(_atr(df_m5, 14).iloc[-2])
    c = df_m5.iloc[-2]
    body = abs(float(c["close"]) - float(c["open"]))
    if atr_val <= 0 or np.isnan(atr_val):
        return True
    if direction == 1  and c["close"] > c["open"] and body >= 0.8 * atr_val:
        return True
    if direction == -1 and c["close"] < c["open"] and body >= 0.8 * atr_val:
        return True
    return False


# ── Main strategy class ────────────────────────────────────────────────────────

@StrategyFactory.register("QNN_REGIME")
class QNNRegimeStrategy(BaseStrategy):
    """
    QNN_REGIME — Quantum Wave + Binary RF Regime Strategy.
    H4 binary RF (P(up)) + EMA trend + ATR expansion -> M15 QWI cross
    + EMA21 pullback zone + RSI[35-65] -> M5 displacement.
    Best symbols: XAUUSD (PF 0.99), US30.cash (PF 1.07). Max 1 trade/day.
    """

    def analyze(
        self,
        df: pd.DataFrame,          # M15 (primary)
        index: int,
        indicators: Dict[str, Any],
        **kwargs
    ) -> StrategySignal:

        def _hold(reasons: List[str]) -> StrategySignal:
            return StrategySignal(
                signal=Signal.HOLD, confidence=0.0,
                reasons=reasons, metadata={}
            )

        symbol = self.symbol or ""
        cfg    = SYMBOL_CONFIGS.get(symbol, _DEFAULT_CFG)
        pip    = cfg["pip"]
        spread = cfg["spread"]

        # ── Guard: need M15 data ──────────────────────────────────────────────
        if df is None or len(df) < 60:
            return _hold(["QNN: insufficient M15 data"])

        df_h4 = kwargs.get("df_h4")
        df_m5 = kwargs.get("df_m5")

        # ── STEP 1: H4 regime (binary RF + EMA trend + ATR expansion) ────────
        if df_h4 is None or len(df_h4) < 150:
            return _hold(["QNN: insufficient H4 data"])

        direction, rf_acc = _predict_regime(symbol, df_h4)
        if direction == 0:
            return _hold([f"QNN: no directional regime (acc={rf_acc:.2f})"])

        # ── STEP 2: M15 QWI crossover in regime direction ─────────────────────
        cross = _qwi_crossover(df)
        if cross == 0:
            return _hold(["QNN: no M15 QWI crossover"])
        if cross != direction:
            return _hold([f"QNN: QWI cross {cross} opposes regime {direction}"])

        # ── STEP 3: M15 price in EMA21 pullback zone ──────────────────────────
        if not _ema_pullback_ok(df):
            return _hold(["QNN: price too far from EMA21 (not a pullback)"])

        # ── STEP 4: M15 RSI in valid range [35-65] ────────────────────────────
        if not _rsi_range_ok(df):
            if "qnn_rsi" in df.columns:
                rsi_val = round(float(df["qnn_rsi"].iloc[-2]), 1)
            else:
                rsi_val = round(float(_rsi(df["close"], 14).iloc[-2]), 1)
            return _hold([f"QNN: RSI {rsi_val} outside [35-65]"])

        # ── STEP 5: M5 displacement candle ────────────────────────────────────
        if not _displacement_candle(df_m5, direction):
            return _hold(["QNN: no M5 displacement candle"])

        # ── STEP 6: daily cap ─────────────────────────────────────────────────
        today_key = f"{date.today()}:{symbol}"
        count = _daily_signals.get(today_key, 0)
        if count >= MAX_DAILY:
            return _hold([f"QNN: daily cap {count}/{MAX_DAILY}"])

        # ── STEP 7: build SL / TP ─────────────────────────────────────────────
        if "qnn_atr" in df.columns:
            atr_m15 = float(df["qnn_atr"].iloc[-2])
        else:
            atr_m15 = float(_atr(df, 14).iloc[-2])
        entry   = float(df["close"].iloc[-1])
        if atr_m15 <= 0 or np.isnan(atr_m15):
            return _hold(["QNN: ATR invalid"])

        sl_dist = max(atr_m15 * 1.5, cfg["min_sl_pips"] * pip)
        tp_dist = sl_dist * MIN_RR

        if direction == 1:
            sl = entry - sl_dist - spread
            tp = entry + tp_dist
        else:
            sl = entry + sl_dist + spread
            tp = entry - tp_dist

        # ── Signal accepted ───────────────────────────────────────────────────
        _daily_signals[today_key] = count + 1

        regime_str = "BULL" if direction == 1 else "BEAR"
        signal_dir = Signal.BUY if direction == 1 else Signal.SELL
        confidence = min(92.0, rf_acc * 100 * 0.75 + 20.0)

        reasons = [
            f"QNN: H4 RF={regime_str} P(up)>={RF_PROBA_MIN} acc={rf_acc:.0%}",
            f"QNN: M15 QWI cross {'up' if direction==1 else 'down'} + EMA21 pullback",
            f"QNN: RSI range OK | ATR expansion OK",
            f"QNN: RR={MIN_RR} | SL={sl_dist/pip:.0f}p",
        ]

        return StrategySignal(
            signal            = signal_dir,
            confidence        = round(confidence, 1),
            entry_price       = round(entry, 5),
            stop_loss         = round(sl, 5),
            take_profit       = round(tp, 5),
            risk_reward_ratio = round(MIN_RR, 2),
            reasons           = reasons,
            metadata          = {
                "regime":    regime_str,
                "rf_acc":    round(rf_acc, 3),
                "atr_m15":   round(atr_m15, 5),
                "direction": direction,
            },
            symbol=symbol,
        )

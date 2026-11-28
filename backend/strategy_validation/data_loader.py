"""
Data loader for strategy validation and the backtest engine: FTMO's data only (owner, 2026-11-28).

  1. FTMO's own M1 bars at DATA_PATH/m1/{SYMBOL}_M1.csv.gz, read from MT5 on the server clock
     (backtest-data/m1/fetch_m1.py): every timeframe (M5, M15, H4...) is resampled from them.
  2. Else FTMO's M15 bars at DATA_PATH/ftmo/{SYMBOL}_M15MT5.csv (no M1 or M5 then).
HistData is no longer read.
"""
from typing import Dict, Optional, Tuple
from datetime import datetime, timezone
import os
import logging

import pandas as pd
import numpy as np

logger = logging.getLogger("data_loader")

# ── Path to backtest data directory ─────────────────────────────────────────
# Resolves to <project_root>/backtest-data/ automatically.
# Override with BACKTEST_DATA_PATH env variable if needed.
_DEFAULT_DATA_PATH = os.path.join(
    os.path.dirname(  # project root
        os.path.dirname(  # backend/
            os.path.dirname(os.path.abspath(__file__))  # backend/strategy_validation/
        )
    ),
    "backtest-data",
)
DATA_PATH = os.environ.get("BACKTEST_DATA_PATH", _DEFAULT_DATA_PATH)

# Resample rules (pandas >= 2.2 requires 'min'/'h'/'D' instead of 'T'/'H')
_RESAMPLE_RULES: Dict[str, str] = {
    "M1":  "1min",
    "M5":  "5min",
    "M15": "15min",
    "M30": "30min",
    "H1":  "1h",
    "H4":  "4h",
    "D1":  "1D",
}

# Aggregation for OHLCV resample
_OHLCV_AGG = {
    "open":   "first",
    "high":   "max",
    "low":    "min",
    "close":  "last",
    "volume": "sum",
}

# Symbol name normalisations for file lookup
_SYMBOL_ALIASES: Dict[str, str] = {
    "US30.cash":  "US30",
    "US100.cash": "US100",
    "US500.cash": "US500",
    "USOIL.cash": "USOIL",
    "UKOIL.cash": "UKOIL",
}


class CSVDataLoader:
    """
    Thread-safe in-process cache of resampled DataFrames.
    Results are cached after first load.
    """

    _cache: Dict[str, pd.DataFrame] = {}
    _m1_arrays: Dict[str, Optional[Tuple[pd.DatetimeIndex, np.ndarray, np.ndarray]]] = {}

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def load(self, symbol: str, timeframe: str = "M15") -> Optional[pd.DataFrame]:
        """
        Return a fully prepared DataFrame for *symbol* at *timeframe*.

        The DataFrame has:
          - UTC datetime index (timezone-aware)
          - Columns: open, high, low, close, volume
          - Indicator columns: sma_20, sma_50, ma, ma_fast, ma_slow, rsi, atr
        """
        cache_key = f"{symbol}_{timeframe}"
        if cache_key in self._cache:
            return self._cache[cache_key]

        df_m1 = self._load_m1(symbol)
        if df_m1 is not None and not df_m1.empty:
            df = self._resample(df_m1, timeframe) if timeframe != "M1" else df_m1.copy()
        else:
            df = self._load_ftmo(symbol, timeframe)
        if df is None or df.empty:
            logger.warning(f"[DataLoader] No {timeframe} data for {symbol}")
            return None

        df = self._calculate_indicators(df)
        self._cache[cache_key] = df
        logger.info(f"[DataLoader] Loaded {symbol} {timeframe}: {len(df)} bars "
                    f"({df.index[0]} → {df.index[-1]})")
        return df

    @classmethod
    def clear_cache(cls) -> None:
        cls._cache.clear()
        cls._m1_arrays.clear()

    def m1_extremes(self, symbol: str, start: pd.Timestamp, end: pd.Timestamp) -> Optional[Tuple[np.ndarray, np.ndarray]]:
        """Highs and lows of the M1 bars in [start, end). Only these are kept: about 60 MB a symbol."""
        if symbol not in self._m1_arrays:
            df = self._load_m1(symbol)
            self._m1_arrays[symbol] = None if df is None or df.empty else (
                df.index, df["high"].to_numpy(dtype=float), df["low"].to_numpy(dtype=float)
            )
        arrays = self._m1_arrays[symbol]
        if arrays is None:
            return None
        index, highs, lows = arrays
        first, last = index.searchsorted(start), index.searchsorted(end)
        return (highs[first:last], lows[first:last]) if last > first else None

    # ------------------------------------------------------------------
    # Internal — data loading
    # ------------------------------------------------------------------

    def _load_m1(self, symbol: str) -> Optional[pd.DataFrame]:
        path = os.path.join(DATA_PATH, "m1", f"{_SYMBOL_ALIASES.get(symbol, symbol)}_M1.csv.gz")
        return self._normalise_df(pd.read_csv(path)) if os.path.isfile(path) else None

    def _load_ftmo(self, symbol: str, timeframe: str) -> Optional[pd.DataFrame]:
        """FTMO's own M15 bars when a symbol has no M1 file (MT5, already on the server clock, 2022-11 on).

        Nothing finer exists there: no M1 or M5 frame, and m1_extremes has no minutes, so the stop wins when stop and
        target fall in the same M15 bar. Files: backtest-data/ftmo/make_csv.py."""
        path = os.path.join(DATA_PATH, "ftmo", f"{_SYMBOL_ALIASES.get(symbol, symbol)}_M15MT5.csv")
        if timeframe.upper() in ("M1", "M5") or not os.path.isfile(path):
            return None
        df = self._read_csv_file(path)
        if df is None or timeframe.upper() == "M15":
            return df
        return self._resample(df, timeframe)

    def _read_csv_file(self, path: str) -> Optional[pd.DataFrame]:
        """Read a single CSV (auto-detect separator and datetime format)."""
        try:
            # Detect separator: read first line
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                first_line = fh.readline()
            sep = ";" if ";" in first_line else ","

            df = pd.read_csv(path, sep=sep, encoding="utf-8", encoding_errors="replace",   # "errors=" raised: never read a file
                             low_memory=False)
            return self._normalise_df(df)
        except Exception as e:
            logger.debug(f"[DataLoader] Error reading CSV {path}: {e}")
            return None

    # ------------------------------------------------------------------
    # Internal — normalisation
    # ------------------------------------------------------------------

    def _normalise_df(self, df: pd.DataFrame) -> Optional[pd.DataFrame]:
        """
        Normalise column names → lowercase, set datetime index (UTC).
        Handles multiple column naming conventions.
        """
        df.columns = [c.strip().lower() for c in df.columns]

        # Find datetime column
        dt_col = None
        for candidate in ("datetimeutc", "time", "date", "datetime", "timestamp"):
            if candidate in df.columns:
                dt_col = candidate
                break
        if dt_col is None:
            # Use first column
            dt_col = df.columns[0]

        # Parse datetime — formats explicites (vectorisés, rapides) ; le repli
        # dateutil élément par élément (~minutes sur des millions de lignes)
        # n'est utilisé qu'en dernier recours.
        s = df[dt_col].astype(str).str.strip()
        dt = pd.to_datetime(s, format="%Y%m%d %H%M%S", errors="coerce")
        if dt.isna().all():
            for fmt in (
                "%Y.%m.%d %H:%M:%S",
                "%Y.%m.%d %H:%M",
                "%Y-%m-%d %H:%M:%S",
                "%Y-%m-%d %H:%M",
            ):
                dt = pd.to_datetime(s, format=fmt, errors="coerce")
                if not dt.isna().all():
                    break
        if dt.isna().all():
            dt = pd.to_datetime(s, errors="coerce")
        df["_dt"] = dt

        df = df.dropna(subset=["_dt"])
        df.set_index("_dt", inplace=True)
        df.index = df.index.tz_localize("UTC", ambiguous="infer", nonexistent="shift_forward")

        # Rename price columns
        col_map = {}
        for src, dst in [
            ("open", "open"), ("high", "high"), ("low", "low"),
            ("close", "close"), ("volume", "volume"),
        ]:
            if src in df.columns:
                col_map[src] = dst
        df.rename(columns=col_map, inplace=True)

        required = ["open", "high", "low", "close", "volume"]
        if not all(c in df.columns for c in required):
            return None

        df = df[required].apply(pd.to_numeric, errors="coerce")
        df.dropna(inplace=True)
        df.sort_index(inplace=True)
        return df

    # ------------------------------------------------------------------
    # Internal — resampling
    # ------------------------------------------------------------------

    def _resample(self, df_m1: pd.DataFrame, timeframe: str) -> Optional[pd.DataFrame]:
        rule = _RESAMPLE_RULES.get(timeframe.upper())
        if rule is None:
            logger.error(f"[DataLoader] Unknown timeframe: {timeframe}")
            return None
        try:
            resampled = df_m1.resample(rule, closed="left", label="left").agg(_OHLCV_AGG)
            resampled.dropna(subset=["open", "high", "low", "close"], inplace=True)
            return resampled
        except Exception as e:
            logger.error(f"[DataLoader] Resample error ({timeframe}): {e}")
            return None

    # ------------------------------------------------------------------
    # Internal — indicators (mirrors BacktestEngine._calculate_indicators)
    # ------------------------------------------------------------------

    def _calculate_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        Add technical indicator columns used by strategy.analyze():
          sma_20, sma_50, ma, ma_fast, ma_slow, rsi (14), atr (14)
        """
        # Moving averages
        df["sma_20"] = df["close"].rolling(20).mean()
        df["sma_50"] = df["close"].rolling(50).mean()
        df["ma"]      = df["sma_20"]
        df["ma_fast"] = df["sma_20"]
        df["ma_slow"] = df["sma_50"]

        # RSI (14)
        delta = df["close"].diff()
        gain = delta.where(delta > 0, 0.0).ewm(com=13, adjust=False).mean()  # same RSI as live
        loss = (-delta.where(delta < 0, 0.0)).ewm(com=13, adjust=False).mean()
        rs = gain / loss.replace(0.0, 1e-10)
        df["rsi"] = 100.0 - (100.0 / (1.0 + rs))

        # ATR (14)
        hl  = df["high"] - df["low"]
        hc  = (df["high"] - df["close"].shift(1)).abs()
        lc  = (df["low"]  - df["close"].shift(1)).abs()
        tr  = pd.concat([hl, hc, lc], axis=1).max(axis=1)
        df["atr"] = tr.rolling(14).mean()

        # Add time column (for compatibility with strategies expecting a "time" column)
        df["time"] = df.index

        return df


def shuffled_bars(df: pd.DataFrame, seed: int) -> pd.DataFrame:
    """The bars moved at random among the bars of the same clock time, then chained again.

    Each bar keeps its gap, range and body relative to the previous close, so the volatility by hour of the day stays;
    trends, swings and every other order in the prices are gone. Same timestamps, same last close."""
    n = len(df)
    ohlc = df[["open", "high", "low", "close"]].to_numpy(dtype=float)
    prev = np.r_[ohlc[0, 0], ohlc[:-1, 3]]
    moves = np.log(ohlc / prev[:, None])
    slot = (df.index.hour * 60 + df.index.minute).to_numpy()
    rng = np.random.default_rng(seed)
    order = np.empty(n, dtype=np.int64)
    order[np.lexsort((np.arange(n), slot))] = np.lexsort((rng.random(n), slot))   # k-th bar of a slot <- a random one
    moves = moves[order]
    log_close = np.log(ohlc[0, 0]) + np.cumsum(moves[:, 3])
    log_prev = np.r_[np.log(ohlc[0, 0]), log_close[:-1]]
    out = pd.DataFrame(np.exp(log_prev[:, None] + moves), index=df.index, columns=["open", "high", "low", "close"])
    out["volume"] = df["volume"].to_numpy()[order] if "volume" in df.columns else 0.0
    return out


class ShuffledLoader(CSVDataLoader):
    """One symbol's prices shuffled within each clock time (shuffled_bars), from `since` on; every other symbol as
    the base loader has it. The finest bars are shuffled and every timeframe is built from them, as from real ones."""

    def __init__(self, base: CSVDataLoader, symbol: str, since: pd.Timestamp, seed: int):
        self.base, self.symbol = base, symbol
        self._cache, self._m1_arrays = {}, {}   # its own: the class-level ones hold the real prices
        fine = base._load_m1(symbol)
        self._is_m1 = fine is not None and not fine.empty
        if not self._is_m1:
            fine = base._load_ftmo(symbol, "M15")
        fine = None if fine is None else fine[fine.index >= since]
        self._fine = shuffled_bars(fine, seed) if fine is not None and len(fine) else None

    def load(self, symbol: str, timeframe: str = "M15") -> Optional[pd.DataFrame]:
        return super().load(symbol, timeframe) if symbol == self.symbol else self.base.load(symbol, timeframe)

    def m1_extremes(self, symbol: str, start: pd.Timestamp, end: pd.Timestamp) -> Optional[Tuple[np.ndarray, np.ndarray]]:
        return super().m1_extremes(symbol, start, end) if symbol == self.symbol else self.base.m1_extremes(symbol, start, end)

    def _load_m1(self, symbol: str) -> Optional[pd.DataFrame]:
        return self._fine if self._is_m1 else None

    def _load_ftmo(self, symbol: str, timeframe: str) -> Optional[pd.DataFrame]:
        if self._is_m1 or self._fine is None or timeframe.upper() in ("M1", "M5"):
            return None
        return self._fine.copy() if timeframe.upper() == "M15" else self._resample(self._fine, timeframe)

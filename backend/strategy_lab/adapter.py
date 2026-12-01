"""A lab sheet's rules run as a BaseStrategy (ingest.register makes one class per sheet and setting).

Every series is causal: its value at a bar reads that bar and earlier ones only, and a higher timeframe gives its
last bar closed by the end of the M15 bar. Stop and target are absolute levels known at the signal bar's close,
before the entry at the next open; BaseStrategy.calculate_stop_loss_take_profit (1.2 x ATR, RR 2.5) is never used.
prepare_frame() adds the series as columns once: a simulation that hands analyze() growing slices of the bars then
reads them in O(1) instead of recomputing every series at every bar.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Tuple, Union

import numpy as np
import pandas as pd
from pydantic import BaseModel, ConfigDict, Field

from strategies.base_strategy import BaseStrategy, Signal, StrategySignal
from strategies.research import rules as ta

from . import registry

TF_MINUTES = {"M15": 15, "H1": 60, "H4": 240, "D1": 1440}
NEEDS_N = frozenset({"ema", "sma", "rsi", "atr", "adx", "highest", "lowest"})
WINDOWS = frozenset({"window_high", "window_low"})
M15 = pd.Timedelta(minutes=15)
CONFIDENCE = 60.0   # a rule is met or not; above live's floor of 40
HHMM = r"^([01]\d|2[0-3]):[0-5]\d$"

Operand = Union[float, str]   # a number, a series name or "$parameter"
Op = Literal[">", "<", ">=", "<=", "crosses_above", "crosses_below"]


class Series(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fn: Literal["price", "ema", "sma", "rsi", "atr", "adx", "highest", "lowest", "window_high", "window_low"]
    of: Literal["open", "high", "low", "close"] = "close"
    n: Optional[Union[int, str]] = None
    tf: Literal["M15", "H1", "H4", "D1"] = "M15"
    shift: int = Field(0, ge=0)                    # the value k closed bars of its timeframe ago
    start: Optional[str] = Field(None, pattern=HHMM)   # window_high / window_low, server clock
    end: Optional[str] = Field(None, pattern=HHMM)


class Level(BaseModel):
    """A market level: the series read at the signal bar, one for a buy and one for a sell."""
    model_config = ConfigDict(extra="forbid")
    long: str
    short: str


class AtrDistance(BaseModel):
    """mult x an ATR series from the signal bar's close."""
    model_config = ConfigDict(extra="forbid")
    atr: str
    mult: Union[float, str]


class Rules(BaseModel):
    model_config = ConfigDict(extra="forbid")
    series: Dict[str, Series] = Field(min_length=1)
    long: Optional[List[Tuple[Operand, Op, Operand]]] = None
    short: Optional[List[Tuple[Operand, Op, Operand]]] = None
    hours: Optional[List[Tuple[str, str]]] = None   # signal bars allowed, [start, end) on the server clock
    max_per_day: int = Field(ge=1)
    stop: Union[Level, AtrDistance]
    target: Union[Level, AtrDistance]
    exit_after_bars: Optional[Union[int, str]] = None   # paper only: live refuses time exits
    open_questions: List[str] = []


def minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def value(x: Any, params: Dict[str, float]) -> Any:
    return params[x[1:]] if isinstance(x, str) and x.startswith("$") else x


def _bars(df: pd.DataFrame, tf: str) -> Tuple[pd.DataFrame, np.ndarray]:
    """The timeframe's bars, and for each M15 bar the position of the last one closed by its close (-1: none yet)."""
    ohlc = df[["open", "high", "low", "close"]]
    if tf == "M15":
        return ohlc, np.arange(len(df))
    step = pd.Timedelta(minutes=TF_MINUTES[tf])
    r = ohlc.resample(step, label="left", closed="left")   # D1: midnight of the file's clock, the server's
    bars = pd.DataFrame({"open": r["open"].first(), "high": r["high"].max(), "low": r["low"].min(),
                         "close": r["close"].last()}).dropna()
    pos = np.searchsorted((bars.index + step).values, (df.index + M15).values, side="right") - 1
    return bars, pos


def _window(df: pd.DataFrame, s: Series) -> np.ndarray:
    """High (low) of today's bars in [start, end), from the bar that closes at the end until the day is over."""
    t = df.index
    minute = np.asarray(t.hour * 60 + t.minute)
    start, end = minutes(s.start), minutes(s.end)
    high = s.fn == "window_high"
    x = df["high" if high else "low"].to_numpy(float)
    inside = (minute >= start) & (minute < end)
    run = pd.Series(np.where(inside, x, -np.inf if high else np.inf)).groupby(np.asarray(t.normalize()))
    run = (run.cummax() if high else run.cummin()).to_numpy()
    return np.where((minute + 15 >= end) & np.isfinite(run), run, np.nan)


def _one(df: pd.DataFrame, s: Series, params: Dict[str, float]) -> np.ndarray:
    if s.fn in WINDOWS:
        return _window(df, s)
    bars, pos = _bars(df, s.tf)
    o, h, l, c = (bars[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    x = bars[s.of].to_numpy(float)
    n = int(value(s.n, params)) if s.n is not None else 0
    v = {
        "price": lambda: x,
        "ema": lambda: ta.ema(x, n),
        "sma": lambda: ta.sma(x, n),
        "rsi": lambda: ta.rsi(x, n),
        "atr": lambda: ta.atr(h, l, c, n),
        "adx": lambda: ta.adx(h, l, c, n)[0],
        "highest": lambda: pd.Series(x).rolling(n).max().to_numpy(),
        "lowest": lambda: pd.Series(x).rolling(n).min().to_numpy(),
    }[s.fn]()
    if s.shift:
        v = np.concatenate([np.full(min(s.shift, len(v)), np.nan), v[:-s.shift]])
    out = np.full(len(df), np.nan)
    ok = pos >= 0
    out[ok] = v[pos[ok]]
    return out


def series(df: pd.DataFrame, rules: Rules, params: Dict[str, float]) -> Dict[str, np.ndarray]:
    """Every named series of the sheet on df's bars."""
    return {name: _one(df, s, params) for name, s in rules.series.items()}


def _operand(x: Operand, now: Dict[str, float], prev: Dict[str, float], params: Dict[str, float]) -> Tuple[float, float]:
    if isinstance(x, str) and not x.startswith("$"):
        return now[x], prev[x]
    v = float(value(x, params))
    return v, v


def met(conds: Optional[List[Tuple[Operand, str, Operand]]], now: Dict[str, float], prev: Dict[str, float],
        params: Dict[str, float]) -> bool:
    """All conditions true at the last bar (crosses: compared with the bar before). No condition: False."""
    if not conds:
        return False
    for a, op, b in conds:
        (x, x0), (y, y0) = _operand(a, now, prev, params), _operand(b, now, prev, params)
        if not (np.isfinite(x) and np.isfinite(y)):
            return False
        if op in ("crosses_above", "crosses_below"):
            if not (np.isfinite(x0) and np.isfinite(y0)):
                return False
            ok = (x > y and x0 <= y0) if op == "crosses_above" else (x < y and x0 >= y0)
        else:
            ok = {">": x > y, "<": x < y, ">=": x >= y, "<=": x <= y}[op]
        if not ok:
            return False
    return True


def _naive(ts: pd.Timestamp) -> pd.Timestamp:
    return ts.tz_convert("UTC").tz_localize(None) if ts.tz is not None else ts


class LabStrategy(BaseStrategy):
    """Set by ingest.register on each generated class."""
    SHEET_NAME: str = ""
    SHEET: Dict[str, Any] = {}
    RULES: Optional[Rules] = None
    PARAMS: Dict[str, float] = {}

    @classmethod
    def fingerprint(cls) -> str:
        """What the forward test freezes: this adapter's code, the sheet and the setting (forward_test calls it)."""
        code = hashlib.sha256(Path(__file__).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        return code + "+" + registry.fingerprint({"sheet": cls.SHEET, "params": cls.PARAMS})

    def _column(self, name: str) -> str:
        return f"{self.get_name()}|{name}"

    def prepare_frame(self, df: pd.DataFrame) -> pd.DataFrame:
        return df.assign(**{self._column(k): v for k, v in series(df, self.RULES, self.PARAMS).items()})

    def _last_two(self, df: pd.DataFrame) -> Tuple[Dict[str, float], Dict[str, float]]:
        names = list(self.RULES.series)
        cols = [self._column(k) for k in names]
        if all(c in df.columns for c in cols):
            tail = df[cols].iloc[-2:].to_numpy(float)
        else:
            computed = series(df, self.RULES, self.PARAMS)
            tail = np.array([[computed[k][i] for k in names] for i in (-2, -1)])
        return dict(zip(names, tail[1])), dict(zip(names, tail[0]))

    def _hold(self, reason: str) -> StrategySignal:
        return StrategySignal(signal=Signal.HOLD, confidence=0.0, reasons=[f"{self.get_name()}: {reason}"])

    @staticmethod
    def _level(spec: Union[Level, AtrDistance], d: int, toward: int, close: float, now: Dict[str, float],
               params: Dict[str, float]) -> float:
        """toward -1 for the stop, +1 for the target."""
        if isinstance(spec, Level):
            return now[spec.long if d > 0 else spec.short]
        return close + toward * d * float(value(spec.mult, params)) * now[spec.atr]

    def analyze(self, df: pd.DataFrame, index: Optional[int] = None, indicators: Optional[Dict[str, Any]] = None,
                **kwargs) -> StrategySignal:
        r, p = self.RULES, self.PARAMS
        if df is None or len(df) < 2:
            return self._hold("not enough bars")
        t = df.index[-1]
        if r.hours and not any(minutes(a) <= t.hour * 60 + t.minute < minutes(b) for a, b in r.hours):
            return self._hold("outside the sheet's hours")
        now, prev = self._last_two(df)
        long_ok, short_ok = met(r.long, now, prev, p), met(r.short, now, prev, p)
        if long_ok == short_ok:
            return self._hold("both sides met" if long_ok else "no entry rule met")
        d = 1 if long_ok else -1
        close = float(df["close"].iloc[-1])
        stop = self._level(r.stop, d, -1, close, now, p)
        target = self._level(r.target, d, 1, close, now, p)
        side = "BUY" if d > 0 else "SELL"
        if not (np.isfinite(stop) and np.isfinite(target)) or not self.is_geometry_valid(side, close, stop, target):
            return self._hold(f"{side} stop {stop} or target {target} not on its side of {close}")
        meta: Dict[str, Any] = {"lab_sheet": self.SHEET_NAME, "params": dict(p)}
        if r.exit_after_bars is not None:   # filled at the next open, held n bars
            meta["exit_server_time"] = _naive(t + M15 * (1 + int(value(r.exit_after_bars, p)))).isoformat()
        return StrategySignal(
            signal=Signal.BUY if d > 0 else Signal.SELL,
            confidence=CONFIDENCE,
            entry_price=close,
            stop_loss=float(stop),
            take_profit=float(target),
            risk_reward_ratio=abs(target - close) / abs(close - stop),
            reasons=[f"{self.SHEET_NAME}: {'long' if d > 0 else 'short'} rules met at the {t} bar"],
            metadata=meta,
            symbol=kwargs.get("symbol") or self.symbol,
        )

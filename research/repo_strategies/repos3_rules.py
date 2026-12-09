"""The never-opened repos of the GitHub list (PLAN_REPOS3.md): crypto bots on BTCUSD, stock / futures frameworks on
the 18 FTMO symbols. Research only. Plan, readings and verdict criteria: PLAN_REPOS3.md (written before running).
Run (trading-env, from the repo root, without -I: it imports the prop_strategies engine):
    python research/repo_strategies/repos3_rules.py            # checks, then every rule, verdicts
    python research/repo_strategies/repos3_rules.py --check    # self-checks and look-ahead checks only
Bars: built from the FTMO M1 csv on the server clock (New York + 7 h), left-labelled; daily rules on the M15 npz
with server days, as repo_rules.py. A decision on a closed bar trades at the next bar's open (units simulator, one
unit, safety stop 3 x ATR(14) of the previous day unless the rule has its own exits).
Nothing here touches the bot's strategies, paper or live.
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from numba import njit

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
import freqtrade_rules as ft  # noqa: E402  (TA-Lib-equivalent indicators, checked against TA-Lib in that study)
from repo_rules import (OUT, WARM, Market, _market, core, days, lag, safety, shift_bar,  # noqa: E402
                        simulate, target_from_days, units)
from rules import atr  # noqa: E402
from social import SYMS, stats  # noqa: E402
from vnpy_cta import verdicts  # noqa: E402

BTC = "BTCUSD"
CUT = "2024-01-15"   # look-ahead check (a Monday 00:00 server)


# ── bars ──────────────────────────────────────────────────────────────────

def m1_frame(sym, end=None):
    df = pd.read_csv(ROOT / "backtest-data" / "m1" / f"{sym}_M1.csv.gz")
    df.index = pd.to_datetime(df.pop("time"), format="%Y%m%d %H%M%S")
    return df[df.index < pd.Timestamp(end)] if end is not None else df


def bars(df, minutes, sym):
    """A Market of `minutes` bars from M1 (server clock, left-labelled) with its OHLCV frame as m.f."""
    if minutes == 1:
        b = df[["open", "high", "low", "close", "volume"]]
    else:
        r = df.resample(f"{minutes}min", label="left", closed="left")
        b = pd.DataFrame({"open": r["open"].first(), "high": r["high"].max(), "low": r["low"].min(),
                          "close": r["close"].last(), "volume": r["volume"].sum()}).dropna()
    m = _market(sym, b, f"R{minutes}")
    assert m.n == len(b)
    m.f = b.reset_index(drop=True).astype(float)
    return m


class Data:
    """Bars of each size a rule asks for, built once per symbol (and cut at `end` for the look-ahead check)."""

    def __init__(self, sym, end=None):
        self.sym, self.end, self._df, self._m = sym, end, None, {}

    def __getitem__(self, minutes):
        if minutes not in self._m:
            if minutes == "D":    # daily rules: M15 bars, server days, daily tick volume from M1
                m = Market(self.sym, tf="M15F", end=self.end)
                v = self.df()["volume"].groupby(self.df().index.normalize()).sum()
                m.dv = v.reindex(days(m).date).fillna(0.0).to_numpy()
                self._m[minutes] = m
            else:
                self._m[minutes] = bars(self.df(), minutes, self.sym)
        return self._m[minutes]

    def df(self):
        if self._df is None:
            self._df = m1_frame(self.sym, self.end)
        return self._df


# ── position helpers ──────────────────────────────────────────────────────

@njit(cache=True)
def _hold(buy, sell, start):
    """Long-only position from buy / sell advice on bar closes (buy is checked first)."""
    n = len(buy)
    out = np.zeros(n, np.int8)
    p = 0
    for i in range(start, n):
        if buy[i]:
            p = 1
        elif sell[i]:
            p = 0
        out[i] = p
    return out


def hold(buy, sell, start=WARM):
    return _hold(np.nan_to_num(np.asarray(buy, float)) > 0, np.nan_to_num(np.asarray(sell, float)) > 0, start)


def bar_units(m, pos):
    """A position decided on bar i's close is held from bar i+1's open, with the safety stop."""
    t = shift_bar(np.asarray(pos, np.int8))
    t[: WARM + 1] = 0
    return units(m, t, safety(m))


def day_units(m, pos_day):
    """A position decided on a day's close is held from the next day's first bar, with the safety stop."""
    return units(m, target_from_days(m, pos_day), safety(m))


@njit(cache=True)
def _gekko(lng, sht, pers, reset):
    """Gekko's trend object: the side's run counts candles since the side last changed (a neutral candle keeps
    it unless `reset`); advice once, when the count reaches the persistence."""
    n = len(lng)
    adv = np.zeros(n, np.int8)
    d, dur, done = 0, 0, False
    for i in range(n):
        if lng[i]:
            if d != 1:
                d, dur, done = 1, 0, False
            dur += 1
            if dur >= pers and not done:
                done = True
                adv[i] = 1
        elif sht[i]:
            if d != -1:
                d, dur, done = -1, 0, False
            dur += 1
            if dur >= pers and not done:
                done = True
                adv[i] = -1
        elif reset:
            d, dur, done = 0, 0, False
    return adv


def gekko(lng, sht, pers, reset=False):
    a = _gekko(np.nan_to_num(np.asarray(lng, float)) > 0, np.nan_to_num(np.asarray(sht, float)) > 0, pers, reset)
    return hold(a == 1, a == -1)


# ── indicators not in freqtrade_rules ─────────────────────────────────────

def ema0(x, n=None, alpha=None):
    """EMA seeded with the first value (gekko, zenbot, tulip): k = 2 / (n + 1)."""
    return pd.Series(np.asarray(x, float)).ewm(alpha=alpha or 2.0 / (n + 1), adjust=False).mean().to_numpy()


def roll(x, n, how):
    return getattr(pd.Series(np.asarray(x, float)).rolling(n), how)().to_numpy()


# ── gekko (askmike/gekko, strategies/*.js, config/strategies/*.toml) ──────

def g_cci(m):
    c = ft.CCI(m.f, 90)
    return bar_units(m, gekko(c <= -100, c >= 100, 0))


def g_dema(m):
    inner = ema0(m.c, 21)
    diff = roll(m.c, 21, "mean") - (2 * inner - ema0(inner, 21))
    return bar_units(m, gekko(diff > 0.025, diff < -0.025, 0))


def _gmacd(x, s, l_, g):
    d = ema0(x, s) - ema0(x, l_)
    return d - ema0(d, g)


def g_macd(m):
    h = _gmacd(m.c, 10, 21, 9)
    return bar_units(m, gekko(h > 0.025, h < -0.025, 1))


def _ppo_hist(c):
    s, l_ = ema0(c, 12), ema0(c, 26)
    ppo = 100 * (s - l_) / l_
    return ppo - ema0(ppo, 9)


def g_ppo(m):
    h = _ppo_hist(m.c)
    return bar_units(m, gekko(h > 0.025, h < -0.025, 2))


def g_rsi(m):
    r = ft.RSI(m.c, 14)
    return bar_units(m, gekko(r < 30, r > 70, 1))


def g_stochrsi(m):
    r = ft.RSI(m.c, 3)
    lo, hi = roll(r, 3, "min"), roll(r, 3, "max")
    with np.errstate(all="ignore"):
        s = (r - lo) / (hi - lo) * 100
    return bar_units(m, gekko(s < 20, s > 80, 3, reset=True))


def g_tma(m):
    s, md, lg = roll(m.c, 7, "mean"), roll(m.c, 25, "mean"), roll(m.c, 99, "mean")
    return bar_units(m, hold((s > md) & (md > lg), ((s < md) & (md > lg)) | ((s > md) & (md < lg))))


def _tsi(c):
    mom = np.r_[np.nan, np.diff(c)]
    mom[0] = 0.0   # gekko skips the first candle
    inner, ainner = ema0(mom[1:], 25), ema0(np.abs(mom[1:]), 25)
    with np.errstate(all="ignore"):
        t = 100 * ema0(inner, 13) / ema0(ainner, 13)
    return np.r_[np.nan, t]


def g_tsi(m):
    t = _tsi(m.c)
    return bar_units(m, gekko(t < -25, t > 25, 1))


def g_uo(m):
    pc = lag(m.c)
    bp, tr = m.c - np.fmin(m.l, pc), np.fmax(m.h, pc) - np.fmin(m.l, pc)
    a = [roll(bp, p, "sum") / roll(tr, p, "sum") for p in (7, 14, 28)]
    uo = 100 * (4 * a[0] + 2 * a[1] + a[2]) / 7
    return bar_units(m, gekko(uo < 30, uo > 70, 1))


def g_varppo(m):
    t, h = _tsi(m.c), _ppo_hist(m.c)
    return bar_units(m, gekko(t < -25 + 120 * h, t > 25 - 120 * h, 0))


def g_adx(m):
    a = ft.ADX(m.f, 15)
    return bar_units(m, gekko(a > 30, a < 20, 0))


def g_multi(m):
    a = ft.ADX(m.f, 2)
    d = ema0(m.c, 4) - ema0(m.c, 7)
    h = d - ema0(d, alpha=2.0 / (23.707189677282354 + 1))
    return bar_units(m, hold((a > 24.52) & (h > 14.498233170768081), (a < 55.74) & (h < -9.65220944122072)))


# ── zenbot (DeviaVir/zenbot @52872fb4, extensions/strategies/*/strategy.js, lib/*.js) ────────────────
# lib/sma.js and lib/bollinger.js average the `length` periods BEFORE the current one; lib/ema.js is SMA-seeded
# (ft.EMA); lib/rsi.js is Wilder rounded to 2 decimals. A signal persists until the strategy changes it: the
# position is the last buy / sell (hold).

def zsma(x, n):
    return lag(roll(x, n, "mean"))


def zrsi(c, n):
    return np.round(ft.RSI(c, n), 2)


def zsrsi(c, n=14, k=5, d=3):
    r = zrsi(c, n)
    lo, hi = roll(r, n, "min"), roll(r, n, "max")
    with np.errstate(all="ignore"):
        st = np.where(hi == lo, 0.0, (r - lo) / (hi - lo) * 100)
    kk = roll(st, k, "mean")
    return kk, roll(kk, d, "mean")


def zcci(m, n, c=0.015):
    tp = (m.h + m.l + m.c) / 3
    w = np.lib.stride_tricks.sliding_window_view(tp, n)
    avg = w.mean(axis=1)
    md = np.abs(w - avg[:, None]).mean(axis=1)
    with np.errstate(all="ignore"):
        return np.r_[np.full(n - 1, np.nan), (tp[n - 1:] - avg) / (c * md)]


def z_bollinger(m):
    x = pd.Series(m.c).shift(1).rolling(20)
    mid, sd = x.mean().to_numpy(), x.std(ddof=0).to_numpy()
    return bar_units(m, hold(m.c < mid - 2 * sd, m.c > mid + 2 * sd))


def z_cci_srsi(m):
    e = ft.EMA(m.c, 30)
    up, acc = e > lag(e), np.abs((e - lag(e)) / lag(e) * 100)
    k, _ = zsrsi(m.c, 14, 5, 3)
    cc = zcci(m, 14)
    cfa, rfa = cc < lag(cc), k < lag(k)
    b = (cc <= -90) & (k <= 18) & ~cfa & ~rfa
    s = (cc >= 140) & (k >= 85) & (cfa | rfa)
    flat = acc < 0.03
    return bar_units(m, hold(b & (flat | up), s & (flat | ~up)))


def z_crossover_vwap(m):
    v = m.f["volume"].to_numpy()
    n = m.n
    vw = np.full(n, np.nan)
    num = den = 0.0
    cnt = 0
    for i in range(10, n):   # lib/vwap.js: starts once 10 periods are behind, restarts after 8000
        if cnt > 8000:
            num = den = 0.0
            cnt = 0
        num += m.c[i] * v[i]
        den += v[i]
        vw[i] = num / den if den else np.nan
        cnt += 1
    e = ft.EMA(m.c, 30)
    ok = ~np.isnan(e) & ~np.isnan(zsma(m.h, 108)) & ~np.isnan(vw)
    return bar_units(m, hold(ok & (vw > e), ok & ~(vw > e)))


def z_dema(m):
    h = ft.EMA(m.c, 10) - ft.EMA(m.c, 21)
    skip = zrsi(m.c, 9) >= 80          # the overbought period returns before the histogram test
    return bar_units(m, hold(~skip & (h > 0) & (lag(h) <= 0), ~skip & (h < 0) & (lag(h) >= 0)))


@njit(cache=True)
def _ehlers_ft(src, length):
    n = len(src)
    pos = np.zeros(n, np.int8)
    n1p = fp = 0.0
    pp = 0
    for i in range(length - 1, n):
        w = src[i - length + 1: i + 1]
        mx, mn = w.max(), w.min()
        v = 0.33 * 2 * ((src[i] - mn) / (mx - mn) - 0.5) + 0.67 * n1p if mx > mn else np.nan
        n1 = 0.0 if np.isnan(v) else v       # tv.nz on the next period
        n2 = 0.999 if v > 0.99 else (-0.999 if v < -0.99 else v)
        f = 0.5 * np.log((1 + n2) / (1 - n2)) + 0.5 * fp
        f = 0.0 if np.isnan(f) else f
        p = 1 if f > fp else (-1 if f < fp else pp)
        pos[i] = p
        n1p, fp, pp = n1, f, p
    return pos


def z_ehlers_ft(m):
    p = _ehlers_ft((m.h + m.l) / 2, 10)
    return bar_units(m, hold(p == 1, p == -1))


def z_ehlers_nan(m):
    """ehlers_mama and ehlers_trend call tv.HAohlc4(s) with the strategy state, which has no open / high / low /
    close: the source is NaN on every period, every crossover test is false, they never trade (as coded). vpt sets
    s.trend and never s.signal: it never trades either."""
    return bar_units(m, np.zeros(m.n, np.int8))


def z_ichimoku(m):
    hh = lambda n: roll(m.h, n, "max")  # noqa: E731  (lib/highest.js: the current period and n - 1 before)
    ll = lambda n: roll(m.l, n, "min")  # noqa: E731
    a = ((hh(9) + ll(9)) / 2 + (hh(26) + ll(26)) / 2) / 2
    top = np.fmax(a, (hh(52) + ll(52)) / 2)
    ok = np.arange(m.n) > 52
    return bar_units(m, hold(ok & (m.c > top), ok & (m.c < top)))


def z_kc(m):
    tp = (m.h + m.l + m.c) / 3
    mid, w = zsma(tp, 20), zsma(m.h - m.l, 20)      # keltnerchannel 1.4: SMAs of the 20 periods before
    return bar_units(m, hold(m.c < mid - w, m.c > mid + w))


def z_macd(m):
    d = ft.EMA(m.c, 12) - ft.EMA(m.c, 26)
    h = d - ft.EMA(d, 9)
    ob = zrsi(m.c, 25) >= 70           # overbought: 'sell' and return before the histogram test
    return bar_units(m, hold(~ob & (h > 0) & (lag(h) <= 0), ob | ((h < 0) & (lag(h) >= 0))))


@njit(cache=True)
def _ichimoku_score(h, l, c, tk, kj, sa, sb, start, disp):
    """ichimoku_score's seven sticky scores (weights 1, points 0.5 / 1 / 2), normalised to 100 x total / 14."""
    n = len(c)
    sc = np.zeros(7)
    norm = np.full(n, np.nan)

    def x_over(a1, b1, a0, b0):
        return a1 > b1 and a0 <= b0

    def x_under(a1, b1, a0, b0):
        return a1 < b1 and a0 >= b0

    def cross_score(bull, bear, above, below, prev):
        inside = not above and not below
        s = prev
        if bull and below:
            s = 0.5
        if bull and inside:
            s = 1.0
        if bull and above:
            s = 2.0
        if bear and below:
            s = -2.0
        if bear and inside:
            s = -1.0
        if bear and above:
            s = -0.5
        return s

    for i in range(start, n):
        ka, kb = sa[i - disp], sb[i - disp]          # the cloud 26 periods back
        top, bot = max(ka, kb), min(ka, kb)
        p_above, p_below = c[i] > max(sa[i], sb[i]), c[i] < min(sa[i], sb[i])
        # tenkan / kijun cross, scored by where the intersection sits against the displaced cloud
        d1, d2 = tk[i] - tk[i - 1], kj[i] - kj[i - 1]
        with_ = (tk[i - 1] * d2 - kj[i - 1] * d1) / (d2 - d1) if d2 != d1 else np.nan
        sc[0] = cross_score(x_over(tk[i], kj[i], tk[i - 1], kj[i - 1]), x_under(tk[i], kj[i], tk[i - 1], kj[i - 1]),
                            with_ > top, with_ < bot, sc[0])
        d1, d2 = c[i] - c[i - 1], kj[i] - kj[i - 1]
        with_ = (c[i - 1] * d2 - kj[i - 1] * d1) / (d2 - d1) if d2 != d1 else np.nan
        sc[1] = cross_score(x_over(c[i], kj[i], c[i - 1], kj[i - 1]), x_under(c[i], kj[i], c[i - 1], kj[i - 1]),
                            with_ > top, with_ < bot, sc[1])
        bull = x_over(c[i], sa[i], c[i - 1], sa[i - 1]) and sa[i] >= sb[i]
        bear = x_under(c[i], sb[i], c[i - 1], sb[i - 1]) and sa[i] >= sb[i]
        if bull:
            sc[2] = 2.0
        if bear:
            sc[2] = -2.0
        sc[3] = cross_score(x_over(sa[i], sb[i], sa[i - 1], sb[i - 1]), x_under(sa[i], sb[i], sa[i - 1], sb[i - 1]),
                            p_above, p_below, sc[3])
        lead, lead0 = c[i - disp], c[i - 1 - disp]
        sc[4] = cross_score(x_over(c[i], lead, c[i - 1], lead0), x_under(c[i], lead, c[i - 1], lead0),
                            p_above, p_below, sc[4])
        sc[5] = 2.0 if p_above else (-2.0 if p_below else 1.0)
        sc[6] = 2.0 if c[i] > top else (-2.0 if c[i] < bot else 0.0)
        norm[i] = 100 * sc.sum() / 14
    return norm


def z_ichimoku_score(m):
    dc = lambda n: (roll(m.h, n, "max") + roll(m.l, n, "min")) / 2  # noqa: E731
    tk, kj, sb = dc(9), dc(26), dc(52)
    norm = _ichimoku_score(m.h, m.l, m.c, tk, kj, (tk + kj) / 2, sb, 151, 26)
    prev = np.r_[0.0, np.nan_to_num(norm[:-1])]   # previousScore: 0 until the first score
    return bar_units(m, hold((norm > 50) & (prev < 50), (norm < 49) & (prev > 49)))


@njit(cache=True)
def _zpivot(h, l, start):
    n = len(h)
    pos = np.zeros(n, np.int8)
    ph = pl = np.nan
    p = 0
    for i in range(start, n):
        if h[i - 6] <= h[i - 2] and h[i - 5] <= h[i - 2] and h[i - 4] <= h[i - 2] and h[i - 3] <= h[i - 2] \
                and h[i - 1] <= h[i - 2] and h[i] <= h[i - 2]:
            ph = h[i - 2]
        if l[i - 4] >= l[i - 2] and l[i - 3] >= l[i - 2] and l[i - 1] >= l[i - 2] and l[i] >= l[i - 2]:
            pl = l[i - 2]
        if h[i] / ph > 1:
            p = 1
        if l[i] / pl < 1:      # the sell test comes second: it wins in a period with both
            p = 0
        pos[i] = p
    return pos


def z_pivot(m):
    return bar_units(m, _zpivot(m.h, m.l, 51))


def _js_min(a, b):
    return np.nan if (a != a or b != b) else min(a, b)


@njit(cache=True)
def _zrsi(r, start):
    """zenbot rsi strategy. s.asset_capital > 0 once anything was bought (sell_pct 99 leaves 1 %); s.currency_capital
    is never set by the engine (false). Math.min / Math.max with an unset value give NaN."""
    n = len(r)
    sig = np.zeros(n, np.int8)
    trend, low, high, asset = 0, np.nan, np.nan, False      # trend: 0 unset, 1 oversold, 2 long, 3 short, 4 overbought
    for i in range(start, n):
        x = r[i]
        if x != x:
            continue
        s = 0
        if trend == 0 and x <= 30:
            low, trend = x, 1
        if trend == 1 or asset:
            low = np.nan if (low != low) else min(low, x)
            if x >= low + 3:
                trend, s, high = 2, 1, x
        if trend != 1 and trend != 2 and x >= 82:
            high, trend = x, 2
        if trend == 2:
            high = np.nan if (high != high) else max(high, x)
            if x <= high / 2:
                trend, s = 3, -1
        if trend == 2 and x >= 82:
            high, trend = x, 4
        if trend == 4:
            high = np.nan if (high != high) else max(high, x)
            if x <= high - 0:
                trend, s = 3, -1
        sig[i] = s
        if s == 1:
            asset = True
    return sig


def z_rsi(m):
    s = _zrsi(zrsi(m.c, 14), 53)
    return bar_units(m, hold(s == 1, s == -1))


@njit(cache=True)
def _zsar(h, l, c, start, af0, afmax):
    n = len(c)
    sig = np.zeros(n, np.int8)
    up = h[start] > h[start - 52]     # the oldest of the 52 periods behind
    if up:
        sar, ep = min(l[start - 2], l[start - 1]), max(h[start], h[start - 52:start].max())
    else:
        sar, ep = max(h[start - 2], h[start - 1]), min(l[start], l[start - 52:start].min())
    af = af0
    traded = False
    for i in range(start, n):
        if up:
            sar = min(l[i - 2], l[i - 1], sar + af * (ep - sar))
        else:
            sar = max(h[i - 2], h[i - 1], sar - af * (sar - ep))
        s = 0
        if not up:
            if h[i] >= sar and c[i] > c[i - 1]:
                up, s, ep, af = True, 1, l[i], af0
                sar = min(l[i - 1], l[i], sar + af * (ep - sar))
            elif l[i] < ep:
                ep = l[i]
                if af < afmax:
                    af += af0
        else:
            if l[i] <= sar and c[i] < c[i - 1]:
                up, s, ep, af = False, -1, h[i], af0
                sar = max(h[i - 1], h[i], sar - af * (sar - ep))
            elif h[i] > ep:
                ep = h[i]
                if af < afmax:
                    af += af0
        if not traded:                 # no trade yet: the signal follows the trend every period
            s = 1 if up else -1
            traded = s == 1            # a sell while flat trades nothing
        sig[i] = s
    return sig


def z_sar(m):
    s = _zsar(m.h, m.l, m.c, 52, 0.015, 0.3)
    return bar_units(m, hold(s == 1, s == -1))


def z_speed(m):
    sp = (m.c - lag(m.c, 2)) / lag(m.c, 2) * 100
    base = ft.EMA(np.abs(sp), 3000)
    return bar_units(m, hold(sp >= base * 1.6, sp <= -base * 1.6))


@njit(cache=True)
def _jsround(x):
    return np.floor(x + 0.5)


@njit(cache=True)
def _renko_close(close, prc, pro, b):
    t = 2 * b
    if close > prc + t:
        return prc + b if prc > pro else prc + t
    if close < prc - t:
        return prc - b if prc < pro else prc - t
    return prc


@njit(cache=True)
def _zrenko(c, nb, b):
    """renko as coded: rebuilt each period from the close nb + 1 periods back, walking the last nb closes from the
    newest to the oldest (lookback[0] first); the 'open' is renko_close again, with the new close."""
    n = len(c)
    pos = np.zeros(n, np.int8)
    p, trend = 0, 0
    for t in range(nb + 1, n):
        prc = pro = _jsround(c[t - nb - 1])
        for i in range(nb):
            x = _jsround(c[t - 1 - i])
            prc = _jsround(_renko_close(x, prc, pro, b))
            pro = _jsround(_renko_close(x, prc, pro, b))
        rc = _renko_close(c[t], prc, pro, b)
        if rc > prc:
            if trend != 1:
                p = 1
            trend = 1
        elif rc < prc:
            if trend != -1:
                p = 0
            trend = -1
        else:
            trend = 0
        pos[t] = p
    return pos


def z_renko(m):
    return bar_units(m, _zrenko(m.c, 200, 1.0))


def z_srsi_macd(m):
    k, d = zsrsi(m.c, 14, 5, 3)
    md = ft.EMA(m.c, 24) - ft.EMA(m.c, 200)
    h = md - ft.EMA(md, 9)
    b = (h >= 0) & (k > d) & (k > lag(k)) & (k < 20) & ~np.isnan(lag(h))
    s = (h < 0) & (k < d) & (k < lag(k)) & (k > 80)
    return bar_units(m, hold(b & ~s, s))


@njit(cache=True)
def _zmulti(h, l, ph, pl, ob, hist, eft, m0, m1, start):
    """multi: the four onPeriods share s.signal (not reset between them: a sub-strategy that sets nothing counts the
    one before again) and s.trend (pivot's trend test sees macd's 'overbought')."""
    n = len(h)
    out = np.zeros(n, np.int8)
    trend = 0            # 1 up, -1 down, 2 overbought, 0 unset
    for i in range(start, n):
        sig, buy, sell = 0, 0, 0
        if h[i] / ph[i] > 1:          # pivot (its lookback[50] guard holds from start)
            if trend != 1:
                sig = 1
            trend = 1
        if l[i] / pl[i] < 1:
            if trend != -1:
                sig = -1
            trend = -1
        buy += sig == 1
        sell += sig == -1
        if ob[i]:                     # macd
            trend, sig = 2, -1
        elif hist[i] == hist[i] and hist[i - 1] == hist[i - 1]:
            sig = 1 if (hist[i] > 0 and hist[i - 1] <= 0) else (-1 if (hist[i] < 0 and hist[i - 1] >= 0) else 0)
        buy += sig == 1
        sell += sig == -1
        sig = eft[i]                  # ehlers_ft: buy / sell / null every period
        buy += sig == 1
        sell += sig == -1
        if m0[i] > 0 and m1[i] > 0:   # momentum
            sig = 1
        if m0[i] < 0 and m1[i] < 0:
            sig = -1
        buy += sig == 1
        sell += sig == -1
        if buy >= 2 and buy >= sell and sell == 0:
            out[i] = 1
        if sell >= 2 and sell >= buy and buy == 0:
            out[i] = -1
    return out


@njit(cache=True)
def _pivots(h, l, start):
    n = len(h)
    ph, pl = np.full(n, np.nan), np.full(n, np.nan)
    a = b = np.nan
    for i in range(start, n):
        if h[i - 6] <= h[i - 2] and h[i - 5] <= h[i - 2] and h[i - 4] <= h[i - 2] and h[i - 3] <= h[i - 2] \
                and h[i - 1] <= h[i - 2] and h[i] <= h[i - 2]:
            a = h[i - 2]
        if l[i - 4] >= l[i - 2] and l[i - 3] >= l[i - 2] and l[i - 1] >= l[i - 2] and l[i] >= l[i - 2]:
            b = l[i - 2]
        ph[i], pl[i] = a, b
    return ph, pl


def z_multi(m):
    ph, pl = _pivots(m.h, m.l, 51)
    d = ft.EMA(m.c, 12) - ft.EMA(m.c, 26)
    hist = d - ft.EMA(d, 9)
    ob = zrsi(m.c, 25) >= 70
    eft = _ehlers_ft((m.h + m.l) / 2, 10).astype(np.int64)
    m0 = m.c - lag(m.c, 5)
    s = _zmulti(m.h, m.l, ph, pl, ob, hist, eft, m0, m0 - lag(m0), 60)
    return bar_units(m, hold(s == 1, s == -1))


@njit(cache=True)
def _zta_ema(r, r_lo, rate, thr, start):
    """ta_ema / trend_ema: oversold RSI buys (and blocks sells until an up-rate); the EMA's rate against thr."""
    n = len(r)
    sig = np.zeros(n, np.int8)
    oversold = cancel = False
    for i in range(start, n):
        if r[i] <= r_lo and not oversold and not cancel:
            oversold = True
        if oversold:
            oversold, cancel, sig[i] = False, True, 1
            continue
        if rate[i] > thr[i]:
            sig[i], cancel = 1, False
        elif not cancel and rate[i] < -thr[i]:
            sig[i] = -1
    return sig


def z_ta_ema(m):
    e = ft.EMA(m.c, 20)
    s = _zta_ema(zrsi(m.c, 20), 30.0, (e - lag(e)) / lag(e) * 100, np.full(m.n, 0.06), 53)
    return bar_units(m, hold(s == 1, s == -1))


def _sign_trend(m, x, ob):
    """ta_ppo / ta_trix / ta_ultosc: the overbought 'sell' returns first; else the indicator's side, once set."""
    up, dn = x, ~x
    return bar_units(m, hold(~ob & up, ob | dn))


def z_ta_ppo(m):
    s, l_ = roll(m.c, 12, "mean"), roll(m.c, 26, "mean")
    ppo = (s - l_) / l_ * 100
    ok = (ppo != 0) & (lag(ppo) != 0) & ~np.isnan(ppo) & ~np.isnan(lag(ppo))
    ob = zrsi(m.c, 25) >= 70
    return bar_units(m, hold(~ob & ok & (ppo >= 0), ob | (ok & (ppo < 0))))


def z_ta_trix(m):
    e3 = ft.EMA(ft.EMA(ft.EMA(m.c, 30), 30), 30)
    tr = (e3 / lag(e3) - 1) * 100
    ok = (tr != 0) & (lag(tr) != 0) & ~np.isnan(tr) & ~np.isnan(lag(tr))
    ob = zrsi(m.c, 25) >= 70
    return bar_units(m, hold(~ob & ok & (tr >= 0), ob | (ok & (tr < 0))))


def _ultosc(m):
    pc = lag(m.c)
    bp, tr = m.c - np.fmin(m.l, pc), np.fmax(m.h, pc) - np.fmin(m.l, pc)
    a = [roll(bp, p, "sum") / roll(tr, p, "sum") for p in (7, 14, 28)]
    return 100 * (4 * a[0] + 2 * a[1] + a[2]) / 7


def z_ta_ultosc(m):
    u = _ultosc(m)
    ob = zrsi(m.c, 25) >= 90
    return bar_units(m, hold(~ob & (u > 65), ob | ((u > 0) & (u < 50))))


def _cross_hist(m, h, ob, ob_sells):
    b = (h > 0) & (lag(h) <= 0)
    s = (h < 0) & (lag(h) >= 0)
    return bar_units(m, hold(~ob & b, (ob if ob_sells else np.zeros(m.n, bool)) | (~ob & s)))


def z_ta_macd(m):
    d = ft.EMA(m.c, 12) - ft.EMA(m.c, 26)
    return _cross_hist(m, d - ft.EMA(d, 9), zrsi(m.c, 25) >= 70, False)   # overbought: 'sold', no order


def z_ta_macd_ext(m):
    d = roll(m.c, 12, "mean") - roll(m.c, 26, "mean")
    return _cross_hist(m, d - roll(d, 9, "mean"), zrsi(m.c, 25) >= 70, True)


def bbands(x, n, k=2.0):
    """TA-Lib BBANDS with SMA: population standard deviation, current bar included."""
    r = pd.Series(np.asarray(x, float)).rolling(n)
    mid, sd = r.mean().to_numpy(), r.std(ddof=0).to_numpy()
    return mid + k * sd, mid, mid - k * sd


def _stoch_on(x, h, l, n):
    hh, ll = roll(h, n, "max"), roll(l, n, "min")
    with np.errstate(all="ignore"):
        return np.where(hh - ll > 0, 100 * (x - ll) / (hh - ll), 0.0)


def _divergence_rule(m, k, d, sell_px, buy_px, k_sell, k_buy, buy_ge):
    """ta_srsi_bollinger / ta_stoch_bollinger: a K-D sign switch with the price at a band."""
    dv, ld = k - d, lag(k - d)
    nxt = (dv + ld) / 2 + (dv - ld)
    up, dn = (ld <= 0) & (dv > 0), (ld >= 0) & (dv < 0)
    sell = sell_px & (nxt < dv) & dn & (k > k_sell)
    buy = buy_px & ((nxt >= dv) if buy_ge else (nxt > dv)) & up & (k < k_buy)
    return bar_units(m, hold(buy & ~sell, sell))


def z_ta_srsi_bollinger(m):
    r = ft.RSI(m.c, 9)
    k = _stoch_on(r, r, r, 3)
    d = roll(k, 3, "mean")
    up, _, lo = bbands(m.c, 14)
    return _divergence_rule(m, k, d, m.c > up / 100 * 99, m.c < lo / 100 * 101, 60, 30, True)


def dema(x, n):
    e = ft.EMA(x, n)
    return 2 * e - ft.EMA(e, n)


def z_ta_stoch_bollinger(m):
    k = dema(_stoch_on(m.c, m.h, m.l, 14), 3)
    d = dema(k, 3)
    up, mid, lo = bbands(m.c, 20)
    sell_px = (m.c >= mid) & (np.fmax(m.c, m.o) >= up)
    buy_px = np.fmin(m.c, m.o) <= lo
    return _divergence_rule(m, k, d, sell_px, buy_px, 75, 25, False)


def z_ti_bollinger(m):
    up, _, lo = bbands(m.c, 14)          # tulip bbands: population sd, as TA-Lib
    return bar_units(m, hold((m.c < lo) & ~(m.c > up), m.c > up))


def wma(x, p):
    w = np.arange(1, p + 1, dtype=float)
    return pd.Series(np.asarray(x, float)).rolling(p).apply(lambda a: a @ w / w.sum(), raw=True).to_numpy()


def tulip_hma(x, p):
    return wma(2 * wma(x, p // 2) - wma(x, p), int(np.sqrt(p)))


def z_ti_hma(m):
    h = tulip_hma(m.c, 36)
    rate = (h - lag(h)) / lag(h) * 100
    ob = zrsi(m.c, 25) >= 70          # 'sell' and return; cancel_down is never set true here
    return bar_units(m, hold(~ob & (rate > 0), ob | (rate < 0)))


def z_ti_stoch(m):
    k, d = ft.STOCH(m.f, 14, 3, 3)
    k, d = np.asarray(k), np.asarray(d)
    dv, ld = k - d, lag(k - d)
    nxt = (dv + ld) / 2 + (dv - ld)
    sell = (ld >= 0) & (dv < 0) & (k > 80)
    buy = (nxt >= dv) & (ld <= 0) & (dv > 0) & (k < 10)
    return bar_units(m, hold(buy & ~sell, sell))


def z_ti_stoch_bollinger(m):
    k, d = ft.STOCH(m.f, 9, 5, 3)
    up, mid, lo = bbands(m.c, 14)
    sell_px = (m.c >= mid) & (m.c >= up)
    return _divergence_rule(m, np.asarray(k), np.asarray(d), sell_px, m.c < lo, 70, 20, True)


def z_trend_bollinger(m):
    """Its oversold branch reads s.period.oversold_rsi, which nothing computes: never taken."""
    x = pd.Series(m.c).shift(1).rolling(20)
    mid, sd = x.mean().to_numpy(), x.std(ddof=0).to_numpy()
    up, lo = mid + 2 * sd, mid - 2 * sd
    inside = ~(m.c > up) & ~(m.c < lo)
    was_up, was_lo = lag((m.c > up).astype(float)) == 1, lag(((m.c < lo) & ~(m.c > up)).astype(float)) == 1
    return bar_units(m, hold(inside & was_lo & (m.c > lag(m.c)), inside & was_up & (m.c < lag(m.c))))


def z_trend_ema(m):
    e = ft.EMA(m.c, 26)
    rate = (e - lag(e)) / lag(e) * 100
    w = np.lib.stride_tricks.sliding_window_view(rate, 14)       # lib/stddev.js: mean of the current + 13 before,
    avg = w.mean(axis=1)                                          # squares of the 13 before only, over 14
    sd = np.r_[np.full(13, np.nan), np.sqrt(((w[:, :13] - avg[:, None]) ** 2).sum(axis=1) / 14)]
    s = _zta_ema(zrsi(m.c, 14), 10.0, rate, sd, 53)
    return bar_units(m, hold(s == 1, s == -1))


@njit(cache=True)
def _ztrust(h, start, sell_min, sell_thr, buy_thr):
    n = len(h)
    pos = np.zeros(n, np.int8)
    st = hi = lo = h[start]
    last, p = 0, 0
    for i in range(start, n):
        hi, lo = max(hi, h[i]), min(lo, h[i])
        done = False
        if last != -1 and h[i] > st * (1 + sell_min / 100) and h[i] < hi * (1 - sell_thr / 100):
            last, p, done = -1, 0, True
            st = hi = lo = h[i]
        if not done and last != 1 and h[i] < st and h[i] > lo * (1 + buy_thr / 100):
            last, p = 1, 1
            st = hi = lo = h[i]
        pos[i] = p
    return pos


def z_trust_distrust(m):
    return bar_units(m, _ztrust(m.h, 0, 1.0, 2.0, 2.0))


def z_momentum(m):
    m0 = m.c - lag(m.c, 5)
    m1 = m0 - lag(m0)
    return bar_units(m, hold((m0 > 0) & (m1 > 0), (m0 < 0) & (m1 < 0)))


# ── crypto-trading-bot (Haehnchen, src/strategy/strategies/*.ts, src/utils/indicators.ts), 15m ─────────
# lastSignal = the open position's side; goLong / goShort / close on a candle close, traded at the next open.

@njit(cache=True)
def _ctb(gl, gs, cl, cs):
    n = len(gl)
    out = np.zeros(n, np.int8)
    p = 0
    for i in range(n):
        if (p == 1 and cl[i]) or (p == -1 and cs[i]):
            p = 0
        elif gl[i] and p != 1:
            p = 1
        elif gs[i] and p != -1:
            p = -1
        out[i] = p
    return out


def ctb(m, gl, gs, cl, cs):
    b = lambda x: np.nan_to_num(np.asarray(x, float)) > 0  # noqa: E731
    p = _ctb(b(gl), b(gs), b(cl), b(cs))
    p[: WARM + 1] = 0
    return bar_units(m, p)


def entries_only(m, lg, sh=None):
    """Rules that only open (no exit of their own, no default watchdog): out at the safety stop only; a new entry
    is taken when flat."""
    e = np.where(np.nan_to_num(np.asarray(lg, float)) > 0, 1, 0)
    if sh is not None:
        e = np.where(np.nan_to_num(np.asarray(sh, float)) > 0, -1, e)
    e[: WARM + 1] = 0
    return core(m, mk=shift_bar(e.astype(np.int8)), dist=safety(m))


def c_ao(m):
    hl = (m.h + m.l) / 2
    ao = roll(hl, 5, "mean") - roll(hl, 34, "mean")
    b, a = lag(ao), ao
    lng = m.c >= roll(m.c, 200, "mean")
    return ctb(m, lng & (b < 0) & (a > 0), ~lng & (b > 0) & (a < 0), (b > 0) & (a < 0), (b < 0) & (a > 0))


def c_cci(m):
    c = ft.CCI(m.f, 14)
    b, a = lag(c), c
    run_min = np.fmin(np.where(b < -100, b, np.inf), np.where((b < -100) & (lag(c, 2) < -100), lag(c, 2), np.inf))
    run_min = np.fmin(run_min, np.where((b < -100) & (lag(c, 2) < -100) & (lag(c, 3) < -100), lag(c, 3), np.inf))
    run_max = np.fmax(np.where(b > 100, b, -np.inf), np.where((b > 100) & (lag(c, 2) > 100), lag(c, 2), -np.inf))
    run_max = np.fmax(run_max, np.where((b > 100) & (lag(c, 2) > 100) & (lag(c, 3) > 100), lag(c, 3), -np.inf))
    lng = (m.c >= roll(m.c, 200, "mean")) | (m.c >= ft.EMA(m.c, 200))
    gl = lng & (b <= -100) & (a >= -100) & (np.fmin(run_min, a) <= -200)
    gs = ~lng & (b >= 100) & (a <= 100) & (np.fmax(run_max, a) >= 200)
    return ctb(m, gl, gs, (b > 100) & (a < 100), (b < -100) & (a > -100))


@njit(cache=True)
def _ctb_cci_macd(hist, cci, adx, above, start):
    n = len(hist)
    out = np.zeros(n, np.int8)
    p = 0
    for i in range(start, n):
        w = hist[i - 10: i + 1]                # getPivotPoints(last 15, 5, 5): the middle of the last 11
        mid = w[5]
        hi = (w[:5] > mid).sum() == 0 and (w[6:] >= mid).sum() == 0
        lo = (w[:5] < mid).sum() == 0 and (w[6:] <= mid).sum() == 0
        rc = cci[i - 11: i + 1]
        cur = 0
        if hi and mid > 0 and (rc >= 150).any():
            cur = -1
        elif lo and mid < 0 and (rc <= -150).any():
            cur = 1
        if cur != 0:
            if p == 0:
                side = 1 if above[i] else -1
                if not (adx[i - 9: i + 1] <= 25).all() and side == cur:
                    p = cur
            elif p == -cur:
                p = 0
        out[i] = p
    return out


def c_cci_macd(m):
    d = ft.EMA(m.c, 24) - ft.EMA(m.c, 52)
    hist = d - ft.EMA(d, 18)
    p = _ctb_cci_macd(np.nan_to_num(hist), np.nan_to_num(ft.CCI(m.f, 40)), np.nan_to_num(ft.ADX(m.f, 14), nan=99.0),
                      m.c > roll(m.c, 400, "mean"), 420)
    p[: WARM + 1] = 0
    return bar_units(m, p)


def c_macd(m):
    d = ft.EMA(m.c, 12) - ft.EMA(m.c, 26)
    h = d - ft.EMA(d, 9)
    b, a = lag(h), h
    lng = tulip_hma(m.c, 9) >= roll(m.c, 200, "mean")
    return ctb(m, lng & (b < 0) & (a > 0), ~lng & (b > 0) & (a < 0), (b > 0) & (a < 0), (b < 0) & (a > 0))


def c_psar(m):
    h = m.c - np.asarray(ft.SAR(m.f, 0.02, 0.2))
    b, a = lag(h), h
    return ctb(m, (b < 0) & (a > 0), (b > 0) & (a < 0), (b > 0) & (a < 0), (b < 0) & (a > 0))


def c_obv_pump(m):
    obv = np.asarray(ft.OBV(m.c, m.f["volume"].to_numpy()))
    w = np.lib.stride_tricks.sliding_window_view(obv, 23)        # 20 values before the last 3
    before = np.sort(w[:, :20], axis=1)[:, ::-1][:, :3].mean(axis=1)
    cur = w[:, 20:].mean(axis=1)
    with np.errstate(all="ignore"):
        go = (cur > before) & (np.abs(cur / before) >= 2)
    go = np.r_[np.zeros(22, bool), go]
    return entries_only(m, go & (m.c > ft.EMA(m.c, 200)))


def c_trader(m):
    up, mid, lo = bbands(m.c, 40)
    return entries_only(m, (m.c > up) & ((up - lo) / mid < 0.05))


@njit(cache=True)
def _wick_pivots(h, l, left, right):
    """getPivotPointsWithWicks for the window ending at each bar: the middle bar's high / low (NaN when none)."""
    n = len(h)
    ph, pl = np.full(n, np.nan), np.full(n, np.nan)
    for i in range(left + right, n):
        k = i - right
        if (h[k - left: k] > h[k]).sum() == 0 and (h[k + 1: i + 1] >= h[k]).sum() == 0:
            ph[i] = h[k]
        if (l[k - left: k] < l[k]).sum() == 0 and (l[k + 1: i + 1] <= l[k]).sum() == 0:
            pl[i] = l[k]
    return ph, pl


@njit(cache=True)
def _pivot_rev(c, avg, ph, pl, lng, start):
    n = len(c)
    e = np.zeros(n, np.int8)
    for i in range(start, n):
        for j in range(3):                      # the last three windows, newest first: the first pivot of its side
            if not lng[i] and pl[i - j] == pl[i - j]:
                if avg[i] < pl[i - j]:
                    e[i] = -1
                break
            if lng[i] and ph[i - j] == ph[i - j]:
                if avg[i] > ph[i - j]:
                    e[i] = 1
                break
    return e


def c_pivot_reversal(m):
    ph, pl = _wick_pivots(m.h, m.l, 4, 2)
    e = _pivot_rev(m.c, roll(m.c, 7, "mean"), ph, pl, m.c > roll(m.c, 200, "mean"), 210)
    return entries_only(m, e == 1, e == -1)


@njit(cache=True)
def _dip(xa, xb, lng, start):
    n = len(xa)
    out = np.zeros(n, np.int8)
    p = 0
    for i in range(start, n):
        q = p
        if xa[i]:
            if p == 0 and lng[i]:
                q = 1
            elif p != 0:
                q = 0
        if xb[i]:
            if p == 0 and not lng[i]:
                q = -1
            elif p != 0:
                q = 0
        p = q
        out[i] = p
    return out


def c_dip_catcher(m):
    h9 = tulip_hma(m.c, 9)                      # hma, hma_low and hma_high: all HMA(9) of the close
    up, _, lo = bbands(m.c, 20)
    span_b = (roll(m.h, 208, "max") + roll(m.l, 208, "min")) / 2   # Ichimoku spanB, periods x 4
    xa = (h9 > lo) & (lag(h9) < lag(lo))
    xb = (h9 < up) & (lag(h9) > lag(up))
    return bar_units(m, _dip(xa, xb, h9 > span_b, 210))


# ── gocryptotrader (backtester/eventhandlers/strategies/rsi, config rsi-api-candles.strat), 3h ───────────

def g_ct_rsi(m):
    r = ft.RSI(m.c, 14)
    return bar_units(m, hold(r <= 30, r >= 70))


# ── Binance-volatility-trading-bot (Binance Detect Moonings.py, config.yml), M1 ────────────────────────

def v_moon(m):
    """Buy when a price rose more than 10 % above an earlier low within the last 2 minutes: on closed M1 bars, the
    close against the lowest low of this bar and the one before (every low of the bar comes before its close).
    Exits: stop 5 %, take profit 0.8 % that turns into a trailing stop 0.4 % (trailing target 0.1 %)."""
    lo = np.fmin(m.l, lag(m.l))
    go = m.c > lo * 1.10
    go[: WARM + 1] = False
    # shortcut: the bot moves its stop to (gain + 0.1 - 0.4) % once the gain passes 0.8 %; read as a 0.4 % trail
    # from the best close once in profit (no fixed target), only refine if this rule ever trades.
    return core(m, mk=shift_bar(go.astype(np.int8)), pct=0.05, trail=np.full(m.n, 0.004))


# ── abu (abupy FactorBuyBu / FactorSellBu, lectures 1 and 11), daily ───────────────────────────────────

def dframe(m):
    dd = days(m)
    return pd.DataFrame({"open": dd.o, "high": dd.h, "low": dd.l, "close": dd.c,
                         "volume": getattr(m, "dv", np.ones(len(dd.o)))})


@njit(cache=True)
def _abu(o, c, a14, a21, xds, sides, fut, sell_xd, cap):
    """abu's pick-time loop on one symbol: each buy factor (xd, side) buys tomorrow when today's close is the
    highest (lowest) of its last xd closes, then skips xd days; each order then has its own sell factors.
    Returns the net units held (+ long, - short) from each day's next open, capped at `cap`."""
    n = len(c)
    nf = len(xds)
    skip = np.zeros(nf, np.int64)
    od = np.zeros(64, np.int64); obp = np.zeros(64); obi = np.zeros(64, np.int64); ext = np.zeros(64)
    cnt = 0
    pos = np.zeros(n, np.int64)
    for i in range(n):
        # sell factors on orders already filled (bought at an earlier decision, filled at this day's open)
        j = 0
        while j < cnt:
            d = od[j]
            ext[j] = max(ext[j], c[i]) if d > 0 else min(ext[j], c[i])
            out = False
            if fut:
                prof = (c[i] - obp[j]) * d
                base = a21[i] + a14[i]
                if prof > 0 and prof > 3.0 * base:
                    out = True
                if prof < 0 and prof < -1.0 * base:
                    out = True
                if i > 0 and (c[i - 1] - c[i]) * d > a21[i] * 1.5:
                    out = True
                if (ext[j] - obp[j]) * d > a21[i] and (ext[j] - c[i]) * d > a21[i] * 1.5:
                    out = True
            elif d > 0 and i >= sell_xd - 1 and c[i] == c[i - sell_xd + 1: i + 1].min():
                out = True
            if out:
                for q in range(j, cnt - 1):
                    od[q] = od[q + 1]; obp[q] = obp[q + 1]; obi[q] = obi[q + 1]; ext[q] = ext[q + 1]
                cnt -= 1
            else:
                j += 1
        for f in range(nf):
            if skip[f] > 0:
                skip[f] -= 1
                continue
            x = xds[f]
            if i >= x - 1 and i + 1 < n:
                w = c[i - x + 1: i + 1]
                if (sides[f] > 0 and c[i] == w.max()) or (sides[f] < 0 and c[i] == w.min()):
                    skip[f] = x
                    if cnt < 64:
                        od[cnt] = sides[f]; obp[cnt] = o[i + 1]; obi[cnt] = i + 1; ext[cnt] = o[i + 1]
                        cnt += 1
        net = 0
        for j in range(cnt):
            net += od[j]
        pos[i] = max(-cap, min(cap, net))
    return pos


def abu_rule(m, fut):
    dd = days(m)
    a14, a21 = atr(dd.h, dd.l, dd.c, 14), atr(dd.h, dd.l, dd.c, 21)
    if fut:
        xds, sides = np.array([21, 42, 21, 42]), np.array([1, 1, -1, -1])
    else:
        xds, sides = np.array([60, 42]), np.array([1, 1])
    pos = _abu(dd.o, dd.c, np.nan_to_num(a14), np.nan_to_num(a21), xds, sides, fut, 120, 3)
    return day_units(m, pos)


def abu_fut(m):
    return abu_rule(m, True)


def abu_stk(m):
    return abu_rule(m, False)


# ── Qbot (qbot/strategies/*_bt.py backtrader, adx_strategy.py, pytrader/strategies/CCI.py), long only ───

def qb_adx(m):
    """Signal = first bar of each run of Buy_Sig; in from the next open, out 3 days after the signal."""
    f = dframe(m)
    c = f["close"].to_numpy()
    e1, e2, e3 = ft.EMA(c, 13), ft.EMA(c, 55), ft.EMA(c, 89)
    d = ft.EMA(c, 12) - ft.EMA(c, 26)
    h = d - ft.EMA(d, 9)
    a = np.asarray(ft.ADX(f, 14))
    sig = (e1 > e2) & (e2 > e3) & (a <= 25) & (a > lag(a)) & (h > lag(h))
    first = sig & ~np.r_[False, sig[:-1]]
    pos = np.zeros(len(c), np.int8)
    for k in (0, 1, 2):                       # decided at days s, s+1, s+2: held from the opens of s+1 .. s+3
        idx = np.flatnonzero(first) + k
        pos[idx[idx < len(c)]] = 1
    return day_units(m, pos)


def qb_sma(n):
    def rule(m):
        f = dframe(m)
        c = f["close"].to_numpy()
        s = roll(c, n, "mean")
        return day_units(m, hold(c > s, c < s))
    return rule


@njit(cache=True)
def _qb_sma5(c, s, start, cap):
    """klines_bt: buys one lot on every bar the close is above SMA(5) and sells one per bar below while held."""
    n = len(c)
    pos = np.zeros(n, np.int64)
    p = 0
    for i in range(start, n):
        if c[i] > s[i]:
            p = min(cap, p + 1)
        if p > 0 and c[i] < s[i]:
            p -= 1
        pos[i] = p
    return pos


def qb_sma5(m):
    c = dframe(m)["close"].to_numpy()
    return day_units(m, _qb_sma5(c, roll(c, 5, "mean"), WARM, 3))


def qb_boll(m):
    c = dframe(m)["close"].to_numpy()
    up, _, lo = bbands(c, 13)
    return day_units(m, hold(c < lo, c > up))


def qb_rsi50(m):
    c = dframe(m)["close"].to_numpy()
    r, s = ft.RSI(c, 14), roll(c, 15, "mean")
    return day_units(m, hold((r < 50) & (lag(r) >= 50) & (c > s), (r > 50) & (lag(r) <= 50) & (c < s)))


def qb_sma_cross(m):
    c = dframe(m)["close"].to_numpy()
    f, s = roll(c, 10, "mean"), roll(c, 30, "mean")
    return day_units(m, hold((f > s) & (lag(f) <= lag(s)), (f < s) & (lag(f) >= lag(s))))


@njit(cache=True)
def _qb_rsi6(o, c, r, ma23, start, cap):
    """CCI.py on_bar on M1: sell all on an RSI(6) turn down above 80; buy one unit on a turn up below 35; else sell
    all when the close is under the 23-bar mean and under the average cost. Fills at the next open."""
    n = len(c)
    pos = np.zeros(n, np.int64)
    p, cost = 0, 0.0
    for i in range(start, n - 1):
        if r[i] > 80 or r[i - 1] > 80:
            if p > 0 and not (r[i] > r[i - 1]):
                p, cost = 0, 0.0
        elif (r[i] < 35 or r[i - 1] < 35) and r[i] > r[i - 1]:
            if p < cap:
                cost = (cost * p + o[i + 1]) / (p + 1)
                p += 1
        elif p > 0 and c[i] < ma23[i] and cost > c[i]:
            p, cost = 0, 0.0
        pos[i] = p
    return pos


def qb_rsi6(m):
    return bar_units(m, _qb_rsi6(m.o, m.c, np.nan_to_num(ft.RSI(m.c, 6), nan=50.0), roll(m.c, 23, "mean"), WARM, 3))


# ── huseinzol05 Stock-Prediction-Models agents 1-3 (dataset GOOG-year.csv: 252 rows), daily, long only ─

@njit(cache=True)
def _hz_turtle(c, start, cap):
    n = len(c)
    pos = np.zeros(n, np.int64)
    p = 0
    for i in range(start, n):
        w = c[i - 26: i]
        if c[i] < w.min():
            p = min(cap, p + 1)
        elif c[i] > w.max() and p > 0:
            p -= 1
        pos[i] = p
    return pos


def hz_turtle(m):
    return day_units(m, _hz_turtle(dframe(m)["close"].to_numpy(), WARM, 3))


def hz_ma(m):
    c = dframe(m)["close"].to_numpy()
    s, l = roll(c, 6, "mean"), roll(c, 12, "mean")
    return day_units(m, hold(s > l, s <= l))


@njit(cache=True)
def _hz_roll(c, start, delay):
    n = len(c)
    pos = np.zeros(n, np.int64)
    state, cnt = 1, 0
    for i in range(start, n):
        if c[i] < c[i - 1] and state == 0:
            if cnt < delay:
                cnt += 1
            else:
                state, cnt = 1, 0
        if c[i] > c[i - 1] and state == 1:
            if cnt < delay:
                cnt += 1
            else:
                state, cnt = 0, 0
        pos[i] = state
    return pos


def hz_rolling(m):
    return day_units(m, _hz_roll(dframe(m)["close"].to_numpy(), WARM, 4))


# ── charliedream1 ai_quant_trade: egs/examples/strategy_examples (long only, target 0 / 1) ──────────────

def cq_boll_break(m):
    c = dframe(m)["close"].to_numpy()
    up, mid, _ = bbands(c, 20)
    return day_units(m, hold(c > up, c < mid))


def cq_dual_ma(m):
    c = dframe(m)["close"].to_numpy()
    f, s = roll(c, 5, "mean"), roll(c, 20, "mean")
    return day_units(m, hold(f > s, f <= s))


def cq_macd(m):
    c = dframe(m)["close"].to_numpy()
    dif = roll(c, 12, "mean") - roll(c, 26, "mean")    # simple averages, as the file computes them
    rel = dif > roll(dif, 9, "mean")
    prev = lag(rel.astype(float)) == 1
    return day_units(m, hold(rel & ~prev, ~rel & prev))


def cq_mom_vol(m):
    f = dframe(m)
    c, v = f["close"].to_numpy(), f["volume"].to_numpy()
    hi, av = lag(roll(c, 20, "max")), lag(roll(v, 20, "mean"))
    return day_units(m, hold((c > hi) & (v >= av * 1.2), c < roll(c, 5, "mean")))


def cq_rsi_mr(m):
    c = dframe(m)["close"].to_numpy()
    d = np.diff(c, prepend=np.nan)
    g, l = roll(np.clip(d, 0, None), 14, "mean"), roll(np.clip(-d, 0, None), 14, "mean")
    with np.errstate(all="ignore"):
        r = np.where(l == 0, 100.0, 100.0 - 100.0 / (1.0 + g / l))
    return day_units(m, hold(r <= 30, r >= 70))


# ── charliedream1 egs_skill/vibe_trading_skills SignalEngines: the series is the target (1 / -1 / 0), D1 ─

def _wilder(x, n):
    return pd.Series(x).ewm(alpha=1 / n, min_periods=n).mean().to_numpy()


def cv_technical(m):
    f = dframe(m)
    c, h, l, v = (f[k].to_numpy() for k in ("close", "high", "low", "volume"))
    ef, es = ema0(c, 12), ema0(c, 26)
    up, dn = h - lag(h), lag(l) - l
    pdm = np.where((up > dn) & (up > 0), up, 0.0)
    mdm = np.where((dn > up) & (dn > 0), dn, 0.0)
    tr = np.fmax(h - l, np.fmax(np.abs(h - lag(c)), np.abs(l - lag(c))))
    tr[0] = h[0] - l[0]
    str_, pdi, mdi = _wilder(tr, 14), _wilder(pdm, 14), _wilder(mdm, 14)
    with np.errstate(all="ignore"):
        pdi, mdi = 100 * pdi / str_, 100 * mdi / str_
        s = pdi + mdi
        dx = 100 * np.abs(pdi - mdi) / np.where(s == 0, np.nan, s)
    adx = pd.Series(dx).ewm(alpha=1 / 14, min_periods=14).mean().to_numpy()
    mid = roll(c, 20, "mean")
    sd = pd.Series(c).rolling(20).std().to_numpy()
    d = np.diff(c, prepend=np.nan)
    with np.errstate(all="ignore"):
        rsi = 100 - 100 / (1 + _wilder(np.clip(d, 0, None), 14) / _wilder(np.clip(-d, 0, None), 14))
    obv = np.cumsum(v * np.sign(np.nan_to_num(d)))
    om = roll(obv, 20, "mean")
    bull, bear = (ef > es) & (adx > 25), (ef < es) & (adx > 25)
    os_, ob = (c < mid - 2 * sd) & (rsi < 30), (c > mid + 2 * sd) & (rsi > 70)
    buy = (bull | os_) & (obv > om) & ~ob
    sell = (bear | ob) & (obv < om) & ~os_
    return day_units(m, buy.astype(int) - sell.astype(int))


def cv_ichimoku(m):
    f = dframe(m)
    h, l, c = f["high"].to_numpy(), f["low"].to_numpy(), f["close"].to_numpy()
    mid = lambda n: (roll(h, n, "max") + roll(l, n, "min")) / 2  # noqa: E731
    tk, kj = mid(9), mid(26)
    sa, sb = lag((tk + kj) / 2, 26), lag(mid(52), 26)
    top, bot = np.fmax(sa, sb), np.fmin(sa, sb)
    buy = (tk > kj) & (lag(tk) <= lag(kj)) & (c > top) & (sa > sb)
    sell = (tk < kj) & (lag(tk) >= lag(kj)) & (c < bot) & (sa < sb)
    return day_units(m, buy.astype(int) - sell.astype(int))


def cv_seasonal(m):
    mo = days(m).date.month.to_numpy()
    return day_units(m, np.where(np.isin(mo, [1, 2, 3, 11, 12]), 1, np.where(np.isin(mo, [5, 6, 7, 8, 9]), -1, 0)))


def cv_volatility(m):
    c = pd.Series(dframe(m)["close"].to_numpy())
    hv = c.pct_change().rolling(20).std() * np.sqrt(252)
    pct = (hv.rolling(120).rank(pct=True) * 100).to_numpy()
    return day_units(m, np.where(pct < 20, 1, np.where(pct > 80, -1, 0)))


def cv_candlestick(m):
    f = dframe(m)
    o, h, l, c = (f[k].to_numpy() for k in ("open", "high", "low", "close"))
    bd, rng = np.abs(c - o), h - l
    us, ls = h - np.fmax(o, c), np.fmin(o, c) - l
    o1, c1, h1, l1 = lag(o), lag(c), lag(h), lag(l)
    o2, c2, h2, l2 = lag(o, 2), lag(c, 2), lag(h, 2), lag(l, 2)
    s = np.zeros(len(c))
    s += (ls >= 2 * bd) & (us < bd) & (bd > 0) & (rng > 0)                       # hammer +1
    s += (us >= 2 * bd) & (ls < bd) & (bd > 0)                                    # inverted hammer +1
    s -= (us >= 2 * bd) & (ls < bd) & (bd > 0) & (c1 > c2)                        # shooting star -1
    s += (c1 < o1) & (c > o) & (c >= o1) & (o <= c1)                              # engulfing
    s -= (c1 > o1) & (c < o) & (c <= o1) & (o >= c1)
    cont = (np.fmax(o, c) <= np.fmax(o1, c1)) & (np.fmin(o, c) >= np.fmin(o1, c1)) & (np.abs(c1 - o1) > bd)
    s += (c1 < o1) & cont                                                         # harami
    s -= (c1 > o1) & cont
    s += (c1 < o1) & (c > o) & (o < l1) & (c > (o1 + c1) / 2)                     # piercing
    s -= (c1 > o1) & (c < o) & (o > h1) & (c < (o1 + c1) / 2)                     # dark cloud
    with np.errstate(all="ignore"):
        small1 = np.abs(c1 - o1) / np.where(h1 - l1 == 0, np.nan, h1 - l1) < 0.3
    s += (c2 < o2) & small1 & (h1 < l2) & (c > o) & (c > (o2 + c2) / 2)           # morning star
    s -= (c2 > o2) & small1 & (l1 > h2) & (c < o) & (c < (o2 + c2) / 2)           # evening star
    s += ((c2 > o2) & (c1 > o1) & (c > o) & (c1 > c2) & (c > c1) & (o1 >= o2) & (o1 <= c2)
          & (o >= o1) & (o <= c1))                                                # three white soldiers
    s -= ((c2 < o2) & (c1 < o1) & (c < o) & (c1 < c2) & (c < c1) & (o1 <= o2) & (o1 >= c2)
          & (o <= o1) & (o >= c1))                                                # three black crows
    return day_units(m, np.sign(s).astype(int))


# ── hikyuu (examples/quick_crtsg.py; hikyuu_hub sys/趋势双均线), daily, long only ──────────────────────

def hk_turtle(m):
    c = dframe(m)["close"].to_numpy()
    return day_units(m, hold(c >= lag(roll(c, 20, "max")), c <= lag(roll(c, 20, "min"))))


def hk_sys_2ma(m):
    c = dframe(m)["close"].to_numpy()
    up = roll(c, 10, "mean") > roll(c, 120, "mean")
    return day_units(m, hold(up, ~up))


# ── wtpy demos/Strategies/DualThrust.py (runBT: m5, 30 days -> 29 bars, k1 = k2 = 0.1) ─────────────────

@njit(cache=True)
def _wt_dt(o, h, l, c, start, days, k):
    n = len(c)
    pos = np.zeros(n, np.int8)
    p = 0
    for i in range(start, n):
        hh, hc = h[i - days + 1: i].max(), c[i - days + 1: i].max()
        ll, lc = l[i - days + 1: i].min(), c[i - days + 1: i].min()
        rg = max(hh - lc, hc - ll)
        ub, lb = o[i] + k * rg, o[i] - k * rg
        if p == 0:
            if h[i] >= ub:
                p = 1
            elif l[i] <= lb:
                p = -1
        elif p > 0:
            if l[i] <= lb:
                p = 0
        elif h[i] >= ub:
            p = 0
        pos[i] = p
    return pos


def wt_dualthrust(m):
    return bar_units(m, _wt_dt(m.o, m.h, m.l, m.c, WARM, 30, 0.1))


# ── zvt examples/trader (factors from src/zvt/factors), daily, long only ──────────────────────────────

def _zv_macd(c):
    e = lambda x, n: pd.Series(x).ewm(span=n, adjust=False, min_periods=n).mean().to_numpy()  # noqa: E731
    diff = e(c, 12) - e(c, 26)
    dea = pd.Series(diff).ewm(span=9, adjust=False).mean().to_numpy()
    return diff, dea


@njit(cache=True)
def _zvt(o, c, flt, start):
    """zvt Trader: buy the selected target when not held, sell it when not selected; profit control sells at
    +300 % or -30 % on the close (the default profit_threshold)."""
    n = len(c)
    pos = np.zeros(n, np.int8)
    p, bp = 0, 0.0
    for i in range(start, n - 1):
        if p == 1 and ((c[i] - bp) / bp >= 3.0 or (c[i] - bp) / bp <= -0.3):
            p = 0
        elif p == 1 and not flt[i]:
            p = 0
        elif p == 0 and flt[i]:
            p, bp = 1, o[i + 1]
        pos[i] = p
    return pos


def zv_rule(m, flt):
    dd = days(m)
    return day_units(m, _zvt(dd.o, dd.c, np.asarray(flt, np.bool_), WARM))


def zv_ma(m):
    c = days(m).c
    return zv_rule(m, roll(c, 5, "mean") > roll(c, 10, "mean"))


def zv_bull(m):
    diff, dea = _zv_macd(days(m).c)
    return zv_rule(m, (diff > 0) & (dea > 0))


def zv_macd_day(m):
    diff, dea = _zv_macd(days(m).c)
    return zv_rule(m, diff > dea)


def zv_macd_week_day(m):
    dd = days(m)
    diff, dea = _zv_macd(dd.c)
    wk = dd.date.to_period("W-SUN").to_numpy()
    last = np.r_[wk[1:] != wk[:-1], True]                # last server day of each week
    wd, we = _zv_macd(dd.c[last])
    live_w = np.full(len(dd.c), False)
    done = np.cumsum(last) - 1                             # the latest week completed by each day's close
    ok = done >= 0
    live_w[ok] = (wd > we)[done[ok]]
    return zv_rule(m, live_w & (diff > dea))


# name: (function, bars (minutes or "D"), symbols, minimum trades)
RULES = {
    "G_CCI": (g_cci, 60, "btc", 100), "G_DEMA": (g_dema, 60, "btc", 100), "G_MACD": (g_macd, 60, "btc", 100),
    "G_PPO": (g_ppo, 60, "btc", 100), "G_RSI": (g_rsi, 60, "btc", 100), "G_STOCHRSI": (g_stochrsi, 60, "btc", 100),
    "G_TMA": (g_tma, 60, "btc", 100), "G_TSI": (g_tsi, 60, "btc", 100), "G_UO": (g_uo, 60, "btc", 100),
    "G_VARPPO": (g_varppo, 60, "btc", 100), "G_ADX": (g_adx, 10, "btc", 100), "G_MULTI": (g_multi, 1, "btc", 100),
    # zenbot: bars = each strategy's default period
    "Z_BOLLINGER": (z_bollinger, 60, "btc", 100), "Z_CCI_SRSI": (z_cci_srsi, 20, "btc", 100),
    "Z_CROSSOVER_VWAP": (z_crossover_vwap, 120, "btc", 100), "Z_DEMA": (z_dema, 60, "btc", 100),
    "Z_EHLERS_FT": (z_ehlers_ft, 30, "btc", 100), "Z_EHLERS_MAMA": (z_ehlers_nan, 60, "btc", 100),
    "Z_EHLERS_TREND": (z_ehlers_nan, 30, "btc", 100), "Z_ICHIMOKU": (z_ichimoku, 240, "btc", 100),
    "Z_ICHIMOKU_SCORE": (z_ichimoku_score, 60, "btc", 100), "Z_KC": (z_kc, 60, "btc", 100),
    "Z_MACD": (z_macd, 60, "btc", 100), "Z_MOMENTUM": (z_momentum, 60, "btc", 100), "Z_MULTI": (z_multi, 30, "btc", 100),
    "Z_PIVOT": (z_pivot, 30, "btc", 100), "Z_RENKO": (z_renko, 15, "btc", 100), "Z_RSI": (z_rsi, 2, "btc", 100),
    "Z_SAR": (z_sar, 2, "btc", 100), "Z_SPEED": (z_speed, 1, "btc", 100), "Z_SRSI_MACD": (z_srsi_macd, 30, "btc", 100),
    "Z_TA_EMA": (z_ta_ema, 10, "btc", 100), "Z_TA_MACD": (z_ta_macd, 60, "btc", 100),
    "Z_TA_MACD_EXT": (z_ta_macd_ext, 60, "btc", 100), "Z_TA_PPO": (z_ta_ppo, 10, "btc", 100),
    "Z_TA_SRSI_BOLLINGER": (z_ta_srsi_bollinger, 5, "btc", 100), "Z_TA_STOCH_BOLLINGER": (z_ta_stoch_bollinger, 3, "btc", 100),
    "Z_TA_TRIX": (z_ta_trix, 5, "btc", 100), "Z_TA_ULTOSC": (z_ta_ultosc, 5, "btc", 100),
    "Z_TI_BOLLINGER": (z_ti_bollinger, 5, "btc", 100), "Z_TI_HMA": (z_ti_hma, 15, "btc", 100),
    "Z_TI_STOCH": (z_ti_stoch, 5, "btc", 100), "Z_TI_STOCH_BOLLINGER": (z_ti_stoch_bollinger, 5, "btc", 100),
    "Z_TREND_BOLLINGER": (z_trend_bollinger, 60, "btc", 100), "Z_TREND_EMA": (z_trend_ema, 2, "btc", 100),
    "Z_TRUST_DISTRUST": (z_trust_distrust, 30, "btc", 100), "Z_VPT": (z_ehlers_nan, 30, "btc", 100),
    # crypto-trading-bot: no bar size of its own, read at 15m (plan)
    "C_AO_CROSS": (c_ao, 15, "btc", 100), "C_CCI": (c_cci, 15, "btc", 100), "C_CCI_MACD": (c_cci_macd, 15, "btc", 100),
    "C_MACD": (c_macd, 15, "btc", 100), "C_PSAR": (c_psar, 15, "btc", 100), "C_OBV_PUMP": (c_obv_pump, 15, "btc", 100),
    "C_TRADER": (c_trader, 15, "btc", 100), "C_PIVOT_REVERSAL": (c_pivot_reversal, 15, "btc", 100),
    "C_DIP_CATCHER": (c_dip_catcher, 15, "btc", 100),
    "GCT_RSI": (g_ct_rsi, 180, "btc", 100), "V_MOON": (v_moon, 1, "btc", 100),
    "ABU_BREAK_FUT": (abu_fut, "D", "all", 30), "ABU_BREAK_STK": (abu_stk, "D", "all", 30),
    "QB_ADX": (qb_adx, "D", "all", 30), "QB_SMA15": (qb_sma(15), "D", "all", 30), "QB_SMA5": (qb_sma5, "D", "all", 30),
    "QB_BOLL": (qb_boll, "D", "all", 30), "QB_RSI50": (qb_rsi50, "D", "all", 30),
    "QB_SMA_CROSS": (qb_sma_cross, "D", "all", 30), "QB_RSI6_MIN": (qb_rsi6, 1, "all", 100),
    "HZ_TURTLE": (hz_turtle, "D", "all", 30), "HZ_MA": (hz_ma, "D", "all", 30), "HZ_ROLLING": (hz_rolling, "D", "all", 30),
    "CQ_BOLL_BREAK": (cq_boll_break, "D", "all", 30), "CQ_DUAL_MA": (cq_dual_ma, "D", "all", 30),
    "CQ_MACD": (cq_macd, "D", "all", 30), "CQ_MOM_VOL": (cq_mom_vol, "D", "all", 30),
    "CQ_RSI_MR": (cq_rsi_mr, "D", "all", 30),
    "CQ_V_CANDLESTICK": (cv_candlestick, "D", "all", 30), "CQ_V_ICHIMOKU": (cv_ichimoku, "D", "all", 30),
    "CQ_V_SEASONAL": (cv_seasonal, "D", "all", 30), "CQ_V_TECHNICAL": (cv_technical, "D", "all", 30),
    "CQ_V_VOLATILITY": (cv_volatility, "D", "all", 30),
    "HK_TURTLE": (hk_turtle, "D", "all", 30), "HK_SYS_2MA": (hk_sys_2ma, "D", "all", 30),
    "WT_DUALTHRUST": (wt_dualthrust, 5, "all", 100),
    "ZV_MA": (zv_ma, "D", "all", 30), "ZV_BULL": (zv_bull, "D", "all", 30), "ZV_MACD_DAY": (zv_macd_day, "D", "all", 30),
    "ZV_MACD_WEEK_DAY": (zv_macd_week_day, "D", "all", 30),
}


# ── checks ────────────────────────────────────────────────────────────────

def self_check():
    """Position helpers on toy arrays."""
    assert list(hold([0, 1, 0, 0, 1, 0], [0, 0, 0, 1, 0, 1], 0)) == [0, 1, 1, 0, 1, 0]
    # gekko: persistence 2 counts candles of the side since it last changed, neutral candles in between included
    a = _gekko(np.array([1, 0, 1, 1, 0, 0], np.bool_), np.array([0, 0, 0, 0, 1, 1], np.bool_), 2, False)
    assert list(a) == [0, 0, 1, 0, 0, -1], a
    a = _gekko(np.array([1, 0, 1, 1], np.bool_), np.zeros(4, np.bool_), 2, True)
    assert list(a) == [0, 0, 0, 1], a
    assert np.allclose(ema0([1.0, 2.0, 3.0], 3), [1.0, 1.5, 2.25])
    b = lambda x: np.array(x, np.bool_)  # noqa: E731
    # crypto-trading-bot: long, then its close signal
    assert list(_ctb(b([0, 1, 0, 0, 0]), b([0] * 5), b([0, 0, 0, 1, 0]), b([0] * 5))) == [0, 1, 1, 0, 0]
    # zvt: held while selected; the -30 % profit control sells, the next selected day buys again
    ten = np.full(6, 10.0)
    assert list(_zvt(ten, ten, b([0, 1, 1, 0, 1, 1]), 0)) == [0, 1, 1, 0, 1, 0]
    assert list(_zvt(ten[:5], np.array([10, 10, 5, 5, 5.0]), b([1] * 5), 0)) == [1, 1, 0, 1, 0]
    # wtpy dual thrust: long on the upper bound, out on the lower, long again on a wider range
    a = _wt_dt(np.full(5, 10.0), np.array([11, 11, 11, 12, 10.5]), np.array([9, 9, 9, 9.5, 8]), np.full(5, 10.0), 2, 3, 0.1)
    assert list(a) == [0, 0, 1, 0, 1], a
    # huseinzol05 signal rolling: held at start, out on the 2nd rise with delay 1
    assert list(_hz_roll(np.array([5, 4, 3, 2, 3, 4, 5.0]), 1, 1)) == [0, 1, 1, 1, 1, 0, 0]
    # abu, stock lecture: 3-day high buys, 3-day low close sells; futures: the one-day 1.5 ATR drop sells
    c = np.array([1, 2, 3, 4, 5, 1, 1.5])
    z = np.zeros(7)
    assert list(_abu(c, c, z, z, np.array([3]), np.array([1]), False, 3, 3)) == [0, 0, 1, 1, 1, 0, 0]
    c = np.array([1, 2, 2.5, 0.5])
    assert list(_abu(c, c, np.ones(4), np.ones(4), np.array([2]), np.array([1]), True, 120, 3)) == [0, 1, 1, 0]
    # Qbot RSI(6) on M1: buy on a turn up under 35, keep while RSI rises above 80, sell on its turn down
    a = _qb_rsi6(ten, ten, np.array([50, 30, 32, 85, 82, 50.0]), np.zeros(6), 1, 3)
    assert list(a) == [0, 0, 1, 1, 0, 0], a
    print("self-check ok", flush=True)


def _arrays(sig):
    return {k: v for k, v in sig.items() if isinstance(v, np.ndarray)}


def lookahead_check(rules=None):
    """Every rule's arrays on data cut at CUT equal the full-data ones on every bar before the cut."""
    groups = {"btc": BTC, "all": "XAUUSD"}
    for grp, sym in groups.items():
        names = [r for r in (rules or RULES) if RULES[r][2] == grp]
        if not names:
            continue
        full, part = Data(sym), Data(sym, end=CUT)
        for rule in names:
            fn, tf = RULES[rule][:2]
            a, b = _arrays(fn(full[tf])), _arrays(fn(part[tf]))
            n = part[tf].n
            for k in b:
                x, y = np.asarray(a[k][:n], float), np.asarray(b[k][:n], float)
                if k == "hold_x":                   # exit bar indices: any index past the cut means "not yet"
                    x, y = np.minimum(x, n), np.minimum(y, n)
                bad = ~((x == y) | (np.isnan(x) & np.isnan(y)))
                assert not bad.any(), f"{rule} {k}: first difference at bar {np.argmax(bad)} of {n}"
            print("look-ahead ok", rule, flush=True)


def planted_leak_fails():
    """The check must catch a rule that reads the next bar."""
    full, part = Data(BTC), Data(BTC, end=CUT)

    def leak(m):
        return bar_units(m, hold(np.r_[m.c[1:], m.c[-1]] > m.c, np.r_[m.c[1:], m.c[-1]] < m.c))
    a, b = _arrays(leak(full[60])), _arrays(leak(part[60]))
    n = part[60].n
    assert any((a[k][:n] != b[k][:n]).any() for k in b), "planted leak not caught"
    print("planted leak caught", flush=True)


# ── run ───────────────────────────────────────────────────────────────────

def evaluate(rule, sym, data):
    fn, tf = RULES[rule][:2]
    m = data[tf]
    sig = fn(m)
    base = simulate(m, sig)
    s = stats(base)
    if s["n"]:
        s["mean_r_cost2"] = float(simulate(m, sig, spread_mult=2.0, slip_mult=2.0)["r"].mean())
        base.to_pickle(OUT / "trades" / f"R3_{rule}_{sym}.pkl")
    return dict(rule=rule, sym=sym, **s)


@njit(cache=True)
def _hz_held(c, buy, start, cap):
    """_hz_turtle with its entry days given (for the random-entry control); same exit, same cap."""
    n = len(c)
    pos = np.zeros(n, np.int64)
    p = 0
    for i in range(start, n):
        if buy[i]:
            p = min(cap, p + 1)
        elif c[i] > c[i - 26: i].max() and p > 0:
            p -= 1
        pos[i] = p
    return pos


def hz_turtle_checks(sym="GBPJPY", draws=300):
    """Checks run after the result (2026-12-09), on the one pair that passed: its trades grouped into episodes (a new
    episode opens when every earlier unit is closed), and random entry days with the same exit."""
    from scipy.stats import ttest_1samp
    t = pd.read_pickle(OUT / "trades" / f"R3_HZ_TURTLE_{sym}.pkl").sort_values("e")
    ep, last, k = [], -1, -1
    for e, x in zip(t.e, t.x):
        k += e >= last
        ep.append(k)
        last = max(last, x)
    g = t.groupby(np.array(ep))["r"].sum()
    tt = ttest_1samp(g, 0.0, alternative="greater")
    print(f"{sym}: {len(t)} trades, {len(g)} episodes, episode t {tt.statistic:.2f} p {tt.pvalue:.5f}")
    m = Data(sym)["D"]
    c = dframe(m)["close"].to_numpy()
    real = np.r_[np.zeros(WARM, bool), [c[i] < c[i - 26: i].min() for i in range(WARM, len(c))]]
    run = lambda b: simulate(m, day_units(m, _hz_held(c, b, WARM, 3)))["r"].mean()  # noqa: E731
    rng, idx = np.random.default_rng(1), np.arange(WARM, len(c) - 1)
    rr = run(real)
    means = np.array([run(np.isin(np.arange(len(c)), rng.choice(idx, int(real.sum()), replace=False)))
                      for _ in range(draws)])
    print(f"{sym}: rule {rr:.3f} R, random entries {means.mean():.3f} R (95 % {np.quantile(means, 0.95):.3f}), "
          f"share >= rule {(means >= rr).mean():.3f}")


if __name__ == "__main__":
    if "--hz-check" in sys.argv:
        hz_turtle_checks()
        sys.exit(0)
    (OUT / "trades").mkdir(parents=True, exist_ok=True)
    self_check()
    planted_leak_fails()
    lookahead_check()
    if "--check" in sys.argv:
        sys.exit(0)
    rows = []
    for sym in SYMS:
        names = [r for r, v in RULES.items() if v[2] == "all" or sym == BTC]
        data = Data(sym)
        for rule in names:
            rows.append(evaluate(rule, sym, data))
            x = rows[-1]
            print(rule, sym, x.get("n"), round(x.get("mean_r", np.nan), 3), round(x.get("t", np.nan), 2), flush=True)
        json.dump(rows, open(OUT / "repos3_results.json", "w"), indent=1, default=float)
    v = verdicts(rows, {k: v[3] for k, v in RULES.items()})
    v.to_csv(OUT / "repos3_verdicts.csv", index=False)
    print(v[["rule", "sym", "n", "mean_r", "t", "p", "mean_a", "mean_b", "mean_r_cost2", "verdict"]].round(3).to_string())

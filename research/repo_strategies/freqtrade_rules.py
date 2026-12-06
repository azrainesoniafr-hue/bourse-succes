"""freqtrade-strategies on FTMO BTCUSD: 57 strategies with freqtrade's backtest rules and 1-minute detail.
Research only. Plan, readings and verdict criteria: PLAN_FREQTRADE.md (written before running).

Run (trading-env, from the repo root, without -I: it imports the prop_strategies engine):
    python research/repo_strategies/freqtrade_rules.py            # checks, then the 57 strategies, verdicts
    python research/repo_strategies/freqtrade_rules.py --check    # self-checks and the look-ahead check only
Candles are UTC (freqtrade's), built from FTMO M1 bars (server clock = New York + 7 h); trades are simulated on the
M1 bars with the research engine's costs. Nothing here touches the bot's strategies, paper or live.
"""
import json
import sys
import warnings
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
from numba import njit

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE.parent / "prop_strategies"))
sys.path.insert(0, str(HERE.parent / "social_strategies"))
sys.path.insert(0, str(HERE))
from engine import frame  # noqa: E402
from backtesting.engine import commission_per_lot  # noqa: E402  (engine.py puts backend/ on the path)
from repo_rules import _market  # noqa: E402
from social import stats  # noqa: E402
from vnpy_cta import verdicts  # noqa: E402

OUT = HERE / "results"
SYM = "BTCUSD"
FEE = 0.000325                      # freqtrade's fee a side in its own profit arithmetic (FTMO's BTC commission)
START = pd.Timestamp("2021-11-01")  # first entry, UTC
CUT = pd.Timestamp("2024-01-15")    # look-ahead check, UTC (a boundary of every timeframe used)
NAN = np.nan


# ── data ──────────────────────────────────────────────────────────────────

def load(end=None):
    """FTMO M1 bars: a Market on the server clock (costs, news block) and the same bars on the UTC clock."""
    df = pd.read_csv(ROOT / "backtest-data" / "m1" / f"{SYM}_M1.csv.gz")
    t = pd.DatetimeIndex(pd.to_datetime(df.pop("time"), format="%Y%m%d %H%M%S"))
    utc = (t - pd.Timedelta(hours=7)).tz_localize("America/New_York", ambiguous=np.ones(len(t), bool),
                                                   nonexistent="NaT")
    keep = ~utc.isna()
    utc = utc.tz_convert("UTC").tz_localize(None)
    if end is not None:
        keep &= np.asarray(utc < pd.Timestamp(end))
    df, t, utc = df[keep], t[keep], utc[keep]
    assert utc.is_monotonic_increasing and utc.is_unique
    df.index = t
    m = _market(SYM, df, "FT" if end is None else "FTcut")
    assert m.n == len(df)
    u = df.set_axis(utc).astype(float)
    tm = utc.values.astype("datetime64[m]").astype(np.int64)
    return SimpleNamespace(m=m, u=u, tm=tm, blk=m.news_block(), cache={}, sig={})


def candles(d, tf):
    """UTC candles of tf minutes from the M1 bars, and each M1 bar's candle row. A candle with no bar does not exist."""
    if tf not in d.cache:
        k = d.tm // tf * tf
        new = np.r_[True, k[1:] != k[:-1]]
        st = np.flatnonzero(new)
        u = d.u
        c = pd.DataFrame({"date": k[st].astype("datetime64[m]").astype("datetime64[ns]"),
                          "open": u["open"].values[st], "high": np.maximum.reduceat(u["high"].values, st),
                          "low": np.minimum.reduceat(u["low"].values, st),
                          "close": u["close"].values[np.r_[st[1:], len(k)] - 1],
                          "volume": np.add.reduceat(u["volume"].values, st)})
        d.cache[tf] = (c, np.cumsum(new) - 1)
    return d.cache[tf]


# ── TA-Lib, reimplemented (default compatibility, no unstable period) ───────

@njit(cache=True)
def _zero(x):
    return -1e-8 < x < 1e-8


@njit(cache=True)
def _sma(x, n):
    m = len(x)
    out = np.full(m, NAN)
    if m < n:
        return out
    tot = 0.0
    for i in range(n - 1):
        tot += x[i]
    for i in range(n - 1, m):
        tot += x[i]
        out[i] = tot / n
        tot -= x[i - n + 1]
    return out


@njit(cache=True)
def _ema(x, n, k):
    m = len(x)
    out = np.full(m, NAN)
    if m < n:
        return out
    s = 0.0
    for i in range(n):
        s += x[i]
    p = s / n
    out[n - 1] = p
    for i in range(n, m):
        p = (x[i] - p) * k + p
        out[i] = p
    return out


@njit(cache=True)
def _rsi(x, n, cmo):
    m = len(x)
    out = np.full(m, NAN)
    if m <= n:
        return out
    g = 0.0
    lo = 0.0
    prev = x[0]
    for i in range(n):                      # TA-Lib's first period starts with a zero change
        dd = x[i] - prev
        prev = x[i]
        if dd < 0:
            lo -= dd
        else:
            g += dd
    g /= n
    lo /= n
    for i in range(n, m):
        dd = x[i] - prev
        prev = x[i]
        lo *= n - 1
        g *= n - 1
        if dd < 0:
            lo -= dd
        else:
            g += dd
        lo /= n
        g /= n
        s = g + lo
        if _zero(s):
            out[i] = 0.0
        elif cmo:
            out[i] = 100.0 * ((g - lo) / s)
        else:
            out[i] = 100.0 * (g / s)
    return out


@njit(cache=True)
def _trv(th, tl, yc):
    r = th - tl
    a = abs(yc - th)
    if a > r:
        r = a
    b = abs(yc - tl)
    if b > r:
        r = b
    return r


@njit(cache=True)
def _trange(h, l, c):
    out = np.full(len(h), NAN)
    for i in range(1, len(h)):
        out[i] = _trv(h[i], l[i], c[i - 1])
    return out


@njit(cache=True)
def _atr(h, l, c, n):
    m = len(h)
    out = np.full(m, NAN)
    if m <= n:
        return out
    tr = _trange(h, l, c)
    s = 0.0
    for i in range(1, n + 1):
        s += tr[i]
    a = s / n
    out[n] = a
    for i in range(n + 1, m):
        a *= n - 1
        a += tr[i]
        a /= n
        out[i] = a
    return out


@njit(cache=True)
def _di(h, l, c, n, plus):
    m = len(h)
    out = np.full(m, NAN)
    if m <= n:
        return out
    dm = 0.0
    tr = 0.0
    ph, pl, pc = h[0], l[0], c[0]
    for t in range(1, n):
        dp = h[t] - ph
        ph = h[t]
        dn = pl - l[t]
        pl = l[t]
        if plus:
            if dp > 0 and dp > dn:
                dm += dp
        elif dn > 0 and dp < dn:
            dm += dn
        tr += _trv(ph, pl, pc)
        pc = c[t]
    for t in range(n, m):
        dp = h[t] - ph
        ph = h[t]
        dn = pl - l[t]
        pl = l[t]
        if plus:
            dm = dm - dm / n + dp if (dp > 0 and dp > dn) else dm - dm / n
        else:
            dm = dm - dm / n + dn if (dn > 0 and dp < dn) else dm - dm / n
        tr = tr - tr / n + _trv(ph, pl, pc)
        pc = c[t]
        out[t] = 0.0 if _zero(tr) else 100.0 * (dm / tr)
    return out


@njit(cache=True)
def _adx(h, l, c, n):
    m = len(h)
    out = np.full(m, NAN)
    if m <= 2 * n - 1:
        return out
    pdm = 0.0
    mdm = 0.0
    tr = 0.0
    ph, pl, pc = h[0], l[0], c[0]
    sdx = 0.0
    adx = 0.0
    for t in range(1, m):
        dp = h[t] - ph
        ph = h[t]
        dn = pl - l[t]
        pl = l[t]
        if t >= n:
            mdm -= mdm / n
            pdm -= pdm / n
        if dn > 0 and dp < dn:
            mdm += dn
        elif dp > 0 and dp > dn:
            pdm += dp
        if t >= n:
            tr = tr - tr / n + _trv(ph, pl, pc)
        else:
            tr += _trv(ph, pl, pc)
        pc = c[t]
        if t < n:
            continue
        if not _zero(tr):
            mi = 100.0 * (mdm / tr)
            pi = 100.0 * (pdm / tr)
            s = mi + pi
            if not _zero(s):
                dx = 100.0 * (abs(mi - pi) / s)
                if t < 2 * n:
                    sdx += dx
                else:
                    adx = ((adx * (n - 1)) + dx) / n
        if t == 2 * n - 1:
            adx = sdx / n
        if t >= 2 * n - 1:
            out[t] = adx
    return out


@njit(cache=True)
def _macd(x, fast, slow, sig):
    if slow < fast:
        fast, slow = slow, fast
    m = len(x)
    mac, sg, hi = np.full(m, NAN), np.full(m, NAN), np.full(m, NAN)
    st = slow - 1
    i0 = st + sig - 1
    if m <= i0:
        return mac, sg, hi
    k1, k2, k3 = 2.0 / (slow + 1), 2.0 / (fast + 1), 2.0 / (sig + 1)
    s = 0.0
    for i in range(slow):
        s += x[i]
    es = s / slow
    s = 0.0
    for i in range(st - fast + 1, st + 1):
        s += x[i]
    ef = s / fast
    raw = np.empty(m - st)
    raw[0] = ef - es
    for i in range(st + 1, m):
        es = ((x[i] - es) * k1) + es
        ef = ((x[i] - ef) * k2) + ef
        raw[i - st] = ef - es
    s = 0.0
    for i in range(sig):
        s += raw[i]
    e9 = s / sig
    mac[i0], sg[i0], hi[i0] = raw[sig - 1], e9, raw[sig - 1] - e9
    for i in range(i0 + 1, m):
        r = raw[i - st]
        e9 = ((r - e9) * k3) + e9
        mac[i], sg[i], hi[i] = r, e9, r - e9
    return mac, sg, hi


@njit(cache=True)
def _cci(h, l, c, n):
    m = len(h)
    out = np.full(m, NAN)
    tp = (h + l + c) / 3.0
    for i in range(n - 1, m):
        s = 0.0
        for j in range(i - n + 1, i + 1):
            s += tp[j]
        av = s / n
        md = 0.0
        for j in range(i - n + 1, i + 1):
            md += abs(tp[j] - av)
        dd = tp[i] - av
        out[i] = dd / (0.015 * (md / n)) if (dd != 0.0 and md != 0.0) else 0.0
    return out


@njit(cache=True)
def _mfi(h, l, c, v, n):
    m = len(h)
    out = np.full(m, NAN)
    if m <= n:
        return out
    pos = np.zeros(m)
    neg = np.zeros(m)
    prev = (h[0] + l[0] + c[0]) / 3.0
    for i in range(1, m):
        tp = (h[i] + l[i] + c[i]) / 3.0
        dd = tp - prev
        prev = tp
        f = tp * v[i]
        if dd < 0:
            neg[i] = f
        elif dd > 0:
            pos[i] = f
    ps = 0.0
    ns = 0.0
    for i in range(1, n + 1):
        ps += pos[i]
        ns += neg[i]
    for i in range(n, m):
        if i > n:
            ps += pos[i] - pos[i - n]
            ns += neg[i] - neg[i - n]
        s = ps + ns
        out[i] = 0.0 if s < 1.0 else 100.0 * (ps / s)
    return out


@njit(cache=True)
def _mom(x, n):
    out = np.full(len(x), NAN)
    for i in range(n, len(x)):
        out[i] = x[i] - x[i - n]
    return out


@njit(cache=True)
def _fastk(h, l, c, k):
    m = len(h)
    out = np.full(m, NAN)
    for i in range(k - 1, m):
        hh = h[i]
        ll = l[i]
        for j in range(i - k + 1, i):
            if h[j] > hh:
                hh = h[j]
            if l[j] < ll:
                ll = l[j]
        diff = (hh - ll) / 100.0
        out[i] = (c[i] - ll) / diff if diff != 0.0 else 0.0
    return out


@njit(cache=True)
def _stochf(h, l, c, fk, fd):
    m = len(h)
    kk = _fastk(h, l, c, fk)
    dd = np.full(m, NAN)
    if m >= fk:
        dd[fk - 1:] = _sma(kk[fk - 1:], fd)
    lb = fk - 1 + fd - 1
    kk[:min(lb, m)] = NAN
    dd[:min(lb, m)] = NAN
    return kk, dd


@njit(cache=True)
def _stoch(h, l, c, fk, sk, sd):
    m = len(h)
    kk = _fastk(h, l, c, fk)
    a = np.full(m, NAN)
    b = np.full(m, NAN)
    if m >= fk:
        a[fk - 1:] = _sma(kk[fk - 1:], sk)
    if m >= fk + sk - 1:
        b[fk + sk - 2:] = _sma(a[fk + sk - 2:], sd)
    lb = fk - 1 + sk - 1 + sd - 1
    a[:min(lb, m)] = NAN
    b[:min(lb, m)] = NAN
    return a, b


@njit(cache=True)
def _sar(h, l, acc, amax):
    m = len(h)
    out = np.full(m, NAN)
    if m < 2:
        return out
    if acc > amax:
        acc = amax
    af = acc
    dp = h[1] - h[0]
    dn = l[0] - l[1]
    is_long = not (dn > 0 and dp < dn)          # TA-Lib: short when MINUS_DM(1) of the first bar is positive
    if is_long:
        ep, sar = h[1], l[0]
    else:
        ep, sar = l[1], h[0]
    nl, nh = l[1], h[1]
    for t in range(1, m):
        pl, ph = nl, nh
        nl, nh = l[t], h[t]
        if is_long:
            if nl <= sar:
                is_long = False
                sar = ep
                if sar < ph:
                    sar = ph
                if sar < nh:
                    sar = nh
                out[t] = sar
                af = acc
                ep = nl
                sar = sar + af * (ep - sar)
                if sar < ph:
                    sar = ph
                if sar < nh:
                    sar = nh
            else:
                out[t] = sar
                if nh > ep:
                    ep = nh
                    af += acc
                    if af > amax:
                        af = amax
                sar = sar + af * (ep - sar)
                if sar > pl:
                    sar = pl
                if sar > nl:
                    sar = nl
        else:
            if nh >= sar:
                is_long = True
                sar = ep
                if sar > pl:
                    sar = pl
                if sar > nl:
                    sar = nl
                out[t] = sar
                af = acc
                ep = nh
                sar = sar + af * (ep - sar)
                if sar > pl:
                    sar = pl
                if sar > nl:
                    sar = nl
            else:
                out[t] = sar
                if nl < ep:
                    ep = nl
                    af += acc
                    if af > amax:
                        af = amax
                sar = sar + af * (ep - sar)
                if sar < ph:
                    sar = ph
                if sar < nh:
                    sar = nh
    return out


@njit(cache=True)
def _tema(x, n, k):
    m = len(x)
    out = np.full(m, NAN)
    lb = 3 * (n - 1)
    if m <= lb:
        return out
    e1 = _ema(x, n, k)
    e2 = np.full(m, NAN)
    e2[n - 1:] = _ema(e1[n - 1:], n, k)
    e3 = np.full(m, NAN)
    e3[2 * (n - 1):] = _ema(e2[2 * (n - 1):], n, k)
    for i in range(lb, m):
        out[i] = e3[i] + ((3.0 * e1[i]) - (3.0 * e2[i]))
    return out


@njit(cache=True)
def _obv(x, v):
    out = np.empty(len(x))
    o = v[0]
    p = x[0]
    for i in range(len(x)):
        if x[i] > p:
            o += v[i]
        elif x[i] < p:
            o -= v[i]
        out[i] = o
        p = x[i]
    return out


@njit(cache=True)
def _minmax(x, n, top):
    out = np.full(len(x), NAN)
    for i in range(n - 1, len(x)):
        b = x[i]
        for j in range(i - n + 1, i):
            if (x[j] > b) if top else (x[j] < b):
                b = x[j]
        out[i] = b
    return out


@njit(cache=True)
def _bbands(x, n, up, dn):
    m = len(x)
    mid = _sma(x, n)
    u = np.full(m, NAN)
    lo = np.full(m, NAN)
    if m < n:
        return u, mid, lo
    s2 = 0.0
    for i in range(n - 1):
        s2 += x[i] * x[i]
    for i in range(n - 1, m):
        s2 += x[i] * x[i]
        mv = s2 / n
        s2 -= x[i - n + 1] * x[i - n + 1]
        mv -= mid[i] * mid[i]
        sd = np.sqrt(mv) if mv >= 1e-8 else 0.0
        u[i] = mid[i] + sd * up
        lo[i] = mid[i] - sd * dn
    return u, mid, lo


@njit(cache=True)
def _hammer(o, h, l, c):
    """CDLHAMMER with TA-Lib's default candle settings (BodyShort 10 x1, ShadowLong 0 x1, ShadowVeryShort 10 x0.1,
    Near 5 x0.2 on the previous candle)."""
    m = len(o)
    out = np.full(m, NAN)
    st = 11
    if m <= st:
        return out
    bsum = 0.0
    vsum = 0.0
    nsum = 0.0
    for i in range(st - 10, st):
        bsum += abs(c[i] - o[i])
        vsum += h[i] - l[i]
    for i in range(st - 6, st - 1):
        nsum += h[i] - l[i]
    bt, vt, nt = st - 10, st - 10, st - 6
    for i in range(st, m):
        rb = abs(c[i] - o[i])
        lo_sh = min(c[i], o[i]) - l[i]
        up_sh = h[i] - max(c[i], o[i])
        if (rb < 1.0 * (bsum / 10.0) and lo_sh > 1.0 * rb and up_sh < 0.1 * (vsum / 10.0)
                and min(c[i], o[i]) <= l[i - 1] + 0.2 * (nsum / 5.0)):
            out[i] = 100.0
        else:
            out[i] = 0.0
        bsum += rb - abs(c[bt] - o[bt])
        vsum += (h[i] - l[i]) - (h[vt] - l[vt])
        nsum += (h[i - 1] - l[i - 1]) - (h[nt] - l[nt])
        bt += 1
        vt += 1
        nt += 1
    return out


@njit(cache=True)
def _highwave(o, h, l, c):
    """CDLHIGHWAVE: body below the BodyShort average (10), both shadows above 2 x body; colour x 100."""
    m = len(o)
    out = np.full(m, NAN)
    st = 10
    if m <= st:
        return out
    bsum = 0.0
    for i in range(0, st):
        bsum += abs(c[i] - o[i])
    bt = 0
    for i in range(st, m):
        rb = abs(c[i] - o[i])
        if (rb < 1.0 * (bsum / 10.0) and h[i] - max(c[i], o[i]) > 2.0 * rb
                and min(c[i], o[i]) - l[i] > 2.0 * rb):
            out[i] = 100.0 if c[i] >= o[i] else -100.0
        else:
            out[i] = 0.0
        bsum += rb - abs(c[bt] - o[bt])
        bt += 1
    return out


def _wrap(core, ins, *par):
    """TA-Lib's Python wrapper: leading NaN (in any input) skipped, outputs NaN there; Series in, Series out."""
    a = [np.ascontiguousarray(np.asarray(x, dtype=float)) for x in ins]
    ok = np.ones(len(a[0]), bool)
    for x in a:
        ok &= ~np.isnan(x)
    b = int(np.argmax(ok)) if ok.any() else len(ok)
    res = core(*[x[b:] for x in a], *par)
    res = res if isinstance(res, tuple) else (res,)
    outs = []
    for r in res:
        full = np.full(len(a[0]), NAN)
        full[b:] = r
        outs.append(pd.Series(full, index=ins[0].index) if isinstance(ins[0], pd.Series) else full)
    return outs[0] if len(outs) == 1 else outs


def SMA(x, n=30): return _wrap(_sma, [x], n)
def EMA(x, n=30): return _wrap(_ema, [x], n, 2.0 / (n + 1))
def RSI(x, n=14): return _wrap(_rsi, [x], n, False)
def CMO(x, n=14): return _wrap(_rsi, [x], n, True)
def MOM(x, n=10): return _wrap(_mom, [x], n)
def TEMA(x, n=30): return _wrap(_tema, [x], n, 2.0 / (n + 1))
def MIN(x, n=30): return _wrap(_minmax, [x], n, False)
def MAX(x, n=30): return _wrap(_minmax, [x], n, True)
def OBV(x, v): return _wrap(_obv, [x, v])
def MACD(x, f=12, s=26, g=9): return _wrap(_macd, [x], f, s, g)
def BBANDS(x, n=5, up=2.0, dn=2.0): return _wrap(_bbands, [x], n, up, dn)
def TRANGE(c): return _wrap(_trange, [c["high"], c["low"], c["close"]])
def ATR(c, n=14): return _wrap(_atr, [c["high"], c["low"], c["close"]], n)
def ADX(c, n=14): return _wrap(_adx, [c["high"], c["low"], c["close"]], n)
def PLUS_DI(c, n=14): return _wrap(_di, [c["high"], c["low"], c["close"]], n, True)
def MINUS_DI(c, n=14): return _wrap(_di, [c["high"], c["low"], c["close"]], n, False)
def CCI(c, n=14): return _wrap(_cci, [c["high"], c["low"], c["close"]], n)
def MFI(c, n=14): return _wrap(_mfi, [c["high"], c["low"], c["close"], c["volume"]], n)
def STOCHF(c, fk=5, fd=3): return _wrap(_stochf, [c["high"], c["low"], c["close"]], fk, fd)
def STOCH(c, fk=5, sk=3, sd=3): return _wrap(_stoch, [c["high"], c["low"], c["close"]], fk, sk, sd)
def SAR(c, acc=0.02, mx=0.2): return _wrap(_sar, [c["high"], c["low"]], acc, mx)
def CDLHAMMER(c): return _wrap(_hammer, [c["open"], c["high"], c["low"], c["close"]])
def CDLHIGHWAVE(c): return _wrap(_highwave, [c["open"], c["high"], c["low"], c["close"]])


# ── qtpylib, technical and freqtrade helpers (as their source codes them) ───

def crossed_above(a, b):
    b = b if isinstance(b, pd.Series) else pd.Series(b, index=a.index)
    return (a > b) & (a.shift(1) <= b.shift(1))


def crossed_below(a, b):
    b = b if isinstance(b, pd.Series) else pd.Series(b, index=a.index)
    return (a < b) & (a.shift(1) >= b.shift(1))


def bollinger(x, window=20, stds=2):
    """qtpylib.bollinger_bands: rolling mean and std (ddof 1), min_periods=1. Returns upper, mid, lower."""
    ma = x.rolling(window=window, min_periods=1).mean()
    sd = x.rolling(window=window, min_periods=1).std()
    return ma + sd * stds, ma, ma - sd * stds


def typical(c):
    return (c["high"] + c["low"] + c["close"]) / 3


@njit(cache=True)
def _ha_open(o, c, hc):
    out = np.empty(len(o))
    out[0] = (o[0] + c[0]) / 2
    for i in range(1, len(o)):
        out[i] = (out[i - 1] + hc[i - 1]) / 2
    return out


def heikinashi(c):
    hc = (c["open"] + c["high"] + c["low"] + c["close"]) / 4
    return pd.Series(_ha_open(c["open"].values, c["close"].values, hc.values), index=c.index), hc


def awesome(c):
    mp = (c["high"] + c["low"]) / 2
    return mp.rolling(5).mean() - mp.rolling(34).mean()


def resample_to_interval(df, interval):
    x = df.copy()
    x = x.set_index(pd.DatetimeIndex(x["date"]))
    agg = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    return x.resample(f"{interval}min", label="left").agg(agg).dropna().reset_index()


def _interval(df):
    return int((df["date"] - df["date"].shift()).min().total_seconds() // 60)


def resampled_merge(original, resampled, fill_na=True):
    oi, ri = _interval(original), _interval(resampled)
    assert oi < ri
    resampled = resampled.copy()
    resampled["date_merge"] = resampled["date"] + pd.to_timedelta(ri, "m") - pd.to_timedelta(oi, "m")
    resampled.columns = [f"resample_{ri}_{col}" for col in resampled.columns]
    df = pd.merge(original, resampled, how="left", left_on="date", right_on=f"resample_{ri}_date_merge")
    df = df.drop(f"resample_{ri}_date_merge", axis=1)
    return df.ffill() if fill_na else df


LABEL = {1: "1m", 5: "5m", 15: "15m", 60: "1h", 240: "4h", 720: "12h", 1440: "1d"}


def merge_informative_pair(df, inf, tf, tf_inf):
    """freqtrade's merge_informative_pair (ffill): an informative candle is used once closed."""
    inf = inf.copy()
    if tf == tf_inf:
        inf["date_merge"] = inf["date"]
    else:
        inf["date_merge"] = inf["date"] + pd.to_timedelta(tf_inf, "m") - pd.to_timedelta(tf, "m")
    lab = LABEL[tf_inf]
    inf.columns = [f"{col}_{lab}" for col in inf.columns]
    df = pd.merge_ordered(df, inf, fill_method="ffill", left_on="date", right_on=f"date_merge_{lab}", how="left")
    return df.drop(f"date_merge_{lab}", axis=1)


def _b(x):
    return np.asarray(pd.Series(x).fillna(False), dtype=bool) if not isinstance(x, np.ndarray) else x.astype(bool)


def sig(el, xl=None, es=None, xs=None, cx=None):
    n = len(el)
    z = np.zeros(n, bool)
    return dict(el=_b(el), xl=z if xl is None else _b(xl), es=z if es is None else _b(es),
                xs=z if xs is None else _b(xs), cx=np.full(n, NAN) if cx is None else np.asarray(cx, float))


# ── the 57 strategies (populate_* as coded; parameters from buy_params / sell_params, else defaults) ──

def ADXMomentum(c, d):
    adx, pdi, mdi, mom = ADX(c, 14), PLUS_DI(c, 25), MINUS_DI(c, 25), MOM(c["close"], 14)
    return sig((adx > 25) & (mom > 0) & (pdi > 25) & (pdi > mdi), (adx > 25) & (mom < 0) & (mdi > 25) & (pdi < mdi))


def AdxSmas(c, d):
    adx, sh, lg = ADX(c, 14), SMA(c["close"], 3), SMA(c["close"], 6)
    return sig((adx > 25) & crossed_above(sh, lg), (adx < 25) & crossed_above(lg, sh))


def ASDTSRockwellTrading(c, d):
    mac, sg, _ = MACD(c["close"])
    return sig((mac > 0) & (mac > sg), mac < sg)


def AverageStrategy(c, d):
    e8, e21, v = EMA(c["close"], 8), EMA(c["close"], 21), c["volume"]
    return sig(crossed_above(e8, e21) & (v > 0), crossed_above(e21, e8) & (v > 0))


def AwesomeMacd(c, d):
    mac, _, _ = MACD(c["close"])
    ao = awesome(c)
    return sig((mac > 0) & (ao > 0) & (ao.shift() < 0), (mac < 0) & (ao < 0) & (ao.shift() > 0))


def BbandRsi(c, d):
    rsi = RSI(c["close"], 14)
    _, _, lo = bollinger(typical(c), 20, 2)
    return sig((rsi < 30) & (c["close"] < lo), rsi > 70)


def BinHV27(c, d):
    C = c["close"]
    nz = lambda x: pd.Series(np.nan_to_num(np.asarray(x, float)), index=c.index)  # noqa: E731
    rsi = nz(RSI(C, 5))
    emarsi = nz(EMA(rsi, 5))
    adx = nz(ADX(c, 14))
    minusdi = nz(MINUS_DI(c, 14))
    minusdiema = nz(EMA(minusdi, 25))
    plusdi = nz(PLUS_DI(c, 14))
    lowsma, highsma = nz(EMA(C, 60)), nz(EMA(C, 120))
    fastsma, slowsma = nz(SMA(C, 120)), nz(SMA(C, 240))
    bigup = fastsma.gt(slowsma) & ((fastsma - slowsma) > C / 300)
    bigdown = ~bigup
    trend = fastsma - slowsma
    pct = trend.gt(trend.shift())
    pctc = pct & trend.shift().gt(trend.shift(2))
    cup = slowsma.gt(slowsma.shift()) & slowsma.shift().gt(slowsma.shift(2))
    delta = fastsma - fastsma.shift()
    slowing = delta.lt(delta.shift())
    el = (slowsma.gt(0) & C.lt(highsma) & C.lt(lowsma) & minusdi.gt(minusdiema) & rsi.ge(rsi.shift())
          & ((~pct & ~cup & adx.gt(25) & bigdown & emarsi.le(20)) | (~pct & cup & adx.gt(30) & bigdown & emarsi.le(20))
             | (~cup & adx.gt(35) & bigup & emarsi.le(20)) | (cup & adx.gt(30) & bigup & emarsi.le(25))))
    xl = ((~pctc & ~cup & (C.gt(lowsma) | C.gt(highsma)) & highsma.gt(0) & bigdown)
          | (~pctc & ~cup & C.gt(highsma) & highsma.gt(0) & (emarsi.ge(75) | C.gt(slowsma)) & bigdown)
          | (~pctc & C.gt(highsma) & highsma.gt(0) & adx.gt(30) & emarsi.ge(80) & bigup)
          | (pctc & ~cup & slowing & emarsi.ge(75) & slowsma.gt(0))
          | (pctc & minusdi.lt(plusdi) & C.gt(lowsma) & slowsma.gt(0)))
    return sig(el, xl)


def BinHV45(c, d):
    C = c["close"]
    _, mid, lower = bollinger(C, 40, 2)
    bbdelta = (mid - lower).abs()
    closedelta = (C - C.shift()).abs()
    tail = (C - c["low"]).abs()
    el = (lower.shift().gt(0) & bbdelta.gt(C * 7 / 1000) & closedelta.gt(C * 17 / 1000)
          & tail.lt(bbdelta * 25 / 1000) & C.lt(lower.shift()) & C.le(C.shift()))
    return sig(el)


def CCIStrategy(c, d):
    r = resample_to_interval(c, 5)
    r["sma"], r["medium"] = SMA(r["close"], 100), SMA(r["close"], 50)
    r["short"], r["long"] = SMA(r["close"], 25), SMA(r["close"], 200)
    r = r.drop(columns=["open", "high", "low", "close", "volume"])
    df = resampled_merge(c, r, fill_na=True)
    cci1, cci2, mfi = CCI(df, 170), CCI(df, 34), MFI(df, 14)
    mfv = (((df["close"] - df["low"]) - (df["high"] - df["close"])) / (df["high"] - df["low"])).fillna(0.0)
    mfv *= df["volume"]
    cmf = mfv.rolling(20).sum() / df["volume"].rolling(20).sum()
    el = ((cci1 < -100) & (cci2 < -100) & (cmf < -0.1) & (mfi < 25) & (df["resample_5_medium"] > df["resample_5_short"])
          & (df["resample_5_long"] < df["close"]))
    xl = ((cci1 > 100) & (cci2 > 100) & (cmf > 0.3) & (df["resample_5_sma"] < df["resample_5_medium"])
          & (df["resample_5_medium"] < df["resample_5_short"]))
    return sig(el, xl)


def CMCWinner(c, d):
    cci, mfi, cmo = CCI(c, 14), MFI(c, 14), CMO(c["close"], 14)
    return sig((cci.shift(1) < -100) & (mfi.shift(1) < 20) & (cmo.shift(1) < -50),
               (cci.shift(1) > 100) & (mfi.shift(1) > 80) & (cmo.shift(1) > 50))


def ClucMay72018(c, d):
    C, v = c["close"], c["volume"]
    _, mid, lo = bollinger(typical(c), 20, 2)
    ema = EMA(C, 50)
    return sig((C < ema) & (C < 0.985 * lo) & (v < (v.rolling(window=30).mean().shift(1) * 20)), C > mid)


def CofiBitStrategy(c, d):
    fk, fd = STOCHF(c, 5, 3)
    eh, el_ = EMA(c["high"], 5), EMA(c["low"], 5)
    adx = ADX(c, 14)
    o = c["open"]
    el = (o < el_) & crossed_above(fk, fd) & (fk < 25) & (fd < 25) & (adx > 25)
    xl = (o >= eh) | (crossed_above(fk, 75) | crossed_above(fd, 75))
    return sig(el, xl)


def CombinedBinHAndCluc(c, d):
    C, v = c["close"], c["volume"]
    mid = np.nan_to_num(C.rolling(window=40).mean())
    lower = pd.Series(np.nan_to_num(C.rolling(window=40).mean() - C.rolling(window=40).std() * 2), index=c.index)
    bbdelta = (mid - lower).abs()
    closedelta = (C - C.shift()).abs()
    tail = (C - c["low"]).abs()
    _, bmid, blo = bollinger(typical(c), 20, 2)
    ema_slow = EMA(C, 50)
    vms = v.rolling(window=30).mean()
    el = ((lower.shift().gt(0) & bbdelta.gt(C * 0.008) & closedelta.gt(C * 0.0175) & tail.lt(bbdelta * 0.25)
           & C.lt(lower.shift()) & C.le(C.shift()))
          | ((C < ema_slow) & (C < 0.985 * blo) & (v < (vms.shift(1) * 20))))
    return sig(el, C > bmid)


def EMASkipPump(c, d):
    C, v = c["close"], c["volume"]
    e5, e12 = EMA(C, 5), EMA(C, 12)
    up, _, lo = bollinger(typical(c), 20, 2)
    mn, mx = MIN(C, 12), MAX(C, 12)
    el = (v < (v.rolling(window=30).mean().shift(1) * 20)) & (C < e5) & (C < e12) & (C == mn) & (C <= lo)
    xl = (C > e5) & (C > e12) & (C >= mx) & (C >= up)
    return sig(el, xl)


def Freqtrade_backtest_validation_freqtrade1(c, d):
    f, s = SMA(c["close"], 14), SMA(c["close"], 28)
    return sig(f > s, f < s)


def Low_BB(c, d):
    _, _, lo = bollinger(c["close"], 20, 2)
    return sig(c["close"] <= 0.98 * lo)                 # its exit is loc[(), ...]: no row


def MACDStrategy(c, d):
    mac, sg, _ = MACD(c["close"])
    cci, v = CCI(c, 14), c["volume"]
    return sig((mac > sg) & (cci <= -48) & (v > 0), (mac < sg) & (cci >= 687) & (v > 0))


def MACDStrategy_crossed(c, d):
    mac, sg, _ = MACD(c["close"])
    cci = CCI(c, 14)
    return sig(crossed_above(mac, sg) & (cci <= -50.0), crossed_below(mac, sg) & (cci >= 100.0))


def MultiRSI(c, d):
    df = c.copy()
    df["sma5"], df["sma200"] = SMA(df["close"], 5), SMA(df["close"], 200)
    ds, dl = resample_to_interval(df, 10), resample_to_interval(df, 40)
    ds["rsi"], dl["rsi"] = RSI(ds["close"], 14), RSI(dl["close"], 14)
    df = resampled_merge(df, ds)
    df = resampled_merge(df, dl)
    df["rsi"] = RSI(df["close"], 14)
    df = df.ffill()
    return sig((df["sma5"] >= df["sma200"]) & (df["rsi"] < (df["resample_40_rsi"] - 20)),
               (df["rsi"] > df["resample_10_rsi"]) & (df["rsi"] > df["resample_40_rsi"]))


def Quickie(c, d):
    C = c["close"]
    tema, sma200, adx = TEMA(C, 9), SMA(C, 200), ADX(c, 14)
    _, mid, _ = bollinger(C, 20, 2)
    return sig((adx > 30) & (tema < mid) & (tema > tema.shift(1)) & (sma200 > C),
               (adx > 70) & (tema > mid) & (tema < tema.shift(1)))


def ReinforcedAverageStrategy(c, d):
    df = c.copy()
    df["maShort"], df["maMedium"] = EMA(df["close"], 8), EMA(df["close"], 21)
    r = resample_to_interval(df, 240 * 12)
    r["sma"] = SMA(r["close"], 50)
    df = resampled_merge(df, r, fill_na=True)
    v = df["volume"]
    return sig(crossed_above(df["maShort"], df["maMedium"]) & (df["close"] > df["resample_2880_sma"]) & (v > 0),
               crossed_above(df["maMedium"], df["maShort"]) & (v > 0))


def ReinforcedQuickie(c, d):
    r = resample_to_interval(c, 60)
    r["sma"] = SMA(r["close"], 25)
    r = r.drop(columns=["open", "high", "low", "close", "volume"])
    df = resampled_merge(c, r, fill_na=True)
    C, o, v = df["close"], df["open"], df["volume"]
    e5, e12 = EMA(C, 5), EMA(C, 12)
    mn, mx = MIN(C, 12), MAX(C, 12)
    cci, mfi, rsi = CCI(df, 14), MFI(df, 14), RSI(C, 7)
    avg = (C + o + df["high"] + df["low"]) / 4
    up, mid, lo = bollinger(C, 20, 2)                  # the close bands overwrite the typical-price ones
    rs = df["resample_60_sma"]
    el = ((((C < e5) & (C < e12) & (C == mn) & (C <= lo))
           | ((avg.shift(5) > avg.shift(4)) & (avg.shift(4) > avg.shift(3)) & (avg.shift(3) > avg.shift(2))
              & (avg.shift(2) > avg.shift(1)) & (avg.shift(1) < avg.shift(0)) & (df["low"].shift(1) < mid)
              & (cci.shift(1) < -100) & (rsi.shift(1) < 30) & (mfi.shift(1) < 30)))
          & ((v < (v.rolling(window=30).mean().shift(1) * 20)) & (rs < C) & (rs.shift(1) < rs)))
    green = reduce_and([o.shift(k) < C.shift(k) for k in range(8)])
    xl = ((C > e5) & (C > e12) & (C >= mx) & (C >= up) & (mfi > 80)) | (green & (rsi > 70))
    return sig(el, xl)


def reduce_and(xs):
    out = xs[0]
    for x in xs[1:]:
        out = out & x
    return out


def ReinforcedSmoothScalp(c, d):
    r = resample_to_interval(c, 5)
    r["sma"] = SMA(r["close"], 50)
    df = resampled_merge(c, r, fill_na=True)
    C = df["close"]
    eh = EMA(df["high"], 5)
    fk, fd = STOCHF(df, 5, 3)
    adx, cci, mfi = ADX(df, 14), CCI(df, 20), MFI(df, 14)
    v = df["volume"]
    el = reduce_and([mfi < 22, fd < 30, adx > 32, crossed_above(fk, fd), df["resample_5_sma"] < C, v > 0])
    xl = reduce_and([df["open"] > eh, fd > 79, fk > 70, cci > 183, v > 0])
    return sig(el, xl)


def Scalp(c, d):
    eh, el_ = EMA(c["high"], 5), EMA(c["low"], 5)
    fk, fd = STOCHF(c, 5, 3)
    adx = ADX(c, 14)
    o = c["open"]
    el = (o < el_) & (adx > 30) & ((fk < 30) & (fd < 30) & crossed_above(fk, fd))
    xl = (o >= eh) | (crossed_above(fk, 70) | crossed_above(fd, 70))
    return sig(el, xl)


def Simple(c, d):
    C = c["close"]
    mac, sg, _ = MACD(C)
    rsi = RSI(C, 7)
    up, _, _ = bollinger(C, 12, 2)
    return sig((mac > 0) & (mac > sg) & (up > up.shift(1)) & (rsi > 70), rsi > 80)


def SmoothOperator(c, d):
    C, lo_ = c["close"], c["low"]
    cci, rsi, mfi = CCI(c, 20), RSI(C, 14), MFI(c, 14)
    mfs, ccs, rss = EMA(mfi, 11), EMA(cci, 11), EMA(rsi, 11)
    _, mid, _ = bollinger(C, 20, 2)
    m = TEMA((rss * 1.125 + mfs * 1.125 + ccs) / 3, 21)
    avg = (C + c["open"] + c["high"] + lo_) / 4
    el = ((((avg.shift(5) > avg.shift(4)) & (avg.shift(4) > avg.shift(3)) & (avg.shift(3) > avg.shift(2))
            & (avg.shift(2) > avg.shift(1)) & (avg.shift(1) < avg.shift(0)) & (lo_.shift(1) < mid)
            & (cci.shift(1) < -100) & (rsi.shift(1) < 30))
           | ((lo_ < mid) & (cci < -200) & (rsi < 30) & (mfi < 30))
           | ((mfi < 10) & (cci < -150) & (rsi < mfi)))
          & (C > C.shift()))
    eight_green = reduce_and([c["open"].shift(k) < C.shift(k) for k in range(9)])
    xl = (((m > 100) & (m.shift(1) > m) & (m.shift(2) < m.shift(1)) & (m.shift(3) < m.shift(2)))
          | eight_green | ((cci > 200) & (rsi > 70)))
    return sig(el, xl)


def SmoothScalp(c, d):
    eh, el_ = EMA(c["high"], 5), EMA(c["low"], 5)
    fk, fd = STOCHF(c, 5, 3)
    adx, mfi = ADX(c, 14), MFI(c, 14)
    cci = CCI(c, 14)                                    # its last line overwrites CCI(20) with CCI(14)
    o = c["open"]
    el = ((o < el_) & (adx > 30) & (mfi < 30) & ((fk < 30) & (fd < 30) & crossed_above(fk, fd)) & (cci < -150))
    xl = (((o >= eh) | (crossed_above(fk, 70) | crossed_above(fd, 70))) & (cci > 150))
    return sig(el, xl)


@njit(cache=True)
def _td(low, high, sb, ss):
    """TDSequentialStrategy's row loop. The `row` it reads is the frame before the loop's writes, so at 9 the
    value is the previous row's."""
    n = len(low)
    xl = np.zeros(n, np.bool_)
    xh = np.zeros(n, np.bool_)
    for i in range(n):
        b = sb[i]
        if b == 8:
            xl[i] = low[i] < low[i - 2] or low[i] < low[i - 1]
        if b > 8:
            xl[i] = low[i] < low[i - 3 - (b - 9)] or low[i] < low[i - 2 - (b - 9)]
            if b == 9:
                xl[i] = xl[i - 1]
        s = ss[i]
        if s == 8:
            xh[i] = high[i] > high[i - 2] or high[i] > high[i - 1]
        if s > 8:
            xh[i] = high[i] > high[i - 3 - (s - 9)] or high[i] > high[i - 2 - (s - 9)]
            if s == 9:
                xh[i] = xh[i - 1]
    return xl, xh


def TDSequentialStrategy(c, d):
    C = c["close"]

    def seq(x):
        return x * (x.groupby((x != x.shift()).cumsum()).cumcount() + 1)
    sb, ss = seq(C < C.shift(4)), seq(C > C.shift(4))
    xlow, xhigh = _td(c["low"].values, c["high"].values, sb.values.astype(np.int64), ss.values.astype(np.int64))
    return sig(xlow & (sb.values > 8), xhigh | (ss.values > 8))


def TechnicalExampleStrategy(c, d):
    mfm = ((c["close"] - c["low"]) - (c["high"] - c["close"])) / (c["high"] - c["low"])
    cmf = (mfm * c["volume"]).rolling(21).sum() / c["volume"].rolling(21).sum()
    return sig(cmf < 0, cmf > 0)


def Bandtastic(c, d):
    mfi = MFI(c, 14)
    _, _, lo1 = bollinger(typical(c), 20, 1)
    up2, _, _ = bollinger(typical(c), 20, 2)
    C, v = c["close"], c["volume"]
    return sig((C < lo1) & (v > 0), (mfi > 46) & (C > up2) & (v > 0))


def Diamond(c, d):
    return sig(crossed_above(c["high"].shift(7), c["volume"] * 0.942),
               crossed_below(c["high"].shift(10), c["low"] * 1.184))


def GodStra(c, d):
    from ta import add_all_ta_features
    from ta.utils import dropna
    df = dropna(c.copy())
    assert len(df) == len(c)
    with warnings.catch_warnings(), np.errstate(all="ignore"):
        warnings.simplefilter("ignore")
        df = add_all_ta_features(df, open="open", high="high", low="low", close="close", volume="volume", fillna=True)
    return sig(df["trend_ichimoku_base"] < 0.06295, pd.Series(np.isclose(df["trend_kst_diff"], 0.8779)))


def Heracles(c, d):
    import ta
    from ta.utils import dropna
    df = dropna(c.copy())
    assert len(df) == len(c)
    kcw = ta.volatility.keltner_channel_wband(df["high"], df["low"], df["close"], window=20, window_atr=10,
                                              fillna=False, original_version=True)
    dcp = ta.volatility.donchian_channel_pband(df["high"], df["low"], df["close"], window=10, offset=0, fillna=False)
    return sig(dcp.shift(15).div(kcw.shift(9)).between(0.16, 0.75))


def HourBasedStrategy(c, d):
    hour = c["date"].dt.hour
    return sig(hour.between(4, 24), hour.between(22, 21))


def InformativeSample(c, d):
    df = c.copy()
    df["ema20"], df["ema50"] = EMA(df["close"], 20), EMA(df["close"], 50)
    inf = candles(d, 15)[0].copy()
    inf["sma20"] = inf["close"].rolling(20).mean()
    df = merge_informative_pair(df, inf, 5, 15)
    return sig((df["ema20"] > df["ema50"]) & (df["close_15m"] > df["sma20_15m"]),
               (df["ema20"] < df["ema50"]) & (df["close_15m"] < df["sma20_15m"]))


def MultiMa(c, d):
    C = c["close"]
    t = {k: TEMA(C, k) for k in (15, 30, 45) + tuple(68 * j for j in range(1, 12))}
    el = (t[30] < t[15]) & (t[45] < t[30])
    xl = t[136] > t[68]
    for j in range(3, 12):
        xl = xl | (t[68 * j] > t[68 * (j - 1)])
    return sig(el, xl)


def PatternRecognition(c, d):
    return sig(CDLHIGHWAVE(c) == -100)                  # its exit is loc[(), ...]: no row


def PowerTower(c, d):
    C = c["close"]
    return sig((C.shift(0) > C.shift(2) ** 3.849) & (C.shift(1) > C.shift(3) ** 3.849) & (C.shift(2) > C.shift(4) ** 3.849),
               (C.shift(0) < C.shift(2) ** 3.798) | (C.shift(1) < C.shift(3) ** 3.798) | (C.shift(2) < C.shift(4) ** 3.798))


def _s001(c):
    C = c["close"]
    e20, e50, e100 = EMA(C, 20), EMA(C, 50), EMA(C, 100)
    ho, hc = heikinashi(c)
    return (crossed_above(e20, e50) & (hc > e20) & (ho < hc), crossed_above(e50, e100) & (hc < e20) & (ho > hc))


def Strategy001(c, d):
    return sig(*_s001(c))


def Strategy001_custom_exit(c, d):
    return sig(*_s001(c), cx=RSI(c["close"], 14))


def _fisher(rsi):
    r = 0.1 * (rsi - 50)
    return (np.exp(2 * r) - 1) / (np.exp(2 * r) + 1)


def Strategy002(c, d):
    C = c["close"]
    slowk, _ = STOCH(c, 5, 3, 3)
    rsi = RSI(C, 14)
    _, _, lo = bollinger(typical(c), 20, 2)
    sar, ham = SAR(c), CDLHAMMER(c)
    return sig((rsi < 30) & (slowk < 20) & (lo > C) & (ham == 100), (sar > C) & (_fisher(rsi) > 0.3))


def Strategy003(c, d):
    C = c["close"]
    mfi = MFI(c, 14)
    fk, fd = STOCHF(c, 5, 3)
    rsi = RSI(C, 14)
    fis = _fisher(rsi)
    e5, e10, e50, e100 = EMA(C, 5), EMA(C, 10), EMA(C, 50), EMA(C, 100)
    sar, sma = SAR(c), SMA(C, 40)
    el = ((rsi < 28) & (rsi > 0) & (C < sma) & (fis < -0.94) & (mfi < 16.0)
          & ((e50 > e100) | crossed_above(e5, e10)) & (fd > fk) & (fd > 0))
    return sig(el, (sar > C) & (fis > 0.3))


def Strategy004(c, d):
    C = c["close"]
    adx, slowadx, cci = ADX(c, 14), ADX(c, 35), CCI(c, 14)
    fk, fd = STOCHF(c, 5, 3)
    sfk, sfd = STOCHF(c, 50, 3)
    fkp, fdp, sfkp, sfdp = fk.shift(1), fd.shift(1), sfk.shift(1), sfd.shift(1)
    e5 = EMA(C, 5)
    mv = c["volume"].rolling(12).mean()
    el = (((adx > 50) | (slowadx > 26)) & (cci < -100) & ((fkp < 20) & (fdp < 20)) & ((sfkp < 30) & (sfdp < 30))
          & (fkp < fdp) & (fk > fd) & (mv > 0.75) & (C > 0.00000100))
    xl = (slowadx < 25) & ((fk > 70) | (fd > 70)) & (fkp < fdp) & (C > e5)
    return sig(el, xl)


def Strategy005(c, d):
    C, v = c["close"], c["volume"]
    mac, _, _ = MACD(C)
    mdi, rsi = MINUS_DI(c, 14), RSI(C, 14)
    norma = 50 * (_fisher(rsi) + 1)
    fk, fd = STOCHF(c, 5, 3)
    sma = SMA(C, 40)
    el = ((C > 0.00000200) & (v > v.rolling(150).mean() * 4) & (C < sma) & (fd > fk) & (rsi > 26) & (fd > 1)
          & (norma < 5))
    return sig(el, crossed_above(rsi, 74) & (mac < 0) & (mdi > 4))


@njit(cache=True)
def _st(h, l, c, atr, period, mult):
    """technical.indicators.supertrend: returns 1 for 'up', -1 for 'down', 0 for None."""
    n = len(c)
    bub = (h + l) / 2 + mult * atr
    blb = (h + l) / 2 - mult * atr
    fub = np.zeros(n)
    flb = np.zeros(n)
    for i in range(period, n):
        fub[i] = bub[i] if (bub[i] < fub[i - 1] or c[i - 1] > fub[i - 1]) else fub[i - 1]
        flb[i] = blb[i] if (blb[i] > flb[i - 1] or c[i - 1] < flb[i - 1]) else flb[i - 1]
    st = np.zeros(n)
    for i in range(period, n):
        if st[i - 1] == fub[i - 1]:
            st[i] = fub[i] if c[i] <= fub[i] else flb[i]
        elif st[i - 1] == flb[i - 1]:
            st[i] = flb[i] if c[i] >= flb[i] else fub[i]
    out = np.zeros(n, np.int64)
    for i in range(n):
        if st[i] > 0:
            out[i] = -1 if c[i] < st[i] else 1
    return out


def supertrend(c, period, mult):
    atr = pd.Series(TRANGE(c)).rolling(period).mean().to_numpy()
    return pd.Series(_st(c["high"].values, c["low"].values, c["close"].values, atr, period, float(mult)),
                     index=c.index)


def Supertrend(c, d):
    v = c["volume"]
    b = [supertrend(c, p, m) for m, p in ((4, 8), (7, 9), (1, 8))]
    s = [supertrend(c, p, m) for m, p in ((1, 16), (3, 18), (6, 18))]
    return sig((b[0] == 1) & (b[1] == 1) & (b[2] == 1) & (v > 0), (s[0] == -1) & (s[1] == -1) & (s[2] == -1) & (v > 0))


def SwingHighToSky(c, d):
    C = c["close"]
    return sig((CCI(c, 72) < -175) & (RSI(C, 36) < 90), (CCI(c, 66) > -106) & (RSI(C, 45) > 88))


def TrendRiderStrategy(c, d):
    df = c.copy()
    C, o, v = df["close"], df["open"], df["volume"]
    e9, e16, e50, e200 = EMA(C, 9), EMA(C, 16), EMA(C, 50), EMA(C, 200)
    rsi = RSI(C, 16)
    df["adx"], df["plus_di"], df["minus_di"] = ADX(df, 14), PLUS_DI(df, 14), MINUS_DI(df, 14)
    _, _, mh = MACD(C, 12, 26, 9)
    up, _, lo = BBANDS(C, 20, 2.0, 2.0)
    vr = v / (EMA(v, 20) + 1e-10)
    obv = OBV(C, v)
    obv_ema = EMA(obv, 20)
    is_bull = ((C > e200) & (e50 > e200)).astype(int)
    pullback = ((df["low"] <= e16 * 1.02) & (C > e16) & (C > o)).astype(int)
    bounce50 = ((df["low"] <= e50 * 1.01) & (C > e50) & (C > o)).astype(int)
    h4 = candles(d, 240)[0].copy()
    h4["ema_50"], h4["ema_200"] = EMA(h4["close"], 50), EMA(h4["close"], 200)
    h4["rsi_14"], h4["adx"] = RSI(h4["close"], 14), ADX(h4, 14)
    h4["is_bull"] = ((h4["close"] > h4["ema_200"]) & (h4["ema_50"] > h4["ema_200"])).astype(int)
    df = merge_informative_pair(df, h4[["date", "ema_50", "ema_200", "rsi_14", "adx", "is_bull"]], 60, 240)
    d1 = candles(d, 1440)[0].copy()
    d1["ema_200"] = EMA(d1["close"], 200)
    df = merge_informative_pair(df, d1[["date", "ema_200"]], 60, 1440)
    bt = c.copy()
    bt["btc_rsi"] = RSI(bt["close"], 14)
    df = merge_informative_pair(df, bt[["date", "btc_rsi"]], 60, 60)
    assert len(df) == len(c)
    adx, pdi, mdi, brsi = df["adx"], df["plus_di"], df["minus_di"], df["btc_rsi_1h"]
    fng = 50                                            # its constant stubs: fear-and-greed 50, funding 0
    fng_ok = (fng >= 25) & (fng <= 85)
    entries = [
        (is_bull == 1) & (pullback == 1) & (rsi > 30) & (rsi < 65) & (adx > 18) & (vr > 0.7) & (pdi > mdi)
        & (obv > obv_ema) & (v > 0) & (brsi > 35) & fng_ok & (rsi < 70) & (C > df["ema_200_1d"]),
        (is_bull == 1) & (bounce50 == 1) & (rsi > 30) & (rsi < 50) & (adx > 20) & (vr > 1.0) & (mh > mh.shift(1))
        & (v > 0) & (brsi > 35) & fng_ok & (rsi < 70),
        (C > e200) & (rsi.shift(1) < 35) & (rsi > 35) & (C > lo) & (C > o) & (vr > 0.8) & (obv > obv_ema) & (v > 0)
        & (brsi > 35) & fng_ok,
        ((e9 > e16) & (e9.shift(1) <= e16.shift(1))) & (rsi > 40) & (rsi < 75) & (C > e200) & (vr > 0.5) & (v > 0)
        & (brsi > 35) & fng_ok,
        (C <= lo * 1.005) & (C > o) & (rsi < 45) & (vr > 0.7) & (adx > 18) & (v > 0) & (brsi > 35) & fng_ok,
        ((mh > 0) & (mh.shift(1) <= 0)) & (C > e50) & (C > e200) & (rsi > 40) & (rsi < 60) & (adx > 15) & (vr > 0.8)
        & (v > 0) & (brsi > 35) & fng_ok,
    ]
    el = entries[0]
    for e in entries[1:]:
        el = el | e
    # confirm_trade_entry on the signal candle: confidence 1-10 against 5 (6 in a "Bear" regime)
    sc = np.where((rsi > 35) & (rsi < 60), 1.5, 0.0)
    sc += np.where(adx > 30, 2.5, np.where(adx > 18, 1.5, 0.0))
    sc += np.where(vr > 1.5, 2.5, np.where(vr > 1.0, 1.5, 0.0))
    sc += np.where(mh > 0, 1.5 + np.where(mh > mh.shift(1), 0.5, 0.0), 0.0)
    sc += np.where(obv > obv_ema, 1.5, 0.0)
    sc += np.where((brsi > 40) & (brsi < 70), 1.5, 0.0)
    sc += np.where((df["is_bull_4h"] == 1) & (df["adx_4h"] > 20), 1.5, 0.0)
    rng = np.where(up > lo, up - lo, 1.0)
    sc += np.where((lo > 0) & (C > 0) & ((C - lo) / rng < 0.35), 1.0, 0.0)
    sc += np.where(pdi - mdi > 10, 1.0, 0.0)
    sc += 1.0 + 1.0                                     # FNG 50 is "neutral", funding 0 is "healthy"
    num = np.clip(np.round(sc * 10 / 17.5), 1, 10)
    bear = ~(adx < 20) & ~((is_bull == 1) & (C > e200))
    el = el & (num >= np.where(bear, 6, 5))
    xl = (((rsi > 78) & (v > 0))
          | ((e9 < e16) & (e9.shift(1) >= e16.shift(1)) & (mh < 0) & (rsi > 50) & (v > 0))
          | ((C < e200 * 0.99) & (C.shift(1) >= e200.shift(1)) & (v > 0))
          | ((C < e200 * 0.995) & (rsi > 72) & (mh < mh.shift(1)) & (v > 0)))
    return sig(el, xl)


def UniversalMACD(c, d):
    u = (EMA(c["close"], 12) / EMA(c["close"], 26)) - 1
    return sig(u.between(-0.01416, -0.01176), u.between(-0.00707, -0.02323))


def hlhb(c, d):
    C, v = c["close"], c["volume"]
    rsi = RSI((C + c["open"]) / 2, 10)
    e5, e10, adx = EMA(C, 5), EMA(C, 10), ADX(c, 14)
    return sig(crossed_above(rsi, 50) & crossed_above(e5, e10) & (adx > 25) & (v > 0),
               crossed_below(rsi, 50) & crossed_below(e5, e10) & (adx > 25) & (v > 0))


def mabStra(c, d):
    C = c["close"]
    s7, s14, s28 = SMA(C, 7), SMA(C, 14), SMA(C, 28)
    lo_, hi_ = 0.29497, 2.25446
    el = (s7.div(s14) > lo_) & (s7.div(s14) < hi_) & (s14.div(s28) > lo_) & (s14.div(s28) < hi_)
    xl = (s14.div(s7) > 2.81436) & (s14.div(s7) < 1.54593) & (s28.div(s14) > 2.81436) & (s28.div(s14) < 1.54593)
    return sig(el, xl)


def FAdxSmaStrategy(c, d):
    adx, sh, lg = ADX(c, 14), SMA(c["close"], 12), SMA(c["close"], 48)
    x = adx < 30.0
    return sig((adx > 30.0) & crossed_above(sh, lg), x, (adx > 30.0) & crossed_below(sh, lg), x)


@njit(cache=True)
def _ott_var(close, cmo, alpha):
    var = np.zeros(len(close))
    for i in range(2, len(close)):
        var[i] = (alpha * cmo[i] * close[i]) + (1 - alpha * cmo[i]) * var[i - 1]
    return var


@njit(cache=True)
def _ott_stops(var, nl, ns):
    """FOttStrategy's two `for i in df["UD"]` loops of vectorised steps, run as coded (n passes, stopped early
    once a pass changes nothing, which leaves every later pass unchanged)."""
    n = len(var)
    L = np.zeros(n)
    S = np.full(n, 999999999999999999.0)
    for _ in range(n):
        L1 = L.copy()
        for i in range(1, n):
            if nl[i] > L[i - 1]:
                L1[i] = nl[i]
        L2 = L1.copy()
        for i in range(1, n):
            if L1[i - 1] > nl[i]:
                L2[i] = L1[i - 1]
        Ln = nl.copy()
        for i in range(1, n):
            if var[i] > L[i - 1]:
                Ln[i] = L2[i]
        S1 = S.copy()
        for i in range(1, n):
            if ns[i] < S[i - 1]:
                S1[i] = ns[i]
        S2 = S1.copy()
        for i in range(1, n):
            if S1[i - 1] < ns[i]:
                S2[i] = S1[i - 1]
        Sn = ns.copy()
        for i in range(1, n):
            if var[i] < S[i - 1]:
                Sn[i] = S2[i]
        same = True
        for i in range(n):
            if Ln[i] != L[i] or Sn[i] != S[i]:
                same = False
                break
        L, S = Ln, Sn
        if same:
            break
    return L, S


def FOttStrategy(c, d):
    C = c["close"]
    ud1 = pd.Series(np.where(C > C.shift(1), (C - C.shift()), 0), index=c.index)
    dd1 = pd.Series(np.where(C < C.shift(1), (C.shift() - C), 0), index=c.index)
    UD, DD = ud1.rolling(9).sum(), dd1.rolling(9).sum()
    cmo = ((UD - DD) / (UD + DD)).fillna(0).abs()
    var = _ott_var(C.values, cmo.values, 2 / (2 + 1))
    fark = var * 1.4 * 0.01
    L, S = _ott_stops(var, var - fark, var + fark)
    V, Ls, Ss = pd.Series(var), pd.Series(L).shift(1), pd.Series(S).shift(1)
    xlong = ((V.shift(1) > Ls) & (V < Ls)).values
    xshort = ((V.shift(1) < Ss) & (V > Ss)).values
    dr = np.empty(len(var))
    prev = 1.0
    for i in range(len(var)):                           # the dir loop's fixed point
        prev = 1.0 if xshort[i] else (-1.0 if xlong[i] else prev)
        dr[i] = prev
    mt = np.where(dr == 1, L, S)
    ott = pd.Series(np.where(var > mt, mt * (200 + 1.4) / 200, mt * (200 - 1.4) / 200)).shift(2)
    V.index = ott.index = c.index
    adx = ADX(c, 14)
    return sig(crossed_above(V, ott), adx > 60, crossed_below(V, ott), adx > 60)


def FReinforcedStrategy(c, d):
    df = c.copy()
    df["adx"], df["es"], df["el"] = ADX(df, 14), EMA(df["close"], 8), EMA(df["close"], 21)
    r = resample_to_interval(df, 60)
    r["sma"] = SMA(r["close"], 50)
    df = resampled_merge(df, r, fill_na=True)
    C, rs = df["close"], df["resample_60_sma"]
    x = df["adx"] < 30.0
    return sig((C > rs) & crossed_above(df["es"], df["el"]), x, (C < rs) & crossed_below(df["es"], df["el"]), x)


def FSampleStrategy(c, d):
    C, v = c["close"], c["volume"]
    rsi, tema = RSI(C, 14), TEMA(C, 9)
    _, mid, _ = bollinger(typical(c), 20, 2)
    lg = crossed_above(rsi, 30) & (tema <= mid) & (tema > tema.shift(1)) & (v > 0)
    sh = crossed_above(rsi, 70) & (tema > mid) & (tema < tema.shift(1)) & (v > 0)
    return sig(lg, sh, sh, lg)


def FSupertrendStrategy(c, d):
    v = c["volume"]
    b = [supertrend(c, p, m) for m, p in ((4, 8), (7, 9), (1, 8))]
    s = [supertrend(c, p, m) for m, p in ((1, 16), (3, 18), (6, 18))]
    return sig((b[0] == 1) & (b[1] == 1) & (b[2] == 1) & (v > 0), s[1] == -1,
               (s[0] == -1) & (s[1] == -1) & (s[2] == -1) & (v > 0), b[1] == 1)


def TrendFollowingStrategy(c, d):
    C = c["close"]
    obv = OBV(C, c["volume"])
    tr = C.ewm(span=20, adjust=False).mean()
    up = (C > tr) & (C.shift(1) <= tr.shift(1))
    dn = (C < tr) & (C.shift(1) >= tr.shift(1))
    return sig(up & (obv > obv.shift(1)), dn & (obv > obv.shift(1)), dn & (obv < obv.shift(1)),
               up & (obv < obv.shift(1)))


def VolatilitySystem(c, d):
    r = resample_to_interval(c, 180)
    r["atr"] = ATR(r, 14) * 2.0
    r["close_change"] = r["close"].diff()
    r["abs_close_change"] = r["close_change"].abs()
    df = resampled_merge(c, r, fill_na=True)
    atr, cc = df["resample_180_atr"], df["resample_180_close_change"]
    lg, sh = cc * 1 > atr.shift(1), cc * -1 > atr.shift(1)
    return sig(lg, sh, sh, lg)


def _cfg(fn, tf, roi, sl, ts=None, short=False, eps=False, ign=False, lev=1.0, cx=0, addon=False, prot=None):
    return SimpleNamespace(fn=fn, tf=tf, roi=roi, sl=sl, ts=ts, short=short, eps=eps, ign=ign, lev=lev, cx=cx,
                           addon=addon, prot=prot)


R4 = {0: 0.05, 20: 0.04, 30: 0.03, 60: 0.01}           # the Strategy00x / MACDStrategy ROI table
STRATS = {
    "ADXMomentum": _cfg(ADXMomentum, 60, {0: 0.01}, -0.25),
    "AdxSmas": _cfg(AdxSmas, 60, {0: 0.1}, -0.25),
    "ASDTSRockwellTrading": _cfg(ASDTSRockwellTrading, 5, R4, -0.3),
    "AverageStrategy": _cfg(AverageStrategy, 240, {0: 0.5}, -0.2),
    "AwesomeMacd": _cfg(AwesomeMacd, 60, {0: 0.1}, -0.25),
    "BbandRsi": _cfg(BbandRsi, 60, {0: 0.1}, -0.25),
    "BinHV27": _cfg(BinHV27, 5, {0: 1.0}, -0.50),
    "BinHV45": _cfg(BinHV45, 1, {0: 0.0125}, -0.05),
    "CCIStrategy": _cfg(CCIStrategy, 1, {0: 0.1}, -0.02),
    "CMCWinner": _cfg(CMCWinner, 15, {0: 0.05, 20: 0.03, 30: 0.02, 40: 0.0}, -0.05),
    "ClucMay72018": _cfg(ClucMay72018, 5, {0: 0.01}, -0.05),
    "CofiBitStrategy": _cfg(CofiBitStrategy, 5, {0: 0.10, 20: 0.07, 30: 0.06, 40: 0.05}, -0.25),
    "CombinedBinHAndCluc": _cfg(CombinedBinHAndCluc, 5, {0: 0.05}, -0.05, eps=True),
    "EMASkipPump": _cfg(EMASkipPump, 5, {0: 0.1}, -0.05),
    "Freqtrade_backtest_validation_freqtrade1": _cfg(Freqtrade_backtest_validation_freqtrade1, 60,
                                                     {0: 2.04, 20: 2.02, 30: 2.01, 40: 2.0}, -0.90),
    "Low_BB": _cfg(Low_BB, 1, {0: 0.9, 1: 0.05, 10: 0.04, 15: 0.5}, -0.015),
    "MACDStrategy": _cfg(MACDStrategy, 5, R4, -0.3),
    "MACDStrategy_crossed": _cfg(MACDStrategy_crossed, 5, R4, -0.3),
    "MultiRSI": _cfg(MultiRSI, 5, {0: 0.01}, -0.05),
    "Quickie": _cfg(Quickie, 5, {10: 0.15, 15: 0.06, 30: 0.03, 100: 0.01}, -0.25),
    "ReinforcedAverageStrategy": _cfg(ReinforcedAverageStrategy, 240, {0: 0.5}, -0.2),
    "ReinforcedQuickie": _cfg(ReinforcedQuickie, 5, {0: 0.01}, -0.05),
    "ReinforcedSmoothScalp": _cfg(ReinforcedSmoothScalp, 1, {0: 0.02}, -0.1),
    "Scalp": _cfg(Scalp, 1, {0: 0.01}, -0.04),
    "Simple": _cfg(Simple, 5, {0: 0.01}, -0.25),
    "SmoothOperator": _cfg(SmoothOperator, 5, {0: 0.10}, -0.05),
    "SmoothScalp": _cfg(SmoothScalp, 1, {0: 0.01}, -0.5),
    "TDSequentialStrategy": _cfg(TDSequentialStrategy, 60, {0: 5.0}, -0.05),
    "TechnicalExampleStrategy": _cfg(TechnicalExampleStrategy, 5, {0: 0.01}, -0.05),
    "Bandtastic": _cfg(Bandtastic, 15, {0: 0.162, 69: 0.097, 229: 0.061, 566: 0.0}, -0.345, ts=(0.01, 0.058, False)),
    "Diamond": _cfg(Diamond, 5, {0: 0.242, 13: 0.044, 51: 0.02, 170: 0.0}, -0.271, ts=(0.011, 0.054, False)),
    "GodStra": _cfg(GodStra, 720, {0: 0.3556, 4818: 0.21275, 6395: 0.09024, 22372: 0.0}, -0.34549,
                    ts=(0.22673, 0.2684, True)),
    "Heracles": _cfg(Heracles, 240, {0: 0.598, 644: 0.166, 3269: 0.115, 7289: 0.0}, -0.256),
    "HourBasedStrategy": _cfg(HourBasedStrategy, 60, {0: 0.528, 169: 0.113, 528: 0.089, 1837: 0.0}, -0.10),
    "InformativeSample": _cfg(InformativeSample, 5, R4, -0.10, eps=True),
    "MultiMa": _cfg(MultiMa, 240, {0: 0.523, 1553: 0.123, 2332: 0.076, 3169: 0.0}, -0.345),
    "PatternRecognition": _cfg(PatternRecognition, 1440, {0: 0.936, 5271: 0.332, 18147: 0.086, 48152: 0.0}, -0.288,
                               ts=(0.032, 0.084, True)),
    "PowerTower": _cfg(PowerTower, 5, {0: 0.213, 39: 0.048, 56: 0.029, 159: 0.0}, -0.288),
    "Strategy001": _cfg(Strategy001, 5, R4, -0.10, eps=True),
    "Strategy001_custom_exit": _cfg(Strategy001_custom_exit, 5, R4, -0.10, eps=True, cx=1),
    "Strategy002": _cfg(Strategy002, 5, R4, -0.10, eps=True),
    "Strategy003": _cfg(Strategy003, 5, R4, -0.10, eps=True),
    "Strategy004": _cfg(Strategy004, 5, R4, -0.10, eps=True),
    "Strategy005": _cfg(Strategy005, 5, {0: 0.05, 20: 0.04, 40: 0.03, 80: 0.02, 1440: 0.01}, -0.10, eps=True),
    "Supertrend": _cfg(Supertrend, 60, {0: 0.087, 372: 0.058, 861: 0.029, 2221: 0.0}, -0.265, ts=(0.05, 0.144, False)),
    "SwingHighToSky": _cfg(SwingHighToSky, 15, {0: 0.27058, 33: 0.0853, 64: 0.04093, 244: 0.0}, -0.34338),
    "TrendRiderStrategy": _cfg(TrendRiderStrategy, 60, {0: 0.229, 124: 0.136, 290: 0.044, 764: 0.0}, -0.06,
                               ts=(0.03, 0.05, True), cx=2, prot=(20, 720, 3, 60, 1440, 5, 0.10, 300)),
    "UniversalMACD": _cfg(UniversalMACD, 5, {0: 0.213, 27: 0.099, 60: 0.03, 164: 0.0}, -0.318),
    "hlhb": _cfg(hlhb, 240, {0: 0.6225, 703: 0.2187, 2849: 0.0363, 5520: 0.0}, -0.3211, ts=(0.0117, 0.0186, True),
                 ign=True),
    "mabStra": _cfg(mabStra, 240, {0: 0.598, 644: 0.166, 3269: 0.115, 7289: 0.0}, -0.128),
    "FAdxSmaStrategy": _cfg(FAdxSmaStrategy, 60, {0: 0.05, 30: 0.1, 60: 0.075}, -0.05, short=True),
    "FOttStrategy": _cfg(FOttStrategy, 60, {0: 0.1, 30: 0.75, 60: 0.05, 120: 0.025}, -0.265, ts=(0.05, 0.1, False)),
    "FReinforcedStrategy": _cfg(FReinforcedStrategy, 5, {0: 0.05, 30: 0.1, 60: 0.075}, -0.05, short=True),
    "FSampleStrategy": _cfg(FSampleStrategy, 60, {0: 1.0}, -0.05, short=True),
    "FSupertrendStrategy": _cfg(FSupertrendStrategy, 60, {0: 0.1, 30: 0.75, 60: 0.05, 120: 0.025}, -0.265,
                                ts=(0.05, 0.1, False)),
    "TrendFollowingStrategy": _cfg(TrendFollowingStrategy, 5, {0: 0.15, 30: 0.1, 60: 0.05}, -0.265,
                                   ts=(0.05, 0.1, False)),
    "VolatilitySystem": _cfg(VolatilitySystem, 60, {0: 100.0}, -1.0, short=True, lev=2.0, addon=True),
}
assert len(STRATS) == 57
MIN_TRADES = {k: 30 if v.tf >= 240 else 100 for k, v in STRATS.items()}


def signals(d, name, fn=None):
    if fn is None and name in d.sig:
        return d.sig[name]
    cfg = STRATS.get(name)
    c = candles(d, cfg.tf if cfg else 60)[0]
    with np.errstate(all="ignore"):
        s = (fn or cfg.fn)(c.copy(), d)
    for k in ("el", "xl", "es", "xs", "cx"):
        assert len(s[k]) == len(c), (name, k)
    if cfg is not None and not cfg.short:              # enter_short counts only with can_short
        s["es"] = np.zeros(len(c), bool)
        s["xs"] = np.zeros(len(c), bool)
    if fn is None:
        d.sig[name] = s
    return s


# ── freqtrade's backtest on M1 bars ─────────────────────────────────────────

@njit(cache=True)
def _pr(rate, op, d, f, lev):
    """freqtrade's profit ratio at `rate` for open rate `op`, fees f a side."""
    if d > 0:
        return (rate * (1 - f) - op * (1 + f)) / (op * (1 + f)) * lev
    return (op * (1 - f) - rate * (1 + f)) / (op * (1 - f)) * lev


@njit(cache=True)
def _dir(el, xl, es, xs, s):
    if el[s] and not xl[s] and not es[s]:
        return 1
    if es[s] and not xs[s] and not el[s]:
        return -1
    return 0


@njit(cache=True)
def _nextc(x, tf):
    return (x // tf) * tf + tf


@njit(cache=True)
def _lock(hc, hr, hp, nh, now, tf, pr):
    """TrendRider's protections after a close at `now`: CooldownPeriod, StoplossGuard, MaxDrawdown (compounded)."""
    lk = np.int64(-(1 << 62))
    lk = max(lk, _nextc(hc[nh - 1] + np.int64(pr[0]), tf))
    cnt = 0
    mx = np.int64(-1)
    for k in range(nh):
        if hc[k] > now - pr[1] and (hr[k] == 1 or hr[k] == 6) and hp[k] < 0:
            cnt += 1
            mx = max(mx, hc[k])
    if cnt >= pr[2]:
        lk = max(lk, _nextc(mx + np.int64(pr[3]), tf))
    cnt = 0
    eq = 1.0
    peak = 1.0
    dd = 0.0
    mx = -1
    for k in range(nh):
        if hc[k] > now - pr[4]:
            cnt += 1
            eq *= 1 + hp[k]
            peak = max(peak, eq)
            dd = max(dd, (peak - eq) / peak)
            mx = max(mx, hc[k])
    if cnt >= pr[5] and dd > pr[6]:
        lk = max(lk, _nextc(mx + np.int64(pr[7]), tf))
    return lk


@njit(cache=True)
def _sim(o, h, l, cl, sp, slip, blk, tm, cid, cst, el, xl, es, xs, cxc, cx, rk, rv, sl, lev, ts, tsp, tso, tsonly,
         eps, ign, addon, tf, start, prot, pr, f):
    """freqtrade's backtest with 1-minute detail (PLAN_FREQTRADE.md). Signals of candle c-1 act in candle c; entries at
    a candle's first bar. Each bar: exit signal / custom exit at the open, stop, ROI, then the trailing stop moves.
    why: 1 stop, 2 ROI, 3 custom exit, 4 exit signal, 5 end of data, 6 trailed stop."""
    n = len(o)
    cap = len(cst) * (2 if addon else 1) + 4
    E = np.empty(cap, np.int64)
    X = np.empty(cap, np.int64)
    D = np.empty(cap, np.int64)
    EP = np.empty(cap)
    XP = np.empty(cap)
    RK = np.empty(cap)
    MAE = np.empty(cap)
    WHY = np.empty(cap, np.int64)
    hc = np.empty(cap, np.int64)
    hr = np.empty(cap, np.int64)
    hp = np.empty(cap)
    nt = 0
    nh = 0
    pos = 0
    nu = 0
    ue = np.zeros(2, np.int64)
    uep = np.zeros(2)
    op = 0.0
    stop = 0.0
    te = np.int64(0)
    tl = np.int64(0)
    worst = 0.0
    trailed = False
    closed_c = -1
    lock = np.int64(-(1 << 62))
    asl = abs(sl)
    half = slip / 2.0
    for j in range(n):
        c = cid[j]
        if c == 0:
            continue
        s = c - 1
        first = cid[j - 1] != c
        opened = False
        if pos == 0 and first and tm[j] >= start and not blk[j] and closed_c != c and lock <= cst[c]:
            dd = _dir(el, xl, es, xs, s)
            if dd != 0:
                opened = True
        for _rev in range(2):                          # a second pass only after a reversal at this open
            if opened:
                fill = o[j] + sp[j] + half if dd > 0 else o[j] - half
                pos = dd
                nu = 1
                ue[0] = j
                uep[0] = fill
                op = fill
                stop = op * (1 - dd * asl / lev)
                te = tm[j]
                tl = tm[j]
                worst = fill
                trailed = False
                opened = False
            if pos == 0:
                break
            if addon and nu == 1 and s >= 1 and tm[j] >= start and not blk[j]:
                sd = el if pos > 0 else es
                if sd[s] and not sd[s - 1] and tl < cst[c] - tf:
                    ue[1] = j
                    uep[1] = o[j] + sp[j] + half if pos > 0 else o[j] - half
                    nu = 2
                    op = (uep[0] + uep[1]) / 2
                    stop = op * (1 - pos * asl / lev)
                    tl = tm[j]
            rate = o[j] if pos > 0 else o[j] + sp[j]
            p_open = _pr(rate, op, pos, f, lev)
            ex_sig = xl[s] if pos > 0 else xs[s]
            en_sig = el[s] if pos > 0 else es[s]
            why = 0
            px = 0.0
            if ex_sig and not en_sig:
                if (not eps) or p_open > 0.0:
                    why = 4
            elif cxc == 1:
                if cx[s] > 70.0 and p_open > 0.0:
                    why = 3
            elif cxc == 2:
                hrs = (tm[j] - te) / 60.0
                if ((hrs >= 2 and p_open < -0.015) or (hrs >= 4 and p_open < 0) or (hrs >= 8 and p_open < 0.005)
                        or (hrs >= 16 and p_open < 0.01) or hrs >= 24):
                    why = 3
            if why:
                px = rate - half if pos > 0 else rate + half
                worst = min(worst, rate) if pos > 0 else max(worst, rate)
            if why == 0:
                if pos > 0 and l[j] <= stop:
                    px = min(o[j], stop) - half
                    why = 6 if trailed else 1
                    worst = min(worst, l[j])
                elif pos < 0 and h[j] + sp[j] >= stop:
                    px = max(o[j] + sp[j], stop) + half
                    why = 6 if trailed else 1
                    worst = max(worst, h[j] + sp[j])
            if why == 0 and not (ign and en_sig):
                dur = tm[j] - te
                q = -1
                for k in range(len(rk)):
                    if rk[k] <= dur:
                        q = k
                if q >= 0:
                    roi = rv[q]
                    if pos > 0 and _pr(h[j], op, 1, f, lev) > roi:
                        px = max(o[j], op * (1 + f + roi / lev) / (1 - f)) - half
                        why = 2
                        worst = min(worst, l[j])
                    elif pos < 0 and _pr(l[j] + sp[j], op, -1, f, lev) > roi:
                        px = min(o[j] + sp[j], op * (1 - f - roi / lev) / (1 + f)) + half
                        why = 2
                        worst = max(worst, h[j] + sp[j])
            if why == 0:
                if pos > 0:
                    worst = min(worst, l[j])
                else:
                    worst = max(worst, h[j] + sp[j])
                if ts:
                    bound = h[j] if pos > 0 else l[j] + sp[j]
                    bp = _pr(bound, op, pos, f, lev)
                    if not (tsonly and bp < tso):
                        dist = asl
                        if tsp > 0 and bp > tso:
                            dist = tsp
                        ns = bound * (1 - pos * dist / lev)
                        if (pos > 0 and ns > stop) or (pos < 0 and ns < stop):
                            stop = ns
                            trailed = True
                break
            for k in range(nu):
                E[nt] = ue[k]
                X[nt] = j
                D[nt] = pos
                EP[nt] = uep[k]
                XP[nt] = px
                RK[nt] = uep[k] * asl / lev
                MAE[nt] = max(0.0, (uep[k] - worst) if pos > 0 else (worst - uep[k]))
                WHY[nt] = why
                nt += 1
            if prot:
                hc[nh] = tm[j]
                hr[nh] = why
                hp[nh] = _pr(px, op, pos, f, lev)
                nh += 1
                lock = max(lock, _lock(hc, hr, hp, nh, tm[j], tf, pr))
            old = pos
            pos = 0
            nu = 0
            closed_c = c
            if why == 4 and first and _rev == 0 and tm[j] >= start and not blk[j] and lock <= cst[c]:
                dd = _dir(el, xl, es, xs, s)
                if dd == -old:                         # futures reversal at the same open
                    opened = True
                    continue
            break
    if pos != 0:
        j = n - 1
        px = cl[j] - half if pos > 0 else cl[j] + sp[j] + half
        for k in range(nu):
            E[nt] = ue[k]
            X[nt] = j
            D[nt] = pos
            EP[nt] = uep[k]
            XP[nt] = px
            RK[nt] = uep[k] * asl / lev
            MAE[nt] = max(0.0, (uep[k] - worst) if pos > 0 else (worst - uep[k]))
            WHY[nt] = 5
            nt += 1
    return E[:nt], X[:nt], D[:nt], EP[:nt], XP[:nt], RK[:nt], MAE[:nt], WHY[:nt]


def _args(cfg):
    keys = sorted(cfg.roi)
    ts = cfg.ts or (0.0, 0.0, False)
    pr = np.array(cfg.prot if cfg.prot else (0,) * 8, dtype=np.float64)
    return (np.array(keys, np.int64), np.array([cfg.roi[k] for k in keys], float), float(cfg.sl), float(cfg.lev),
            cfg.ts is not None, float(ts[0]), float(ts[1]), bool(ts[2]), bool(cfg.eps), bool(cfg.ign),
            bool(cfg.addon), np.int64(cfg.tf), np.int64(START.value // 60_000_000_000), cfg.prot is not None, pr)


def simulate(d, name, s, spread_mult=1.0, slip_mult=1.0, swap=True):
    cfg = STRATS[name]
    c, cid = candles(d, cfg.tf)
    m = d.m
    cst = c["date"].values.astype("datetime64[m]").astype(np.int64)
    res = _sim(m.o, m.h, m.l, m.c, m.spread * spread_mult, float(m.slip * slip_mult), d.blk, d.tm, cid, cst,
               s["el"], s["xl"], s["es"], s["xs"], np.int64(cfg.cx), s["cx"], *_args(cfg), FEE)
    df = frame(m, res, swap)
    if df.empty:
        return df
    # the bot's real BTC commission (0.065 % of the price a round trip), not the engine's flat figure
    comm = np.array([commission_per_lot(SYM, p) for p in df["entry"]]) * m.usd_to_px
    df["comm_r"] = comm / df["risk"]
    df["r"] = df["gross_r"] - df["comm_r"] + df["swap_r"]
    return df


# ── checks ──────────────────────────────────────────────────────────────────

def _toy(o, h, l, tf=1, el=(), xl=(), es=(), xs=(), roi=None, sl=-0.5, ts=None, eps=False, ign=False, short=False,
         addon=False, prot=None, sp=0.0, blk=(), f=0.0, lev=1.0, cx=0, cxv=None):
    o, h, l = (np.asarray(x, float) for x in (o, h, l))
    n = len(o)
    tm = np.arange(n, dtype=np.int64)
    cid = tm // tf
    nc = int(cid[-1]) + 1
    cst = np.arange(nc, dtype=np.int64) * tf
    flag = lambda idx: np.isin(np.arange(nc), list(idx))  # noqa: E731
    cfg = _cfg(None, tf, roi or {0: 10.0}, sl, ts=ts, short=short, eps=eps, ign=ign, lev=lev, cx=cx, addon=addon,
               prot=prot)
    a = list(_args(cfg))
    a[12] = np.int64(0)                                 # entries from minute 0
    res = _sim(o, h, l, o.copy(), np.full(n, sp), 0.0, np.isin(np.arange(n), list(blk)), tm, cid, cst, flag(el),
               flag(xl), flag(es) if short else flag(()), flag(xs) if short else flag(()), np.int64(cx),
               np.full(nc, NAN) if cxv is None else np.asarray(cxv, float), *a, f)
    return [(int(e), int(x), int(dd), round(float(ep), 6), round(float(xp), 6), int(w))
            for e, x, dd, ep, xp, w in zip(res[0], res[1], res[2], res[3], res[4], res[7])]


def self_check():
    flat = lambda n, v=100.0: ([v] * n, [v] * n, [v] * n)  # noqa: E731
    # ROI by minutes since entry: 5 % first, 1 % from minute 3; the ROI price, not the high
    o, h, l = flat(6)
    h[1], h[2], h[3], h[4] = 102, 103, 100.5, 101.5
    assert _toy(o, h, l, el=[0], roi={0: 0.05, 3: 0.01}) == [(1, 4, 1, 100, 101, 2)]
    # stop before ROI in one bar; then a gap through the stop fills at the open
    o, h, l = flat(4)
    h[1], l[1] = 110, 40
    assert _toy(o, h, l, el=[0], roi={0: 0.05})[0] == (1, 1, 1, 100, 50, 1)
    o, h, l = flat(4)
    o[2], h[2], l[2] = 85, 86, 80
    assert _toy(o, h, l, el=[0], sl=-0.1)[0] == (1, 2, 1, 100, 85, 1)
    # exit signal at the next candle's open; exit_profit_only waits for a profit at an open
    o, h, l = flat(6)
    o[3] = 103
    assert _toy(o, h, l, el=[0], xl=[2])[0] == (1, 3, 1, 100, 103, 4)
    o, h, l = flat(6)
    o[3], o[4] = 99, 101
    assert _toy(o, h, l, el=[0], xl=[2, 3], eps=True)[0] == (1, 4, 1, 100, 101, 4)
    # trailing only once the offset is reached, moved after the bar, filled at the trailed stop
    o, h, l = flat(5)
    h[1], h[2], o[3], l[3] = 104, 110, 109.5, 108
    assert _toy(o, h, l, el=[0], sl=-0.1, ts=(0.01, 0.05, True))[0] == (1, 3, 1, 100, 108.9, 6)
    # ignore_roi_if_entry_signal: no ROI while the entry signal is on
    o, h, l = flat(6)
    h = [102] * 6
    assert _toy(o, h, l, el=[0, 1, 2], roi={0: 0.01}, ign=True)[0] == (1, 4, 1, 100, 101, 2)
    # futures reversal at the same open; short exit on the ask
    o, h, l = flat(7)
    assert _toy(o, h, l, el=[0], xl=[2], es=[2], xs=[4], short=True)[:2] == [(1, 3, 1, 100, 100, 4),
                                                                              (3, 5, -1, 100, 100, 4)]
    # add-on on a fresh signal, both units closed together
    o, h, l = flat(8)
    t = _toy(o, h, l, el=[0, 2], xl=[4], es=[4], short=True, addon=True, sl=-1.0, lev=2.0)
    assert [x[:2] for x in t] == [(1, 5), (3, 5), (5, 7)] and t[2][2] == -1, t
    # no new entry in the candle where a trade closed (stop at a candle's first bar)
    o, h, l = flat(20)
    l[10] = 40
    assert [x[:2] for x in _toy(o, h, l, tf=5, el=[0, 1, 2], sl=-0.5)] == [(5, 10), (15, 19)]
    # short stop on the ask: bid high 109.5 + spread 1 reaches a 110 stop
    o, h, l = flat(4)
    h[2] = 109.5
    assert _toy(o, h, l, es=[0], short=True, sl=-0.1, sp=1.0)[0] == (1, 2, -1, 100, 110, 1)
    # news block at a candle's first bar: no entry in that candle
    o, h, l = flat(4)
    assert _toy(o, h, l, el=[0, 1], blk=[1])[0][0] == 2
    # ROI price with fees: op (1 + f + roi) / (1 - f)
    o, h, l = flat(4)
    h[1] = 101.3
    assert _toy(o, h, l, el=[0], roi={0: 0.01}, f=0.001)[0][4] == round(100 * 1.011 / 0.999, 6)
    # protections: a 20-minute cooldown after a close at minute 105 locks the 120 candle (next open after 125)
    o, h, l = flat(240)
    l[105] = 40
    t = _toy(o, h, l, tf=60, el=[0, 1, 2], sl=-0.5, prot=(20, 720, 3, 60, 1440, 5, 0.10, 300))
    assert [x[:2] for x in t] == [(60, 105), (180, 239)], t
    # custom exit 1: RSI of the last closed candle above 70 and a profit at the open
    o, h, l = flat(6)
    o[3] = 101
    assert _toy(o, h, l, el=[0], cx=1, cxv=[NAN, NAN, 75, NAN, NAN, NAN])[0] == (1, 3, 1, 100, 101, 3)
    # TA-Lib candle patterns on hand-made candles
    base = pd.DataFrame({"open": [10.0] * 12, "high": [11.0] * 12, "low": [9.0] * 12, "close": [10.5] * 12})
    hm = base.copy()
    hm.loc[11] = [9.10, 9.32, 8.0, 9.30]                 # small body at the prior low, long lower shadow
    assert CDLHAMMER(hm)[11] == 100 and CDLHAMMER(base)[11] == 0
    hw = base.copy()
    hw.loc[11] = [10.05, 12.0, 8.0, 10.0]                # small red body, both shadows long
    assert CDLHIGHWAVE(hw)[11] == -100 and CDLHIGHWAVE(base)[11] == 0
    print("self-check ok", flush=True)


def indicator_check(d):
    """Our TA-Lib against independent pandas references after warm-up (Wilder = ewm alpha 1/n)."""
    c = candles(d, 60)[0]
    H, L, C, V = c["high"], c["low"], c["close"], c["volume"]
    w = slice(3000, None)

    def same(a, b, name, tol=1e-6):
        a, b = np.asarray(a, float)[w], np.asarray(b, float)[w]
        ok = np.isfinite(a) & np.isfinite(b)
        err = np.max(np.abs(a[ok] - b[ok]) / (1 + np.abs(b[ok])))
        assert ok.mean() > 0.99 and err < tol, (name, err, ok.mean())
        print(f"indicator {name}: max rel diff {err:.1e}", flush=True)

    wil = lambda x, n: x.ewm(alpha=1 / n, adjust=False).mean()  # noqa: E731
    dlt = C.diff()
    up, dn = dlt.clip(lower=0), -dlt.clip(upper=0)
    same(RSI(C, 14), 100 * wil(up, 14) / (wil(up, 14) + wil(dn, 14)), "RSI")
    same(CMO(C, 14), 100 * (wil(up, 14) - wil(dn, 14)) / (wil(up, 14) + wil(dn, 14)), "CMO")
    tr = pd.concat([H - L, (H - C.shift()).abs(), (L - C.shift()).abs()], axis=1).max(axis=1)
    same(ATR(c, 14), wil(tr, 14), "ATR")
    um, dm_ = H - H.shift(), L.shift() - L
    pdm = pd.Series(np.where((um > 0) & (um > dm_), um, 0.0))
    mdm = pd.Series(np.where((dm_ > 0) & (um < dm_), dm_, 0.0))
    pdi, mdi = 100 * wil(pdm, 14) / wil(tr, 14), 100 * wil(mdm, 14) / wil(tr, 14)
    same(PLUS_DI(c, 14), pdi, "PLUS_DI")
    same(MINUS_DI(c, 14), mdi, "MINUS_DI")
    same(ADX(c, 14), wil(100 * (pdi - mdi).abs() / (pdi + mdi), 14), "ADX")
    tp = typical(c)
    mad = tp.rolling(20).apply(lambda x: np.abs(x - x.mean()).mean(), raw=True)
    same(CCI(c, 20), (tp - tp.rolling(20).mean()) / (0.015 * mad), "CCI")
    flow = tp * V
    pos = flow.where(tp > tp.shift(), 0.0).rolling(14).sum()
    neg = flow.where(tp < tp.shift(), 0.0).rolling(14).sum()
    same(MFI(c, 14), 100 * pos / (pos + neg), "MFI")
    fk = 100 * (C - L.rolling(5).min()) / (H.rolling(5).max() - L.rolling(5).min())
    k, dd = STOCHF(c, 5, 3)
    same(k, fk, "STOCHF k")
    same(dd, fk.rolling(3).mean(), "STOCHF d")
    same(STOCH(c, 5, 3, 3)[0], fk.rolling(3).mean(), "STOCH slowk")
    ema = lambda x, n: x.ewm(span=n, adjust=False).mean()  # noqa: E731
    same(EMA(C, 20), ema(C, 20), "EMA")
    mac, sg, _ = MACD(C)
    rm = ema(C, 12) - ema(C, 26)
    same(mac, rm, "MACD")
    same(sg, ema(rm, 9), "MACD signal")
    e1 = ema(C, 9)
    e2 = ema(e1, 9)
    same(TEMA(C, 9), 3 * e1 - 3 * e2 + ema(e2, 9), "TEMA")
    bu, bm, bl = BBANDS(C, 20, 2.0, 2.0)
    same(bu, C.rolling(20).mean() + 2 * C.rolling(20).std(ddof=0), "BBANDS", 1e-5)
    same(np.diff(OBV(C, V)), (np.sign(C.diff()) * V).values[1:], "OBV steps")
    same(MIN(C, 12), C.rolling(12).min(), "MIN")
    # SAR: the classic recursion, written independently
    sar = SAR(c)
    hv, lv = H.values, L.values
    ref = np.full(len(hv), NAN)
    lng, af, ep, s_ = True, 0.02, hv[1], lv[0]
    if (lv[0] - lv[1]) > 0 and (hv[1] - hv[0]) < (lv[0] - lv[1]):
        lng, ep, s_ = False, lv[1], hv[0]
    for t in range(1, len(hv)):
        if lng:
            if lv[t] <= s_:
                lng, s_, af = False, max(ep, hv[t - 1], hv[t]), 0.02
                ref[t], ep = s_, lv[t]
                s_ = max(s_ + af * (ep - s_), hv[t - 1], hv[t])
            else:
                ref[t] = s_
                if hv[t] > ep:
                    ep, af = hv[t], min(af + 0.02, 0.2)
                s_ = min(s_ + af * (ep - s_), lv[t - 1], lv[t])
        else:
            if hv[t] >= s_:
                lng, s_, af = True, min(ep, lv[t - 1], lv[t]), 0.02
                ref[t], ep = s_, hv[t]
                s_ = min(s_ + af * (ep - s_), lv[t - 1], lv[t])
            else:
                ref[t] = s_
                if lv[t] < ep:
                    ep, af = lv[t], min(af + 0.02, 0.2)
                s_ = max(s_ + af * (ep - s_), hv[t - 1], hv[t])
    same(sar, ref, "SAR", 1e-9)


def _same(name, a, b, k):
    for key in ("el", "xl", "es", "xs", "cx"):
        x, y = np.asarray(a[key][:k], float), np.asarray(b[key][:k], float)
        if not np.array_equal(np.nan_to_num(x, nan=-9.0), np.nan_to_num(y, nan=-9.0)):
            return f"{name} {key}: first difference at candle {int(np.flatnonzero(x != y)[0])}"
    return None


def lookahead_check(full):
    """Every strategy's signals on data cut at CUT equal the full-data ones on every candle closed before the cut;
    a planted next-candle leak must fail."""
    part = load(end=CUT)
    for name, cfg in STRATS.items():
        cp = candles(part, cfg.tf)[0]
        assert cp["date"].iloc[-1] + pd.Timedelta(minutes=cfg.tf) <= CUT
        err = _same(name, signals(full, name), signals(part, name), len(cp))
        assert err is None, err
        print("look-ahead ok", name, flush=True)
    leak = lambda c, d: sig(c["close"].shift(-1) > c["close"])  # noqa: E731
    k = len(candles(part, 60)[0])
    assert _same("LEAK", signals(full, "LEAK", leak), signals(part, "LEAK", leak), k) is not None
    print("look-ahead: planted leak caught", flush=True)


# ── run ───────────────────────────────────────────────────────────────────

def evaluate(d, name):
    s = signals(d, name)
    base = simulate(d, name, s)
    st = stats(base)
    out = dict(rule=name, sym=SYM, tf=STRATS[name].tf, **st)
    if st["n"]:
        out["mean_r_cost2"] = float(simulate(d, name, s, spread_mult=2.0, slip_mult=2.0)["r"].mean())
        out["mean_r_long"] = float(base.loc[base["dir"] > 0, "r"].mean()) if (base["dir"] > 0).any() else np.nan
        out["mean_r_short"] = float(base.loc[base["dir"] < 0, "r"].mean()) if (base["dir"] < 0).any() else np.nan
        out["exits"] = {int(k): int(v) for k, v in base["why"].value_counts().items()}
        base.to_pickle(OUT / "trades" / f"FT_{name}_{SYM}.pkl")
    return out


if __name__ == "__main__":
    (OUT / "trades").mkdir(parents=True, exist_ok=True)
    self_check()
    data = load()
    indicator_check(data)
    lookahead_check(data)
    if "--check" in sys.argv:
        sys.exit(0)
    rows = []
    for nm in STRATS:
        rows.append(evaluate(data, nm))
        x = rows[-1]
        print(nm, x.get("n"), round(x.get("mean_r", np.nan), 3), round(x.get("t", np.nan), 2), flush=True)
        json.dump(rows, open(OUT / "freqtrade_results.json", "w"), indent=1, default=float)
    v = verdicts(rows, MIN_TRADES)
    v.drop(columns=["exits"], errors="ignore").to_csv(OUT / "freqtrade_verdicts.csv", index=False)
    print(v[["rule", "tf", "n", "mean_r", "t", "p", "mean_a", "mean_b", "mean_r_cost2", "verdict"]].round(3)
          .to_string())

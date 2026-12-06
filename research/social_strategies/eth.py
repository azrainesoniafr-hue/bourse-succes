"""Other market (PLAN.md): the three crypto claims on ETH-USD daily bars from yfinance, 2018 to 2026-11-06.

Daily bars only: decisions on a close, fills at the next open; a stop inside a day fills at the stop (at the
open if it gaps through). Cost 0.10 % of price per side, no funding/swap. R = P&L / stop distance at entry.
Run: python -I research/social_strategies/eth.py   (needs CURL_CA_BUNDLE on this PC, see memory)
"""
import json
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
COST = 0.001
END = "2026-11-07"
SPLIT = pd.Timestamp("2023-07-01")


def load():
    import yfinance as yf
    df = yf.download("ETH-USD", start="2017-11-01", end=END, interval="1d", auto_adjust=False, progress=False)
    df.columns = [c[0] if isinstance(c, tuple) else c for c in df.columns]
    df = df.rename(columns=str.lower)[["open", "high", "low", "close"]].dropna()
    assert len(df) > 2500 and df.index.is_monotonic_increasing
    return df


def rma(x, n):
    return pd.Series(x).ewm(alpha=1.0 / n, adjust=False).mean().to_numpy()


def atr(h, l, c, n):
    pc = np.concatenate([[c[0]], c[:-1]])
    return rma(np.maximum(h - l, np.maximum(abs(h - pc), abs(l - pc))), n)


def rsi(c, n):
    d = np.diff(c, prepend=c[0])
    up, dn = rma(np.maximum(d, 0), n), rma(np.maximum(-d, 0), n)
    return 100 - 100 / (1 + up / np.where(dn == 0, 1e-12, dn))


def adx(h, l, c, n):
    ph, pl = np.concatenate([[h[0]], h[:-1]]), np.concatenate([[l[0]], l[:-1]])
    upm, dnm = h - ph, pl - l
    plus = np.where((upm > dnm) & (upm > 0), upm, 0.0)
    minus = np.where((dnm > upm) & (dnm > 0), dnm, 0.0)
    a = atr(h, l, c, n)
    pdi, mdi = 100 * rma(plus, n) / a, 100 * rma(minus, n) / a
    return rma(100 * abs(pdi - mdi) / np.where(pdi + mdi == 0, 1e-12, pdi + mdi), n)


def simulate(df, entries):
    """entries: list of (day index to enter at the open, direction, stop, exit_fn(j) -> True to exit at open of j)."""
    o, h, l = df["open"].to_numpy(), df["high"].to_numpy(), df["low"].to_numpy()
    rows, busy_until = [], -1
    for i, d, sl, exit_fn in entries:
        if i <= busy_until or i >= len(o):
            continue
        e = o[i] * (1 + d * COST)
        risk = abs(e - sl)
        if risk <= 0 or (d > 0 and sl >= e) or (d < 0 and sl <= e):
            continue
        x, j = None, i
        while j < len(o):
            if j > i and exit_fn(j):
                x = o[j]
                break
            if (d > 0 and l[j] <= sl) or (d < 0 and h[j] >= sl):
                x = (min(o[j], sl) if d > 0 else max(o[j], sl)) if j > i else sl
                break
            j += 1
        if x is None:
            j, x = len(o) - 1, o[-1]
        x *= (1 - d * COST)
        rows.append(dict(entry_time=df.index[i], exit_time=df.index[j], r=d * (x - e) / risk))
        busy_until = j
    return pd.DataFrame(rows)


def turtle(df):
    h, l, c = (df[k].to_numpy() for k in ("high", "low", "close"))
    hi20, lo20 = pd.Series(h).rolling(20).max().shift(1).to_numpy(), pd.Series(l).rolling(20).min().shift(1).to_numpy()
    hi10, lo10 = pd.Series(h).rolling(10).max().shift(1).to_numpy(), pd.Series(l).rolling(10).min().shift(1).to_numpy()
    N = atr(h, l, c, 20)
    out = []
    # daily-close version: a close beyond the 20-day level enters at the next open
    for k in range(25, len(c) - 1):
        if c[k] > hi20[k]:
            out.append((k + 1, 1, c[k] - 2 * N[k], lambda j: c[j - 1] < lo10[j - 1]))
        elif c[k] < lo20[k]:
            out.append((k + 1, -1, c[k] + 2 * N[k], lambda j: c[j - 1] > hi10[j - 1]))
    return out


def rsi2_adx2(df):
    h, l, c = (df[k].to_numpy() for k in ("high", "low", "close"))
    r2, a2, a14 = rsi(c, 2), adx(h, l, c, 2), atr(h, l, c, 14)
    sma50, ema7 = pd.Series(c).rolling(50).mean().to_numpy(), pd.Series(c).ewm(span=7, adjust=False).mean().to_numpy()
    go = (c > sma50) & (c > ema7) & (r2 > a2)
    return [(k + 1, 1, c[k] - 3 * a14[k], lambda j: r2[j - 1] < a2[j - 1]) for k in np.flatnonzero(go) if k > 60]


def sunday_thursday(df):
    h, l, c = (df[k].to_numpy() for k in ("high", "low", "close"))
    a14 = atr(h, l, c, 14)
    wd = df.index.weekday.to_numpy()
    return [(i, 1, df["open"].iloc[i] - 3 * a14[i - 1], lambda j: wd[j] == 4) for i in np.flatnonzero(wd == 6) if i > 20]


def stats(t):
    from scipy.stats import t as tdist
    r = t["r"].to_numpy()
    n, mu, sd = len(r), r.mean(), r.std(ddof=1)
    tt = mu / sd * np.sqrt(n)
    a, b = t[t["entry_time"] < SPLIT]["r"], t[t["entry_time"] >= SPLIT]["r"]
    return dict(n=n, win=float((r > 0).mean()), mean_r=float(mu), t=float(tt), p=float(tdist.sf(tt, n - 1)),
                mean_a=float(a.mean()), n_a=len(a), mean_b=float(b.mean()), n_b=len(b))


def self_check():
    idx = pd.date_range("2024-01-01", periods=6, freq="D")
    df = pd.DataFrame({"open": [100, 100, 100, 100, 100, 100.0], "high": [100, 101, 100, 100, 100, 100.0],
                       "low": [100, 100, 89, 100, 100, 100.0], "close": [100.0] * 6}, index=idx)
    global COST
    keep, COST = COST, 0.0
    t = simulate(df, [(1, 1, 90.0, lambda j: False)])
    assert len(t) == 1 and abs(t["r"].iloc[0] + 1.0) < 1e-12, t          # stopped at 90 on day 2: -1 R
    t = simulate(df, [(1, 1, 90.0, lambda j: j == 2)])
    assert abs(t["r"].iloc[0]) < 1e-12, t                                  # exit at day 2 open first: 0 R
    COST = keep
    print("eth checks ok")


if __name__ == "__main__":
    self_check()
    df = load()
    print("ETH-USD", len(df), df.index[0].date(), df.index[-1].date())
    res = []
    for name, fn in (("TURTLE", turtle), ("RSI2_ADX2", rsi2_adx2), ("SUNDAY_THURSDAY", sunday_thursday)):
        s = stats(simulate(df, fn(df)))
        COST *= 2
        s["mean_r_cost2"] = float(simulate(df, fn(df))["r"].mean())
        COST /= 2
        res.append(dict(rule=name, sym="ETH-USD (yfinance D1)", **s))
        print(name, {k: round(v, 3) if isinstance(v, float) else v for k, v in s.items()}, flush=True)
    json.dump(res, open(HERE / "results" / "eth.json", "w"), indent=1)

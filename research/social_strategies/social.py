"""Rules found on X, Reddit and YouTube (2026-12-06), as published, on the 18 FTMO symbols. Research only.

Run (trading-env, from the repo root, without -I: it imports the prop_strategies engine):
    python research/social_strategies/social.py            # all rules, all symbols
    python research/social_strategies/social.py --check    # engine + look-ahead checks only
Bars: research/prop_strategies/data/<SYM>_M15F.npz (build_m15.py). Times: server clock = New York + 7 h.
Verdict rules: PLAN.md (written before running). Nothing here touches the bot's strategies.
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "prop_strategies"))
from engine import Market, run  # noqa: E402
from rules import _htf, _place, atr, blank, index_at, to_m15  # noqa: E402

SYMS = ["EURUSD", "GBPUSD", "USDJPY", "GBPJPY", "EURJPY", "AUDUSD", "USDCAD", "USDCHF", "NZDUSD", "AUDJPY",
        "XAUUSD", "XAGUSD", "US100", "US500", "US30", "USOIL", "UKOIL", "BTCUSD"]
SPLIT = pd.Timestamp("2023-07-01")
OUT = HERE / "results"


def _nyday(m):
    return ((m.ny_date - pd.Timestamp("2000-01-01")).days).to_numpy()


def _daily_atr(m, n=14):
    """Daily ATR of the previous completed server day, on every M15 bar."""
    b, nxt, o, h, l, c = _htf(m, "1D")
    return _ffill_htf(m.n, nxt, atr(h, l, c, n))


def _ffill_htf(n, nxt, values):
    out = np.full(n, np.nan)
    ok = nxt < n
    out[nxt[ok]] = np.asarray(values, dtype=float)[ok]
    return pd.Series(out).ffill().to_numpy()


# ── R1 "Friday gold rush" (Reddit r/Daytrading, 2026-03, comment of Impressive_Standard7, 12 points):
#    "Buy on Thursday, sell on Friday shortly before weekend."
#    Fixed reading: long at the Thursday 15:00 New York bar (server 22:00), out Friday 15:00 New York.
#    Safety stop 3 daily ATR (R is measured on it; the rule itself has none).
def friday_rush(m: Market):
    sig = blank(m)
    da = _daily_atr(m)
    wd, t = m.weekday, m.ny_min
    nyd = _nyday(m)
    for i in np.flatnonzero((wd == 3) & (t == 15 * 60)):
        if np.isnan(da[i]):
            continue
        fri = np.flatnonzero((nyd[i:i + 200] == nyd[i] + 1) & (t[i:i + 200] >= 15 * 60))
        if len(fri) == 0:
            continue
        _place(sig, i, 1, m.o[i] - 3 * da[i], np.nan, i + fri[0])
    return sig


# ── R2 "8:30 open" (X, @TritonTrades 2026-12-05, citing edgeful, 3 years of NQ):
#    "if NQ opens below 8:30 open > 84% chance it retraces up to it before the close; above > 79% down to it".
#    Trade: at the 09:30 New York bar, toward the 08:30 open; target = 08:30 open, stop the same distance on the
#    other side (1:1, the claimed hit rate pays it), out at 15:45 New York. No trade if the gap is under 0.1 daily ATR.
def open_830(m: Market):
    sig = blank(m)
    da = _daily_atr(m)
    nyd, t = _nyday(m), m.ny_min
    i830 = index_at(m, 8 * 60 + 30, ny=True)
    out = index_at(m, 15 * 60 + 45, ny=True)
    for i in np.flatnonzero(t == 9 * 60 + 30):
        j = i830[i]
        if j >= i or nyd[j] != nyd[i] or m.ny_min[j] != 8 * 60 + 30 or np.isnan(da[i]):
            continue
        gap = m.o[j] - m.o[i]
        if abs(gap) < 0.1 * da[i]:
            continue
        d = 1 if gap > 0 else -1
        _place(sig, i, d, m.o[i] - d * abs(gap), m.o[j], out[i])
    return sig


# ── R3 Turtle system 1 (Reddit r/algotrading "Simplest strategy that has worked", Gnaxe: "it might still be
#    valid in some crypto"). Faith's published rules: daily 20-day breakout by stop order, exit on a 10-day
#    opposite breakout, stop 2 N (N = 20-day ATR). Not the "skip after a winner" filter.
def turtle(m: Market):
    sig = blank(m)
    b, nxt, o, h, l, c = _htf(m, "1D")
    # levels known at a day's open: the 20 (10) completed days up to yesterday
    lv_hi = _ffill_htf(m.n, nxt, pd.Series(h).rolling(20).max().to_numpy())
    lv_lo = _ffill_htf(m.n, nxt, pd.Series(l).rolling(20).min().to_numpy())
    x_hi = _ffill_htf(m.n, nxt, pd.Series(h).rolling(10).max().to_numpy())
    x_lo = _ffill_htf(m.n, nxt, pd.Series(l).rolling(10).min().to_numpy())
    nN = _ffill_htf(m.n, nxt, atr(h, l, c, 20))
    up = m.h >= lv_hi
    dn = m.l <= lv_lo
    # stop orders: fill at the level (or the open if it gaps through)
    long_px = np.where(up, np.maximum(m.o, lv_hi), np.nan)
    short_px = np.where(dn, np.minimum(m.o, lv_lo), np.nan)
    first_up = up & ~(pd.Series(up).groupby(m.day_id).cumsum().to_numpy() > 1)
    first_dn = dn & ~(pd.Series(dn).groupby(m.day_id).cumsum().to_numpy() > 1)
    for i in np.flatnonzero(first_up | first_dn):
        if np.isnan(lv_hi[i]) or np.isnan(nN[i]):
            continue
        d = 1 if first_up[i] else -1
        if first_up[i] and first_dn[i]:
            continue                                   # both in one bar: order unknown, skip
        px = long_px[i] if d > 0 else short_px[i]
        _place(sig, i, d, px - d * 2 * nN[i], np.nan, m.n, px=px)
    sig["exit_long"] = np.concatenate([[False], (m.l <= x_lo)[:-1]])
    sig["exit_short"] = np.concatenate([[False], (m.h >= x_hi)[:-1]])
    return sig


# ── R4 15-minute opening range, target = the range (Reddit r/algotrading, person-person12, 2026-10-22:
#    "plain 15 minute opening range breakout on NQ", "a target the size of the range"; +316 % 2022-2026,
#    -99 % 2016-2020). Range 09:30-09:45 New York; first M15 close beyond it before 12:00; stop the other side;
#    target one range from the entry; flat 15:45.
def orb15(m: Market):
    sig = blank(m)
    t, nyd = m.ny_min, _nyday(m)
    o0, o1 = 9 * 60 + 30, 9 * 60 + 45
    rng = t == o0                                         # the single M15 bar 09:30-09:45
    hi = pd.Series(nyd).map(pd.Series(m.h[rng], index=nyd[rng]).groupby(level=0).max()).to_numpy()
    lo = pd.Series(nyd).map(pd.Series(m.l[rng], index=nyd[rng]).groupby(level=0).min()).to_numpy()
    win = (t >= o1) & (t < 12 * 60)
    up, dn = win & (m.c > hi), win & (m.c < lo)
    out = index_at(m, 15 * 60 + 45, ny=True)
    used = set()
    for i in np.flatnonzero(up | dn):
        if nyd[i] in used or i + 1 >= m.n or nyd[i + 1] != nyd[i]:
            continue
        used.add(nyd[i])
        d = 1 if up[i] else -1
        r = hi[i] - lo[i]
        sl = lo[i] if d > 0 else hi[i]
        _place(sig, i + 1, d, sl, m.c[i] + d * r, out[i])
    return sig


# ── R5 Gotobi (Reddit r/Daytrading, yuravest 2026-08-14; Ito & Yamada NBER WP 22820): on days whose date is
#    divisible by 5 (weekend dates moved to the Friday before), buy USDJPY before the 09:55 Tokyo fix, out at
#    the fix. Fixed here: entry at the 06:00 (R5a) or 08:00 (R5b) Tokyo bar, out at the open of the 09:45
#    Tokyo bar (before the fix), stop 0.5 daily ATR (their tested stops 15-60 pips). Long only.
def _tokyo(m: Market):
    ny = pd.DatetimeIndex(m.t - pd.Timedelta(hours=7))
    jst = ny.tz_localize("America/New_York", ambiguous="NaT", nonexistent="shift_forward").tz_convert("Asia/Tokyo")
    return jst


def _gotobi_days(dates: pd.DatetimeIndex) -> set:
    out = set()
    for d in pd.date_range(dates.min().normalize(), dates.max().normalize(), freq="D"):
        if d.day % 5 == 0:
            g = d
            while g.weekday() >= 5:
                g -= pd.Timedelta(days=1)
            out.add(g.date())
    return out


def _gotobi(m: Market, start_hour: int):
    sig = blank(m)
    da = _daily_atr(m)
    jst = _tokyo(m)
    ok = ~jst.isna()
    jd = np.array([x.date() if x is not pd.NaT else None for x in jst])
    jmin = np.where(ok, jst.hour * 60 + jst.minute, -1)
    days = _gotobi_days(jst[ok].tz_localize(None))
    exit_bar = {}
    for i in np.flatnonzero(jmin == 9 * 60 + 45):
        exit_bar[jd[i]] = i
    for i in np.flatnonzero(jmin == start_hour * 60):
        if jd[i] not in days or jd[i] not in exit_bar or np.isnan(da[i]) or exit_bar[jd[i]] <= i:
            continue
        _place(sig, i, 1, m.o[i] - 0.5 * da[i], np.nan, exit_bar[jd[i]])
    return sig


def gotobi6(m):
    return _gotobi(m, 6)


def gotobi8(m):
    return _gotobi(m, 8)


# ── R6 Monday gap fill (Reddit r/FuturesTrading, GetEdgeful: "when price on Monday opens below Friday's closing
#    price, price on Monday retouched Friday's closing price 77% of the time", NQ). Trade it like
#    person-person12's gap test: at the Monday 09:30 New York bar, if it opens below Friday's 16:00 New York
#    price, buy; target Friday's 16:00 price; stop the same distance below; out 15:45. Long only (the claim).
def monday_gap(m: Market):
    sig = blank(m)
    t, wd, nyd = m.ny_min, m.ny_date.weekday.to_numpy(), _nyday(m)
    da = _daily_atr(m)
    fri_close = {}
    for i in np.flatnonzero((wd == 4) & (t == 16 * 60)):
        fri_close[nyd[i]] = m.o[i]                       # price at 16:00 New York (open of that bar)
    out = index_at(m, 15 * 60 + 45, ny=True)
    for i in np.flatnonzero((wd == 0) & (t == 9 * 60 + 30)):
        ref = fri_close.get(nyd[i] - 3)
        if ref is None or np.isnan(da[i]) or m.o[i] >= ref - 0.05 * da[i]:
            continue
        dist = ref - m.o[i]
        _place(sig, i, 1, m.o[i] - dist, ref, out[i])
    return sig


# ── R7 BTC "RSI(2) > ADX(2)" (Reddit r/algotrading, draderdim 2025-06-28, daily, long only, "robust across
#    BTCUSD, BTCEUR, ETHUSD", no costs in the post). Entry: close > SMA 50, close > EMA 7, RSI(2) > ADX(2);
#    exit: RSI(2) < ADX(2). Decided on the daily close, traded at the next open. Safety stop 3 daily ATR.
def rsi2_adx2(m: Market):
    from rules import adx, ema, rsi, sma
    sig = blank(m)
    b, nxt, o, h, l, c = _htf(m, "1D")
    r2, (a2, _, _) = rsi(c, 2), adx(h, l, c, 2)
    a14 = atr(h, l, c, 14)
    go = (c > sma(c, 50)) & (c > ema(c, 7)) & (r2 > a2)
    stop = r2 < a2
    for k in np.flatnonzero(go):
        i = nxt[k]
        if i >= m.n or np.isnan(a14[k]):
            continue
        _place(sig, i, 1, c[k] - 3 * a14[k], np.nan, m.n)
    sig["exit_long"] = to_m15(m.n, nxt, stop).astype(bool)
    return sig


# ── R8 Bitcoin "Sunday is best day to buy, Thursday to sell" (Reddit r/Bitcoin, hduynam99 2025-09-13).
#    Long at the first bar of Sunday (server day; Monday's open on markets closed on Sunday), out at the first
#    bar of Friday (after Thursday's close). Safety stop 3 daily ATR.
def sunday_thursday(m: Market):
    sig = blank(m)
    da = _daily_atr(m)
    wd = m.weekday
    first = np.concatenate([[True], m.day_id[1:] != m.day_id[:-1]])
    fri = np.flatnonzero(first & (wd == 4))
    done = set()
    for i in np.flatnonzero(first & ((wd == 6) | (wd == 0))):
        wk = m.day_id[i] + (1 if wd[i] == 6 else 0)      # key = the Monday of that week
        if wk in done or np.isnan(da[i]):
            continue
        k = np.searchsorted(fri, i)
        if k >= len(fri) or m.day_id[fri[k]] - m.day_id[i] > 6:
            continue
        done.add(wk)
        _place(sig, i, 1, m.o[i] - 3 * da[i], np.nan, fri[k])
    return sig


RULES = {"FRIDAY_RUSH": friday_rush, "OPEN_830": open_830, "TURTLE": turtle, "ORB15_RANGE": orb15,
         "GOTOBI_6": gotobi6, "GOTOBI_8": gotobi8, "MONDAY_GAP": monday_gap, "RSI2_ADX2": rsi2_adx2,
         "SUNDAY_THURSDAY": sunday_thursday}


# ── evaluation ────────────────────────────────────────────────────────────

def stats(df: pd.DataFrame):
    if df.empty:
        return dict(n=0)
    r = df["r"].to_numpy()
    n, mu, sd = len(r), r.mean(), r.std(ddof=1) if len(r) > 1 else np.nan
    t = mu / sd * np.sqrt(n) if sd and sd > 0 else np.nan
    from scipy.stats import t as tdist
    p = float(tdist.sf(t, n - 1)) if np.isfinite(t) else 1.0
    a, b = df[df["entry_time"] < SPLIT]["r"], df[df["entry_time"] >= SPLIT]["r"]
    months = max(1.0, (df["exit_time"].max() - df["entry_time"].min()).days / 30.44)
    return dict(n=n, win=float((r > 0).mean()), mean_r=float(mu), t=float(t), p=p, r_month=float(r.sum() / months),
                mean_a=float(a.mean()) if len(a) else np.nan, n_a=len(a),
                mean_b=float(b.mean()) if len(b) else np.nan, n_b=len(b))


def evaluate(rule: str, sym: str):
    m = Market(sym, tf="M15F")
    sig = RULES[rule](m)
    base = run(m, sig)
    s = stats(base)
    if s["n"]:
        s["mean_r_cost2"] = float(run(m, sig, spread_mult=2.0, slip_mult=2.0)["r"].mean())
        base.to_parquet(OUT / "trades" / f"{rule}_{sym}.parquet")
    return dict(rule=rule, sym=sym, **s)


def lookahead_check(rule: str, sym="XAUUSD", cut="2024-01-15"):
    """Signals on data cut at `cut` must equal the full-data signals on every bar before the cut (minus 2 days)."""
    full = Market(sym, tf="M15F")
    part = Market(sym, tf="M15F", end=cut)
    a, b = RULES[rule](full), RULES[rule](part)
    k = np.searchsorted(full.t.values, (pd.Timestamp(cut) - pd.Timedelta(days=3)).to_datetime64())
    for key in ("entry", "sl", "tp"):
        x, y = a[key][:k], b[key][:k]
        assert np.allclose(np.nan_to_num(x, nan=-9), np.nan_to_num(y, nan=-9)), (rule, key)
    print("look-ahead ok", rule)


if __name__ == "__main__":
    (OUT / "trades").mkdir(parents=True, exist_ok=True)
    rules = [a for a in sys.argv[1:] if a in RULES] or list(RULES)
    for rl in rules:
        lookahead_check(rl)
    if "--check" in sys.argv:
        sys.exit(0)
    rows = []
    for rl in rules:
        for s in SYMS:
            rows.append(evaluate(rl, s))
            r = rows[-1]
            print(rl, s, r.get("n"), round(r.get("mean_r", np.nan), 3), round(r.get("t", np.nan), 2), flush=True)
    prev = OUT / "results.json"
    old = json.load(open(prev)) if prev.exists() else []
    keep = [x for x in old if x["rule"] not in rules]
    json.dump(keep + rows, open(prev, "w"), indent=1, default=float)

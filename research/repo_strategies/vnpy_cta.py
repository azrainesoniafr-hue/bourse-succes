"""Three vn.py CTA rules (AtrRsi, BollChannel, KingKeltner) with their defaults, on the 18 FTMO symbols. Research only.

Run (trading-env, from the repo root, without -I: it imports the prop_strategies engine):
    python research/repo_strategies/vnpy_cta.py            # self-check, look-ahead check, all rules, verdicts
    python research/repo_strategies/vnpy_cta.py --check    # checks only
Rules and verdict criteria: PLAN.md (written before running). Nothing here touches the bot's strategies.
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from numba import njit
from numpy.lib.stride_tricks import sliding_window_view

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE.parent / "prop_strategies"))
sys.path.insert(0, str(HERE.parent / "social_strategies"))
from engine import Market, frame  # noqa: E402
from rules import atr, rsi, sma  # noqa: E402
from social import SYMS, stats  # noqa: E402

OUT = HERE / "results"
DATA = HERE.parent / "prop_strategies" / "data"
WARMUP = 100          # vn.py's ArrayManager trades after 100 bars


def load(sym: str, tf: str, end=None) -> Market:
    """M15 from the FTMO npz; M1 and M5 built from the same FTMO M1 csv through a temporary npz."""
    if tf == "M15":
        return Market(sym, tf="M15F", end=end)
    df = pd.read_csv(ROOT / "backtest-data" / "m1" / f"{sym}_M1.csv.gz", usecols=[0, 1, 2, 3, 4])
    df.index = pd.to_datetime(df.pop("time"), format="%Y%m%d %H%M%S")
    if tf == "M5":
        r = df.resample("5min", label="left", closed="left")
        df = pd.DataFrame({"open": r["open"].first(), "high": r["high"].max(), "low": r["low"].min(),
                           "close": r["close"].last()}).dropna()
    tmp = DATA / f"{sym}_TMP{tf}.npz"
    np.savez(tmp, t=df.index.values.astype("datetime64[ns]").astype(np.int64),
             o=df["open"].values, h=df["high"].values, l=df["low"].values, c=df["close"].values)
    try:
        return Market(sym, tf=f"TMP{tf}", end=end)
    finally:
        tmp.unlink()


@njit(cache=True)
def _simulate_trail(o, h, l, spread, slip, entry, entry_px, pct, dist, block):
    """One position at a time, stop moved after every closed bar as vn.py does: long stop = highest high since
    the bar before entry x (1 - pct) - dist[bar]; short = lowest low x (1 + pct) + dist[bar], checked on the ask.
    Same outputs as engine._simulate; risk = distance to the first stop."""
    n = len(o)
    out_e = np.empty(n, np.int64)
    out_x = np.empty(n, np.int64)
    out_d = np.empty(n, np.int8)
    out_ep = np.empty(n)
    out_xp = np.empty(n)
    out_risk = np.empty(n)
    out_mae = np.empty(n)
    out_why = np.empty(n, np.int8)        # 1 stop, 5 end of data
    k = 0
    pos = 0
    e_i = 0
    e_px = 0.0
    p_sl = 0.0
    risk0 = 0.0
    ext = 0.0
    mae = 0.0
    half = slip / 2.0
    for i in range(1, n):
        if pos == 0 and entry[i] != 0 and not block[i]:
            d = entry[i]
            level = o[i] if np.isnan(entry_px[i]) else entry_px[i]
            if d > 0:
                x0 = max(h[i - 1], level)
                sl = x0 * (1.0 - pct) - dist[i - 1]
                ok = sl < level
                px = level + spread[i] + half
            else:
                x0 = min(l[i - 1], level)
                sl = x0 * (1.0 + pct) + dist[i - 1]
                ok = sl > level + spread[i]
                px = level - half
            if ok:
                pos = d; e_i = i; e_px = px; p_sl = sl; ext = x0; mae = 0.0
                risk0 = (px - sl) if d > 0 else (sl - px)
        if pos != 0:
            if pos > 0:
                adverse = e_px - l[i]
                hit = l[i] <= p_sl
            else:
                adverse = (h[i] + spread[i]) - e_px
                hit = h[i] + spread[i] >= p_sl
            mae_prev = mae
            if adverse > mae:
                mae = adverse
            if hit:
                if pos > 0:
                    xp = (min(o[i], p_sl) if i > e_i else p_sl) - half
                else:
                    xp = (max(o[i] + spread[i], p_sl) if i > e_i else p_sl) + half
                loss = (e_px - xp) if pos > 0 else (xp - e_px)
                mae = max(mae_prev, loss)
                out_e[k] = e_i; out_x[k] = i; out_d[k] = pos; out_ep[k] = e_px; out_xp[k] = xp
                out_risk[k] = risk0; out_mae[k] = mae; out_why[k] = 1
                k += 1
                pos = 0
            elif pos > 0:
                ext = max(ext, h[i])
                p_sl = ext * (1.0 - pct) - dist[i]
            else:
                ext = min(ext, l[i])
                p_sl = ext * (1.0 + pct) + dist[i]
    if pos != 0:
        i = n - 1
        out_e[k] = e_i; out_x[k] = i; out_d[k] = pos; out_ep[k] = e_px
        out_xp[k] = o[i] - half if pos > 0 else o[i] + spread[i] + half
        out_risk[k] = risk0; out_mae[k] = mae; out_why[k] = 5
        k += 1
    return out_e[:k], out_x[:k], out_d[:k], out_ep[:k], out_xp[:k], out_risk[:k], out_mae[:k], out_why[:k]


def run_trail(m: Market, sig: dict, spread_mult=1.0, slip_mult=1.0, swap=True) -> pd.DataFrame:
    res = _simulate_trail(m.o, m.h, m.l, m.spread * spread_mult, m.slip * slip_mult, sig["entry"].astype(np.int8),
                          sig["entry_px"], float(sig["pct"]), sig["dist"], m.news_block())
    return frame(m, res, swap)


# ── the rules ─────────────────────────────────────────────────────────────

def _prev(x):
    """Value of the closed bar before each bar (NaN on the first)."""
    return np.concatenate([[np.nan], np.asarray(x, dtype=float)[:-1]])


def cci(h, l, c, n):
    tp = (h + l + c) / 3.0
    w = sliding_window_view(tp, n)
    mean = w.mean(axis=1)
    md = np.abs(w - mean[:, None]).mean(axis=1)
    out = np.full(len(tp), np.nan)
    with np.errstate(divide="ignore", invalid="ignore"):
        out[n - 1:] = (tp[n - 1:] - mean) / (0.015 * md)
    return out


def _stop_orders(m: Market, up, dn, want_long, want_short):
    """Stop orders at up / dn (levels of the bar before) valid for one bar; both touched -> the side nearer the open."""
    up, dn = _prev(up), _prev(dn)
    want_long, want_short = _prev(want_long) > 0, _prev(want_short) > 0
    hit_l = want_long & (m.h >= up)
    hit_s = want_short & (m.l <= dn)
    go_l = hit_l & (~hit_s | (np.abs(m.o - up) <= np.abs(m.o - dn)))
    go_s = hit_s & ~go_l
    entry = np.where(go_l, 1, np.where(go_s, -1, 0)).astype(np.int8)
    px = np.where(go_l, np.maximum(m.o, up), np.where(go_s, np.minimum(m.o, dn), np.nan))
    entry[:WARMUP] = 0
    return entry, px


def atr_rsi(m: Market):
    """V1 AtrRsiStrategy: ATR(22) above its 10-value mean, RSI(5) > 66 buy / < 34 sell at the next open; 0.8 % trail."""
    a = atr(m.h, m.l, m.c, 22)
    r = rsi(m.c, 5)
    live = a > sma(a, 10)
    go = np.where(live & (r > 66), 1, np.where(live & (r < 34), -1, 0))
    entry = np.zeros(m.n, np.int8)
    entry[1:] = go[:-1]
    entry[:WARMUP] = 0
    return {"entry": entry, "entry_px": np.full(m.n, np.nan), "pct": 0.008, "dist": np.zeros(m.n)}


def boll_channel(m: Market):
    """V2 BollChannelStrategy: CCI(10) sign picks a stop order at Bollinger(18, 3.4); stop = extreme -/+ 5.2 ATR(30)."""
    mid = sma(m.c, 18)
    sd = pd.Series(m.c).rolling(18).std(ddof=0).to_numpy()
    k = cci(m.h, m.l, m.c, 10)
    entry, px = _stop_orders(m, mid + 3.4 * sd, mid - 3.4 * sd, k > 0, k < 0)
    return {"entry": entry, "entry_px": px, "pct": 0.0, "dist": np.nan_to_num(5.2 * atr(m.h, m.l, m.c, 30))}


def king_keltner(m: Market):
    """V3 KingKeltnerStrategy: OCO stop orders at Keltner(11, 1.6) bands; 0.8 % trailing stop."""
    mid, a = sma(m.c, 11), atr(m.h, m.l, m.c, 11)
    yes = np.ones(m.n)
    entry, px = _stop_orders(m, mid + 1.6 * a, mid - 1.6 * a, yes, yes)
    return {"entry": entry, "entry_px": px, "pct": 0.008, "dist": np.zeros(m.n)}


RULES = {"ATR_RSI": atr_rsi, "BOLL_CHANNEL": boll_channel, "KING_KELTNER": king_keltner}
TF = {"ATR_RSI": "M1", "BOLL_CHANNEL": "M15", "KING_KELTNER": "M5"}
MIN_TRADES = {"ATR_RSI": 100, "BOLL_CHANNEL": 30, "KING_KELTNER": 100}


# ── checks ────────────────────────────────────────────────────────────────

def self_check():
    t = pd.date_range("2024-01-02 10:00", periods=6, freq="15min")
    m = Market.__new__(Market)
    m.name, m.t, m.n = "EURUSD", t, 6
    m.spread = np.zeros(6); m.slip = 0.0; m.comm_px = 0.0; m.usd_to_px = 1e-5
    m.day_id = np.zeros(6, dtype=np.int64)
    m.news_block = lambda: np.zeros(6, dtype=bool)
    m.o = np.array([1.0, 1.0, 1.0, 1.04, 1.0, 1.0])
    m.h = np.array([1.0, 1.0, 1.05, 1.04, 1.0, 1.0])
    m.l = np.array([1.0, 1.0, 1.0, 1.03, 1.0, 1.0])
    m.c = m.o.copy()
    one = np.zeros(6, np.int8); one[1] = 1
    flat = {"entry_px": np.full(6, np.nan), "dist": np.zeros(6)}
    # long 1.00 with a 1 % trail: bar 2 makes 1.05, the stop moves to 1.0395, bar 3 trades through it -> +3.95 R
    df = run_trail(m, {"entry": one, "pct": 0.01, **flat}, swap=False)
    assert len(df) == 1 and df["why"].iloc[0] == 1 and abs(df["r"].iloc[0] - 3.95) < 1e-9, df
    # the signal bar spiked to 1.02: the first stop 1.0098 is above the 1.00 entry -> no trade
    m.h[0] = 1.02
    assert run_trail(m, {"entry": one, "pct": 0.01, **flat}, swap=False).empty
    # short 1.00, stop = lowest low + 0.02: bar 1 low 0.97 -> stop 0.99; bar 2 opens 0.98 and reaches 1.0 -> +0.5 R
    m.h = np.array([1.0, 1.0, 1.0, 1.0, 1.0, 1.0])
    m.l = np.array([1.0, 0.97, 0.98, 1.0, 1.0, 1.0])
    m.o = np.array([1.0, 1.0, 0.98, 1.0, 1.0, 1.0])
    short = np.zeros(6, np.int8); short[1] = -1
    df = run_trail(m, {"entry": short, "pct": 0.0, "entry_px": np.full(6, np.nan), "dist": np.full(6, 0.02)}, swap=False)
    assert len(df) == 1 and abs(df["r"].iloc[0] - 0.5) < 1e-9, df
    print("trailing simulator ok")


def lookahead_check(rule: str, sym="XAUUSD", cut="2024-01-15"):
    """Entries, levels and stop distances on data cut at `cut` equal the full-data ones up to 3 days before it."""
    full, part = load(sym, TF[rule]), load(sym, TF[rule], end=cut)
    a, b = RULES[rule](full), RULES[rule](part)
    k = np.searchsorted(full.t.values, (pd.Timestamp(cut) - pd.Timedelta(days=3)).to_datetime64())
    for key in ("entry", "entry_px", "dist"):
        assert np.allclose(np.nan_to_num(a[key][:k], nan=-9), np.nan_to_num(b[key][:k], nan=-9)), (rule, key)
    print("look-ahead ok", rule)


# ── run and verdicts ──────────────────────────────────────────────────────

def evaluate(rule: str, sym: str) -> dict:
    m = load(sym, TF[rule])
    sig = RULES[rule](m)
    base = run_trail(m, sig)
    s = stats(base)
    if s["n"]:
        s["mean_r_cost2"] = float(run_trail(m, sig, spread_mult=2.0, slip_mult=2.0)["r"].mean())
        base.to_pickle(OUT / "trades" / f"{rule}_{sym}.pkl")
    return dict(rule=rule, sym=sym, **s)


def verdicts(rows: list, min_trades=None) -> pd.DataFrame:
    """PLAN.md criteria; Holm step-down over every pair, the ones without trades included."""
    v = pd.DataFrame(rows)
    v["p"] = v["p"].fillna(1.0) if "p" in v else 1.0
    order = v["p"].sort_values().index
    holm = pd.Series(False, index=v.index)
    for rank, idx in enumerate(order):
        if v.at[idx, "p"] >= 0.05 / (len(v) - rank):
            break
        holm[idx] = True
    enough = v["n"] >= v["rule"].map(min_trades or MIN_TRADES)
    positive = (v.get("mean_r", 0) > 0) & (v.get("mean_a", 0) > 0) & (v.get("mean_b", 0) > 0) & (v.get("mean_r_cost2", 0) > 0)
    v["verdict"] = np.where(enough & positive & holm, "profitable",
                            np.where(enough & positive, "positive, not proven", "no"))
    return v


if __name__ == "__main__":
    (OUT / "trades").mkdir(parents=True, exist_ok=True)
    self_check()
    for rl in RULES:
        lookahead_check(rl)
    if "--check" in sys.argv:
        sys.exit(0)
    rows = []
    for rl in RULES:
        for s in SYMS:
            rows.append(evaluate(rl, s))
            r = rows[-1]
            print(rl, s, r.get("n"), round(r.get("mean_r", np.nan), 3), round(r.get("t", np.nan), 2), flush=True)
    json.dump(rows, open(OUT / "results.json", "w"), indent=1, default=float)
    v = verdicts(rows)
    v.to_csv(OUT / "verdicts.csv", index=False)
    print(v[["rule", "sym", "n", "mean_r", "t", "p", "mean_a", "mean_b", "mean_r_cost2", "verdict"]].round(3).to_string())

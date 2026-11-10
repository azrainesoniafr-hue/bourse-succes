"""Audit of the backtest, asked by the owner on 2026-11-10 ("it looks skewed; a 1:3 trade makes 3 %"). Research only.

1. One position per symbol: in every saved trade list, and in the portfolio that mixes strategies on a symbol.
2. The engine against a second, plain trade-by-trade replay of the same orders.
3. Controls: random entries at 1:3 must give 0 R and 25 % wins before costs; entries that know the future must win.
4. What a 1:3 target earned in the study's own trades.
5. The same strategies on FTMO's own M15 bars and on HistData, same months.
    python audit.py
"""
import json

import numpy as np
import pandas as pd

from analysis import DEFAULTS, HERE, SYMBOLS, default_combo, grids, load_trades
from data_prep import OLD
from engine import Market, run
from rules import STRATEGIES, atr, blank
from scalp import RULES, free
from year2026 import END, Y26, describe

SPAN = (pd.Timestamp("2013-01-01"), pd.Timestamp("2026-10-31"))


# ── 1. one position per symbol ────────────────────────────────────────────

def overlaps(tr, by=("combo",)):
    """Trades that open before the previous trade of the same list has closed."""
    tr = tr.sort_values([*by, "entry_time"])
    same = np.ones(len(tr) - 1, dtype=bool)
    for k in by:
        same &= tr[k].to_numpy()[1:] == tr[k].to_numpy()[:-1]
    return int((same & (tr["entry_time"].to_numpy()[1:] < tr["exit_time"].to_numpy()[:-1])).sum())


def one_per_symbol(tr):
    """A trade is refused while another one is open on the same symbol (first come, first served)."""
    tr = tr.sort_values("entry_time")
    keep, busy = [], {}
    for t0, t1, s in zip(tr["entry_time"], tr["exit_time"], tr["symbol"]):
        ok = s not in busy or t0 >= busy[s]
        keep.append(ok)
        if ok:
            busy[s] = t1
    return tr[np.array(keep, dtype=bool)]


def part1():
    print("1. ONE POSITION PER SYMBOL")
    g = grids()
    n_lists = n_trades = bad = 0
    for name in g:
        for sym in SYMBOLS:
            tr = load_trades(name, sym)
            n_lists += tr["combo"].nunique()
            n_trades += len(tr)
            bad += overlaps(tr)
    extra = sorted((HERE / "data" / "trades_leads").glob("*.pkl")) + sorted((HERE / "data" / "trades_scalp").glob("*_base.pkl"))
    for f in extra:
        tr = pd.read_pickle(f).assign(combo=0)
        n_lists, n_trades, bad = n_lists + 1, n_trades + len(tr), bad + overlaps(tr)
    print(f"   {n_lists} settings, {n_trades:,} trades: {bad} trade opened while another of the same setting was open")
    # the one result that mixed several strategies on a symbol: the study's 18 frozen pairs traded together on 2026
    final = json.load(open(HERE / "results" / "phase4_meta.json"))["configs"]
    parts = []
    for sym, d in final.items():
        for name, p in d.items():
            c = next(i for i, q in enumerate(g[name]) if json.loads(json.dumps(q)) == p)
            t = load_trades(name, sym).query("combo == @c")
            parts.append(t[(t["entry_time"] >= Y26) & (t["entry_time"] < END)].assign(symbol=sym, pair=f"{name} {sym}"))
    allf = pd.concat(parts).sort_values("entry_time")
    ruled = one_per_symbol(allf)
    print(f"   18 frozen pairs together on 2026: {len(allf)} trades, {overlaps(allf, by=('symbol',))} opened while the symbol "
          f"was busy; with the rule {len(ruled)} trades are left")
    rows = []
    for label, t in (("as reported (several strategies may hold one symbol)", allf), ("one trade per symbol at a time", ruled)):
        for risk in (1.0, 0.5):
            rows.append({"portfolio": label, "risk_pct": risk, **describe(t, risk)})
    P = pd.DataFrame(rows)
    P.to_csv(HERE / "results" / "audit_one_per_symbol.csv", index=False)
    print(P[["portfolio", "risk_pct", "trades", "status", "total_pct", "mean_month_pct", "worst_month_pct", "best_month_pct"]]
          .round(2).to_string(index=False))


# ── 2. a second implementation of the fills ───────────────────────────────

def slow_run(m, sig):
    """The engine's rules written again as a plain walk, one trade after the other. Rows: entry bar, exit bar,
    direction, entry price, exit price, reason (1 stop, 2 target, 3 time, 4 signal, 5 end of data)."""
    n, half, sp = m.n, m.slip / 2, m.spread
    nan = np.full(n, np.nan)
    entry, epx, sl, tp = sig["entry"], sig.get("entry_px", nan), sig["sl"], sig.get("tp", nan)
    xat = sig.get("exit_at", np.full(n, n))
    xl, xs = sig.get("exit_long", np.zeros(n, bool)), sig.get("exit_short", np.zeros(n, bool))
    cap, block = int(sig.get("max_per_day", 1)), sig["block"]
    rows, i, day, taken = [], 0, None, 0
    while i < n:
        d = int(entry[i])
        if d == 0 or block[i]:
            i += 1
            continue
        if m.day_id[i] != day:
            day, taken = m.day_id[i], 0
        pending = not np.isnan(epx[i])                       # a stop or limit order filled inside the bar
        px = (epx[i] if pending else m.o[i]) + (sp[i] + half if d > 0 else -half)
        stop, target = sl[i], tp[i]
        if taken >= cap or xat[i] <= i or not (px - stop) * d > 0 or (not np.isnan(target) and (target - px) * d <= 0):
            i += 1
            continue
        taken += 1
        j = i
        while True:
            if j == n:
                rows.append((i, n - 1, d, px, m.o[n - 1] - half if d > 0 else m.o[n - 1] + sp[n - 1] + half, 5))
                i = n
                break
            ask = 0.0 if d > 0 else sp[j]                    # a short is closed on the ask
            if j > i and (j >= xat[i] or (xl[j] if d > 0 else xs[j])):
                rows.append((i, j, d, px, m.o[j] + ask - d * half, 3 if j >= xat[i] else 4))
                i = j                                        # flat at the open: bar j may take a new order
                break
            lo, hi, opn = m.l[j] + ask, m.h[j] + ask, m.o[j] + ask
            stopped = lo <= stop if d > 0 else hi >= stop
            reached = not (pending and j == i) and not np.isnan(target) and (hi >= target if d > 0 else lo <= target)
            if stopped or reached:                           # both in one bar: the stop is taken
                level = stop if stopped else target
                if j > i:                                    # a gap beyond the level fills at the open
                    level = min(opn, level) if (d > 0) == stopped else max(opn, level)
                rows.append((i, j, d, px, level - d * half, 1 if stopped else 2))
                i = j + 1
                break
            j += 1
    return pd.DataFrame(rows, columns=["e", "x", "dir", "entry", "exit", "why"])


def part2():
    print("\n2. ENGINE AGAINST A SECOND, PLAIN REPLAY OF THE SAME ORDERS")
    total = diff = 0
    jobs = [(name, sym, "M15", "2024-01-01") for name in STRATEGIES for sym in ("EURUSD", "XAUUSD", "US100")]
    jobs += [("vwap_trend", "US100", "M1", "2025-10-01"), ("orb5", "US100", "M1", "2024-01-01"),
             ("ema_stoch", "XAUUSD", "M1F", "2026-05-01"), ("ema_stoch", "EURUSD", "M1F", "2026-05-01"),
             ("ema_rsi", "XAUUSD", "M1F", "2026-01-01")]
    markets = {}
    for name, sym, tf, start in jobs:
        key = (sym, tf, start)
        if key not in markets:
            markets[key] = Market(sym, start, "2026-10-31", tf)
        m = markets[key]
        if name in STRATEGIES:
            sig = STRATEGIES[name][0](m, grids()[name][default_combo(name)])
            sig["block"] = m.news_block()
        else:
            sig = RULES[name](m)
        fast, slow = run(m, sig, swap=False), slow_run(m, sig)
        same = len(fast) == len(slow) and all(np.allclose(fast[k].to_numpy(float), slow[k].to_numpy(float), rtol=0, atol=1e-9)
                                              for k in slow.columns)
        total += len(fast)
        diff += 0 if same else 1
        if not same:
            print(f"   DIFFERENT: {name} {sym} {tf}: engine {len(fast)} trades, replay {len(slow)}")
    print(f"   {len(jobs)} strategy-symbol runs, {total:,} trades: {diff} run differs (entry bar, exit bar, direction, "
          f"entry price, exit price and exit reason compared trade by trade)")


# ── 3. controls ───────────────────────────────────────────────────────────

def control(m, kind, seed=7, every=40, look=96):
    """Entries at random bars, stop 2 x ATR14 (M15), target 3 x the risk, no time exit. kind: 'random' direction,
    or 'future' = the direction of the next 24 hours, read in advance on purpose."""
    rng = np.random.default_rng(seed)
    sig = blank(m)
    sig["max_per_day"], sig["block"] = 10_000, np.zeros(m.n, dtype=bool)
    i = np.flatnonzero(rng.random(m.n) < 1 / every)
    i = i[(i > 100) & (i < m.n - look)]
    d = rng.choice([-1, 1], len(i)) if kind == "random" else np.sign(m.c[i + look] - m.o[i]).astype(int)
    fill = np.where(d > 0, m.o[i] + m.spread[i] + m.slip / 2, m.o[i] - m.slip / 2)
    risk = 2 * atr(m.h, m.l, m.c, 14)[i - 1]
    sig["entry"][i], sig["sl"][i], sig["tp"][i] = d, fill - d * risk, fill + d * 3 * risk
    return sig


def part3():
    print("\n3. CONTROLS: stop 2 ATR, target 3 x the risk (1:3), 2013-01 to 2026-10, M15")
    rows = []
    for sym in ("EURUSD", "XAUUSD", "US100"):
        m = Market(sym, *SPAN)
        for kind in ("random", "future"):
            for costs, mk in (("none", free(m)), ("FTMO", m)):
                tr = pd.concat([run(mk, control(mk, kind, seed), swap=False) for seed in range(10)])   # 10 draws
                r = tr["r"].to_numpy()
                rows.append({"symbol": sym, "entries": kind, "costs": costs, "trades": len(tr),
                             "target_pct": 100 * (tr["why"] == 2).mean(), "stop_pct": 100 * (tr["why"] == 1).mean(),
                             "avg_r_target": tr.loc[tr["why"] == 2, "r"].mean(), "avg_r_stop": tr.loc[tr["why"] == 1, "r"].mean(),
                             "expectancy_r": r.mean(), "t_stat": r.mean() / (r.std(ddof=1) / np.sqrt(len(r)))})
    C = pd.DataFrame(rows)
    C.to_csv(HERE / "results" / "audit_controls.csv", index=False)
    print(C.round(3).to_string(index=False))


# ── 4. the 1:3 settings of the study ──────────────────────────────────────

def part4():
    print("\n4. THE STUDY'S OWN SETTINGS WITH A 1:3 TARGET, 7 symbols, 2013-01 to 2026-10, FTMO costs")
    rows = []
    for name, params in grids().items():
        combos = [i for i, p in enumerate(params) if p.get("rr") == 3.0]
        if not combos:
            continue
        tr = pd.concat([load_trades(name, s).assign(symbol=s) for s in SYMBOLS])
        tr = tr[tr["combo"].isin(combos) & (tr["entry_time"] >= SPAN[0]) & (tr["entry_time"] < SPAN[1])]
        hit, stop = tr["why"] == 2, tr["why"] == 1
        w, l = tr.loc[hit, "r"].mean(), tr.loc[stop, "r"].mean()
        rows.append({"strategy": name, "settings": len(combos) * len(SYMBOLS), "trades": len(tr),
                     "target_pct": 100 * hit.mean(), "stop_pct": 100 * stop.mean(), "other_exit_pct": 100 * (~hit & ~stop).mean(),
                     "avg_r_target": w, "avg_r_stop": l, "avg_r_other": tr.loc[~hit & ~stop, "r"].mean(),
                     "expectancy_r": tr["r"].mean(), "targets_needed_pct": 100 * -l / (w - l)})
    T = pd.DataFrame(rows)
    T.to_csv(HERE / "results" / "audit_rr3.csv", index=False)
    print(T.round(3).to_string(index=False))
    print("   targets_needed_pct: share of trades that must reach the target for zero profit if every trade ended at its stop or its target")


# ── 5. FTMO's own bars against HistData ───────────────────────────────────

def part5():
    print("\n5. SAME STRATEGIES, SAME MONTHS: FTMO M15 bars (terminal) against HistData M15 bars")
    rows = []
    for sym, mt5 in (("EURUSD", "EURUSD"), ("GBPUSD", "GBPUSD"), ("XAUUSD", "XAUUSD"), ("US100", "US100.cash")):
        d = pd.DataFrame(json.load(open(OLD / "mt5data" / f"{mt5}_M15.json")))
        np.savez_compressed(HERE / "data" / f"{sym}_M15FTMO.npz", t=d["time"].to_numpy().astype(np.int64) * 10**9,
                            o=d["open"].to_numpy(float), h=d["high"].to_numpy(float), l=d["low"].to_numpy(float), c=d["close"].to_numpy(float))
        start = pd.to_datetime(d["time"].iloc[0], unit="s").normalize() + pd.Timedelta(days=1)
        end = min(pd.to_datetime(d["time"].iloc[-1], unit="s").normalize(), pd.Timestamp("2026-10-31"))
        warm = start + pd.Timedelta(days=45)                 # daily and 4-hour indicators need history on both sides
        a, b = Market(sym, start, end), Market(sym, start, end, "M15FTMO")
        print(f"   {sym}: {start.date()} to {end.date()}, {a.n} HistData bars, {b.n} FTMO bars, trades counted from {warm.date()}")
        for name, (fn, params) in STRATEGIES.items():
            out = []
            for m in (a, b):
                sig = fn(m, DEFAULTS[name])
                sig["block"] = m.news_block()
                tr = run(m, sig)
                out.append(tr[tr["entry_time"] >= warm] if len(tr) else tr)
            h, f = out
            both = h.merge(f, on=["entry_time", "dir"], suffixes=("_h", "_f")) if len(h) and len(f) else pd.DataFrame()
            rows.append({"symbol": sym, "strategy": name, "trades_histdata": len(h), "trades_ftmo": len(f), "same_entry": len(both),
                         "net_r_histdata": h["r"].sum() if len(h) else 0.0, "net_r_ftmo": f["r"].sum() if len(f) else 0.0,
                         "net_r_same_h": both["r_h"].sum() if len(both) else 0.0, "net_r_same_f": both["r_f"].sum() if len(both) else 0.0,
                         "abs_diff_r": (both["r_h"] - both["r_f"]).abs().sum() if len(both) else 0.0})
    F = pd.DataFrame(rows)
    F.to_csv(HERE / "results" / "audit_ftmo_bars.csv", index=False)
    num = ["trades_histdata", "trades_ftmo", "same_entry", "net_r_histdata", "net_r_ftmo", "net_r_same_h", "net_r_same_f", "abs_diff_r"]
    for by in ("symbol", "strategy"):
        g = F.groupby(by)[num].sum()
        g["exp_r_histdata"], g["exp_r_ftmo"] = g["net_r_histdata"] / g["trades_histdata"], g["net_r_ftmo"] / g["trades_ftmo"]
        g["mean_abs_diff_r"] = g["abs_diff_r"] / g["same_entry"]
        print(g.drop(columns="abs_diff_r").round(3).to_string())
    t = F[num].sum()
    print(f"   all: HistData {t['trades_histdata']:.0f} trades, {t['net_r_histdata'] / t['trades_histdata']:+.3f} R per trade; "
          f"FTMO {t['trades_ftmo']:.0f} trades, {t['net_r_ftmo'] / t['trades_ftmo']:+.3f} R per trade; "
          f"{t['same_entry']:.0f} trades entered on the same bar in the same direction: {t['net_r_same_h']:+.1f} R on HistData, "
          f"{t['net_r_same_f']:+.1f} R on FTMO bars, mean gap {t['abs_diff_r'] / t['same_entry']:.3f} R")


if __name__ == "__main__":
    pd.set_option("display.width", 250)
    part1(), part2(), part3(), part4(), part5()

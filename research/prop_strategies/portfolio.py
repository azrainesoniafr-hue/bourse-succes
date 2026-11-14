"""Best symbols per strategy, the bot's 3-position rule, and target / stop / entry patterns. Research only.

Rules, windows and verdicts were written in PLAN.md ("Extension of 2026-11-11") and committed (9182951) before
this file ran.
    python portfolio.py --build     M1 bars of the 9 symbols (full day, and the New York cash session for US500)
    python portfolio.py --check     replay = engine, the position rule, the limit entry, on hand cases
    python portfolio.py             everything, saved under results/ and data/portfolio/
"""
import collections
import glob
import json
import sys

import numpy as np
import pandas as pd
from numba import njit

from analysis import DEFAULTS, HERE, deflated_sharpe, ftmo_day, metrics, save_json
from engine import Market, run
from correlation_manager import correlation_manager as CORR   # the bot's own table (backend/ is on the path)

SYMS = ["EURUSD", "GBPUSD", "USDJPY", "EURJPY", "GBPJPY", "XAUUSD", "XAGUSD", "US100", "US500"]
SPLIT, END = pd.Timestamp("2023-11-12"), pd.Timestamp("2026-10-31")
BOT_DIR = HERE.parent / "regime_orderflow" / "data" / "bot_trades"
# first universe: HistData 2012-2026; --ftmo: the owner's 18 symbols on FTMO's M15 bars (PLAN.md, second universe)
TF15, OUTDIR, SUFFIX, TRIALS_BEFORE, INDEX_SYMS, FTMO = "M15", "portfolio", "", 2615, ("US100", "US500"), False
CASH = {"US100", "US500", "US30", "USOIL", "UKOIL"}


def use_ftmo():
    global SYMS, SPLIT, END, BOT_DIR, TF15, OUTDIR, SUFFIX, TRIALS_BEFORE, INDEX_SYMS, FTMO
    SYMS = ["EURUSD", "GBPUSD", "USDJPY", "EURJPY", "GBPJPY", "XAUUSD", "XAGUSD", "US100", "US500", "USOIL", "UKOIL",
            "US30", "BTCUSD", "AUDUSD", "USDCAD", "USDCHF", "NZDUSD", "AUDJPY"]
    SPLIT, END = pd.Timestamp("2024-11-18"), pd.Timestamp("2026-11-07")
    BOT_DIR = HERE.parent / "regime_orderflow" / "data" / "bot_trades_ftmo"
    TF15, OUTDIR, SUFFIX, TRIALS_BEFORE, INDEX_SYMS, FTMO = "M15MT5", "portfolio_ftmo", "_ftmo", 2938, ("US100", "US500", "US30"), True


def ftmo_spreads():
    """Spread per server hour of the new symbols: the larger of the bot's base spread and FTMO's bars (PLAN.md)."""
    from engine import ENGINE_SYMBOL, SYMBOL_EXECUTION
    path = HERE / "data" / "spread_by_hour.json"
    prof, measured = json.load(open(path)), json.load(open(HERE / "data" / "spread_ftmo_m15.json"))
    for name, hours in measured.items():
        if name not in prof:
            spec = SYMBOL_EXECUTION[ENGINE_SYMBOL[name]]
            prof[name] = [max(spec["spread_pips"] * spec["pip_size"], h) for h in hours]
    json.dump(prof, open(path, "w"), indent=1)
    print("spread profiles:", sorted(prof))
BOT_SKIP = {"SMC_ICT", "SMC_ICT_LIQUIDITY", "SMC_ICT_BOOST", "ICHIMOKU_XAU_H1"}
MIN_TRADES, MIN_T = 50, 1.0
RISK = 1.0
SL_K = (0.5, 0.75, 1.25, 1.5, 2.0)
TP_T = (0.5, 0.75, 1.5, 2.0)
TP_R = (1.0, 2.0, 3.0)
LIM_E = (0.1, 0.25, 0.5)
HD = {"GBPUSD": ("GBPUSD", "GBPUSD"), "USDJPY": ("USDJPY", "USDJPY"), "EURJPY": ("EURJPY", "EURJPY"),
      "GBPJPY": ("GBPJPY", "GBPJPY"), "XAGUSD": ("XAGUSD", "XAGUSD"), "US500": ("SPXUSD", "US500")}


# ── path replay: same fills as engine.py, any stop / target / entry ──────────

@njit(cache=True)
def _one(o, h, l, sp, half, s, cap, d, p0, stop, tgt, fresh):
    n = len(o)
    mfe = 0.0
    mae = 0.0
    early = 0.0
    j = s
    while j < n:
        if j >= cap:
            return (o[j] - half if d > 0 else o[j] + sp[j] + half), 3, j, mfe, mae, early
        if d > 0:
            adv, fav = p0 - l[j], h[j] - p0
            hit_sl = l[j] <= stop
            hit_tp = (not np.isnan(tgt)) and h[j] >= tgt and not (fresh and j == s)
        else:
            adv, fav = h[j] + sp[j] - p0, p0 - l[j] - sp[j]
            hit_sl = h[j] + sp[j] >= stop
            hit_tp = (not np.isnan(tgt)) and l[j] + sp[j] <= tgt and not (fresh and j == s)
        if hit_sl:
            if d > 0:
                px = (min(o[j], stop) if j > s else stop) - half
            else:
                px = (max(o[j] + sp[j], stop) if j > s else stop) + half
            loss = d * (p0 - px)
            mae = max(mae, loss)
            if j < s + 4:
                early = max(early, loss)
            return px, 1, j, mfe, mae, early
        mae = max(mae, adv)
        if j < s + 4:
            early = max(early, adv)
        mfe = max(mfe, fav)
        if hit_tp:
            if d > 0:
                px = (max(o[j], tgt) if j > s else tgt) - half
            else:
                px = (min(o[j] + sp[j], tgt) if j > s else tgt) + half
            return px, 2, j, mfe, mae, early
        j += 1
    return (o[n - 1] - half if d > 0 else o[n - 1] + sp[n - 1] + half), 5, n - 1, mfe, mae, early


@njit(cache=True)
def replay(o, h, l, sp, half, comm, s, cap, d, p0, stop, tgt, fresh, r0):
    """Net result in units of r0 (the original stop distance), exit reason, and the excursions."""
    k = len(s)
    n = len(o)
    r = np.empty(k)
    why = np.empty(k, np.int8)
    mfe = np.empty(k)
    mae = np.empty(k)
    early = np.empty(k)
    reach = np.zeros(k, np.bool_)
    extra = np.full(k, np.nan)
    for i in range(k):
        px, w, x, f, a, e = _one(o, h, l, sp, half, s[i], cap[i], d[i], p0[i], stop[i], tgt[i], fresh[i])
        r[i] = (d[i] * (px - p0[i]) - comm) / r0[i]
        why[i], mfe[i], mae[i], early[i] = w, f / r0[i], a / r0[i], e / r0[i]
        if w == 1:          # stopped: does price reach the target (or +1R) before the cap?
            t = tgt[i] if not np.isnan(tgt[i]) else p0[i] + d[i] * r0[i]
            for j in range(x + 1, min(cap[i], n)):
                if (d[i] > 0 and h[j] >= t) or (d[i] < 0 and l[j] + sp[j] <= t):
                    reach[i] = True
                    break
        elif w == 2:        # target hit: how much further before the cap?
            best = 0.0
            for j in range(x + 1, min(cap[i], n)):
                best = max(best, (h[j] - tgt[i]) if d[i] > 0 else (tgt[i] - l[j] - sp[j]))
            extra[i] = best / r0[i]
    return r, why, mfe, mae, early, reach, extra


@njit(cache=True)
def replay_limit(o, h, l, sp, half, comm, s, cap, d, p0, stop, tgt, r0, e):
    """A limit e x r0 better than the original fill, valid 4 bars; same stop and target. Not filled = 0."""
    k = len(s)
    n = len(o)
    r = np.zeros(k)
    for i in range(k):
        lim = p0[i] - d[i] * e * r0[i]
        for j in range(s[i], min(s[i] + 4, cap[i], n)):
            if d[i] > 0:
                at_open, touched = o[j] + sp[j] + half <= lim, l[j] + sp[j] + half <= lim
                fill = o[j] + sp[j] + half if at_open else lim
            else:
                at_open, touched = o[j] - half >= lim, h[j] - half >= lim
                fill = o[j] - half if at_open else lim
            if at_open or touched:
                px, w, x, f, a, ee = _one(o, h, l, sp, half, j, cap[i], d[i], fill, stop[i], tgt[i], not at_open)
                r[i] = (d[i] * (px - fill) - comm) / r0[i]
                break
    return r


def add_paths(m: Market, t: pd.DataFrame) -> pd.DataFrame:
    """Columns from the replay: base, excursions, and every what-if of PLAN.md, in R of the original stop."""
    if t.empty:
        return t
    a = dict(o=m.o, h=m.h, l=m.l, sp=m.spread, half=m.slip / 2, comm=m.comm_px)
    s, cap, d = t["s"].to_numpy(np.int64), t["cap"].to_numpy(np.int64), t["d"].to_numpy(np.int64)
    p0, stop, tgt = t["p0"].to_numpy(float), t["stop"].to_numpy(float), t["tgt"].to_numpy(float)
    fresh, r0 = t["fresh"].to_numpy(bool), np.abs(t["p0"].to_numpy(float) - t["stop"].to_numpy(float))
    r, why, mfe, mae, early, reach, extra = replay(**a, s=s, cap=cap, d=d, p0=p0, stop=stop, tgt=tgt, fresh=fresh, r0=r0)
    t = t.assign(r_base=r, why_base=why, mfe_r=mfe, mae_r=mae, early_r=early, reach_after=reach, extra_after=extra,
                 tgt_r=np.abs(tgt - p0) / r0, stress=(0.5 * m.spread[s] + m.slip) / r0)
    for k in SL_K:
        t[f"sl{k}"] = replay(**a, s=s, cap=cap, d=d, p0=p0, stop=p0 - d * k * r0, tgt=tgt, fresh=fresh, r0=r0)[0]
    for x in TP_T:
        t[f"tp{x}"] = np.where(np.isnan(tgt), r, replay(**a, s=s, cap=cap, d=d, p0=p0, stop=stop, tgt=p0 + x * (tgt - p0),
                                                         fresh=fresh, r0=r0)[0])
    t["tpnone"] = replay(**a, s=s, cap=cap, d=d, p0=p0, stop=stop, tgt=np.full(len(t), np.nan), fresh=fresh, r0=r0)[0]
    for x in TP_R:
        t[f"tp{x:.0f}R"] = replay(**a, s=s, cap=cap, d=d, p0=p0, stop=stop, tgt=p0 + d * x * r0, fresh=fresh, r0=r0)[0]
    for e in LIM_E:
        t[f"lim{e}"] = replay_limit(**a, s=s, cap=cap, d=d, p0=p0, stop=stop, tgt=tgt, r0=r0, e=e)
    return t


# ── trades of every strategy, one table shape ────────────────────────────────

def five_days(m: Market, s):
    return np.minimum(np.searchsorted(m.t.values, (m.t[s] + pd.Timedelta(days=5)).values), m.n - 1)


def from_engine(m: Market, sig: dict, name: str, sym: str) -> pd.DataFrame:
    tr = run(m, sig)
    if tr.empty:
        return pd.DataFrame()
    e, x, why = tr["e"].to_numpy(), tr["x"].to_numpy(), tr["why"].to_numpy()
    plan = np.asarray(sig.get("exit_at", np.full(m.n, m.n)))[e]
    # stop or target exits: 5 days, never before the original exit (the replay of the original levels must give it back)
    cap = np.where(np.isin(why, (3, 4, 5)), x, np.maximum(np.minimum(plan, five_days(m, e)), x + 1))
    bar = int(np.median(np.diff(m.t.values[:500]).astype("timedelta64[m]").astype(int)))   # minutes
    # a stop or target is hit inside its bar: the symbol is free again after that bar; a time exit frees it at the open
    release = tr["exit_time"] + pd.to_timedelta(np.where(np.isin(why, (1, 2)), bar, 0), unit="m")
    return pd.DataFrame({
        "strategy": name, "symbol": sym, "family": "research", "entry_time": tr["entry_time"].to_numpy(),
        "exit_time": tr["exit_time"].to_numpy(), "release": release.to_numpy(),
        "d": tr["dir"].to_numpy(), "r": tr["r"].to_numpy(), "s": e, "cap": cap, "p0": tr["entry"].to_numpy(),
        "stop": np.asarray(sig["sl"])[e], "tgt": np.asarray(sig.get("tp", np.full(m.n, np.nan)))[e],
        "fresh": ~np.isnan(np.asarray(sig.get("entry_px", np.full(m.n, np.nan)))[e]), "why": why})


def from_bot(m: Market, path: str, sym: str) -> tuple:
    d = json.load(open(path))
    rows, lost = [], 0
    tv = m.t.values
    for t in d["trades"]:
        if t.get("r") is None:
            lost += 1
            continue
        sig_t = pd.Timestamp(t["signal_time"]).tz_localize(None)
        i = np.searchsorted(tv, sig_t.to_datetime64())
        if i + 1 >= m.n or tv[i] != sig_t.to_datetime64():
            lost += 1
            continue
        s = i + 1
        x = np.searchsorted(tv, pd.Timestamp(t["exit_time"]).tz_localize(None).to_datetime64())
        cap = max(five_days(m, np.array([s]))[0], x + 1)
        if t.get("exit_server_time"):
            cap = min(np.searchsorted(tv, pd.Timestamp(t["exit_server_time"]).to_datetime64()), m.n - 1)
        rows.append({"strategy": d["strategy"], "symbol": sym, "family": "bot", "entry_time": m.t[s],
                     "exit_time": pd.Timestamp(t["exit_time"]).tz_localize(None),
                     "release": pd.Timestamp(t["exit_time"]).tz_localize(None) + pd.Timedelta(minutes=15),
                     "d": 1 if t["side"] == "buy" else -1, "r": float(t["r"]), "s": s, "cap": cap, "p0": float(t["entry"]),
                     "stop": float(t["sl"]), "tgt": float(t["tp"]) if t.get("tp") is not None else np.nan, "fresh": False,
                     "why": {"stop_loss": 1, "take_profit": 2}.get(t["exit_reason"], 3)})
    return pd.DataFrame(rows), lost


def jobs_for(sym: str):
    """(name, timeframe, signal function) of every research strategy on this symbol."""
    from rules import STRATEGIES
    from leaders import ichimoku
    from leads import formed_orb, noise_area, overnight
    from scalp import RULES

    out = [(n, "M15", (lambda f, p: lambda m: f(m, p))(f, DEFAULTS[n])) for n, (f, _) in STRATEGIES.items()]
    out += [("ichimoku_1h", "M15", lambda m: ichimoku(m, "1h")), ("ichimoku_4h", "M15", lambda m: ichimoku(m, "4h")),
            ("ema_stoch", "M1F", RULES["ema_stoch"]), ("ema_rsi", "M1F", RULES["ema_rsi"])]
    if sym in INDEX_SYMS:
        out += [("noise_area", "M15", noise_area), ("overnight", "M15", overnight), ("formed_orb", "M1", formed_orb),
                ("vwap_trend", "M1", RULES["vwap_trend"]), ("orb5", "M1", RULES["orb5"])]
    return [j for j in out if j[1] == "M15"] if FTMO else out    # FTMO keeps about 70 days of M1


def build_trades(only_bot=False):
    """Every strategy x symbol, with paths. Saved per pair under data/portfolio/. only_bot: the bot files only."""
    out = HERE / "data" / OUTDIR
    out.mkdir(exist_ok=True)
    lost_bot = {}
    for sym in SYMS:
        jobs = jobs_for(sym)
        for tf in ("M15",) if only_bot else ("M15", "M1F", "M1"):
            mine = [j for j in jobs if j[1] == tf and not only_bot]
            if not mine and not (tf == "M15" and only_bot):
                continue
            m = Market(sym, tf=TF15 if tf == "M15" else tf)
            for name, _, fn in mine:
                sig = fn(m)
                if "block" not in sig:
                    sig["block"] = m.news_block()
                t = add_paths(m, from_engine(m, sig, name, sym))
                t.to_pickle(out / f"{name}__{sym}.pkl")
                print(f"{sym} {tf} {name}: {len(t)} trades", flush=True)
            if tf == "M15":
                bsym = f"{sym}.cash" if sym in CASH else sym
                for f in sorted(glob.glob(str(BOT_DIR / f"*__{bsym}.json"))):
                    name = f.split("\\")[-1].split("/")[-1].split("__")[0]
                    if name in BOT_SKIP:
                        continue
                    t, lost = from_bot(m, f, sym)
                    lost_bot[f"{name} {sym}"] = lost
                    add_paths(m, t).to_pickle(out / f"{name}__{sym}.pkl")
                    print(f"{sym} bot {name}: {len(t)} trades, {lost} not placed on the bars", flush=True)
            del m
    path = HERE / "results" / f"portfolio_bot_unplaced{SUFFIX}.json"
    save_json({**(json.load(open(path)) if path.exists() else {}), **lost_bot}, path)


# ── the bot's position rule and the FTMO account ─────────────────────────────

def refused(sym, held):
    """The live rule: risk_manager.check_new_position, then correlation_manager.can_open_position_advanced."""
    if len(held) >= 3:
        return "3 positions open"
    if sym in held:
        return "symbol already held"
    if "JPY" in sym and sum("JPY" in x for x in held) >= 2:
        return "2 JPY pairs open"
    if "GBP" in sym and sum("GBP" in x for x in held) >= 1:
        return "1 GBP pair open"
    if any(abs(CORR.get_correlation(sym, x)) > 0.70 for x in held):
        return "correlated symbol open"
    return None


def account(c: pd.DataFrame, ftmo: bool):
    """Candidates in order of entry -> trades taken, reasons for the others, FTMO status and P&L in % of the account.
    ftmo=False: the position rule only. ftmo=True: also 5 % / 10 % limits and the 4 % / 8 % kill switch, with the
    worst excursions of the open trades added together."""
    c = c.assign(day_in=ftmo_day(c["entry_time"]), day_out=ftmo_day(c["exit_time"]))
    c = c.sort_values(["entry_time", "prio"], ascending=[True, False])
    held, taken, why = [], [], collections.Counter()
    bal, day, day_start, killed, status = 0.0, None, 0.0, False, "ok"

    def realize(upto):
        nonlocal bal, held, killed, status, day, day_start
        for p in sorted([p for p in held if p["release"] <= upto], key=lambda p: p["release"]):
            held.remove(p)
            dd = p["day_out"]
            if dd != day:
                day, day_start, killed = dd, bal, False
            bal += p["r"] * RISK
            if ftmo and day_start - bal >= 4.0:
                killed = True
            if ftmo and bal <= -8.0:
                status = "kill_global"
    for row in c.itertuples(index=False):
        realize(row.entry_time)
        if status != "ok":
            why["account stopped"] += 1
            continue
        dd = row.day_in
        if dd != day:
            day, day_start, killed = dd, bal, False
        if ftmo and killed:
            why["kill switch of the day"] += 1
            continue
        reason = refused(row.symbol, [p["symbol"] for p in held])
        if reason:
            why[reason] += 1
            continue
        if ftmo:
            low = bal - RISK * (sum(p["mae_r"] for p in held) + row.mae_r)
            if low <= -10.0 or day_start - low >= 5.0:
                status = "max_loss" if low <= -10.0 else "daily_loss"
                bal = low
                held.clear()        # the breach ends the account: the open trades are already inside `low`
                break
        held.append(row._asdict())
        taken.append(row._asdict())
    realize(pd.Timestamp.max)
    return pd.DataFrame(taken), why, status, bal


# ── selection, verdicts, patterns ────────────────────────────────────────────

def tstat(r):
    return float(r.mean() / (r.std(ddof=1) / np.sqrt(len(r)))) if len(r) > 2 and r.std(ddof=1) > 0 else 0.0


def load_all():
    parts = [pd.read_pickle(f) for f in sorted((HERE / "data" / OUTDIR).glob("*.pkl"))]
    return pd.concat([p for p in parts if len(p)], ignore_index=True)


def tp_family(t):
    return ["tp0.5", "tp0.75", "r_base", "tp1.5", "tp2.0", "tpnone"] if t["tgt"].notna().mean() >= 0.5 else \
           ["tp1R", "tp2R", "tp3R", "r_base"]


FAMILIES = {"stop": lambda t: ["sl0.5", "sl0.75", "r_base", "sl1.25", "sl1.5", "sl2.0"],
            "target": tp_family, "entry": lambda t: ["r_base", "lim0.1", "lim0.25", "lim0.5"]}


def patterns(t: pd.DataFrame, strategy: str, chosen: bool):
    sel, oos = t[t["entry_time"] < SPLIT], t[(t["entry_time"] >= SPLIT) & (t["entry_time"] < END)]
    if len(sel) < 30:
        return None, []
    win, lose, stopped, hit = sel[sel["r_base"] > 0], sel[sel["r_base"] <= 0], sel[sel["why_base"] == 1], sel[sel["why_base"] == 2]
    thr = np.where(lose["tgt"].notna(), np.minimum(1.0, 0.5 * lose["tgt_r"]), 1.0)
    desc = {"strategy": strategy, "symbols_chosen": chosen, "trades_before_split": len(sel), "trades_after": len(oos),
            "replay_mean_r": sel["r_base"].mean(), "engine_mean_r": sel["r"].mean(),
            "stopped_pct": 100 * len(stopped) / len(sel),
            "stopped_then_target_pct": 100 * stopped["reach_after"].mean() if len(stopped) else np.nan,
            "winners_mae_median": win["mae_r"].median(), "winners_mae_p90": win["mae_r"].quantile(0.9),
            "winners_never_below_0.5R_pct": 100 * (win["mae_r"] < 0.5).mean() if len(win) else np.nan,
            "losers_first_up_pct": 100 * (lose["mfe_r"].to_numpy() >= thr).mean() if len(lose) else np.nan,
            "target_hits_pct": 100 * len(hit) / len(sel),
            "beyond_target_median_r": hit["extra_after"].median() if len(hit) else np.nan,
            "early_adverse_median_r": sel["early_r"].median(),
            "early_adverse_over_0.25R_pct": 100 * (sel["early_r"] >= 0.25).mean()}
    rows = []
    for fam, cols_of in FAMILIES.items():
        cols = cols_of(sel)
        stats = {}
        for part, x in (("before", sel), ("after", oos)):
            for c in cols:
                own, taken = _own(x, c)
                stats[(part, c)] = (own.sum() / max(len(x), 1), own[taken].mean() if taken.any() else np.nan,
                                    taken.mean() if len(x) else np.nan, x[c].mean() if len(x) else np.nan)
        best = max(cols, key=lambda c: stats[("before", c)][0])
        for c in cols:
            b, a = stats[("before", c)], stats[("after", c)]
            base_a = stats[("after", "r_base")]
            better = a[0] > base_a[0] and (not c.startswith("lim") or a[1] > base_a[1])
            # a stop k times wider at the same % risk is first a position k times smaller: the size-only reference
            k = float(c[2:]) if c.startswith("sl") else 1.0
            rows.append({"strategy": strategy, "family": fam, "variant": c,
                         "vs_size_only_before": b[0] - stats[("before", "r_base")][0] / k,
                         "vs_size_only_after": a[0] - base_a[0] / k,
                         "pct_per_signal_before": b[0], "r_per_trade_before": b[1], "fill_before": b[2],
                         "pct_per_signal_after": a[0], "r_per_trade_after": a[1], "fill_after": a[2],
                         "r0_per_signal_before": b[3], "r0_per_signal_after": a[3], "chosen_before": c == best,
                         "confirmed_after": bool(c == best and c != "r_base" and better)})
    return desc, rows


def _own(x, c):
    """A variant's results in units of its own risk, as the account sees them at a fixed % per trade
    (the bot sizes every trade to its stop), and which signals became trades."""
    v = x[c].to_numpy(float)
    if c.startswith("sl"):
        return v / float(c[2:]), np.ones(len(v), bool)
    if c.startswith("lim"):
        return v / (1.0 - float(c[3:])), v != 0.0
    return v, np.ones(len(v), bool)


def verdict_of(name, tk, n_tests, n_trials, sr_std, start=None):
    start = SPLIT if start is None else start
    if tk.empty:
        return {"strategy": name, "trades": 0, "verdict": "no trade"}
    tk = tk.assign(gross_r=tk["r"])
    r = metrics(tk, start, END)
    mid = start + (END - start) / 2
    halves = [tk[(tk["entry_time"] >= a) & (tk["entry_time"] < b)]["r"].mean() for a, b in ((start, mid), (mid, END))]
    stress = (tk["r"] - tk["stress"]).mean()
    checks = {"a_100_trades": r["trades"] >= 100, "b_p_bonferroni": bool(r["expectancy_r"] > 0 and r["p_value"] < 0.05 / n_tests),
              "c_both_halves": bool(all(h > 0 for h in halves)), "d_costs_up": bool(stress > 0)}
    dsr = deflated_sharpe(r["sr_daily"], n_trials, sr_std, r["n_days"], r["skew"], r["kurt"]) if r["trades"] > 2 else np.nan
    keep = ("trades", "expectancy_r", "profit_factor", "win_rate", "net_r", "max_dd_r", "worst_day_r", "sharpe", "p_value")
    return {"strategy": name, **{k: r[k] for k in keep}, "halves": [round(float(h), 4) for h in halves],
            "expectancy_costs_up": stress, **checks, "dsr": dsr,
            "verdict": "lead for a paper forward test" if all(checks.values()) else "rejected"}


def monthly(tk, ftmo_status, bal, start=None):
    start = SPLIT if start is None else start
    if tk.empty:
        return {}
    m = (tk.groupby(pd.PeriodIndex(tk["exit_time"], freq="M"))["r"].sum() * RISK)
    m = m.reindex(pd.period_range(start, END, freq="M"), fill_value=0.0)
    y26 = m[m.index >= pd.Period("2026-01", "M")]
    return {"ftmo_status": ftmo_status, "end_pct": bal, "mean_month_pct": m.mean(), "worst_month_pct": m.min(),
            "best_month_pct": m.max(), "months_up_pct": 100 * (m > 0).mean(), "mean_month_2026_pct": y26.mean()}


def main():
    pd.set_option("display.width", 250)
    pd.set_option("display.max_rows", 400)
    allt = load_all()
    print(f"{len(allt):,} trades, {allt.groupby(['strategy', 'symbol']).ngroups} strategy-symbol pairs, "
          f"{allt['strategy'].nunique()} strategies")
    # 1) best symbols, chosen before SPLIT
    sel = allt[allt["entry_time"] < SPLIT]
    S = sel.groupby(["strategy", "symbol"])["r"].agg(trades="size", expectancy_r="mean", t=tstat).reset_index()
    fam = allt.groupby("strategy")["family"].first()
    S["family"] = S["strategy"].map(fam)
    S["qualifies"] = (S["trades"] >= MIN_TRADES) & (S["expectancy_r"] > 0) & (S["t"] >= MIN_T)
    S.to_csv(HERE / "results" / f"portfolio_symbols{SUFFIX}.csv", index=False)
    chosen = S[S["qualifies"]].sort_values(["strategy", "t"], ascending=[True, False])
    pick = {k: list(g["symbol"]) for k, g in chosen.groupby("strategy")}
    print(f"\nexpectancy (R) and t before {SPLIT.date()}, every strategy x symbol (* = chosen)")
    cell = S.assign(cell=[f"{e:+.3f} t{t:.1f}{'*' if q else ''}" for e, t, q in zip(S["expectancy_r"], S["t"], S["qualifies"])])
    print(cell.pivot_table(index="strategy", columns="symbol", values="cell", aggfunc="first").reindex(columns=SYMS).fillna("").to_string())
    # 2) accounts after SPLIT with the bot's rule
    oos = allt[(allt["entry_time"] >= SPLIT) & (allt["entry_time"] < END)]
    prio = chosen.set_index(["strategy", "symbol"])["t"]
    n_tests = len(pick) + 1
    n_trials = TRIALS_BEFORE + len(S)
    sr_std = json.load(open(HERE / "results" / "phase4_meta.json"))["sr_std_daily"]
    verdicts, accts = [], []
    for name, syms in list(pick.items()) + [("ALL CHOSEN TOGETHER", None)]:
        if syms is None:
            c = pd.concat([oos[(oos["strategy"] == k) & oos["symbol"].isin(v)] for k, v in pick.items()])
        else:
            c = oos[(oos["strategy"] == name) & oos["symbol"].isin(syms)]
        c = c.assign(prio=[prio.get((a, b), 0.0) for a, b in zip(c["strategy"], c["symbol"])])[
            ["strategy", "symbol", "entry_time", "exit_time", "release", "r", "mae_r", "stress", "prio"]]
        tk, why, _, _ = account(c, ftmo=False)
        tk_f, why_f, status, bal = account(c, ftmo=True)
        free = c.assign(gross_r=c["r"])
        no_rule = metrics(free, SPLIT, END)["expectancy_r"] if len(free) else np.nan
        v = verdict_of(name, tk, n_tests, n_trials, sr_std)
        verdicts.append({**v, "symbols": ", ".join(syms) if syms else "all chosen pairs", "signals": len(c),
                         "refused": dict(why), "expectancy_without_rule": no_rule})
        accts.append({"strategy": name, "symbols": ", ".join(syms) if syms else "all", "signals": len(c),
                      "taken": len(tk), "refused_by_rule": sum(why.values()), **{f"refused: {k}": n for k, n in why.items()},
                      **monthly(tk_f, status, bal)})
    V, A = pd.DataFrame(verdicts), pd.DataFrame(accts)
    save_json(verdicts, HERE / "results" / f"portfolio_verdict{SUFFIX}.json")
    A.to_csv(HERE / "results" / f"portfolio_accounts{SUFFIX}.csv", index=False)
    print(f"\nAfter {SPLIT.date()}, the bot's rule (3 positions, one per symbol, 2 JPY, 1 GBP, no correlation > 0.70); "
          f"{n_tests} tests, Bonferroni p < {0.05 / n_tests:.4f}; Deflated Sharpe N = {n_trials}")
    vc = ["strategy", "symbols", "signals", "trades", "expectancy_without_rule", "expectancy_r", "profit_factor", "win_rate",
          "max_dd_r", "p_value", "halves", "expectancy_costs_up", "dsr", "verdict"]
    print(V[vc].round(3).to_string(index=False))
    ac = ["strategy", "taken", "refused_by_rule", "ftmo_status", "end_pct", "mean_month_pct", "worst_month_pct",
          "best_month_pct", "months_up_pct", "mean_month_2026_pct"]
    print("\nFTMO account at 1 % risk, kill switch, open excursions added together\n" + A[ac].round(2).to_string(index=False))
    # 3) patterns
    D, W = [], []
    for name, g in allt.groupby("strategy"):
        syms = pick.get(name)
        d, w = patterns(g[g["symbol"].isin(syms)] if syms else g, name, bool(syms))
        if d:
            D.append(d)
            W += w
    D, W = pd.DataFrame(D), pd.DataFrame(W)
    D.to_csv(HERE / "results" / f"patterns_descriptive{SUFFIX}.csv", index=False)
    W.to_csv(HERE / "results" / f"patterns_whatif{SUFFIX}.csv", index=False)
    print(f"\nPatterns before {SPLIT.date()} (R of each trade's own stop distance)\n" + D.round(2).to_string(index=False))
    best = W[W["chosen_before"]].copy()
    best["direction"] = best["variant"].map(lambda v: "original" if v == "r_base" else
                                            "tighter" if v in ("sl0.5", "sl0.75") else "wider" if v.startswith("sl") else
                                            "closer" if v in ("tp0.5", "tp0.75") else
                                            "target added" if v.endswith("R") else
                                            "limit entry" if v.startswith("lim") else "farther or none")
    summ = best.groupby(["family", "direction"]).agg(strategies=("strategy", "size"), confirmed_after=("confirmed_after", "sum"))
    summ.to_csv(HERE / "results" / f"patterns_summary{SUFFIX}.csv")
    print(f"\nBest variant before {SPLIT.date()}, per family, and how many beat the original after\n" + summ.to_string())
    st = W[W["family"] == "stop"]
    for v in ("sl0.5", "sl0.75", "sl1.25", "sl1.5", "sl2.0"):
        x = st[st["variant"] == v]
        print(f"stop {v[2:]}x: beats the original after in {(x['pct_per_signal_after'] > x.merge(st[st['variant'] == 'r_base'], on='strategy')['pct_per_signal_after_y'].to_numpy()).sum()} "
              f"of {len(x)}; beats the same trades with the position divided by {v[2:]}: before {(x['vs_size_only_before'] > 0).sum()}, "
              f"after {(x['vs_size_only_after'] > 0).sum()}, both {((x['vs_size_only_before'] > 0) & (x['vs_size_only_after'] > 0)).sum()}")
    print("\n" + best[["strategy", "family", "variant", "pct_per_signal_before", "pct_per_signal_after", "r_per_trade_after",
                       "fill_after", "confirmed_after"]].round(3).to_string(index=False))



def rolling(lookback=4, first=2016):
    """PLAN.md, 2026-11-14: every 1 January, each strategy's symbols chosen again on the 4 years before, with the
    same rule; that year's trades on them taken under the bot's rule. First universe only."""
    pd.set_option("display.width", 250)
    allt = load_all()
    picks = []
    for name, g in allt.groupby("strategy"):
        begin = g["entry_time"].min()
        for y in range(first, END.year + 1):
            a, b = pd.Timestamp(f"{y - lookback}-01-01"), pd.Timestamp(f"{y}-01-01")
            if begin > a + pd.Timedelta(days=31):       # the look-back window must be covered by data
                continue
            w = g[(g["entry_time"] >= a) & (g["entry_time"] < b)]
            S = w.groupby("symbol")["r"].agg(trades="size", expectancy_r="mean", t=tstat)
            ok = S[(S["trades"] >= MIN_TRADES) & (S["expectancy_r"] > 0) & (S["t"] >= MIN_T)]
            picks += [{"strategy": name, "year": y, "symbol": sym, "t": row["t"], "trades_lookback": int(row["trades"]),
                       "expectancy_lookback": row["expectancy_r"]} for sym, row in ok.iterrows()]
    P = pd.DataFrame(picks)
    P.to_csv(HERE / "results" / "rolling_picks.csv", index=False)
    years = allt["entry_time"].dt.year
    keyed = allt.assign(year=years).merge(P[["strategy", "year", "symbol", "t"]], on=["strategy", "year", "symbol"])
    cand = keyed[keyed["entry_time"] < END].rename(columns={"t": "prio"})[
        ["strategy", "symbol", "entry_time", "exit_time", "release", "r", "mae_r", "stress", "prio"]]
    names = sorted(cand["strategy"].unique())
    n_tests, n_trials = len(names) + 1, 3533 + allt.groupby(["strategy", "symbol"]).ngroups
    sr_std = json.load(open(HERE / "results" / "phase4_meta.json"))["sr_std_daily"]
    verdicts, accts, peryear = [], [], []
    for name in names + ["ALL STRATEGIES TOGETHER"]:
        c = cand if name.startswith("ALL") else cand[cand["strategy"] == name]
        start = pd.Timestamp(f"{c['entry_time'].min().year}-01-01")
        tk, why, _, _ = account(c, ftmo=False)
        tk_f, _, status, bal = account(c, ftmo=True)
        v = verdict_of(name, tk, n_tests, n_trials, sr_std, start=start)
        yrs = P[P["strategy"] == name] if not name.startswith("ALL") else P
        verdicts.append({**v, "out_of_sample_from": str(start.date()), "signals": len(c), "refused": dict(why),
                         "years_with_a_symbol": int(yrs["year"].nunique()), "symbol_years": len(yrs)})
        accts.append({"strategy": name, "from": str(start.date()), "taken": len(tk), **monthly(tk_f, status, bal, start)})
        if len(tk):
            g = tk.groupby(tk["entry_time"].dt.year)["r"]
            peryear += [{"strategy": name, "year": y, "trades": int(n), "expectancy_r": float(m)}
                        for y, n, m in zip(g.size().index, g.size(), g.mean())]
    V, A, Y = pd.DataFrame(verdicts), pd.DataFrame(accts), pd.DataFrame(peryear)
    save_json(verdicts, HERE / "results" / "rolling_verdict.json")
    A.to_csv(HERE / "results" / "rolling_accounts.csv", index=False)
    Y.to_csv(HERE / "results" / "rolling_years.csv", index=False)
    print(f"{len(P)} strategy-symbol-years chosen, {P['strategy'].nunique()} strategies get a symbol at least once; "
          f"{n_tests} tests, Bonferroni p < {0.05 / n_tests:.4f}")
    print(P.groupby("strategy").agg(years=("year", "nunique"), symbol_years=("symbol", "size"),
                                    symbols=("symbol", lambda x: ", ".join(sorted(set(x))))).to_string())
    vc = ["strategy", "out_of_sample_from", "signals", "trades", "expectancy_r", "profit_factor", "win_rate", "max_dd_r",
          "p_value", "halves", "expectancy_costs_up", "verdict"]
    print("\n" + V[vc].round(3).to_string(index=False))
    ac = ["strategy", "from", "taken", "ftmo_status", "end_pct", "mean_month_pct", "worst_month_pct", "best_month_pct",
          "months_up_pct", "mean_month_2026_pct"]
    print("\nFTMO account at 1 % risk\n" + A[ac].round(2).to_string(index=False))
    if len(Y):
        print("\nexpectancy (R) of the trades taken, by year\n" +
              Y.pivot_table(index="strategy", columns="year", values="expectancy_r").round(3).to_string())


# ── data and checks ──────────────────────────────────────────────────────────

def build():
    from data_prep import load_m1
    for sym, (hd, folder) in HD.items():
        out = HERE / "data" / f"{sym}_M1F.npz"
        if out.exists():
            continue
        df = load_m1(hd, folder)
        np.savez_compressed(out, t=df.index.values.astype("datetime64[ns]").astype(np.int64), **{k: df[k].to_numpy() for k in "ohlc"})
        print(f"{sym} M1 full day: {len(df):,} bars", flush=True)
        if sym == "US500":
            ny = df.index - pd.Timedelta(hours=7)
            mins = ny.hour * 60 + ny.minute
            c = df[(mins >= 570) & (mins < 960)]
            np.savez_compressed(HERE / "data" / "US500_M1.npz", t=c.index.values.astype("datetime64[ns]").astype(np.int64),
                                **{k: c[k].to_numpy() for k in "ohlc"})
            print(f"US500 M1 cash session: {len(c):,} bars", flush=True)


def check():
    from rules import STRATEGIES
    from scalp import RULES
    # the replay with the original levels gives the engine's trades, before swap
    for name, sym, tf, span in (("asian_breakout", "EURUSD", "M15", ("2021-01-01", "2022-01-01")),
                                ("ny_orb", "US100", "M15", ("2021-01-01", "2022-01-01")),
                                ("donchian", "XAUUSD", "M15", ("2019-01-01", "2022-01-01")),
                                ("ema_stoch", "XAUUSD", "M1F", ("2021-03-01", "2021-05-01"))):
        m = Market(sym, *span, tf=tf)
        sig = STRATEGIES[name][0](m, DEFAULTS[name]) if name in STRATEGIES else RULES[name](m)
        sig.setdefault("block", m.news_block())
        tr = run(m, sig)
        t = add_paths(m, from_engine(m, sig, name, sym))
        want = (tr["gross_r"] - tr["comm_r"]).to_numpy() * tr["risk"].to_numpy() / np.abs(t["p0"] - t["stop"]).to_numpy()
        assert len(t) > 20 and np.allclose(t["r_base"], want, atol=1e-9), (name, np.abs(t["r_base"] - want).max())
        print(f"replay = engine on {len(t)} trades of {name} {sym}")
    # the position rule: (entry hour, release hour, symbol), in this order
    T = pd.Timestamp("2024-03-04 10:00")
    cands = [(0, 5, "EURUSD"), (1, 5, "GBPUSD"), (1, 4, "US100"), (2, 5, "US500"), (2, 5, "XAUUSD"), (3, 5, "USDJPY"),
             (6, 9, "GBPUSD"), (6, 9, "XAGUSD")]
    c = pd.DataFrame([{"entry_time": T + pd.Timedelta(hours=a), "release": T + pd.Timedelta(hours=b),
                       "exit_time": T + pd.Timedelta(hours=b), "symbol": s, "r": 1.0, "mae_r": 0.5, "prio": -k, "stress": 0.0}
                      for k, (a, b, s) in enumerate(cands)])
    tk, why, status, bal = account(c, ftmo=False)
    assert list(tk["symbol"]) == ["EURUSD", "US100", "XAUUSD", "GBPUSD", "XAGUSD"], list(tk["symbol"])
    assert dict(why) == {"correlated symbol open": 2, "3 positions open": 1}, why   # GBPUSD on EURUSD, US500 on US100
    assert refused("GBPJPY", ["GBPUSD"]) == "1 GBP pair open" and refused("EURJPY", ["USDJPY", "GBPJPY"]) == "2 JPY pairs open"
    assert refused("XAGUSD", ["XAUUSD"]) == "correlated symbol open" and refused("USDJPY", ["XAUUSD"]) is None
    assert refused("EURUSD", ["EURUSD"]) == "symbol already held" and refused("EURJPY", ["EURUSD"]) == "correlated symbol open"
    # FTMO: three open trades whose worst excursions add up past 5 % break the daily limit at the third entry
    c2 = c.iloc[[0, 2, 4]].assign(mae_r=2.0, release=T + pd.Timedelta(hours=8))
    assert account(c2, ftmo=True)[2] == "daily_loss" and len(account(c2.iloc[:2], ftmo=True)[0]) == 2
    # the limit entry on a hand path: long at 100, stop 90; a 0.25 limit (97.5) fills on bar 1, target 120 on bar 3
    o = np.array([100.0, 99.0, 101.0, 110.0, 110.0]); h = np.array([100.5, 99.5, 105.0, 121.0, 111.0])
    lo = np.array([99.5, 97.0, 100.0, 109.0, 109.0]); z = np.zeros(5)
    r = replay_limit(o, h, lo, z, 0.0, 0.0, np.array([0]), np.array([5]), np.array([1]), np.array([100.0]),
                     np.array([90.0]), np.array([120.0]), np.array([10.0]), 0.25)
    assert abs(r[0] - (120.0 - 97.5) / 10.0) < 1e-12, r
    r = replay_limit(o, h, lo, z, 0.0, 0.0, np.array([0]), np.array([5]), np.array([1]), np.array([100.0]),
                     np.array([90.0]), np.array([120.0]), np.array([10.0]), 0.5)
    assert r[0] == 0.0, r                                               # 95 never reached in 4 bars: no trade
    print("portfolio checks ok")


if __name__ == "__main__":
    if "--ftmo" in sys.argv:
        use_ftmo()
    if "--build" in sys.argv:
        ftmo_spreads() if FTMO else build()
    elif "--check" in sys.argv:
        check()
    elif "--rolling" in sys.argv:
        rolling()
    elif "--trades" in sys.argv:
        build_trades(only_bot="bot" in sys.argv)
    else:
        main()

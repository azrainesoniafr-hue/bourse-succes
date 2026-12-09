"""Validation vs live, the bars each one hands a strategy (owner, 2026-12-09: "Oui, mesurer").

The validator asks a strategy with the whole history up to the bar (df_m15.iloc[:j + 1], every other frame from its
start) and its own precomputed columns. Live asks it with its last closed bars only (299 M15, 499 H4, ...:
StrategyFactory._RUNTIME_BAR_COUNTS minus the forming bar) and the columns live_trading_engine._get_market_data adds on
that window. Here every bar the validator's own loop asks is asked twice: as the validator does, then as live would,
on a second instance of the strategy, with the daily counters put back after the live question so the run follows the
validator's answers. The research rules run in paper only, on the last 24 000 closed M15 bars (paper_monitor
._research_m15): they are asked that way, with a whole prefix of at least that length. Run in the isolated backend
container (no network, USE_REAL_MT5=false):

    python /research/window_replay.py OUT.json [NAME ... | research]
"""
import copy
import json
import sys
import time

import numpy as np
import pandas as pd

sys.path.insert(0, "/app/tests")
import strategies.implementations  # noqa: E402,F401
from strategies.base_strategy import Signal  # noqa: E402
from strategies.implementations.research_rules_strategy import LONG_M15, M15_BARS, RULES  # noqa: E402
from strategies.strategy_factory import StrategyFactory  # noqa: E402
from strategy_validation.validator import StrategyValidator  # noqa: E402
from test_strategies_contract import M1_ONLY, SIGNAL_BARS  # noqa: E402

START, END = pd.Timestamp("2024-01-01", tz="UTC"), pd.Timestamp("2024-04-01", tz="UTC")
WARM = pd.Timestamp("2023-08-04", tz="UTC")          # the contract tests' first bar: every frame has its live bars
SKIP = M1_ONLY | {"MACRO_NEWS_SNIPER"}               # never asked by the validation / needs a news history
V = StrategyValidator()


def live_columns(w: pd.DataFrame) -> pd.DataFrame:
    """live_trading_engine._get_market_data's columns, on live's window (closed-bar values do not depend on the
    forming bar: rolling and ewm are causal)."""
    w = w.copy()
    w["sma_20"] = w["close"].rolling(20).mean()
    w["sma_50"] = w["close"].rolling(50).mean()
    w["ma"] = w["ma_fast"] = w["sma_20"]
    w["ma_slow"] = w["sma_50"]
    delta = w["close"].diff()
    gain = delta.where(delta > 0, 0.0).ewm(com=13, adjust=False).mean()
    loss = (-delta.where(delta < 0, 0.0)).ewm(com=13, adjust=False).mean()
    w["rsi"] = 100 - (100 / (1 + gain / loss.replace(0, 1e-10)))
    tr = pd.concat([w["high"] - w["low"], (w["high"] - w["close"].shift()).abs(),
                    (w["low"] - w["close"].shift()).abs()], axis=1).max(axis=1)
    w["atr"] = tr.rolling(14).mean()
    return w


def live_frame(df, tf, raw, n=None):
    if not isinstance(df, pd.DataFrame):
        return df
    n = n or StrategyFactory.get_runtime_bar_count(tf) - 1
    return live_columns(df[[c for c in df.columns if c in raw]].iloc[-n:])


def raw_columns(symbol, tf):
    return set(V.loader.load(symbol, tf).columns)


def levels(s):
    return (s.signal.value, s.entry_price, s.stop_loss, s.take_profit)


def same(a, b):
    if a[0] != b[0]:
        return False
    return all((x is None and y is None) or (x is not None and y is not None and abs(x - y) <= 1e-6 * abs(x) + 1e-12)
               for x, y in zip(a[1:], b[1:]))


def replay(name, start_at=START, end=END):
    symbol = SIGNAL_BARS[name][0]
    spec = StrategyFactory.get_runtime_spec(name)
    bars = V.loader.load(symbol, "M15")
    long = name in LONG_M15
    first = bars.index.searchsorted(WARM)
    if long:   # the validator's prefix is the whole history: give it at least paper's 24 000 bars
        first = max(0, min(first, bars.index.searchsorted(start_at) - M15_BARS - 96))
    window = bars.iloc[first: bars.index.searchsorted(end)]
    start = int(window.index.searchsorted(start_at))
    full_s = StrategyFactory.create(strategy_name=name, symbol=symbol, timeframe=15, parameters={"risk_per_trade": 0.5})
    live_s = StrategyFactory.create(strategy_name=name, symbol=symbol, timeframe=15, parameters={"risk_per_trade": 0.5})
    analyze, live_analyze = full_s.analyze, live_s.analyze
    raw = {"M15": raw_columns(symbol, "M15")}
    for tf in spec["timeframes"].values():
        raw[tf] = raw_columns(symbol, tf)
    basket, smt = spec.get("basket"), spec.get("smt")
    rows, asked = [], [0]

    def spy(**kw):
        asked[0] += 1
        lw = live_frame(kw["df"], "M15", raw["M15"], M15_BARS if long else None)
        lkw = {**kw, "df": lw, "index": len(lw) - 1,
               "indicators": {k: float(lw[k].iloc[-1]) for k in ("sma_20", "sma_50", "rsi", "atr")
                              if pd.notna(lw[k].iloc[-1])}}
        for kwarg, tf in spec["timeframes"].items():
            if kwarg in kw:
                lkw[kwarg] = live_frame(kw[kwarg], tf, raw[tf])
        if basket and isinstance(kw.get(basket["kwarg"]), dict):
            lkw[basket["kwarg"]] = {s: live_frame(d, basket["timeframe"], raw_columns(s, basket["timeframe"]))
                                    for s, d in kw[basket["kwarg"]].items()}
        if smt and isinstance(kw.get(smt["kwarg"]), pd.DataFrame):
            pair = StrategyFactory.get_smt_pair(name, symbol)
            lkw[smt["kwarg"]] = live_frame(kw[smt["kwarg"]], smt["timeframe"], raw_columns(pair, smt["timeframe"]))
        saved = [copy.deepcopy(dict(d._current())) for d in StrategyFactory._daily_state_dicts or []]
        try:
            live = levels(live_analyze(**lkw))
        except Exception as exc:  # noqa: BLE001
            live = ("ERROR " + type(exc).__name__, None, None, None)
        for d, s in zip(StrategyFactory._daily_state_dicts or [], saved):
            cur = d._current()
            cur.clear()
            cur.update(s)
        out = analyze(**kw)
        full = levels(out)
        if full[0] != "HOLD" or live[0] != "HOLD":
            rows.append(dict(bar=str(kw["df"].index[-1]), full=full, live=live, same=same(full, live)))
        return out

    full_s.analyze = spy
    StrategyFactory.reset_strategy_daily_state()
    V._simulate(strategy=full_s, df_m15=window, strategy_name=name,
                runtime_context=V._load_runtime_context(name, symbol), symbol=symbol, start_idx=start)
    sig = [r for r in rows if r["full"][0] in ("BUY", "SELL")]
    lsig = [r for r in rows if r["live"][0] in ("BUY", "SELL")]
    return dict(strategy=name, symbol=symbol, asked=asked[0], full_signals=len(sig), live_signals=len(lsig),
                identical=sum(r["same"] for r in sig),
                same_side_other_levels=sum((not r["same"]) and r["full"][0] == r["live"][0] for r in sig),
                full_only=sum(r["live"][0] not in ("BUY", "SELL") for r in sig),
                live_only=sum(r["full"][0] not in ("BUY", "SELL") for r in lsig),
                live_errors=sum(str(r["live"][0]).startswith("ERROR") for r in rows),
                diffs=[r for r in rows if not r["same"]][:20])


def check():
    """The replay must see the known gap: with the old whole-history EMA columns, EMA_PULLBACK_TREND's SELL of
    2024-01-19 16:00 (EURUSD) is a validation-only signal; with the current columns both agree there."""
    span = (pd.Timestamp("2024-01-19", tz="UTC"), pd.Timestamp("2024-01-20", tz="UTC"))
    bar = "2024-01-19 16:00:00+00:00"
    now = {r["bar"]: r for r in replay("EMA_PULLBACK_TREND", *span)["diffs"]}
    assert bar not in now, now.get(bar)
    real = StrategyValidator._ensure_indicator_columns

    def old(df, timeframe="M15"):
        out = real(df, timeframe)
        if out is not None:
            out = out.assign(**{f"ema_{n}": out["close"].ewm(span=n, adjust=False).mean() for n in (20, 50, 200)})
        return out

    StrategyValidator._ensure_indicator_columns = staticmethod(old)
    try:
        before = {r["bar"]: r for r in replay("EMA_PULLBACK_TREND", *span)["diffs"]}
    finally:
        StrategyValidator._ensure_indicator_columns = staticmethod(real)
    assert before[bar]["full"][0] == "SELL" and before[bar]["live"][0] == "HOLD", before.get(bar)
    print("check ok: the old EMA columns give a validation-only SELL at", bar, "the current ones do not", flush=True)


if __name__ == "__main__":
    print("M15 raw columns:", sorted(raw_columns("EURUSD", "M15")), "H4:", sorted(raw_columns("EURUSD", "H4")))
    check()
    if "--check" in sys.argv:
        sys.exit(0)
    out = sys.argv[1]
    names = sys.argv[2:] or [n for n in SIGNAL_BARS if n not in SKIP]
    if names == ["research"]:
        names = [n for n in SIGNAL_BARS if n in RULES and n not in SKIP]
    results = []
    for nm in names:
        t0 = time.time()
        try:
            r = replay(nm)
        except Exception as exc:  # noqa: BLE001
            r = dict(strategy=nm, error=f"{type(exc).__name__}: {exc}")
        r["seconds"] = round(time.time() - t0)
        results.append(r)
        print({k: v for k, v in r.items() if k != "diffs"}, flush=True)
        json.dump(results, open(out, "w"), indent=1, default=str)

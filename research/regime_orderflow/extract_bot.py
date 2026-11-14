"""Trades of every bot strategy x symbol on 2020-01 to 2026-10, exactly as StrategyValidator._simulate builds them.

Runs in the bot image, no DB, no network, no order. Adds what the validator's trade dict leaves out (target, the
stop at entry) by wrapping _check_exit, which sees the open position on every bar it is held.
    docker run ... python /work/extract_bot.py [fast|slow|NAME ...]
"""
import json
import logging
import multiprocessing
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed

sys.path.insert(0, "/app")
logging.disable(logging.WARNING)

SYMBOLS = ["EURUSD", "GBPUSD", "USDJPY", "EURJPY", "GBPJPY", "XAUUSD", "XAGUSD", "US100.cash"]
OUT = "/work/data/bot_trades"


def one(job):
    name, symbol = job
    if os.path.exists(f"{OUT}/{name}__{symbol}.json"):      # a second runner may have done it (REVERSE=1)
        return f"{name} {symbol}: already done"
    t0 = time.time()
    import pandas as pd
    import strategies.implementations  # noqa: F401
    from strategies.strategy_factory import StrategyFactory
    from strategy_validation import validator as val

    v = val.StrategyValidator()
    df = v.loader.load(symbol, "M15")
    if df is None or len(df) < 1000:
        return f"{name} {symbol}: no data"
    df = df[df.index < pd.Timestamp(val.FORWARD_START)]
    df = v._ensure_indicator_columns(df)
    if name in val.SMC_PRECOMPUTE_STRATEGIES:
        df = v._ensure_smc_columns(df)
        v._cache_smc_swings(df, symbol)
    ctx = v._load_runtime_context(name, symbol)
    st = StrategyFactory.create(strategy_name=name, symbol=symbol, timeframe=15, parameters={"risk_per_trade": val.RISK_PCT})
    if st is None:
        return f"{name} {symbol}: strategy not found"
    seen = {}
    orig = v._check_exit

    def spy(position, bar):
        seen.setdefault(position["entry_time"], {"sl0": float(position["sl"]), "tp": float(position["tp"]),
                                                 "breakeven_r": position.get("breakeven_r"),
                                                 "exit_server_time": position.get("exit_server_time")})
        return orig(position, bar)

    v._check_exit = spy
    trades = v._simulate(strategy=st, df_m15=df, strategy_name=name, runtime_context=ctx, symbol=symbol)
    spec = val._SYMBOL_SPECS.get(symbol, val._DEFAULT_SPEC)
    capital, rows = val.INITIAL_CAPITAL, []
    for t in trades:
        extra = seen.get(t["entry_time"], {})
        sl0 = extra.get("sl0", float(t["stop_loss"]))
        pct = val.M15_RISK_NORMAL_PCT if capital >= val.INITIAL_CAPITAL else val.M15_RISK_DRAWDOWN_PCT
        aimed = min(capital, val.INITIAL_CAPITAL) * pct / 100.0
        stop_pips = abs(float(t["entry_price"]) - sl0) / spec["pip"]
        taken = float(t["lot_size"]) * stop_pips * spec["pip_val"]   # lots clamped at 0.01 / 2.0 change the risk
        rows.append({"signal_time": str(t["entry_time"]), "exit_time": str(t["exit_time"]), "side": t["direction"],
                     "entry": float(t["entry_price"]), "sl": sl0, "tp": extra.get("tp"), "exit": float(t["exit_price"]),
                     "exit_reason": t["exit_reason"], "pnl": float(t["pnl"]), "r": float(t["pnl"]) / taken if taken > 0 else None,
                     "breakeven_r": extra.get("breakeven_r"), "exit_server_time": extra.get("exit_server_time")})
        capital += float(t["pnl"])
    json.dump({"strategy": name, "symbol": symbol, "first_bar": str(df.index[0]), "last_bar": str(df.index[-1]),
               "excluded": [str(x) for x in val.EXCLUDED_PERIOD], "trades": rows},
              open(f"{OUT}/{name}__{symbol}.json", "w"))
    return f"{name} {symbol}: {len(rows)} trades, pnl {sum(r['pnl'] for r in rows):.0f}, {time.time() - t0:.0f}s"


if __name__ == "__main__":
    from strategy_validation.validation_engine import SLOW_STRATEGIES, STRATEGIES
    os.makedirs(OUT, exist_ok=True)
    args = sys.argv[1:] or ["fast"]
    if args == ["fast"]:
        names = [s for s in STRATEGIES if s not in SLOW_STRATEGIES] + ["LONDON_BREAKOUT_XAU"]
    elif args == ["slow"]:
        names = [s for s in STRATEGIES if s in SLOW_STRATEGIES]
    else:
        names = args
    jobs = [(n, s) for n in names for s in SYMBOLS
            if not os.path.exists(f"{OUT}/{n}__{s}.json") and (n != "LONDON_BREAKOUT_XAU" or s == "XAUUSD")]
    if os.environ.get("REVERSE"):
        jobs = jobs[::-1]
    print(len(jobs), "jobs", flush=True)
    ctx = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(max_workers=int(os.environ.get("WORKERS", "2")), mp_context=ctx, max_tasks_per_child=1) as pool:
        futs = {pool.submit(one, j): j for j in jobs}
        for fut in as_completed(futs):
            try:
                print(fut.result(), flush=True)
            except Exception as e:
                print("ERR", futs[fut], type(e).__name__, str(e)[:300], flush=True)
    print("DONE", flush=True)

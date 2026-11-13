"""Trades of the bot's strategies on FTMO's own M15 bars (18 symbols, 2022-11 to 2026-11-06), through extract_bot.one.

The validator's loader is handed the FTMO bars (data/ftmo_m15/<SYMBOL>.npz, read from the terminal) in place of
HistData; it resamples them to H1, H4 and D1 itself. Its HistData-hole exclusion is switched off (these bars have
none) and so is its M1 look-up (there is no M1 here: a bar holding stop and target counts the stop, as the
validator does without M1). Runs in the bot image, no DB, no network, no order.
    docker run ... python /work/extract_bot_ftmo.py
"""
import multiprocessing
import os
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed

sys.path.insert(0, "/app")
sys.path.insert(0, "/work")

SYMBOLS = ["EURUSD", "GBPUSD", "USDJPY", "EURJPY", "GBPJPY", "XAUUSD", "XAGUSD", "US100.cash", "US500.cash", "USOIL.cash",
           "UKOIL.cash", "US30.cash", "BTCUSD", "AUDUSD", "USDCAD", "USDCHF", "NZDUSD", "AUDJPY"]
NAMES = ["TREND_RSI_PULLBACK", "MOVING_AVERAGE", "RSI_STRATEGY", "EMA_PULLBACK", "VWAP_REVERSAL", "ASIAN_RANGE",
         "MOMENTUM_CROSS_ASSET", "VOLUME_PROFILE", "ORB_LONDON_OPEN", "SILVER_BULLET", "TJR_STRATEGY", "LIQUIDITY_SWEEP",
         "KILLZONE_OB", "ICT_KILLZONE_JUDAS", "SMC_ICT_BEST", "QNN_REGIME", "TRADING_SASHA", "TREND_BREAKOUT_D1",
         "JUAN_SWING_FIB", "PAUL_COT_FUNDAMENTAL", "LONDON_BREAKOUT_XAU"]
OUT = "/work/data/bot_trades_ftmo"


def one_ftmo(job):
    if os.path.exists(f"{OUT}/{job[0]}__{job[1]}.json"):      # a second runner may have done it (REVERSE=1)
        return f"{job[0]} {job[1]}: already done"
    import numpy as np
    import pandas as pd
    import extract_bot
    from strategy_validation import data_loader, validator as val

    def load_m1(self, symbol):
        path = f"/work/data/ftmo_m15/{symbol}.npz"
        if not os.path.exists(path):
            return None
        z = np.load(path)
        idx = pd.to_datetime(z["t"], unit="s").tz_localize("UTC")      # MT5 stamps are server time, labelled UTC
        return pd.DataFrame({"open": z["o"], "high": z["h"], "low": z["l"], "close": z["c"], "volume": z["v"]}, index=idx)

    data_loader.CSVDataLoader._load_m1 = load_m1
    data_loader.CSVDataLoader.m1_extremes = lambda self, *a, **k: None
    val.EXCLUDED_PERIOD = (pd.Timestamp("1990-01-01", tz="UTC"), pd.Timestamp("1990-01-02", tz="UTC"))
    extract_bot.OUT = OUT
    return extract_bot.one(job)


if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    names = os.environ["NAMES"].split(",") if os.environ.get("NAMES") else NAMES
    jobs = [(n, s) for n in names for s in SYMBOLS
            if not os.path.exists(f"{OUT}/{n}__{s}.json") and (n != "LONDON_BREAKOUT_XAU" or s == "XAUUSD")]
    if os.environ.get("REVERSE"):
        jobs = jobs[::-1]
    print(len(jobs), "jobs", flush=True)
    with ProcessPoolExecutor(max_workers=int(os.environ.get("WORKERS", "2")), mp_context=multiprocessing.get_context("spawn"), max_tasks_per_child=1) as pool:
        futs = {pool.submit(one_ftmo, j): j for j in jobs}
        for fut in as_completed(futs):
            try:
                print(fut.result(), flush=True)
            except Exception as e:
                print("ERR", futs[fut], type(e).__name__, str(e)[:300], flush=True)
    print("DONE", flush=True)

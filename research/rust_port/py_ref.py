"""Reference trades of the validator's in-sample _simulate (full history), one JSON per symbol. Read-only.

Run in an isolated copy of the backend image, never in the trading container (writes to /scratch/py_ref):
  docker run --rm --network none --memory 2500m -e USE_REAL_MT5=false -e BACKTEST_DATA_PATH=/backtest-data
    -v <repo>/backend:/app:ro -v <repo>/backtest-data:/backtest-data:ro
    -v <repo>/FTMO_SMC_ICT_BEST.py:/app/FTMO_SMC_ICT_BEST.py:ro -v <scratch>:/scratch -w /app
    bot-emergeant-maine-dec-rentable-backend python /scratch/py_ref.py RSI [SYM1,SYM2]
Then: rust/target/release/simulate RSI <symbols> backtest-data backend <rust out>, and compare.py.
"""
import json, sys, time
import numpy as np
sys.path.insert(0, "/app")
from strategy_validation.validator import StrategyValidator
from strategy_validation.data_loader import CSVDataLoader
from strategy_validation.validation_engine import SYMBOLS

name = sys.argv[1]
symbols = sys.argv[2].split(",") if len(sys.argv) > 2 else list(SYMBOLS)
out = "/scratch/py_ref"
for symbol in symbols:
    CSVDataLoader.clear_cache()
    v = StrategyValidator()
    t0 = time.monotonic()
    prepared = v._prepare(name, symbol)
    if isinstance(prepared, str):
        print(symbol, "skip:", prepared, flush=True)
        continue
    df, ctx, strat = prepared
    t1 = time.monotonic()
    trades = v._simulate(strategy=strat, df_m15=df, strategy_name=name, runtime_context=ctx, symbol=symbol)
    t2 = time.monotonic()
    rows = [{k: (val.isoformat() if hasattr(val, "isoformat") else val) for k, val in t.items()} for t in trades]
    with open(f"{out}/{name}_{symbol}.json", "w") as f:
        json.dump({"bars": len(df), "prepare_s": t1 - t0, "simulate_s": t2 - t1, "trades": rows}, f)
    if symbol == "EURUSD":   # columns for a first bit-level check of loader and indicators
        h4 = ctx["timeframes"]["H4"]
        seconds = lambda index: index.tz_localize(None).values.astype("datetime64[s]").astype("int64")  # unit-free
        np.savez(f"{out}/{name}_{symbol}_cols.npz", t=seconds(df.index), o=df["open"].to_numpy(), h=df["high"].to_numpy(),
                 l=df["low"].to_numpy(), c=df["close"].to_numpy(), rsi=df["rsi"].to_numpy(), atr=df["atr"].to_numpy(),
                 h4t=seconds(h4.index), h4c=h4["close"].to_numpy())
    print(f"{symbol}: bars={len(df)} trades={len(trades)} prepare={t1-t0:.1f}s simulate={t2-t1:.1f}s", flush=True)

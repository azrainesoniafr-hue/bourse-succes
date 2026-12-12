"""Reference trades of the validator's in-sample _simulate, one JSON per strategy and symbol. Read-only.

Run in an isolated copy of the backend image, never in the trading container (writes to /scratch/<out>):
  docker run --rm --network none --memory 2500m -e USE_REAL_MT5=false -e BACKTEST_DATA_PATH=/backtest-data
    -v <repo>/backend:/app:ro -v <repo>/backtest-data:/backtest-data:ro
    -v <repo>/FTMO_SMC_ICT_BEST.py:/app/FTMO_SMC_ICT_BEST.py:ro -v <scratch>:/scratch -w /app
    bot-emergeant-maine-dec-rentable-backend python /scratch/py_ref.py RSI,MOVING_AVERAGE [SYM1,SYM2] [--days 7] [--out py_ref]
--days N simulates the last N days of the in-sample history only (the indicators still read all of it) and records
every answer of the strategy (bar, signal, confidence, stop, target): the quick check. Without it, the whole history.
--from YYYY-MM-DD --to YYYY-MM-DD: that period instead (bars from midnight of --from to before midnight of --to).
Then: rust/target/release/simulate <STRATEGY> <symbols> backtest-data backend <rust out> [--days N], and compare.py.
"""
import json, os, sys, time
import numpy as np
import pandas as pd
sys.path.insert(0, "/app")
from strategy_validation.validator import StrategyValidator
from strategy_validation.data_loader import CSVDataLoader
from strategy_validation.validation_engine import SYMBOLS

args = sys.argv[1:]
opt = lambda flag, default: args[args.index(flag) + 1] if flag in args else default
days = int(opt("--days", 0))
period = (opt("--from", None), opt("--to", None))
record = bool(days) or period[0] is not None
out = "/scratch/" + opt("--out", "py_ref")
os.makedirs(out, exist_ok=True)
positional = [a for i, a in enumerate(args) if not a.startswith("--") and (i == 0 or not args[i - 1].startswith("--"))]
names = positional[0].split(",")
symbols = positional[1].split(",") if len(positional) > 1 else list(SYMBOLS)
seconds = lambda index: index.tz_localize(None).values.astype("datetime64[s]").astype("int64")  # unit-free

for symbol in symbols:
    CSVDataLoader.clear_cache()   # one symbol's bars stay loaded for all the strategies
    for name in names:
        v = StrategyValidator()
        t0 = time.monotonic()
        prepared = v._prepare(name, symbol)
        if isinstance(prepared, str):
            print(name, symbol, "skip:", prepared, flush=True)
            continue
        df, ctx, strat = prepared
        start_idx, end_idx, signals = 0, len(df), []
        if period[0] is not None:
            start_idx, end_idx = (int(df.index.searchsorted(pd.Timestamp(d, tz=df.index.tz))) for d in period)
        elif days:
            cutoff = df.index[-1].normalize() + pd.Timedelta(days=1) - pd.Timedelta(days=days)
            start_idx = int(df.index.searchsorted(cutoff))
        if record:
            analyze = strat.analyze

            def recorded(*a, _analyze=analyze, **k):
                s = _analyze(*a, **k)
                bar = k.get("df", a[0] if a else None).index[-1]
                hold = s.signal.name == "HOLD"
                signals.append([int(seconds(pd.DatetimeIndex([bar]))[0]), s.signal.name, s.confidence,
                                None if hold else s.stop_loss, None if hold else s.take_profit])
                return s
            strat.analyze = recorded
        t1 = time.monotonic()
        trades = v._simulate(strategy=strat, df_m15=df, strategy_name=name, runtime_context=ctx, symbol=symbol,
                             start_idx=start_idx, end_idx=end_idx)
        t2 = time.monotonic()
        rows = [{k: (val.isoformat() if hasattr(val, "isoformat") else val) for k, val in t.items()} for t in trades]
        result = {"bars": len(df), "start_idx": start_idx, "end_idx": end_idx, "prepare_s": t1 - t0, "simulate_s": t2 - t1, "trades": rows}
        if record:
            result["signals"] = signals
        with open(f"{out}/{name}_{symbol}.json", "w") as f:
            json.dump(result, f)
        if symbol == "EURUSD" and not record:   # columns for a first bit-level check of loader and indicators
            h4 = ctx["timeframes"]["H4"]
            np.savez(f"{out}/{name}_{symbol}_cols.npz", t=seconds(df.index), o=df["open"].to_numpy(),
                     h=df["high"].to_numpy(), l=df["low"].to_numpy(), c=df["close"].to_numpy(),
                     rsi=df["rsi"].to_numpy(), atr=df["atr"].to_numpy(), h4t=seconds(h4.index),
                     h4c=h4["close"].to_numpy())
        print(f"{name} {symbol}: bars={len(df)} start={start_idx} trades={len(trades)} signals={len(signals)} "
              f"prepare={t1-t0:.1f}s simulate={t2-t1:.1f}s", flush=True)

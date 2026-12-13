"""Python's shuffled-prices control (validator._shuffled_prices) on some pairs, whatever their verdict. Read-only.

Run in an isolated copy of the backend image, as py_ref.py (writes /scratch/<out>/shuffled.json and, per symbol,
SYMBOL_shuffled.npy: time and OHLC of the shuffled M1):
  ... bot-emergeant-maine-dec-rentable-backend python /scratch/py_shuffled.py RSI_STRATEGY,ASIAN_RANGE EURUSD,XAUUSD
Then: rust/target/release/simulate <STRATEGY> <symbols> backtest-data backend <out> --validate N --shuffled
and shuffled_compare.py.
"""
import json, os, sys, time
import numpy as np
import pandas as pd
sys.path.insert(0, "/app")
from strategy_validation import validator as V
from strategy_validation.data_loader import CSVDataLoader, ShuffledLoader
from strategy_validation.performance_calculator import compute_metrics, run_permutation_test

names, symbols = sys.argv[1].split(","), sys.argv[2].split(",")
out = "/scratch/" + (sys.argv[sys.argv.index("--out") + 1] if "--out" in sys.argv else "py_shuffled")
os.makedirs(out, exist_ok=True)
results = {}
for symbol in symbols:
    CSVDataLoader.clear_cache()
    for k, name in enumerate(names):
        t0 = time.monotonic()
        base = V.StrategyValidator()
        # the body of _shuffled_prices, keeping the trades
        real = base.loader.load(symbol, "M15")
        end = real.index[real.index < pd.Timestamp(V.FORWARD_START)][-1]
        since = end - pd.DateOffset(years=V.SHUFFLED_YEARS + 1)
        loader = ShuffledLoader(base.loader, symbol, since, seed=11)
        if k == 0 and loader._fine is not None:
            f = loader._fine
            t = f.index.tz_localize(None).values.astype("datetime64[s]").astype("int64").astype(float)
            np.save(f"{out}/{symbol}_shuffled.npy", np.column_stack([t, f[["open", "high", "low", "close"]].to_numpy()]))
        shuffled = V.StrategyValidator(loader)
        prepared = shuffled._prepare(name, symbol)
        if isinstance(prepared, str):
            results[f"{name}_{symbol}"] = None
            continue
        df, context, strategy = prepared
        start = int(df.index.searchsorted(df.index[0] + pd.DateOffset(years=1)))
        trades = shuffled._simulate(strategy=strategy, df_m15=df, strategy_name=name, runtime_context=context,
                                    symbol=symbol, start_idx=start)
        years = max((df.index[-1] - df.index[start]).days / 365.25, 1 / 12)
        metrics = compute_metrics(trades, V.INITIAL_CAPITAL, period_years=years)
        p = run_permutation_test(metrics["trade_returns"], V.N_PERMUTATIONS_DEFAULT)["p_value"]
        results[f"{name}_{symbol}"] = {"p": p, "trades": len(trades), "pnl": [t["pnl"] for t in trades],
                                       "entry": [str(t["entry_time"]) for t in trades]}
        print(name, symbol, "p", p, "trades", len(trades), f"{time.monotonic() - t0:.0f}s", flush=True)
        json.dump(results, open(f"{out}/shuffled.json", "w"))   # after each pair: a killed run keeps what it did

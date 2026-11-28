"""FTMO's own M15 bars (MT5 server clock) for the live symbols HistData lacks, as the validation's data loader reads them.

Source: research/prop_strategies/data/*_M15MT5.npz, read from MT5 on 2026-11-11 (2022-11 to 2026-11-06 23:45, the eve of
forward_test.FORWARD_START, after which the validation reads nothing). Checked 2026-11-26: equal to the bars the bridge returns
on 3 288 to 3 932 common bars per symbol. Run from the project root: python backtest-data/ftmo/make_csv.py
"""
import numpy as np
import pandas as pd

SYMBOLS = ["AUDUSD", "US30", "NZDUSD", "USDCAD", "USDCHF", "AUDJPY", "BTCUSD", "USOIL", "UKOIL",
           # Since 2026-11-28 also the HistData symbols: the reference backtest-data/m1/fetch_m1.py checks FTMO's M1 against.
           "EURUSD", "GBPUSD", "USDJPY", "EURJPY", "GBPJPY", "XAUUSD", "XAGUSD", "US100", "US500"]

for name in SYMBOLS:
    z = np.load(f"research/prop_strategies/data/{name}_M15MT5.npz")
    t = pd.DatetimeIndex(z["t"].astype("datetime64[ns]"))
    df = pd.DataFrame({"time": t.strftime("%Y%m%d %H%M%S"), "open": z["o"], "high": z["h"], "low": z["l"], "close": z["c"], "volume": 0})
    assert t.is_monotonic_increasing and not t.duplicated().any() and (df["high"] >= df[["open", "close", "low"]].max(axis=1)).all()
    df.to_csv(f"backtest-data/ftmo/{name}_M15MT5.csv", index=False)
    print(name, len(df), t[0], t[-1])

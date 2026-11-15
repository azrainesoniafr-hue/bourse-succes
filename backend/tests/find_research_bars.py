"""One-off: a 2024 signal bar per research rule for test_strategies_contract.SIGNAL_BARS (run in the bot image)."""
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, "/app/tests")
from test_strategies_contract import VALIDATOR, replay  # noqa: E402
from strategies.base_strategy import Signal  # noqa: E402
from strategies.implementations import research_rules_strategy as R  # noqa: E402

out = {}
for name, (fn, bars, only) in R.RULES.items():
    symbol = "US100" if only else "EURUSD"
    df15 = VALIDATOR.loader.load(symbol, "M15")
    df15 = df15[(df15.index >= pd.Timestamp("2023-08-04", tz="UTC")) & (df15.index < pd.Timestamp("2024-12-01", tz="UTC"))]
    df1 = None
    if bars != "M15":
        df1 = VALIDATOR.loader.load(symbol, "M1")
        df1 = df1[(df1.index >= pd.Timestamp("2024-09-01", tz="UTC")) & (df1.index < pd.Timestamp("2024-10-01", tz="UTC"))]
    sig, m, n = R.run_rule(name, symbol, df15, df1)
    t = m.t[:n]
    found = None
    for j in np.flatnonzero((sig["entry"][:n] != 0) & (t >= pd.Timestamp("2024-06-03")))[:40]:
        for when in (t[j] - pd.Timedelta(minutes=15), t[j]):   # decided for the next bar, or on the bar just closed
            when = when.floor("15min")
            try:
                s, _ = replay(name, symbol, str(when))
            except Exception as exc:  # noqa: BLE001
                continue
            if s.signal in (Signal.BUY, Signal.SELL):
                found = (symbol, str(when)[:16])
                break
        if found:
            break
    out[name] = found
    print(f'    "{name}": {found},', flush=True)

"""Read only: last 5000 bars of M15, H1, H4, D1 for the 18 live symbols, pickled in /tmp/juanbars."""
import asyncio
import logging
import os
logging.disable(logging.CRITICAL)
import pandas as pd
from mt5.bridge_client import MT5BridgeClient

SYMS = ["EURUSD", "GBPUSD", "USDJPY", "EURJPY", "GBPJPY", "AUDUSD", "USDCAD", "USDCHF", "NZDUSD", "AUDJPY", "XAUUSD",
        "XAGUSD", "US100.cash", "US500.cash", "US30.cash", "USOIL.cash", "UKOIL.cash", "BTCUSD"]
TF = {"M15": 15, "H1": 16385, "H4": 16388, "D1": 16408}
os.makedirs("/tmp/juanbars", exist_ok=True)


async def main():
    c = MT5BridgeClient()
    out = {}
    for s in SYMS:
        for name, k in TF.items():
            r = await c.copy_rates_from_pos(s, k, 0, 5000)
            df = pd.DataFrame(r)
            if df.empty:
                print(s, name, "EMPTY")
                continue
            df["time"] = pd.to_datetime(df["time"], unit="s", utc=True)
            df = df.set_index("time").rename(columns={"tick_volume": "volume"})[["open", "high", "low", "close", "volume"]].astype(float)
            out[(s, name)] = df
        print(s, {n: (len(out[(s, n)]), str(out[(s, n)].index[0])[:10], str(out[(s, n)].index[-1])[:16]) for n in TF if (s, n) in out}, flush=True)
    pd.to_pickle(out, "/tmp/juanbars/bars.pkl")
    await c._session.close()

asyncio.run(main())

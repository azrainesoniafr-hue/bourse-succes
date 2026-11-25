"""JUAN_SWING_FIB in the bot's own validator code on FTMO bars, 18 live symbols, 2022-11 to 2026-11-25. Reads only.

M15: research/prop_strategies/data/*_M15MT5.npz up to 2026-09-14, then the bars read from the bridge today. H1 and H4 are
resampled from M15 (checked against MT5's own on the overlap), D1 is MT5's own. Stop and target in the same M15 bar: stop.
"""
import json
import logging
import sys
import time
from multiprocessing import Pool
logging.disable(logging.CRITICAL)
import numpy as np
import pandas as pd

BARS = pd.read_pickle("/scratch/bars.pkl")
NAME = {"US100.cash": "US100", "US500.cash": "US500", "US30.cash": "US30", "USOIL.cash": "USOIL", "UKOIL.cash": "UKOIL"}


def m15_of(sym):
    z = np.load(f"/rdata/{NAME.get(sym, sym)}_M15MT5.npz")
    t = pd.DatetimeIndex(z["t"].astype("datetime64[ns]")).tz_localize("UTC")
    old = pd.DataFrame({"open": z["o"], "high": z["h"], "low": z["l"], "close": z["c"]}, index=t).astype(float)
    new = BARS[(sym, "M15")][["open", "high", "low", "close"]]
    cut = new.index[0]
    both = old.index.intersection(new.index)
    gap = float((old.loc[both, "close"] - new.loc[both, "close"]).abs().max()) if len(both) else float("nan")
    df = pd.concat([old[old.index < cut], new])
    df = df[~df.index.duplicated(keep="last")].sort_index()
    df["volume"] = 0.0
    return df, len(both), gap


def resampled(df, rule):
    r = df.resample(rule, label="left", closed="left")
    b = pd.DataFrame({"open": r["open"].first(), "high": r["high"].max(), "low": r["low"].min(), "close": r["close"].last()}).dropna()
    b["volume"] = 0.0
    return b


def run_one(sym):
    logging.disable(logging.CRITICAL)
    t0 = time.time()
    import strategy_validation.validator as VM
    from strategies.strategy_factory import StrategyFactory
    VM.EXCLUDED_PERIOD = (pd.Timestamp("1990-01-01", tz="UTC"), pd.Timestamp("1990-01-02", tz="UTC"))  # HistData's hole, not FTMO's
    v = VM.StrategyValidator()
    v.loader = None
    m15, n_both, gap = m15_of(sym)
    h1, h4 = resampled(m15, "1h"), resampled(m15, "4h")
    chk = {}
    for name, b in (("H1", h1), ("H4", h4)):
        mt = BARS[(sym, name)]
        c = b.index.intersection(mt.index)[1:-1]
        chk[name] = (len(c), float((b.loc[c, "close"] - mt.loc[c, "close"]).abs().max()), float((b.loc[c, "high"] - mt.loc[c, "high"]).abs().max()))
    ctx = {"runtime_spec": StrategyFactory.get_runtime_spec("JUAN_SWING_FIB"),
           "timeframes": {"H1": v._ensure_indicator_columns(h1), "H4": v._ensure_indicator_columns(h4),
                          "D1": v._ensure_indicator_columns(BARS[(sym, "D1")].copy())}, "basket": {}, "smt": None}
    m15 = v._ensure_indicator_columns(m15)
    strat = StrategyFactory.create(strategy_name="JUAN_SWING_FIB", symbol=sym, timeframe=15)
    tr = v._simulate(strategy=strat, df_m15=m15, strategy_name="JUAN_SWING_FIB", runtime_context=ctx, symbol=sym)
    rows = [dict(sym=sym, et=t["entry_time"], xt=t["exit_time"], dir=t["direction"], entry=t["entry_price"], sl=t["stop_loss"],
                 exit=t["exit_price"], why=t["exit_reason"], lots=t["lot_size"], pnl=t["pnl"]) for t in tr]
    print(sym, "bars", len(m15), str(m15.index[0])[:10], "trades", len(rows), "overlap M15", n_both, "gap", gap, "H1/H4 vs MT5", chk, f"{time.time() - t0:.0f} s", flush=True)
    return rows


if __name__ == "__main__":
    syms = sorted({k[0] for k in BARS})
    with Pool(4) as p:
        out = p.map(run_one, syms, chunksize=1)
    df = pd.DataFrame([r for x in out for r in x]).sort_values("et")
    df.to_pickle("/out/juan_long.pkl")
    print("total trades", len(df), flush=True)

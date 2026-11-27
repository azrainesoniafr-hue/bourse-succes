"""The optimiser (PLAN.md) on strategy x symbol pairs, trades made exactly as StrategyValidator.validate makes its
in-sample ones. Runs in the bot image: no database, no network, no broker, code read-only.
    run.sh NAME [NAME ...]      every validation symbol of each strategy
    run.sh NAME@SYMBOL ...      one pair
One JSON per pair in results/; a pair already done is skipped.
"""
import json
import logging
import os
import sys
import time

sys.path.insert(0, "/app")
logging.disable(logging.WARNING)
OUT = "/work/results"


def one(name: str, symbol: str) -> str:
    path = f"{OUT}/{name}__{symbol}.json"
    if os.path.exists(path):
        return f"{name} {symbol}: already done"
    t0 = time.time()
    from strategy_validation import validator as val

    v = val.StrategyValidator()
    prepared = v._prepare(name, symbol)
    if isinstance(prepared, str):
        result = {"strategy": name, "symbol": symbol, "error": prepared}
    else:
        df, context, strategy = prepared
        trades = v._simulate(strategy=strategy, df_m15=df, strategy_name=name, runtime_context=context, symbol=symbol)
        result = v._optimise(trades, df, symbol)   # what the nightly validation stores under "optimizer"
        result.update(strategy=name, symbol=symbol, trades=len(trades), first_bar=str(df.index[0]),
                      last_bar=str(df.index[-1]))
    result["seconds"] = round(time.time() - t0)
    os.makedirs(OUT, exist_ok=True)
    with open(path, "w") as fh:
        json.dump(result, fh)
    if "error" in result:
        return f"{name} {symbol}: {result['error']}"
    return (f"{name} {symbol}: {result['verdict']}, {result['trades']} trades, own {result['own_mean_r']} vs "
            f"optimised {result['optimised_mean_r']} R/signal, p {result['p_value']}, rho {result['selection_transfer_rho']},"
            f" last {result['last_setting']}, {result['seconds']}s")


if __name__ == "__main__":
    from strategy_validation.validator import SYMBOLS

    jobs = []
    for arg in sys.argv[1:]:
        name, _, symbol = arg.partition("@")
        jobs += [(name, symbol)] if symbol else [(name, s) for s in SYMBOLS]
    for job in jobs:
        try:
            print(one(*job), flush=True)
        except Exception as exc:   # one pair must not stop the others
            print(f"{job[0]} {job[1]}: failed: {exc!r}", flush=True)

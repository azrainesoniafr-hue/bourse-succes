"""Runs the 14 pre-registered pairs of PLAN.md through the bot's validator (every condition), one process a symbol.
In the bot image, no network: python /combos/run_validation.py /out"""
import json
import multiprocessing as mp
import sys
import time

PAIRS = {
    "XAUUSD": ["GOLD_EVENING_CHALOM", "GOLD_COMBO_CHALOM"],
    **{s: ["IBS_CHALOM", "TURNAROUND_TUESDAY_CHALOM", "OVERNIGHT_CHALOM", "INDEX_MR_COMBO_CHALOM"]
       for s in ("US100.cash", "US500.cash", "US30.cash")},
}


def run_symbol(args):
    symbol, names, out = args
    sys.path.insert(0, "/combos")
    import chalom_strategies  # noqa: F401  registers the Chalom classes
    from strategy_validation.validator import N_VALIDATION_TRIALS, StrategyValidator
    validator = StrategyValidator()
    for name in names:
        t0 = time.time()
        try:
            res = validator.validate(name, symbol)
        except Exception as exc:   # noqa: BLE001
            res = {"strategy_name": name, "symbol": symbol, "error": f"{type(exc).__name__}: {exc}"}
        res["seconds"] = round(time.time() - t0)
        res["n_trials"] = N_VALIDATION_TRIALS
        with open(f"{out}/{name}__{symbol}.json", "w") as fh:
            json.dump(res, fh, default=str)
        t = res.get("tests") or {}
        print(f"{name} x {symbol}: {res['seconds']} s, trades {t.get('in_sample_trades')}, "
              f"approved {t.get('approved')}, error {res.get('error')}", flush=True)


if __name__ == "__main__":
    out = sys.argv[1]
    with mp.get_context("spawn").Pool(len(PAIRS)) as pool:
        pool.map(run_symbol, [(s, n, out) for s, n in PAIRS.items()])

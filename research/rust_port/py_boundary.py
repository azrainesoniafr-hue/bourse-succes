"""Python's trade of a tuned setting at one entry time, every float in full (repr), for the rounding flips
tune_rows found. python /scratch/py_boundary.py"""
import logging, sys
sys.path.insert(0, "/app")
logging.disable(logging.WARNING)
from strategy_lab import param_search, tune
from strategy_validation.validator import StrategyValidator

CASES = [("TJR", "GBPJPY", {"session_start_hour": 9.0}, "2023-08-01 09:15"),
         ("TJR", "XAUUSD", {"dol_lookback": 10.0}, "2022-11-09 20:15"),
         ("SMC_ICT_BEST", "XAUUSD", {"max_signals_per_day": 4.0}, "2022-10-20 05:30")]
for name, symbol, change, at in CASES:
    setting = {**tune.own_setting(name), **change}
    vname = tune.variant(name, setting)
    trades = param_search._trades(StrategyValidator(param_search.CutLoader(param_search.HOLDOUT_START)), vname, symbol)
    for t in trades:
        if str(t["entry_time"]).startswith(at):
            print(name, symbol, change, {k: (repr(v) if isinstance(v, float) else str(v)) for k, v in t.items()}, flush=True)
